#!/bin/bash
# promote-facts.sh OUT [next]
#
# The facts of "release-planner.py promote" and "lab-due", in the directory OUT
# (release_planner/promotion.py and lab_gate.py say what each file has):
# GitHub's releases, the tags and, for each published prerelease with a final
# name, its assets, its upgrade graph, its manifest, the check results that the
# build of its tag and its restore test left, and the lab runs since its publication with their
# results; for the Latest release its assets, its manifest and the records of
# its promotions; the upgrade graph that nodes download now; and for each release that
# the prerelease is compared with ("release-planner.py lab-since": Latest, and an older
# one) its assets, its manifest, and GitHub's comparison of the k4all-operator of the two, when they have not the
# same one, and of their images, when the prerelease has one. For
# the maintainer's yes to a minor (release_planner/approval.py): the commit of the
# prerelease's tag, the protection of the environment, and the requests that runs of
# approval.yaml left, with their reviews. Whether that commit is on main's own line, and
# for a patch of the stream before a minor that was given up where its commits come from
# (branch-facts.py): only a person promotes what does not come from main. A file is there
# only when its fetch succeeded: the planner turns a gap into a red reason, or into a lab
# test with Cilium too. What an earlier run left in OUT is taken away first. Exit 1 when
# something is missing.
#
# With "next" only what says which release is on its way: the releases, the tags
# and the assets of each of those prereleases; whether the Latest release has the rules
# for a patch of an older stream; the change fragments of what this checkout ships and no
# image has; and branch-facts.py of this checkout, when its releases.yaml prepares such a
# patch. For "release-planner.py next-release" and "take-over" (k4all#255).
#
# It only reads. Needs gh (GH_TOKEN with contents: read and actions: read), curl,
# git in a checkout of the repository, python3 and jq.
# Environment: GITHUB_REPOSITORY (default gpillon/k4all), and GITHUB_RUN_ID, the run
# it is in, or nothing. For the tests: K4ALL_REPO, the tree with releases.yaml (default:
# this one), and BRANCH_FACTS_REPO, the repository of branch-facts.py (default: this one).
#
# The graph that nodes download is no gap when nobody could fetch it: no exit 1. The
# planner says so, and it is no fault of a release.
set -uo pipefail

mkdir -p "$1" && OUT="$(cd "$1" && pwd)" || exit 1
UPGRADE="$(cd "$(dirname "$0")" && pwd)"
REPOSITORY="${GITHUB_REPOSITORY:-gpillon/k4all}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
status=0

# A fact of an earlier run is no answer of today, and nobody could tell the two apart. Only
# what this script writes: a person names the directory.
rm -rf "$OUT"/{releases,tags,older-stream,fragments,branch}.json "$OUT/approval" \
  "$OUT"/v*/{release,commit,on-main,branch,upgrade-graph}.json "$OUT"/v*/k4all-release.yaml \
  "$OUT"/v*/{records,since,results,lab} || exit 1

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
    [ "$check" != restore ] || continue   # restored() has it
    cp "$dir/$check.json" "$2/$check.json" || return 1
  done
}

# restored TAG TIME DIR: the result that the newest restore test of the tag left since
# TIME, as DIR/restore.json. None is no failure, as in results(). Nothing is asked about
# a release that does not need the test.
restored() {
  local run needed
  needed="$(python3 "$UPGRADE/release-planner.py" restore-due "$1" --needed \
    ${K4ALL_REPO:+--repo "$K4ALL_REPO"} 2> /dev/null)" || return 1
  [ "$needed" = yes ] || return 0
  run="$(gh api --paginate \
    "repos/$REPOSITORY/actions/workflows/restore-test.yaml/runs?branch=main&created=%3E%3D$2&per_page=100" \
    --jq '.workflow_runs[] | select(.event | IN("workflow_run", "workflow_dispatch")) |
          {id, display_title}' |
    jq -rs --arg title "Restore test of $1" \
      '[.[] | select(.display_title == $title) | .id] | max // empty')" || return 1
  [ -n "$run" ] || return 0
  gh api "repos/$REPOSITORY/actions/runs/$run/artifacts?name=check-result-restore" \
    --jq '.artifacts[] | select(.expired | not) | .name' > "$WORK/left" || return 1
  [ -s "$WORK/left" ] || return 0
  rm -rf "$WORK/artifacts"
  gh run download "$run" --repo "$REPOSITORY" --name check-result-restore \
    --dir "$WORK/artifacts" && cp "$WORK/artifacts/restore.json" "$3/restore.json"
}

# all_results TAG TIME DIR: both
all_results() {
  results "$1" "$3" && restored "$1" "$2" "$3"
}

# published_at TAG: when its release was published
published_at() {
  jq -r --arg tag "$1" 'first(.[] | select(.tagName == $tag and (.isDraft | not))) | .publishedAt' \
    "$OUT/releases.json"
}

# lab TAG TIME DIR: the runs of lab.yaml since TIME, as DIR/runs.json, and of each
# that may be a test of TAG its lab.json, as DIR/ID.json, or its jobs, as
# DIR/ID-jobs.json, when it did not end yet: the planner knows which ones count.
# All of it or nothing: a result that was not fetched is not one that the run did
# not leave.
lab() {
  local run
  gh api --paginate "repos/$REPOSITORY/actions/workflows/lab.yaml/runs?created=%3E%3D$2&per_page=100" \
    --jq '.workflow_runs[] | {id, display_title, event, head_branch, status, conclusion,
          run_attempt, run_started_at, updated_at, html_url}' | jq -s . > "$3/runs.json" || return 1
  for run in $(jq -r --arg tag "$1" '.[] | select(.event == "workflow_dispatch" and
      .head_branch == "main" and (.display_title | contains($tag))) | "\(.id):\(.status)"' \
      "$3/runs.json"); do
    if [ "${run#*:}" != completed ]; then
      run="${run%%:*}"
      gh api "repos/$REPOSITORY/actions/runs/$run/jobs?per_page=100" \
        --jq '.jobs | map({name, labels, runner_name, status})' > "$3/$run-jobs.json" || return 1
      continue
    fi
    run="${run%%:*}"
    gh api "repos/$REPOSITORY/actions/runs/$run/artifacts?name=check-result-lab" \
      --jq '.artifacts[] | select(.expired | not) | .name' > "$WORK/left" || return 1
    [ -s "$WORK/left" ] || continue
    rm -rf "$WORK/artifacts"
    gh run download "$run" --repo "$REPOSITORY" --name check-result-lab \
      --dir "$WORK/artifacts" || return 1
    [ ! -f "$WORK/artifacts/lab.json" ] || cp "$WORK/artifacts/lab.json" "$3/$run.json" || return 1
  done
}

# all_or_nothing DIR WHAT COMMAND...: the files that the command, which gets one
# more argument, puts into that directory; as DIR, if it succeeded
all_or_nothing() {
  local dir="$OUT/$1" what="$2"
  shift 2
  rm -rf "$WORK/dir" && mkdir "$WORK/dir"
  if "$@" "$WORK/dir"; then
    mkdir -p "$(dirname "$dir")" && mv "$WORK/dir" "$dir"
  else
    echo "promote-facts: no $what" >&2
    status=1
  fi
}

# manifest TAG: the release manifest that TAG publishes. A release with an image
# has it in the image, and no asset.
manifest() {
  if jq -e 'any(.assets[]; .name == "k4all-release.yaml")' "$OUT/$1/release.json" > /dev/null; then
    gh release download "$1" --repo "$REPOSITORY" --pattern k4all-release.yaml --output -
  else
    gh api -H "Accept: application/vnd.github.raw+json" \
      "repos/$REPOSITORY/contents/bootc/overlay/usr/local/share/k4all-release.yaml?ref=$1"
  fi
}

# operator_of TAG: the version of k4all-operator in its release manifest, or
# nothing: what is no version gets into no address of GitHub.
operator_of() {
  python3 -c 'import sys, yaml
print(yaml.safe_load(sys.stdin)["spec"]["components"]["k4all-operator"]["version"] or "")' \
    < "$OUT/$1/k4all-release.yaml" 2> /dev/null | grep -Ex '[0-9A-Za-z][0-9A-Za-z.-]*'
}

# compared REPOSITORY FROM TO: what changed between two tags
compared() {
  [ -n "$2" ] && [ -n "$3" ] || return 1
  gh api "repos/$1/compare/$2...$3" |
    jq --arg from "$2" --arg to "$3" '{from: $from, to: $to, status,
      files: [.files[] | {filename, previous_filename, patch}]}'
}

# since TAG LATEST: what differs between TAG and each release that it is compared with
since() {
  local release image from to
  if ! python3 "$UPGRADE/release-planner.py" lab-since --graph "$OUT/$1/upgrade-graph.json" \
      --version "$1" --latest "$2" > "$WORK/since"; then
    echo "promote-facts: nothing to compare $1 with" >&2
    status=1
    return
  fi
  while read -r release image <&3; do
    [ -e "$OUT/$release/k4all-release.yaml" ] ||
      { keep "$release/release.json" assets "$release" &&
        keep "$release/k4all-release.yaml" manifest "$release"; }
    from="$(operator_of "$release")"
    to="$(operator_of "$1")"
    [ "$from" = "$to" ] || keep "$1/since/$release/operator.json" \
      compared gpillon/k4all-operator "$from" "$to"
    [ "$image" = - ] || keep "$1/since/$release/image.json" compared "$REPOSITORY" "$image" "$1"
  done 3< "$WORK/since"
}

commit() {
  gh api "repos/$REPOSITORY/commits/refs/tags/$1" --jq '{sha}'
}

# on_main TAG: whether the commit of TAG is on main's own line. A merge of its branch puts it
# into the history of main, and not on that line: GitHub's comparison cannot tell the two apart.
on_main() {
  local main=refs/remotes/origin/main deeper=() line found=false
  [ "$(git rev-parse --is-shallow-repository)" = false ] || deeper=(--unshallow)
  git fetch --quiet --no-tags "${deeper[@]}" origin "+refs/heads/main:$main" &&
    [ "$(git rev-parse --is-shallow-repository)" = false ] &&
    line="$(git rev-list --first-parent "$main")" && [ -n "$line" ] || return 1
  if grep -qxF "$(jq -r .sha "$OUT/$1/commit.json")" <<< "$line"; then found=true; fi
  jq -n --argjson found "$found" '{onMain: $found}'
}

# environment: how the environment is protected in which a job waits for the
# maintainer's yes, without the names of people. null when GitHub does not have it.
environment() {
  if gh api "repos/$REPOSITORY/environments/release-approval" \
      > "$WORK/environment" 2> "$WORK/error"; then
    jq '{name, can_admins_bypass, protection_rules: [.protection_rules[] |
      {type} + if .type == "required_reviewers" then {reviewers: [.reviewers[].type]} else {} end]}' \
      "$WORK/environment"
  elif grep -q 'HTTP 404' "$WORK/error"; then
    echo null
  else
    cat "$WORK/error" >&2
    return 1
  fi
}

# requests DIR: the runs of approval.yaml on main that asked for a yes, as
# DIR/runs.json, with what each asked for, DIR/ID-request.json, and its reviews,
# DIR/ID-reviews.json. An artifact can have any name, in a fork too: the run says
# which workflow it is. Only a first attempt asks, and its end does not move with a
# re-run: the day of a rejection.
requests() {
  local run
  gh api --paginate "repos/$REPOSITORY/actions/artifacts?name=release-request&per_page=100" \
    --jq '.artifacts[] | select(.expired | not) | .workflow_run | select(.head_branch == "main") | .id' \
    > "$WORK/asked" || return 1
  : > "$WORK/runs"
  for run in $(sort -u "$WORK/asked"); do
    gh api "repos/$REPOSITORY/actions/runs/$run/attempts/1" > "$WORK/run" || return 1
    jq -e '.path == ".github/workflows/approval.yaml" and .head_branch == "main" and
      (.event | IN("schedule", "workflow_dispatch"))' "$WORK/run" > /dev/null || continue
    jq -c --arg own "${GITHUB_RUN_ID:-}" '{id, path, event, head_branch, status, created_at,
      updated_at, html_url, own: ("\(.id)" == $own)}' "$WORK/run" >> "$WORK/runs" || return 1
    gh api "repos/$REPOSITORY/actions/runs/$run/approvals" \
      --jq '[.[] | {state, by: .user.type, environments: [.environments[].name]}]' \
      > "$1/$run-reviews.json" || return 1
    rm -rf "$WORK/artifacts"
    gh run download "$run" --repo "$REPOSITORY" --name release-request \
      --dir "$WORK/artifacts" || return 1
    cp "$WORK/artifacts/request.json" "$1/$run-request.json" || return 1
  done
  jq -s . "$WORK/runs" > "$1/runs.json"
}

assets() {
  gh api "repos/$REPOSITORY/releases/tags/$1" \
    --jq '{assets: [.assets[] | {name, state, digest, created_at}]}'
}

# branch_of LATEST TAG: where the commits of TAG come from
branch_of() {
  git fetch --quiet --no-tags origin "+refs/tags/$2:refs/tags/$2" &&
    python3 "$UPGRADE/branch-facts.py" "$1" "refs/tags/$2"
}

# older_stream ARG...: the releases that have to come from a branch, one in a line of
# $WORK/older
older_stream() {
  python3 "$UPGRADE/release-planner.py" older-stream --facts "$OUT" "$@" \
    ${K4ALL_REPO:+--repo "$K4ALL_REPO"} > "$WORK/older" ||
    { echo "promote-facts: cannot tell which release comes from a branch" >&2 && status=1; }
}

# older_stream_after TAG: whether a branch that starts at TAG has the rules for a patch of
# an older stream: such a patch is built with the code of its branch
older_stream_after() {
  local has
  if gh api "repos/$REPOSITORY/contents/bootc/upgrade/release_planner/older_stream.py?ref=$1" \
      --jq .sha > /dev/null 2> "$WORK/error"; then
    has=true
  elif grep -q 'HTTP 404' "$WORK/error"; then
    has=false
  else
    cat "$WORK/error" >&2
    return 1
  fi
  jq -n --arg tag "$1" --argjson has "$has" '{latest: $tag, olderStream: $has}'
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
    keep older-stream.json older_stream_after "$(final .isLatest)"
    keep fragments.json python3 "$UPGRADE/branch-facts.py" --fragments "$(final .isLatest)" HEAD
    older_stream --unpublished
    [ ! -s "$WORK/older" ] ||
      keep branch.json python3 "$UPGRADE/branch-facts.py" "$(final .isLatest)" HEAD
    exit "$status"
  fi
  latest=""
  for tag in $(final .isLatest); do
    latest="$tag"
    keep "$tag/release.json" assets "$tag" || continue
    keep "$tag/k4all-release.yaml" manifest "$tag"
    if jq -e 'any(.assets[]; .name | test("^promotion.*\\.json$"))' "$OUT/$tag/release.json" \
        > /dev/null; then
      gh release download "$tag" --repo "$REPOSITORY" --pattern 'promotion*.json' \
        --dir "$OUT/$tag/records" || status=1
    fi
  done
  rm -f "$OUT/nodes-graph.json"
  if curl -fsSL --retry 2 --max-time 60 -o "$WORK/graph" \
      "https://github.com/$REPOSITORY/releases/latest/download/upgrade-graph.json" &&
      [ -s "$WORK/graph" ]; then
    mv "$WORK/graph" "$OUT/nodes-graph.json"
  else
    echo "promote-facts: could not see which upgrade graph nodes download" >&2
  fi
  older_stream
  # Only what can be a candidate at all; the planner decides.
  for tag in $(final '.isPrerelease and (.isDraft | not)'); do
    keep "$tag/release.json" assets "$tag" && keep "$tag/k4all-release.yaml" manifest "$tag"
    keep "$tag/commit.json" commit "$tag" && keep "$tag/on-main.json" on_main "$tag"
    if grep -qxF "$tag" "$WORK/older"; then
      keep "$tag/branch.json" branch_of "$latest" "$tag"
    fi
    keep "$tag/upgrade-graph.json" gh release download "$tag" --repo "$REPOSITORY" \
      --pattern upgrade-graph.json --output - && since "$tag" "$latest"
    all_or_nothing "$tag/results" "results of $tag" all_results "$tag" "$(published_at "$tag")"
    all_or_nothing "$tag/lab" "lab runs of $tag" lab "$tag" "$(published_at "$tag")"
  done
fi
keep approval/environment.json environment
all_or_nothing approval/requests "requests for approval" requests
exit "$status"
