#!/bin/bash
# bot-merge.sh TOLD VERDICT [cut|node-track|answers]
#
# Merges the release bot's pull request, when it still may, and writes the one
# comment that says why it waits for a human. TOLD is the decision of
# "release-planner.py bot-owned judge", from the job without the bot's key. It
# is not believed: "bot-owned confirm" looks at GitHub and at main again, right
# before the merge. GitHub merges only the commit that was judged, and only when
# main's required checks are green. With "cut" it is the release pull request, with
# "node-track" the one of a node patch, for which GH_TOKEN needs actions: read too, with
# "answers" the one with the maintainer's answers, and the planner's command is that
# one and not "bot-owned". No other pull request of the bot has a command here.
# The step's output "commit" is the merge that it made, or nothing.
# VERDICT, for track-issue.sh, is written when everything worked, or when a
# human must act; a verdict that is missing is red. Exit 1 when red.
#
# Runs in a checkout of main with its history, with GH_TOKEN (contents,
# pull-requests and checks: read), GITHUB_RUN_ATTEMPT, RUN_URL, and in BOT_TOKEN
# the release bot's token (contents and pull-requests: write), which only the merge
# and the comment use: a merge with the default token would start no build of main.
set -euo pipefail

TOLD="$(realpath "$1")"
VERDICT="$(realpath "$2")"
COMMAND="${3:-bot-owned}"
UPGRADE="$(dirname "$(readlink -f "$0")")"
cd "$(git rev-parse --show-toplevel)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# planner MODE TOLD ARG...: writes decision.json and verdict.json
planner() {
  local mode="$1" told="$2"
  shift 2
  rm -f "$WORK/decision.json" "$WORK/verdict.json"
  python3 "$UPGRADE/release-planner.py" "$COMMAND" "$mode" --told "$told" --facts "$WORK/facts" \
    --decision "$WORK/decision.json" --verdict "$WORK/verdict.json" "$@" |
    tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
}
field() { jq -j "$1" "$WORK/decision.json"; }
# Its answer can get lost after GitHub merged it.
merged() {
  [ "$(gh api "repos/{owner}/{repo}/pulls/${NUMBER}" --jq 'select(.merged) | .head.sha')" = \
    "$(field .head)" ]
}

mkdir "$WORK/facts"
# what could not be fetched is a reason of the planner
if [ "$COMMAND" = cut ]; then
  # with the bot's token, which only reads here: another one sees no draft release
  GH_TOKEN="${BOT_TOKEN:?}" bash "$UPGRADE/cut-facts.sh" "$WORK/facts" pull || true
elif [ "$COMMAND" = node-track ]; then
  own="${GH_TOKEN:?}"     # it reads the runs of the build, and the bot's token cannot
  READ_TOKEN="$own" GH_TOKEN="${BOT_TOKEN:?}" BOT_BRANCH=bot/node-track \
    bash "$UPGRADE/cut-facts.sh" "$WORK/facts" node pull build || true
elif [ "$COMMAND" = answers ]; then
  bash "$UPGRADE/answer-facts.sh" "$WORK/facts" pull || true
else
  bash "$UPGRADE/bot-owned-facts.sh" "$WORK/facts" || true
fi
status=0
planner confirm "$TOLD" --now "$(date -u +%FT%TZ)" --attempt "${GITHUB_RUN_ATTEMPT:?}" \
  --run-url "${RUN_URL:?}" || status=$?

NUMBER="$(field '.number // empty')"
if [ "$(field .merge)" = true ]; then
  field .message > "$WORK/message"
  if GH_TOKEN="${BOT_TOKEN:?}" gh pr merge "$NUMBER" --merge \
      --match-head-commit "$(field .head)" --subject "$(field .subject)" \
      --body-file "$WORK/message" > "$WORK/answer" 2>&1 || merged; then
    echo "Merged #${NUMBER}." | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
    COMMIT="$(gh api "repos/{owner}/{repo}/pulls/${NUMBER}" --jq .merge_commit_sha)"
    echo "commit=${COMMIT}" >> "${GITHUB_OUTPUT:-/dev/null}"
  else
    cat "$WORK/answer"
    mv "$WORK/decision.json" "$WORK/confirmed.json"
    planner refused "$WORK/confirmed.json" --answer "$WORK/answer" || status=$?
  fi
fi

if [ "$(field '.comment != null')" = true ]; then
  COMMENT="$(field '.comment.id // empty')"
  if [ -n "$COMMENT" ]; then
    set -- PATCH "repos/{owner}/{repo}/issues/comments/${COMMENT}"
  else
    set -- POST "repos/{owner}/{repo}/issues/${NUMBER}/comments"
  fi
  jq '{body: .comment.body}' "$WORK/decision.json" |
    GH_TOKEN="${BOT_TOKEN:?}" gh api -X "$1" "$2" --input - --silent
fi
mv "$WORK/verdict.json" "$VERDICT"
exit "$status"
