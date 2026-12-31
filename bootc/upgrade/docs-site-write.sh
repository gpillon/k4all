#!/bin/bash
# Writes the branch docs-site (k4all#542): the only program that does.
#   docs-site-write.sh PLAN NEW
# PLAN: the file with the line of "docs-site.py plan". NEW: the folder with the releases that
# were built, or an empty one when only the list changes.
#
# "docs-site.py assemble" looks at each built file and makes the content. The branch always has
# one commit, without the ones before: everything in it can be built again from the tags, and
# every clone of the repository would carry its past. So this push replaces the branch. It names
# this one branch, and only goes through while the branch is still the one that was read. A run
# that was overtaken is red and changes nothing.
#
# Runs in a checkout of main whose origin accepts the push. No package from elsewhere runs here.
set -euo pipefail

branch=docs-site        # BRANCH of docs_site/__init__.py
plan="$(realpath "$1")"
new="$(cd "$2" && pwd)"
cd "$(dirname "$0")/../.."
work="$(mktemp -d)"
trap 'rm -rf "${work}"' EXIT
mkdir "${work}/before" "${work}/after"

tip="$(bash bootc/upgrade/docs-site-read.sh "${work}/before")"
python3 bootc/upgrade/docs-site.py assemble --plan "${plan}" --before "${work}/before" \
  --new "${new}" --output "${work}/after"
python3 bootc/upgrade/docs-site.py ready "${work}/after"
if diff -rq "${work}/before" "${work}/after" > /dev/null; then
  echo "The branch has all of it already."
  exit 0
fi

export GIT_AUTHOR_NAME='github-actions[bot]' GIT_COMMITTER_NAME='github-actions[bot]'
export GIT_AUTHOR_EMAIL='41898282+github-actions[bot]@users.noreply.github.com'
export GIT_COMMITTER_EMAIL="${GIT_AUTHOR_EMAIL}"
export GIT_INDEX_FILE="${work}/index"
git --work-tree="${work}/after" add --all --force .
tree="$(git write-tree)"
unset GIT_INDEX_FILE
run=""
if [ -n "${GITHUB_RUN_ID:-}" ]; then
  run="${GITHUB_SERVER_URL:-https://github.com}/${GITHUB_REPOSITORY:-}/actions/runs/${GITHUB_RUN_ID}"
fi
commit="$(printf 'docs-site: the documentation of each release, built\n\n%s\n' "${run}" |
  git commit-tree "${tree}")"
# an empty expectation: the branch must not be there
git push --quiet --force-with-lease="refs/heads/${branch}:${tip}" origin "${commit}:refs/heads/${branch}"
echo "The branch ${branch} is now ${commit}."
