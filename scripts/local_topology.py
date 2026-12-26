#!/usr/bin/env python3
"""Run the MTD and scalability harnesses against a live local topology.

Starts the same service set as deploy/compose.yaml (registry, four PBFT
replicas across zones with the Byzantine-flagged node-3, variants P/L and the
rotation controller) as local processes, executes:

  scripts/demo_mtd.py        (fault #2 demonstration + measurements)
  scripts/eval_scalability.py (registry scaling + API latency/throughput)

and writes results under logs/local-topology/ (local processes, not container
evidence). Usage:

  python scripts/local_topology.py [--skip-mtd] [--skip-eval] [--out-dir DIR]
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "src"))

import conftest  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-mtd", action="store_true")
    parser.add_argument("--skip-eval", action="store_true")
    parser.add_argument("--out-dir", type=Path, default=REPO / "logs" / "local-topology")
    args = parser.parse_args()

    nodes = conftest.build_topology()
    results = {}
    try:
        if not args.skip_mtd:
            command = [
                sys.executable, str(REPO / "scripts" / "demo_mtd.py"),
                "--controller", nodes["rotation"].url,
                "--variant-l", nodes["variant-l"].url,
                "--registry", nodes["registry"].url,
                "--node", nodes["node-0"].url,
                "--out", str(args.out_dir / "mtd.json"),
                "--load-count", "12",
            ]
            completed = subprocess.run(command, cwd=REPO, capture_output=True, text=True)
            results["mtd_exit"] = completed.returncode
            print(completed.stdout[-2500:])
            if completed.returncode != 0:
                print(completed.stderr[-2500:], file=sys.stderr)
        if not args.skip_eval:
            command = [
                sys.executable, str(REPO / "scripts" / "eval_scalability.py"),
                "--registry", nodes["registry"].url,
                "--api", nodes["rotation"].url,
                "--node", nodes["node-0"].url,
                "--out", str(args.out_dir / "scalability.json"),
                "--ops", "25",
            ]
            completed = subprocess.run(command, cwd=REPO, capture_output=True, text=True)
            results["scalability_exit"] = completed.returncode
            print(completed.stdout[-2000:])
            if completed.returncode != 0:
                print(completed.stderr[-2000:], file=sys.stderr)
    finally:
        for node in nodes.values():
            node.stop()
    print("HARNESSES:", results)
    return 0 if all(code == 0 for code in results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
