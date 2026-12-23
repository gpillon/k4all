#!/bin/bash
# build-template.sh SETTINGS: makes the template of the lab runner VMs on a
# Kubernetes lab (docs/lab-runner.md, "On Kubernetes"): a VM installs Ubuntu
# and the recipe (../install.sh) on a disk of the cluster, and a snapshot of
# that disk replaces the one before. Run it again at least every 55 days, with
# the lab paused.
#
# SETTINGS: your copy of ../settings.env.example, with LAB_REGISTRATION=jit.
# LAB_REF: the commit or branch whose recipe is installed (default main).
# KUBECTL: the command to use, for example "sudo kubectl".
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SETTINGS=${1:?usage: build-template.sh SETTINGS}
TEMPLATE="${LAB_TEMPLATE:-k4all-lab-template}"
LAB_REF="${LAB_REF:-main}"
TIMEOUT="${TIMEOUT:-5400}"
IMAGES=https://cloud-images.ubuntu.com/releases/noble/release
read -ra KUBECTL <<<"${KUBECTL:-kubectl}"
VM="$TEMPLATE-$(date -u +%Y%m%d%H%M%S)"

k() { "${KUBECTL[@]}" --namespace "${LAB_NAMESPACE:-k4all-lab}" "$@"; }
say() { echo "$(date -u +%FT%TZ) $*"; }

python3 "$HERE/../../lab-redact.py" check --settings "$SETTINGS"
grep -qE "^LAB_REGISTRATION=[\"']?jit" "$SETTINGS" \
    || { echo "set LAB_REGISTRATION=jit: ARC registers these runners" >&2; exit 1; }
[[ "$LAB_REF" =~ ^[A-Za-z0-9._/-]+$ ]] || { echo "LAB_REF is no branch or commit" >&2; exit 1; }
SHA256=$(curl -fsSL --retry 5 "$IMAGES/SHA256SUMS" \
    | awk '$2 ~ /^\*?ubuntu-24.04-server-cloudimg-amd64.img$/ { print $1 }')
[[ "$SHA256" =~ ^[0-9a-f]{64}$ ]] || { echo "no checksum of Ubuntu's image" >&2; exit 1; }

WORK=$(mktemp -d)
cleanup() {
    rm -rf "$WORK"
    k delete vm,datavolume,volumesnapshot,secret "$VM" --ignore-not-found --wait=false >/dev/null || true
}
trap cleanup EXIT

# The VM's first boot runs it. cloud-init then goes: the VMs of the jobs have
# no cloud-init disk, and its copy of this file holds the settings.
cat >"$WORK/userdata" <<EOF
#!/bin/bash
build() {
    set -euo pipefail
    export HOME=/root
    cd /root
    echo '$(base64 -w0 "$SETTINGS")' | base64 -d >settings.env
    git init -q k4all
    git -C k4all fetch -q --depth 1 https://github.com/gpillon/k4all '$LAB_REF'
    git -C k4all checkout -q FETCH_HEAD
    git -C k4all log -1 --format='recipe: %H'
    k4all/bootc/tests/lab/runner/install.sh settings.env
    rm -rf settings.env k4all
    touch /etc/cloud/cloud-init.disabled
    rm -rf /var/lib/cloud
}
( build ); RC=\$?; echo "k4all-lab-template: exit \$RC" >/dev/console; sync; poweroff
EOF
k create secret generic "$VM" --from-file=userdata="$WORK/userdata"
sed -e "s|@VM@|$VM|g" -e "s|@SHA256@|$SHA256|g" "$HERE/template-vm.yaml" | k create -f -

say "building $VM"
START=$SECONDS
LAST=
while true; do
    STATE=$(k get vmi "$VM" --ignore-not-found -o 'jsonpath={.status.phase}') || STATE="no answer"
    [ "$STATE" = "$LAST" ] || say "VM: ${STATE:-not there yet}, after $((SECONDS - START)) s"
    LAST=$STATE
    case "$STATE" in Succeeded|Failed) break ;; esac
    [ $((SECONDS - START)) -lt "$TIMEOUT" ] || { say "FAIL: not done after $TIMEOUT s"; exit 1; }
    sleep "${POLL:-10}"
done
k logs -l "vmi.kubevirt.io/id=$VM" -c guest-console-log --tail=-1 >"$WORK/console" || true
if ! grep -q 'k4all-lab-template: exit 0' "$WORK/console"; then
    tail -50 "$WORK/console"
    say "FAIL: the recipe did not install; the template stays as it was"
    exit 1
fi

snapshot() { # NAME
    k create -f - <<EOF
apiVersion: snapshot.storage.k8s.io/v1
kind: VolumeSnapshot
metadata:
  name: $1
  labels:
    app.kubernetes.io/name: k4all-lab-template
spec:
  volumeSnapshotClassName: ${LAB_SNAPSHOT_CLASS:-topolvm-provisioner-snapshot}
  source:
    persistentVolumeClaimName: $VM
EOF
    k wait "volumesnapshot/$1" --for=jsonpath='{.status.readyToUse}'=true --timeout=600s
}

# The disk must be free before the snapshot. A snapshot has no other name
# later, so a first one shows that the cluster can make it.
k delete vm "$VM" --wait
if ! snapshot "$VM"; then
    say "FAIL: no snapshot of the disk; the template stays as it was"
    exit 1
fi
k delete volumesnapshot "$TEMPLATE" --ignore-not-found --wait
snapshot "$TEMPLATE"
say "template $TEMPLATE is ready, after $((SECONDS - START)) s"
