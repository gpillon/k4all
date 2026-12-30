#!/bin/bash
# restore-test.sh ISO: a backup of a node, restored on a new installation (k4all#572;
# the job `restore` of .github/workflows/vm-test.yaml).
#
#   1. installs a node from ISO, in a VM (test-iso-install.sh);
#   2. changes what a user changes: turns Virtualization on, sets maxPods, makes a
#      ConfigMap; and waits until the cluster is at rest;
#   3. runs k4all-backup.sh on the node, and takes the archive out of the VM;
#   4. installs the same ISO on an empty disk. The archive is where the installer
#      puts the backup that somebody chose there, before the first boot;
#   5. compares the settings, the release, the operator, the components, the workloads
#      and the ConfigMap with the ones before the backup (restore-checks.py), and
#      once more after STILL_AFTER seconds;
#   6. brings that cluster to a cluster patch, which is newer than the ISO, and does 3, 4
#      and 5 again, with the second look after STILL_AFTER_PATCH seconds. A candidate has no
#      such cluster patch yet, so the test makes one up (vm-graph.py next-patch): the manifest
#      of the image with another version, served by this host.
#
# The archive comes on a second disk, and a unit copies it from there. The VM gets that
# unit from its firmware (systemd's credentials): nothing on the installed disk is
# changed. So the page of the installer where one chooses a backup is not tested.
#
# test-iso-install.sh calls this script again as its AFTER_INSTALL, with `--before`
# (steps 2 and 3), `--after` (step 5, then the cluster patch and its backup) and `--patched`
# (step 5 again).
#
# Environment: as for test-iso-install.sh, and
#   WORK_DIR         the disks, and the archive
#   EVIDENCE_DIR     what the job uploads. The archive has the keys of the cluster and
#                    does not go there
#   VM_GRAPH         the upgrade graph of the release of ISO
#   RESTORE_SCRIPTS  (default none) a directory with scripts that take the place of
#                    those in /usr/local/bin of the restored node. Only for a proof
#                    of this test: such a run says nothing about the ISO
#   CHANGE_TIMEOUT   (default 1500 s) until the changes are done
#   SETTLE_TIMEOUT   (default 900 s) until the restored cluster is at rest
#   STILL_AFTER, STILL_AFTER_PATCH  (default 300 s, 120 s)
#   GRAPH_PORT       (default 8099) on this host
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
: "${WORK_DIR:?}" "${EVIDENCE_DIR:?}" "${VM_GRAPH:?}"
CHANGE_TIMEOUT="${CHANGE_TIMEOUT:-1500}"
SETTLE_TIMEOUT="${SETTLE_TIMEOUT:-900}"
STILL_AFTER="${STILL_AFTER:-300}"
STILL_AFTER_PATCH="${STILL_AFTER_PATCH:-120}"
GRAPH_PORT="${GRAPH_PORT:-8099}"
PAUSE="${PAUSE:-15}"                    # between two looks
MAX_PODS=211                            # no default of any release
OWN=k4all-restore-test                  # the namespace of the user's object
KC="sudo KUBECONFIG=/etc/kubernetes/admin.conf kubectl --request-timeout=30s"

say() { echo "$(date -u +%T) $*"; }
vm() { "$HERE/vm-ssh.sh" "$@"; }
checks() { python3 "$HERE/restore-checks.py" "$@"; }

# facts NAME: what the cluster has now, as EVIDENCE_DIR/NAME.json. An API server that
# does not answer is asked again: that is no difference.
facts() {
    local try
    for try in 1 2 3 4 5 6; do
        [ "$try" = 1 ] || sleep "$PAUSE"
        if { vm "$KC get clusterconfigs.k4all.magesgate.com,releasemanifests.k4all.magesgate.com,nodes,deployments,daemonsets,statefulsets -A -o json" \
                && vm "$KC -n $OWN get configmap kept --ignore-not-found -o json"; } \
                >"$WORK_DIR/objects.json" 2>"$WORK_DIR/objects.err" \
                && checks facts <"$WORK_DIR/objects.json" >"$EVIDENCE_DIR/$1.json" 2>>"$WORK_DIR/objects.err"; then
            return 0
        fi
    done
    echo "✗ the cluster cannot be read: $(tail -n 3 "$WORK_DIR/objects.err")"
    return 1
}

# settled SECONDS: until two looks, one after the other, find the cluster at rest: every
# component final, every pod ready, KubeVirt and CDI deployed, and the same workloads in both.
# A component is Installed as soon as its own operator runs, and what that one still has to
# make (virt-api, virt-handler, ...) has no pod yet that is not ready.
settled() {
    local end=$((SECONDS + $1)) said last="" before="" kinds dir="$WORK_DIR/settled"
    mkdir -p "$dir"
    while :; do
        vm "$KC get releasemanifest k4all -o json" >"$dir/releasemanifest.json" 2>/dev/null || true
        for kinds in deployments,daemonsets,statefulsets kubevirts.kubevirt.io cdis.cdi.kubevirt.io; do
            vm "$KC get $kinds -A -o json" >"$dir/$kinds.json" 2>/dev/null || true
        done
        vm "$KC get pods -A -o json" >"$dir/pods.json" 2>/dev/null || true
        if said="$(python3 "$HERE/node-checks.py" settled "$dir" 2>&1)" \
                && said="$(checks made "$dir" 2>&1)"; then
            if [ "$said" = "$before" ]; then
                say "at rest: every component final, every pod ready, the same $(wc -l <<<"$said") workloads in two looks"
                return 0
            fi
            if [ -z "$before" ]; then
                before="$said"
                sleep "$PAUSE"
                continue
            fi
            before="$said" said="waiting for: the same workloads in two looks"
        else
            before=""
        fi
        [ "$said" = "$last" ] || say "$said"
        last="$said"
        if [ "$SECONDS" -ge "$end" ]; then
            echo "✗ the cluster is not at rest after $1 s: $said"
            return 1
        fi
        sleep "$PAUSE"
    done
}

# --- on the first node -------------------------------------------------------
change() {
    # The timer must not start an upgrade of its own. The backup has this file.
    printf 'mode: manual\n' | vm "sudo tee /etc/k4all-upgrade.yaml" >/dev/null
    vm "$KC patch clusterconfig k4all-cluster-config --type merge -p '{\"spec\":{\"features\":{\"virt\":{\"enabled\":true}},\"nodes\":{\"kubelet\":{\"maxPods\":$MAX_PODS}}}}'"
    vm "$KC create namespace $OWN && $KC -n $OWN create configmap kept --from-literal=written='$(date -u +%FT%TZ)'"
}

before() {
    local end
    settled "$SETTLE_TIMEOUT"
    facts installed
    say "a user turns Virtualization on, sets maxPods to $MAX_PODS and makes a ConfigMap"
    change
    end=$((SECONDS + CHANGE_TIMEOUT))
    while :; do     # until each of them is there: the operator needs a moment to begin
        sleep "$PAUSE"
        settled "$CHANGE_TIMEOUT"
        facts before
        checks changed "$EVIDENCE_DIR/installed.json" "$EVIDENCE_DIR/before.json" >"$WORK_DIR/changed.txt" \
            && [ "$(jq -r '."node maxPods"' "$EVIDENCE_DIR/before.json")" = "$MAX_PODS" ] && break
        if [ "$SECONDS" -ge "$end" ]; then
            cat "$WORK_DIR/changed.txt"
            echo "✗ the changes are not done after $CHANGE_TIMEOUT s: this says nothing about a restore"
            return 1
        fi
    done
    cat "$WORK_DIR/changed.txt"
    backup backup.txt
}

# backup LOG: k4all-backup.sh on the node, and its archive in BACKUP on this host
backup() {
    local archive
    say "k4all-backup.sh"
    vm "sudo k4all-backup.sh" >"$EVIDENCE_DIR/$1" 2>&1 \
        || { tail -n 20 "$EVIDENCE_DIR/$1"; echo "✗ k4all-backup.sh failed"; return 1; }
    archive="$(vm "sudo sh -c 'ls /var/opt/k4all/backups/k4all-backup-*.tar.gz'")"
    [ "$(wc -l <<<"$archive")" = 1 ] || { echo "✗ not one archive: $archive"; return 1; }
    rm -rf "$BACKUP" && mkdir -p "$BACKUP"
    vm "sudo cat $archive" >"$BACKUP/$(basename "$archive")"
    [ "$(vm "sudo sha256sum $archive" | cut -d' ' -f1)" = "$(sha256sum <"$BACKUP/$(basename "$archive")" | cut -d' ' -f1)" ] \
        || { echo "✗ the archive did not come out of the VM whole"; return 1; }
    say "the backup is out of the VM: $(du -h "$BACKUP/$(basename "$archive")" | cut -f1)"
}

# --- on the restored node ----------------------------------------------------
# same BEFORE AFTER WHEN: compares until nothing differs, or something does that nobody brings back.
same() {
    local end=$((SECONDS + SETTLE_TIMEOUT)) rc
    while :; do
        facts "$2" || return 1
        rc=0
        checks compare "$EVIDENCE_DIR/$1.json" "$EVIDENCE_DIR/$2.json" >"$WORK_DIR/compare.txt" || rc=$?
        [ "$rc" = 3 ] && [ "$SECONDS" -lt "$end" ] || break
        sleep "$PAUSE"
    done
    say "$3:"
    tee -a "$EVIDENCE_DIR/differences.txt" <"$WORK_DIR/compare.txt"
    return "$rc"
}

# restored BEFORE AFTER SECONDS: the node restored the backup, and the cluster has the facts
# BEFORE, now and after SECONDS
restored() {
    vm "sudo journalctl --no-pager -o short-iso -u restore-test-backup -u fck8s-restore -u fck8s-operator-deploy" \
        >"$EVIDENCE_DIR/$2-journal.txt" 2>&1 || true
    grep 'restore test: ' "$EVIDENCE_DIR/$2-journal.txt" || true
    vm "sudo test -e /opt/k4all/restore.done" \
        || { echo "✗ the node did not restore the backup ($2-journal.txt)"; return 1; }
    say "the node restored the backup"
    # First what differs, then whether the cluster is at rest: a cluster that lost its
    # settings is busy with that.
    same "$1" "$2" "after the restore" || return 1
    settled "$SETTLE_TIMEOUT" || return 1
    say "a second look in $3 s"
    sleep "$3"
    same "$1" "$2" "$3 s later" || return 1
}

# The cluster gets a cluster patch, as from a release: the node reads the graph, and the
# manifest that the graph pins.
patch_cluster() {
    local www="$WORK_DIR/www" url="http://${GUEST_HOST_IP:?}:$GRAPH_PORT" image patch end rc
    image="$(vm "sudo k4all-upgrade status --json" | jq -r .version)"
    vm "cat /usr/local/share/k4all-release.yaml" >"$WORK_DIR/image-release.yaml"
    patch="$(python3 "$HERE/vm-graph.py" next-patch "$VM_GRAPH" "$image" "$WORK_DIR/image-release.yaml" \
        --manifest-url "$url/k4all-release.yaml" --output-dir "$www")"
    python3 -m http.server "$GRAPH_PORT" --bind "${GUEST_HOST_BIND:?}" --directory "$www" \
        >"$EVIDENCE_DIR/graph-server.log" 2>&1 &
    GRAPH_SERVER=$!
    trap 'kill "$GRAPH_SERVER" 2>/dev/null || true' EXIT
    # the node asks once: a server that does not listen yet would end the test
    curl -fs -o /dev/null --retry 30 --retry-delay 1 --retry-connrefused --max-time 60 \
        "http://${GUEST_HOST_BIND:?}:$GRAPH_PORT/upgrade-graph.json" \
        || { echo "✗ the server of the graph does not answer: this says nothing about a restore"; return 1; }
    printf 'mode: manual\ngraphUrl: %s/upgrade-graph.json\n' "$url" | vm "sudo tee /etc/k4all-upgrade.yaml" >/dev/null
    say "the cluster goes to $patch, a cluster patch that is newer than the ISO of $image"
    end=$((SECONDS + SETTLE_TIMEOUT))
    while :; do
        rc=0
        vm "sudo k4all-upgrade run --yes" >"$EVIDENCE_DIR/sync.txt" 2>&1 || rc=$?
        # 3: it cannot start yet, and nothing changed
        [ "$rc" = 3 ] && [ "$SECONDS" -lt "$end" ] || break
        sleep "$PAUSE"
    done
    [ "$rc" = 0 ] || {
        tail -n 20 "$EVIDENCE_DIR/sync.txt"
        echo "✗ the cluster did not get $patch (exit $rc): this says nothing about a restore"
        return 1
    }
    printf 'mode: manual\n' | vm "sudo tee /etc/k4all-upgrade.yaml" >/dev/null
    settled "$SETTLE_TIMEOUT"
    facts patched
    checks changed "$EVIDENCE_DIR/after.json" "$EVIDENCE_DIR/patched.json" "release osImage.imageTag" \
        || { echo "✗ the cluster is not on $patch: this says nothing about a restore"; return 1; }
}

after() {
    restored before after "$STILL_AFTER"
    say "✓ the first round: a cluster on the release of the ISO"
    patch_cluster
    backup backup-patched.txt
}

patched() {
    restored patched after-patched "$STILL_AFTER_PATCH"
    say "✓ the second round: a cluster on a newer cluster patch"
}

# as_part PART: PART in a run of test-iso-install.sh, with the evidence of the node
as_part() {
    local rc=0
    if [ "$1" = before ] && [ "${INSTALL_RESULT:-0}" != 0 ]; then
        echo "✗ the first installation failed: this says nothing about a restore"
        rc=1
    else
        set +e              # not in a condition: that would turn off set -e in the part
        (
            set -e
            case "$1" in before) before ;; after) after ;; patched) patched ;; esac
        )
        rc=$?
        set -e
    fi
    say "the evidence of the node: $EVIDENCE_DIR/$1"
    "$HERE/collect.sh" "$EVIDENCE_DIR/$1" >/dev/null || true
    return "$rc"
}

BACKUP="${BACKUP:-$WORK_DIR/backup}"
case "${1:?ISO}" in
    --before) as_part before; exit ;;
    --after) as_part after; exit ;;
    --patched) as_part patched; exit ;;
esac

# --- on the host ----------------------------------------------------------------
ISO="$1"
INSTALL="${INSTALL:-$HERE/../test-iso-install.sh}"
export BACKUP EVIDENCE_DIR
mkdir -p "$WORK_DIR" "$EVIDENCE_DIR"

# install PART: ISO on an empty disk, then PART
install() {
    local rc=0 dir="$WORK_DIR/vm-$1"
    mkdir -p "$dir"
    WORK_DIR="$dir" KEEP_WORK_DIR=true AFTER_INSTALL="$HERE/restore-test.sh --$1" "$INSTALL" "$ISO" || rc=$?
    mkdir -p "$EVIDENCE_DIR/$1"
    cp "$dir"/*.log "$EVIDENCE_DIR/$1/" || true
    rm -f "$dir/disk.qcow2"             # the runner has no room for two
    return "$rc"
}

# The unit that runs restore-on-node.sh, and that fck8s-restore.service waits for it.
credential() { printf ',value=io.systemd.credential.binary:%s=%s' "$1" "$(base64 -w0)"; }
units() {
    printf 'type=11'
    credential systemd.extra-unit.restore-test-backup.service <<'UNIT'
[Unit]
Description=Restore test: the backup, where the installer puts it
DefaultDependencies=no
Wants=dev-disk-by\x2dlabel-K4RESTORE.device
After=dev-disk-by\x2dlabel-K4RESTORE.device local-fs.target
Before=fck8s-restore.service fck8s-operator-deploy.service
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/bin/mkdir -p /run/restore-disk
ExecStart=/usr/bin/mount -o ro,context=system_u:object_r:usr_t:s0 /dev/disk/by-label/K4RESTORE /run/restore-disk
ExecStart=/bin/bash /run/restore-disk/restore-on-node.sh
ExecStart=/usr/bin/umount /run/restore-disk
UNIT
    credential systemd.unit-dropin.fck8s-restore.service <<'UNIT'
[Unit]
Requires=restore-test-backup.service
After=restore-test-backup.service
UNIT
}

# The disk with the archive, for the first boot of the second installation.
backup_disk() {
    cp "$HERE/restore-on-node.sh" "$BACKUP/"
    if [ -n "${RESTORE_SCRIPTS:-}" ]; then
        echo "✗✗ NOT the scripts of the image: this run says nothing about $(basename "$ISO")"
        mkdir -p "$BACKUP/scripts"
        cp "$RESTORE_SCRIPTS"/* "$BACKUP/scripts/"
    fi
    rm -f "$WORK_DIR/backup.qcow2"
    truncate -s 2G "$WORK_DIR/backup.raw"
    mke2fs -q -t ext4 -L K4RESTORE -d "$BACKUP" "$WORK_DIR/backup.raw"
    qemu-img convert -O qcow2 "$WORK_DIR/backup.raw" "$WORK_DIR/backup.qcow2"
    rm -f "$WORK_DIR/backup.raw"
}

rc=0
say "FIRST: an installation, the changes of a user, a backup"
install before || rc=$?
for part in after patched; do
    [ "$rc" = 0 ] || break
    backup_disk
    say "AGAIN: the same ISO on an empty disk, with that backup ($part)"
    DATA_DISK="$WORK_DIR/backup.qcow2" BOOT_SMBIOS="$(units)" install "$part" || rc=$?
done
rm -rf "$BACKUP" "$WORK_DIR/backup.qcow2"       # the keys of the cluster
if [ "$rc" = 0 ]; then
    say "✓ the restored cluster is as it was before the backup, in both rounds"
elif [ -s "$EVIDENCE_DIR/differences.txt" ] && grep -q '^✗' "$EVIDENCE_DIR/differences.txt"; then
    say "✗ the restored cluster is not as it was before the backup:"
    grep '^✗' "$EVIDENCE_DIR/differences.txt" | awk '!seen[$0]++'
else
    say "✗ the restore test failed: the reason is above"
fi
exit "$rc"
