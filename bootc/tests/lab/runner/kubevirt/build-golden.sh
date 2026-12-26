#!/bin/bash
# build-golden.sh SET...: makes the golden disks of a lab on Kubernetes
# (docs/lab-runner.md, "Golden disks"): the clusters that hops start from. A VM of
# the size of a job installs them with lab-golden.sh on a new disk, and that disk
# becomes a VolumeSnapshot with a name of its own. Run it with the lab paused: its
# VM takes the place of a job's. refresh-golden.sh runs it by itself, after a
# promotion and when the lab is idle.
#
# Jobs use the newest golden snapshot that is ready (launcher.sh). The ones before
# are deleted only once the new one is, so an interruption at any point leaves
# one that jobs can use. What a kill -9 leaves behind: see the docs.
#
# SET...: all the sets the lab shall have, as v2.7.7/lab-3node/ceph-vm, or
# v2.7.7/lab-3node/ceph-vm-cilium for a cluster with Cilium in place of Calico. The good
# ones it has already are copied; those you do not name are gone afterwards.
# LAB_REF: the commit or branch whose scripts install them (default main).
# KUBECTL: the command to use, for example "sudo kubectl".
# OWNER_NAME, OWNER_UID: the pod that this runs in. The cluster then removes the VM
# and its disks when that pod is gone.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[ $# -gt 0 ] || { echo "usage: build-golden.sh RELEASE/SIZE/WORKLOADS[-cilium]..." >&2; exit 1; }
GOLDEN=k4all-lab-golden       # the label of the snapshots, and how their names start
LAB_REF="${LAB_REF:-main}"
TIMEOUT="${TIMEOUT:-28800}"
VM="$GOLDEN-$(date -u +%Y%m%d%H%M%S)"
# shellcheck source=build.sh
. "$HERE/build.sh"

[[ "$LAB_REF" =~ ^[A-Za-z0-9._/-]+$ ]] || { echo "LAB_REF is no branch or commit" >&2; exit 1; }
for SET in "$@"; do
    [[ "$SET" =~ ^v[0-9]+\.[0-9]+\.[0-9]+/lab-[23]node/(none|ceph-vm)(-cilium)?$ ]] \
        || { echo "not RELEASE/SIZE/WORKLOADS[-cilium]: $SET" >&2; exit 1; }
done
# The newest that is ready: from one that is not, no disk ever comes.
OLD="" BEFORE=()
SNAPSHOTS=$(k get volumesnapshot -l "app.kubernetes.io/name=$GOLDEN" \
    -o 'jsonpath={range .items[*]}{.metadata.name} {.status.readyToUse}{"\n"}{end}')
while read -r NAME READY; do
    [ -n "$NAME" ] || continue
    BEFORE+=("$NAME")
    if [ "$READY" = true ] && [[ "$NAME" > "$OLD" ]]; then OLD=$NAME; fi
done <<<"$SNAPSHOTS"
SHA256=$(ubuntu_sha256)

WORK=$(mktemp -d)
cleanup() {
    rm -r "$WORK"
    k delete vm,datavolume,pvc,secret "$VM" "$VM-golden" "$VM-old" \
        --ignore-not-found --wait=false >/dev/null || true
}
trap cleanup EXIT
trap 'exit 1' INT TERM HUP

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

owned() { # each object below, by the pod that this runs in
    awk -v uid="${OWNER_UID:-}" -v name="${OWNER_NAME:-}" '{ print } uid && $0 == "metadata:" {
        printf "  ownerReferences: [{apiVersion: v1, kind: Pod, name: \"%s\", uid: \"%s\"}]\n", name, uid }'
}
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
} | owned | k create -f -

say "building $VM: $*"
START=$SECONDS
if ! wait_build k4all-lab-golden "$WORK/console"; then
    say "FAIL: not all of these sets; the golden disks stay as they were"
    exit 1
fi
# The disk must be free before the snapshot.
if ! { k delete vm "$VM" --wait && snapshot "$VM" "$VM-golden" "$GOLDEN" "$*"; }; then
    say "FAIL: no snapshot of the disk that is ready; ${OLD:-no golden disks} as before"
    exit 1
fi
say "golden disks $VM are ready, after $((SECONDS - START)) s"
[ ${#BEFORE[@]} = 0 ] || k delete volumesnapshot "${BEFORE[@]}" --ignore-not-found
