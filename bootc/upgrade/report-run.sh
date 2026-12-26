#!/bin/bash
# report-run.sh TRACK SWITCH
#
# The last job of "Ready updates" and "Update answers" (k4all#396): keeps the one
# ready-for-human issue of that workflow (track-issue.sh). Red opens or updates it, green
# closes it. It does nothing while SWITCH, in bootc/upgrade/bump-policy.yaml of main now, is off.
#
# NEEDS is toJSON(needs) of the job: the result of each job before it, and its output "verdict"
# (release_planner/verdict.py) with the reasons when it has one. A reason counts whatever the
# result is, and a job that is red without a reason is told too. An output and not an artifact: no other job of the run can replace it.
# With WAITS=true an answer is not on main yet, because its tests run for example: that is not
# red, and not green either, so the issue stays as it is.
#
# Runs in a checkout of main as it is now, with GH_TOKEN (issues: write).
set -euo pipefail

TRACK="$1" SWITCH="$2"
UPGRADE="$(dirname "$(readlink -f "$0")")"
VERDICT="$(mktemp)"
trap 'rm -f "$VERDICT"' EXIT

ON="$(python3 "$UPGRADE/release-planner.py" switch "$SWITCH")"      # red when nobody can read it
if [ "$ON" != true ]; then
  echo "No issue is touched: ${SWITCH} is off." | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
  exit 0
fi
jq --arg track "$TRACK" '{$track, red: [to_entries[]
  | .key as $job | .value.result as $result
  | [.value.outputs.verdict | strings | fromjson? | objects | .red | arrays | .[] | strings] as $red
  | if $red == [] and ($result | IN("success", "skipped") | not)
    then "the job `\($job)` ended with `\($result)` and left no reason: the run has more"
    else $red[] end]}' \
  <<< "${NEEDS:?}" > "$VERDICT"
if [ "${WAITS:-}" = true ] && [ "$(jq '.red | length' "$VERDICT")" = 0 ]; then
  echo "The issue stays as it is: an answer waits." | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
  exit 0
fi
bash "$UPGRADE/track-issue.sh" "$TRACK" "$VERDICT"
