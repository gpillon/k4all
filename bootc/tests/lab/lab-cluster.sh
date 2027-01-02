#!/bin/bash
# lab-cluster.sh up VERSION SIZE     install a k4all cluster from the ISOs of
#                                    the release VERSION, without a person: one
#                                    control plane and the workers of SIZE
#                                    (lab-3node, lab-3small: two, lab-2node: one), or three
#                                    control planes (lab-3control). Exit 0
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
# lab-cluster.sh stop                shut the nodes down cleanly: their disks can
#                                    be started again
# lab-cluster.sh down                switch the nodes and the graph server off
#
# The nodes are nested VMs on the private bridge (lab-network.sh up, before).
# They stay on after `up`: a scenario puts its own steps between these. Each
# may be called under `timeout`: the nodes do not end with it.
#
# CLUSTER_DIR, needed, is the state: "nodes" (the names, the control plane
# first), "times" (WHAT SECONDS), "failures" (one a line), "stalls" (the installs
# that stood still, one line for each thing done about it), and a directory per
# node with its disk, disk.qcow2, and its logs. A node is a
# test-iso-install.sh that keeps its VM: its pid is in NAME/pid, and NAME/up
# appears when it can be used. "graph" is the graph server's directory. A hop
# leaves the boot of each node before it in NAME/boot-before.
#
# USE_GOLDEN=true: up starts from golden disks when the lab has the right ones
# (lab-golden.sh), and installs else. LAB_WORKLOADS=ceph-vm: each node gets a
# second, blank disk and more memory, for lab-workloads.sh (default none).
#
# LAB_CNI=cilium: the cluster runs Cilium in place of Calico (the default). An admin
# chooses it when the first node is installed and nowhere else, in the installer or in a
# kickstart. So the control plane is installed with the kickstart of its own ISO, where
# only that word is another one (lab-cni-checks.py). The workers take the cluster's.
#
# lab-3control: three control planes and no worker, and kube-vip gives the API an address of
# its own, LAB_API_IP. An admin asks for that too when the first node is installed, so it is
# in the same kickstart (lab-control-checks.py). The other two are installed from the ISO for
# a control plane, as it is published. These disks are never golden: the install and the two
# joins are a part of what this size is for.
#
# lab-3small: the nodes of lab-3node with less memory, for a cluster without Ceph. It fits in
# a machine of 24 GiB, so another lab can take it while a hop runs. It is never golden: the
# install is what it is for.
#
# The published ISOs have no way to give a node its cluster. So the join is
# the README's, over SSH: generate_join.sh here, join_cluster.sh there.
#
# LAB_FAULT=no-join: the last node never joins, to see a scenario red.
# shellcheck disable=SC2154 # LAB_*: from network.env
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TESTS="$(dirname "$HERE")"
: "${CLUSTER_DIR:?}"
# shellcheck source=network.env
. "$HERE/network.env"

# Each node. The runner's own system and the cache of the nodes' disks have
# the rest of the documented sizes.
WORKLOADS="${LAB_WORKLOADS:-none}"
MEM_DEFAULT=12288
[ "$WORKLOADS" = none ] || MEM_DEFAULT=13312    # three fit in 48 GiB, just
export MEM_MB="${NODE_MEM_MB:-$MEM_DEFAULT}" SMP="${NODE_CPUS:-4}" DISK_SIZE="${NODE_DISK:-100G}"
JOIN_TIMEOUT="${JOIN_TIMEOUT:-600}"     # seconds, for the command on one worker
CONTROL_JOIN_TIMEOUT="${CONTROL_JOIN_TIMEOUT:-1200}"    # on a control plane: etcd gets a member too
READY_TIMEOUT="${READY_TIMEOUT:-900}"   # from the last join to all Ready
POLL="${POLL:-10}"
# An installer's console that ends at "Starting ... Switch Root..." for this long
# stands still for ever (2 of 116 installs until 2026-12-24). A good install has no
# such pause: from that line until the last reboot 113 of them took 70 to 312 s, and
# at least 70 s of that is work, which leaves no more than 242 s.
STALL_SECONDS="${STALL_SECONDS:-300}"
NUDGE_SECONDS="${NUDGE_SECONDS:-60}"    # then one key is pressed, and it has this long to go on
STALL_RETRIES=1                         # then its install starts again, this often
KILL_SECONDS=5      # a VM that hangs may need this long to be gone after kill -9
GRAPH_BIND="${GRAPH_BIND:-$LAB_HOST_IP}" GRAPH_PORT="${GRAPH_PORT:-8099}"
CNI="${LAB_CNI:-calico}" KS_PORT="${KS_PORT:-8098}"     # a random one could be GRAPH_PORT
KC="sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl"

say() { echo "$(date -u +%T) $*"; }
# A failure while golden disks are tried is no verdict: an install follows.
failure() { say "${TRYING:-FAIL} $*"; echo "$*" >>"$CLUSTER_DIR/failures"; }
nodes() { cat "$CLUSTER_DIR/nodes"; }
kind_of() { # NAME: which ISO it is installed from, and what it is then
    case "$1" in control) echo bootstrap ;; control*) echo control ;; *) echo worker ;; esac
}
three_controls() { grep -qx control2 "$CLUSTER_DIR/nodes"; }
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

start_node() { # NAME ROLE COMMAND...
    local name=$1 role=$2 dir="$CLUSTER_DIR/$1" tap mac ip data=""; shift 2
    mkdir -p "$dir"
    : >"$dir/up"
    read -r tap mac ip < <("$HERE/lab-network.sh" node "$name")
    [ "$WORKLOADS" = none ] || data="$dir/data.qcow2"
    # A session of its own: it goes on when this script ends.
    # shellcheck disable=SC2016 # its shell expands these
    NODE_ROLE=$role NET_TAP=$tap NET_MAC=$mac SSH_HOST=$ip SSH_PORT=22 DATA_DISK=$data \
        GUEST_HOST_IP=$LAB_HOST_IP WORK_DIR=$dir KEEP_WORK_DIR=true KEEP_VM_RUNNING=true \
        AFTER_INSTALL='echo "$INSTALL_RESULT" >"$WORK_DIR/up"' \
        setsid "$@" >"$dir/node.log" 2>&1 </dev/null &
    echo $! >"$dir/pid"
}

start_install() { # NAME
    # stalled() looks at the install, and has a remedy.
    local kind qemu ks="" env=("INSTALL_STALL_SECONDS=0")
    kind=$(kind_of "$1")
    if [ "$kind" = bootstrap ]; then
        [ "$CNI" != cilium ] || ks=cilium.ks
        ! three_controls || ks=kube-vip.ks      # made from cilium.ks when the cluster has Cilium
    fi
    [ -z "$ks" ] || env+=("KS_FILE=$CLUSTER_DIR/$ks" "HTTP_PORT=$KS_PORT")
    ! three_controls || env+=("INSTALLER_LOG=$CLUSTER_DIR/$1/installer.log")
    # With a monitor, for nudge. Without one the install is the same.
    ! qemu=$(command -v qemu-system-x86_64) || env+=("LAB_QEMU=$qemu" "PATH=$HERE/qemu:$PATH")
    if [ "$WORKLOADS" != none ]; then
        mkdir -p "$CLUSTER_DIR/$1"
        qemu-img create -q -f qcow2 "$CLUSTER_DIR/$1/data.qcow2" "${DATA_DISK_SIZE:-30G}"
    fi
    start_node "$1" "$kind" env "${env[@]}" "$TESTS/test-iso-install.sh" "$CLUSTER_DIR/iso/$kind.iso"
    say "$1: installing"
}

iso_kickstart() { # CLUSTER_DIR/iso.ks, from the bootstrap ISO
    xorriso -osirrox on -indev "$CLUSTER_DIR/iso/bootstrap.iso" -extract /osbuild.ks "$CLUSTER_DIR/iso.ks" 2>/dev/null
}

cilium_kickstart() { # CLUSTER_DIR/cilium.ks
    iso_kickstart && "$HERE/lab-cni-checks.py" kickstart <"$CLUSTER_DIR/iso.ks" >"$CLUSTER_DIR/cilium.ks"
}

kube_vip_kickstart() { # CLUSTER_DIR/kube-vip.ks, with Cilium when the cluster has it
    local from="$CLUSTER_DIR/cilium.ks"
    if [ "$CNI" = calico ]; then iso_kickstart && from="$CLUSTER_DIR/iso.ks" || return 1; fi
    "$HERE/lab-control-checks.py" kickstart "$LAB_API_IP/${LAB_SUBNET#*/}" <"$from" >"$CLUSTER_DIR/kube-vip.ks"
}

boots() { # NAME BOOT_ID BOOT_TIME of each node
    local name
    for name in $(nodes); do
        # shellcheck disable=SC2016 # the node's shell expands it
        on "$name" 'echo "$(hostname) $(cat /proc/sys/kernel/random/boot_id)" \
            "$(sed -n "s/^btime //p" /proc/stat)"' || return 1
    done
}

# The nodes run, and what the API says of them is from now.
wait_booted() {
    local text="" last="" dir="$CLUSTER_DIR/boot" deadline=$((SECONDS + READY_TIMEOUT))
    mkdir -p "$dir"
    while [ "$SECONDS" -lt "$deadline" ]; do
        if boots >"$dir/boots.txt" 2>/dev/null \
                && on control "$KC get nodes -o json" >"$dir/nodes.json" 2>/dev/null \
                && on control "$KC get pods -A -o json" >"$dir/pods.json" 2>/dev/null; then
            text=$("$HERE/lab-golden.py" booted "$dir") && return 0
        else
            text="a node or the API server does not answer"
        fi
        [ "$text" = "$last" ] || say "$text"
        last=$text
        sleep "$POLL"
    done
    failure "the golden disks: not up within ${READY_TIMEOUT}s: $text"
    return 1
}

from_golden() { # VERSION SIZE: exit 1 when it takes an install
    local name why start=$SECONDS TRYING="golden disks:" set="$1/$2/$WORKLOADS"
    [ "$CNI" = calico ] || set+="-$CNI"
    "$HERE/lab-golden.sh" use "$set" || return 1
    for name in $(nodes); do start_node "$name" golden "$HERE/lab-node.sh"; done
    if wait_installed && wait_booted; then
        # Pods that the shutdown ended stay as Failed, and nothing settles then.
        on control "$KC delete pods -A --field-selector status.phase=Failed" || true
        echo "boot $((SECONDS - start))" >>"$CLUSTER_DIR/times"
        say "$(nodes | wc -l) nodes of $1 run from golden disks after $((SECONDS - start)) s"
        return 0
    fi
    # Bad disks say nothing about a release.
    why="they did not start: $(paste -sd ';' "$CLUSTER_DIR/failures")"
    say "WARN a fresh install: the golden disks: $why"
    jq --arg why "$why" '.used = false | .warn = true | .reason = $why' "$CLUSTER_DIR/golden.json" >"$CLUSTER_DIR/golden.json.new"
    mv "$CLUSTER_DIR/golden.json.new" "$CLUSTER_DIR/golden.json"
    down
    : >"$CLUSTER_DIR/failures"
    return 1
}

stall() { say "WARN $*"; echo "$*" >>"$CLUSTER_DIR/stalls"; }

# The console of an install ends with the start of Switch Root. After it comes at
# most the question for the terminal's size (27 bytes, in a good install too) and an
# echo of the key. An installer that goes on writes some 200 bytes at once.
at_switch_root() { # NAME
    local end
    end=$(tail -c 300 "$CLUSTER_DIR/$1/install-serial.log" 2>/dev/null | tr -d '\r\n\0') || return 1
    [[ $end == *"Switch Root..."* ]] || return 1
    end=${end##*"Switch Root..."}
    [ "${#end}" -lt 60 ]
}

# Press one key on the VM's keyboard: that woke the one stalled install where a person
# had a keyboard. The serial port takes no input. The installer's last console= is
# tty0, so the key may reach it: not proven. What the CPUs do is read first: it may
# tell the cause.
nudge() { # NAME
    "$HERE/lab-monitor.py" "$CLUSTER_DIR/$1/monitor.sock" "info registers -a" "sendkey ret" \
        >"$CLUSTER_DIR/$1/monitor.log" 2>&1
}

# Exit 0 when the install stands still and a key does not help. SINCE and NUDGED,
# of wait_installed: when each node's console came to that line, and got the key.
stalled() { # NAME
    if ! at_switch_root "$1"; then
        [ -z "${NUDGED[$1]:-}" ] || stall "$1: the install went on after the key"
        unset "SINCE[$1]" "NUDGED[$1]"
        return 1
    fi
    : "${SINCE[$1]:=$SECONDS}"
    [ $((SECONDS - SINCE[$1])) -ge "$STALL_SECONDS" ] || return 1
    if [ -z "${NUDGED[$1]:-}" ]; then
        NUDGED[$1]=$SECONDS
        if nudge "$1"; then
            stall "$1: the install stands still at Switch Root for ${STALL_SECONDS}s: one key pressed on the VM's keyboard"
            return 1
        fi
        stall "$1: the install stands still at Switch Root for ${STALL_SECONDS}s: no key could be pressed on the VM's keyboard"
        return 0
    fi
    [ $((SECONDS - NUDGED[$1])) -ge "$NUDGE_SECONDS" ]
}

install_again() { # NAME: exit 1, with the failure, when it cannot be
    local dir="$CLUSTER_DIR/$1" try log
    try=$(($(find "$dir" -name 'node-stalled-*.log' | wc -l) + 1))
    if ! switch_off "$1"; then
        # It holds the node's network device and its disk.
        failure "$1: the VM that stands still at Switch Root cannot be ended:" \
            "process $(cat "$dir/pid") or a child of it is there ${KILL_SECONDS}s after kill -9"
        return 1
    fi
    if [ "$try" -gt "$STALL_RETRIES" ]; then
        failure "$1: the install stands still at Switch Root again, after $STALL_RETRIES new start"
        return 1
    fi
    for log in node install-serial monitor; do
        mv "$dir/$log.log" "$dir/$log-stalled-$try.log" 2>/dev/null || true
    done
    rm -f "$dir/disk.qcow2" "$dir/monitor.sock"
    stall "$1: the install is started again on a new disk ($try of $STALL_RETRIES)"
    start_install "$1"
    unset "SINCE[$1]" "NUDGED[$1]"
}

# Why an installer gave up, when its kickstart lets it tell (lab-control-checks.py).
installer_says() { # NAME
    sed -n '/k4all-lab: the installer gives up/,/k4all-lab: that is all/p' "$CLUSTER_DIR/$1/install-serial.log" 2>/dev/null \
        | tr -d '\r' | sed "s/^/    [$1] /" || true
}

wait_installed() {
    local name waiting bad=0
    local -A SINCE=() NUDGED=()
    waiting=$(nodes)
    while [ -n "$waiting" ]; do
        for name in $waiting; do
            if [ -s "$CLUSTER_DIR/$name/up" ]; then
                rm -f "$CLUSTER_DIR/$name/installer.log"
                if [ "$(cat "$CLUSTER_DIR/$name/up")" = 0 ]; then say "$name: is on"
                else failure "$name: its checks after the install failed"; bad=1; fi
            elif ! alive "$name"; then
                failure "$name: the install or the first boot failed"; bad=1
                installer_says "$name"
            elif stalled "$name"; then
                ! install_again "$name" || continue
                bad=1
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
    local code kind limit=$JOIN_TIMEOUT
    kind=$(kind_of "$1")
    [ "$kind" = worker ] || limit=$CONTROL_JOIN_TIMEOUT
    say "$1: joining"
    # sudo writes command lines to the journal, which is public later: the
    # code, with its token and a control plane's key, goes through stdin only.
    code=$(on control "sudo env HOME=/root KUBECONFIG=/etc/kubernetes/admin.conf \
            /var/opt/k4all/bin/generate_join.sh $kind --unattended" \
            2>"$CLUSTER_DIR/$1/generate-join.log" | grep '^kubeadm join ' | base64 -w0) || true
    if [ -z "$code" ]; then
        failure "$1: the control plane made no join command"
        sed 's/^/    /' "$CLUSTER_DIR/$1/generate-join.log"
        return 1
    fi
    # shellcheck disable=SC2016 # the node's shell expands it
    if ! timeout "$limit" "$0" ssh "$1" \
            'sudo env HOME=/root bash -c '\''read -r code; exec /var/opt/k4all/bin/join_cluster.sh "$code"'\' \
            <<<"$code" >"$CLUSTER_DIR/$1/join.log" 2>&1; then
        failure "$1: join_cluster.sh failed, or took more than ${limit}s"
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
    local names kinds="bootstrap worker" golden=${USE_GOLDEN:-} start name kind pids=() bad=0
    case "$2" in
        lab-3node) names="control worker1 worker2" ;;
        lab-2node) names="control worker1" ;;
        # whatever NODE_MEM_MB says: lab-preflight.sh counts with this
        lab-3small) names="control worker1 worker2" MEM_MB=5632 golden="" ;;
        lab-3control) names="control control2 control3" kinds="bootstrap control" golden="" ;;
        *) echo "SIZE is lab-3node, lab-3small, lab-2node or lab-3control, not '$2'" >&2; return 2 ;;
    esac
    mkdir -p "$CLUSTER_DIR"
    : >"$CLUSTER_DIR/times"
    : >"$CLUSTER_DIR/failures"
    : >"$CLUSTER_DIR/stalls"
    tr ' ' '\n' <<<"$names" >"$CLUSTER_DIR/nodes"
    # A node that must not join cannot come from a cluster it is in.
    if [ "$golden" = true ] && [ "${LAB_FAULT:-}" != no-join ] && from_golden "$1" "$2"; then
        return 0
    fi

    start=$SECONDS
    for kind in $kinds; do fetch "$1" "$kind" & pids+=($!); done
    for kind in $kinds; do
        wait "${pids[0]}" || { failure "cannot fetch the $kind ISO of $1"; bad=1; }
        pids=("${pids[@]:1}")
    done
    [ "$bad" = 0 ] || return 1
    echo "download $((SECONDS - start))" >>"$CLUSTER_DIR/times"
    say "the ISOs of $1 are here"
    [ "$CNI" = calico ] || cilium_kickstart \
        || { failure "the bootstrap ISO of $1 has no kickstart that could ask for Cilium"; return 1; }
    ! three_controls || kube_vip_kickstart \
        || { failure "the bootstrap ISO of $1 has no kickstart that could ask for kube-vip"; return 1; }

    start=$SECONDS
    for name in $names; do
        start_install "$name"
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
        [ "$(kind_of "$name")" = worker ] || continue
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
    # No check reads it. It is no .gz: one that is cut off would stop the upload (lab-redact.py).
    for name in $(nodes | grep ^control); do
        mkdir -p "$1/evidence/$name"
        timeout 90 "$0" ssh "$name" sudo sh -s collect etcd <"$HERE/lab-keep-ceph-logs.sh" \
            >"$1/evidence/$name/etcd.log" || say "$name: not all of etcd's log"
        ! three_controls || timeout 60 "$0" ssh "$name" \
            "sudo sh -c 'tail -c 5000000 /var/log/pods/kube-system_kube-vip-*/kube-vip/*.log'" </dev/null \
            >"$1/evidence/$name/kube-vip.log" 2>&1 || say "$name: not all of kube-vip's log"
    done
}

stop() {
    local name bad=0
    # The control plane last: the others' kubelets talk to it.
    for name in $(nodes | tac); do
        say "$name: shutting down"
        on "$name" sudo systemctl poweroff || true      # the connection drops
        for _ in $(seq "${STOP_TIMEOUT:-600}"); do alive "$name" || break; sleep 1; done
        if alive "$name"; then failure "$name: still on after ${STOP_TIMEOUT:-600}s"; bad=1; fi
    done
    return "$bad"
}

switch_off() { # NAME: exit 1 when it is not gone
    local pid
    pid=$(cat "$CLUSTER_DIR/$1/pid" 2>/dev/null) || return 0
    # The session: test-iso-install.sh and its QEMU.
    kill -- "-$pid" 2>/dev/null || true
    for _ in $(seq 50); do kill -0 -- "-$pid" 2>/dev/null || return 0; sleep 0.2; done
    kill -9 -- "-$pid" 2>/dev/null || true
    for _ in $(seq $((KILL_SECONDS * 5))); do kill -0 -- "-$pid" 2>/dev/null || return 0; sleep 0.2; done
    return 1
}

down() {
    local name
    for name in $(nodes 2>/dev/null) graph watch control-watch control-ready; do switch_off "$name" || true; done
}

COMMAND="${1:-}"
[ $# = 0 ] || shift
case "$COMMAND $#" in
    "up 2" | "serve 1" | "check 3" | "check 4" | "logs 1" | "stop 0" | "down 0") "$COMMAND" "$@" ;;
    "ssh 0" | "ssh 1") echo "ssh NAME CMD..." >&2; exit 2 ;;
    ssh\ *) on "$@" ;;
    *) sed -n '2,24p' "${BASH_SOURCE[0]}" >&2; exit 2 ;;
esac
