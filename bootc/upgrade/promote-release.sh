#!/bin/bash
# promote-release.sh VERSION KIND VERDICT
#
# Promotes the candidate VERSION: it stops being a prerelease and becomes the
# Latest release, with one command, and from then on every node reads its
# upgrade graph. "release-planner.py promote" decides again right before that,
# on facts fetched now: a tag, a block or a red result may be newer than the
# decision that started this job. Afterwards "release-planner.py promoted"
# compares the Latest release and the graph that nodes download with what was
# tested. KIND: what started the run: schedule, dispatch, or approved for the job of
# approval.yaml after the click. For that one the planner looks for the review of this
# run too, and compares what was approved with what is there now.
#
# The same command changes the text of the release: "In test" goes away, and it
# says what was tested ("release-planner.py release-text promoted"). A text that
# cannot be read stops the promotion before any change.
#
# Before the change it leaves a record of the promotion on the release, the
# asset promotion-TIME.json: the schedule never promotes a release that has one,
# so a release that a person takes back stays back. No record, no change. When
# the script stops between the two, a dispatch finishes the promotion, and leaves
# a record of its own: by then the release can have other assets.
#
# It goes back by itself in no case: the verdict says how. A red VERDICT is there
# before the change, for a run that ends in the middle; the last look replaces
# it. GitHub needs a while until every address gives the new release, so for ten
# minutes this only says that it is not seen yet. A verdict that is missing is
# red.
#
# Needs what promote-facts.sh needs, with contents: write, and curl.
# Environment: GITHUB_REPOSITORY (default gpillon/k4all). For the tests: RUN_URL
# (default: the workflow run it runs in), K4ALL_REPO, the tree with
# releases.yaml (default: this one), PROMOTED_WAIT, the seconds between two looks
# at the result (default 20), and PROMOTED_LIMIT, the seconds until the last one
# (default 600). DECISION: a file that gets a copy of the decision.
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
  schedule | dispatch | approved) ;;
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
if [ -n "${DECISION:-}" ]; then cp "$WORK/decision.json" "$DECISION"; fi
if [ "$status" != 0 ]; then
  if [ -f "$WORK/verdict.json" ]; then mv "$WORK/verdict.json" "$VERDICT"; fi
  # 3: nothing to do any more, as when somebody made it Latest since the plan
  if [ "$status" = 3 ]; then exit 0; fi
  exit "$status"
fi

if ! gh release view "$VERSION" --repo "$REPOSITORY" --json body --jq .body > "$WORK/body.md" ||
    ! planner release-text promoted --decision "$WORK/decision.json" \
      < "$WORK/body.md" > "$WORK/notes.md"; then
  echo "promote-release: no text for the release, so $VERSION is not changed" >&2
  exit 1
fi

RECORD="$WORK/promotion-${NOW//:/}.json"
jq --arg time "$NOW" --arg run "$RUN_URL" '{version, time: $time, run: $run, assets}' \
  "$WORK/decision.json" > "$RECORD"
if ! gh release upload "$VERSION" "$RECORD" --repo "$REPOSITORY"; then
  echo "promote-release: no record, so $VERSION is not changed" >&2
  exit 1
fi

planner promoted --began --decision "$WORK/decision.json" --verdict "$VERDICT"

# --verify-tag checks nothing without --tag: with both, gh stops when the tag
# is not in the repository. An error does not say that nothing changed: look.
gh release edit "$VERSION" --repo "$REPOSITORY" --tag "$VERSION" --verify-tag \
  --prerelease=false --latest --notes-file "$WORK/notes.md" ||
  echo "promote-release: GitHub answered with an error; looking at what it did" >&2

END=$((SECONDS + ${PROMOTED_LIMIT:-600}))
while :; do
  sleep "${PROMOTED_WAIT:-20}"
  rm -f "${WORK:?}"/{latest,graph,verdict}.json
  timeout 60 gh api "repos/$REPOSITORY/releases/latest" > "$WORK/latest.json" || true
  curl -fsSL --max-time 60 -o "$WORK/graph.json" \
    "https://github.com/$REPOSITORY/releases/latest/download/upgrade-graph.json" || true
  status=0
  planner promoted --decision "$WORK/decision.json" --latest "$WORK/latest.json" \
    --graph "$WORK/graph.json" --verdict "$WORK/verdict.json" \
    > "$WORK/report" 2> "$WORK/errors" || status=$?
  if [ "$status" = 0 ] || [ "$SECONDS" -ge "$END" ]; then break; fi
  echo "promote-release: $VERSION is not seen yet by every address of GitHub: looking again" >&2
done
cat "$WORK/report"
cat "$WORK/errors" >&2
mv "$WORK/verdict.json" "$VERDICT"
exit "$status"
