#!/bin/bash
# K4All Backup Script
# Creates a full application-level backup of a K4All node for restore after reinstallation.
#
# Usage:
#   k4all-backup.sh [output-path]
#
# output-path:
#   - if omitted: backup is written under /var/opt/k4all/backups/
#   - if it is a directory: backup is written there with an auto-generated filename
#   - if it ends with .tar.gz: it is treated as the full archive path
#
# Note:
#   The installer and the first boot take only files with such a name for backups:
#     k4all-backup-*.tar.gz
#   The archive gets its name when it is whole. Until then it is a .part file.

set -euo pipefail

# shellcheck disable=SC2154 # rc is set inside the trap
trap 'rc=$?; echo "[k4all-backup ERROR] line $LINENO: $BASH_COMMAND (rc=$rc)" >&2' ERR

BACKUP_MARKER="K4ALL_BACKUP_V2"
TIMESTAMP="$(date +%Y%m%d-%H%M%S)"
NODE_TYPE="$(cat /etc/node-type 2>/dev/null || echo "unknown")"
HOSTNAME_VAL="$(hostname)"
DEFAULT_OUTPUT="/var/opt/k4all/backups"

usage() {
    cat <<EOF
Usage: k4all-backup.sh [output-path]

Creates a full application-level backup of this K4All node, for a restore
after a reinstall (the installer's Restore).

output-path:
  - omitted: the backup is written under ${DEFAULT_OUTPUT}/
  - a directory: the backup is written there with an automatic file name
  - a path ending in .tar.gz: the archive itself

The installer and the first boot look for files named k4all-backup-*.tar.gz.

Options:
  -h, --help   show this help and exit
EOF
}

# The arguments are read before anything else: "--help" used to be taken as
# the output path (#82).
case "${1:-}" in
    -h|--help)
        usage
        exit 0
        ;;
    -*)
        echo "k4all-backup.sh: unknown option ${1}" >&2
        usage >&2
        exit 2
        ;;
esac
if [ "$#" -gt 1 ]; then
    echo "k4all-backup.sh: one output path at most, got $#" >&2
    usage >&2
    exit 2
fi
OUTPUT_ARG="${1:-$DEFAULT_OUTPUT}"

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

log()  { echo -e "${GREEN}[k4all-backup]${NC} $1"; }
warn() { echo -e "${YELLOW}[k4all-backup WARN]${NC} $1"; }
err()  { echo -e "${RED}[k4all-backup ERROR]${NC} $1" >&2; }

is_etcd_node() {
    [ -f /etc/kubernetes/manifests/etcd.yaml ] || [ -d /var/lib/etcd/member ]
}

save_etcd_snapshot_host() {
    local snapshot_path="$1"
    local endpoint="$2"
    local cacert="$3"
    local cert="$4"
    local key="$5"

    ETCDCTL_API=3 etcdctl snapshot save "$snapshot_path" \
        --endpoints="$endpoint" \
        --cacert="$cacert" \
        --cert="$cert" \
        --key="$key"
}

save_etcd_snapshot_podman() {
    local snapshot_path="$1"
    local endpoint="$2"
    local cacert_host="$3"
    local cert_host="$4"
    local key_host="$5"
    local manifest="$6"

    local etcd_image
    etcd_image="$(awk '/image:/ {print $2; exit}' "$manifest" 2>/dev/null || true)"

    if [ -z "${etcd_image:-}" ]; then
        warn "Unable to detect etcd image from $manifest"
        return 1
    fi

    local snapshot_dir snapshot_file
    snapshot_dir="$(dirname "$snapshot_path")"
    snapshot_file="$(basename "$snapshot_path")"

    log "  - host etcdctl unavailable or failed, trying via podman image: $etcd_image"

    podman run --rm --net=host \
        --security-opt label=disable \
        --entrypoint /usr/local/bin/etcdctl \
        -v /etc/kubernetes:/etc/kubernetes:ro \
        -v "$snapshot_dir:/backup:Z" \
        "$etcd_image" \
        snapshot save "/backup/$snapshot_file" \
        --endpoints="$endpoint" \
        --cacert="$cacert_host" \
        --cert="$cert_host" \
        --key="$key_host"
}

if [ "$(id -u)" -ne 0 ]; then
    err "This script must be run as root"
    exit 1
fi

# ============================================================================
# Output path handling
# ============================================================================

DEFAULT_ARCHIVE_NAME="k4all-backup-${NODE_TYPE}-${HOSTNAME_VAL}-${TIMESTAMP}.tar.gz"

if [ -d "$OUTPUT_ARG" ]; then
    BACKUP_DIR="$OUTPUT_ARG"
    ARCHIVE_PATH="${BACKUP_DIR}/${DEFAULT_ARCHIVE_NAME}"
elif [[ "$OUTPUT_ARG" == *.tar.gz ]]; then
    BACKUP_DIR="$(dirname "$OUTPUT_ARG")"
    ARCHIVE_PATH="$OUTPUT_ARG"
else
    BACKUP_DIR="$OUTPUT_ARG"
    ARCHIVE_PATH="${BACKUP_DIR}/${DEFAULT_ARCHIVE_NAME}"
fi

mkdir -p "$BACKUP_DIR"

ARCHIVE_BASENAME="$(basename "$ARCHIVE_PATH")"
if [[ ! "$ARCHIVE_BASENAME" =~ ^k4all-backup-.*\.tar\.gz$ ]]; then
    warn "Archive name '$ARCHIVE_BASENAME' does not match k4all-backup-*.tar.gz"
    warn "The installer and the first boot do not find it under this name"
fi

WORK_DIR="$(mktemp -d /tmp/k4all-backup.XXXXXX)"
PART=""     # the archive while it is not whole
WHY=""      # what went wrong with it
# Also when a signal ends the script. The last line is the one that a person
# reads, and k4all-upgrade puts it into its HOLD: no colors.
finish() {
    # A second signal would end bash here, half way: a terminal that closes can
    # send two. rm gets this too.
    trap '' HUP INT TERM
    rm -rf "$WORK_DIR"
    [ -n "$PART" ] || return 0
    rm -f "$PART"
    echo "[k4all-backup ERROR] No backup was made: ${ARCHIVE_PATH}: ${WHY:-stopped before it was whole}" >&2
}
trap finish EXIT

log "Starting K4All backup for ${NODE_TYPE} node '${HOSTNAME_VAL}'"

# ============================================================================
# Metadata
# ============================================================================

mkdir -p "$WORK_DIR/metadata"

# Only 1.x has its version in the JSON. A node of 2.x that was restored from a
# backup of 1.x can have that file too.
if [ -f /etc/k4all-release.yaml ]; then
    K4ALL_VERSION="$(yq -r '.spec.osImage.imageTag // "unknown"' /etc/k4all-release.yaml 2>/dev/null || echo 'unknown')"
else
    K4ALL_VERSION="$(jq -r '.version // "unknown"' /etc/k4all-config.json 2>/dev/null || echo 'unknown')"
fi
KUBELET_VERSION="$(kubelet --version 2>/dev/null | awk '{print $2}' || echo 'unknown')"
# The node's InternalIP: the restore pins kubelet to it (--node-ip).
NODE_IP=""
if [ -f /etc/kubernetes/admin.conf ] || [ -f /etc/kubernetes/kubelet.conf ]; then
    KCFG=/etc/kubernetes/admin.conf
    [ -f "$KCFG" ] || KCFG=/etc/kubernetes/kubelet.conf
    NODE_IP="$(kubectl --kubeconfig="$KCFG" get node "$HOSTNAME_VAL" \
        -o jsonpath='{.status.addresses[?(@.type=="InternalIP")].address}' 2>/dev/null \
        | awk '{print $1}' || true)"
fi

cat > "$WORK_DIR/metadata/backup-info.json" <<EOF
{
  "marker": "${BACKUP_MARKER}",
  "timestamp": "${TIMESTAMP}",
  "hostname": "${HOSTNAME_VAL}",
  "node_type": "${NODE_TYPE}",
  "k4all_version": "${K4ALL_VERSION}",
  "kubernetes_version": "${KUBELET_VERSION}",
  "node_ip": "${NODE_IP}"
}
EOF

log "  + metadata/backup-info.json"

# ============================================================================
# K4All configuration
# ============================================================================

log "Backing up K4All configuration..."
mkdir -p "$WORK_DIR/config"

for f in \
    /etc/k4all-config.json \
    /etc/k4all-config.yaml \
    /etc/k4all-upgrade.yaml \
    /etc/node-type \
    /etc/k4all-release.yaml \
    /etc/k8s-config.yaml \
    /etc/hostname
do
    if [ -f "$f" ]; then
        cp -f "$f" "$WORK_DIR/config/"
        log "  + $f"
    fi
done

# ============================================================================
# Kubernetes files
# ============================================================================

log "Backing up Kubernetes files..."
mkdir -p "$WORK_DIR/kubernetes"

if [ -d /etc/kubernetes/pki ]; then
    cp -a /etc/kubernetes/pki "$WORK_DIR/kubernetes/pki"
    log "  + /etc/kubernetes/pki"
fi

for f in \
    /etc/kubernetes/admin.conf \
    /etc/kubernetes/kubelet.conf \
    /etc/kubernetes/controller-manager.conf \
    /etc/kubernetes/scheduler.conf \
    /etc/kubernetes/super-admin.conf
do
    if [ -f "$f" ]; then
        cp -f "$f" "$WORK_DIR/kubernetes/"
        log "  + $f"
    fi
done

if [ -d /etc/kubernetes/manifests ]; then
    cp -a /etc/kubernetes/manifests "$WORK_DIR/kubernetes/manifests"
    log "  + /etc/kubernetes/manifests"
fi

# ============================================================================
# etcd backup
# ============================================================================

if is_etcd_node; then
    log "Backing up etcd snapshot..."
    mkdir -p "$WORK_DIR/etcd"

    ETCD_ENDPOINT="https://127.0.0.1:2379"
    ETCD_CACERT="/etc/kubernetes/pki/etcd/ca.crt"
    ETCD_CERT="/etc/kubernetes/pki/etcd/healthcheck-client.crt"
    ETCD_KEY="/etc/kubernetes/pki/etcd/healthcheck-client.key"
    ETCD_SNAPSHOT_PATH="$WORK_DIR/etcd/snapshot.db"
    ETCD_MANIFEST="/etc/kubernetes/manifests/etcd.yaml"

    snapshot_saved=0

    if [ -f "$ETCD_CACERT" ] && [ -f "$ETCD_CERT" ] && [ -f "$ETCD_KEY" ]; then
        if command -v etcdctl >/dev/null 2>&1; then
            if save_etcd_snapshot_host "$ETCD_SNAPSHOT_PATH" "$ETCD_ENDPOINT" "$ETCD_CACERT" "$ETCD_CERT" "$ETCD_KEY"; then
                snapshot_saved=1
                log "  + etcd snapshot saved with host etcdctl"
            else
                warn "Host etcdctl snapshot failed"
            fi
        fi

        if [ "$snapshot_saved" -ne 1 ] && command -v podman >/dev/null 2>&1 && [ -f "$ETCD_MANIFEST" ]; then
            if save_etcd_snapshot_podman "$ETCD_SNAPSHOT_PATH" "$ETCD_ENDPOINT" "$ETCD_CACERT" "$ETCD_CERT" "$ETCD_KEY" "$ETCD_MANIFEST"; then
                snapshot_saved=1
                log "  + etcd snapshot saved via podman"
            else
                warn "Podman-based etcd snapshot failed"
            fi
        fi
    else
        warn "etcd client certificates not found, snapshot backup may not be possible"
    fi

    if [ "$snapshot_saved" -ne 1 ]; then
        if [ -d /var/lib/etcd/member ]; then
            warn "Falling back to raw etcd data directory backup"
            cp -a /var/lib/etcd "$WORK_DIR/etcd/data"
            log "  + /var/lib/etcd (raw copy)"
        else
            warn "Skipping raw etcd backup: no local etcd member data found"
        fi
    fi
else
    log "No local etcd member detected on this node, skipping etcd backup."
fi

# ============================================================================
# Kubelet data
# ============================================================================

log "Backing up kubelet configuration..."
mkdir -p "$WORK_DIR/kubelet"

for f in /var/lib/kubelet/config.yaml /var/lib/kubelet/kubeadm-flags.env; do
    if [ -f "$f" ]; then
        cp -f "$f" "$WORK_DIR/kubelet/"
        log "  + $f"
    fi
done

if [ -d /var/lib/kubelet/pki ]; then
    cp -a /var/lib/kubelet/pki "$WORK_DIR/kubelet/"
    log "  + /var/lib/kubelet/pki"
fi

# ============================================================================
# K4All state markers
# ============================================================================

log "Backing up K4All state markers..."
mkdir -p "$WORK_DIR/state"

if [ -d /var/opt/k4all ]; then
    find /var/opt/k4all -maxdepth 1 -type f -name '*.done' -exec cp -f {} "$WORK_DIR/state/" \; 2>/dev/null || true
    log "  + /var/opt/k4all/*.done markers"
fi

# ============================================================================
# Network configuration
# ============================================================================

log "Backing up network configuration..."
mkdir -p "$WORK_DIR/network"

if [ -d /etc/NetworkManager/system-connections ]; then
    cp -a /etc/NetworkManager/system-connections "$WORK_DIR/network/nm-connections"
    log "  + /etc/NetworkManager/system-connections"
fi

# What was active, so the restore can keep a profile that was not from taking
# a NIC back (UUID:DEVICE per line).
if command -v nmcli >/dev/null 2>&1; then
    nmcli -t -f UUID,DEVICE connection show --active > "$WORK_DIR/network/active-connections.txt" 2>/dev/null || true
    log "  + network/active-connections.txt"
fi

# ============================================================================
# Node customizations
# ============================================================================
# What the user added to /etc around k4all: mounts of extra volumes, dispatcher
# scripts, drop-ins, sysctl. k4all-restore.sh puts back the mounts (and
# enables them), the dispatcher scripts, the drop-ins and the sysctl files; the
# list of every changed /etc file is kept for a manual review.

log "Backing up node customizations..."
NODE_ETC="$WORK_DIR/node/etc"
mkdir -p "$NODE_ETC"

# On ostree (FCOS for v1.x, bootc for v2.x) only what the node changed: the
# OS's own files (FCOS dispatcher scripts, the 99-sysctl.conf link) are not
# the user's and may not fit the new OS.
CHANGED_ETC=""
HAVE_ETC_DIFF=0
if command -v ostree >/dev/null 2>&1 && CHANGED_ETC="$(ostree admin config-diff 2>/dev/null)"; then
    HAVE_ETC_DIFF=1
    CHANGED_ETC="$(awk '$1 == "A" || $1 == "M" {print $2}' <<<"$CHANGED_ETC")"
fi

save_etc_file() {
    local rel="$1"
    if [ "$HAVE_ETC_DIFF" = 1 ] && ! grep -qxF "$rel" <<<"$CHANGED_ETC"; then
        return 1
    fi
    mkdir -p "$NODE_ETC/$(dirname "$rel")"
    cp -a "/etc/$rel" "$NODE_ETC/$rel"
    log "  + /etc/$rel"
}

# k4all's own units and drop-ins come with the image; not saved.
is_k4all_unit() {
    case "$1" in
        fck8s-*|k4all-*|kubelet.service.d|crio.service.d|cri-o.service.d) return 0 ;;
    esac
    return 1
}

: > "$WORK_DIR/node/enabled-units.txt"
for unit in /etc/systemd/system/*.mount /etc/systemd/system/*.automount; do
    [ -f "$unit" ] || continue
    name="$(basename "$unit")"
    save_etc_file "systemd/system/$name" || continue
    for wants in /etc/systemd/system/*.wants/"$name"; do
        [ -L "$wants" ] && [ -e "$wants" ] || continue
        echo "$(basename "$(dirname "$wants")") $name" >> "$WORK_DIR/node/enabled-units.txt"
    done
done

for dropin in /etc/systemd/system/*.d/*.conf; do
    [ -f "$dropin" ] || continue
    dir="$(basename "$(dirname "$dropin")")"
    is_k4all_unit "$dir" && continue
    save_etc_file "systemd/system/$dir/$(basename "$dropin")" || true
done

for script in /etc/NetworkManager/dispatcher.d/*; do
    [ -f "$script" ] || continue
    save_etc_file "NetworkManager/dispatcher.d/$(basename "$script")" || true
done

for conf in /etc/sysctl.d/*.conf; do
    [ -f "$conf" ] || continue
    [ "$(basename "$conf")" = "k8s.conf" ] && continue
    save_etc_file "sysctl.d/$(basename "$conf")" || true
done
[ -f /etc/sysctl.conf ] && { save_etc_file sysctl.conf || true; }
# v2.x keeps extra mounts in /etc/fstab; FCOS (v1.x) has no fstab.
[ -f /etc/fstab ] && { save_etc_file fstab || true; }

# Every /etc file that differs from the OS defaults, for a manual review.
if command -v ostree >/dev/null 2>&1; then
    ostree admin config-diff 2>/dev/null | sort > "$WORK_DIR/node/etc-config-diff.txt" || true
    log "  + node/etc-config-diff.txt"
fi

# ============================================================================
# Helm inventory
# ============================================================================

if command -v helm >/dev/null 2>&1 && [ -f /etc/kubernetes/admin.conf ]; then
    log "Saving helm release inventory..."
    mkdir -p "$WORK_DIR/helm"
    helm --kubeconfig=/etc/kubernetes/admin.conf list -A -o json > "$WORK_DIR/helm/releases.json" 2>/dev/null || true
    log "  + helm/releases.json"
fi

# ============================================================================
# Custom user data
# ============================================================================

log "Backing up custom user data..."
mkdir -p "$WORK_DIR/user"

for f in /root/.bash_profile /etc/login_data; do
    if [ -f "$f" ]; then
        cp -f "$f" "$WORK_DIR/user/"
        log "  + $f"
    fi
done

# ============================================================================
# Create archive
# ============================================================================

# packing COMMAND...: a step of it. The first line of its error is the reason.
# With exec there is no bash between this one and COMMAND: at a SIGHUP it would
# send one more to the whole process group, so also to this script in finish.
packing() {
    local said rc=0
    said="$(exec "$@" 2>&1 >/dev/null)" || rc=$?
    [ "$rc" -ne 0 ] || return 0
    WHY="$(awk 'NF && !n++' <<<"$said")"     # gzip begins with an empty line
    WHY="${WHY:-$1 ended with $rc}"
    exit 1
}

log "Creating backup archive: ${ARCHIVE_PATH}"
# What a power loss left. tar writes all the time, so a file that is an hour old
# is of no backup that runs now.
find "$BACKUP_DIR/" -maxdepth 1 -type f -name 'k4all-backup.*.part' -mmin +60 -delete 2>/dev/null || true

# Readable by root only, also the older ones in this folder: at the boot
# k4all-migrate-config.sh looks only into k4all's own. A FAT stick has no modes.
find "$BACKUP_DIR/" -maxdepth 1 -type f -name 'k4all-backup-*.tar.gz' \
    \( ! -uid 0 -o ! -gid 0 -o -perm /7177 \) \
    \( -exec chown -h root:root {} \; -o -true \) -exec chmod 0600 {} \; 2>/dev/null || true
# Not earlier: the files in the archive keep their modes.
umask 077
# In the same folder, so that the last step is only a new name.
PART="${BACKUP_DIR}/k4all-backup.${HOSTNAME_VAL}-${TIMESTAMP}-$$.part"
packing tar -czf "$PART" -C "$WORK_DIR" .
packing sync "$PART"
packing tar -tzf "$PART"
packing mv -fT "$PART" "$ARCHIVE_PATH"
PART=""
sync "$BACKUP_DIR" || warn "The new name may not be on the disk yet"

ARCHIVE_SIZE="$(du -h "$ARCHIVE_PATH" | cut -f1)"
log "Backup complete: ${ARCHIVE_PATH} (${ARCHIVE_SIZE})"
log ""
log "Only root can read it. Copy it to another machine, a USB stick or a disk that the installation does not format."
log "To restore it, install the node again:"
log "  - with the installer: choose it under K4All Storage & Backup, which looks on every disk and USB stick"
log "  - without the installer: put it into /var/opt/k4all/restore/ before the first boot"
