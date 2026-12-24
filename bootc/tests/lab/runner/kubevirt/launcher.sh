#!/bin/bash
# launcher.sh: what ARC starts as "the runner" for each job, on a lab that is
# a Kubernetes cluster (docs/lab-runner.md, "On Kubernetes"). It runs no job
# itself: it makes a disk from the template's snapshot and a VM on it
# (vm.yaml), gives the VM the one-job config, waits until the VM is off and
# deletes both. When the lab has golden disks (build-golden.sh), the VM gets its
# own copy of them as a second disk, whatever its job is: nothing here knows
# that. No job needs them, so when their copy does not come, the launcher makes
# another VM without them. The job reads why from the serial of a disk
# (lab-golden.sh).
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
# The same with golden disks. A VM takes about 11 s. One that comes all the same
# may be much slower, on a busy node or when KubeVirt's image is pulled first, and
# to give it up costs an install of 25 minutes. Every job waits this long for a
# snapshot that is no good.
GOLDEN_TIMEOUT="${GOLDEN_TIMEOUT:-180}"
# Until that VM is gone. It never ran and gets no time to shut down: more than
# this is a disk or a node that hangs, and a person must look. The log says so.
GONE_TIMEOUT="${GONE_TIMEOUT:-120}"
RUN_TIMEOUT="${RUN_TIMEOUT:-36000}"         # more than any job's timeout-minutes
MAX_DAYS=55     # GitHub refuses a runner 63 days after a newer one is out
# The uid: ARC starts a second pod under the same name when the first failed.
VM="$POD_NAME-${POD_UID:0:5}"

say() { echo "$(date -u +%FT%TZ) $*"; }
# Not --request-timeout: with it kubectl does not find the cluster of its pod.
k() { timeout 20 kubectl "$@"; }
drop() { k delete vm,pvc "$VM" ${COPY:+"$COPY"} --ignore-not-found --wait=false "$@"; }
# What is still there. To delete again what goes already changes nothing, names
# it, and needs no right to read disks.
remains() { drop -o name && k get vmi "$VM" --ignore-not-found -o name; }
pause() {
    sleep "${POLL:-5}" &    # in the background: a signal ends the wait
    SLEEP=$!
    wait "$SLEEP"
}
cleanup() {
    trap '' TERM INT
    [ -z "${SLEEP:-}" ] || kill "$SLEEP" 2>/dev/null
    for _ in 1 2 3; do
        drop && return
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

# The newest that is ready and stays: from another one, no disk ever comes. A job
# can do without: it then installs.
GOLDEN='' COPY='' NOTE=''
while read -r name ready; do
    [ -n "$name" ] || continue
    NOTE=golden-not-ready
    [ "$ready" = true ] && [[ "$name" > "$GOLDEN" ]] || continue
    DELETED=$(k get volumesnapshot "$name" -o 'jsonpath={.metadata.deletionTimestamp}' </dev/null) \
        && [ -z "$DELETED" ] && GOLDEN=$name
done < <(k get volumesnapshot -l app.kubernetes.io/name=k4all-lab-golden \
    -o 'jsonpath={range .items[*]}{.metadata.name} {.status.readyToUse}{"\n"}{end}')
[ -z "$GOLDEN" ] || COPY="$VM-golden" NOTE=''
say "golden disks: ${GOLDEN:-none}"
[ -z "$NOTE" ] || say "WARNING: the lab has golden disks, but none that is ready and stays"

create() {
    local rc
    RAN=
    UNSEEN=     # no answer since the last look at a VM that did not run yet
    LAST=
    UID1=
    { sed -e "${COPY:+#}/# golden$/d" -e "${NOTE:+#}/# golden-note$/d" "$VM_YAML"
      [ -z "$COPY" ] || { echo ---; cat "$GOLDEN_YAML"; }; } \
        | sed -e "s|@VM@|$VM|g" -e "s|@POD_NAME@|$POD_NAME|g" -e "s|@POD_UID@|$POD_UID|g" \
            -e "s|@TEMPLATE@|$TEMPLATE|g" -e "s|@GOLDEN@|$GOLDEN|g" -e "s|@NOTE@|$NOTE|g" | k create -f -
    rc=$?
    START=$SECONDS      # the API's time is not the VM's
    return "$rc"
}
# Only for a VM that never ran: two with the same config lose the job. And only
# when it is gone: a lab has no memory for two, and each job would leave disks.
# It waits for that as long as for a job. To fail sooner makes ARC try again, up
# to 5 times, each with more disks. This pod holds the lab's only place.
without_golden() { # WHY
    local since waited rest note=golden-no-copy
    say "WARNING: $1, with a copy of the golden disks $GOLDEN: another VM, without them"
    drop || { say "FAIL: could not delete the first VM"; end 1; }
    since=$SECONDS
    until rest=$(remains) && [ -z "$rest" ]; do
        waited=$((SECONDS - since)) rest=${rest//$'\n'/, }
        rest=${rest:-no answer about the first VM}
        if [ "$waited" -ge "$RUN_TIMEOUT" ]; then
            say "giving up: no second VM, after $RUN_TIMEOUT s still there: $rest"
            end 1
        elif [ "$waited" -ge "$GONE_TIMEOUT" ] && [ "$note" != golden-stuck ]; then
            say "FAIL: no second VM, and no other job, until these are gone (after $GONE_TIMEOUT s): $rest"
            note=golden-stuck
        fi
        pause
    done
    say "the first VM and its disks are gone, after $((SECONDS - since)) s"
    VM="$VM-b" COPY='' NOTE=$note
    create || { say "FAIL: could not create the VM"; end 1; }
}
if ! create; then
    [ -n "$COPY" ] || { say "FAIL: could not create the VM"; end 1; }
    without_golden "the cluster refused the VM"
fi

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
            Failed)
                [ -n "$COPY" ] && [ -z "$RAN$UNSEEN" ] || ended "$PHASE"
                without_golden "the VM failed before it ran"
                continue ;;
            # Its node does not report: it may run, with a job.
            Unknown) [ -z "$COPY" ] || RAN=${RAN:-$SECONDS} ;;
        esac
        UNSEEN=
        [ "$PHASE" = "$LAST" ] || say "VM: $PHASE, after $((SECONDS - START)) s"
        LAST=$PHASE
    else
        UNSEEN=yes
    fi
    # The class makes a disk only for a VM that waits for it, so there is no
    # sooner look at the copy. No answer: the VM may run by now.
    if [ -n "$COPY" ] && [ -z "$RAN$UNSEEN" ] && [ $((SECONDS - START)) -ge "$GOLDEN_TIMEOUT" ]; then
        without_golden "the VM does not run after $GOLDEN_TIMEOUT s"
    elif [ -z "$RAN" ] && [ $((SECONDS - START)) -ge "$START_TIMEOUT" ]; then
        never_ran "the VM does not run after $START_TIMEOUT s"
    elif [ -n "$RAN" ] && [ $((SECONDS - RAN)) -ge "$RUN_TIMEOUT" ]; then
        say "FAIL: the VM still runs after $RUN_TIMEOUT s"
        end 0
    fi
    pause
done
