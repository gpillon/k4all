#!/bin/bash
# bridge-script.sh GRAPH.json OUT
#
# k4all-bridge.sh as a release publishes it: bootc/scripts/k4all-bridge.sh
# with the index digest of the v2.2.4 bridge that GRAPH.json gives. The
# cluster-patch job of .github/workflows/build.yaml runs it; the release job
# of a release with an image has the same lines in its graph step.
#
# indexDigest, never digest: k4all-upgrade up to v2.6.0 stops in HOLD on a
# release named by digest, so the graph has the bridge's as indexDigest only
# (see build-graph.py). From "digest" jq would print "null", and the bridge
# would fall back to the tag: an empty digest fails here.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GRAPH=${1:?usage: bridge-script.sh GRAPH.json OUT}
OUT=${2:?usage: bridge-script.sh GRAPH.json OUT}

INDEX=$(jq -r '.releases[] | select(.version == "v2.2.4") | .indexDigest' "$GRAPH")
case "$INDEX" in
    sha256:*) ;;
    *) echo "no index digest for the v2.2.4 bridge: '${INDEX}'" >&2; exit 1 ;;
esac
sed "s|@@BRIDGE_DIGEST@@|${INDEX}|" "$HERE/../scripts/k4all-bridge.sh" > "$OUT"
chmod +x "$OUT"
