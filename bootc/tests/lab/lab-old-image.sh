#!/bin/bash
# lab-old-image.sh FACTS        during a hop: every LOOK_EVERY seconds, until it is stopped, ask
#                               the cluster for its nodes, its pods and its release manifest
# lab-old-image.sh FACTS last   one more look, and the cluster's warnings, when the hop is over.
#                               Only this look may have the last node's new release, so each
#                               question is asked again until it has an answer, for LAST_FOR
#                               seconds: lab-cluster-upgrade.sh waits for it, and scenario.sh
#                               gives that 30 when its time is up.
#
# A row in FACTS/old-image.jsonl for each look, also for one without an answer.
# lab-old-image-checks.py judges them later: whether the new components run on the nodes that
# still have the old image. This only reads: the hop goes on as it does for a user.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
: "${CLUSTER_DIR:?}"
FACTS=${1:?} ANSWER="$CLUSTER_DIR/old-image.$$" LOOK_TIMEOUT="${LOOK_TIMEOUT:-20}"
mkdir -p "$FACTS"

get() { # WHAT ARGS...: kubectl's answer in ANSWER, and nothing when it is not a whole one
    # kubectl has a limit of its own: it would go on on the node when the connection is cut
    timeout -k 2 "$LOOK_TIMEOUT" "$HERE/lab-cluster.sh" ssh control \
        "sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl get $* -A -o json --request-timeout=${LOOK_TIMEOUT}s" \
        </dev/null >"$ANSWER" 2>/dev/null || : >"$ANSWER"
}
look() {
    local at
    at=$(date -u +%FT%TZ)       # before the question: what comes after it is not in the answer
    get nodes,releasemanifests,pods
    "$HERE/lab-old-image-checks.py" look "$FACTS" "$ANSWER" "$at"
}

warnings() {
    ANSWER="$ANSWER.events"
    get events --field-selector type=Warning
    [ -s "$ANSWER" ] && cp "$ANSWER" "$FACTS/old-image-events.json"
}
again() { # COMMAND: until it has an answer. Half of the time at most for one try
    local end=$((SECONDS + ${LAST_FOR:-20})) left
    while left=$((end - SECONDS)); [ "$left" -gt 0 ]; do
        LOOK_TIMEOUT=$((left < ${LAST_FOR:-20} / 2 ? left : ${LAST_FOR:-20} / 2))
        ! ("$@") || return 0
        sleep 1
    done
}

if [ "${2:-}" = last ]; then
    again warnings &        # beside the look, so that each of the two has all of the time
    again look
    wait
    rm -f "$ANSWER" "$ANSWER.events"
    exit 0
fi
while :; do
    look
    sleep "${LOOK_EVERY:-15}"
done
