# ADR — Pairwise authentication and fixed-view enforcement in PBFT

**Date:** 2026-12-26  
**Status:** Decided

## Context

Every replica was configured with the same `NODE_KEYS` table, so each one held the HMAC keys of all four. One Byzantine replica could sign votes as its peers and make a correct replica commit a forged operation. Replicas also accepted messages from any view: a Byzantine primary could propose two operations for one sequence number in different views, and correct replicas then applied whichever committed first. Both break the safety claim (n = 4, f = 1).

## Decision

1. Each pair of replicas shares one key. `NODE_KEYS` maps each peer to the key shared with it, and a message is authenticated separately for each recipient. The MAC covers phase, view, sequence, digest, transaction, sender and recipient.
2. A replica refuses to start if a peer key is missing.
3. Messages whose view differs from the fixed view are rejected.

## Consequences

- The protocol phases, quorums and message count are unchanged; only the key configuration format changes (breaking for custom deployments).
- The keys in `deploy/compose.yaml` are demonstration values.
- Regression tests: `tests/test_pbft_adversary.py`.

## Alternatives considered

Digital signatures would also prevent forgery and would let replicas prove a vote to third parties, which view change needs. This fixed-view protocol does not need that, and signatures would add a cryptography dependency.
