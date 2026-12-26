#!/bin/bash
# answer-pull-request.sh
#
# Writes the maintainer's answers into bootc/upgrade/holds.yaml, in the one pull request of
# the release bot for them (k4all#396), or closes it when no answer is left. "release-planner.py
# answers" decides, from the issues as they are on GitHub now; no other job tells this one
# anything. It never merges (bot-merge.sh does, after the checks). Outputs of the step:
#   head     the commit that it pushed, or nothing
#   branch   its branch
#   answers  the numbers of the issues that are in it
#   verdict  why it is red, for report-run.sh
# No push goes over a commit that this run did not see: --force-with-lease names the one that
# the branch has, or none for a branch that is not there. Exit 1 after all the work when a
# stranger opened a pull request from a branch of the bot: that stops no answer.
#
# Runs in a checkout of main as it is now, whose origin accepts pushes of the release bot,
# with its token as BOT_TOKEN, and with GH_TOKEN (contents, issues and pull-requests: read),
# GITHUB_REPOSITORY_OWNER and GITHUB_RUN_ATTEMPT.
set -euo pipefail

UPGRADE="$(dirname "$(readlink -f "$0")")"
cd "$(git rev-parse --show-toplevel)"
WORK="$(mktemp -d)"
at_the_end() {
  if [ -e "$WORK/verdict.json" ]; then
    echo "verdict=$(jq -c '{red}' "$WORK/verdict.json")" >> "${GITHUB_OUTPUT:-/dev/null}"
  fi
  rm -rf "$WORK"
}
trap at_the_end EXIT
# shellcheck source=bootc/upgrade/bot-lib.sh
. "$UPGRADE/bot-lib.sh"

HOLDS=bootc/upgrade/holds.yaml
planner() { python3 "$UPGRADE/release-planner.py" answers "$@" --verdict "$WORK/verdict.json"; }

# what could not be fetched is a reason of the planner
bash "$UPGRADE/answer-facts.sh" "$WORK/facts" || true
planner plan --facts "$WORK/facts" --output "$WORK/plan" --attempt "${GITHUB_RUN_ATTEMPT:?}" |
  tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
if [ "$(jq '.write or .close' "$WORK/plan/decision.json")" != true ]; then exit 0; fi

# From here on with the bot's token: it is the bot that writes.
export GH_TOKEN="${BOT_TOKEN:?}"
bot_branches "$ANSWER_BRANCHES"
planner pull-request --plan "$WORK/plan" --github "$WORK" > "$WORK/action.json"
field() { jq -r ".$1 // empty" "$WORK/action.json"; }
ACTION="$(field action)" NUMBER="$(field number)" HEAD="$(field head)" BRANCH="$(field branch)"
jq -r '.say[] | "- " + .' "$WORK/action.json" | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
finish() { exit "$(jq 'if .red == [] then 0 else 1 end' "$WORK/action.json")"; }

commit_answers() {
  git switch --quiet --detach
  cp "$WORK/plan/files/$HOLDS" "$HOLDS"
  jq -j '"\(.title)\n\nWritten by the release bot from the issues (k4all#396).\n"' \
    "$WORK/action.json" > "$WORK/message"
  signed_commit "$HOLDS"
}

case "$ACTION" in
  none | leave) finish ;;
  create)
    commit_answers
    # A branch left by a pull request that was closed is replaced.
    git push --quiet --force-with-lease="refs/heads/${BRANCH}:${HEAD}" origin \
      "HEAD:refs/heads/${BRANCH}"
    NUMBER="$(jq '{title, body, head: .branch, base: "main"}' "$WORK/action.json" |
      gh api -X POST "repos/{owner}/{repo}/pulls" --input - --jq .number)"
    ;;
  update)
    commit_answers
    if [ "$(field stopAutoMerge)" = true ]; then gh pr merge "$NUMBER" --disable-auto; fi
    git push --quiet --force-with-lease="refs/heads/${BRANCH}:${HEAD}" origin \
      "HEAD:refs/heads/${BRANCH}"
    jq '{title, body}' "$WORK/action.json" |
      gh api -X PATCH "repos/{owner}/{repo}/pulls/${NUMBER}" --input - --silent
    ;;
  close)
    gh api -X PATCH "repos/{owner}/{repo}/pulls/${NUMBER}" -f state=closed --silent
    git push --quiet --force-with-lease="refs/heads/${BRANCH}:${HEAD}" origin \
      ":refs/heads/${BRANCH}"
    echo "Closed #${NUMBER}: no answer is left to write." |
      tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
    finish
    ;;
  *) echo "::error::unknown action '${ACTION}'"; exit 1 ;;
esac
echo "Pull request: #${NUMBER} (${ACTION})" | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
{
  echo "head=$(git rev-parse HEAD)"
  echo "branch=${BRANCH}"
  echo "answers=$(jq -r '.answers | map(tostring) | join(",")' "$WORK/plan/decision.json")"
} >> "${GITHUB_OUTPUT:-/dev/null}"
finish
