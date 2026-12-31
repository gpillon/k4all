#!/bin/bash
# restore-on-node.sh: runs on the restored node, from the disk with the backup, before
# fck8s-restore.service at every boot of it (restore-test.sh makes the unit).
# It puts the backup where the installer puts the one that somebody chose there.
set -euo pipefail
DISK="$(cd "$(dirname "$0")" && pwd)"

if [ ! -e /opt/k4all/restore.done ]; then
    mkdir -p /var/opt/k4all/restore
    cp "$DISK"/k4all-backup-*.tar.gz /var/opt/k4all/restore/
    restorecon -R /var/opt/k4all/restore
    echo "restore test: the backup is in /var/opt/k4all/restore"
fi

# Only in a proof of the test itself (RESTORE_SCRIPTS of restore-test.sh): other
# scripts over the ones of the image, until the next boot.
for script in "$DISK"/scripts/*; do
    [ -f "$script" ] || continue
    name="$(basename "$script")"
    mkdir -p /run/restore-test
    cp "$script" "/run/restore-test/$name"
    chmod 755 "/run/restore-test/$name"
    chcon --reference="/usr/local/bin/$name" "/run/restore-test/$name"
    mount --bind "/run/restore-test/$name" "/usr/local/bin/$name"
    echo "restore test: NOT the script of the image: $name $(sha256sum <"$script" | cut -c1-16)"
done
