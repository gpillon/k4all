#!/bin/bash
# launcher.sh: what ARC starts as "the runner" for each job, on a lab that is
# a Kubernetes cluster (docs/lab-runner.md, "On Kubernetes"). It runs no job
# itself: it makes a disk from the template's snapshot and a VM on it
# (vm.yaml), gives the VM the one-job config, waits until the VM is off and
# deletes both. When the lab has golden disks (build-golden.sh), the VM gets its
# own copy of them as a second disk.
#
# ARC keeps the config in a Secret with the name of this pod. The VM gets that
# Secret as a disk; this script never reads it. Both objects belong to this
# pod: when the launcher is killed, the cluster removes them with the pod.
#
# Exit 0 when the VM ran or may have run, however it ended: the job's result
# goes from the VM to GitHub. Another code makes ARC start the launcher again,
# so it means that no job can have started.
#
# POD_NAME and POD_UID come from the pod (arc-runners.yaml).
set -uo pipefail
: "${POD_NAME:?}" "${POD_UID:?}"
VM_YAML="${VM_YAML:-/launcher/vm.yaml}"
TEMPLATE="${LAB_TEMPLATE:-k4all-lab-template}"
GOLDEN_YAML="${GOLDEN_YAML:-/launcher/golden-disk.yaml}"
START_TIMEOUT="${START_TIMEOUT:-1200}"      # seconds until the VM runs
RUN_TIMEOUT="${RUN_TIMEOUT:-36000}"         # more than any job's timeout-minutes
MAX_DAYS=55     # GitHub refuses a runner 63 days after a newer one is out
# The uid: ARC starts a second pod under the same name when the first failed.
VM="$POD_NAME-${POD_UID:0:5}"

say() { echo "$(date -u +%FT%TZ) $*"; }
# Not --request-timeout: with it kubectl does not find the cluster of its pod.
k() { timeout 20 kubectl "$@"; }
cleanup() {
    trap '' TERM INT
    [ -z "${SLEEP:-}" ] || kill "$SLEEP" 2>/dev/null
    for _ in 1 2 3; do
        k delete vm,pvc "$VM" ${COPY:+"$COPY"} --ignore-not-found --wait=false && return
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

# The newest that is ready: from one that is not, no disk ever comes. A job can
# do without: it then installs.
GOLDEN='' COPY='' WITHOUT='/# golden$/d'
while read -r name ready; do
    if [ "$ready" = true ] && [[ "$name" > "$GOLDEN" ]]; then GOLDEN=$name; fi
done < <(k get volumesnapshot -l app.kubernetes.io/name=k4all-lab-golden \
    -o 'jsonpath={range .items[*]}{.metadata.name} {.status.readyToUse}{"\n"}{end}')
[ -z "$GOLDEN" ] || COPY="$VM-golden" WITHOUT=''
say "golden disks: ${GOLDEN:-none}"

if ! { sed -e "$WITHOUT" "$VM_YAML"; [ -z "$COPY" ] || { echo ---; cat "$GOLDEN_YAML"; }; } \
        | sed -e "s|@VM@|$VM|g" -e "s|@POD_NAME@|$POD_NAME|g" -e "s|@POD_UID@|$POD_UID|g" \
            -e "s|@TEMPLATE@|$TEMPLATE|g" -e "s|@GOLDEN@|$GOLDEN|g" | k create -f -; then
    say "FAIL: could not create the VM"
    end 1
fi

START=$SECONDS
RAN=
UNSEEN=     # no answer since the last look at a VM that did not run yet
LAST=
UID1=
ended() { # HOW
    say "VM: $1, after $((SECONDS - START)) s"
    [ -z "$RAN" ] || end 0
    never_ran "the VM ended before it ran"
}
never_ran() { # WHY
    say "FAIL: $1"
    [ -z "$UNSEEN" ] || { say "or it ran while the API did not answer"; end 0; }
    end 1
}
while true; do
    # The VirtualMachine is started once. A person can still stop it, or
    # delete its machine, and KubeVirt then makes a second one: that is an end
    # too. An API that does not answer says nothing about the VM.
    if STRATEGY=$(k get vm "$VM" --ignore-not-found -o 'jsonpath={.spec.runStrategy}') \
            && STATE=$(k get vmi "$VM" --ignore-not-found -o 'jsonpath={.metadata.uid}/{.status.phase}'); then
        [ "$STRATEGY" = Once ] || ended "stopped or deleted by somebody"
        PHASE=${STATE#*/}
        if [ -n "$STATE" ]; then
            UID1=${UID1:-${STATE%%/*}}
            [ "${STATE%%/*}" = "$UID1" ] || ended "started again by somebody"
        elif [ -n "$UID1" ]; then
            ended gone
        fi
        case "$PHASE" in
            Running) [ -n "$RAN" ] || RAN=$SECONDS ;;
            Succeeded) RAN=${RAN:-$SECONDS}; ended "$PHASE" ;;  # maybe it ran between two looks
            Failed) ended "$PHASE" ;;
        esac
        UNSEEN=
        [ "$PHASE" = "$LAST" ] || say "VM: $PHASE, after $((SECONDS - START)) s"
        LAST=$PHASE
    else
        UNSEEN=yes
    fi
    if [ -z "$RAN" ] && [ $((SECONDS - START)) -ge "$START_TIMEOUT" ]; then
        never_ran "the VM does not run after $START_TIMEOUT s"
    elif [ -n "$RAN" ] && [ $((SECONDS - RAN)) -ge "$RUN_TIMEOUT" ]; then
        say "FAIL: the VM still runs after $RUN_TIMEOUT s"
        end 0
    fi
    sleep "${POLL:-5}" &    # in the background: a signal ends the wait
    SLEEP=$!
    wait "$SLEEP"
done
