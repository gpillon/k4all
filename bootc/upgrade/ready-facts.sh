#!/bin/bash
# ready-facts.sh DIR
#
# The fact pulls.json of "release-planner.py ready-updates" and "answers": the open pull
# requests into main from the branches bot/update/... of this repository, as a list of
#   {number, branch, author, head, title, body, draft, labels, autoMerge, commits, reviews,
#    checks, manifest, fragment}
# commits, reviews: as open_pulls in bot-lib.sh gives them. checks: the check runs of the
# head. manifest, fragment: two files of the head, as they are there; empty without them.
# A fork can name its branch like that too, and is not in the list. Exit 1, and no file,
# when something could not be fetched. It only reads, and runs nothing of a pull request.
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

gh api --paginate "repos/{owner}/{repo}/pulls?state=open&base=main&per_page=100" |
  jq -s '[.[][] | select(.head.repo.full_name == .base.repo.full_name)
          | select(.head.ref | test("^bot/update/[a-z0-9-]+$"))
          | {number, branch: .head.ref, title, body}]' > "$WORK/branches.json"
echo '[]' > "$WORK/found.json"
for branch in $(jq -r '.[].branch' "$WORK/branches.json"); do
  open_pulls "$branch"
  # it can have closed since
  [ "$(jq length "$WORK/pulls.json")" = 1 ] || continue
  head="$(jq -r '.[0].head' "$WORK/pulls.json")"
  number="$(jq -r '.[0].number' "$WORK/pulls.json")"
  gh api --paginate "repos/{owner}/{repo}/commits/${head}/check-runs?filter=latest&per_page=100" |
    jq -s '[.[].check_runs[] | {id, name, app: .app.slug, status, conclusion}]' > "$WORK/checks.json"
  git fetch --quiet --no-tags origin "$head"
  file "$head" "$MANIFEST" > "$WORK/manifest"
  file "$head" "bootc/upgrade/changes/${number}.yaml" > "$WORK/fragment"
  jq --slurpfile pulls "$WORK/pulls.json" --slurpfile branches "$WORK/branches.json" \
    --slurpfile checks "$WORK/checks.json" --rawfile manifest "$WORK/manifest" \
    --rawfile fragment "$WORK/fragment" --arg branch "$branch" \
    '. + [($branches[0][] | select(.branch == $branch)) + $pulls[0][0]
          + {checks: $checks[0], $manifest, $fragment}]' "$WORK/found.json" > "$WORK/more.json"
  mv "$WORK/more.json" "$WORK/found.json"
done
mv "$WORK/found.json" "$FACTS/pulls.json"
