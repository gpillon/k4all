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

# join_failed_text: what the node says after a try that failed, with the reason
# that kubeadm gave. Both times beside a join that is over: this node's clock
# can be wrong.
STEP="(the step k4all-join)"
join_failed_text() {
  local end why name
  local new_code="Make a new join request, or a code with generate_join.sh on a control plane. Then run here sudo /var/opt/k4all/bin/join_cluster.sh and paste the code."
  end=$(jq -r '.join.expiresAt // empty' "$JOIN_DATA" 2>/dev/null) || end=""
  echo "This node could not join the cluster $STEP."
  # With this file kubeadm did its work, and the rest did not follow.
  if [ ! -f /etc/kubernetes/kubelet.conf ]; then
    why=$(join_error) || why=""
    case "$why" in
      *"a Node with name"*"already exists in the cluster"*)
        name=$(sed -n 's/.*a Node with name "\([^"]*\)".*/\1/p' <<<"$why" | head -n 1)
        echo "The cluster has a node with the name $name already, and it is Ready. Give this machine a name of its own: sudo hostnamectl set-hostname NAME"
        ;;
      *"could not find a JWS signature"*|*"is invalid for this cluster or it has expired"*)
        echo "The join is over: the cluster does not know its token${end:+. It was open until $end, and the clock of this node says $(date -u +%Y-%m-%dT%H:%M:%SZ)}."
        echo "$new_code"
        ;;
      *"kubeadm reset --force"*)
        echo "${why#ERROR: }"
        ;;
      *)
        [ -z "$why" ] || echo "The reason: $why"
        echo "To join it with another code: $new_code"
        ;;
    esac
  fi
  echo "It is tried again by itself, and at every boot. The log: journalctl -u k4all-join"
}

# join_is_over RC: after a try that failed with RC, is there nothing left to
# try? A join by hand did it meanwhile (4, or its end deleted the data), or one
# stopped halfway. If not, the node says at once why it is not in the cluster:
# all the tries with a token that is over take many minutes. The endpoint's
# check in join_cluster.sh reports its own error, and removes it when the
# endpoint is good.
join_is_over() {
  [ "$1" != 4 ] && [ -f "$JOIN_DATA" ] || return 0
  half_join && return 0
  JOIN_LAST_FAILURE=$(join_failed_text)
  export JOIN_LAST_FAILURE
  [ -e "$FIRST_BOOT_ERROR_FILE" ] || report_first_boot_error "$JOIN_LAST_FAILURE"
  return 1
}
half_join() { (control_join_lock; control_join_is_half); }

# systemd started this script again after its last tries failed.
if grep -qsF "$STEP" "$FIRST_BOOT_ISSUE"; then
  JOIN_LAST_FAILURE=$(join_failed_text)
  export JOIN_LAST_FAILURE
fi

log "Attempting to join cluster..."
# Retry join a few times in case the control plane isn't ready yet, but never
# on top of a control plane's join that stopped halfway.
if retry_command "/var/opt/k4all/bin/join_cluster.sh --file $JOIN_DATA || join_is_over \$?" 5 15; then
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
  log "Join failed."      # join_is_over reported it
  exit 1
fi
