#!/bin/bash
# lab-sampler.sh OUT: until it is stopped, write down every 10 s what nobody can
# ask for afterwards, in OUT/evidence/cluster:
#
# samples.jsonl  the free memory and disk of this machine, which runs the nodes, and
#                Ceph's health, mons, OSDs and placement groups, what each mon
#                says of itself, what Rook does, which nodes are cordoned, and what
#                the ClusterUpgrade waits for
# console.log    all that the guest wrote on its console, with the nodes' times
#
# Ceph and the guest only once lab-workloads.sh has made CLUSTER_DIR/sample-workloads.
# Every node is asked at once (lab-look.sh): one of them may reboot, and its answer
# is then missing. lab-workload-checks.py reads and judges all of it. Each look also
# keeps the logs of the mons, the MDS, Rook's operator and etcd (lab-keep-ceph-logs.sh).
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
: "${CLUSTER_DIR:?}"
# Its own place: the last looks of one that was stopped may still come in.
FACTS="${1:?}/evidence/cluster" ANSWERS="$CLUSTER_DIR/answers.$$"
mkdir -p "$FACTS"

look() { # NAME
    timeout -k 2 15 "$HERE/lab-cluster.sh" ssh "$1" sudo sh -s \
        < <(cat "$HERE/lab-keep-ceph-logs.sh" "$HERE/lab-look.sh") >"$ANSWERS/$1"
}

while :; do
    from=-
    if [ -e "$CLUSTER_DIR/sample-workloads" ]; then
        from=$ANSWERS
        mkdir -p "$ANSWERS"
        while read -r name; do look "$name" & done <"$CLUSTER_DIR/nodes"
        wait
    fi
    "$HERE/lab-workload-checks.py" sample "$FACTS" "$from"
    sleep "${SAMPLE_EVERY:-10}"
done
