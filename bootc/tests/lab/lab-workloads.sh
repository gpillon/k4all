#!/bin/bash
# lab-workloads.sh setup OUT    turn Rook/Ceph and KubeVirt (in emulation) on in
#                               the lab's cluster, and wait until both are healthy
# lab-workloads.sh guest OUT    start the guest that the hop must migrate
# lab-workloads.sh check OUT    after the hop: Ceph is healthy, the guest was
#                               migrated and runs
#
# For a cluster that lab-cluster.sh made with LAB_WORKLOADS=ceph-vm: each node has
# a blank disk, which Rook takes. With another LAB_WORKLOADS this does nothing.
# k4all sets both up, as it does for a person: by the ClusterConfig.
#
# OUT/evidence/cluster gets the facts and checks.txt; lab-workload-checks.py
# judges them. Exit 0 when all is well.
#
# LAB_FAULT, to see it red. ceph-unhealthy: check first stops one OSD. lost-vmi:
# the guest is one that a drain shuts down.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
: "${CLUSTER_DIR:?}"
[ $# = 2 ] || { sed -n '2,6p' "${BASH_SOURCE[0]}" >&2; exit 2; }
[ "${LAB_WORKLOADS:-none}" = ceph-vm ] || exit 0
SETUP_TIMEOUT="${SETUP_TIMEOUT:-3000}"      # seconds
GUEST_TIMEOUT="${GUEST_TIMEOUT:-600}"       # until it runs, or was migrated
CEPH_TIMEOUT="${CEPH_TIMEOUT:-600}"         # to recover from the last reboot
POLL="${POLL:-10}"
FACTS="$2/evidence/cluster"
NODES=$(wc -l <"$CLUSTER_DIR/nodes")
GUEST="-n k4all-lab-guest"
mkdir -p "$FACTS"
# shellcheck source=cluster-facts.sh
. "$HERE/cluster-facts.sh"
checks() { "$HERE/lab-workload-checks.py" "$@"; }

# conclude SECONDS COMMAND: wait for COMMAND. Its last line is a check.
conclude() {
    local rc=0
    until_done "$@" || rc=$?
    [ "$rc" != 124 ] || say "still so after $1 s"
    tail -1 <<<"$LAST_TEXT" >>"$FACTS/checks.txt"
    return "$rc"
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
    "$HERE/../vm/node-checks.py" settled "$FACTS" || return 10
}
ceph_state() {
    # Nothing old, as in guest_facts.
    rm -f "$FACTS/cephcluster.json" "$FACTS/osds.json"
    ceph_facts || true
    checks ceph "$FACTS" --nodes "$NODES" --since "$SINCE"
}
guest_facts() {
    # Nothing old: a guest that is gone must not be seen in the last answer.
    rm -f "$FACTS/vmis.json" "$FACTS/vmims.json" "$FACTS/console.txt"
    # shellcheck disable=SC2086 # GUEST is an option and its value
    { save vmis $GUEST get vmi && save vmims $GUEST get vmim; } || true
    kc "$GUEST logs -l vmi.kubevirt.io/id=guest -c guest-console-log --since=90s --tail=20" \
        >"$FACTS/console.txt" 2>/dev/null || true
}
guest_ready() { guest_facts; checks guest-ready "$FACTS"; }
guest_state() { guest_facts; checks guest "$FACTS"; }

setup() {
    local start=$SECONDS
    kc "patch clusterconfig k4all-cluster-config --type merge -p" \
        "'{\"spec\": {\"features\": {\"rook\": {\"enabled\": true}, \"virt\": {\"enabled\": true, \"emulation\": \"true\"}}}}'"
    until_done "$SETUP_TIMEOUT" setup_state || {
        echo "Ceph or KubeVirt is not ready: $(tail -1 <<<"$LAST_TEXT")" >>"$CLUSTER_DIR/failures"
        return 1
    }
    echo "workloads $((SECONDS - start))" >>"$CLUSTER_DIR/times"
}

guest() {
    local eviction=LiveMigrate run=Always
    [ "${LAB_FAULT:-}" != lost-vmi ] || { eviction=None run=Once; }
    sed -e "s/@EVICTION@/$eviction/" -e "s/@RUN@/$run/" "$HERE/workload-guest.yaml" \
        | kc "apply -f -"
    conclude "$GUEST_TIMEOUT" guest_ready || return 1
    jq '.items[0]' "$FACTS/vmis.json" >"$FACTS/guest-before.json"
    cp "$FACTS/console.txt" "$FACTS/console-before.txt"
}

check() {
    local rc=0 name
    while read -r name; do
        echo "## $name"
        on "$name" "free -m; df -h /var" </dev/null || true
    done <"$CLUSTER_DIR/nodes" >"$FACTS/memory.txt"
    if [ "${LAB_FAULT:-}" = ceph-unhealthy ]; then
        say "one OSD stops, on purpose (LAB_FAULT)"
        kc "-n rook-ceph scale deployment rook-ceph-osd-0 --replicas=0"
        sleep "${FAULT_SETTLE:-120}"    # until Ceph calls it down
    fi
    SINCE=$(on control date -u +%FT%TZ)
    conclude "$CEPH_TIMEOUT" ceph_state || rc=1
    conclude "$GUEST_TIMEOUT" guest_state || rc=1
    return "$rc"
}

case "$1" in
    setup) SINCE=$(on control date -u +%FT%TZ); setup ;;
    guest | check) "$1" ;;
    *) sed -n '2,6p' "${BASH_SOURCE[0]}" >&2; exit 2 ;;
esac
