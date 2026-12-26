#!/usr/bin/env bash
# =============================================================================
# demo_integration.sh — optional bonus: Project 1 detects, Project 2 tolerates
#
# Compares three deployments under the same attack: Project 1's detection only,
# Project 2's scheduled rotation only, and both. Independent of demo_full.sh.
#
# Usage: ./scripts/demo_integration.sh [--yes] [--trials N] [--out DIR]
#   --trials N   repeat the combined case N times (its delay varies; default 1)
#   P1_PATH      Project 1's directory (default ../projeto); it is only read
#
# The ssle-project2 Compose project is recreated and removed at the end.
# =============================================================================
set -Eeuo pipefail
cd "$(dirname "$0")/.."

ASSUME_YES=0; OUT=""; TRIALS=1
while [[ $# -gt 0 ]]; do
    case "$1" in
        --yes) ASSUME_YES=1; shift ;;
        --out) OUT="${2:?--out needs a directory}"; shift 2 ;;
        --trials) TRIALS="${2:?--trials needs a number}"; shift 2 ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
done
C_HEAD='\033[1;36m'; C_OK='\033[0;32m'; C_WARN='\033[0;31m'; C_OFF='\033[0m'
title() { printf "\n${C_HEAD}── %s ──${C_OFF}\n" "$*"; }
ok()    { printf "${C_OK}✓  %s${C_OFF}\n" "$*"; }
fail()  { printf "${C_WARN}✗  %s${C_OFF}\n" "$*"; exit 1; }
pause() { [[ $ASSUME_YES -eq 1 ]] || { printf "\n[Press Enter to continue]\n"; read -r; }; }

P1_PATH="$(realpath "${P1_PATH:-../projeto}")"
[[ -f "$P1_PATH/prometheus/alerts.yml" ]] || fail "Project 1 not found at $P1_PATH (set P1_PATH)"
[[ -z "$OUT" || ! -e "$OUT" ]] || fail "$OUT already exists; choose a new directory"
export P1_PATH ROTATION_TOKEN="${ROTATION_TOKEN:-demo-rotation-token}"
export ROTATION_INTERVAL_SECONDS=30
PY=.venv/bin/python
COMPOSE=(docker compose -f deploy/compose.yaml -f deploy/compose.demo.yaml -f deploy/compose.p1.yaml -f deploy/compose.p1.demo.yaml)
EDGE=http://localhost:5300; OPERATOR=http://localhost:5301; RESPONDER=http://localhost:5400

teardown() {
    local status=$?
    trap - EXIT
    "${COMPOSE[@]}" down -v 2>&1 | tail -n 1
    [[ $status -eq 0 ]] && ok "Integration demo complete: every check passed" || printf "${C_WARN}✗  Stopped (exit %s)${C_OFF}\n" "$status"
    exit "$status"
}
trap teardown EXIT

wait_for() {
    local url deadline=$((SECONDS + 60))
    for url in "$@"; do
        until curl -fsS --max-time 2 "$url" >/dev/null 2>&1; do
            (( SECONDS < deadline )) || fail "$url did not answer"
            sleep 0.3
        done
    done
}
# Restart what holds state (metrics, alerts, incidents, active variant), so that
# no case inherits an alert from the previous one. Flask is active at the start.
restart() {  # restart ROTATION_MODE
    ROTATION_MODE=$1 "${COMPOSE[@]}" up -d --no-deps --force-recreate edge ingestion alerts responder rotation 2>&1 | grep -iE 'error|failed' || true
    wait_for "$OPERATOR/healthz" "$EDGE/healthz" "$RESPONDER/healthz" http://localhost:5001/healthz "$EDGE/balance/europe"
}
attack() {  # attack CASE BANK_URL [NAME]
    "$PY" scripts/demo_integration.py --case "$1" --bank "$2" ${OUT:+--out "$OUT/${3:-$1}.json"}
}

title "Start both projects"
"${COMPOSE[@]}" down -v >/dev/null 2>&1
ROTATION_MODE=deterministic "${COMPOSE[@]}" up -d --build --quiet-pull 2>&1 | tail -n 1
wait_for http://localhost:5050/healthz "$EDGE/balance/europe"
echo "One registry identifies the elements of both projects:"
sleep 1
curl -fsS http://localhost:5050/services | "$PY" -c '
import json, sys
services = {s["name"]: s for s in json.load(sys.stdin)}
for name in ("bank-edge", "ingestion", "storage", "bank-api", "bank-api-variant-l", "responder"):
    s = services[name]
    print("  %-20s %-24s %s" % (name, s["location"], s["implementation"] or "(Project 1 service)"))'
pause

title "Case 1 — Project 2 only: rotation every ${ROTATION_INTERVAL_SECONDS} s, no detection"
restart deterministic
attack p2_only "$OPERATOR"
pause

title "Case 2 — both: same schedule, plus Project 1's alert and the responder"
for trial in $(seq "$TRIALS"); do
    restart deterministic
    attack both "$EDGE" "both_$trial"
done
rule=$(sed -n '/<rule id="100220"/,/<\/rule>/s/.*<match>\(.*\)<\/match>.*/\1/p' "$P1_PATH/wazuh/local_rules.xml")
edge_log=$("${COMPOSE[@]}" logs --no-log-prefix edge 2>&1)
[[ -n "$rule" && "$edge_log" == *"$rule"* ]] || fail "no edge log line matches Wazuh rule 100220"
grep -F -m1 "$rule" <<<"$edge_log"
ok "The edge's log line matches Project 1's Wazuh rule 100220 (text match; Wazuh is not running)"
pause

title "Case 3 — Project 1 only: detection, no rotation"
restart manual
"${COMPOSE[@]}" stop responder >/dev/null 2>&1
attack p1_only "$EDGE"
echo "Every probe was blocked, but the exploit has no signature and kept working."

git -C "$P1_PATH" diff --quiet 2>/dev/null && ok "Project 1's files are unchanged"
if [[ -n "$OUT" ]]; then
    "$PY" -c '
import json, subprocess, sys
git = lambda path, *a: subprocess.run(["git", "-C", path, *a], capture_output=True, text=True).stdout.strip()
print(json.dumps({
    "generated_by": "scripts/demo_integration.sh",
    "rotation_interval_seconds": int(sys.argv[2]),
    "project2_commit": git(".", "rev-parse", "HEAD"),
    "project2_uncommitted_changes": bool(git(".", "status", "--porcelain", "--", "src", "deploy", "scripts")),
    "project1_commit": git(sys.argv[1], "rev-parse", "HEAD"),
    "project1_uncommitted_changes": bool(git(sys.argv[1], "status", "--porcelain")),
}, indent=2))' "$P1_PATH" "$ROTATION_INTERVAL_SECONDS" > "$OUT/environment.json"
    ok "Evidence saved in $OUT"
fi
