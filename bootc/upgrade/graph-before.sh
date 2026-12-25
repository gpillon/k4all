#!/bin/bash
# graph-before.sh OUT
#
# The graph before the release being built, written to OUT: the
# upgrade-graph.json of the Latest GitHub release, the one every node reads,
# without the cluster patches newer than VERSION (`release-path.py before`).
# For a release cut from main that is all of it.
#
# release-graph.sh builds the graph of a release on it. The release job of a
# cluster patch asks for it again before it publishes, and stops when it is
# no longer the one its graph was built on.
#
# Environment: GITHUB_REPOSITORY (default gpillon/k4all), PREVIOUS_GRAPH (a
# file to read in place of the download), VERSION (the release being built;
# without it OUT is the Latest release's graph as it is).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT=${1:?usage: graph-before.sh OUT}
REPOSITORY="${GITHUB_REPOSITORY:-gpillon/k4all}"

LATEST="${PREVIOUS_GRAPH:-}"
if [ -z "$LATEST" ]; then
    WORK="$(mktemp -d)"
    trap 'rm -rf "$WORK"' EXIT
    LATEST="$WORK/latest-graph.json"
    URL="https://github.com/${REPOSITORY}/releases/latest/download/upgrade-graph.json"
    echo "the graph before: ${URL}" >&2
    curl -fsSL --retry 5 -o "$LATEST" "$URL"
fi

if [ -n "${VERSION:-}" ]; then
    python3 "$HERE/release-path.py" before "$LATEST" --version "$VERSION" -o "$OUT" >&2
else
    cp -f "$LATEST" "$OUT"
fi
