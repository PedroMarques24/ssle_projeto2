from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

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
