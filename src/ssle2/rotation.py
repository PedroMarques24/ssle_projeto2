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

_state = {
    "index": 0,
    "inflight": 0,
    "rotations": 0,
    "last_rotation": None,
    "last_downtime_seconds": None,
}
_client = httpx.AsyncClient(timeout=10.0, limits=httpx.Limits(max_connections=None))
_gate = asyncio.Event()  # open except while a rotation is swapping variants
_gate.set()
_rotation_lock = asyncio.Lock()
DRAIN_TIMEOUT_SECONDS = 5.0


def current_variant() -> dict:
    return VARIANTS[_state["index"] % len(VARIANTS)]


def registration_payload() -> dict:
    """Registry entry for `bank-api`, always naming the active variant."""
    variant = current_variant()
    return {
        "name": "bank-api",
        "url": settings.service_url or "http://rotation:5300",
        "location": settings.location,
        "zone": settings.zone or settings.location,
        "implementation": variant["name"],
        "responsibilities": list(settings.responsibilities),
        "endpoint": variant["url"],
    }


install_service_registration(app, settings, registration_payload)


async def update_registry() -> None:
    registry_url = settings.registry_url
    if not registry_url:
        return
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            response = await client.post(f"{registry_url.rstrip('/')}/register", json=registration_payload())
            response.raise_for_status()
    except httpx.HTTPError as error:
        logger.warning("registry update failed during rotation: %s", error)


async def rotate(manual: bool = False) -> dict:
    if len(VARIANTS) < 2:
        return {"rotated": False, "reason": "fewer than two variants configured"}
    async with _rotation_lock:
        previous = current_variant()
        if ROTATION_MODE == "randomized":
            next_index = random.choice([i for i in range(len(VARIANTS)) if i != _state["index"]])
        else:
            next_index = (_state["index"] + 1) % len(VARIANTS)  # round-robin over every variant
        target = VARIANTS[next_index]
        try:
            healthy = (await _client.get(f"{target['url']}/healthz")).status_code == 200
        except httpx.HTTPError:
            healthy = False
        if not healthy:
            return {"rotated": False, "reason": "target variant unhealthy", "target": target["name"]}

        # Drain: hold new requests at the gate until those in flight finish.
        # On timeout the swap is still safe, because each forwarded request
        # stays bound to the variant it was sent to.
        inflight_at_start = _state["inflight"]
        started = time.monotonic()
        _gate.clear()
        try:
            while _state["inflight"] > 0 and time.monotonic() - started < DRAIN_TIMEOUT_SECONDS:
                await asyncio.sleep(0.005)
            drained = _state["inflight"] == 0
            _state["index"] = next_index
            _state["rotations"] += 1
            _state["last_rotation"] = time.time()
            await update_registry()
        finally:
            _gate.set()
        downtime = round(time.monotonic() - started, 6)
        _state["last_downtime_seconds"] = downtime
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
        "inflight_at_start": inflight_at_start,
        "drained": drained,
        "downtime_seconds": downtime,  # time new requests were held, drain included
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
    body = await request.body()
    await _gate.wait()
    variant = current_variant()
    target = f"{variant['url']}{request.url.path}"
    if request.url.query:
        target = f"{target}?{request.url.query}"
    _state["inflight"] += 1
    try:
        upstream = await _client.request(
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
    if ROTATION_MODE in {"deterministic", "randomized"}:
        asyncio.create_task(_scheduler())


async def _scheduler() -> None:
    while True:
        interval = ROTATION_INTERVAL
        if ROTATION_MODE == "randomized":
            interval = max(1.0, ROTATION_INTERVAL + random.uniform(-ROTATION_JITTER, ROTATION_JITTER))
        await asyncio.sleep(interval)
        await rotate(manual=False)
