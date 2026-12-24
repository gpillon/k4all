#!/bin/bash
# lab-cluster-sync.sh serve GRAPH              serve GRAPH to the nodes from now on
# lab-cluster-sync.sh sync PATCH IMAGE OUT     sync the lab's cluster, whose nodes
#                                              run IMAGE, to the cluster patch PATCH
# lab-cluster-sync.sh check PATCH IMAGE OUT    what the sync left, on every node
#                                              and in the cluster
#
# For a cluster that lab-cluster.sh made (CLUSTER_DIR). sync does what the person
# at the sync node does: `k4all-upgrade run --yes --to PATCH`, on the control
# plane. The tool's exit code says how it ended (0 synced, 3 it cannot start yet
# and nothing changed: again in a while), and its state.json must say the same.
# A connection that breaks is no end: then the state file alone says it.
#
# CLUSTER_DIR/sync/k4all-release.yaml is the manifest of PATCH. OUT/evidence/NAME
# gets what the checks read (collect.sh, and *-before* and sync-start.txt from
# before the sync), OUT/evidence/cluster the cluster's side, run.txt with every
# answer of the tool, and checks.txt. lab-sync-checks.py judges. Exit 0 when all
# is well.
# shellcheck disable=SC2154 # LAB_*: from network.env
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
: "${CLUSTER_DIR:?}"
usage() { sed -n '2,6p' "${BASH_SOURCE[0]}" >&2; exit 2; }
# shellcheck source=network.env
. "$HERE/network.env"
GRAPH_PORT="${GRAPH_PORT:-8099}"
GRAPH_URL="http://$LAB_HOST_IP:$GRAPH_PORT/upgrade-graph.json"
# The same file: a new address makes the operator read it now, and its requests
# are not taken for the node's.
OPERATOR_URL="$GRAPH_URL?sync"
START_TIMEOUT="${START_TIMEOUT:-1800}"      # seconds, until the cluster is ready for it
SYNC_TIMEOUT="${SYNC_TIMEOUT:-6900}"        # above the tool's own two waits of 45 minutes
SETTLE_TIMEOUT="${SETTLE_TIMEOUT:-1800}"
COLLECT_TIMEOUT="${COLLECT_TIMEOUT:-600}"
POLL="${POLL:-10}"

say() { echo "$(date -u +%T) $*"; }
nodes() { cat "$CLUSTER_DIR/nodes"; }
on() { "$HERE/lab-cluster.sh" ssh "$@"; }
kc() { on control "sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl $*" </dev/null; }
checks() { "$HERE/lab-sync-checks.py" "$@"; }
verdict() { printf '%-4s %-18s %s\n' "$@" | tee -a "$FACTS/checks.txt"; }

save() { # NAME ARGS...: what kubectl answers, in NAME.json; none when it fails
    local name=$1; shift
    rm -f "${FACTS:?}/${name:?}.json"
    if kc "$* -o json" >"$FACTS/.new" 2>/dev/null && [ -s "$FACTS/.new" ]; then
        mv "$FACTS/.new" "$FACTS/$name.json"
    else
        rm -f "${FACTS:?}/.new"
        return 1
    fi
}

# until_done SECONDS COMMAND: run COMMAND until it exits with something else than
# 10 (it goes on), and say what changed. Exit 124 at the end of the time; LAST is
# what it said last.
until_done() {
    local deadline=$((SECONDS + $1)) rc text; shift
    LAST=""
    while :; do
        rc=0; text=$("$@") || rc=$?
        [ -z "$text" ] || [ "$text" = "$LAST" ] || say "$text"
        LAST=$text
        [ "$rc" = 10 ] || return "$rc"
        [ "$SECONDS" -lt "$deadline" ] || return 124
        sleep "$POLL"
    done
}

serve() { # GRAPH
    [ -e "$CLUSTER_DIR/graph/pid" ] || { "$HERE/lab-cluster.sh" serve "$1"; return; }
    # The hop's server: every node reads it already.
    cp "$1" "$CLUSTER_DIR/graph/www/.new"
    mv "$CLUSTER_DIR/graph/www/.new" "$CLUSTER_DIR/graph/www/upgrade-graph.json"
    say "every node reads the graph with the cluster patch"
}

settled() {
    save releasemanifest get releasemanifest k4all && save pods get pods -A \
        || { echo "the cluster does not answer"; return 10; }
    "$HERE/../vm/node-checks.py" settled "$FACTS" || return 10
}

can_start() {
    settled || return 10
    save nodes get nodes && save clusterupgrade get clusterupgrade k4all \
        || { echo "the cluster does not answer"; return 10; }
    if [ "$(jq -r .spec.graphUrl "$FACTS/clusterupgrade.json")" != "$OPERATOR_URL" ]; then
        kc "patch clusterupgrade k4all --type merge -p '{\"spec\": {\"graphUrl\": \"$OPERATOR_URL\"}}'" \
            >/dev/null || true
        echo "the operator gets the graph of this lab"
        return 10
    fi
    checks can-start "$FACTS" --patch "$PATCH" --image "$IMAGE" --nodes "$(nodes | wc -l)" --graph-url "$OPERATOR_URL"
}

# before: what the checks compare with. Nothing is synced when one is missing.
before() {
    local name dir
    for name in $(nodes); do
        dir="$OUT/evidence/$name"
        mkdir -p "$dir"
        { on "$name" cat /proc/sys/kernel/random/boot_id </dev/null >"$dir/boot-before-sync.txt" \
            && on "$name" sudo bootc status --json </dev/null >"$dir/bootc-before.json" \
            && on "$name" date -u +%s </dev/null >"$dir/sync-start.txt" \
            && [ -s "$dir/boot-before-sync.txt" ] && [ -s "$dir/bootc-before.json" ] \
            && [ -s "$dir/sync-start.txt" ]; } \
            || { verdict FAIL start "$name: its boot, image or time could not be read"; return 1; }
    done
    save releasemanifest-before get releasemanifest k4all \
        || { verdict FAIL start "the ReleaseManifest could not be read"; return 1; }
}

sync_state() {
    local rc=0
    on control "sudo sh -c 'f=/var/lib/k4all/upgrade/state.json; if [ -e \$f ]; then cat \$f; else echo null; fi'" \
        </dev/null >"$FACTS/.state" 2>/dev/null && [ -s "$FACTS/.state" ] \
        || { echo "the control plane does not answer"; return 10; }
    mv "$FACTS/.state" "$FACTS/sync-state.json"
    checks sync-state "$PATCH" <"$FACTS/sync-state.json" || rc=$?
    return "$rc"
}

run_tool() { # SECONDS: one `k4all-upgrade run`; its answer in run-last.txt
    local rc=0
    timeout -k 30 "$1" "$HERE/lab-cluster.sh" ssh control \
        "sudo k4all-upgrade run --yes --to $PATCH" </dev/null 2>&1 | tee "$FACTS/run-last.txt" || rc=$?
    { echo "--- $(date -u +%FT%TZ) exit $rc"; cat "$FACTS/run-last.txt"; } >>"$FACTS/run.txt"
    return "$rc"
}

# sync_ends: run the tool until the cluster patch is synced. WHY is why not.
sync_ends() {
    local deadline=$((SECONDS + SYNC_TIMEOUT)) rc state
    while :; do
        [ "$SECONDS" -lt "$deadline" ] || { WHY="not over after ${SYNC_TIMEOUT}s: $WHY"; return 1; }
        rc=0; run_tool $((deadline - SECONDS)) || rc=$?
        case "$rc" in
            0)
                state=0; WHY=$(sync_state) || state=$?
                [ "$state" != 0 ] || return 0
                WHY="k4all-upgrade run ended with 0, and its state says: $WHY"
                return 1 ;;
            3)
                WHY=$(sed -n 's/^.*cannot be synced yet: //p' "$FACTS/run-last.txt" | tail -1)
                WHY=${WHY:-$(tail -1 "$FACTS/run-last.txt")}
                # A manifest that fails a check is refused every time.
                [[ $WHY != *": not applied" ]] || { WHY="refused: $WHY"; return 1; }
                say "it cannot start yet, again in a while" ;;
            124 | 137) WHY="not over after ${SYNC_TIMEOUT}s: $(sync_state || true)"; return 1 ;;
            255)
                say "the connection to the control plane broke"
                state=0; until_done $((deadline - SECONDS)) sync_state || state=$?
                WHY=$LAST
                case "$state" in
                    0) return 0 ;;
                    13) say "nothing has started: again" ;;
                    124) WHY="not over after ${SYNC_TIMEOUT}s: $WHY"; return 1 ;;
                    *) return 1 ;;
                esac ;;
            *)
                state=0; WHY=$(sync_state) || state=$?
                [ "$state" = 12 ] || WHY="$(tail -1 "$FACTS/run-last.txt") ($WHY)"
                WHY="k4all-upgrade run ended with $rc: $WHY"
                return 1 ;;
        esac
        sleep "$POLL"
    done
}

sync() {
    local start rc=0
    until_done "$START_TIMEOUT" can_start || rc=$?
    if [ "$rc" != 0 ]; then
        verdict FAIL can-start "$LAST"
        return 1
    fi
    before || return 1
    verdict PASS start "$(nodes | wc -l) nodes and the cluster, each on $IMAGE"
    start=$SECONDS WHY="it never started"
    sync_ends || { verdict FAIL sync "$WHY"; return 1; }
    echo "sync $((SECONDS - start))" >>"$CLUSTER_DIR/times"
    verdict PASS sync "$IMAGE -> $PATCH by k4all-upgrade run on the control plane in $((SECONDS - start)) s"
}

graph_reads() { # ADDRESS: its requests that got the graph, without the operator's
    grep -c "^$1 .*\"GET /upgrade-graph.json HTTP/[0-9.]*\" 200 " "$CLUSTER_DIR/graph/server.log" || true
}

check() {
    local name ip dir reads rc=0 args control
    until_done "$SETTLE_TIMEOUT" settled || say "not settled within ${SETTLE_TIMEOUT}s: the checks say what is left"
    "$HERE/lab-cluster-upgrade.sh" readiness "$PATCH" "$OUT" || rc=1
    control=$("$HERE/lab-network.sh" node control | cut -d' ' -f3)
    for name in $(nodes); do
        dir="$OUT/evidence/$name"
        ip=$("$HERE/lab-network.sh" node "$name" | cut -d' ' -f3)
        say "$name: collecting its evidence"
        reads=$(graph_reads "$ip")
        SSH_HOST=$ip SSH_PORT=22 CLUSTER_SSH_HOST=$control timeout "$COLLECT_TIMEOUT" \
            "$HERE/../vm/collect.sh" "$dir" >/dev/null || say "$name: not all of its evidence"
        echo $(($(graph_reads "$ip") - reads)) >"$dir/graph-reads.txt"
    done
    # Nothing old: what cannot be read now is a failure.
    save releasemanifest get releasemanifest k4all || true
    save clusterconfig get clusterconfig k4all-cluster-config || true
    save nodes get nodes || true
    save pods get pods -A || true
    save pdbs get poddisruptionbudgets -A || true
    checks cluster "$FACTS" --patch "$PATCH" --image "$IMAGE" --nodes "$(nodes | wc -l)" \
        --manifest "$CLUSTER_DIR/sync/k4all-release.yaml" \
        >"$FACTS/.checks" 2>&1 || rc=1
    tee -a "$FACTS/checks.txt" <"$FACTS/.checks"
    rm -f "${FACTS:?}/.checks"
    grep -q '^[A-Z]* *conditions ' "$FACTS/checks.txt" \
        || { verdict FAIL cluster "the cluster's checks broke off, see the job's log"; rc=1; }
    # The boots at the very end: a node that crashed until now has a new one.
    for name in $(nodes); do
        dir="$OUT/evidence/$name"
        on "$name" cat /proc/sys/kernel/random/boot_id </dev/null >"$dir/boot-after-sync.txt" \
            || rm -f "${dir:?}/boot-after-sync.txt"
        args=()
        [ "$name" != control ] || args=(--sync-node)
        echo "━━━ $name ━━━"
        checks node "$dir" --patch "$PATCH" --image "$IMAGE" --nodes "$(nodes | wc -l)" \
            --graph "$CLUSTER_DIR/graph/www/upgrade-graph.json" --graph-url "$GRAPH_URL" \
            --graph-reads "$(cat "$dir/graph-reads.txt")" --allow "$HERE/../vm/avc-allow.txt" \
            --manifest "$CLUSTER_DIR/sync/k4all-release.yaml" \
            --known-units "$HERE/../vm/known-failed-units.txt" "${args[@]}" 2>&1 \
            | tee "$dir/checks.txt" || rc=1
        # A check that raised printed no verdict.
        grep -qE '^(PASS|FAIL): ' "$dir/checks.txt" \
            || { echo "FAIL checks             they broke off, see the job's log" | tee -a "$dir/checks.txt"; rc=1; }
    done
    return "$rc"
}

COMMAND="${1:-}"
case "$COMMAND $#" in
    "serve 2") serve "$2" ;;
    "sync 4" | "check 4")
        PATCH=$2 IMAGE=$3 OUT=$4
        FACTS="$OUT/evidence/cluster"
        mkdir -p "$FACTS"
        "$COMMAND" ;;
    *) usage ;;
esac
