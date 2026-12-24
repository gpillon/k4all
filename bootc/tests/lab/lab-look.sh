#!/bin/sh
# lab-look.sh, as root on a node of the lab's cluster (lab-sampler.sh sends it):
# what the guest wrote on its console here, then "mon " and what the mon that runs
# here says of itself, then "ceph " and Ceph's own status. All without the API server,
# which is away while the control plane reboots: the console from the logs of the
# node's pods, Ceph from the mon's container.
# "mon " comes from the mon's own socket, as in Rook's liveness probe: it answers
# outside a quorum too. "ceph " comes from any mon: -m has all of them, for the time
# while this one starts. The socket gets less time: one that hangs must not cost the
# answer of the other, which the sampler waits 15 s for.
grep -h k4all-lab-guest /var/log/pods/k4all-lab-guest_virt-launcher-guest-*/guest-console-log/*.log \
    2>/dev/null
mon=$(crictl ps -q --name '^mon$' --label io.kubernetes.pod.namespace=rook-ceph 2>/dev/null | head -1)
[ -n "$mon" ] || exit 0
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
