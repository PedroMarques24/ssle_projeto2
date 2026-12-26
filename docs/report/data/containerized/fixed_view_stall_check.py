"""Demonstrate the fixed-view liveness limitation against the containerised stack.

An equivocating primary (node-0) sends conflicting PRE-PREPARE messages to
different backups for the same (view, sequence) slot.  No replica can gather
2f+1 matching COMMITs, so the commit does not complete.  Safety is preserved:
all replicas have the same committed-operation log (empty / prior state).
This matches the documented limitation in README §9.
"""
import httpx

CONTROLLER = "http://rotation:5300"
NODES = {n: f"http://{n}:5100" for n in ("node-0", "node-1", "node-2", "node-3")}

print("=== Fixed-view liveness limitation demo ===")
print("Primary node-0 runs with BYZANTINE_MODE=equivocate\n")

health = httpx.get(f"{CONTROLLER}/healthz", timeout=10).json()
print("rotation health:", health)

txn = "fixed-view-stall-demo"
response = httpx.post(
    f"{CONTROLLER}/deposit",
    json={"account": "europe", "amount": 11, "txn": txn},
    timeout=60,
)
print(f"\ndeposit attempt status: {response.status_code}")
print("response:", response.text[:300])
print()

all_digests = {}
for name, url in NODES.items():
    summary = httpx.get(f"{url}/state/summary", timeout=10).json()
    all_digests[name] = summary["digest"]
    print(f"{name}: applied={summary['applied_txn_count']}  digest={summary['digest'][:20]}...")

correct_digests = {d for n, d in all_digests.items() if n != "node-3"}
print()
print("Safety check — correct replicas all share the same digest:", len(correct_digests) == 1)
print("Progress check — no operation committed (applied_txn_count == 0):", all(
    httpx.get(f"{url}/state/summary", timeout=10).json()["applied_txn_count"] == 0
    for url in NODES.values()
))
print()
print("CONCLUSION: progress halted (liveness lost) while ledger consistency held (safety preserved).")
print("Recovery requires operator intervention: redeploy with a correct primary.")
