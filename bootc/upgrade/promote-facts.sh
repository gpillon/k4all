#!/bin/bash
# promote-facts.sh OUT [next]
#
# The facts of "release-planner.py promote", in the directory OUT
# (release_planner/promotion.py says what each file has): GitHub's releases,
# the tags and, for each published prerelease with a final name, its assets, its
# upgrade graph and the check results that the build of its tag left; for the
# Latest release its assets and the records of its promotions. A file is there
# only when its fetch succeeded: the planner turns a gap into a red reason. Exit
# 1 when something is missing.
#
# With "next" only what says which release is on its way: the releases, the tags
# and the assets of each of those prereleases. For "release-planner.py
# next-release" and "take-over" (k4all#255).
#
# It only reads. Needs gh (GH_TOKEN with contents: read and actions: read),
# git in a checkout of the repository, and jq.
# Environment: GITHUB_REPOSITORY (default gpillon/k4all).
set -uo pipefail

mkdir -p "$1" && OUT="$(cd "$1" && pwd)" || exit 1
REPOSITORY="${GITHUB_REPOSITORY:-gpillon/k4all}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
status=0

# keep FILE COMMAND...: the command's output as FILE, if it succeeded
keep() {
  local file="$OUT/$1"
  shift
  if "$@" > "$WORK/part" && [ -s "$WORK/part" ]; then
    mkdir -p "$(dirname "$file")" && mv "$WORK/part" "$file"
  else
    echo "promote-facts: no ${file#"$OUT/"}" >&2
    status=1
    return 1
  fi
}

tags() {
  git ls-remote --tags --refs origin 'v*' | sed 's#^.*refs/tags/##' | jq -R . | jq -s .
}

# results TAG DIR: the results that the newest build of the tag left, as
# DIR/CHECK.json. None is no failure: the planner says which one is missing.
results() {
  local run names dir check
  run="$(gh api "repos/$REPOSITORY/actions/workflows/build.yaml/runs?branch=$1&event=push&per_page=1" \
    --jq '.workflow_runs[0].id // empty')" || return 1
  [ -n "$run" ] || return 0
  names="$(gh api --paginate "repos/$REPOSITORY/actions/runs/$run/artifacts?per_page=100" \
    --jq '.artifacts[] | select(.expired | not) | .name | select(startswith("check-result-"))')" ||
    return 1
  [ -n "$names" ] || return 0
  rm -rf "$WORK/artifacts"
  gh run download "$run" --repo "$REPOSITORY" --pattern 'check-result-*' \
    --dir "$WORK/artifacts" || return 1
  for dir in "$WORK"/artifacts/check-result-*/; do
    check="$(basename "$dir")" && check="${check#check-result-}"
    cp "$dir/$check.json" "$2/$check.json" || return 1
  done
}

assets() {
  gh api "repos/$REPOSITORY/releases/tags/$1" \
    --jq '{assets: [.assets[] | {name, state, digest, created_at}]}'
}

# final KIND: the tags with a final name of the releases that jq's KIND takes
final() {
  jq -r ".[] | select($1) | .tagName" "$OUT/releases.json" |
    grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$'
}

keep tags.json tags
if keep releases.json gh release list --repo "$REPOSITORY" --limit 1000 \
    --json tagName,isDraft,isPrerelease,isLatest,publishedAt; then
  if [ "${2:-}" = next ]; then
    for tag in $(final '.isPrerelease and (.isDraft | not)'); do
      keep "$tag/release.json" assets "$tag"
    done
    exit "$status"
  fi
  for tag in $(final .isLatest); do
    keep "$tag/release.json" assets "$tag" || continue
    if jq -e 'any(.assets[]; .name | test("^promotion.*\\.json$"))' "$OUT/$tag/release.json" \
        > /dev/null; then
      gh release download "$tag" --repo "$REPOSITORY" --pattern 'promotion*.json' \
        --dir "$OUT/$tag/records" || status=1
    fi
  done
  # Only what can be a candidate at all; the planner decides.
  for tag in $(final '.isPrerelease and (.isDraft | not)'); do
    keep "$tag/release.json" assets "$tag"
    keep "$tag/upgrade-graph.json" gh release download "$tag" --repo "$REPOSITORY" \
      --pattern upgrade-graph.json --output -
    rm -rf "$WORK/results" && mkdir "$WORK/results"
    if results "$tag" "$WORK/results"; then
      mkdir -p "$OUT/$tag" && mv "$WORK/results" "$OUT/$tag/results"
    else
      echo "promote-facts: no results of $tag" >&2
      status=1
    fi
  done
fi
exit "$status"
