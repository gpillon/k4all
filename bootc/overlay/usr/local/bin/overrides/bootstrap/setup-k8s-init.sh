#!/bin/bash
set -euxo pipefail

if [ -f "/opt/k4all/k8s-setup-init.done" ]; then
  echo "Kubernetes init already done. Exiting."
  exit 0
fi

source /usr/local/bin/k4all-utils

# shellcheck disable=SC2034 # unused, kept
K4ALL_CONFIG="/etc/k4all-config.json"
K8S_CONFIG="/etc/k8s-config.yaml"

REPORTED=""   # set while a command runs that reports its own error

# The end of the script: a failure is said at the login prompt, and the
# message goes once a later try works.
finish() {
  local rc="$1" failed="$2" again=""
  if [ "$rc" -eq 0 ]; then
    clear_first_boot_error
    return 0
  fi
  [ -z "$REPORTED" ] || return 0
  # Never for a node that holds a restored cluster, or one in use.
  if [ ! -f /opt/k4all/restore-source.txt ] && [ ! -f /opt/k4all/operator-deployed.done ]; then
    again="
If the log says that files already exist, an earlier try stopped halfway, and its error is the cause. Fix it, then start this step over: kubeadm reset --force && rm -f /opt/k4all/setup-ph3.done && reboot"
  fi
  report_first_boot_error "The step that starts the cluster on this node (fck8s-k8s-setup-init, kubeadm init) failed: this command failed: $failed
It is tried again every 30 seconds (at most ten times in ten minutes), and at every boot.$again
The log: journalctl -u fck8s-k8s-setup-init"
}
trap 'finish "$?" "$BASH_COMMAND"' EXIT

# --- Cluster restore path ---
# If a backup was restored, the etcd data and PKI are already in place.
# We skip kubeadm init and just start the control plane from existing state.
if [ -f "/opt/k4all/restore-bootstrap-cluster.flag" ]; then
  echo "Restore flag detected — skipping kubeadm init (cluster restored from backup)"

  # Ensure kubelet can start with restored config
  if [ ! -f /var/lib/kubelet/config.yaml ]; then
    echo "Generating kubelet config from kubeadm..."
    kubeadm init phase kubelet-start --config "$K8S_CONFIG" 2>/dev/null || true
  fi

  setup_kubeconfig_for_user "root" "/root"
  setup_kubeconfig_for_user "core" "/home/core"

  kubectl completion bash > /etc/bash_completion.d/kubectl_bash_completion

  # Wait for the API server to come back up (etcd + static pods should start automatically)
  echo "Waiting for API server to become available after restore..."
  for i in $(seq 1 120); do
    if kubectl --kubeconfig=/etc/kubernetes/admin.conf get nodes &>/dev/null; then
      echo "API server is available."
      break
    fi
    echo "  Attempt $i/120: API server not ready yet..."
    sleep 5
  done

  rm -f /opt/k4all/restore-bootstrap-cluster.flag
  touch /opt/k4all/k8s-setup-init.done
  echo "Cluster restore init completed."
  exit 0
fi

# --- Normal init path ---
if [ -f "$K4ALL_CONFIG_FILE" ]; then
  POD_NET=$(yq e '.spec.cluster.podNetwork // "10.100.0.1/18"' "$K4ALL_CONFIG_FILE")
  SVC_NET=$(yq e '.spec.cluster.serviceNetwork // "10.96.0.0/16"' "$K4ALL_CONFIG_FILE")
  # shellcheck disable=SC2034 # for the commented-out cilium block below
  CNI=$(yq e '.spec.networking.cni.type // "calico"' "$K4ALL_CONFIG_FILE")

  # if [ "$CNI" == "cilium" ]; then
  #   yq e '(select(.kind == "ClusterConfiguration") | .proxy.disabled) = true' -i "$K8S_CONFIG"
  # fi

  echo "Setting pod network to $POD_NET and service network to $SVC_NET"
  yq e '(select(.kind == "ClusterConfiguration") | .networking.podSubnet) = "'"$POD_NET"'"' -i "$K8S_CONFIG"
  yq e '(select(.kind == "ClusterConfiguration") | .networking.serviceSubnet) = "'"$SVC_NET"'"' -i "$K8S_CONFIG"
  # kube-system/kubelet-config starts with the ClusterConfig's maxPods: the
  # operator's node settings find it as they want it, and roll nothing.
  MAX_PODS=$(yq e '.spec.nodes.kubelet.maxPods // 250' "$K4ALL_CONFIG_FILE")
  yq e '(select(.kind == "KubeletConfiguration") | .maxPods) = '"$MAX_PODS" -i "$K8S_CONFIG"
  # Pin the control plane to the kubelet shipped in the image. Without it
  # kubeadm looks up "stable-1" online and the control plane may start on a
  # different patch than the kubelet and the pre-pulled images.
  K8S_VERSION=$(kubelet --version | awk '{print $2}')
  yq e '(select(.kind == "ClusterConfiguration") | .kubernetesVersion) = "'"$K8S_VERSION"'"' -i "$K8S_CONFIG"
fi

# The API endpoint's name (apiEndPointUseHostName, a customApiEndPoint) must
# resolve where kube-proxy, Cilium and the other nodes look it up: the
# nodes' /etc/hosts and the network's DNS (#175). If it does not, the first
# boot stops here, with the error in this unit's journal, in `k4all-upgrade
# status`, at SSH logins and at the console. systemd starts the unit again
# 30 seconds later, and the first boot goes on once the name resolves.
REPORTED=1
/usr/local/bin/k4all-upgrade check-endpoint --wait 60
REPORTED=""

# The cluster's CNI comes from the k4all-operator, whose pod needs a network
# to start: this first node borrows CRI-O's bridge until then.
lend_crio_bridge_cni

# The kubelet keeps the node's address after k4all moves it to ovs-bridge.
pin_kubelet_node_ip

kubeadm init --config /etc/k8s-config.yaml

setup_kubeconfig_for_user "root" "/root"
setup_kubeconfig_for_user "core" "/home/core"

kubectl completion bash > /etc/bash_completion.d/kubectl_bash_completion

touch /opt/k4all/k8s-setup-init.done
