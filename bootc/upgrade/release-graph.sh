#!/bin/bash
# release-graph.sh OUT [build-graph.py arguments...]
#
# The upgrade-graph.json of a release, written to OUT, the same way wherever
# the release workflow builds it (.github/workflows/build.yaml):
#   - before the long jobs of a tag, without digests: a graph that cannot be
#     published stops the build in minutes, not after the ISOs;
#   - in the release job of a release with an image;
#   - in the cluster-patch job, with the manifest of the cluster patch.
#
# The cluster patches before this release keep the manifest URL and the
# sha256 the graph before gave them (k4all#300): build-graph.py copies them
# from that graph, and `release-path.py carried` then fails when one of them
# is gone or changed. The graph before is the upgrade-graph.json of the
# Latest GitHub release, the one every node reads; PREVIOUS_GRAPH names a
# file to use instead.
#
# With no cluster patch in releases.yaml and none in the graph before (every
# release up to v2.8.0) OUT is what build-graph.py writes without these
# arguments.
#
# Environment: GITHUB_REPOSITORY (default gpillon/k4all), IMAGE_NAME (default
# ghcr.io/<owner>/k4all-bootc), PREVIOUS_GRAPH (default: downloaded),
# RELEASES_YAML (default: the releases.yaml next to this script), VERSION
# (the release being built: the graph before it has no cluster patch newer
# than it, see `release-path.py before`; default: the graph as it is).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT=${1:?usage: release-graph.sh OUT [build-graph.py arguments...]}
shift
REPOSITORY="${GITHUB_REPOSITORY:-gpillon/k4all}"
IMAGE="${IMAGE_NAME:-ghcr.io/${REPOSITORY%%/*}/k4all-bootc}"

PREVIOUS="${PREVIOUS_GRAPH:-}"
if [ -z "$PREVIOUS" ]; then
    # Not next to OUT: that directory holds the assets of the release.
    PREVIOUS="$(mktemp -d)/previous-graph.json"
    URL="https://github.com/${REPOSITORY}/releases/latest/download/upgrade-graph.json"
    echo "the graph before: ${URL}" >&2
    curl -fsSL --retry 5 -o "$PREVIOUS" "$URL"
fi

if [ -n "${VERSION:-}" ]; then
    BEFORE="$(mktemp -d)/graph-before.json"
    python3 "$HERE/release-path.py" before "$PREVIOUS" --version "$VERSION" -o "$BEFORE"
    PREVIOUS=$BEFORE
fi

python3 "$HERE/build-graph.py" "${RELEASES_YAML:-$HERE/releases.yaml}" \
    --image "$IMAGE" --repository "$REPOSITORY" \
    --previous-graph "$PREVIOUS" --require-manifests "$@" -o "$OUT"
python3 "$HERE/release-path.py" carried "$OUT" "$PREVIOUS"
