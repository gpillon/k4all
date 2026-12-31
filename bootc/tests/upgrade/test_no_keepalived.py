# SPDX-License-Identifier: GPL-3.0-or-later
"""k4all v2.8.0 has no keepalived: the first boot and the restore refuse a
cluster that wants it, and the backup no longer saves its config.

The scripts run for real in bash with every absolute path they use moved
below a temporary root, and with fakes for the commands that would act on
the machine.
"""

import json
import os
import re
import subprocess
import tarfile
import textwrap

import pytest
import yaml

from conftest import REPO, ku
from test_restore_scripts import BIN, BOOTC, YQ, fake, read

PH3 = os.path.join(BIN, "overrides", "bootstrap-control", "setup-k8s-ph3.sh")
GUIDE = "https://github.com/gpillon/k4all/wiki/Keepalived-to-kube-vip"
# The paths of the node that the scripts read or write.
NODE_PATHS = re.compile(
    r"(?<![\w$}/.])/(?=(?:etc|opt/k4all|var/opt/k4all|var/lib|root|home|usr/local|run/(?:media|k4all|motd\.d|issue\.d)|mnt|tmp)\b)")

pytestmark = pytest.mark.skipif(
    YQ is None, reason="needs mikefarah yq v4 (K4ALL_TEST_YQ or PATH)")


def config(ha_type):
    return yaml.safe_dump({"apiVersion": "k4all.magesgate.com/v1alpha1", "spec": {
        "cluster": {"ha": {"type": ha_type, "interface": "auto",
                           "apiControlEndpoint": "192.0.2.10",
                           "apiControlEndpointSubnetSize": "24"}}}})


class Node:
    def __init__(self, tmp):
        self.root, self.bin, self.calls = tmp / "root", tmp / "bin", tmp / "calls"
        self.bin.mkdir()
        for d in ("etc", "opt/k4all", "var/opt/k4all/bin", "var/opt/k4all/restore",
                  "var/lib", "root", "usr/local/bin", "tmp"):
            (self.root / d).mkdir(parents=True)
        (self.bin / "yq").symlink_to(YQ)
        for name in ("hostnamectl", "restorecon", "systemctl", "kubeadm", "kubelet",
                     "kubectl", "podman", "etcdctl", "nmcli", "ostree", "ip", "agetty"):
            fake(self.bin, name, 'echo "%s $*" >> "%s"; exit 1' % (name, self.calls))
        fake(self.bin, "kubeadm", 'echo "kubeadm $*" >> "%s"' % self.calls)
        fake(self.bin, "hostname", 'echo node-1')
        fake(self.bin, "id", 'echo 0')
        for source, target in (
                ("k4all-utils", "usr/local/bin/k4all-utils"),
                ("overrides/bootstrap-control/control-plane-utils",
                 "var/opt/k4all/bin/control-plane-utils"),
                ("k4all-migrate-config.sh", "usr/local/bin/k4all-migrate-config.sh")):
            self.install(os.path.join(BIN, source), target).chmod(0o755)

    def install(self, source, target):
        path = self.root / target
        path.write_text(NODE_PATHS.sub(str(self.root) + "/", read(source)))
        return path

    def run(self, script):
        path = self.install(script, "tmp/script.sh")
        env = dict(os.environ, PATH="%s:%s" % (self.bin, os.environ["PATH"]),
                   K4ALL_ROOT=str(self.root))
        return subprocess.run(["bash", str(path)], env=env, capture_output=True,
                              text=True, timeout=30, check=False)

    def files(self):
        """What is on the node, without the test's own files."""
        return {str(p.relative_to(self.root)): p.read_text(errors="replace")
                for p in self.root.rglob("*") if p.is_file()
                and p.relative_to(self.root).parts[0] not in ("tmp", "run", "usr")
                and p.suffix != ".gz"}

    def stopped(self):
        """What the first boot says where the user looks, or None. The three
        places say the same."""
        texts = [self.root / "run" / name for name in (
            "k4all/first-boot-error", "motd.d/k4all-first-boot",
            "issue.d/50_k4all_first_boot_stopped.issue")]
        if not any(p.exists() for p in texts):
            return None
        error, motd, issue = (p.read_text() for p in texts)
        # A node in a cluster whose restore fails at every boot takes updates.
        set_up = "The log: journalctl -u fck8s-restore" in error and any(
            (self.root / "opt/k4all" / n).exists() for n in ("k8s-setup-init.done", "auto-join.done"))
        banner = ("k4all: the first boot of this node is stopped:\n" + error
                  + ("" if set_up else ku.FIRST_BOOT_NO_UPDATES + "\n"))
        assert motd == "\n" + banner + "\n"
        assert issue == banner.replace("\\", "\\\\") + "\n", "agetty's escapes"
        assert "agetty --reload" in self.ran()
        assert [c for c in self.ran() if c.startswith("restorecon -R") and "motd.d" in c]
        return error.replace(str(self.root), "")

    def ran(self):
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def backup(self, files, node_type="worker"):
        """An archive as k4all-backup.sh writes it, where the installer puts it."""
        work = self.root / "tmp" / "backup"
        files = {"metadata/backup-info.json": json.dumps({
            "marker": "K4ALL_BACKUP_V2", "hostname": "old-1", "node_type": node_type,
            "k4all_version": "2.7.7"}), "config/node-type": node_type + "\n", **files}
        for name, text in files.items():
            (work / name).parent.mkdir(parents=True, exist_ok=True)
            (work / name).write_text(text)
        with tarfile.open(self.root / "var/opt/k4all/restore/k4all-backup-old-1.tar.gz",
                          "w:gz") as tar:
            tar.add(work, ".")


@pytest.fixture
def node(tmp_path):
    return Node(tmp_path)


# --- the restore ---------------------------------------------------------------
@pytest.mark.parametrize("node_type", ["bootstrap", "control", "worker"])
@pytest.mark.parametrize("name,text", [
    ("config/k4all-config.yaml", config("keepalived")),
    ("config/k4all-config.json", '{"cluster": {"ha": {"type": "keepalived"}}}'),   # 1.x
    ("config/k4all-config.json", '{"node": {"ha": {"type": "keepalived"}}}'),   # up to 1.6.0
    ("config/k4all-config.json",        # 1.x allowed comment lines
     '{\n  // the API address\n"cluster": {"ha": {"type": "keepalived"}}}'),
])
def test_a_backup_with_the_ha_type_keepalived_is_refused(node, node_type, name, text):
    (node.root / "etc/k4all-config.yaml").write_text(config("none"))    # the installer's
    node.backup({name: text}, node_type)
    before = node.files()
    proc = node.run(os.path.join(BIN, "k4all-restore.sh"))
    assert proc.returncode == 1
    assert "k4all-backup-old-1.tar.gz has ha.type keepalived" in proc.stderr
    assert GUIDE in proc.stderr
    assert "Nothing was restored." in proc.stderr
    said = node.stopped()
    assert GUIDE in said
    assert "v2.7.8 ISO" in said and "delete /var/opt/k4all/restore/" in said
    assert node.files() == before, "nothing is restored, and no restore.done"
    assert not [c for c in node.ran() if c.startswith("hostnamectl")]


@pytest.mark.parametrize("ha_type", ["kubevip", "none"])
def test_a_moved_cluster_is_restored_without_the_file_of_keepalived(node, ha_type):
    # The wiki guide leaves keepalived.conf on the node, so the backup of a
    # moved cluster made before v2.8.0 has it.
    node.backup({"config/k4all-config.yaml": config(ha_type),
                 "network/keepalived.conf": "vrrp_instance VI_1 {}\n"})
    proc = node.run(os.path.join(BIN, "k4all-restore.sh"))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (node.root / "opt/k4all/restore.done").exists()
    assert (node.root / "etc/k4all-config.yaml").read_text() == config(ha_type)
    assert not (node.root / "etc/keepalived").exists()
    assert "keepalived" not in proc.stdout + proc.stderr
    assert node.stopped() is None


# --- a restore that fails says so at the login prompt ----------------------------
RESTORE = os.path.join(BIN, "k4all-restore.sh")


def test_a_restore_that_stops_halfway_says_why_and_to_keep_the_backup(node):
    node.backup({"config/k4all-config.yaml": config("none")}, "bootstrap")   # no etcd
    assert node.run(RESTORE).returncode == 1
    said = node.stopped()
    assert "k4all-backup-old-1.tar.gz failed: No etcd snapshot or raw data found" in said
    assert "do not delete the backup" in said and "Fix the cause and reboot" in said
    assert "journalctl -u fck8s-restore" in said
    assert not (node.root / "opt/k4all/restore.done").exists(), "the next boot tries again"
    assert not list((node.root / "tmp").glob("k4all-restore.*")), "the unpacked backup"


def test_a_command_that_fails_is_named(node):
    node.backup({"kubernetes/kubelet.conf": "x\n"})
    (node.root / "etc/kubernetes").write_text("a file, not a directory\n")
    assert node.run(RESTORE).returncode != 0
    assert "this command failed: mkdir -p" in node.stopped()


def test_a_failure_before_the_first_write_says_that_nothing_was_restored(node):
    node.backup({"metadata/backup-info.json": '{"marker": "OTHER\\\\x"}'})
    before = node.files()
    assert node.run(RESTORE).returncode == 1
    said = node.stopped()
    assert "OTHER\\x" in said, "a backslash, for the issue file"
    assert "marker mismatch" in said and "Nothing was restored." in said
    assert node.files() == before


@pytest.mark.parametrize("done", ["k8s-setup-init.done", "auto-join.done"])
@pytest.mark.parametrize("ha_type", ["none", "keepalived"])
def test_a_node_in_a_cluster_is_told_to_end_the_restore(node, done, ha_type):
    # Set up by an earlier release although its restore failed. Without the
    # archive the restore would take one of the node's own backups.
    node.backup({"config/k4all-config.yaml": config(ha_type)}, "bootstrap")
    (node.root / "opt/k4all" / done).touch()
    assert node.run(RESTORE).returncode == 1
    said = node.stopped()
    assert "touch /opt/k4all/restore.done" in said and "delete" not in said


def test_a_restore_that_succeeds_later_in_the_same_boot_takes_the_message_away(node):
    node.backup({"metadata/backup-info.json": "{}"})
    assert node.run(RESTORE).returncode == 1
    assert node.stopped()
    node.backup({})
    assert node.run(RESTORE).returncode == 0
    assert node.stopped() is None


def test_no_backup_says_nothing(node):
    assert node.run(RESTORE).returncode == 0
    assert (node.root / "opt/k4all/restore.done").exists()
    assert node.stopped() is None


def test_the_message_is_where_status_reads_it():
    tool, utils = read(BIN, "k4all-upgrade"), read(BIN, "k4all-utils")
    for name in ("FIRST_BOOT_ERROR_FILE", "FIRST_BOOT_MOTD"):
        path = re.search(r'^%s = "(.*)"$' % name, tool, re.M).group(1)
        assert '%s="%s"\n' % (name, path) in utils


# The role, the proxy and phase 2 (the firewall and a reboot) too: they run once,
# and would keep the installer's settings after a second try (#431).
@pytest.mark.parametrize("unit", [
    "fck8s-role-dispatcher", "fck8s-setup-proxy", "fck8s-k8s-setup-ph2",
    "fck8s-k8s-setup-ph3", "fck8s-auto-join"])
def test_no_node_goes_on_after_a_failed_restore(unit):
    text = read(BOOTC, "systemd", unit + ".service")
    assert "\nRequires=fck8s-restore.service\n" in text
    assert "\nAfter=fck8s-restore.service\n" in text


def test_a_refused_restore_stops_the_first_boot():
    # fck8s-k8s-setup-init makes the cluster, and requires phase 3.
    ph3 = read(BOOTC, "systemd", "fck8s-k8s-setup-ph3.service")
    assert "Requires=fck8s-restore.service" in ph3
    assert "After=fck8s-restore.service" in ph3
    assert "Requires=fck8s-k8s-setup-ph3.service" in \
        read(BOOTC, "systemd", "fck8s-k8s-setup-init.service")


# --- the backup ----------------------------------------------------------------
def test_the_backup_does_not_save_the_config_of_keepalived(node):
    (node.root / "etc/node-type").write_text("worker\n")
    (node.root / "etc/k4all-config.yaml").write_text(config("kubevip"))
    (node.root / "etc/keepalived").mkdir()
    (node.root / "etc/keepalived/keepalived.conf").write_text("vrrp_instance VI_1 {}\n")
    proc = node.run(os.path.join(BIN, "k4all-backup.sh"))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    (archive,) = (node.root / "var/opt/k4all/backups").glob("k4all-backup-*.tar.gz")
    with tarfile.open(archive) as tar:
        names = tar.getnames()
    assert [n for n in names if n.endswith("config/k4all-config.yaml")]
    assert not [n for n in names if "keepalived" in n]


# --- the first boot --------------------------------------------------------------
def test_phase_3_refuses_a_node_config_with_keepalived(node):
    (node.root / "etc/node-type").write_text("bootstrap\n")
    (node.root / "etc/k4all-config.yaml").write_text(config("keepalived"))
    proc = node.run(PH3)
    assert proc.returncode == 1
    assert "ERROR: /etc/k4all-config.yaml has ha.type keepalived" in \
        proc.stderr.replace(str(node.root), "")
    assert GUIDE in proc.stderr
    said = node.stopped()
    assert GUIDE in said and "to kubevip or none and reboot" in said
    assert not (node.root / "opt/k4all/setup-ph3.done").exists()
    assert not [c for c in node.ran() if c.startswith("kubeadm init")]
    assert not [c for c in node.ran() if c.startswith("ip ")], "before the network wait"


@pytest.mark.parametrize("text", [config("kubevip"), config("none"), "spec: {}\n", "spec: ["])
def test_any_other_node_config_is_not_refused(node, text):
    (node.root / "etc/k4all-config.yaml").write_text(text)
    script = node.root / "tmp" / "check.sh"
    script.write_text(textwrap.dedent("""\
        set -euo pipefail
        source %s/usr/local/bin/k4all-utils
        refuse_keepalived "the node config" "do this"
        echo passed
        """ % node.root))
    env = dict(os.environ, PATH="%s:%s" % (node.bin, os.environ["PATH"]))
    proc = subprocess.run(["bash", str(script)], env=env, capture_output=True,
                          text=True, check=False)
    assert proc.stdout == "passed\n", proc.stderr


# --- the image -------------------------------------------------------------------
def test_the_image_does_not_install_or_use_keepalived():
    containerfile = read(BOOTC, "Containerfile")
    assert "keepalived" not in containerfile
    for root, _, files in os.walk(os.path.join(REPO, "bootc", "systemd")):
        for name in files:
            assert "keepalived" not in read(root, name), name
