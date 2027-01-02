#!/bin/bash
# lab-preflight.sh SIZE: this machine can be a lab runner of that size
# (docs/lab-runner.md, "Minimum size"). SIZE: lab-3node, lab-3control (the same
# machine: three nodes of the same size), lab-2node, lab-3small, or
# smoke, what the one node of the smoke job needs. The limits are a bit under
# the documented sizes: the VM's own system takes its share. PREFLIGHT_DIR:
# where the disk space is needed (default /). PREFLIGHT_MEMINFO: for the tests.
#
# NODE_MEM_MB: the memory of a node, when the runner sets it (lab-cluster.sh).
# Two nodes never have Ceph, so smaller ones will do, and with them a smaller
# machine. Three nodes have it in the test of a release: no other size for them.
# lab-3small is three nodes that never have it: their size is fixed, so that a
# runner that sets NODE_MEM_MB for its two nodes can take that job too.
set -euo pipefail
FAILED=0 WHY=""
case "${1:-}" in
    lab-3node | lab-3control)
        CPUS=12 MEM_GIB=46 DISK_GB=360      # the memory is for nodes of 13312 MiB (lab-cluster.sh)
        [ "${NODE_MEM_MB:-13312}" = 13312 ] || {
            echo "FAIL NODE_MEM_MB: '$NODE_MEM_MB', three nodes need 13312 (MiB) for Ceph: do not set it"; exit 1; } ;;
    lab-2node)
        # The nodes' disks are thin: a fresh install and a hop wrote 26 GB
        CPUS=8 DISK_GB=60 NODE="${NODE_MEM_MB:-12288}"
        if ! [[ "$NODE" =~ ^[1-9][0-9]{3,6}$ ]] || [ "$NODE" -lt 4096 ]; then
            echo "FAIL NODE_MEM_MB: '$NODE', a k4all node needs 4096 (MiB) or more"
            exit 1
        fi
        MEM_GIB=$(((2 * NODE + 1023) / 1024 + 6))
        WHY=": 2 nodes of $NODE MiB (NODE_MEM_MB) and 6 GiB for the rest" ;;
    lab-3small) CPUS=8 MEM_GIB=23 DISK_GB=60 WHY=": 3 nodes of 5632 MiB (lab-cluster.sh) and 6 GiB for the rest" ;;
    smoke) CPUS=4 MEM_GIB=14 DISK_GB=60 ;;
    *) echo "usage: lab-preflight.sh lab-3node|lab-3control|lab-2node|lab-3small|smoke" >&2; exit 2 ;;
esac
need() { # WHAT HAVE NEED [WHY]
    if [ "$2" -ge "$3" ]; then echo "ok   $1: $2 (at least $3)"
    else echo "FAIL $1: $2, at least $3 needed${4:-}"; FAILED=1; fi
}
need "vCPU" "$(nproc)" "$CPUS"
need "RAM, GiB" "$(awk '/^MemTotal/ { print int($2 / 1048576) }' "${PREFLIGHT_MEMINFO:-/proc/meminfo}")" "$MEM_GIB" "$WHY"
need "free disk, GB" "$(df --output=avail -B1000000000 "${PREFLIGHT_DIR:-/}" | tail -1 | tr -d ' ')" "$DISK_GB"
if [ -r /dev/kvm ] && [ -w /dev/kvm ]; then echo "ok   /dev/kvm"
else echo "FAIL /dev/kvm: turn on nested virtualization for this VM (CPU type host)"; FAILED=1; fi
# ping is in Ubuntu's own image: lab-control-look.py asks with it
[ "${1:-}" = lab-3control ] && PING=ping || PING=""
for tool in qemu-system-x86_64 qemu-img xorriso sshpass zstd dnsmasq iptables gh python3 jq curl $PING; do
    PATH="$PATH:/usr/sbin" command -v "$tool" >/dev/null || { echo "FAIL no $tool"; FAILED=1; }
done
python3 -c 'import yaml' || { echo "FAIL no PyYAML"; FAILED=1; }
exit "$FAILED"
