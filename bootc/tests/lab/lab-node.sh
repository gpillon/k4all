#!/bin/bash
# lab-node.sh: start a node from its installed disk, WORK_DIR/disk.qcow2, in
# place of test-iso-install.sh: the same machine, the same environment. NET_TAP,
# NET_MAC, SSH_HOST, WORK_DIR, MEM_MB, SMP, DISK_CACHE, BOOT_TIMEOUT, and
# DATA_DISK, a second disk. Writes 0 to WORK_DIR/up when SSH answers, and ends
# with the VM. lab-cluster.sh, which starts it, ends its whole session.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
: "${NET_TAP:?}" "${NET_MAC:?}" "${SSH_HOST:?}" "${WORK_DIR:?}" "${MEM_MB:?}" "${SMP:?}"
drive() { echo "file=$1,if=none,format=qcow2,id=$2${DISK_CACHE:+,cache=$DISK_CACHE}"; }
# Last of the devices: QEMU gives PCI slots in order, and the network card must
# keep the one that the installer saw (enp0s3).
DATA=()
# shellcheck disable=SC2054 # qemu option lists use commas
[ -z "${DATA_DISK:-}" ] || DATA=(-drive "$(drive "$DATA_DISK" data0)" -device virtio-blk-pci,drive=data0)

qemu-system-x86_64 \
    -name k4all-boot -machine q35 -accel kvm -cpu host -m "$MEM_MB" -smp "$SMP" \
    -drive "$(drive "$WORK_DIR/disk.qcow2" disk0)" -device virtio-blk-pci,drive=disk0,bootindex=1 \
    -netdev "tap,id=net0,ifname=$NET_TAP,script=no,downscript=no" \
    -device "virtio-net-pci,netdev=net0,mac=$NET_MAC" \
    -object rng-random,filename=/dev/urandom,id=rng0 -device virtio-rng-pci,rng=rng0 \
    "${DATA[@]}" \
    -serial "file:$WORK_DIR/boot-serial.log" -display none &
QEMU=$!
END=$((SECONDS + ${BOOT_TIMEOUT:-900}))
until SSH_PORT=22 "$HERE/../vm/vm-ssh.sh" true 2>/dev/null; do
    kill -0 "$QEMU" || { echo "QEMU has ended"; exit 1; }
    [ "$SECONDS" -lt "$END" ] || { echo "no SSH after ${BOOT_TIMEOUT:-900} s"; kill "$QEMU"; exit 1; }
    sleep "${POLL:-5}"
done
echo 0 >"$WORK_DIR/up"
wait "$QEMU"
