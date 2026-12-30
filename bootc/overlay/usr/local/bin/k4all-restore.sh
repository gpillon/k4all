#!/bin/bash
# K4All Restore Script
# Restores a K4All backup archive placed by the installer (or manually).
# This script runs early in the boot sequence, BEFORE kubeadm init/join.
#
# Behavior by node type:
#   bootstrap: Restore etcd snapshot, PKI, configs → the init service detects the restore
#              flag and skips kubeadm init (cluster is already initialized from etcd)
#   control:   Restore PKI, configs → the node joins the cluster again
#   worker:    Restore configs → the node joins the cluster again

set -euo pipefail

# shellcheck disable=SC2154 # rc is set inside the trap
trap 'rc=$?; echo "[k4all-restore ERROR] line $LINENO: $BASH_COMMAND (rc=$rc)" >&2' ERR

RESTORE_DIR="/var/opt/k4all/restore"
# Files restore_node_customizations wrote, for restore_selinux_contexts.
RESTORED_PATHS=()
RESTORE_DONE="/opt/k4all/restore.done"
# There from the first write to the node until the restore is done.
RESTORE_STARTED_FILE="/opt/k4all/restore-started"
# The node config that the installer wrote, while the restore is not done.
INSTALLER_CONFIG="/opt/k4all/installer-config.yaml"
# k4all-role-dispatcher.sh reads it: /etc/k8s-config.yaml is the backup's.
KUBEADM_CONFIG_RESTORED="/opt/k4all/k8s-config-restored"
OVERRIDES_BASE="${OVERRIDES_BASE:-/usr/local/bin/overrides}"
RESTORE_MARKER="K4ALL_BACKUP_V2"

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

log()  { echo -e "${GREEN}[k4all-restore]${NC} $1"; }
warn() { echo -e "${YELLOW}[k4all-restore WARN]${NC} $1"; }
err()  { LAST_ERROR="$1"; echo -e "${RED}[k4all-restore ERROR]${NC} $1" >&2; }

# ========================================================================
# Helpers
# ========================================================================

get_etcd_manifest_path() {
    local mf
    for mf in \
        "$WORK_DIR/kubernetes/manifests/etcd.yaml" \
        "/etc/kubernetes/manifests/etcd.yaml"
    do
        [ -f "$mf" ] && { echo "$mf"; return 0; }
    done
    return 1
}

get_etcd_image_from_manifest() {
    local manifest="$1"
    awk '/image:/ {print $2; exit}' "$manifest" 2>/dev/null
}

get_etcd_flag_from_manifest() {
    local manifest="$1"
    local flag="$2"
    grep -E "^[[:space:]]*-[[:space:]]*--${flag}=" "$manifest" 2>/dev/null | \
        head -n1 | sed -E "s/^[[:space:]]*-[[:space:]]*--${flag}=//"
}

restore_etcd_snapshot_host() {
    local snapshot_path="$1"
    local restore_dir="$2"
    shift 2
    local extra_args=("$@")

    if command -v etcdutl >/dev/null 2>&1; then
        etcdutl snapshot restore "$snapshot_path" \
            --data-dir="$restore_dir" \
            "${extra_args[@]}"
        return $?
    fi

    if command -v etcdctl >/dev/null 2>&1; then
        ETCDCTL_API=3 etcdctl snapshot restore "$snapshot_path" \
            --data-dir="$restore_dir" \
            "${extra_args[@]}"
        return $?
    fi

    return 127
}

restore_etcd_snapshot_podman() {
    local snapshot_path="$1"
    local restore_dir="$2"
    local etcd_image="$3"
    shift 3
    local extra_args=("$@")

    mkdir -p "$restore_dir"

    local snapshot_dir snapshot_file
    snapshot_dir="$(dirname "$snapshot_path")"
    snapshot_file="$(basename "$snapshot_path")"

    # Early in the boot there may be no D-Bus, which podman asks systemd for a
    # cgroup with, and there is no network. The restore needs neither.
    local run=(podman run --rm --cgroups=disabled --network=none)

    if "${run[@]}" \
        --entrypoint /usr/local/bin/etcdutl \
        -v "$snapshot_dir:/backup:ro,Z" \
        -v "$restore_dir:/restore:Z" \
        "$etcd_image" \
        snapshot restore "/backup/$snapshot_file" \
        --data-dir=/restore \
        "${extra_args[@]}"; then
        return 0
    fi

    "${run[@]}" \
        --entrypoint /usr/local/bin/etcdctl \
        -v "$snapshot_dir:/backup:ro,Z" \
        -v "$restore_dir:/restore:Z" \
        "$etcd_image" \
        snapshot restore "/backup/$snapshot_file" \
        --data-dir=/restore \
        "${extra_args[@]}"
}

# find_backup_archive: sets ARCHIVE to the backup to restore, "" when no file
# has a backup's name. The first folder with such a file decides, and in it the
# last path by name: of one node's backups next to each other the newest. When
# that file is no backup that can be read, it fails, with the reason in
# LAST_ERROR and in the log. It does not go on to another one: that may be
# older, or of another node, and nobody would know. Not for $(...), which would
# lose both variables.
# Only these two folders: the installer copies the backup that a person chose
# into the first one. A backup on a USB drive or a data partition is chosen
# there. A search for one here would restore it also when the person chose a new
# installation (#429).
find_backup_archive() {
    local dir names reason
    ARCHIVE=""
    for dir in "$RESTORE_DIR" /var/opt/k4all/backups; do
        [ -d "$dir" ] || continue
        ARCHIVE="$(find "$dir" -maxdepth 3 -name 'k4all-backup-*.tar.gz' -type f 2>/dev/null \
            | sort | tail -n 1)" || true
        [ -n "$ARCHIVE" ] || continue
        # All names first, then the search in them. Behind a pipe, grep -q ends
        # at the match, tar dies of SIGPIPE, and with pipefail a good backup
        # counts as none (#423).
        if ! names="$(tar -tzf "$ARCHIVE" 2>&1)"; then
            reason="$(awk '/^(tar|gzip)( \(child\))?: / && !n++' <<<"$names")"
            err "$ARCHIVE cannot be read, it may be cut or damaged: ${reason:-tar failed}"
            return 1
        fi
        if ! grep -Eq '(^|/)metadata/backup-info\.json$' <<<"$names"; then
            err "$ARCHIVE is not a k4all backup: it has no metadata/backup-info.json"
            return 1
        fi
        return 0
    done
}

restore_selinux_contexts() {
    if ! command -v restorecon >/dev/null 2>&1; then
        return 0
    fi

    local paths=(
        /etc/kubernetes
        /var/lib/kubelet
        /etc/NetworkManager/system-connections
        /root
        /etc/login_data
        /var/lib/etcd
        /etc/fstab
        "${RESTORED_PATHS[@]}"
    )

    local existing=()
    local p
    for p in "${paths[@]}"; do
        [ -e "$p" ] && existing+=("$p")
    done

    [ ${#existing[@]} -gt 0 ] && restorecon -RF "${existing[@]}" 2>/dev/null || true
}

# etcdutl is not on the host: restoring etcd runs it from the etcd image.
# The restore runs before the network at first boot, so the image must be
# local. Use the manifest's image if it is in local storage, otherwise the
# etcd image k4all ships for kubeadm (an etcdutl restores the snapshots of
# older etcd releases), and pull only as a last resort.
K4ALL_IMAGES_DIR="${K4ALL_IMAGES_DIR:-/usr/local/share/k4all-images}"
prepare_etcd_image() {
    local wanted="$1" archive loaded
    if [ -n "$wanted" ] && podman image exists "$wanted" 2>/dev/null; then
        echo "$wanted"
        return 0
    fi
    for archive in "$K4ALL_IMAGES_DIR"/registry.k8s.io_etcd_*.tar; do
        [ -f "$archive" ] || continue
        loaded="$(podman load -q -i "$archive" 2>/dev/null | sed -n 's/^Loaded image[^:]*: *//p' | tail -n 1)"
        if [ -n "$loaded" ]; then
            echo "$loaded"
            return 0
        fi
    done
    echo "$wanted"
}

# The node must come back with the connections it had. Two kinds of profile
# can take a NIC from them:
# - the installer's own (DHCP on every NIC);
# - profiles of the old node that were not active there, for a NIC an active
#   one used (a v1 node keeps eno1.nmconnection.disabled, its static profile
#   from before the OVS bridge). NetworkManager loads keyfiles whatever their
#   extension, so on a new boot such a profile can win the NIC.
# Both are moved out of system-connections, into $RESTORE_DIR/nm-set-aside.
# active-connections.txt (UUID:DEVICE, from k4all-backup.sh) says what was
# active; without it (older backups) only the installer's profiles move.
keyfile_value() {
    sed -n "s/^$2=//p" "$1" | head -n 1
}

disable_conflicting_nm_profiles() {
    local restored_dir="$1" nm_dir="$2" active_file="${3:-}" aside="${4:-$RESTORE_DIR/nm-set-aside}"
    local f other name iface uuid kept_ifaces="" restored_names=""
    for f in "$restored_dir"/*; do
        [ -f "$f" ] && restored_names+="$(basename "$f")"$'\n'
    done

    # Interfaces the restored profiles that will stay use.
    for f in "$restored_dir"/*; do
        [ -f "$f" ] || continue
        iface="$(keyfile_value "$f" interface-name)"
        [ -n "$iface" ] || continue
        if [ -s "$active_file" ]; then
            uuid="$(keyfile_value "$f" uuid)"
            grep -q "^${uuid}:" "$active_file" 2>/dev/null || continue
        fi
        kept_ifaces+="$iface"$'\n'
    done
    [ -n "$kept_ifaces" ] || return 0

    for other in "$nm_dir"/*; do
        [ -f "$other" ] || continue
        name="$(basename "$other")"
        iface="$(keyfile_value "$other" interface-name)"
        [ -n "$iface" ] && grep -qxF "$iface" <<<"$kept_ifaces" || continue
        if grep -qxF "$name" <<<"$restored_names"; then
            # A profile of the old node: it stays if it was active there.
            [ -s "$active_file" ] || continue
            uuid="$(keyfile_value "$other" uuid)"
            grep -q "^${uuid}:" "$active_file" && continue
            mkdir -p "$aside"
            mv -f "$other" "$aside/$name"
            log "  - $name set aside: inactive on the old node, its NIC $iface is used by an active profile"
        else
            mkdir -p "$aside"
            mv -f "$other" "$aside/$name"
            log "  - $name set aside: the installer's profile for $iface, which the restored profiles use"
        fi
    done
}

# A node with more than one address (a second bridge, say) keeps the IP it
# had in the cluster: without --node-ip, kubelet may pick another one at the
# first boot of the new system, and the restored node's InternalIP changes.
pin_node_ip() {
    local flags_file="$1" node_ip="$2"
    [ -n "$node_ip" ] && [ -f "$flags_file" ] || return 0
    grep -q -- "--node-ip" "$flags_file" && return 0
    if grep -q '^KUBELET_KUBEADM_ARGS="' "$flags_file"; then
        sed -i "s#^KUBELET_KUBEADM_ARGS=\"#KUBELET_KUBEADM_ARGS=\"--node-ip=${node_ip} #" "$flags_file"
    else
        echo "KUBELET_KUBEADM_ARGS=\"--node-ip=${node_ip}\"" >> "$flags_file"
    fi
    log "  + kubelet --node-ip=${node_ip} (the node's InternalIP in the backup)"
}

# After a restore that failed, k4all-node-ip pinned the kubelet to the address
# the node had then. The kubelet reads that flag after the one of the backup
# (pin_node_ip), so it goes. k4all-node-ip sets it again in this boot where the
# backup has none. A --node-ip that k4all did not write stays.
drop_node_ip_of_an_earlier_try() {
    local mine
    mine="$(cat "$K4ALL_NODE_IP_STATE" 2>/dev/null || true)"
    [ -n "$mine" ] || return 0
    rm -f "$K4ALL_NODE_IP_STATE"
    [ "$(kubelet_node_ip_flag "$KUBELET_SYSCONFIG")" = "$mine" ] || return 0
    sed -i -E "/^KUBELET_EXTRA_ARGS=/s/[[:space:]]*--node-ip[= ][^[:space:]\"']*//" "$KUBELET_SYSCONFIG"
    log "  - kubelet --node-ip=$mine, which an earlier try of the restore left"
}

# The kubeadm configuration of the old node: its networks, certSANs and
# endpoint, which enable-cluster.sh and phase 3 read. A file in v1beta3 (k4all
# up to 1.7), which kubeadm 1.37 cannot read, becomes the image's template with
# the cluster's values in it. The old file stays next to it, and is all there is
# of it when it cannot be read: that is no reason to stop the restore halfway.
restore_kubeadm_config() {
    local saved="$1" target="$2" role="$3"
    local template="$OVERRIDES_BASE/$role/k8s-config-$role.yaml" key value
    if ! grep -Eq "^apiVersion:[[:space:]]*[\"']?kubeadm\.k8s\.io/v1beta3([\"'[:space:]]|$)" "$saved" \
            || [ ! -f "$template" ]; then
        cp -f "$saved" "$target"
        log "  + $target"
        return 0
    fi
    cp -f "$saved" "$target.v1beta3.bak"
    cp -f "$template" "$target"
    if ! yq e '.' "$saved" >/dev/null 2>&1; then
        warn "  $target is the one of a new node: the backup's cannot be read, see $target.v1beta3.bak"
        return 0
    fi
    for key in networking.podSubnet networking.serviceSubnet networking.dnsDomain \
               clusterName controlPlaneEndpoint apiServer.certSANs; do
        value="$(yq e -o=json -I=0 \
            "select(.kind == \"ClusterConfiguration\") | .$key // \"\"" "$saved")"
        [ -n "$value" ] && [ "$value" != '""' ] || continue
        VALUE="$value" yq e -i \
            "(select(.kind == \"ClusterConfiguration\") | .$key) = (strenv(VALUE) | from_json)" "$target"
    done
    log "  + $target (kubeadm v1beta4, with the cluster's values; the old file is $target.v1beta3.bak)"
}

# Mount units, drop-ins, dispatcher scripts, sysctl and extra fstab lines
# saved by k4all-backup.sh (node/). A file the new system already has stays
# (sysctl.conf excepted, the image's one only has comments). Restored mount
# units are enabled as they were; they mount at the next boot.
restore_node_customizations() {
    local node_dir="$1" etc_dir="$2" rel target unit
    [ -d "$node_dir/etc" ] || return 0
    log "Restoring node customizations..."
    while IFS= read -r rel; do
        rel="${rel#./}"
        [ "$rel" = "fstab" ] && continue
        if [ -e "$etc_dir/$rel" ] && [ "$rel" != "sysctl.conf" ]; then
            warn "  kept the new system's /etc/$rel"
            continue
        fi
        mkdir -p "$etc_dir/$(dirname "$rel")"
        # Not -a: the archive was unpacked in /tmp and its SELinux label
        # (tmp_t) would come along; systemd and sysctl may not read tmp_t.
        cp --preserve=mode,ownership,timestamps "$node_dir/etc/$rel" "$etc_dir/$rel"
        RESTORED_PATHS+=("$etc_dir/$rel")
        log "  + /etc/$rel"
    done < <(cd "$node_dir/etc" && find . -type f | sort)

    if [ -f "$node_dir/enabled-units.txt" ]; then
        while read -r target unit; do
            [ -n "$unit" ] && [ -f "$etc_dir/systemd/system/$unit" ] || continue
            mkdir -p "$etc_dir/systemd/system/$target"
            ln -sfn "/etc/systemd/system/$unit" "$etc_dir/systemd/system/$target/$unit"
            log "  + $unit enabled ($target)"
        done < "$node_dir/enabled-units.txt"
    fi

    if [ -f "$node_dir/etc/fstab" ]; then
        touch "$etc_dir/fstab"
        awk 'NR == FNR { if ($0 !~ /^[[:space:]]*#/ && NF >= 2) have[$2] = 1; next }
             $0 ~ /^[[:space:]]*#/ || NF < 3 { next }
             $2 == "/" || $2 == "/boot" || $2 == "/boot/efi" || $3 == "swap" { next }
             !($2 in have) { print }' "$etc_dir/fstab" "$node_dir/etc/fstab" > "$etc_dir/fstab.k4all-restore"
        if [ -s "$etc_dir/fstab.k4all-restore" ]; then
            cat "$etc_dir/fstab.k4all-restore" >> "$etc_dir/fstab"
            log "  + /etc/fstab: $(wc -l < "$etc_dir/fstab.k4all-restore") line(s) for extra volumes"
        fi
        rm -f "$etc_dir/fstab.k4all-restore"
    fi

    if [ -f "$node_dir/etc-config-diff.txt" ]; then
        mkdir -p "$RESTORE_DIR"
        cp -f "$node_dir/etc-config-diff.txt" "$RESTORE_DIR/"
        log "  + every /etc change of the old node listed in $RESTORE_DIR/etc-config-diff.txt"
    fi
}

# ========================================================================
# Node-type-specific restore functions
# ========================================================================

restore_bootstrap() {
    log "Performing BOOTSTRAP restore (cluster restore)..."

    local restore_dir="/var/lib/etcd-restore"
    local final_dir="/var/lib/etcd"
    local manifest=""
    local etcd_image=""
    local restored_etcd=0
    local extra_args=()

    log "  WORK_DIR=${WORK_DIR:-<unset>}"

    if [ -z "${WORK_DIR:-}" ] || [ ! -d "$WORK_DIR" ]; then
        err "WORK_DIR is not set or does not exist"
        return 1
    fi

    ls -lah "$WORK_DIR" 2>&1 | sed 's/^/[k4all-restore]   /' || true
    ls -lah "$WORK_DIR/etcd" 2>&1 | sed 's/^/[k4all-restore]   /' || true

    rm -rf "$restore_dir"
    mkdir -p "$restore_dir"

    manifest="$(get_etcd_manifest_path || true)"
    if [ -n "$manifest" ]; then
        local name initial_cluster initial_advertise_peer_urls initial_cluster_token

        etcd_image="$(get_etcd_image_from_manifest "$manifest" || true)"
        [ -n "$etcd_image" ] && log "  Detected etcd image from manifest: $etcd_image"

        name="$(get_etcd_flag_from_manifest "$manifest" "name" || true)"
        initial_cluster="$(get_etcd_flag_from_manifest "$manifest" "initial-cluster" || true)"
        initial_advertise_peer_urls="$(get_etcd_flag_from_manifest "$manifest" "initial-advertise-peer-urls" || true)"
        initial_cluster_token="$(get_etcd_flag_from_manifest "$manifest" "initial-cluster-token" || true)"

        [ -n "$name" ] && extra_args+=("--name=$name")
        [ -n "$initial_cluster" ] && extra_args+=("--initial-cluster=$initial_cluster")
        [ -n "$initial_advertise_peer_urls" ] && extra_args+=("--initial-advertise-peer-urls=$initial_advertise_peer_urls")
        [ -n "$initial_cluster_token" ] && extra_args+=("--initial-cluster-token=$initial_cluster_token")
    fi

    if [ -f "$WORK_DIR/etcd/snapshot.db" ]; then
        log "Restoring etcd from snapshot..."

        if restore_etcd_snapshot_host "$WORK_DIR/etcd/snapshot.db" "$restore_dir" "${extra_args[@]}"; then
            log "  + etcd snapshot restored using host tools"
        elif command -v podman >/dev/null 2>&1 \
                && etcd_image="$(prepare_etcd_image "$etcd_image")" \
                && [ -n "$etcd_image" ]; then
            log "  Host etcdutl/etcdctl unavailable or failed, trying podman image: $etcd_image"
            restore_etcd_snapshot_podman "$WORK_DIR/etcd/snapshot.db" "$restore_dir" "$etcd_image" "${extra_args[@]}"
            log "  + etcd snapshot restored using podman"
        else
            err "Cannot restore etcd snapshot: no working host restore tool and no usable podman fallback"
            return 1
        fi

        if [ -d "$restore_dir" ] && [ "$(ls -A "$restore_dir" 2>/dev/null)" ]; then
            rm -rf "$final_dir"
            mv "$restore_dir" "$final_dir"
            restored_etcd=1
            log "  + etcd data restored"
        else
            err "etcd snapshot restore produced an empty restore directory"
            return 1
        fi

    elif [ -d "$WORK_DIR/etcd/data" ]; then
        log "Restoring etcd from raw data copy..."
        rm -rf "$final_dir"
        mkdir -p "$final_dir"
        cp -a "$WORK_DIR/etcd/data/." "$final_dir/"
        restored_etcd=1
        log "  + etcd data directory restored"
    else
        err "No etcd snapshot or raw data found in backup"
        return 1
    fi

    if [ "$restored_etcd" -ne 1 ]; then
        err "etcd was not restored"
        return 1
    fi

    if [ -d "$WORK_DIR/kubernetes/manifests" ]; then
        mkdir -p /etc/kubernetes/manifests
        cp -a "$WORK_DIR/kubernetes/manifests/." /etc/kubernetes/manifests/
        log "  + static pod manifests restored"
    fi

    mkdir -p /etc/kubernetes
    for f in admin.conf kubelet.conf controller-manager.conf scheduler.conf super-admin.conf; do
        if [ -f "$WORK_DIR/kubernetes/$f" ]; then
            cp -f "$WORK_DIR/kubernetes/$f" /etc/kubernetes/
            log "  + /etc/kubernetes/$f"
        fi
    done

    mkdir -p /opt/k4all
    touch /opt/k4all/restore-bootstrap-cluster.flag
    log "  Bootstrap restore complete. Init service will detect the restore flag."
}

restore_control() {
    log "Performing CONTROL node restore..."
    mkdir -p /etc/kubernetes
    for f in admin.conf kubelet.conf controller-manager.conf scheduler.conf; do
        if [ -f "$WORK_DIR/kubernetes/$f" ]; then
            cp -f "$WORK_DIR/kubernetes/$f" /etc/kubernetes/
            log "  + /etc/kubernetes/$f"
        fi
    done
    log "  Control node restore complete. Auto-join will handle cluster rejoin."
}

restore_worker() {
    log "Performing WORKER node restore..."
    if [ -f "$WORK_DIR/kubernetes/kubelet.conf" ]; then
        mkdir -p /etc/kubernetes
        cp -f "$WORK_DIR/kubernetes/kubelet.conf" /etc/kubernetes/kubelet.conf
        log "  + /etc/kubernetes/kubelet.conf"
    fi
    log "  Worker node restore complete. Auto-join will handle cluster rejoin."
}

# ========================================================================
# Main
# ========================================================================

# Sourced (by the tests): the functions only.
if [ "${BASH_SOURCE[0]}" != "$0" ]; then
    return 0
fi

if [ -f "$RESTORE_DONE" ]; then
    exit 0
fi

# shellcheck source=SCRIPTDIR/k4all-utils
source /usr/local/bin/k4all-utils

ARCHIVE=""
WORK_DIR=""
LAST_ERROR=""        # the last err()
RESTORE_STARTED=""   # set before the first write to the node, also by an earlier try
REPORTED=""          # set when the login prompt already says why

# The node was set up although its restore failed, which releases before v2.8.0
# allowed. It is in a cluster: without an archive it goes on as it is.
node_is_set_up() {
    [ -f /opt/k4all/k8s-setup-init.done ] || [ -f /opt/k4all/auto-join.done ]
}

if [ -f "$RESTORE_STARTED_FILE" ] && ! node_is_set_up; then
    RESTORE_STARTED=1
fi

# NetworkManager starts after this unit. It runs already when an earlier try in
# this boot failed (kubelet pulls the restore in again, every few seconds), or
# when somebody started this one by hand.
too_late() {
    systemctl is-active --quiet NetworkManager
}

# Before every advice to install the node again: that clears the disk, and the
# file with it.
only_copy() {
    echo "If the backup on this node is the only copy, first copy it to another place. The file: $ARCHIVE"
}

# The end of the script. The role, the proxy, phases 2 and 3 and the join require
# this unit, so a restore that fails stops the first boot before they take the
# installer's choices: say so at the login prompt, with what to do. The unit runs
# again at every boot until it succeeds, and they then run for the first time.
finish() {
    local rc="$1" failed="$2" todo what="The restore of the backup ${ARCHIVE##*/} failed"
    [ -z "$WORK_DIR" ] || rm -rf "$WORK_DIR"
    if [ "$rc" -eq 0 ]; then
        clear_first_boot_error
        return 0
    fi
    # What is copied already has the label of /tmp, which NetworkManager may not
    # read, and it starts after a restore that failed too.
    [ -z "$RESTORE_STARTED" ] || restore_selinux_contexts
    if [ -z "$ARCHIVE" ] && [ -n "$RESTORE_STARTED" ]; then
        what="The restore of a backup is not finished"
        todo="A part of the backup is already on this node: it can become neither the old node nor a new one. Put the backup into $RESTORE_DIR and reboot, or install the node again."
    elif [ -z "$ARCHIVE" ]; then
        what="There is no backup to restore, but this step failed"
        todo="Fix the cause and reboot: every boot tries this step again."
    elif node_is_set_up; then
        # Moving the archive away is not enough: find_backup_archive then
        # takes one of the node's own backups.
        todo="This node was set up without this backup, and every boot tries the restore again. To keep the node as it is: touch $RESTORE_DONE"
        FIRST_BOOT_NO_UPDATES=""    # it takes them: its first boot is long over
    elif [ -n "$REPORTED" ]; then
        return 0
    elif [ -n "$RESTORE_STARTED" ]; then
        todo="$(only_copy)
A part of the backup is already on this node: do not delete the backup to go on without it. Fix the cause and reboot (every boot tries the restore again), or install the node again."
    else
        todo="$(only_copy)
Nothing was restored. Fix the cause, or put a good copy of the backup in the place of the file, and reboot: every boot tries the restore again. If that does not help, install the node again with a good copy of the backup. To go on without this backup, remove $ARCHIVE and reboot: the node then restores the next backup that it finds, or is a new install when there is none."
    fi
    echo "[k4all-restore] $todo" >&2
    report_first_boot_error "$what: ${LAST_ERROR:-this command failed: $failed}
$todo
The log: journalctl -u fck8s-restore"
}
trap 'finish "$?" "$BASH_COMMAND"' EXIT

# A file that is there and cannot be used is not "no backup": the node would be
# set up as a new one. finish says what to do.
find_backup_archive || exit 1

if [ -z "$ARCHIVE" ] && [ -n "$RESTORE_STARTED" ]; then
    err "an earlier try stopped halfway, and there is no backup in $RESTORE_DIR any more"
    exit 1
fi

# Somebody may be putting a good copy in the place of a bad one right now: only
# the next boot takes this node for a new install.
if [ -z "$ARCHIVE" ] && too_late && ! node_is_set_up; then
    err "there is no backup on this node any more"
    report_first_boot_error "The backup of this node is gone.
To restore it, put a good copy into $RESTORE_DIR. To set up a new node without it, reboot."
    trap - EXIT ERR
    exit 1
fi

if [ -z "$ARCHIVE" ]; then
    log "No backup archive found — fresh installation, skipping restore."
    mkdir -p /opt/k4all
    touch "$RESTORE_DONE"
    rm -f "$RESTORE_STARTED_FILE"
    exit 0
fi

log "Found backup archive: $ARCHIVE"

# The restore puts an old etcd in the place of the one that runs.
if node_is_set_up && too_late; then
    err "this node runs in a cluster already"
    # The reason of the try at the boot says more.
    [ ! -e "$FIRST_BOOT_ERROR_FILE" ] || trap - EXIT ERR
    exit 1
fi

WORK_DIR="$(mktemp -d /tmp/k4all-restore.XXXXXX)"

tar -xzf "$ARCHIVE" -C "$WORK_DIR"

BACKUP_MARKER_VAL="$(jq -r '.marker // ""' "$WORK_DIR/metadata/backup-info.json" 2>/dev/null || echo "")"
if [ "$BACKUP_MARKER_VAL" != "$RESTORE_MARKER" ]; then
    err "Invalid backup archive (marker mismatch: expected $RESTORE_MARKER, got $BACKUP_MARKER_VAL)"
    exit 1
fi

# A cluster on keepalived cannot come back on a k4all without it. The HA type
# of the saved node config says so, and not network/keepalived.conf: a node
# moved to kube-vip keeps that file, and older backups have it. Nothing of it
# is restored, and the first boot stops here instead of making a new cluster.
BACKUP_CONFIG="$WORK_DIR/config/k4all-config.yaml"
[ -f "$BACKUP_CONFIG" ] || BACKUP_CONFIG="$WORK_DIR/config/k4all-config.json"   # k4all 1.x
without_it="Nothing was restored. For a new install without this backup, delete $ARCHIVE and reboot."
[ -z "$RESTORE_STARTED" ] || without_it="A part of a backup is already on this node, from an earlier try: for a new install, install the node again."
if ! refuse_keepalived "the node config in the backup $(basename "$ARCHIVE")" \
    "$(only_copy)
Restore this backup with the k4all v2.7.8 ISO, move the API address to kube-vip there, and make a new backup. $without_it" \
    "$BACKUP_CONFIG"; then
    REPORTED=1
    LAST_ERROR="its ha.type is keepalived"
    exit 1
fi

BACKUP_NODE_TYPE="$(jq -r '.node_type' "$WORK_DIR/metadata/backup-info.json")"
BACKUP_HOSTNAME="$(jq -r '.hostname' "$WORK_DIR/metadata/backup-info.json")"
BACKUP_VERSION="$(jq -r '.k4all_version' "$WORK_DIR/metadata/backup-info.json")"

log "Restoring backup from: ${BACKUP_HOSTNAME} (${BACKUP_NODE_TYPE} node, K4All ${BACKUP_VERSION})"

mkdir -p /opt/k4all
# At the first try: a later one finds the config of the backup there.
if [ ! -f "$RESTORE_STARTED_FILE" ] && [ -f /etc/k4all-config.yaml ]; then
    cp -p /etc/k4all-config.yaml "$INSTALLER_CONFIG"
fi
RESTORE_STARTED=1
touch "$RESTORE_STARTED_FILE"
rm -f "$KUBEADM_CONFIG_RESTORED"     # of an earlier try
drop_node_ip_of_an_earlier_try

# --- Restore configuration files ---
log "Restoring K4All configuration files..."
if [ -d "$WORK_DIR/config" ]; then
    for f in k4all-config.json k4all-config.yaml k4all-upgrade.yaml node-type k4all-release.yaml; do
        if [ -f "$WORK_DIR/config/$f" ]; then
            cp -f "$WORK_DIR/config/$f" "/etc/$f"
            log "  + /etc/$f"
        fi
    done

    if [ -f "$WORK_DIR/config/k8s-config.yaml" ]; then
        restore_kubeadm_config "$WORK_DIR/config/k8s-config.yaml" /etc/k8s-config.yaml \
            "$(tr -d '[:space:]' < /etc/node-type 2>/dev/null || echo "$BACKUP_NODE_TYPE")"
        touch "$KUBEADM_CONFIG_RESTORED"
    fi

    # k4all 1.x: its settings go into the installer's YAML (#452). After the
    # kubeadm configuration, which has the networks of a 1.x cluster.
    if [ -f "$WORK_DIR/config/k4all-config.json" ] && [ ! -f "$WORK_DIR/config/k4all-config.yaml" ]; then
        /usr/local/bin/k4all-migrate-config.sh --restored
        # Up to 1.3 the file has no version. deploy-operator.sh asks for a 1.x.
        [ "$BACKUP_VERSION" != unknown ] || BACKUP_VERSION="1.x"
        log "  + /etc/k4all-config.yaml, with the settings of k4all 1.x"
    fi

    # A proxy is the way out of the place where the node is now. The installer
    # writes none by itself: one that is there was given for this installation,
    # after the backup, and wins. A password in it is not for the log.
    for key in httpProxy httpsProxy noProxy; do
        value="$(yq e ".spec.proxy.$key // \"\"" "$INSTALLER_CONFIG" 2>/dev/null)" || value=""
        [ -n "$value" ] || continue
        VALUE="$value" yq e ".spec.proxy.$key = strenv(VALUE)" -i /etc/k4all-config.yaml
        log "  + proxy.$key: the one given for this installation, not the backup's"
    done

    if [ -f "$WORK_DIR/config/hostname" ]; then
        cp -f "$WORK_DIR/config/hostname" /etc/hostname
        hostnamectl set-hostname "$(cat /etc/hostname)" 2>/dev/null \
            || hostname "$(cat /etc/hostname)" 2>/dev/null || true
        # The node keeps its name: fck8s-set-hostname must not make a new one.
        mkdir -p /opt/k4all
        touch /opt/k4all/setup-hostname.done
        log "  + hostname restored: $(cat /etc/hostname)"
    fi
fi

# --- Restore network configuration ---
if [ -d "$WORK_DIR/network/nm-connections" ]; then
    log "Restoring NetworkManager connections..."
    mkdir -p /etc/NetworkManager/system-connections
    cp -a "$WORK_DIR/network/nm-connections/." /etc/NetworkManager/system-connections/
    log "  + NetworkManager connections"
    disable_conflicting_nm_profiles "$WORK_DIR/network/nm-connections" \
        /etc/NetworkManager/system-connections "$WORK_DIR/network/active-connections.txt"
fi

# --- Restore Kubernetes PKI ---
if [ -d "$WORK_DIR/kubernetes/pki" ]; then
    log "Restoring Kubernetes PKI certificates..."
    mkdir -p /etc/kubernetes
    rm -rf /etc/kubernetes/pki
    cp -a "$WORK_DIR/kubernetes/pki" /etc/kubernetes/
    log "  + /etc/kubernetes/pki"
fi

# --- Restore kubelet configuration ---
if [ -d "$WORK_DIR/kubelet" ]; then
    log "Restoring kubelet configuration..."
    mkdir -p /var/lib/kubelet

    for f in config.yaml kubeadm-flags.env; do
        if [ -f "$WORK_DIR/kubelet/$f" ]; then
            cp -f "$WORK_DIR/kubelet/$f" /var/lib/kubelet/
            log "  + /var/lib/kubelet/$f"
        fi
    done

    if [ -d "$WORK_DIR/kubelet/pki" ]; then
        rm -rf /var/lib/kubelet/pki
        cp -a "$WORK_DIR/kubelet/pki" /var/lib/kubelet/
        log "  + /var/lib/kubelet/pki"
    fi

    pin_node_ip /var/lib/kubelet/kubeadm-flags.env \
        "$(jq -r '.node_ip // ""' "$WORK_DIR/metadata/backup-info.json" 2>/dev/null || true)"
fi

# --- Restore user data ---
if [ -d "$WORK_DIR/user" ]; then
    for f in "$WORK_DIR/user/"*; do
        [ -f "$f" ] || continue
        base="$(basename "$f")"
        case "$base" in
            .bash_profile) cp -f "$f" /root/.bash_profile ;;
            login_data)    cp -f "$f" /etc/login_data ;;
        esac
    done
fi

# --- Restore the node's own /etc changes ---
restore_node_customizations "$WORK_DIR/node" /etc

# --- Run node-type-specific restore ---
NODE_TYPE="$(cat /etc/node-type 2>/dev/null || echo "$BACKUP_NODE_TYPE")"

case "$NODE_TYPE" in
    bootstrap) restore_bootstrap ;;
    control)   restore_control ;;
    worker)    restore_worker ;;
    *)         warn "Unknown node type '$NODE_TYPE', performing generic restore" ;;
esac

# --- Restore SELinux contexts ---
restore_selinux_contexts

mkdir -p /opt/k4all
echo "$ARCHIVE" > /opt/k4all/restore-source.txt
# deploy-operator.sh reads it: a cluster restored from 1.x keeps its components,
# and one of 2.x its ClusterConfig and its release.
echo "$BACKUP_VERSION" > /opt/k4all/restored-from-version
touch "$RESTORE_DONE"
rm -f "$RESTORE_STARTED_FILE" "$INSTALLER_CONFIG"
log "Restore completed successfully from: $ARCHIVE"

# Too late for this boot. The units that require the restore have failed with the
# first try, and nothing starts them again. And NetworkManager reads its profiles
# only when it starts: with no main bridge, kube-vip has no interface and the
# cluster no API address. The next boot has all of it, and skips the restore.
if too_late; then
    log "The first boot went on before this restore succeeded: rebooting once"
    finish 0 ""
    trap - EXIT ERR
    # The units after this one must not start now. The reboot ends the wait.
    ! systemctl reboot || sleep 600
    err "the reboot did not come"
    report_first_boot_error "The backup is restored, but the node did not reboot by itself.
Reboot it: the rest of the setup and the network of the backup come with the next boot."
    exit 1
fi
