#!/bin/bash
# run-one-job.sh: the runner's service (k4all-lab-runner.service, as the
# runner's user). Waits until the VM is registered (register.sh), takes one
# job and ends; the service then powers the VM off, and the lab resets it
# from its template (reset-loop.sh). A VM that was not reset takes no job.
set -euo pipefail
LAB_ETC="${LAB_ETC:-/etc/k4all-lab}"
LAB_STATE="${LAB_STATE:-/var/lib/k4all-lab}"
RUNNER_DIR="${RUNNER_DIR:-/opt/actions-runner}"

if [ -e "$LAB_STATE/used" ]; then
    echo "this VM was not reset from its template since it last ran: no job" >&2
    exit 1
fi
until [ -e "$RUNNER_DIR/.runner" ]; do sleep "${POLL:-2}"; done
touch "$LAB_STATE/used"
sync "$LAB_STATE/used"

cd "$RUNNER_DIR"
if ! grep -q '^LAB_REGISTRATION=persistent' "$LAB_ETC/settings.env"; then
    exec ./run.sh       # --ephemeral: GitHub gives it one job and it ends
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
