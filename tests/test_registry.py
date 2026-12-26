import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from ssle2 import observability
from ssle2.config import Settings
from ssle2.registry import _services, app, purge_stale_services


def client():
    return TestClient(app)


def test_project1_contract_roundtrip():
    """Project #1-style payloads register, discover, heartbeat and unregister."""
    api = client()
    response = api.post(
        "/register",
        json={"name": "storage", "url": "http://storage:5002", "location": "lab-a"},
    )
    assert response.status_code == 201
    discovered = api.get("/services/storage")
    assert discovered.status_code == 200
    body = discovered.json()
    assert body["url"] == "http://storage:5002"
    assert body["location"] == "lab-a"
    assert api.post("/heartbeat/storage").status_code == 200
    assert api.get("/services").status_code == 200
    assert api.delete("/unregister/storage").status_code == 204
    assert api.get("/services/storage").status_code == 404


def test_project2_extended_fields_and_locate():
    api = client()
    api.post(
        "/register",
        json={
            "name": "consensus-node-3",
            "url": "http://node-3:5100",
            "location": "container:node-3",
            "zone": "zone-a",
            "implementation": "pbft-replica",
            "responsibilities": ["consensus", "ledger"],
        },
    )
    located = api.get("/locate", params={"name": "consensus-node-3"})
    assert located.status_code == 200
    body = located.json()
    assert body["physical_location"] == "container:node-3"
    assert body["logical_location"] == "zone-a"
    assert body["implementation"] == "pbft-replica"
    assert body["responsibilities"] == ["consensus", "ledger"]
    assert body["endpoint"].startswith("http://node-3")
    assert api.get("/locate", params={"name": "missing"}).status_code == 404
    api.delete("/unregister/consensus-node-3")


def test_stale_entries_are_purged_by_ttl():
    _services["expired"] = {
        "name": "expired",
        "url": "http://expired:5000",
        "location": "lab-a",
        "zone": "lab-a",
        "implementation": "",
        "responsibilities": [],
        "endpoint": "http://expired:5000",
        "last_seen": datetime.now(timezone.utc) - timedelta(hours=1),
    }
    removed = purge_stale_services()
    assert "expired" in removed
    assert "expired" not in _services


def test_service_registers_again_after_the_registry_forgets_it(monkeypatch):
    """A registry restart answers heartbeats with 404; the element must return
    with its current identity, not the one it had at startup."""
    calls = []
    identity = iter(["fastapi", "flask"])

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append((request.url.path, json.loads(request.content or "{}").get("implementation")))
        if len(calls) == 3:
            raise asyncio.CancelledError
        return httpx.Response(404 if "heartbeat" in request.url.path else 201)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: real_client(transport=httpx.MockTransport(respond)))
    monkeypatch.setattr(observability, "REGISTRATION_RETRY_SECONDS", 0)
    settings = Settings("bank-api", "http://rotation:5300", registry_url="http://registry", registry_ttl_seconds=2)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            observability.maintain_registration(settings, lambda: {"implementation": next(identity)})
        )
    assert calls == [("/register", "fastapi"), ("/heartbeat/bank-api", None), ("/register", "flask")]
