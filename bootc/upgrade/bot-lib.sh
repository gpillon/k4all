#!/bin/bash
# What the scripts that write a pull request of the release bot share. To be sourced,
# in a checkout of main, with $WORK, a directory for its files, and GH_TOKEN.
# shellcheck disable=SC2154

# The verdict is moved to $VERDICT. With /dev/null there, root would replace the device.
if [ -e "${VERDICT:-}" ] && [ ! -f "$VERDICT" ]; then echo "::error::not a plain file: $VERDICT"; exit 1; fi

# open_pulls BRANCH
# The open pull requests from BRANCH into main, with their commits and reviews, as
# $WORK/pulls.json: what the planner decides on.
open_pulls() {
  local number
  gh api "repos/{owner}/{repo}/pulls?state=open&base=main&head=${GITHUB_REPOSITORY_OWNER:?}:$1" \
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
                    | {number, author: .user.login, head: .head.sha, commits: $commits[0],
                       reviews: $reviews[0], draft, labels: [.labels[].name],
                       autoMerge: (.auto_merge != null)}]' \
      "$WORK/open.json" > "$WORK/next.json"
    mv "$WORK/next.json" "$WORK/pulls.json"
  done
}

# signed_commit PATH...
# Commits the PATHs on HEAD, also one that is gone, with the message in $WORK/message, through GitHub's
# API: GitHub signs what the App's token asks for, and names the bot. A
# `git commit` of a script would have no signature, and with it the pull
# request is not bot-owned.
signed_commit() {
  local path tree commit
  git add -- "$@"
  jq -n --arg base "$(git rev-parse 'HEAD^{tree}')" '{base_tree: $base, tree: []}' \
    > "$WORK/tree.json"
  for path in "$@"; do
    if [ -e "$path" ]; then
      jq --arg path "$path" --rawfile content "$path" \
        '.tree += [{$path, mode: "100644", type: "blob", $content}]' "$WORK/tree.json"
    else
      jq --arg path "$path" '.tree += [{$path, mode: "100644", type: "blob", sha: null}]' \
        "$WORK/tree.json"
    fi > "$WORK/next.json"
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

# push BRANCH HEAD COMMIT
# Makes COMMIT the one of BRANCH on GitHub, or takes the branch away without COMMIT. HEAD is the
# commit that this run saw there, or nothing when there was no such branch: git refuses the push
# when that is not true any more, and the commit of a person stays. Then the script ends with 1,
# and the planner's verdict in $WORK/verdict.json, when it is there, gets the reason. It goes to
# $VERDICT, when that is set.
push() {
  local branch="$1" head="$2" why
  if LC_ALL=C git push --quiet --force-with-lease="refs/heads/${branch}:${head}" origin \
      "$3:refs/heads/${branch}" 2> "$WORK/push.err"; then return 0; fi
  cat "$WORK/push.err" >&2
  why="GitHub did not take the push of the release bot to \`${branch}\`"
  if grep -qF 'stale info' "$WORK/push.err"; then
    why="somebody changed \`${branch}\` while the release bot worked, and it left the branch as it is"
  fi
  why+=": start the workflow again"
  echo "::error::${why}"
  if [ -s "$WORK/verdict.json" ]; then
    jq --arg why "$why" '.red += [$why] | .sections[0].red += [$why]' "$WORK/verdict.json" \
      > "$WORK/next.json"
    mv "$WORK/next.json" "${VERDICT:-$WORK/verdict.json}"
  fi
  exit 1
}

# The names of the bot's branches. There can be more than one of a kind: a closed pull request
# leaves its branch, and a commit of a person on it stays (release_planner/bot_branches.py).
# shellcheck disable=SC2034 # for the scripts that source this
UPDATE_BRANCHES='^bot/update/[a-z0-9-]+([.][0-9]+)?$' ANSWER_BRANCHES='^bot/answers([.][0-9]+)?$' \
  CLUSTER_BRANCHES='^bot/cluster-track([.][0-9]+)?$' RELEASE_BRANCHES='^bot/release([.][0-9]+)?$' \
  NODE_BRANCHES='^bot/node-track([.][0-9]+)?$' MINOR_BRANCHES='^bot/minor-release([.][0-9]+)?$' \
  TAKE_NOW_BRANCHES='^bot/take-now([.][0-9]+)?$'

# pulls_from NAMES
# Prints [{number, branch, author, title, body}]: the open pull requests into main from the
# branches of this repository that match NAMES. A fork can name its branch like that too, and
# is not in the list.
pulls_from() {
  gh api --paginate "repos/{owner}/{repo}/pulls?state=open&base=main&per_page=100" |
    jq -s --arg names "$1" '[.[][] | select(.head.repo.full_name == .base.repo.full_name)
      | select(.head.ref | test($names))
      | {number, branch: .head.ref, author: .user.login, title, body}]'
}

# bot_branches NAMES
# What GitHub has of the branches that match NAMES:
#   $WORK/all-pulls.json  the open pull requests from them, as open_pulls gives them, each with
#                         its branch, title and body
#   $WORK/branches.json   [{branch, head, commits}] of the branches without one. commits: those
#                         that main does not have, as open_pulls gives them, or null when it
#                         has none in common with main
bot_branches() {
  local branch head
  pulls_from "$1" > "$WORK/named.json"
  echo '[]' > "$WORK/all-pulls.json"
  for branch in $(jq -r '.[].branch' "$WORK/named.json"); do
    open_pulls "$branch"        # nothing when it closed since
    jq --arg branch "$branch" --slurpfile named "$WORK/named.json" --slurpfile pulls "$WORK/pulls.json" \
      '. + [$pulls[0][] | ($named[0][] | select(.branch == $branch)) + .]' "$WORK/all-pulls.json" \
      > "$WORK/next.json"
    mv "$WORK/next.json" "$WORK/all-pulls.json"
  done
  gh api --paginate "repos/{owner}/{repo}/git/matching-refs/heads/bot/" |
    jq -s --arg names "$1" --slurpfile named "$WORK/named.json" '[.[][]
      | {branch: (.ref | ltrimstr("refs/heads/")), head: .object.sha}
      | select(.branch | test($names)) | select(.branch | IN($named[0][].branch) | not)]' \
      > "$WORK/left.json"
  echo '[]' > "$WORK/branches.json"
  for head in $(jq -r '[.[].head] | unique[]' "$WORK/left.json"); do
    if gh api --paginate "repos/{owner}/{repo}/compare/main...${head}?per_page=100" \
        > "$WORK/compare.json" 2> "$WORK/compare.err"; then
      jq -s '[.[].commits[] | {sha, email: .commit.author.email, committer: .commit.committer.email,
                               parents: (.parents | length),
                               verified: .commit.verification.verified}]' "$WORK/compare.json" \
        > "$WORK/commits.json"
    else
      cat "$WORK/compare.err" >&2
      grep -qF 'No common ancestor' "$WORK/compare.err" || exit 1
      echo null > "$WORK/commits.json"
    fi
    jq --arg head "$head" --slurpfile left "$WORK/left.json" --slurpfile commits "$WORK/commits.json" \
      '. + [$left[0][] | select(.head == $head) | . + {commits: $commits[0]}]' \
      "$WORK/branches.json" > "$WORK/next.json"
    mv "$WORK/next.json" "$WORK/branches.json"
  done
}
