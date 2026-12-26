#!/bin/bash
# ready-facts.sh DIR
#
# Two facts of "release-planner.py ready-updates", in the directory DIR:
#   pulls.json     the open pull requests into main from the branches bot/update/... of this
#                  repository, whoever opened them: [{number, branch, author, head, title,
#                  body, draft, labels, autoMerge, commits, reviews, checks, manifest,
#                  fragment}]. checks: the check runs of the head. manifest, fragment: two
#                  files of the head, as they are there; empty without them
#   branches.json  [{branch, head, commits}] of those branches without an open pull request
# The rest is as in bot_branches of bot-lib.sh. Exit 1, and no pulls.json, when something could
# not be fetched. It only reads, and runs nothing of a pull request.
#
# Runs in a checkout, with GH_TOKEN (contents, pull-requests and checks: read) and
# GITHUB_REPOSITORY_OWNER.
set -euo pipefail

mkdir -p "$1"
FACTS="$(cd "$1" && pwd)"
UPGRADE="$(dirname "$(readlink -f "$0")")"
cd "$(git rev-parse --show-toplevel)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
# shellcheck source=bootc/upgrade/bot-lib.sh
. "$UPGRADE/bot-lib.sh"

MANIFEST=bootc/overlay/usr/local/share/k4all-release.yaml

# file COMMIT PATH: the file, or nothing when the commit has none
file() {
  if [ -n "$(git ls-tree "$1" -- "$2")" ]; then git cat-file blob "$1:$2"; fi
}

bot_branches "$UPDATE_BRANCHES"
echo '[]' > "$WORK/found.json"
count="$(jq length "$WORK/all-pulls.json")"
for ((at = 0; at < count; at++)); do
  jq --argjson at "$at" '.[$at]' "$WORK/all-pulls.json" > "$WORK/one.json"
  head="$(jq -r .head "$WORK/one.json")" number="$(jq .number "$WORK/one.json")"
  gh api --paginate "repos/{owner}/{repo}/commits/${head}/check-runs?filter=latest&per_page=100" |
    jq -s '[.[].check_runs[] | {id, name, app: .app.slug, status, conclusion}]' > "$WORK/checks.json"
  git fetch --quiet --no-tags origin "$head"
  file "$head" "$MANIFEST" > "$WORK/manifest"
  file "$head" "bootc/upgrade/changes/${number}.yaml" > "$WORK/fragment"
  jq --slurpfile one "$WORK/one.json" --slurpfile checks "$WORK/checks.json" \
    --rawfile manifest "$WORK/manifest" --rawfile fragment "$WORK/fragment" \
    '. + [$one[0] + {checks: $checks[0], $manifest, $fragment}]' "$WORK/found.json" > "$WORK/more.json"
  mv "$WORK/more.json" "$WORK/found.json"
done
mv "$WORK/branches.json" "$WORK/found.json" "$FACTS/"
mv "$FACTS/found.json" "$FACTS/pulls.json"
