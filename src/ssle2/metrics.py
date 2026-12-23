from prometheus_client import Counter, Gauge, Histogram

REQUESTS = Counter(
    "service_http_requests_total",
    "HTTP requests handled by the service.",
    ["service", "method", "route", "status"],
)
REQUEST_LATENCY = Histogram(
    "service_http_request_duration_seconds",
    "HTTP request duration in seconds.",
    ["service", "method", "route"],
)
SERVICE_HEALTH = Gauge(
    "service_health",
    "Whether the service is alive (1) or unavailable (0).",
    ["service"],
)
RATE_LIMITED_REQUESTS = Counter(
    "service_http_rate_limited_total",
    "HTTP requests rejected by the per-source rate limiter.",
    ["service", "source_ip"],
)
SECURITY_EVENTS = Counter(
    "service_security_events_total",
    "Security and tolerance events observed by the service.",
    ["service", "threat", "source_ip"],
)

BANK_OPERATIONS = Counter(
    "bank_operations_total",
    "Banking operations submitted through this API variant.",
    ["service", "op", "outcome"],
)

CONSENSUS_MESSAGES = Counter(
    "consensus_messages_total",
    "Consensus protocol messages emitted by this replica.",
    ["replica", "type"],
)
CONSENSUS_COMMITS = Counter(
    "consensus_commits_total",
    "Operations committed by this replica.",
    ["replica"],
)
CONSENSUS_LATENCY = Histogram(
    "consensus_commit_latency_seconds",
    "End-to-end consensus latency for committed operations.",
    ["replica"],
)

ROTATION_EVENTS = Counter(
    "mtd_rotations_total",
    "Rotation switches performed by the controller.",
    ["from_variant", "to_variant", "mode"],
)

REGISTRY_ENTRIES = Gauge(
    "registry_entries",
    "Number of live entries currently registered.",
)
REGISTRY_LOOKUPS = Counter(
    "registry_lookups_total",
    "Registry lookups served.",
    ["outcome"],
)
