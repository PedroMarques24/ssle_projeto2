"""MTD rotation controller — Guide 13's rotation technique.

Fronts all diversified implementations of the banking contract under the
stable service name `bank-api`. A rotation drains in-flight requests, health
checks the next variant, swaps, and updates the registry entry so the active
implementation identity (library variant, endpoint, zone) is always
resolvable — the Project #1-carryover incident-source requirement applied to
a moving target. Selection and interval policies are configurable
(deterministic vs randomized; fixed vs jittered) for the evaluation runs.
"""

from __future__ import annotations

import asyncio
import logging
import os
import random
import time

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from .config import env_csv, settings_from_env
from .metrics import REQUESTS, ROTATION_EVENTS, SERVICE_HEALTH
from .observability import install_service_registration

logger = logging.getLogger(__name__)

settings = settings_from_env("bank-api")


def parse_variants(raw: list[str]) -> list[dict]:
    variants = []
    for item in raw:
        if "=" not in item:
            continue
        name, _, url = item.partition("=")
        variants.append({"name": name.strip(), "url": url.strip().rstrip("/")})
    return variants


VARIANTS = parse_variants(env_csv("VARIANTS", "fastapi=http://bank-api-p:5200,flask=http://bank-api-l:5201"))
ROTATION_MODE = os.environ.get("ROTATION_MODE", "manual")  # manual|deterministic|randomized
ROTATION_INTERVAL = float(os.environ.get("ROTATION_INTERVAL_SECONDS", "30"))
ROTATION_JITTER = float(os.environ.get("ROTATION_JITTER_SECONDS", "5"))

app = FastAPI(title="SSLE MTD Rotation Controller")
SERVICE_HEALTH.labels(service="bank-api").set(1)
install_service_registration(app, settings)

_state = {
    "index": 0,
    "inflight": 0,
    "rotations": 0,
    "last_rotation": None,
    "last_downtime_seconds": None,
}
_client = httpx.Client(timeout=10.0)


def current_variant() -> dict:
    return VARIANTS[_state["index"] % len(VARIANTS)]


async def update_registry(implementation: str) -> None:
    registry_url = settings.registry_url
    variant = current_variant()
    if not registry_url:
        return
    payload = {
        "name": "bank-api",
        "url": settings.service_url or "http://rotation:5300",
        "location": settings.location,
        "zone": settings.zone or settings.location,
        "implementation": implementation,
        "responsibilities": ["banking api front", "rotation target"],
        "endpoint": variant["url"],
    }
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            response = await client.post(f"{registry_url.rstrip('/')}/register", json=payload)
            response.raise_for_status()
    except httpx.HTTPError as error:
        logger.warning("registry update failed during rotation: %s", error)


async def rotate(manual: bool = False) -> dict:
    if len(VARIANTS) < 2:
        return {"rotated": False, "reason": "fewer than two variants configured"}
    previous = current_variant()
    # Drain: no request may be mid-flight while the target switches.
    deadline = time.monotonic() + 5.0
    while _state["inflight"] > 0 and time.monotonic() < deadline:
        await asyncio.sleep(0.02)
    candidates = [i for i in range(len(VARIANTS)) if i != _state["index"]]
    next_index = (
        candidates[0]
        if ROTATION_MODE != "randomized"
        else random.choice(candidates)
    )
    target = VARIANTS[next_index]
    try:
        response = _client.get(f"{target['url']}/healthz")
        healthy = response.status_code == 200
    except httpx.HTTPError:
        healthy = False
    if not healthy:
        return {"rotated": False, "reason": "target variant unhealthy", "target": target["name"]}
    started = time.monotonic()
    _state["index"] = next_index
    _state["rotations"] += 1
    _state["last_rotation"] = time.time()
    await update_registry(target["name"])
    downtime = time.monotonic() - started
    _state["last_downtime_seconds"] = round(downtime, 6)
    ROTATION_EVENTS.labels(
        from_variant=previous["name"], to_variant=target["name"], mode="manual" if manual else ROTATION_MODE
    ).inc()
    logger.info(
        "SSLE_TOLERANCE MtdRotation executed from=%s to=%s downtime=%.6fs mode=%s",
        previous["name"], target["name"], downtime, ROTATION_MODE,
    )
    return {
        "rotated": True,
        "from": previous["name"],
        "to": target["name"],
        "downtime_seconds": _state["last_downtime_seconds"],
        "rotations": _state["rotations"],
    }


@app.get("/healthz")
async def healthz():
    variant = current_variant()
    return {"status": "ok", "service": "bank-api", "active_variant": variant["name"]}


@app.get("/metrics")
async def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/status")
async def status():
    variant = current_variant()
    return {
        "active_variant": variant["name"],
        "endpoint": variant["url"],
        "variants": VARIANTS,
        "mode": ROTATION_MODE,
        "rotations": _state["rotations"],
        "last_rotation_epoch": _state["last_rotation"],
        "last_downtime_seconds": _state["last_downtime_seconds"],
        "inflight": _state["inflight"],
    }


@app.post("/rotate")
async def rotate_endpoint():
    return await rotate(manual=True)


@app.post("/deposit")
@app.post("/withdraw")
@app.post("/transfer")
async def forward_mutations(request: Request):
    return await _forward(request)


@app.get("/balance/{account}")
@app.get("/debug/{path:path}")
async def forward_gets(request: Request, account: str | None = None, path: str | None = None):
    return await _forward(request)


async def _forward(request: Request) -> Response:
    variant = current_variant()
    body = await request.body()
    target = f"{variant['url']}{request.url.path}"
    if request.url.query:
        target = f"{target}?{request.url.query}"
    _state["inflight"] += 1
    started = time.monotonic()
    try:
        upstream = _client.request(
            request.method,
            target,
            content=body,
            headers={"Content-Type": request.headers.get("content-type", "application/json")},
        )
        REQUESTS.labels(
            service="bank-api", method=request.method, route=request.url.path, status=upstream.status_code
        ).inc()
        return Response(
            content=upstream.content,
            status_code=upstream.status_code,
            media_type=upstream.headers.get("content-type", "application/json"),
        )
    finally:
        _state["inflight"] -= 1


@app.on_event("startup")
async def startup() -> None:
    await update_registry(current_variant()["name"])
    if ROTATION_MODE in {"deterministic", "randomized"}:
        asyncio.create_task(_scheduler())


async def _scheduler() -> None:
    while True:
        interval = ROTATION_INTERVAL
        if ROTATION_MODE == "randomized":
            interval = max(1.0, ROTATION_INTERVAL + random.uniform(-ROTATION_JITTER, ROTATION_JITTER))
        await asyncio.sleep(interval)
        await rotate(manual=False)
