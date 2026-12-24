#!/bin/bash
# lab-sync-graph.sh GRAPH PATCH START OUT: what the sync of the cluster patch
# PATCH needs, from an upgrade graph that lists it. Refuses what the lab cannot
# test (lab-sync-checks.py plan), so the workflow runs it before a lab waits.
# LAB_VIA: who will ask for the sync (lab-cluster-sync.sh).
#
# OUT gets sync-graph.json, k4all-release.yaml (the manifest of PATCH, fetched
# from the URL in the graph and checked against its sha256) and, when START is
# not the image release of PATCH, hop-graph.json. Prints the plan, as JSON.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GRAPH=${1:?} VERSION=${2:?} START=${3-} OUT=${4:?}
mkdir -p "$OUT"
rm -f "${OUT:?}/hop-graph.json"
PLAN=$("$HERE/lab-sync-checks.py" plan "$GRAPH" "$VERSION" --from "$START" \
    --via "${LAB_VIA:-command}" -o "$OUT/sync-graph.json" --hop-graph "$OUT/hop-graph.json")
MANIFEST=$(jq -r .manifest <<<"$PLAN")
curl -fsSL --proto '=https' --retry 5 -o "$OUT/k4all-release.yaml" "$MANIFEST" \
    || { echo "cannot fetch the manifest of $VERSION: $MANIFEST" >&2; exit 1; }
"$HERE/lab-sync-checks.py" manifest "$OUT/k4all-release.yaml" "$OUT/sync-graph.json" "$VERSION"
echo "$PLAN"
