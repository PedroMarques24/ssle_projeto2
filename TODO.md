# TODO.md — Implementation Roadmap

Single source of progress for SSLE Project #2 (Attack Tolerance Mechanisms). Priorities: **C = Critical**, **H = High**, **M = Medium**, **L = Low**. Checkboxes are updated only after verified completion. Deadline **December 31**; plan assumes ~7 focused hours/day.

Selected faults: **fixed-view PBFT (Guide 12)** and **MTD diversification (Guide 13)** behind one banking-ledger SOA. The authoritative ledger is the PBFT state behind all MTD variants; Guide 13's techniques count as one fault category.

---

## Phase 0 — Decisions and supervisor alignment

- [x] **0.1 Record the two tolerated faults** (C) — BFT (fixed-view PBFT, n=4/f=1) + MTD (Guide 13 techniques). Both are on the syllabus list; no supervisor approval required. ADR: `docs/decisions/fault-choice.md`. 2026-12-24.
- [x] **0.4 Define the SOA's functional purpose** (H) — banking ledger service (deposit/withdraw/transfer/balance) per Practical Guides 11–13; PBFT ledger is the authoritative state behind every API variant.
- [x] **0.5 Record the guide-based technique decisions** (H) — in-repo fixed-view PBFT instead of an external BFT library; rotation + library-change + OS-diversity variants with an optional full-code-change variant; endpoint/secret rotation dropped from the MTD claim. Outcome: README §6–§9; decision log below.

## Phase 1 — Architecture and risk analysis

- [x] **1.1 Document the system architecture** (C) — components, zones, registry/naming with location/zone/responsibility/implementation, incident-source lookup. Outcome: README §7.
- [x] **1.2 Record the attack/defense reasoning skeleton** (C) — attack trees to be finalized with report figures; demo scenarios per fault fixed (equivocation for BFT; seeded implementation-specific defect for MTD). Outcome: README §7/§9; report trees pending in Phase 6.
- [x] **1.3 Finalize the technology stack** (C) — Python-only, FastAPI/Flask variants, Prometheus optional profile, Compose-only critical path. Outcome: README §6.
- [x] **1.4 Define the evaluation plan** (H) — BFT: honest commit, equivocation tolerance, silent backup, silent/equivocating primary (safety-only), replay rejection, message counts and latency. MTD: exploit before rotation, failure after rotation, zero lost/duplicated transactions, downtime/transition overhead, deterministic vs randomized policies, registry variant identification. Outcome: README §9/§14, scripts.
- [x] **1.5 Define the adversary model** (H) — Byzantine modes (`lie|equivocate|silent`), vulnerable baseline mode, seeded-vulnerability exploit script (disclosed as seeded). Outcome: README §7.

## Phase 2 — Project setup and baseline SOA

- [x] **2.1 Initialize package, tests and tooling** (C) — `src/ssle2/`, `pyproject.toml`, pytest. Gate: clean `pip install -e '.[test]'` and passing suite.
- [x] **2.2 Banking ledger state machine with unit tests** (C) — balance rules, atomic transfers, txn-ID exactly-once. Gate: tests green.
- [x] **2.3 Registry service with Project #1-compatible contract** (C) — superset fields (zone, location, implementation, responsibilities), TTL purge, incident-source `/locate`. Gate: contract tests incl. Project #1-style registration round-trip.
- [x] **2.4 Variant P banking API (FastAPI)** (C) — mutations to consensus, reads via f+1 matching replies, middleware conventions (`/healthz`, `/metrics`, rate limit, `SSLE_*` logs). Gate: end-to-end banking round-trip through PBFT under pytest.
- [x] **2.5 Compose topology** (C) — three zone networks, 4 replicas, variants P/L/O, rotation controller, registry; slim + Alpine Dockerfiles; optional Prometheus profile. Gate: `docker compose config` validates (verified; image builds require the Docker daemon — see 6.4 note).

## Phase 3 — Tolerance mechanism #1: fixed-view PBFT

- [x] **3.1 PBFT engine over in-memory transport** (C) — PRE-PREPARE/PREPARE/COMMIT, pairwise HMAC auth, votes matched by (view, seq, digest), one vote per sender, prepared at 2f PREPAREs from distinct backups, commit at 2f+1 matching COMMITs, client acceptance at f+1 replies, sequential apply. Gate: honest commit at n=4.
- [x] **3.2 Byzantine fault injections as tests** (C) — lying replica (tampered digest ignored; commit completes), silent backup (commit completes), equivocating primary (no commit; ledgers consistent — documented liveness limitation), replayed request (applied once). Gate: all scenario tests green.
- [x] **3.3 Vulnerable baseline + equivocation harness** (C) — `CONSENSUS_MODE=vulnerable` nodes apply directly; script sends conflicting amounts for one txn ID to two nodes and reports divergent ledger digests. Gate: `scripts/demo_bft.py` records divergence then tolerance.
- [x] **3.4 BFT measurements** (H) — commit latency, message counts per phase, ledger digest equality across replicas. Gate: harness emits JSON for `docs/report/`.

## Phase 4 — Tolerance mechanism #2: MTD diversification (single fault category)

- [x] **4.1 Rotation mechanism** (C) — drain-then-swap controller behind the stable `bank-api` name, registry-first updates, manual + scheduled rotation (deterministic/randomized selection, fixed/jittered intervals). Gate: rotation test with zero lost/duplicated tagged transactions.
- [x] **4.2 Library-change variant L** (C) — Flask + waitress implementation of the identical contract over the same PBFT ledger. Gate: contract parity tests.
- [x] **4.3 OS-diversity variant O** (C) — Alpine image (`python:3.12-alpine`, Alpine Linux 3.25.1, 82.3 MB) built and confirmed running in containers (`bank-api-o` container: `NAME="Alpine Linux"`); diversity recorded in registry (`implementation: fastapi-alpine`, `zone: zone-a`). Gate: verified in containerised deployment 2026-12-24.
- [x] **4.4 Seeded implementation-specific defect + exploit** (C) — unrestricted debug file-read endpoint in variant L only; exploit script proves success against the static variant and failure after rotation; disclosed as seeded everywhere it appears. Gate: `scripts/demo_mtd.py` records pre/post-rotation outcomes.
- [x] **4.5 MTD measurements** (H) — rotation downtime, failed/lost/duplicated request counts, policy comparison (deterministic vs randomized), registry identification of the active implementation. Gate: harness emits JSON for `docs/report/`.
- [ ] *(dropped 2026-12-26: future work in the report)* **4.6 Optional full-code-change variant (Go/Node)** (L) — only after 4.1–4.5 are validated and time remains; adds the fourth Guide 13 technique to the rotation.

## Phase 5 — Project #1 integration (optional; hard drop-dead Dec 29)

- [x] **5.2 Registry-contract compatibility with Project #1** (H) — Project #1-style registration round-trip test against the Project #2 registry (read-only inspection of Proj #1; no Proj #1 changes). Gate: test green.
- [x] **5.3 Emit tolerance events in Project #1's observability style** (M) — `SSLE_TOLERANCE` log lines (engine, rotation controller, vulnerable baseline) and Prometheus counters asserted live: `service_security_events_total{threat="byzantine"}`, `consensus_*`, `mtd_rotations_total`. Gate: metric assertions in live tests (verified).
- [x] **5.6 Incident-location bridge demo script** (M) — done 2026-12-26: `scripts/demo_integration.sh`, evidence in `docs/report/data/integration-2026-12-26/`. Original scope: — detection-style event resolved via registry `/locate` to element, zone and implementation, answered by an MTD rotation. `demo_mtd.py` already records `/locate` output before/after rotation; the full detection-triggered script is pending. Gate: scripted end-to-end run captured.
- [ ] *(dropped 2026-12-26: live Wazuh is out of scope; a test checks the log line against Project 1's rule)* **5.5 Wazuh rules artifact** (L) — ready-to-push file owned by this repo; pushing to the shared manager requires explicit user authorization and never blocks the core demo.
- [ ] **5.9 Report/demo bonus segment** (L) — report section done (5.6), video segment pending; only if the above pass before the drop-dead.

## Phase 6 — Evaluation, report, demo, submission (final two days protected)

- [x] **6.1 Scalability harness** (C) — registry lookup latency vs fleet size (sweeps at 10/14/18 registered elements), banking-API commit latency/throughput, replica state digest; outputs archived to `docs/report/data/` (local-process run) and `docs/report/data/containerized/` (container run). **Container results: mean 185 ms, p95 229 ms, 5.4 ops/s, 0 failures; registry locate ~2–3 ms across fleets of 10–18 elements.** Verified runs: BFT PASS, MTD PASS, eval exit 0 (both local-process and containerised).
- [x] **6.2 Report** (C) — PDF (`docs/report/report.pdf`); all mandated sections present (Introduction; Service Architecture; Risk Management and Mitigation with attack/defense trees for both faults; Approach to the two faults with PBFT safety argument and liveness limitation; Evaluation with containerised evidence; Conclusions with honest limitations); compiled clean from `docs/report/report.tex`. 2026-12-24.
- [ ] **6.3 Demo #2 video** (C) — six mandated beats per mechanism, including the fixed-view limitation and rotation continuity evidence; disclose the seeded vulnerability.
- [x] **6.4 Clean-machine reproducibility freeze** (C) — fresh venv install (`25/25` tests), `docker compose build` from scratch → both images, `docker compose up -d` → all 9 containers healthy, BFT PASS + MTD PASS in containers, `docker compose down -v` → clean host. `.gitignore` added. Project #1 unchanged. Verified 2026-12-24.
- [ ] **6.5 Submit before December 31** (C).

## Gates and contingencies

- **Gate BFT (Dec 25/26):** honest commit at n=4 plus all fault-injection tests must pass; otherwise freeze protocol work and document limitations (safety preserved, liveness dependent on a correct primary).
- **Gate MTD (Dec 28):** rotation + library + OS variants validated with zero lost/duplicated transactions; otherwise fall back to rotation + OS diversity and state explicitly in the report that this **does not meet Guide 13's three-technique objective**.
- **Integration drop-dead (Dec 29):** unfinished Phase 5 items are cut, not carried into the report/video days.
- **Final two days protected:** no new implementation after Dec 29 except fixes blocking reproducibility.

## Open questions

- **Q-Format:** Video length limit — unknown. (Report language is English.)
- **Q7** Bonus integration depth (observability conventions vs full detect→locate→tolerate script) — decide only inside the Phase 5 window.
- **Q8** Bonus demo environment (shared lab vs Compose-only) — decide with Q7.

## Technical decisions log

- 2026-12-23 — Stack aligned with Project #1 (Python, FastAPI, prometheus-client) for bonus reuse; gRPC dropped.
- 2026-12-23 — Integration strategy: compatible contracts + shared observability conventions; Project #1 strictly read-only.
- 2026-12-24 — BFT implemented as Guide 12's fixed-view PBFT normal case in-repo (n=4, f=1); no external BFT library; quorum rules per guide (prepare 2f, commit 2f+1, client f+1); safety argument documented; liveness limitation stated.
- 2026-12-24 — Workload fixed as the guides' banking ledger; the PBFT ledger is the single authoritative state behind all MTD API variants (variants forward mutations, serve reads via f+1 replies).
- 2026-12-24 — MTD scope rewritten to Guide 13 techniques: rotation mechanism, library-change variant (Flask), OS-diversity variant (Alpine image), optional full code change; endpoint/secret rotation removed from the MTD claim.
- 2026-12-24 — Seeded implementation-specific defect in variant L disclosed as a stand-in for a library CVE; two-technique fallback explicitly recorded as not meeting Guide 13's three-technique objective.
- 2026-12-24 — Implementation: 25/25 tests pass; BFT PASS, MTD PASS locally; `docker compose config` validates.
- 2026-12-24 — Containerised validation: both images built (slim 152 MB, Alpine 3.25.1 82 MB); full Compose topology deployed (9 containers, 4 networks); all health endpoints green; BFT harness PASS (baseline diverged, lying replica tolerated + correct replicas agree + Byzantine node diverged, silent backup committed, equivocating primary stalled with safety intact, replay applied once); fixed-view liveness limitation demonstrated live (503 on deposit, all 4 digests equal); MTD harness PASS (exploit direct vs variant L, rotation 17 ms, 20 ops/0 failed/0 lost/0 duplicated); Alpine OS diversity confirmed inside running container; scalability exit 0 (mean 185 ms, p95 229 ms, 5.4 ops/s, registry locate ≈2–3 ms at fleets 10–18); containerised evidence archived under `docs/report/data/containerized/`.
- 2026-12-26 — Correctness fixes after an independent audit, each with regression tests (37/37 pass; checked in a 9-container Compose run): (1) consensus authentication changed from one key table shared by all replicas to pairwise keys, because any replica could forge the others' votes; (2) messages from a view other than the fixed one are rejected, because a Byzantine primary could otherwise make correct replicas diverge; (3) deterministic/manual rotation is now round-robin, because it previously alternated FastAPI and Flask and never selected Alpine; (4) the Flask variant registers itself, `bank-api` names its active variant from startup, and elements re-register after a registry restart. ADR: `docs/decisions/consensus-authentication.md`. Evidence archived before this date predates these fixes.
- 2026-12-26 — Demo repaired and validated on containers: `demo_full.sh` passes end to end (60 s), stops at the first failed check and always tears down. Adversary (lying replica, seeded defect, extra ports) moved from `compose.yaml` to `compose.demo.yaml`. The rotation controller now forwards asynchronously and holds new requests while it drains; before, it handled one request at a time, so draining was never exercised. The PBFT engine now protects its state with a lock. Results (`docs/report/data/containerized-2026-12-26/`, 2 vCPU): 60 concurrent deposits over 3 rotations, 0 failed/lost/duplicated, new requests held 188–243 ms under load; lying-replica commit latency 83 ms mean, 27 messages/op (24 honest); 11.2 to 17.7 ops/s for 1 to 8 clients; registry `/locate` about 1.5 ms from 9 to 209 elements. 40/40 tests pass.
- 2026-12-26 — Report corrected against the 2026-12-26 evidence: Guide 13 techniques are rotation, library change and OS diversity (the FastAPI baseline no longer counts as a full code change); simulation and container results are labelled; attack and defense trees, authentication, scalability and limitations rewritten.
- 2026-12-26 — `POST /rotate` was public and unauthenticated on the published port, so an attacker could bring the vulnerable variant back. It now requires `ROTATION_TOKEN` and is refused when no token is configured; `?avoid=` excludes named variants. Mode and interval can be set when starting `compose.yaml`; scheduled random rotation checked on containers. 49/49 tests pass and `demo_full.sh` passes. A fresh clone of commit `3c1662f` passed setup, tests and demo before this change.
- 2026-12-26 — Project 1 integration (optional overlay, ADR `docs/decisions/integration-p2-p1.md`): Project 1's unmodified middleware and alert rules detect, the registry locates, MTD rotates away from the probed variant. Exposure with a 30 s rotation interval: 30 s without Project 1, 8-21 s with it over four recorded trials (19 s in an earlier unrecorded one), never ending with Project 1 alone. 56/56 tests pass. Clean clones of `05796be` (core) and `04473d7` (core and integration) passed setup, tests and demos. Still open: 5.9 video segment, optional live Wazuh.
- 2026-12-26 — Report trees redrawn as one attack-defense tree per fault, in the notation of the example on slide 6 of the specification (green rectangles defend, red ellipses attack, dotted edges counter, an arc marks AND), because the notation was criticised in the Project 1 report.
- 2026-12-26 — Final check on a clean clone of `c3c248e`: 56/56 tests, `demo_full.sh` and `demo_integration.sh` pass, nothing left running, Project 1 unchanged.

## Known risks

- **R-A PBFT bookkeeping** (High) — mitigated by transport-agnostic engine + scenario tests per guide quorum rules.
- **R-B Rotation exactly-once** (Medium) — mitigated by tagged load client and txn-ID idempotence assertions.
- **R-C Evaluation credibility** (Medium) — all report numbers generated by committed harnesses.
- **R-D Fixed-view liveness loss with faulty primary** (Accepted) — documented limitation; operator reconfiguration is the recovery story.
- **R-E Schedule** (High) — gates and protected final days above; cut order: Phase 5 → optional Go variant → n=7/f=2 experiments.
