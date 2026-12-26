#!/bin/bash
# release-pull-request.sh PLAN_DIR VERDICT
#
# Opens or updates the release pull request of the release bot, from its branch
# bot/release: the entry of the next cluster patch in releases.yaml, its notes, and the
# row of the automatic patches in docs/upgrades.md. PLAN_DIR has what "release-planner.py
# cut plan" wrote. "release-planner.py cut pull-request" decides; this script applies it.
# It never merges and never tags. What it writes is not believed: before the merge
# "cut judge" makes the files again.
# VERDICT is written when everything worked, or when a human must act; a verdict that is
# missing is red. The commit that it pushed is the step's output "head".
#
# Runs in a checkout of the commit of main that the plan is about, whose origin accepts
# pushes of the release bot, with its token as GH_TOKEN, as bot-pull-request.sh.
set -euo pipefail

PLAN="$(cd "$1" && pwd)"
VERDICT="$(realpath "$2")"
UPGRADE="$(dirname "$(readlink -f "$0")")"
cd "$(git rev-parse --show-toplevel)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
# shellcheck source=bootc/upgrade/bot-lib.sh
. "$UPGRADE/bot-lib.sh"

planner() { python3 "$UPGRADE/release-planner.py" cut "$@"; }
field() { jq -r ".$1 // empty" "$WORK/decision.json"; }

BRANCH="$(planner pull-request --plan "$PLAN" <<< '[]' | jq -r .branch)"
open_pulls "$BRANCH"
status=0
planner pull-request --plan "$PLAN" --verdict "$WORK/verdict.json" < "$WORK/pulls.json" \
  > "$WORK/decision.json" || status=$?
if [ "$status" != 0 ]; then
  if [ -f "$WORK/verdict.json" ]; then mv "$WORK/verdict.json" "$VERDICT"; fi
  exit "$status"
fi
ACTION="$(field action)" NUMBER="$(field number)" HEAD="$(field head)"

# The files belong to the main that the plan is about, so the commit goes on that one.
if [ "$(git rev-parse HEAD)" != "$(jq -r .commit "$PLAN/decision.json")" ]; then
  echo "::error::this is not a checkout of the commit that the files are about"
  exit 1
fi
git switch --quiet --detach
mapfile -t PATHS < <(planner paths --plan "$PLAN")
for path in "${PATHS[@]}"; do
  mkdir -p "$(dirname "$path")"
  cat "$PLAN/files/$path" > "$path"
done
printf '%s\n\nMade by the cluster track of the release automation (k4all#257).\n' \
  "$(field title)" > "$WORK/message"
signed_commit "${PATHS[@]}"
if [ "$ACTION" = create ]; then
  # A branch left by a pull request that was closed is replaced.
  git push --quiet --force origin "HEAD:refs/heads/${BRANCH}"
  NUMBER="$(jq '{title, body, head: .branch, base: "main"}' "$WORK/decision.json" |
    gh api -X POST "repos/{owner}/{repo}/pulls" --input - --jq .number)"
else
  if [ "$(field stopAutoMerge)" = true ]; then gh pr merge "$NUMBER" --disable-auto; fi
  git push --quiet --force-with-lease="refs/heads/${BRANCH}:${HEAD}" origin \
    "HEAD:refs/heads/${BRANCH}"
  jq '{title, body}' "$WORK/decision.json" |
    gh api -X PATCH "repos/{owner}/{repo}/pulls/${NUMBER}" --input - --silent
fi
echo "Release pull request: #${NUMBER} (${ACTION})" | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
echo "head=$(git rev-parse HEAD)" >> "${GITHUB_OUTPUT:-/dev/null}"
mv "$WORK/verdict.json" "$VERDICT"
