#!/bin/sh
# lab-look.sh, as root on a node of the lab's cluster (lab-sampler.sh sends it):
# what the guest wrote on its console here, then "log-cpu " and what the container that
# logs it waited for its CPU limit, then "mon " and what the mon that runs
# here says of itself, then "ceph " and Ceph's own status. These without the API server,
# which is away while the control plane reboots: the console from the logs of the
# node's pods, Ceph from the mon's container. Before them "rook ", only on the control plane:
# the nodes that are cordoned, what the CephClusters say of Rook's work and of the versions
# that run, and what the ClusterUpgrade says it waits for. That is one question to the API
# server, beside the others, and "rook " alone when it gives no answer, or one without the
# nodes or the CephClusters.
# "mon " comes from the mon's own socket, as in Rook's liveness probe: it answers
# outside a quorum too. "ceph " comes from any mon: -m has all of them, for the time
# while this one starts. The socket gets less time: one that hangs must not cost the
# answer of the other, which the sampler waits 15 s for.
# "log-cpu ID SECONDS" and the container's cpu.stat are for a person only. So nobody asks on a
# node without that log, and it is asked beside Ceph, which gets no less time for it. Without
# a cpu.stat the line ends there, and the sampler does not count it.
if grep -h k4all-lab-guest /var/log/pods/k4all-lab-guest_virt-launcher-guest-*/guest-console-log/*.log \
    2>/dev/null; then
    for id in $(timeout -k 1 5 crictl ps -q --name '^guest-console-log$' \
        --label io.kubernetes.pod.namespace=k4all-lab-guest); do
        # crun makes a cgroup of its own in the scope, and the limit can be of either
        for stat in /sys/fs/cgroup/kubepods.slice/*/*/crio-"$id".scope/cpu.stat \
            /sys/fs/cgroup/kubepods.slice/*/*/crio-"$id".scope/*/cpu.stat; do
            echo "log-cpu $id $(date +%s) $(tr '\n' ' ' <"$stat")"
        done
    done 2>/dev/null &
fi
if [ -e /etc/kubernetes/admin.conf ]; then
    echo "rook $(timeout -k 1 8 kubectl --kubeconfig /etc/kubernetes/admin.conf --request-timeout=6s \
        get nodes,cephclusters.ceph.rook.io,clusterupgrades.k4all.magesgate.com -A -o json 2>/dev/null | jq -c 'if [.items[].kind] | contains(["Node", "CephCluster"]) then {
            cordoned: [.items[] | select(.kind == "Node" and .spec.unschedulable) | .metadata.name],
            clusters: [.items[] | select(.kind == "CephCluster") | {
                name: "\(.metadata.namespace)/\(.metadata.name)", phase: .status.phase,
                message: .status.message, versions: .status.ceph.versions.overall}],
            upgrade: ([.items[] | select(.kind == "ClusterUpgrade") | {
                nodes: [.status.nodes[]? | select(.phase != "Pending" and .phase != "Done") | .name]}
                + (first(.status.conditions[]? | select(.type == "Progressing")) // {}
                    | {reason, message: .message[:500]})] | first)} else empty end' 2>/dev/null)" &
fi
mon=$(crictl ps -q --name '^mon$' --label io.kubernetes.pod.namespace=rook-ceph 2>/dev/null | head -1)
[ -n "$mon" ] || { wait; exit 0; }
own=$(mktemp)
# shellcheck disable=SC2016 # for the shell in the container
timeout -k 1 6 crictl exec "$mon" env -i sh -c 'for socket in /run/ceph/ceph-mon.*.asok; do
    ceph --admin-daemon "$socket" mon_status && exit; done' >"$own" 2>/dev/null &
status=$(timeout 12 crictl exec "$mon" sh -c 'exec ceph -n mon. -k /etc/ceph/keyring-store/keyring \
    -m "$ROOK_CEPH_MON_HOST" --connect-timeout 10 status -f json' 2>/dev/null)
wait
echo "mon $(tr -d '\n' <"$own")"
rm -f "$own"
echo "ceph $status"
