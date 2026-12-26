#!/usr/bin/env python3
"""MTD demonstration harness (fault #2) against the deployed topology.

Needs deploy/compose.demo.yaml, which enables the seeded defect. Steps:
  1. Static deployment: variant L serves bank-api and the exploit keeps working.
  2. Rotation: the same request is blocked on every variant without the defect,
     and /locate names the active implementation after each swap.
  3. Continuity: concurrent deposits run across rotations with none lost or
     applied twice, and a replay through another variant is applied once.

Usage (topology from deploy/compose.yaml):
  python scripts/demo_mtd.py \
      --controller http://localhost:5300 --variant-l http://localhost:5201 \
      --registry http://localhost:5050 --node http://localhost:5100 \
      [--out docs/report/data/mtd.json]
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from exploit_variant import exploit  # noqa: E402
from load_client import ROTATION_HEADERS, run_load  # noqa: E402


def get(base: str, path: str, params: dict | None = None) -> dict:
    with httpx.Client(timeout=15.0) as client:
        response = client.get(f"{base.rstrip('/')}{path}", params=params)
        return {"status": response.status_code, "body": response.json()}


def post(base: str, path: str, payload: dict | None = None, headers: dict | None = None) -> dict:
    with httpx.Client(timeout=15.0) as client:
        response = client.post(f"{base.rstrip('/')}{path}", json=payload or {}, headers=headers)
        return {"status": response.status_code, "body": response.json()}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--controller", required=True)
    parser.add_argument("--variant-l", required=True)
    parser.add_argument("--registry", required=True)
    parser.add_argument("--node", required=True)
    parser.add_argument("--out", default="")
    parser.add_argument("--load-count", type=int, default=60)
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()

    def attack() -> dict:
        response = get(args.controller, "/debug/fs", {"path": "/etc/hostname"})
        active = get(args.controller, "/status")["body"]["active_variant"]
        located = get(args.registry, "/locate", {"name": "bank-api"})["body"]
        return {
            "active_variant": active,
            "status": response["status"],
            "exploited": response["status"] == 200,
            "registry_implementation": located["implementation"],
            "registry_endpoint": located["endpoint"],
        }

    def rotate() -> dict:
        return post(args.controller, "/rotate", headers=ROTATION_HEADERS)["body"]

    report: dict = {
        "mechanism": "mtd-diversification",
        "seeded_defect": "variant-L debug file read (disclosed stand-in for an implementation-specific CVE)",
        "exploit_direct_variant_l": exploit(args.variant_l, "/etc/hostname")["exploited"],
    }

    # Static deployment: the vulnerable variant serves the stable name.
    variants = get(args.controller, "/status")["body"]["variants"]
    for _ in variants:
        if get(args.controller, "/status")["body"]["active_variant"] == "flask":
            break
        rotate()
    report["attack_static_deployment"] = [attack(), attack()]

    # One rotation at a time through every other variant and back.
    report["attack_after_each_rotation"] = []
    for _ in variants:
        rotation = rotate()
        report["attack_after_each_rotation"].append({"rotation": rotation, **attack()})

    # Concurrent load across rotations, then a replay through another variant.
    report["continuity"] = run_load(args.controller, args.node, args.load_count, args.workers, rotations=len(variants))
    txn = f"replay-{uuid.uuid4().hex[:12]}"
    operation = {"account": "africa", "amount": 5, "txn": txn}
    before = get(args.controller, "/balance/africa")["body"]["balance"]
    first = post(args.controller, "/deposit", operation)
    rotate()
    second = post(args.controller, "/deposit", operation)
    credited = get(args.controller, "/balance/africa")["body"]["balance"] - before
    report["replay_across_rotation"] = {"statuses": [first["status"], second["status"]], "amount": 5, "credited": credited}

    steps = report["attack_after_each_rotation"]
    load = report["continuity"]
    report["checks"] = checks = {
        "exploit_works_while_static": all(a["exploited"] and a["active_variant"] == "flask" for a in report["attack_static_deployment"]),
        "exploit_blocked_on_every_other_variant": all(s["status"] == 404 for s in steps if s["active_variant"] != "flask"),
        "every_variant_was_active": {s["active_variant"] for s in steps} == {v["name"] for v in variants},
        "every_rotation_succeeded": all(r["rotated"] for r in [s["rotation"] for s in steps] + load["rotations"]),
        "registry_tracks_active_variant": all(s["registry_implementation"] == s["active_variant"] for s in steps),
        "no_failed_requests": load["failed"] == 0,
        "exactly_once_across_rotations": load["exactly_once"],
        "rotated_with_requests_in_flight": any(r.get("inflight_at_start", 0) > 0 for r in load["rotations"]),
        "in_flight_requests_drained": all(r.get("drained") for r in load["rotations"]),
        "replay_applied_once": credited == 5,
    }
    report["verdict"] = "PASS" if all(checks.values()) else "FAIL"

    rendered = json.dumps(report, indent=2, sort_keys=True)
    print(rendered)
    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(rendered + "\n")

    print("MTD DEMO VERDICT:", report["verdict"])
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
