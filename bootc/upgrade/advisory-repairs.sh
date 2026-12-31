#!/bin/bash
# advisory-repairs.sh FACTS OUTPUT
#
# Which critical security advisories of what the nodes run a node patch repairs, for the watch:
# OUTPUT gets {day, advisories: [{advisory, of, waits}]} (release-planner.py critical-advisories).
# FACTS: the directory that bootc/upgrade/watch-facts/ filled. Only with such an advisory it pulls
# main's newest image, some GB, and runs nothing but rpm in it. Exit 1, and no OUTPUT, when that
# is not known.
set -euo pipefail

FACTS="$1" OUTPUT="$2"
UPGRADE="$(dirname "$(readlink -f "$0")")"
IMAGE="ghcr.io/${GITHUB_REPOSITORY_OWNER:-gpillon}/k4all-bootc:main"
DAY="$(date -u +%F)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

planner() { python3 "$UPGRADE/release-planner.py" critical-advisories "$1" --facts "$FACTS" --today "$DAY" "${@:2}"; }

planner found > "$WORK/found.json"
if [ "$(jq length "$WORK/found.json")" -gt 0 ]; then
  docker pull --quiet "$IMAGE" >&2
  docker run --rm --network none --entrypoint rpm "$IMAGE" -qa --qf '%{NAME}\t%{VERSION}-%{RELEASE}\n' \
    > "$WORK/packages"
  docker image rm "$IMAGE" > /dev/null
  jq -Rn '{release: "main", packages: ([inputs / "\t" | {(.[0]): .[1]}] | add)}' "$WORK/packages" \
    > "$WORK/image.json"
  planner repaired --packages "$WORK/image.json" > "$WORK/found.json"
fi
jq -c --arg day "$DAY" '{$day, advisories: .}' "$WORK/found.json" > "$WORK/told.json"
mv "$WORK/told.json" "$OUTPUT"
