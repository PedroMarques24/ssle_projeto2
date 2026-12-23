"""In-memory PBFT cluster used by tests, the BFT demo harness and evaluation.

Builds n engines with a synchronous mesh transport so an entire consensus
round completes within a single submit() call. Supports the vulnerable
baseline (no consensus) and Byzantine modes exactly like the deployed nodes.
"""

from __future__ import annotations

import time

from .bank import Ledger
from .pbft import PbftReplica


class MeshTransport:
    """Delivers messages directly to the destination replica in memory."""

    def __init__(self) -> None:
        self.nodes: dict[str, PbftReplica] = {}

    def send(self, to: str, message: dict) -> None:
        target = self.nodes.get(to)
        if target is not None:
            target.handle(message)


DEFAULT_NODE_IDS = ["node-0", "node-1", "node-2", "node-3"]
DEFAULT_KEYS = {node: f"key-{node}" for node in DEFAULT_NODE_IDS}


class Cluster:
    def __init__(
        self,
        node_ids: list[str] | None = None,
        f: int = 1,
        byzantine: dict[str, str] | None = None,
        primary_id: str | None = None,
        mode: str = "pbft",
    ) -> None:
        self.node_ids = node_ids or list(DEFAULT_NODE_IDS)
        assert len(self.node_ids) == 3 * f + 1, "classical PBFT requires n = 3f + 1 replicas"
        self.f = f
        self.mode = mode
        self.byzantine = byzantine or {}
        self.primary_id = primary_id or self.node_ids[0]
        self.transport = MeshTransport()
        self.ledgers = {node: Ledger() for node in self.node_ids}
        self.replicas: dict[str, PbftReplica] = {}
        for node in self.node_ids:
            replica = PbftReplica(
                node_id=node,
                node_ids=list(self.node_ids),
                ledger=self.ledgers[node],
                keys={n: f"key-{n}" for n in self.node_ids},
                transport=self.transport,
                primary_id=self.primary_id,
                f=f,
                byzantine_mode=self.byzantine.get(node, ""),
            )
            self.transport.nodes[node] = replica
            self.replicas[node] = replica

    # ---- client-side helpers -------------------------------------------
    def submit(self, op: dict, txn: str) -> dict:
        """Submit through the primary and collect f+1 matching replies."""
        primary = self.replicas[self.primary_id]
        started = time.monotonic()
        submission = primary.submit(op, txn)
        latency = time.monotonic() - started
        replies = {}
        for node, replica in self.replicas.items():
            reply = replica.reply_for(txn)
            if reply is not None:
                replies[node] = reply
        matching = _matching_replies(replies, self.f + 1)
        return {
            "txn": txn,
            "submission": submission,
            "replies": replies,
            "matching_quorum": matching is not None,
            "result": matching,
            "latency_seconds": round(latency, 6),
        }

    def vulnerable_apply(self, node: str, op: dict, txn: str) -> dict:
        """Baseline without consensus: each node applies what it is told."""
        return self.ledgers[node].apply(op, txn)

    def digests(self) -> dict[str, str]:
        return {node: ledger.digest() for node, ledger in self.ledgers.items()}

    def messages(self) -> int:
        return sum(replica.message_count for replica in self.replicas.values())

    def correct_nodes(self) -> list[str]:
        return [node for node in self.node_ids if self.byzantine.get(node, "") == ""]


def _matching_replies(replies: dict[str, dict], quorum: int) -> dict | None:
    from collections import Counter

    signatures = Counter()
    for reply in replies.values():
        signatures[
            (
                reply.get("txn"),
                tuple(sorted((reply.get("op") or {}).items())),
                reply.get("rejected", ""),
            )
        ] += 1
    for signature, count in signatures.most_common():
        if count >= quorum:
            txn = signature[0]
            return replies[[node for node, r in replies.items() if r.get("txn") == txn][0]]
    return None
