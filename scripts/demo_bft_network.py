#!/usr/bin/env python3
"""BFT demonstration against the deployed replicas (fault #1), over HTTP.

demo_bft.py simulates the cluster in one process; this harness talks to the
real containers started with deploy/compose.demo.yaml. Each scenario expects
the matching replica configuration (see scripts/demo_full.sh):

  baseline      DEMO_CONSENSUS_MODE=vulnerable   conflicting orders diverge
  lie           DEMO_NODE3_MODE=lie              same attack, no divergence
  silent        DEMO_NODE3_MODE=silent           commits without one replica
  equivocate    DEMO_NODE0_MODE=equivocate       primary stalls, ledgers intact
  honest        no Byzantine replica             recovery and reference cost

Usage: python scripts/demo_bft_network.py --scenario lie [--out FILE]
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import time
import uuid
from pathlib import Path

import httpx

DEFAULT_NODES = ",".join(f"http://localhost:{port}" for port in range(5100, 5104))
TRANSFER = {"op": "transfer", "source": "europe", "destination": "asia", "amount": 30}
FORGED = {"op": "deposit", "account": "europe", "amount": 999}


class Deployment:
    def __init__(self, nodes: list[str], controller: str) -> None:
        self.nodes = {f"node-{index}": url.rstrip("/") for index, url in enumerate(nodes)}
        self.controller = controller.rstrip("/")
        self.client = httpx.Client(timeout=30.0)

    def ledgers(self) -> dict[str, dict]:
        result = {}
        for node, url in self.nodes.items():
            summary = self.client.get(f"{url}/state/summary").json()
            result[node] = {
                "digest": summary["digest"],
                "applied": summary["applied_txn_count"],
                "europe": summary["accounts"]["europe"],
                "asia": summary["accounts"]["asia"],
            }
        return result

    def settled_ledgers(self, correct: list[str], applied: int) -> dict[str, dict]:
        """A client returns after f+1 replies; give the last replicas time to apply."""
        deadline = time.monotonic() + 5
        while True:
            ledgers = self.ledgers()
            if all(ledgers[node]["applied"] == applied for node in correct) or time.monotonic() > deadline:
                return ledgers
            time.sleep(0.1)

    def order(self, node: str, op: dict, txn: str) -> int:
        """Send an order straight to one replica, as a malicious proposer would."""
        return self.client.post(f"{self.nodes[node]}/consensus/request", json={"op": op, "txn": txn}).status_code

    def deposit(self, amount: int = 1) -> int:
        payload = {"account": "africa", "amount": amount, "txn": f"net-{uuid.uuid4().hex[:12]}"}
        return self.client.post(f"{self.controller}/deposit", json=payload).status_code

    def messages(self) -> int:
        total = 0.0
        for url in self.nodes.values():
            metrics = self.client.get(f"{url}/metrics").text
            total += sum(float(v) for v in re.findall(r"^consensus_messages_total\{[^}]*\} (\S+)$", metrics, re.M))
        return int(total)


def agree(ledgers: dict[str, dict], nodes: list[str]) -> bool:
    return len({ledgers[node]["digest"] for node in nodes}) == 1


def conflicting_orders(deployment: Deployment) -> dict:
    """The attack: one transaction ID, a different order for each of two replicas."""
    txn = f"attack-{uuid.uuid4().hex[:12]}"
    return {"node-0": deployment.order("node-0", TRANSFER, txn), "node-1": deployment.order("node-1", FORGED, txn)}


def baseline(deployment: Deployment, ops: int) -> tuple[dict, dict]:
    statuses = conflicting_orders(deployment)
    ledgers = deployment.ledgers()
    return {"order_statuses": statuses, "ledgers": ledgers}, {
        "both_orders_accepted": set(statuses.values()) == {200},
        "ledgers_diverged": not agree(ledgers, ["node-0", "node-1"]),
    }


def tolerated(deployment: Deployment, ops: int, faulty: str | None) -> tuple[dict, dict]:
    correct = [node for node in deployment.nodes if node != faulty]
    statuses = conflicting_orders(deployment)
    deployment.settled_ledgers(correct, 1)
    messages_before = deployment.messages()
    latencies = []
    results = []
    for _ in range(ops):
        started = time.perf_counter()
        results.append(deployment.deposit())
        latencies.append(time.perf_counter() - started)
    ledgers = deployment.settled_ledgers(correct, ops + 1)
    latencies.sort()
    evidence = {
        "faulty_replica": faulty,
        "order_statuses": statuses,
        "ledgers": ledgers,
        "operations": ops,
        "latency_mean_ms": round(statistics.fmean(latencies) * 1000, 3),
        "latency_p95_ms": round(latencies[int(0.95 * (ops - 1))] * 1000, 3),
        "messages_per_operation": round((deployment.messages() - messages_before) / ops, 2),
    }
    return evidence, {
        "conflicting_order_refused": statuses == {"node-0": 200, "node-1": 409},
        "every_operation_committed": results == [200] * ops,
        "correct_replicas_agree": agree(ledgers, correct),
        "correct_replicas_applied_everything": all(ledgers[node]["applied"] == ops + 1 for node in correct),
        "transfer_applied_as_ordered": all((ledgers[n]["europe"], ledgers[n]["asia"]) == (70, 130) for n in correct),
    }


def lie(deployment: Deployment, ops: int) -> tuple[dict, dict]:
    evidence, checks = tolerated(deployment, ops, "node-3")
    ledgers = evidence["ledgers"]
    checks["lying_replica_diverged"] = ledgers["node-3"]["digest"] != ledgers["node-0"]["digest"]
    return evidence, checks


def silent(deployment: Deployment, ops: int) -> tuple[dict, dict]:
    evidence, checks = tolerated(deployment, ops, "node-3")
    evidence["note"] = "messages_per_operation includes those the silent replica composed but never sent"
    return evidence, checks


def honest(deployment: Deployment, ops: int) -> tuple[dict, dict]:
    return tolerated(deployment, ops, None)


def equivocate(deployment: Deployment, ops: int) -> tuple[dict, dict]:
    status = deployment.deposit(11)
    ledgers = deployment.ledgers()
    return {"faulty_replica": "node-0 (primary)", "deposit_status": status, "ledgers": ledgers}, {
        "progress_halted": status == 503 and all(ledger["applied"] == 0 for ledger in ledgers.values()),
        "ledgers_intact": agree(ledgers, list(ledgers)),
    }


SCENARIOS = {"baseline": baseline, "lie": lie, "silent": silent, "equivocate": equivocate, "honest": honest}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", required=True, choices=SCENARIOS)
    parser.add_argument("--nodes", default=DEFAULT_NODES, help="replica URLs, node-0 first")
    parser.add_argument("--controller", default="http://localhost:5300")
    parser.add_argument("--ops", type=int, default=25)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    deployment = Deployment(args.nodes.split(","), args.controller)
    if any(ledger["applied"] for ledger in deployment.ledgers().values()):
        raise SystemExit("replicas already hold transactions; recreate them before running a scenario")
    evidence, checks = SCENARIOS[args.scenario](deployment, args.ops)
    report = {
        "mechanism": "byzantine-fault-tolerance",
        "scenario": args.scenario,
        **evidence,
        "checks": checks,
        "verdict": "PASS" if all(checks.values()) else "FAIL",
    }
    rendered = json.dumps(report, indent=2, sort_keys=True)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(rendered + "\n")

    for node, ledger in evidence["ledgers"].items():
        print(f"  {node}: digest {ledger['digest'][:16]}  europe={ledger['europe']}  applied={ledger['applied']}")
    for key in ("order_statuses", "deposit_status", "latency_mean_ms", "latency_p95_ms", "messages_per_operation"):
        if key in evidence:
            print(f"  {key}: {evidence[key]}")
    for name, passed in checks.items():
        print(f"  [{'ok' if passed else 'FAILED'}] {name}")
    print(f"BFT NETWORK {args.scenario.upper()} VERDICT: {report['verdict']}")
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
