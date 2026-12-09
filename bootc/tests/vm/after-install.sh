#!/bin/bash
# after-install.sh: the VM test's steps after the install (.github/workflows/
# vm-test.yaml). test-iso-install.sh runs it as its AFTER_INSTALL, after
# phase E, while the installed VM still runs; it gets SSH_PORT, WORK_DIR and
# INSTALL_RESULT from it.
#
#   fresh: the node installed from the candidate's ISO.
#   hop:   the node installed from VM_START's published ISO hops to the
#          candidate through the test graph, which this host serves to the
#          guest (QEMU user networking: the host is 10.0.2.2 from the guest).
#
# Then both wait for the cluster to settle, save the evidence in
# EVIDENCE_DIR (collect.sh) and run node-checks.py on it.
#
# Environment:
#   VM_JOB               fresh | hop
#   VM_CANDIDATE         the release under test (vX.Y.Z)
#   VM_CANDIDATE_DIGEST  its image's multi-arch index digest (sha256:...)
#   VM_START             hop: the release the node is installed from
#   VM_GRAPH             the test graph (vm-graph.py graph)
#   EVIDENCE_DIR         where the evidence goes
#   GRAPH_PORT           (default 8099) the graph server's port on this host
#   HOP_TIMEOUT          (default 5400 s) from `k4all-upgrade run` to COMMIT
#   SETTLE_TIMEOUT       (default 1800 s) components final, pods ready
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

: "${VM_JOB:?}" "${VM_CANDIDATE:?}" "${VM_GRAPH:?}" "${EVIDENCE_DIR:?}"
VM_CANDIDATE_DIGEST="${VM_CANDIDATE_DIGEST:-}"
VM_START="${VM_START:-}"
INSTALL_RESULT="${INSTALL_RESULT:-0}"
GRAPH_PORT="${GRAPH_PORT:-8099}"
HOP_TIMEOUT="${HOP_TIMEOUT:-5400}"
SETTLE_TIMEOUT="${SETTLE_TIMEOUT:-1800}"
GRAPH_URL="http://10.0.2.2:${GRAPH_PORT}/upgrade-graph.json"
mkdir -p "$EVIDENCE_DIR"

vm() { "$HERE/vm-ssh.sh" "$@"; }
KC="sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl"
say() { echo "$(date -u +%T) $*"; }
FAILED=0
failure() { echo "✗ $*"; FAILED=1; }

# The status field FIELD of `k4all-upgrade status --json` ("" when unknown).
status_field() {
    vm sudo k4all-upgrade status --json 2>/dev/null \
        | python3 -c 'import json,sys; print(json.load(sys.stdin).get(sys.argv[1]) or "")' "$1" \
        2>/dev/null || true
}

# --- the test graph, served to the guest ------------------------------------
GRAPH_DIR="$(mktemp -d)"
cp "$VM_GRAPH" "$GRAPH_DIR/upgrade-graph.json"
GRAPH_LOG="$EVIDENCE_DIR/graph-server.log"
python3 -m http.server "$GRAPH_PORT" --bind 127.0.0.1 --directory "$GRAPH_DIR" \
    >"$GRAPH_LOG" 2>&1 &
GRAPH_PID=$!
trap 'kill "$GRAPH_PID" 2>/dev/null || true' EXIT
sleep 1
kill -0 "$GRAPH_PID" 2>/dev/null || { cat "$GRAPH_LOG"; echo "✗ the graph server did not start"; exit 1; }
cp "$VM_GRAPH" "$EVIDENCE_DIR/test-graph.json"

graph_gets() { grep -c 'GET /upgrade-graph.json' "$GRAPH_LOG" || true; }

point_at_test_graph() {
    # mode manual: the timer must not start a plan of its own in its window
    # (Saturday 02:30 by default).
    vm sudo bash -s "$GRAPH_URL" <<'SCRIPT'
set -e
f=/etc/k4all-upgrade.yaml
[ -f "$f" ] || cp /usr/local/share/k4all-upgrade.yaml.default "$f"
yq -i ".mode = \"manual\" | .graphUrl = \"$1\"" "$f"
echo "$f:"; cat "$f"
SCRIPT
    local before
    before=$(graph_gets)
    if vm curl -fsS -o /dev/null "$GRAPH_URL"; then
        say "the guest reads $GRAPH_URL"
    else
        failure "the guest cannot read $GRAPH_URL"
    fi
    [ "$(graph_gets)" -gt "$before" ] || failure "the graph server logged no GET from the guest"
}

# --- hop ------------------------------------------------------------------
# The state of the plan, in one line; "COMMITTED" once the node committed
# the candidate, "HOLD: ..." on a HOLD.
hop_state() {
    vm sudo cat /var/lib/k4all/upgrade/state.json 2>/dev/null | python3 -c '
import json, sys
want = sys.argv[1]
s = json.load(sys.stdin)
hop = s.get("hop") or {}
last = (s.get("history") or [{}])[-1]
if s.get("hold"):
    print("HOLD: %s" % (s["hold"].get("reason") or s["hold"]))
elif s.get("current") == want and not hop and not s.get("pending") \
        and last.get("to") == want and last.get("result") == "ok":
    print("COMMITTED")
else:
    print("phase=%s hop=%s->%s current=%s waiting=%s" % (s.get("phase"),
          hop.get("from"), hop.get("to"), s.get("current"), s.get("waiting")))
' "$VM_CANDIDATE" 2>/dev/null || echo "unreachable"
}

run_hop() {
    local version plan boot0 rc deadline state last=""
    version=$(status_field version)
    if [ "$version" != "$VM_START" ]; then
        failure "the node runs '$version', not the start release $VM_START"
        return 1
    fi
    point_at_test_graph
    say "plan on the node (tool of $VM_START):"
    plan=$(vm sudo k4all-upgrade plan --to "$VM_CANDIDATE" 2>&1 | tee "$EVIDENCE_DIR/plan-before-hop.txt") || true
    echo "$plan"
    if ! grep -q "^$VM_START -> " <<<"$plan" || ! grep -q -- "-> $VM_CANDIDATE " <<<"$plan"; then
        failure "the plan does not go from $VM_START to $VM_CANDIDATE"
        return 1
    fi
    boot0=$(vm cat /proc/sys/kernel/random/boot_id)
    echo "$boot0" >"$EVIDENCE_DIR/boot-before-hop.txt"

    say "k4all-upgrade run --to $VM_CANDIDATE (the connection drops at the reboot)"
    rc=0
    vm sudo k4all-upgrade run --to "$VM_CANDIDATE" --yes 2>&1 \
        | tee "$EVIDENCE_DIR/run.txt" || rc=$?
    say "k4all-upgrade run ended (ssh exit $rc)"

    deadline=$(( $(date +%s) + HOP_TIMEOUT ))
    while [ "$(date +%s)" -lt "$deadline" ]; do
        state=$(hop_state)
        [ "$state" != "$last" ] && say "hop: $state"
        last=$state
        case "$state" in
            COMMITTED) break ;;
            HOLD:*) failure "the hop is in HOLD"; vm sudo k4all-upgrade status || true; return 1 ;;
        esac
        sleep 20
    done
    if [ "$last" != COMMITTED ]; then
        failure "no COMMIT within ${HOP_TIMEOUT}s"
        return 1
    fi
    if [ "$(vm cat /proc/sys/kernel/random/boot_id)" = "$boot0" ]; then
        failure "the node committed $VM_CANDIDATE without a reboot"
    fi
    say "committed $VM_CANDIDATE"
}

# --- the cluster settles -------------------------------------------------
wait_settled() {
    local deadline tmp msg last=""
    tmp=$(mktemp -d)
    deadline=$(( $(date +%s) + SETTLE_TIMEOUT ))
    while [ "$(date +%s)" -lt "$deadline" ]; do
        vm "$KC" get releasemanifest k4all -o json >"$tmp/releasemanifest.json" 2>/dev/null || true
        vm "$KC" get pods -A -o json >"$tmp/pods.json" 2>/dev/null || true
        if msg=$(python3 "$HERE/node-checks.py" settled "$tmp"); then
            say "settled: every component final, every pod ready"
            rm -rf "$tmp"
            return 0
        fi
        [ "$msg" != "$last" ] && say "$msg"
        last=$msg
        sleep 20
    done
    rm -rf "$tmp"
    say "not settled within ${SETTLE_TIMEOUT}s (the checks say what is left)"
}

# --- main -------------------------------------------------------------------
GATE_AFTER=""
if [ "$INSTALL_RESULT" != 0 ]; then
    failure "the install did not pass phases C-E: no ${VM_JOB}, evidence only"
elif [ "$VM_JOB" = hop ]; then
    : "${VM_START:?VM_START is needed for a hop}"
    if run_hop; then
        GATE_AFTER=$(cat "$EVIDENCE_DIR/boot-before-hop.txt")
    else
        FAILED=1
    fi
else
    point_at_test_graph
fi

[ "$FAILED" = 0 ] && wait_settled
say "collecting the evidence in $EVIDENCE_DIR"
"$HERE/collect.sh" "$EVIDENCE_DIR" >/dev/null

CHECK_ARGS=(--version "$VM_CANDIDATE" --graph "$VM_GRAPH" --allow "$HERE/avc-allow.txt")
if [ "$VM_JOB" = hop ]; then
    CHECK_ARGS+=(--start "$VM_START" --digest "$VM_CANDIDATE_DIGEST" --gate-after-boot "$GATE_AFTER")
fi
echo ""
echo "━━━ CHECKS (${VM_JOB}${VM_START:+ from $VM_START} to $VM_CANDIDATE) ━━━"
python3 "$HERE/node-checks.py" check "$EVIDENCE_DIR" "${CHECK_ARGS[@]}" \
    | tee "$EVIDENCE_DIR/checks.txt" || FAILED=1
exit "$FAILED"
