#!/bin/sh
# lab-keep-ceph-logs.sh, as root on a node of the lab's cluster: keep the logs of
# Ceph's mons and MDS and of Rook's operator that run here. A drain deletes a pod, and
# the kubelet then its log, which is what tells an election from a loss, and why Rook
# replaced a mon. A second link to the same file keeps it, and all that is still
# written to it, at no cost.
# With "collect" it also prints the last 5 MB of each.
kept=/var/log/k4all-lab-ceph
mkdir -p "$kept"
for log in /var/log/pods/rook-ceph_rook-ceph-mon-*/mon/*.log /var/log/pods/rook-ceph_rook-ceph-mds-*/mds/*.log \
    /var/log/pods/rook-ceph_rook-ceph-operator-*/rook-ceph-operator/*.log; do
    [ -e "$log" ] || continue
    pod=${log#*/rook-ceph_}
    ln "$log" "$kept/${pod%%_*}.$(stat -c %i "$log").log" 2>/dev/null
done
if [ "${1:-}" = collect ]; then
    for log in "$kept"/*.log; do
        [ -e "$log" ] || continue
        echo "## ${log##*/}"
        tail -c 5000000 "$log"
    done
fi
