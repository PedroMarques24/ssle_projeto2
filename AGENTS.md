# AGENTS.md — Permanent Development Instructions for AI Coding Agents

These rules apply to every AI agent working in this repository, for the entire lifetime of the project. Read them before writing anything.

## Project context

- `Lesson13-Project2.pdf` is the **original project specification** and the source of truth for requirements. Never modify it.
- `README.md` is the main project documentation; `TODO.md` is the single source of progress and the implementation roadmap.
- **Project #1 lives at `~/Documents/ssle/projeto`** (threat detection, monitoring and prevention — the course's first delivery). It is an existing, delivered project: its source code, rules, manifests and documentation are a **read-only reference** for integration work (see README Section 11). Never modify, delete, overwrite, or reconfigure anything under that path unless the user has explicitly authorized the specific change.
- The project is a university delivery (SSLE Project #2 — Attack Tolerance Mechanisms) with a hard deadline of **December 31** and a limited shared hour budget. Scope discipline matters more than elegance.

## General development principles

- Always read `README.md`, `TODO.md`, and this file before starting work.
- Treat the PDF as the original specification; requirements stated there outrank any preference or habit.
- Follow the established architecture and technology stack (see README Sections 6–7 and ADRs in `docs/decisions/`).
- Prioritize clean, maintainable, modular, and scalable code.
- Avoid unnecessary dependencies and overengineering; the delivery is a bounded-effort academic project.
- Do not introduce new technologies without explaining why, and record the choice in `docs/decisions/` and in `TODO.md`'s decision log.
- Never implement functionality that contradicts the requirements. Requirements not traceable to the PDF or to an accepted recommendation must be raised, not assumed.
- Do not begin implementation phases before the corresponding decisions in `TODO.md` are resolved, and never start coding before explicit user authorization when the user has withheld it.

## Rules for interacting with Project #1

- Before any integration work (TODO Phase 5), inspect `~/Documents/ssle/projeto` yourself: its `README.md`, `commands.md`, `app/` sources, `k3s/`, `prometheus/`, and `wazuh/` configuration. Do not rely on memorized assumptions about its interfaces; re-verify the exact endpoint paths, log prefixes and metric names against the code.
- Treat Project #1 as read-only. Do not edit, move, delete, or overwrite any of its files, and do not run state-changing commands against its namespaces, deployments, or the shared lab (Incus/K3s/Wazuh) without the user's explicit authorization.
- Integration happens **in this repository only**: compatible contracts (registry API shape), shared observability conventions (`SSLE_*` structured logs, Prometheus exposition, `/healthz`), and new rule/config artifacts owned by Project #2. Never edit Project #1's `local_rules.xml`, manifests, or source files to achieve integration.
- Do not duplicate Project #1 functionality; reuse its patterns and infrastructure deliberately, and record each reused asset in the integration ADR (`docs/decisions/integration-p2-p1.md`) and in the corresponding TODO task.
- Keep Project #2 independently deliverable: the bonus loop must be strictly optional and removable (separate scripts, separate compose/kustomize overlays) so the core tolerance delivery never depends on Project #1 availability.
- If a required integration seems impossible without changing Project #1, stop and propose the change to the user instead of performing it.

## Development workflow

Whenever implementing a feature or task:

1. Read the relevant documentation (`README.md`, `TODO.md`, the matching ADR in `docs/decisions/`).
2. Identify the corresponding task in `TODO.md`.
3. Understand its dependencies and acceptance criteria.
4. Plan the implementation before modifying files.
5. Implement the smallest logical change that satisfies the acceptance criteria.
6. Run the relevant tests and validation.
7. Fix any issues introduced by the changes.
8. Update documentation whenever the change affects architecture, configuration, or requirements coverage.
9. Update `TODO.md` checkboxes only after verifying completion against the acceptance criteria.
10. Summarize what was implemented and any remaining issues.

## Code quality

- Follow the conventions of the selected language and framework (documented in the stack ADR).
- Use meaningful names; keep modules and services focused.
- Avoid duplicated code; extract shared logic where it naturally belongs.
- Handle errors properly; fail loudly during development, never swallow exceptions silently.
- Validate external inputs at every service boundary.
- Keep security in mind: least privilege, no secrets in code or logs, authenticated service-to-service calls.
- Write tests for important functionality, especially the tolerance and validation paths.
- Do not leave dead code, commented-out blocks, or temporary debugging statements in committed files.
- Adversary/attacker code lives only in clearly labeled containers/scripts and is never part of a default deployment configuration.

## Architecture and dependencies

- Respect the architectural boundaries described in the README (edge/services/registry/consensus cluster/MTD orchestrator/observability/adversary).
- Keep components loosely coupled; services discover each other through the registry, not hardcoded addresses.
- Do not add dependencies without justification; prefer standard-library and already-chosen tooling.
- Document significant architectural decisions as short ADRs in `docs/decisions/`.
- Never silently replace existing technologies or libraries; propose the change and record the decision first.

## Testing and validation

- Run the relevant tests after every change; run the full scenario tests before claiming a phase complete.
- Never claim something works without verifying it, and never mark untested or incomplete work as completed in `TODO.md`.
- Report failing tests honestly, including failures you could not fix.
- Add a regression test whenever a bug is fixed.
- Evaluation claims destined for the report must be reproducible from committed harnesses/scripts, not hand-crafted numbers.

## Documentation

- Keep `README.md` synchronized with the actual implementation (architecture, setup instructions, configuration).
- Keep `TODO.md` synchronized with development progress, decision log, and open questions.
- Document new environment variables and configuration options as they are introduced.
- Document breaking changes and important technical decisions in `docs/decisions/` and mention them in the summary.
- Do not modify or delete `Lesson13-Project2.pdf` or the original specification content.

## Communication

At the end of each implementation task, report:
- What was implemented.
- Which files were created or modified.
- Tests executed and their results.
- Any problems or limitations found.
- Which `TODO.md` tasks were completed.
- The recommended next task.

## Hard constraints for this delivery

- The report must follow the PDF-mandated structure; the State of the Art section is removed by the spec.
- Exactly two syllabus faults must be tolerated (others only with supervisor confirmation).
- The demo must address, per mechanism: threat, relevance, exploitation, tolerance mechanism, why it works, and practical validation.
- The repository must be reproducible by a grader on a clean machine with documented commands.
- Git operations are user-controlled: Never run git add, git commit, or git push, or otherwise stage, commit, or push changes. Only the user may perform these operations.
