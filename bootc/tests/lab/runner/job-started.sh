#!/bin/bash
# The runner calls it before the first step of a job
# (ACTIONS_RUNNER_HOOK_JOB_STARTED); a failure ends the job there. Only runs
# that someone with write access, or the clock, started may use the lab: a
# pull request can bring its own workflow file and name our label in it.
case "${GITHUB_EVENT_NAME:-}" in
    workflow_dispatch|schedule) ;;
    *) echo "this lab runner takes no job of the event '${GITHUB_EVENT_NAME:-}'"; exit 1 ;;
esac
