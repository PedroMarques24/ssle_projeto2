#!/usr/bin/env python3
"""Scalability evaluation harness.

Measures (against the deployed topology):
  * registry lookup latency as the registered fleet grows (dummy
    elements added on top of the real ones; sizes are counted, not assumed), demonstrating scalable element
    identification and incident-source location;
  * banking operation latency and throughput through the rotation
    controller for 1 to 8 concurrent clients (client-visible cost of consensus
    + MTD fronting).

Usage:
  python scripts/eval_scalability.py --registry http://localhost:5050 \
      --api http://localhost:5300 --node http://localhost:5100 \
      [--out docs/report/data/scalability.json] [--ops 30]
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
import uuid
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))

from load_client import run_load  # noqa: E402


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
        for batch in (0, 10, 40, 150):
            for _ in range(batch):
                registered += 1
                register_dummy(client, registry, f"eval-node-{registered}-{uuid.uuid4().hex[:6]}")
            fleet = len(client.get(f"{registry.rstrip('/')}/services").json())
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
            results[f"fleet_{fleet}"] = {
                "lookup_locate_mean_ms": round(statistics.fmean(locate_samples) * 1000, 3),
                "list_services_mean_ms": round(statistics.fmean(services_samples) * 1000, 3),
            }
        # Cleanup evaluation elements so later runs start from real state.
        listed = client.get(f"{registry.rstrip('/')}/services").json()
        for entry in listed:
            if entry["name"].startswith("eval-node-"):
                client.delete(f"{registry.rstrip('/')}/unregister/{entry['name']}")
    return results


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
        "banking_api_by_client_concurrency": {
            f"workers_{workers}": run_load(args.api, args.node, args.ops, workers, account="south_america")
            for workers in (1, 2, 4, 8)
        },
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
    loads = report["banking_api_by_client_concurrency"].values()
    return 0 if all(load["exactly_once"] and not load["failed"] for load in loads) else 1


if __name__ == "__main__":
    raise SystemExit(main())
