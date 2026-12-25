#!/bin/bash
# latest-release.sh: what a test of the Latest GitHub release installs.
#
# Prints, for $GITHUB_OUTPUT:
#   latest=vX.Y.Z    the release that GitHub marks as Latest
#   install=vX.Y.Z   the release whose image and ISOs to take: Latest itself or,
#                    when Latest is a cluster patch, which has none, its image
#                    release
#   sync=vX.Y.Z      that cluster patch, to sync on it; else empty
#
# Exit 1, and nothing printed, when Latest is not a k4all release, or its own
# upgrade graph does not say what to install (`release-planner.py
# install-and-sync` has the rules).
#
# Environment: GH_TOKEN; REPOSITORY (default: GITHUB_REPOSITORY, else
# gpillon/k4all); RATE_LIMIT_NOTE (github_api.py).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPOSITORY="${REPOSITORY:-${GITHUB_REPOSITORY:-gpillon/k4all}}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

api() { python3 "$HERE/github_api.py" "repos/${REPOSITORY}/$1"; }
planner() { python3 "$HERE/release-planner.py" "$@"; }

api releases/latest > "$work/latest.json"
latest="$(planner latest --tag "$(jq -er .tag_name "$work/latest.json")")"
api 'releases?per_page=100' > "$work/releases.json"
# its own graph, by its tag: only that one lists it for sure
curl -fsSL --proto '=https' --retry 5 --retry-max-time 180 --max-time 60 -o "$work/graph.json" \
  "https://github.com/${REPOSITORY}/releases/download/${latest}/upgrade-graph.json" ||
  { echo "could not fetch the upgrade graph of ${latest}, the Latest release" >&2; exit 1; }
found="$(planner install-and-sync --release "$latest" --graph "$work/graph.json" --releases "$work/releases.json")"
printf 'latest=%s\n%s\n' "$latest" "$found"
