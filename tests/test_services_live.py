"""End-to-end scenario tests against the live local topology."""

from __future__ import annotations

import uuid

import httpx


def _post(url: str, path: str, payload: dict) -> httpx.Response:
    with httpx.Client(timeout=15.0) as client:
        return client.post(f"{url}{path}", json=payload)


def _get(url: str, path: str, params: dict | None = None) -> httpx.Response:
    with httpx.Client(timeout=15.0) as client:
        return client.get(f"{url}{path}", params=params)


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

    rotation = _post(controller.url, "/rotate", {})
    assert rotation.status_code == 200
    assert rotation.json()["rotated"] is True
    assert rotation.json()["to"] == "flask"

    after_rotation = _get(controller.url, "/debug/fs", params=params)
    assert after_rotation.status_code == 200  # attack reaches variant L through the stable name

    second = _post(controller.url, "/rotate", {})
    assert second.json()["rotated"] is True
    assert second.json()["to"] == "fastapi"
    final = _get(controller.url, "/debug/fs", params=params)
    assert final.status_code == 404  # rotation removes the exploitable variant again


def test_rotation_preserves_exactly_once_transactions(topology):
    controller = topology["rotation"]
    node0 = topology["node-0"]
    txns = []
    sent = 20
    failures = 0
    for index in range(sent):
        txn = f"load-{uuid.uuid4().hex[:12]}"
        txns.append(txn)
        if index == sent // 2:
            rotation = _post(controller.url, "/rotate", {})
            assert rotation.json()["rotated"] is True
        response = _post(controller.url, "/deposit", {"account": "south_america", "amount": 1, "txn": txn})
        if response.status_code != 200 or not response.json().get("committed"):
            failures += 1
    assert failures == 0
    applied = _get(node0.url, "/state/txns").json()["applied_txns"]
    applied_set = set(applied)
    assert set(txns) <= applied_set  # nothing lost
    assert len(applied) == len(applied_set)  # no duplicates recorded server-side
    duplicates = [txn for txn in txns if applied.count(txn) > 1]
    assert duplicates == []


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

    rotation = _post(controller.url, "/rotate", {})
    assert rotation.json()["rotated"] is True

    located_after = _get(registry.url, "/locate", params={"name": "bank-api"}).json()
    status_after = _get(controller.url, "/status").json()
    assert located_after["implementation"] == status_after["active_variant"]
    assert located_after["implementation"] in {"fastapi", "flask"}
    assert located_after["physical_location"] == "container:rotation"
    assert located_after["logical_location"] == "core"
