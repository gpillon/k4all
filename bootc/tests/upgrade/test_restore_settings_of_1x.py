# SPDX-License-Identifier: GPL-3.0-or-later
"""A backup of k4all 1.x brings back the node's settings (#452). A proxy that was
given for the new installation wins over the backup's, also over one of 2.x.

They are in the k4all-config.json of the backup, and the installer has written a
k4all-config.yaml for the new installation. k4all-restore.sh and
k4all-migrate-config.sh run one after the other, as at the first boot, on a node
made of temporary folders.
"""

import copy
import json
import os

import pytest
import yaml

from conftest import REPO
from test_no_keepalived import BIN, RESTORE, YQ, Node
from test_restore_role_config import V1BETA3
from test_restore_scripts import fake

MIGRATE = os.path.join(BIN, "k4all-migrate-config.sh")
DEFAULT = os.path.join(REPO, "bootc", "overlay", "etc", "k4all-config.yaml.default")

pytestmark = pytest.mark.skipif(
    YQ is None, reason="needs mikefarah yq v4 (K4ALL_TEST_YQ or PATH)")

# The file of a v1.8.2 node (data/default-cluster-config.json) with settings of
# its own. All its booleans are strings.
V18 = {
    "version": "1.8.0",
    "networking": {"cni": {"type": "cilium"}, "firewalld": {"enabled": "true"},
                   "iface": {"dev": "auto", "ipconfig": "dhcp"}},
    "disk": {"root": {"disk": "auto", "size_mib": "20%"}, "keep_lvm": "true"},
    "features": {"virt": {"enabled": "true", "emulation": "false"},
                 "argocd": {"enabled": "true"}, "gateway": {"enabled": "true"}},
    "cluster": {"apiEndPointUseHostName": "false", "customApiEndPoint": "",
                "ha": {"interface": "auto", "type": "kubevip",
                       "apiControlEndpoint": "192.0.2.200",
                       "apiControlEndpointSubnetSize": 24}},
    "proxy": {"http_proxy": "http://user:s3cret@proxy.example:3128", "https_proxy": "",
              "no_proxy": "10.0.0.0/8,.example"},
    "autoJoin": "a3ViZWFkbSBqb2lu",
}


TYPED = "http://installer:pa55@installer.example:3128"


def installer(proxy=""):
    """What the installer writes when nobody changes anything but a setting that
    k4all 1.x did not have, and the proxy."""
    with open(DEFAULT, encoding="utf-8") as fh:
        config = yaml.safe_load(fh)
    config["spec"]["proxy"]["httpProxy"] = proxy
    config["spec"]["ingress"]["traefik"]["dedicatedIP"] = "192.0.2.77"
    return config


@pytest.fixture
def node(tmp_path):
    made = Node(tmp_path)
    fake(made.bin, "etcdutl", 'mkdir -p "${4#--data-dir=}/member"')
    (made.root / "etc/node-type").write_text("bootstrap\n")
    (made.root / "etc/k4all-config.yaml").write_text(yaml.safe_dump(installer()))
    (made.root / "usr/local/share").mkdir(parents=True)
    with open(DEFAULT, encoding="utf-8") as fh:
        (made.root / "usr/local/share/k4all-config.yaml.default").write_text(fh.read())
    return made


def first_boot(node, files, node_type="bootstrap"):
    """The restore and the migration: their output and the settings after them."""
    if node_type == "bootstrap":
        files = {"etcd/snapshot.db": "x", **files}
    node.backup(files, node_type)
    out = ""
    for script in (RESTORE, MIGRATE):
        proc = node.run(script)
        out += proc.stdout + proc.stderr
        assert proc.returncode == 0, out
    assert node.stopped() is None
    assert (node.root / "opt/k4all/restore.done").exists()
    return out, settings(node)


def settings(node):
    return yaml.safe_load((node.root / "etc/k4all-config.yaml").read_text())["spec"]


def legacy(config):
    return {"config/k4all-config.json": json.dumps(config)}


def test_the_settings_of_the_backup_win(node):
    out, spec = first_boot(node, legacy(V18))
    assert spec["networking"] == {"cni": {"type": "cilium"}, "firewalld": {"enabled": True}}
    assert spec["features"]["virt"]["enabled"] is True
    assert spec["features"]["virt"]["emulation"] == "false", "a string, as the CRD has it"
    assert spec["features"]["argocd"] == {"enabled": True}
    assert spec["cluster"]["ha"] == {
        "interface": "auto", "type": "kubevip", "apiControlEndpoint": "192.0.2.200",
        "apiControlEndpointSubnetSize": "24"}
    assert spec["proxy"] == {"httpProxy": "http://user:s3cret@proxy.example:3128",
                             "httpsProxy": "", "noProxy": "10.0.0.0/8,.example"}
    assert "networking.cni.type: cilium (instead of calico)" in out
    assert "networking.firewalld.enabled: true (instead of false)" in out


def test_what_1x_did_not_have_is_of_the_new_installation(node):
    out, spec = first_boot(node, legacy(V18))
    expected = installer()["spec"]
    assert spec["nodes"] == expected["nodes"]
    assert spec["ingress"] == expected["ingress"]
    assert spec["features"]["rook"] == expected["features"]["rook"]
    assert spec["features"]["virt"]["metadata"] == expected["features"]["virt"]["metadata"]
    line = [x for x in out.splitlines() if x.startswith("From this installation")][0]
    assert "nodes.kubelet.maxPods" in line and "ingress.traefik.dedicatedIP" in line
    assert "proxy" not in line and "networking" not in line


def test_what_2x_does_not_know_is_named_and_left_out(node):
    out, _ = first_boot(node, legacy(V18))
    line = [x for x in out.splitlines() if x.startswith("Left out")][0]
    for name in ("networking.iface.dev", "disk.root.size_mib", "features.gateway.enabled",
                 "autoJoin"):
        assert name in line
    assert "proxy" not in line and "version" not in line
    assert "s3cret" not in out and V18["autoJoin"] not in out, "no secret in the log"


def test_a_value_that_2x_does_not_know_does_not_stop_the_restore(node):
    # The API server would refuse the whole ClusterConfig, and there is no
    # operator without it.
    config = copy.deepcopy(V18)
    config["cluster"]["apiEndPointUseHostName"] = "short"
    config["features"]["virt"]["emulation"] = "sometimes"
    out, spec = first_boot(node, legacy(config))
    assert spec["cluster"]["apiEndPointUseHostName"] is False
    assert spec["features"]["virt"]["emulation"] == "auto"
    assert "cluster.apiEndPointUseHostName is 'short', which k4all 2.x does not know" in out


def test_a_setting_that_the_backup_does_not_have_is_what_1x_did_without_it(node):
    # A node of 1.5 has no proxy section, and up to 1.6.0 "cluster" was "node".
    out, spec = first_boot(node, {"config/k4all-config.json": """\
// This file is used to configure the device.
{
  // comment
  "version": "1.5.5",
  "networking": {"cni": {"type": "calico"}},
  "node": {"useHostname": "true", "customHostname": "api.example",
           "ha": {"type": "none"}}
}
"""})
    assert spec["proxy"] == {"httpProxy": "", "httpsProxy": "", "noProxy": ""}
    assert spec["cluster"]["customApiEndPoint"] == "api.example"
    assert spec["cluster"]["apiEndPointUseHostName"] is True


def test_the_networks_are_the_ones_of_the_backups_kubeadm_configuration(node):
    _, spec = first_boot(node, {**legacy(V18), "config/k8s-config.yaml": V1BETA3})
    assert spec["cluster"]["podNetwork"] == "10.42.0.0/16"
    assert spec["cluster"]["serviceNetwork"] == "10.43.0.0/16"


@pytest.mark.parametrize("role", ["control", "worker"])
def test_a_node_that_joins_gets_no_cni(node, role):
    # 1.x wrote its default there, and the installer leaves it out (#63).
    config = installer()
    del config["spec"]["networking"]["cni"]
    (node.root / "etc/k4all-config.yaml").write_text(yaml.safe_dump(config))
    out, spec = first_boot(node, legacy(V18), role)
    assert spec["networking"] == {"firewalld": {"enabled": True}}
    assert "networking.cni.type" in out


def test_a_second_try_gives_the_same(node):
    node.backup(legacy(V18), "bootstrap")       # no etcd: it stops after the settings
    assert node.run(RESTORE).returncode == 1
    node.run(MIGRATE)       # it does not require the restore
    _, spec = first_boot(node, legacy(V18))
    fresh = installer()["spec"]
    assert spec["networking"]["cni"]["type"] == "cilium"
    assert spec["nodes"] == fresh["nodes"] and spec["ingress"] == fresh["ingress"]


def test_a_file_that_cannot_be_read_leaves_the_installers_settings_and_says_so(node):
    out, spec = first_boot(node, {"config/k4all-config.json": '{"networking": '})
    assert spec == installer()["spec"]
    assert "cannot be read: the settings are the ones chosen in the installer" in out


def test_with_a_backup_of_2x_its_yaml_wins_as_before(node):
    mine = installer()
    mine["spec"]["networking"]["firewalld"]["enabled"] = True
    _, spec = first_boot(node, {"config/k4all-config.yaml": yaml.safe_dump(mine),
                                **legacy(V18)})
    assert spec == mine["spec"]


# --- the proxy ---------------------------------------------------------------------
def backup_with(release, http="", https="", no=""):
    """The files of a backup of 1.x or 2.x with this proxy."""
    if release == "1.x":
        return legacy({**V18, "proxy": {"http_proxy": http, "https_proxy": https, "no_proxy": no}})
    config = installer()
    config["spec"]["proxy"] = {"httpProxy": http, "httpsProxy": https, "noProxy": no}
    return {"config/k4all-config.yaml": yaml.safe_dump(config)}


@pytest.mark.parametrize("release", ["1.x", "2.x"])
@pytest.mark.parametrize("typed,old,http", [
    (TYPED, "", TYPED),
    (TYPED, "http://old.example:3128", TYPED),
    ("", "http://old.example:3128", "http://old.example:3128"),
    ("", "", ""),
], ids=["only typed", "both", "only in the backup", "none"])
def test_a_proxy_that_was_typed_wins(node, release, typed, old, http):
    (node.root / "etc/k4all-config.yaml").write_text(yaml.safe_dump(installer(typed)))
    # noProxy was not typed: the networks of the cluster in it are the backup's
    out, spec = first_boot(node, backup_with(release, old, old, "10.0.0.0/8,.example"))
    assert spec["proxy"] == {"httpProxy": http, "httpsProxy": old, "noProxy": "10.0.0.0/8,.example"}
    assert ("proxy.httpProxy: the one given for this installation" in out) == bool(typed)
    assert "proxy.noProxy: the one given" not in out
    assert "pa55" not in out, "no secret in the log"
    assert "installer-config.yaml" not in os.listdir(node.root / "opt/k4all")


@pytest.mark.parametrize("release", ["1.x", "2.x"])
def test_the_proxy_of_an_earlier_try_was_not_typed(node, release):
    node.backup(backup_with(release, "http://first.example:3128"), "bootstrap")
    assert node.run(RESTORE).returncode == 1        # no etcd: it stops after the settings
    _, spec = first_boot(node, backup_with(release, "http://second.example:3128"))
    assert spec["proxy"]["httpProxy"] == "http://second.example:3128"


@pytest.mark.parametrize("release", ["1.x", "2.x"])
def test_a_typed_proxy_wins_at_the_second_try_too(node, release):
    (node.root / "etc/k4all-config.yaml").write_text(yaml.safe_dump(installer(TYPED)))
    node.backup(backup_with(release), "bootstrap")
    assert node.run(RESTORE).returncode == 1
    assert settings(node)["proxy"]["httpProxy"] == TYPED
    _, spec = first_boot(node, backup_with(release))
    assert spec["proxy"]["httpProxy"] == TYPED


def test_without_a_restore_the_yaml_wins_as_before(node):
    (node.root / "etc/k4all-config.json").write_text(json.dumps(V18))
    proc = node.run(MIGRATE)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert settings(node) == installer()["spec"]


@pytest.mark.parametrize("written,name,release", [
    ("1.8.0", "config/k4all-config.json", "1.8.0"),
    ("unknown", "config/k4all-config.json", "1.x"),     # up to k4all 1.3 its file has no version
    ("unknown", "config/k4all-config.yaml", "unknown"),     # as every backup of 2.x
])
def test_deploy_operator_is_told_that_the_cluster_is_of_1x(node, written, name, release):
    text = json.dumps(V18) if name.endswith(".json") else yaml.safe_dump(installer())
    first_boot(node, {name: text, "metadata/backup-info.json": json.dumps({
        "marker": "K4ALL_BACKUP_V2", "hostname": "old-1", "node_type": "bootstrap", "k4all_version": written})})
    assert (node.root / "opt/k4all/restored-from-version").read_text() == release + "\n"
