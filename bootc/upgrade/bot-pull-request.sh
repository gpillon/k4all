#!/bin/bash
# Opens, updates or closes the one bump pull request of the cluster track:
#   bot-pull-request.sh BUMP_DIR VERDICT
# BUMP_DIR has what "release-planner.py cluster-bump decide" wrote.
# "release-planner.py bot-pull-request" decides; this script only fetches the
# open pull request and applies the decision. It never tags, and never merges
# (bot-merge.sh does). When a person turned GitHub's auto-merge on, an update
# turns it off first: that yes was for the lines before it.
# VERDICT is written when everything worked, or when a human must act; a
# verdict that is missing is red. The commit that it pushed is the step's output
# "head", when everything worked: the next jobs wait for the checks of that one.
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
  gh api --paginate "repos/{owner}/{repo}/pulls/${number}/reviews?per_page=100" |
    jq -s '[.[][] | {author: .user.login, association: .author_association, state}]' \
      > "$WORK/reviews.json"
  jq --argjson number "$number" --slurpfile pulls "$WORK/pulls.json" \
    --slurpfile commits "$WORK/commits.json" --slurpfile reviews "$WORK/reviews.json" \
    '$pulls[0] + [.[] | select(.number == $number)
                  | {number, head: .head.sha, commits: $commits[0], reviews: $reviews[0],
                     draft, labels: [.labels[].name], autoMerge: (.auto_merge != null)}]' \
    "$WORK/open.json" > "$WORK/next.json"
  mv "$WORK/next.json" "$WORK/pulls.json"
done

status=0
decide --verdict "$WORK/verdict.json" < "$WORK/pulls.json" > "$WORK/decision.json" || status=$?
if [ "$status" != 0 ]; then
  if [ -f "$WORK/verdict.json" ]; then mv "$WORK/verdict.json" "$VERDICT"; fi
  exit "$status"
fi
ACTION="$(field action)" NUMBER="$(field number)" HEAD="$(field head)" PUSHED=""
echo "Pull request of the cluster track: ${ACTION} ${NUMBER}"

# signed_commit PATH...
# Commits the PATHs on HEAD, with the message in $WORK/message, through GitHub's
# API: GitHub signs what the App's token asks for, and names the bot. A
# `git commit` of this script would have no signature, and with it the pull
# request is not bot-owned.
signed_commit() {
  local path tree commit
  git add -- "$@"
  jq -n --arg base "$(git rev-parse 'HEAD^{tree}')" '{base_tree: $base, tree: []}' \
    > "$WORK/tree.json"
  for path in "$@"; do
    jq --arg path "$path" --rawfile content "$path" \
      '.tree += [{$path, mode: "100644", type: "blob", $content}]' "$WORK/tree.json" \
      > "$WORK/next.json"
    mv "$WORK/next.json" "$WORK/tree.json"
  done
  tree="$(gh api -X POST "repos/{owner}/{repo}/git/trees" --input - --jq .sha < "$WORK/tree.json")"
  if [ "$tree" != "$(git write-tree)" ]; then
    echo "::error::GitHub made another tree than this checkout"
    exit 1
  fi
  commit="$(jq -n --rawfile message "$WORK/message" --arg tree "$tree" \
      --arg parent "$(git rev-parse HEAD)" '{$message, $tree, parents: [$parent]}' |
    gh api -X POST "repos/{owner}/{repo}/git/commits" --input - --jq .sha)"
  git fetch --quiet --no-tags origin "$commit"
  git reset --quiet --soft "$commit"
}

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
      --repo . --verdict "$WORK/apply.json"; then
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
  none) ;;
  create)
    commit_bump
    # A branch left by a pull request that was closed is replaced.
    git push --force origin "HEAD:refs/heads/${BRANCH}"
    NUMBER="$(jq --arg branch "$BRANCH" '{title, body, head: $branch, base: "main"}' \
        "$BUMP/bump.json" | gh api -X POST "repos/{owner}/{repo}/pulls" --input - --jq .number)"
    # The fragment is named after the number, which only exists now.
    write_fragment "$NUMBER"
    printf 'chore(pins): change fragment of #%s\n' "$NUMBER" > "$WORK/message"
    signed_commit "$FRAGMENT"
    git push origin "HEAD:refs/heads/${BRANCH}"
    PUSHED="$(git rev-parse HEAD)"
    ;;
  update)
    commit_bump
    if [ "$(field stopAutoMerge)" = true ]; then gh pr merge "$NUMBER" --disable-auto; fi
    git push --force-with-lease="refs/heads/${BRANCH}:${HEAD}" origin "HEAD:refs/heads/${BRANCH}"
    jq '{title, body}' "$BUMP/bump.json" |
      gh api -X PATCH "repos/{owner}/{repo}/pulls/${NUMBER}" --input - --silent
    PUSHED="$(git rev-parse HEAD)"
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
jq -r '.sections[].lines[]' "$WORK/verdict.json" | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
echo "head=${PUSHED}" >> "${GITHUB_OUTPUT:-/dev/null}"
mv "$WORK/verdict.json" "$VERDICT"
