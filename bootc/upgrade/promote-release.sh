#!/bin/bash
# promote-release.sh VERSION KIND VERDICT
#
# Promotes the candidate VERSION: it stops being a prerelease and becomes the
# Latest release, with one command, and from then on every node reads its
# upgrade graph. "release-planner.py promote" decides again right before that,
# on facts fetched now: a tag, a block or a red result may be newer than the
# decision that started this job. Afterwards "release-planner.py promoted"
# compares the Latest release and the graph that nodes download with what was
# tested. KIND: what started the run, schedule or dispatch.
#
# Before the change it leaves the record of the promotion on the release, the
# asset promotion.json: the schedule never promotes a release that has one, so a
# release that a person takes back stays back. No record, no change. When the
# script stops between the two, a dispatch finishes the promotion. The record of
# the first promotion stays: to replace it, it would have to be deleted first.
#
# It goes back by itself in no case: the verdict says how. VERDICT is written
# when the promotion is done, or when a human must act; a verdict that is
# missing is red.
#
# Needs what promote-facts.sh needs, with contents: write, and curl.
# Environment: GITHUB_REPOSITORY (default gpillon/k4all). For the tests: RUN_URL
# (default: the workflow run it runs in), K4ALL_REPO, the tree with
# releases.yaml (default: this one), and PROMOTED_WAIT, the seconds between two
# looks at the result (default 10).
set -euo pipefail

VERSION="$1"
KIND="$2"
VERDICT="$(realpath "$3")"
REPOSITORY="${GITHUB_REPOSITORY:-gpillon/k4all}"
RUN_URL="${RUN_URL:-${GITHUB_SERVER_URL}/${REPOSITORY}/actions/runs/${GITHUB_RUN_ID}}"
UPGRADE="$(dirname "$(readlink -f "$0")")"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

planner() { python3 "$UPGRADE/release-planner.py" "$@"; }

if [ -z "$VERSION" ]; then
  echo "promote-release: no version" >&2
  exit 1
fi
case "$KIND" in
  schedule | dispatch) ;;
  *)
    echo "promote-release: a run of the kind '$KIND' changes nothing" >&2
    exit 1
    ;;
esac

bash "$UPGRADE/promote-facts.sh" "$WORK/facts" ||
  echo "promote-release: a fact is missing" >&2       # the planner says which
status=0
NOW="$(date -u +%FT%TZ)"
planner promote --facts "$WORK/facts" --candidate="$VERSION" --kind "$KIND" --now "$NOW" \
  ${K4ALL_REPO:+--repo "$K4ALL_REPO"} \
  --output "$WORK/decision.json" --verdict "$WORK/verdict.json" || status=$?
if [ "$status" != 0 ]; then
  if [ -f "$WORK/verdict.json" ]; then mv "$WORK/verdict.json" "$VERDICT"; fi
  # 3: nothing to do any more, as when somebody made it Latest since the plan
  if [ "$status" = 3 ]; then exit 0; fi
  exit "$status"
fi

# Never --clobber: it deletes the old record before it uploads the new one.
if [ "$(jq .recorded "$WORK/decision.json")" != true ]; then
  jq --arg time "$NOW" --arg run "$RUN_URL" '{version, time: $time, run: $run, assets}' \
    "$WORK/decision.json" > "$WORK/promotion.json"
  if ! gh release upload "$VERSION" "$WORK/promotion.json" --repo "$REPOSITORY"; then
    # An upload that stalled keeps the name, and the release does not list it.
    echo "promote-release: no record, so $VERSION is not changed. If GitHub says that" \
      "promotion.json exists, find its id in repos/$REPOSITORY/releases/RELEASE_ID/assets" \
      "and delete repos/$REPOSITORY/releases/assets/ID" >&2
    exit 1
  fi
fi

# --verify-tag checks nothing without --tag: with both, gh stops when the tag
# is not in the repository.
gh release edit "$VERSION" --repo "$REPOSITORY" --tag "$VERSION" --verify-tag \
  --prerelease=false --latest

# GitHub needs a moment until every address gives the new release.
for _ in 1 2 3 4 5 6; do
  sleep "${PROMOTED_WAIT:-10}"
  if gh api "repos/$REPOSITORY/releases/latest" > "$WORK/latest.json" &&
      curl -fsSL --retry 3 --max-time 60 -o "$WORK/graph.json" \
        "https://github.com/$REPOSITORY/releases/latest/download/upgrade-graph.json" &&
      planner promoted --decision "$WORK/decision.json" --latest "$WORK/latest.json" \
        --graph "$WORK/graph.json" --verdict "$VERDICT" > "$WORK/report" 2> "$WORK/errors"; then
    cat "$WORK/report"
    exit 0
  fi
done
cat "$WORK/report" || true          # the last look; none when nothing could be read
cat "$WORK/errors" >&2 || true
echo "promote-release: $VERSION was made Latest, but GitHub does not give what was tested" >&2
exit 1
