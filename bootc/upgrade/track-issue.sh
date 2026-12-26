#!/bin/bash
# Keeps the one ready-for-human issue of a track of the release automation:
#   track-issue.sh TRACK VERDICT...
# "release-planner.py issue" decides to open, update or close it from the
# verdict files; this script only lists the issues and applies the decision.
# It exits 0 on a red verdict too: the job that wrote it fails by itself.
#
# Environment: GH_TOKEN with issues: write, GH_REPO outside a checkout, and
# RUN_URL (by default the workflow run it runs in).
set -euo pipefail

TRACK="$1"
shift
RUN_URL="${RUN_URL:-${GITHUB_SERVER_URL}/${GITHUB_REPOSITORY}/actions/runs/${GITHUB_RUN_ID}}"
PLANNER="$(dirname "$(readlink -f "$0")")/release-planner.py"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# With --label and no --search gh lists the issues themselves; the search
# index lags, and a run could miss the issue the run before it opened.
gh issue list --label ready-for-human --state open --limit 1000 \
  --json number,title,body > "$WORK/issues.json"
python3 "$PLANNER" issue "$TRACK" "$@" --run-url "$RUN_URL" \
  < "$WORK/issues.json" > "$WORK/decision.json"
jq -j .body "$WORK/decision.json" > "$WORK/body.md"
jq -j .comment "$WORK/decision.json" > "$WORK/comment.md"
ACTION="$(jq -r .action "$WORK/decision.json")"
NUMBERS="$(jq -r '.numbers | join(" ")' "$WORK/decision.json")"
TITLE="$(jq -r .title "$WORK/decision.json")"
echo "Issue of the track ${TRACK}: ${ACTION} ${NUMBERS}"

case "$ACTION" in
  none) ;;
  open)
    gh issue create --label ready-for-human \
      --title "$TITLE" --body-file "$WORK/body.md"
    ;;
  update)
    gh issue edit "$NUMBERS" --body-file "$WORK/body.md" ${TITLE:+--title "$TITLE"}
    if [ -s "$WORK/comment.md" ]; then
      gh issue comment "$NUMBERS" --body-file "$WORK/comment.md"
    fi
    ;;
  close)
    for number in $NUMBERS; do
      gh issue comment "$number" --body-file "$WORK/comment.md"
      gh issue close "$number"
    done
    ;;
  *) echo "::error::unknown action '${ACTION}'"; exit 1 ;;
esac
