#!/bin/bash
# lab-control.sh first OUT           right after the install: three control planes behind
#                                    kube-vip, and an etcd with three healthy members?
# lab-control.sh before OUT          before what is tested: start the one who looks at the
#                                    API's address and at each node, and wait until every
#                                    look has an answer
# lab-control.sh after OUT [--hop]   after it: the cluster is whole, and how long the API's
#                                    address, etcd's members and the ingress were away
# lab-control.sh break OUT           between the two, LAB_FAULT=etcd-away: etcd goes away on two
#                                    of the three nodes. address-away: kube-vip goes away on all
#                                    three, and the API's address with it. Else nothing
#
# For a cluster that lab-cluster.sh made with the size lab-3control, and only for that one
# (with_controls in scenario.sh).
#
# OUT/evidence/cluster gets the facts and checks.txt; lab-control-checks.py judges them. The
# one who looks is lab-control-look.py, a process of this machine, CLUSTER_DIR/control-watch/pid,
# from before until after. lab-cluster.sh down ends it too. What break took away stays away until
# the end of after, which puts it back, for the logs. Exit 0 when all is well.
# shellcheck disable=SC2154 # LAST_TEXT: from cluster-facts.sh; LAB_API_IP: from network.env
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
: "${CLUSTER_DIR:?}"
usage() { sed -n '2,13p' "${BASH_SOURCE[0]}" >&2; exit 2; }
[ $# -ge 2 ] || usage
FIRST_TIMEOUT="${FIRST_TIMEOUT:-480}"       # seconds, for kube-vip and etcd after the last join
ANSWER_TIMEOUT="${ANSWER_TIMEOUT:-600}"     # seconds, until every look has an answer
WHOLE_TIMEOUT="${WHOLE_TIMEOUT:-600}"       # for the cluster to be whole after a hop or a sync
BACK_TIMEOUT="${BACK_TIMEOUT:-600}"         # and then for what those who look still miss
QUIET="${QUIET:-20}"                        # looks after that: it stays
HOLD="${HOLD:-120}"                         # so long a fault lasts before anybody asks
POLL="${POLL:-10}"
FAULT="${LAB_FAULT:-none}"
FACTS="$2/evidence/cluster" WATCH="$CLUSTER_DIR/control-watch"
KEPT=/var/lib/k4all-lab-fault               # on a node: what break took away
PKI=/etc/kubernetes/pki/etcd
mkdir -p "$FACTS"
# shellcheck source=network.env
. "$HERE/network.env"
# shellcheck source=cluster-facts.sh
. "$HERE/cluster-facts.sh"
checks() { "$HERE/lab-control-checks.py" "$@"; }
nodes() { cat "$CLUSTER_DIR/nodes"; }
ask() { save "$1" "--request-timeout=15s ${*:2}"; }     # the API may not be there at all

etcd() { # NAME ARGS...: what etcd's own tool says on the first node, in NAME.json
    local host
    host=$(on control hostname </dev/null 2>/dev/null) || true
    timeout 60 "$HERE/lab-cluster.sh" ssh control "sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl --request-timeout=15s \
        -n kube-system exec etcd-$host -- etcdctl --endpoints=https://127.0.0.1:2379 --cacert=$PKI/ca.crt \
        --cert=$PKI/healthcheck-client.crt --key=$PKI/healthcheck-client.key -w json ${*:2}" \
        </dev/null >"$FACTS/$1.json" 2>/dev/null || true
}

cluster_state() { # [NAME of the check]
    local name
    # Nothing old: what cannot be read now is not good.
    for name in control-nodes control-pods control-config control-manifest control-lease etcd-members etcd-health; do
        rm -f "${FACTS:?}/$name.json"
    done
    { ask control-nodes get nodes && ask control-pods get pods -A \
        && ask control-config get clusterconfig k4all-cluster-config \
        && ask control-manifest get releasemanifest k4all \
        && ask control-lease -n kube-system get lease plndr-cp-lock; } || true
    etcd etcd-members member list
    etcd etcd-health endpoint health --cluster
    checks cluster "$FACTS" --api "$LAB_API_IP" --name "${1:-controls}"
}

first() {
    local rc=0
    until_done "$FIRST_TIMEOUT" cluster_state controls-first || rc=1
    echo "$LAST_TEXT" >>"$FACTS/checks.txt"
    return "$rc"
}

before() {
    local name at=() rc=0
    mkdir -p "$WATCH"
    for name in $(nodes); do
        echo "$name $(on "$name" hostname </dev/null)"
        at+=("$name=$("$HERE/lab-network.sh" node "$name" | cut -d' ' -f3)")
    done >"$FACTS/control-hosts.txt"
    ask control-pods-before get pods -A || true
    kc "apply -f -" <"$HERE/control-probes.yaml"
    setsid "$HERE/lab-control-look.py" "$FACTS/control-looks.txt" "$LAB_API_IP" "${at[@]}" \
        >"$FACTS/control-look.log" 2>&1 </dev/null &
    echo $! >"$WATCH/pid"
    until_done "$ANSWER_TIMEOUT" checks answers "$FACTS" || rc=1
    date -u +%FT%T.%3NZ >"$FACTS/control-began.txt"
    echo "$LAST_TEXT" >>"$FACTS/checks.txt"
    return "$rc"
}

looks_state() { # [--hop]
    checks looks "$FACTS" --api "$LAB_API_IP" --now "$(date -u +%FT%T.%3NZ)" "$@"
}

after() { # [--hop]
    local rc=0
    # Nobody waits for what is broken on purpose.
    case "$FAULT" in etcd-away | address-away) WHOLE_TIMEOUT=5 ;; esac
    until_done "$WHOLE_TIMEOUT" cluster_state || rc=1
    echo "$LAST_TEXT" >>"$FACTS/checks.txt"
    sleep "$QUIET"
    until_done "$BACK_TIMEOUT" looks_state "$@" || rc=1
    echo "$LAST_TEXT" >>"$FACTS/checks.txt"
    kill -- "-$(cat "$WATCH/pid")" 2>/dev/null || true
    mend
    return "$rc"
}

take_away() { # POD NAME...: the kubelet of each node ends that static pod
    local pod=$1 name; shift
    for name in "$@"; do
        on "$name" "sudo sh -c 'mkdir -p $KEPT && mv /etc/kubernetes/manifests/$pod.yaml $KEPT/'" </dev/null
        say "$name: $pod goes away, on purpose (LAB_FAULT)"
    done
}

break_it() {
    local name
    case "$FAULT" in
        etcd-away) take_away etcd control2 control3 ;;
        address-away)
            # shellcheck disable=SC2046 # one word each
            take_away kube-vip $(nodes)
            # Once it runs on no node, nobody gives the address to another one. The last one
            # may leave it on its interface.
            for name in $(nodes); do
                on "$name" "sudo sh -s $LAB_API_IP" <<'SH'
for _ in $(seq 90); do
    [ -n "$(crictl ps -q --name '^kube-vip$')" ] || break
    sleep 1
done
ip -o -4 addr show | while read -r _ dev _ address _; do
    [ "${address%/*}" != "$1" ] || ip addr del "$address" dev "$dev"
done
SH
            done ;;
        *) return 0 ;;
    esac
    sleep "$HOLD"
}

mend() {
    local name
    case "$FAULT" in etcd-away | address-away) ;; *) return 0 ;; esac
    for name in $(nodes); do
        on "$name" "sudo sh -c 'for one in $KEPT/*.yaml; do [ ! -e \"\$one\" ] || mv \"\$one\" /etc/kubernetes/manifests/; done'" \
            </dev/null || true
    done
}

case "$1 $#" in
    "first 2" | "before 2") "$1" ;;
    "after 2") after ;;
    "after 3") [ "$3" = --hop ] || usage; after --hop ;;
    "break 2") break_it ;;
    *) usage ;;
esac
