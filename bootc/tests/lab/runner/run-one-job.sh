#!/bin/bash
# run-one-job.sh: the runner's service (k4all-lab-runner.service, as the
# runner's user). Waits until the VM is registered (register.sh), takes one
# job and ends; the service then powers the VM off, and the lab resets it
# from its template (reset-loop.sh). A VM that was not reset takes no job.
#
# In jit mode nobody registers the VM: its one-job config is on a disk that
# the launcher attached (kubevirt/launcher.sh), mounted at LAB_JIT. A job
# waits for such a VM already. One that finds no config or gets no job is
# broken, and ends: it holds the lab's only place.
set -euo pipefail
LAB_ETC="${LAB_ETC:-/etc/k4all-lab}"
LAB_STATE="${LAB_STATE:-/var/lib/k4all-lab}"
RUNNER_DIR="${RUNNER_DIR:-/opt/actions-runner}"
LAB_JIT="${LAB_JIT:-/run/k4all-lab-jit}"

mode() { grep -qE "^LAB_REGISTRATION=[\"']?$1" "$LAB_ETC/settings.env"; }

if [ -e "$LAB_STATE/used" ]; then
    echo "this VM was not reset from its template since it last ran: no job" >&2
    exit 1
fi
READY="$RUNNER_DIR/.runner"
if mode jit; then READY="$LAB_JIT/jitToken"; fi
until [ -e "$READY" ]; do
    if mode jit && [ "$SECONDS" -ge "${JIT_TIMEOUT:-300}" ]; then
        echo "no config for a job on the attached disk" >&2
        exit 1
    fi
    sleep "${POLL:-2}"
done
touch "$LAB_STATE/used"
sync "$LAB_STATE/used"

cd "$RUNNER_DIR"
if mode jit; then
    # The runner takes it from the environment; no command line has it.
    ACTIONS_RUNNER_INPUT_JITCONFIG=$(cat "$READY")
    export ACTIONS_RUNNER_INPUT_JITCONFIG
    END=$((SECONDS + ${IDLE_TIMEOUT:-900}))
    # $$ is the runner after the exec below. job-started.sh leaves the mark.
    while [ -e /proc/$$/exe ] && [ ! -e "$LAB_STATE/job-started" ]; do
        if [ "$SECONDS" -ge "$END" ]; then
            echo "no job for ${IDLE_TIMEOUT:-900} s: this VM goes off" >&2
            kill -KILL $$
            break
        fi
        sleep "${POLL:-2}"
    done &
fi
if ! mode persistent; then
    exec ./run.sh       # --ephemeral or JIT: GitHub gives it one job and it ends
fi
# A persistent runner would go on with the next job. Stop it after the first,
# once its worker has reported the result. GitHub can still hand it a job in
# between, and that job fails: the known cost of this mode.
set -m      # else bash starts it with SIGINT ignored
./run.sh &
PID=$!
while [ ! -e "$LAB_STATE/job-done" ] && kill -0 "$PID" 2>/dev/null; do sleep "${POLL:-2}"; done
while pgrep -f "$RUNNER_DIR/bin/Runner.Worker" >/dev/null; do sleep "${POLL:-2}"; done
pkill -INT -f "$RUNNER_DIR/bin/Runner.Listener" || true
wait "$PID" || true
