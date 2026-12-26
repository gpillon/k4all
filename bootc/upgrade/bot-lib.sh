#!/bin/bash
# What the scripts that write a pull request of the release bot share. To be sourced,
# in a checkout of main, with $WORK, a directory for its files, and GH_TOKEN.
# shellcheck disable=SC2154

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
# Commits the PATHs on HEAD, with the message in $WORK/message, through GitHub's
# API: GitHub signs what the App's token asks for, and names the bot. A
# `git commit` of a script would have no signature, and with it the pull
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
