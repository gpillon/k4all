# K4All Anaconda Addon - ClusterConfig checks
# Copyright (C) 2024 K4All Project
# SPDX-License-Identifier: GPL-2.0-or-later

"""The rules of the ClusterConfig CRD a kickstart's ClusterConfig must meet.

The node applies /etc/k4all-config.yaml at first boot; a value the CRD
refuses then would leave the cluster without its operator. The installer
refuses it instead, naming the field. The field types are checked first
(K4AllData._normalize_and_validate_cluster_config): here only the bounds,
enums and cross-field rules (the CRD's x-kubernetes-validations).
"""

import re

from com_k4all_installer.constants import (
    ANY_KEY, VALID_CNI_TYPES, VALID_HA_TYPES, VALID_EMULATION_VALUES,
    VALID_ROOK_SMALL_CLUSTER, VALID_ROOK_CSI_IMAGE_VARIANTS,
    VALID_METADATA_SCOPES, VALID_NFS_VERSIONS, VALID_NFS_RECLAIM_POLICIES,
    VALID_NFS_ON_DELETE, VALID_NFS_CLONE_STRATEGIES, VALID_REMEDIATION_MODES,
    VALID_VELERO_VOLUME_METHODS,
    VALID_CPU_MANAGER_POLICIES, VALID_TOPOLOGY_MANAGER_POLICIES,
    VALID_TOPOLOGY_MANAGER_SCOPES, HUGEPAGE_SIZES, MAX_PODS_RANGE,
    MAX_FEATURE_GATES, MIN_TOKEN_EXPIRATION_SECONDS, cluster_config_schema,
)

# The CRD's keyword rules (its OpenAPI schema) on the fields a kickstart
# sets, by field path: "" is the spec, "[]" each item of a list, "*" each
# value of a map. listType set: no item twice; map: no two items with the
# same listMapKeys. tests/test_clusterconfig_crd.py compares the table with
# the CRD, so a rule the operator adds or changes fails there first.
FIELD_RULES = {
    "": {"required": ("cluster", "features", "networking")},
    "networking": {"required": ("cni",)},
    "networking.cni": {"required": ("type",)},
    "networking.cni.type": {"enum": VALID_CNI_TYPES},
    "cluster.ha.type": {"enum": VALID_HA_TYPES},
    "features.virt.emulation": {"enum": VALID_EMULATION_VALUES},
    "features.virt.kubevirt.featureGates": {
        "listType": "set", "maxItems": MAX_FEATURE_GATES},
    "features.virt.kubevirt.disabledFeatureGates": {
        "listType": "set", "maxItems": MAX_FEATURE_GATES},
    "features.virt.metadata.scope": {"enum": VALID_METADATA_SCOPES},
    "features.virt.metadata.tokens.audiences": {"listType": "set"},
    "features.virt.metadata.tokens.expirationSeconds": {
        "minimum": MIN_TOKEN_EXPIRATION_SECONDS, "format": "int64"},
    "features.rook.smallCluster": {"enum": VALID_ROOK_SMALL_CLUSTER},
    "features.rook.storage.nodes": {
        "listType": "map", "listMapKeys": ("name",), "maxItems": 64},
    "features.rook.storage.nodes[]": {"required": ("devices", "name")},
    "features.rook.storage.nodes[].devices": {"minItems": 1, "maxItems": 32},
    "features.rook.storage.nodes[].devices[]": {"required": ("name",)},
    "features.rook.storage.nodes[].devices[].name": {
        "pattern": r"^/dev/[A-Za-z0-9._/:+-]+$"},
    "features.rook.csi.imageVariant": {"enum": VALID_ROOK_CSI_IMAGE_VARIANTS},
    "features.rook.monitoring.labels": {"maxProperties": 8},
    "features.nfs.classes": {
        "listType": "map", "listMapKeys": ("name",), "maxItems": 32},
    "features.nfs.classes[]": {"required": ("name", "server", "share")},
    "features.nfs.classes[].name": {
        "minLength": 1, "maxLength": 63,
        "pattern": r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$"},
    "features.nfs.classes[].server": {
        "minLength": 1, "maxLength": 253, "pattern": r"^[^\s]+$"},
    "features.nfs.classes[].share": {"maxLength": 1024, "pattern": r"^/"},
    "features.nfs.classes[].nfsVersion": {"enum": VALID_NFS_VERSIONS},
    "features.nfs.classes[].mountOptions": {"maxItems": 32},
    "features.nfs.classes[].mountOptions[]": {"minLength": 1, "maxLength": 256},
    "features.nfs.classes[].subDir": {"maxLength": 512},
    "features.nfs.classes[].reclaimPolicy": {"enum": VALID_NFS_RECLAIM_POLICIES},
    "features.nfs.classes[].onDelete": {"enum": VALID_NFS_ON_DELETE},
    "features.nfs.classes[].mountPermissions": {"pattern": r"^[0-7]{1,4}$"},
    "features.nfs.classes[].cloneStrategy": {"enum": VALID_NFS_CLONE_STRATEGIES},
    "features.velero.defaults.volumeMethod": {"enum": VALID_VELERO_VOLUME_METHODS},
    "storage.defaultClass": {"maxLength": 63},
    "ingress.domain": {"maxLength": 189},
    "nodes.kubelet.maxPods": {
        "minimum": MAX_PODS_RANGE[0], "maximum": MAX_PODS_RANGE[1], "format": "int32"},
    "nodes.kubelet.cpuManagerPolicy": {"enum": VALID_CPU_MANAGER_POLICIES},
    "nodes.kubelet.topologyManagerPolicy": {"enum": VALID_TOPOLOGY_MANAGER_POLICIES},
    "nodes.kubelet.topologyManagerScope": {"enum": VALID_TOPOLOGY_MANAGER_SCOPES},
    "nodes.hugepages.*": {"format": "int32"},
    "upgrades.remediations.*": {"enum": VALID_REMEDIATION_MODES},
}

# The integer formats of the CRD and their bounds.
INTEGER_FORMATS = {"int32": (-2**31, 2**31 - 1), "int64": (-2**63, 2**63 - 1)}

# ingress.domain: a DNS name in small letters, and no IPv4 address.
DOMAIN = re.compile(
    r"[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?([.][a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?)*")
ONLY_DIGITS = re.compile(r"[0-9.]+")

# StorageClasses k4all makes itself, which an NFS class cannot be named.
K4ALL_STORAGE_CLASSES = ("topolvm-provisioner", "ceph-rbd", "ceph-cephfs")
# The fields an NFS class's subDir can name.
NFS_SUBDIR_FIELDS = ("${pvc.metadata.namespace}", "${pvc.metadata.name}",
                     "${pv.metadata.name}")

# A Go duration, as time.ParseDuration reads it (CEL's duration() and
# metav1.Duration use it): "0", or numbers with a unit each, "720h",
# "1h30m", "1.5h", ".5s". There is no unit for days.
GO_DURATION = re.compile(
    r"[-+]?(?:0|(?:(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:ns|us|\u00b5s|\u03bcs|ms|s|m|h))+)")
GO_DURATION_PART = re.compile(
    r"([0-9]+\.?[0-9]*|\.[0-9]+)(ns|us|\u00b5s|\u03bcs|ms|s|m|h)")
GO_DURATION_UNITS = {"ns": 1e-9, "us": 1e-6, "\u00b5s": 1e-6, "\u03bcs": 1e-6,
                     "ms": 1e-3, "s": 1, "m": 60, "h": 3600}
# Go refuses a duration of more than 2^63-1 nanoseconds (about 292 years).
GO_DURATION_MAX_SECONDS = (2**63 - 1) / 1e9


def _at(spec, path):
    """The value at the dotted path, None when a part is missing."""
    node = spec
    for key in path.split("."):
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    return node


def _join(path, key):
    return f"{path}.{key}" if path else key


def _matches(pattern, value):
    """value matches pattern as the API server matches it: Go's regexp, an
    unanchored search whose $ is the end of the text only."""
    found = re.search(pattern, value, re.ASCII)
    return found is not None and (not pattern.endswith("$") or found.end() == len(value))


def _quoted(value):
    """An empty string, shown."""
    return value if value != "" else '""'


def _check_keywords(rules, value, shown):
    """Raise ValueError when value breaks one of its keyword rules."""
    for name in rules.get("required", ()):
        if name not in value:
            raise ValueError(f"ClusterConfig field {shown}.{name} is required")
    if "enum" in rules and value not in rules["enum"]:
        raise ValueError(
            f"Invalid ClusterConfig {shown}: {_quoted(value)} "
            f"(one of {', '.join(_quoted(v) for v in rules['enum'])})")
    if "minLength" in rules and len(value) < rules["minLength"]:
        raise ValueError(
            f"ClusterConfig field {shown} cannot be empty" if rules["minLength"] == 1 else
            f"ClusterConfig field {shown}: at least {rules['minLength']} characters ({len(value)})")
    if "maxLength" in rules and len(value) > rules["maxLength"]:
        raise ValueError(
            f"ClusterConfig field {shown}: at most {rules['maxLength']} characters ({len(value)})")
    if "pattern" in rules and not _matches(rules["pattern"], value):
        raise ValueError(
            f"Invalid ClusterConfig {shown}: {_quoted(value)} (it must match {rules['pattern']})")
    if rules.get("listType") in ("set", "map"):
        seen = set()
        for item in value:
            if rules["listType"] == "map":
                if any(key not in item for key in rules["listMapKeys"]):
                    continue  # the item's own required rule names it
                item = ", ".join(str(item[key]) for key in rules["listMapKeys"])
            if item in seen:
                raise ValueError(f"ClusterConfig field {shown} lists {item} twice")
            seen.add(item)
    if "minItems" in rules and len(value) < rules["minItems"]:
        least = rules["minItems"]
        raise ValueError(
            f"ClusterConfig field {shown}: at least {least} "
            f"{'entry' if least == 1 else 'entries'} ({len(value)})")
    for most in ("maxItems", "maxProperties"):
        if most in rules and len(value) > rules[most]:
            raise ValueError(
                f"ClusterConfig field {shown}: at most {rules[most]} entries ({len(value)})")
    low, high = rules.get("minimum"), rules.get("maximum")
    if (low is not None and value < low) or (high is not None and value > high):
        bounds = (f"from {low} to {high}" if low is not None and high is not None
                  else f"at least {low}" if low is not None else f"at most {high}")
        raise ValueError(f"Invalid ClusterConfig {shown}: {value} ({bounds})")
    if "format" in rules:
        low, high = INTEGER_FORMATS[rules["format"]]
        if not low <= value <= high:
            raise ValueError(
                f"Invalid ClusterConfig {shown}: {value} "
                f"(an {rules['format']}, from {low} to {high})")


def check_field_rules(value, schema, path="", shown=""):
    """Check value, of the shape schema, and what it holds against
    FIELD_RULES: path is the rules' path of value, shown its path in a
    message."""
    rules = FIELD_RULES.get(path)
    if rules:
        _check_keywords(rules, value, shown or "spec")
    if path == "componentOverrides":
        return
    if isinstance(value, dict) and isinstance(schema, dict):
        free = set(schema) == {ANY_KEY}
        for key, item in value.items():
            name = ANY_KEY if free else key
            if name in schema:
                check_field_rules(item, schema[name], _join(path, name), _join(shown, key))
    elif isinstance(value, list) and isinstance(schema, list):
        for index, item in enumerate(value):
            check_field_rules(item, schema[0], f"{path}[]", f"{shown}[{index}]")


def _check_nfs_class(entry, shown):
    """The CRD's rules on one entry of features.nfs.classes."""
    if entry["name"] in K4ALL_STORAGE_CLASSES:
        raise ValueError(
            f"ClusterConfig {shown}.name: topolvm-provisioner, ceph-rbd and ceph-cephfs "
            f"are k4all's other classes: {entry['name']}")
    for option in entry.get("mountOptions", []):
        if "," in option:
            problem = "one mount option per item: no comma"
        elif option.startswith(("nfsvers=", "vers=")):
            problem = "nfsvers= and vers= are set by nfsVersion"
        elif option.startswith("sec=") and "krb5" in option:
            problem = "Kerberos (sec=krb5, krb5i, krb5p) is not supported"
        elif option.startswith("context="):
            problem = "context= is not supported"
        else:
            continue
        raise ValueError(f"ClusterConfig {shown}.mountOptions: {problem}: {option}")
    if "subDir" in entry:
        sub_dir = entry["subDir"]
        rest = sub_dir
        for field in NFS_SUBDIR_FIELDS:
            rest = rest.replace(field, "")
        if "${" in rest:
            raise ValueError(
                f"ClusterConfig {shown}.subDir: subDir knows only "
                "${pvc.metadata.namespace}, ${pvc.metadata.name} and ${pv.metadata.name}: "
                + _quoted(sub_dir))
        if "${pv.metadata.name}" not in sub_dir and not (
                "${pvc.metadata.namespace}" in sub_dir and "${pvc.metadata.name}" in sub_dir):
            raise ValueError(
                f"ClusterConfig {shown}.subDir: subDir must hold ${{pv.metadata.name}}, "
                "or both ${pvc.metadata.namespace} and ${pvc.metadata.name}: "
                "one folder per volume: " + _quoted(sub_dir))


def go_duration_seconds(text):
    """The seconds of a Go duration, None when Go refuses the text."""
    if not GO_DURATION.fullmatch(text):
        return None
    sign = -1 if text.startswith("-") else 1
    seconds = sum(float(number) * GO_DURATION_UNITS[unit]
                  for number, unit in GO_DURATION_PART.findall(text))
    return None if seconds > GO_DURATION_MAX_SECONDS else sign * seconds


def check_crd_rules(spec):
    """Raise ValueError at the first value of spec the CRD would refuse."""
    check_field_rules(spec, cluster_config_schema())

    # features.virt.kubevirt
    on = _at(spec, "features.virt.kubevirt.featureGates") or []
    off = _at(spec, "features.virt.kubevirt.disabledFeatureGates") or []
    both = sorted(set(on) & set(off))
    if both:
        raise ValueError(
            "ClusterConfig features.virt.kubevirt: a gate cannot be both on and off: "
            + ", ".join(both))
    if "HotplugVolumes" in on and "DeclarativeHotplugVolumes" in on:
        raise ValueError(
            "ClusterConfig features.virt.kubevirt.featureGates: "
            "HotplugVolumes turns DeclarativeHotplugVolumes off: set one")

    # features.rook
    storage = _at(spec, "features.rook.storage") or {}
    if "deviceFilter" in storage and "nodes" in storage:
        raise ValueError(
            "ClusterConfig features.rook.storage: deviceFilter and nodes are exclusive: "
            "filter the devices of every node, or name those of each node")

    # features.nfs
    classes = _at(spec, "features.nfs.classes") or []
    for index, entry in enumerate(classes):
        _check_nfs_class(entry, f"features.nfs.classes[{index}]")
    for_vms = [entry["name"] for entry in classes if entry.get("defaultForVMs") is True]
    if len(for_vms) > 1:
        raise ValueError(
            "ClusterConfig features.nfs: at most one class can be defaultForVMs: "
            + ", ".join(for_vms))

    # features.velero
    ttl = _at(spec, "features.velero.defaults.backupTTL")
    if ttl is not None:
        seconds = go_duration_seconds(ttl)
        if seconds is None or seconds < 60:
            raise ValueError(
                "ClusterConfig features.velero.defaults.backupTTL: backupTTL is a duration "
                f"of 1m or more, e.g. 720h: {_quoted(ttl)} (hours and minutes: no unit for days)")
    method = _at(spec, "features.velero.defaults.volumeMethod")
    if method is not None and method != "Snapshot" and \
            _at(spec, "features.velero.nodeAgent") is False:
        raise ValueError(
            "ClusterConfig features.velero: volumeMethod SnapshotAndCopy and FileCopy need "
            f"the node agent: set nodeAgent true, or volumeMethod Snapshot: {method}")

    # storage
    default_class = _at(spec, "storage.defaultClass")
    if default_class and default_class not in ("topolvm-provisioner", "ceph-rbd") and \
            default_class not in [entry["name"] for entry in classes]:
        raise ValueError(
            f"Invalid ClusterConfig storage.defaultClass: {default_class} (storage.defaultClass "
            "is topolvm-provisioner, ceph-rbd or the name of a features.nfs.classes entry)")

    # ingress
    domain = _at(spec, "ingress.domain")
    if domain and (not DOMAIN.fullmatch(domain) or ONLY_DIGITS.fullmatch(domain)):
        raise ValueError(
            "ClusterConfig ingress.domain: type the domain alone, in small letters, e.g. "
            "apps.example.com for the DNS record *.apps.example.com: no *. in front, no "
            "IP address, no https://, no port: " + _quoted(domain))

    # nodes
    if _at(spec, "nodes.kubelet.cpuManagerPolicy") == "static" and \
            not _at(spec, "nodes.kubelet.reservedSystemCPUs"):
        raise ValueError(
            "ClusterConfig nodes.kubelet: the static CPU manager needs reservedSystemCPUs")
    for size, count in (_at(spec, "nodes.hugepages") or {}).items():
        if size not in HUGEPAGE_SIZES:
            raise ValueError(
                "ClusterConfig nodes.hugepages: hugepages page sizes are "
                f"{' and '.join(HUGEPAGE_SIZES)}: {size}")
        if count < 0:
            raise ValueError(
                f"ClusterConfig nodes.hugepages: hugepage counts are 0 or more: {size}")
