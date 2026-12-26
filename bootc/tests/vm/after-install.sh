#!/bin/bash
# after-install.sh: the VM test's steps after the install (.github/workflows/
# vm-test.yaml). test-iso-install.sh runs it as its AFTER_INSTALL, after
# phase E, while the installed VM still runs; it gets SSH_HOST, SSH_PORT,
# GUEST_HOST_IP, GUEST_HOST_BIND, WORK_DIR and
# INSTALL_RESULT from it.
#
#   fresh: the node installed from the candidate's ISO.
#   hop:   the node installed from VM_START's published ISO hops to the
#          candidate through the test graph, which this host serves to the
#          guest (QEMU user networking: the host is 10.0.2.2 from the guest).
#   hopped: the node hopped from VM_START to the candidate already, through the
#          operator (the lab). VM_BOOT_BEFORE is its boot before the hop.
#   sync:  the node installed from the ISO of VM_START, the image release
#          of the cluster patch VM_CANDIDATE, syncs it (k4all#300): it reads
#          the graph that lists the cluster patch and the manifest that
#          graph pins, and must not reboot. This host serves both to the
#          guest; with VM_SYNC_ASSETS=release the node reads the cluster
#          patch's own GitHub release, by tag URL, and nothing is served.
#
# Then all wait for the cluster to settle, save the evidence in
# EVIDENCE_DIR (collect.sh) and run node-checks.py on it.
#
# Environment:
#   VM_JOB               fresh | hop | hopped | sync
#   VM_CANDIDATE         the release under test (vX.Y.Z)
#   VM_CANDIDATE_DIGEST  its image's multi-arch index digest (sha256:...)
#   VM_START             hop, hopped, sync: the release the node is installed from
#   VM_GRAPH             the test graph (vm-graph.py graph); sync: the graph
#                        that lists the cluster patch
#   VM_SYNC_MANIFEST     sync: the manifest of the cluster patch
#   VM_SYNC_ASSETS       sync: artifact (default: this host serves the graph
#                        and the manifest) | release (the GitHub release
#                        VM_CANDIDATE of GITHUB_REPOSITORY, by tag URL)
#   VM_NODES             (default 1) the nodes the cluster must have
#   CLUSTER_SSH_HOST     (default SSH_HOST) the control plane, when this node is
#                        a worker (the lab's clusters)
#   EVIDENCE_DIR         where the evidence goes
#   GRAPH_PORT           (default 8099) the graph server's port on this host
#   GRAPH_SERVER_LOG     the log of a graph server that runs already, for all
#                        nodes of a lab's cluster (default: start one, here)
#   HOP_TIMEOUT          (default 5400 s) from `k4all-upgrade run` to COMMIT,
#                        or to the end of the sync
#   SETTLE_TIMEOUT       (default 1800 s) components final, pods ready
#   START_TIMEOUT        (default 60 s) for a pod made after that to start
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

: "${VM_JOB:?}" "${VM_CANDIDATE:?}" "${VM_GRAPH:?}" "${EVIDENCE_DIR:?}"
VM_CANDIDATE_DIGEST="${VM_CANDIDATE_DIGEST:-}"
VM_START="${VM_START:-}"
VM_SYNC_MANIFEST="${VM_SYNC_MANIFEST:-}"
VM_SYNC_ASSETS="${VM_SYNC_ASSETS:-artifact}"
INSTALL_RESULT="${INSTALL_RESULT:-0}"
GRAPH_PORT="${GRAPH_PORT:-8099}"
HOP_TIMEOUT="${HOP_TIMEOUT:-5400}"
SETTLE_TIMEOUT="${SETTLE_TIMEOUT:-1800}"
START_TIMEOUT="${START_TIMEOUT:-60}"
# This host, as the guest reaches it, and the address to listen on for it.
GUEST_HOST_IP="${GUEST_HOST_IP:-10.0.2.2}"
GUEST_HOST_BIND="${GUEST_HOST_BIND:-127.0.0.1}"
GRAPH_URL="http://${GUEST_HOST_IP}:${GRAPH_PORT}/upgrade-graph.json"
# false: the node reads a graph this host does not serve, so the graph
# server's log cannot say that it was read.
GRAPH_SERVED=true
if [ "$VM_JOB" = sync ] && [ "$VM_SYNC_ASSETS" = release ]; then
    GRAPH_URL="https://github.com/${GITHUB_REPOSITORY:-gpillon/k4all}/releases/download/${VM_CANDIDATE}/upgrade-graph.json"
    GRAPH_SERVED=false
fi
mkdir -p "$EVIDENCE_DIR"

vm() { "$HERE/vm-ssh.sh" "$@"; }
cluster() { SSH_HOST="${CLUSTER_SSH_HOST:-${SSH_HOST:-127.0.0.1}}" "$HERE/vm-ssh.sh" "$@"; }
KC="sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl"
say() { echo "$(date -u +%T) $*"; }
FAILED=0
LOST=""     # why a red run says nothing about the release
failure() { echo "✗ $*"; FAILED=1; }

# The status field FIELD of `k4all-upgrade status --json` ("" when unknown).
status_field() {
    vm sudo k4all-upgrade status --json 2>/dev/null \
        | python3 -c 'import json,sys; print(json.load(sys.stdin).get(sys.argv[1]) or "")' "$1" \
        2>/dev/null || true
}

# --- the test graph, served to the guest ------------------------------------
GRAPH_LOG="${GRAPH_SERVER_LOG:-$EVIDENCE_DIR/graph-server.log}"
if [ -z "${GRAPH_SERVER_LOG:-}" ]; then
    GRAPH_DIR="$(mktemp -d)"
    if [ "$VM_JOB" = sync ] && [ "$GRAPH_SERVED" = true ]; then
        # The graph as the release job built it, but for the manifest's URL: the
        # release is not published yet, so this host serves the manifest too.
        # The sha256 stays, and the node checks the file against it. The tool
        # takes an http:// manifest only when graphUrl is http:// too, as it is
        # here; a node with the default graphUrl takes https only.
        : "${VM_SYNC_MANIFEST:?VM_SYNC_MANIFEST is needed for a sync}" "${VM_START:?VM_START is needed for a sync}"
        cp "$VM_SYNC_MANIFEST" "$GRAPH_DIR/k4all-release.yaml"
        python3 "$HERE/vm-graph.py" sync "$VM_GRAPH" "$VM_CANDIDATE" "$VM_START" "$VM_SYNC_MANIFEST" \
            --manifest-url "http://${GUEST_HOST_IP}:${GRAPH_PORT}/k4all-release.yaml" \
            -o "$GRAPH_DIR/upgrade-graph.json"
    else
        cp "$VM_GRAPH" "$GRAPH_DIR/upgrade-graph.json"
    fi
    python3 -m http.server "$GRAPH_PORT" --bind "$GUEST_HOST_BIND" --directory "$GRAPH_DIR" \
        >"$GRAPH_LOG" 2>&1 &
    GRAPH_PID=$!
    trap 'kill "$GRAPH_PID" 2>/dev/null || true' EXIT
    sleep 1
    kill -0 "$GRAPH_PID" 2>/dev/null || { cat "$GRAPH_LOG"; echo "✗ the graph server did not start"; exit 1; }
    cp "$GRAPH_DIR/upgrade-graph.json" "$EVIDENCE_DIR/test-graph.json"
else
    cp "$VM_GRAPH" "$EVIDENCE_DIR/test-graph.json"
fi

# A server for all nodes has their requests too: count this node's only.
graph_gets() {
    grep -c "^${GRAPH_SERVER_LOG:+${SSH_HOST:-} }.*GET /upgrade-graph.json" "$GRAPH_LOG" || true
}

# Point the node at the test graph, in mode manual: the timer must not start
# a plan of its own in its window (Saturday 02:30 by default). The file has
# these two keys only: k4all-upgrade takes the defaults for the others.
point_at_test_graph() {
    vm "sudo cp /etc/k4all-upgrade.yaml /etc/k4all-upgrade.yaml.before-vm-test 2>/dev/null || true"
    printf 'mode: manual\ngraphUrl: %s\n' "$GRAPH_URL" \
        | vm "sudo tee /etc/k4all-upgrade.yaml" || { failure "cannot write /etc/k4all-upgrade.yaml"; return 1; }
}

# `k4all-upgrade plan ARGS` on the node, into the evidence file FILE; it
# must read the test graph (a GET in the graph server's log): the tool
# falls back to the image's graph when it cannot.
plan_with_test_graph() {
    local file=$1 before; shift
    before=$(graph_gets)
    vm sudo k4all-upgrade plan "$@" >"$EVIDENCE_DIR/$file" 2>&1 || true
    sed 's/^/    /' "$EVIDENCE_DIR/$file"
    if [ "$GRAPH_SERVED" != true ]; then
        say "k4all-upgrade plan ran with graphUrl $GRAPH_URL (not served here)"
    elif [ "$(graph_gets)" -gt "$before" ]; then
        say "k4all-upgrade plan read the test graph ($GRAPH_URL)"
    else
        failure "k4all-upgrade plan did not read the test graph ($GRAPH_URL)"
        return 1
    fi
}

# --- hop ------------------------------------------------------------------
# The state of the plan, in one line: COMMITTED once the node committed the
# candidate, HOLD: ... on a HOLD, NOPLAN without a plan in progress (no
# state file, or no hop left that is not the candidate's commit), SSHDOWN
# when the node does not answer (its reboot).
hop_state() {
    local out
    out=$(vm "sudo cat /var/lib/k4all/upgrade/state.json 2>/dev/null || echo NOSTATE") || { echo SSHDOWN; return; }
    [ "$out" = NOSTATE ] && { echo NOPLAN; return; }
    python3 -c '
import json, sys
want = sys.argv[1]
try:
    s = json.loads(sys.stdin.read())
except ValueError:
    print("UNREADABLE"); sys.exit(0)
hop = s.get("hop") or {}
last = (s.get("history") or [{}])[-1]
if s.get("hold"):
    print("HOLD: %s" % (s["hold"].get("reason") or s["hold"]))
elif s.get("current") == want and not hop and not s.get("pending") \
        and last.get("to") == want and last.get("result") == "ok":
    print("COMMITTED")
elif not hop and not s.get("pending"):
    print("NOPLAN")
else:
    print("phase=%s hop=%s->%s current=%s waiting=%s" % (s.get("phase"),
          hop.get("from"), hop.get("to"), s.get("current"), s.get("waiting")))
' "$VM_CANDIDATE" <<<"$out"
}

run_hop() {
    local version boot0 rc deadline state last=""
    version=$(status_field version)
    if [ "$version" != "$VM_START" ]; then
        failure "the node runs '$version', not the start release $VM_START"
        return 1
    fi
    point_at_test_graph || return 1
    say "plan on the node (the tool of $VM_START):"
    plan_with_test_graph plan-before-hop.txt --to "$VM_CANDIDATE" || return 1
    if ! grep -q "^$VM_START -> " "$EVIDENCE_DIR/plan-before-hop.txt" \
            || ! grep -q -- "-> $VM_CANDIDATE " "$EVIDENCE_DIR/plan-before-hop.txt"; then
        failure "the plan does not go from $VM_START to $VM_CANDIDATE"
        return 1
    fi
    boot0=$(vm cat /proc/sys/kernel/random/boot_id)
    echo "$boot0" >"$EVIDENCE_DIR/boot-before.txt"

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
            HOLD:*)
                failure "the hop is in HOLD"
                vm sudo k4all-upgrade status || true
                return 1 ;;
            NOPLAN)
                # run exits 3 (another node first, a drain) and leaves no
                # plan, or found no path: nothing is going to happen.
                failure "no hop in progress and $VM_CANDIDATE not committed (run: ssh exit $rc)"
                vm sudo k4all-upgrade status || true
                return 1 ;;
        esac
        sleep 20
    done
    if [ "$last" != COMMITTED ]; then
        # 255 is ssh's own: the tool ended with its session, and nobody is
        # left to reboot the node.
        if [ "$rc" = 255 ] && [[ $last == phase=REBOOT\ * ]] \
                && [ "$(vm cat /proc/sys/kernel/random/boot_id || true)" = "$boot0" ]; then
            LOST="the session was lost before the reboot (ssh exit 255, phase REBOOT, still boot $boot0)"
            failure "$LOST"
        else
            failure "no COMMIT within ${HOP_TIMEOUT}s"
        fi
        vm sudo k4all-upgrade status || true
        return 1
    fi
    vm cat /proc/sys/kernel/random/boot_id >"$EVIDENCE_DIR/boot-candidate.txt"
    if [ "$(cat "$EVIDENCE_DIR/boot-candidate.txt")" = "$boot0" ]; then
        failure "the node committed $VM_CANDIDATE without a reboot"
    fi
    say "committed $VM_CANDIDATE"
}

# --- sync (a cluster patch, k4all#300) ----------------------------------------
# What this reads of k4all-upgrade is ticket M3 of k4all#300: the plan line
# of a cluster patch, `run --yes` and its exit codes, and `clusterSync` in
# state.json.

# The state of the sync, in one line (node-checks.py sync-state): SYNCED,
# HOLD: ..., WAITING: ..., NOSYNC, or the phase.
sync_state() {
    local out
    out=$(vm "sudo cat /var/lib/k4all/upgrade/state.json 2>/dev/null || echo NOSTATE") || { echo SSHDOWN; return; }
    [ "$out" = NOSTATE ] && { echo NOSYNC; return; }
    python3 "$HERE/node-checks.py" sync-state "$VM_CANDIDATE" <<<"$out"
}

run_sync() {
    local version boot0 boot1 rc deadline state
    local step="$VM_START -> $VM_CANDIDATE  [cluster patch] manifest sync, no reboot"
    # A final cluster patch is found by the tool itself, as on every
    # cluster: the commands name nothing, and this proves it. A prerelease
    # one (v2.8.1-rc.1, the rehearsal of one) is taken only by name.
    local -a to=()
    case "$VM_CANDIDATE" in
        *-*) to=(--to "$VM_CANDIDATE") ;;
    esac
    version=$(status_field version)
    if [ "$version" != "$VM_START" ]; then
        failure "the node runs '$version', not the image release $VM_START"
        return 1
    fi
    point_at_test_graph || return 1
    say "plan on the node (the tool of $VM_START):"
    plan_with_test_graph plan-before-sync.txt "${to[@]}" || return 1
    # The plan of the sync node with a cluster patch ahead is this one line.
    if ! grep -qF -- "$step" "$EVIDENCE_DIR/plan-before-sync.txt"; then
        failure "the plan has no line '$step'"
        return 1
    fi
    if grep -q "is already the latest reachable release" "$EVIDENCE_DIR/plan-before-sync.txt"; then
        failure "the plan says there is nothing to do before the sync of $VM_CANDIDATE"
        return 1
    fi
    boot0=$(vm cat /proc/sys/kernel/random/boot_id)
    echo "$boot0" | tee "$EVIDENCE_DIR/boot-before-sync.txt" >"$EVIDENCE_DIR/boot-before.txt"
    cluster "$KC" get nodes -o json >"$EVIDENCE_DIR/nodes-before-sync.json" 2>/dev/null || true

    # `run --yes` on the sync node syncs in the foreground: 0 synced, 1 HOLD,
    # 3 it cannot start yet and nothing changed (a component of the fresh
    # install is not ready: again in a while), 2 an error.
    deadline=$(( $(date +%s) + HOP_TIMEOUT ))
    : >"$EVIDENCE_DIR/run.txt"
    while :; do
        say "k4all-upgrade run --yes ${to[*]} (the sync of $VM_CANDIDATE)"
        rc=0
        vm sudo k4all-upgrade run --yes "${to[@]}" >"$EVIDENCE_DIR/run-last.txt" 2>&1 || rc=$?
        cat "$EVIDENCE_DIR/run-last.txt"
        { echo "--- exit $rc"; cat "$EVIDENCE_DIR/run-last.txt"; } >>"$EVIDENCE_DIR/run.txt"
        rm -f "$EVIDENCE_DIR/run-last.txt"
        case "$rc" in
            0) break ;;
            3)
                if [ "$(date +%s)" -ge "$deadline" ]; then
                    failure "the sync could not start within ${HOP_TIMEOUT}s (exit 3)"
                    vm sudo k4all-upgrade status || true
                    return 1
                fi
                say "the sync cannot start yet: again in 60s"
                sleep 60 ;;
            1)
                failure "the sync is in HOLD (exit 1)"
                vm sudo k4all-upgrade status || true
                return 1 ;;
            *)
                failure "k4all-upgrade run --yes failed (exit $rc)"
                vm sudo k4all-upgrade status || true
                return 1 ;;
        esac
    done
    state=$(sync_state)
    say "sync: $state"
    if [ "$state" != SYNCED ]; then
        failure "k4all-upgrade run ended with 0 and the state of the sync is: $state"
        vm sudo k4all-upgrade status || true
        return 1
    fi
    boot1=$(vm cat /proc/sys/kernel/random/boot_id)
    echo "$boot1" >"$EVIDENCE_DIR/boot-after-sync.txt"
    if [ "$boot1" != "$boot0" ]; then
        failure "the node rebooted during the sync (boot $boot0, then $boot1)"
        return 1
    fi
    say "synced $VM_CANDIDATE, same boot ($boot0)"
}

# --- the cluster settles -------------------------------------------------
wait_settled() {
    local deadline tmp msg rc last=""
    tmp=$(mktemp -d)
    deadline=$(( $(date +%s) + SETTLE_TIMEOUT ))
    while [ "$(date +%s)" -lt "$deadline" ]; do
        cluster "$KC" get releasemanifest k4all -o json >"$tmp/releasemanifest.json" 2>/dev/null || true
        cluster "$KC" get pods -A -o json >"$tmp/pods.json" 2>/dev/null || true
        rc=0; msg=$(python3 "$HERE/node-checks.py" settled "$tmp") || rc=$?
        [ "$rc" != 0 ] || msg="settled: every component final, every pod ready"
        [ "$msg" != "$last" ] && say "$msg"
        [ "$rc" != 0 ] || mv -f "$tmp/pods.json" "$SETTLED_PODS"
        # 3: what is left can never come. The check of the pods is red, and says why.
        case "$rc" in 0 | 3) rm -rf "$tmp"; return 0 ;; esac
        last=$msg
        sleep 20
    done
    rm -rf "$tmp"
    say "not settled within ${SETTLE_TIMEOUT}s (the checks say what is left)"
}

# The evidence takes a while after that, and something may make a new pod meanwhile, as KubeVirt
# does when it moves a guest. In its first seconds such a pod is not ready, and nothing is
# wrong: the pods are read again, for START_TIMEOUT at most. Only for a pod that was not there
# when the cluster settled, and next to pods.json: all else goes by the first look.
wait_new_pods() {
    local deadline names last="" next="$EVIDENCE_DIR/.pods-again"
    deadline=$(( $(date +%s) + START_TIMEOUT ))
    while names=$(python3 "$HERE/node-checks.py" starting "$EVIDENCE_DIR" "$SETTLED_PODS"); do
        if [ "$(date +%s)" -ge "$deadline" ]; then
            say "still not ready after ${START_TIMEOUT}s: $names"
            break
        fi
        [ "$names" = "$last" ] || say "made after the cluster settled, and not ready yet: $names"
        last=$names
        sleep 5
        ! cluster "$KC" get pods -A -o json --request-timeout=20s >"$next" 2>/dev/null \
            || mv -f "$next" "$EVIDENCE_DIR/pods-again.json"
    done
    rm -f "$next"
}

# --- main -------------------------------------------------------------------
# Whatever fails before, the evidence is collected and every check runs.
SETTLED_PODS="$EVIDENCE_DIR/.pods-settled"
rm -f "$SETTLED_PODS" "$EVIDENCE_DIR/pods-again.json"
if [ "$INSTALL_RESULT" != 0 ]; then
    failure "the install did not pass phases C-E: no ${VM_JOB}, evidence only"
elif [ "$VM_JOB" = hop ]; then
    : "${VM_START:?VM_START is needed for a hop}"
    run_hop || FAILED=1
elif [ "$VM_JOB" = hopped ]; then
    : "${VM_START:?}" "${VM_BOOT_BEFORE:?}"
    # The two boots, as run_hop saves them.
    echo "$VM_BOOT_BEFORE" >"$EVIDENCE_DIR/boot-before.txt"
    vm cat /proc/sys/kernel/random/boot_id >"$EVIDENCE_DIR/boot-candidate.txt" || FAILED=1
    [ "$(cat "$EVIDENCE_DIR/boot-candidate.txt")" != "$VM_BOOT_BEFORE" ] \
        || failure "the node has not rebooted since before the hop"
    plan_with_test_graph plan-after-hop.txt || FAILED=1
elif [ "$VM_JOB" = sync ]; then
    : "${VM_START:?VM_START is needed for a sync}"
    run_sync || FAILED=1
else
    # The install is over: no boot may come after this one.
    vm cat /proc/sys/kernel/random/boot_id >"$EVIDENCE_DIR/boot-before.txt" || FAILED=1
    { point_at_test_graph && plan_with_test_graph plan-after-install.txt; } || FAILED=1
fi

[ "$FAILED" = 0 ] && wait_settled
say "collecting the evidence in $EVIDENCE_DIR"
"$HERE/collect.sh" "$EVIDENCE_DIR" >/dev/null || failure "collect.sh failed"
wait_new_pods
rm -f "$SETTLED_PODS"

CHECK_ARGS=(--version "$VM_CANDIDATE" --nodes "${VM_NODES:-1}" --graph "$VM_GRAPH" --graph-url "$GRAPH_URL"
            --allow "$HERE/avc-allow.txt" --known-units "$HERE/known-failed-units.txt")
if [ "$VM_JOB" = sync ]; then
    # The node still runs the image release; the cluster runs the cluster
    # patch. The boot ids are read again from the node, after the cluster
    # settled.
    vm cat /proc/sys/kernel/random/boot_id >"$EVIDENCE_DIR/boot-after-sync.txt" 2>/dev/null || true
    CHECK_ARGS=(--version "$VM_START" --cluster-patch "$VM_CANDIDATE"
                --patch-manifest "$VM_SYNC_MANIFEST" --nodes "${VM_NODES:-1}"
                --graph "$VM_GRAPH" --graph-url "$GRAPH_URL"
                --allow "$HERE/avc-allow.txt" --known-units "$HERE/known-failed-units.txt")
elif [ "$VM_JOB" != fresh ]; then
    CHECK_ARGS+=(--start "$VM_START" --digest "$VM_CANDIDATE_DIGEST")
fi
# The boots since then are counted: one per hop, none for an install or a sync.
CHECK_ARGS+=(--boot-before "$(cat "$EVIDENCE_DIR/boot-before.txt" 2>/dev/null || true)")
echo ""
echo "━━━ CHECKS (${VM_JOB}${VM_START:+ from $VM_START} to $VM_CANDIDATE) ━━━"
python3 "$HERE/node-checks.py" check "$EVIDENCE_DIR" "${CHECK_ARGS[@]}" \
    | tee "$EVIDENCE_DIR/checks.txt" || FAILED=1
[ -z "$LOST" ] || echo "✗ $LOST: this says nothing about $VM_CANDIDATE, run it again" \
    | tee -a "$EVIDENCE_DIR/checks.txt"
exit "$FAILED"
