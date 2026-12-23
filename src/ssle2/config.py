from dataclasses import dataclass
import json
import os


def _csv(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def env_csv(name: str, default: str = "") -> list[str]:
    return _csv(os.environ.get(name, default))


def env_json(name: str, default: str = "{}") -> dict:
    raw = os.environ.get(name, default) or default
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


@dataclass(frozen=True)
class Settings:
    service_name: str
    service_url: str
    registry_url: str = ""
    location: str = "local"
    zone: str = ""
    implementation: str = ""
    responsibilities: tuple[str, ...] = ()
    registry_ttl_seconds: int = 30
    rate_limit_requests: int = 200
    rate_limit_window_seconds: float = 10.0


def settings_from_env(service_name: str) -> Settings:
    return Settings(
        service_name=os.environ.get("SERVICE_NAME", service_name),
        service_url=os.environ.get("SERVICE_URL", ""),
        registry_url=os.environ.get("REGISTRY_URL", ""),
        location=os.environ.get("LOCATION", "local"),
        zone=os.environ.get("ZONE", os.environ.get("LOCATION", "local")),
        implementation=os.environ.get("IMPLEMENTATION", ""),
        responsibilities=tuple(env_csv("RESPONSIBILITIES")),
        registry_ttl_seconds=int(os.environ.get("REGISTRY_TTL_SECONDS", "30")),
        rate_limit_requests=int(os.environ.get("SSLE_RATE_LIMIT_REQUESTS", "200")),
        rate_limit_window_seconds=float(os.environ.get("SSLE_RATE_LIMIT_WINDOW_SECONDS", "10")),
    )


@dataclass(frozen=True)
class ConsensusSettings:
    node_id: str
    node_ids: tuple[str, ...]
    node_urls: dict[str, str]
    keys: dict[str, str]
    primary_id: str
    f: int
    byzantine_mode: str
    mode: str

    @property
    def n(self) -> int:
        return len(self.node_ids)


def consensus_settings_from_env(default_id: str = "node-0") -> ConsensusSettings:
    node_ids = env_csv("NODE_IDS", "node-0,node-1,node-2,node-3")
    urls = env_json("NODE_URLS", "{}")
    keys = env_json("NODE_KEYS", "{}")
    primary = os.environ.get("PRIMARY_ID", node_ids[0])
    return ConsensusSettings(
        node_id=os.environ.get("NODE_ID", default_id),
        node_ids=tuple(node_ids),
        node_urls=urls,
        keys=keys,
        primary_id=primary,
        f=int(os.environ.get("F", str(max(0, (len(node_ids) - 1) // 3)))),
        byzantine_mode=os.environ.get("BYZANTINE_MODE", ""),
        mode=os.environ.get("CONSENSUS_MODE", "pbft"),
    )
