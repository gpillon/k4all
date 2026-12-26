#!/bin/bash
# The runner calls it after the last step of a job
# (ACTIONS_RUNNER_HOOK_JOB_COMPLETED): run-one-job.sh waits for it.
#
# The runner empties RUNNER_TEMP after this script. A lab whose template has the
# directory "red" here keeps the nodes' disks and the results of a run that was
# not green, to look into them (docs/lab-runner.md, "Keep a red run").
STATE="${LAB_STATE:-/var/lib/k4all-lab}"
if [ -n "${RUNNER_TEMP:-}" ] && [ -d "$STATE/red" ] && [ -d "$RUNNER_TEMP/work" ] \
        && [ "$(jq '.passed == true' "$RUNNER_TEMP/out/result.json" 2>/dev/null)" != true ]; then
    mv -T "$RUNNER_TEMP/work" "$STATE/red/work" || echo "the disks of this red run are not kept"
    mv -T "$RUNNER_TEMP/out" "$STATE/red/out" || true
fi
touch "$STATE/job-done"
