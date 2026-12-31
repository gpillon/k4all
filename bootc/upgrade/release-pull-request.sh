#!/bin/bash
# release-pull-request.sh PLAN_DIR VERDICT [node | minor]
#
# Opens, updates or closes the release pull request of the release bot, from its branch
# bot/release, or bot/release.2 and so on when a closed one left the commit of a person: the
# entry of the next cluster patch in releases.yaml, its notes, and the row of the automatic
# patches in docs/upgrades.md. PLAN_DIR has what "release-planner.py cut plan" wrote.
# "release-planner.py cut pull-request" decides; this script applies it.
# It never merges and never tags. PLAN_DIR is of a job that ran upstream's charts, and is
# not believed: before the merge "cut judge" makes the files again.
# With "node" it is the pull request of the node track (k4all#262), from bot/node-track:
# PLAN_DIR is of "release-planner.py node-track plan", and that command decides. It has more
# files, takes the change fragments out that the release ships, and has a fragment of its own,
# named after its number: so a new one gets a second commit. A person merges it. The branch is
# the step's output "branch", when it was written.
# With "minor" it is the one of a minor (k4all#265), from bot/minor-release, and PLAN_DIR is of
# "release-planner.py minor-release plan": the same as for the node track.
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

COMMAND=cut BRANCHES="$RELEASE_BRANCHES" MADE="cluster track of the release automation (k4all#257)"
if [ "${3:-}" = node ]; then
  COMMAND=node-track BRANCHES="$NODE_BRANCHES" MADE="node track of the release automation (k4all#262)"
elif [ "${3:-}" = minor ]; then
  COMMAND=minor-release BRANCHES="$MINOR_BRANCHES" MADE="release bot, for a person to merge and tag (k4all#265)"
fi
planner() { python3 "$UPGRADE/release-planner.py" "$COMMAND" "$@"; }
decide() {
  planner pull-request --plan "$PLAN" --github "$WORK" --attempt "${GITHUB_RUN_ATTEMPT:?}" \
    --run-url "${RUN_URL:?}" "$@"
}
field() { jq -r ".$1 // empty" "$WORK/decision.json"; }

bot_branches "$BRANCHES"
status=0
decide --verdict "$WORK/verdict.json" > "$WORK/decision.json" || status=$?
if [ ! -s "$WORK/decision.json" ]; then
  if [ -s "$WORK/verdict.json" ]; then mv "$WORK/verdict.json" "$VERDICT"; fi
  exit 1
fi
ACTION="$(field action)" NUMBER="$(field number)" HEAD="$(field head)" BRANCH="$(field branch)"
PUSHED=""

# write_fragment: the change fragment of the pull request, for one that has it
write_fragment() {
  local path="bootc/upgrade/changes/${NUMBER}.yaml"
  [ -n "$(field fragment)" ] || return 0
  mkdir -p "$(dirname "$path")"
  jq -j .fragment "$WORK/decision.json" > "$path"
  PATHS+=("$path")
}

# commit_files: the commit with the files of the plan, on the one of main that they were made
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
  planner paths --plan "$PLAN" --repo "$WORK/tree" > "$WORK/paths"
  mapfile -t PATHS < "$WORK/paths"
  for path in "${PATHS[@]}"; do
    if [ "$COMMAND" != cut ] && [ ! -e "$PLAN/files/$path" ]; then    # a fragment that goes
      rm -f -- "$path"
      continue
    fi
    # A link could name the .git/config of this checkout, which has the bot's token.
    if [ "$(realpath "$PLAN/files/$path")" != "$PLAN/files/$path" ]; then
      echo "::error::${path} of the job release is not a plain file"
      exit 1
    fi
    mkdir -p "$(dirname "$path")"
    cat "$PLAN/files/$path" > "$path"
  done
  if [ -n "$NUMBER" ]; then write_fragment; fi
  printf '%s\n\nMade by the %s.\n' "$(field title)" "$MADE" > "$WORK/message"
  signed_commit "${PATHS[@]}"
  PUSHED="$(git rev-parse HEAD)"
  cd "$MAIN"
}

case "$ACTION" in
  none) ;;
  create)
    commit_files
    # A branch left by a pull request that was closed is replaced.
    push "$BRANCH" "$HEAD" "$PUSHED"
    NUMBER="$(jq '{title, body, head: .branch, base: "main"}' "$WORK/decision.json" |
      gh api -X POST "repos/{owner}/{repo}/pulls" --input - --jq .number)"
    PATHS=()
    cd "$WORK/tree"
    write_fragment      # its number only exists now
    if [ "${#PATHS[@]}" -gt 0 ]; then
      printf 'chore(release): change fragment of #%s\n' "$NUMBER" > "$WORK/message"
      signed_commit "${PATHS[@]}"
      HEAD="$PUSHED" PUSHED="$(git rev-parse HEAD)"
      cd "$MAIN"
      push "$BRANCH" "$HEAD" "$PUSHED"
    fi
    cd "$MAIN"
    ;;
  update)
    commit_files
    if [ "$(field stopAutoMerge)" = true ]; then gh pr merge "$NUMBER" --disable-auto; fi
    push "$BRANCH" "$HEAD" "$PUSHED"
    jq '{title, body}' "$WORK/decision.json" |
      gh api -X PATCH "repos/{owner}/{repo}/pulls/${NUMBER}" --input - --silent
    ;;
  close)
    # First, because it is refused when somebody pushed: his pull request then stays open.
    push "$BRANCH" "$HEAD" ""
    jq '{body: .comment}' "$WORK/decision.json" |
      gh api -X POST "repos/{owner}/{repo}/issues/${NUMBER}/comments" --input - --silent
    gh api -X PATCH "repos/{owner}/{repo}/pulls/${NUMBER}" -f state=closed --silent
    ;;
  *) echo "::error::unknown action '${ACTION}'"; exit 1 ;;
esac
{
  if [ -n "$NUMBER" ]; then echo "Release pull request: #${NUMBER} (${ACTION})"; fi
  jq -r '.sections[].lines[]' "$WORK/verdict.json"
} | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
{
  echo "head=${PUSHED}"
  if [ "$COMMAND" != cut ] && [ -n "$PUSHED" ]; then
    printf 'branch=%s\nversion=%s\n' "$BRANCH" "$(jq -r .version "$PLAN/decision.json")"
  fi
} >> "${GITHUB_OUTPUT:-/dev/null}"
mv "$WORK/verdict.json" "$VERDICT"
exit "$status"
