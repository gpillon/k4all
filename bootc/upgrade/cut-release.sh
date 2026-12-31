#!/bin/bash
# cut-release.sh TOLD VERDICT [node]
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
# With "node" it is the pull request of the node track, and TOLD is of "release-planner.py
# node-track", which decides here too. The tag goes on that merge, wherever main is by then, and
# "node-track tag" looks at main right before it: the merge takes the change fragments out. When
# there is nothing to merge, this looks for the merge itself, and takes the version from TOLD.
#
# Runs in a checkout of main with its history and tags, with GH_TOKEN (contents,
# pull-requests and checks: read, and with "node" actions: read), GITHUB_REPOSITORY,
# GITHUB_RUN_ATTEMPT, RUN_URL, and in BOT_TOKEN the release bot's token (contents and pull-requests: write): a tag of the
# default token would start no build.
set -euo pipefail

TOLD="$(realpath "$1")"
VERDICT="$(realpath "$2")"
UPGRADE="$(dirname "$(readlink -f "$0")")"
cd "$(git rev-parse --show-toplevel)"
WORK="$(mktemp -d)"
# without a merge there is no such work tree
trap 'git worktree remove --force "$WORK/main" 2> /dev/null || true; rm -rf "$WORK"' EXIT

COMMAND="cut"
if [ "${3:-}" = node ]; then COMMAND=node-track; fi
planner() {
  python3 "$UPGRADE/release-planner.py" "$COMMAND" "$@" | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
}
field() { jq -j ".$1" "$WORK/decision.json"; }
bot() { GH_TOKEN="${BOT_TOKEN:?}" gh api "$@"; }

# The verdicts of the steps that ran, as one.
finish() {
  jq -s '{track: .[0].track, red: (map(.red) | add), person: (map(.person) | add),
          sections: (map(.sections) | add)}' "$WORK"/verdict-*.json > "$VERDICT"
  exit "$status"
}

# is_on_main COMMIT: whether it is one of the merges into main, as the last fetch saw that
is_on_main() { git rev-list --first-parent FETCH_HEAD | grep -xF -- "$1" > /dev/null; }

# at_main MODE COMMIT ARG...: "cut MODE ARG..." on main as it is now, next to this checkout,
# which is from before a merge. COMMIT: the one to tag, or empty. For a node patch it is main
# right before COMMIT. What could not be fetched is a reason of the planner. With the bot's
# token, which only reads here: another one sees no draft release.
at_main() {
  local mode="$1" commit="$2" at=FETCH_HEAD parts=() own="${GH_TOKEN:?}"
  shift 2
  git fetch --quiet --no-tags origin main
  if [ "$COMMAND" = node-track ]; then
    parts=(node)
    if [ -n "$commit" ]; then
      parts+=(merge "$commit")
      if is_on_main "$commit"; then at="${commit}^1"; fi
    fi
  elif [ -n "$commit" ]; then
    parts=(commit "$commit")
  fi
  git worktree add --quiet --detach "$WORK/main" "$at"
  READ_TOKEN="$own" GH_TOKEN="${BOT_TOKEN:?}" \
    bash "$WORK/main/bootc/upgrade/cut-facts.sh" "$WORK/facts" "${parts[@]}" || true
  planner "$mode" --facts "$WORK/facts" --repo "$WORK/main" --now "$(date -u +%FT%TZ)" \
    --verdict "$WORK/verdict-2.json" "$@" || status=$?
}

# merge_of VERSION: the merge that brought its entry to main
merge_of() {
  if ! [[ "$1" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo "::error::the job plan names no version" >&2
    return 1
  fi
  git fetch --quiet --no-tags origin main
  git log -1 --first-parent -m --format=%H --pickaxe-regex -S"^  - version: ${1//./\\.}\$" \
    FETCH_HEAD -- bootc/upgrade/releases.yaml | grep -x '[0-9a-f]*' || {
    echo "::error::no merge on main has brought the entry of $1" >&2
    return 1
  }
}

status=0
COMMIT="$(jq -r 'select(.go == "tag") | .commit' "$TOLD")"
if [ "$COMMAND" = node-track ]; then
  COMMIT=""
  if [ "$(jq -r .go "$TOLD")" = tag ]; then COMMIT="$(merge_of "$(jq -r .version "$TOLD")")"; fi
fi
if [ -z "$COMMIT" ]; then
  GITHUB_OUTPUT="$WORK/output" bash "$UPGRADE/bot-merge.sh" "$TOLD" "$WORK/verdict-1.json" "$COMMAND" ||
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
