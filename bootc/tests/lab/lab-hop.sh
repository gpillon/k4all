#!/bin/bash
# lab-hop.sh VERSION SIZE GRAPH OUT: the hop scenario of the lab workflow.
# Installs a cluster of SIZE (lab-3node, lab-2node, lab-3control) from the ISOs of START, hops
# it to the candidate VERSION through the operator's ClusterUpgrade, and checks
# every node and the cluster: lab-cluster.sh and lab-cluster-upgrade.sh do the
# work.
#
# START: the release to install, an older one of GRAPH (default: the newest
# before VERSION). GRAPH: the graph every node reads, from `vm-graph.py upto`: it
# has the candidate, with the digest of the image under test, and nothing newer.
# So the candidate needs no GitHub release. OUT is as lab-install.sh leaves it,
# with evidence/cluster next to the nodes.
#
# START may be a cluster patch of GRAPH, which has no image and no ISO. Then the sync
# scenario comes first (lab-sync.sh): it installs the image release, syncs the cluster
# through the ClusterUpgrade, waits until Ceph is done, and runs all its checks, in OUT/sync
# with a result.json of its own. The hop starts from what it leaves: the guest, Ceph, the
# versions and the pods count from there. When that sync is red there is no hop, and the
# red says nothing about VERSION.
#
# LAB_WORKLOADS=ceph-vm (three nodes only): the cluster also has Rook/Ceph on its
# nodes' second disks, and a guest that the drains must migrate live
# (lab-workloads.sh). Default none. The node checks then wait until Rook, which is not done
# with Ceph's daemons when the hop ends, has moved them all (ceph-rollout, ceph-settled).
#
# LAB_CNI=cilium: the cluster runs Cilium in place of Calico, the default. From before the
# hop until Cilium runs whole again after it, lab-cni.sh looks how long what a user has
# stands still on each node.
#
# SIZE=lab-3control: three control planes, no worker, and kube-vip. From before the hop until
# the cluster is whole after it, lab-control.sh looks from this machine how long the API's
# address, each member of etcd and the ingress of each node are away. There are no golden disks
# of it.
#
# When the lab has golden disks of START with this size, these workloads and this CNI, the
# cluster starts from them and nothing is installed (lab-golden.sh).
# LAB_FRESH=true installs all the same.
#
# LAB_FAULT, to see it red: stuck-pdb = a budget on the last node that never lets its
# only pod go; the scenario must stop before the hop. failed-unit = a service on
# the last node that fails at each boot; the hop must end, and a node check fail.
# ceph-unhealthy, lost-vmi: in lab-workloads.sh; the hop must end, and only the
# check of Ceph or of the guest fail. old-image (with ceph-vm) = the new virt-handler cannot
# start on the node that hops last until that one has the new image: the hop must end, and only
# "old-image" fail. It needs a START and a VERSION with another KubeVirt.
# etcd-stays-away (with lab-3control and no workloads) = etcd does not run on the first node after
# its reboot. The check "etcd-next" says whether the hop went on to the next one or held, also when
# the hop does not end.
#
# From the sync of the bootstrap node on, the other nodes run the new components on the old
# image, each until its own reboot. lab-old-image.sh looks at them during the hop, and
# lab-old-image-checks.py says at the end whether all of them ran there.
#
# From the start on, lab-sampler.sh writes down this machine's free memory, and
# with workloads Ceph and the guest's console.
#
# Every step has its limit, and all together stay under the job's.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VERSION=${1:?} SIZE=${2:?} GRAPH=${3:?} OUT=${4:?}
GIVEN=$GRAPH
UP_TIMEOUT="${UP_TIMEOUT:-9000}" UPGRADE_TIMEOUT="${UPGRADE_TIMEOUT:-9600}"
CHECK_TIMEOUT="${CHECK_TIMEOUT:-3600}" CLUSTER_CHECK_TIMEOUT="${CLUSTER_CHECK_TIMEOUT:-600}"
WORKLOADS_TIMEOUT="${WORKLOADS_TIMEOUT:-3300}" GUEST_START_TIMEOUT="${GUEST_START_TIMEOUT:-600}"
WORKLOADS_CHECK_TIMEOUT="${WORKLOADS_CHECK_TIMEOUT:-2400}" FAULT_TIMEOUT="${FAULT_TIMEOUT:-900}"
LOGS_TIMEOUT="${LOGS_TIMEOUT:-1800}"
export LAB_WORKLOADS="${LAB_WORKLOADS:-none}" USE_GOLDEN=true
[ "${LAB_FRESH:-}" != true ] || USE_GOLDEN=
export CLUSTER_DIR="${WORK_DIR:-$OUT.work}"
mkdir -p "$OUT" "$CLUSTER_DIR"
SECONDS=0
# shellcheck source=scenario.sh
. "$HERE/scenario.sh"

PLAN=$("$HERE/../vm/vm-graph.py" upto "$GRAPH" "$VERSION" --from "${START:-}" \
    -o "$CLUSTER_DIR/graph.json")
START=$(jq -r .start <<<"$PLAN") IMAGE=$(jq -r ".image // .start" <<<"$PLAN")
GRAPH="$CLUSTER_DIR/graph.json"
export INSTALLED_RELEASE="$IMAGE" CLUSTER_RELEASE="$START"
LAB_HOPS=$(jq ".path | length" <<<"$PLAN")
export LAB_HOPS
PATCH=$(jq -r "if .image then .start else empty end" <<<"$PLAN")
"$HERE/lab-inputs.sh" hop "$SIZE" "$LAB_WORKLOADS" "${LAB_FAULT:-none}" command "${LAB_CNI:-calico}" "$PATCH"
echo "$START -> $(jq -r '.path | join(" -> ")' <<<"$PLAN"), $(jq -r .digest <<<"$PLAN")"

look_on() { # this machine, Ceph and the guest's console, from now on
    BEGAN=$(date -u +%FT%TZ)
    "$HERE/lab-sampler.sh" "$OUT" >"$CLUSTER_DIR/sampler.log" 2>&1 </dev/null &
    SAMPLER=$!
    trap 'kill "$SAMPLER" 2>/dev/null || true; "$HERE/lab-cluster.sh" down' EXIT
}

# The cluster on START, with the workloads, and every node reads GRAPH.
installed() {
    look_on
    limited "$UP_TIMEOUT" cluster up "$START" "$SIZE" \
        && SCENARIO_TIMEOUT=$UP_TIMEOUT with_cilium within 600 cni first "$OUT" \
        && SCENARIO_TIMEOUT=$UP_TIMEOUT with_controls within 600 control first "$OUT" \
        && limited 300 cluster serve "$GRAPH" \
        && limited "$WORKLOADS_TIMEOUT" workloads setup "$OUT"
}

# The same for a cluster patch, by the sync scenario. It has the time of the two long steps
# above and no more, and collects its logs in the last part of that.
synced() {
    START=$IMAGE WORK_DIR=$CLUSTER_DIR SCENARIO_TIMEOUT=$((FIRST_STEP - LOGS_TIMEOUT - 600)) \
        LAB_STAYS_ON=true LAB_VIA=operator LAB_FAULT=none \
        limited "$FIRST_STEP" sync "$PATCH" "$SIZE" "$GIVEN" "$OUT/sync" \
        || { SYNC_RED=yes; return 1; }
    look_on
    limited 300 cluster-sync serve "$GRAPH"
}

ready() { if [ -z "$PATCH" ]; then installed; else synced; fi; }

break_it() { # on the last node, or on the one that hops last
    local worker node
    worker=$(tail -1 "$CLUSTER_DIR/nodes")
    [ "${LAB_FAULT:-}" != old-image ] || worker=$(cut -d" " -f2 "$CLUSTER_DIR/last-to-hop")
    case "${LAB_FAULT:-none}" in
        stuck-pdb)
            node=$("$HERE/lab-cluster.sh" ssh "$worker" hostname </dev/null)
            sed "s/@NODE@/$node/" "$HERE/fault-stuck-pdb.yaml" | "$HERE/lab-cluster.sh" ssh control \
                "sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl apply -f -" || return 1 ;;
        failed-unit)
            "$HERE/lab-cluster.sh" ssh "$worker" "sudo tee /etc/systemd/system/k4all-lab-fault.service \
                >/dev/null && sudo systemctl enable k4all-lab-fault.service" <<'UNIT' || return 1
[Service]
Type=oneshot
ExecStart=/usr/bin/false
[Install]
WantedBy=multi-user.target
UNIT
            ;;
        old-image)
            # A link to itself: the pod that runs keeps what it has, and CRI-O makes no
            # container with it. /run is empty again after the reboot.
            "$HERE/lab-cluster.sh" ssh "$worker" "sudo sh -c 'cd /run && mv kubevirt-libvirt-runtimes \
                k4all-lab-fault && ln -s kubevirt-libvirt-runtimes kubevirt-libvirt-runtimes'" </dev/null || return 1 ;;
        etcd-stays-away) SCENARIO_TIMEOUT=$BEFORE_HOP within 300 control break "$OUT"; return ;;
        *) return 0 ;;
    esac
    echo "$worker: broken on purpose (LAB_FAULT=$LAB_FAULT)"
}

# What lab-cni.sh and lab-control.sh wait for adds nothing to the sum of the limits either: see below.
FIRST_STEP=$((UP_TIMEOUT + WORKLOADS_TIMEOUT))
BEFORE_HOP=$((UP_TIMEOUT + WORKLOADS_TIMEOUT + GUEST_START_TIMEOUT))
AFTER_HOP=$((BEFORE_HOP + UPGRADE_TIMEOUT))

controls_after() { SCENARIO_TIMEOUT=$AFTER_HOP with_controls within 2700 control after "$OUT" --hop; }

# The checks run after a hop that ended, good or bad for the first of them.
RC=0 SYNC_RED=""
if ready \
        && limited "$GUEST_START_TIMEOUT" workloads guest "$OUT" \
        && SCENARIO_TIMEOUT=$BEFORE_HOP with_cilium within 900 cni before "$OUT" \
        && SCENARIO_TIMEOUT=$BEFORE_HOP with_controls within 900 control before "$OUT" \
        && break_it \
        && limited "$UPGRADE_TIMEOUT" cluster-upgrade hop "$VERSION" "$OUT"; then
    SCENARIO_TIMEOUT=$AFTER_HOP with_cilium within 2700 cni after "$OUT" --hop || RC=1
    controls_after || RC=1
    # This wait adds nothing to the sum of the limits: it has the time that the steps
    # before it left over.
    [ "$LAB_WORKLOADS" = none ] \
        || SCENARIO_TIMEOUT=$((UP_TIMEOUT + WORKLOADS_TIMEOUT + GUEST_START_TIMEOUT + UPGRADE_TIMEOUT)) settle "$OUT" \
        || true
    limited "$CHECK_TIMEOUT" cluster check "$VERSION" "$GRAPH" "$OUT" "$IMAGE" || RC=1
    limited "$WORKLOADS_CHECK_TIMEOUT" workloads check "$OUT" || RC=1
    limited "$CLUSTER_CHECK_TIMEOUT" cluster-upgrade check "$VERSION" "$OUT" || RC=1
    limited "$FAULT_TIMEOUT" workloads fault "$OUT" || RC=1
else
    RC=1
    # With this fault a hop that holds has a verdict too.
    if [ "${LAB_FAULT:-}" = etcd-stays-away ] && [ -e "$OUT/evidence/cluster/control-began.txt" ]; then
        controls_after || true
    fi
fi
mkdir -p "$OUT/evidence/cluster"
if [ -z "$SYNC_RED" ]; then     # else all there is to know is in OUT/sync
    limited "$LOGS_TIMEOUT" cluster logs "$OUT" || true
    limited 300 workloads logs "$OUT" || true
    # Here, because a hop that did not end well has the nodes' denials only now.
    "$HERE/lab-old-image-checks.py" check "$OUT" | tee -a "$OUT/evidence/cluster/checks.txt" || RC=1
    "$HERE/lab-workload-checks.py" memory "$OUT/evidence/cluster" --since "$BEGAN" \
        | tee -a "$OUT/evidence/cluster/checks.txt" || RC=1
fi

"$HERE/lab-result.py" "$OUT" "$CLUSTER_DIR" --scenario hop --version "$VERSION" \
    --size "$SIZE" --workloads "$LAB_WORKLOADS" --fault "${LAB_FAULT:-none}" \
    --cni "${LAB_CNI:-calico}" --exit-code "$RC" --seconds "$SECONDS" \
    --start "$START" --image "$IMAGE" ${SYNC_RED:+--sync-red} --graph "$GRAPH" --given "$GIVEN" \
    --path "$(jq -r '.path | join(" ")' <<<"$PLAN")" || RC=1
exit "$RC"
