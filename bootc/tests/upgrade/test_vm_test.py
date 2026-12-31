"""The VM test's own logic, offline: its test graph (bootc/tests/vm/
vm-graph.py) and its checks of a node (bootc/tests/vm/node-checks.py) on
evidence written here, as collect.sh saves it from a VM."""

import copy
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import subprocess

import pytest
import yaml

from conftest import REPO, ku

VM = os.path.join(REPO, "bootc", "tests", "vm")
RELEASES_YAML = os.path.join(REPO, "bootc", "upgrade", "releases.yaml")
DIGEST = "sha256:" + "ab" * 32


def _load(name, filename):
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(VM, filename))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


vm_graph = _load("vm_graph", "vm-graph.py")
node_checks = _load("node_checks", "node-checks.py")


def releases_yaml():
    """The real list with nothing blocked. The tests that read it ask for its last
    release, and for some by name: a release that is withdrawn one day must not
    turn them red. What a blocked one does is tested with lists made up here."""
    data = real_releases_yaml()
    for entry in data["releases"]:
        entry.pop("blocked", None)
    return data


def real_releases_yaml():
    with open(RELEASES_YAML, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def published_graph(data, upto=None):
    """The graph build-graph.py would publish from ``data``, up to ``upto``."""
    entries = []
    for rel in ku.load_graph(data):
        if upto and rel.key > ku.parse_version(upto):
            continue
        entry = rel.to_dict()
        entry["indexDigest"] = "sha256:" + ("%064x" % len(entries))
        entries.append(entry)
    return {"schema": 1, "image": "ghcr.io/gpillon/k4all-bootc", "releases": entries}


def with_candidate(data, version, min_from, **extra):
    """releases.yaml with one more patch after its last release."""
    data = copy.deepcopy(data)
    last = data["releases"][-1]
    entry = dict(last, version=version, kind="patch", minFrom=min_from,
                 notes="candidate")
    entry.update(extra)
    data["releases"].append(entry)
    return data


# ---------------------------------------------------------------------------
# vm-graph.py
# ---------------------------------------------------------------------------
def test_graph_adds_the_candidate_with_its_index_digest():
    data = releases_yaml()
    last = data["releases"][-1]["version"]
    published = published_graph(data)
    candidate = next_patch(last)
    data = with_candidate(data, candidate, last)
    graph, plans = vm_graph.test_graph(ku, published, data, candidate, DIGEST,
                                       starts=[last])
    entry = graph["releases"][-1]
    assert entry["version"] == candidate and entry["indexDigest"] == DIGEST
    assert graph["releases"][:-1] == published["releases"]
    assert not [e for e in graph["releases"] if "digest" in e]
    assert plans == {last: [candidate]}
    assert ku.validate_graph(ku.load_graph(graph)) == []


def test_graph_replaces_a_published_entry_of_the_candidate():
    data = releases_yaml()
    last = data["releases"][-1]["version"]
    published = published_graph(data)
    graph, _ = vm_graph.test_graph(ku, published, data, last, DIGEST)
    assert [e["version"] for e in graph["releases"]] == \
        [e["version"] for e in published["releases"]]
    assert graph["releases"][-1]["indexDigest"] == DIGEST


def test_graph_with_the_published_digest_is_the_published_graph():
    data = releases_yaml()
    last = data["releases"][-1]["version"]
    published = published_graph(data)
    digest = published["releases"][-1]["indexDigest"]
    graph, _ = vm_graph.test_graph(ku, published, data, last, digest)
    assert graph == published


def test_graph_plans_every_hop_of_a_start_release():
    data = releases_yaml()
    published = published_graph(data, upto="v2.7.2")
    graph, plans = vm_graph.test_graph(ku, published, data, "v2.7.3", DIGEST,
                                       starts=["v2.7.2", "v2.7.0"])
    assert plans == {"v2.7.2": ["v2.7.3"], "v2.7.0": ["v2.7.2", "v2.7.3"]}


@pytest.mark.parametrize("change,error", [
    (lambda pub, data: ("v9.9.9", DIGEST), "no entry in releases.yaml"),
    (lambda pub, data: ("v2.7.3", "sha256:abc"), "not an index digest"),
    (lambda pub, data: (pub["releases"][0].update(digest=DIGEST), ("v2.7.3", DIGEST))[1],
     "ADR-0009"),
    (lambda pub, data: (data["releases"][-1].update(blocked=True),
                        (data["releases"][-1]["version"], DIGEST))[1], "blocked"),
])
def test_graph_refuses(change, error):
    data = releases_yaml()
    published = published_graph(data, upto="v2.7.2")
    version, digest = change(published, data)
    with pytest.raises(ValueError, match=error):
        vm_graph.test_graph(ku, published, data, version, digest)


def test_graph_refuses_a_start_that_does_not_reach_the_candidate():
    data = releases_yaml()
    published = published_graph(data, upto="v2.7.2")
    with pytest.raises(ValueError, match="v2.8.0"):
        vm_graph.test_graph(ku, published, data, "v2.7.3", DIGEST, starts=["v2.8.0"])


def next_patch(version):
    major, minor, patch = ku.parse_version(version)[:3]
    return "v%d.%d.%d" % (major, minor, patch + 1)


def release_list(*rows, blocked=()):
    """A releases.yaml of (version, kind, minFrom) rows. A test of a candidate
    that depends on its place builds its list: the real one ends with a patch
    today and with a minor tomorrow."""
    return {"releases": [{"version": version, "kind": kind, "minFrom": min_from,
                          "kubernetes": "1.36.8", "crio": "1.36", "fedora": 45,
                          "syncManifest": True, "notes": version, "blocked": version in blocked}
                         for version, kind, min_from in rows]}


MINOR_27 = ("v2.7.0", "minor", "v2.6.9")
PATCHES_27 = [("v2.7.1", "patch", "v2.7.0"), ("v2.7.2", "patch", "v2.7.0")]
MINOR_28 = ("v2.8.0", "minor", "v2.7.2")

# the list, whose last entry is the candidate, the releases it is tried from (the
# newest one before it that is not blocked, then its minFrom when that is another
# one), and those that are blocked
CANDIDATES = {
    "a patch after a patch": (
        [MINOR_27, *PATCHES_27, ("v2.7.3", "patch", "v2.7.1")], ["v2.7.2", "v2.7.1"], []),
    "a patch after a patch, from it alone": (
        [MINOR_27, *PATCHES_27, ("v2.7.3", "patch", "v2.7.2")], ["v2.7.2"], []),
    "a patch right after a minor": (
        [MINOR_27, *PATCHES_27, MINOR_28, ("v2.8.1", "patch", "v2.8.0")], ["v2.8.0"], []),
    "a patch, with a minor in the middle": (
        [MINOR_27, *PATCHES_27, MINOR_28, ("v2.8.1", "patch", "v2.8.0"),
         ("v2.8.2", "patch", "v2.8.0")], ["v2.8.1", "v2.8.0"], []),
    "a minor from the last patch": ([MINOR_27, *PATCHES_27, MINOR_28], ["v2.7.2"], []),
    "a minor from an older patch": (
        [MINOR_27, *PATCHES_27, ("v2.8.0", "minor", "v2.7.1")], ["v2.7.2", "v2.7.1"], []),
    "a patch after a blocked patch": (
        [MINOR_27, *PATCHES_27, ("v2.7.3", "patch", "v2.7.0")], ["v2.7.1", "v2.7.0"], ["v2.7.2"]),
    "a patch after two blocked patches": (
        [MINOR_27, *PATCHES_27, ("v2.7.3", "patch", "v2.7.0")], ["v2.7.0"], ["v2.7.1", "v2.7.2"]),
    "a patch, with a blocked one in the middle": (
        [MINOR_27, *PATCHES_27, ("v2.7.3", "patch", "v2.7.0")], ["v2.7.2", "v2.7.0"], ["v2.7.1"]),
    "a patch after a minor and a blocked patch": (
        [MINOR_27, *PATCHES_27, MINOR_28, ("v2.8.1", "patch", "v2.8.0"),
         ("v2.8.2", "patch", "v2.8.0")], ["v2.8.0"], ["v2.8.1"]),
    "a minor after a blocked patch": (
        [MINOR_27, *PATCHES_27, ("v2.8.0", "minor", "v2.7.1")], ["v2.7.1"], ["v2.7.2"]),
}
candidates = pytest.mark.parametrize("rows,starts,blocked", list(CANDIDATES.values()),
                                     ids=list(CANDIDATES))


@candidates
def test_starts_are_the_previous_release_and_min_from(rows, starts, blocked):
    published, candidate = published_graph(release_list(*rows[:-1], blocked=blocked)), rows[-1][0]
    data = release_list(*rows, blocked=blocked)
    assert vm_graph.start_releases(ku, published, data, candidate) == starts[::-1]
    # and the candidate can be reached from each of them
    vm_graph.test_graph(ku, published, data, candidate, DIGEST, starts=starts)


@candidates
def test_the_lab_hops_from_the_newest_release_and_from_min_from(rows, starts, blocked, capsys):
    graph, candidate = published_graph(release_list(*rows, blocked=blocked)), rows[-1][0]
    hops = vm_graph.lab_hops(ku, graph, candidate, "both")
    said = capsys.readouterr().err
    if len(starts) == 2:
        assert hops == [{"name": "hop-from-" + v, "start": v} for v in starts]
        assert said == ""
    else:
        # one hop, not two equal ones, and the log says why
        assert hops == [{"name": "hop", "start": starts[0]}]
        assert "one hop, from " + starts[0] in said
    # one job, and the artifact name that everybody knows
    assert vm_graph.lab_hops(ku, graph, candidate) == [{"name": "hop", "start": starts[0]}]
    assert vm_graph.lab_hops(ku, graph, candidate, starts[-1]) == \
        [{"name": "hop", "start": starts[-1]}]


def test_the_lab_hops_refuse_a_patch_that_skips_a_minor():
    graph = published_graph(release_list(MINOR_27, *PATCHES_27, MINOR_28,
                                         ("v2.8.1", "patch", "v2.7.2")))
    with pytest.raises(ValueError, match="skips minor release v2.8.0"):
        vm_graph.lab_hops(ku, graph, "v2.8.1", "both")


@pytest.mark.parametrize("rows,blocked", [
    ([MINOR_27, *PATCHES_27, ("v2.7.3", "patch", "v2.7.2")], "v2.7.2"),
    # no hop skips a minor, not even a blocked one (ADR-0010)
    ([MINOR_27, *PATCHES_27, MINOR_28, ("v2.8.1", "patch", "v2.8.0")], "v2.8.0"),
], ids=["patch", "minor"])
def test_a_candidate_that_only_a_blocked_release_reaches_is_refused(rows, blocked, capsys):
    """No cluster but those on the blocked release could take it: neither test may
    be green, or test nothing without a word."""
    data, candidate = release_list(*rows, blocked=[blocked]), rows[-1][0]
    graph = published_graph(data)
    newest = {"v2.7.2": "v2.7.1", "v2.8.0": "v2.7.2"}[blocked]
    starts = vm_graph.start_releases(ku, graph, data, candidate)
    assert starts == [newest]
    assert "minFrom %s is not a published release" % blocked in capsys.readouterr().err
    with pytest.raises(ValueError, match="no path from " + newest):
        vm_graph.test_graph(ku, graph, data, candidate, DIGEST, starts=starts)
    for start in ("", "both"):
        with pytest.raises(ValueError, match="no path from " + newest):
            vm_graph.lab_hops(ku, graph, candidate, start)


@pytest.mark.parametrize("start", ["", "both"])
def test_the_lab_has_a_hop_into_the_last_release_of_the_real_list(start):
    """The last one that is not blocked: no test asks for a hop into a blocked one."""
    data = real_releases_yaml()
    last = [e["version"] for e in data["releases"] if not e.get("blocked")][-1]
    assert vm_graph.lab_hops(ku, published_graph(data), last, start)


def patched_graph(*rows, patches=(), blocked=()):
    """A published graph with cluster patches: (version, its image release) rows."""
    graph = published_graph(release_list(*rows, blocked=blocked))
    graph["clusterPatches"] = [{
        "version": version, "imageRelease": image, "notes": "", "blocked": version in blocked,
        "manifest": "https://example.invalid/%s/k4all-release.yaml" % version, "manifestSha256": 64 * "a"}
        for version, image in patches]
    return graph


NODE_283 = ("v2.8.3", "patch", "v2.8.0")
ON_280 = [("v2.8.1", "v2.8.0"), ("v2.8.2", "v2.8.0")]


@pytest.mark.parametrize("rows,patches,blocked,starts", [
    # what most clusters run when the node patch comes, and what came with the last image
    ([MINOR_28, NODE_283], ON_280, [], [("v2.8.2", "v2.8.0"), ("v2.8.0", None)]),
    ([MINOR_28, NODE_283], ON_280, ["v2.8.2"], [("v2.8.1", "v2.8.0"), ("v2.8.0", None)]),
    ([MINOR_28, NODE_283], ON_280, ["v2.8.1", "v2.8.2"], [("v2.8.0", None)]),
    # a prerelease of one is on no cluster
    ([MINOR_28, NODE_283], [ON_280[0], ("v2.8.2-rc.1", "v2.8.0")], [], [("v2.8.1", "v2.8.0"), ("v2.8.0", None)]),
    # a cluster patch that comes after the candidate, or before a newer release
    ([MINOR_28, NODE_283], [ON_280[0], ("v2.8.4", "v2.8.3")], [], [("v2.8.1", "v2.8.0"), ("v2.8.0", None)]),
    ([MINOR_28, NODE_283, ("v2.8.4", "patch", "v2.8.0")], ON_280, [], [("v2.8.3", None), ("v2.8.0", None)]),
    # another image than the one of minFrom
    ([MINOR_28, NODE_283, ("v2.8.5", "patch", "v2.8.0")], [("v2.8.4", "v2.8.3")], [],
     [("v2.8.4", "v2.8.3"), ("v2.8.0", None)]),
    ([MINOR_28, ("v2.9.0", "minor", "v2.8.0")], ON_280, [], [("v2.8.2", "v2.8.0"), ("v2.8.0", None)]),
], ids=["two", "newest-blocked", "all-blocked", "prerelease", "newer", "before-a-release", "other-image", "minor"])
def test_the_lab_hops_from_the_newest_cluster_patch_too(rows, patches, blocked, starts):
    graph = patched_graph(MINOR_27, *PATCHES_27, *rows, patches=patches, blocked=blocked)
    found = [dict({"start": start}, **({"image": image} if image else {})) for start, image in starts]
    names = ["hop-from-" + start for start, _ in starts] if len(starts) == 2 else ["hop"]
    assert vm_graph.lab_hops(ku, graph, rows[-1][0], "both") == [
        dict(hop, name=name) for hop, name in zip(found, names)]
    # without a word of it, one hop, from the newest release that has ISOs
    [one] = vm_graph.lab_hops(ku, graph, rows[-1][0])
    assert "image" not in one


def test_a_hop_from_a_cluster_patch_is_planned_from_its_image(tmp_path, capsys):
    graph = patched_graph(MINOR_27, *PATCHES_27, MINOR_28, NODE_283, ("v2.8.5", "patch", "v2.8.3"),
                          patches=[*ON_280, ("v2.8.4", "v2.8.3"), ("v2.8.6", "v2.8.5")])
    pub, out = tmp_path / "published.json", tmp_path / "graph.json"
    pub.write_text(json.dumps(graph))
    assert vm_graph.main(["upto", str(pub), "v2.8.5", "--from", "2.8.2", "-o", str(out)]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert (plan["start"], plan["image"], plan["path"]) == ("v2.8.2", "v2.8.0", ["v2.8.3", "v2.8.5"])
    # and nothing newer than the candidate is in what the nodes read
    assert [e["version"] for e in json.loads(out.read_text())["clusterPatches"]] == ["v2.8.1", "v2.8.2", "v2.8.4"]
    assert vm_graph.main(["hops", str(pub), "v2.8.5", "--from", "v2.8.2"]) == 0
    assert json.loads(capsys.readouterr().out) == [{"name": "hop", "start": "v2.8.2", "image": "v2.8.0"}]


@pytest.mark.parametrize("candidate,start,blocked,change,error", [
    ("v2.8.3", "v2.8.2", ["v2.8.2"], {}, "v2.8.2 is blocked"),
    ("v2.8.3", "v2.8.4", [], {}, "not older"),
    ("v2.8.3", "v2.8.2", [], {"manifestSha256": "x"}, "no manifestSha256"),
    ("v2.8.3", "v2.8.2", [], {"imageRelease": "v2.7.2"}, "another stream"),
    # the candidate is a cluster patch: that is a sync, and no hop
    ("v2.8.2", "v2.8.1", [], {}, "v2.8.2 is not in the graph"),
])
def test_a_hop_from_a_cluster_patch_that_no_cluster_can_run_is_refused(candidate, start, blocked, change, error):
    graph = patched_graph(MINOR_27, *PATCHES_27, MINOR_28, NODE_283, blocked=blocked,
                          patches=[*ON_280, ("v2.8.4", "v2.8.3")])
    next(p for p in graph["clusterPatches"] if p["version"] == "v2.8.2").update(change)
    with pytest.raises(ValueError, match=error):
        vm_graph.lab_hops(ku, graph, candidate, start)


def test_graph_script_writes_the_graph(tmp_path):
    data = releases_yaml()
    pub = tmp_path / "published.json"
    pub.write_text(json.dumps(published_graph(data, upto="v2.7.2")))
    listed = tmp_path / "releases.yaml"
    listed.write_text(yaml.safe_dump(data))
    out = tmp_path / "graph.json"
    assert vm_graph.main(["graph", str(pub), str(listed), "v2.7.3", DIGEST,
                          "--from", "v2.7.2", "-o", str(out)]) == 0
    assert json.loads(out.read_text())["releases"][-1]["indexDigest"] == DIGEST
    assert vm_graph.main(["graph", str(pub), str(listed), "v2.7.3", "sha256:x"]) == 1


def test_graph_upto_ends_at_the_candidate(tmp_path, capsys):
    # what a lab serves for a candidate that has its own published graph
    data = releases_yaml()
    published = published_graph(data)
    pub, out = tmp_path / "published.json", tmp_path / "graph.json"
    pub.write_text(json.dumps(published))
    assert vm_graph.main(["upto", str(pub), "v2.7.6", "-o", str(out)]) == 0
    # the start: the newest release before it
    assert json.loads(capsys.readouterr().out) == {
        "start": "v2.7.5", "path": ["v2.7.6"], "digest":
        [e["indexDigest"] for e in published["releases"] if e["version"] == "v2.7.6"][0]}
    versions = [e["version"] for e in json.loads(out.read_text())["releases"]]
    assert versions[-1] == "v2.7.6" and "v2.7.5" in versions
    assert vm_graph.main(["upto", str(pub), "v2.7.7", "--from", "v2.7.0", "-o", str(out)]) == 0
    assert json.loads(capsys.readouterr().out)["path"] == ["v2.7.2", "v2.7.7"]


def test_graph_upto_writes_each_version_with_its_v(tmp_path, capsys):
    # The lab finds the candidate's digest by its name, and a check without a
    # digest compares no image.
    published = published_graph(releases_yaml())
    for entry in published["releases"]:
        entry["version"] = entry["version"].lstrip("v")
    pub, out = tmp_path / "published.json", tmp_path / "graph.json"
    pub.write_text(json.dumps(published))
    assert vm_graph.main(["upto", str(pub), "2.7.6", "-o", str(out)]) == 0
    assert json.loads(capsys.readouterr().out)["path"] == ["v2.7.6"]
    assert json.loads(out.read_text())["releases"][-1]["version"] == "v2.7.6"


@pytest.mark.parametrize("candidate,start,change,error", [
    ("v9.9.9", "", lambda entry: None, "v9.9.9 is not in the graph"),
    ("v2.7.6", "", lambda entry: entry.pop("indexDigest"), "not an index digest"),
    ("v2.7.6", "", lambda entry: entry.update(blocked=True), "blocked"),
    ("v2.7.6", "v2.7.7", lambda entry: None, "not older"),
    ("v2.7.6", "v2.7.6", lambda entry: None, "not older"),
])
def test_graph_upto_refuses(tmp_path, capsys, candidate, start, change, error):
    published = published_graph(releases_yaml())
    change([e for e in published["releases"] if e["version"] == "v2.7.6"][0])
    pub = tmp_path / "published.json"
    pub.write_text(json.dumps(published))
    out = tmp_path / "graph.json"
    assert vm_graph.main(["upto", str(pub), candidate, "--from", start, "-o", str(out)]) == 1
    assert error in capsys.readouterr().err and not out.exists()


# ---------------------------------------------------------------------------
# node-checks.py
# ---------------------------------------------------------------------------
IMAGE_MANIFEST = {
    "spec": {
        "osImage": {"imageTag": "v2.7.3"},
        "components": {
            "calico": {"version": "v3.33.1"},
            "cilium": {"version": "1.20.5"},
            "kube-vip": {"version": "v1.3.1", "management": "Unmanaged"},
            "k4all-operator": {"version": "v0.7.1", "management": "Managed"},
        },
    },
}

AVC_ALLOWED = ('2026-12-09T10:00:00+00:00 node audit[812]: AVC avc:  denied  { create } '
               'for  pid=812 comm="qemu-kvm" anonclass=[io_uring] '
               'scontext=system_u:system_r:container_t:s0:c1,c2 '
               'tcontext=system_u:object_r:io_uring_t:s0:c1,c2 tclass=anon_inode permissive=0')
AVC_OTHER = ('2026-12-09T10:00:00+00:00 node audit[90]: AVC avc:  denied  { read } for  '
             'pid=90 comm="cat" name="x" scontext=system_u:system_r:container_t:s0 '
             'tcontext=system_u:object_r:etc_t:s0 tclass=file permissive=0')


def pod(name, ip, phase="Running", ready=True, host_network=False):
    return {"metadata": {"namespace": "ns", "name": name},
            "spec": {"hostNetwork": host_network},
            "status": {"phase": phase, "podIP": ip, "podIPs": [{"ip": ip}],
                       "containerStatuses": [{"ready": ready}]}}


def evidence(tmp_path, version="v2.7.3", hop=False):
    """The files collect.sh saves, for a healthy node on ``version``."""
    d = tmp_path / "evidence"
    d.mkdir()
    state = None
    if hop:
        state = {"phase": "IDLE", "current": version, "hop": None, "pending": [],
                 "hold": None, "history": [{"from": "v2.7.2", "to": version,
                                            "result": "ok"}]}
    files = {
        "status.json": {"version": version, "mode": "manual", "state": state},
        "releasemanifest.json": {
            "spec": {"osImage": {"imageTag": version},
                     "components": copy.deepcopy(IMAGE_MANIFEST["spec"]["components"])},
            "status": {"components": {
                "calico": {"state": "Installed", "installedVersion": "v3.33.1"},
                "cilium": {"state": "Skipped",
                           "message": "disabled by ClusterConfig feature gate"},
                "kube-vip": {"state": "Unmanaged"},
                "k4all-operator": {"state": "Installed", "installedVersion": "v0.7.1"},
            }},
        },
        "clusterconfig.json": {"status": {"conditions": [
            {"type": "Reconciled", "status": "True"}]}},
        "operator-deploy.json": {"spec": {"template": {"spec": {"containers": [
            {"image": "ghcr.io/gpillon/k4all-operator:v0.7.1"}]}}}},
        "nodes.json": {"items": [{
            "metadata": {"name": "node", "annotations": {
                "k4all.magesgate.com/release": version}},
            "spec": {},
            "status": {"conditions": [{"type": "Ready", "status": "True"}],
                       "nodeInfo": {"kubeletVersion": "v1.36.7"}}}]},
        "version.json": {"serverVersion": {"gitVersion": "v1.36.7"}},
        "pods.json": {"items": [pod("a", "10.100.0.5"),
                                pod("b", "10.0.2.15", host_network=True),
                                pod("c", "10.100.0.6", phase="Succeeded", ready=False)]},
        "bootc-status.json": {"status": {"staged": None, "booted": {"image": {"image": {
            "image": "ghcr.io/gpillon/k4all-bootc@" + DIGEST}}}}},
    }
    for name, value in files.items():
        (d / name).write_text(json.dumps(value))
    (d / "image-release.yaml").write_text(yaml.safe_dump(IMAGE_MANIFEST))
    (d / "plan.txt").write_text("%s is already the latest reachable release\n" % version)
    (d / "upgrade-config.yaml").write_text("mode: manual\ngraphUrl: %s\n" % GRAPH_URL)
    (d / "selinux.txt").write_text("Enforcing\n")
    (d / "failed-units.txt").write_text("")
    (d / "avc.txt").write_text(
        "## boot -1 %s audit-lines=120\n%s\n## boot 0 %s audit-lines=80\n%s\n"
        % ("1" * 32, AVC_OTHER if hop else AVC_ALLOWED, "2" * 32, AVC_ALLOWED))
    graph = tmp_path / "graph.json"
    graph.write_text(json.dumps({"releases": [
        {"version": version, "kubernetes": "1.36.7"}]}))
    return d, graph


GRAPH_URL = "http://10.0.2.2:8099/upgrade-graph.json"


def run_check(d, graph, *extra):
    return node_checks.main(["check", str(d), "--version", "v2.7.3", "--graph", str(graph),
                             "--graph-url", GRAPH_URL,
                             "--allow", os.path.join(VM, "avc-allow.txt"),
                             "--known-units", os.path.join(VM, "known-failed-units.txt"),
                             *extra])


def run_hop_check(d, graph, before="1" * 32, start="v2.7.2"):
    return run_check(d, graph, "--start", start, "--digest", DIGEST, "--boot-before", before)


def boots(*rows):
    """avc.txt of these boots, (digit of the id, denials), the last one runs."""
    return "".join("## boot %d %s audit-lines=9\n%s" % (
        n - len(rows) + 1, digit * 32, "".join(x + "\n" for x in denials))
        for n, (digit, denials) in enumerate(rows))


def test_the_boot_before_the_hop_is_the_boot_id_of_proc(tmp_path, capsys):
    """/proc/sys/kernel/random/boot_id has dashes, journalctl none."""
    d, graph = evidence(tmp_path, hop=True)
    assert run_hop_check(d, graph, "11111111-1111-1111-1111-111111111111\n") == 0
    assert "PASS boots              1 hop (v2.7.2 -> v2.7.3), 1 boot since %s: %s" % (
        "1" * 12, "2" * 12) in capsys.readouterr().out


@pytest.mark.parametrize("rows,want", [
    # a crash after the hop; what the candidate's first boot denied counts
    ([("1", []), ("2", [AVC_OTHER]), ("3", [])], ["FAIL boots", "3" * 12, "FAIL avc"]),
    ([("1", []), ("2", []), ("3", [])], ["FAIL boots", "2 boots", "3" * 12]),
    ([("0", []), ("1", [])], ["FAIL boots", "0 boots"]),
    # nothing to count from
    ([("2", []), ("3", [])], ["FAIL boots", "not in the journal"]),
])
def test_a_hop_has_one_boot(tmp_path, capsys, rows, want):
    d, graph = evidence(tmp_path, hop=True)
    (d / "avc.txt").write_text(boots(*rows))
    assert run_hop_check(d, graph) == 1
    out = capsys.readouterr().out
    assert [x for x in want if x not in out] == [], out


def test_a_hop_without_the_boot_before_it_fails(tmp_path, capsys):
    d, graph = evidence(tmp_path, hop=True)
    assert run_hop_check(d, graph, "") == 1
    assert "FAIL boots" in capsys.readouterr().out


@pytest.mark.parametrize("before,rows,want", [
    ("2", [("1", []), ("2", [])], "PASS boots              no hop, 0 boots since " + "2" * 12),
    ("1", [("1", []), ("2", [])], "FAIL boots              no hop, 1 boot since " + "1" * 12),
    ("9", [("1", []), ("2", [])], "FAIL boots"),
    ("", [("1", []), ("2", [])], "FAIL boots"),
])
def test_an_install_has_no_boot_after_its_own(tmp_path, capsys, before, rows, want):
    d, graph = evidence(tmp_path)
    (d / "avc.txt").write_text(boots(*rows))
    assert run_check(d, graph, "--boot-before", before * 32) == int(want.startswith("FAIL"))
    assert want in capsys.readouterr().out


TWO_HOPS = [{"from": "v2.7.1", "to": "v2.7.2", "result": "ok"},
            {"from": "v2.7.2", "to": "v2.7.3", "result": "replanned"},
            {"from": "v2.7.2", "to": "v2.7.3", "result": "ok"}]


@pytest.mark.parametrize("rows,result", [
    # the release between is not the candidate: its denials only warn
    ([("1", []), ("2", [AVC_OTHER]), ("3", [])], 0),
    ([("1", []), ("2", []), ("3", [AVC_OTHER])], 1),
    ([("1", []), ("2", [])], 1),
    ([("1", []), ("2", []), ("3", []), ("4", [])], 1),
])
def test_a_path_has_one_boot_per_hop(tmp_path, capsys, rows, result):
    d, graph = evidence(tmp_path, hop=True)
    edit(d, "status.json", lambda s: s["state"].update(history=TWO_HOPS))
    (d / "avc.txt").write_text(boots(*rows))
    assert run_hop_check(d, graph, start="v2.7.1") == result, capsys.readouterr().out


@pytest.mark.parametrize("start,history,rows", [
    # the two hops of one lab run, each from golden disks: the boot of the
    # install, the cold start, and then one boot per hop
    ("v2.7.2", TWO_HOPS[2:], [("0", []), ("1", []), ("2", [])]),
    ("v2.7.1", TWO_HOPS, [("0", []), ("1", []), ("2", []), ("3", [])]),
])
def test_each_hop_from_golden_disks_is_counted_from_its_cold_start(tmp_path, capsys, start, history, rows):
    d, graph = evidence(tmp_path, hop=True)
    edit(d, "status.json", lambda s: s["state"].update(history=history))
    (d / "avc.txt").write_text(boots(*rows))
    assert run_hop_check(d, graph, before="1" * 32, start=start) == 0, capsys.readouterr().out
    assert run_hop_check(d, graph, before="0" * 32, start=start) == 1
    (d / "avc.txt").write_text(boots(*rows, ("4", [])))         # a crash after it
    assert run_hop_check(d, graph, before="1" * 32, start=start) == 1


@pytest.mark.parametrize("start,history", [
    ("v2.7.2", []),
    ("v2.7.0", TWO_HOPS),                   # it did not start there
    ("v2.7.1", [TWO_HOPS[0], dict(TWO_HOPS[2], **{"from": "v2.7.0"})]),
])
def test_the_hops_go_from_the_start_to_the_candidate(tmp_path, capsys, start, history):
    d, graph = evidence(tmp_path, hop=True)
    edit(d, "status.json", lambda s: s["state"].update(history=history))
    assert run_hop_check(d, graph, start=start) == 1
    assert "FAIL boots" in capsys.readouterr().out


def test_denials_that_could_not_be_read_fail(tmp_path, capsys):
    d, graph = evidence(tmp_path)
    (d / "avc.txt.err").write_text("boot 0: exit 255\n")
    assert run_check(d, graph) == 1
    assert "FAIL avc" in capsys.readouterr().out


@pytest.mark.parametrize("units,result,label", [
    ("k4all-cni-firewalld.path    loaded failed failed K4All - Watch\n"
     "k4all-cni-firewalld.service loaded failed failed K4All - Open\n", 0, "WARN systemd"),
    ("k4all-cni-firewalld.service loaded failed failed K4All - Open\n"
     "kubelet.service loaded failed failed kubelet\n", 1, "FAIL systemd"),
])
def test_known_failed_units_only_warn(tmp_path, capsys, units, result, label):
    d, graph = evidence(tmp_path)
    (d / "failed-units.txt").write_text(units)
    assert run_check(d, graph) == result
    assert label in capsys.readouterr().out


@pytest.mark.parametrize("lost", [
    lambda d: (d / "failed-units.txt").unlink(),
    lambda d: (d / "failed-units.txt.err").write_text("exit 255\n"),   # collect.sh: ssh failed
])
def test_failed_units_that_could_not_be_read_fail(tmp_path, capsys, lost):
    d, graph = evidence(tmp_path)
    lost(d)
    assert run_check(d, graph) == 1
    assert "FAIL systemd" in capsys.readouterr().out


def test_a_known_failure_fixed_in_a_release_fails_from_that_release(tmp_path, capsys):
    """#212 is fixed in v2.7.4: its failed units are known only before it."""
    d, graph = evidence(tmp_path, version="v2.7.4")
    (d / "failed-units.txt").write_text(
        "k4all-cni-firewalld.path    loaded failed failed K4All - Watch\n")
    assert node_checks.main(["check", str(d), "--version", "v2.7.4", "--graph", str(graph),
                             "--graph-url", GRAPH_URL,
                             "--allow", os.path.join(VM, "avc-allow.txt"),
                             "--known-units", os.path.join(VM, "known-failed-units.txt")]) == 1
    assert "FAIL systemd" in capsys.readouterr().out


@pytest.mark.parametrize("version,applies", [
    ("v2.7.3", True), ("v2.6.7", True), ("v2.7.4", False), ("v2.8.0", False),
    ("v2.7.4-rc.1", False), ("main", True), ("", True),
])
def test_before_rules_apply_to_older_releases(tmp_path, version, applies):
    path = tmp_path / "known.txt"
    path.write_text("# a comment\nbefore v2.7.4: ^fixed\\.service\n^always\\.service\n")
    rules = node_checks.load_allow(str(path), version)
    assert any(r.search("fixed.service") for r in rules) is applies
    assert any(r.search("always.service") for r in rules)


UNITS_V273 = ("k4all-cni-firewalld.path    loaded failed failed K4All - Watch\n"
              "kubelet.service loaded failed failed kubelet\n")


@pytest.mark.parametrize("version,out,err", [
    # The start release of a hop installs with its own known bug (#212).
    ("v2.7.3", ["kubelet.service"], ["k4all-cni-firewalld.path"]),
    # From the release of the fix it is no longer known.
    ("v2.7.4", ["k4all-cni-firewalld.path", "kubelet.service"], []),
])
def test_units_splits_known_failed_units_by_release(capsys, monkeypatch, version, out, err):
    monkeypatch.setattr("sys.stdin", io.StringIO(UNITS_V273))
    assert node_checks.main(["units", os.path.join(VM, "known-failed-units.txt"),
                             "--version", version]) == 0
    got = capsys.readouterr()
    assert [x.split()[0] for x in got.out.splitlines()] == out
    assert [x.split()[1] for x in got.err.splitlines()] == err


def edit(d, name, change):
    path = d / name
    data = json.loads(path.read_text())
    change(data)
    path.write_text(json.dumps(data))


def test_checks_pass_on_a_healthy_node(tmp_path, capsys):
    d, graph = evidence(tmp_path)
    assert run_check(d, graph) == 0, capsys.readouterr().out


def test_checks_pass_after_a_hop(tmp_path, capsys):
    d, graph = evidence(tmp_path, hop=True)
    assert run_hop_check(d, graph) == 0, capsys.readouterr().out


@pytest.mark.parametrize("count,result", [("1", 0), ("3", 1)])
def test_checks_count_the_nodes_of_the_cluster(tmp_path, capsys, count, result):
    d, graph = evidence(tmp_path)
    assert run_check(d, graph, "--nodes", count) == result
    assert ("1 nodes in the cluster, expected 3" in capsys.readouterr().out) == bool(result)


def test_avc_of_a_gated_boot_fails(tmp_path, capsys):
    d, graph = evidence(tmp_path)
    (d / "avc.txt").write_text(boots(("1", [AVC_OTHER]), ("2", [])))
    assert node_checks.main(["check", str(d), "--version", "v2.7.3", "--graph",
                             str(graph), "--allow",
                             os.path.join(VM, "avc-allow.txt")]) == 1
    out = capsys.readouterr().out
    assert "FAIL avc" in out and 'comm="cat"' in out


# The denials avc-allow.txt accepts, as the journal of a node has them.
AVC_HOSTNAMED = ('2026-12-09T01:16:37+00:00 kube-bootstrap-x audit[2475]: AVC avc:  denied  '
                 '{ unlink } for  pid=2475 comm="systemd-hostnam" name="default-hostname" '
                 'dev="tmpfs" ino=777 scontext=system_u:system_r:systemd_hostnamed_t:s0 '
                 'tcontext=system_u:object_r:init_var_run_t:s0 tclass=file permissive=0')

# bootc's SELinux probe on a node that k4all-upgrade's agent upgrades: the four
# records of one of its chcon, from the lab's hop to v2.8.0 (run 51521223874).
_PROBE = "2026-12-24T06:28:10+00:00 kube-bootstrap-x "
_MAC_ADMIN = ('avc:  denied  { mac_admin } for  pid=19686 comm="chcon" capability=33  '
              'scontext=system_u:system_r:unconfined_service_t:s0 '
              'tcontext=system_u:system_r:unconfined_service_t:s0 tclass=capability2 permissive=0')
_BAD_LABEL = 'op=setxattr invalid_context="system_u:object_r:invalid_bootcinstall_testlabel_t:s0"'
BOOTC_PROBE = [_PROBE + "audit[19686]: AVC " + _MAC_ADMIN,
               _PROBE + "audit: SELINUX_ERR " + _BAD_LABEL,
               _PROBE + "kernel: audit: type=1400 audit(1798093690.041:5102): " + _MAC_ADMIN,
               _PROBE + "kernel: audit: type=1401 audit(1798093690.041:5102): " + _BAD_LABEL]


@pytest.mark.parametrize("line,allowed", [
    *((line, True) for line in BOOTC_PROBE),
    (BOOTC_PROBE[0].replace("{ mac_admin }", "{ mac_override }"), False),
    (BOOTC_PROBE[0].replace("scontext=system_u:system_r:unconfined_service_t",
                            "scontext=system_u:system_r:container_t"), False),
    (BOOTC_PROBE[0].replace('comm="chcon"', 'comm="cp"'), False),
    (BOOTC_PROBE[1].replace("invalid_bootcinstall_testlabel_t", "k4all_missing_t"), False),
    (BOOTC_PROBE[1].replace("op=setxattr", "op=security_compute_sid"), False),
    (AVC_ALLOWED, True),
    (AVC_ALLOWED.replace("qemu-kvm", "qemu-img"), True),
    (AVC_HOSTNAMED, True),
    (AVC_HOSTNAMED.replace("{ unlink }", "{ write }"), False),
    (AVC_OTHER, False),
])
def test_allow_list(line, allowed):
    rules = node_checks.load_allow(os.path.join(VM, "avc-allow.txt"))
    assert any(r.search(line) for r in rules) is allowed


def unknown(line, label="k4all_missing_t"):
    return line.replace("invalid_bootcinstall_testlabel_t", label)


@pytest.mark.parametrize("change,result", [
    (lambda line: line, "PASS"),
    (lambda line: line.replace("unconfined_service_t", "container_t"), "WARN"),
    (lambda line: line.replace("mac_admin", "sys_admin"), "WARN"),
])
def test_only_bootc_s_own_probe_is_no_warning(tmp_path, capsys, change, result):
    d, graph = evidence(tmp_path, hop=True)
    (d / "avc.txt").write_text(boots(("1", [change(x) for x in BOOTC_PROBE]), ("2", [])))
    assert run_hop_check(d, graph) == 0
    out = capsys.readouterr().out
    [row] = [x for x in out.splitlines() if "avc " in x and "boot -1" in x]
    assert row.startswith(result + " avc")
    assert "2 denials" in row and "selinux-label" not in out


@pytest.mark.parametrize("fails,result", [(False, "WARN"), (True, "FAIL")])
@pytest.mark.parametrize("boot", ["-1", "0"])       # before the candidate, and gated
def test_a_label_the_policy_does_not_know_is_shown(tmp_path, capsys, monkeypatch, fails, result, boot):
    monkeypatch.setattr(node_checks, "UNKNOWN_LABEL_FAILS", fails)
    d, graph = evidence(tmp_path, hop=True)
    rows = [BOOTC_PROBE[1], unknown(BOOTC_PROBE[1]), unknown(BOOTC_PROBE[3]), unknown(BOOTC_PROBE[1], "other_t")]
    (d / "avc.txt").write_text(boots(("1", rows if boot == "-1" else []), ("2", rows if boot == "0" else [])))
    assert run_hop_check(d, graph) == int(fails)
    out = capsys.readouterr().out
    [row] = [x for x in out.splitlines() if "selinux-label" in x]
    assert row.startswith(result + " selinux-label ") and "boot %s (" % boot in row
    assert "3 records" in row
    assert "system_u:object_r:k4all_missing_t:s0, system_u:object_r:other_t:s0" in row
    assert "testlabel" not in row and rows[1] in out
    # they are no denials: a gated boot fails for those only
    assert not [x for x in out.splitlines() if x.startswith("FAIL avc")]


DENIED, LABELS = BOOTC_PROBE[::2], BOOTC_PROBE[1::2]


@pytest.mark.parametrize("rows,why", [
    (BOOTC_PROBE, None),
    ([DENIED[0], LABELS[1]], None),                 # each of the two is in one copy only
    ([*DENIED, *map(unknown, LABELS)], "a label that is not on it"),
    ([*BOOTC_PROBE, unknown(LABELS[0])], "a label that is not on it"),
    ([*BOOTC_PROBE, unknown(LABELS[0], "").replace("system_u:object_r::s0", "")], "a label that is not on it"),
    (DENIED, "no record names the label"),
    # The kernel's own copy is limited in rate, and may lose one record of a pair:
    # so on 5 of 14 nodes of the lab's hops. The other copy is whole.
    ([*BOOTC_PROBE[:3], *BOOTC_PROBE[:2]], None),
    # A second chcon, whose label is lost.
    ([*BOOTC_PROBE, DENIED[0]], "more denials than records"),
    ([DENIED[1], LABELS[1], DENIED[1]], "more denials than records"),
])
@pytest.mark.parametrize("boot", ["-1", "0"])
def test_a_denied_label_is_allowed_only_when_the_boot_names_bootc_s_alone(tmp_path, capsys, rows, why, boot):
    """The denial does not say which label. As without the rule: red on a gated boot."""
    d, graph = evidence(tmp_path, hop=True)
    (d / "avc.txt").write_text(boots(("1", rows if boot == "-1" else []), ("2", rows if boot == "0" else [])))
    assert run_hop_check(d, graph) == int(bool(why) and boot == "0")
    [row] = [x for x in capsys.readouterr().out.splitlines() if " avc " in x and "boot %s (" % boot in x]
    assert row.startswith("PASS" if not why else "FAIL" if boot == "0" else "WARN")
    assert (" 0 allowed" in row) == bool(why) and (why or "") in row


def test_a_label_of_another_boot_says_nothing_about_a_denial(tmp_path):
    d, graph = evidence(tmp_path, hop=True)
    (d / "avc.txt").write_text(boots(("1", LABELS), ("2", DENIED)))
    assert run_hop_check(d, graph) == 1


def test_avc_check_needs_audit_records(tmp_path, capsys):
    d, graph = evidence(tmp_path)
    (d / "avc.txt").write_text("## boot 0 %s audit-lines=0\n" % ("2" * 32))
    assert run_check(d, graph) == 1
    assert "no audit records" in capsys.readouterr().out


@pytest.mark.parametrize("name,change,label", [
    ("pods.json", lambda p: p["items"].append(pod("early", "10.85.0.4")), "FAIL crio-bridge"),
    ("pods.json", lambda p: p["items"].append(pod("slow", "10.100.0.9", ready=False)),
     "FAIL pods"),
    ("releasemanifest.json",
     lambda rm: rm["status"]["components"]["calico"].update(state="Failed"), "FAIL components"),
    ("releasemanifest.json",
     lambda rm: rm["status"]["components"]["calico"].update(installedVersion="v3.32.4"),
     "FAIL components"),
    ("releasemanifest.json",
     lambda rm: rm["status"]["components"]["kube-vip"].update(state="Installed"),
     "FAIL components"),
    ("releasemanifest.json",
     lambda rm: rm["spec"]["components"]["calico"].update(version="v3.32.4"), "FAIL manifest"),
    ("releasemanifest.json",
     lambda rm: rm["status"].update(conditions=[{"type": "DowngradeRefused",
                                                  "status": "True"}]), "FAIL conditions"),
    ("status.json", lambda s: s.update(version="v2.7.2"), "FAIL release"),
    ("status.json", lambda s: s.update(state={"phase": "SYNC", "hold": {"reason": "x"}}),
     "FAIL upgrade-status"),
    ("nodes.json", lambda n: n["items"][0]["status"]["nodeInfo"].update(
        kubeletVersion="v1.36.6"), "FAIL node"),
    ("operator-deploy.json", lambda o: o["spec"]["template"]["spec"]["containers"][0].update(
        image="ghcr.io/gpillon/k4all-operator:v0.7.0"), "FAIL manifest"),
])
def test_checks_fail(tmp_path, capsys, name, change, label):
    d, graph = evidence(tmp_path)
    edit(d, name, change)
    assert run_check(d, graph) == 1
    assert label in capsys.readouterr().out


@pytest.mark.parametrize("config", [
    "mode: manual\n",
    "mode: auto\ngraphUrl: %s\n" % GRAPH_URL,
    "mode: manual\ngraphUrl: https://github.com/gpillon/k4all/releases/latest/download/x\n",
])
def test_checks_need_the_test_graph_in_mode_manual(tmp_path, capsys, config):
    d, graph = evidence(tmp_path)
    (d / "upgrade-config.yaml").write_text(config)
    assert run_check(d, graph) == 1
    assert "FAIL upgrade-config" in capsys.readouterr().out


def test_hop_check_needs_the_candidate_image_and_commit(tmp_path, capsys):
    d, graph = evidence(tmp_path)
    assert run_check(d, graph, "--start", "v2.7.2", "--digest", "sha256:" + "cd" * 32) == 1
    out = capsys.readouterr().out
    assert "FAIL image" in out and "FAIL upgrade-status" in out


def test_settled_waits_for_components_and_pods(tmp_path, capsys):
    d, _ = evidence(tmp_path)
    assert node_checks.main(["settled", str(d)]) == 0
    edit(d, "releasemanifest.json",
         lambda rm: rm["status"]["components"]["calico"].update(state="Upgrading"))
    assert node_checks.main(["settled", str(d)]) == 1
    assert "calico=Upgrading" in capsys.readouterr().out


@pytest.mark.parametrize("generation, ready, code", [
    (3, {"type": "Ready", "status": "True", "observedGeneration": 2}, 1),      # the sync to v2.8.4
    (3, {"type": "Ready", "status": "True", "observedGeneration": 3}, 0),
    (3, {"type": "Ready", "status": "True"}, 0),                               # nothing to compare
    (3, {"type": "Other", "status": "True", "observedGeneration": 2}, 0)])
def test_settled_waits_until_the_operator_has_seen_the_last_change(tmp_path, capsys, generation, ready, code):
    d, _ = evidence(tmp_path)

    def change(rm):
        rm.setdefault("metadata", {})["generation"] = generation
        rm["status"]["conditions"] = [ready]
    edit(d, "releasemanifest.json", change)
    assert node_checks.main(["settled", str(d)]) == code
    assert ("the operator to see the last change" in capsys.readouterr().out) == (code == 1)


def test_settled_waits_until_no_pod_is_on_the_crio_bridge(tmp_path, capsys):
    # Every pod can run and be ready before the handover
    # (k4all-crio-bridge-handover.service) moves the early ones. A slow lab
    # showed it.
    d, _ = evidence(tmp_path)
    edit(d, "pods.json", lambda p: p["items"].append(pod("early", "10.85.0.4")))
    assert node_checks.main(["settled", str(d)]) == 1
    assert "10.85.0.4" in capsys.readouterr().out


def launcher(name, **changes):
    """A pod that KubeVirt made for a migration of the guest, as in the lab run 51893845161."""
    made = pod(name, "10.100.0.7")
    made["metadata"]["labels"] = {"kubevirt.io": "virt-launcher", "kubevirt.io/created-by": "u1",
                                  "kubevirt.io/migrationJobUID": "f64df281-7268-466f-90e5-0aafaaf367c6"}
    made["metadata"].update(changes.pop("metadata", {}))
    made["status"].update(changes)
    return made


NO_NAME = {"kubevirt.io": "virt-launcher", "kubevirt.io/migrationJobUID": "x"}
# virt-handler was being replaced on that node, and KubeVirt tried another one 18 s later.
REFUSED = {"phase": "Failed", "reason": "UnexpectedAdmissionError", "containerStatuses": None, "message":
           "Pod was rejected: Allocate failed due to no healthy devices present; cannot allocate "
           "unhealthy devices devices.kubevirt.io/tun, which is unexpected"}


def test_a_migration_that_a_node_refused_leaves_a_pod_that_nobody_waits_for(tmp_path, capsys):
    d, graph = evidence(tmp_path)
    edit(d, "pods.json", lambda p: p["items"].extend([launcher("js4p9", **REFUSED), launcher("rz6l4")]))
    assert run_check(d, graph) == 0
    lines = [line for line in capsys.readouterr().out.splitlines() if line.split()[1] == "pods"]
    assert [line.split()[0] for line in lines] == ["PASS", "WARN"]
    assert "5 pods" in lines[0] and "ns/js4p9" in lines[1] and "k4all-operator #205" in lines[1] and "rz6l4" not in lines[1]
    assert node_checks.main(["settled", str(d)]) == 0


@pytest.mark.parametrize("refused, other", [
    (launcher("bad", **REFUSED), None),                                         # the guest runs nowhere
    (launcher("bad", **REFUSED), launcher("good", containerStatuses=[{"ready": False}])),
    (launcher("bad", **REFUSED), launcher("good", phase="Succeeded")),
    (launcher("bad", **REFUSED), launcher("good", metadata={"namespace": "another"})),
    # one that is ready is not the whole pod
    (launcher("bad", **REFUSED), launcher("good", containerStatuses=[{"ready": True}, {"ready": False}])),
    # another guest, with the same host name
    (launcher("bad", **REFUSED), launcher("good", metadata={"labels": {
        "kubevirt.io": "virt-launcher", "kubevirt.io/created-by": "u2", "vm.kubevirt.io/name": "guest"}})),
    (launcher("bad", **dict(REFUSED, reason="Evicted")), launcher("good")),     # another reason
    (launcher("bad", **dict(REFUSED, phase="Pending")), launcher("good")),
    (launcher("bad", **dict(REFUSED, containerStatuses=[{"ready": False}])), launcher("good")),  # it ran
    (launcher("bad", metadata={"labels": {"kubevirt.io/created-by": "u1", "kubevirt.io": "virt-launcher"}},
              **REFUSED), launcher("good")),                                    # no migration's
    (launcher("bad", metadata={"labels": {"kubevirt.io/migrationJobUID": "x", "kubevirt.io/created-by": "u1"}},
              **REFUSED), launcher("good")),                                    # not KubeVirt's
    # what cannot be read
    (launcher("bad", **dict(REFUSED, reason=None)), launcher("good")),
    (launcher("bad", **REFUSED), launcher("good", containerStatuses=None)),
    (launcher("bad", **REFUSED), launcher("good", metadata={"labels": None})),
    (launcher("bad", metadata={"labels": NO_NAME}, **REFUSED), launcher("good", metadata={"labels": NO_NAME})),
])
def test_any_other_failed_pod_is_red(tmp_path, capsys, refused, other):
    d, graph = evidence(tmp_path)
    edit(d, "pods.json", lambda p: p["items"].extend([refused] + ([other] if other else [])))
    assert run_check(d, graph) == 1
    assert re.search(r"FAIL pods .*ns/bad ", capsys.readouterr().out)
    assert node_checks.main(["settled", str(d)]) == 1


PRUNE = {
    "image-prune-timer.txt": "enabled\n",
    "image-prune-unit.txt": "Result=success\nExecMainStatus=0\n"
                            "idle: no hop has finished on this node\n",
    "image-prune.txt": "90 images, 1 unused, 1 of them due (asked for now); ...\n"
                       "would remove quay.io/x/old:v1, quay.io/x/old@sha256:aa "
                       "[0ld1d] (12 MiB)\n",
    "static-images.txt": "    image: registry.k8s.io/etcd:3.7.0-0\n",
    "pods.json": json.dumps({"items": [{
        "spec": {"nodeName": "n1", "containers": [{"image": "quay.io/x/new:v2"}]}}]}),
    "nodes.json": json.dumps({"items": [{}]}),
}


def prune_check(tmp_path, version="v2.8.0", **changes):
    files = dict(PRUNE, **{k.replace("__", ".").replace("_", "-"): v
                           for k, v in changes.items()})
    for name, text in files.items():
        if text is not None:
            (tmp_path / name).write_text(text)
    rep = node_checks.Report()
    node_checks.check_image_prune(rep, str(tmp_path), version)
    return rep.failed


def test_image_prune_is_checked_from_v280(tmp_path):
    empty = dict.fromkeys(("image_prune_timer__txt", "image_prune_unit__txt",
                           "image_prune__txt"))
    assert prune_check(tmp_path, "v2.7.8", **empty) == 0    # does not have it
    assert prune_check(tmp_path, "v2.8.0-rc.1", **empty) == 1
    assert prune_check(tmp_path, "v2.8.0-rc.1") == 0


@pytest.mark.parametrize("changes", [
    {"image_prune_timer__txt": "disabled\n"},
    {"image_prune_unit__txt": "Result=exit-code\nExecMainStatus=1\n"},
    {"image_prune_unit__txt": "Result=success\nExecMainStatus=0\n"
                              "skipped, nothing removed: crictl: rc 1\n"},
    {"image_prune__txt": "REFUSED, nothing removed: crictl: rc 1\n"},
    {"pods__json": None},
])
def test_image_prune_check_fails_when_it_does_not_run(tmp_path, changes):
    assert prune_check(tmp_path, **dict({"static_images__txt": None}, **changes)) == 1


@pytest.mark.parametrize("line, pod", [
    ("quay.io/x/new:v2 [1d]", {}),
    ("quay.io/x/new:v2, quay.io/x/new@sha256:bb [1d]", {}),
    ("registry.k8s.io/etcd:3.7.0-0 [1d]", {}),
    ("docker.io/library/nginx:latest [1d]", {"spec": {"containers": [{"image": "nginx"}]}}),
    ("docker.io/x/y@sha256:cc [1d]", {"spec": {"initContainers": [{"image": "x/y:1@sha256:cc"}]}}),
    ("no name [abc123]", {"status": {"containerStatuses": [{"imageID": "abc123"}]}}),
])
def test_image_prune_check_fails_on_an_image_a_pod_names(tmp_path, line, pod):
    text = "9 images, 1 unused, ...\nwould remove %s (1 MiB)\n" % line
    pods = json.loads(PRUNE["pods.json"])
    pods["items"].append(pod)
    assert prune_check(tmp_path, image_prune__txt=text, pods__json=json.dumps(pods)) == 1


def test_image_prune_check_reads_the_pods_of_its_own_node(tmp_path):
    pods = json.loads(PRUNE["pods.json"])
    pods["items"].append({"spec": {"nodeName": "n2",
                                   "containers": [{"image": "quay.io/x/old:v1"}]}})
    files = {"pods__json": json.dumps(pods), "nodes__json": json.dumps({"items": [{}, {}]})}
    assert prune_check(tmp_path, node_user__txt="system:node:n1", **files) == 0
    assert prune_check(tmp_path, node_user__txt="system:node:n2", **files) == 1


# --- k4all-cni-switch check, from v2.8.0 (k4all#311) --------------------------

CNI_CHECK = {"version": 1, "cni": ["calico"], "leftovers": [],
             "bootID": "5b0f3a52-9d0c-4d1e-8a35-0c8f5d3a1e11", "firewalld": "off",
             "switch": {"id": "", "from": "", "cleaned": False, "rebooted": False}}


def cni_evidence(tmp_path, release="v2.8.0", result=CNI_CHECK, **change):
    """A healthy node on ``release`` with what `k4all-cni-switch check`
    printed there (collect.sh: cni-switch.txt)."""
    d, graph = evidence(tmp_path, version=release)
    manifest = copy.deepcopy(IMAGE_MANIFEST)
    manifest["spec"]["osImage"]["imageTag"] = release
    (d / "image-release.yaml").write_text(yaml.safe_dump(manifest))
    edit(d, "clusterconfig.json",
         lambda cc: cc.update(spec={"networking": {"cni": {"type": "calico"}}}))
    # what the other check from v2.8.0 reads (the image prune)
    for name, text in PRUNE.items():
        if not name.endswith(".json"):
            (d / name).write_text(text)
    edit(d, "pods.json", lambda p: p["items"][0]["spec"].update(
        nodeName="node", containers=[{"image": "quay.io/x/new:v2"}]))
    if result is not None:
        (d / "cni-switch.txt").write_text(
            "K4ALL-RESULT %s\n" % json.dumps(dict(result, **change)))
    return d, graph


def run_check_of(d, graph, version):
    return node_checks.main(["check", str(d), "--version", version, "--graph", str(graph),
                             "--graph-url", GRAPH_URL,
                             "--allow", os.path.join(VM, "avc-allow.txt"),
                             "--known-units", os.path.join(VM, "known-failed-units.txt"),
                             "--boot-before", "2" * 32])


@pytest.mark.parametrize("version", ["v2.8.0", "v2.8.0-rc.1", "v2.9.0"])
def test_a_fresh_node_runs_its_cni_and_has_nothing_of_another(tmp_path, capsys, version):
    d, graph = cni_evidence(tmp_path, release=version)
    out = (run_check_of(d, graph, version), capsys.readouterr().out)
    assert out[0] == 0 and "PASS cni-switch" in out[1], out[1]


@pytest.mark.parametrize("change,word", [
    ({"leftovers": ["/opt/cni/bin/cilium-cni"]}, "/opt/cni/bin/cilium-cni"),
    ({"cni": ["cilium"]}, "the ClusterConfig says calico"),
    ({"cni": ["calico", "cilium"]}, "calico and cilium"),
    ({"cni": []}, "no CNI"),
    ({"switch": {"id": "1a2b3c4d", "from": "calico", "cleaned": True,
                 "rebooted": True}}, "1a2b3c4d"),
    ({"version": 2}, "no result of version 1"),
    ({"error": "NotRoot", "message": "must run as root"}, "NotRoot"),
])
def test_the_cni_switch_check_fails(tmp_path, capsys, change, word):
    d, graph = cni_evidence(tmp_path, **change)
    assert run_check_of(d, graph, "v2.8.0") == 1
    out = capsys.readouterr().out
    assert "FAIL cni-switch" in out and word in out


def test_a_v2_8_0_node_without_the_tool_fails(tmp_path, capsys):
    d, graph = cni_evidence(tmp_path, result=None)
    (d / "cni-switch.txt").write_text("")
    (d / "cni-switch.txt.err").write_text("sudo: k4all-cni-switch: command not found\nexit 1\n")
    assert run_check_of(d, graph, "v2.8.0") == 1
    out = capsys.readouterr().out
    assert "FAIL cni-switch" in out and "command not found" in out


@pytest.mark.parametrize("version", ["v2.7.8", "v2.7.3"])
def test_older_releases_have_no_cni_switch_check(tmp_path, capsys, version):
    """The tool is in the image from v2.8.0: a hop's start or an older
    release under test is not asked for it."""
    d, graph = cni_evidence(tmp_path, release=version, result=None)
    out = (run_check_of(d, graph, version), capsys.readouterr().out)
    assert out[0] == 0 and "cni-switch" not in out[1], out[1]


def test_collect_saves_the_cni_switch_check():
    with open(os.path.join(VM, "collect.sh"), encoding="utf-8") as fh:
        assert "grab cni-switch.txt sudo k4all-cni-switch check\n" in fh.read()


# ---------------------------------------------------------------------------
# The sync job: a cluster patch (k4all#300)
# ---------------------------------------------------------------------------
# What the checks read of the sync is what ticket M3 of k4all#300 puts in
# k4all-upgrade: the plan line, `status --json`, clusterSync in state.json.
PATCH = "v2.8.1"
IMAGE_RELEASE = "v2.8.0"
PATCH_MANIFEST = {"kind": "ReleaseManifest", "spec": {
    "osImage": {"imageTag": PATCH},
    "components": dict(copy.deepcopy(IMAGE_MANIFEST["spec"]["components"]),
                       **{"k4all-operator": {"type": "manifest", "version": "v0.8.1"}})}}
BOOT = "0f0e0d0c-0b0a-0908-0706-050403020100"


def sync_graph_doc(manifest_bytes, **entry):
    """A published graph with v2.8.0 and the cluster patch v2.8.1."""
    base = {"version": "v2.7.8", "kind": "patch", "minFrom": "v2.7.2",
            "kubernetes": "1.36.8", "crio": "1.36", "fedora": 45}
    patch = {"version": PATCH, "imageRelease": IMAGE_RELEASE,
             "manifest": "https://github.com/gpillon/k4all/releases/download/"
                         "v2.8.1/k4all-release.yaml",
             "manifestSha256": hashlib.sha256(manifest_bytes).hexdigest(),
             "blocked": False, "notes": "a cluster patch"}
    patch.update(entry)
    return {"schema": 1, "image": "ghcr.io/gpillon/k4all-bootc",
            "releases": [base, dict(base, version=IMAGE_RELEASE, kind="minor",
                                    minFrom="v2.7.8")],
            "clusterPatches": [patch]}


def patch_manifest_bytes():
    return yaml.safe_dump(PATCH_MANIFEST).encode()


def test_the_sync_graph_is_the_one_a_cluster_on_the_image_release_syncs():
    manifest = patch_manifest_bytes()
    doc = sync_graph_doc(manifest)
    assert vm_graph.sync_graph(ku, doc, PATCH, IMAGE_RELEASE, manifest) == doc
    served = vm_graph.sync_graph(ku, doc, PATCH, IMAGE_RELEASE, manifest,
                                 "http://10.0.2.2:8099/k4all-release.yaml")
    entry, = served["clusterPatches"]
    # the runner serves the manifest; the sha256 still binds it to the graph
    assert entry["manifest"] == "http://10.0.2.2:8099/k4all-release.yaml"
    assert entry["manifestSha256"] == doc["clusterPatches"][0]["manifestSha256"]
    assert served["releases"] == doc["releases"]
    assert doc["clusterPatches"][0]["manifest"].startswith("https://github.com/")


def _newer_release(doc):
    doc["releases"].append(dict(doc["releases"][-1], version="v2.8.2", kind="patch",
                                minFrom="v2.8.0"))


class TakesAPrereleaseOnlyByName:
    """k4all-upgrade with the rule "a prerelease cluster patch is taken only
    by name": its entries say `prerelease`, and next_cluster_patch, what a
    cluster takes by itself, skips them. A tool that has the rule already
    answers the same through this."""

    def __init__(self, tool):
        self._tool = tool

    def __getattr__(self, name):
        return getattr(self._tool, name)

    def load_cluster_patches(self, *args, **kwargs):
        patches = self._tool.load_cluster_patches(*args, **kwargs)
        for patch in patches:
            patch.prerelease = "-" in patch.version
        return patches

    def next_cluster_patch(self, patches, image_release, cluster_release):
        return self._tool.next_cluster_patch(
            [p for p in patches if not p.prerelease], image_release, cluster_release)


def rehearsal_manifest_bytes(patch):
    return yaml.safe_dump(dict(PATCH_MANIFEST, spec=dict(
        PATCH_MANIFEST["spec"], osImage={"imageTag": patch}))).encode()


@pytest.mark.parametrize("tool", [ku, TakesAPrereleaseOnlyByName(ku)],
                         ids=["the tool of this tree", "only by name"])
@pytest.mark.parametrize("patch", ["v2.8.1-rc.1", "v2.8.3-beta.2"])
def test_the_sync_graph_of_a_rehearsal_is_one_the_tool_takes_by_name(tool, patch):
    # The rehearsal of a cluster patch. No cluster takes a prerelease by
    # itself, so "the patch the tool chooses" is none: the sync job names it
    # (run_sync, `--to`), and the graph must pass for it all the same.
    manifest = rehearsal_manifest_bytes(patch)
    doc = sync_graph_doc(manifest, version=patch)
    assert vm_graph.sync_graph(tool, doc, patch, IMAGE_RELEASE, manifest) == doc
    served = vm_graph.sync_graph(tool, doc, patch, IMAGE_RELEASE, manifest,
                                 "http://10.0.2.2:8099/k4all-release.yaml")
    assert served["clusterPatches"][0]["manifest"] == "http://10.0.2.2:8099/k4all-release.yaml"


@pytest.mark.parametrize("tool", [ku, TakesAPrereleaseOnlyByName(ku)],
                         ids=["the tool of this tree", "only by name"])
def test_the_sync_graph_of_a_rehearsal_still_refuses_what_cannot_sync(tool):
    patch = "v2.8.1-rc.1"
    manifest = rehearsal_manifest_bytes(patch)
    blocked = sync_graph_doc(manifest, version=patch, blocked=True)
    with pytest.raises(ValueError, match="v2.8.1-rc.1 is blocked"):
        vm_graph.sync_graph(tool, blocked, patch, IMAGE_RELEASE, manifest)
    ahead = sync_graph_doc(manifest, version=patch)
    _newer_release(ahead)
    with pytest.raises(ValueError, match=r"a node on v2.8.0 has a hop ahead \(v2.8.2\)"):
        vm_graph.sync_graph(tool, ahead, patch, IMAGE_RELEASE, manifest)
    other = rehearsal_manifest_bytes("v2.8.1")
    with pytest.raises(ValueError, match="manifestSha256 of v2.8.1-rc.1 is "):
        vm_graph.sync_graph(tool, sync_graph_doc(manifest, version=patch), patch,
                            IMAGE_RELEASE, other)


@pytest.mark.parametrize("tool", [ku, TakesAPrereleaseOnlyByName(ku)],
                         ids=["the tool of this tree", "only by name"])
def test_a_final_cluster_patch_is_still_the_one_the_tool_chooses(tool):
    # A rehearsal next to it changes nothing: a cluster takes the final one.
    manifest = patch_manifest_bytes()
    doc = sync_graph_doc(manifest)
    doc["clusterPatches"].append(dict(doc["clusterPatches"][0], version="v2.8.2"))
    with pytest.raises(ValueError, match="a cluster on v2.8.0 would sync v2.8.2, not v2.8.1"):
        vm_graph.sync_graph(tool, doc, PATCH, IMAGE_RELEASE, manifest)


@pytest.mark.parametrize("change, message", [
    (lambda doc: doc["clusterPatches"].clear(), "lists no cluster patch v2.8.1"),
    (lambda doc: doc["clusterPatches"][0].update(blocked=True), "v2.8.1 is blocked"),
    (lambda doc: doc["clusterPatches"][0].update(manifestSha256="ab" * 32),
     "manifestSha256 of v2.8.1 is " + "ab" * 32),
    (lambda doc: doc["clusterPatches"][0].pop("manifest"), "it has no manifest"),
    (lambda doc: doc["clusterPatches"].append(dict(doc["clusterPatches"][0], version="v2.8.2")),
     "a cluster on v2.8.0 would sync v2.8.2, not v2.8.1"),
    # a release with an image comes first: the node would hop
    (_newer_release, r"a node on v2.8.0 has a hop ahead \(v2.8.2\)"),
])
def test_the_sync_graph_refuses_what_the_node_would_not_sync(change, message):
    manifest = patch_manifest_bytes()
    doc = sync_graph_doc(manifest)
    change(doc)
    with pytest.raises(ValueError, match=message):
        vm_graph.sync_graph(ku, doc, PATCH, IMAGE_RELEASE, manifest)


def test_the_sync_graph_refuses_another_image_release_or_manifest():
    manifest = patch_manifest_bytes()
    doc = sync_graph_doc(manifest)
    with pytest.raises(ValueError, match="keeps the image of v2.8.0, not of v2.7.8"):
        vm_graph.sync_graph(ku, doc, PATCH, "v2.7.8", manifest)
    other = yaml.safe_dump(dict(PATCH_MANIFEST, spec=dict(
        PATCH_MANIFEST["spec"], osImage={"imageTag": "v2.8.0"}))).encode()
    with pytest.raises(ValueError, match="not the ReleaseManifest of v2.8.1"):
        vm_graph.sync_graph(ku, sync_graph_doc(other), PATCH, IMAGE_RELEASE, other)


def test_the_sync_command_writes_the_served_graph(tmp_path):
    manifest = tmp_path / "k4all-release.yaml"
    manifest.write_bytes(patch_manifest_bytes())
    source = tmp_path / "graph.json"
    source.write_text(json.dumps(sync_graph_doc(manifest.read_bytes())))
    out = tmp_path / "served.json"
    assert vm_graph.main(["sync", str(source), PATCH, IMAGE_RELEASE, str(manifest),
                          "--manifest-url", "http://10.0.2.2:8099/k4all-release.yaml",
                          "-o", str(out)]) == 0
    assert json.loads(out.read_text())["clusterPatches"][0]["manifest"].startswith("http://10.")
    assert vm_graph.main(["sync", str(source), PATCH, IMAGE_RELEASE, str(manifest)]) == 0
    assert vm_graph.main(["sync", str(source), "v2.8.2", IMAGE_RELEASE, str(manifest)]) == 1


def sync_evidence(tmp_path):
    """The evidence of a node on v2.8.0 whose cluster synced v2.8.1."""
    d, graph = evidence(tmp_path, version=IMAGE_RELEASE)
    manifest = tmp_path / "patch-release.yaml"
    manifest.write_text(yaml.safe_dump(PATCH_MANIFEST))

    def synced(rm):
        rm["spec"]["osImage"]["imageTag"] = PATCH
        rm["spec"]["components"]["k4all-operator"]["version"] = "v0.8.1"
        rm["status"]["components"]["k4all-operator"]["installedVersion"] = "v0.8.1"
    edit(d, "releasemanifest.json", synced)
    edit(d, "operator-deploy.json", lambda o: o["spec"]["template"]["spec"]["containers"][0]
         .update(image="ghcr.io/gpillon/k4all-operator:v0.8.1"))
    image = copy.deepcopy(IMAGE_MANIFEST)
    image["spec"]["osImage"]["imageTag"] = IMAGE_RELEASE
    (d / "image-release.yaml").write_text(yaml.safe_dump(image))
    (d / "state.json").write_text(json.dumps({
        "phase": "IDLE", "current": IMAGE_RELEASE, "hop": None, "pending": [], "hold": None,
        "clusterSync": {"release": PATCH, "imageRelease": IMAGE_RELEASE,
                        "from": IMAGE_RELEASE, "mode": "manual", "phase": "DONE",
                        "applied": True, "waiting": None, "hold": None,
                        "at": "2027-01-16T02:31:07+00:00"},
        "history": [{"from": IMAGE_RELEASE, "to": PATCH, "result": "synced"}]}))
    edit(d, "status.json", lambda s: s.update(
        cluster={"release": PATCH, "syncNode": "k4all-node"}))
    (d / "plan.txt").write_text(
        "v2.8.0 is already the latest reachable release; the cluster runs v2.8.1\n")
    (d / "boot-before-sync.txt").write_text(BOOT + "\n")
    (d / "boot-after-sync.txt").write_text(BOOT + "\n")
    # v2.8.0 has k4all-image-prune: its check runs on the image release
    for name in ("image-prune-timer.txt", "image-prune-unit.txt", "image-prune.txt",
                 "static-images.txt"):
        (d / name).write_text(PRUNE[name])
    # and k4all-cni-switch: a sync switches no CNI
    edit(d, "clusterconfig.json",
         lambda cc: cc.update(spec={"networking": {"cni": {"type": "calico"}}}))
    (d / "cni-switch.txt").write_text("K4ALL-RESULT %s\n" % json.dumps(CNI_CHECK))
    # The node ran the image release from its install on: every boot counts
    (d / "avc.txt").write_text(
        "## boot -1 %s audit-lines=120\n## boot 0 %s audit-lines=80\n%s\n"
        % ("1" * 32, "2" * 32, AVC_ALLOWED))
    return d, graph, manifest


def run_sync_check(d, graph, manifest, *extra, before="2" * 32):
    # As after-install.sh calls it for a sync: no start release, and the boot
    # the sync started on. The sync's own check compares two boot ids; the
    # check of the boots reads the journal.
    return node_checks.main([
        "check", str(d), "--version", IMAGE_RELEASE, "--cluster-patch", PATCH,
        "--patch-manifest", str(manifest), "--graph", str(graph), "--graph-url", GRAPH_URL,
        "--allow", os.path.join(VM, "avc-allow.txt"),
        "--known-units", os.path.join(VM, "known-failed-units.txt"),
        "--boot-before", before, *extra])


@pytest.mark.parametrize("before, rows, result, line", [
    ("2", [("1", []), ("2", [])], 0, "PASS boots              no hop, 0 boots since " + "2" * 12),
    # a reboot during the sync, or after it
    ("2", [("1", []), ("2", []), ("3", [])], 1, "FAIL boots              no hop, 1 boot since " + "2" * 12),
    ("", [("1", []), ("2", [])], 1, "FAIL boots"),
])
def test_a_sync_has_no_boot(tmp_path, capsys, before, rows, result, line):
    d, graph, manifest = sync_evidence(tmp_path)
    (d / "avc.txt").write_text(boots(*rows))
    assert run_sync_check(d, graph, manifest, before=before * 32) == result
    assert line in capsys.readouterr().out


def test_no_job_hops_and_then_syncs(tmp_path):
    # Should one come: it needs one boot per hop and none for the sync, and
    # until the checks count that they refuse, which is red.
    d, graph, manifest = sync_evidence(tmp_path)
    assert run_sync_check(d, graph, manifest, "--start", "v2.7.8", before="1" * 32) == 2


def test_checks_pass_after_a_sync(tmp_path, capsys):
    d, graph, manifest = sync_evidence(tmp_path)
    assert run_sync_check(d, graph, manifest) == 0, capsys.readouterr().out
    out = capsys.readouterr().out
    for line in ("PASS no-reboot", "PASS cluster-sync", "PASS cluster-release",
                 "PASS release            the node runs v2.8.0",
                 "the cluster's ReleaseManifest has the versions of the cluster patch's"):
        assert line in out, line


def test_a_sync_has_no_boot_that_is_not_checked(tmp_path, capsys):
    # No hop came before the sync: a denial of any boot of the node fails.
    d, graph, manifest = sync_evidence(tmp_path)
    (d / "avc.txt").write_text(
        "## boot -1 %s audit-lines=120\n%s\n## boot 0 %s audit-lines=80\n%s\n"
        % ("1" * 32, AVC_OTHER, "2" * 32, AVC_ALLOWED))
    assert run_sync_check(d, graph, manifest) == 1
    assert "FAIL avc" in capsys.readouterr().out


def test_the_checks_of_a_sync_take_the_arguments_of_the_job():
    # The sync has its own arguments: the image release as the version, the
    # cluster patch and its manifest. It names no start release, so the checks
    # of a hop (its history, its boots) do not run for it. The boot to count
    # from is the same argument for every job, after the block.
    with open(os.path.join(VM, "after-install.sh"), encoding="utf-8") as fh:
        script = fh.read()
    start = script.index('if [ "$VM_JOB" = sync ]; then\n    # The node still runs')
    block = script[start:script.index('elif [ "$VM_JOB" != fresh ]; then', start)]
    assert 'CHECK_ARGS=(--version "$VM_START" --cluster-patch "$VM_CANDIDATE"' in block
    assert '--patch-manifest "$VM_SYNC_MANIFEST"' in block
    for word in ("--start", "--digest", "boot-before.txt", "boot-candidate"):
        assert word not in block, word
    assert len([line for line in block.splitlines() if "--" in line and "boot" in line]) == 0
    assert '\nfi\n# The boots since then' in script[start:]
    assert '\nCHECK_ARGS+=(--boot-before "$(cat "$EVIDENCE_DIR/boot-before.txt"' in script[start:]


def test_the_same_evidence_fails_the_checks_of_a_plain_node(tmp_path, capsys):
    # Without --cluster-patch the cluster's imageTag must be the image's.
    d, graph, _ = sync_evidence(tmp_path)
    assert node_checks.main(["check", str(d), "--version", IMAGE_RELEASE,
                             "--graph", str(graph), "--graph-url", GRAPH_URL]) == 1
    assert "FAIL manifest" in capsys.readouterr().out


def _state(change):
    return lambda d: edit(d, "state.json", change)


@pytest.mark.parametrize("change, label", [
    # the node rebooted
    (lambda d: (d / "boot-after-sync.txt").write_text("f" * 36 + "\n"), "FAIL no-reboot"),
    (lambda d: (d / "boot-before-sync.txt").unlink(), "FAIL no-reboot"),
    # the node was cordoned
    (lambda d: edit(d, "nodes.json", lambda n: n["items"][0]["spec"].update(
        unschedulable=True)), "FAIL node"),
    # the node reports the cluster patch as its own release
    (lambda d: edit(d, "nodes.json", lambda n: n["items"][0]["metadata"]["annotations"]
                    .update({"k4all.magesgate.com/release": PATCH})), "FAIL node"),
    # the cluster's release did not move
    (lambda d: edit(d, "releasemanifest.json", lambda rm: rm["spec"]["osImage"].update(
        imageTag=IMAGE_RELEASE)), "FAIL manifest"),
    # a component is not at the version of the cluster patch's manifest
    (lambda d: edit(d, "releasemanifest.json", lambda rm: rm["spec"]["components"]
                    ["k4all-operator"].update(version="v0.7.1")), "FAIL manifest"),
    (lambda d: edit(d, "releasemanifest.json", lambda rm: rm["status"]["components"]
                    ["k4all-operator"].update(installedVersion="v0.7.1")), "FAIL components"),
    (lambda d: edit(d, "operator-deploy.json", lambda o: o["spec"]["template"]["spec"]
                    ["containers"][0].update(image="ghcr.io/gpillon/k4all-operator:v0.7.1")),
     "FAIL manifest"),
    # the state of the sync
    (_state(lambda s: s["clusterSync"].update(phase="SYNC")), "FAIL cluster-sync"),
    (_state(lambda s: s["clusterSync"].update(hold={"reason": "components"})),
     "FAIL cluster-sync"),
    (_state(lambda s: s["clusterSync"].update(applied=False)), "FAIL cluster-sync"),
    (_state(lambda s: s["clusterSync"].update(release="v2.8.0")), "FAIL cluster-sync"),
    (_state(lambda s: s.pop("clusterSync")), "FAIL cluster-sync"),
    (_state(lambda s: s["history"][-1].update(result="ok")), "FAIL cluster-sync"),
    (_state(lambda s: s.update(current=PATCH)), "FAIL cluster-sync"),
    # what the admin reads
    (lambda d: edit(d, "status.json", lambda s: s.pop("cluster")), "FAIL cluster-release"),
    (lambda d: edit(d, "status.json", lambda s: s["cluster"].update(release=IMAGE_RELEASE)),
     "FAIL cluster-release"),
    # the plan still offers the cluster patch, or does not name it
    (lambda d: (d / "plan.txt").write_text(
        "v2.8.0 -> v2.8.1  [cluster patch] manifest sync, no reboot\n"), "FAIL up-to-date"),
    (lambda d: (d / "plan.txt").write_text(
        "v2.8.0 is already the latest reachable release\n"), "FAIL up-to-date"),
    (lambda d: (d / "plan.txt").write_text(
        "v2.8.0 is already the latest reachable release; the cluster runs v2.8.0\n"),
     "FAIL up-to-date"),
    # the node itself moved
    (lambda d: edit(d, "status.json", lambda s: s.update(version=PATCH)), "FAIL release"),
])
def test_sync_checks_fail(tmp_path, capsys, change, label):
    d, graph, manifest = sync_evidence(tmp_path)
    change(d)
    assert run_sync_check(d, graph, manifest) == 1
    assert label in capsys.readouterr().out


def test_a_sync_check_needs_the_manifest_of_the_cluster_patch(tmp_path, capsys):
    d, graph, manifest = sync_evidence(tmp_path)
    manifest.unlink()
    assert run_sync_check(d, graph, manifest) == 1
    assert "no manifest of the cluster patch v2.8.1" in capsys.readouterr().out


@pytest.mark.parametrize("sync, line", [
    ({"release": PATCH, "phase": "DONE", "applied": True}, "SYNCED"),
    ({"release": PATCH, "phase": "SYNC", "applied": False}, "phase=SYNC applied=False"),
    ({"release": PATCH, "phase": "SYNC", "hold": {"reason": "timeout"}}, "HOLD: timeout"),
    ({"release": PATCH, "phase": "PREFLIGHT", "waiting": "node w is behind"},
     "WAITING: node w is behind"),
    ({"release": "v2.8.0", "phase": "DONE"}, "NOSYNC"),
    (None, "NOSYNC"),
])
def test_the_state_of_a_sync_in_one_line(sync, line, capsys, monkeypatch):
    state = {"current": IMAGE_RELEASE}
    if sync is not None:
        state["clusterSync"] = sync
    assert node_checks.sync_state(state, PATCH) == line
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(state)))
    assert node_checks.main(["sync-state", PATCH]) == 0
    assert capsys.readouterr().out == line + "\n"


def test_the_fresh_and_hop_graph_lists_no_cluster_patch():
    # A node of those jobs must not find a cluster patch to sync: its plan
    # ends at the candidate ("is already the latest reachable release").
    data = releases_yaml()
    last = data["releases"][-1]["version"]
    published = published_graph(data)
    published["clusterPatches"] = [{"version": "v9.9.9", "imageRelease": last}]
    candidate = next_patch(last)
    graph, _ = vm_graph.test_graph(ku, published, with_candidate(data, candidate, last),
                                   candidate, DIGEST)
    assert "clusterPatches" not in graph


# --- vm-test.yaml: the sync job ------------------------------------------------
def vm_test_workflow():
    with open(os.path.join(REPO, ".github", "workflows", "vm-test.yaml"),
              encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def test_the_sync_inputs_are_on_both_triggers():
    doc = vm_test_workflow()
    on = doc.get("on", doc.get(True))      # YAML 1.1 reads `on` as true
    for trigger, default in (("workflow_call", "artifact"), ("workflow_dispatch", "release")):
        inputs = on[trigger]["inputs"]
        assert inputs["sync_from"]["default"] == "", trigger
        assert inputs["sync_assets"]["default"] == default, trigger
        assert inputs["sync_run_id"]["default"] == "", trigger
    assert on["workflow_dispatch"]["inputs"]["sync_assets"]["options"] == ["artifact", "release"]


def test_a_sync_run_has_one_job_and_today_s_runs_have_none():
    steps = {s.get("name"): s for s in vm_test_workflow()["jobs"]["plan"]["steps"]}
    sync = steps["The graph and the manifest of the sync"]
    plan = steps["The test graph and the start releases"]
    assert sync["if"] == "inputs.sync_from != ''" and plan["if"] == "inputs.sync_from == '' && !inputs.restore"
    assert 'job: "sync"' in sync["run"] and "vm-graph.py sync" in sync["run"]
    assert sync["run"].count("job:") == 1
    assert 'job: "sync"' not in plan["run"]
    outputs = vm_test_workflow()["jobs"]["plan"]["outputs"]
    assert outputs["matrix"] == \
        "${{ steps.plan.outputs.matrix || steps.sync.outputs.matrix || steps.restore.outputs.matrix }}"


def test_the_sync_job_installs_the_iso_of_the_image_release():
    steps = {s.get("name"): s for s in vm_test_workflow()["jobs"]["vm"]["steps"]}
    iso = steps["The ISO to install"]
    assert iso["env"]["SYNC_RELEASE"] == "${{ inputs.iso_release || inputs.sync_from }}"
    assert 'elif [ "$JOB" = sync ]; then' in iso["run"]
    assert 'fetch-iso.sh release "$SYNC_RELEASE"' in iso["run"]
    install = steps["Install, ${{ matrix.job }}, check"]
    assert install["env"]["VM_SYNC_MANIFEST"].endswith("/graph/k4all-release.yaml")
    assert install["env"]["VM_SYNC_ASSETS"] == "${{ inputs.sync_assets }}"
    # the known failed units are those of the release the ISO installs
    assert "matrix.start" in install["env"]["INSTALLED_RELEASE"]


# --- run_hop when the SSH session of the hop ends -------------------------------
@pytest.mark.parametrize("ssh, boot, phase, lost", [
    (255, "boot-0", "REBOOT", True),
    (1, "boot-0", "REBOOT", False),         # the tool said it itself
    (255, "boot-1", "REBOOT", False),       # it did reboot
    (255, "", "REBOOT", False),             # it does not answer
    (255, "boot-0", "STAGE", False),
])
def test_a_session_lost_before_the_reboot_is_not_a_failed_hop(tmp_path, ssh, boot, phase, lost):
    # The tool of a dead session never reboots the node: it stays in REBOOT.
    with open(os.path.join(VM, "after-install.sh"), encoding="utf-8") as fh:
        script = fh.read()
    state = {"phase": phase, "current": "v2.7.7", "pending": [],
             "hop": {"from": "v2.7.7", "to": "v2.7.8"}}
    (tmp_path / "state.json").write_text(json.dumps(state))
    (tmp_path / "ticks").touch()
    harness = "\n".join([
        "set -euo pipefail", "FAILED=0", "LOST=", "HOP_TIMEOUT=3", 'T="$EVIDENCE_DIR"',
        'sleep() { echo >>"$T/ticks"; }', 'date() { wc -l <"$T/ticks"; }',
        'status_field() { echo v2.7.7; }', "point_at_test_graph() { :; }",
        'plan_with_test_graph() { echo "v2.7.7 -> v2.7.8  [patch]" >"$T/$1"; }',
        'vm() { case "$*" in', '*boot_id*) if [ -e "$T/ran" ]; then echo "%s"; else echo boot-0; fi ;;' % boot,
        '*state.json*) cat "$T/state.json" ;;', '*" run "*) touch "$T/ran"; return %d ;;' % ssh,
        "esac; }",
        *(shell_function(script, name) for name in ("say", "failure", "hop_state", "run_hop")),
        'rc=0; run_hop || rc=$?; echo "LOST=$LOST"; exit "$rc"', ""])
    proc = subprocess.run(
        ["bash", "-c", harness], capture_output=True, text=True, check=False,
        env=dict(os.environ, EVIDENCE_DIR=str(tmp_path), VM_START="v2.7.7", VM_CANDIDATE="v2.7.8"))
    assert proc.returncode == 1, proc.stdout + proc.stderr
    words = "the session was lost before the reboot"
    assert (words in proc.stdout) is lost
    assert ("no COMMIT within 3s" in proc.stdout) is not lost
    assert ("LOST=" + words in proc.stdout) is lost


# --- run_sync against a node that answers as the tool does -----------------------
# A stand-in for the node of the sync test: what `vm ...` gives in
# after-install.sh. K4ALL_TAKES says which tool the node has:
#   itself   the tool takes any cluster patch by itself (k4all-upgrade as
#            the first tool with cluster patches has it);
#   by-name  a prerelease cluster patch is taken only with `--to` (the
#            rehearsal of one: no cluster syncs it by itself).
# The lines and the exit codes are the tool's (cmd_plan, cmd_run).
FAKE_NODE = r"""
import json, os, sys
home, patch, mode = os.environ["FAKE_HOME"], os.environ["FAKE_PATCH"], os.environ["K4ALL_TAKES"]
argv = " ".join(sys.argv[1:]).split()
with open(os.path.join(home, "calls.txt"), "a") as fh:
    fh.write(" ".join(argv) + "\n")
state = os.path.join(home, "state.json")
synced = os.path.exists(state)
if argv[:2] == ["cat", "/proc/sys/kernel/random/boot_id"]:
    print("0f0e0d0c-0b0a-0908-0706-050403020100")
elif argv[:3] == ["sudo", "cat", "/var/lib/k4all/upgrade/state.json"]:
    print(open(state).read() if synced else "NOSTATE")
elif argv[:4] == ["sudo", "k4all-upgrade", "status", "--json"]:
    print(json.dumps({"version": "v2.8.0"}))
elif argv[:2] == ["sudo", "k4all-upgrade"] and argv[2] in ("plan", "run"):
    to = argv[argv.index("--to") + 1] if "--to" in argv else "latest"
    assert to in ("latest", patch), argv
    takes = to == patch or mode == "itself" or "-" not in patch
    if synced:
        line = "v2.8.0 is already the latest reachable release; the cluster runs %s" % patch
    elif takes:
        line = "v2.8.0 -> %s  [cluster patch] manifest sync, no reboot" % patch
    else:
        line = "v2.8.0 is already the latest reachable release"
    if argv[2] == "plan":
        print(line)
    elif takes and not synced:
        assert "--yes" in argv
        with open(state, "w") as fh:
            json.dump({"phase": "IDLE", "current": "v2.8.0", "hop": None, "hold": None,
                       "clusterSync": {"release": patch, "imageRelease": "v2.8.0",
                                       "from": "v2.8.0", "mode": "run", "phase": "DONE",
                                       "applied": True, "waiting": None, "hold": None}}, fh)
else:
    sys.exit("the stand-in does not know: %r" % (argv,))
"""


def shell_function(script, name):
    """The text of the function ``name`` of a shell script."""
    start = script.index("\n%s() {" % name) + 1
    line_end = script.index("\n", start)
    if script[start:line_end].rstrip().endswith("}"):       # a one-liner
        return script[start:line_end + 1]
    return script[start:script.index("\n}\n", start) + 3]


def run_sync_on(tmp_path, candidate, takes, change=None):
    """(exit code of run_sync, its output, the commands the node got)."""
    with open(os.path.join(VM, "after-install.sh"), encoding="utf-8") as fh:
        script = fh.read()
    functions = "".join(shell_function(script, name) for name in (
        "say", "failure", "status_field", "plan_with_test_graph", "sync_state", "run_sync"))
    if change:
        functions = change(functions)
    home = tmp_path / "node"
    home.mkdir()
    (home / "node.py").write_text(FAKE_NODE)
    harness = "\n".join([
        "set -euo pipefail", "FAILED=0", "GRAPH_SERVED=false", "KC=kubectl",
        "GRAPH_URL=http://10.0.2.2:8099/upgrade-graph.json", "HOP_TIMEOUT=5",
        'vm() { python3 "$FAKE_HOME/node.py" "$@"; }',
        "cluster() { echo '{}'; }", "graph_gets() { echo 0; }",
        "point_at_test_graph() { :; }", functions,
        'rc=0; run_sync || rc=$?; exit "$rc"', ""])
    env = dict(os.environ, HERE=VM, EVIDENCE_DIR=str(tmp_path), VM_START="v2.8.0",
               VM_CANDIDATE=candidate, FAKE_HOME=str(home), FAKE_PATCH=candidate,
               K4ALL_TAKES=takes)
    result = subprocess.run(["bash", "-c", harness], env=env, capture_output=True,
                            text=True, check=False)
    calls = [line for line in (home / "calls.txt").read_text().splitlines()
             if " plan" in line or " run" in line]
    return result.returncode, result.stdout + result.stderr, calls


@pytest.mark.parametrize("takes", ["itself", "by-name"])
def test_a_final_cluster_patch_is_found_by_the_tool_itself(tmp_path, takes):
    # As on every cluster: the commands name nothing. Naming it here would
    # hide a tool that no longer finds a cluster patch by itself.
    rc, out, calls = run_sync_on(tmp_path, "v2.8.1", takes)
    assert rc == 0, out
    assert calls == ["sudo k4all-upgrade plan", "sudo k4all-upgrade run --yes"]
    assert "synced v2.8.1, same boot" in out
    assert (tmp_path / "boot-before.txt").read_text() == BOOT + "\n"      # what the checks count from
    assert (tmp_path / "plan-before-sync.txt").read_text() == (
        "v2.8.0 -> v2.8.1  [cluster patch] manifest sync, no reboot\n")


@pytest.mark.parametrize("takes", ["itself", "by-name"])
@pytest.mark.parametrize("candidate", ["v2.8.1-rc.1", "v2.9.3-beta.2"])
def test_a_prerelease_cluster_patch_is_asked_for_by_name(tmp_path, takes, candidate):
    # The rehearsal of a cluster patch. No cluster takes a prerelease by
    # itself, whichever tool the image release has.
    rc, out, calls = run_sync_on(tmp_path, candidate, takes)
    assert rc == 0, out
    assert calls == ["sudo k4all-upgrade plan --to %s" % candidate,
                     "sudo k4all-upgrade run --yes --to %s" % candidate]
    assert "synced %s, same boot" % candidate in out
    assert "k4all-upgrade run --yes --to %s (the sync of %s)" % (candidate, candidate) in out


def test_without_the_name_a_rehearsal_finds_nothing_to_sync(tmp_path):
    # What the job did before: the plain commands, for a prerelease too.
    def unnamed(functions):
        assert functions.count('*-*) to=(--to "$VM_CANDIDATE") ;;') == 1
        return functions.replace('*-*) to=(--to "$VM_CANDIDATE") ;;', "*-*) ;;")
    rc, out, calls = run_sync_on(tmp_path, "v2.8.1-rc.1", "by-name", unnamed)
    assert rc == 1 and calls == ["sudo k4all-upgrade plan"]
    assert "the plan has no line 'v2.8.0 -> v2.8.1-rc.1  [cluster patch]" in out
    # the tool that takes it by itself hid this
    other = tmp_path / "other"
    other.mkdir()
    assert run_sync_on(other, "v2.8.1-rc.1", "itself", unnamed)[0] == 0


def test_the_sync_script_marks_what_waits_for_the_tool():
    with open(os.path.join(VM, "after-install.sh"), encoding="utf-8") as fh:
        script = fh.read()
    assert "run_sync || FAILED=1" in script
    assert ('local step="$VM_START -> $VM_CANDIDATE  [cluster patch] manifest sync, '
            'no reboot"') in script
    # the exit codes of `run --yes` for a sync: synced, not yet, HOLD
    assert "vm sudo k4all-upgrade run --yes" in script
    for code in ("0) break ;;", "3)", "1)"):
        assert code in script, code
    assert '--cluster-patch "$VM_CANDIDATE"' in script
    assert "boot-before-sync.txt" in script and "boot-after-sync.txt" in script
