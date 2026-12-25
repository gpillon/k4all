#!/bin/bash
# collect.sh DIR: save what the VM test checks, and the evidence of a run,
# from the VM of test-iso-install.sh into DIR (node-checks.py reads it).
# CLUSTER_SSH_HOST: the control plane, for a node that is a worker, which
# cannot read the cluster's objects itself (default: the node).
# Every command may fail: what it could not read is missing, with the error
# in NAME.err.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT=$1
mkdir -p "$OUT"
vm() { "$HERE/vm-ssh.sh" "$@"; }
cluster() { SSH_HOST="${CLUSTER_SSH_HOST:-${SSH_HOST:-127.0.0.1}}" "$HERE/vm-ssh.sh" "$@"; }
KC="sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl"

# grab NAME CMD: CMD's output (run on the node) in DIR/NAME
# grab_cluster NAME ARGS: the same of kubectl ARGS
grab() { save vm "$@"; }
grab_cluster() { local name=$1; shift; save cluster "$name" "$KC" "$@"; }
save() {
    local where=$1 name=$2; shift 2
    if "$where" "$@" >"$OUT/$name" 2>"$OUT/$name.err"; then
        rm -f "$OUT/$name.err"
    else
        echo "exit $?" >>"$OUT/$name.err"
    fi
}

grab status.txt sudo k4all-upgrade status
grab status.json sudo k4all-upgrade status --json
grab plan.txt sudo k4all-upgrade plan
grab state.json sudo cat /var/lib/k4all/upgrade/state.json
grab upgrade-config.yaml sudo cat /etc/k4all-upgrade.yaml
grab image-release.yaml cat /usr/local/share/k4all-release.yaml
grab etc-release.yaml sudo cat /etc/k4all-release.yaml
grab bootc-status.json sudo bootc status --json
grab selinux.txt getenforce
# k4all-image-prune (v2.8.0): the unit as the timer starts it (it is idle, or
# takes its first look: nothing goes on the first day). Before the failed units.
grab image-prune-timer.txt systemctl is-enabled k4all-image-prune.timer
grab image-prune-unit.txt "sudo systemctl start k4all-image-prune.service; systemctl show -p Result -p ExecMainStatus k4all-image-prune.service; sudo journalctl -q --no-pager -o cat -u k4all-image-prune.service"
grab failed-units.txt sudo systemctl --failed --no-legend --plain
grab os-release.txt cat /etc/os-release
# From v2.8.0 (older images do not have it: cni-switch.txt.err says so).
grab cni-switch.txt sudo k4all-cni-switch check

grab_cluster releasemanifest.json get releasemanifest k4all -o json
grab_cluster clusterconfig.json get clusterconfig k4all-cluster-config -o json
grab_cluster clusterupgrade.json get clusterupgrade -o json
grab_cluster operator-deploy.json -n k4all-operator-system get deployment k4all-operator-controller-manager -o json
grab_cluster operator.log -n k4all-operator-system logs deployment/k4all-operator-controller-manager --all-containers --tail=2000
grab_cluster nodes.json get nodes -o json
grab_cluster nodes.txt get nodes -o wide
grab_cluster version.json version -o json
grab_cluster pods.json get pods -A -o json
# What it would remove at once, in a unit's environment (PATH, no HOME, its
# SELinux domain), next to what the pods and the static pods name.
grab image-prune.txt sudo systemd-run --quiet --wait --pipe /usr/local/bin/k4all-image-prune --now --dry-run
grab static-images.txt "sudo sh -c 'grep -rhs image: /etc/kubernetes/manifests /sysroot/ostree/deploy/*/deploy/*/etc/kubernetes/manifests'"
grab node-user.txt sudo kubectl --kubeconfig /etc/kubernetes/kubelet.conf auth whoami -o "jsonpath={.status.userInfo.username}"
grab_cluster pods.txt get pods -A -o wide
grab_cluster events.txt get events -A --sort-by=.lastTimestamp

# The AVC denials of each boot in the journal, with the number of audit and
# kernel records of that boot (0 would mean the check sees nothing). k4all
# nodes run no auditd: journald keeps the audit records (no ausearch). A label
# that the policy does not know has a second record, invalid_context: the denial
# itself (mac_admin) does not name the label.
grab boots.txt journalctl --list-boots --no-pager
: >"$OUT/avc.txt"
rm -f "$OUT/avc.txt.err"
for boot in $(awk '$2 ~ /^[0-9a-f]{32}$/ { print $2 }' "$OUT/boots.txt"); do
    index=$(awk -v b="$boot" '$2 == b { print $1 }' "$OUT/boots.txt")
    # A read that broke off looks like a boot with no denial.
    vm sudo journalctl -b "$boot" -q --no-pager -o short-iso _TRANSPORT=audit _TRANSPORT=kernel \
        >"$OUT/.records" 2>/dev/null || echo "boot $index $boot: exit $?" >>"$OUT/avc.txt.err"
    echo "## boot $index $boot audit-lines=$(wc -l <"$OUT/.records")" >>"$OUT/avc.txt"
    grep -E 'avc: +denied|invalid_context=' "$OUT/.records" >>"$OUT/avc.txt" || true
done
rm -f "$OUT/.records"

grab upgrade-journal.txt sudo journalctl --no-pager -o short-iso -u 'k4all-upgrade*'
# The whole journal of every boot, compressed (first boot, the hop). The
# evidence is public: kubeadm's join token and certificate key, and any
# JWT, are masked even if the VM is gone with the job.
if vm "sudo journalctl --no-pager -o short-iso" 2>"$OUT/journal.err" \
        | sed -E 's/(--token|--certificate-key|Using token:)([ =]+)[^ ]+/\1\2***/g; s/eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_.-]+/***JWT***/g' \
        | gzip -c >"$OUT/journal.txt.gz"; then
    rm -f "$OUT/journal.err"
fi
ls -l "$OUT"
