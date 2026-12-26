#!/bin/bash
# Adds the events in the directory $1 to the history (k4all#399):
#   history-write.sh DIR
# The only program that writes the branch. It adds files, and does nothing else:
#   - "release-planner.py history-add" says which of the files may be added. What
#     the branch has stays as it is, whatever a new file says;
#   - before the push, git itself says what the new commit changes. Anything but a
#     new file in events/ stops here, also when the planner said yes;
#   - the push names this one branch, and is never forced. When somebody else was
#     faster GitHub refuses it, and all of it starts again from the new state. So
#     two runs at the same time lose nothing, and need no lock.
# It does not make the branch: docs/release-history.md says how that is done, once.
#
# Runs in a checkout of main, with all its commits, whose origin accepts the push.
# Exit 1 when a file was refused, or nothing could be written.
set -euo pipefail

branch=history      # BRANCH of release_planner/history.py
tries=10
events="$(cd "$1" && pwd)"
cd "$(dirname "$0")/../.."
work="$(mktemp -d)"
trap 'rm -rf "${work}"' EXIT
planner="${HISTORY_PLANNER:-python3 bootc/upgrade/release-planner.py}"      # a test has its own

fail() {
  echo "::error title=History::$1" >&2
  exit 1
}

export GIT_AUTHOR_NAME='github-actions[bot]' GIT_COMMITTER_NAME='github-actions[bot]'
export GIT_AUTHOR_EMAIL='41898282+github-actions[bot]@users.noreply.github.com'
export GIT_COMMITTER_EMAIL="${GIT_AUTHOR_EMAIL}"

for ((try = 1; try <= tries; try++)); do
  # 2: the server answered, and has no such branch
  found=0
  git ls-remote --exit-code origin "refs/heads/${branch}" > /dev/null || found=$?
  [ "${found}" != 2 ] || fail "the branch ${branch} is not there. docs/release-history.md says how it is made"
  [ "${found}" = 0 ] || fail "the branch ${branch} could not be read"
  git fetch --quiet --no-tags origin "refs/heads/${branch}"
  tip="$(git rev-parse FETCH_HEAD)"
  if git merge-base "${tip}" HEAD > /dev/null; then
    fail "the branch ${branch} has commits of main in it. It must have a history of its own"
  fi

  git ls-tree -r -z --name-only "${tip}" > "${work}/tree"
  rm -rf "${work}/adding" "${work}/index"
  mkdir "${work}/adding"
  status=0
  ${planner} history-add --events "${events}" --tree "${work}/tree" --output "${work}/adding" \
    > "${work}/paths" || status=$?
  if ! [ -s "${work}/paths" ]; then
    echo "The history has all of it already."
    exit "${status}"
  fi

  export GIT_INDEX_FILE="${work}/index"
  git read-tree "${tip}"
  while IFS= read -r path; do
    blob="$(git hash-object -w --no-filters -- "${work}/adding/${path}")"
    git update-index --add --cacheinfo "100644,${blob},${path}"
  done < "${work}/paths"
  tree="$(git write-tree)"
  unset GIT_INDEX_FILE

  git diff-tree -r --raw --no-renames --no-abbrev "${tip}" "${tree}" > "${work}/changes"
  if ! [ -s "${work}/changes" ] ||
     grep -Evq $'^:000000 100644 0{40} [0-9a-f]{40} A\tevents/[a-z0-9/._-]+[.]json$' "${work}/changes"
  then
    fail "this would change more than new files in events/, so nothing is written"
  fi

  count="$(wc -l < "${work}/changes")"
  run=""
  if [ -n "${GITHUB_RUN_ID:-}" ]; then
    run="${GITHUB_SERVER_URL:-https://github.com}/${GITHUB_REPOSITORY:-}/actions/runs/${GITHUB_RUN_ID}"
  fi
  commit="$(printf 'history: %d new events\n\n%s\n' "${count}" "${run}" |
    git commit-tree "${tree}" -p "${tip}")"
  if git push --quiet --no-follow-tags origin "${commit}:refs/heads/${branch}"; then
    echo "Added ${count} events:"
    cat "${work}/paths"
    exit "${status}"
  fi
  # refused because of another run, or for a reason that stays
  now="$(git ls-remote origin "refs/heads/${branch}" | cut -f1)"
  [ "${now}" != "${tip}" ] || fail "the push to ${branch} was refused"
  echo "Another run was faster: once more (${try})"
  sleep "$((RANDOM % 3 + 1))"
done
fail "other runs were faster ${tries} times"
