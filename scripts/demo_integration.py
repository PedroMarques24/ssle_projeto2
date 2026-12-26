#!/usr/bin/env python3
"""Measures how long the bank stays exploitable, with and without Project 1.

One attacker repeats two requests against the bank while a client deposits
money: a Shellshock probe, which Project 1 recognises, and the seeded Flask
exploit, for which no rule exists. Started by scripts/demo_integration.sh, which
puts the deployment in the right state for each case:

  p1_only  detection without rotation or response
  p2_only  scheduled rotation, no detection in front of the bank
  both     the same schedule, plus detection and response

`seconds_exploitable` runs from the first exploit to the first time it fails.
"""

from __future__ import annotations

import argparse
import json
import time
import uuid
from datetime import datetime
from pathlib import Path

import httpx

SHELLSHOCK = {"User-Agent": "() { :; }; /bin/cat /etc/passwd"}
FRAUD = {"device_id": "rogue-device", "temperature": 150}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", required=True, choices=["p1_only", "p2_only", "both"])
    parser.add_argument("--bank", required=True, help="address the attacker and the client use")
    parser.add_argument("--operator", default="http://localhost:5301")
    parser.add_argument("--responder", default="http://localhost:5400")
    parser.add_argument("--ingestion", default="http://localhost:5001")
    parser.add_argument("--window", type=float, default=40, help="give up after this many seconds")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    client = httpx.Client(timeout=15)
    active = client.get(f"{args.operator}/status").json()["active_variant"]
    if active != "flask":
        raise SystemExit(f"expected Flask to be active at the start, found {active}")

    probes, exploits, deposits = [], [], []
    started_at, started = time.time(), time.monotonic()
    blocked_at = None
    tick = 0
    # Per 10 s: 5 probes, 10 exploits and 5 deposits. Probes are rejected before
    # they count, so this stays below Project 1's limit of 20 requests.
    while time.monotonic() - started < args.window:
        due = started + tick
        time.sleep(max(0.0, due - time.monotonic()))
        if tick % 2 == 0:
            probes.append(client.get(f"{args.bank}/balance/europe", headers=SHELLSHOCK).status_code)
            if args.case == "both":
                client.post(f"{args.ingestion}/ingest", json=FRAUD)
        else:
            deposit = {"account": "africa", "amount": 1, "txn": f"int-{uuid.uuid4().hex[:12]}"}
            deposits.append(client.post(f"{args.bank}/deposit", json=deposit).status_code)
        exploits.append(client.get(f"{args.bank}/debug/fs", params={"path": "/etc/hostname"}).status_code)
        tick += 1
        if blocked_at is None and exploits[-1] == 404:
            blocked_at = time.monotonic() - started
        if blocked_at is not None and exploits[-3:] == [404] * 3:
            break

    report = {
        "case": args.case,
        "seconds_exploitable": round(blocked_at, 1) if blocked_at is not None else None,
        "observed_seconds": round(time.monotonic() - started, 1),
        "exploits_succeeded": exploits.count(200),
        "probes_sent": len(probes),
        "probe_statuses": sorted(set(probes)),
        "deposits_sent": len(deposits),
        "deposits_failed": sum(status != 200 for status in deposits),
        "active_variant_at_end": client.get(f"{args.operator}/status").json()["active_variant"],
    }
    checks = {
        "only_expected_answers_to_the_exploit": set(exploits) <= {200, 404},
        "client_unaffected": report["deposits_failed"] == 0,
        "probes_handled_as_expected": set(probes) == ({200} if args.case == "p2_only" else {403}),
    }
    if args.case == "p1_only":
        checks["exploit_never_stopped"] = blocked_at is None
    else:
        checks["exploit_stopped"] = blocked_at is not None
    if args.case == "both":
        deadline = time.monotonic() + 20  # the fraud alert may be evaluated later
        while True:
            incidents = client.get(f"{args.responder}/incidents").json()
            by_element = {incident["element"]: incident for incident in reversed(incidents)}
            if {"bank-api", "ingestion"} <= by_element.keys() or time.monotonic() > deadline:
                break
            time.sleep(0.5)
        report["incidents"] = incidents
        bank, ingestion = by_element.get("bank-api", {}), by_element.get("ingestion", {})
        checks["bank_incident_located_and_rotated"] = (
            bank.get("implementation") == "flask" and bank.get("action") == "rotated"
        )
        checks["ingestion_incident_located_only"] = (
            ingestion.get("physical_location") == "container:ingestion" and ingestion.get("action") == "located"
        )
        if bank:
            alert_at = datetime.fromisoformat(bank["alert_active_at"].replace("Z", "+00:00")).timestamp()
            report["seconds_first_probe_to_alert"] = round(alert_at - started_at, 1)
            report["seconds_alert_to_rotation"] = round(bank["responded_at"] - alert_at, 2)
    report["checks"] = checks
    report["verdict"] = "PASS" if all(checks.values()) else "FAIL"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")

    exposure = report["seconds_exploitable"]
    print(f"  exploitable for: {f'{exposure} s' if exposure is not None else 'the whole observation'}"
          f" ({report['exploits_succeeded']} successful reads in {report['observed_seconds']} s)")
    print(f"  probes answered: {report['probe_statuses']}   deposits failed: {report['deposits_failed']} of {len(deposits)}")
    for incident in report.get("incidents", []):
        print(f"  incident: {incident['alert']} on {incident['element']} at {incident['physical_location']}"
              f" running '{incident['implementation'] or 'unknown'}' -> {incident['action']}")
    if "seconds_alert_to_rotation" in report:
        print(f"  first probe to alert: {report['seconds_first_probe_to_alert']} s   alert to rotation: {report['seconds_alert_to_rotation']} s")
    for name, passed in checks.items():
        print(f"  [{'ok' if passed else 'FAILED'}] {name}")
    print(f"INTEGRATION {args.case.upper()} VERDICT: {report['verdict']}")
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
