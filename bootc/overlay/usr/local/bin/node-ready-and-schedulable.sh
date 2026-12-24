#!/bin/bash
set -euxo pipefail

source /usr/local/bin/k4all-utils

# This step does not fail, it waits: after this long the login prompt says so.
REPORT_AFTER="${REPORT_AFTER:-600}"
REPORTED=""

# report_wait: only while the bootstrap node is being installed. The unit
# runs at every boot, and a node in use is not in its first boot.
report_wait() {
  [ -z "$REPORTED" ] && [ "$SECONDS" -ge "$REPORT_AFTER" ] || return 0
  [ "$(cat /etc/node-type 2>/dev/null)" = "bootstrap" ] || return 0
  [ ! -f /opt/k4all/operator-deployed.done ] || return 0
  REPORTED=1
  report_first_boot_error "No node is Ready and schedulable after $((SECONDS / 60)) minutes (the step fck8s-node-ready-and-schedulable). The k4all-operator is installed after it. The nodes now:
$(kubectl --kubeconfig=/etc/kubernetes/admin.conf get nodes 2>&1 | tail -n 5)
The step goes on waiting, and the first boot goes on by itself once the node is Ready. To see why it is not: journalctl -u kubelet, and kubectl describe node
The log: journalctl -u fck8s-node-ready-and-schedulable"
}

# Check for a node that's ready and schedulable
while true; do
  # Try to get the list of nodes and filter for those that are ready and schedulable
  if ready_nodes=$(kubectl --kubeconfig=/etc/kubernetes/admin.conf get nodes -o json | jq -r '.items[] | select((.status.conditions[] | select(.type=="Ready" and .status=="True")) and (.spec.taints == null or (.spec.taints | map(select(.key=="node-role.kubernetes.io/control-plane" and .effect == "NoSchedule")) | length == 0))) | .metadata.name'); then
    # Check if the result is non-empty
    if [ -n "$ready_nodes" ]; then
      echo "Node(s) ready and schedulable: $ready_nodes"
      [ -z "$REPORTED" ] || clear_first_boot_error
      break
    fi
  else
    echo "Failed to fetch nodes. Retrying in 5 seconds..."
  fi

  report_wait

  # Wait before checking again
  echo "Waiting for a node to become ready and schedulable..."
  sleep 5
done