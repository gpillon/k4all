# SPDX-License-Identifier: GPL-3.0-or-later
"""A restored node keeps the kubeadm configuration of its backup (#432), and a
second try after a failed restore gives it the backup's role (#431).

k4all-restore.sh and k4all-role-dispatcher.sh run one after the other, as at the
first boot, on a node made of temporary folders.
"""

import os

import pytest
import yaml

from conftest import REPO
from test_no_keepalived import BIN, RESTORE, YQ, Node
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
    fake(made.bin, "systemctl", 'echo "systemctl $*" >> "%s"' % made.calls)
    (made.root / "etc/node-type").write_text("worker\n")        # chosen in the installer
    return made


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


def test_a_file_of_1x_is_converted_with_the_clusters_values(node):
    node.backup({"config/k8s-config.yaml": V1BETA3}, node_type="control")
    # the bootstrap node's template: the one with every field
    fake(node.bin, "etcdutl", 'mkdir -p "${4#--data-dir=}/member"')
    node.backup({"config/k8s-config.yaml": V1BETA3, "etcd/snapshot.db": "x"},
                node_type="bootstrap")
    ok(node.run(RESTORE))
    ok(node.run(DISPATCHER))
    made, new = docs(node), {d["kind"]: d for d in yaml.safe_load_all(template("bootstrap"))}
    assert {d["apiVersion"] for d in made.values()} == {
        "kubeadm.k8s.io/v1beta4", "kubelet.config.k8s.io/v1beta1"}
    cluster = made["ClusterConfiguration"]
    assert cluster["networking"] == {"podSubnet": "10.42.0.0/16", "serviceSubnet": "10.43.0.0/16"}
    assert cluster["apiServer"]["certSANs"] == ["192.0.2.10", "api.example.com"]
    assert cluster["controlPlaneEndpoint"] == "192.0.2.234"
    # everything else is the template's
    for key in ("networking", "apiServer", "controlPlaneEndpoint"):
        cluster.pop(key), new["ClusterConfiguration"].pop(key, None)
    assert made == new
    assert (node.root / (CONFIG + ".v1beta3.bak")).read_text() == V1BETA3


def test_the_second_try_gives_the_node_the_backups_role(node):
    fake(node.bin, "etcdutl", 'mkdir -p "${4#--data-dir=}/member"')
    node.backup({"config/k8s-config.yaml": own("bootstrap"), "etcd/snapshot.db": "x"},
                node_type="bootstrap")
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
    assert "fck8s-auto-join.service" not in enabled(node)
    assert (node.root / CONFIG).read_text() == own("bootstrap")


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


def test_the_docs_name_what_the_scripts_write():
    with open(os.path.join(REPO, "docs", "upgrades.md"), encoding="utf-8") as fh:
        text = fh.read().split("### A restore that fails", 1)[1].split("\n### ", 1)[0]
    with open(RESTORE, encoding="utf-8") as fh:
        script = fh.read()
    assert ".v1beta3.bak" in text and ".v1beta3.bak" in script
    assert "for dir in \"$RESTORE_DIR\" /var/opt/k4all/backups; do" in script
