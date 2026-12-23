"""Element registry: Project #1-compatible contract plus Project #2 fields.

Project #1 compatibility (verified read-only against ~/Documents/ssle/projeto):
POST /register {name,url,location}, POST /heartbeat/{name},
DELETE /unregister/{name}, GET /services, GET /services/{name}, TTL purge.
Project #2 extensions: zone, implementation, responsibilities, endpoint and
an incident-source lookup endpoint (/locate) that resolves an element name to
its physical/logical placement, zone, delegated responsibilities and active
implementation identity.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from threading import Lock

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, HttpUrl

from .config import settings_from_env
from .metrics import REGISTRY_ENTRIES, REGISTRY_LOOKUPS
from .observability import install_observability, install_service_registration

settings = settings_from_env("registry")
app = FastAPI(title="SSLE Project 2 Registry")
install_observability(app, settings.service_name, settings)
install_service_registration(app, settings)

_lock = Lock()
_services: dict[str, dict[str, object]] = {}
_cleanup_task: asyncio.Task | None = None


class ServiceRegistration(BaseModel):
    name: str
    url: HttpUrl
    location: str = "local"
    zone: str = ""
    implementation: str = ""
    responsibilities: list[str] = []
    endpoint: str = ""


def _now() -> datetime:
    return datetime.now(timezone.utc)


@app.post("/register", status_code=201)
def register(registration: ServiceRegistration):
    with _lock:
        _services[registration.name] = {
            "name": registration.name,
            "url": str(registration.url).rstrip("/"),
            "location": registration.location,
            "zone": registration.zone or registration.location,
            "implementation": registration.implementation,
            "responsibilities": list(registration.responsibilities),
            "endpoint": registration.endpoint or str(registration.url).rstrip("/"),
            "last_seen": _now(),
        }
        REGISTRY_ENTRIES.set(len(_services))
    return {"message": "registered", "name": registration.name}


@app.post("/heartbeat/{name}")
def heartbeat(name: str):
    with _lock:
        service = _services.get(name)
        if service is None:
            raise HTTPException(status_code=404, detail="service not found")
        service["last_seen"] = _now()
    return {"message": "updated", "name": name}


@app.delete("/unregister/{name}", status_code=204)
def unregister(name: str):
    with _lock:
        _services.pop(name, None)
        REGISTRY_ENTRIES.set(len(_services))


@app.get("/services")
def services():
    with _lock:
        result = [_public(service) for service in _services.values()]
    REGISTRY_LOOKUPS.labels(outcome="list").inc()
    return result


@app.get("/services/{name}")
def service(name: str):
    with _lock:
        registered = _services.get(name)
        if registered is None:
            REGISTRY_LOOKUPS.labels(outcome="miss").inc()
            raise HTTPException(status_code=404, detail="service not found")
        REGISTRY_LOOKUPS.labels(outcome="hit").inc()
        return _public(registered)


@app.get("/locate")
def locate(name: str, implementation: str = ""):
    """Incident-source resolution: which element, where, running what."""
    with _lock:
        matches = [
            _public(service)
            for service in _services.values()
            if service["name"] == name or (implementation and service.get("implementation") == implementation)
        ]
    REGISTRY_LOOKUPS.labels(outcome="locate").inc()
    if not matches:
        raise HTTPException(status_code=404, detail="no element matches the query")
    primary = matches[0]
    return {
        "element": primary,
        "candidates": matches,
        "resolved_at": _now().isoformat(),
        "physical_location": primary["location"],
        "logical_location": primary["zone"],
        "implementation": primary["implementation"],
        "responsibilities": primary["responsibilities"],
        "endpoint": primary["endpoint"],
    }


def _public(service: dict[str, object]) -> dict[str, object]:
    result = dict(service)
    result["last_seen"] = result["last_seen"].isoformat()
    return result


def purge_stale_services() -> list[str]:
    cutoff = _now() - timedelta(seconds=settings.registry_ttl_seconds)
    removed: list[str] = []
    with _lock:
        for name, service in list(_services.items()):
            if service["last_seen"] < cutoff:
                del _services[name]
                removed.append(name)
        REGISTRY_ENTRIES.set(len(_services))
    return removed


async def maintain_ttl() -> None:
    interval = max(1, settings.registry_ttl_seconds // 2)
    while True:
        await asyncio.sleep(interval)
        purge_stale_services()


@app.on_event("startup")
async def start_ttl_cleanup() -> None:
    global _cleanup_task
    _cleanup_task = asyncio.create_task(maintain_ttl())


@app.on_event("shutdown")
async def stop_ttl_cleanup() -> None:
    if _cleanup_task is None:
        return
    _cleanup_task.cancel()
    try:
        await _cleanup_task
    except asyncio.CancelledError:
        pass
