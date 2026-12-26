"""Banking API variant L — Guide 13's library-change technique.

The identical banking contract is reimplemented on Flask + waitress (a
different web library from variant P's FastAPI/Starlette stack) while the
authoritative PBFT ledger remains the only mutable state: mutations are
forwarded to consensus and reads use the f+1 matching-reply path.

Seeded demonstration defect (disclosed): variant L additionally exposes an
unrestricted debug file-read endpoint (/debug/fs) that exists only in this
implementation. It stands in for an implementation-/library-specific CVE so
the MTD demonstration can show an exploit succeeding against exactly one
variant in the rotation and failing after rotation. It is not a real
vulnerability of Flask and is labelled as seeded wherever it appears. The
endpoint exists only when SEEDED_DEFECT=1, which only the demo overlay
(deploy/compose.demo.yaml) and the tests set.
"""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path

from flask import Flask, g, jsonify, request
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from .config import settings_from_env
from .consensus_client import ConsensusClient
from .metrics import BANK_OPERATIONS, REQUESTS, REQUEST_LATENCY, SERVICE_HEALTH
from .observability import start_registration_thread

logger = logging.getLogger(__name__)

settings = settings_from_env("bank-api-l")
consensus = ConsensusClient()
app = Flask(__name__)
SERVICE = settings.service_name
SERVICE_HEALTH.labels(service=SERVICE).set(1)


@app.get("/healthz")
def healthz():
    return jsonify({"status": "ok", "service": SERVICE})


@app.get("/metrics")
def metrics():
    return generate_latest(), 200, {"Content-Type": CONTENT_TYPE_LATEST}


@app.post("/deposit")
def deposit():
    payload = request.get_json(force=True)
    return _submit({"op": "deposit", "account": payload.get("account"), "amount": int(payload["amount"])}, payload.get("txn"))


@app.post("/withdraw")
def withdraw():
    payload = request.get_json(force=True)
    return _submit({"op": "withdraw", "account": payload.get("account"), "amount": int(payload["amount"])}, payload.get("txn"))


@app.post("/transfer")
def transfer():
    payload = request.get_json(force=True)
    return _submit(
        {
            "op": "transfer",
            "source": payload.get("source"),
            "destination": payload.get("destination"),
            "amount": int(payload["amount"]),
        },
        payload.get("txn"),
    )


@app.get("/balance/<account>")
def balance(account: str):
    payload = consensus.read_balance(account)
    return jsonify({"account": account, "balance": payload.get("balance"), "quorum": consensus.f + 1})


def debug_fs():
    # SEEDED DEFECT (demonstration only): unrestricted file read.
    path = request.args.get("path", "")
    if not path:
        return jsonify({"error": "path required"}), 400
    try:
        content = Path(path).read_text()
    except OSError as error:
        return jsonify({"error": str(error)}), 400
    return jsonify({"path": path, "content": content})


if os.environ.get("SEEDED_DEFECT") == "1":
    logger.warning("SEEDED_DEFECT=1: /debug/fs is exposed for demonstration only")
    app.add_url_rule("/debug/fs", view_func=debug_fs)


def _submit(op: dict, txn: str | None):
    outcome = consensus.submit(op, txn)
    BANK_OPERATIONS.labels(
        service=SERVICE,
        op=op.get("op", ""),
        outcome="committed" if outcome["committed"] else "uncommitted",
    ).inc()
    if not outcome["committed"]:
        return jsonify({"reason": "consensus did not commit", "txn": outcome["txn"]}), 503
    result = outcome["result"] or {}
    if result.get("rejected"):
        return jsonify({"txn": outcome["txn"], "rejected": result["rejected"], "committed": True})
    logger.info("SSLE_TOLERANCE operation committed variant=flask txn=%s op=%s", outcome["txn"], op.get("op"))
    return jsonify({"txn": outcome["txn"], "committed": True, "result": result})


@app.before_request
def _start_timer():
    g.started = time.perf_counter()


@app.after_request
def record(response):
    REQUESTS.labels(
        service=SERVICE,
        method=request.method,
        route=request.path,
        status=response.status_code,
    ).inc()
    REQUEST_LATENCY.labels(service=SERVICE, method=request.method, route=request.path).observe(
        max(0.0, time.perf_counter() - getattr(g, "started", time.perf_counter()))
    )
    return response


def main() -> None:
    from waitress import serve

    start_registration_thread(settings)
    port = int(os.environ.get("PORT", "5201"))
    serve(app, host="0.0.0.0", port=port, threads=8)


if __name__ == "__main__":
    main()
