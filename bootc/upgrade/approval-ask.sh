#!/bin/bash
# approval-ask.sh OUT [--again | --trial]
#
# Whether the maintainer has to be asked to approve the release that waits, a minor
# (k4all#434). "release-planner.py approval-request" decides, on facts fetched now, and
# says what the two options are. It changes nothing. In the directory OUT:
#
#   decision.json  {ask, candidate, request, close}
#   verdict.json   for the issue of the promotion
#   request.json   what is asked for, and
#   summary.md     what the maintainer reads before the click. Only with ask
#
# A request that cannot be shown is not made. Exit 0 also when nobody has to be asked;
# 1 when a fact is missing.
#
# Needs what promote-facts.sh needs. Environment: GITHUB_REPOSITORY (default
# gpillon/k4all), GITHUB_SERVER_URL (default https://github.com). For the tests: K4ALL_REPO, the tree with releases.yaml
# (default: this one).
set -euo pipefail

REPOSITORY="${GITHUB_REPOSITORY:-gpillon/k4all}"
mkdir -p "$1" && OUT="$(cd "$1" && pwd)"
shift
UPGRADE="$(dirname "$(readlink -f "$0")")"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

planner() { python3 "$UPGRADE/release-planner.py" "$@"; }

bash "$UPGRADE/promote-facts.sh" "$WORK/facts" ||
  echo "approval-ask: a fact is missing" >&2       # the planner says when it needs it
status=0
planner approval-request --facts "$WORK/facts" --now "$(date -u +%FT%TZ)" "$@" \
  ${K4ALL_REPO:+--repo "$K4ALL_REPO"} \
  --output "$OUT/decision.json" --verdict "$OUT/verdict.json" || status=$?
case "$status" in
  0) ;;
  3) exit 0 ;;   # nobody has to be asked
  *) exit "$status" ;;
esac

jq .request "$OUT/decision.json" > "$WORK/request.json"
VERSION="$(jq -r .version "$WORK/request.json")"
gh release view "$VERSION" --repo "$REPOSITORY" --json body --jq .body > "$WORK/notes.md"
planner approval-text --request "$WORK/request.json" --notes "$WORK/notes.md" \
  --url "${GITHUB_SERVER_URL:-https://github.com}/$REPOSITORY" > "$WORK/summary.md"
mv "$WORK/request.json" "$WORK/summary.md" "$OUT/"
