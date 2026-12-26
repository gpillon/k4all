#!/bin/bash
set -euo pipefail

# K4All Auto-Join helper: if /etc/k4all-config.json contains a valid base64 kubeadm join
# command under the root key "autoJoin", attempt to join the node to the cluster.

DONE_FILE="/opt/k4all/auto-join.done"

if [ -f "$DONE_FILE" ]; then
  echo "CNI setup already done. Exiting."
  exit 0
fi

source /usr/local/bin/k4all-utils

log() {
  echo "[auto-join] $*"
}

if [ -f "$DONE_FILE" ]; then
  log "Already completed previously. Exiting."
  exit 0
fi

# The files below mean nothing while a join by hand runs: wait for its end.
control_join_lock

# A control plane whose join stopped halfway has these files too, and is not
# joined. The state file alone does not say so: the node may have joined since
# (a plain `kubeadm join`, a power cut right after a good one). Exit status 3:
# the unit fails, and systemd does not start it again.
if control_join_is_half; then
  if ! wait_control_plane_is_joined "${JOINED_WAIT:-300}"; then
    report_half_control_join
    exit 3
  fi
  rm -f "$CONTROL_JOIN_STATE"
  clear_first_boot_error
  touch "$DONE_FILE"
  log "This control plane is joined (its own API server says Ready): $CONTROL_JOIN_STATE was out of date. If it was not join_cluster.sh that joined it, run: k4all-upgrade kube-vip-manifest --write --save-ha"
  exit 0
fi

# If kubelet/admin configs exist, assume already joined
if [ -f "/etc/kubernetes/kubelet.conf" ] || [ -f "/etc/kubernetes/admin.conf" ]; then
  log "Kubernetes config present; assuming already joined."
  # Joined by hand after a failure: the join's endpoint check took the error
  # away, and the console's message goes too. After a join that stopped
  # halfway the error is still there, and stays.
  [ -e "$FIRST_BOOT_ERROR_FILE" ] || clear_first_boot_error
  touch "$DONE_FILE"
  exit 0
fi

# join_cluster.sh takes the lock itself.
control_join_unlock

if ! command -v jq >/dev/null 2>&1; then
  log "jq not installed; cannot read config. Exiting."
  exit 0
fi

if [ ! -f "/etc/k4all-config.json" ]; then
  log "Config file /etc/k4all-config.json not found; skipping."
  exit 0
fi

AUTOJOIN="$(jq -r '.autoJoin // ""' /etc/k4all-config.json 2>/dev/null || echo "")"
if [ -z "$AUTOJOIN" ] || [ "$AUTOJOIN" = "null" ]; then
  log "No autoJoin configured; skipping."
  exit 0
fi

# Validate base64 and ensure it decodes to a kubeadm join command
DECODED=""
if ! DECODED=$(printf "%s" "$AUTOJOIN" | base64 -d 2>/dev/null); then
  log "autoJoin is not valid base64; skipping."
  exit 0
fi

# No pipe into grep -q: printf writes line by line, and a join command over more
# than one line (as kubeadm init prints it) then has a writer that dies of
# SIGPIPE when grep ends first (pipefail).
if ! grep -q '^kubeadm join ' <<<"$DECODED"; then
  log "Decoded autoJoin does not start with 'kubeadm join'; skipping."
  exit 0
fi
if ! grep -q ' --token [A-Za-z0-9]\+\.[A-Za-z0-9]\+' <<<"$DECODED"; then
  log "Join token missing or malformed; skipping."
  exit 0
fi
if ! grep -q ' --discovery-token-ca-cert-hash sha256:[0-9A-Fa-f]\{64\}' <<<"$DECODED"; then
  log "Discovery token CA cert hash missing or malformed; skipping."
  exit 0
fi

# Execute node-type specific join wrapper installed at /usr/local/bin/join_cluster.sh
if [ ! -x "/var/opt/k4all/bin/join_cluster.sh" ]; then
  log "/var/opt/k4all/bin/join_cluster.sh not found; cannot join."
  exit 0
fi

# join_is_over RC: after a try that failed with RC, is there nothing left to
# try? A join by hand did it meanwhile (4), or one stopped halfway.
join_is_over() {
  [ "$1" != 4 ] || return 0
  half_join
}
half_join() { (control_join_lock; control_join_is_half); }

log "Attempting to join cluster..."
# Retry join a few times in case the control plane isn't ready yet, but never
# on top of a control plane's join that stopped halfway.
if retry_command "/var/opt/k4all/bin/join_cluster.sh '$AUTOJOIN' || join_is_over \$?" 5 15; then
  if half_join; then
    log "The join stopped halfway: not trying again."   # join_cluster.sh reported it
    exit 3
  fi
  log "Join successful."
  clear_first_boot_error
  touch "$DONE_FILE"
  exit 0
else
  log "Join failed."
  # The endpoint's check in join_cluster.sh reports its own error, and
  # removes it when the endpoint is good.
  [ -e "$FIRST_BOOT_ERROR_FILE" ] || report_first_boot_error "This node could not join the cluster (the step fck8s-auto-join).
It is tried again by itself, and at every boot. If the join command has expired (a control plane's after 2 hours, a worker's after a day), make a new one with generate_join.sh on a control plane, run here sudo /var/opt/k4all/bin/join_cluster.sh and paste the new code.
The log: journalctl -u fck8s-auto-join"
  exit 1
fi

# this part should never be reached but, you never know...
touch /opt/k4all/auto-join.done
