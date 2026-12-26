"""Live-topology fixture: real uvicorn/waitress processes on local ports.

Mirrors deploy/compose.yaml (registry, four PBFT replicas across zones with a
Byzantine-flagged node, variant P, variant L, rotation controller) so the
integration tests exercise the exact deployment path without Docker.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time

import httpx
import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_healthy(url: str, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            response = httpx.get(f"{url}/healthz", timeout=2.0)
            if response.status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    raise RuntimeError(f"service did not become healthy: {url}")


class Node:
    def __init__(self, name: str, port: int) -> None:
        self.name = name
        self.port = port
        self.url = f"http://127.0.0.1:{port}"
        self.process: subprocess.Popen | None = None

    def start(self, command: list[str], env: dict) -> None:
        self.process = subprocess.Popen(
            command,
            cwd=REPO_ROOT,
            env={**os.environ, **env},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def stop(self) -> None:
        if self.process is None:
            return
        self.process.terminate()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=10)


def build_topology():
    ports = {name: free_port() for name in (
        "registry", "node-0", "node-1", "node-2", "node-3", "variant-p", "variant-l", "rotation"
    )}
    nodes: dict[str, Node] = {
        name: Node(name, port) for name, port in ports.items()
    }
    node_urls = {f"node-{i}": nodes[f"node-{i}"].url for i in range(4)}
    consensus_urls = ",".join(node_urls[f"node-{i}"] for i in range(4))
    import json

    from ssle2.pbft import pairwise_keys

    common = {
        "REGISTRY_URL": nodes["registry"].url,
        "REGISTRY_TTL_SECONDS": "30",
        "SSLE_RATE_LIMIT_REQUESTS": "20000",  # as in compose.demo.yaml
    }

    nodes["registry"].start(
        [sys.executable, "-m", "uvicorn", "ssle2.registry:app", "--port", str(ports["registry"])],
        {
            **common,
            "SERVICE_NAME": "registry",
            "SERVICE_URL": nodes["registry"].url,
            "LOCATION": "test-host",
            "ZONE": "core",
            "IMPLEMENTATION": "registry",
        },
    )
    wait_healthy(nodes["registry"].url)

    for index in range(4):
        node = nodes[f"node-{index}"]
        env = {
            **common,
            "NODE_ID": f"node-{index}",
            "NODE_IDS": ",".join(node_urls),
            "NODE_URLS": json.dumps(node_urls),
            "NODE_KEYS": json.dumps(pairwise_keys(f"node-{index}", list(node_urls))),
            "PRIMARY_ID": "node-0",
            "F": "1",
            "CONSENSUS_MODE": "pbft",
            "SERVICE_NAME": f"consensus-node-{index}",
            "SERVICE_URL": node.url,
            "LOCATION": f"container:node-{index}",
            "ZONE": ["zone-a", "zone-b", "zone-c", "zone-a"][index],
            "IMPLEMENTATION": "pbft-replica",
            "RESPONSIBILITIES": "consensus,ledger",
        }
        if index == 3:
            env["BYZANTINE_MODE"] = "lie"
        node.start(
            [sys.executable, "-m", "uvicorn", "ssle2.consensus_node:app", "--port", str(node.port)],
            env,
        )
    for index in range(4):
        wait_healthy(nodes[f"node-{index}"].url)

    variants_env = {
        **common,
        "CONSENSUS_URLS": consensus_urls,
        "PRIMARY_URL": nodes["node-0"].url,
        "F": "1",
    }
    nodes["variant-p"].start(
        [sys.executable, "-m", "uvicorn", "ssle2.bank_api:app", "--port", str(ports["variant-p"])],
        {
            **variants_env,
            "SERVICE_NAME": "bank-api-variant-p",
            "SERVICE_URL": nodes["variant-p"].url,
            "LOCATION": "container:variant-p",
            "ZONE": "zone-b",
            "IMPLEMENTATION": "fastapi",
            "RESPONSIBILITIES": "banking-api",
        },
    )
    nodes["variant-l"].start(
        [sys.executable, "-m", "ssle2.variant_flask"],
        {
            **variants_env,
            "SERVICE_NAME": "bank-api-variant-l",
            "SERVICE_URL": nodes["variant-l"].url,
            "LOCATION": "container:variant-l",
            "ZONE": "zone-c",
            "IMPLEMENTATION": "flask",
            "RESPONSIBILITIES": "banking-api",
            "PORT": str(ports["variant-l"]),
            "SEEDED_DEFECT": "1",
        },
    )
    wait_healthy(nodes["variant-p"].url)
    wait_healthy(nodes["variant-l"].url)

    nodes["rotation"].start(
        [sys.executable, "-m", "uvicorn", "ssle2.rotation:app", "--port", str(ports["rotation"])],
        {
            **common,
            "SERVICE_NAME": "bank-api",
            "SERVICE_URL": nodes["rotation"].url,
            "LOCATION": "container:rotation",
            "ZONE": "core",
            "IMPLEMENTATION": "rotation-controller",
            "RESPONSIBILITIES": "banking-api-front,rotation-target",
            "VARIANTS": f"fastapi={nodes['variant-p'].url},flask={nodes['variant-l'].url}",
            "ROTATION_MODE": "manual",
            "ROTATION_TOKEN": "demo-rotation-token",
        },
    )
    wait_healthy(nodes["rotation"].url)
    return nodes


@pytest.fixture(scope="session")
def topology():
    nodes = build_topology()
    yield nodes
    for node in nodes.values():
        node.stop()
