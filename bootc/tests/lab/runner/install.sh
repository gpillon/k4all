#!/bin/bash
# install.sh SETTINGS: turns a fresh Ubuntu 24.04 VM (amd64) into the template
# of a lab runner (docs/lab-runner.md). Run it as root from a checkout of the
# repository, inside the VM. SETTINGS: your copy of settings.env.example.
#
# In persistent mode, give a registration token on stdin.
# NODE_MEM_MB, when it is set: the memory of a node in every job of a cluster, for
# a lab of two nodes only (docs, "Smaller nodes").
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LAB="$(dirname "$HERE")"
SETTINGS=${1:?usage: install.sh SETTINGS}
RUNNER_DIR=/opt/actions-runner
LIB=/usr/local/lib/k4all-lab

[ "$(id -u)" = 0 ] || { echo "run it as root" >&2; exit 1; }
# shellcheck source=/dev/null disable=SC2154
( . /etc/os-release; [ "$ID $VERSION_ID" = "ubuntu 24.04" ] ) && [ "$(uname -m)" = x86_64 ] \
    || { echo "the runner VM must be Ubuntu 24.04 on amd64" >&2; exit 1; }
python3 "$LAB/lab-redact.py" check --settings "$SETTINGS"

echo "== packages"
systemctl disable --now apt-daily.timer apt-daily-upgrade.timer unattended-upgrades 2>/dev/null || true
apt-get update -q
mapfile -t PACKAGES < <(grep -v '^#' "$HERE/packages.txt")
DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends "${PACKAGES[@]}"
SIZE=$(sed -n 's/^LAB_SIZE=//p' "$SETTINGS" | tr -d "\"' ")
"$LAB/lab-preflight.sh" "$SIZE"

echo "== name"
# GitHub prints a self-hosted runner's machine name in every job's log.
hostnamectl set-hostname k4all-lab-runner
sed -i '/^127\.0\.1\.1/d' /etc/hosts
echo "127.0.1.1 k4all-lab-runner" >>/etc/hosts

echo "== user and settings"
id runner >/dev/null 2>&1 || useradd --create-home --shell /bin/bash runner
usermod -aG kvm runner
# As on GitHub's own runners. The VM is thrown away after the job.
echo 'runner ALL=(ALL) NOPASSWD: ALL' >/etc/sudoers.d/k4all-lab-runner
chmod 0440 /etc/sudoers.d/k4all-lab-runner
install -d -m 0755 /etc/k4all-lab "$LIB"
install -m 0640 -o root -g runner "$SETTINGS" /etc/k4all-lab/settings.env
install -d -m 0755 -o runner -g runner /var/lib/k4all-lab "$RUNNER_DIR"
install -m 0755 "$HERE"/{register,run-one-job,job-started,job-completed,end-machine}.sh "$LIB/"

if grep -qE "^LAB_REGISTRATION=[\"']?jit" /etc/k4all-lab/settings.env; then
    echo "== the disk with the one-job config"
    # KubeVirt makes it from ARC's Secret (kubevirt/vm.yaml). nofail: the
    # template itself has no such disk.
    sed -i '/^LABEL=k4all-jit /d' /etc/fstab
    echo "LABEL=k4all-jit /run/k4all-lab-jit iso9660 ro,nofail,overriderockperm,uid=$(id -u runner),mode=0400,dmode=0500 0 0" >>/etc/fstab
fi

echo "== GitHub's runner"
ASSET=$(curl -fsSL --retry 5 https://api.github.com/repos/actions/runner/releases/latest \
    | jq -r '.assets[] | select(.name | test("^actions-runner-linux-x64-[0-9.]+\\.tar\\.gz$"))
             | "\(.browser_download_url) \(.digest)"')
read -r URL DIGEST <<<"$ASSET"
[[ "$DIGEST" == sha256:* ]] || { echo "the runner's release names no sha256 digest" >&2; exit 1; }
TARBALL=$(mktemp)
curl -fsSL --retry 5 -o "$TARBALL" "$URL"
echo "${DIGEST#sha256:}  $TARBALL" | sha256sum --check --quiet
runuser -u runner -- tar -xz -C "$RUNNER_DIR" <"$TARBALL"
rm -f "$TARBALL"
"$RUNNER_DIR/bin/installdependencies.sh" >/dev/null
cat >"$RUNNER_DIR/.env" <<CONF
LANG=C.UTF-8
ACTIONS_RUNNER_HOOK_JOB_STARTED=$LIB/job-started.sh
ACTIONS_RUNNER_HOOK_JOB_COMPLETED=$LIB/job-completed.sh
CONF
[ -z "${NODE_MEM_MB:-}" ] || echo "NODE_MEM_MB=$NODE_MEM_MB" >>"$RUNNER_DIR/.env"

cat >/etc/systemd/system/k4all-lab-runner.service <<UNIT
[Unit]
Description=k4all lab runner: one job, then power off
Wants=network-online.target
After=network-online.target

[Service]
User=runner
ExecStart=$LIB/run-one-job.sh
ExecStopPost=+/usr/bin/systemctl --no-block poweroff
StandardOutput=journal+console

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable k4all-lab-runner.service       # not started: this VM becomes the template

if grep -qE "^LAB_REGISTRATION=[\"']?persistent" /etc/k4all-lab/settings.env; then
    echo "== registration, kept in the template"
    "$LIB/register.sh"
fi
echo "Done. Shut the VM down now, and take the template from it while it is off."
