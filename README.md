# SSLE Project #2 — Attack Tolerance Mechanisms for a Large-Scale Service-Oriented Architecture

> **Primary specification:** `Lesson13-Project2.pdf` (course "Security in Large Scale Systems", Week 13, Project #2, deadline **December 31**).
> **Course material for the two selected techniques:** Practical Guides 11–13 and lecture decks in `docs/references/` (`SSLE_Lesson11-Guide9_Paxos_v0.pdf`, `SSLE_Lesson12-Byzantine_v0.pdf`, `SSLE_Lesson13-Guide12_v0.pdf`, plus `Lesson12-Paxos.pdf`, `Lesson13-ByzantineFaults.pdf`, `Lesson14-MTD.pdf`; `Lesson15-SupplyChain.pdf` is unused).
> This README is the main project documentation and is updated whenever a significant decision or architectural change occurs.
> Sections marked **[Spec]** come from the PDF; sections marked **[Recommendation]** are engineering choices made for this project.

---

## 1. Project Overview and Purpose

**[Spec]** The objective of Project #2 is to **incorporate attack tolerance mechanisms that support a service-oriented architecture (SOA) that scales to large-scale**.

| Item | Value (from the PDF) |
|---|---|
| Delivery | Project #2 — Attack Tolerance Mechanisms |
| Deadline | December 31 |
| Effort budget | Remaining shared bank of hours for both projects, totaling **168 hours (~1 week)** |
| Evaluation split | **Report: 50%** — **Demo / Repositories: 50%** |
| Bonus | Integration with Project #1, worth **up to +3 units** |

The delivery consists of a report with the mandated structure, a reproducible repository, and a recorded demo video (Demo #2) showing that both tolerance mechanisms work.

## 2. Main Objectives

- **[Spec]** A service-oriented architecture with a demonstrable functional purpose, at scale.
- **[Spec]** Tolerance mechanisms for **exactly two faults** chosen from syllabus section 4; others only with supervisor confirmation.
- **[Spec]** Risk management and mitigation reasoning (attack surfaces, attack/defense trees) for the two tolerated faults.
- **[Spec]** Carryover from Project #1: scalable element identification/registration — physical/logical location, geographic location, delegated responsibilities, fast incident-source location.
- **[Spec]** Evaluation of the solution's effectiveness and scalability.
- **[Spec]** Optional bonus: integration with Project #1.

**Selected faults** (both on the syllabus list, so no supervisor confirmation is needed; see `docs/decisions/fault-choice.md`):

1. **Byzantine fault tolerance / distributed consensus** — implemented as the fixed-view PBFT normal-case protocol from Practical Guide 12, over a replicated banking ledger.
2. **Diversification / Moving Target Defense** — implemented as the Guide 13 technique family (rotation mechanism, library-change variant, OS-diversity variant, optional full code change) over a single banking API contract.

The two selected fault categories are exactly two. Guide 13's diversification techniques are **multiple techniques within the single MTD fault category**, never separate faults.

## 3. Features and Functionalities

1. A **banking ledger SOA** (accounts, deposits, withdrawals, atomic transfers, balances) — the workload both practical guides build on, giving consensus something critical to protect and MTD a real attack surface.
2. A **PBFT ledger as the single authoritative state** behind every MTD API variant: all mutation operations (`deposit`, `withdraw`, `transfer`) are submitted as authenticated client requests to the consensus cluster and only applied when committed; variant API implementations never mutate local balances independently. Reads are served through an f+1 matching-reply read path, so every variant — current or rotated — answers from the same committed state.
3. A **scalable element registry** with Project #1-compatible contract plus zone, physical/logical location, implementation variant and delegated responsibility, and incident-source lookup.
4. **Tolerance mechanism #1 (BFT):** a four-replica, fixed-view PBFT cluster (n = 4, f = 1) tolerating one equivocating/lying/silent replica without ledger divergence.
5. **Tolerance mechanism #2 (MTD):** a rotation mechanism over three variants of the same API contract (two implementations, one of them on two operating systems), so an attack that succeeds against one implementation stops working after rotation while legitimate traffic continues without lost or duplicated transactions.
6. **Adversary tooling:** an equivocation harness for the BFT demo and an exploit script for a seeded, implementation-specific vulnerability used in the MTD demo.
7. **Evaluation harnesses** producing the report's effectiveness and scalability evidence from scripted runs.

## 4. Functional Requirements

| ID | Requirement | Source |
|---|---|---|
| FR-1 | Banking services expose deposit/withdraw/transfer/balance with no-negative-balance and atomic-transfer rules. | Guides 11–13 workload |
| FR-2 | Elements register scalably with physical/logical placement, geographic zone, delegated responsibility and implementation identity; incident sources are locatable quickly. | Spec (Proj #1 carryover) |
| FR-3 | Exactly two syllabus fault categories are tolerated by explicit mechanisms. | Spec |
| FR-4 | Ledger mutations are valid only under PBFT commitment with n = 3f+1 replicas (n = 4, f = 1). | Guide 12 |
| FR-5 | Each mechanism is demonstrated against a concrete threat, including exploitation without the mechanism and tolerance with it. | Spec (Demo Strategy) |
| FR-6 | The report follows the mandated structure (State of the Art removed). | Spec |
| FR-7 | Effectiveness and scalability are evaluated with reproducible measurements. | Spec |
| FR-8 | The demo is delivered as a video covering the six mandated beats per mechanism. | Spec |
| FR-9 | (Bonus) Project #1 integration, optional and removable. | Spec (bonus) |

## 5. Non-Functional Requirements

- **Scalability [Spec]:** scripted scale-out evidence (commit latency, throughput, registry lookup latency vs fleet size).
- **Effectiveness [Spec]:** each fault scenario ends in a recorded tolerance verdict.
- **Reproducibility [Spec, implied by graded repositories]:** one-command bring-up on a clean machine.
- **Honest analysis [Spec]:** limitations — including the fixed-view liveness limitation and any scoped-out Guide 13 technique — are documented explicitly.
- **Maintainability, least privilege, secure defaults [Recommendation].**

## 6. Technology Stack

**[Recommendation]** Python-only; no external consensus library. Choices track the practical guides and Project #1's conventions.

| Concern | Choice | Rationale |
|---|---|---|
| Language/runtime | Python 3.11+ | Same family as Project #1 (bonus reuse) and sufficient for a four-replica PBFT demo. |
| Web stack (variant P, consensus nodes, registry, controller) | FastAPI + Uvicorn, httpx clients, prometheus-client | Project #1 conventions; the guide's PBFT is protocol work, not framework work. |
| Web stack (library-change variant L) | Flask + waitress | Guide 13's library-change technique, implementing the identical API contract. |
| OS diversity (variant O) | Same application built on a different base image (python:3.12-alpine vs python:3.12-slim) | Guide 13's OS-diversity technique, implemented as Dockerfiles rather than new code. |
| Consensus (fault #1) | **In-repo fixed-view PBFT normal-case protocol** (n = 4, f = 1): PRE-PREPARE/PREPARE/COMMIT with pairwise HMAC authentication (one key per pair of replicas), votes matched by (view, sequence, digest), one vote per sender, commit at 2f+1 matching COMMITs, client acceptance at f+1 matching replies, transaction-ID exactly-once execution and replay rejection | Implements exactly the protocol Guide 12 teaches; avoids polyglot BFT-library integration risk inside the deadline. |
| MTD (fault #2) | Rotation controller + diversified variants of one contract | Guide 13 techniques; the authoritative PBFT ledger sits behind all variants. |
| Registry | Custom FastAPI service, Project #1-compatible contract extended with zone/location/responsibility/implementation fields | Implements FR-2; keeps Project #1 read-only and integration optional. |
| Packaging | Docker + Docker Compose; three zone networks model geographic zones | Reproducible single-host deployment; containers match the spec's logical-location language. |
| Observability | Prometheus (optional profile) + curl queries over `/metrics` | Sufficient evidence for report and video; Grafana and gateways dropped as non-graded overhead. |
| Tests | pytest with in-memory transports and fault injections | Gates every roadmap step. |

## 7. System Architecture

```
                        clients / demo & eval scripts
                                   │
                 ┌─────────────────▼──────────────────┐
                 │ rotation controller ("bank-api")   │  stable name; switches variant,
                 │ drain + registry-first swap        │  records active implementation
                 └───────┬───────────────┬────────────┘
                         │               │
        ┌────────────────▼───┐   ┌───────▼──────────────┐   ┌──────────────────────┐
        │ variant P: FastAPI │   │ variant L: Flask     │   │ variant O: Alpine img │
        │ (library baseline) │   │ (library change)      │   │ (OS diversity)        │
        └────────────────┬───┘   └───────┬──────────────┘   └──────────┬───────────┘
                         │  all variants: same API contract, mutations forwarded to PBFT,
                         │  reads via f+1 matching replica replies
         ┌───────────────▼──────────────────────────────────────────────┐
         │ PBFT consensus cluster: 4 ledger replicas across zone-a/b/c  │
         │  view 0 fixed primary; node-3 is Byzantine in demo overlay│
         │  authoritative banking ledger: committed operation log       │
         └──────────────────────────────────────────────────────────────┘
   ┌─────────────────────┐                        ┌────────────────────────────┐
   │ registry            │ name, url, location,   │ adversary tooling (scripts)│
   │ (Proj#1-compatible  │ zone, implementation,   │ equivocation harness,      │
   │  contract + fields) │ responsibility, TTL;    │ seeded-vuln exploit        │
   └─────────────────────┘ incident-source lookup └────────────────────────────┘
```

Component responsibilities:

- **Consensus replicas (4):** run the fixed-view PBFT normal case and the banking ledger; expose committed-state endpoints (`/state/*`) used by the read path, harnesses and ledger-digest comparisons. One replica can be started with `BYZANTINE_MODE=lie|equivocate|silent`, and the whole cluster can run in `CONSENSUS_MODE=vulnerable` (each node applies whatever it is told) to demonstrate the untolerated fault.
- **Banking API variants (P/L/O):** identical contract (`POST /deposit`, `/withdraw`, `/transfer`, `GET /balance`, `/healthz`, `/metrics`); mutations carry a client-generated transaction ID and are submitted to the PBFT primary; no variant holds independent mutable balance state.
- **Rotation controller:** fronts the variants under the stable service name; performs drain-then-swap rotation, updates the registry entry (implementation, endpoint) so the active variant is always identifiable, and supports deterministic/randomized selection with fixed/jittered intervals.
- **Registry:** Project #1-compatible endpoints (`/register`, `/heartbeat/{name}`, `/unregister/{name}`, `/services[/{name}]`) with TTL purging, extended fields (`zone`, `location`, `implementation`, `responsibilities`), and `/locate` for incident-source resolution.
- **Adversary tooling:** the equivocation harness (conflicting amounts for one transaction ID across two nodes) and the seeded-vulnerability exploit (below).

**Seeded vulnerability — qualification.** The MTD exploitation demo uses a **deliberately seeded, implementation-specific defect** present only in variant L (an unrestricted debug file-read endpoint). It stands in for a library/ or implementation-specific CVE: its purpose is to make "attack succeeds against one implementation" observable. It is not a real vulnerability of Flask, is disclosed as seeded in the report and demo, and the debug endpoint exists only in the variant built for this demonstration.

## 8. Report Structure (mandated by the PDF)

1. Introduction
2. ~~Relevant State of the Art~~ — removed by the spec
3. Service Architecture Used (banking ledger SOA; functional purpose)
4. Risk Management and Mitigation for the two tolerated faults (attack surfaces, attack/defense trees)
5. Approach to the two faults (fixed-view PBFT; Guide 13 diversification techniques behind one rotation mechanism)
6. Evaluation of effectiveness and scalability
7. Conclusions, including limitations and future work

## 9. Demo Script Outline (per the PDF's Demo Strategy)

For each mechanism the video covers: the threat; why it is relevant to this banking SOA; how it is exploited live (vulnerable baseline / static single implementation); what the tolerance mechanism is; why it works; practical validation that it works (recorded runs of the scripted scenarios).

**BFT guarantees stated precisely in the report.** With n = 4 replicas and f = 1 Byzantine replica, the implementation provides **safety**: correct replicas never commit different operations at the same sequence number, and their ledgers cannot diverge. The argument is quorum intersection: any two commit certificates consist of 2f+1 = 3 matching COMMIT votes; two such sets intersect in at least 2·(2f+1) − n = 2f+2 − f−1 ≥ f+1 = 2 replicas, so at least one **correct** replica belongs to both; a correct replica sends exactly one COMMIT vote per (view, sequence) pair, matching a single digest, so a conflicting digest cannot gather a second certificate. Prepared certificates intersect the same way (PREPARE quorum 2f from distinct backups plus the primary's PRE-PREPARE), which is what prevents a Byzantine replica or primary from smuggling two digests through the same sequence slot. **Limitations stated equally precisely:** the implementation runs the normal-case protocol in a **fixed view**; there is no view-change protocol, so a silent or equivocating primary can halt progress (liveness loss) while safety is preserved — ledgers remain consistent and no wrong operation commits. Rotating the primary after a timeout alone would not restore proven liveness, so recovery is an operator reconfiguration (redeploy with a different primary) and is documented as such. Replay and duplicate execution are prevented by transaction-ID checks against the committed log.

## 10. Directory Structure

```
projeto2/
├── README.md, TODO.md, AGENTS.md
├── Lesson13-Project2.pdf            # original specification — DO NOT MODIFY
├── docs/
│   ├── references/                  # Practical Guides 11–13 + lesson decks (read-only)
│   ├── decisions/                   # ADRs
│   └── report/                      # report sources and captured evaluation data
├── src/ssle2/                       # application package
│   ├── bank.py                      # ledger state machine (pure logic)
│   ├── pbft.py                      # fixed-view PBFT engine (transport-agnostic)
│   ├── consensus_node.py            # replica service (HTTP transport, Byzantine modes)
│   ├── bank_api.py                 # variant P (FastAPI)
│   ├── variant_flask.py            # variant L (library change) + seeded defect
│   ├── rotation.py                  # rotation controller
│   ├── registry.py                  # registry service
│   ├── observability.py, metrics.py, config.py, consensus_client.py
├── tests/                           # unit + scenario tests (fault injection, rotation)
├── scripts/                         # BFT/MTD demo harnesses, exploit, load client, eval
└── deploy/                          # compose topology, Dockerfiles (slim/alpine), prometheus config
```

## 11. Project #1 Integration (optional bonus)

Project #1 lives at `~/Documents/ssle/projeto` (threat detection/monitoring/prevention) and is **strictly read-only**. Verified facts used here: its registry contract (`/register`, `/heartbeat/{name}`, `/unregister/{name}`, `/services` with TTL purge), middleware conventions (`/healthz`, `/metrics`, per-IP rate limiting), metric families (`service_http_requests_total`, `service_security_events_total{service,threat,source_ip}`, …) and structured log markers (`SSLE_RATE_LIMIT`, `SSLE_SECURITY_ALERT <threat>`), plus its Incus/K3s/Wazuh lab.

**What it does.** Project 1 detects, Project 2 locates and tolerates. An edge running Project 1's unmodified middleware protects `bank-api`; its alert rules fire on a known attack (Shellshock); a responder resolves the element through the registry and rotates away from the variant being probed. The bank then no longer runs the implementation the attacker was working on, including for exploits that Project 1 has no rule for.

The demo needs a copy of Project 1 and the virtual environment from Section 13. By default it looks for Project 1 in `../projeto`; `P1_PATH` points it elsewhere:

```bash
git clone https://github.com/PedroMarques24/ssle_projeto1.git ../projeto   # if not already there
./scripts/demo_integration.sh            # P2 only, both, P1 only; about 1.5-2 min plus the image build
P1_PATH=/path/to/projeto ./scripts/demo_integration.sh --yes --trials 3 --out DIR
```

Result with rotation every 30 s (`docs/report/data/integration-2026-12-26/`): exploitable for 30 s with Project 2 only, 8-21 s with both (four trials), and the whole 40 s observation with Project 1 only. The delay varies because Project 1's rules are evaluated every 15 s.

The integration is an overlay (`deploy/compose.p1.yaml`) that the core never uses; Project 1's directory is only read. Wazuh is not running: the demo only checks that the edge's log line matches the text of Project 1's rule 100220. Design and limits: `docs/decisions/integration-p2-p1.md`.

## 12. Environment and Configuration

- Linux host, Docker + Docker Compose v2; Python 3.11+ with the repo venv for tests.
- Key environment variables (all defaulted): `SERVICE_NAME`, `SERVICE_URL`, `REGISTRY_URL`, `REGISTRY_TTL_SECONDS`, `LOCATION`, `ZONE`, `RESPONSIBILITIES`, `IMPLEMENTATION`; consensus: `NODE_ID`, `NODE_IDS`, `NODE_URLS`, `PRIMARY_ID`, `BYZANTINE_MODE`, `CONSENSUS_MODE`, `NODE_KEYS` (JSON map from each peer to the HMAC key shared with that peer only; a replica refuses to start if a peer key is missing); rotation: `VARIANTS`, `ROTATION_MODE` (`manual|deterministic|randomized`), `ROTATION_INTERVAL_SECONDS`, `ROTATION_JITTER_SECONDS`, `ROTATION_TOKEN` (required in the `X-Rotation-Token` header of `POST /rotate`; when empty, rotation on request is refused; `?avoid=<variant>` excludes a variant); variant L: `SEEDED_DEFECT` (`1` exposes the seeded `/debug/fs`; off by default); demo overlay only: `DEMO_CONSENSUS_MODE`, `DEMO_NODE0_MODE`, `DEMO_NODE3_MODE` (see `deploy/compose.demo.yaml`); responder (Project 1 overlay only): `ALERTS_URL`, `CONTROLLER_URL`, `HANDLED_ALERTS`, `RESPONSE_COOLDOWN_SECONDS`, `QUARANTINE_SECONDS`; bank API: `CONSENSUS_URLS`, `PRIMARY_URL`, `F`.
- No hardcoded service addresses in application code; discovery and incident location go through the registry.

## 13. Installation and Setup

```bash
# tests (gate for every roadmap step)
python3 -m venv .venv && . .venv/bin/activate
python -m pip install -e '.[test]'
python -m pytest -q

# full topology (three zone networks, 4 PBFT replicas, variants P/L/O, controller, registry)
docker compose -f deploy/compose.yaml up --build -d
# the same, rotating on an unpredictable schedule (the default mode only rotates on request, with a token)
ROTATION_MODE=randomized docker compose -f deploy/compose.yaml up --build -d

# complete demonstration: adds the adversary overlay, checks every step, tears down (1-2 min)
./scripts/demo_full.sh                          # --yes: no pauses; --out DIR: save the evidence

# optional observability profile
docker compose -f deploy/compose.yaml --profile obs up -d
```

The default topology is honest: no Byzantine replica, no seeded defect, and only the registry (5050) and the `bank-api` controller (5300) are published. `deploy/compose.demo.yaml` adds the adversary and the loopback-only ports the harnesses need; never use it as a deployment.

Harnesses (see `scripts/`), all run by `demo_full.sh` except `demo_bft.py`:

- `demo_bft_network.py` — BFT over HTTP against the real replicas: divergence without consensus, then the same attack against PBFT with a lying, silent, equivocating or no faulty replica.
- `demo_mtd.py` — exploit working on the static deployment and blocked after rotation; concurrent load across rotations; replay through another variant.
- `eval_scalability.py` — registry lookup latency against fleet size; API latency and throughput against client concurrency.
- `demo_bft.py` — in-process simulation: replay, and message count for n = 4, 7, 10.

Evidence in `docs/report/data/`:

| Folder | Provenance |
|---|---|
| `containerized-2026-12-26/` | Real containers, written by `demo_full.sh --out` |
| `containerized-2026-12-26-clean-clone/` | The same script from a clean clone of commit `05796be`, with the machine also in use |
| `integration-2026-12-26/` | Real containers with Project 1, written by `demo_integration.sh --out` |
| `integration-2026-12-26-clean-clone/` | The same script from a clean clone of commit `04473d7` |
| `simulation-2026-12-26/` | In-process simulation |
| `containerized/`, `*.json` | Earlier runs, before the 2026-12-26 fixes; `containerized/bft.json` is an in-process simulation. Kept for history, not for the report. |

Without Docker, similar runs are possible locally, but they are not container evidence: `python scripts/demo_bft.py` runs the BFT scenarios in-process, and `python scripts/local_topology.py` starts the full service set (registry, four PBFT replicas, variants P/L, rotation controller) as local processes and executes the MTD demo and the scalability evaluation against it, writing to `logs/local-topology/`.

## 14. Testing Strategy

- **Unit:** ledger rules (negative-balance rejection, transfer atomicity, txn-ID idempotence); PBFT engine over an in-memory transport — honest commit at n=4, lying replica (tampered digests ignored, commit completes among correct replicas), equivocating primary (no commit, safety preserved), silent backup (commit completes), replayed request (applied once).
- **Integration/scenario:** ASGI-level tests of the banking API read/write paths through the PBFT client; rotation controller drain-then-swap with zero lost/duplicated tagged transactions; exploit succeeds against variant L's endpoint and fails through the controller once rotated; registry compatibility with Project #1's contract.
- **Evaluation harnesses:** scripted runs whose raw outputs are archived under `docs/report/` for the report's evidence.

## 15. Security Considerations

- Pairwise HMAC authentication of consensus messages: each key is known only to the two replicas it links, and the MAC covers sender and recipient, so a Byzantine replica cannot forge another replica's votes. Messages from any view other than the fixed one are rejected. One vote per sender per (view, sequence, digest); conflicting proposals at a slot are rejected.
- Adversary tooling is script-level and clearly labeled; the seeded debug endpoint and the Byzantine replica are enabled only by `deploy/compose.demo.yaml`, and the endpoint is disclosed as seeded.
- Rate-limited, input-validated HTTP surfaces following Project #1 conventions; no secrets in code (keys come from environment/configuration for the lab topology).
- Least-privilege containers; the evaluation profile never exposes the seeded endpoint outside the demo topology.

## 16. Deployment Strategy

Compose-only on the critical path: `deploy/compose.yaml` is the graded bring-up artifact, with an optional `obs` profile for Prometheus. K3s/Incus deployment is an optional stretch documented in ADRs only after both mechanisms pass their demonstrations. Submission means repository + report PDF + demo video, reproducible on a clean machine.

## 17. Assumptions, Fallbacks and Open Questions

Assumptions:

1. Zones are modeled as Compose networks on a single host; the spec's container/VM logical-location language covers this. K3s adds optional geographic realism, not a requirement.
2. Evaluation evidence is experimental (scripted measurements), not formal proof.
3. Faults outside the syllabus list are not attempted, so no supervisor confirmation is needed.
4. The seeded vulnerability is disclosed as an implementation-specific stand-in for a library CVE, not a claimed real-world vulnerability.
5. **Authoritative state:** the PBFT ledger is the only mutable balance state; every variant serves reads from committed state and routes mutations through consensus.

Guide 13 techniques delivered: rotation, library change and OS diversity. The fourth, full code change (a rewrite in another language), is not implemented and is stated as a limitation in the report.

Open questions (tracked in `TODO.md`): demo video length limit; integration depth and environment (Q7/Q8) if the bonus window opens.

## 18. Project #1 Location

`~/Documents/ssle/projeto` — read-only reference for the optional bonus integration (Section 11).
