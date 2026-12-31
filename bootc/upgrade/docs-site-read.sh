#!/bin/bash
# Puts the content of the branch docs-site into the empty folder $1 (k4all#542):
#   docs-site-read.sh DIR
# Prints the commit, or nothing when the branch is not there yet: the folder is empty then.
# Exit 1 when GitHub did not answer. It changes nothing in the checkout but its FETCH_HEAD.
set -euo pipefail

branch=docs-site        # BRANCH of docs_site/__init__.py
folder="$(cd "$1" && pwd)"
cd "$(dirname "$0")/../.."

# 2: the server answered, and has no such branch
found=0
git ls-remote --exit-code origin "refs/heads/${branch}" > /dev/null || found=$?
[ "${found}" != 2 ] || exit 0
if [ "${found}" != 0 ]; then
  echo "::error title=Documentation site::the branch ${branch} could not be read" >&2
  exit 1
fi
git fetch --quiet --no-tags --depth 1 origin "refs/heads/${branch}"
tip="$(git rev-parse FETCH_HEAD)"
git archive --format=tar "${tip}" | tar -x -C "${folder}"
echo "${tip}"
