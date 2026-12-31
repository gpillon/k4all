#!/bin/bash
# lab-sync.sh VERSION SIZE GRAPH OUT: the sync scenario of the lab workflow.
# Installs a cluster of SIZE (lab-3node, lab-2node, lab-3control) from the ISOs of START, and
# syncs it to the cluster patch VERSION: a new release manifest, no new image, no
# reboot. LAB_VIA is who asks for the sync: command (default: `k4all-upgrade run` on
# the control plane), operator or timer (lab-cluster-sync.sh). When START is not the
# image release of VERSION, the hop scenario's steps take the cluster there
# first, with all their checks. lab-cluster.sh, lab-cluster-upgrade.sh and
# lab-cluster-sync.sh do the work.
#
# START: the release to install (default: the image release of VERSION). GRAPH:
# an upgrade graph that lists VERSION, with the URL and the sha256 of its
# manifest, and its image release, with its digest.
#
# OUT is as lab-hop.sh leaves it: the evidence and the checks of the sync. The
# hop's own are in OUT/hop, with a result.json of the scenario hop. result.json
# (lab-result.py) has these fields of its own:
#   start            the release the nodes were installed from
#   image, digest    the image release, which the nodes keep, and its index digest
#   manifest_sha256  of the cluster patch, as the graph served to the nodes says
#   golden           the golden disks it looked for, and boot_seconds, as in a hop
#   workloads        none | ceph-vm
#   via              who asked for the sync: command, operator or timer
#   sync_seconds     from the first `k4all-upgrade run`, or from targetRelease, or
#                    from the first look that sees the timer's sync, until the
#                    cluster patch is synced; null when it was not
#   hop              the hop's result.json; null when there was none
#
# LAB_WORKLOADS=ceph-vm (three nodes only): before the sync, and after a hop, the
# cluster gets Rook/Ceph and a guest on it (lab-workloads.sh), which the sync must not
# hurt. From then on lab-sampler.sh writes down Ceph, the guest's console and this
# machine's free memory. Default none: then none of this runs.
#
# LAB_CNI=cilium: the cluster runs Cilium in place of Calico, the default. From before the
# sync until Cilium runs whole again after it, lab-cni.sh looks how long what a user has
# stands still on each node. Its result.json then has the field cni: cilium.
#
# SIZE=lab-3control: three control planes, no worker, and kube-vip. From before the sync until
# the cluster is whole after it, lab-control.sh looks from this machine how long the API's
# address, each member of etcd and the ingress of each node are away. There are no golden disks
# of it.
#
# When the lab has golden disks of START with this size, these workloads and this CNI, the
# cluster starts from them and nothing is installed (lab-golden.sh), as in a hop.
# With ceph-vm Ceph and KubeVirt are then there from the start: a hop first waits
# for them, before it and after it, because they are what a drain can wait for.
# LAB_FRESH=true installs all the same.
#
# LAB_FAULT, to see it red: wrong-sha256 = the graph has another sha256 of the
# manifest; the tool must refuse it. hold (with LAB_WORKLOADS=ceph-vm) = an OSD stops
# before the sync; the operator's check must hold the sync (lab-cluster-sync.sh).
# cilium-agent (with LAB_CNI=cilium) = the agent of the last worker cannot start again
# once the sync has restarted it: "cni" is red.
#
# Every step has its limit, and none goes past SCENARIO_TIMEOUT, which leaves
# time for the logs: a job that GitHub stops uploads nothing.
#
# LAB_STAYS_ON=true, for a hop that starts from the cluster patch (lab-hop.sh): when all
# was good the cluster is left on, in CLUSTER_DIR (WORK_DIR), and nobody looks at it any
# more. After a red run it is off, as ever.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VERSION=${1:?} SIZE=${2:?} GRAPH=${3:?} OUT=${4:?}
SCENARIO_TIMEOUT="${SCENARIO_TIMEOUT:-23400}" LOGS_TIMEOUT="${LOGS_TIMEOUT:-1800}"
UP_TIMEOUT="${UP_TIMEOUT:-9000}" UPGRADE_TIMEOUT="${UPGRADE_TIMEOUT:-9600}"
CHECK_TIMEOUT="${CHECK_TIMEOUT:-3600}" CLUSTER_CHECK_TIMEOUT="${CLUSTER_CHECK_TIMEOUT:-600}"
WORKLOADS_TIMEOUT="${WORKLOADS_TIMEOUT:-3300}" GUEST_START_TIMEOUT="${GUEST_START_TIMEOUT:-600}"
WORKLOADS_CHECK_TIMEOUT="${WORKLOADS_CHECK_TIMEOUT:-4500}"
export LAB_VIA="${LAB_VIA:-command}" LAB_WORKLOADS="${LAB_WORKLOADS:-none}" USE_GOLDEN=true
[ "${LAB_FRESH:-}" != true ] || USE_GOLDEN=
"$HERE/lab-inputs.sh" sync "$SIZE" "$LAB_WORKLOADS" "${LAB_FAULT:-none}" "$LAB_VIA" "${LAB_CNI:-calico}"
# The timer has 35 minutes to start by itself.
[ "$LAB_VIA" != timer ] || SYNC_STEP_TIMEOUT="${SYNC_STEP_TIMEOUT:-11700}"
SYNC_STEP_TIMEOUT="${SYNC_STEP_TIMEOUT:-9600}" SYNC_CHECK_TIMEOUT="${SYNC_CHECK_TIMEOUT:-4800}"
export CLUSTER_DIR="${WORK_DIR:-$OUT.work}"
mkdir -p "$OUT" "$CLUSTER_DIR"
SECONDS=0
# shellcheck source=scenario.sh
. "$HERE/scenario.sh"

FACTS="$CLUSTER_DIR/sync"
PLAN=$("$HERE/lab-sync-graph.sh" "$GRAPH" "$VERSION" "${START:-}" "$FACTS")
VERSION=$(jq -r .version <<<"$PLAN") START=$(jq -r .start <<<"$PLAN") IMAGE=$(jq -r .image <<<"$PLAN")
export INSTALLED_RELEASE="$START"
if [ "${LAB_FAULT:-none}" = wrong-sha256 ]; then
    jq --arg v "$VERSION" '(.clusterPatches[] | select(.version == $v)).manifestSha256 = "0" * 64' \
        "$FACTS/sync-graph.json" >"$FACTS/.new"
    mv "$FACTS/.new" "$FACTS/sync-graph.json"
    echo "the graph has a wrong sha256 of the manifest, on purpose (LAB_FAULT)"
fi
echo "$START -> $(jq -r '.hops + [.version] | join(" -> ")' <<<"$PLAN") (cluster patch of $IMAGE)"

hop() { # the hop scenario's steps after the start; its result in OUT/hop
    local graph="$FACTS/hop-graph.json" rc=0 ended=0 start=$SECONDS have=none
    # Golden disks bring the workloads with them. An install has none yet.
    ! jq -e .used "$CLUSTER_DIR/golden.json" >/dev/null 2>&1 || have=$LAB_WORKLOADS
    mkdir -p "$OUT/hop"
    within 300 cluster serve "$graph" \
        && { [ "$have" = none ] || within "$WORKLOADS_TIMEOUT" workloads setup "$OUT/hop"; } \
        && within "$UPGRADE_TIMEOUT" cluster-upgrade hop "$IMAGE" "$OUT/hop" || ended=1
    if [ "$ended" = 0 ]; then
        # Not red: that hop is not what is tested, and the sync has its own look at every daemon.
        [ "$have" = none ] || ROLLOUT_LEVEL=WARN settle "$OUT/hop"
        within "$CHECK_TIMEOUT" cluster check "$IMAGE" "$graph" "$OUT/hop" "$START" || rc=1
        [ "$have" = none ] || within "$WORKLOADS_CHECK_TIMEOUT" workloads check-hop "$OUT/hop" || rc=1
        within "$CLUSTER_CHECK_TIMEOUT" cluster-upgrade check "$IMAGE" "$OUT/hop" || rc=1
    else
        rc=1
    fi
    mkdir -p "$OUT/hop/evidence/cluster"
    "$HERE/lab-old-image-checks.py" check "$OUT/hop" | tee -a "$OUT/hop/evidence/cluster/checks.txt" || rc=1
    "$HERE/lab-result.py" "$OUT/hop" "$CLUSTER_DIR" --scenario hop --version "$IMAGE" \
        --size "$SIZE" --workloads "$have" --cni "${LAB_CNI:-calico}" --exit-code "$rc" --seconds "$((SECONDS - start))" --start "$START" \
        --graph "$graph" --path "$(jq -r '.hops | join(" ")' <<<"$PLAN")" || rc=1
    HOP_RC=$rc
    return "$ended"
}

workloads() { # Ceph and the guest, on the image release
    [ "$LAB_WORKLOADS" != none ] || return 0
    BEGAN=$(date -u +%FT%TZ)
    "$HERE/lab-sampler.sh" "$OUT" >"$CLUSTER_DIR/sampler.log" 2>&1 </dev/null &
    SAMPLER=$!
    trap 'kill "$SAMPLER" 2>/dev/null || true; "$HERE/lab-cluster.sh" down' EXIT
    within "$WORKLOADS_TIMEOUT" workloads setup "$OUT" \
        && within "$GUEST_START_TIMEOUT" workloads guest "$OUT"
}

sync_it() { # and what it did to Cilium and to the control planes, also when it did not end well
    local rc=0
    within "$SYNC_STEP_TIMEOUT" cluster-sync sync "$VERSION" "$IMAGE" "$OUT" || rc=1
    with_cilium within 2700 cni after "$OUT" || RC=1
    with_controls within 2700 control after "$OUT" || RC=1
    return "$rc"
}

# A hop that ended with a red check does not stop the sync: the run is red, and
# still says what the sync does.
RC=0 HOP_RC=0 BEGAN=""
if within "$UP_TIMEOUT" cluster up "$START" "$SIZE" \
        && SCENARIO_TIMEOUT=$UP_TIMEOUT with_cilium within 600 cni first "$OUT" \
        && SCENARIO_TIMEOUT=$UP_TIMEOUT with_controls within 600 control first "$OUT" \
        && { [ "$START" = "$IMAGE" ] || hop; } \
        && within 300 cluster-sync serve "$FACTS/sync-graph.json" \
        && workloads \
        && with_cilium within 900 cni before "$OUT" \
        && with_controls within 900 control before "$OUT" \
        && with_cilium within 300 cni break "$OUT" \
        && sync_it; then
    # Ceph first: until Rook is done with it, the operator's report has a blocker.
    [ "$LAB_WORKLOADS" = none ] || within "$WORKLOADS_CHECK_TIMEOUT" workloads check-sync "$OUT" || RC=1
    within "$SYNC_CHECK_TIMEOUT" cluster-sync check "$VERSION" "$IMAGE" "$OUT" || RC=1
else
    RC=1
fi
[ "$HOP_RC" = 0 ] || RC=1
limited "$LOGS_TIMEOUT" cluster logs "$OUT" || true
if [ -n "$BEGAN" ]; then
    limited 300 workloads logs "$OUT" || true
    "$HERE/lab-workload-checks.py" memory "$OUT/evidence/cluster" --since "$BEGAN" \
        | tee -a "$OUT/evidence/cluster/checks.txt" || RC=1
fi
for name in sync-graph.json hop-graph.json k4all-release.yaml; do
    [ ! -e "$FACTS/$name" ] || cp "$FACTS/$name" "$OUT/"
done

"$HERE/lab-result.py" "$OUT" "$CLUSTER_DIR" --scenario sync --version "$VERSION" \
    --size "$SIZE" --fault "${LAB_FAULT:-none}" --cni "${LAB_CNI:-calico}" --given "$GRAPH" \
    --exit-code "$RC" --seconds "$SECONDS" || RC=1
ARGS=(--graph "$FACTS/sync-graph.json" --patch "$VERSION" --start "$START" --via "$LAB_VIA" --workloads "$LAB_WORKLOADS")
[ "$START" = "$IMAGE" ] || ARGS+=(--hop)
TOOK=$(awk '$1 == "sync" { print $2 }' "$CLUSTER_DIR/times" 2>/dev/null || true)
[ -z "$TOOK" ] || ARGS+=(--seconds "$TOOK")
"$HERE/lab-sync-checks.py" result "$OUT" "${ARGS[@]}"
if [ "$RC" = 0 ] && [ "${LAB_STAYS_ON:-}" = true ]; then
    trap - EXIT
    [ -z "${SAMPLER:-}" ] || kill "$SAMPLER" 2>/dev/null || true
fi
exit "$RC"
