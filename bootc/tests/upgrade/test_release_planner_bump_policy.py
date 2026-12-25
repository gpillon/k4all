"""The bump policy for every pin: what each kind of pin asks of
release-planner.py bump, and that no pin of the repository is without an
entry (bootc/upgrade/bump-policy.yaml)."""

import importlib.machinery
import importlib.util
import json
import os
import re

import pytest
import yaml

from conftest import REPO
from planner import UPGRADE, run
from test_graph import missing_tag, pin_key, rp as release_path

TODAY = "2026-12-22"
OLD = "2026-12-14T12:00:00Z"       # 8 days before
YOUNG = "2026-12-19T12:00:00Z"     # 3 days before
LONG_AGO = "2026-10-01T12:00:00Z"

MANIFEST = "bootc/overlay/usr/local/share/k4all-release.yaml"
CONTAINERFILE = "bootc/Containerfile"
POLICY = "bootc/upgrade/bump-policy.yaml"

DIGEST = "sha256:" + "a" * 64
NEW_DIGEST = "sha256:" + "b" * 64
SIDECAR = "ghcr.io/topolvm/topolvm-with-sidecar"
CEPHCSI = "quay.io/cephcsi/cephcsi"
CEPH = "quay.io/ceph/ceph"

TOPOLVM = {
    "source": "helm:https://topolvm.github.io/topolvm#topolvm",
    "releases": "github:topolvm/topolvm", "tagPrefix": "topolvm-chart-",
    "line": "chart", "pins": ["topolvm.version"], "appPins": [SIDECAR]}
KUBERNETES = {"source": "github:kubernetes/kubernetes", "pins": ["ARG KUBERNETES_VERSION"]}


def row(version, date=LONG_AGO, **extra):
    return dict(extra, version=version, date=date, url="https://example.org/" + version)


def topolvm_component(chart="17.3.1", image="0.42.1@" + DIGEST):
    return {"topolvm": {"version": chart, "values": {"node": {"initContainers": [
        {"name": "wait-for-lvmd", "image": SIDECAR + ":" + image}]}}}}


def topolvm_sources(chart, app, images=("0.42.1",)):
    return {
        TOPOLVM["source"]: [row("17.3.1", appVersion="0.42.1"), row(chart, OLD, appVersion=app)],
        TOPOLVM["releases"]: [row("topolvm-chart-v17.3.1"), row("topolvm-chart-v" + chart, OLD)],
        "oci:" + SIDECAR: [row(tag, digest=DIGEST if tag == "0.42.1" else NEW_DIGEST)
                           for tag in images]}


class Repository:
    """A repository with only the pins, the policy and the upstream
    versions of one test."""

    def __init__(self, path):
        self.path = path

    def write(self, name, text):
        path = self.path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def run(self, command, policy, components=None, args="", sources=None, not_bumped=None):
        self.write(MANIFEST, yaml.safe_dump({"spec": {"components": components or {}}}))
        self.write(CONTAINERFILE, args)
        self.write(POLICY, yaml.safe_dump({"components": policy, "notBumped": not_bumped or {}},
                                          sort_keys=False))
        arguments = ["--repo", self.path]
        if command == "bump":
            facts = {source: {"versions": rows} for source, rows in (sources or {}).items()}
            arguments += ["--today", TODAY, "--upstream",
                          self.write("upstream.json", json.dumps({"sources": facts}))]
        return run(command, *arguments)

    def bump(self, *args, **kwargs):
        proc = self.run("bump", *args, **kwargs)
        assert proc.stdout, proc.stderr
        return json.loads(proc.stdout)


@pytest.fixture
def repository(tmp_path):
    return Repository(tmp_path)


# --- the node image's own pins: the node track -----------------------------------

def test_kubernetes_moves_within_its_minor_on_the_node_track(repository):
    doc = repository.bump({"kubernetes": KUBERNETES}, args="ARG KUBERNETES_VERSION=1.36.7\n",
                          sources={KUBERNETES["source"]: [
                              row("v1.36.7"), row("v1.36.8", OLD), row("v1.37.4", OLD)]})
    [group] = doc["inLine"]
    assert group["track"] == "node"
    assert group["updates"][0]["pins"] == [
        {"pin": "ARG KUBERNETES_VERSION", "from": "1.36.7", "to": "1.36.8"}]
    [minor] = doc["outOfLine"]
    assert (minor["to"], minor["why"], minor["track"]) == ("1.37.4", ["component minor"], "node")


def test_a_component_is_on_the_cluster_track(repository):
    doc = repository.bump({"topolvm": TOPOLVM}, topolvm_component(),
                          sources=topolvm_sources("17.3.2", "0.42.1"))
    assert [group["track"] for group in doc["inLine"]] == ["cluster"]


@pytest.mark.parametrize("policy", [
    {"kubernetes": dict(KUBERNETES, pins=["ARG KUBERNETES_VERSION", "metallb.version"])},
    {"kubernetes": dict(KUBERNETES, group="x"),
     "metallb": {"source": "github:metallb/metallb", "pins": ["metallb.version"], "group": "x"}},
])
def test_one_group_cannot_need_both_tracks(repository, policy):
    proc = repository.run("bump-sources", policy, {"metallb": {"version": "v0.16.2"}},
                          "ARG KUBERNETES_VERSION=1.36.7\n")
    assert proc.returncode == 1 and "track" in proc.stderr


# --- an image that follows its chart ------------------------------------------------

def test_an_image_that_follows_the_chart_moves_with_it_and_its_digest(repository):
    doc = repository.bump({"topolvm": TOPOLVM}, topolvm_component(),
                          sources=topolvm_sources("17.3.2", "0.42.2", ("0.42.1", "0.42.2")))
    [group] = doc["inLine"]
    [update] = group["updates"]
    assert update["pins"] == [
        {"pin": "topolvm.version", "from": "17.3.1", "to": "17.3.2"},
        {"pin": SIDECAR, "from": "0.42.1", "to": "0.42.2",
         "digest": {"from": DIGEST, "to": NEW_DIGEST}}]


def test_the_image_stays_when_the_chart_keeps_its_application(repository):
    doc = repository.bump({"topolvm": TOPOLVM}, topolvm_component(),
                          sources=topolvm_sources("17.3.2", "0.42.1"))
    assert [pin["pin"] for pin in doc["inLine"][0]["updates"][0]["pins"]] == ["topolvm.version"]


def test_an_out_of_line_chart_is_one_decision_with_its_image(repository):
    doc = repository.bump({"topolvm": TOPOLVM}, topolvm_component(),
                          sources=topolvm_sources("17.4.0", "0.43.0", ("0.42.1", "0.43.0")))
    [update] = doc["outOfLine"]
    assert [(pin["pin"], pin["to"]) for pin in update["pins"]] == [
        ("topolvm.version", "17.4.0"), (SIDECAR, "0.43.0")]


def test_a_new_image_without_a_known_digest_could_not_be_checked(repository):
    doc = repository.bump({"topolvm": TOPOLVM}, topolvm_component(),
                          sources=topolvm_sources("17.3.2", "0.42.2"))
    assert doc["inLine"] == []
    assert "no digest for " + SIDECAR in doc["errors"][0]["error"]


def test_an_image_that_left_its_chart_is_an_error(repository):
    doc = repository.bump({"topolvm": TOPOLVM}, topolvm_component(image="0.42.0@" + DIGEST),
                          sources=topolvm_sources("17.3.2", "0.42.1"))
    assert "0.42.0" in doc["errors"][0]["error"] and "0.42.1" in doc["errors"][0]["error"]


def test_the_registry_of_a_digest_is_a_source_to_fetch(repository):
    proc = repository.run("bump-sources", {"topolvm": TOPOLVM}, topolvm_component())
    assert json.loads(proc.stdout)["sources"]["oci:" + SIDECAR] == ["0.42.1"]


# --- the other shapes of an image ------------------------------------------------------

def test_an_image_split_over_repository_and_tag(repository):
    source = "github:vmware-tanzu/velero"
    doc = repository.bump(
        {"velero-server": {"source": source, "pins": ["docker.io/velero/velero"]}},
        {"velero": {"version": "12.2.5", "values": {
            "image": {"repository": "docker.io/velero/velero", "tag": "v1.19.0"}}}},
        sources={source: [row("v1.19.0"), row("v1.19.1", OLD)]})
    assert doc["inLine"][0]["updates"][0]["pins"] == [
        {"pin": "docker.io/velero/velero", "from": "v1.19.0", "to": "v1.19.1"}]


@pytest.mark.parametrize("date, tags, in_line, errors", [
    (OLD, ["v3.18.3", "v3.18.3-rocky9"], 1, 0),
    (OLD, ["v3.18.3"], 0, 1),
    (YOUNG, ["v3.18.3"], 0, 0),
])
def test_cephcsi_counts_only_with_its_variant_build(repository, date, tags, in_line, errors):
    policy = {"cephcsi": {"source": "oci:" + CEPHCSI, "releases": "github:ceph/ceph-csi",
                          "variants": ["-rocky9"], "pins": [CEPHCSI]}}
    doc = repository.bump(
        policy, {"ceph-csi-drivers": {"version": "1.1.0", "image": CEPHCSI + ":v3.18.2"}},
        sources={"oci:" + CEPHCSI: [row("v3.18.2")] + [row(tag, date) for tag in tags],
                 "github:ceph/ceph-csi": [row("v3.18.2"), row("v3.18.3", date)]})
    assert (len(doc["inLine"]), len(doc["errors"])) == (in_line, errors)
    assert all("v3.18.3-rocky9" in error["error"] for error in doc["errors"])


def test_ceph_release_candidates_are_not_final_versions(repository):
    # Ceph numbers them x.1.z, with no word in the tag
    policy = {"ceph": {"source": "oci:" + CEPH, "notes": "https://docs.ceph.com/",
                       "final": r"^v\d+\.2\.", "pins": [CEPH]}}
    doc = repository.bump(
        policy, {"rook-ceph": {"version": "1.21.3", "image": CEPH + ":v20.2.4"}},
        sources={"oci:" + CEPH: [row("v20.2.4"), row("v21.1.2", OLD), row("v21.2.0", OLD)]})
    assert [update["to"] for update in doc["outOfLine"]] == ["v21.2.0"]


# --- what the policy says never moves by itself -----------------------------------------

def test_the_watch_names_what_is_not_bumped_and_why(repository):
    repository.run("bump", {"kubernetes": KUBERNETES},
                   args="ARG KUBERNETES_VERSION=1.36.7\nARG CRIO_PACKAGE=cri-o1.36\n",
                   sources={KUBERNETES["source"]: [row("v1.36.7")]},
                   not_bumped={"ARG CRIO_PACKAGE": "Fedora decides the patch"})
    verdict = repository.path / "verdict.json"
    run("watch", "--today", TODAY, "--facts", repository.path, "--repo", repository.path,
        "--verdict", verdict)
    [section] = [s for s in json.loads(verdict.read_text())["sections"]
                 if s["title"] == "Component updates"]
    assert section["red"] == []
    assert "Not bumped: ARG CRIO_PACKAGE cri-o1.36 (Fedora decides the patch)" in section["lines"]


@pytest.mark.parametrize("policy, not_bumped, message", [
    ({"kubernetes": KUBERNETES, "again": KUBERNETES}, {}, "ARG KUBERNETES_VERSION"),
    ({"kubernetes": KUBERNETES}, {"ARG KUBERNETES_VERSION": "twice"}, "ARG KUBERNETES_VERSION"),
    ({"kubernetes": KUBERNETES}, {"ARG GONE": "no such pin"}, "ARG GONE"),
    ({"kubernetes": KUBERNETES}, {"ARG CRIO_PACKAGE": ""}, "reason"),
    ({"kubernetes": dict(KUBERNETES, appPins=[SIDECAR])}, {}, "appPins"),
    ({"kubernetes": dict(KUBERNETES, variants=["-rocky9"])}, {}, "variants"),
    ({"kubernetes": dict(KUBERNETES, final="(")}, {}, "final"),
])
def test_a_policy_that_contradicts_itself_fails(repository, policy, not_bumped, message):
    proc = repository.run("bump", policy, not_bumped=not_bumped,
                          args="ARG KUBERNETES_VERSION=1.36.7\nARG CRIO_PACKAGE=cri-o1.36\n",
                          sources={KUBERNETES["source"]: [row("v1.36.7")]})
    assert proc.returncode == 1 and proc.stdout == "" and message in proc.stderr


# --- every pin of the repository has an entry -------------------------------------------

def release_checks():
    loader = importlib.machinery.SourceFileLoader(
        "release_checks", os.path.join(UPGRADE, "release-checks.py"))
    module = importlib.util.module_from_spec(
        importlib.util.spec_from_loader("release_checks", loader))
    loader.exec_module(module)
    return module


def text_of(path):
    with open(os.path.join(REPO, path), encoding="utf-8") as fh:
        return fh.read()


def manifest_pins(manifest):
    """The pins of a release manifest as the policy names them: each
    component's version, and each image with a tag of its own."""
    checks = release_checks()
    components = manifest["spec"]["components"]
    names = {name + ".version" for name in components}
    pins, problems = checks.release_pins(manifest)
    assert problems == []
    for pin in pins:
        component = re.match(r"[\w-]+", pin.where).group()
        if pin.kind == "image":
            follows = (pin.where.startswith(component + ".version")
                       or (pin.where.startswith(component + ".image")
                           and checks.VERSION_TEMPLATE in components[component]["image"]))
            if not follows:
                names.add(checks.split_image(pin.ref)[0])
        elif pin.version is None:
            names.add(pin.ref)          # a URL that no version moves
    return names


def image_pins(containerfile):
    """The build arguments of the node image that have a default.
    K4ALL_VERSION is the release itself: the build gives it."""
    return {"ARG " + name for name in re.findall(r"^ARG (\w+)=", containerfile, re.M)
            if name != "K4ALL_VERSION"}


def without_entry(manifest, containerfile, policy):
    named = set(policy["notBumped"])
    for entry in policy["components"].values():
        named.update(entry["pins"], entry.get("appPins", []))
    return sorted((manifest_pins(manifest) | image_pins(containerfile)) - named)


def real_files():
    return (yaml.safe_load(text_of(MANIFEST)), text_of(CONTAINERFILE),
            yaml.safe_load(text_of(POLICY)))


def test_every_pin_has_a_bump_policy_entry():
    assert without_entry(*real_files()) == [], (
        "add each pin to %s: an entry under components, or a reason under notBumped" % POLICY)


def test_a_new_pin_without_an_entry_is_found():
    manifest, containerfile, policy = real_files()
    components = manifest["spec"]["components"]
    components["new"] = {"type": "manifest", "version": "v1.0.0",
                         "source": "https://example.org/{{ version }}/a.yaml"}
    components["headlamp"]["values"]["initContainers"].append(
        {"name": "p", "image": "ghcr.io/kalik1/new-headlamp-plugin:0.1.0"})
    assert without_entry(manifest, containerfile + "\nARG NEW_VERSION=v1.2.3\n", policy) == [
        "ARG NEW_VERSION", "ghcr.io/kalik1/new-headlamp-plugin", "new.version"]


def test_the_containerfile_pins_versions_only_in_build_arguments():
    # a version written in a RUN would be a pin the policy cannot see
    lines = [line for line in text_of(CONTAINERFILE).splitlines()
             if not re.match(r"\s*(#|ARG )", line)]
    assert [line for line in lines if re.search(r"\bv?\d+\.\d+\.\d+\b", line)] == []


def test_each_version_the_image_build_takes_from_the_manifest_is_marked():
    # these images are in the node image too: chart and copy cannot part
    copies = set(re.findall(r"\.spec\.components\.([\w-]+)\.version", text_of(CONTAINERFILE)))
    assert copies == {"k4all-operator", "kube-vip", "traefik"}
    marked = {name for name, entry in real_files()[2]["components"].items()
              if entry.get("nodeImage")}
    assert marked == copies


# The first operator that may have the fixes of gpillon/k4all-operator#213 and #214.
# v0.8.2 has the one of #213. If the one of #214 comes before v0.9.0, whoever pins
# that operator lowers this number, and nothing else here.
CALICO_FIXED = "v0.9.0"
WHY_CALICO_WAITS = (
    "When Calico's entry in the release manifest changes, the operator applies Calico again, and "
    "the pinned %s lacks a fix for that:\n"
    "- gpillon/k4all-operator#213 (up to v0.8.1): it writes the release's pod network before the "
    "cluster's own. On a cluster with its own podNetwork, pods can get addresses of the wrong "
    "network, and no DNS.\n"
    "- gpillon/k4all-operator#214: a second IP pool that an admin added to Calico's Installation "
    "is deleted. Pods with an address from it lose their way to the outside.\n"
    "This stays so for every operator before " + CALICO_FIXED + ". If you pin an earlier one that "
    "has both fixes, lower CALICO_FIXED in this file. The number is no proof: look for both issues "
    "in the operator's release notes.")


def operator_without_the_fixes(manifest):
    """The pinned operator when it is older than CALICO_FIXED, or None. A
    prerelease of that version is older too: it may come before the fix."""
    operator = manifest["spec"]["components"]["k4all-operator"]["version"]
    return operator if pin_key(operator) < pin_key(CALICO_FIXED) else None


@pytest.mark.parametrize("operator, lacks_one", [
    ("v0.8.1", True), ("v0.8.2-rc.1", True), ("v0.8.2", True), ("v0.8.3", True),
    ("v0.9.0-rc.1", True), ("v0.9.0", False), ("v0.9.1-rc.1", False), ("v0.10.0", False)])
def test_an_operator_before_v0_9_0_lacks_a_fix_for_calico(operator, lacks_one):
    manifest = {"spec": {"components": {"k4all-operator": {"version": operator}}}}
    assert operator_without_the_fixes(manifest) == (operator if lacks_one else None)


def test_the_bot_does_not_move_calico_before_the_operator_has_both_fixes():
    manifest, _, policy = real_files()
    operator = operator_without_the_fixes(manifest)
    if operator and policy["components"]["calico"].get("line") != "none":
        pytest.fail("calico needs `line: none` in %s. %s" % (POLICY, WHY_CALICO_WAITS % operator),
                    pytrace=False)


def test_nobody_changes_calico_before_the_operator_has_both_fixes():
    manifest = real_files()[0]
    operator = operator_without_the_fixes(manifest)
    if not operator:
        return
    shipped = release_path.git_show("v2.8.1", MANIFEST)
    if shipped is None:
        missing_tag("v2.8.1")
    calico = yaml.safe_load(shipped)["spec"]["components"]["calico"]
    if manifest["spec"]["components"]["calico"] != calico:
        pytest.fail("Calico's entry in %s is not the one of v2.8.1: take the change back. %s"
                    % (MANIFEST, WHY_CALICO_WAITS % operator), pytrace=False)


def test_the_components_that_need_the_lab():
    lab = {name for name, entry in real_files()[2]["components"].items() if entry.get("lab")}
    assert lab == {"rook-ceph", "ceph", "ceph-csi-drivers", "cephcsi", "kubevirt", "cdi",
                   "cilium", "cilium-cli", "multus-cni", "nmstate", "hangar", "cairn"}


def test_the_components_that_need_no_lab():
    # said in as many words: for one without the field nobody has decided, and it needs the lab
    entries = real_files()[2]["components"]
    without = {name for name, entry in entries.items() if entry.get("lab") is False}
    assert without == {"cert-manager", "metallb", "traefik"}
    from release_planner import policy
    assert policy.load_without_lab(os.path.join(REPO, policy.POLICY)) == without
    assert without <= set(real_files()[0]["spec"]["components"])


def test_the_coupled_pins():
    entries = real_files()[2]["components"]
    groups = {}
    for name, entry in entries.items():
        groups.setdefault(entry.get("group", name), []).append(name)
    assert [names for names in groups.values() if len(names) > 1] == [["cilium", "cilium-cli"]]
    assert entries["topolvm"]["appPins"] == [SIDECAR]
    assert entries["cephcsi"]["variants"] == [release_checks().CEPHCSI_OLDER_CPUS]
    same_version = {name: entry["pins"] for name, entry in entries.items()
                    if len(entry["pins"]) > 1}
    assert same_version == {
        "snapshot-controller": ["snapshot-controller.version",
                                "registry.k8s.io/sig-storage/snapshot-controller"],
        "kubevirt": ["kubevirt.version", "virtctl.version"],
        "multus-cni": ["multus-cni.version", "ghcr.io/k8snetworkplumbingwg/multus-cni"],
        "ovs-cni": ["ovs-cni.version", "ghcr.io/k8snetworkplumbingwg/ovs-cni-plugin"],
        "k4all-operator": ["k4all-operator.version", "k4all-metadata.version"],
        "hangar": ["hangar.version", "hangar-node-agent.version", "hangar-guest-bridge.version",
                   "ghcr.io/kalik1/hangar-headlamp-plugin"],
        "cairn": ["cairn.version", "ghcr.io/kalik1/cairn-headlamp-plugin"],
        "cellar": ["cellar.version", "ghcr.io/kalik1/cellar-headlamp-plugin"],
        "cloister": ["cloister.version", "cloister-engine.version",
                     "ghcr.io/kalik1/cloister-headlamp-plugin"]}
