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
VM="$TEMPLATE-$(date -u +%Y%m%d%H%M%S)"

# shellcheck source=build.sh
. "$HERE/build.sh"

python3 "$HERE/../../lab-redact.py" check --settings "$SETTINGS"
grep -qE "^LAB_REGISTRATION=[\"']?jit" "$SETTINGS" \
    || { echo "set LAB_REGISTRATION=jit: ARC registers these runners" >&2; exit 1; }
[[ "$LAB_REF" =~ ^[A-Za-z0-9._/-]+$ ]] || { echo "LAB_REF is no branch or commit" >&2; exit 1; }
SHA256=$(ubuntu_sha256)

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
sed -e "s|@VM@|$VM|g" -e "s|@SHA256@|$SHA256|g" -e '/# golden\(-old\)*$/d' "$HERE/template-vm.yaml" | k create -f -

say "building $VM"
START=$SECONDS
if ! wait_build k4all-lab-template "$WORK/console"; then
    say "FAIL: the recipe did not install; the template stays as it was"
    exit 1
fi
# The disk must be free before the snapshot. A snapshot has no other name
# later, so a first one shows that the cluster can make it.
if ! { k delete vm "$VM" --wait && snapshot "$VM" "$VM" "$TEMPLATE"; }; then
    say "FAIL: no snapshot of the disk; the template stays as it was"
    exit 1
fi
k delete volumesnapshot "$TEMPLATE" --ignore-not-found --wait
snapshot "$TEMPLATE" "$VM" "$TEMPLATE"
say "template $TEMPLATE is ready, after $((SECONDS - START)) s"
