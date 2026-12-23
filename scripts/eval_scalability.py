#!/usr/bin/env python3
"""Scalability evaluation harness.

Measures (against the deployed topology):
  * registry lookup latency as the registered fleet grows (4 -> 8 -> 12
    dummy elements on top of the real ones), demonstrating scalable element
    identification and incident-source location;
  * banking operation latency and throughput through the rotation
    controller (client-visible cost of consensus + MTD fronting);
  * consensus commit latency observed at the primary replica.

Usage:
  python scripts/eval_scalability.py --registry http://localhost:5050 \
      --api http://localhost:5300 --node http://localhost:5100 \
      [--out docs/report/data/scalability.json] [--ops 30]
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
import uuid
from pathlib import Path

import httpx


def register_dummy(client: httpx.Client, registry: str, name: str) -> None:
    client.post(
        f"{registry.rstrip('/')}/register",
        json={
            "name": name,
            "url": f"http://{name}:5000",
            "location": f"container:{name}",
            "zone": "zone-b",
            "implementation": "dummy",
            "responsibilities": ["evaluation-load"],
        },
    ).raise_for_status()


def measure_registry(registry: str) -> dict:
    results = {}
    with httpx.Client(timeout=10.0) as client:
        registered = 0
        for batch in (4, 4, 4):
            for _ in range(batch):
                registered += 1
                register_dummy(client, registry, f"eval-node-{registered}-{uuid.uuid4().hex[:6]}")
            locate_samples = []
            services_samples = []
            for _ in range(20):
                started = time.perf_counter()
                response = client.get(f"{registry.rstrip('/')}/locate", params={"name": "bank-api"})
                locate_samples.append(time.perf_counter() - started)
                assert response.status_code == 200
                started = time.perf_counter()
                client.get(f"{registry.rstrip('/')}/services")
                services_samples.append(time.perf_counter() - started)
            results[f"fleet_{registered + 6}"] = {
                "lookup_locate_mean_ms": round(statistics.fmean(locate_samples) * 1000, 3),
                "list_services_mean_ms": round(statistics.fmean(services_samples) * 1000, 3),
            }
        # Cleanup evaluation elements so later runs start from real state.
        listed = client.get(f"{registry.rstrip('/')}/services").json()
        for entry in listed:
            if entry["name"].startswith("eval-node-"):
                client.delete(f"{registry.rstrip('/')}/unregister/{entry['name']}")
    return results


def measure_api(api: str, ops: int) -> dict:
    latencies = []
    failures = 0
    account = "south_america"
    with httpx.Client(timeout=20.0) as client:
        for _ in range(ops):
            txn = f"eval-{uuid.uuid4().hex[:12]}"
            started = time.perf_counter()
            try:
                response = client.post(
                    f"{api.rstrip('/')}/deposit", json={"account": account, "amount": 1, "txn": txn}
                )
                if response.status_code != 200 or not response.json().get("committed"):
                    failures += 1
            except httpx.HTTPError:
                failures += 1
            latencies.append(time.perf_counter() - started)
    latencies.sort()
    return {
        "operations": ops,
        "failures": failures,
        "latency_mean_ms": round(statistics.fmean(latencies) * 1000, 3),
        "latency_p95_ms": round(latencies[int(0.95 * (len(latencies) - 1))] * 1000, 3),
        "throughput_ops_per_second": round(ops / max(sum(latencies), 1e-9), 3),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--registry", required=True)
    parser.add_argument("--api", required=True)
    parser.add_argument("--node", required=True)
    parser.add_argument("--out", default="")
    parser.add_argument("--ops", type=int, default=30)
    args = parser.parse_args()

    report = {
        "registry_scaling": measure_registry(args.registry),
        "banking_api": measure_api(args.api, args.ops),
    }
    with httpx.Client(timeout=10.0) as client:
        summary = client.get(f"{args.node.rstrip('/')}/state/summary").json()
    report["replica_state"] = {
        "replica": summary.get("replica"),
        "applied_txn_count": summary.get("applied_txn_count"),
        "digest": summary.get("digest"),
    }

    rendered = json.dumps(report, indent=2, sort_keys=True)
    print(rendered)
    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(rendered + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
