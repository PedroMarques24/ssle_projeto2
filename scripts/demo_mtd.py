#!/usr/bin/env python3
"""MTD demonstration harness (fault #2) against the deployed topology.

Narrative (mirrors the PDF's demo beats):
  1. Threat: an attacker exploits an implementation-specific defect.
  2. Exploitation succeeds against variant L directly (static deployment).
  3. Under rotation the attack fails whenever a non-vulnerable variant is
     active through the stable bank-api name.
  4. Continuity: a tagged load client runs across a rotation with zero lost
     or duplicated transactions (exactly-once via txn IDs).
  5. Registry evidence: /locate reports the active implementation before and
     after rotation (incident-source identification on a moving target).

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
from load_client import send_load, verify_exactly_once  # noqa: E402


def get(base: str, path: str, params: dict | None = None) -> dict:
    with httpx.Client(timeout=15.0) as client:
        response = client.get(f"{base.rstrip('/')}{path}", params=params)
        return {"status": response.status_code, "body": response.json()}


def post(base: str, path: str, payload: dict | None = None) -> dict:
    with httpx.Client(timeout=15.0) as client:
        response = client.post(f"{base.rstrip('/')}{path}", json=payload or {})
        return {"status": response.status_code, "body": response.json()}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--controller", required=True)
    parser.add_argument("--variant-l", required=True)
    parser.add_argument("--registry", required=True)
    parser.add_argument("--node", required=True)
    parser.add_argument("--out", default="")
    parser.add_argument("--load-count", type=int, default=12)
    args = parser.parse_args()

    report: dict = {"mechanism": "mtd-diversification", "seeded_defect": "variant-L debug file read (disclosed stand-in for an implementation-specific CVE)"}

    # 1-2. Exploitation against the vulnerable implementation directly.
    direct = exploit(args.variant_l, "/etc/hostname")
    report["exploit_static_deployment"] = {"target": "variant-l", "exploited": direct["exploited"]}

    # 3. Attack through the stable name, before rotation.
    before = get(args.controller, "/debug/fs", {"path": "/etc/hostname"})
    report["attack_before_rotation"] = {"status": before["status"], "exploited": before["status"] == 200}

    rotation = post(args.controller, "/rotate")
    after = get(args.controller, "/debug/fs", {"path": "/etc/hostname"})
    status = get(args.controller, "/status")["body"]
    report["rotation"] = rotation["body"]
    report["attack_after_rotation"] = {"status": after["status"], "exploited": after["status"] == 200,
                                       "active_variant": status.get("active_variant")}

    # 4. Exactly-once continuity across a mid-load rotation.
    load = send_load(args.controller, args.load_count, rotate_at=args.load_count // 2)
    verification = verify_exactly_once(args.node, load["txns"])
    report["continuity"] = {
        "sent": load["sent"],
        "failed": load["failed"],
        "throughput_ops_per_second": load["throughput_ops_per_second"],
        "exactly_once": verification["exactly_once"],
        "lost": verification["lost"],
        "duplicated": verification["duplicated"],
        "rotation_downtime_seconds": rotation["body"].get("downtime_seconds"),
    }

    # 5. Registry identification of the active implementation.
    located = get(args.registry, "/locate", {"name": "bank-api"})["body"]
    report["registry"] = {
        "active_implementation": located.get("implementation"),
        "endpoint": located.get("endpoint"),
        "physical_location": located.get("physical_location"),
        "logical_location": located.get("logical_location"),
    }

    rendered = json.dumps(report, indent=2, sort_keys=True)
    print(rendered)
    if args.out:
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(rendered + "\n")

    checks = [
        direct["exploited"],
        before["status"] == 404,
        rotation["body"].get("rotated") is True,
        after["status"] == 200,  # the vulnerable variant is reachable only while active
        verification["exactly_once"],
        load["failed"] == 0,
    ]
    print("MTD DEMO VERDICT:", "PASS" if all(checks) else "FAIL")
    return 0 if all(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
