"""bootc/tests/test-iso-install.sh, offline: with stand-ins for QEMU, the ISO
tools and the SSH connection. What it does on a real VM only a real VM shows."""

import os
import subprocess

import pytest

from conftest import REPO

SCRIPT = os.path.join(REPO, "bootc", "tests", "test-iso-install.sh")

# The install (-kernel) fills the disk and ends, or hangs; the boot stays on.
QEMU = r"""
echo $$ >>"$C/qemu.pids"
case "$*" in
*-kernel*) [ -z "${HANG:-}" ] || exec sleep 60
           all="$*"; disk="${all#*file=}"; truncate -s 20M "${disk%%,*}" ;;
*) exec sleep 60 ;;
esac
"""
SSHPASS = r"""
all="$*"; cmd="${all##*core@127.0.0.1 }"
echo "$cmd" >>"$C/ssh.log"
case "$cmd" in
*setup-ph3.done*) [ -e "$C/ready" ] ;;
*"vg_size rootvg"*) echo 80 ;;
*"vg_size vg_data"*) echo 20 ;;
*kubectl*) echo "a worker has no admin.conf" >&2; exit 1 ;;
esac
"""
XORRISO = r"""
case "$*" in
*grub.cfg*) printf 'linux /images/pxeboot/vmlinuz inst.stage2=x\n' >"${@: -1}" ;;
*) echo x >"${@: -1}" ;;
esac
"""


@pytest.fixture
def host(tmp_path):
    (tmp_path / "bin").mkdir()
    for name, text in {"qemu-system-x86_64": QEMU, "sshpass": SSHPASS, "xorriso": XORRISO,
                       "qemu-img": "touch \"$4\"\n", "sleep": 'exec /bin/sleep "${1/10/0.1}"\n'
                       }.items():
        path = tmp_path / "bin" / name
        path.write_text("#!/bin/bash\n" + text)
        path.chmod(0o755)
    (tmp_path / "x.iso").touch()
    return tmp_path


def install(host, **env):
    return subprocess.run(
        [SCRIPT, str(host / "x.iso")], capture_output=True, text=True, check=False, timeout=60,
        env=dict(os.environ, PATH="%s:%s" % (host / "bin", os.environ["PATH"]), C=str(host),
                 WORK_DIR=str(host / "work"), KEEP_WORK_DIR="true", NET_TAP="t", NET_MAC="m",
                 SSH_HOST="127.0.0.1", SSH_PORT="1", GUEST_HOST_IP="127.0.0.1", **env))


def alive(host):
    return [pid for pid in (host / "qemu.pids").read_text().split()
            if os.path.exists("/proc/%s/exe" % pid)]


@pytest.mark.parametrize("ready", [True, False])
def test_a_worker_is_installed_when_it_can_join_a_cluster(host, ready):
    (host / "work").mkdir()
    if ready:
        (host / "ready").touch()
    proc = install(host, NODE_ROLE="worker", CLUSTER_TIMEOUT="20",
                   AFTER_INSTALL='echo "$INSTALL_RESULT" >"$WORK_DIR/up"')
    assert (proc.returncode == 0) is ready, proc.stdout + proc.stderr
    assert (host / "work" / "up").read_text() == ("0\n" if ready else "1\n")
    # it has no cluster yet: nothing asks it for one
    assert "kubectl" not in (host / "ssh.log").read_text()
    assert alive(host) == []


def test_an_install_that_hangs_leaves_no_vm(host):
    (host / "work").mkdir()
    proc = install(host, INSTALL_TIMEOUT="20", HANG="1")
    assert proc.returncode == 1 and "did not finish" in proc.stdout
    assert alive(host) == []
