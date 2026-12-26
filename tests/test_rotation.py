"""Rotation selection and registry identity of the active variant."""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from ssle2 import rotation


@pytest.fixture
def controller(monkeypatch):
    names = ("fastapi", "flask", "alpine")
    monkeypatch.setattr(rotation, "VARIANTS", [{"name": name, "url": f"http://{name}"} for name in names])
    monkeypatch.setitem(rotation._state, "index", 0)
    
    async def healthy(url):
        return SimpleNamespace(status_code=200)

    monkeypatch.setattr(rotation, "_client", SimpleNamespace(get=healthy))
    return rotation


def rotate_times(count: int) -> list[str]:
    async def run():
        return [(await rotation.rotate(manual=True))["to"] for _ in range(count)]

    return asyncio.run(run())


@pytest.mark.parametrize("mode", ["manual", "deterministic"])
def test_deterministic_rotation_visits_every_variant(controller, monkeypatch, mode):
    monkeypatch.setattr(rotation, "ROTATION_MODE", mode)
    assert rotate_times(6) == ["flask", "alpine", "fastapi", "flask", "alpine", "fastapi"]


def test_randomized_rotation_never_repeats_and_reaches_every_variant(controller, monkeypatch):
    monkeypatch.setattr(rotation, "ROTATION_MODE", "randomized")
    visited = ["fastapi", *rotate_times(100)]
    assert all(before != after for before, after in zip(visited, visited[1:]))
    assert set(visited) == {"fastapi", "flask", "alpine"}


def test_registration_payload_follows_the_active_variant(controller):
    assert rotation.registration_payload()["implementation"] == "fastapi"
    rotate_times(2)
    payload = rotation.registration_payload()
    assert (payload["implementation"], payload["endpoint"]) == ("alpine", "http://alpine")


def test_rotation_drains_in_flight_requests_and_holds_new_ones(controller, monkeypatch):
    """A request in flight finishes on the old variant before the swap; one that
    arrives during the drain is answered by the new variant."""
    served = []

    async def scenario():
        release = asyncio.Event()

        async def upstream(method, target, **kwargs):
            served.append(target)
            if len(served) == 1:
                await release.wait()
            return SimpleNamespace(content=b"{}", status_code=200, headers={})

        rotation._client.request = upstream

        def request():
            async def body():
                return b""

            url = SimpleNamespace(path="/deposit", query="")
            return rotation._forward(SimpleNamespace(method="POST", url=url, headers={}, body=body))

        first = asyncio.create_task(request())
        await asyncio.sleep(0.01)
        swap = asyncio.create_task(rotation.rotate(manual=True))
        await asyncio.sleep(0.03)
        late = asyncio.create_task(request())
        await asyncio.sleep(0.03)
        assert not swap.done() and rotation.current_variant()["name"] == "fastapi"
        assert served == ["http://fastapi/deposit"]
        release.set()
        outcome = await swap
        await asyncio.gather(first, late)
        return outcome

    outcome = asyncio.run(scenario())
    assert (outcome["inflight_at_start"], outcome["drained"]) == (1, True)
    assert served == ["http://fastapi/deposit", "http://flask/deposit"]


@pytest.mark.parametrize("mode", ["manual", "randomized"])
def test_rotation_never_selects_an_avoided_variant(controller, monkeypatch, mode):
    monkeypatch.setattr(rotation, "ROTATION_MODE", mode)

    async def run():
        return [(await rotation.rotate(avoid=frozenset({"flask"})))["to"] for _ in range(20)]

    assert set(asyncio.run(run())) == {"alpine", "fastapi"}


def test_rotation_is_refused_when_every_other_variant_is_avoided(controller):
    outcome = asyncio.run(rotation.rotate(avoid=frozenset({"flask", "alpine"})))
    assert outcome["rotated"] is False
    assert rotation.current_variant()["name"] == "fastapi"


@pytest.mark.parametrize(
    "configured, sent, status",
    [("secret", "secret", 200), ("secret", "wrong", 403), ("secret", None, 403), ("", "", 403), ("", None, 403)],
)
def test_rotation_on_request_requires_the_configured_token(controller, monkeypatch, configured, sent, status):
    monkeypatch.setattr(rotation, "ROTATION_TOKEN", configured)
    headers = {} if sent is None else {"X-Rotation-Token": sent}
    response = TestClient(rotation.app).post("/rotate", headers=headers)
    assert response.status_code == status
    assert rotation.current_variant()["name"] == ("flask" if status == 200 else "fastapi")


def test_avoid_parameter_is_validated(controller, monkeypatch):
    monkeypatch.setattr(rotation, "ROTATION_TOKEN", "secret")
    client, headers = TestClient(rotation.app), {"X-Rotation-Token": "secret"}
    assert client.post("/rotate?avoid=unknown", headers=headers).status_code == 422
    assert client.post("/rotate?avoid=flask", headers=headers).json()["to"] == "alpine"
