#!/bin/bash
# lab-inputs.sh SCENARIO SIZE WORKLOADS FAULT [VIA [CNI [PATCH]]]: do these inputs of the
# lab workflow fit together? PATCH: the cluster patch that a hop starts from. Exit 1 and
# why not: before a lab waits or works for nothing.
set -euo pipefail
SCENARIO=${1:?} SIZE=${2:?} WORKLOADS=${3:?} FAULT=${4:?} VIA=${5:-command} CNI=${6:-calico} PATCH=${7:-}
no() { echo "$*" >&2; exit 1; }
# Its nodes are too small for what a hop or a sync has to show.
[ "$SIZE" != lab-3small ] || [ "$SCENARIO" = install ] || no "the size lab-3small is for the scenario install, not $SCENARIO"
case "$WORKLOADS" in
    none) ;;
    ceph-vm)
        [ "$SCENARIO" = hop ] || [ "$SCENARIO" = sync ] || no "workloads are for the scenarios hop and sync, not $SCENARIO"
        # With two, Ceph has one monitor: it stops while that node reboots.
        case "$SIZE" in lab-3node | lab-3control) ;; *) no "workloads need lab-3node or lab-3control: Ceph wants three nodes" ;; esac ;;
    *) no "no such workloads: $WORKLOADS" ;;
esac
case "$VIA" in
    command) ;;
    operator | timer) [ "$SCENARIO" = sync ] || no "via $VIA is for the scenario sync" ;;
    *) no "no such way to ask for a sync: $VIA" ;;
esac
case "$CNI" in
    calico) ;;
    cilium) [ "$SCENARIO" != smoke ] || no "Cilium is for the scenarios install, hop and sync, not smoke" ;;
    *) no "no such CNI: $CNI" ;;
esac
case "$FAULT" in
    none) ;;
    no-join) [ "$SCENARIO" != smoke ] || no "$FAULT is not for the scenario smoke" ;;
    stuck-pdb | failed-unit) [ "$SCENARIO" = hop ] || no "$FAULT is for the scenario hop" ;;
    wrong-sha256) [ "$SCENARIO" = sync ] || no "$FAULT is for the scenario sync" ;;
    hold) [ "$SCENARIO $WORKLOADS" = "sync ceph-vm" ] || no "$FAULT is for the scenario sync with the workloads ceph-vm" ;;
    cilium-agent) [ "$SCENARIO $CNI" = "sync cilium" ] || no "$FAULT is for the scenario sync with the CNI cilium" ;;
    etcd-away | address-away) [ "$SCENARIO $SIZE" = "install lab-3control" ] || no "$FAULT is for the scenario install with the size lab-3control" ;;
    etcd-stays-away) [ "$SCENARIO $SIZE $WORKLOADS" = "hop lab-3control none" ] || no "$FAULT is for the scenario hop with the size lab-3control and no workloads" ;;
    ceph-unhealthy | lost-vmi | old-image) [ "$SCENARIO $WORKLOADS" = "hop ceph-vm" ] || no "$FAULT is for the scenario hop with the workloads ceph-vm" ;;
    *) no "no such fault: $FAULT" ;;
esac
# The sync before the hop is no test, and these break its cluster or its guest.
case "${PATCH:+$FAULT}" in
    no-join | lost-vmi | old-image) no "$FAULT is for a hop from a release, and $PATCH is a cluster patch" ;;
esac
