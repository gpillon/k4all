# =============================================================================
# A kickstart sets at install the ClusterConfig fields k4all-operator v0.7.0
# adds (k4all v2.7.2, gpillon/k4all#136), checked as the CRD checks them:
# Rook's named OSD devices (#120), its CSI build (#121), its monitoring and
# CephFS (#122), NFS StorageClasses and the default class
# (k4all-operator#63), Hangar's guest bridge (k4all-operator#66), the
# remediation modes of the drains (k4all-operator#57); and the Cilium
# options the installer's own spoke writes. A kickstart that sets none of
# them gives the ClusterConfig of v2.7.1.
# =============================================================================

import copy
import json
import os
import shutil
import tempfile
from unittest.mock import MagicMock, patch

import pytest
from pykickstart.errors import KickstartParseError

try:
    import yaml
except ImportError:
    yaml = None


NEW_IN_V272 = {
    "networking": {
        "cni": {
            "type": "cilium",
            "cilium": {"additionalDevices": ["eth1"], "gatewayAPI": True,
                       "hubble": True, "l2announcements": True},
        },
    },
    "features": {
        "virt": {"enabled": True, "hangar": {"guestBridge": False}},
        "rook": {
            "enabled": True,
            "storage": {"nodes": [
                {"name": "node-a", "devices": [{"name": "/dev/vg_data/ceph0"}]},
                {"name": "node-b", "devices": [
                    {"name": "/dev/disk/by-id/nvme-Example_SSD_1234"},
                    {"name": "/dev/disk/by-path/pci-0000:00:1f.2-ata-1"},
                ]},
            ]},
            "csi": {"imageVariant": "OlderCPUs"},
            "monitoring": {"enabled": True, "labels": {"release": "kube-prometheus-stack"}},
            "filesystem": {"enabled": False},
        },
        "nfs": {
            "enabled": True,
            "classes": [
                {
                    "name": "nfs-fast",
                    "server": "nfs.example.com",
                    "share": "/exports/k8s",
                    "nfsVersion": "4.2",
                    "mountOptions": ["nconnect=4", "noatime"],
                    "subDir": "${pvc.metadata.namespace}/${pvc.metadata.name}",
                    "reclaimPolicy": "Retain",
                    "onDelete": "archive",
                    "mountPermissions": "0775",
                    "defaultForVMs": True,
                    "cloneStrategy": "copy",
                },
                {"name": "nfs-backup", "server": "192.0.2.10", "share": "/backup"},
            ],
        },
    },
    "upgrades": {"remediations": {"pdb-scale-up": "auto", "cnpg-switchover": "off"}},
    "storage": {"defaultClass": "nfs-fast"},
}


def finalize(body, role="bootstrap"):
    from com_k4all_installer.service.kickstart import K4AllData
    data = K4AllData()
    data.handle_header([f"--role={role}"])
    if body is not None:
        data.handle_line(json.dumps(body) + "\n")
    data.finalize()
    return data


def with_field(path, value):
    """NEW_IN_V272 with the field at path (dotted, [i] for a list item) set
    to value; None removes it."""
    body = copy.deepcopy(NEW_IN_V272)
    node = body
    keys = path.replace("[", ".[").split(".")
    for key in keys[:-1]:
        node = node[int(key[1:-1])] if key.startswith("[") else node.setdefault(key, {})
    last = int(keys[-1][1:-1]) if keys[-1].startswith("[") else keys[-1]
    if value is None:
        del node[last]
    else:
        node[last] = value
    return body


def test_every_v272_field_is_accepted():
    cfg = finalize(NEW_IN_V272).cluster_config
    assert cfg["networking"]["cni"] == NEW_IN_V272["networking"]["cni"]
    assert cfg["features"]["virt"]["hangar"] == {"guestBridge": False}
    assert cfg["features"]["rook"] == NEW_IN_V272["features"]["rook"]
    assert cfg["features"]["nfs"] == NEW_IN_V272["features"]["nfs"]
    assert cfg["upgrades"] == NEW_IN_V272["upgrades"]
    assert cfg["storage"] == NEW_IN_V272["storage"]


@pytest.mark.parametrize("path, value", [
    ("features.rook.storage", {"deviceFilter": "^sdb$"}),              # v2.7.0's way, alone
    ("features.rook.storage.nodes[0].devices", [{"name": "/dev/sdb"}] * 1),
    ("features.rook.storage.nodes[0].devices", [{"name": f"/dev/sd{chr(97 + i)}"} for i in range(26)]
     + [{"name": f"/dev/nvme{i}n1"} for i in range(6)]),              # 32 devices
    ("features.rook.storage.nodes", [{"name": f"node-{i}", "devices": [{"name": "/dev/sdb"}]}
                                     for i in range(64)]),
    ("features.rook.csi.imageVariant", "Auto"),
    ("features.rook.csi.imageVariant", "Standard"),
    ("features.rook.monitoring.labels", {f"k{i}": "v" for i in range(8)}),
    ("features.rook.monitoring.labels", {"app.kubernetes.io/part-of": "monitoring"}),
    ("features.rook.filesystem.enabled", "true"),                     # legacy string boolean
    ("features.nfs.classes[0].nfsVersion", "4.0"),
    ("features.nfs.classes[0].subDir", "${pv.metadata.name}"),
    ("features.nfs.classes[0].cloneStrategy", ""),
    ("features.nfs.classes[0].mountPermissions", "0"),
    ("features.nfs.classes[0].mountOptions", ["sec=sys"]),
    ("features.nfs.enabled", False),
    ("storage.defaultClass", ""),
    ("storage.defaultClass", "topolvm-provisioner"),
    ("storage.defaultClass", "ceph-rbd"),
    ("storage.defaultClass", "nfs-backup"),
    ("upgrades.remediations", {"pdb-scale-up": "ask"}),
    ("upgrades.remediations", {}),
])
def test_valid_values_are_accepted(path, value):
    finalize(with_field(path, value))


@pytest.mark.parametrize("path, value, message", [
    # features.rook.storage (#120)
    ("features.rook.storage.deviceFilter", "^sdb$", "deviceFilter and nodes are exclusive"),
    ("features.rook.storage.deviceFilter", "", "deviceFilter and nodes are exclusive"),
    ("features.rook.storage.nodes[0].devices[0].name", "sdb",
     "Invalid ClusterConfig features.rook.storage.nodes[0].devices[0].name: sdb (it must match"),
    ("features.rook.storage.nodes[0].devices[0].name", "/dev/my disk", "devices[0].name: /dev/my disk"),
    ("features.rook.storage.nodes[0].devices[0].name", "/dev/sdb\n", "(it must match"),
    ("features.rook.storage.nodes[0].devices[0].name", "/dev/", "(it must match"),
    ("features.rook.storage.nodes[0].devices", [], "nodes[0].devices: at least 1 entry (0)"),
    ("features.rook.storage.nodes[0].devices", None,
     "ClusterConfig field features.rook.storage.nodes[0].devices is required"),
    ("features.rook.storage.nodes[1].name", None, "features.rook.storage.nodes[1].name is required"),
    ("features.rook.storage.nodes[0].devices", [{"name": "/dev/sdb"}] * 33,
     "nodes[0].devices: at most 32 entries (33)"),
    ("features.rook.storage.nodes", [{"name": f"node-{i}", "devices": [{"name": "/dev/sdb"}]}
                                     for i in range(65)], "storage.nodes: at most 64 entries (65)"),
    ("features.rook.storage.nodes[1].name", "node-a", "features.rook.storage.nodes lists node-a twice"),
    ("features.rook.storage.nodes[0].devices[0]", {"name": "/dev/sdb", "deviceClass": "ssd"},
     "Unknown ClusterConfig field(s) below features.rook.storage.nodes[0].devices[0]: deviceClass"),
    ("features.rook.storage.nodes[0]", "node-a", "features.rook.storage.nodes[0] must be a mapping"),
    ("features.rook.storage.nodes", {"name": "node-a"}, "features.rook.storage.nodes must be a list"),
    # features.rook.csi, monitoring, filesystem (#121, #122)
    ("features.rook.csi.imageVariant", "Rocky9",
     "Invalid ClusterConfig features.rook.csi.imageVariant: Rocky9 (one of Auto, Standard, OlderCPUs)"),
    ("features.rook.csi.imageVariant", "", "imageVariant: \"\" (one of"),
    ("features.rook.monitoring.labels", {f"k{i}": "v" for i in range(9)},
     "features.rook.monitoring.labels: at most 8 entries (9)"),
    ("features.rook.monitoring.labels", {"enabled": True},
     "features.rook.monitoring.labels.enabled must be a string (YAML reads"),
    ("features.rook.monitoring.enabled", "on", "features.rook.monitoring.enabled must be a boolean"),
    ("features.rook.filesystem.enabled", 1, "features.rook.filesystem.enabled must be a boolean"),
    ("features.rook.filesystem.pool", "cephfs-data",
     "Unknown ClusterConfig field(s) below features.rook.filesystem: pool"),
    # features.nfs, storage.defaultClass (k4all-operator#63)
    ("features.nfs.classes[0].mountOptions", ["nfsvers=4.1"], "nfsvers= and vers= are set by nfsVersion: nfsvers=4.1"),
    ("features.nfs.classes[0].mountOptions", ["noatime", "vers=3"], "nfsvers= and vers= are set by nfsVersion: vers=3"),
    ("features.nfs.classes[0].mountOptions", ["sec=krb5p"], "Kerberos (sec=krb5, krb5i, krb5p) is not supported"),
    ("features.nfs.classes[0].mountOptions", ["context=system_u:object_r:nfs_t:s0"], "context= is not supported"),
    ("features.nfs.classes[0].mountOptions", ["hard,intr"], "one mount option per item: no comma: hard,intr"),
    ("features.nfs.classes[0].mountOptions", [""], "features.nfs.classes[0].mountOptions[0] cannot be empty"),
    ("features.nfs.classes[0].mountOptions", ["o"] * 33, "mountOptions: at most 32 entries (33)"),
    ("features.nfs.classes[0].mountOptions", "noatime", "mountOptions must be a list"),
    ("features.nfs.classes[0].nfsVersion", "3", "nfsVersion: 3 (one of 4.1, 4.2, 4.0)"),
    ("features.nfs.classes[0].nfsVersion", 4.1, "nfsVersion must be a string (unquoted, it is a number"),
    ("features.nfs.classes[0].name", "ceph-cephfs", "are k4all's other classes: ceph-cephfs"),
    ("features.nfs.classes[0].name", "NFS_fast", "classes[0].name: NFS_fast (it must match"),
    ("features.nfs.classes[0].name", "n" * 64, "classes[0].name: at most 63 characters (64)"),
    ("features.nfs.classes[0].name", "", "features.nfs.classes[0].name cannot be empty"),
    ("features.nfs.classes[1].name", "nfs-fast", "features.nfs.classes lists nfs-fast twice"),
    ("features.nfs.classes[1].server", None, "features.nfs.classes[1].server is required"),
    ("features.nfs.classes[1].share", None, "features.nfs.classes[1].share is required"),
    ("features.nfs.classes[0].server", "nfs server", "classes[0].server: nfs server (it must match"),
    ("features.nfs.classes[0].server", "", "features.nfs.classes[0].server cannot be empty"),
    ("features.nfs.classes[0].share", "exports/k8s", "classes[0].share: exports/k8s (it must match ^/)"),
    ("features.nfs.classes[0].share", "/" + "s" * 1024, "classes[0].share: at most 1024 characters"),
    ("features.nfs.classes[0].subDir", "${pvc.metadata.name}", "subDir must hold ${pv.metadata.name}"),
    ("features.nfs.classes[0].subDir", "${pv.metadata.name}-${pv.metadata.uid}", "subDir knows only"),
    ("features.nfs.classes[0].subDir", "", "subDir must hold ${pv.metadata.name}"),
    ("features.nfs.classes[0].reclaimPolicy", "Recycle", "reclaimPolicy: Recycle (one of Delete, Retain)"),
    ("features.nfs.classes[0].onDelete", "keep", "onDelete: keep (one of delete, retain, archive)"),
    ("features.nfs.classes[0].mountPermissions", "0778", "mountPermissions: 0778 (it must match"),
    ("features.nfs.classes[0].mountPermissions", "07755", "mountPermissions: 07755 (it must match"),
    ("features.nfs.classes[0].mountPermissions", 493, "mountPermissions must be a string (unquoted, it is a number"),
    ("features.nfs.classes[0].cloneStrategy", "snapshot", "cloneStrategy: snapshot (one of \"\", copy, csi-clone)"),
    ("features.nfs.classes[0].defaultForVMs", "yes", "defaultForVMs must be a boolean"),
    ("features.nfs.classes[1].defaultForVMs", True,
     "at most one class can be defaultForVMs: nfs-fast, nfs-backup"),
    ("features.nfs.classes[1].secret", "nfs-creds",
     "Unknown ClusterConfig field(s) below features.nfs.classes[1]: secret"),
    ("features.nfs.classes", [{"name": f"nfs-{i}", "server": "s", "share": "/"} for i in range(33)],
     "features.nfs.classes: at most 32 entries (33)"),
    ("storage.defaultClass", "ceph-cephfs",
     "storage.defaultClass is topolvm-provisioner, ceph-rbd or the name of a features.nfs.classes entry"),
    ("storage.defaultClass", "nfs-gone", "Invalid ClusterConfig storage.defaultClass: nfs-gone"),
    ("storage.defaultClass", "n" * 64, "storage.defaultClass: at most 63 characters (64)"),
    ("storage.vg_data", {"disk": "auto"}, "Unknown ClusterConfig field(s) below storage: vg_data"),
    # features.virt.hangar (k4all-operator#66)
    ("features.virt.hangar.guestBridge", "maybe", "features.virt.hangar.guestBridge must be a boolean"),
    # upgrades (k4all-operator#57)
    ("upgrades.remediations", {"pdb-scale-up": "always"},
     "Invalid ClusterConfig upgrades.remediations.pdb-scale-up: always (one of auto, ask, off)"),
    ("upgrades.remediations", {"cnpg-switchover": False},
     "upgrades.remediations.cnpg-switchover must be a string (YAML reads an unquoted on, off"),
    ("upgrades.remediations", ["pdb-scale-up"], "upgrades.remediations must be a mapping"),
    ("upgrades.drain", {}, "Unknown ClusterConfig field(s) below upgrades: drain"),
    # networking.cni.cilium (the spoke's Cilium options)
    ("networking.cni.cilium.hubble", "maybe", "networking.cni.cilium.hubble must be a boolean"),
    ("networking.cni.cilium.additionalDevices", "eth1", "additionalDevices must be a list"),
    # fields of the CRD a kickstart cannot set
    ("nodes", {"rollout": {"approvals": [{"remediation": "pdb-scale-up", "settingsHash": "0123456789abcdef",
                                          "target": {"kind": "PodDisruptionBudget", "name": "db"}}]}},
     "ClusterConfig field nodes.rollout.approvals cannot be set at install: approvals answer"),
    ("ingress.nginx", {"isDefault": True},
     "ClusterConfig field ingress.nginx cannot be set at install: deprecated since k4all v2.6.0"),
])
def test_a_value_the_crd_refuses_is_refused_at_install(path, value, message):
    with pytest.raises(KickstartParseError) as err:
        finalize(with_field(path, value))
    assert message in str(err.value)


@pytest.mark.skipif(yaml is None, reason="needs PyYAML")
def test_yaml_off_must_be_quoted():
    from com_k4all_installer.service.kickstart import K4AllData

    def body(mode):
        data = K4AllData()
        data.handle_header(["--role=bootstrap"])
        data.handle_line(f"upgrades:\n  remediations:\n    pdb-scale-up: {mode}\n")
        data.finalize()
        return data.cluster_config["upgrades"]

    assert body('"off"') == {"remediations": {"pdb-scale-up": "off"}}
    with pytest.raises(KickstartParseError, match="quote it"):
        body("off")


def _written_spec(data):
    from com_k4all_installer.service.installation import K4AllInstallationTask
    sysroot = tempfile.mkdtemp(prefix="k4all-test-sysroot-")
    try:
        task = K4AllInstallationTask(sysroot=sysroot, role="bootstrap",
                                     cluster_config=data.cluster_config,
                                     install_config=data.install_config)
        with patch("subprocess.run", return_value=MagicMock(returncode=1)):
            task.run()
        with open(os.path.join(sysroot, "etc", "k4all-config.yaml")) as fh:
            return fh.read()
    finally:
        shutil.rmtree(sysroot, ignore_errors=True)


@pytest.mark.skipif(yaml is None, reason="needs PyYAML")
@pytest.mark.parametrize("writer", ["pyyaml", "fallback"])
def test_the_kickstart_settings_land_in_the_clusterconfig(writer):
    # Strings stay strings ("off", "4.2", "0775"), with or without PyYAML
    # in the installer.
    data = finalize(NEW_IN_V272)
    if writer == "fallback":
        with patch("com_k4all_installer.service.installation.yaml", None):
            text = _written_spec(data)
    else:
        text = _written_spec(data)
    spec = yaml.safe_load(text)["spec"]
    assert spec == data.cluster_config
    assert spec["upgrades"]["remediations"]["cnpg-switchover"] == "off"
    assert spec["features"]["nfs"]["classes"][0]["nfsVersion"] == "4.2"
    assert spec["features"]["nfs"]["classes"][0]["mountPermissions"] == "0775"


def test_the_kickstart_text_carries_the_settings_back():
    from com_k4all_installer.service.kickstart import K4AllData
    data = finalize(NEW_IN_V272)
    text = str(data)
    body = text[text.index("\n", text.index("%addon")) + 1:text.index("%end")]
    again = K4AllData()
    again.handle_header(["--role=bootstrap"])
    again.handle_line(body)
    again.finalize()
    assert again.cluster_config == data.cluster_config


# What the installer of v2.7.1 wrote for `%addon com_k4all_installer
# --role=bootstrap` with no body.
V271_DEFAULT_CLUSTER_CONFIG = """\
apiVersion: k4all.magesgate.com/v1alpha1
kind: ClusterConfig
metadata:
  name: k4all-cluster-config
spec:
  networking:
    cni:
      type: calico
    firewalld:
      enabled: false
  features:
    virt:
      enabled: false
      emulation: auto
      metadata:
        enabled: true
        scope: Labelled
    rook:
      enabled: false
    argocd:
      enabled: false
    ovsCni:
      enabled: false
    ovsBridge:
      enabled: true
  nodes:
    kubelet:
      maxPods: 250
  cluster:
    apiEndPointUseHostName: false
    customApiEndPoint: ''
    podNetwork: 10.100.0.1/18
    serviceNetwork: 10.96.0.0/16
    ha:
      interface: auto
      type: none
      apiControlEndpoint: ''
      apiControlEndpointSubnetSize: ''
  ingress:
    traefik:
      dedicatedIP: ''
      isDefault: true
    cilium:
      dedicatedIP: ''
  proxy:
    httpProxy: ''
    httpsProxy: ''
    noProxy: ''
  componentOverrides: {}
"""


@pytest.mark.skipif(yaml is None, reason="needs PyYAML")
def test_a_kickstart_without_the_new_fields_gives_v271s_clusterconfig():
    assert _written_spec(finalize(None)) == V271_DEFAULT_CLUSTER_CONFIG
    from test_kickstart_v270 import FULL_V270
    cfg = finalize(FULL_V270).cluster_config
    for key in ("upgrades", "storage"):
        assert key not in cfg
    assert "nfs" not in cfg["features"]
    assert set(cfg["features"]["rook"]) == {"enabled", "storage", "smallCluster"}
    assert set(cfg["features"]["virt"]["hangar"]) == {"nodeAgent"}
    assert set(cfg["networking"]["cni"]) == {"type"}
