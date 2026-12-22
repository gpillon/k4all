#!/bin/bash
# lab-preflight.sh SIZE: this machine can be a lab runner of that size
# (docs/lab-runner.md, "Minimum size"). SIZE: lab-3node, lab-2node, or
# smoke, what the one node of the smoke job needs. The limits are a bit under
# the documented sizes: the VM's own system takes its share. PREFLIGHT_DIR:
# where the disk space is needed (default /).
set -euo pipefail
case "${1:-}" in
    lab-3node) CPUS=12 MEM_GIB=46 DISK_GB=360 ;;
    lab-2node) CPUS=8 MEM_GIB=30 DISK_GB=250 ;;
    smoke) CPUS=4 MEM_GIB=14 DISK_GB=60 ;;
    *) echo "usage: lab-preflight.sh lab-3node|lab-2node|smoke" >&2; exit 2 ;;
esac
FAILED=0
need() { # WHAT HAVE NEED
    if [ "$2" -ge "$3" ]; then echo "ok   $1: $2 (at least $3)"
    else echo "FAIL $1: $2, at least $3 needed"; FAILED=1; fi
}
need "vCPU" "$(nproc)" "$CPUS"
need "RAM, GiB" "$(awk '/^MemTotal/ { print int($2 / 1048576) }' /proc/meminfo)" "$MEM_GIB"
need "free disk, GB" "$(df --output=avail -B1000000000 "${PREFLIGHT_DIR:-/}" | tail -1 | tr -d ' ')" "$DISK_GB"
if [ -r /dev/kvm ] && [ -w /dev/kvm ]; then echo "ok   /dev/kvm"
else echo "FAIL /dev/kvm: turn on nested virtualization for this VM (CPU type host)"; FAILED=1; fi
for tool in qemu-system-x86_64 qemu-img xorriso sshpass zstd dnsmasq iptables gh python3 jq curl; do
    PATH="$PATH:/usr/sbin" command -v "$tool" >/dev/null || { echo "FAIL no $tool"; FAILED=1; }
done
python3 -c 'import yaml' || { echo "FAIL no PyYAML"; FAILED=1; }
exit "$FAILED"
