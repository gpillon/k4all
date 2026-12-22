#!/bin/bash
# Opens, updates or closes the one bump pull request of the cluster track:
#   bot-pull-request.sh BUMP_DIR VERDICT
# BUMP_DIR has what "release-planner.py cluster-bump decide" wrote.
# "release-planner.py bot-pull-request" decides; this script only fetches the
# open pull request and applies the decision. It never merges and never tags.
# VERDICT is written when everything worked, or when a human must act; a
# verdict that is missing is red.
#
# Runs in a checkout of main whose origin accepts pushes of the release bot,
# with its token as GH_TOKEN: with the default token of the workflow the
# checks of the pull request would not start.
set -euo pipefail

BUMP="$(cd "$1" && pwd)"
VERDICT="$(realpath "$2")"
UPGRADE="$(dirname "$(readlink -f "$0")")"
cd "$(git rev-parse --show-toplevel)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

decide() {
  python3 "$UPGRADE/release-planner.py" bot-pull-request --bump "$BUMP/bump.json" "$@"
}
field() { jq -r ".$1 // empty" "$WORK/decision.json"; }

# With no pull request the decision still names the branch.
BRANCH="$(decide <<< '[]' | jq -r .branch)"
gh api "repos/{owner}/{repo}/pulls?state=open&base=main&head=${GITHUB_REPOSITORY_OWNER:?}:${BRANCH}" \
  > "$WORK/open.json"
echo '[]' > "$WORK/pulls.json"
for number in $(jq -r '.[].number' "$WORK/open.json"); do
  gh api --paginate "repos/{owner}/{repo}/pulls/${number}/commits" |
    jq -s '[.[][] | {sha, email: .commit.author.email, committer: .commit.committer.email,
                     parents: (.parents | length), verified: .commit.verification.verified}]' \
      > "$WORK/commits.json"
  jq --argjson number "$number" --slurpfile pulls "$WORK/pulls.json" \
    --slurpfile commits "$WORK/commits.json" \
    '$pulls[0] + [.[] | select(.number == $number)
                  | {number, head: .head.sha, commits: $commits[0]}]' \
    "$WORK/open.json" > "$WORK/next.json"
  mv "$WORK/next.json" "$WORK/pulls.json"
done

status=0
decide --verdict "$WORK/verdict.json" < "$WORK/pulls.json" > "$WORK/decision.json" || status=$?
if [ "$status" != 0 ]; then
  if [ -f "$WORK/verdict.json" ]; then mv "$WORK/verdict.json" "$VERDICT"; fi
  exit "$status"
fi
ACTION="$(field action)" NUMBER="$(field number)" HEAD="$(field head)"
echo "Pull request of the cluster track: ${ACTION} ${NUMBER}"

bot_git() { git -c user.name="$(field name)" -c user.email="$(field email)" "$@"; }

# add_fragment NUMBER
add_fragment() {
  local path="bootc/upgrade/changes/$1.yaml"
  mkdir -p "$(dirname "$path")"
  jq -j .fragment "$WORK/decision.json" > "$path"
  git add -- "$path"
}

commit_bump() {
  local manifest=bootc/overlay/usr/local/share/k4all-release.yaml
  git switch --quiet --detach
  # The planner makes the manifest again from the moves. The one in BUMP_DIR is
  # only compared with it: the job that made it runs other people's code.
  if ! python3 "$UPGRADE/release-planner.py" cluster-bump apply --bump "$BUMP" \
      --repo . --verdict "$WORK/apply.json"; then
    if [ -f "$WORK/apply.json" ]; then mv "$WORK/apply.json" "$VERDICT"; fi
    exit 1
  fi
  git add -- "$manifest"
  if [ -n "$NUMBER" ]; then add_fragment "$NUMBER"; fi
  bot_git commit --quiet -m "$(jq -r .title "$BUMP/bump.json")" \
    -m "Made by the cluster track of the release automation (k4all#230)."
}

case "$ACTION" in
  none) ;;
  create)
    commit_bump
    # A branch left by a pull request that was closed is replaced.
    git push --force origin "HEAD:refs/heads/${BRANCH}"
    NUMBER="$(jq --arg branch "$BRANCH" '{title, body, head: $branch, base: "main"}' \
        "$BUMP/bump.json" | gh api -X POST "repos/{owner}/{repo}/pulls" --input - --jq .number)"
    # The fragment is named after the number, which only exists now.
    add_fragment "$NUMBER"
    bot_git commit --quiet -m "chore(pins): change fragment of #${NUMBER}"
    git push origin "HEAD:refs/heads/${BRANCH}"
    ;;
  update)
    commit_bump
    git push --force-with-lease="refs/heads/${BRANCH}:${HEAD}" origin "HEAD:refs/heads/${BRANCH}"
    jq '{title, body}' "$BUMP/bump.json" |
      gh api -X PATCH "repos/{owner}/{repo}/pulls/${NUMBER}" --input - --silent
    ;;
  close)
    gh api -X POST "repos/{owner}/{repo}/issues/${NUMBER}/comments" --silent \
      -f body="$(field comment)"
    gh api -X PATCH "repos/{owner}/{repo}/pulls/${NUMBER}" -f state=closed --silent
    git push --force-with-lease="refs/heads/${BRANCH}:${HEAD}" origin ":refs/heads/${BRANCH}"
    ;;
  *) echo "::error::unknown action '${ACTION}'"; exit 1 ;;
esac
if [ -n "$NUMBER" ]; then
  echo "Pull request: #${NUMBER} (${ACTION})" >> "${GITHUB_STEP_SUMMARY:-/dev/null}"
fi
mv "$WORK/verdict.json" "$VERDICT"
