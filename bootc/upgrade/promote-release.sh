#!/bin/bash
# promote-release.sh VERSION VERDICT
#
# Promotes the candidate VERSION: it stops being a prerelease and becomes the
# Latest release, with one command, and from then on every node reads its
# upgrade graph. "release-planner.py promote" decides again right before that,
# on facts fetched now: a tag, a block or a red result may be newer than the
# decision that started this job. Afterwards "release-planner.py promoted"
# compares the Latest release and the graph that nodes download with what was
# tested.
#
# It goes back by itself in no case: the verdict says how. VERDICT is written
# when the promotion is done, or when a human must act; a verdict that is
# missing is red.
#
# Needs what promote-facts.sh needs, with contents: write, and curl.
# Environment: GITHUB_REPOSITORY (default gpillon/k4all); K4ALL_REPO, the tree
# with releases.yaml (default: this one), and PROMOTED_WAIT, the seconds
# between two looks at the result (default 10), are for the tests.
set -euo pipefail

VERSION="$1"
VERDICT="$(realpath "$2")"
REPOSITORY="${GITHUB_REPOSITORY:-gpillon/k4all}"
UPGRADE="$(dirname "$(readlink -f "$0")")"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

planner() { python3 "$UPGRADE/release-planner.py" "$@"; }

if [ -z "$VERSION" ]; then
  echo "promote-release: no version" >&2
  exit 1
fi

bash "$UPGRADE/promote-facts.sh" "$WORK/facts" ||
  echo "promote-release: a fact is missing" >&2       # the planner says which
status=0
planner promote --facts "$WORK/facts" --candidate="$VERSION" ${K4ALL_REPO:+--repo "$K4ALL_REPO"} \
  --output "$WORK/decision.json" --verdict "$WORK/verdict.json" || status=$?
if [ "$status" != 0 ]; then
  if [ -f "$WORK/verdict.json" ]; then mv "$WORK/verdict.json" "$VERDICT"; fi
  # 3: somebody made it Latest since the plan
  if [ "$status" = 3 ]; then exit 0; fi
  exit "$status"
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
