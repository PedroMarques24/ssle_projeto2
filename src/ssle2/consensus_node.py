"""Consensus replica service (fixed-view PBFT normal case).

Deployed as four containers across zone networks; one replica may be started
with BYZANTINE_MODE=lie|equivocate|silent, and the cluster may run
CONSENSUS_MODE=vulnerable for the untolerated-fault baseline demonstration.
"""

from __future__ import annotations

import logging

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from .bank import Ledger, LedgerError
from .config import consensus_settings_from_env, settings_from_env
from .metrics import SECURITY_EVENTS
from .observability import install_observability, install_service_registration
from .pbft import PbftReplica

logger = logging.getLogger(__name__)

consensus_settings = consensus_settings_from_env()
settings = settings_from_env(f"consensus-{consensus_settings.node_id}")
ledger = Ledger()


class HttpTransport:
    """Posts consensus messages to peer replicas; self-delivery is direct."""

    def __init__(self, urls: dict[str, str], self_id: str) -> None:
        self.urls = {node: url.rstrip("/") for node, url in urls.items()}
        self.self_id = self_id
        self.engine: PbftReplica | None = None
        self.client = httpx.Client(timeout=5.0)

    def bind(self, engine: PbftReplica) -> None:
        self.engine = engine

    def send(self, to: str, message: dict) -> None:
        if to == self.self_id and self.engine is not None:
            self.engine.handle(message)
            return
        base = self.urls.get(to)
        if not base:
            logger.warning("unknown peer %s", to)
            return
        try:
            self.client.post(f"{base}/consensus/message", json=message).raise_for_status()
        except httpx.HTTPError as error:
            logger.warning("message delivery to %s failed: %s", to, error)


transport = HttpTransport(consensus_settings.node_urls, consensus_settings.node_id)
engine = PbftReplica(
    node_id=consensus_settings.node_id,
    node_ids=list(consensus_settings.node_ids),
    ledger=ledger,
    keys=consensus_settings.keys,
    transport=transport,
    primary_id=consensus_settings.primary_id,
    f=consensus_settings.f,
    byzantine_mode=consensus_settings.byzantine_mode,
)
transport.bind(engine)


class ConsensusRequest(BaseModel):
    op: dict
    txn: str


app = FastAPI(title=f"SSLE Consensus Replica {consensus_settings.node_id}")
install_observability(app, settings.service_name, settings)
install_service_registration(app, settings)


@app.get("/consensus/primary")
def primary():
    nodes = {
        node: consensus_settings.node_urls.get(node, "")
        for node in consensus_settings.node_ids
    }
    return {"primary_id": consensus_settings.primary_id, "nodes": nodes, "view": 0}


@app.post("/consensus/request")
def request(request_body: ConsensusRequest):
    if consensus_settings.mode == "vulnerable":
        try:
            result = ledger.apply(request_body.op, request_body.txn)
        except LedgerError as error:
            result = {"txn": request_body.txn, "rejected": str(error)}
        SECURITY_EVENTS.labels(service=settings.service_name, threat="no_consensus", source_ip="baseline").inc()
        logger.warning("SSLE_TOLERANCE vulnerable mode applied operation locally replica=%s txn=%s", consensus_settings.node_id, request_body.txn)
        return {"txn": request_body.txn, "committed": True, "baseline": True, "result": result}
    if consensus_settings.node_id != consensus_settings.primary_id:
        raise HTTPException(
            status_code=409,
            detail={
                "reason": "not primary",
                "primary_id": consensus_settings.primary_id,
                "primary_url": consensus_settings.node_urls.get(consensus_settings.primary_id, ""),
            },
        )
    submission = engine.submit(request_body.op, request_body.txn)
    return {"txn": request_body.txn, "committed": submission.get("committed", False), "submission": submission}


@app.post("/consensus/message")
def message(message_body: dict):
    outcome = engine.handle(message_body)
    return {"status": outcome.get("status", "processed") if outcome else "processed"}


@app.get("/reply/{txn}")
def reply(txn: str):
    found = engine.reply_for(txn)
    return {"replica": consensus_settings.node_id, "txn": txn, "reply": found}


@app.get("/state/accounts")
def accounts():
    with engine.lock:
        return {"replica": consensus_settings.node_id, "accounts": dict(sorted(ledger.accounts.items()))}


@app.get("/state/account/{account}")
def account_state(account: str):
    return {"replica": consensus_settings.node_id, "account": account, "balance": ledger.balance(account)}


@app.get("/state/txns")
def txns():
    with engine.lock:
        return {"replica": consensus_settings.node_id, "applied_txns": sorted(ledger.applied.keys())}


@app.get("/state/summary")
def summary():
    with engine.lock:
        return {"replica": consensus_settings.node_id, **ledger.summary()}
