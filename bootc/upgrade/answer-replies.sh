#!/bin/bash
# answer-replies.sh
#
# Tells who answered what became of it, and closes the issue: once main has the hold, or when
# the answer cannot be written. "release-planner.py answers replies" says which, and what.
# An issue of anybody whose answers do not count gets nothing.
#
# Runs in a checkout, with GH_TOKEN (contents and pull-requests: read, issues: write),
# GITHUB_REPOSITORY_OWNER and GITHUB_RUN_ATTEMPT.
set -euo pipefail

UPGRADE="$(dirname "$(readlink -f "$0")")"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# what could not be fetched is a reason of the planner
bash "$UPGRADE/answer-facts.sh" "$WORK/facts" || true
python3 "$UPGRADE/release-planner.py" answers replies --facts "$WORK/facts" \
  --attempt "${GITHUB_RUN_ATTEMPT:?}" > "$WORK/replies.json"
count="$(jq length "$WORK/replies.json")"
for ((at = 0; at < count; at++)); do
  number="$(jq --argjson at "$at" '.[$at].number' "$WORK/replies.json")"
  jq --argjson at "$at" '.[$at] | {body}' "$WORK/replies.json" |
    gh api -X POST "repos/{owner}/{repo}/issues/${number}/comments" --input - --silent
  jq --argjson at "$at" '.[$at] | {state: "closed", state_reason: .reason}' "$WORK/replies.json" |
    gh api -X PATCH "repos/{owner}/{repo}/issues/${number}" --input - --silent
  echo "Answered #${number}." | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
done
