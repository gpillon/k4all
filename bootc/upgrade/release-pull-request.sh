#!/bin/bash
# release-pull-request.sh PLAN_DIR VERDICT
#
# Opens, updates or closes the release pull request of the release bot, from its branch
# bot/release, or bot/release.2 and so on when a closed one left the commit of a person: the
# entry of the next cluster patch in releases.yaml, its notes, and the row of the automatic
# patches in docs/upgrades.md. PLAN_DIR has what "release-planner.py cut plan" wrote.
# "release-planner.py cut pull-request" decides; this script applies it.
# It never merges and never tags. PLAN_DIR is of a job that ran upstream's charts, and is
# not believed: before the merge "cut judge" makes the files again.
# VERDICT is written when everything worked, or when a human must act; a verdict that is
# missing is red. The commit that it pushed is the step's output "head". Exit 1 when red, after
# all the work that nobody has to act for first. No push goes over a commit that this run did
# not see, as in bot-pull-request.sh.
#
# Runs in a checkout of main as it is now, with its history, whose origin accepts pushes
# of the release bot, with its token as GH_TOKEN, as bot-pull-request.sh, and with
# GITHUB_RUN_ATTEMPT and RUN_URL. So the scripts are main's, whatever commit the plan is
# about.
set -euo pipefail

PLAN="$(cd "$1" && pwd -P)"
VERDICT="$(realpath "$2")"
UPGRADE="$(dirname "$(readlink -f "$0")")"
cd "$(git rev-parse --show-toplevel)"
MAIN="$PWD"
WORK="$(mktemp -d)"
trap 'git -C "$MAIN" worktree remove --force "$WORK/tree" 2> /dev/null || true; rm -rf "$WORK"' EXIT
# shellcheck source=bootc/upgrade/bot-lib.sh
. "$UPGRADE/bot-lib.sh"

planner() { python3 "$UPGRADE/release-planner.py" cut "$@"; }
decide() {
  planner pull-request --plan "$PLAN" --github "$WORK" --attempt "${GITHUB_RUN_ATTEMPT:?}" \
    --run-url "${RUN_URL:?}" "$@"
}
field() { jq -r ".$1 // empty" "$WORK/decision.json"; }

bot_branches "$RELEASE_BRANCHES"
status=0
decide --verdict "$WORK/verdict.json" > "$WORK/decision.json" || status=$?
if [ ! -s "$WORK/decision.json" ]; then exit 1; fi
ACTION="$(field action)" NUMBER="$(field number)" HEAD="$(field head)" BRANCH="$(field branch)"
PUSHED=""

# commit_files: the commit with the three files, on the one of main that they were made
# from: a change that came to main since is then not taken back. PUSHED is that commit.
commit_files() {
  local path base
  base="$(jq -r .commit "$PLAN/decision.json")"
  if ! git rev-list --first-parent HEAD | grep -xF "$base" > /dev/null; then
    echo "::error::the commit that the files are about is not on main"
    exit 1
  fi
  git worktree add --quiet --detach "$WORK/tree" "$base"
  cd "$WORK/tree"
  mapfile -t PATHS < <(planner paths --plan "$PLAN")
  for path in "${PATHS[@]}"; do
    # A link could name the .git/config of this checkout, which has the bot's token.
    if [ "$(realpath "$PLAN/files/$path")" != "$PLAN/files/$path" ]; then
      echo "::error::${path} of the job release is not a plain file"
      exit 1
    fi
    mkdir -p "$(dirname "$path")"
    cat "$PLAN/files/$path" > "$path"
  done
  printf '%s\n\nMade by the cluster track of the release automation (k4all#257).\n' \
    "$(field title)" > "$WORK/message"
  signed_commit "${PATHS[@]}"
  PUSHED="$(git rev-parse HEAD)"
  cd "$MAIN"
}

case "$ACTION" in
  none) ;;
  create)
    commit_files
    # A branch left by a pull request that was closed is replaced.
    git push --quiet --force-with-lease="refs/heads/${BRANCH}:${HEAD}" origin \
      "${PUSHED}:refs/heads/${BRANCH}"
    NUMBER="$(jq '{title, body, head: .branch, base: "main"}' "$WORK/decision.json" |
      gh api -X POST "repos/{owner}/{repo}/pulls" --input - --jq .number)"
    ;;
  update)
    commit_files
    if [ "$(field stopAutoMerge)" = true ]; then gh pr merge "$NUMBER" --disable-auto; fi
    git push --quiet --force-with-lease="refs/heads/${BRANCH}:${HEAD}" origin \
      "${PUSHED}:refs/heads/${BRANCH}"
    jq '{title, body}' "$WORK/decision.json" |
      gh api -X PATCH "repos/{owner}/{repo}/pulls/${NUMBER}" --input - --silent
    ;;
  close)
    jq '{body: .comment}' "$WORK/decision.json" |
      gh api -X POST "repos/{owner}/{repo}/issues/${NUMBER}/comments" --input - --silent
    gh api -X PATCH "repos/{owner}/{repo}/pulls/${NUMBER}" -f state=closed --silent
    git push --quiet --force-with-lease="refs/heads/${BRANCH}:${HEAD}" origin \
      ":refs/heads/${BRANCH}"
    ;;
  *) echo "::error::unknown action '${ACTION}'"; exit 1 ;;
esac
{
  if [ -n "$NUMBER" ]; then echo "Release pull request: #${NUMBER} (${ACTION})"; fi
  jq -r '.sections[].lines[]' "$WORK/verdict.json"
} | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
echo "head=${PUSHED}" >> "${GITHUB_OUTPUT:-/dev/null}"
mv "$WORK/verdict.json" "$VERDICT"
exit "$status"
