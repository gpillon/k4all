#!/bin/bash
# refresh-golden.sh: keeps the golden disks of a lab on Kubernetes at the releases
# that the next tests start from (docs/lab-runner.md, "Golden disks"). The CronJob of
# golden-refresh.yaml runs it once a day: after a promotion the upgrade graph of
# the Latest release is another one, and names other releases.
#
# The lab does this by itself, and GitHub knows nothing of it: no job, no
# credential, and nothing here can hold a release. When it fails, the next test
# installs its cluster, and takes longer.
#
# It builds only while the lab is idle: no VM, no job, and not paused. A job that
# comes during a build goes first: the build is stopped, its VM and disks go, and
# it starts again when the lab is idle. The golden disks that are there stay until
# the new ones are ready (build-golden.sh).
#
# The sets: the newest release with an image that the graph of Latest has, and its
# minFrom, each with the size and the workloads of the lab test of a candidate
# (TESTS in bootc/upgrade/release_planner/lab_gate.py), and each once with Calico and
# once with Cilium. First come those with Calico, which every release needs, and then,
# in a build of its own that copies them, those with Cilium: so a job that stops the
# second build does not take the disks of the first one.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GRAPH="${GRAPH:-https://github.com/gpillon/k4all/releases/latest/download/upgrade-graph.json}"
KINDS="${KINDS:-lab-3node/ceph-vm lab-3node/ceph-vm-cilium}"
WAIT="${WAIT:-39600}"           # seconds for all of it, less than the CronJob's
POLL="${POLL:-10}"
GOLDEN=k4all-lab-golden

k() { timeout 20 kubectl --namespace "${LAB_NAMESPACE:-k4all-lab}" "$@"; }
say() { echo "$(date -u +%FT%TZ) $*"; }

# pods: ARC's pods, one for each job. idle, and so a build, needs an answer that there
# is none; a build ends only for one that is there.
pods() { k get pod -l actions-ephemeral-runner=True -o name; }
idle() {
    local jobs vms places
    jobs=$(pods) && [ -z "$jobs" ] && vms=$(k get vm,vmi -o name) && [ -z "$vms" ] || return 1
    # 0 is a pause: its owner needs the machine
    places=$(k get autoscalingrunnerset -o 'jsonpath={.items[*].spec.maxRunners}') || return 1
    [ -n "$places" ] && [ "$places" != 0 ]
}

RELEASES=$(curl -fsSL --retry 5 "$GRAPH" | jq -r '
    def numbers: ltrimstr("v") | split(".") | map(tonumber);
    [.releases[] | select((.blocked | not) and (.version | test("^v\\d+\\.\\d+\\.\\d+$")))]
    | max_by(.version | numbers) | [.version, .minFrom]
    | map(select(. != null and test("^v\\d+\\.\\d+\\.\\d+$"))) | unique | join(" ")')
[ -n "$RELEASES" ] || { say "FAIL: no release in $GRAPH"; exit 1; }
sets_of() { for RELEASE in $RELEASES; do echo "$RELEASE/$1"; done; }     # KIND

# has SET: of the newest snapshot that is ready, because the launcher gives that one to a
# job. HAS: all of its sets.
look() {
    HAS=$(k get volumesnapshot -l "app.kubernetes.io/name=$GOLDEN" -o json | jq -r '
        [.items[] | select(.status.readyToUse and (.metadata.deletionTimestamp | not))]
        | max_by(.metadata.name).metadata.annotations["k4all.magesgate.com/lab-golden-sets"] // ""')
}
has() { [[ " $HAS " = *" $1 "* ]]; }

# build SET...: once the lab is idle, and again when a job came between. Ends this script
# when it fails, or when the lab was never idle for long enough.
BUILD=
trap '[ -z "$BUILD" ] || kill "$BUILD" 2>/dev/null; wait; exit 143' TERM INT
build() {
    local stopped rc
    while [ "$SECONDS" -lt "$WAIT" ]; do
        if ! idle; then
            sleep "$POLL" & wait $!
            continue
        fi
        TIMEOUT=$((WAIT - SECONDS)) "$HERE/build-golden.sh" "$@" &
        BUILD=$! stopped=
        while kill -0 "$BUILD" 2>/dev/null; do
            # Without its VM the build only waits for the snapshot, and is in nobody's way.
            if [ -z "$stopped" ] && [ -n "$(pods)" ] && [ -n "$(k get vm -l app.kubernetes.io/name=k4all-lab-template -o name)" ]; then
                say "a job came: it goes first"
                stopped=yes
                kill "$BUILD" 2>/dev/null || true
            fi
            sleep "$POLL" & wait $!
        done
        rc=0
        wait "$BUILD" || rc=$?
        BUILD=
        [ -n "$stopped" ] || [ "$rc" = 0 ] || exit "$rc"
        [ -n "$stopped" ] || return 0
    done
    say "the lab was not idle for long enough: again tomorrow"
    exit 0
}

DONE=""
for KIND in $KINDS; do
    look
    DONE+=" $KIND" MISSING=() NAMES=()
    for EACH in $KINDS; do
        for SET in $(sets_of "$EACH"); do
            # What is not made yet and comes later is not named: build-golden.sh would make it.
            if has "$SET" || [[ "$DONE " = *" $EACH "* ]]; then NAMES+=("$SET"); fi
            has "$SET" || [ "$EACH" != "$KIND" ] || MISSING+=("$SET")
        done
    done
    if [ ${#MISSING[@]} = 0 ]; then
        say "there already: $(sets_of "$KIND" | paste -sd ' ')"
        continue
    fi
    say "missing: ${MISSING[*]}; there: ${HAS:-none that is known}"
    build "${NAMES[@]}"
done
say "the golden disks are the ones that the next tests need"
