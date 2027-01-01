# shellcheck shell=bash
# What the scenarios with a cluster share (lab-install.sh, lab-hop.sh), to be
# sourced: how the nodes are installed, a limit for each step, and that no node
# outlives the scenario.
: "${HERE:?}" "${CLUSTER_DIR:?}"
export REQUIRE_KVM=true
# A lab may have slow disks, and etcd in the node waits for each flush.
export DISK_CACHE=unsafe
export INSTALL_TIMEOUT=3600 BOOT_TIMEOUT=900 CLUSTER_TIMEOUT=1800 OPERATOR_TIMEOUT=3600
export KNOWN_UNITS="$HERE/../vm/known-failed-units.txt"
trap '"$HERE/lab-cluster.sh" down' EXIT

limited() { # SECONDS TOOL ARGS...: lab-TOOL.sh ARGS
    local rc=0 limit=$1 tool=$2 began=$SECONDS; shift 2
    # The log of the job is all there is to see until its end.
    echo "$(date -u +%T) == $tool $1: begins, at most $limit s"
    timeout -k 30 "$limit" "$HERE/lab-$tool.sh" "$@" || rc=$?
    [ "$rc" != 124 ] || echo "$1: not done after ${limit}s" | tee -a "$CLUSTER_DIR/failures"
    echo "$(date -u +%T) == $tool $1: ended after $((SECONDS - began)) s, exit code $rc"
    return "$rc"
}

within() { # SECONDS TOOL ARGS...: limited, and not past SCENARIO_TIMEOUT
    local limit=$1 left=$((${SCENARIO_TIMEOUT:?} - SECONDS)); shift
    [ "$left" -gt 0 ] || { echo "$2: no time left after ${SECONDS}s" | tee -a "$CLUSTER_DIR/failures"; return 1; }
    limited $((limit < left ? limit : left)) "$@"
}

with_cilium() { # COMMAND...: only on a cluster with Cilium
    [ "${LAB_CNI:-calico}" != cilium ] || "$@"
}

with_controls() { # COMMAND...: only on a cluster with three control planes
    [ "${SIZE:?}" != lab-3control ] || "$@"
}

# Rook moves Ceph's daemons one by one, also after a hop, and a node check sees a pod that is
# not ready. So this wait comes before them. A wait that is cut is no reason of a red run.
settle() { # OUT
    local why
    within 2700 workloads settle "$1" && return
    why=$(sed -n 's/^settle: //p' "$CLUSTER_DIR/failures")
    sed -i '/^settle: /d' "$CLUSTER_DIR/failures"
    printf 'WARN %-18s %s\n' ceph-settled "the wait for Ceph was cut: ${why:-see the log of the job}" \
        | tee -a "$1/evidence/cluster/checks.txt"
}
