# ADR — Selected fault categories

**Date:** 2026-12-24  
**Status:** Decided

## Decision

Two fault categories from syllabus section 4 are tolerated:

1. **Distributed consensus / Byzantine fault tolerance** — implemented as the fixed-view PBFT normal-case protocol (Guide 12), n = 4 replicas, f = 1.
2. **Diversification techniques / Moving Target Defense** — implemented as three Guide 13 techniques: rotation (drain-then-swap), library change (Flask) and OS diversity (Alpine). Guide 13's full code change, a rewrite in another language, is not implemented.

## Rationale

Both faults are explicitly listed in the course syllabus section 4. The PDF requires supervisor confirmation only for faults *outside* that list; none is needed here.

The two chosen categories are independent layers of the same banking-ledger SOA: BFT protects ledger correctness against a malicious replica, while MTD reduces the exposure window for implementation-specific exploits. Together they exercise both consensus-oriented and diversity-oriented syllabus content and are both demonstrable in the Compose topology.

The three implemented Guide 13 techniques (rotation, library change, OS diversity) constitute one fault category — MTD — not three separate faults.

## Alternatives considered

- **Anomaly detection and correction:** overlaps significantly with Project 1 (already delivered); would add less novelty.
- **Supply chain security:** interesting but harder to demonstrate practically in a Compose topology within the deadline.
- **Distribution of competences and secrets:** orthogonal to BFT/MTD; could complement them but was not needed for a two-fault delivery.
