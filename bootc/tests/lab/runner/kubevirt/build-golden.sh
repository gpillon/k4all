#!/bin/bash
# build-golden.sh SET...: makes the golden disks of a lab on Kubernetes
# (docs/lab-runner.md, "Golden disks"): the clusters that hops start from. A VM of
# the size of a job installs them with lab-golden.sh on a new disk, and a
# snapshot of that disk replaces the one before. Run it with the lab paused: its
# VM takes the place of a job's.
#
# SET...: all the sets the lab shall have, as v2.7.7/lab-3node/ceph-vm. The good
# ones it has already are copied; those you do not name are gone afterwards.
# LAB_REF: the commit or branch whose scripts install them (default main).
# KUBECTL: the command to use, for example "sudo kubectl".
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[ $# -gt 0 ] || { echo "usage: build-golden.sh RELEASE/SIZE/WORKLOADS..." >&2; exit 1; }
GOLDEN="${LAB_GOLDEN_SNAPSHOT:-k4all-lab-golden}"
LAB_REF="${LAB_REF:-main}"
TIMEOUT="${TIMEOUT:-28800}"
VM="$GOLDEN-$(date -u +%Y%m%d%H%M%S)"
# shellcheck source=build.sh
. "$HERE/build.sh"

[[ "$LAB_REF" =~ ^[A-Za-z0-9._/-]+$ ]] || { echo "LAB_REF is no branch or commit" >&2; exit 1; }
for SET in "$@"; do
    [[ "$SET" =~ ^v[0-9]+\.[0-9]+\.[0-9]+/lab-[23]node/(none|ceph-vm)$ ]] \
        || { echo "not RELEASE/SIZE/WORKLOADS: $SET" >&2; exit 1; }
done
# Its name, and whether it is ready: from one that is not, no disk ever comes.
OLD=$(k get volumesnapshot "$GOLDEN" --ignore-not-found -o 'jsonpath={.metadata.name}/{.status.readyToUse}')
[ -z "$OLD" ] || [ "${OLD#*/}" = true ] \
    || { echo "the snapshot $GOLDEN is not ready: look at it, or delete it" >&2; exit 1; }
OLD=${OLD%/*}
SHA256=$(ubuntu_sha256)

WORK=$(mktemp -d)
cleanup() {
    rm -r "$WORK"
    k delete vm,datavolume,pvc,volumesnapshot,secret "$VM" "$VM-golden" "$VM-old" \
        --ignore-not-found --wait=false >/dev/null || true
}
trap cleanup EXIT

cat >"$WORK/userdata" <<EOF
#!/bin/bash
build() {
    set -euo pipefail
    export HOME=/root CLUSTER_DIR=/root/cluster LAB_GOLDEN=/golden
    cd /root
    # As install.sh: they hold apt's lock at a first boot.
    systemctl disable --now apt-daily.timer apt-daily-upgrade.timer unattended-upgrades 2>/dev/null || true
    apt-get update -q
    git init -q k4all
    git -C k4all fetch -q --depth 1 https://github.com/gpillon/k4all '$LAB_REF'
    git -C k4all checkout -q FETCH_HEAD
    git -C k4all log -1 --format='scripts: %H'
    grep -v '^#' k4all/bootc/tests/lab/runner/packages.txt \\
        | DEBIAN_FRONTEND=noninteractive xargs apt-get install -y -q --no-install-recommends
    mkfs.ext4 -q -L k4all-golden /dev/disk/by-id/virtio-golden
    mkdir /golden /old
    mount /dev/disk/by-id/virtio-golden /golden
    if [ -e /dev/disk/by-id/virtio-golden-old ]; then
        mount -o ro /dev/disk/by-id/virtio-golden-old /old
        export LAB_GOLDEN_OLD=/old
    fi
    k4all/bootc/tests/lab/lab-network.sh up
    k4all/bootc/tests/lab/lab-golden.sh make $*
    umount /golden
}
( build ) >/dev/console 2>&1; RC=\$?; echo "k4all-lab-golden: exit \$RC" >/dev/console; sync; poweroff
EOF
k create secret generic "$VM" --from-file=userdata="$WORK/userdata"

disk() { # NAME SOURCE_SNAPSHOT
    cat <<YAML
---
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: $1
  labels:
    app.kubernetes.io/name: k4all-lab-golden
spec:
  storageClassName: topolvm-provisioner
  accessModes: [ReadWriteOnce]
  volumeMode: Block
  resources:
    requests:
      storage: 500Gi
YAML
    [ -z "$2" ] || cat <<YAML
  dataSource:
    apiGroup: snapshot.storage.k8s.io
    kind: VolumeSnapshot
    name: $2
YAML
}
WITHOUT='/# golden-old$/d'
[ -z "$OLD" ] || WITHOUT=
{
    sed -e "$WITHOUT" -e "s|@VM@|$VM|g" -e "s|@SHA256@|$SHA256|g" "$HERE/template-vm.yaml"
    disk "$VM-golden" ""
    [ -z "$OLD" ] || disk "$VM-old" "$OLD"
} | k create -f -

say "building $VM: $*"
START=$SECONDS
if ! wait_build k4all-lab-golden "$WORK/console"; then
    say "FAIL: not all of these sets; the golden disks stay as they were"
    exit 1
fi
replace_snapshot "$GOLDEN" "$VM-golden"
say "golden disks $GOLDEN are ready, after $((SECONDS - START)) s"
