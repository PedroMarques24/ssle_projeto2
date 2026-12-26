"""Alert responder: turns a detection into a located, tolerated incident.

Optional (deploy/compose.p1.yaml). Polls Prometheus for firing alerts raised by
Project 1's rules, resolves the attacked element through the registry, and, if
that element is a rotation target, rotates away from the variant that was being
probed. Elements without a tolerance mechanism are only located.

An attacker can raise alerts on purpose, so responses are bounded: one per
element per cooldown, and probed variants stay excluded for a quarantine
period. Repeated probing therefore cannot bring a probed variant back; once
every other variant is quarantined, the active one stays.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections import deque

import httpx
from fastapi import FastAPI

from .config import env_csv, settings_from_env
from .observability import install_observability, install_service_registration

logger = logging.getLogger(__name__)

ROTATION_TARGET = "rotation-target"
POLL_SECONDS = 0.5


class Responder:
    def __init__(
        self,
        client: httpx.AsyncClient,
        alerts_url: str,
        registry_url: str,
        controller_url: str,
        token: str,
        handled_alerts: list[str],
        cooldown: float = 60.0,
        quarantine: float = 600.0,
        clock=time.time,
    ) -> None:
        self.client = client
        self.alerts_url = alerts_url.rstrip("/")
        self.registry_url = registry_url.rstrip("/")
        self.controller_url = controller_url.rstrip("/")
        self.token = token
        self.handled_alerts = set(handled_alerts)
        self.cooldown = cooldown
        self.quarantine = quarantine
        self.clock = clock
        self.last_response: dict[str, float] = {}
        self.quarantined: dict[str, float] = {}  # variant -> release time
        self.incidents: deque[dict] = deque(maxlen=100)

    async def _json(self, method: str, url: str, **kwargs) -> dict:
        response = await self.client.request(method, url, **kwargs)
        response.raise_for_status()
        return response.json()

    async def poll(self) -> None:
        payload = await self._json("GET", f"{self.alerts_url}/api/v1/alerts")
        for alert in payload["data"]["alerts"]:
            labels = alert["labels"]
            element = labels.get("service")
            if alert["state"] != "firing" or labels.get("alertname") not in self.handled_alerts or not element:
                continue
            if self.clock() - self.last_response.get(element, float("-inf")) >= self.cooldown:
                await self.respond(labels["alertname"], element, alert.get("activeAt"))

    async def respond(self, alert: str, element: str, active_at: str | None) -> None:
        detected_at = self.clock()
        located = await self._json("GET", f"{self.registry_url}/locate", params={"name": element})
        incident = {
            "alert": alert,
            "alert_active_at": active_at,
            "detected_at": detected_at,
            "element": element,
            "physical_location": located["physical_location"],
            "logical_location": located["logical_location"],
            "implementation": located["implementation"],
            "action": "located",
        }
        if ROTATION_TARGET in located["responsibilities"]:
            incident["rotation"] = await self._rotate_away_from(located["implementation"])
            incident["action"] = "rotated" if incident["rotation"].get("rotated") else "rotation-declined"
        incident["responded_at"] = self.last_response[element] = self.clock()
        self.incidents.append(incident)
        logger.warning(
            "SSLE_TOLERANCE AlertResponse alert=%s element=%s location=%s implementation=%s action=%s",
            alert, element, incident["physical_location"], incident["implementation"], incident["action"],
        )

    async def _rotate_away_from(self, variant: str) -> dict:
        now = self.clock()
        self.quarantined = {name: until for name, until in self.quarantined.items() if until > now}
        self.quarantined[variant] = now + self.quarantine
        return await self._json(
            "POST",
            f"{self.controller_url}/rotate",
            params={"avoid": sorted(self.quarantined)},
            headers={"X-Rotation-Token": self.token},
        )

    async def run(self) -> None:
        while True:
            try:
                await self.poll()
            except httpx.HTTPError as error:
                logger.warning("alert response failed, retrying: %s", error)
            await asyncio.sleep(POLL_SECONDS)


settings = settings_from_env("responder")
app = FastAPI(title="SSLE Alert Responder")
install_observability(app, settings.service_name, settings)
install_service_registration(app, settings)


@app.on_event("startup")
async def start() -> None:
    app.state.responder = Responder(
        httpx.AsyncClient(timeout=10),
        alerts_url=os.environ.get("ALERTS_URL", ""),
        registry_url=settings.registry_url,
        controller_url=os.environ.get("CONTROLLER_URL", ""),
        token=os.environ.get("ROTATION_TOKEN", ""),
        handled_alerts=env_csv("HANDLED_ALERTS", "ShellshockAttackDetected,TelemetryFraudDetected"),
        cooldown=float(os.environ.get("RESPONSE_COOLDOWN_SECONDS", "60")),
        quarantine=float(os.environ.get("QUARANTINE_SECONDS", "600")),
    )
    app.state.task = asyncio.create_task(app.state.responder.run())


@app.on_event("shutdown")
async def stop() -> None:
    app.state.task.cancel()


@app.get("/incidents")
async def incidents():
    return list(app.state.responder.incidents)
