#!/bin/bash
# ready-pull-requests.sh PLAN
#
# Opens, updates and closes the pull requests of the updates that need the maintainer
# (k4all#396). PLAN is of "release-planner.py ready-updates plan", from a job without the
# bot's key: data, which the planner checks again here. "ready-updates decide" says what to
# do, from the pull requests as they are on GitHub now; this script only applies it. It
# never merges one. When a person turned GitHub's auto-merge on, an update turns it off
# first: that yes was for the lines before it.
#
# A run that stops half-way repairs itself: the next one looks at what is there.
#
# Runs in a checkout of main as it is now, whose origin accepts pushes of the release bot,
# with its token as BOT_TOKEN, and with GH_TOKEN (contents, pull-requests and checks: read),
# GITHUB_REPOSITORY, GITHUB_REPOSITORY_OWNER, GITHUB_SERVER_URL and GITHUB_RUN_ATTEMPT.
set -euo pipefail

PLAN="$(realpath "$1")"
UPGRADE="$(dirname "$(readlink -f "$0")")"
cd "$(git rev-parse --show-toplevel)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
# shellcheck source=bootc/upgrade/bot-lib.sh
. "$UPGRADE/bot-lib.sh"

MANIFEST=bootc/overlay/usr/local/share/k4all-release.yaml
MAIN="$(git rev-parse HEAD)"

bash "$UPGRADE/ready-facts.sh" "$WORK/facts"
python3 "$UPGRADE/release-planner.py" ready-updates decide --plan "$PLAN" --facts "$WORK/facts" \
  --web "${GITHUB_SERVER_URL:?}/${GITHUB_REPOSITORY:?}" --today "$(date -u +%F)" \
  --attempt "${GITHUB_RUN_ATTEMPT:?}" --output "$WORK" --repo . |
  tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"

# From here on with the bot's token: it is the bot that writes.
export GH_TOKEN="${BOT_TOKEN:?}"

# field NAME: of the action that is in $WORK/action.json
field() { jq -r ".$1 // empty" "$WORK/action.json"; }

# write_fragment NUMBER; FRAGMENT is its path
write_fragment() {
  FRAGMENT="bootc/upgrade/changes/$1.yaml"
  mkdir -p "$(dirname "$FRAGMENT")"
  jq -j .fragment "$WORK/action.json" > "$FRAGMENT"
}

# The pins of the action, moved in the work tree, on main.
move_pins() {
  git switch --quiet --detach "$MAIN"
  python3 "$UPGRADE/release-planner.py" ready-updates apply --plan "$PLAN" --key "$(field key)" \
    --repo .
  jq -j '"\(.title)\n\nPrepared by the release bot for the maintainer (k4all#396).\n"' \
    "$WORK/action.json" > "$WORK/message"
}

write_text() {
  jq '{title, body}' "$WORK/action.json" |
    gh api -X PATCH "repos/{owner}/{repo}/pulls/$1" --input - --silent
}

count="$(jq '.actions | length' "$WORK/decision.json")"
for ((at = 0; at < count; at++)); do
  jq --argjson at "$at" '.actions[$at]' "$WORK/decision.json" > "$WORK/action.json"
  action="$(field action)" number="$(field number)" head="$(field head)" branch="$(field branch)"
  case "$action" in
    create)
      move_pins
      signed_commit "$MANIFEST"
      # A branch left by a pull request that was closed is replaced.
      git push --quiet --force origin "HEAD:refs/heads/${branch}"
      number="$(jq '{title, body, head: .branch, base: "main"}' "$WORK/action.json" |
        gh api -X POST "repos/{owner}/{repo}/pulls" --input - --jq .number)"
      # The fragment is named after the number, which only exists now.
      write_fragment "$number"
      printf 'chore(pins): change fragment of #%s\n' "$number" > "$WORK/message"
      signed_commit "$FRAGMENT"
      git push --quiet origin "HEAD:refs/heads/${branch}"
      ;;
    update)
      move_pins
      write_fragment "$number"
      signed_commit "$MANIFEST" "$FRAGMENT"
      if [ "$(field stopAutoMerge)" = true ]; then gh pr merge "$number" --disable-auto; fi
      git push --quiet --force-with-lease="refs/heads/${branch}:${head}" origin \
        "HEAD:refs/heads/${branch}"
      write_text "$number"
      ;;
    text) write_text "$number" ;;
    close)
      gh api -X POST "repos/{owner}/{repo}/issues/${number}/comments" --silent \
        -f body="$(field comment)"
      gh api -X PATCH "repos/{owner}/{repo}/pulls/${number}" -f state=closed --silent
      git push --quiet --force-with-lease="refs/heads/${branch}:${head}" origin \
        ":refs/heads/${branch}"
      ;;
    *) echo "::error::unknown action '${action}'"; exit 1 ;;
  esac
  echo "- done: ${action} #${number}" | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
done
