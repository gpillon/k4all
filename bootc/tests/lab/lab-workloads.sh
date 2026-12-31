#!/bin/bash
# lab-workloads.sh setup OUT    turn Rook/Ceph and KubeVirt (in emulation) on in
#                               the lab's cluster, and wait until both are healthy
# lab-workloads.sh guest OUT    start the guest that the hop must migrate. Again in the same
#                               cluster, for the hop after a sync: the same guest goes on,
#                               and what is judged later counts from now on
# lab-workloads.sh settle OUT   after a hop, before the node checks: wait until Rook has
#                               moved every daemon and Ceph is healthy after that. The
#                               verdict on Ceph is check's and check-hop's, and they give
#                               it no second wait. ROLLOUT_LEVEL=WARN: a daemon that Rook
#                               left behind is not red (the hop before a sync)
# lab-workloads.sh check OUT    after the hop: Ceph is healthy and always
#                               served, KubeVirt has finished its own update, the
#                               guest was migrated and runs
# lab-workloads.sh check-hop OUT    after a hop of a cluster that has no guest yet: Ceph
#                               is healthy, KubeVirt has finished its own update
# lab-workloads.sh check-sync OUT   after the sync of a cluster patch: Rook has moved
#                               every daemon, Ceph is healthy, the guest never stopped.
#                               What Ceph did meanwhile has the limits of a hop
# lab-workloads.sh fault OUT    LAB_FAULT=ceph-unhealthy: stop one OSD and look
#                               at Ceph once more. Else nothing
# lab-workloads.sh logs OUT     the logs of Ceph's mons and MDS and of Rook's
#                               operator, as far as each node answers: ceph-logs/NODE.txt.gz
#
# For a cluster that lab-cluster.sh made with LAB_WORKLOADS=ceph-vm: each node has
# a blank disk, which Rook takes. With another LAB_WORKLOADS this does nothing.
# k4all sets both up, as it does for a person: by the ClusterConfig.
#
# OUT/evidence/cluster gets the facts and checks.txt; lab-workload-checks.py
# judges them, with what lab-sampler.sh, which must run, writes there from the start
# of the guest on: its console, and Ceph during the hop. Exit 0 when all is well.
#
# LAB_FAULT, to see it red. ceph-unhealthy: only after all other checks of the
# hop, because the operator, too, reports an OSD that is down and its budget:
# so exactly one line of checks.txt is red, "ceph". lost-vmi: the guest is one
# that a drain shuts down, and exactly "guest" is red. Its volume is for one node at a
# time, so it cannot migrate: else KubeVirt's own update may move it to a node that is
# done, before its own node is drained. old-image (lab-hop.sh breaks a worker): the
# guest is never on that node. Nothing migrates from a node without a virt-handler, so its
# drain would have no end. It is the node that hops last, by the names of the nodes, as the
# operator does it, and is in CLUSTER_DIR/last-to-hop: it has the old image for the longest time.
# shellcheck disable=SC2154 # LAST_TEXT: from cluster-facts.sh, until_done sets it
set -euo pipefail
SYNC=""
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
: "${CLUSTER_DIR:?}"
[ $# = 2 ] || { sed -n '2,23p' "${BASH_SOURCE[0]}" >&2; exit 2; }
[ "${LAB_WORKLOADS:-none}" = ceph-vm ] || exit 0
SETUP_TIMEOUT="${SETUP_TIMEOUT:-3000}"      # seconds
GUEST_TIMEOUT="${GUEST_TIMEOUT:-400}"       # until it runs, or was migrated
KUBEVIRT_TIMEOUT="${KUBEVIRT_TIMEOUT:-1200}" # to finish its own update after the hop
CEPH_TIMEOUT="${CEPH_TIMEOUT:-600}"         # to recover from the last reboot
# For Rook to finish after a hop or a sync. The longest of the real runs is 570, a sync that
# moved every daemon (51884264761); after hops it was 95 to 391. Rook itself waits 600 for a mon
# that is away, or for an OSD that may not stop yet, and that must fit in once, with a slow
# registry too: each node pulls the image of Ceph while its mon waits. It is wide because it is
# red: such a run stops a release, and none starts again by itself.
ROLLOUT_TIMEOUT="${ROLLOUT_TIMEOUT:-1800}"
POLL="${POLL:-10}"
FACTS="$2/evidence/cluster"
NODES=$(wc -l <"$CLUSTER_DIR/nodes")
GUEST="-n k4all-lab-guest"
NOT_ON="requiredDuringSchedulingIgnoredDuringExecution: {nodeSelectorTerms: [{matchExpressions: [\
{key: kubernetes.io\/hostname, operator: NotIn, values: ['@NODE@']}]}]}"
mkdir -p "$FACTS"
# shellcheck source=cluster-facts.sh
. "$HERE/cluster-facts.sh"
checks() { "$HERE/lab-workload-checks.py" "$@"; }

# conclude SECONDS COMMAND: wait for COMMAND. Its last line is a check.
conclude() {
    local rc=0
    until_done "$@" || rc=$?
    [ "$rc" != 124 ] || say "still so after $1 s: $(tail -1 <<<"$LAST_TEXT")"
    tail -1 <<<"$LAST_TEXT" >>"$FACTS/checks.txt"
    [ "$rc" = 0 ]       # not 124: that would be a limit of lab-hop.sh
}

ceph_facts() {
    save cephcluster -n rook-ceph get cephcluster rook-ceph \
        && save osds -n rook-ceph get deployments -l app=rook-ceph-osd
}
setup_state() {
    { ceph_facts && save kubevirt -n kubevirt get kubevirt kubevirt \
        && save releasemanifest get releasemanifest k4all && save pods get pods -A; } \
        || { echo "Rook or KubeVirt is not there yet"; return 10; }
    checks setup "$FACTS" --nodes "$NODES" --since "$SINCE" || return
    "$HERE/../vm/node-checks.py" settled "$FACTS" || return $(($? == 3 ? 1 : 10))    # 3: never
}
ceph_state() {
    # Nothing old, as in guest_facts.
    rm -f "$FACTS/cephcluster.json" "$FACTS/osds.json"
    ceph_facts || true
    checks ceph "$FACTS" --nodes "$NODES" --since "$SINCE"
}
guest_facts() {
    # Nothing old: a guest that is gone must not be seen in the last answer.
    rm -f "$FACTS/vmis.json" "$FACTS/vmims.json" "$FACTS/guest-pods.json"
    # shellcheck disable=SC2086 # GUEST is an option and its value
    { save vmis $GUEST get vmi && save vmims $GUEST get vmim && save guest-pods $GUEST get pods; } || true
}
kubevirt_state() {
    rm -f "$FACTS/kubevirt.json" "$FACTS/cdi.json"
    { save kubevirt -n kubevirt get kubevirt kubevirt && save cdi get cdi cdi; } || true
    checks kubevirt "$FACTS" ${SYNC:+--sync}
}
# since_end: the seconds since the hop or the sync ended. lab-cni.sh may have come in between.
since_end() { echo $(($(date +%s) - $(cat "$CLUSTER_DIR/ended" 2>/dev/null || date +%s))); }
rollout_state() {
    # Nothing old, as in guest_facts.
    rm -f "$FACTS/cephcluster.json" "$FACTS/daemons.json" "$FACTS/releasemanifest.json"
    save cephcluster -n rook-ceph get cephcluster rook-ceph \
        && save daemons -n rook-ceph get deployments -l rook_cluster=rook-ceph \
        && save releasemanifest get releasemanifest k4all || true
    checks ceph-rollout "$FACTS" --after "$(since_end)" --of "$ENDED"
}
# What Rook's operator said of why it left a daemon as it is, on each node where it ran: the
# logs that lab-keep-ceph-logs.sh keeps, without the lines that go on all the time, and with
# those that say when it began again.
rook_said() {
    local name
    while read -r name; do
        echo "## $name"
        timeout 30 "$HERE/lab-cluster.sh" ssh "$name" "sudo sh -c 'cat /var/log/k4all-lab-ceph/rook-ceph-operator-*.log \
            | grep -E \" [WE] \\| | not |\\] reconciling ceph cluster\" | grep -vE \"\\| (disruption|exec|cephclient):\" | tail -c 1000000'" \
            </dev/null 2>/dev/null || echo "not read"
    done <"$CLUSTER_DIR/nodes" >"$FACTS/rook-said.txt"
}
watched_since() { cat "$CLUSTER_DIR/watched-since"; }
guest_ready() { guest_facts; checks guest-ready "$FACTS" ${LOST:+--stays}; }
guest_state() { guest_facts; checks guest "$FACTS" --nodes "$NODES" --since "$(watched_since)" ${SYNC:+--sync}; }

# What held the guest's console, when it came late. It is for a person: no verdict, and
# red for nothing, also when it cannot be said.
guest_log() { checks guest-log "$FACTS" --since "$(watched_since)" | tee -a "$FACTS/checks.txt" || true; }

# rook_logs WHEN: the names, sizes and times of the log files that Ceph's tools leave on
# each node, in rook-logs-WHEN.txt. Never what is in them, which can be a key. No check
# reads it: Rook 1.21.5 deletes ceph-volume.log there, and this shows it.
rook_logs() {
    local name
    while read -r name; do
        echo "## $name"
        timeout 30 "$HERE/lab-cluster.sh" ssh "$name" \
            "sudo ls -l --time-style=full-iso /var/lib/rook/rook-ceph/log" </dev/null 2>&1 || true
    done <"$CLUSTER_DIR/nodes" >"$FACTS/rook-logs-$1.txt"
}

# crashes SINCE: whether a daemon of Ceph crashed. Ceph itself may not know it yet:
# ceph-crash tells it of new dumps every ten minutes, and in a sync the last daemons are
# updated less than that before the end. So each node is asked for its dumps: for their
# names, which have the time, and never for what is in them.
crashes() {
    local name
    while read -r name; do
        echo "## $name"
        timeout 30 "$HERE/lab-cluster.sh" ssh "$name" "sudo find /var/lib/rook/rook-ceph -maxdepth 3 \
            -path '*/crash/*' -name '*Z_*'" </dev/null 2>/dev/null || echo "not read"
    done <"$CLUSTER_DIR/nodes" >"$FACTS/crash-dumps.txt"
    checks ceph-crash "$FACTS" --nodes "$NODES" --since "$1" | tee -a "$FACTS/checks.txt"
}

setup() {
    local start=$SECONDS
    kc "patch clusterconfig k4all-cluster-config --type merge -p" \
        "'{\"spec\": {\"features\": {\"rook\": {\"enabled\": true}, \"virt\": {\"enabled\": true, \"emulation\": \"true\"}}}}'"
    until_done "$SETUP_TIMEOUT" setup_state || {
        echo "Ceph or KubeVirt is not ready: $(tail -1 <<<"$LAST_TEXT")" >>"$CLUSTER_DIR/failures"
        return 1
    }
    echo "workloads $((SECONDS - start))" >>"$CLUSTER_DIR/times"
    rook_logs before || true
}

guest() {
    local eviction=LiveMigrate run=Always access=ReadWriteMany LOST="" not="" name
    local bootstrap="key: node-role.kubernetes.io\/control-plane, operator: Exists" by_name=()
    # With three control planes only its name says which one it is.
    ! grep -qx control2 "$CLUSTER_DIR/nodes" || by_name=(-e "s/$bootstrap/key: kubernetes.io\/hostname, \
operator: In, values: ['$(on control hostname </dev/null)']/")
    [ "${LAB_FAULT:-}" != lost-vmi ] || { eviction=None run=Once access=ReadWriteOnce LOST=yes; }
    if [ "${LAB_FAULT:-}" = old-image ]; then
        sed 1d "$CLUSTER_DIR/nodes" | while read -r name; do
            echo "$(on "$name" hostname </dev/null) $name"
        done | LC_ALL=C sort | tail -1 >"$CLUSTER_DIR/last-to-hop"
        read -r not name <"$CLUSTER_DIR/last-to-hop"
    fi
    sed -e "s/@EVICTION@/$eviction/" -e "s/@RUN@/$run/" -e "s/@ACCESS@/$access/" \
        -e "s/# @NOT_ON@/${not:+$NOT_ON}/" -e "s/@NODE@/$not/" "${by_name[@]}" "$HERE/workload-guest.yaml" | kc "apply -f -"
    touch "$CLUSTER_DIR/sample-workloads"
    conclude "$GUEST_TIMEOUT" guest_ready || return 1
    jq '.items[0]' "$FACTS/vmis.json" >"$FACTS/guest-before.json"
    cp "$FACTS/console.log" "$FACTS/console-before.txt"
    # Both are healthy and watched, and nothing is drained yet.
    date -u +%FT%TZ >"$CLUSTER_DIR/watched-since"
}

memory_of_nodes() {
    local name
    while read -r name; do
        echo "## $name"
        on "$name" "free -m; df -h /var" </dev/null || true
    done <"$CLUSTER_DIR/nodes" >"$FACTS/memory.txt"
}

# rolled_out: wait until Rook is done, and say it, with what Rook said when it is not.
rolled_out() {
    if until_done "$ROLLOUT_TIMEOUT" rollout_state; then
        tail -1 <<<"$LAST_TEXT" >>"$FACTS/checks.txt"
        return
    fi
    rook_said
    checks ceph-rollout "$FACTS" --after "$(since_end)" --of "$ENDED" --late \
        --since "$(cat "$CLUSTER_DIR/watched-since" 2>/dev/null)" \
        | sed "s/^FAIL/${ROLLOUT_LEVEL:-FAIL}/" | tee -a "$FACTS/checks.txt"
    [ "${ROLLOUT_LEVEL:-FAIL}" != FAIL ]
}

# settled WAIT END: the hop or the sync, END, is over, and does not wait for the daemons,
# which Rook moves one by one. WAIT: conclude when Ceph's state is a check here, or later
# when that check comes after the node checks. The time is an upper limit: ceph_state wants a
# look of Rook at Ceph that is newer than the last daemon's move, also when Ceph was healthy
# all the time.
settled() {
    local rc=0 all=yes ENDED=$2
    rolled_out || rc=1
    [[ $(tail -1 "$FACTS/checks.txt") = "PASS "* ]] || all=""
    SINCE=$(on control date -u +%FT%TZ) || return 1
    "$1" "$CEPH_TIMEOUT" ceph_state || { rc=1; all=""; }
    if [ -n "$all" ]; then
        verdict PASS ceph-settled "at most $(since_end) s after the lab saw the end of the $2 every daemon had its version and Ceph was healthy, by Rook's next look at it"
    else
        verdict WARN ceph-settled "not seen in the $(since_end) s after the end of the $2: every daemon with its version, and then a healthy Ceph"
    fi
    return "$rc"
}

# later SECONDS COMMAND: wait for COMMAND. When it does not come, its last line is the check
# that ceph_after_hop gives.
later() {
    until_done "$@" || {
        tail -1 <<<"$LAST_TEXT" | sed "s/\$/, still so after $1 s, before the node checks/" >"$CLUSTER_DIR/ceph-late"
        return 1
    }
}

# Ceph after the node checks. One that had its time before them, in settle, gets no more.
ceph_after_hop() {
    if [ -e "$CLUSTER_DIR/ceph-late" ]; then
        tee -a "$FACTS/checks.txt" <"$CLUSTER_DIR/ceph-late"
        return 1
    fi
    SINCE=$(on control date -u +%FT%TZ) || return 1
    conclude "$CEPH_TIMEOUT" ceph_state
}

check() {
    local rc=0
    WATCHED=$(watched_since)
    memory_of_nodes
    ceph_after_hop || rc=1
    # A release may move KubeVirt itself, which then migrates every guest once more.
    conclude "$KUBEVIRT_TIMEOUT" kubevirt_state || rc=1
    conclude "$GUEST_TIMEOUT" guest_state || rc=1
    guest_log
    # Last: from before the first drain until Ceph has recovered from the last one.
    checks ceph-hop "$FACTS" --nodes "$NODES" --since "$WATCHED" \
        --hops "${LAB_HOPS:-1}" | tee -a "$FACTS/checks.txt" || rc=1
    checks ceph-cordon "$FACTS" --since "$WATCHED" | tee -a "$FACTS/checks.txt" || true
    # settle's verdict: Rook has had its time.
    ! grep -q "^FAIL ceph-rollout " "$FACTS/checks.txt" || rc=1
    crashes "$WATCHED" || rc=1
    rook_logs after || true
    return "$rc"
}

# The hop before a sync, from golden disks. The sync must begin on a cluster that is
# done with the hop, and so must the operator's readiness report. What Ceph did during
# the hop is the hop scenario's to judge. KubeVirt's word on guests was never seen in a
# cluster that has none: a WARN, never red.
check_hop() {
    local rc=0
    SYNC=yes
    ceph_after_hop || rc=1
    conclude "$KUBEVIRT_TIMEOUT" kubevirt_state || true
    rook_logs after || true
    return "$rc"
}

# After a sync no node was away. Red is only what is surely wrong: Rook left a daemon behind,
# Ceph is not healthy at the end, or did worse than in a hop, or the guest stopped or lost
# what it wrote. The rest is a WARN. For a release it is no small one: the gate wants a PASS of
# ceph-rollout, kubevirt and guest, and no crash of Ceph (MUST_PASS in
# release_planner/lab_gate.py).
check_sync() {
    local rc=0
    SYNC=yes
    memory_of_nodes
    settled conclude sync || rc=1
    conclude "$KUBEVIRT_TIMEOUT" kubevirt_state || true
    conclude "$GUEST_TIMEOUT" guest_state || [ "$(tail -1 <<<"$LAST_TEXT" | cut -d' ' -f1)" != FAIL ] || rc=1
    guest_log
    checks ceph-sync "$FACTS" --nodes "$NODES" --since "$(watched_since)" \
        | tee -a "$FACTS/checks.txt" || rc=1
    crashes "$(watched_since)" || rc=1
    rook_logs after || true
    return "$rc"
}

fault() {
    [ "${LAB_FAULT:-}" = ceph-unhealthy ] || return 0
    say "one OSD stops, on purpose (LAB_FAULT)"
    kc "-n rook-ceph scale deployment rook-ceph-osd-0 --replicas=0"
    sleep "${FAULT_SETTLE:-120}"    # until Ceph calls it down
    SINCE=$(on control date -u +%FT%TZ)
    conclude "$CEPH_TIMEOUT" ceph_state
}

logs() {
    local name
    mkdir -p "$FACTS/ceph-logs"
    while read -r name; do
        timeout "${CEPH_LOG_LIMIT:-90}" "$HERE/lab-cluster.sh" ssh "$name" sudo sh -s collect \
            <"$HERE/lab-keep-ceph-logs.sh" | gzip >"$FACTS/ceph-logs/$name.txt.gz" \
            || say "$name: not all of its Ceph logs"
    done <"$CLUSTER_DIR/nodes"
}

case "$1" in
    setup) SINCE=$(on control date -u +%FT%TZ); setup ;;
    guest | check | fault | logs) "$1" ;;
    settle) rm -f "$CLUSTER_DIR/ceph-late"; settled later hop || true ;;
    check-hop) check_hop ;;
    check-sync) check_sync ;;
    *) sed -n '2,23p' "${BASH_SOURCE[0]}" >&2; exit 2 ;;
esac
