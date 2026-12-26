#!/bin/bash
# cut-release.sh TOLD VERDICT
#
# Merges the release pull request of the release bot, and tags the merge as a cluster
# patch. TOLD is the decision of "release-planner.py cut judge", or, when main has the
# files already, of "cut plan": then there is nothing to merge, and it names the commit.
# Both are from a job without the bot's key and are not believed: "cut confirm" asks
# again before the merge (bot-merge.sh), and "cut tag" before the tag, on main as it is
# after the merge. GitHub makes the tag, and only when there is none with that name, so
# two runs never make two. A run that stops between the two steps leaves main with the
# entry and the notes, and is red: the next one only tags. So is one in which a person
# merged the pull request, at whatever moment of it.
# VERDICT, for track-issue.sh, is written when everything worked, or when a human must
# act; a verdict that is missing is red. Exit 1 when red. To do nothing for a reason that
# needs nobody, a hold or a release of a person, is not red.
#
# Runs in a checkout of main with its history and tags, with GH_TOKEN (contents,
# pull-requests and checks: read), GITHUB_REPOSITORY, GITHUB_REPOSITORY_OWNER,
# GITHUB_RUN_ATTEMPT, RUN_URL, and in BOT_TOKEN the release bot's token (contents and
# pull-requests: write): a tag of the default token would start no build.
set -euo pipefail

TOLD="$(realpath "$1")"
VERDICT="$(realpath "$2")"
UPGRADE="$(dirname "$(readlink -f "$0")")"
cd "$(git rev-parse --show-toplevel)"
WORK="$(mktemp -d)"
# without a merge there is no such work tree
trap 'git worktree remove --force "$WORK/main" 2> /dev/null || true; rm -rf "$WORK"' EXIT

planner() {
  python3 "$UPGRADE/release-planner.py" cut "$@" | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
}
field() { jq -j ".$1" "$WORK/decision.json"; }
bot() { GH_TOKEN="${BOT_TOKEN:?}" gh api "$@"; }

# The verdicts of the steps that ran, as one.
finish() {
  jq -s '{track: .[0].track, red: (map(.red) | add), person: (map(.person) | add),
          sections: (map(.sections) | add)}' "$WORK"/verdict-*.json > "$VERDICT"
  exit "$status"
}

# at_main MODE COMMIT ARG...: "cut MODE ARG..." on main as it is now, next to this checkout,
# which is from before a merge. COMMIT: the one to tag, or empty. What could not be
# fetched is a reason of the planner. With the bot's token, which only reads here:
# another one sees no draft release.
at_main() {
  local mode="$1" commit="$2"
  shift 2
  git fetch --quiet --no-tags origin main
  git worktree add --quiet --detach "$WORK/main" FETCH_HEAD
  GH_TOKEN="${BOT_TOKEN:?}" bash "$WORK/main/bootc/upgrade/cut-facts.sh" "$WORK/facts" \
    ${commit:+commit "$commit"} || true
  planner "$mode" --facts "$WORK/facts" --repo "$WORK/main" --now "$(date -u +%FT%TZ)" \
    --verdict "$WORK/verdict-2.json" "$@" || status=$?
}

status=0
COMMIT="$(jq -r 'select(.go == "tag") | .commit' "$TOLD")"
if [ -z "$COMMIT" ]; then
  GITHUB_OUTPUT="$WORK/output" bash "$UPGRADE/bot-merge.sh" "$TOLD" "$WORK/verdict-1.json" cut ||
    status=$?
  [ -f "$WORK/verdict-1.json" ] || exit 1
  COMMIT="$(sed -n 's/^commit=//p' "$WORK/output" 2> /dev/null || true)"
  if [ -z "$COMMIT" ]; then
    # A person can merge it after this checkout: then only main as it is now has the entry,
    # and nobody would hear that the tag is missing.
    NUMBER="$(jq -r '.number | numbers' "$TOLD")"
    [ -n "$NUMBER" ] || finish
    MERGED="$(gh api "repos/{owner}/{repo}/pulls/${NUMBER}" --jq .merged)"
    if [ "$MERGED" = true ]; then at_main gone ""; fi
    finish
  fi
fi

at_main tag "$COMMIT" --told "$TOLD" --commit "$COMMIT" \
  --attempt "${GITHUB_RUN_ATTEMPT:?}" --decision "$WORK/decision.json"
[ "$(field tag)" = true ] || finish

OBJECT="$(jq '{tag: .version, message, object: .commit, type: "commit"}' "$WORK/decision.json" |
  bot -X POST "repos/{owner}/{repo}/git/tags" --input - --jq .sha 2> "$WORK/answer")" || OBJECT=""
if [ -n "$OBJECT" ] && {
    jq --arg sha "$OBJECT" '{ref: "refs/tags/\(.version)", $sha}' "$WORK/decision.json" |
      bot -X POST "repos/{owner}/{repo}/git/refs" --input - --silent 2> "$WORK/answer" ||
    # its answer can get lost after GitHub made it
    [ "$(bot "repos/{owner}/{repo}/git/ref/tags/$(field version)" --jq .object.sha \
         2> /dev/null)" = "$OBJECT" ]; }; then
  echo "Tagged $(field version)." | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
else
  cat "$WORK/answer"
  planner untagged --told "$WORK/decision.json" --answer "$WORK/answer" \
    --verdict "$WORK/verdict-2.json" || status=$?
fi
finish
