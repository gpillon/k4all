"""Cluster patches in the upgrade graph (k4all#300, ADR-0012): how the tool
reads `clusterPatches`, which one it would take, and the rules of the list.

A cluster patch is a release with no OS image. The tools up to v2.7.8 never
read the list: test_shipped_tools.py proves that on every published tag.
What build-graph.py publishes of it is in test_build_graph_cluster_patches.py.
"""

import json
import os

import pytest
import yaml

from conftest import REPO, ku, release, run_cli, write_graph

RELEASES_YAML = os.path.join(REPO, "bootc", "upgrade", "releases.yaml")
SHA = "ab" * 32

# v2.8.0, the first release that knows a cluster patch, and a node patch.
RELEASES = [
    release("v2.7.8", "patch", "v2.7.2", "1.36.8", "1.36", 45, syncManifest=True),
    release("v2.8.0", "minor", "v2.7.8", "1.36.8", "1.36", 45, syncManifest=True),
    release("v2.8.3", "patch", "v2.8.0", "1.36.8", "1.36", 45, syncManifest=True),
]


def patch(version, image_release="v2.8.0", **extra):
    """An entry of a published graph."""
    entry = {"version": version, "imageRelease": image_release,
             "manifest": "https://example.invalid/%s/k4all-release.yaml" % version,
             "manifestSha256": SHA, "blocked": False,
             "notes": "cluster patch %s" % version}
    entry.update(extra)
    return {key: value for key, value in entry.items() if value is not None}


def load(entries, releases=RELEASES, need_manifest=True):
    """(the cluster patches the tool keeps, what it warned about)."""
    warnings = []
    patches = ku.load_cluster_patches(
        {"releases": releases, "clusterPatches": entries},
        ku.load_graph({"releases": releases}), warn=warnings.append,
        need_manifest=need_manifest)
    return patches, warnings


def versions(patches):
    return [p.version for p in patches]


# --- the loader ---------------------------------------------------------------
def test_the_list_is_read_oldest_first():
    patches, warnings = load([patch("v2.8.2"), patch("v2.8.1"),
                              patch("v2.8.4", "v2.8.3")])
    assert versions(patches) == ["v2.8.1", "v2.8.2", "v2.8.4"]
    assert warnings == []
    first = patches[0]
    assert (first.image_release, first.blocked, first.manifest_sha256) == (
        "v2.8.0", False, SHA)
    assert first.manifest.endswith("/v2.8.1/k4all-release.yaml")
    assert first.notes == "cluster patch v2.8.1"


@pytest.mark.parametrize("doc", [
    {"releases": RELEASES},                         # a graph before v2.8.0
    {"releases": RELEASES, "clusterPatches": []},
    {"releases": RELEASES, "clusterPatches": None},
    RELEASES,                                       # a bare list of releases
])
def test_a_graph_without_cluster_patches_has_none(doc):
    warnings = []
    assert ku.load_cluster_patches(doc, ku.load_graph(doc),
                                   warn=warnings.append) == []
    assert warnings == []


def test_unknown_fields_of_an_entry_are_ignored():
    # R-3: the release automation may add a field without a new minor
    plain, _ = load([patch("v2.8.1"), patch("v2.8.2", blocked=True)])
    extra, warnings = load([
        patch("v2.8.1", track="cluster", gates={"lab": "passed"}, minFrom="v2.0.0",
              kind="cluster", syncManifest=False, components=["k4all-operator"]),
        patch("v2.8.2", blocked=True, withdrawnAt="2027-01-20", why=["a", "b"])])
    assert warnings == []
    assert [p.to_dict() for p in extra] == [p.to_dict() for p in plain]
    assert ku.next_cluster_patch(extra, "v2.8.0", "v2.8.0").version == "v2.8.1"


@pytest.mark.parametrize("entry, why", [
    ({"imageRelease": "v2.8.0"}, "cluster patch ? is missing version"),
    ({"version": "v2.8.1"}, "cluster patch v2.8.1 is missing imageRelease"),
    ({}, "cluster patch ? is missing version, imageRelease"),
    ("v2.8.1", "a cluster patch must be an object"),
    (281, "a cluster patch must be an object"),
    (None, "a cluster patch must be an object"),
    (patch("not-a-version"), "version 'not-a-version' is not a release version"),
    (patch("v2.8.1", 2.8), "imageRelease 2.8 is not a release version"),
    (patch("v2.8.1", "v2.8.5"), "its image release v2.8.5 is not in releases"),
    (patch("v2.8.3", "v2.8.0"), "cluster patch v2.8.3: it is also in releases"),
    (patch("v2.8.1", "v2.8.3"), "its image release v2.8.3 is not older than it"),
    (patch("v2.8.1", manifest=None), "cluster patch v2.8.1: it has no manifest"),
    (patch("v2.8.1", manifestSha256=None), "it has no manifestSha256"),
    (patch("v2.8.1", manifestSha256="sha256:" + SHA), "it has no manifestSha256"),
])
def test_a_broken_entry_is_dropped_with_a_warning(entry, why):
    patches, warnings = load([patch("v2.8.2"), entry])
    assert versions(patches) == ["v2.8.2"]
    assert len(warnings) == 1 and why in warnings[0], warnings
    assert warnings[0].endswith(": dropped")


def test_the_second_entry_of_a_version_is_dropped():
    patches, warnings = load([patch("v2.8.1", notes="first"),
                              patch("v2.8.1", notes="second")])
    assert [p.notes for p in patches] == ["first"]
    assert warnings == ["cluster patch v2.8.1: it appears twice: dropped"]


def test_a_list_that_is_not_a_list_is_no_cluster_patch():
    warnings = []
    doc = {"releases": RELEASES, "clusterPatches": {"v2.8.1": patch("v2.8.1")}}
    assert ku.load_cluster_patches(doc, ku.load_graph(doc),
                                   warn=warnings.append) == []
    assert len(warnings) == 1 and "is not a list" in warnings[0]


def test_a_blocked_entry_may_have_no_manifest_and_nobody_warns():
    # its release job may never have run
    patches, warnings = load([
        patch("v2.8.1", blocked=True, manifest=None, manifestSha256=None),
        patch("v2.8.2")])
    assert versions(patches) == ["v2.8.1", "v2.8.2"]
    assert warnings == []
    assert patches[0].blocked and patches[0].manifest == ""


def test_the_graph_in_the_image_has_cluster_patches_without_a_manifest():
    # releases.yaml as the image bakes it: known, and nothing to sync from
    patches, warnings = load(
        [{"version": "v2.8.1", "imageRelease": "v2.8.0", "notes": "n"}],
        need_manifest=False)
    assert versions(patches) == ["v2.8.1"] and warnings == []
    assert patches[0].manifest == "" and patches[0].manifest_sha256 == ""


# --- which cluster patch --------------------------------------------------------
def choose(entries, image_release, cluster_release):
    found = ku.next_cluster_patch(load(entries)[0], image_release, cluster_release)
    return found.version if found else None


def test_the_newest_cluster_patch_of_the_image_release_is_chosen():
    entries = [patch("v2.8.1"), patch("v2.8.2"), patch("v2.8.4", "v2.8.3"),
               patch("v2.8.5", "v2.8.3")]
    # the ones in between are skipped: each carries the whole manifest
    assert choose(entries, "v2.8.0", "v2.8.0") == "v2.8.2"
    assert choose(entries, "v2.8.0", "v2.8.1") == "v2.8.2"
    assert choose(entries, "v2.8.3", "v2.8.3") == "v2.8.5"


def test_no_cluster_patch_of_another_image_release_is_chosen():
    entries = [patch("v2.8.4", "v2.8.3")]
    assert choose(entries, "v2.8.0", "v2.8.0") is None
    assert choose([patch("v2.8.1")], "v2.8.3", "v2.8.3") is None
    assert choose([patch("v2.8.1")], "v2.7.8", "v2.7.8") is None


def test_a_cluster_on_the_newest_cluster_patch_gets_none():
    entries = [patch("v2.8.1"), patch("v2.8.2")]
    assert choose(entries, "v2.8.0", "v2.8.2") is None
    # the cluster's release is ahead of the graph (Latest went back)
    assert choose(entries, "v2.8.0", "v2.8.9") is None


def test_a_blocked_cluster_patch_is_skipped_and_the_next_takes_over():
    # R-9
    blocked_last = [patch("v2.8.1"), patch("v2.8.2", blocked=True)]
    assert choose(blocked_last, "v2.8.0", "v2.8.0") == "v2.8.1"
    assert choose(blocked_last, "v2.8.0", "v2.8.1") is None
    blocked_first = [patch("v2.8.1", blocked=True), patch("v2.8.2")]
    assert choose(blocked_first, "v2.8.0", "v2.8.0") == "v2.8.2"
    assert choose([patch("v2.8.1", blocked=True)], "v2.8.0", "v2.8.0") is None


def test_a_cluster_on_a_blocked_cluster_patch_stays_and_is_offered_the_next():
    entries = [patch("v2.8.1", blocked=True)]
    assert choose(entries, "v2.8.0", "v2.8.1") is None
    assert choose(entries + [patch("v2.8.2")], "v2.8.0", "v2.8.1") == "v2.8.2"


# --- the tool on a node: hops go on ----------------------------------------------
def serve_graph(host, doc):
    """The published graph: what graphUrl answers."""
    host.fetch = lambda url, timeout=20: json.dumps(doc).encode()
    for entry in doc["releases"]:
        host.images[entry["version"]] = {"kubernetes": entry["kubernetes"]}


BROKEN = [{"version": "v2.8.1"}, {}, "v2.8.2", 7, patch("v2.8.3"),
          patch("v2.8.4", "v2.8.3", manifest=None)]


def test_a_broken_cluster_patch_does_not_stop_the_plan_of_a_hop(make_host, capsys):
    host = make_host(version="v2.8.0", kubernetes="1.36.8")
    write_graph(host, RELEASES[:2])     # the image's graph: v2.8.3 is not in it
    serve_graph(host, {"releases": RELEASES, "clusterPatches": BROKEN})
    assert run_cli(host, "plan") == 0
    assert "v2.8.0 -> v2.8.3  [patch]" in capsys.readouterr().out
    assert not [m for m in host.logs if "using the graph in the image" in m]
    warnings = [m for m in host.logs if m.startswith("WARNING: upgrade graph: ")]
    assert len(warnings) == len(BROKEN), host.logs
    assert all(m.endswith(": dropped") for m in warnings)


def test_the_published_graph_gives_the_releases_and_the_cluster_patches(make_host):
    host = make_host(version="v2.8.0", kubernetes="1.36.8")
    write_graph(host, RELEASES[:2])
    serve_graph(host, {"releases": RELEASES, "clusterPatches": [
        patch("v2.8.1"), patch("v2.8.2", blocked=True, manifest=None)]})
    graph = ku.load_best_graph(host, ku.load_config(host))
    assert [r.version for r in graph] == ["v2.7.8", "v2.8.0", "v2.8.3"]
    assert versions(graph.cluster_patches) == ["v2.8.1", "v2.8.2"]
    assert graph.published and host.logs == []


def test_the_graph_in_the_image_is_not_published(make_host):
    host = make_host(version="v2.8.0", kubernetes="1.36.8")     # offline
    host.write(ku.LOCAL_GRAPH_FILE, json.dumps({
        "releases": RELEASES, "clusterPatches": [
            {"version": "v2.8.1", "imageRelease": "v2.8.0", "blocked": False}]}))
    graph = ku.load_best_graph(host, ku.load_config(host))
    assert [r.version for r in graph] == ["v2.7.8", "v2.8.0", "v2.8.3"]
    assert not graph.published
    assert versions(graph.cluster_patches) == ["v2.8.1"]
    assert not graph.cluster_patches[0].manifest
    # one line about the fetch, none about the entry without a manifest
    assert len(host.logs) == 1 and "using the graph in the image" in host.logs[0]


def test_a_failure_of_the_cluster_patch_reader_does_not_cost_the_graph(
        make_host, monkeypatch):
    host = make_host(version="v2.8.0", kubernetes="1.36.8")
    write_graph(host, RELEASES[:2])
    serve_graph(host, {"releases": RELEASES, "clusterPatches": [patch("v2.8.1")]})

    def broken(*args, **kwargs):
        raise RuntimeError("a bug")
    monkeypatch.setattr(ku, "load_cluster_patches", broken)
    graph = ku.load_best_graph(host, ku.load_config(host))
    assert graph.published and [r.version for r in graph][-1] == "v2.8.3"
    assert graph.cluster_patches == []
    assert any("cannot read clusterPatches (a bug)" in m for m in host.logs)


# --- the rules of a cluster patch (build-graph.py refuses the graph) --------------
def rule_errors(entries, releases=RELEASES):
    graph = ku.load_graph({"releases": releases})
    patches = ku.load_cluster_patches({"clusterPatches": entries}, graph,
                                      need_manifest=False)
    return ku.validate_cluster_patches(graph, patches)


def test_cluster_patches_that_keep_the_rules_pass():
    assert rule_errors([patch("v2.8.1"), patch("v2.8.2"),
                        patch("v2.8.4", "v2.8.3")]) == []


def test_the_image_release_is_the_newest_release_before_the_cluster_patch():
    errors = rule_errors([patch("v2.8.4", "v2.8.0")])
    assert errors == ["cluster patch v2.8.4: its image release must be v2.8.3, "
                      "the newest release before it that is not blocked, not "
                      "v2.8.0"]


def test_a_blocked_release_is_no_image_release():
    releases = RELEASES[:2] + [dict(RELEASES[2], blocked=True)]
    # v2.8.3 is blocked: a cluster patch after it is built on v2.8.0
    assert rule_errors([patch("v2.8.4", "v2.8.0")], releases) == []
    # a cluster patch that went out on v2.8.3 before the block is blocked
    # with it. The message does not ask to move it to v2.8.0: its manifest
    # was built and tested on v2.8.3.
    assert rule_errors([patch("v2.8.4", "v2.8.3")], releases) == [
        "cluster patch v2.8.4: its image release v2.8.3 is blocked. A cluster "
        "patch keeps its image release and is blocked with it: give it "
        "blocked: true"]
    assert rule_errors([patch("v2.8.4", "v2.8.3", blocked=True)], releases) == []


@pytest.mark.parametrize("entry, releases, message", [
    (patch("v2.7.9", "v2.7.8", blocked=True), RELEASES[:1], "is older than v2.8.0"),
    (patch("v2.9.1", "v2.8.3", blocked=True), RELEASES, "is in another stream"),
])
def test_a_blocked_cluster_patch_keeps_the_floor_and_the_stream(entry, releases,
                                                                message):
    """Blocked, it is excused from one rule only: its image release may be
    a release that is blocked now."""
    errors = rule_errors([entry], releases)
    assert len(errors) == 1 and message in errors[0], errors


def test_the_image_release_is_v2_8_0_or_later():
    errors = rule_errors([patch("v2.7.9", "v2.7.8")], RELEASES[:1])
    assert len(errors) == 1 and "is older than v2.8.0" in errors[0]


def test_a_cluster_patch_stays_in_the_stream_of_its_image_release():
    errors = rule_errors([patch("v2.9.1", "v2.8.3")])
    assert errors == ["cluster patch v2.9.1: its image release v2.8.3 is in "
                      "another stream"]


def test_no_min_from_names_a_cluster_patch():
    releases = RELEASES[:2] + [dict(RELEASES[2], minFrom="v2.8.1")]
    errors = rule_errors([patch("v2.8.1")], releases)
    assert len(errors) == 1
    assert errors[0].startswith("v2.8.3: minFrom v2.8.1 is a cluster patch")


def test_the_repo_graph_keeps_the_rules_of_a_cluster_patch():
    with open(RELEASES_YAML, encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    assert isinstance(data.get("clusterPatches"), list), \
        "releases.yaml has clusterPatches next to releases"
    releases = ku.load_graph(data)
    warnings = []
    patches = ku.load_cluster_patches(data, releases, warn=warnings.append,
                                      need_manifest=False)
    assert warnings == []
    assert ku.validate_cluster_patches(releases, patches) == []
