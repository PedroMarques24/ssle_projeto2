#!/usr/bin/env python3

"""Tagged load client used to verify rotation continuity (exactly-once)."""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid

import httpx


def send_load(base_url: str, count: int, rotate_at: int | None, account: str = "north_america") -> dict:
    txns: list[str] = []
    failures: list[str] = []
    rotation_result = None
    started = time.perf_counter()
    with httpx.Client(timeout=20.0) as client:
        for index in range(count):
            txn = f"load-{uuid.uuid4().hex[:12]}"
            txns.append(txn)
            if rotate_at is not None and index == rotate_at:
                rotation_result = client.post(f"{base_url.rstrip('/')}/rotate").json()
            try:
                response = client.post(
                    f"{base_url.rstrip('/')}/deposit",
                    json={"account": account, "amount": 1, "txn": txn},
                )
                if response.status_code != 200 or not response.json().get("committed"):
                    failures.append(txn)
            except httpx.HTTPError as error:
                failures.append(f"{txn}:{error}")
    elapsed = time.perf_counter() - started
    return {
        "sent": count,
        "failed": len(failures),
        "failures": failures,
        "rotation": rotation_result,
        "txns": txns,
        "elapsed_seconds": round(elapsed, 6),
        "throughput_ops_per_second": round(count / max(elapsed, 1e-9), 3),
    }


def verify_exactly_once(node_url: str, txns: list[str]) -> dict:
    with httpx.Client(timeout=10.0) as client:
        applied = client.get(f"{node_url.rstrip('/')}/state/txns").json()["applied_txns"]
    applied_set = set(applied)
    missing = [txn for txn in txns if txn not in applied_set]
    duplicates = [txn for txn in txns if applied.count(txn) > 1]
    extra_unexpected = len(applied_set) - len(applied_set & set(txns))
    return {
        "server_applied_count": len(applied),
        "lost": missing,
        "duplicated": duplicates,
        "unexpected_server_txns": extra_unexpected,
        "exactly_once": not missing and not duplicates,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", required=True, help="rotation controller base URL")
    parser.add_argument("--node", required=True, help="a consensus replica base URL for state verification")
    parser.add_argument("--count", type=int, default=20)
    parser.add_argument("--rotate-at", type=int, default=None)
    parser.add_argument("--json-out", action="store_true")
    args = parser.parse_args()
    load = send_load(args.api, args.count, args.rotate_at)
    verification = verify_exactly_once(args.node, load["txns"])
    payload = {k: v for k, v in load.items() if k != "txns"}
    payload["verification"] = verification
    print(json.dumps(payload, indent=2, sort_keys=True) if args.json_out else json.dumps(payload, sort_keys=True))
    return 0 if verification["exactly_once"] and load["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
