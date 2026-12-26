#!/bin/bash
# A copy of the history (k4all#399), and the tags to compare it with, in the
# directory $1:
#   history-read.sh DIR
#   known.json   {"branch": whether the branch is there}
#   known/       the files of its folder events/, each as it is in git (git_files.py)
#   tags.json    {tag: its commit}
# Without known.json nobody knows what the history has. That is never the same as
# a branch that is not there, or that has no file: whoever adds to the history
# would write everything a second time, and see changes that nobody made.
#
# Runs in a checkout with the tags, and only reads.
set -uo pipefail

branch=history      # BRANCH of release_planner/history.py
mkdir -p "$1" && facts="$(cd "$1" && pwd)" && cd "$(dirname "$0")/../.." || exit 1
rm -rf "${facts}/known" "${facts}/known.json" "${facts}/tags.json"
status=0

missing() {
  echo "history-read: no $1" >&2
  status=1
}

# 2: the server answered, and has no such branch
git ls-remote --exit-code origin "refs/heads/${branch}" > /dev/null
case $? in
  0) mkdir -p "${facts}/known" &&
       git fetch --quiet --no-tags origin "refs/heads/${branch}" &&
       python3 bootc/upgrade/git_files.py FETCH_HEAD events "${facts}/known" &&
       echo '{"branch": true}' > "${facts}/known.json" || missing known.json ;;
  2) echo '{"branch": false}' > "${facts}/known.json" ;;
  *) missing known.json ;;
esac

if ! git for-each-ref 'refs/tags/v*' \
    --format='%(refname:strip=2) %(if)%(*objectname)%(then)%(*objectname)%(else)%(objectname)%(end)' |
    jq -Rn '[inputs | split(" ") | {key: .[0], value: .[1]}] | from_entries' \
      > "${facts}/tags.json"; then
  rm -f "${facts}/tags.json"
  missing tags.json
fi
exit "${status}"
