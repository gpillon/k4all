#!/bin/sh
# lab-look.sh, as root on a node of the lab's cluster (lab-sampler.sh sends it):
# what the guest wrote on its console here, then "ceph " and Ceph's own status.
# Both without the API server, which is away while the control plane reboots: the
# console from the logs of the node's pods, Ceph from the mon that runs here. A mon
# answers only as one of a quorum; -m has the others too, while this one starts.
grep -h k4all-lab-guest /var/log/pods/k4all-lab-guest_virt-launcher-guest-*/guest-console-log/*.log \
    2>/dev/null
mon=$(crictl ps -q --name '^mon$' --label io.kubernetes.pod.namespace=rook-ceph 2>/dev/null | head -1)
[ -n "$mon" ] || exit 0
echo "ceph $(timeout 12 crictl exec "$mon" sh -c 'exec ceph -n mon. -k /etc/ceph/keyring-store/keyring \
    -m "$ROOK_CEPH_MON_HOST" --connect-timeout 10 status -f json' 2>/dev/null)"
