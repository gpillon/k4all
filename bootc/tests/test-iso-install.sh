#!/bin/bash
# =============================================================================
# K4All bootc ISO Install Test (QEMU/KVM)
# =============================================================================
# End-to-end test of the unattended Anaconda ISO: boots the ISO, drives the
# real kickstart install (partitioning, K4All addon, kubeadm init), reboots
# into the installed system, and verifies the cluster comes up.
#
# This exercises what the container-based tests (test-image.sh, test-runtime.sh)
# cannot: real disk partitioning, the actual Anaconda/kickstart flow, and a
# real kernel boot (ph2 OVS bridge + reboot, systemd first-boot chain, etc).
#
# Two phases, two separate QEMU processes:
#   Phase A (install): boot vmlinuz/initrd extracted from the ISO directly,
#     with console=ttyS0 so the whole Anaconda install is captured to a
#     serial log. -no-reboot makes QEMU exit by itself when the kickstart's
#     `reboot` fires at the end of install — that's how we know it's done.
#   Phase B (verify):  boot the resulting qcow2 disk normally (no ISO, no
#     -kernel), wait for SSH, then check the cluster is Ready.
#
# Requires: qemu-kvm (or qemu-system-x86_64), xorriso, sshpass, python3.
#
# Usage:
#   ./tests/test-iso-install.sh path/to/k4all-bootstrap.iso
#   ISO=output/k4all-bootstrap.iso ./tests/test-iso-install.sh
#
# KS_FILE: some ISOs (e.g. the "attended" build) embed a kickstart that
#   requires interactive storage configuration and cannot auto-install. Set
#   KS_FILE to a standalone kickstart (e.g. iso/ks/ks-bootstrap.cfg) to
#   override it: the file is served over HTTP to the guest (host reachable at
#   10.0.2.2 under QEMU user networking) via inst.ks=, replacing whatever
#   inst.ks the ISO's own grub.cfg baked in.
#
# VNC_DISPLAY: set to watch/interact with the VM live (e.g. VNC_DISPLAY=:1
#   listens on 127.0.0.1:5901 under QEMU's numbering: port = 5900 + display).
#   Connect with any VNC client, or drive it headlessly with vncdotool:
#     pip install vncdotool
#     vncdo -s 127.0.0.1::5901 capture screen.png
#     vncdo -s 127.0.0.1::5901 key alt-f2                # switch VT (shell)
#     vncdo -s 127.0.0.1::5901 type 'some command' key enter
#   Note: vncdotool's `type` does not reliably send shift for symbols (seen:
#   '*' -> '8', '>' -> '.', '_' -> '-') — avoid those chars, or use a regex
#   dot in place of `_`/`*` when grepping, and read output on-screen (via
#   `capture`) rather than redirecting to a file.
#
# NO_AUTO_REBOOT: for manual/interactive debugging (e.g. via VNC). Anaconda
#   reboots automatically both on a normal kickstart completion AND on a
#   fatal non-interactive error (e.g. incomplete mandatory spokes) — this
#   races you against the clock. When set, a debug kickstart is generated
#   from the real one (iso/ks/ks-bootstrap.cfg, unless KS_FILE is already
#   set) with an extra early `%pre` that masks systemd's reboot/poweroff/halt
#   targets, so nothing can actually restart the VM. The script then just
#   waits on the QEMU process (foreground) instead of running Phase A's
#   completion checks or Phase B/C — stop it yourself (Ctrl-C) when done.
#
# Tunables (env vars):
#   DISK_SIZE       (default: 60G)
#   MEM_MB          (default: 8192)
#   DISK_CACHE      (default: QEMU's) the cache mode of the VM's disk. unsafe
#                   ignores its flushes: faster, for a disk nobody keeps.
#   DATA_DISK       (default: none) a qcow2 file: a second disk of the installed
#                    system. The installer does not see it
#   BOOT_SMBIOS     (default: none) one -smbios argument of QEMU for the installed
#                   system: systemd reads credentials from there. Not for the installer
#   SMP             (default: 4)
#   SSH_PORT        (default: 2222)
#   HTTP_PORT       (default: random 8000-8999 — only used with KS_FILE)
#   NET_TAP         (default: none, QEMU user networking — a tap device of this
#                    user on a bridge: the lab's, bootc/tests/lab/lab-network.sh)
#   NET_MAC, SSH_HOST, GUEST_HOST_IP
#                   (with NET_TAP, all needed: the guest's MAC, the address the
#                    bridge's DHCP gives it, and this host's on the bridge;
#                    SSH_PORT is then the guest's own, default 22)
#   KS_FILE         (default: none — use the ISO's own embedded kickstart)
#   VNC_DISPLAY     (default: none — set e.g. ":1" to enable a VNC display)
#   NO_AUTO_REBOOT  (default: false — see above)
#   NODE_ROLE       (default: bootstrap) worker or control: the ISO is that one's. Its node
#                    has no cluster to check: instead of phases D and E the
#                    test waits until its first boot is over and it can join one
#   KEEP_VM_RUNNING (default: false — after all checks, leave the installed VM
#                    running until Ctrl-C or shutdown from inside the guest)
#   INSTALL_TIMEOUT (default: 2400  seconds — Anaconda install)
#   INSTALL_STALL_SECONDS (default: 300) an installer that stands still for so
#                    long ends the test, with what is known of it in
#                    EVIDENCE_DIR/install-stall. 0: nobody looks, and the VM has
#                    no monitor (the lab's lab-cluster.sh does both itself)
#   EVIDENCE_DIR    (default: WORK_DIR/evidence)
#   BOOT_TIMEOUT    (default: 300   seconds — first real boot to SSH)
#   CLUSTER_TIMEOUT (default: 600   seconds — kubeadm init + node Ready)
#   OPERATOR_TIMEOUT (default: 900  seconds — operator and managed workloads)
#   WORK_DIR        (default: subfolder of VM_VOLUMES_DIR, see below)
#   VM_VOLUMES_DIR  (default: /mnt/f/fcos/k4all-qemu-test if present, else /tmp)
#   KEEP_WORK_DIR   (default: false — set true to inspect logs/disk after run)
#   REQUIRE_KVM     (default: false — set true to fail instead of falling back
#                    to TCG when /dev/kvm is not usable: CI, where TCG would
#                    only run into the job timeout)
#   KNOWN_UNITS     (default: none — a list of known failed units, such as
#                    bootc/tests/vm/known-failed-units.txt: the failed units it
#                    knows for INSTALLED_RELEASE are reported, not failed)
#   INSTALLED_RELEASE (default: none — the release the ISO installs, vX.Y.Z,
#                    for the "before vX.Y.Z" entries of KNOWN_UNITS)
#   AFTER_INSTALL   (default: none — a command run on this host after phase E,
#                    while the installed VM still runs, e.g. the VM test's
#                    bootc/tests/vm/after-install.sh. It gets SSH_HOST, SSH_PORT,
#                    GUEST_HOST_IP, GUEST_HOST_BIND, WORK_DIR
#                    and INSTALL_RESULT (0 when phases C-E passed) in its
#                    environment, and the test fails when it fails.)
# =============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BOOTC_DIR="$(dirname "$SCRIPT_DIR")"

ISO="${1:-${ISO:-${BOOTC_DIR}/output/k4all-bootstrap.iso}}"

DISK_SIZE="${DISK_SIZE:-60G}"
MEM_MB="${MEM_MB:-8192}"
SMP="${SMP:-4}"
NODE_ROLE="${NODE_ROLE:-bootstrap}"
NET_TAP="${NET_TAP:-}"
if [ -n "$NET_TAP" ]; then
    : "${NET_MAC:?NET_TAP needs NET_MAC}" "${SSH_HOST:?NET_TAP needs SSH_HOST}"
    : "${GUEST_HOST_IP:?NET_TAP needs GUEST_HOST_IP}"
    SSH_PORT="${SSH_PORT:-22}"
    GUEST_HOST_BIND="$GUEST_HOST_IP"
else
    NET_MAC=""
    SSH_HOST=127.0.0.1
    SSH_PORT="${SSH_PORT:-2222}"
    GUEST_HOST_IP=10.0.2.2
    GUEST_HOST_BIND=127.0.0.1
fi
INSTALL_TIMEOUT="${INSTALL_TIMEOUT:-2400}"
INSTALL_STALL_SECONDS="${INSTALL_STALL_SECONDS:-300}"
BOOT_TIMEOUT="${BOOT_TIMEOUT:-300}"
CLUSTER_TIMEOUT="${CLUSTER_TIMEOUT:-600}"
OPERATOR_TIMEOUT="${OPERATOR_TIMEOUT:-900}"
KS_FILE="${KS_FILE:-}"
HTTP_PORT="${HTTP_PORT:-$((8000 + RANDOM % 1000))}"
VNC_DISPLAY="${VNC_DISPLAY:-}"
VNC_ARGS=()
if [ -n "$VNC_DISPLAY" ]; then
    VNC_ARGS=(-vnc "$VNC_DISPLAY" -k en-us)
fi
NO_AUTO_REBOOT="${NO_AUTO_REBOOT:-false}"
KEEP_VM_RUNNING="${KEEP_VM_RUNNING:-false}"
REQUIRE_KVM="${REQUIRE_KVM:-false}"
AFTER_INSTALL="${AFTER_INSTALL:-}"
KNOWN_UNITS="${KNOWN_UNITS:-}"
INSTALLED_RELEASE="${INSTALLED_RELEASE:-}"

# Test VM disks/logs are large — default to the /mnt/f/fcos volume when it's
# available (WSL's own disk is space-constrained) rather than /tmp.
DEFAULT_VM_VOLUMES_DIR="/tmp"
[ -d /mnt/f/fcos ] && DEFAULT_VM_VOLUMES_DIR="/mnt/f/fcos/k4all-qemu-test"
VM_VOLUMES_DIR="${VM_VOLUMES_DIR:-$DEFAULT_VM_VOLUMES_DIR}"
mkdir -p "$VM_VOLUMES_DIR"

WORK_DIR="${WORK_DIR:-$(mktemp -d "${VM_VOLUMES_DIR}/run.XXXXXX")}"
KEEP_WORK_DIR="${KEEP_WORK_DIR:-false}"

SSH_USER="core"
SSH_PASS="core"

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[0;33m'; CYAN='\033[0;36m'; BOLD='\033[1m'; NC='\033[0m'
info()  { echo -e "${CYAN}▸ $1${NC}"; }
ok()    { echo -e "  ${GREEN}✓${NC} $1"; }
fail()  { echo -e "  ${RED}✗${NC} $1"; }
warn()  { echo -e "  ${YELLOW}!${NC} $1"; }
phase() { echo -e "\n${BOLD}━━━ $1 ━━━${NC}"; }

keep_vm_running_if_requested() {
    if [ "$KEEP_VM_RUNNING" = "true" ] && [ -n "$QEMU_PID" ] && kill -0 "$QEMU_PID" 2>/dev/null; then
        echo ""
        ok "Installed VM left running for interactive use."
        if [ -n "$VNC_DISPLAY" ]; then
            local vnc_port=$((5900 + ${VNC_DISPLAY#:}))
            info "VNC remains available at 127.0.0.1:${vnc_port}."
        fi
        info "SSH remains available at ${SSH_HOST}:${SSH_PORT}."
        info "Press Ctrl-C here, or shut down the guest, to stop the VM."
        wait "$QEMU_PID"
        QEMU_PID=""
    fi
}

QEMU_PID=""
HTTP_SERVER_PID=""
cleanup() {
    if [ -n "$QEMU_PID" ] && kill -0 "$QEMU_PID" 2>/dev/null; then
        kill "$QEMU_PID" 2>/dev/null || true
        wait "$QEMU_PID" 2>/dev/null || true
    fi
    if [ -n "$HTTP_SERVER_PID" ] && kill -0 "$HTTP_SERVER_PID" 2>/dev/null; then
        kill "$HTTP_SERVER_PID" 2>/dev/null || true
        wait "$HTTP_SERVER_PID" 2>/dev/null || true
    fi
    if [ "$KEEP_WORK_DIR" != "true" ]; then
        rm -rf "$WORK_DIR"
    else
        echo "Work dir kept at: $WORK_DIR"
    fi
}
trap cleanup EXIT

# ---------------------------------------------------------------------------
# Pre-flight
# ---------------------------------------------------------------------------
phase "PRE-FLIGHT"

QEMU_BIN=""
for candidate in qemu-system-x86_64 qemu-kvm /usr/libexec/qemu-kvm; do
    if command -v "$candidate" &>/dev/null; then QEMU_BIN="$(command -v "$candidate")"; break; fi
    if [ -x "$candidate" ]; then QEMU_BIN="$candidate"; break; fi
done
[ -n "$QEMU_BIN" ] || { fail "qemu-kvm / qemu-system-x86_64 not found"; exit 1; }
ok "qemu binary: $QEMU_BIN"

command -v xorriso &>/dev/null || { fail "xorriso not found (dnf install xorriso)"; exit 1; }
command -v sshpass &>/dev/null || { fail "sshpass not found (dnf install sshpass)"; exit 1; }
command -v ss &>/dev/null || { fail "ss not found (dnf install iproute)"; exit 1; }

if [ -n "$KS_FILE" ]; then
    [ -f "$KS_FILE" ] || { fail "KS_FILE not found: $KS_FILE"; exit 1; }
    command -v python3 &>/dev/null || { fail "python3 not found (needed to serve KS_FILE over HTTP)"; exit 1; }
    ok "Custom kickstart: $KS_FILE (will override the ISO's embedded one)"
fi

KVM_ARGS="-accel kvm -cpu host"
if [ "$REQUIRE_KVM" = "true" ] && ! { [ -r /dev/kvm ] && [ -w /dev/kvm ]; }; then
    fail "/dev/kvm is not usable and REQUIRE_KVM=true"
    ls -l /dev/kvm 2>&1 | sed 's/^/    /' || true
    exit 1
fi
if [ ! -r /dev/kvm ]; then
    echo -e "  ${YELLOW}⚠${NC} /dev/kvm not accessible — falling back to TCG (much slower)"
    KVM_ARGS="-accel tcg -cpu max"
fi

if [ -n "$VNC_DISPLAY" ]; then
    VNC_PORT=$((5900 + ${VNC_DISPLAY#:}))
    ok "VNC enabled: 127.0.0.1:${VNC_PORT} (display ${VNC_DISPLAY})"
fi

[ -f "$ISO" ] || { fail "ISO not found: $ISO (build it first: make iso-unattended-bootstrap)"; exit 1; }
ok "ISO: $ISO"
ok "Work dir: $WORK_DIR"

# Never let verification attach to an unrelated machine.  Without this
# guard QEMU can fail its hostfwd bind while the SSH polling loop connects to
# whatever was already listening on SSH_PORT, producing a false PASS.
if [ -n "$NET_TAP" ]; then
    if timeout 5 bash -c "exec 3<>/dev/tcp/${SSH_HOST}/${SSH_PORT}" 2>/dev/null; then
        fail "${SSH_HOST} already answers; refusing to run against an unrelated VM"
        exit 1
    fi
elif ss -H -ltn "sport = :${SSH_PORT}" | grep -q .; then
    fail "SSH port ${SSH_PORT} is already in use; refusing to run against an unrelated VM"
    ss -H -ltnp "sport = :${SSH_PORT}" 2>/dev/null | sed 's/^/    /' || true
    exit 1
fi

# QEMU's CD-ROM emulation reading directly off a DrvFS mount (/mnt/*, i.e. a
# Windows drive under WSL) has shown flaky, sometimes-hanging I/O in testing.
# Cache the ISO on local (ext4) storage and boot from that copy instead —
# only the qcow2 disk needs to live on the space-constrained volume.
QEMU_ISO="$ISO"
case "$ISO" in
    /mnt/*)
        ISO_CACHE_DIR="${BOOTC_DIR}/.cache/iso-cache"
        mkdir -p "$ISO_CACHE_DIR"
        ISO_CACHED="${ISO_CACHE_DIR}/$(basename "$ISO")"
        if [ ! -f "$ISO_CACHED" ] || [ "$(stat -c%s "$ISO")" != "$(stat -c%s "$ISO_CACHED" 2>/dev/null || echo -1)" ]; then
            info "Caching ISO locally (avoids flaky DrvFS CD-ROM I/O): $ISO_CACHED"
            cp "$ISO" "$ISO_CACHED.tmp" && mv "$ISO_CACHED.tmp" "$ISO_CACHED"
        fi
        QEMU_ISO="$ISO_CACHED"
        ok "Using local ISO cache: $QEMU_ISO"
        ;;
esac

DISK="$WORK_DIR/disk.qcow2"
qemu-img create -f qcow2 "$DISK" "$DISK_SIZE" >/dev/null
ok "Created disk: $DISK ($DISK_SIZE)"

# ---------------------------------------------------------------------------
# Extract kernel/initrd + boot args from the ISO
# ---------------------------------------------------------------------------
phase "EXTRACT BOOT ASSETS FROM ISO"

VMLINUZ="$WORK_DIR/vmlinuz"
INITRD="$WORK_DIR/initrd.img"

for kpath in /images/pxeboot/vmlinuz /isolinux/vmlinuz; do
    xorriso -osirrox on -indev "$QEMU_ISO" -extract "$kpath" "$VMLINUZ" 2>/dev/null && break
done
for ipath in /images/pxeboot/initrd.img /isolinux/initrd.img; do
    xorriso -osirrox on -indev "$QEMU_ISO" -extract "$ipath" "$INITRD" 2>/dev/null && break
done
[ -f "$VMLINUZ" ] || { fail "Could not find vmlinuz in ISO"; exit 1; }
[ -f "$INITRD" ]  || { fail "Could not find initrd.img in ISO"; exit 1; }
ok "Extracted vmlinuz + initrd.img"

GRUB_CFG="$WORK_DIR/grub.cfg"
for gpath in /EFI/BOOT/grub.cfg /boot/grub2/grub.cfg; do
    xorriso -osirrox on -indev "$QEMU_ISO" -extract "$gpath" "$GRUB_CFG" 2>/dev/null && break
done
[ -f "$GRUB_CFG" ] || { fail "Could not find grub.cfg in ISO"; exit 1; }

# Grab the kernel command line from the first (default, auto-boot) menuentry.
BASE_ARGS="$(awk '/^[[:space:]]*linux(efi)?[[:space:]]/{ $1=""; sub(/^[[:space:]]*\/images\/pxeboot\/vmlinuz[[:space:]]*/,""); print; exit }' "$GRUB_CFG" | sed 's/^ *//;s/ *$//')"
[ -n "$BASE_ARGS" ] || { fail "Could not parse kernel args from grub.cfg"; exit 1; }
ok "Base kernel args: $BASE_ARGS"

if [ "$NO_AUTO_REBOOT" = "true" ] && [ -z "$KS_FILE" ]; then
    REAL_KS="${BOOTC_DIR}/iso/ks/ks-bootstrap.cfg"
    [ -f "$REAL_KS" ] || { fail "NO_AUTO_REBOOT: real kickstart not found: $REAL_KS"; exit 1; }
    KS_FILE="$WORK_DIR/ks-noreboot.cfg"
    cp "$REAL_KS" "$KS_FILE"
    # Extra, separate %pre section — masks systemd's reboot/poweroff/halt
    # targets before anything (kickstart completion or a fatal cmdline
    # error) gets a chance to actually restart the VM.
    cat >>"$KS_FILE" <<'EOF'

%pre --interpreter=/bin/bash
systemctl mask reboot.target poweroff.target halt.target \
    systemd-reboot.service systemd-poweroff.service systemd-halt.service \
    ctrl-alt-del.target 2>/dev/null || true
%end
EOF
    ok "NO_AUTO_REBOOT: generated debug kickstart from $REAL_KS -> $KS_FILE"
fi

if [ -n "$KS_FILE" ]; then
    # Strip whatever inst.ks the ISO baked in and serve our own kickstart
    # over HTTP — the guest reaches the host at 10.0.2.2 under QEMU user
    # networking, at GUEST_HOST_IP on a bridge. ip=dhcp ensures the
    # installer brings up networking early enough in the initramfs to fetch it.
    BASE_ARGS="$(echo "$BASE_ARGS" | sed -E 's/inst\.ks=[^ ]+//')"

    HTTP_DIR="$WORK_DIR/http"
    mkdir -p "$HTTP_DIR"
    cp "$KS_FILE" "$HTTP_DIR/ks.cfg"
    python3 -m http.server "$HTTP_PORT" --directory "$HTTP_DIR" --bind "$GUEST_HOST_BIND" \
        >"$WORK_DIR/http-server.log" 2>&1 &
    HTTP_SERVER_PID=$!
    sleep 1
    kill -0 "$HTTP_SERVER_PID" 2>/dev/null || { fail "Kickstart HTTP server failed to start"; cat "$WORK_DIR/http-server.log"; exit 1; }
    ok "Serving $KS_FILE at http://${GUEST_HOST_IP}:${HTTP_PORT}/ks.cfg (pid $HTTP_SERVER_PID)"

    BASE_ARGS="$BASE_ARGS ip=dhcp inst.ks=http://${GUEST_HOST_IP}:${HTTP_PORT}/ks.cfg"
fi

# Force text-mode: we're headless (no VGA/display), and not every kickstart
# sets "text --non-interactive" itself (e.g. standalone ones meant for manual
# PXE use) — without it Anaconda tries to start a GUI and hangs forever here.
# Also mask brltty.service: it probes serial ports for braille displays,
# which collides with using ttyS0 as our console and can hang the boot.
# sysrq_always_enabled: for the task dump of an installer that stands still. The
# installed system does not get it.
# plymouth.enable=0: with plymouth, the program of the boot screen, an installer can stand
# still at Switch Root until somebody presses a key (k4all#363). The ISOs up to v2.8.5 start
# it. It also copied the steps of the boot to the serial port. Without it systemd writes them,
# to the last console=, and with "quiet" only when show_status says so.
APPEND="$BASE_ARGS plymouth.enable=0 systemd.show_status=1 inst.text systemd.mask=brltty.service sysrq_always_enabled console=tty0 console=ttyS0,115200n8"

# ---------------------------------------------------------------------------
# PHASE A: run the unattended install
# ---------------------------------------------------------------------------
phase "PHASE A: ANACONDA INSTALL (timeout ${INSTALL_TIMEOUT}s)"

INSTALL_LOG="$WORK_DIR/install-serial.log"
info "Serial log: $INSTALL_LOG (tail -f it in another shell to watch progress)"

# With NO_AUTO_REBOOT, reboot is masked *inside* the guest — drop -no-reboot
# here too so that if anything ever slips past the mask, QEMU just reboots
# the VM back into the same installer (via -kernel/-initrd) instead of
# exiting and losing the debug session.
NOREBOOT_FLAG=(-no-reboot)
# shellcheck disable=SC2054 # qemu option lists use commas
NET_ARGS=(-netdev user,id=net0)
[ "$NO_AUTO_REBOOT" = "true" ] && NOREBOOT_FLAG=()
# With NO_AUTO_REBOOT, also forward SSH_PORT -> guest:22 — the debug console
# (or its %pre) is expected to enable sshd manually with a normal TCP
# listener (e.g. `cp sshd_config.anaconda sshd_config; systemctl start sshd`;
# vsock-only debugging via the built-in generator has its own quirks — see
# the module docstring — so plain TCP is the reliable path here).
[ "$NO_AUTO_REBOOT" = "true" ] && NET_ARGS=(-netdev "user,id=net0,hostfwd=tcp::${SSH_PORT}-:22")
# The installed system: SSH through a port forward, or straight on the bridge.
BOOT_NET_ARGS=(-netdev "user,id=net0,hostfwd=tcp::${SSH_PORT}-:22")
if [ -n "$NET_TAP" ]; then
    NET_ARGS=(-netdev "tap,id=net0,ifname=${NET_TAP},script=no,downscript=no")
    BOOT_NET_ARGS=("${NET_ARGS[@]}")
fi
NIC="virtio-net-pci,netdev=net0${NET_MAC:+,mac=${NET_MAC}}"

MONITOR="$WORK_DIR/monitor.sock"
MONITOR_ARGS=()
# QEMU does not start with a socket whose path is too long (107 bytes).
[ "$INSTALL_STALL_SECONDS" -eq 0 ] || [ "${#MONITOR}" -gt 100 ] \
    || MONITOR_ARGS=(-monitor "unix:$MONITOR,server=on,wait=off")

# shellcheck disable=SC2086
$QEMU_BIN \
    -name k4all-install -machine q35 $KVM_ARGS \
    -m "$MEM_MB" -smp "$SMP" \
    -drive file="$DISK",if=none,format=qcow2,id=disk0${DISK_CACHE:+,cache=${DISK_CACHE}} \
    -device virtio-blk-pci,drive=disk0,bootindex=1 \
    -cdrom "$QEMU_ISO" \
    -kernel "$VMLINUZ" -initrd "$INITRD" -append "$APPEND" \
    "${NET_ARGS[@]}" -device "$NIC" \
    -object rng-random,filename=/dev/urandom,id=rng0 -device virtio-rng-pci,rng=rng0 \
    -serial file:"$INSTALL_LOG" \
    "${VNC_ARGS[@]}" -display none "${NOREBOOT_FLAG[@]}" "${MONITOR_ARGS[@]}" \
    &
QEMU_PID=$!

if [ "$NO_AUTO_REBOOT" = "true" ]; then
    echo ""
    ok "NO_AUTO_REBOOT: reboot is masked inside the guest — this VM will stay up indefinitely."
    if [ -n "$VNC_DISPLAY" ]; then
        VNC_PORT=$((5900 + ${VNC_DISPLAY#:}))
        info "Connect via VNC (127.0.0.1:${VNC_PORT}) to debug interactively."
    fi
    info "SSH is forwarded to 127.0.0.1:${SSH_PORT} -> guest:22 (enable sshd yourself from the console)."
    info "Press Ctrl-C to stop the VM and exit."
    wait "$QEMU_PID"
    QEMU_PID=""
    exit 0
fi

# The CPU time that QEMU's threads had or waited for, in 1/100 s. With the wait, because
# on a loaded host a guest that works can get little.
cpu_wanted() {
    { cat "/proc/$QEMU_PID"/task/*/schedstat 2>/dev/null || true; } \
        | awk '{ ns += $1 + $2 } END { if (!NR) exit 1; printf "%d\n", ns / 1e7 }'
}

# Exit 0 when the installer stands still: at each look of INSTALL_STALL_SECONDS there was
# no new byte on its console and no write to its disk, and in all that time its CPUs were
# idle. A step that works and says nothing needs a whole CPU (100 %), an idle guest a few
# percent for its clock. Called every LOOK seconds. A look that comes much too late means
# that this host stood still, and the count begins again.
LOOK=10
IDLE_PERCENT=25     # of one CPU
LOOKS=()            # since the last byte or write: "TIME CPU", in 1/100 s
SEEN="" LAST_TIME=0 LAST_CPU=0 CPU_SUM=0 CPU_PERCENT="?"
stands_still() {
    local seen now cpu from before need=$(((INSTALL_STALL_SECONDS + LOOK - 1) / LOOK))
    cpu=$(cpu_wanted) || return 1
    read -r now _ </proc/uptime
    now=${now/./}
    seen=$(stat -c '%s %y' "$INSTALL_LOG" "$DISK" 2>/dev/null) || true
    if [ "$seen" != "$SEEN" ] || [ $((now - LAST_TIME)) -gt $((LOOK * 300)) ]; then
        LOOKS=()
    fi
    # Less than before: a thread of QEMU has ended, and took its time with it.
    [ "$cpu" -le "$LAST_CPU" ] || CPU_SUM=$((CPU_SUM + cpu - LAST_CPU))
    SEEN=$seen LAST_TIME=$now LAST_CPU=$cpu
    LOOKS+=("$now $CPU_SUM")
    CPU_PERCENT="?"
    [ "${#LOOKS[@]}" -gt "$need" ] || return 1
    read -r from before <<<"${LOOKS[-need - 1]}"
    CPU_PERCENT=$((100 * (CPU_SUM - before) / (now - from + 1)))
    [ "$CPU_PERCENT" -lt "$IDLE_PERCENT" ]
}

# The last line of the installer's console, without the terminal's control sequences.
last_line() {
    { tail -c 20000 "$INSTALL_LOG" 2>/dev/null || true; } | tr -d '\r\0' \
        | LC_ALL=C sed -E $'s/\x1b\\[[0-?]*[ -\\/]*[@-~]//g; s/\x1b[ -\\/]*[0-~]//g' \
        | { grep -av '^[[:space:]]*$' || echo "(an empty console)"; } | tail -1 | cut -c1-200
}

monitor() { "$SCRIPT_DIR/lab/lab-monitor.py" "$MONITOR" "$@" >>"$STALL_DIR/monitor.log" 2>&1; }

# What an installer that does not end looks like, before its VM is stopped. The task dump
# is the last: it takes keys, and a key can wake an installer.
STALL_DIR="${EVIDENCE_DIR:-$WORK_DIR/evidence}/install-stall"
install_evidence() {
    local size now last still=0
    mkdir -p "$STALL_DIR"
    tail -c 20000 "$INSTALL_LOG" >"$STALL_DIR/console-end.log" 2>/dev/null || true
    echo "  Evidence: $STALL_DIR"
    if [ ! -S "$MONITOR" ]; then
        warn "the VM has no monitor: no state of its CPUs, no screenshot, no task dump"
        return 0
    fi
    # Twice the registers: a CPU that goes on is at another place.
    if monitor "info status" "info registers -a" "info blockstats" "info registers -a"; then
        ok "the state of the CPUs: monitor.log"
    else
        warn "QEMU's monitor did not tell the state of the CPUs: monitor.log"
    fi
    # A QEMU before 7.1 has no png.
    monitor "screendump $STALL_DIR/screen.png -f png" || true
    [ -s "$STALL_DIR/screen.png" ] || monitor "screendump $STALL_DIR/screen.ppm" || true
    if [ -s "$STALL_DIR/screen.png" ] || [ -s "$STALL_DIR/screen.ppm" ]; then
        ok "a screenshot: screen.png or screen.ppm"
    else
        warn "no screenshot: monitor.log"
    fi

    # SysRq 9: all messages come to the console. w, l, t: the tasks that are blocked, what
    # the CPUs do, all tasks.
    size=$(stat -c %s "$INSTALL_LOG" 2>/dev/null || echo 0)
    last=$size
    monitor "sendkey alt-sysrq-9" "sendkey alt-sysrq-w" "sendkey alt-sysrq-l" "sendkey alt-sysrq-t" || true
    for _ in $(seq 60); do
        sleep 1
        now=$(stat -c %s "$INSTALL_LOG" 2>/dev/null || echo 0)
        if [ "$now" -gt "$last" ]; then still=0; else still=$((still + 1)); fi
        last=$now
        [ "$still" -lt 3 ] || break
    done
    tail -c "+$((size + 1))" "$INSTALL_LOG" >"$STALL_DIR/tasks.log" 2>/dev/null || true
    if grep -aq 'sysrq: Show' "$STALL_DIR/tasks.log"; then
        ok "a dump of its tasks: tasks.log"
    else
        warn "no task dump: the guest did not accept the key ($((last - size)) bytes came on the console after it)"
    fi
}

elapsed=0
INSTALL_OK=false
STALLED=false
while [ $elapsed -lt "$INSTALL_TIMEOUT" ]; do
    if ! kill -0 "$QEMU_PID" 2>/dev/null; then
        # QEMU exited on its own — that's the expected signal (kickstart `reboot` + -no-reboot)
        INSTALL_OK=true
        break
    fi
    if [ "$INSTALL_STALL_SECONDS" -gt 0 ] && stands_still; then
        STALLED=true
        break
    fi
    sleep "$LOOK"
    elapsed=$((elapsed + LOOK))
done

if ! $INSTALL_OK; then
    AT=$(last_line)
    if $STALLED; then
        WHY="the installer stood still for ${INSTALL_STALL_SECONDS}s, after ${elapsed}s, at: ${AT}"
        fail "$WHY"
        echo "  Nothing new on its console, no write to its disk, and its CPUs were idle (${CPU_PERCENT} % of one)."
        echo "  This says nothing about the candidate: nothing of it was tested. Run it again. Only an"
        echo "  installer that stands still at the same place each time points to its ISO."
        [ -z "${GITHUB_ACTIONS:-}" ] || echo "::error::No verdict on the candidate: $WHY"
    else
        fail "Install did not finish within ${INSTALL_TIMEOUT}s — killing QEMU"
        echo "  Its console is at: ${AT} (its CPUs in the last ${INSTALL_STALL_SECONDS}s: ${CPU_PERCENT} % of one)"
    fi
    echo "  Last 40 lines of $INSTALL_LOG:"
    tail -40 "$INSTALL_LOG" 2>/dev/null | sed 's/^/    /'
    [ "$INSTALL_STALL_SECONDS" -eq 0 ] || install_evidence
    exit 1
fi
QEMU_PID=""
ok "Anaconda install finished (QEMU exited on kickstart reboot)"

# Anaconda also reboots after a fatal non-interactive error.  A bare qcow2
# header is only a few hundred KiB, while a completed bootc installation is
# much larger, so reject the false-success case before trying Phase B.
DISK_FILE_SIZE=$(stat -c%s "$DISK")
MIN_INSTALLED_DISK_SIZE=$((10 * 1024 * 1024))
if [ "$DISK_FILE_SIZE" -lt "$MIN_INSTALLED_DISK_SIZE" ]; then
    fail "Anaconda rebooted without installing the disk (qcow2 is only ${DISK_FILE_SIZE} bytes)"
    echo "  This usually means a fatal kickstart/incomplete-spoke error."
    exit 1
fi
ok "Installed disk contains data ($(du -h "$DISK" | awk '{print $1}'))"

if grep -qiE 'traceback|installation failed' "$INSTALL_LOG"; then
    fail "Install log contains error markers"
    grep -iE 'traceback|installation failed' "$INSTALL_LOG" | tail -20 | sed 's/^/    /'
    exit 1
fi

# ---------------------------------------------------------------------------
# PHASE B: boot the installed disk for real, verify the cluster
# ---------------------------------------------------------------------------
phase "PHASE B: BOOT INSTALLED SYSTEM (timeout ${BOOT_TIMEOUT}s to SSH)"

# Last of the devices: QEMU gives PCI slots in order, and the network card must
# keep the one that the installer saw (enp0s3).
DATA_ARGS=()
# shellcheck disable=SC2054 # qemu option lists use commas
[ -z "${DATA_DISK:-}" ] || DATA_ARGS=(
    -drive "file=${DATA_DISK},if=none,format=qcow2,id=data0${DISK_CACHE:+,cache=${DISK_CACHE}}"
    -device virtio-blk-pci,drive=data0)

SMBIOS_ARGS=()
[ -z "${BOOT_SMBIOS:-}" ] || SMBIOS_ARGS=(-smbios "$BOOT_SMBIOS")

BOOT_LOG="$WORK_DIR/boot-serial.log"
info "Serial log: $BOOT_LOG"

# shellcheck disable=SC2086
$QEMU_BIN \
    -name k4all-boot -machine q35 $KVM_ARGS \
    -m "$MEM_MB" -smp "$SMP" \
    -drive file="$DISK",if=none,format=qcow2,id=disk0${DISK_CACHE:+,cache=${DISK_CACHE}} \
    -device virtio-blk-pci,drive=disk0,bootindex=1 \
    "${BOOT_NET_ARGS[@]}" -device "$NIC" \
    -object rng-random,filename=/dev/urandom,id=rng0 -device virtio-rng-pci,rng=rng0 \
    "${DATA_ARGS[@]}" "${SMBIOS_ARGS[@]}" \
    -serial file:"$BOOT_LOG" \
    "${VNC_ARGS[@]}" -display none \
    &
QEMU_PID=$!

# Host-forwarding errors happen during QEMU startup.  Catch them before the
# SSH loop can accidentally reach a pre-existing listener on the same port.
sleep 1
if ! kill -0 "$QEMU_PID" 2>/dev/null; then
    wait "$QEMU_PID" 2>/dev/null || true
    QEMU_PID=""
    fail "QEMU exited during boot startup (the SSH/VNC port may be in use)"
    tail -40 "$BOOT_LOG" 2>/dev/null | sed 's/^/    /'
    exit 1
fi

SSH() {
    sshpass -p "$SSH_PASS" ssh -p "$SSH_PORT" \
        -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
        -o ConnectTimeout=5 -o LogLevel=ERROR \
        "${SSH_USER}@${SSH_HOST}" "$@"
}

elapsed=0
SSH_OK=false
while [ $elapsed -lt "$BOOT_TIMEOUT" ]; do
    kill -0 "$QEMU_PID" 2>/dev/null || { fail "QEMU exited unexpectedly during boot"; tail -40 "$BOOT_LOG" | sed 's/^/    /'; exit 1; }
    if SSH "true" 2>/dev/null; then
        # Check again after SSH: the connection is only valid while the QEMU
        # process launched above is still alive.
        kill -0 "$QEMU_PID" 2>/dev/null || { fail "QEMU exited while SSH became reachable"; exit 1; }
        SSH_OK=true
        break
    fi
    sleep 5
    elapsed=$((elapsed + 5))
done
$SSH_OK || { fail "SSH not reachable within ${BOOT_TIMEOUT}s"; tail -40 "$BOOT_LOG" | sed 's/^/    /'; exit 1; }
ok "SSH reachable (user: $SSH_USER)"

phase "PHASE C: STORAGE VERIFICATION"

STORAGE_OK=true
if SSH "sudo vgs rootvg vg_data >/dev/null 2>&1"; then
    ok "rootvg and vg_data exist"
else
    fail "Expected rootvg and vg_data were not both found"
    STORAGE_OK=false
fi

if SSH "test -z \"\$(sudo swapon --show --noheadings)\" && ! sudo lsblk -rno FSTYPE | grep -qx swap && ! sudo lvs --noheadings -o lv_name 2>/dev/null | grep -qi swap"; then
    ok "No active swap, swap filesystem, or swap LV exists"
else
    fail "Swap exists in the installed system"
    STORAGE_OK=false
fi

ROOTVG_MB=$(SSH "sudo vgs --units m --nosuffix --noheadings -o vg_size rootvg 2>/dev/null" | tr -d ' ' || true)
VGDATA_MB=$(SSH "sudo vgs --units m --nosuffix --noheadings -o vg_size vg_data 2>/dev/null" | tr -d ' ' || true)
OS_PERCENT=$(awk -v root="$ROOTVG_MB" -v data="$VGDATA_MB" 'BEGIN { if (root+data > 0) printf "%.1f", root*100/(root+data); else print "0" }')
if awk -v pct="$OS_PERCENT" 'BEGIN { exit !(pct >= 77 && pct <= 83) }'; then
    ok "LVM allocation is approximately 80/20 (OS: ${OS_PERCENT}%)"
else
    fail "Unexpected LVM allocation (rootvg=${ROOTVG_MB:-?} MiB, vg_data=${VGDATA_MB:-?} MiB, OS=${OS_PERCENT}%)"
    STORAGE_OK=false
fi

# Each sets VERIFIED. Never call them in a condition: that turns set -e off.
VERIFIED=false

first_boot() { # WHO IS_OVER: wait until the command IS_OVER is true on the node
    local elapsed=0
    phase "PHASE D: FIRST BOOT OF $1 (timeout ${CLUSTER_TIMEOUT}s)"
    while [ "$elapsed" -lt "$CLUSTER_TIMEOUT" ]; do
        if SSH "$2" 2>/dev/null; then
            ok "The first boot is over: the node can join a cluster"
            VERIFIED=true
            return 0
        fi
        sleep 10
        elapsed=$((elapsed + 10))
    done
    fail "The first boot was not over within ${CLUSTER_TIMEOUT}s"
    SSH "systemctl list-units --no-pager 'fck8s-*'; sudo ls -l /opt/k4all" | sed 's/^/    /' || true
}

# A worker is ready to join once its setup has rebooted it for the last time
# (setup-k8s-ph3.sh) and CRI-O runs again.
verify_worker() {
    first_boot "A WORKER" 'sudo test -e /opt/k4all/setup-ph3.done \
        && [ "$(sudo stat -c %Y /opt/k4all/setup-ph3.done)" -lt "$(awk "/^btime/ { print \$2 }" /proc/stat)" ] \
        && systemctl is-active --quiet crio'
}

# Another control plane is ready to join when its setup has done its last step: the
# reboot of a worker at the end of phase 3 is not one of a control plane.
# shellcheck disable=SC2317 # called as verify_$NODE_ROLE
verify_control() {
    first_boot "ANOTHER CONTROL PLANE" 'sudo test -e /opt/k4all/setup-ph3.done \
        && sudo test -e /opt/k4all/k8s-setup-init.done && systemctl is-active --quiet crio'
}

# shellcheck disable=SC2317 # called as verify_$NODE_ROLE
verify_bootstrap() {
phase "PHASE D: CLUSTER VERIFICATION (timeout ${CLUSTER_TIMEOUT}s)"

elapsed=0
NODE_READY=false
while [ $elapsed -lt "$CLUSTER_TIMEOUT" ]; do
    if SSH "sudo test -f /etc/kubernetes/admin.conf && sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl get nodes --no-headers 2>/dev/null | grep -q ' Ready'"; then
        NODE_READY=true
        break
    fi
    sleep 15
    elapsed=$((elapsed + 15))
done

if $NODE_READY; then
    ok "Node is Ready"
else
    fail "Node not Ready within ${CLUSTER_TIMEOUT}s"
fi

phase "PHASE E: K4ALL OPERATOR VERIFICATION (timeout ${OPERATOR_TIMEOUT}s)"

# cilium-operator has two pods that never share a node: on a cluster of one node the second
# one is always Pending, before k4all-operator v0.8.1. The look at the pods leaves out a pod of
# that name and says so, and then node-checks.py asks whether it is that one alone. Without
# Cilium there is none.
second_cilium_operator_waits() {
    SSH "sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl get nodes,pods -A -o json" 2>/dev/null \
        | python3 "$SCRIPT_DIR/vm/node-checks.py" one-node
}

elapsed=0
OPERATOR_OK=false
while [ $elapsed -lt "$OPERATOR_TIMEOUT" ]; do
    if WAITS=$(SSH "sudo systemctl is-active --quiet fck8s-operator-deploy.service && \
sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl get clusterconfig k4all-cluster-config >/dev/null 2>&1 && \
sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl get releasemanifest k4all >/dev/null 2>&1 && \
test \"\$(sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl get clusterconfig k4all-cluster-config -o jsonpath='{.spec.features.ovsBridge.enabled}')\" = true && \
sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl rollout status -n k4all-operator-system deployment/k4all-operator-controller-manager --timeout=5s >/dev/null 2>&1 && \
sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl rollout status -n topolvm-system daemonset/topolvm-lvmd-0 --timeout=5s >/dev/null 2>&1 && \
sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl rollout status -n topolvm-system daemonset/topolvm-node --timeout=5s >/dev/null 2>&1 && \
sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl rollout status -n traefik daemonset/traefik --timeout=5s >/dev/null 2>&1 && \
sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl get pods -A --no-headers 2>/dev/null | awk '\$2 ~ /^cilium-operator-/ && \$4 == \"Pending\" { waits = 1; next } \$4 != \"Completed\" { split(\$3, ready, \"/\"); if (ready[1] != ready[2] || \$4 != \"Running\") exit 1 } END { if (waits) print \"cilium-operator\" }'") \
            && { [ -z "$WAITS" ] || second_cilium_operator_waits; }; then
        OPERATOR_OK=true
        break
    fi
    if SSH "sudo systemctl is-failed --quiet fck8s-operator-deploy.service"; then
        break
    fi
    sleep 10
    elapsed=$((elapsed + 10))
done

if $OPERATOR_OK; then
    ok "Operator service, rollout, ClusterConfig, and ReleaseManifest are ready"
    ok "ClusterConfig has features.ovsBridge.enabled=true"
    ok "TopoLVM, Traefik, and all non-completed pods are ready"
    [ -z "$WAITS" ] || info "But for the second pod of cilium-operator, which waits for a second node"
else
    fail "K4All operator deployment did not become ready within ${OPERATOR_TIMEOUT}s"
    SSH "sudo systemctl status fck8s-operator-deploy.service --no-pager --full" | sed 's/^/    /' || true
    SSH "sudo journalctl -u fck8s-operator-deploy.service -b --no-pager -n 100" | sed 's/^/    /' || true
    SSH "sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl logs -n k4all-operator-system deployment/k4all-operator-controller-manager --all-containers --tail=100" | sed 's/^/    /' || true
fi

echo ""
info "Final state:"
SSH "sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl get nodes -o wide 2>/dev/null" | sed 's/^/    /' || true
echo ""
SSH "sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl get pods -A --no-headers 2>/dev/null | head -30" | sed 's/^/    /' || true
echo ""
info "Failed systemd units (if any):"
FAILED_UNITS=$(SSH "sudo systemctl --failed --no-legend --plain" || true)
KNOWN_FAILED=""
if [ -n "$KNOWN_UNITS" ] && [ -n "${FAILED_UNITS//[[:space:]]/}" ]; then
    # Only the units the list does not know for this release fail the test.
    KNOWN_FAILED=$(printf '%s\n' "$FAILED_UNITS" \
        | python3 "$SCRIPT_DIR/vm/node-checks.py" units "$KNOWN_UNITS" \
            --version "$INSTALLED_RELEASE" 2>&1 >/dev/null)
    FAILED_UNITS=$(printf '%s\n' "$FAILED_UNITS" \
        | python3 "$SCRIPT_DIR/vm/node-checks.py" units "$KNOWN_UNITS" \
            --version "$INSTALLED_RELEASE" 2>/dev/null)
fi
if [ -n "${KNOWN_FAILED//[[:space:]]/}" ]; then
    warn "Known failed systemd units of ${INSTALLED_RELEASE:-this release} ($(basename "$KNOWN_UNITS")):"
    echo "$KNOWN_FAILED" | sed 's/^/    /'
fi
if [ -z "${FAILED_UNITS//[[:space:]]/}" ]; then
    SYSTEMD_OK=true
    ok "No failed systemd units${KNOWN_FAILED:+ other than the known ones}"
else
    SYSTEMD_OK=false
    fail "Failed systemd units found"
    echo "$FAILED_UNITS" | sed 's/^/    /'
fi

echo ""
if $NODE_READY && $OPERATOR_OK && $SYSTEMD_OK; then VERIFIED=true; fi
}

"verify_$NODE_ROLE"
if $VERIFIED && $STORAGE_OK; then
    echo -e "${GREEN}ISO install + cluster bring-up: PASS${NC}"
    RESULT=0
else
    echo -e "${RED}ISO install + cluster bring-up: FAIL${NC}"
    RESULT=1
fi

if [ -n "$AFTER_INSTALL" ]; then
    phase "AFTER INSTALL: $AFTER_INSTALL"
    if SSH_HOST="$SSH_HOST" SSH_PORT="$SSH_PORT" GUEST_HOST_IP="$GUEST_HOST_IP" \
            GUEST_HOST_BIND="$GUEST_HOST_BIND" WORK_DIR="$WORK_DIR" INSTALL_RESULT="$RESULT" \
            bash -c "$AFTER_INSTALL"; then
        ok "AFTER_INSTALL passed"
    else
        fail "AFTER_INSTALL failed"
        RESULT=1
    fi
fi

keep_vm_running_if_requested
exit "$RESULT"
