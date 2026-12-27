#!/bin/bash
# lab-start.sh KIND [OUTPUT]
#
# Starts lab.yaml on main for the candidate, when "release-planner.py lab-due"
# says so. KIND: start, or dry-run, which says what would start and starts
# nothing. The file OUTPUT gets run=ID of a run that was started: lab-wait.sh waits for it.
#
# GitHub shows a new run in its list only after a moment. This waits until it is
# there: the next start looks at that list and must not start a second one. A run
# that is not seen in time is an error.
#
# Needs what promote-facts.sh needs, and to start a run a GH_TOKEN with
# actions: write. Environment: GITHUB_REPOSITORY (default gpillon/k4all). For the
# tests: K4ALL_REPO, the tree with releases.yaml (default: this one), SEEN_WAIT
# and SEEN_LIMIT, the seconds between two looks and until the last one (default 5
# and 180).
set -euo pipefail

KIND="$1" OUTPUT="${2:-}"
REPOSITORY="${GITHUB_REPOSITORY:-gpillon/k4all}"
UPGRADE="$(dirname "$(readlink -f "$0")")"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

case "$KIND" in
  start | dry-run) ;;
  *)
    echo "lab-start: the kind '$KIND' is neither start nor dry-run" >&2
    exit 1
    ;;
esac

bash "$UPGRADE/promote-facts.sh" "$WORK/facts" ||
  echo "lab-start: a fact is missing" >&2       # the planner says when it needs it
status=0
python3 "$UPGRADE/release-planner.py" lab-due --facts "$WORK/facts" \
  ${K4ALL_REPO:+--repo "$K4ALL_REPO"} --output "$WORK/decision.json" || status=$?
case "$status" in
  0) ;;
  3) exit 0 ;;   # nothing to start
  *) exit "$status" ;;
esac
if [ "$KIND" = dry-run ]; then
  echo "**Dry run:** nothing was started. The inputs of lab.yaml would be:"
  jq .inputs "$WORK/decision.json"
  exit 0
fi

jq .inputs "$WORK/decision.json" |
  gh workflow run lab.yaml --repo "$REPOSITORY" --ref main --json

END=$((SECONDS + ${SEEN_LIMIT:-180}))
while :; do
  sleep "${SEEN_WAIT:-5}"
  seen="$(gh api "repos/$REPOSITORY/actions/workflows/lab.yaml/runs?branch=main&event=workflow_dispatch&per_page=20" |
    jq -r --slurpfile decision "$WORK/decision.json" '$decision[0] as $this |
      first(.workflow_runs[] | select(.display_title == $this.title and
        (.id | IN($this.runs[]) | not))) | "\(.id) \(.html_url)"')" || seen=""
  if [ -n "$seen" ]; then break; fi
  if [ "$SECONDS" -ge "$END" ]; then
    echo "lab-start: GitHub does not list the run that was started. Look at the runs of lab.yaml" >&2
    exit 1
  fi
done
echo "Started: ${seen#* }"
[ -z "$OUTPUT" ] || echo "run=${seen%% *}" >>"$OUTPUT"
