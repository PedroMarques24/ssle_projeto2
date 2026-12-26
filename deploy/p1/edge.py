"""Bank edge: Project 1's detection middleware in front of Project 2's API.

Runs inside Project 1's unmodified image. Everything imported from `app` is
Project 1's own code: Shellshock detection, per-source rate limiting, metrics,
SSLE_* log lines and registration. This file only forwards what it lets pass.

The middleware reports events for `bank-api`, the element it protects, so an
alert's `service` label can be looked up in the registry directly.
"""

import os

import httpx
from fastapi import FastAPI, HTTPException, Request, Response

from app.config import settings_from_env
from app.observability import install_observability, install_service_registration

UPSTREAM = os.environ["UPSTREAM_URL"].rstrip("/")
OPERATOR_PATHS = {"rotate", "status"}

settings = settings_from_env("bank-edge")
app = FastAPI(title="SSLE Bank Edge")
install_observability(app, os.environ["PROTECTED_SERVICE"])
install_service_registration(
    app, settings.service_name, settings.service_url, settings.registry_url, settings.registry_ttl_seconds
)
client = httpx.AsyncClient(timeout=30)


@app.api_route("/{path:path}", methods=["GET", "POST"])
async def forward(path: str, request: Request):
    if path in OPERATOR_PATHS:
        raise HTTPException(status_code=404)
    try:
        upstream = await client.request(
            request.method,
            f"{UPSTREAM}/{path}",
            params=request.query_params,
            content=await request.body(),
            headers={"Content-Type": request.headers.get("content-type", "application/json")},
        )
    except httpx.HTTPError as error:
        raise HTTPException(status_code=502, detail="banking API unavailable") from error
    return Response(upstream.content, upstream.status_code, media_type=upstream.headers.get("content-type"))
