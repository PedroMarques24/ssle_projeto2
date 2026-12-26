"""Regression tests: a Byzantine replica that crafts its own messages.

Unlike the built-in Byzantine modes, these tests give the adversary full
control over message content, limited only by the keys it really holds.
"""

import random
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from ssle2.bank import Ledger
from ssle2.cluster_sim import Cluster
from ssle2.pbft import COMMIT, PRE_PREPARE, PREPARE, PbftReplica, digest_for

HONEST = {"op": "deposit", "account": "europe", "amount": 1}
FORGED = {"op": "deposit", "account": "europe", "amount": 999}


def craft(phase: str, op: dict, txn: str, view: int = 0, seq: int = 1) -> dict:
    return {"phase": phase, "view": view, "seq": seq, "digest": digest_for(view, seq, op, txn), "txn": txn, "op": op}


def forge(attacker: PbftReplica, claimed_sender: str, recipient: str, message: dict) -> dict:
    """Best forgery available: impersonate a peer using the attacker's key."""
    forged = {**message, "sender": claimed_sender, "to": recipient}
    forged["mac"] = attacker._mac(recipient, forged)
    return forged


def send_forged_certificate(cluster: Cluster) -> list[dict]:
    """node-3 tries to make node-1 commit FORGED using only its own keys."""
    attacker, victim = cluster.replicas["node-3"], cluster.replicas["node-1"]
    votes = [
        ("node-0", PRE_PREPARE), ("node-2", PREPARE), ("node-3", PREPARE),
        ("node-0", COMMIT), ("node-2", COMMIT), ("node-3", COMMIT),
    ]
    return [victim.handle(forge(attacker, sender, "node-1", craft(phase, FORGED, "evil"))) for sender, phase in votes]


def test_byzantine_replica_cannot_forge_a_commit_certificate():
    cluster = Cluster()
    outcomes = send_forged_certificate(cluster)
    impersonations = [outcome for index, outcome in enumerate(outcomes) if index not in (2, 5)]
    assert all(outcome == {"status": "rejected", "reason": "authentication"} for outcome in impersonations)
    assert cluster.submit(HONEST, "good")["matching_quorum"] is True
    for node in ("node-0", "node-1", "node-2"):
        assert list(cluster.ledgers[node].applied) == ["good"]
        assert cluster.ledgers[node].balance("europe") == 101


def test_forgery_succeeds_when_all_replicas_share_keys():
    """Control: the same attack works with shared keys, so the test above is meaningful."""
    cluster = Cluster()
    for replica in cluster.replicas.values():
        replica.keys = {node: "shared" for node in cluster.node_ids}
    send_forged_certificate(cluster)
    assert cluster.ledgers["node-1"].balance("europe") == 1099


def test_message_for_one_recipient_is_rejected_by_another():
    cluster = Cluster()
    message = cluster.replicas["node-0"].sign_for("node-1", craft(PRE_PREPARE, HONEST, "t1"))
    assert cluster.replicas["node-2"].handle(message)["reason"] == "authentication"
    assert cluster.replicas["node-2"].handle({**message, "to": "node-2"})["reason"] == "authentication"


def test_message_cannot_be_reflected_to_its_sender():
    cluster = Cluster()
    message = cluster.replicas["node-1"].sign_for("node-2", craft(COMMIT, HONEST, "t1"))
    reflected = {**message, "sender": "node-2", "to": "node-1"}
    assert cluster.replicas["node-1"].handle(reflected)["reason"] == "authentication"


def test_replica_refuses_to_start_without_every_peer_key():
    nodes = ["node-0", "node-1", "node-2", "node-3"]
    with pytest.raises(ValueError, match="node-3"):
        PbftReplica("node-0", nodes, Ledger(), {"node-1": "a", "node-2": "b"}, transport=None)


def test_primary_cannot_diverge_replicas_by_reusing_a_sequence_in_another_view():
    """The primary proposes two operations for sequence 1 in views 0 and 1,
    and the network delivers them to node-1 in the opposite order."""
    cluster = Cluster()
    queue: list[tuple[str, dict]] = []

    class QueuedTransport:
        def send(self, to: str, message: dict) -> None:
            queue.append((to, message))

    for replica in cluster.replicas.values():
        replica.transport = QueuedTransport()
    primary = cluster.replicas["node-0"]
    backups = ["node-1", "node-2", "node-3"]
    proposals = [(0, HONEST, "a"), (1, FORGED, "b")]
    for phase in (PRE_PREPARE, COMMIT):
        for view, op, txn in proposals:
            queue.extend((node, primary.sign_for(node, craft(phase, op, txn, view=view))) for node in backups)

    while queue:
        batch = sorted(queue, key=lambda item: -item[1]["view"] if item[0] == "node-1" else item[1]["view"])
        queue.clear()
        for recipient, message in batch:
            if recipient != "node-0":
                cluster.replicas[recipient].handle(message)

    assert {node: list(cluster.ledgers[node].applied) for node in backups} == {node: ["a"] for node in backups}
    assert len({cluster.ledgers[node].digest() for node in backups}) == 1


def test_concurrent_requests_and_deliveries_keep_replicas_identical():
    """Requests and messages arrive on many threads, delayed and reordered.

    Applying takes a moment here, so without the lock a later operation
    overtakes the one being applied and the replicas' logs differ.
    """
    cluster = Cluster()
    for ledger in cluster.ledgers.values():
        def slow_apply(op, txn, apply=ledger.apply):
            time.sleep(random.random() * 0.002)
            return apply(op, txn)

        ledger.apply = slow_apply

    with ThreadPoolExecutor(64) as network, ThreadPoolExecutor(8) as clients:
        deliveries = []

        class ThreadedTransport:
            def send(self, to: str, message: dict) -> None:
                def deliver():
                    time.sleep(random.random() * 0.003)
                    cluster.replicas[to].handle(message)

                deliveries.append(network.submit(deliver))

        for replica in cluster.replicas.values():
            replica.transport = ThreadedTransport()
        primary = cluster.replicas["node-0"]
        requests = [clients.submit(primary.submit, HONEST, f"t{index}") for index in range(100)]
        for request in requests:
            request.result(timeout=20)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and any(len(ledger.applied) < 100 for ledger in cluster.ledgers.values()):
            time.sleep(0.02)

    assert all(delivery.exception() is None for delivery in deliveries)
    assert {ledger.balance("europe") for ledger in cluster.ledgers.values()} == {200}
    assert len(set(cluster.digests().values())) == 1
    orders = {tuple(entry["txn"] for entry in ledger.log) for ledger in cluster.ledgers.values()}
    assert len(orders) == 1
