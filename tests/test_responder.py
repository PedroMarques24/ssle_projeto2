"""Alert responder: locate the attacked element, rotate only when it can."""

import asyncio
import os
import re
from pathlib import Path

import httpx
import pytest

from ssle2.responder import Responder

VARIANTS = ["fastapi", "flask", "alpine"]


class World:
    """Prometheus, registry and rotation controller behind one mock transport."""

    def __init__(self, active: str = "flask") -> None:
        self.now = 1000.0
        self.active = active
        self.alerts = []
        self.rotate_calls = []
        self.failures = 0
        self.responder = Responder(
            httpx.AsyncClient(transport=httpx.MockTransport(self.answer)),
            "http://alerts", "http://registry", "http://controller", "secret",
            ["ShellshockAttackDetected", "TelemetryFraudDetected"],
            cooldown=60, quarantine=600, clock=lambda: self.now,
        )

    def fire(self, alertname: str, service: str, state: str = "firing") -> None:
        self.alerts = [{"labels": {"alertname": alertname, "service": service}, "state": state, "activeAt": "t"}]

    def answer(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "alerts":
            return httpx.Response(200, json={"data": {"alerts": self.alerts}})
        if request.url.host == "registry":
            name = request.url.params["name"]
            bank = name == "bank-api"
            return httpx.Response(200, json={
                "physical_location": f"container:{name}", "logical_location": "core",
                "implementation": self.active if bank else "",
                "responsibilities": ["banking-api-front", "rotation-target"] if bank else [],
            })
        if self.failures:
            self.failures -= 1
            return httpx.Response(500)
        assert request.headers["X-Rotation-Token"] == "secret"
        avoid = request.url.params.get_list("avoid")
        self.rotate_calls.append(avoid)
        order = VARIANTS[VARIANTS.index(self.active) + 1:] + VARIANTS[:VARIANTS.index(self.active)]
        candidates = [variant for variant in order if variant not in avoid]
        if not candidates:
            return httpx.Response(200, json={"rotated": False})
        self.active = candidates[0]
        return httpx.Response(200, json={"rotated": True, "to": self.active})

    def poll(self) -> None:
        asyncio.run(self.responder.poll())


def test_probe_on_the_bank_rotates_away_from_the_probed_variant():
    world = World(active="flask")
    world.fire("ShellshockAttackDetected", "bank-api")
    world.poll()
    incident = world.responder.incidents[0]
    assert (incident["implementation"], incident["action"]) == ("flask", "rotated")
    assert world.rotate_calls == [["flask"]]
    assert world.active == "alpine"


def test_incident_on_an_element_without_tolerance_is_only_located():
    world = World()
    world.fire("TelemetryFraudDetected", "ingestion")
    world.poll()
    incident = world.responder.incidents[0]
    assert (incident["physical_location"], incident["action"]) == ("container:ingestion", "located")
    assert world.rotate_calls == []


@pytest.mark.parametrize("alertname, state", [("ShellshockAttackDetected", "pending"), ("HighHttpLatency", "firing")])
def test_pending_and_unrelated_alerts_are_ignored(alertname, state):
    world = World()
    world.fire(alertname, "bank-api", state)
    world.poll()
    assert not world.responder.incidents


def test_continuous_probing_is_bounded_and_never_brings_a_probed_variant_back():
    world = World(active="flask")
    world.fire("ShellshockAttackDetected", "bank-api")
    history = []
    for _ in range(300):
        world.poll()
        history.append(world.active)
        world.now += 1
    assert len(world.rotate_calls) == 5  # one per 60 s cooldown, not one per poll
    assert "flask" not in history
    assert history[-1] == "fastapi"  # flask and alpine quarantined, so it stays


def test_failed_rotation_is_retried():
    world = World(active="flask")
    world.failures = 1
    world.fire("ShellshockAttackDetected", "bank-api")
    with pytest.raises(httpx.HTTPStatusError):
        world.poll()
    world.poll()
    assert world.active == "alpine"


P1 = Path(os.environ.get("P1_PATH", Path(__file__).resolve().parents[2] / "projeto"))


@pytest.mark.skipif(not (P1 / "app" / "observability.py").exists(), reason="Project 1 is not available")
def test_project1_wazuh_rule_matches_the_line_its_middleware_logs():
    """The edge reuses this middleware, so Project 1's SIEM rule covers the bank."""
    rule = re.search(r'<rule id="100220".*?<match>(.*?)</match>', (P1 / "wazuh" / "local_rules.xml").read_text(), re.S)
    assert rule.group(1) in (P1 / "app" / "observability.py").read_text()
