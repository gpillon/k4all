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
#                                    three, and the API's address with it. etcd-stays-away: from
#                                    its next boot on, which is the one of the hop, etcd does not
#                                    run on the first node. Else nothing
# lab-control.sh ready OUT           what the API says of the nodes and of the pods of etcd, again
#                                    and again, until somebody ends it: before starts it
#
# For a cluster that lab-cluster.sh made with the size lab-3control, and only for that one
# (with_controls in scenario.sh).
#
# OUT/evidence/cluster gets the facts and checks.txt; lab-control-checks.py judges them. Two look
# from before until after, as processes of this machine: lab-control-look.py from outside
# (CLUSTER_DIR/control-watch/pid), and ready through the API (CLUSTER_DIR/control-ready/pid).
# lab-cluster.sh down ends them too. What break took away stays away until the end of after,
# which puts it back, for the logs. Exit 0 when all is well.
# shellcheck disable=SC2154 # LAST_TEXT: from cluster-facts.sh; LAB_API_IP: from network.env
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
: "${CLUSTER_DIR:?}"
usage() { sed -n '2,17p' "${BASH_SOURCE[0]}" >&2; exit 2; }
[ $# -ge 2 ] || usage
FIRST_TIMEOUT="${FIRST_TIMEOUT:-480}"       # seconds, for kube-vip and etcd after the last join
ANSWER_TIMEOUT="${ANSWER_TIMEOUT:-600}"     # seconds, until every look has an answer
WHOLE_TIMEOUT="${WHOLE_TIMEOUT:-600}"       # for the cluster to be whole after a hop or a sync
BACK_TIMEOUT="${BACK_TIMEOUT:-600}"         # and then for what those who look still miss
QUIET="${QUIET:-20}"                        # looks after that: it stays
HOLD="${HOLD:-120}"                         # so long a fault lasts before anybody asks
POLL="${POLL:-10}"
READY_EVERY="${READY_EVERY:-5}"             # between two questions of ready
FAULT="${LAB_FAULT:-none}"
OUT=$2 FACTS="$2/evidence/cluster" WATCH="$CLUSTER_DIR/control-watch" ASKER="$CLUSTER_DIR/control-ready"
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

etcd() { # NAME ARGS...: what etcd's own tool says, on the first node where it runs, in NAME.json
    local name host
    for name in $(nodes); do
        host=$(on "$name" hostname </dev/null 2>/dev/null) || continue
        timeout 60 "$HERE/lab-cluster.sh" ssh "$name" "sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl --request-timeout=15s \
            -n kube-system exec etcd-$host -- etcdctl --endpoints=https://127.0.0.1:2379 --cacert=$PKI/ca.crt \
            --cert=$PKI/healthcheck-client.crt --key=$PKI/healthcheck-client.key -w json ${*:2}" \
            </dev/null >"$FACTS/$1.json" 2>/dev/null || true
        # It prints what it knows also when a member is not healthy.
        [ ! -s "$FACTS/$1.json" ] || return 0
    done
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

# control-ready.txt: "TIME node|etcd HOST True|False|Unknown", a row for each node and each pod of
# etcd, or "TIME - - -" without an answer. Each node reboots in a hop: any that answers will do.
ready() {
    local name last="" at answer get
    get="sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl --request-timeout=5s get"
    local word='{.status.conditions[?(@.type=="Ready")].status}{"\n"}{end}'
    while :; do
        for name in $last $(nodes | grep -vx "${last:-none}"); do
            at=$(date -u +%FT%T.%3NZ)
            answer=$(timeout 12 "$HERE/lab-cluster.sh" ssh "$name" \
                "$get nodes -o jsonpath='{range .items[*]}node {.metadata.name} $word' \
                && $get pods -n kube-system -l component=etcd -o jsonpath='{range .items[*]}etcd {.spec.nodeName} $word'" \
                </dev/null 2>/dev/null) || answer=""
            [ -z "$answer" ] || { last=$name; break; }
        done
        sed "s/^/$at /" <<<"${answer:-- - -}" >>"$FACTS/control-ready.txt"
        sleep "$READY_EVERY"
    done
}

kubelets() { # NAME: which API server the kubelet of each node asks, the shared address or its own
    local name
    for name in $(nodes); do
        echo "$name $(on "$name" "sudo grep -m1 -o 'https://[^ ]*' /etc/kubernetes/kubelet.conf" </dev/null 2>/dev/null)"
    done >"$FACTS/$1.txt"
}

before() {
    local name at=() rc=0
    mkdir -p "$WATCH" "$ASKER"
    for name in $(nodes); do
        echo "$name $(on "$name" hostname </dev/null)"
        at+=("$name=$("$HERE/lab-network.sh" node "$name" | cut -d' ' -f3)")
    done >"$FACTS/control-hosts.txt"
    ask control-pods-before get pods -A || true
    kubelets control-kubelets-before
    kc "apply -f -" <"$HERE/control-probes.yaml"
    setsid "$HERE/lab-control-look.py" "$FACTS/control-looks.txt" "$LAB_API_IP" "${at[@]}" \
        >"$FACTS/control-look.log" 2>&1 </dev/null &
    echo $! >"$WATCH/pid"
    setsid "$HERE/lab-control.sh" ready "$OUT" >"$FACTS/control-ready.log" 2>&1 </dev/null &
    echo $! >"$ASKER/pid"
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
    case "$FAULT" in
        etcd-away | address-away) WHOLE_TIMEOUT=5 ;;
        etcd-stays-away) WHOLE_TIMEOUT=5 BACK_TIMEOUT=60 ;;     # for what is not etcd
    esac
    kubelets control-kubelets
    until_done "$WHOLE_TIMEOUT" cluster_state || rc=1
    echo "$LAST_TEXT" >>"$FACTS/checks.txt"
    sleep "$QUIET"
    until_done "$BACK_TIMEOUT" looks_state "$@" || rc=1
    echo "$LAST_TEXT" >>"$FACTS/checks.txt"
    [ "$FAULT" != etcd-stays-away ] || checks next "$FACTS" | tee -a "$FACTS/checks.txt"
    kill -- "-$(cat "$WATCH/pid")" 2>/dev/null || true
    kill -- "-$(cat "$ASKER/pid")" 2>/dev/null || true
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

# A unit that is there before the hop, and does its work at each boot before the kubelet starts.
# A kubeadm of the hop, which writes etcd's manifest again, is over by then, and nothing after the
# reboot writes it. The pod stays in the API, and its container ends at once each time.
stays_away() {
    on control "sudo sh -s" <<'BOOT'
set -e
grep -q '^ *- etcd$' /etc/kubernetes/manifests/etcd.yaml
cat >/etc/k4all-lab-fault-etcd.sh <<'EOF'
file=/etc/kubernetes/manifests/etcd.yaml
grep -q -e --k4all-lab-fault "$file" || sed -i 's/^\( *\)- etcd$/&\n\1- --k4all-lab-fault/' "$file"
EOF
cat >/etc/systemd/system/k4all-lab-fault-etcd.service <<'EOF'
[Unit]
Before=kubelet.service
[Service]
Type=oneshot
ExecStart=/bin/sh /etc/k4all-lab-fault-etcd.sh
[Install]
WantedBy=multi-user.target
EOF
systemctl enable k4all-lab-fault-etcd.service
BOOT
    say "control: from the next boot on etcd does not run, on purpose (LAB_FAULT)"
}

break_it() {
    local name
    case "$FAULT" in
        etcd-stays-away) stays_away; return ;;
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
    case "$FAULT" in
        etcd-away | address-away) ;;
        etcd-stays-away)
            # Not in place: the kubelet reads each new file of that directory.
            on control "sudo sh -s" <<'MEND' || true
systemctl disable k4all-lab-fault-etcd.service
rm -f /etc/systemd/system/k4all-lab-fault-etcd.service /etc/k4all-lab-fault-etcd.sh
good=$(grep -v -e '^ *- --k4all-lab-fault$' /etc/kubernetes/manifests/etcd.yaml) \
    && printf '%s\n' "$good" >/etc/kubernetes/manifests/etcd.yaml
MEND
            return 0 ;;
        *) return 0 ;;
    esac
    for name in $(nodes); do
        on "$name" "sudo sh -c 'for one in $KEPT/*.yaml; do [ ! -e \"\$one\" ] || mv \"\$one\" /etc/kubernetes/manifests/; done'" \
            </dev/null || true
    done
}

case "$1 $#" in
    "first 2" | "before 2" | "ready 2") "$1" ;;
    "after 2") after ;;
    "after 3") [ "$3" = --hop ] || usage; after --hop ;;
    "break 2") break_it ;;
    *) usage ;;
esac
