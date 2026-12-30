#!/bin/bash
# Script to join a new node as a Worker to an existing Kubernetes cluster using an argument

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
# Until this script ends: the unit's try and a join by hand never overlap, and
# neither cleans up what the other one has just written.
control_join_lock
KUBELET_CONF="${KUBELET_CONF:-/etc/kubernetes/kubelet.conf}"
KUBELET_CLIENT_CERT="${KUBELET_CLIENT_CERT:-/var/lib/kubelet/pki/kubelet-client-current.pem}"
# kubeadm gets a configuration made of the checked fields of the join data:
# nothing of the data itself is run.
JOIN_DIR=$(mktemp -d) || exit 1
trap 'rm -rf "$JOIN_DIR"' EXIT
JOIN_CONFIG_TOOL="${JOIN_CONFIG_TOOL:-/usr/local/bin/k4all-join-config}"
if [ -n "$JOIN_FILE" ]; then
    JOIN_ENDPOINT=$("$JOIN_CONFIG_TOOL" "$JOIN_DIR/join.yaml" --file "$JOIN_FILE") || exit
else
    JOIN_ENDPOINT=$("$JOIN_CONFIG_TOOL" "$JOIN_DIR/join.yaml" <<<"$JOIN_CODE") || exit
fi

# in_this_cluster: is the CA of the cluster that this node is in the one of the
# join data? The address does not say it: one cluster can have two, and a new
# cluster can have the address of an old one.
CLUSTER_CA="${CLUSTER_CA:-/etc/kubernetes/pki/ca.crt}"
in_this_cluster() {
    local hash
    hash=$(set -o pipefail
           openssl x509 -pubkey -noout -in "$CLUSTER_CA" 2>/dev/null \
               | openssl pkey -pubin -outform der 2>/dev/null | sha256sum) || return 1
    grep -q "\"sha256:${hash%% *}\"" "$JOIN_DIR/join.yaml"
}

# A node that is in another cluster stays there: kubeadm would refuse, and the
# check at the end would find the node joined, in its old cluster. In this
# cluster the script goes on: k4all-join.sh runs it again after a join that
# worked. Exit status 4 as on a control plane.
if [ -f "$KUBELET_CONF" ] && ! in_this_cluster; then
    echo "ERROR: this node is in another cluster already ($(sed -n 's/^ *server: *//p' "$KUBELET_CONF" | head -n 1), in /etc/kubernetes/kubelet.conf): nothing was done. To move it, remove it from that cluster, install it again, and join it as a new node." >&2
    exit 4
fi

# The cluster's API endpoint must resolve on this node as the cluster's pods
# resolve it, to an address where the API server answers (#175). If it does
# not, the join stops here, with the error in the journal, in `k4all-upgrade
# status`, at SSH logins and at the console.
if ! sudo /usr/local/bin/k4all-upgrade check-endpoint --join "$JOIN_ENDPOINT"; then
    echo "Not joining: see the error above about the API endpoint $JOIN_ENDPOINT."
    exit 1
fi

clean_stopped_worker_join || exit 1

# The kubelet that kubeadm starts must use the node's address, not one it
# picks (later from ovs-bridge or the CNI's interfaces).
sudo /usr/local/bin/k4all-node-ip || true

say_join_starts
JOIN_FAILED=false
run_kubeadm_join "$JOIN_DIR/join.yaml" || JOIN_FAILED=true

# Without kubelet.conf there is nothing to verify, and nobody waits a minute for
# that. The files of a worker's join are among those of a control plane's.
if [ "$JOIN_FAILED" = true ] && [ ! -f "$KUBELET_CONF" ]; then
    if [ -z "$(control_join_leftovers)" ]; then
        say_join_changed_nothing worker
    else
        echo "ERROR: the join stopped after its first files: see kubeadm's error above. When its cause is gone, run this script again: it takes the files away first." >&2
    fi
    exit 1
fi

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
    clear_first_boot_error
    forget_join_data
    echo "You can now deploy applications and services to the cluster."
else
    echo "Verification failed. Please check cluster status and node connectivity."
    exit 1
fi

# Exit successfully
exit 0