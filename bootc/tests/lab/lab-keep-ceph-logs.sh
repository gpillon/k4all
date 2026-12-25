#!/bin/sh
# lab-keep-ceph-logs.sh, as root on a node of the lab's cluster: keep the logs of
# Ceph's mons and MDS and of Rook's operator that run here. A drain deletes a pod, and
# the kubelet then its log, which is what tells an election from a loss, and why Rook
# replaced a mon. A second link to the same file keeps it, and all that is still
# written to it. The cost is the disk of what the kubelet would delete.
# The same for etcd on the control plane. Its log stays over a reboot, but not when a hop
# changes etcd's manifest (then it is a new pod), and the kubelet packs all but the last
# file that it has rotated (at 10 MiB): with the link each stays whole.
# With "collect" it also prints the last 5 MB of each log of Ceph and Rook. With
# "collect etcd" it prints the last 20 MB of etcd's, the newest file first: a read that is
# cut off loses the oldest.
kept=/var/log/k4all-lab-ceph
mkdir -p "$kept"
for log in /var/log/pods/rook-ceph_rook-ceph-mon-*/mon/*.log /var/log/pods/rook-ceph_rook-ceph-mds-*/mds/*.log \
    /var/log/pods/rook-ceph_rook-ceph-operator-*/rook-ceph-operator/*.log \
    /var/log/pods/kube-system_etcd-*/etcd/*.log /var/log/pods/kube-system_etcd-*/etcd/*.log.*[0-9]; do
    [ -e "$log" ] || continue
    pod=${log#*/pods/*_}
    ln "$log" "$kept/${pod%%_*}.$(stat -c %i "$log").log" 2>/dev/null
done
if [ "${1:-} ${2:-}" = "collect etcd" ]; then
    left=20000000
    # shellcheck disable=SC2012 # a name here is a pod's and a number
    ls -t "$kept"/etcd-*.log 2>/dev/null | while read -r log; do
        size=$(stat -c %s "$log") cut=""
        [ "$size" -le "$left" ] || cut=", without its first $((size - left)) bytes, and without what is older"
        echo "## ${log##*/}$cut"
        tail -c "$left" "$log"
        left=$((left - size))
        [ "$left" -gt 0 ] || break
    done
elif [ "${1:-}" = collect ]; then
    for log in "$kept"/rook-ceph-*.log; do
        [ -e "$log" ] || continue
        echo "## ${log##*/}"
        tail -c 5000000 "$log"
    done
fi
