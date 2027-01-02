# =============================================================================
# The kickstart's ClusterConfig against the ClusterConfig CRD of the
# k4all-operator k4all ships (tests/fixtures/, refreshed with each operator
# pin). The installer keeps its own copy of the CRD's shape and rules
# (constants.OPTIONAL_CLUSTER_CONFIG, cluster_config.FIELD_RULES and the CEL
# rules of cluster_config.check_crd_rules); these tests fail when the CRD
# has a field, a rule or a CEL rule the installer does not know, so that a
# kickstart setting a new field is not refused at install.
# =============================================================================

import copy
import json
import re
import sys
from pathlib import Path

import pytest
from pykickstart.errors import KickstartParseError

from com_k4all_installer.constants import (
    ANY_KEY, REFUSED_AT_INSTALL, cluster_config_schema,
)
from com_k4all_installer.cluster_config import FIELD_RULES

yaml = pytest.importorskip("yaml")


PROJECT_ROOT = Path(__file__).resolve().parents[2]
CRD_FILE = Path(__file__).parent / "fixtures" / "k4all.magesgate.com_clusterconfigs.yaml"
RELEASE_MANIFEST = PROJECT_ROOT / "bootc/overlay/usr/local/share/k4all-release.yaml"

sys.path.append(str(PROJECT_ROOT / "bootc/upgrade"))
from release_planner import rehearsal_pins  # noqa: E402 (from the path above)

# componentOverrides is written as the kickstart gives it (kickstart.py):
# its Helm values are free.
PASSED_THROUGH = ("componentOverrides",)

# The keyword rules of the CRD the installer checks (cluster_config.FIELD_RULES).
KEYWORDS = ("enum", "pattern", "minLength", "maxLength", "minItems", "maxItems",
            "maxProperties", "minimum", "maximum", "required")


def _crd_spec_schema():
    crd = yaml.safe_load(CRD_FILE.read_text())
    (version,) = [v for v in crd["spec"]["versions"] if v.get("storage")]
    return version["schema"]["openAPIV3Schema"]["properties"]["spec"]


def _join(path, key):
    return f"{path}.{key}" if path else key


def _outside(path, roots):
    return not any(path == root or path.startswith((root + ".", root + "["))
                   for root in roots)


def _walk_crd(schema, path=""):
    """(path, schema) of every field of the CRD's spec, the spec ("") first."""
    yield path, schema
    for key, sub in schema.get("properties", {}).items():
        yield from _walk_crd(sub, _join(path, key))
    if isinstance(schema.get("additionalProperties"), dict):
        yield from _walk_crd(schema["additionalProperties"], _join(path, ANY_KEY))
    if "items" in schema:
        yield from _walk_crd(schema["items"], path + "[]")


def _crd_walk_kept():
    skipped = (*PASSED_THROUGH, *REFUSED_AT_INSTALL)
    return [(path, schema) for path, schema in _walk_crd(_crd_spec_schema())
            if _outside(path, skipped)]


def _crd_leaf_types():
    return {path: schema["type"] for path, schema in _crd_walk_kept()
            if schema.get("type") not in ("object", "array")}


def _installer_leaf_types(value=None, path="", out=None):
    out = {} if out is None else out
    value = cluster_config_schema() if value is None else value
    if path in PASSED_THROUGH:
        return out
    if isinstance(value, dict):
        for key, sub in value.items():
            _installer_leaf_types(sub, _join(path, key), out)
    elif isinstance(value, list):
        _installer_leaf_types(value[0], path + "[]", out)
    else:
        out[path] = {bool: "boolean", int: "integer", str: "string"}[type(value)]
    return out


def test_the_crd_is_the_one_of_the_operator_k4all_ships():
    # The fixture is the CRD of the pinned k4all-operator, or of a newer one
    # (a release being made moves the fixture before the pin). The test build that
    # a rehearsal pins counts as the version that it tests, here and there.
    def version(tag):
        final = rehearsal_pins.final_version(PROJECT_ROOT, "k4all-operator", tag)
        return tuple(int(part) for part in final.lstrip("v").split("."))
    fixture = re.search(r"^# k4all-operator: (\S+)$", CRD_FILE.read_text(), re.M).group(1)
    pinned = yaml.safe_load(RELEASE_MANIFEST.read_text())[
        "spec"]["components"]["k4all-operator"]["version"]
    assert version(fixture) >= version(pinned), (
        f"k4all ships k4all-operator {pinned}, the installer is checked against the "
        f"ClusterConfig CRD of {fixture}: copy {pinned}'s into {CRD_FILE.name}")


def test_the_installer_accepts_every_field_of_the_crd():
    crd = _crd_leaf_types()
    installer = _installer_leaf_types()
    missing = sorted(set(crd) - set(installer))
    assert not missing, (
        "ClusterConfig fields a kickstart cannot set: add them to "
        "constants.OPTIONAL_CLUSTER_CONFIG (or, with the reason, to REFUSED_AT_INSTALL): "
        + ", ".join(missing))
    extra = sorted(set(installer) - set(crd))
    assert not extra, "fields the installer accepts that the CRD does not have: " + ", ".join(extra)
    assert installer == crd


def test_the_fields_refused_at_install_are_fields_of_the_crd():
    paths = {path for path, _ in _walk_crd(_crd_spec_schema())}
    # ingress.nginx is to leave the CRD in a later k4all-operator. With the
    # field there or gone, the installer says what to set instead.
    assert set(REFUSED_AT_INSTALL) - {"ingress.nginx"} <= paths


def _crd_rules():
    rules = {}
    for path, schema in _crd_walk_kept():
        found = {key: schema[key] for key in KEYWORDS if key in schema}
        if schema.get("type") == "integer" and "format" in schema:
            found["format"] = schema["format"]
        if schema.get("x-kubernetes-list-type") in ("set", "map"):
            found["listType"] = schema["x-kubernetes-list-type"]
        if "x-kubernetes-list-map-keys" in schema:
            found["listMapKeys"] = schema["x-kubernetes-list-map-keys"]
        if found:
            rules[path] = found
    # k4all has no keepalived from v2.8.0: the installer refuses it whether
    # the CRD still lists it (for the clusters that had it) or not.
    ha = rules["cluster.ha.type"]
    ha["enum"] = [value for value in ha["enum"] if value != "keepalived"]
    return rules


def _normalized(rules):
    out = {}
    for path, found in rules.items():
        found = dict(found)
        for key in ("enum", "required"):
            if key in found:
                found[key] = tuple(sorted(found[key]))
        if "listMapKeys" in found:
            found["listMapKeys"] = tuple(found["listMapKeys"])
        out[path] = found
    return out


def test_the_installer_checks_every_keyword_rule_of_the_crd():
    crd = _normalized(_crd_rules())
    installer = _normalized(FIELD_RULES)
    for path in sorted(set(crd) | set(installer)):
        assert installer.get(path) == crd.get(path), (
            f"cluster_config.FIELD_RULES[{path!r}] must be the CRD's {crd.get(path)}")


# A body the CRD accepts, and for each CEL rule of the CRD (by its message)
# a change to it that breaks the rule. Transition rules (oldSelf) compare an
# update with the object before it: an install has none.
VALID = {
    "features": {
        "virt": {"kubevirt": {"featureGates": ["Sidecar"]}},
        "rook": {"storage": {"nodes": [{"name": "node-a", "devices": [{"name": "/dev/sdb"}]}]}},
        "nfs": {"enabled": True, "classes": [
            {"name": "nfs-a", "server": "nfs.example.com", "share": "/a",
             "mountOptions": ["noatime"], "subDir": "${pv.metadata.name}", "defaultForVMs": True},
            {"name": "nfs-b", "server": "nfs.example.com", "share": "/b"},
        ]},
        "velero": {"enabled": True, "defaults": {"volumeMethod": "FileCopy", "backupTTL": "720h"}},
        "cloister": {"enabled": True, "bootServer": {"enabled": True}},
        "galleria": {"enabled": False},
    },
    "ingress": {"domain": "apps.example.com"},
    "networking": {"loadBalancer": {"announceFromControlPlane": True}},
    "storage": {"defaultClass": "nfs-a"},
    "nodes": {"kubelet": {"cpuManagerPolicy": "static", "reservedSystemCPUs": "0"},
              "hugepages": {"2Mi": 16}},
}

CEL_EXAMPLES = {
    "storage.defaultClass is topolvm-provisioner, ceph-rbd or the name of a "
    "features.nfs.classes entry": ("storage.defaultClass", "ceph-cephfs"),
    "at most one class can be defaultForVMs": ("features.nfs.classes[1].defaultForVMs", True),
    "one mount option per item: no comma": (
        "features.nfs.classes[0].mountOptions", ["noatime,nconnect=4"]),
    "nfsvers= and vers= are set by nfsVersion": (
        "features.nfs.classes[0].mountOptions", ["vers=3"]),
    "Kerberos (sec=krb5, krb5i, krb5p) is not supported": (
        "features.nfs.classes[0].mountOptions", ["sec=krb5i"]),
    "context= is not supported": (
        "features.nfs.classes[0].mountOptions", ["context=system_u:object_r:nfs_t:s0"]),
    "topolvm-provisioner, ceph-rbd and ceph-cephfs are k4all's other classes": (
        "features.nfs.classes[1].name", "topolvm-provisioner"),
    "subDir knows only ${pvc.metadata.namespace}, ${pvc.metadata.name} and "
    "${pv.metadata.name}": ("features.nfs.classes[0].subDir", "${pv.metadata.name}/${pv.uid}"),
    "subDir must hold ${pv.metadata.name}, or both ${pvc.metadata.namespace} and "
    "${pvc.metadata.name}: one folder per volume": (
        "features.nfs.classes[0].subDir", "${pvc.metadata.name}"),
    "deviceFilter and nodes are exclusive": ("features.rook.storage.deviceFilter", "^sdb$"),
    "a gate cannot be both on and off": (
        "features.virt.kubevirt.disabledFeatureGates", ["Sidecar"]),
    "HotplugVolumes turns DeclarativeHotplugVolumes off: set one": (
        "features.virt.kubevirt.featureGates", ["HotplugVolumes", "DeclarativeHotplugVolumes"]),
    "hugepages page sizes are 1Gi and 2Mi": ("nodes.hugepages", {"4Mi": 1}),
    "hugepage counts are 0 or more": ("nodes.hugepages", {"2Mi": -1}),
    "the static CPU manager needs reservedSystemCPUs": ("nodes.kubelet.reservedSystemCPUs", ""),
    "backupTTL is a duration of 1m or more, e.g. 720h": (
        "features.velero.defaults.backupTTL", "59s"),
    "volumeMethod SnapshotAndCopy and FileCopy need the node agent: set nodeAgent true, "
    "or volumeMethod Snapshot": ("features.velero.nodeAgent", False),
    "type the domain alone, in small letters, e.g. apps.example.com for the DNS record "
    "*.apps.example.com: no *. in front, no IP address, no https://, no port": (
        "ingress.domain", "*.apps.example.com"),
}


def _crd_cel_rules():
    return {(path, rule["message"]) for path, schema in _crd_walk_kept()
            for rule in schema.get("x-kubernetes-validations", [])
            if "oldSelf" not in rule["rule"]}


def test_every_cel_rule_of_the_crd_has_an_example():
    unknown = sorted(f"{path or 'spec'}: {message}" for path, message in _crd_cel_rules()
                     if message not in CEL_EXAMPLES)
    assert not unknown, (
        "CEL rules of the CRD the installer does not check yet: implement them in "
        "cluster_config.check_crd_rules and add an example here: " + "; ".join(unknown))
    gone = set(CEL_EXAMPLES) - {message for _, message in _crd_cel_rules()}
    assert not gone, f"examples of rules the CRD no longer has: {sorted(gone)}"


def _set(body, path, value):
    node = body
    parts = re.findall(r"[^.\[\]]+|\[\d+\]", path)
    for part, last in zip(parts, parts[1:] + [None]):
        key = int(part[1:-1]) if part.startswith("[") else part
        if last is None:
            node[key] = value
        else:
            node = node[key] if isinstance(node, list) or key in node else node.setdefault(key, {})


def _finalize(body):
    from com_k4all_installer.service.kickstart import K4AllData
    data = K4AllData()
    data.handle_header(["--role=bootstrap"])
    data.handle_line(json.dumps(body) + "\n")
    data.finalize()
    return data


def test_the_valid_body_is_accepted():
    _finalize(VALID)


@pytest.mark.parametrize("domain", ["192.168.1.2", "https://apps.example.com", "Apps.example.com",
                                    "apps.example.com:443", "apps.example.com\n", "apps..example.com"])
def test_an_ingress_domain_is_a_name_alone(domain):
    body = copy.deepcopy(VALID)
    body["ingress"]["domain"] = domain
    with pytest.raises(KickstartParseError) as err:
        _finalize(body)
    assert "type the domain alone" in str(err.value)


def test_an_ingress_domain_may_be_empty():
    body = copy.deepcopy(VALID)
    body["ingress"]["domain"] = ""
    _finalize(body)


@pytest.mark.parametrize("message", sorted(CEL_EXAMPLES))
def test_the_installer_refuses_what_a_cel_rule_refuses(message):
    path, value = CEL_EXAMPLES[message]
    body = copy.deepcopy(VALID)
    _set(body, path, value)
    with pytest.raises(KickstartParseError) as err:
        _finalize(body)
    assert message in str(err.value)
