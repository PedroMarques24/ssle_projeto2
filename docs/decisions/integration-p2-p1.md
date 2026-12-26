# ADR — Integration with Project 1: detection triggers tolerance

**Date:** 2026-12-26  
**Status:** Decided. Optional; the core does not depend on it.

## Context

Project 1 recognises known attacks but cannot stop an exploit it has no rule for. Project 2 limits how long an exploit works but does not know when it is under attack. The integration should make each cover the other's gap, without changing Project 1's files.

## Decision

`deploy/compose.p1.yaml` adds, on top of the core topology:

1. **Edge** (`deploy/p1/edge.py`): a proxy that takes over the public address of `bank-api` and runs Project 1's middleware from Project 1's own image.
2. **Prometheus** with Project 1's `alerts.yml`, mounted read-only.
3. **Responder** (`src/ssle2/responder.py`): on a firing alert, calls the registry's `/locate`. If the element is a rotation target, it rotates away from the variant being probed; otherwise it only records the location.
4. Project 1's `ingestion` and `storage`, registered in Project 2's registry.

An attacker can raise alerts on purpose. Responses are therefore limited to one per element per 60 s, and a probed variant stays excluded for 10 minutes.

## Reused from Project 1, unmodified

| Asset | Use |
|---|---|
| `app/observability.py` | Shellshock detection, rate limit, metrics and logs at the edge |
| `app/ingestion.py`, `app/storage.py` | Second element group in the shared registry |
| `prometheus/alerts.yml` | Alert rules for both projects |
| Registry contract | Project 1 services register without changes |
| `wazuh/local_rules.xml` | Rule 100220 checked by text match against the edge's log line |

## Consequences

- Deleting `deploy/compose.p1*.yaml`, `deploy/p1/`, `src/ssle2/responder.py`, `scripts/demo_integration.*` and `tests/test_responder.py` removes the integration completely.
- The response is as slow as Project 1's rules, which are evaluated every 15 s and need a rising counter. It helps only when the rotation interval is longer than that delay.
- An attacker who never triggers a known signature is not detected; scheduled rotation still applies.
- The quarantine binds the responder only: scheduled rotation can still activate a probed variant.

## Alternatives considered

- **Copying Project 1's detection into Project 2:** duplicates code and shows no integration.
- **Live Wazuh and K3s:** needs the shared lab and more memory. Optional later step, only with the user's agreement.
