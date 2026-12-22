#!/bin/bash
# The runner calls it after the last step of a job
# (ACTIONS_RUNNER_HOOK_JOB_COMPLETED): run-one-job.sh waits for it.
touch "${LAB_STATE:-/var/lib/k4all-lab}/job-done"
