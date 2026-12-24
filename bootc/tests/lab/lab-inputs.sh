#!/bin/bash
# lab-inputs.sh SCENARIO SIZE WORKLOADS FAULT [VIA]: do these inputs of the lab
# workflow fit together? Exit 1 and why not: before a lab waits or works for
# nothing.
set -euo pipefail
SCENARIO=${1:?} SIZE=${2:?} WORKLOADS=${3:?} FAULT=${4:?} VIA=${5:-command}
no() { echo "$*" >&2; exit 1; }
case "$WORKLOADS" in
    none) ;;
    ceph-vm)
        [ "$SCENARIO" = hop ] || [ "$SCENARIO" = sync ] || no "workloads are for the scenarios hop and sync, not $SCENARIO"
        # With two, Ceph has one monitor: it stops while that node reboots.
        [ "$SIZE" = lab-3node ] || no "workloads need lab-3node: Ceph wants three nodes" ;;
    *) no "no such workloads: $WORKLOADS" ;;
esac
case "$VIA" in
    command) ;;
    operator | timer) [ "$SCENARIO" = sync ] || no "via $VIA is for the scenario sync" ;;
    *) no "no such way to ask for a sync: $VIA" ;;
esac
case "$FAULT" in
    none) ;;
    no-join) [ "$SCENARIO" != smoke ] || no "$FAULT is not for the scenario smoke" ;;
    stuck-pdb | failed-unit) [ "$SCENARIO" = hop ] || no "$FAULT is for the scenario hop" ;;
    wrong-sha256) [ "$SCENARIO" = sync ] || no "$FAULT is for the scenario sync" ;;
    hold) [ "$SCENARIO $WORKLOADS" = "sync ceph-vm" ] || no "$FAULT is for the scenario sync with the workloads ceph-vm" ;;
    ceph-unhealthy | lost-vmi) [ "$SCENARIO $WORKLOADS" = "hop ceph-vm" ] || no "$FAULT is for the scenario hop with the workloads ceph-vm" ;;
    *) no "no such fault: $FAULT" ;;
esac
