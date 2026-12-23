"""Shared HTTP observability middleware and registry registration.

Conventions follow Project #1 (read-only reference): every service exposes
/healthz and /metrics, per-source rate limiting rejects excess traffic with
HTTP 429 plus an SSLE_RATE_LIMIT log line, and security/tolerance events are
emitted as structured SSLE_* log lines with matching Prometheus counters.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections import defaultdict, deque
from contextlib import suppress
from time import monotonic, perf_counter

import httpx
from fastapi import FastAPI, Request
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.responses import JSONResponse, Response

from .config import Settings
from .metrics import RATE_LIMITED_REQUESTS, REQUESTS, REQUEST_LATENCY, SERVICE_HEALTH

logger = logging.getLogger(__name__)

SHELLSHOCK_PATTERN = re.compile(r"\(\)\s*\{")


class PerSourceRateLimiter:
    def __init__(self, limit: int, window_seconds: float) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self.requests: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, source_ip: str) -> bool:
        now = monotonic()
        timestamps = self.requests[source_ip]
        cutoff = now - self.window_seconds
        while timestamps and timestamps[0] <= cutoff:
            timestamps.popleft()
        if len(timestamps) >= self.limit:
            return False
        timestamps.append(now)
        return True


def install_observability(app: FastAPI, service_name: str, settings: Settings) -> None:
    SERVICE_HEALTH.labels(service=service_name).set(1)
    limiter = PerSourceRateLimiter(
        max(1, settings.rate_limit_requests),
        max(0.1, settings.rate_limit_window_seconds),
    )

    @app.middleware("http")
    async def record_request(request: Request, call_next):
        started = perf_counter()
        source_ip = request.client.host if request.client else "unknown"

        shellshock_header = None
        for header_name, header_value in request.headers.items():
            if SHELLSHOCK_PATTERN.search(header_value):
                shellshock_header = header_name
                break

        if shellshock_header:
            response = JSONResponse(status_code=403, content={"detail": "Forbidden: malicious payload detected"})
        elif not limiter.allow(source_ip):
            RATE_LIMITED_REQUESTS.labels(service=service_name, source_ip=source_ip).inc()
            logger.warning(
                "SSLE_RATE_LIMIT source_ip=%s path=%s limit=%d/%ss",
                source_ip, request.url.path, limiter.limit, limiter.window_seconds,
            )
            response = JSONResponse(
                status_code=429,
                content={"detail": "Too many requests", "retry_after_seconds": limiter.window_seconds},
                headers={"Retry-After": str(max(1, int(limiter.window_seconds)))},
            )
        else:
            response = await call_next(request)

        route = request.scope.get("route")
        route_name = getattr(route, "path", request.url.path)
        REQUESTS.labels(
            service=service_name,
            method=request.method,
            route=route_name,
            status=response.status_code,
        ).inc()
        REQUEST_LATENCY.labels(service=service_name, method=request.method, route=route_name).observe(
            perf_counter() - started
        )
        return response

    @app.get("/healthz", tags=["health"])
    async def healthz():
        return {"status": "ok", "service": service_name}

    @app.get("/metrics", include_in_schema=False)
    async def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


def install_service_registration(
    app: FastAPI,
    settings: Settings,
) -> None:
    """Register with the Project #2 registry using Project #1's contract.

    The registration payload keeps Project #1's fields (name, url, location)
    and adds the Project #2 identification fields (zone, implementation,
    responsibilities) so incident sources can be located quickly.
    """
    if not settings.registry_url or not settings.service_url:
        logger.info("registry registration disabled for %s", settings.service_name)
        return

    heartbeat_task: asyncio.Task | None = None
    registered = False

    payload = {
        "name": settings.service_name,
        "url": settings.service_url,
        "location": settings.location,
        "zone": settings.zone,
        "implementation": settings.implementation,
        "responsibilities": list(settings.responsibilities),
    }

    async def maintain_registration() -> None:
        nonlocal registered
        interval = max(1, settings.registry_ttl_seconds // 2)
        async with httpx.AsyncClient(timeout=5) as client:
            while True:
                try:
                    if registered:
                        await client.post(f"{settings.registry_url.rstrip('/')}/heartbeat/{settings.service_name}")
                    else:
                        response = await client.post(f"{settings.registry_url.rstrip('/')}/register", json=payload)
                        response.raise_for_status()
                        registered = True
                    await asyncio.sleep(interval)
                except asyncio.CancelledError:
                    raise
                except httpx.HTTPError:
                    registered = False
                    await asyncio.sleep(interval)

    @app.on_event("startup")
    async def start_registration() -> None:
        nonlocal heartbeat_task
        heartbeat_task = asyncio.create_task(maintain_registration())

    @app.on_event("shutdown")
    async def stop_registration() -> None:
        nonlocal registered
        if heartbeat_task is None:
            return
        heartbeat_task.cancel()
        with suppress(asyncio.CancelledError):
            await heartbeat_task
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                await client.delete(f"{settings.registry_url.rstrip('/')}/unregister/{settings.service_name}")
        except httpx.HTTPError:
            logger.warning("could not unregister %s", settings.service_name)
        finally:
            registered = False
