#!/bin/bash
# take-now-facts.sh DIR
#
# The open pull requests with the versions that a person asked the cluster track for, for
# "release-planner.py cluster-bump" (release_planner/take_now.py):
#   DIR/take-now.json          [{number, branch, author, title, body}]
#   DIR/take-now/NUMBER.yaml   the release manifest at the head of each
# take-now.json is there only when all of it could be read: the planner turns a gap into a red
# reason. It changes nothing on GitHub.
#
# Runs in a checkout of the repository, with GH_TOKEN (contents and pull-requests: read).
set -euo pipefail

facts="$(cd "$1" && pwd)"
cd "$(dirname "$(readlink -f "$0")")/../.."
# shellcheck source=bootc/upgrade/bot-lib.sh
. bootc/upgrade/bot-lib.sh

mkdir -p "$facts/take-now"
pulls_from "$TAKE_NOW_BRANCHES" > "$facts/take-now.part"
while read -r number branch; do
  git fetch --quiet --no-tags origin "refs/heads/${branch}"
  git cat-file blob FETCH_HEAD:bootc/overlay/usr/local/share/k4all-release.yaml \
    > "$facts/take-now/${number}.yaml"
done < <(jq -r '.[] | "\(.number) \(.branch)"' "$facts/take-now.part")
mv "$facts/take-now.part" "$facts/take-now.json"
