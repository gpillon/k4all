#!/bin/bash
# launcher.sh: what ARC starts as "the runner" for each job, on a lab that is
# a Kubernetes cluster (docs/lab-runner.md, "On Kubernetes"). It runs no job
# itself: it makes a disk from the template's snapshot and a VM on it
# (vm.yaml), gives the VM the one-job config, waits until the VM is off and
# deletes both.
#
# ARC keeps the config in a Secret with the name of this pod. The VM gets that
# Secret as a disk; this script never reads it. Both objects belong to this
# pod: when the launcher is killed, the cluster removes them with the pod.
#
# Exit 0 when the VM ran, however it ended: the job's result goes from the VM
# to GitHub. Another code makes ARC start the launcher again, so it means that
# no job can have started.
#
# POD_NAME and POD_UID come from the pod (arc-runners.yaml).
set -uo pipefail
: "${POD_NAME:?}" "${POD_UID:?}"
VM_YAML="${VM_YAML:-/launcher/vm.yaml}"
TEMPLATE="${LAB_TEMPLATE:-k4all-lab-template}"
START_TIMEOUT="${START_TIMEOUT:-1200}"      # seconds until the VM runs
RUN_TIMEOUT="${RUN_TIMEOUT:-28800}"         # more than any job's timeout-minutes
MAX_DAYS=55     # GitHub refuses a runner 63 days after a newer one is out
# The uid: ARC starts a second pod under the same name when the first failed.
VM="$POD_NAME-${POD_UID:0:5}"

say() { echo "$(date -u +%FT%TZ) $*"; }
k() { kubectl --request-timeout=20s "$@"; }
cleanup() {
    trap '' TERM INT
    [ -z "${SLEEP:-}" ] || kill "$SLEEP" 2>/dev/null
    for _ in 1 2 3; do
        k delete vmi,pvc "$VM" --ignore-not-found --wait=false && return
        sleep 2
    done
    say "could not delete $VM: the cluster does it when this pod is gone"
}
end() { cleanup; exit "$1"; }
trap 'say "stopped from outside"; end 143' TERM INT

MADE=$(k get volumesnapshot "$TEMPLATE" -o 'jsonpath={.metadata.creationTimestamp}') \
    || { say "FAIL: no template $TEMPLATE (build-template.sh makes it)"; exit 1; }
DAYS=$(jq -rn --arg made "$MADE" '(now - ($made | fromdate)) / 86400 | floor')
say "template $TEMPLATE, $DAYS days old"
[ "$DAYS" -lt "$MAX_DAYS" ] \
    || say "WARNING: build it again now: GitHub refuses a runner that is too old, and jobs then wait for nothing"

if ! sed -e "s|@VM@|$VM|g" -e "s|@POD_NAME@|$POD_NAME|g" -e "s|@POD_UID@|$POD_UID|g" \
        -e "s|@TEMPLATE@|$TEMPLATE|g" "$VM_YAML" | k create -f -; then
    say "FAIL: could not create the VM"
    end 1
fi

START=$SECONDS
RAN=
LAST=
while true; do
    # An API that does not answer says nothing about the VM.
    if STATE=$(k get vmi "$VM" --ignore-not-found -o 'jsonpath=vm/{.status.phase}'); then
        [ "$STATE" = "$LAST" ] || say "VM: ${STATE:-gone}, after $((SECONDS - START)) s"
        LAST=$STATE
        case "$STATE" in
            vm/Running) [ -n "$RAN" ] || RAN=$SECONDS ;;
            vm/Succeeded|vm/Failed|"")
                [ -z "$RAN" ] || end 0
                # Succeeded: it ran between two looks.
                [ "$STATE" != vm/Succeeded ] || end 0
                say "FAIL: the VM ended before it ran"
                end 1 ;;
        esac
    fi
    if [ -z "$RAN" ] && [ $((SECONDS - START)) -ge "$START_TIMEOUT" ]; then
        say "FAIL: the VM does not run after $START_TIMEOUT s"
        end 1
    elif [ -n "$RAN" ] && [ $((SECONDS - RAN)) -ge "$RUN_TIMEOUT" ]; then
        say "FAIL: the VM still runs after $RUN_TIMEOUT s"
        end 0
    fi
    sleep "${POLL:-5}" &    # in the background: a signal ends the wait
    SLEEP=$!
    wait "$SLEEP"
done
