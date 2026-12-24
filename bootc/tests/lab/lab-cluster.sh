#!/bin/bash
# lab-cluster.sh up VERSION SIZE     install a k4all cluster from the ISOs of
#                                    the release VERSION, without a person: one
#                                    control plane and the workers of SIZE
#                                    (lab-3node: two, lab-2node: one). Exit 0
#                                    when all have joined and are Ready
# lab-cluster.sh serve GRAPH         serve the upgrade graph GRAPH to the nodes,
#                                    until `down`, and make every node read it,
#                                    in mode manual: none upgrades by itself
# lab-cluster.sh check VERSION GRAPH OUT [START]
#                                    wait until the cluster settles, then the
#                                    VM test's node checks on every node. START:
#                                    it hopped from there (lab-cluster-upgrade.sh)
# lab-cluster.sh ssh NAME CMD...     run CMD on a node
# lab-cluster.sh logs OUT            save each node's logs, whatever works
# lab-cluster.sh down                switch the nodes and the graph server off
#
# The nodes are nested VMs on the private bridge (lab-network.sh up, before).
# They stay on after `up`: a scenario puts its own steps between these. Each
# may be called under `timeout`: the nodes do not end with it.
#
# CLUSTER_DIR, needed, is the state: "nodes" (the names, the control plane
# first), "times" (WHAT SECONDS), "failures" (one a line), and a directory per
# node with its disk, disk.qcow2, and its logs. A node is a
# test-iso-install.sh that keeps its VM: its pid is in NAME/pid, and NAME/up
# appears when it can be used. "graph" is the graph server's directory. A hop
# leaves the boot of each node before it in NAME/boot-before.
#
# The published ISOs have no way to give a worker its cluster. So the join is
# the README's, over SSH: generate_join.sh here, join_cluster.sh there.
#
# LAB_FAULT=no-join: the last worker never joins, to see a scenario red.
# shellcheck disable=SC2154 # LAB_*: from network.env
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TESTS="$(dirname "$HERE")"
: "${CLUSTER_DIR:?}"
# shellcheck source=network.env
. "$HERE/network.env"

# Each node. The runner's own system and the cache of the nodes' disks have
# the rest of the documented sizes.
export MEM_MB="${NODE_MEM_MB:-12288}" SMP="${NODE_CPUS:-4}" DISK_SIZE="${NODE_DISK:-100G}"
JOIN_TIMEOUT="${JOIN_TIMEOUT:-600}"     # seconds, for the command on one worker
READY_TIMEOUT="${READY_TIMEOUT:-900}"   # from the last join to all Ready
POLL="${POLL:-10}"
GRAPH_BIND="${GRAPH_BIND:-$LAB_HOST_IP}" GRAPH_PORT="${GRAPH_PORT:-8099}"
KC="sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl"

say() { echo "$(date -u +%T) $*"; }
failure() { say "FAIL $*"; echo "$*" >>"$CLUSTER_DIR/failures"; }
nodes() { cat "$CLUSTER_DIR/nodes"; }
address() { "$HERE/lab-network.sh" node "$1" | cut -d' ' -f3; }
on() { # NAME CMD...
    local ip
    ip=$(address "$1"); shift
    SSH_HOST="$ip" SSH_PORT=22 "$TESTS/vm/vm-ssh.sh" "$@"
}
alive() { kill -0 "$(cat "$CLUSTER_DIR/$1/pid")" 2>/dev/null; }

fetch() { # VERSION KIND: the ISO is then CLUSTER_DIR/iso/KIND.iso
    local iso
    iso=$(ISO_KIND=$2 "$TESTS/vm/fetch-iso.sh" release "$1" "$CLUSTER_DIR/iso/$2" | tail -1) \
        && [ -n "$iso" ] && ln -sf "$iso" "$CLUSTER_DIR/iso/$2.iso"
}

start_install() { # NAME ISO_KIND
    local dir="$CLUSTER_DIR/$1" tap mac ip
    mkdir -p "$dir"
    read -r tap mac ip < <("$HERE/lab-network.sh" node "$1")
    # A session of its own: it goes on when this script ends.
    # shellcheck disable=SC2016 # its shell expands these
    NODE_ROLE=$2 NET_TAP=$tap NET_MAC=$mac SSH_HOST=$ip SSH_PORT=22 \
        GUEST_HOST_IP=$LAB_HOST_IP WORK_DIR=$dir KEEP_WORK_DIR=true KEEP_VM_RUNNING=true \
        AFTER_INSTALL='echo "$INSTALL_RESULT" >"$WORK_DIR/up"' \
        setsid "$TESTS/test-iso-install.sh" "$CLUSTER_DIR/iso/$2.iso" \
        >"$dir/node.log" 2>&1 </dev/null &
    echo $! >"$dir/pid"
    say "$1: installing"
}

wait_installed() {
    local name waiting bad=0
    waiting=$(nodes)
    while [ -n "$waiting" ]; do
        for name in $waiting; do
            if [ -s "$CLUSTER_DIR/$name/up" ]; then
                if [ "$(cat "$CLUSTER_DIR/$name/up")" = 0 ]; then say "$name: installed"
                else failure "$name: its checks after the install failed"; bad=1; fi
            elif ! alive "$name"; then
                failure "$name: the install or the first boot failed"; bad=1
            else
                continue
            fi
            sed "s/^/    [$name] /" "$CLUSTER_DIR/$name/node.log"
            waiting=$(grep -vx "$name" <<<"$waiting" || true)
        done
        # No use to wait for the others.
        [ "$bad" = 0 ] || return 1
        [ -z "$waiting" ] || sleep "$POLL"
    done
}

join() { # NAME
    local code
    say "$1: joining"
    # sudo writes command lines to the journal, which is public later: the
    # code, with its token, goes through stdin only.
    code=$(on control "sudo env HOME=/root KUBECONFIG=/etc/kubernetes/admin.conf \
            /var/opt/k4all/bin/generate_join.sh worker --unattended" \
            2>"$CLUSTER_DIR/$1/generate-join.log" | grep '^kubeadm join ' | base64 -w0) || true
    if [ -z "$code" ]; then
        failure "$1: the control plane made no join command"
        sed 's/^/    /' "$CLUSTER_DIR/$1/generate-join.log"
        return 1
    fi
    # shellcheck disable=SC2016 # the node's shell expands it
    if ! timeout "$JOIN_TIMEOUT" "$0" ssh "$1" \
            'sudo env HOME=/root bash -c '\''read -r code; exec /var/opt/k4all/bin/join_cluster.sh "$code"'\' \
            <<<"$code" >"$CLUSTER_DIR/$1/join.log" 2>&1; then
        failure "$1: join_cluster.sh failed, or took more than ${JOIN_TIMEOUT}s"
        tail -40 "$CLUSTER_DIR/$1/join.log" | sed 's/^/    /'
        return 1
    fi
}

wait_ready() {
    local want have last="" deadline=$((SECONDS + READY_TIMEOUT))
    want=$(nodes | wc -l)
    while [ "$SECONDS" -lt "$deadline" ]; do
        have=$(on control "$KC get nodes --no-headers" 2>/dev/null | awk '{ print $1, $2 }' || true)
        [ "$have" = "$last" ] || say "nodes: $(paste -sd, <<<"$have")"
        last=$have
        [ "$(grep -c ' Ready$' <<<"$have")" != "$want" ] || return 0
        sleep "$POLL"
    done
    failure "not $want Ready nodes within ${READY_TIMEOUT}s: $(paste -sd, <<<"${last:-none}")"
    return 1
}

up() { # VERSION SIZE
    local names kinds start name kind pids=() bad=0
    case "$2" in
        lab-3node) names="control worker1 worker2" ;;
        lab-2node) names="control worker1" ;;
        *) echo "SIZE is lab-3node or lab-2node, not '$2'" >&2; return 2 ;;
    esac
    kinds="bootstrap worker"
    mkdir -p "$CLUSTER_DIR"
    : >"$CLUSTER_DIR/times"
    : >"$CLUSTER_DIR/failures"
    tr ' ' '\n' <<<"$names" >"$CLUSTER_DIR/nodes"

    start=$SECONDS
    for kind in $kinds; do fetch "$1" "$kind" & pids+=($!); done
    for kind in $kinds; do
        wait "${pids[0]}" || { failure "cannot fetch the $kind ISO of $1"; bad=1; }
        pids=("${pids[@]:1}")
    done
    [ "$bad" = 0 ] || return 1
    echo "download $((SECONDS - start))" >>"$CLUSTER_DIR/times"
    say "the ISOs of $1 are here"

    start=$SECONDS
    for name in $names; do
        if [ "$name" = control ]; then start_install "$name" bootstrap
        else start_install "$name" worker; fi
    done
    wait_installed || return 1
    for name in ${names#control }; do
        if [ "${LAB_FAULT:-}" = no-join ] && [ "$name" = "${names##* }" ]; then
            say "$name: does not join, on purpose (LAB_FAULT)"
            continue
        fi
        join "$name" || return 1
    done
    wait_ready || return 1
    echo "install $((SECONDS - start))" >>"$CLUSTER_DIR/times"
    # As generate_join.sh does when a person runs it.
    for name in ${names#control }; do
        on control "$KC label node --overwrite $(on "$name" hostname) node-role.kubernetes.io/worker="
    done
    say "$(nodes | wc -l) nodes of $1 are Ready after $((SECONDS - start)) s"
}

serve() { # GRAPH
    local dir="$CLUSTER_DIR/graph" name
    mkdir -p "$dir/www"
    cp "$1" "$dir/www/upgrade-graph.json"
    setsid python3 -m http.server "$GRAPH_PORT" --bind "$GRAPH_BIND" --directory "$dir/www" \
        >"$dir/server.log" 2>&1 </dev/null &
    echo $! >"$dir/pid"
    until curl -fsS -o /dev/null "http://$GRAPH_BIND:$GRAPH_PORT/upgrade-graph.json" 2>/dev/null; do
        alive graph || { failure "the graph server did not start"; cat "$dir/server.log"; return 1; }
        sleep 0.2
    done
    for name in $(nodes); do
        printf 'mode: manual\ngraphUrl: http://%s:%s/upgrade-graph.json\n' "$LAB_HOST_IP" "$GRAPH_PORT" \
            | on "$name" "sudo tee /etc/k4all-upgrade.yaml >/dev/null" \
            || { failure "$name: cannot write /etc/k4all-upgrade.yaml"; return 1; }
    done
    say "every node reads the graph of this lab, mode manual"
}

check() { # VERSION GRAPH OUT [START]
    local name ip rc bad=0 job=fresh digest=""
    [ -e "$CLUSTER_DIR/graph/pid" ] || serve "$2" || return 1
    if [ -n "${4:-}" ]; then
        job=hopped
        digest=$(jq -r --arg v "$1" '.releases[] | select(.version == $v) | .indexDigest' "$2")
        # Without one the node checks would compare no image, and pass.
        [[ $digest == sha256:* ]] || { failure "the graph has no digest of $1"; return 1; }
    fi
    for name in $(nodes); do
        ip=$(address "$name")
        say "checking $name"
        rc=0
        SSH_HOST=$ip SSH_PORT=22 CLUSTER_SSH_HOST=$(address control) VM_NODES=$(nodes | wc -l) \
            GUEST_HOST_IP=$LAB_HOST_IP GUEST_HOST_BIND=$LAB_HOST_IP \
            GRAPH_PORT=$GRAPH_PORT GRAPH_SERVER_LOG="$CLUSTER_DIR/graph/server.log" \
            INSTALL_RESULT=0 VM_JOB=$job VM_CANDIDATE=$1 VM_GRAPH=$2 \
            VM_START=${4:-} VM_CANDIDATE_DIGEST=$digest \
            VM_BOOT_BEFORE=$(cat "$CLUSTER_DIR/$name/boot-before" 2>/dev/null || true) \
            EVIDENCE_DIR="$3/evidence/$name" "$TESTS/vm/after-install.sh" || rc=1
        [ "$rc" = 1 ] || continue
        bad=1
        # Its checks say why, unless a step before them failed.
        grep -qs '^FAIL ' "$3/evidence/$name/checks.txt" \
            || failure "$name: a step before the node checks failed, see the job's log"
    done
    return "$bad"
}

logs() { # OUT
    local name
    cp "$CLUSTER_DIR/graph/server.log" "$1/graph-server.log" 2>/dev/null || true
    for name in $(nodes); do
        mkdir -p "$1/nodes/$name"
        cp "$CLUSTER_DIR/$name"/*.log "$1/nodes/$name/" 2>/dev/null || true
        # check has saved the evidence of the nodes it reached.
        [ ! -e "$1/evidence/$name/checks.txt" ] || continue
        if on "$name" true 2>/dev/null; then
            say "$name: collecting its evidence"
            SSH_HOST=$(address "$name") SSH_PORT=22 CLUSTER_SSH_HOST=$(address control) \
                timeout "${COLLECT_TIMEOUT:-600}" "$TESTS/vm/collect.sh" "$1/evidence/$name" \
                >/dev/null || say "$name: not all of its evidence"
        else
            say "$name: does not answer, its consoles are all there is"
        fi
    done
}

down() {
    local name pid
    for name in $(nodes 2>/dev/null) graph; do
        pid=$(cat "$CLUSTER_DIR/$name/pid" 2>/dev/null) || continue
        # The session: test-iso-install.sh and its QEMU.
        kill -- "-$pid" 2>/dev/null || true
        for _ in $(seq 50); do kill -0 -- "-$pid" 2>/dev/null || break; sleep 0.2; done
        kill -9 -- "-$pid" 2>/dev/null || true
    done
}

COMMAND="${1:-}"
[ $# = 0 ] || shift
case "$COMMAND $#" in
    "up 2" | "serve 1" | "check 3" | "check 4" | "logs 1" | "down 0") "$COMMAND" "$@" ;;
    "ssh 0" | "ssh 1") echo "ssh NAME CMD..." >&2; exit 2 ;;
    ssh\ *) on "$@" ;;
    *) sed -n '2,22p' "${BASH_SOURCE[0]}" >&2; exit 2 ;;
esac
