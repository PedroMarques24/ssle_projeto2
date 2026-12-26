"""End-to-end scenario tests against the live local topology."""

from __future__ import annotations

import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from load_client import ROTATION_HEADERS, run_load  # noqa: E402


def _post(url: str, path: str, payload: dict, headers: dict | None = None) -> httpx.Response:
    with httpx.Client(timeout=15.0) as client:
        return client.post(f"{url}{path}", json=payload, headers=headers)


def _get(url: str, path: str, params: dict | None = None) -> httpx.Response:
    with httpx.Client(timeout=15.0) as client:
        return client.get(f"{url}{path}", params=params)


def test_every_element_is_registered_with_its_identity_before_any_rotation(topology):
    expected = {
        "bank-api": "fastapi",
        "bank-api-variant-p": "fastapi",
        "bank-api-variant-l": "flask",
        **{f"consensus-node-{index}": "pbft-replica" for index in range(4)},
    }
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        services = _get(topology["registry"].url, "/services").json()
        registered = {entry["name"]: entry["implementation"] for entry in services}
        if expected.items() <= registered.items():
            break
        time.sleep(0.2)
    assert expected.items() <= registered.items()
    located = _get(topology["registry"].url, "/locate", params={"name": "bank-api-variant-l"}).json()
    assert located["physical_location"] == "container:variant-l"
    assert located["logical_location"] == "zone-c"


def test_banking_roundtrip_through_rotation_controller(topology):
    controller = topology["rotation"]
    txn = f"e2e-{uuid.uuid4().hex[:10]}"
    response = _post(controller.url, "/deposit", {"account": "europe", "amount": 7, "txn": txn})
    assert response.status_code == 200
    assert response.json()["committed"] is True
    balance = _get(controller.url, "/balance/europe")
    assert balance.status_code == 200
    assert balance.json()["balance"] >= 107


def test_consensus_rejects_rule_violations_with_quorum(topology):
    controller = topology["rotation"]
    txn = f"neg-{uuid.uuid4().hex[:10]}"
    response = _post(controller.url, "/withdraw", {"account": "asia", "amount": 10_000, "txn": txn})
    assert response.status_code == 200
    body = response.json()
    assert body["committed"] is True
    assert body["rejected"]


def test_ledger_state_is_shared_across_variants(topology):
    """Variant P and variant L must serve the same authoritative PBFT ledger."""
    txn = f"shared-{uuid.uuid4().hex[:10]}"
    assert _post(topology["variant-p"].url, "/deposit", {"account": "africa", "amount": 3, "txn": txn}).status_code == 200
    via_flask = _get(topology["variant-l"].url, "/balance/africa")
    assert via_flask.status_code == 200
    assert via_flask.json()["balance"] >= 103


def test_correct_replicas_agree_despite_byzantine_node(topology):
    digests = {}
    for index in range(4):
        response = _get(topology[f"node-{index}"].url, "/state/summary")
        digests[f"node-{index}"] = response.json()["digest"]
    correct = [digests[f"node-{i}"] for i in range(3)]
    assert len(set(correct)) == 1
    assert digests["node-3"] != correct[0]  # the flagged Byzantine replica diverged


def test_seeded_exploit_succeeds_only_against_variant_l(topology):
    variant_l = topology["variant-l"]
    controller = topology["rotation"]
    params = {"path": "/etc/hostname"}

    direct = _get(variant_l.url, "/debug/fs", params=params)
    assert direct.status_code == 200
    assert direct.json()["content"].strip() != ""

    before_rotation = _get(controller.url, "/debug/fs", params=params)
    assert before_rotation.status_code == 404  # active variant P lacks the defect

    rotation = _post(controller.url, "/rotate", {}, ROTATION_HEADERS)
    assert rotation.status_code == 200
    assert rotation.json()["rotated"] is True
    assert rotation.json()["to"] == "flask"

    after_rotation = _get(controller.url, "/debug/fs", params=params)
    assert after_rotation.status_code == 200  # attack reaches variant L through the stable name

    second = _post(controller.url, "/rotate", {}, ROTATION_HEADERS)
    assert second.json()["rotated"] is True
    assert second.json()["to"] == "fastapi"
    final = _get(controller.url, "/debug/fs", params=params)
    assert final.status_code == 404  # rotation removes the exploitable variant again


def test_concurrent_load_across_rotations_is_applied_exactly_once(topology):
    result = run_load(topology["rotation"].url, topology["node-0"].url, count=40, workers=6, rotations=2)
    assert result["failed"] == 0
    assert result["lost"] == []
    assert result["balance_credited"] == 40
    assert all(rotation["rotated"] and rotation["drained"] for rotation in result["rotations"])
    assert any(rotation["inflight_at_start"] > 0 for rotation in result["rotations"])
    digests = set()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        digests = {_get(topology[f"node-{index}"].url, "/state/summary").json()["digest"] for index in range(3)}
        if len(digests) == 1:
            break
        time.sleep(0.1)
    assert len(digests) == 1


def test_seeded_defect_is_absent_unless_enabled():
    probe = "from ssle2.variant_flask import app; print(app.test_client().get('/debug/fs?path=/etc/hostname').status_code)"
    for setting, expected in ((None, "404"), ("1", "200")):
        env = {key: value for key, value in os.environ.items() if key != "SEEDED_DEFECT"}
        if setting:
            env["SEEDED_DEFECT"] = setting
        result = subprocess.run([sys.executable, "-c", probe], env=env, capture_output=True, text=True, check=True)
        assert result.stdout.strip() == expected


def test_tolerance_events_are_observable_in_project1_style(topology):
    """Tolerance events must surface as metrics, Project #1-style."""
    byzantine_metrics = _get(topology["node-3"].url, "/metrics").text
    assert 'consensus_messages_total' in byzantine_metrics
    assert 'consensus_commits_total' in byzantine_metrics
    assert 'threat="byzantine"' in byzantine_metrics

    primary_metrics = _get(topology["node-0"].url, "/metrics").text
    assert 'consensus_commits_total' in primary_metrics

    rotation_metrics = _get(topology["rotation"].url, "/metrics").text
    assert 'mtd_rotations_total' in rotation_metrics


def test_registry_identifies_active_implementation_across_rotation(topology):
    registry = topology["registry"]
    controller = topology["rotation"]
    status_before = _get(controller.url, "/status").json()
    located_before = _get(registry.url, "/locate", params={"name": "bank-api"}).json()
    assert located_before["implementation"] == status_before["active_variant"]

    rotation = _post(controller.url, "/rotate", {}, ROTATION_HEADERS)
    assert rotation.json()["rotated"] is True

    located_after = _get(registry.url, "/locate", params={"name": "bank-api"}).json()
    status_after = _get(controller.url, "/status").json()
    assert located_after["implementation"] == status_after["active_variant"]
    assert located_after["implementation"] in {"fastapi", "flask"}
    assert located_after["physical_location"] == "container:rotation"
    assert located_after["logical_location"] == "core"
