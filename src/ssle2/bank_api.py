"""Banking API variant P (FastAPI) — the baseline implementation.

All variants expose the identical contract and differ only in implementation
(library, base OS). Mutations are always forwarded to the PBFT cluster and
reads are answered from committed replica state with f+1 matching replies, so
the authoritative ledger is shared across every variant in the rotation.
"""

from __future__ import annotations

import logging

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from .config import settings_from_env
from .consensus_client import ConsensusClient
from .metrics import BANK_OPERATIONS
from .observability import install_observability, install_service_registration

logger = logging.getLogger(__name__)

settings = settings_from_env("bank-api-p")
consensus = ConsensusClient()
app = FastAPI(title="SSLE Banking API — variant P (FastAPI)")
install_observability(app, settings.service_name, settings)
install_service_registration(app, settings)


class Operation(BaseModel):
    account: str | None = Field(default=None, min_length=1, max_length=64)
    source: str | None = Field(default=None, min_length=1, max_length=64)
    destination: str | None = Field(default=None, min_length=1, max_length=64)
    amount: int = Field(gt=0)
    txn: str | None = Field(default=None, min_length=1, max_length=64)


def _submit(op: dict, txn: str | None) -> dict:
    outcome = consensus.submit(op, txn)
    BANK_OPERATIONS.labels(service=settings.service_name, op=op.get("op", ""), outcome="committed" if outcome["committed"] else "uncommitted").inc()
    if not outcome["committed"]:
        raise HTTPException(status_code=503, detail={"reason": "consensus did not commit", "txn": outcome["txn"]})
    result = outcome["result"] or {}
    if result.get("rejected"):
        return {"txn": outcome["txn"], "rejected": result["rejected"], "committed": True}
    logger.info("SSLE_TOLERANCE operation committed variant=fastapi txn=%s op=%s", outcome["txn"], op.get("op"))
    return {"txn": outcome["txn"], "committed": True, "result": result}


@app.post("/deposit")
def deposit(operation: Operation):
    return _submit({"op": "deposit", "account": operation.account, "amount": operation.amount}, operation.txn)


@app.post("/withdraw")
def withdraw(operation: Operation):
    return _submit({"op": "withdraw", "account": operation.account, "amount": operation.amount}, operation.txn)


@app.post("/transfer")
def transfer(operation: Operation):
    return _submit(
        {
            "op": "transfer",
            "source": operation.source,
            "destination": operation.destination,
            "amount": operation.amount,
        },
        operation.txn,
    )


@app.get("/balance/{account}")
def balance(account: str):
    payload = consensus.read_balance(account)
    return {"account": account, "balance": payload.get("balance"), "quorum": consensus.f + 1}
