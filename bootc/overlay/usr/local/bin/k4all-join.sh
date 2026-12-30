#!/bin/bash
# K4All - a node that joins by itself: with the join data that the installer
# took from a join volume or from a kickstart (/etc/k4all/join.json,
# docs/join-volume.md), join the cluster at the first boot and delete the data.
# k4all-join.service runs it only where that file is.
set -euo pipefail

# Also what k4all-restore.sh looks at: this node was set up already.
DONE_FILE="/opt/k4all/auto-join.done"

source /usr/local/bin/k4all-utils

log() {
  echo "[k4all-join] $*"
}

done_with_it() {
  forget_join_data
  touch "$DONE_FILE"
}

# The files below mean nothing while a join by hand runs: wait for its end.
control_join_lock

# A control plane whose join stopped halfway has these files too, and is not
# joined. The state file alone does not say so: the node may have joined since
# (a plain `kubeadm join`, a power cut right after a good one). Exit status 3:
# the unit fails, and systemd does not start it again.
if control_join_is_half; then
  if ! wait_control_plane_is_joined "${JOINED_WAIT:-300}"; then
    report_half_control_join
    forget_join_data      # the next join is the admin's, with a new code
    exit 3
  fi
  rm -f "$CONTROL_JOIN_STATE"
  clear_first_boot_error
  done_with_it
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
  done_with_it
  exit 0
fi

# join_cluster.sh takes the lock itself.
control_join_unlock

# join_is_over RC: after a try that failed with RC, is there nothing left to
# try? The time of the join is over (3), a join by hand did it meanwhile (4,
# or its end deleted the data), or one stopped halfway.
TIME_IS_OVER=false
join_is_over() {
  case "$1" in
    3) TIME_IS_OVER=true; return 0 ;;
    4) return 0 ;;
  esac
  [ -f "$JOIN_DATA" ] || return 0
  half_join
}
half_join() { (control_join_lock; control_join_is_half); }

log "Attempting to join cluster..."
# Retry join a few times in case the control plane isn't ready yet, but never
# on top of a control plane's join that stopped halfway.
if retry_command "/var/opt/k4all/bin/join_cluster.sh --file $JOIN_DATA || join_is_over \$?" 5 15; then
  if [ "$TIME_IS_OVER" = true ]; then
    forget_join_data
    report_first_boot_error "This node did not join the cluster: the time of its join was over before it could.
Make a new code with generate_join.sh on a control plane, run here sudo /var/opt/k4all/bin/join_cluster.sh and paste it.
The log: journalctl -u k4all-join"
    exit 3
  fi
  if half_join; then
    log "The join stopped halfway: not trying again."   # join_cluster.sh reported it
    forget_join_data
    exit 3
  fi
  log "Join successful."
  clear_first_boot_error
  done_with_it
  exit 0
else
  log "Join failed."
  # The endpoint's check in join_cluster.sh reports its own error, and
  # removes it when the endpoint is good.
  [ -e "$FIRST_BOOT_ERROR_FILE" ] || report_first_boot_error "This node could not join the cluster (the step k4all-join).
It is tried again by itself, and at every boot. If the join is over, make a new code with generate_join.sh on a control plane, run here sudo /var/opt/k4all/bin/join_cluster.sh and paste it.
The log: journalctl -u k4all-join"
  exit 1
fi
