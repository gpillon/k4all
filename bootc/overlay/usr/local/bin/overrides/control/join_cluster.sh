#!/bin/bash
# Script to join a new node as a control plane to an existing Kubernetes cluster using an argument

# The code that generate_join.sh prints opens the cluster: it has the join token,
# and for a control plane the key of the cluster's certificates. sudo writes each
# command line to the journal (#372). So this script reads the code from its
# standard input, and gives it to no sudo below. As an argument it still works,
# but then the sudo in front of this script has written it down.
# --file: the join data that the installer wrote, for k4all-join.service.
JOIN_FILE=""
if [ "${1:-}" = --file ] && [ "$#" = 2 ]; then
    JOIN_FILE="$2"
    set -- -
elif [ "$#" -gt 1 ]; then
    echo "Usage: $0                (reads the join code from standard input)"
    echo "       $0 '<join_code>'  (sudo then writes the code to the journal)"
    exit 1
fi
if [ -z "$JOIN_FILE" ]; then
    JOIN_CODE="${1:-}"
    if [ -z "$JOIN_CODE" ] || [ "$JOIN_CODE" = - ]; then
        # "-": from this script itself, below
        [ -n "$JOIN_CODE" ] || echo "Paste the join code that generate_join.sh printed, on one line, then press Enter:" >&2
        read -r JOIN_CODE || [ -n "$JOIN_CODE" ] || { echo "ERROR: no join code" >&2; exit 1; }
    fi
    # base64 wraps long lines, and a terminal can add a carriage return.
    JOIN_CODE=$(tr -d '[:space:]' <<<"$JOIN_CODE")
    # Not the start of a code, and not another line that was in the clipboard.
    if ! base64 -d <<<"$JOIN_CODE" 2>/dev/null | tr '\0\n' '  ' \
            | grep -aE 'kubeadm join .* --(discovery-|config)' >/dev/null; then
        echo "ERROR: this is not a whole join code: nothing was done. Make one on a control plane with generate_join.sh, and copy all of it as one line." >&2
        exit 1
    fi

    # As root: the files of the join are root's. As core, whose sudo asks nothing,
    # kubeadm worked and the steps after it did not.
    [ "$(id -u)" = 0 ] || exec sudo bash "$0" - <<<"$JOIN_CODE"
fi

source /usr/local/bin/k4all-utils
# Until this script ends: the unit's try and a join by hand never overlap.
control_join_lock

# kubeadm gets a configuration made of the checked fields of the join data:
# nothing of the data itself is run. Exit status 3: its time is over.
JOIN_DIR=$(mktemp -d) || exit 1
trap 'rm -rf "$JOIN_DIR"' EXIT
JOIN_CONFIG_TOOL="${JOIN_CONFIG_TOOL:-/usr/local/bin/k4all-join-config}"
if [ -n "$JOIN_FILE" ]; then
    JOIN_ENDPOINT=$("$JOIN_CONFIG_TOOL" "$JOIN_DIR/join.yaml" --file "$JOIN_FILE") || exit
else
    JOIN_ENDPOINT=$("$JOIN_CONFIG_TOOL" "$JOIN_DIR/join.yaml" <<<"$JOIN_CODE") || exit
fi

# The cluster's API endpoint must resolve on this node as the cluster's pods
# resolve it, to an address where the API server answers (#175). If it does
# not, the join stops here, with the error in the journal, in `k4all-upgrade
# status`, at SSH logins and at the console.
if ! sudo /usr/local/bin/k4all-upgrade check-endpoint --join "$JOIN_ENDPOINT"; then
    echo "Not joining: see the error above about the API endpoint $JOIN_ENDPOINT."
    exit 1
fi

# The kubelet that kubeadm starts must use the node's address, not one it
# picks (later from ovs-bridge or the CNI's interfaces).
sudo /usr/local/bin/k4all-node-ip || true

# Not on a node that is joined already: kubeadm would refuse, and that is no
# join that stopped halfway, which the message below says to reset. The state
# of an earlier join may be out of date: a plain `kubeadm join` does not know
# it. Exit status 4 tells k4all-join.sh.
LAST_JOIN=$(cat "$CONTROL_JOIN_STATE" 2>/dev/null)
if [ -n "$LAST_JOIN" ] && control_plane_is_joined; then
    rm -f "$CONTROL_JOIN_STATE"
    clear_first_boot_error
    LAST_JOIN=""
fi
if [ -z "$LAST_JOIN" ] && [ -f /etc/kubernetes/kubelet.conf ]; then
    echo "ERROR: this node is in a cluster already (/etc/kubernetes/kubelet.conf): nothing was done." >&2
    exit 4
fi

# sudo writes its command line down: the name of the file, no secret
echo started > "$CONTROL_JOIN_STATE"
JOINED=false
say_join_starts
if sudo kubeadm join --config "$JOIN_DIR/join.yaml" && [ -f /etc/kubernetes/kubelet.conf ]; then
    JOINED=true
fi

# A join that failed is not a join: the caller (k4all-join.sh, or a user) must
# know. It may be tried again only when kubeadm wrote nothing.
if [ "$JOINED" != true ]; then
    if control_join_is_half; then
        report_half_control_join
    else
        rm -f "$CONTROL_JOIN_STATE"
        # The clean-up after a half join: the next one is still the admin's.
        [ "$LAST_JOIN" != half ] || echo half > "$CONTROL_JOIN_STATE"
        say_join_changed_nothing control
    fi
    exit 1
fi
rm -f "$CONTROL_JOIN_STATE"
clear_first_boot_error
forget_join_data

setup_kubeconfig_for_user "root" "/root"
setup_kubeconfig_for_user "core" "/home/core"

# Verify join
echo "Node has joined the cluster as a control plane node. Verifying..."
# shellcheck disable=SC2046 # hostnamectl prints one word
kubectl get nodes | grep $(hostnamectl --static)

# shellcheck disable=SC2046 # hostnamectl prints one word
kubectl --kubeconfig=/etc/kubernetes/admin.conf taint nodes $(hostnamectl --static) node-role.kubernetes.io/control-plane:NoSchedule-

# On an HA kube-vip cluster this control plane holds the VIP too: kube-vip's
# static pod, written after the join (kubeadm join wants the manifest
# directory empty, and admin.conf exists only now).
# --save-ha: the installer asks for the HA settings on the bootstrap node
# only, and k4all-upgrade needs them in this node's k4all-config.yaml when
# the API does not answer.
/usr/local/bin/k4all-upgrade kube-vip-manifest --write --save-ha \
    || echo "WARNING: kube-vip not written; run 'k4all-upgrade kube-vip-manifest --write'"

echo "Node has been successfully joined to the cluster as a control plane node."
echo "You can now deploy applications and services to the cluster."

# Exit successfully
exit 0