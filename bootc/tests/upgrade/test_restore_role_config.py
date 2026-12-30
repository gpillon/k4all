# SPDX-License-Identifier: GPL-3.0-or-later
"""A restored node keeps the kubeadm configuration of its backup (#432) and its
network (#493), and a second try after a failed restore is a full restore (#431).

k4all-restore.sh and k4all-role-dispatcher.sh run one after the other, as at the
first boot, on a node made of temporary folders.
"""

import os

import pytest
import yaml

from conftest import REPO
from test_no_keepalived import BIN, RESTORE, YQ, Node
from test_node_ip import FAKE_IP
from test_restore_scripts import fake

DISPATCHER = os.path.join(BIN, "k4all-role-dispatcher.sh")
OVERRIDES = os.path.join(BIN, "overrides")
CONFIG = "etc/k8s-config.yaml"
ROLES = ("bootstrap", "control", "worker")

pytestmark = pytest.mark.skipif(
    YQ is None, reason="needs mikefarah yq v4 (K4ALL_TEST_YQ or PATH)")

# As k4all 1.x wrote it, with a cluster's own values.
V1BETA3 = """\
apiVersion: kubeadm.k8s.io/v1beta3
kind: ClusterConfiguration
networking:
  podSubnet: "10.42.0.0/16"
  serviceSubnet: "10.43.0.0/16"
  dnsDomain: home.example
clusterName: attic
controllerManager:
  extraArgs:
    flex-volume-plugin-dir: "/opt/libexec/kubernetes/kubelet-plugins/volume/exec/"
apiServer:
  certSANs:
    - 192.0.2.10
    - api.example.com
controlPlaneEndpoint: 192.0.2.234
---
apiVersion: kubeadm.k8s.io/v1beta3
kind: InitConfiguration
nodeRegistration:
  kubeletExtraArgs:
    volume-plugin-dir: "/opt/libexec/kubernetes/kubelet-plugins/volume/exec/"

# apiVersion: kubeadm.k8s.io/v1beta4
"""


def template(role):
    with open(os.path.join(OVERRIDES, role, "k8s-config-%s.yaml" % role), encoding="utf-8") as fh:
        return fh.read()


def own(role):
    """The template with one change of an admin, as a backup has it."""
    return template(role).replace("10.96.0.0/16", "10.43.0.0/16")


@pytest.fixture
def node(tmp_path, monkeypatch):
    monkeypatch.setenv("OVERRIDES_BASE", OVERRIDES)
    made = Node(tmp_path)
    networkmanager(made, runs=False)
    (made.root / "etc/node-type").write_text("worker\n")        # chosen in the installer
    return made


def networkmanager(node, runs, reboots=True):
    """Does NetworkManager run already, and does `systemctl reboot` work?"""
    fake(node.bin, "systemctl", """\
        echo "systemctl $*" >> "%s"
        case "$1" in is-active) exit %d ;; reboot) exit %d ;; esac
    """ % (node.calls, 0 if runs else 3, 0 if reboots else 1))
    fake(node.bin, "sleep", 'echo "sleep $*" >> "%s"' % node.calls)


def ok(proc):
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout


def enabled(node):
    return [c.split()[-1] for c in node.ran() if c.startswith("systemctl enable")]


def docs(node):
    return {d["kind"]: d for d in yaml.safe_load_all((node.root / CONFIG).read_text())}


@pytest.mark.parametrize("role", ["control", "worker"])
def test_the_file_of_the_backup_stays(node, role):
    node.backup({"config/k8s-config.yaml": own(role)}, node_type=role)
    ok(node.run(RESTORE))
    assert "comes from the backup" in ok(node.run(DISPATCHER))
    assert (node.root / CONFIG).read_text() == own(role)
    assert not (node.root / (CONFIG + ".v1beta3.bak")).exists()


@pytest.mark.parametrize("role", ROLES)
def test_a_new_node_gets_the_template(node, role):
    (node.root / "etc/node-type").write_text(role + "\n")
    ok(node.run(RESTORE))
    ok(node.run(DISPATCHER))
    assert (node.root / CONFIG).read_text() == template(role)


def test_a_backup_without_the_file_gets_the_template(node):
    # and what an earlier try left does not count
    (node.root / "opt/k4all/k8s-config-restored").touch()
    node.backup({}, node_type="control")
    ok(node.run(RESTORE))
    ok(node.run(DISPATCHER))
    assert (node.root / CONFIG).read_text() == template("control")


def back_up(node, role, files=()):
    """A backup of a node with this role."""
    if role == "bootstrap":
        fake(node.bin, "etcdutl", 'mkdir -p "${4#--data-dir=}/member"')
        files = {"etcd/snapshot.db": "x", **dict(files)}
    node.backup(dict(files), node_type=role)


@pytest.mark.parametrize("text", [
    V1BETA3, V1BETA3.replace("\n", "\r\n"),
    V1BETA3.replace("apiVersion: kubeadm.k8s.io/v1beta3", 'apiVersion:  "kubeadm.k8s.io/v1beta3"'),
    V1BETA3.replace("kubeadm.k8s.io/v1beta3", "kubeadm.k8s.io/v1beta3  # old")],
    ids=["as 1.x wrote it", "CRLF", "quoted", "a comment on the line"])
@pytest.mark.parametrize("role", ROLES)
def test_a_file_in_v1beta3_is_converted_with_the_clusters_values(node, role, text):
    back_up(node, role, {"config/k8s-config.yaml": text})
    ok(node.run(RESTORE))
    ok(node.run(DISPATCHER))
    made, new = docs(node), {d["kind"]: d for d in yaml.safe_load_all(template(role))}
    cluster = made["ClusterConfiguration"]
    assert cluster["networking"] == {"podSubnet": "10.42.0.0/16", "serviceSubnet": "10.43.0.0/16",
                                     "dnsDomain": "home.example"}
    assert cluster["apiServer"]["certSANs"] == ["192.0.2.10", "api.example.com"]
    assert cluster["controlPlaneEndpoint"] == "192.0.2.234"
    assert cluster["clusterName"] == "attic"
    # everything else is the template's of this role, in v1beta4
    for key in ("networking", "apiServer", "controlPlaneEndpoint", "clusterName"):
        cluster.pop(key), new["ClusterConfiguration"].pop(key, None)
    assert made == new and "v1beta3" not in (node.root / CONFIG).read_text()
    assert (node.root / (CONFIG + ".v1beta3.bak")).read_text() == text.replace("\r\n", "\n")


def test_a_file_that_cannot_be_read_does_not_stop_the_restore(node):
    text = V1BETA3.replace("  podSubnet", "\tpodSubnet")
    back_up(node, "control", {"config/k8s-config.yaml": text})
    assert "cannot be read" in ok(node.run(RESTORE))
    ok(node.run(DISPATCHER))
    assert (node.root / CONFIG).read_text() == template("control")
    assert (node.root / (CONFIG + ".v1beta3.bak")).read_text() == text


def test_the_second_try_gives_the_node_the_backups_role(node):
    back_up(node, "bootstrap", {"config/k8s-config.yaml": own("bootstrap")})
    (path,) = (node.root / "var/opt/k4all/restore").iterdir()
    good = path.read_bytes()
    path.write_bytes(good[:-40])
    assert node.run(RESTORE).returncode == 1
    # The units of the role, the proxy and phase 2 require the restore
    # (test_no_node_goes_on_after_a_failed_restore): nothing of them is there.
    assert enabled(node) == [] and not (node.root / CONFIG).exists()
    path.write_bytes(good)
    ok(node.run(RESTORE))
    ok(node.run(DISPATCHER))
    assert "fck8s-operator-deploy.service" in enabled(node)
    assert (node.root / CONFIG).read_text() == own("bootstrap")


# --- what an earlier try left on the node ---------------------------------------
def boot(node):
    """The restore, and the kubelet's address after it, as in every boot."""
    proc = node.run(RESTORE)
    ok(node.run(os.path.join(BIN, "k4all-node-ip")))
    return proc


def network(node, tmp_path, monkeypatch, address):
    net = tmp_path / "net"
    net.mkdir(exist_ok=True)
    (net / "default").write_text("default via 198.51.100.1 dev eno1 proto dhcp\n")
    (net / "route-default").write_text("192.0.2.1 via 198.51.100.1 dev eno1 src %s uid 0\n" % address)
    (net / "addrs").write_text("2: eno1    inet %s/24 brd x scope global eno1\n" % address)
    monkeypatch.setenv("FAKE_NET", str(net))
    fake(node.bin, "ip", FAKE_IP)


@pytest.mark.parametrize("others", ["", "--v=4"])
@pytest.mark.parametrize("pinned", [True, False], ids=["address in the backup", "none in it"])
def test_the_kubelet_gets_the_address_of_the_backup(node, tmp_path, monkeypatch, pinned, others):
    sysconfig = node.root / "etc/sysconfig/kubelet"
    sysconfig.parent.mkdir()
    sysconfig.write_text('KUBELET_EXTRA_ARGS="%s"\n' % others)
    flags = "--node-ip=192.0.2.10 " if pinned else ""
    back_up(node, "worker", {"kubelet/kubeadm-flags.env": 'KUBELET_KUBEADM_ARGS="%s--x=y"\n' % flags})
    (path,) = (node.root / "var/opt/k4all/restore").iterdir()
    good = path.read_bytes()
    path.write_bytes(good[:-40])
    network(node, tmp_path, monkeypatch, "198.51.100.50")
    assert boot(node).returncode == 1
    assert "--node-ip=198.51.100.50" in sysconfig.read_text()
    path.write_bytes(good)
    network(node, tmp_path, monkeypatch, "192.0.2.10")      # the backup's connections
    ok(boot(node))
    assert "198.51.100.50" not in sysconfig.read_text() and others in sysconfig.read_text()
    assert ("--node-ip=192.0.2.10" in sysconfig.read_text()) != pinned, "in one of the two files"


def test_an_address_that_the_admin_set_stays(node):
    sysconfig = node.root / "etc/sysconfig/kubelet"
    sysconfig.parent.mkdir()
    sysconfig.write_text('KUBELET_EXTRA_ARGS="--node-ip=192.0.2.77"\n')
    (node.root / "var/lib/k4all").mkdir()
    (node.root / "var/lib/k4all/kubelet-node-ip").write_text("198.51.100.50\n")
    back_up(node, "worker")
    ok(node.run(RESTORE))
    assert "--node-ip=192.0.2.77" in sysconfig.read_text()


def stop_halfway(node):
    """A restore that stops after its first writes. Returns what stops it and
    the archive."""
    connections = node.root / "etc/NetworkManager"
    connections.write_text("a file, not a directory\n")
    back_up(node, "worker", {"network/nm-connections/x": "x"})
    (path,) = (node.root / "var/opt/k4all/restore").iterdir()
    assert node.run(RESTORE).returncode != 0
    return connections, path


@pytest.mark.parametrize("mark", ["k8s-setup-init.done", "auto-join.done"])
def test_a_node_that_is_set_up_goes_on_when_the_archive_is_gone(node, mark):
    # Set up by a release before v2.8.0 although its restore failed.
    (node.root / "opt/k4all").mkdir(exist_ok=True)
    (node.root / "opt/k4all" / mark).write_text("")
    _, path = stop_halfway(node)
    assert "To keep the node as it is: touch /opt/k4all/restore.done" in node.stopped()
    path.unlink()
    ok(node.run(RESTORE))
    assert node.stopped() is None and (node.root / "opt/k4all/restore.done").exists()
    assert not (node.root / "opt/k4all/restore-started").exists()


def test_a_refused_backup_after_a_part_of_another_one(node):
    _, path = stop_halfway(node)
    path.unlink()
    node.backup({"config/k4all-config.json": '{"cluster": {"ha": {"type": "keepalived"}}}'},
                node_type="worker")
    assert node.run(RESTORE).returncode == 1
    said = node.stopped()
    assert "has ha.type keepalived" in said and "install the node again" in said
    assert "Nothing was restored" not in said and "and reboot" not in said


def test_a_node_with_a_part_of_a_backup_never_becomes_a_new_one(node):
    connections, path = stop_halfway(node)
    good = path.read_bytes()
    assert "A part of the backup is already on this node" in node.stopped()
    # a second try that does not even begin
    path.write_bytes(good[:-40])
    assert node.run(RESTORE).returncode == 1
    said = node.stopped()
    assert "A part of the backup is already on this node" in said and "Nothing was restored" not in said
    # the archive is gone
    path.unlink()
    assert node.run(RESTORE).returncode == 1
    said = node.stopped()
    assert "is not finished" in said and "Put the backup into /var/opt/k4all/restore" in said
    assert not (node.root / "opt/k4all/restore.done").exists()
    path.write_bytes(good)
    connections.unlink()
    ok(node.run(RESTORE))
    assert node.stopped() is None and (node.root / "opt/k4all/restore.done").exists()
    assert not (node.root / "opt/k4all/restore-started").exists()


def test_later_boots_leave_the_file_alone(node):
    node.backup({"config/k8s-config.yaml": own("control")}, node_type="control")
    ok(node.run(RESTORE))
    ok(node.run(DISPATCHER))
    with open(node.root / CONFIG, "a", encoding="utf-8") as fh:
        fh.write("# edited\n")
    (node.root / "var/opt/k4all/role-dispatcher.overrides.sha256").write_text("an older image\n")
    ok(node.run(RESTORE))
    assert "refreshing scripts" in ok(node.run(DISPATCHER))
    assert (node.root / CONFIG).read_text() == own("control") + "# edited\n"


def test_what_an_older_image_left_of_its_automatic_join_goes(node):
    """k4all-join.service took the place of fck8s-auto-join.service (#555)."""
    ok(node.run(DISPATCHER))
    script = node.root / "var/opt/k4all/bin/auto-join.sh"
    wants = node.root / "etc/systemd/system/multi-user.target.wants"
    wants.mkdir(parents=True, exist_ok=True)
    script.write_text("old")
    os.symlink("/etc/systemd/system/fck8s-auto-join.service", wants / "fck8s-auto-join.service")
    os.symlink("/etc/systemd/system/k4all-join.service", wants / "k4all-join.service")
    (node.root / "var/opt/k4all/role-dispatcher.overrides.sha256").write_text("an older image\n")
    ok(node.run(DISPATCHER))
    assert not script.exists() and os.listdir(wants) == ["k4all-join.service"]
    assert (script.parent / "join_cluster.sh").exists()


# --- the network of the backup (#493) -------------------------------------------
PROFILE = {"network/nm-connections/ovs-bridge-if.nmconnection": "[connection]\nid=ovs-bridge-if\n"}
PROFILES = "etc/NetworkManager/system-connections"


def test_a_restore_before_networkmanager_does_not_reboot(node):
    back_up(node, "bootstrap", PROFILE)
    ok(node.run(RESTORE))
    assert (node.root / PROFILES / "ovs-bridge-if.nmconnection").exists()
    assert "systemctl reboot" not in node.ran()


@pytest.mark.parametrize("files", [PROFILE, {}], ids=["with a network", "without one"])
@pytest.mark.parametrize("role", ROLES)
def test_a_restore_after_networkmanager_started_reboots_once(node, role, files):
    # The first try of this boot failed. The steps that require the restore do
    # not come again in this boot, and NetworkManager has not the profiles.
    networkmanager(node, runs=True)
    back_up(node, role, files)
    node.run(RESTORE)       # on a real node the reboot ends it
    assert [c for c in node.ran() if c.startswith(("systemctl reboot", "sleep"))] \
        == ["systemctl reboot", "sleep 600"], "the units after it wait for the reboot"
    assert (node.root / "opt/k4all/restore.done").exists()
    assert not list((node.root / "tmp").glob("k4all-restore.*"))
    node.calls.unlink()
    ok(node.run(RESTORE))
    assert not node.calls.exists(), "the next boot restores nothing and reboots no more"


def test_a_backup_that_is_taken_away_waits_for_the_next_boot(node):
    # kubelet starts the restore every few seconds: between the `rm` of a cut
    # backup and the copy of a good one the node must not become a new install.
    back_up(node, "worker", PROFILE)
    (path,) = (node.root / "var/opt/k4all/restore").iterdir()
    good = path.read_bytes()
    path.write_bytes(good[:len(good) // 2])
    assert node.run(RESTORE).returncode != 0
    networkmanager(node, runs=True)
    path.unlink()
    assert node.run(RESTORE).returncode == 1
    assert "put a good copy into /var/opt/k4all/restore" in node.stopped()
    assert not (node.root / "opt/k4all/restore.done").exists()
    path.write_bytes(good)
    assert "systemctl reboot" not in node.ran()
    node.run(RESTORE)
    assert "systemctl reboot" in node.ran() and (node.root / "opt/k4all/restore.done").exists()


def test_without_the_backup_the_next_boot_is_a_new_install(node):
    networkmanager(node, runs=True)
    assert node.run(RESTORE).returncode == 1
    networkmanager(node, runs=False)
    ok(node.run(RESTORE))
    assert (node.root / "opt/k4all/restore.done").exists() and node.stopped() is None


@pytest.mark.parametrize("mark", ["k8s-setup-init.done", "auto-join.done"])
def test_a_running_member_of_a_cluster_is_never_restored(node, mark):
    (node.root / "opt/k4all").mkdir(exist_ok=True)
    (node.root / "opt/k4all" / mark).touch()
    networkmanager(node, runs=True)
    back_up(node, "bootstrap", PROFILE)
    before = node.files()
    assert node.run(RESTORE).returncode == 1
    assert "this node runs in a cluster already" in node.stopped()
    assert "To keep the node as it is: touch /opt/k4all/restore.done" in node.stopped()
    assert node.files() == before and "systemctl reboot" not in node.ran()


def test_a_running_member_of_a_cluster_keeps_the_reason_of_the_boot(node):
    (node.root / "opt/k4all").mkdir(exist_ok=True)
    (node.root / "opt/k4all/k8s-setup-init.done").touch()
    _, path = stop_halfway(node)
    said = node.stopped()
    networkmanager(node, runs=True)
    assert node.run(RESTORE).returncode == 1
    assert node.stopped() == said and "runs in a cluster already" not in said
    # without the archive it goes on, whenever the try is
    path.unlink()
    ok(node.run(RESTORE))
    assert node.stopped() is None and (node.root / "opt/k4all/restore.done").exists()


@pytest.mark.parametrize("reboots", [True, False], ids=["never comes", "does not start"])
def test_a_reboot_that_does_not_come_is_said(node, reboots):
    networkmanager(node, runs=True, reboots=reboots)
    back_up(node, "worker", PROFILE)
    assert node.run(RESTORE).returncode == 1
    assert "The backup is restored" in node.stopped() and "\nReboot it" in node.stopped()
    assert [c for c in node.ran() if c.startswith("sleep")] == (["sleep 600"] if reboots else [])
    assert (node.root / "opt/k4all/restore.done").exists()


def test_a_restore_that_stops_halfway_leaves_readable_profiles(node):
    # No etcdutl, and a podman that fails. The profiles are copied by then, from
    # a folder in /tmp: with its label NetworkManager may not read them.
    node.backup({"etcd/snapshot.db": "x", **PROFILE}, node_type="bootstrap")
    fake(node.bin, "podman", '[ "$1" != run ]')
    assert node.run(RESTORE).returncode != 0
    assert (node.root / PROFILES / "ovs-bridge-if.nmconnection").exists()
    assert [c for c in node.ran() if c.startswith("restorecon -RF") and PROFILES in c]


def test_the_docs_name_what_the_scripts_write():
    with open(os.path.join(REPO, "docs", "upgrade-reinstall.md"), encoding="utf-8") as fh:
        text = fh.read().split("## A restore that fails", 1)[1].split("\n## ", 1)[0]
    with open(RESTORE, encoding="utf-8") as fh:
        script = fh.read()
    assert ".v1beta3.bak" in text and ".v1beta3.bak" in script
    assert "for dir in \"$RESTORE_DIR\" /var/opt/k4all/backups; do" in script
