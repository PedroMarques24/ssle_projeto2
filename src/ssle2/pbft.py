"""Fixed-view PBFT normal-case engine (Practical Guide 12).

Parameters (n = 3f + 1, f = 1 in the delivered topology):
  * PRE-PREPARE carries (view, sequence, digest, operation, txn).
  * A replica is prepared when it holds the request, a matching PRE-PREPARE,
    and 2f PREPARE votes from distinct backups (its own vote counts).
  * A replica commits when prepared and holding 2f+1 matching COMMIT votes
    from distinct replicas (its own vote counts), then applies the operation.
  * The client accepts f+1 matching replies from distinct replicas.

Guarantees implemented and claimed:
  * Safety: correct replicas never commit different operations at the same
    sequence number. Any two commit certificates of 2f+1 votes intersect in
    at least 2*(2f+1)-n = f+1 replicas, hence at least one correct replica;
    a correct replica votes once per (view, sequence) for a single digest, so
    a conflicting digest cannot form a second certificate.
  * Replay safety: transaction IDs are applied exactly once; duplicate
    submissions return the stored reply.
Limitations (documented in the report):
  * Fixed view. No view change: a silent or equivocating primary can halt
    progress (liveness loss) while safety is preserved.

The engine is transport agnostic: `transport.send(node_id, message)` delivers
a message; in-memory and HTTP transports are provided so the same engine is
exercised by unit tests and by the deployed service.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time

from .bank import Ledger, LedgerError
from .metrics import CONSENSUS_COMMITS, CONSENSUS_LATENCY, CONSENSUS_MESSAGES, SECURITY_EVENTS

logger = logging.getLogger(__name__)

PRE_PREPARE = "PRE-PREPARE"
PREPARE = "PREPARE"
COMMIT = "COMMIT"


def canonical(payload: dict) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def digest_for(view: int, seq: int, op: dict, txn: str) -> str:
    return hashlib.sha256(canonical({"view": view, "seq": seq, "op": op, "txn": txn}).encode()).hexdigest()


class PbftReplica:
    def __init__(
        self,
        node_id: str,
        node_ids: list[str],
        ledger: Ledger,
        keys: dict[str, str],
        transport,
        primary_id: str | None = None,
        f: int = 1,
        byzantine_mode: str = "",
        view: int = 0,
    ) -> None:
        self.id = node_id
        self.node_ids = list(node_ids)
        self.ledger = ledger
        self.keys = keys
        self.transport = transport
        self.primary_id = primary_id or self.node_ids[view % len(self.node_ids)]
        self.f = f
        self.byzantine_mode = byzantine_mode
        self.view = view
        self.next_seq = 0
        self.applied_seq = 0
        # slot state
        self.preprepares: dict[tuple[int, int], dict] = {}
        self.conflicts: set[tuple[int, int]] = set()
        self.prepares: dict[tuple[int, int, str], set[str]] = {}
        self.commits: dict[tuple[int, int, str], set[str]] = {}
        self.prepared_slots: set[tuple[int, int, str]] = set()
        self.committed_slots: set[tuple[int, int, str]] = set()
        self.slot_votes: dict[tuple[int, int], dict[str, tuple[int, int, str]]] = {}
        self.pending: dict[int, dict] = {}  # seq -> message awaiting in-order apply
        self.replies: dict[str, dict] = {}
        self.request_started: dict[str, float] = {}
        self.message_count = 0

    # ---- helpers ---------------------------------------------------------
    @property
    def is_primary(self) -> bool:
        return self.id == self.primary_id

    def key(self, node: str) -> str:
        return self.keys.get(node, "")

    def sign(self, message: dict) -> dict:
        message = dict(message)
        message["sender"] = self.id
        base = canonical({k: message[k] for k in ("phase", "view", "seq", "digest", "txn") if k in message})
        message["mac"] = hmac.new(self.key(self.id).encode(), base.encode(), hashlib.sha256).hexdigest()
        return message

    def verify(self, message: dict) -> bool:
        sender = message.get("sender")
        if sender not in self.node_ids:
            return False
        base = canonical({k: message[k] for k in ("phase", "view", "seq", "digest", "txn") if k in message})
        expected = hmac.new(self.key(sender).encode(), base.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, str(message.get("mac")))

    def _emit(self, message: dict) -> None:
        self.message_count += 1
        CONSENSUS_MESSAGES.labels(replica=self.id, type=str(message.get("phase"))).inc()
        if self.byzantine_mode == "silent":
            return  # Byzantine omission: the faulty replica stops sending.
        self.transport.send(message["to"], message)

    def broadcast(self, message: dict, recipients: list[str] | None = None) -> None:
        targets = recipients or [node for node in self.node_ids if node != self.id]
        for node in targets:
            target = dict(message)
            target["to"] = node
            self._emit(target)

    def _count_vote(self, store: dict, message: dict) -> None:
        """Count one vote per sender per (view, sequence) slot.

        A replica — correct or Byzantine — cannot contribute to two different
        digests at the same slot: the first vote recorded for a sender binds
        it, and later conflicting votes from that sender are ignored. This is
        what makes quorum intersection force agreement on a single digest.
        """
        key = (message["view"], message["seq"], message["digest"])
        slot = (message["view"], message["seq"])
        sender = message["sender"]
        recorded = self.slot_votes.setdefault(slot, {}).get(sender)
        if recorded is not None and recorded != key:
            return
        self.slot_votes[slot][sender] = key
        store.setdefault(key, set()).add(sender)

    # ---- client entry point ---------------------------------------------
    def submit(self, op: dict, txn: str) -> dict:
        """Primary-side entry point used by API variants and harnesses."""
        if txn in self.replies:
            return {"txn": txn, "duplicate": True, "result": self.replies[txn], "committed": True}
        self.next_seq += 1
        seq = self.next_seq
        self.request_started[txn] = time.monotonic()
        digest = digest_for(self.view, seq, op, txn)
        message = self.sign({
            "phase": PRE_PREPARE,
            "view": self.view,
            "seq": seq,
            "digest": digest,
            "op": op,
            "txn": txn,
            "ts": time.time(),
        })
        if self.byzantine_mode == "equivocate" and self.is_primary:
            # Byzantine equivocation: a distinct PRE-PREPARE variant per
            # backup, same sequence slot. No digest can gather a quorum.
            self._emit_conflicting_prepares(message)
            return {"txn": txn, "duplicate": False, "committed": False, "equivocation": True}
        self.handle(message)  # primary stores its own proposal first
        self.broadcast(message)
        return {"txn": txn, "duplicate": False, "committed": txn in self.replies, "seq": seq}

    def _emit_conflicting_prepares(self, base: dict) -> None:
        backups = [node for node in self.node_ids if node != self.id]
        for index, node in enumerate(backups):
            variant = dict(base)
            variant_op = dict(variant.get("op", {}))
            variant_op["amount"] = variant_op.get("amount", 0) + index + 1
            variant["op"] = variant_op
            variant["digest"] = digest_for(self.view, base["seq"], variant_op, base["txn"])
            variant = self.sign(variant)
            variant["to"] = node
            self.message_count += 1
            SECURITY_EVENTS.labels(service=f"consensus-{self.id}", threat="byzantine", source_ip="byzantine-primary").inc()
            logger.warning("SSLE_TOLERANCE Byzantine primary equivocating replica=%s seq=%s", self.id, base["seq"])
            self.transport.send(node, variant)

    # ---- message handling -------------------------------------------------
    def handle(self, message: dict) -> dict | None:
        if not self.verify(message):
            logger.warning("consensus message rejected (bad mac) replica=%s", self.id)
            return {"status": "rejected", "reason": "authentication"}
        phase = message.get("phase")
        if phase == PRE_PREPARE:
            return self._on_preprepare(message)
        if phase == PREPARE:
            return self._on_prepare(message)
        if phase == COMMIT:
            return self._on_commit(message)
        return {"status": "ignored"}

    def _on_preprepare(self, message: dict) -> dict | None:
        if message.get("sender") != self.primary_id:
            return {"status": "rejected", "reason": "pre-prepare from non-primary"}
        slot = (message["view"], message["seq"])
        expected_digest = digest_for(message["view"], message["seq"], message.get("op", {}), message["txn"])
        if expected_digest != message.get("digest"):
            return {"status": "rejected", "reason": "digest mismatch"}
        if slot in self.preprepares:
            if self.preprepares[slot].get("digest") != message.get("digest"):
                self.conflicts.add(slot)
                logger.warning("SSLE_TOLERANCE conflicting pre-prepare rejected replica=%s seq=%s", self.id, message["seq"])
                return {"status": "rejected", "reason": "slot conflict"}
            return {"status": "duplicate"}
        self.preprepares[slot] = message
        self.request_started.setdefault(message["txn"], time.monotonic())
        if self.is_primary:
            # The primary stores its own proposal and later evaluates the
            # prepared predicate as backup PREPAREs arrive.
            self._evaluate_prepare(message)
            return {"status": "accepted"}
        prepare = self.sign({
            "phase": PREPARE,
            "view": message["view"],
            "seq": message["seq"],
            "digest": message["digest"],
            "txn": message["txn"],
        })
        if self.byzantine_mode == "lie":
            # Byzantine vote tampering: a properly signed PREPARE for a
            # foreign digest. Correct replicas key votes by digest, so
            # this vote can never contribute to a quorum.
            bogus = dict(prepare)
            bogus["digest"] = "0" * 64
            bogus = self.sign(bogus)
            self.broadcast(bogus)
        self.broadcast(prepare)
        self._count_vote(self.prepares, prepare)
        self._evaluate_prepare(message)
        return {"status": "accepted"}

    def _on_prepare(self, message: dict) -> dict | None:
        if message.get("sender") == self.primary_id:
            return None  # the primary does not send PREPARE in PBFT
        self._count_vote(self.prepares, message)
        preprepare = self.preprepares.get((message["view"], message["seq"]))
        if preprepare is not None:
            # Backups evaluate against their stored PRE-PREPARE; the primary,
            # which never broadcasts a PREPARE itself, accumulates backup votes
            # and evaluates against its own proposal.
            self._evaluate_prepare(preprepare)
        return None

    def _evaluate_prepare(self, preprepare: dict) -> None:
        key = (preprepare["view"], preprepare["seq"], preprepare["digest"])
        if key in self.prepared_slots:
            return
        votes = self.prepares.get(key, set())
        backups = {node for node in self.node_ids if node != self.primary_id}
        distinct_backups = len(votes & backups)
        if distinct_backups >= 2 * self.f:
            self.prepared_slots.add(key)
            commit = self.sign({
                "phase": COMMIT,
                "view": preprepare["view"],
                "seq": preprepare["seq"],
                "digest": preprepare["digest"],
                "txn": preprepare["txn"],
            })
            self.broadcast(commit)
            self._count_vote(self.commits, commit)
            self._evaluate_commit(preprepare)

    def _on_commit(self, message: dict) -> None:
        self._count_vote(self.commits, message)
        slot = (message["view"], message["seq"])
        preprepare = self.preprepares.get(slot)
        if preprepare and preprepare.get("digest") == message.get("digest"):
            self._evaluate_commit(preprepare)

    def _evaluate_commit(self, preprepare: dict) -> None:
        key = (preprepare["view"], preprepare["seq"], preprepare["digest"])
        if key in self.committed_slots:
            return
        if key not in self.prepared_slots:
            return
        if len(self.commits.get(key, set())) < 2 * self.f + 1:
            return
        self.committed_slots.add(key)
        self.pending[preprepare["seq"]] = preprepare
        self._apply_pending()

    def _apply_pending(self) -> None:
        while (self.applied_seq + 1) in self.pending:
            self.applied_seq += 1
            message = self.pending.pop(self.applied_seq)
            op, txn = message["op"], message["txn"]
            if self.byzantine_mode == "lie":
                # Byzantine lying replica: applies a tampered operation to its
                # own local ledger only. Its (divergent) ledger is evidence
                # of the fault; correct replicas never accept its votes.
                tampered = dict(op)
                tampered["amount"] = tampered.get("amount", 0) + 1000
                try:
                    self.ledger.apply(tampered, txn)
                except LedgerError:
                    pass
                self.replies[txn] = {"txn": txn, "tampered": True}
                SECURITY_EVENTS.labels(service=f"consensus-{self.id}", threat="byzantine", source_ip="byzantine-replica").inc()
                logger.warning("SSLE_TOLERANCE Byzantine replica applied tampered operation replica=%s txn=%s", self.id, txn)
                continue
            try:
                result = self.ledger.apply(op, txn)
            except LedgerError as error:
                result = {"txn": txn, "rejected": str(error)}
            self.replies[txn] = result
            CONSENSUS_COMMITS.labels(replica=self.id).inc()
            started = self.request_started.get(txn)
            if started is not None:
                CONSENSUS_LATENCY.labels(replica=self.id).observe(max(0.0, time.monotonic() - started))

    # ---- inspection ------------------------------------------------------
    def reply_for(self, txn: str) -> dict | None:
        reply = self.replies.get(txn)
        return dict(reply) if reply else None

    def reply_digest(self, txn: str) -> str | None:
        reply = self.replies.get(txn)
        if reply is None:
            return None
        return hashlib.sha256(canonical({"txn": txn, "op": reply.get("op"), "rejected": reply.get("rejected", "")}).encode()).hexdigest()
