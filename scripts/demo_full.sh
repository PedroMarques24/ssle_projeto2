#!/usr/bin/env bash
# =============================================================================
# demo_full.sh — SSLE Project #2 complete demonstration, on real containers
#
# For BOTH mechanisms it covers every PDF-mandated beat: threat, relevance,
# exploitation, tolerance mechanism, why it works, practical validation.
# Every tick is the result of a check; the first failed check stops the script.
#
# Usage:
#   ./scripts/demo_full.sh                  # pauses between sections
#   ./scripts/demo_full.sh --yes            # no pauses
#   ./scripts/demo_full.sh --yes --out DIR  # also save the evidence as JSON
#
# Prerequisites: Docker with Compose v2, and the repository venv (README §13).
# The ssle-project2 Compose project is recreated at the start and removed at
# the end, including after a failure.
# =============================================================================
set -Eeuo pipefail
cd "$(dirname "$0")/.."

ASSUME_YES=0
OUT=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --yes) ASSUME_YES=1; shift ;;
        --out) OUT="${2:?--out needs a directory}"; shift 2 ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
done

C_HEAD='\033[1;36m'; C_BEAT='\033[1;33m'; C_OK='\033[0;32m'
C_WARN='\033[0;31m'; C_OFF='\033[0m'

head_() { printf "\n${C_HEAD}══════════════════════════════════════════════════\n%s\n══════════════════════════════════════════════════${C_OFF}\n" "$*"; }
beat()  { printf "\n${C_BEAT}── %s ──${C_OFF}\n" "$*"; }
ok()    { printf "${C_OK}✓  %s${C_OFF}\n" "$*"; }
fail()  { printf "${C_WARN}✗  %s${C_OFF}\n" "$*"; exit 1; }
# The echoed command goes to stderr so that output can be piped or captured.
run()   { printf '\n$ %s\n' "$*" >&2; "$@"; }
pause() {
    [[ $ASSUME_YES -eq 1 ]] && return
    printf "\n[Press Enter to continue]\n"; read -r
}
expect() {  # expect DESCRIPTION WANTED ACTUAL
    if [[ "$2" == "$3" ]]; then ok "$1 ($3)"; else fail "$1: expected $2, got $3"; fi
}

REGISTRY=http://localhost:5050
CONTROLLER=http://localhost:5300
VARIANT_L=http://localhost:5201
NODE0=http://localhost:5100
PY=.venv/bin/python
export ROTATION_TOKEN="${ROTATION_TOKEN:-demo-rotation-token}"
COMPOSE=(docker compose -f deploy/compose.yaml -f deploy/compose.demo.yaml)
if [[ -n "$OUT" && -e "$OUT" ]]; then
    fail "$OUT already exists; choose a new directory so archived evidence is not overwritten"
fi
"$PY" -c 'import httpx, ssle2' || fail "venv missing: python3 -m venv .venv && .venv/bin/pip install -e '.[test]'"

teardown() {
    local status=$?
    trap - EXIT
    head_ "Teardown"
    "${COMPOSE[@]}" down -v 2>&1 | tail -n 1
    if [[ $status -eq 0 ]]; then ok "Demo complete: every check passed"; else printf "${C_WARN}✗  Demo stopped (exit %s)${C_OFF}\n" "$status"; fi
    exit "$status"
}
trap teardown EXIT

wait_healthy() {
    local url deadline=$((SECONDS + 60))
    for url in "$REGISTRY" "$CONTROLLER" http://localhost:520{0,1,2} http://localhost:510{0,1,2,3}; do
        until curl -fsS --max-time 2 "$url/healthz" >/dev/null 2>&1; do
            (( SECONDS < deadline )) || fail "$url did not become healthy"
            sleep 0.3
        done
    done
}
# Recreate the four replicas (their ledgers are in memory) in a given mode.
replicas() {
    printf '\n[replicas restarted with: %s]\n' "${*:-node-3 lying}"
    env "$@" "${COMPOSE[@]}" up -d --no-deps --force-recreate node-0 node-1 node-2 node-3 2>&1 | grep -iE 'error|failed' || true
    wait_healthy
}
bft() {  # bft SCENARIO
    run "$PY" scripts/demo_bft_network.py --scenario "$1" ${OUT:+--out "$OUT/bft_$1.json"}
}
# Summarise demo_mtd.py output; fails unless its verdict is PASS.
json_tail() {
    "$PY" -c '
import json, sys
text = sys.stdin.read()
d = json.loads(text[:text.rindex("MTD DEMO VERDICT")])
c = d["continuity"]
print("  %d deposits, %d workers, %d rotations: %d failed, %d lost, credited %d" % (
    c["sent"], c["workers"], len(c["rotations"]), c["failed"], len(c["lost"]), c["balance_credited"]))
for r in c["rotations"]:
    print("    %s -> %s: %d in flight, held new requests %.0f ms" % (r["from"], r["to"], r["inflight_at_start"], r["downtime_seconds"] * 1000))
for name, passed in d["checks"].items():
    print("  [%s] %s" % ("ok" if passed else "FAILED", name))
sys.exit(d["verdict"] != "PASS")'
}
json()     { "$PY" -c "import json,sys; d=json.load(sys.stdin); print($1)"; }
exploit()  { curl -s -o /dev/null -w '%{http_code}' "$CONTROLLER/debug/fs?path=/etc/hostname"; }
active()   { curl -fsS "$CONTROLLER/status" | json "d['active_variant']"; }

# ─────────────────────────────────────────────────────────────────────────────
head_ "STEP 0 — Start the topology (with the demonstration overlay)"
"${COMPOSE[@]}" down -v >/dev/null 2>&1
run env DEMO_CONSENSUS_MODE=vulnerable "${COMPOSE[@]}" up -d --build --quiet-pull 2>&1 | tail -n 3
wait_healthy
expect "Containers running" 9 "$("${COMPOSE[@]}" ps --status running -q | wc -l)"
pause

# ─────────────────────────────────────────────────────────────────────────────
head_ "SECTION 1 — Byzantine Fault Tolerance"
beat "THREAT"
cat <<'EOF'
A Byzantine replica behaves arbitrarily: it lies about an amount, sends
different orders to different peers (equivocation), or goes silent.
EOF
beat "RELEVANCE"
cat <<'EOF'
This service is a replicated bank ledger. If replicas disagree on balances,
money appears or disappears depending on which replica answers.
EOF
pause

beat "EXPLOITATION — replicas without consensus"
cat <<'EOF'
One transaction ID, two different orders: node-0 is told "transfer 30", node-1
is told "deposit 999". Without consensus each replica believes what it is told.
EOF
bft baseline
ok "The ledgers diverged: the fault is real without consensus"
pause

beat "TOLERANCE MECHANISM — fixed-view PBFT (n=4, f=1)"
cat <<'EOF'
PRE-PREPARE → PREPARE (2f from distinct backups) → COMMIT (2f+1) → apply.
Each pair of replicas shares its own key, so nobody can vote as someone else.
Clients accept a result only when f+1 replicas return the same one.
EOF
beat "WHY IT WORKS — quorum intersection"
cat <<'EOF'
Two commit certificates of 3 votes among 4 replicas share at least 2 replicas,
and at most 1 is Byzantine. The correct one voted for a single digest, so two
different operations can never both commit in the same position.
EOF
pause

beat "PRACTICAL VALIDATION — same attack, with node-3 lying"
replicas DEMO_NODE3_MODE=lie
bft lie
ok "Correct replicas agree; only the liar's own ledger is wrong"
pause

beat "PRACTICAL VALIDATION — node-3 silent"
replicas DEMO_NODE3_MODE=silent
bft silent
ok "The cluster keeps committing without the silent replica"
pause

beat "LIMITATION — the primary itself is Byzantine"
cat <<'EOF'
There is no view change. If the primary equivocates, no order can commit:
progress stops (liveness is lost) but no ledger is corrupted (safety holds).
EOF
replicas DEMO_NODE0_MODE=equivocate DEMO_NODE3_MODE=
bft equivocate
ok "Progress halted, ledgers intact"
beat "RECOVERY — the operator redeploys a correct primary"
echo "(Ledgers are in memory, so this prototype restarts from the initial balances.)"
replicas DEMO_NODE3_MODE=
bft honest
ok "Service restored"
pause

# ─────────────────────────────────────────────────────────────────────────────
head_ "SECTION 2 — Diversification / Moving Target Defense"
replicas DEMO_NODE3_MODE=lie
beat "THREAT"
cat <<'EOF'
An attacker fingerprints the running API implementation and uses an exploit
that is specific to its library or operating system.
EOF
beat "RELEVANCE"
cat <<'EOF'
The banking API is the public entry point. In a static deployment one working
exploit keeps working for as long as that implementation is in service.
EOF
pause

beat "EXPLOITATION — static deployment running variant L (Flask)"
cat <<'EOF'
Variant L has a file-read endpoint, /debug/fs, that we SEEDED on purpose. It
stands in for a library-specific CVE; it is not a real Flask vulnerability and
exists only when the demonstration overlay enables it.
EOF
run curl -fsS "$VARIANT_L/debug/fs?path=/etc/hostname"; echo
curl -fsS -X POST -H "X-Rotation-Token: $ROTATION_TOKEN" "$CONTROLLER/rotate" >/dev/null
expect "Variant serving bank-api" flask "$(active)"
expect "Exploit through bank-api succeeds" 200 "$(exploit)"
expect "Without rotation it keeps succeeding" 200 "$(exploit)"
pause

beat "TOLERANCE MECHANISM — diversification + rotation (Guide 13)"
cat <<'EOF'
  Library change : Flask + waitress (variant L) vs FastAPI + Uvicorn (P)
  OS diversity   : Alpine (variant O) vs Debian (P and L)
  Rotation       : new requests are held, requests in flight finish, the
                   target variant is swapped and the registry is updated.
All variants use the same PBFT ledger, so they always show the same balances.
EOF
for service in bank-api-p bank-api-l bank-api-o; do
    printf '  %s: %s\n' "$service" "$("${COMPOSE[@]}" exec -T "$service" sh -c '. /etc/os-release; echo "$PRETTY_NAME"')"
done
expect "Variant O runs a different OS" alpine "$("${COMPOSE[@]}" exec -T bank-api-o sh -c '. /etc/os-release; echo "$ID"')"
beat "WHY IT WORKS"
cat <<'EOF'
The exploit fits one implementation. After a rotation the same request meets a
different one, so the attacker has to start again. This shrinks the exposure
window; it does not remove the flaw, which returns when variant L does.
EOF
pause

beat "PRACTICAL VALIDATION — rotate and repeat the attack"
expect "Rotation without the operator's token is refused" 403 "$(curl -s -o /dev/null -w '%{http_code}' -X POST "$CONTROLLER/rotate")"
for wanted in alpine:404 fastapi:404 flask:200; do
    rotation=$(run curl -fsS -X POST -H "X-Rotation-Token: $ROTATION_TOKEN" "$CONTROLLER/rotate")
    echo "$rotation"
    expect "Active variant" "${wanted%:*}" "$(active)"
    expect "Registry /locate names it" "${wanted%:*}" "$(curl -fsS "$REGISTRY/locate?name=bank-api" | json "d['implementation']")"
    expect "Same exploit through bank-api" "${wanted#*:}" "$(exploit)"
done
pause

beat "PRACTICAL VALIDATION — no transaction lost or applied twice"
echo "Concurrent deposits while variants rotate, plus the whole attack sequence again:"
MTD_OUT=${OUT:+$OUT/mtd.json}
run "$PY" scripts/demo_mtd.py --controller "$CONTROLLER" --variant-l "$VARIANT_L" \
    --registry "$REGISTRY" --node "$NODE0" ${MTD_OUT:+--out "$MTD_OUT"} | json_tail
pause

beat "INCIDENT SOURCE LOCATION — where is the vulnerable element?"
run curl -fsS "$REGISTRY/locate?name=bank-api-variant-l" | json \
    "'\n'.join(f'  {k}: {d[k]}' for k in ('implementation','physical_location','logical_location','responsibilities','endpoint'))"
ok "The registry resolves implementation, container, zone and responsibility"
pause

# ─────────────────────────────────────────────────────────────────────────────
head_ "SECTION 3 — Scalability"
run "$PY" scripts/eval_scalability.py --registry "$REGISTRY" --api "$CONTROLLER" --node "$NODE0" \
    --ops 40 ${OUT:+--out "$OUT/scalability.json"} | "$PY" -c '
import json, sys
d = json.load(sys.stdin)
for fleet, m in sorted(d["registry_scaling"].items(), key=lambda item: int(item[0].split("_")[1])):
    print("  %-10s locate %6.2f ms   list %6.2f ms" % (fleet, m["lookup_locate_mean_ms"], m["list_services_mean_ms"]))
for name, m in d["banking_api_by_client_concurrency"].items():
    print("  %-10s mean %6.1f ms   p95 %6.1f ms   %5.1f ops/s   failed %d" % (name, m["latency_mean_ms"], m["latency_p95_ms"], m["throughput_ops_per_second"], m["failed"]))'
ok "All operations applied exactly once at every concurrency level"

if [[ -n "$OUT" ]]; then
    "${COMPOSE[@]}" images --format json > "$OUT/images.json"
    "$PY" - "$OUT" <<'PY'
import json, pathlib, platform, subprocess, sys
out = pathlib.Path(sys.argv[1])
sh = lambda *c: subprocess.run(c, capture_output=True, text=True, check=True).stdout.strip()
(out / "environment.json").write_text(json.dumps({
    "generated_by": "scripts/demo_full.sh",
    "finished_at": sh("date", "-u", "+%Y-%m-%dT%H:%M:%SZ"),
    "kernel": platform.release(),
    "cpus": int(sh("nproc")),
    "docker": sh("docker", "version", "--format", "{{.Server.Version}}"),
    "compose": sh("docker", "compose", "version", "--short"),
    "git_commit": sh("git", "rev-parse", "HEAD"),
    "uncommitted_changes": bool(sh("git", "status", "--porcelain", "--", "src", "deploy", "scripts")),
}, indent=2) + "\n")
PY
    ok "Evidence saved in $OUT"
fi
