#!/bin/bash
# Script to join a new node as a Worker to an existing Kubernetes cluster using an argument

# Check if a join command was passed as an argument
if [ "$#" -ne 1 ]; then
    echo "Usage: $0 '<join_command>'"
    exit 1
fi

# As root: the files of the join are root's. As core, whose sudo asks nothing,
# kubeadm worked and the steps after it did not.
[ "$(id -u)" = 0 ] || exec sudo bash "$0" "$@"

source /usr/local/bin/k4all-utils
KUBELET_CONF="${KUBELET_CONF:-/etc/kubernetes/kubelet.conf}"
KUBELET_CLIENT_CERT="${KUBELET_CLIENT_CERT:-/var/lib/kubelet/pki/kubelet-client-current.pem}"
# Decode the join command provided as the argument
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
say_join_starts
JOIN_FAILED=false
sudo bash -c "$JOIN_COMMAND" || JOIN_FAILED=true

setup_kubeconfig_for_user "root" "/root" "kubelet.conf"
setup_kubeconfig_for_user "core" "/home/core" "kubelet.conf"

# The Node's name: the kubelet's client certificate says it
# (CN=system:node:<name>); before it exists, the hostname, lowercased as
# kubeadm registers it.
node_name() {
    local name
    name=$(openssl x509 -noout -subject -nameopt multiline \
               -in "$KUBELET_CLIENT_CERT" 2>/dev/null \
           | sed -n 's/^ *commonName *= *system:node://p')
    [ -n "$name" ] || name=$(hostname | tr '[:upper:]' '[:lower:]')
    echo "$name"
}

# Function to verify node join. A worker has only kubelet.conf, and the Node
# authorizer lets a kubelet read its own Node and nothing else: `kubectl get
# nodes` is always forbidden here.
verify_join() {
    local max_attempts=10
    local attempt=0
    local sleep_time=6  # seconds
    local node_name
    node_name=$(node_name)

    echo "Verifying node has joined the cluster as a Worker..."
    while [[ $attempt -lt $max_attempts ]]; do
        if [ -f "$KUBELET_CONF" ] && systemctl is-active --quiet kubelet \
                && kubectl --kubeconfig "$KUBELET_CONF" get node "$node_name" \
                    -o name >/dev/null; then
            echo "Node has successfully joined the cluster as a Worker node."
            return 0
        else
            echo "Attempt $((attempt + 1))/$max_attempts failed, retrying in $sleep_time seconds..."
            sleep $sleep_time
            ((attempt++))
        fi
    done
    echo "Failed to verify node join after $max_attempts attempts."
    return 1
}

# Verify node join with retries
if verify_join; then
    echo "You can now deploy applications and services to the cluster."
else
    echo "Verification failed. Please check cluster status and node connectivity."
    # The files of a worker's join are among those of a control plane's.
    if [ "$JOIN_FAILED" = true ] && [ -z "$(control_join_leftovers)" ]; then
        say_join_changed_nothing worker
    fi
    exit 1
fi

# Exit successfully
exit 0