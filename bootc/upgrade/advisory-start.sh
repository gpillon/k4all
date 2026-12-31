#!/bin/bash
# advisory-start.sh KIND
#
# Starts node-track.yaml on main for the critical security advisories of the watch, when
# "release-planner.py critical-advisories decide" says so. KIND: start, or say, which starts
# nothing. TOLD in the environment is what advisory-repairs.sh wrote, one line of JSON.
#
# The name of the run remembers for which advisories it was started. So this ends well only when
# that run is in GitHub's list, and the next look sees it there. A run that is not seen in time is
# an error, and the next look says whether it is there.
#
# Runs in a checkout of main with its tags, with GH_TOKEN (contents and pull-requests: read, and
# actions: write, to start a run). For the tests: SEEN_WAIT and SEEN_LIMIT, the seconds between two
# looks and until the last one (default 5 and 180).
set -euo pipefail

KIND="$1"
UPGRADE="$(dirname "$(readlink -f "$0")")"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
case "$KIND" in
  start | say) ;;
  *) echo "advisory-start: the kind '$KIND' is neither start nor say" >&2; exit 1 ;;
esac

# The runs on main, the newest first. A fork's branch can be named main too.
runs() {
  gh api --paginate "repos/{owner}/{repo}/actions/workflows/node-track.yaml/runs?branch=main&per_page=100" |
    jq -s '[.[].workflow_runs[] | select(.head_repository.full_name == .repository.full_name)
            | {title: .display_title, event, status, conclusion, created: .created_at, url: .html_url}]'
}

printf '%s' "${TOLD:?}" > "$WORK/told.json"
runs > "$WORK/runs.json"
gh api --paginate "repos/{owner}/{repo}/pulls?state=open&base=main&per_page=100" |
  jq -s '[.[][] | {number, author: .user.login, headRef: .head.ref,
                   sameRepo: (.head.repo.full_name == .base.repo.full_name)}]' > "$WORK/pulls.json"
gh api "repos/{owner}/{repo}/releases/latest" | jq -e .tag_name > "$WORK/latest.json"
git tag --list 'v*' | jq -R . | jq -s . > "$WORK/tags.json"

python3 "$UPGRADE/release-planner.py" critical-advisories decide --told "$WORK/told.json" \
  --facts "$WORK" --today "$(date -u +%F)" --output "$WORK/decision.json" > "$WORK/said"
if [ "$KIND" = say ]; then
  { echo "**Not on main:** this run starts nothing."; echo; } | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
fi
tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}" < "$WORK/said"
if [ "$KIND" = say ] || [ "$(jq -r .action "$WORK/decision.json")" != start ]; then exit 0; fi

NAME="$(jq -r .name "$WORK/decision.json")"
BEFORE="$(jq --arg name "$NAME" '[.[] | select(.title == $name)] | length' "$WORK/runs.json")"
jq '{dry_run: "false", advisories}' "$WORK/decision.json" |
  gh workflow run node-track.yaml --ref main --json
END=$((SECONDS + ${SEEN_LIMIT:-180}))
until runs > "$WORK/runs.json" &&
    [ "$(jq --arg name "$NAME" '[.[] | select(.title == $name)] | length' "$WORK/runs.json")" -gt "$BEFORE" ]; do
  if [ "$SECONDS" -ge "$END" ]; then
    echo "::error::the run \"${NAME}\" is not in the list of node-track.yaml after ${SEEN_LIMIT:-180} seconds"
    exit 1
  fi
  sleep "${SEEN_WAIT:-5}"
done
echo "Started: ${NAME}." | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
