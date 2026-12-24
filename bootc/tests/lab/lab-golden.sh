#!/bin/bash
# lab-golden.sh use SET       make the nodes' disks in CLUSTER_DIR from SET, as
#                             copies on write. Exit 1 when there is no such set
#                             that may be used
# lab-golden.sh make SET...   for the owner of a lab, not for a job: put these
#                             sets in LAB_GOLDEN. Copies the good ones from
#                             LAB_GOLDEN_OLD, installs and saves the others
#
# Golden disks: the disks of a whole cluster that was installed, joined, settled
# and shut down cleanly. A hop starts from them in place of an install.
# SET is RELEASE/SIZE/WORKLOADS, as v2.7.7/lab-3node/ceph-vm; lab-golden.py has
# the rules. Each node keeps its name, its certificates and its address, which
# the private bridge gives it again: a set is one cluster, never two at once.
#
# LAB_GOLDEN is their directory. In a lab on Kubernetes it is a disk of its own,
# with the file system label k4all-golden (runner/kubevirt/build-golden.sh). No
# job writes it: what one job leaves must not decide the result of another.
#
# use leaves CLUSTER_DIR/golden.json, what it found, for lab-result.py. make
# deletes nothing: LAB_GOLDEN is new each time, and what it left out is not there.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LAB_GOLDEN="${LAB_GOLDEN:-/var/lib/k4all-lab/golden}"
DEVICE="${LAB_GOLDEN_DEVICE:-/dev/disk/by-label/k4all-golden}"
# Why the launcher attached none, as the serial of another disk (launcher.sh).
NOTES="${LAB_GOLDEN_NOTES:-/dev/disk/by-id/virtio-golden-}"
REPO="${GITHUB_REPOSITORY:-gpillon/k4all}"
: "${CLUSTER_DIR:?}"

say() { echo "$(date -u +%T) $*"; }
rules() { "$HERE/lab-golden.py" "$@"; }

key() { # SET
    local path="repos/$REPO/releases/tags/${1%%/*}" list='.assets[] | "\(.name) \(.digest)"'
    # gh does not work without a token, and the owner of a lab may have none.
    if [ -n "${GH_TOKEN:-}" ]; then gh api "$path" --jq "$list"
    else curl -fsSL --retry 5 "https://api.github.com/$path" | jq -r "$list"; fi | rules key "$1"
}

use() { # SET
    local dir disk name why="" keyfile="$CLUSTER_DIR/golden-key.json" found="$CLUSTER_DIR/golden.json"
    if [ -d "$LAB_GOLDEN" ]; then :
    elif [ -e "$DEVICE" ]; then
        sudo mkdir -p "$LAB_GOLDEN"
        sudo mount -o ro "$DEVICE" "$LAB_GOLDEN" || why="the disk with the golden disks cannot be mounted"
    elif [ -e "$NOTES"not-ready ]; then why="the golden disks of the lab are not ready, or being deleted"
    elif [ -e "$NOTES"no-copy ]; then why="the lab could not give this VM a copy of its golden disks"
    elif [ -e "$NOTES"stuck ]; then
        why="the lab could not give this VM a copy of its golden disks, and what it had begun to make went away late"
    fi
    if [ -n "$why" ]; then :
    elif ! key "$1" >"$keyfile"; then why="cannot tell which ISOs the release has"
    elif ! rules find "$LAB_GOLDEN" "$1" "$keyfile" >"$found" && [ ! -s "$found" ]; then
        why="the golden disks of $1 cannot be read"
    fi
    [ -z "$why" ] || jq -n --arg set "$1" --arg why "$why" \
        '{used: false, set: $set, built: null, reason: $why}' >"$found"
    if [ "$(jq .used "$found")" != true ]; then
        say "a fresh install: $(jq -r .reason "$found")"
        return 1
    fi
    dir=$(jq -r .dir "$found")
    while read -r name; do
        mkdir -p "$CLUSTER_DIR/$name"
        for disk in "$dir/$name".*.qcow2; do
            qemu-img create -q -f qcow2 -F qcow2 -b "$disk" \
                "$CLUSTER_DIR/$name/$(basename "${disk#"$dir/$name."}")" || {
                jq -c '.used = false | .reason = "no copy of them could be made"' "$found" >"$found.new"
                mv "$found.new" "$found"
                return 1
            }
        done
    done <"$CLUSTER_DIR/nodes"
    say "golden disks of $1, built $(jq -r .built "$found")"
}

settled() {
    { save releasemanifest get releasemanifest k4all && save pods get pods -A; } || return 10
    "$HERE/../vm/node-checks.py" settled "$FACTS" || return 10
}

build() { # SET KEY_FILE DIR: with a CLUSTER_DIR of its own
    local release size workloads name disk
    IFS=/ read -r release size workloads <<<"$1"
    export LAB_WORKLOADS=$workloads INSTALLED_RELEASE=$release USE_GOLDEN=
    # shellcheck source=scenario.sh
    . "$HERE/scenario.sh"
    mkdir -p "$CLUSTER_DIR/out"
    "$HERE/lab-cluster.sh" up "$release" "$size"
    # Mode manual, before the disks wait for weeks: a node that then finds that
    # it missed its window would upgrade itself.
    echo '{}' >"$CLUSTER_DIR/no-graph.json"
    "$HERE/lab-cluster.sh" serve "$CLUSTER_DIR/no-graph.json"
    "$HERE/lab-workloads.sh" setup "$CLUSTER_DIR/out"
    FACTS="$CLUSTER_DIR/out" POLL="${POLL:-10}"
    # shellcheck source=cluster-facts.sh
    . "$HERE/cluster-facts.sh"
    until_done "${SETTLE_TIMEOUT:-1800}" settled
    "$HERE/lab-cluster.sh" stop
    while read -r name; do
        for disk in "$CLUSTER_DIR/$name"/*.qcow2; do
            qemu-img convert -O qcow2 "$disk" "$3/$name.$(basename "$disk")"
        done
    done <"$CLUSTER_DIR/nodes"
    sync
    rules seal "$3" "$2"
}

make_sets() { # SET...
    local set new keyfile work="$CLUSTER_DIR" number=0 failed=0
    for set in "$@"; do
        number=$((number + 1))
        keyfile="$work.key$number" new="$LAB_GOLDEN/$set"
        if ! key "$set" >"$keyfile"; then failed=1; continue; fi
        if [ -e "$new" ]; then
            say "FAIL $set: is in LAB_GOLDEN already, which must be new"
            failed=1; continue
        fi
        mkdir -p "$new"
        if [ -n "${LAB_GOLDEN_OLD:-}" ] \
                && rules find "$LAB_GOLDEN_OLD" "$set" "$keyfile" >/dev/null; then
            say "$set: copying"
            # The seal last, as when it was built.
            cp --sparse=always "$LAB_GOLDEN_OLD/$set"/*.qcow2 "$new/" && sync \
                && cp "$LAB_GOLDEN_OLD/$set/golden.json" "$new/" || failed=1
        else
            say "$set: building"
            # A process of its own: set -e does not work in a condition.
            CLUSTER_DIR="$work.$number" "$0" build "$set" "$keyfile" "$new" \
                || { say "FAIL $set: no golden disks"; failed=1; }
        fi
        du -sh "$new"
    done
    chmod -R a+rX "$LAB_GOLDEN"
    sync
    return "$failed"
}

COMMAND="${1:-}"
[ $# = 0 ] || shift
case "$COMMAND $#" in
    "use 1") use "$1" ;;
    "build 3") build "$@" ;;        # make's own
    "make 0") echo "make SET..." >&2; exit 2 ;;
    make\ *) make_sets "$@" ;;
    *) sed -n '2,7p' "${BASH_SOURCE[0]}" >&2; exit 2 ;;
esac
