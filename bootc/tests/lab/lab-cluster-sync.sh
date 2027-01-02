#!/bin/bash
# lab-cluster-sync.sh serve GRAPH              serve GRAPH to the nodes from now on, in
#                                              place of the one that they read, if any
# lab-cluster-sync.sh sync PATCH IMAGE OUT     sync the lab's cluster, whose nodes
#                                              run IMAGE, to the cluster patch PATCH
# lab-cluster-sync.sh check PATCH IMAGE OUT    what the sync left, on every node
#                                              and in the cluster
#
# For a cluster that lab-cluster.sh made (CLUSTER_DIR). LAB_VIA is who asks for
# the sync; the tool of the control plane does it each time:
#
#   command   (default) the person at the sync node: `k4all-upgrade run --yes --to
#             PATCH`. The tool's exit code says how it ended (0 synced, 3 it cannot
#             start yet and nothing changed: again in a while), and its state.json
#             must say the same. A connection that breaks is no end: then the state
#             file alone says it
#   operator  spec.targetRelease of the ClusterUpgrade, as a person does in Headlamp.
#             The operator checks the cluster and asks the node. The end is the
#             operator's own (Succeeded, currentRelease), and the tool's state must
#             say the same
#   timer     nobody: every node gets mode auto and a window that is always open,
#             and the lab waits for k4all-upgrade.timer (every 15 minutes, up to 2
#             late). It never starts the unit: that would test the unit, not the timer
#
# By operator and timer the sync must have started ASKED_TIMEOUT seconds after it was
# asked for; until then a wait is told and is no end. A HOLD, or a manifest that the
# tool refuses, ends it.
#
# LAB_FAULT=hold, on a cluster with Ceph: an OSD stops first. An unhealthy Ceph is the one
# thing that the operator's check for a cluster patch finds and the tool does not look at
# itself. Whoever asks, the sync must be held for that reason (`held`), and `sync` is red.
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
usage() { sed -n '2,7p' "${BASH_SOURCE[0]}" >&2; exit 2; }
# shellcheck source=network.env
. "$HERE/network.env"
GRAPH_PORT="${GRAPH_PORT:-8099}"
GRAPH_URL="http://$LAB_HOST_IP:$GRAPH_PORT/upgrade-graph.json"
# The same file: a new address makes the operator read it now, and its requests
# are not taken for the node's.
OPERATOR_URL="$GRAPH_URL?sync"
START_TIMEOUT="${START_TIMEOUT:-1800}"      # seconds, until the cluster is ready for it
# Above the tool's waits: 90 minutes for an operator that never gets Ready, or an hour
# for one whose third try works and then 45 minutes for the components.
SYNC_TIMEOUT="${SYNC_TIMEOUT:-6900}"
VIA="${LAB_VIA:-command}"
case "$VIA" in      # the operator looks every 30 s, the agent every minute
    timer) ASKED_TIMEOUT="${ASKED_TIMEOUT:-2100}" ;;    # two passes of the timer
    *) ASKED_TIMEOUT="${ASKED_TIMEOUT:-900}" ;;
esac
REPORT_TIMEOUT="${REPORT_TIMEOUT:-300}"     # for the operator to say what the tool says
CHECKED_TIMEOUT="${CHECKED_TIMEOUT:-120}"   # for the operator's check before the timer
HEALTH_TIMEOUT="${HEALTH_TIMEOUT:-600}"     # until Rook says that an OSD is down
HOLD_WATCH="${HOLD_WATCH:-120}"             # that a sync on hold stays there: two looks of the agent
TIMER_WINDOW='window: {days: [Mon, Tue, Wed, Thu, Fri, Sat, Sun], start: "00:00", durationMinutes: 1440}'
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

save_last() { # as save, three tries: one lost answer is no failure of the cluster
    local try
    for try in 1 2 3; do
        ! save "$@" || return 0
        [ "$try" = 3 ] || sleep "$POLL"
    done
    return 1
}

serve() { # GRAPH
    [ -e "$CLUSTER_DIR/graph/pid" ] || { "$HERE/lab-cluster.sh" serve "$1"; return; }
    # The server that is there: every node reads it already.
    cp "$1" "$CLUSTER_DIR/graph/www/.new"
    mv "$CLUSTER_DIR/graph/www/.new" "$CLUSTER_DIR/graph/www/upgrade-graph.json"
    say "the lab serves another graph from now on"
}

settled() {
    save releasemanifest get releasemanifest k4all && save pods get pods -A \
        || { echo "the cluster does not answer"; return 10; }
    "$HERE/../vm/node-checks.py" settled "$FACTS" || return $(($? == 3 ? 1 : 10))    # 3: never
}

can_start() {
    settled || return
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
    save pods-before get pods -A \
        || { verdict FAIL start "the pods could not be read"; return 1; }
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

# started: the sync has begun, by sync-state.json: from then on it is waited for.
started() { jq -e '.clusterSync.phase // "" | . == "SYNC" or . == "DONE"' "$FACTS/sync-state.json" >/dev/null 2>&1; }

# keep_check: the operator's report about PATCH, when clusterupgrade.json has it.
keep_check() {
    [ ! -e "$FACTS/readiness-sync.json" ] || return 0
    jq -e --arg p "$PATCH" '.status.readiness.release == $p' "$FACTS/clusterupgrade.json" >/dev/null 2>&1 || return 1
    cp "$FACTS/clusterupgrade.json" "$FACTS/readiness-sync.json"
}
say_check() {
    if [ -e "$FACTS/readiness-sync.json" ]; then
        verdict PASS sync-readiness "the operator checked the cluster for $PATCH before the sync: $(
            jq -r '.status.readiness | "\(.checkedAt), \(.summary.blocks // 0) blockers"' "$FACTS/readiness-sync.json")"
    else
        verdict WARN sync-readiness "no check of the operator for $PATCH was seen before the sync"
    fi
}

# too_late BEGAN: WHY, when the sync has not started in time.
too_late() {
    [ $((SECONDS - $1)) -ge "$ASKED_TIMEOUT" ] || return 1
    WHY="has not started ${ASKED_TIMEOUT}s after it was asked: $WHY"
}

# operator_ends: ask the operator, and wait until it says that the sync is over.
operator_ends() {
    local asked=$SECONDS began="" held="" odd=0 rc state said text shown=""
    rm -f "${FACTS:?}/readiness-sync.json"
    say "targetRelease $PATCH"
    kc "patch clusterupgrade k4all --type merge -p '{\"spec\": {\"targetRelease\": \"$PATCH\"}}'" >/dev/null \
        || { WHY="the API server refused targetRelease $PATCH"; return 1; }
    while :; do
        rc=10 said="the cluster does not answer"
        if save clusterupgrade get clusterupgrade k4all; then
            rc=0; said=$(checks operator-state "$FACTS" --patch "$PATCH") || rc=$?
            keep_check || true
        fi
        state=0; text=$(sync_state) || state=$?
        [ "$said" = "$shown" ] || say "$said"
        shown=$said WHY=$said
        # The operator's message may be cut; the tool's state is not.
        [[ $text != *": not applied"* ]] || { rc=14; said=$text; }
        ! started || began=${began:-$SECONDS}
        case "$rc" in
            0)  [ "$state" != 0 ] || return 0
                WHY="the operator says Succeeded, and the tool's state says: $text"
                # The control plane may not have answered: not at the first look.
                odd=$((odd + 1)); [ "$odd" -lt 3 ] || return 1 ;;
            12) return 1 ;;
            14) WHY="refused: $said"; return 1 ;;
            *)  if [ "$state" = 12 ]; then
                    held=${held:-$SECONDS}
                    WHY="the tool says $text, and the operator does not say so: $said"
                    [ $((SECONDS - held)) -lt "$REPORT_TIMEOUT" ] || return 1
                elif [ "$state" != 0 ] && [ -z "$began" ] && too_late "$asked"; then
                    return 1
                fi ;;
        esac
        [ $((SECONDS - asked)) -lt "$SYNC_TIMEOUT" ] || { WHY="not over after ${SYNC_TIMEOUT}s: $WHY"; return 1; }
        sleep "$POLL"
    done
}

timer_shows() { # the timer of the control plane, as systemd says it, in timer.txt
    on control "systemctl show k4all-upgrade.timer --timestamp=unix -p ActiveState -p LastTriggerUSec" \
        </dev/null >"$FACTS/timer.txt" 2>/dev/null || true
    TIMER_ACTIVE=$(sed -n 's/^ActiveState=//p' "$FACTS/timer.txt")
    TIMER_FIRED=$(sed -n 's/^LastTriggerUSec=@\([0-9]*\).*/\1/p' "$FACTS/timer.txt")
}

auto_mode() {
    local name
    for name in $(nodes); do
        printf 'mode: auto\ngraphUrl: %s\n%s\n' "$GRAPH_URL" "$TIMER_WINDOW" \
            | on "$name" "sudo tee /etc/k4all-upgrade.yaml >/dev/null" \
            || { WHY="$name: cannot write /etc/k4all-upgrade.yaml"; return 1; }
    done
    say "every node is in mode auto: waiting for the timer of the control plane"
}

# timer_ends: mode auto on every node, and wait for the control plane's timer.
timer_ends() {
    local asked=$SECONDS began="" since state text shown="" checked
    timer_shows
    [ "$TIMER_ACTIVE" = active ] \
        || { WHY="k4all-upgrade.timer is ${TIMER_ACTIVE:-unknown} on the control plane"; return 1; }
    # The timer's pass reads the operator's last check: one for PATCH, and not only
    # when the periodic one is due.
    rm -f "${FACTS:?}/readiness-sync.json"
    kc annotate clusterupgrade k4all --overwrite k4all.magesgate.com/check-readiness=now >/dev/null || true
    checked=$SECONDS
    until { save clusterupgrade get clusterupgrade k4all && keep_check; } \
            || [ $((SECONDS - checked)) -ge "$CHECKED_TIMEOUT" ]; do sleep "$POLL"; done
    since=$(on control date -u +%s </dev/null) || { WHY="the control plane does not say the time"; return 1; }
    auto_mode || return 1
    asked=$SECONDS
    while :; do
        state=0; text=$(sync_state) || state=$?
        [ "$text" = "$shown" ] || say "$text"
        shown=$text WHY=$text
        if [ -z "$began" ] && started; then
            began=$SECONDS START=$SECONDS WAITED=$((SECONDS - asked))
            timer_shows
        fi
        case "$state" in
            0) break ;;
            12) return 1 ;;
        esac
        [[ $text != *": not applied"* ]] || { WHY="refused: $text"; return 1; }
        if [ -z "$began" ]; then
            ! too_late "$asked" || return 1
        elif [ $((SECONDS - began)) -ge "$SYNC_TIMEOUT" ]; then
            WHY="not over after ${SYNC_TIMEOUT}s: $WHY"; return 1
        fi
        sleep "$POLL"
    done
    if [ -z "$TIMER_FIRED" ] || [ "$TIMER_FIRED" -lt "$since" ]; then
        WHY="$PATCH is synced, and who started it is not known: k4all-upgrade.timer $([ -z "$TIMER_FIRED" ] \
            && echo "does not say when it fired" || echo "fired last $((since - TIMER_FIRED)) s before the lab asked")"
        return 1
    fi
    verdict PASS sync-timer "k4all-upgrade.timer fired $((TIMER_FIRED - since)) s after the lab set mode auto; nobody started its unit"
}

# osd_is_down: not any warning. With an old one in Ceph's history (RECENT_CRASH,
# BLUESTORE_SLOW_OP_ALERT) the operator lets a sync go.
osd_is_down() {
    save cephcluster -n rook-ceph get cephcluster rook-ceph || { echo "the cluster does not answer"; return 10; }
    jq -r '.status.ceph | (.details // {} | keys) as $why | if any($why[]; . == "OSD_DOWN") then "Ceph says \(.health): an OSD is down"
        elif .health == "HEALTH_OK" then "Ceph is still HEALTH_OK"
        else "no OSD is down yet: \(.health) (\($why | join(", ")))" end' "$FACTS/cephcluster.json"
    jq -e '.status.ceph.details // {} | has("OSD_DOWN")' "$FACTS/cephcluster.json" >/dev/null || return 10
}

# operator_found: the operator's check for PATCH has a blocker. It checks for a
# prerelease only when targetRelease names it, and paused it asks no node.
operator_found() {
    save clusterupgrade get clusterupgrade k4all || { echo "the cluster does not answer"; return 10; }
    jq -e --arg p "$PATCH" --arg was "$CHECKED" '.status.readiness | .release == $p and .checkedAt != $was
        and (.summary.blocks // 0) > 0' "$FACTS/clusterupgrade.json" >/dev/null \
        || { echo "the operator has reported no blocker for $PATCH"; return 10; }
}

operator_holds() {
    local rc=0 said
    save clusterupgrade get clusterupgrade k4all || { echo "the cluster does not answer"; return 10; }
    said=$(checks operator-state "$FACTS" --patch "$PATCH") || rc=$?
    echo "$said"
    case "$rc" in 11) return 0 ;; 10) return 10 ;; *) return 1 ;; esac
}

timer_holds() {
    local said
    said=$(sync_state) || true
    echo "$said"
    [[ $said != "WAITING: "* ]] || return 0
    ! started || return 1
    return 10
}

# hold_ends: break Ceph, ask, and see the sync held for it. WHY is the reason; exit 1
# with WHY when it is not held.
hold_ends() {
    local rc=0 CHECKED watch
    say "one OSD stops, on purpose (LAB_FAULT)"
    kc "-n rook-ceph scale deployment rook-ceph-osd-0 --replicas=0" >/dev/null \
        || { WHY="the OSD could not be stopped"; return 1; }
    until_done "$HEALTH_TIMEOUT" osd_is_down || { WHY="$LAST, and nothing is there to hold a sync"; return 1; }
    if [ "$VIA" = operator ]; then
        kc "patch clusterupgrade k4all --type merge -p '{\"spec\": {\"targetRelease\": \"$PATCH\"}}'" >/dev/null \
            || { WHY="the API server refused targetRelease $PATCH"; return 1; }
        until_done "$ASKED_TIMEOUT" operator_holds || rc=$?
        WHY=$LAST
    else
        save clusterupgrade get clusterupgrade k4all || true
        CHECKED=$(jq -r '.status.readiness.checkedAt // ""' "$FACTS/clusterupgrade.json" 2>/dev/null || true)
        kc "patch clusterupgrade k4all --type merge -p '{\"spec\": {\"paused\": true, \"targetRelease\": \"$PATCH\"}}'" \
            >/dev/null || { WHY="the API server refused targetRelease $PATCH"; return 1; }
        kc annotate clusterupgrade k4all --overwrite k4all.magesgate.com/check-readiness=now >/dev/null || true
        until_done "$HEALTH_TIMEOUT" operator_found || { WHY=$LAST; return 1; }
        cp "$FACTS/clusterupgrade.json" "$FACTS/readiness-sync.json"
        if [ "$VIA" = command ]; then
            run_tool "$SYNC_TIMEOUT" || rc=$?
            [ "$rc" = 3 ] || { WHY="k4all-upgrade run ended with $rc: $(tail -1 "$FACTS/run-last.txt")"; return 1; }
            rc=0 WHY=$(sed -n 's/^.*cannot be synced yet: //p' "$FACTS/run-last.txt" | tail -1)
        else
            auto_mode || return 1
            until_done "$ASKED_TIMEOUT" timer_holds || rc=$?
            WHY=$LAST
        fi
    fi
    [ "$rc" != 124 ] || { WHY="nobody said that it is held in ${ASKED_TIMEOUT}s: $WHY"; return 1; }
    [ "$rc" = 0 ] || { WHY="the sync started or ended: $WHY"; return 1; }
    [[ $WHY == *Ceph* ]] || { WHY="held for another reason: $WHY"; return 1; }
    watch=$SECONDS
    until [ $((SECONDS - watch)) -ge "$HOLD_WATCH" ]; do
        sleep "$POLL"
        [ "$VIA" != operator ] || operator_holds >/dev/null || [ $? = 10 ] || { WHY="it was held, and then ended: $WHY"; return 1; }
        sync_state >/dev/null || true
        ! started || { WHY="it was held, and then the sync started: $WHY"; return 1; }
    done
    save releasemanifest get releasemanifest k4all \
        && [ "$(jq -r .spec.osImage.imageTag "$FACTS/releasemanifest.json")" = "$IMAGE" ] \
        || { WHY="it was held, and the cluster does not say that it runs $IMAGE: $WHY"; return 1; }
}

sync() {
    local rc=0 how
    until_done "$START_TIMEOUT" can_start || rc=$?
    if [ "$rc" != 0 ]; then
        verdict FAIL can-start "$LAST"
        return 1
    fi
    before || return 1
    verdict PASS start "$(nodes | wc -l) nodes and the cluster, each on $IMAGE"
    if [ "${LAB_FAULT:-}" = hold ]; then
        WHY="it was never asked for"
        hold_ends || { verdict FAIL held "$WHY"; return 1; }
        verdict PASS held "asked by $VIA, and the cluster still runs $IMAGE ${HOLD_WATCH} s later: $WHY"
        verdict FAIL sync "held, as it must be (LAB_FAULT=hold)"
        return 1
    fi
    START=$SECONDS WAITED=0 WHY="it never started"
    case "$VIA" in
        command) how="by k4all-upgrade run on the control plane"; sync_ends || rc=1 ;;
        operator) how="through the ClusterUpgrade, which says Succeeded,"; operator_ends || rc=1; say_check ;;
        timer) how="by the node's own timer (mode auto)"; timer_ends || rc=1; say_check ;;
    esac
    [ "$rc" = 0 ] || { verdict FAIL sync "$WHY"; return 1; }
    echo "sync $((SECONDS - START))" >>"$CLUSTER_DIR/times"
    date +%s >"$CLUSTER_DIR/ended"      # for lab-workloads.sh, as after a hop
    [ "$VIA" != timer ] || how+=", seen $WAITED s after it was asked,"
    verdict PASS sync "$IMAGE -> $PATCH $how in $((SECONDS - START)) s"
}

graph_reads() { # ADDRESS: its requests that got the graph, without the operator's
    grep -c "^$1 .*\"GET /upgrade-graph.json HTTP/[0-9.]*\" 200 " "$CLUSTER_DIR/graph/server.log" || true
}

check() {
    local name ip dir reads rc=0 args control
    until_done "$SETTLE_TIMEOUT" settled || [ $? != 124 ] || say "not settled within ${SETTLE_TIMEOUT}s: the checks say what is left"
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
    # Nothing old: what cannot be read now is a failure, after three tries.
    save_last releasemanifest get releasemanifest k4all || true
    save_last clusterconfig get clusterconfig k4all-cluster-config || true
    save_last nodes get nodes || true
    save_last pods get pods -A || true
    save_last pdbs get poddisruptionbudgets -A || true
    save_last events get events -A || true
    save_last clusterupgrade get clusterupgrade k4all || true
    checks cluster "$FACTS" --patch "$PATCH" --image "$IMAGE" --nodes "$(nodes | wc -l)" \
        --manifest "$CLUSTER_DIR/sync/k4all-release.yaml" --since "$(cat "$OUT/evidence/control/sync-start.txt")" \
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
            --known-units "$HERE/../vm/known-failed-units.txt" --via "$VIA" "${args[@]}" 2>&1 \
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
