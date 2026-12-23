"""Banking ledger state machine shared by consensus replicas.

The ledger is the authoritative state of the system: every mutation arrives
through the PBFT path, is applied exactly once per transaction ID, and is
replicated across the correct replicas. MTD API variants never mutate their
own balances; they forward mutations and serve reads from committed state.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

DEFAULT_ACCOUNTS = {
    "europe": 100,
    "africa": 100,
    "asia": 100,
    "north_america": 100,
    "south_america": 100,
}


class LedgerError(ValueError):
    """Raised when an operation violates the banking rules."""


@dataclass
class Ledger:
    accounts: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_ACCOUNTS))
    applied: dict[str, dict] = field(default_factory=dict)
    log: list[dict] = field(default_factory=list)

    # ---- rules -----------------------------------------------------------
    @staticmethod
    def validate_op(op: dict) -> dict:
        kind = op.get("op")
        if kind not in {"deposit", "withdraw", "transfer"}:
            raise LedgerError(f"unsupported operation: {kind!r}")
        amount = op.get("amount")
        if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
            raise LedgerError("amount must be a positive integer")
        if kind == "transfer":
            source = op.get("source")
            destination = op.get("destination")
            if not source or not destination:
                raise LedgerError("transfer requires source and destination")
            if source == destination:
                raise LedgerError("transfer source and destination must differ")
        else:
            if not op.get("account"):
                raise LedgerError("operation requires an account")
        return {"op": kind, **{k: v for k, v in op.items() if k != "op"}}

    def apply(self, op: dict, txn_id: str) -> dict:
        """Apply an operation exactly once per transaction ID."""
        if txn_id in self.applied:
            previous = {"txn": txn_id, "op": dict(self.applied[txn_id]["op"]), "replay": True}
            return previous
        clean = self.validate_op(op)
        kind = clean["op"]
        if kind == "deposit":
            account = clean["account"]
            self.accounts[account] = self.accounts.get(account, 0) + clean["amount"]
        elif kind == "withdraw":
            account = clean["account"]
            balance = self.accounts.get(account, 0)
            if balance < clean["amount"]:
                raise LedgerError("withdrawal would make the balance negative")
            self.accounts[account] = balance - clean["amount"]
        else:
            source, destination = clean["source"], clean["destination"]
            source_balance = self.accounts.get(source, 0)
            if source_balance < clean["amount"]:
                raise LedgerError("insufficient funds for transfer")
            # Atomic: either both balances change or neither does (the raise
            # above leaves the ledger untouched).
            self.accounts[source] = source_balance - clean["amount"]
            self.accounts[destination] = self.accounts.get(destination, 0) + clean["amount"]
        affected = [clean.get("account")] if kind != "transfer" else [clean["source"], clean["destination"]]
        result = {
            "txn": txn_id,
            "op": clean,
            "replay": False,
            "accounts_after": {name: self.accounts.get(name) for name in affected},
        }
        self.log.append({"txn": txn_id, "op": clean})
        self.applied[txn_id] = {"txn": txn_id, "op": clean}
        return result

    # ---- inspection ------------------------------------------------------
    def digest(self) -> str:
        payload = json.dumps(
            {
                "accounts": dict(sorted(self.accounts.items())),
                "applied": sorted(self.applied.keys()),
                "log_length": len(self.log),
            },
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode()).hexdigest()

    def summary(self) -> dict:
        return {
            "accounts": dict(sorted(self.accounts.items())),
            "applied_txn_count": len(self.applied),
            "applied_txns": sorted(self.applied.keys()),
            "digest": self.digest(),
        }

    def balance(self, account: str) -> int:
        return self.accounts.get(account, 0)
