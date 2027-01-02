#!/bin/bash
# Opens, updates or closes the one bump pull request of the cluster track:
#   bot-pull-request.sh BUMP_DIR VERDICT
#   bot-pull-request.sh BUMP_DIR dry-run    only says what it would do
# BUMP_DIR has what "release-planner.py cluster-bump decide" wrote.
# "release-planner.py bot-pull-request" decides; this script only fetches what
# GitHub has of the bot's branches and applies the decision. No push goes over a
# commit that this run did not see: push of bot-lib.sh.
# TAKE_NOW, the input take_now of the workflow, names the components that a person asked for.
# Then it is about another pull request, from the branch bot/take-now
# (release_planner/take_now.py), and the one of the track stays as it is.
# It never tags, and never merges (bot-merge.sh does). When a person turned
# GitHub's auto-merge on, an update turns it off first: that yes was for the
# lines before it.
# VERDICT is written when everything worked, or when a human must act; a
# verdict that is missing is red. The commit that it pushed is the step's output
# "head", when everything worked: the next jobs wait for the checks of that one.
# Exit 1 when red, after all the work that nobody has to act for first.
#
# Runs in a checkout of main whose origin accepts pushes of the release bot,
# with its token as GH_TOKEN: with the default token of the workflow the
# checks of the pull request would not start. A dry run only reads, with any token.
set -euo pipefail

BUMP="$(cd "$1" && pwd)"
VERDICT="$(realpath "$2")"
UPGRADE="$(dirname "$(readlink -f "$0")")"
cd "$(git rev-parse --show-toplevel)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
# shellcheck source=bootc/upgrade/bot-lib.sh
. "$UPGRADE/bot-lib.sh"

decide() {
  python3 "$UPGRADE/release-planner.py" bot-pull-request --bump "$BUMP/bump.json" \
    --github "$WORK" --take-now "$TAKE_NOW" "$@"
}
field() { jq -r ".$1 // empty" "$WORK/decision.json"; }

TAKE_NOW="${TAKE_NOW:-}"
if [ -n "$TAKE_NOW" ]; then bot_branches "$TAKE_NOW_BRANCHES"; else bot_branches "$CLUSTER_BRANCHES"; fi
status=0
if [ "$2" = dry-run ]; then
  decide --dry-run | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}" || status=$?
  exit "$status"
fi
decide --verdict "$WORK/verdict.json" > "$WORK/decision.json" || status=$?
if [ ! -s "$WORK/decision.json" ]; then
  if [ -s "$WORK/verdict.json" ]; then mv "$WORK/verdict.json" "$VERDICT"; fi
  exit 1
fi
ACTION="$(field action)" NUMBER="$(field number)" HEAD="$(field head)" BRANCH="$(field branch)"
PUSHED=""
echo "Pull request of the cluster track: ${ACTION} ${NUMBER}"

# write_fragment NUMBER; FRAGMENT is its path
write_fragment() {
  FRAGMENT="bootc/upgrade/changes/$1.yaml"
  mkdir -p "$(dirname "$FRAGMENT")"
  jq -j .fragment "$WORK/decision.json" > "$FRAGMENT"
}

commit_bump() {
  local manifest=bootc/overlay/usr/local/share/k4all-release.yaml
  git switch --quiet --detach
  # The planner makes the manifest again from the moves. The one in BUMP_DIR is
  # only compared with it: the job that made it runs other people's code.
  if ! python3 "$UPGRADE/release-planner.py" cluster-bump apply --bump "$BUMP" \
      --take-now "$TAKE_NOW" --repo . --verdict "$WORK/apply.json"; then
    if [ -f "$WORK/apply.json" ]; then mv "$WORK/apply.json" "$VERDICT"; fi
    exit 1
  fi
  jq -j '"\(.title)\n\nMade by the cluster track of the release automation (k4all#230).\n"' \
    "$BUMP/bump.json" > "$WORK/message"
  if [ -n "$NUMBER" ]; then
    write_fragment "$NUMBER"
    signed_commit "$manifest" "$FRAGMENT"
  else
    signed_commit "$manifest"
  fi
}

case "$ACTION" in
  none | leave) ;;
  create)
    commit_bump
    # A branch left by a pull request that was closed is replaced.
    push "$BRANCH" "$HEAD" HEAD
    HEAD="$(git rev-parse HEAD)"
    NUMBER="$(jq --arg branch "$BRANCH" '{title, body, head: $branch, base: "main"}' \
        "$BUMP/bump.json" | gh api -X POST "repos/{owner}/{repo}/pulls" --input - --jq .number)"
    # The fragment is named after the number, which only exists now.
    write_fragment "$NUMBER"
    printf 'chore(pins): change fragment of #%s\n' "$NUMBER" > "$WORK/message"
    signed_commit "$FRAGMENT"
    push "$BRANCH" "$HEAD" HEAD
    PUSHED="$(git rev-parse HEAD)"
    ;;
  update)
    commit_bump
    if [ "$(field stopAutoMerge)" = true ]; then gh pr merge "$NUMBER" --disable-auto; fi
    push "$BRANCH" "$HEAD" HEAD
    jq '{title, body}' "$BUMP/bump.json" |
      gh api -X PATCH "repos/{owner}/{repo}/pulls/${NUMBER}" --input - --silent
    PUSHED="$(git rev-parse HEAD)"
    ;;
  close)
    # First, because it is refused when somebody pushed: his pull request then stays open.
    push "$BRANCH" "$HEAD" ""
    gh api -X POST "repos/{owner}/{repo}/issues/${NUMBER}/comments" --silent \
      -f body="$(field comment)"
    gh api -X PATCH "repos/{owner}/{repo}/pulls/${NUMBER}" -f state=closed --silent
    ;;
  *) echo "::error::unknown action '${ACTION}'"; exit 1 ;;
esac
if [ -n "$NUMBER" ]; then
  echo "Pull request: #${NUMBER} (${ACTION})" >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
fi
jq -r '.sections[].lines[]' "$WORK/verdict.json" | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
echo "head=${PUSHED}" >> "${GITHUB_OUTPUT:-/dev/null}"
mv "$WORK/verdict.json" "$VERDICT"
exit "$status"
