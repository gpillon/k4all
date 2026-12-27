#!/bin/bash
# lab-cluster-upgrade.sh hop VERSION OUT     hop the lab's cluster to VERSION as
#                                            a person does in Headlamp: through
#                                            the operator's ClusterUpgrade
# lab-cluster-upgrade.sh check VERSION OUT   what the hop left in the cluster
# lab-cluster-upgrade.sh readiness VERSION OUT   only check's readiness-after
#
# For a cluster that lab-cluster.sh made (CLUSTER_DIR) and serves a graph to.
# hop waits until the cluster has settled, asks the operator what would stop a
# drain, and starts nothing when something would: such a hop never ends. Then it
# sets targetRelease and waits. Any path of the graph, one hop or several. Beside it
# lab-old-image.sh looks at the nodes that still have the old image, and holds nothing up.
# INSTALLED_RELEASE: the release that every node must run before the hop. CLUSTER_RELEASE:
# the cluster patch that the cluster must run then, when it is on one.
#
# OUT/evidence/cluster gets the facts and checks.txt, in the words of
# node-checks.py; lab-upgrade-checks.py judges them. Exit 0 when all is well.
# shellcheck disable=SC2154 # LAB_*: from network.env
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
: "${CLUSTER_DIR:?}"
[ $# = 3 ] || { sed -n '2,6p' "${BASH_SOURCE[0]}" >&2; exit 2; }
COMMAND=$1 VERSION=$2
# shellcheck source=network.env
. "$HERE/network.env"
GRAPH_URL="http://$LAB_HOST_IP:${GRAPH_PORT:-8099}/upgrade-graph.json"
START_TIMEOUT="${START_TIMEOUT:-1800}"          # seconds, until the hop may start
READINESS_TIMEOUT="${READINESS_TIMEOUT:-300}"   # to a report without blockers
HOP_TIMEOUT="${HOP_TIMEOUT:-7200}"              # from targetRelease to the end
BLOCKED_LIMIT="${BLOCKED_LIMIT:-900}"           # without a break; nobody answers
# With LAB_FAULT=etcd-stays-away a hop that holds for ever is the good one. It ends when the operator
# says the same for this long, and every wait of a hop that goes on is shorter: 10 minutes for a
# component, 20 for a node after its boot. 5400 s when the words change all the time.
STILL_LIMIT="${STILL_LIMIT:-1800}"
[ "${LAB_FAULT:-}" != etcd-stays-away ] || HOP_TIMEOUT=$((HOP_TIMEOUT < 5400 ? HOP_TIMEOUT : 5400))
POLL="${POLL:-10}"
ON_PATCH="${CLUSTER_RELEASE:-}"
[ "$ON_PATCH" != "${INSTALLED_RELEASE:-}" ] || ON_PATCH=""
FACTS="$3/evidence/cluster"
NODES=$(wc -l <"$CLUSTER_DIR/nodes")
mkdir -p "$FACTS"

# shellcheck source=cluster-facts.sh
. "$HERE/cluster-facts.sh"
checks() { "$HERE/lab-upgrade-checks.py" "$@"; }
patch_upgrade() { # JSON: a merge patch
    kc "patch clusterupgrade k4all --type merge -p '$1'" >/dev/null
}

can_start() {
    save releasemanifest get releasemanifest k4all && save pods get pods -A \
        && save nodes get nodes && save clusterupgrade get clusterupgrade k4all \
        || { echo "the cluster does not answer"; return 10; }
    "$HERE/../vm/node-checks.py" settled "$FACTS" || return $(($? == 3 ? 1 : 10))    # 3: never
    if [ "$(jq -r .spec.graphUrl "$FACTS/clusterupgrade.json")" != "$GRAPH_URL" ]; then
        patch_upgrade "{\"spec\": {\"graphUrl\": \"$GRAPH_URL\"}}" || true
        echo "the operator gets the graph of this lab"
        return 10
    fi
    checks can-start "$FACTS" --target "$VERSION" --graph-url "$GRAPH_URL" --nodes "$NODES" \
        --start "${INSTALLED_RELEASE:?}" --cluster-release "$ON_PATCH"
}

# readiness WHEN [ARGS]: ask for a report, with a try to evict every pod, until
# one has no blocker: a budget may lack a pod that is only starting.
readiness() {
    local when=$1 deadline=$((SECONDS + READINESS_TIMEOUT)) previous rc text answer=""; shift
    while :; do
        rc=10
        if save clusterupgrade get clusterupgrade k4all; then
            previous=$(jq -r '.status.readiness.checkedAt // ""' "$FACTS/clusterupgrade.json")
            # The time in a report has no less than a second.
            sleep 1
            if kc annotate clusterupgrade k4all --overwrite \
                    k4all.magesgate.com/check-readiness=now >/dev/null; then
                while [ "$rc" = 10 ] && [ "$SECONDS" -lt "$deadline" ]; do
                    sleep "$POLL"
                    save clusterupgrade get clusterupgrade k4all || continue
                    rc=0
                    text=$(checks readiness "$FACTS" --when "$when" --nodes "$NODES" \
                        --previous "$previous" "$@") || rc=$?
                done
            fi
        fi
        if [ "$rc" != 10 ]; then
            answer=$text
            if [ "$rc" = 0 ]; then say "$answer"; else say "$(not_yet <<<"$answer")"; fi
            cp "$FACTS/clusterupgrade.json" "$FACTS/readiness-$when.json"
        fi
        if [ "$rc" = 0 ] || [ "$SECONDS" -ge "$deadline" ]; then break; fi
        sleep "$POLL"
    done
    [ -n "$answer" ] || answer=$(printf 'FAIL %-18s %s' "readiness-$when" \
        "no report from the operator within ${READINESS_TIMEOUT}s")
    echo "$answer" >>"$FACTS/checks.txt"
    [ "$rc" = 0 ] || { echo "$answer"; return 1; }
}

state() {
    local rc=0
    save clusterupgrade get clusterupgrade k4all \
        || { echo "$NO_ANSWER"; return 10; }
    checks state "$FACTS" --target "$VERSION" || rc=$?
    return "$rc"
}

# One line in checks.txt for each time a drain was blocked: the first message,
# and how long. The same reason, node and object are one spell, until a look that
# says something else or gets no answer: then the line says so, because the drain
# may have been blocked on, and hop() counts to BLOCKED_LIMIT from zero again. It
# adds no failure: hop() has its own at BLOCKED_LIMIT. A wait for an approval is
# a line of its own.
NO_ANSWER="the API server does not answer (its node reboots)"
SPELL="" SPELL_START=0 DRAINS=0
spell_over() { # RESULT [TEXT]
    [ -n "$SPELL" ] || return 0
    local name=approval-wait
    if [ "${SPELL%%:*}" = DrainBlocked ]; then name=drain-blocked DRAINS=$((DRAINS + 1)); fi
    verdict "$1" "$name" \
        "$((SECONDS - SPELL_START)) s (+/- $POLL s, limit $BLOCKED_LIMIT s)${2:-} $SPELL"
    SPELL=""
}
spell() { # RC TEXT: what state() said
    if [ "$2" = "$NO_ANSWER" ]; then
        spell_over PASS ", then no answer from the API server,"
    elif [ "$1" != 11 ] || [ "$(cut -d: -f1-3 <<<"$2")" != "$(cut -d: -f1-3 <<<"$SPELL")" ]; then
        spell_over PASS
    fi
    if [ "$1" = 11 ] && [ -z "$SPELL" ]; then SPELL=$2 SPELL_START=$SECONDS; fi
}

looked() { # the hop is over, good or bad: one more look, which has the last node's reboot
    kill "$LOOKER" 2>/dev/null || true
    "$HERE/lab-old-image.sh" "$FACTS" last || true
}

hop() {
    local name start rc=0 deadline text last="" blocked="" still
    until_done "$START_TIMEOUT" can_start || rc=$?
    if [ "$rc" != 0 ]; then
        verdict FAIL can-start "$(can_start || true)"
        return 1
    fi
    verdict PASS start "$NODES nodes, each on $INSTALLED_RELEASE${ON_PATCH:+, in a cluster on $ON_PATCH}"
    cp "$FACTS/releasemanifest.json" "$FACTS/releasemanifest-before.json"
    readiness before --target "$VERSION" || return 1
    while read -r name; do
        on "$name" cat /proc/sys/kernel/random/boot_id </dev/null >"$CLUSTER_DIR/$name/boot-before"
        echo "$name $(cat "$CLUSTER_DIR/$name/boot-before")"
    done <"$CLUSTER_DIR/nodes" >"$FACTS/old-image-nodes.txt"
    # For lab-cluster.sh logs: a hop that changes etcd's manifest ends this pod, and its log.
    # With a limit: a node that hangs must not cost the hop.
    for name in $(grep ^control "$CLUSTER_DIR/nodes"); do
        timeout 30 "$HERE/lab-cluster.sh" ssh "$name" sudo sh -s <"$HERE/lab-keep-ceph-logs.sh" >/dev/null || true
    done

    start=$SECONDS still=$SECONDS
    "$HERE/lab-old-image.sh" "$FACTS" >"$CLUSTER_DIR/old-image.log" 2>&1 </dev/null &
    LOOKER=$!
    trap 'spell_over WARN ", still so at the end of the hop,"; looked' EXIT
    deadline=$((SECONDS + HOP_TIMEOUT))
    say "targetRelease $VERSION"
    patch_upgrade "{\"spec\": {\"targetRelease\": \"$VERSION\"}}" \
        || { verdict FAIL hop "the API server refused targetRelease $VERSION"; return 1; }
    while :; do
        rc=0; text=$(state) || rc=$?
        [ "$text" = "$last" ] || { say "$text"; still=$SECONDS; }
        last=$text
        case "$rc" in 0 | 10 | 11) spell "$rc" "$text" ;; esac
        [ "$rc" = 11 ] || blocked=""
        case "$rc" in
            0) break ;;
            10) ;;
            11) blocked=${blocked:-$SECONDS}
                if [ $((SECONDS - blocked)) -ge "$BLOCKED_LIMIT" ]; then
                    verdict FAIL hop "waits for an answer since ${BLOCKED_LIMIT}s: $text"
                    return 1
                fi ;;
            *) verdict FAIL hop "$text"; return 1 ;;
        esac
        if [ "${LAB_FAULT:-}" = etcd-stays-away ] && [ $((SECONDS - still)) -ge "$STILL_LIMIT" ]; then
            verdict FAIL hop "says the same since ${STILL_LIMIT}s: $text"
            return 1
        fi
        if [ "$SECONDS" -ge "$deadline" ]; then
            verdict FAIL hop "not over after ${HOP_TIMEOUT}s: $text"
            return 1
        fi
        sleep "$POLL"
    done
    [ "$DRAINS" != 0 ] || verdict PASS drain-blocked "none seen, with a look every $POLL s"
    echo "hop $((SECONDS - start))" >>"$CLUSTER_DIR/times"
    date +%s >"$CLUSTER_DIR/ended"      # for lab-workloads.sh: how long Rook goes on after it
    verdict PASS hop "to $VERSION through the ClusterUpgrade in $((SECONDS - start)) s"
}

check() {
    local rc=0
    readiness after || rc=1
    # Nothing old: what cannot be read now is a failure.
    rm -f "$FACTS/clusterupgrade.json" "$FACTS/nodes.json" "$FACTS/releasemanifest.json"
    save clusterupgrade get clusterupgrade k4all || true
    save nodes get nodes || true
    save pdbs get poddisruptionbudgets -A || true
    save releasemanifest get releasemanifest k4all || true
    checks cluster "$FACTS" --target "$VERSION" --nodes "$NODES" | tee -a "$FACTS/checks.txt" || rc=1
    return "$rc"
}

case "$COMMAND" in
    hop | check) "$COMMAND" ;;
    readiness) readiness after ;;
    *) sed -n '2,6p' "${BASH_SOURCE[0]}" >&2; exit 2 ;;
esac
