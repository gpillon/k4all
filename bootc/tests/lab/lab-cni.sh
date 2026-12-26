#!/bin/bash
# lab-cni.sh first OUT           right after the install: does Cilium run at all, whole?
#                                Before any step that waits long for what needs it
# lab-cni.sh before OUT          before what is tested: start what looks, on each node,
#                                whether a user gets an answer, and wait until every one
#                                of them does
# lab-cni.sh after OUT [--hop]   after it: the cluster runs Cilium, whole, and nothing of
#                                Calico; and how long what a user has stood still
# lab-cni.sh break OUT           LAB_FAULT=cilium-agent, between the two: the agent of the
#                                last worker cannot start again. Else nothing
#
# For a cluster that lab-cluster.sh made with LAB_CNI=cilium, and only for that one
# (with_cilium in scenario.sh).
#
# OUT/evidence/cluster gets the facts and checks.txt; lab-cni-checks.py judges them and
# says what each probe is. The guest of lab-workloads.sh is one of them, when it runs.
# From before until after a process of its own, CLUSTER_DIR/watch/pid, asks the ingress
# where Traefik runs (on the control plane), and makes a pod on a node whose agent goes away (lab-cni-agents.sh).
# lab-cluster.sh down ends it too. Exit 0 when all is well.
# shellcheck disable=SC2154 # LAST_TEXT: from cluster-facts.sh, until_done sets it
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
: "${CLUSTER_DIR:?}"
usage() { sed -n '2,11p' "${BASH_SOURCE[0]}" >&2; exit 2; }
[ $# -ge 2 ] || usage
FIRST_TIMEOUT="${FIRST_TIMEOUT:-480}"       # seconds, for Cilium after an install
ANSWER_TIMEOUT="${ANSWER_TIMEOUT:-600}"     # seconds, until every probe has an answer
CILIUM_TIMEOUT="${CILIUM_TIMEOUT:-900}"     # for Cilium to run on every node, whole
BACK_TIMEOUT="${BACK_TIMEOUT:-600}"         # and then for the traffic, and the new pods
QUIET="${QUIET:-20}"                        # looks after that: it stays
POLL="${POLL:-10}"
OUT=$2 FACTS="$2/evidence/cluster" WATCH="$CLUSTER_DIR/watch"
HOST=web.k4all.lab
mkdir -p "$FACTS"
# shellcheck source=cluster-facts.sh
. "$HERE/cluster-facts.sh"
checks() { "$HERE/lab-cni-checks.py" "$@"; }
nodes() { cat "$CLUSTER_DIR/nodes"; }
probes() { if [ -e "$WATCH/guest" ]; then echo service,policy,ingress,guest; else echo service,policy,ingress; fi; }

ingress() { # NAME: ask Traefik on that node, from outside, for ever
    local ip word
    ip=$("$HERE/lab-network.sh" node "$1" | cut -d' ' -f3)
    while :; do
        word=no
        [[ $(curl -sfLk -m 1 --resolve "$HOST:80:$ip" --resolve "$HOST:443:$ip" \
            "http://$HOST/hostname" 2>/dev/null) != web-* ]] || word=ok
        echo "$(date -u +%FT%T.%3NZ) ingress $word"
        sleep 1
    done >>"$FACTS/cni-ingress-$1.txt"
}

watch() {
    local name host
    while read -r name host; do
        ! grep -qxF "$host" "$FACTS/cni-traefik.txt" || ingress "$name" &
    done <"$FACTS/cni-nodes.txt"
    while :; do     # the control plane reboots in a hop
        "$HERE/lab-cluster.sh" ssh control sudo sh -s <"$HERE/lab-cni-agents.sh" 2>/dev/null \
            | grep --line-buffered -v '^alive$' >>"$FACTS/cni-agents.txt" || true
        sleep 2
    done
}

# The log of each node's probe. A node that does not answer keeps the last one.
probe_logs() {
    local name
    for name in $(nodes); do
        ! on "$name" "sudo sh -c 'cat /var/log/pods/k4all-lab-cni_probe-*/probe/*.log'" \
            </dev/null >"$FACTS/.new" 2>/dev/null || mv "$FACTS/.new" "$FACTS/cni-probe-$name.txt"
    done
}

answers_state() {
    probe_logs
    rm -f "$FACTS/cni-agents-before.json"
    save cni-agents-before -n kube-system get pods -l k8s-app=cilium || true
    checks answers "$FACTS" --probes "$(probes)"
}

before() {
    local name rc=0 without='/guest only/d'
    mkdir -p "$WATCH"
    if kc "-n k4all-lab-guest get vmi guest" </dev/null >/dev/null 2>&1; then
        touch "$WATCH/guest"
        without=
    fi
    for name in $(nodes); do
        echo "$name $(on "$name" hostname </dev/null)"
    done >"$FACTS/cni-nodes.txt"
    kc "-n traefik get pods -o json" </dev/null | jq -r '.items[].spec.nodeName' | sort -u >"$FACTS/cni-traefik.txt"
    # In the file the Service of the guest comes last, after a line that says so.
    sed ${without:+-e "/^# guest only/,\$d"} -e "$without" "$HERE/cni-probes.yaml" | kc "apply -f -"
    setsid "$0" watch "$OUT" >"$WATCH/watch.log" 2>&1 </dev/null &
    echo $! >"$WATCH/pid"
    until_done "$ANSWER_TIMEOUT" answers_state || rc=1
    date -u +%FT%T.%3NZ >"$FACTS/cni-began.txt"
    echo "$LAST_TEXT" >>"$FACTS/checks.txt"
    return "$rc"
}

cluster_state() { # [NAME of the check]
    local pod host word
    # Nothing old: what cannot be read now is not good.
    rm -f "${FACTS:?}/daemonsets.json" "${FACTS:?}/pods.json" "${FACTS:?}/clusterconfig.json" \
        "${FACTS:?}/releasemanifest.json"
    { save daemonsets get daemonsets -A && save pods get pods -A \
        && save clusterconfig get clusterconfig k4all-cluster-config \
        && save releasemanifest get releasemanifest k4all; } || true
    { jq -r '.items[] | select(.metadata.labels["k8s-app"] == "cilium") | "\(.metadata.name) \(.spec.nodeName)"' \
        "$FACTS/pods.json" 2>/dev/null || true; } | while read -r pod host; do
        word=$(kc "-n kube-system exec $pod -c cilium-agent -- cilium-dbg status --brief" </dev/null 2>&1 | tail -1) || true
        echo "$host $word"
    done >"$FACTS/cilium-status.txt"
    checks cluster "$FACTS" --nodes "$(nodes | wc -l)" --name "${1:-cni}"
}

# What the agents that do not run said last: no pod's state has room for it.
agent_logs() {
    local pod
    { jq -r '.items[] | select(.metadata.labels["k8s-app"] == "cilium")
        | select([.status.containerStatuses[]?.ready] | all | not) | .metadata.name' \
        "$FACTS/pods.json" 2>/dev/null || true; } | while read -r pod; do
        echo "## $pod"
        kc "-n kube-system logs $pod --previous --tail=200" </dev/null 2>/dev/null \
            || kc "-n kube-system logs $pod --tail=200" </dev/null 2>&1 || true
    done >"$FACTS/cilium-agents.log"
}

first() {
    local rc=0
    until_done "$FIRST_TIMEOUT" cluster_state cni-first || { rc=1; agent_logs; }
    echo "$LAST_TEXT" >>"$FACTS/checks.txt"
    return "$rc"
}

traffic_state() { # [--hop]
    local now
    now=$(date -u +%FT%T.%3NZ)      # each log that comes after this has to go on past it
    probe_logs
    checks traffic "$FACTS" --probes "$(probes)" --now "$now" "$@"
}

after() { # [--hop]
    local rc=0
    until_done "$CILIUM_TIMEOUT" cluster_state || { rc=1; agent_logs; }
    echo "$LAST_TEXT" >>"$FACTS/checks.txt"
    sleep "$QUIET"
    until_done "$BACK_TIMEOUT" traffic_state "$@" || rc=1
    echo "$LAST_TEXT" >>"$FACTS/checks.txt"
    kill -- "-$(cat "$WATCH/pid")" 2>/dev/null || true
    return "$rc"
}

# A setting for that node alone, which its agent reads when it starts: the one that runs
# goes on, and the next one ends with "invalid routing mode".
break_agent() {
    local worker
    [ "${LAB_FAULT:-}" = cilium-agent ] || return 0
    worker=$(tail -1 "$CLUSTER_DIR/nodes")
    kc "apply -f -" <<YAML
apiVersion: cilium.io/v2
kind: CiliumNodeConfig
metadata: {name: k4all-lab-fault, namespace: kube-system}
spec:
  nodeSelector: {matchLabels: {kubernetes.io/hostname: "$(on "$worker" hostname </dev/null)"}}
  defaults: {routing-mode: k4all-lab-fault}
YAML
    say "$worker: its Cilium agent cannot start again, on purpose (LAB_FAULT)"
}

case "$1 $#" in
    "first 2" | "before 2" | "watch 2") "$1" ;;
    "after 2") after ;;
    "after 3") [ "$3" = --hop ] || usage; after --hop ;;
    "break 2") break_agent ;;
    *) usage ;;
esac
