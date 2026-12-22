#!/bin/bash
# reset-loop.sh CONFIG [--once]: keeps one lab runner VM fresh. It runs in the
# lab, outside the VM, where the hypervisor's commands work: the VM and its
# jobs never get access to it. Whenever the VM is off (it powers itself off
# after each job) it is reset from its template and started; a VM that waits
# for a registration gets one.
#
# CONFIG is a shell file, private to the lab (reset-loop.conf.example):
#   VM_OFF         succeeds when the VM is off
#   VM_RESET       put the VM's disk back to the template
#   VM_START       start the VM
#   VM_SSH         run a command, given as arguments, as root on the VM
#   TOKEN_COMMAND  print a runner registration token (ephemeral mode only)
set -uo pipefail
CONFIG=${1:?usage: reset-loop.sh CONFIG [--once]}
# shellcheck source=/dev/null
. "$CONFIG" || exit 1
: "${VM_OFF:?}" "${VM_RESET:?}" "${VM_START:?}" "${VM_SSH:?}"
REGISTER=/usr/local/lib/k4all-lab/register.sh

step() {
    if bash -c "$VM_OFF"; then
        echo "$(date -u +%FT%TZ) reset from the template, start"
        # Never start a VM that was not reset.
        bash -c "$VM_RESET" && bash -c "$VM_START"
    elif bash -c "$VM_SSH $REGISTER --needs-token" </dev/null 2>/dev/null; then
        echo "$(date -u +%FT%TZ) register"
        local token
        token=$(bash -c "${TOKEN_COMMAND:?ephemeral mode needs TOKEN_COMMAND}") || return 1
        bash -c "$VM_SSH $REGISTER" <<<"$token"
    fi
}

while true; do
    step || echo "$(date -u +%FT%TZ) failed, trying again" >&2
    [ "${2:-}" = --once ] && break
    sleep "${INTERVAL:-20}"
done
