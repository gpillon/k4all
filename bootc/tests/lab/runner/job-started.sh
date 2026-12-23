#!/bin/bash
# The runner calls it before the first step of a job
# (ACTIONS_RUNNER_HOOK_JOB_STARTED). Only runs that someone with write access,
# or the clock, started may use the lab: a pull request can bring its own
# workflow file and name our label in it.
#
# A refusal ends the machine. A hook that fails only marks the job as failed:
# the runner goes on, and runs the steps that have `if: always()`. So for a
# refused job this script never returns.
case "${GITHUB_EVENT_NAME:-}" in
    workflow_dispatch|schedule)
        touch "${LAB_STATE:-/var/lib/k4all-lab}/job-started"
        exit 0 ;;
esac
echo "this lab runner takes no job of the event '${GITHUB_EVENT_NAME:-}': the machine goes off"
"${0%/*}/end-machine.sh" || true
while true; do sleep 60 || true; done
