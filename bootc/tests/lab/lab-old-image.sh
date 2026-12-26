#!/bin/bash
# lab-old-image.sh FACTS        during a hop: every LOOK_EVERY seconds, until it is stopped, ask
#                               the cluster for its nodes, its pods and its release manifest
# lab-old-image.sh FACTS last   one more look, and the cluster's warnings, when the hop is over
#
# A row in FACTS/old-image.jsonl for each look, also for one without an answer.
# lab-old-image-checks.py judges them later: whether the new components run on the nodes that
# still have the old image. This only reads: the hop goes on as it does for a user.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
: "${CLUSTER_DIR:?}"
FACTS=${1:?} ANSWER="$CLUSTER_DIR/old-image.$$"
mkdir -p "$FACTS"

get() { # WHAT ARGS...: kubectl's answer in ANSWER, and nothing when it is not a whole one
    timeout -k 2 "${LOOK_TIMEOUT:-20}" "$HERE/lab-cluster.sh" ssh control \
        "sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl get $* -A -o json" </dev/null >"$ANSWER" 2>/dev/null \
        || : >"$ANSWER"
}
look() {
    local at
    at=$(date -u +%FT%TZ)       # before the question: what comes after it is not in the answer
    get nodes,releasemanifests,pods
    "$HERE/lab-old-image-checks.py" look "$FACTS" "$ANSWER" "$at"
}

if [ "${2:-}" = last ]; then
    LOOK_TIMEOUT="${LOOK_TIMEOUT:-10}"
    look
    get events --field-selector type=Warning
    [ ! -s "$ANSWER" ] || cp "$ANSWER" "$FACTS/old-image-events.json"
    rm -f "$ANSWER"
    exit 0
fi
while :; do
    look
    sleep "${LOOK_EVERY:-15}"
done
