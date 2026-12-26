#!/usr/bin/env python3

"""Tagged load client used to verify rotation continuity (exactly-once).

Workers send deposits of 1 concurrently while rotations are triggered at even
intervals, so requests are in flight when variants are swapped. Exactly-once
is checked two ways: every transaction ID is in the replica's log (nothing
lost), and the balance grew by exactly the number of deposits (nothing applied
twice).
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import time
import uuid

import httpx

ROTATION_HEADERS = {"X-Rotation-Token": os.environ.get("ROTATION_TOKEN", "demo-rotation-token")}


def balance_of(client: httpx.Client, base_url: str, account: str) -> int:
    response = client.get(f"{base_url}/balance/{account}")
    response.raise_for_status()
    return response.json()["balance"]


def run_load(
    base_url: str, node_url: str, count: int, workers: int = 1, rotations: int = 0, account: str = "north_america"
) -> dict:
    base_url, node_url = base_url.rstrip("/"), node_url.rstrip("/")
    txns = [f"load-{uuid.uuid4().hex[:12]}" for _ in range(count)]
    rotation_results = []
    failures = []
    latencies = []

    with httpx.Client(timeout=30.0, limits=httpx.Limits(max_connections=None)) as client:
        def deposit(txn: str) -> tuple[str, bool, float]:
            begun = time.perf_counter()
            try:
                response = client.post(f"{base_url}/deposit", json={"account": account, "amount": 1, "txn": txn})
                committed = response.status_code == 200 and bool(response.json().get("committed"))
            except httpx.HTTPError:
                committed = False
            return txn, committed, time.perf_counter() - begun

        balance_before = balance_of(client, base_url, account)
        rotate_after = {count * (step + 1) // (rotations + 1) for step in range(rotations)}
        started = time.perf_counter()
        with concurrent.futures.ThreadPoolExecutor(workers) as pool:
            pending = [pool.submit(deposit, txn) for txn in txns]
            for done, future in enumerate(concurrent.futures.as_completed(pending), start=1):
                txn, committed, latency = future.result()
                latencies.append(latency)
                if not committed:
                    failures.append(txn)
                if done in rotate_after:
                    rotation_results.append(client.post(f"{base_url}/rotate", headers=ROTATION_HEADERS).json())
        elapsed = time.perf_counter() - started
        credited = balance_of(client, base_url, account) - balance_before
        applied = set(client.get(f"{node_url}/state/txns").json()["applied_txns"])

    lost = [txn for txn in txns if txn not in applied]
    latencies.sort()
    return {
        "sent": count,
        "workers": workers,
        "failed": len(failures),
        "lost": lost,
        "balance_credited": credited,
        "exactly_once": not lost and credited == count,
        "rotations": rotation_results,
        "elapsed_seconds": round(elapsed, 3),
        "throughput_ops_per_second": round(count / elapsed, 3),
        "latency_mean_ms": round(sum(latencies) / count * 1000, 3),
        "latency_p95_ms": round(latencies[int(0.95 * (count - 1))] * 1000, 3),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", required=True, help="rotation controller base URL")
    parser.add_argument("--node", required=True, help="a correct replica base URL for state verification")
    parser.add_argument("--count", type=int, default=60)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--rotations", type=int, default=3)
    args = parser.parse_args()
    result = run_load(args.api, args.node, args.count, args.workers, args.rotations)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["exactly_once"] and not result["failed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
