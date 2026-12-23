#!/bin/bash
# Script to join a new node as a control plane to an existing Kubernetes cluster using an argument

# Check if a join command was passed as an argument
if [ "$#" -ne 1 ]; then
    echo "Usage: $0 '<join_command>'"
    exit 1
fi

source /usr/local/bin/k4all-utils
# Use the join command provided as the argument
JOIN_COMMAND=$(echo "$1" | base64 -d)

# The cluster's API endpoint must resolve on this node as the cluster's pods
# resolve it, to an address where the API server answers (#175). If it does
# not, the join stops here, with the error in the journal, in `k4all-upgrade
# status`, at SSH logins and at the console.
JOIN_ENDPOINT=$(awk '{for (i = 1; i < NF; i++) if ($i == "join") {print $(i + 1); exit}}' <<<"$JOIN_COMMAND")
if [ -n "$JOIN_ENDPOINT" ] \
        && ! sudo /usr/local/bin/k4all-upgrade check-endpoint --join "$JOIN_ENDPOINT"; then
    echo "Not joining: see the error above about the API endpoint $JOIN_ENDPOINT."
    exit 1
fi

# The kubelet that kubeadm starts must use the node's address, not one it
# picks (later from ovs-bridge or the CNI's interfaces).
sudo /usr/local/bin/k4all-node-ip || true

# Run the join command
JOINED=false
if sudo bash -c "$JOIN_COMMAND" && [ -f /etc/kubernetes/kubelet.conf ]; then
    JOINED=true
fi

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
# Only after a join that worked: rc 0 and kubelet.conf there.
# --save-ha: the installer asks for the HA settings on the bootstrap node
# only, and k4all-upgrade needs them in this node's k4all-config.yaml when
# the API does not answer.
if [ "$JOINED" = true ]; then
    /usr/local/bin/k4all-upgrade kube-vip-manifest --write --save-ha \
        || echo "WARNING: kube-vip not written; run 'k4all-upgrade kube-vip-manifest --write'"
else
    echo "WARNING: the join did not work: kube-vip not written"
fi

echo "Node has been successfully joined to the cluster as a control plane node."
echo "You can now deploy applications and services to the cluster."

# Exit successfully
exit 0