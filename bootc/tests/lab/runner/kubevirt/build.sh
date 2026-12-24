# shellcheck shell=bash
# What build-template.sh and build-golden.sh share, to be sourced: a VM that
# installs something on a disk of the cluster, and the snapshot of that disk.
# VM is its name, TIMEOUT the seconds it may take.
: "${VM:?}" "${TIMEOUT:?}"
IMAGES=https://cloud-images.ubuntu.com/releases/noble/release
read -ra KUBECTL <<<"${KUBECTL:-kubectl}"

k() { "${KUBECTL[@]}" --namespace "${LAB_NAMESPACE:-k4all-lab}" "$@"; }
say() { echo "$(date -u +%FT%TZ) $*"; }

ubuntu_sha256() {
    local sha256
    sha256=$(curl -fsSL --retry 5 "$IMAGES/SHA256SUMS" \
        | awk '$2 ~ /^\*?ubuntu-24.04-server-cloudimg-amd64.img$/ { print $1 }')
    [[ "$sha256" =~ ^[0-9a-f]{64}$ ]] || { echo "no checksum of Ubuntu's image" >&2; return 1; }
    echo "$sha256"
}

# wait_build MARKER CONSOLE_FILE: until the VM is off. Exit 0 when its console
# says "MARKER: exit 0".
wait_build() {
    local start=$SECONDS last="" state
    while true; do
        state=$(k get vmi "$VM" --ignore-not-found -o 'jsonpath={.status.phase}') || state="no answer"
        [ "$state" = "$last" ] || say "VM: ${state:-not there yet}, after $((SECONDS - start)) s"
        last=$state
        case "$state" in Succeeded|Failed) break ;; esac
        [ $((SECONDS - start)) -lt "$TIMEOUT" ] || { say "FAIL: not done after $TIMEOUT s"; return 1; }
        sleep "${POLL:-10}"
    done
    k logs -l "vmi.kubevirt.io/id=$VM" -c guest-console-log --tail=-1 >"$2" || true
    grep -q "$1: exit 0" "$2" || { tail -50 "$2"; return 1; }
}

snapshot() { # NAME PVC LABEL
    k create -f - <<YAML
apiVersion: snapshot.storage.k8s.io/v1
kind: VolumeSnapshot
metadata:
  name: $1
  labels:
    app.kubernetes.io/name: $3
spec:
  volumeSnapshotClassName: ${LAB_SNAPSHOT_CLASS:-topolvm-provisioner-snapshot}
  source:
    persistentVolumeClaimName: $2
YAML
    k wait "volumesnapshot/$1" --for=jsonpath='{.status.readyToUse}'=true --timeout=600s
}

# replace_snapshot NAME PVC: the VM's disk PVC becomes the snapshot NAME. The
# disk must be free before. A snapshot has no other name later, so a first one,
# named after the VM, shows that the cluster can make it.
replace_snapshot() {
    if ! { k delete vm "$VM" --wait && snapshot "$VM" "$2" "$1"; }; then
        say "FAIL: no snapshot of the disk; $1 stays as it was"
        return 1
    fi
    k delete volumesnapshot "$1" --ignore-not-found --wait && snapshot "$1" "$2" "$1" \
        || { say "FAIL: $1 is not there or not ready: run this again"; return 1; }
}
