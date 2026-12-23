"""Fixed-view PBFT scenarios from Practical Guide 12 (in-memory cluster)."""

import pytest

from ssle2.cluster_sim import Cluster


def test_honest_commit_at_four_replicas():
    cluster = Cluster()
    outcome = cluster.submit({"op": "deposit", "account": "europe", "amount": 20}, "t1")
    assert outcome["matching_quorum"] is True
    assert cluster.ledgers["node-0"].balance("europe") == 120
    digests = cluster.digests()
    assert len(set(digests.values())) == 1
    assert cluster.messages() > 0


def test_byzantine_lying_replica_is_tolerated():
    cluster = Cluster(byzantine={"node-3": "lie"})
    outcome = cluster.submit({"op": "transfer", "source": "europe", "destination": "asia", "amount": 30}, "t1")
    assert outcome["matching_quorum"] is True
    # Correct replicas applied exactly the committed operation.
    for node in cluster.correct_nodes():
        assert cluster.ledgers[node].balance("europe") == 70
        assert cluster.ledgers[node].balance("asia") == 130
    # The Byzantine replica diverged locally — evidence of the tolerated fault.
    assert cluster.ledgers["node-3"].balance("europe") != 70
    # Safety: all correct replicas still agree.
    correct_digests = {cluster.digests()[node] for node in cluster.correct_nodes()}
    assert len(correct_digests) == 1


def test_silent_backup_does_not_block_commit():
    cluster = Cluster(byzantine={"node-2": "silent"})
    outcome = cluster.submit({"op": "withdraw", "account": "asia", "amount": 10}, "t1")
    assert outcome["matching_quorum"] is True
    correct_digests = {cluster.digests()[node] for node in cluster.correct_nodes()}
    assert len(correct_digests) == 1


def test_replayed_request_is_applied_once():
    cluster = Cluster()
    first = cluster.submit({"op": "deposit", "account": "africa", "amount": 5}, "t1")
    second = cluster.submit({"op": "deposit", "account": "africa", "amount": 5}, "t1")
    assert first["matching_quorum"] and second["matching_quorum"]
    for node in cluster.node_ids:
        assert len(cluster.ledgers[node].applied) == 1
        assert cluster.ledgers[node].balance("africa") == 105


def test_equivocating_primary_stalls_but_never_corrupts():
    cluster = Cluster(byzantine={"node-0": "equivocate"}, primary_id="node-0")
    outcome = cluster.submit({"op": "transfer", "source": "europe", "destination": "asia", "amount": 30}, "t1")
    # Fixed-view limitation: no liveness without a correct primary.
    assert outcome["matching_quorum"] is False
    for node in cluster.node_ids:
        assert "t1" not in cluster.ledgers[node].applied
        assert cluster.ledgers[node].balance("europe") == 100
    # Safety is preserved: no replica diverged while stalled.
    assert len(set(cluster.digests().values())) == 1


def test_conflicting_proposals_for_one_slot_cannot_both_commit():
    cluster = Cluster(byzantine={"node-3": "lie"})
    cluster.submit({"op": "deposit", "account": "europe", "amount": 20}, "t1")
    cluster.submit({"op": "deposit", "account": "europe", "amount": 25}, "t2")
    correct_digests = {cluster.digests()[node] for node in cluster.correct_nodes()}
    assert len(correct_digests) == 1
    assert cluster.ledgers["node-0"].balance("europe") == 145


def test_vulnerable_baseline_diverges_without_consensus():
    cluster = Cluster(mode="vulnerable")
    cluster.vulnerable_apply("node-0", {"op": "transfer", "source": "europe", "destination": "asia", "amount": 30}, "t1")
    cluster.vulnerable_apply("node-1", {"op": "deposit", "account": "europe", "amount": 999}, "t1")
    assert cluster.ledgers["node-0"].digest() != cluster.ledgers["node-1"].digest()


def test_cluster_requires_three_f_plus_one():
    with pytest.raises(AssertionError):
        Cluster(node_ids=["a", "b", "c"], f=1)
