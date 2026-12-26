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
    a conflicting digest cannot form a second certificate. Two checks make
    this hold in practice: each pair of replicas shares its own HMAC key, so
    a replica can only authenticate messages as itself; and messages from any
    view other than the fixed one are rejected, so a sequence number has
    exactly one slot.
  * Replay safety: transaction IDs are applied exactly once; duplicate
    submissions return the stored reply.
Limitations (documented in the report):
  * Fixed view. No view change: a silent or equivocating primary can halt
    progress (liveness loss) while safety is preserved.

The engine is transport agnostic: `transport.send(node_id, message)` delivers
a message; in-memory and HTTP transports are provided so the same engine is
exercised by unit tests and by the deployed service. Requests and messages may
arrive on several threads: state changes happen under `lock`, and messages are
delivered only after it is released, so replicas never wait on each other's
locks.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import threading
import time

from .bank import Ledger, LedgerError
from .metrics import CONSENSUS_COMMITS, CONSENSUS_LATENCY, CONSENSUS_MESSAGES, SECURITY_EVENTS

logger = logging.getLogger(__name__)

PRE_PREPARE = "PRE-PREPARE"
PREPARE = "PREPARE"
COMMIT = "COMMIT"
AUTHENTICATED_FIELDS = ("phase", "view", "seq", "digest", "txn", "sender", "to")


def canonical(payload: dict) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def digest_for(view: int, seq: int, op: dict, txn: str) -> str:
    return hashlib.sha256(canonical({"view": view, "seq": seq, "op": op, "txn": txn}).encode()).hexdigest()


def pairwise_keys(node_id: str, node_ids: list[str], secret: str = "key") -> dict[str, str]:
    """Keys `node_id` shares with each peer; no other replica holds them."""
    return {
        peer: "-".join([secret, *sorted((node_id, peer))])
        for peer in node_ids
        if peer != node_id
    }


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
        missing = [node for node in self.node_ids if node != node_id and not keys.get(node)]
        if missing:
            raise ValueError(f"replica {node_id} has no authentication key for: {', '.join(missing)}")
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
        self.lock = threading.Lock()
        self._outbox: list[dict] = []

    # ---- helpers ---------------------------------------------------------
    @property
    def is_primary(self) -> bool:
        return self.id == self.primary_id

    def _mac(self, peer: str, message: dict) -> str:
        base = canonical({field: message.get(field) for field in AUTHENTICATED_FIELDS})
        return hmac.new(self.keys[peer].encode(), base.encode(), hashlib.sha256).hexdigest()

    def sign_for(self, recipient: str, message: dict) -> dict:
        """Authenticate a message for one recipient with their shared key."""
        signed = {**message, "sender": self.id, "to": recipient}
        signed["mac"] = self._mac(recipient, signed)
        return signed

    def verify(self, message: dict) -> bool:
        sender = message.get("sender")
        if sender == self.id or sender not in self.node_ids or message.get("to") != self.id:
            return False
        return hmac.compare_digest(self._mac(sender, message).encode(), str(message.get("mac")).encode())

    def _emit(self, message: dict) -> None:
        self.message_count += 1
        CONSENSUS_MESSAGES.labels(replica=self.id, type=str(message.get("phase"))).inc()
        if self.byzantine_mode == "silent":
            return  # Byzantine omission: the faulty replica stops sending.
        self._outbox.append(message)

    def _take_outbox(self) -> list[dict]:
        outgoing, self._outbox = self._outbox, []
        return outgoing

    def _deliver(self, outgoing: list[dict]) -> None:
        for message in outgoing:
            self.transport.send(message["to"], message)

    def broadcast(self, message: dict, recipients: list[str] | None = None) -> None:
        targets = recipients or [node for node in self.node_ids if node != self.id]
        for node in targets:
            self._emit(self.sign_for(node, message))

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
        with self.lock:
            outcome = self._propose(op, txn)
            outgoing = self._take_outbox()
        self._deliver(outgoing)
        if "seq" in outcome:
            outcome["committed"] = txn in self.replies
        return outcome

    def _propose(self, op: dict, txn: str) -> dict:
        if txn in self.replies:
            return {"txn": txn, "duplicate": True, "result": self.replies[txn], "committed": True}
        self.next_seq += 1
        seq = self.next_seq
        self.request_started[txn] = time.monotonic()
        digest = digest_for(self.view, seq, op, txn)
        message = {
            "phase": PRE_PREPARE,
            "sender": self.id,
            "view": self.view,
            "seq": seq,
            "digest": digest,
            "op": op,
            "txn": txn,
            "ts": time.time(),
        }
        if self.byzantine_mode == "equivocate" and self.is_primary:
            # Byzantine equivocation: a distinct PRE-PREPARE variant per
            # backup, same sequence slot. No digest can gather a quorum.
            self._emit_conflicting_prepares(message)
            return {"txn": txn, "duplicate": False, "committed": False, "equivocation": True}
        self._on_preprepare(message)  # primary stores its own proposal first
        self.broadcast(message)
        return {"txn": txn, "duplicate": False, "committed": False, "seq": seq}

    def _emit_conflicting_prepares(self, base: dict) -> None:
        backups = [node for node in self.node_ids if node != self.id]
        for index, node in enumerate(backups):
            variant = dict(base)
            variant_op = dict(variant.get("op", {}))
            variant_op["amount"] = variant_op.get("amount", 0) + index + 1
            variant["op"] = variant_op
            variant["digest"] = digest_for(self.view, base["seq"], variant_op, base["txn"])
            variant = self.sign_for(node, variant)
            self.message_count += 1
            SECURITY_EVENTS.labels(service=f"consensus-{self.id}", threat="byzantine", source_ip="byzantine-primary").inc()
            logger.warning("SSLE_TOLERANCE Byzantine primary equivocating replica=%s seq=%s", self.id, base["seq"])
            self._outbox.append(variant)

    # ---- message handling -------------------------------------------------
    def handle(self, message: dict) -> dict | None:
        with self.lock:
            outcome = self._process(message)
            outgoing = self._take_outbox()
        self._deliver(outgoing)
        return outcome

    def _process(self, message: dict) -> dict | None:
        if not self.verify(message):
            logger.warning("consensus message rejected (bad mac) replica=%s", self.id)
            return {"status": "rejected", "reason": "authentication"}
        if message.get("view") != self.view:
            # Fixed view: accepting another view would give one sequence number
            # two slots, letting a Byzantine primary reorder commits per replica.
            logger.warning("SSLE_TOLERANCE message from foreign view rejected replica=%s view=%s", self.id, message.get("view"))
            return {"status": "rejected", "reason": "view mismatch"}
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
        prepare = {
            "phase": PREPARE,
            "sender": self.id,
            "view": message["view"],
            "seq": message["seq"],
            "digest": message["digest"],
            "txn": message["txn"],
        }
        if self.byzantine_mode == "lie":
            # Byzantine vote tampering: a properly signed PREPARE for a
            # foreign digest. Correct replicas key votes by digest, so
            # this vote can never contribute to a quorum.
            bogus = dict(prepare)
            bogus["digest"] = "0" * 64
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
            commit = {
                "phase": COMMIT,
                "sender": self.id,
                "view": preprepare["view"],
                "seq": preprepare["seq"],
                "digest": preprepare["digest"],
                "txn": preprepare["txn"],
            }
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
