#!/usr/bin/env python3
"""BFT demonstration and measurement harness (fault #1).

Runs entirely in-process over the same PBFT engine used by the deployed
replicas. Produces the evidence used by the report and demo video:

  1. Vulnerable baseline: two nodes apply conflicting operations for one
     transaction ID and their ledgers diverge (the untolerated fault).
  2. PBFT tolerance: with one Byzantine (lying) replica among four, the
     quorum commits the correct operation; correct replicas agree.
  3. Silent backup: commit still completes.
  4. Equivocating primary: progress stalls (fixed-view liveness limitation)
     while safety is preserved.
  5. Replay: the transaction is applied exactly once.
  6. Measurements: commit latency and message counts.

Usage: python scripts/demo_bft.py [--out docs/report/data/bft.json]
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ssle2.cluster_sim import Cluster  # noqa: E402


def measure(cluster: Cluster, count: int) -> dict:
    latencies = []
    messages_before = cluster.messages()
    for _ in range(count):
        txn = f"bench-{uuid.uuid4().hex[:10]}"
        started = time.perf_counter()
        outcome = cluster.submit({"op": "deposit", "account": "asia", "amount": 1}, txn)
        latencies.append(time.perf_counter() - started)
        assert outcome["matching_quorum"], "benchmark commit failed"
    return {
        "operations": count,
        "latency_mean_seconds": round(statistics.fmean(latencies), 6),
        "latency_max_seconds": round(max(latencies), 6),
        "messages_total": cluster.messages() - messages_before,
        "messages_per_operation": round((cluster.messages() - messages_before) / max(count, 1), 2),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="")
    parser.add_argument("--bench-ops", type=int, default=25)
    args = parser.parse_args()

    report: dict = {"provenance": "in-process simulation (no network, no containers)", "mechanism": "byzantine-fault-tolerance", "n": 4, "f": 1, "protocol": "fixed-view PBFT normal case"}

    # 1. Untolerated baseline.
    baseline = Cluster(mode="vulnerable")
    baseline.vulnerable_apply("node-0", {"op": "transfer", "source": "europe", "destination": "asia", "amount": 30}, "t-eq")
    baseline.vulnerable_apply("node-1", {"op": "deposit", "account": "europe", "amount": 999}, "t-eq")
    digests = baseline.digests()
    report["baseline"] = {
        "description": "conflicting operations for one txn ID applied locally without consensus",
        "diverged": digests["node-0"] != digests["node-1"],
        "digests": digests,
    }

    # 2. Tolerance with a lying replica.
    lying = Cluster(byzantine={"node-3": "lie"})
    txn = "t-lie"
    outcome = lying.submit({"op": "transfer", "source": "europe", "destination": "asia", "amount": 30}, txn)
    correct = lying.correct_nodes()
    report["byzantine_lying_replica"] = {
        "committed": outcome["matching_quorum"],
        "result": outcome["result"],
        "correct_replicas_agree": len({lying.digests()[node] for node in correct}) == 1,
        "byzantine_replica_diverged": lying.digests()["node-3"] not in {lying.digests()[node] for node in correct},
        "balances_correct_replicas": {
            node: {
                "europe": lying.ledgers[node].balance("europe"),
                "asia": lying.ledgers[node].balance("asia"),
            }
            for node in correct
        },
    }

    # 3. Silent backup.
    silent = Cluster(byzantine={"node-2": "silent"})
    silent_outcome = silent.submit({"op": "withdraw", "account": "asia", "amount": 10}, "t-silent")
    report["silent_backup"] = {
        "committed": silent_outcome["matching_quorum"],
        "correct_replicas_agree": len({silent.digests()[node] for node in silent.correct_nodes()}) == 1,
    }

    # 4. Equivocating primary: fixed-view limitation.
    equiv = Cluster(byzantine={"node-0": "equivocate"}, primary_id="node-0")
    equiv_outcome = equiv.submit({"op": "transfer", "source": "europe", "destination": "asia", "amount": 30}, "t-eq2")
    report["equivocating_primary"] = {
        "committed": equiv_outcome["matching_quorum"],
        "safety_preserved": len(set(equiv.digests().values())) == 1,
        "limitation": "fixed view: no view change; progress halts until operator reconfiguration",
    }

    # 5. Replay.
    replay = Cluster()
    replay.submit({"op": "deposit", "account": "africa", "amount": 5}, "t-replay")
    replay.submit({"op": "deposit", "account": "africa", "amount": 5}, "t-replay")
    report["replay"] = {
        "applied_txn_count": len(replay.ledgers["node-0"].applied),
        "balance_africa": replay.ledgers["node-0"].balance("africa"),
    }

    # 6. Measurements.
    bench = Cluster(byzantine={"node-3": "lie"})
    bench.submit({"op": "deposit", "account": "europe", "amount": 1}, "warmup")
    report["measurements"] = measure(bench, args.bench_ops)

    # 7. Protocol cost as the cluster grows (all replicas honest).
    report["replica_scaling"] = {}
    for f in (1, 2, 3):
        nodes = [f"node-{index}" for index in range(3 * f + 1)]
        report["replica_scaling"][f"n_{len(nodes)}"] = {"f": f, **measure(Cluster(node_ids=nodes, f=f), args.bench_ops)}

    rendered = json.dumps(report, indent=2, sort_keys=True)
    print(rendered)
    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(rendered + "\n")
    failures = [
        check for check in (
            report["baseline"]["diverged"],
            report["byzantine_lying_replica"]["committed"],
            report["byzantine_lying_replica"]["correct_replicas_agree"],
            report["byzantine_lying_replica"]["byzantine_replica_diverged"],
            report["silent_backup"]["committed"],
            not report["equivocating_primary"]["committed"],
            report["equivocating_primary"]["safety_preserved"],
            report["replay"]["applied_txn_count"] == 1,
        ) if not check
    ]
    print("BFT DEMO VERDICT:", "PASS" if not failures else "FAIL")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
