"""What build-graph.py publishes of the cluster patches (k4all#300, sections
1, 2 and 7): the list next to `releases`, each entry with the URL and the
sha256 of its manifest, and no graph that breaks a rule of a cluster patch.
"""

import hashlib
import json
import os
import subprocess
import sys

import pytest
import yaml

from conftest import REPO, release
from test_cluster_patches import RELEASES, RELEASES_YAML, SHA, load, patch, versions

BUILD_GRAPH = os.path.join(REPO, "bootc", "upgrade", "build-graph.py")


def source_patch(version, image_release="v2.8.0", **extra):
    """An entry of releases.yaml."""
    return dict({"version": version, "imageRelease": image_release,
                 "blocked": False, "notes": "cluster patch %s" % version}, **extra)


def manifest_text(version, kube_vip="v1.3.1", kind="ReleaseManifest",
                  operator="v0.8.0"):
    return yaml.safe_dump({
        "apiVersion": "k4all.magesgate.com/v1alpha1", "kind": kind,
        "metadata": {"name": "k4all"},
        "spec": {"osImage": {"imageTag": version}, "components": {
            "kube-vip": {"version": kube_vip, "management": "Unmanaged",
                         "image": "ghcr.io/kube-vip/kube-vip:{{ version }}"},
            "k4all-operator": {"version": operator}}}})


def build(tmp_path, entries, *args, releases=RELEASES, manifests=None):
    """build-graph.py on a source graph; ``manifests``: {version: text} of
    the files given with --manifest."""
    source = tmp_path / "releases.yaml"
    source.write_text(yaml.safe_dump({"clusterPatches": entries,
                                      "releases": releases}))
    argv = [sys.executable, BUILD_GRAPH, str(source)] + list(args)
    for version, text in (manifests or {}).items():
        path = tmp_path / ("%s.yaml" % version)
        path.write_text(text)
        argv += ["--manifest", "%s=%s" % (version, path)]
    return subprocess.run(argv, capture_output=True, text=True, check=False)


def published(proc):
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def test_build_graph_publishes_an_empty_list(tmp_path):
    doc = published(build(tmp_path, []))
    assert list(doc) == ["schema", "image", "releases", "clusterPatches"]
    assert doc["schema"] == 1 and doc["clusterPatches"] == []
    assert [r["version"] for r in doc["releases"]] == ["v2.7.8", "v2.8.0", "v2.8.3"]


def test_build_graph_publishes_the_repo_graph_with_its_list():
    proc = subprocess.run([sys.executable, BUILD_GRAPH, RELEASES_YAML],
                          capture_output=True, text=True, check=False)
    assert isinstance(published(proc)["clusterPatches"], list)


def test_build_graph_pins_the_manifest_of_the_release_being_built(tmp_path):
    text = manifest_text("v2.8.1")
    doc = published(build(
        tmp_path, [source_patch("v2.8.1")], "--require-manifests",
        manifests={"v2.8.1": text, "v2.8.0": manifest_text("v2.8.0")}))
    assert doc["clusterPatches"] == [{
        "version": "v2.8.1", "imageRelease": "v2.8.0",
        "manifest": "https://github.com/gpillon/k4all/releases/download/"
                    "v2.8.1/k4all-release.yaml",
        "manifestSha256": hashlib.sha256(text.encode()).hexdigest(),
        "blocked": False, "notes": "cluster patch v2.8.1"}]
    # the order of the keys, as the spec writes the entry
    assert list(doc["clusterPatches"][0]) == [
        "version", "imageRelease", "manifest", "manifestSha256", "blocked", "notes"]
    # what a node keeps of it
    kept, warnings = load(doc["clusterPatches"])
    assert versions(kept) == ["v2.8.1"] and warnings == []


def test_build_graph_names_the_repository_of_the_manifest(tmp_path):
    doc = published(build(
        tmp_path, [source_patch("v2.8.1")], "--repository", "someone/fork",
        manifests={"v2.8.1": manifest_text("v2.8.1"),
                   "v2.8.0": manifest_text("v2.8.0")}))
    assert doc["clusterPatches"][0]["manifest"] == (
        "https://github.com/someone/fork/releases/download/v2.8.1/"
        "k4all-release.yaml")


def test_an_older_cluster_patch_keeps_the_manifest_of_the_graph_before(tmp_path):
    before = tmp_path / "before.json"
    older = patch("v2.8.1", manifest="https://example.invalid/old.yaml",
                  manifestSha256="cd" * 32)
    before.write_text(json.dumps({"schema": 1, "releases": [],
                                  "clusterPatches": [older]}))
    text = manifest_text("v2.8.2")
    doc = published(build(
        tmp_path, [source_patch("v2.8.1"), source_patch("v2.8.2")],
        "--require-manifests", "--previous-graph", str(before),
        manifests={"v2.8.2": text, "v2.8.0": manifest_text("v2.8.0")}))
    first, second = doc["clusterPatches"]
    assert (first["manifest"], first["manifestSha256"]) == (
        "https://example.invalid/old.yaml", "cd" * 32)
    assert second["manifestSha256"] == hashlib.sha256(text.encode()).hexdigest()


def test_a_published_manifest_is_never_built_with_other_bytes(tmp_path):
    # a rerun of the release job with another stamp of the same tag
    before = tmp_path / "before.json"
    before.write_text(json.dumps({"clusterPatches": [patch("v2.8.1")]}))
    proc = build(tmp_path, [source_patch("v2.8.1")],
                 "--previous-graph", str(before),
                 manifests={"v2.8.1": manifest_text("v2.8.1"),
                            "v2.8.0": manifest_text("v2.8.0")})
    assert proc.returncode == 1
    assert "a published manifest is never uploaded again" in proc.stderr


def test_a_blocked_cluster_patch_may_have_no_manifest(tmp_path):
    doc = published(build(tmp_path, [source_patch("v2.8.1", blocked=True)],
                          "--require-manifests"))
    assert doc["clusterPatches"] == [{
        "version": "v2.8.1", "imageRelease": "v2.8.0", "blocked": True,
        "notes": "cluster patch v2.8.1"}]
    kept, warnings = load(doc["clusterPatches"])
    assert versions(kept) == ["v2.8.1"] and warnings == []


def test_a_blocked_cluster_patch_keeps_the_manifest_it_was_published_with(tmp_path):
    before = tmp_path / "before.json"
    before.write_text(json.dumps({"clusterPatches": [patch("v2.8.1")]}))
    doc = published(build(tmp_path, [source_patch("v2.8.1", blocked=True)],
                          "--previous-graph", str(before)))
    entry, = doc["clusterPatches"]
    assert entry["blocked"] is True and entry["manifestSha256"] == SHA


def test_a_cluster_patch_without_a_manifest_fails_when_they_are_required(tmp_path):
    proc = build(tmp_path, [source_patch("v2.8.1")], "--require-manifests")
    assert proc.returncode == 1
    assert "no manifest for cluster patch v2.8.1" in proc.stderr
    # without the flag, as the image bakes it: no manifest, no sha256
    doc = published(build(tmp_path, [source_patch("v2.8.1")]))
    assert doc["clusterPatches"] == [{
        "version": "v2.8.1", "imageRelease": "v2.8.0", "blocked": False,
        "notes": "cluster patch v2.8.1"}]


def test_the_published_entry_has_no_publication_state(tmp_path):
    # R-10: the source may say more than the graph publishes
    doc = published(build(tmp_path, [source_patch(
        "v2.8.1", dark=True, promoted=False, prerelease=True, latest=False,
        published=False, candidate=True, manifest="https://evil.invalid/x",
        manifestSha256="ef" * 32)]))
    entry, = doc["clusterPatches"]
    assert sorted(entry) == ["blocked", "imageRelease", "notes", "version"]


@pytest.mark.parametrize("entries, releases, message", [
    ([source_patch("v2.8.4", "v2.8.0")], RELEASES,
     "its image release must be v2.8.3"),
    ([source_patch("v2.7.9", "v2.7.8")], RELEASES[:1], "is older than v2.8.0"),
    ([source_patch("v2.8.1")],
     RELEASES[:2] + [dict(RELEASES[2], minFrom="v2.8.1")],
     "minFrom v2.8.1 is a cluster patch"),
    ([source_patch("v2.8.3")], RELEASES, "it is also in releases"),
    ([source_patch("v2.8.1", "v2.8.5")], RELEASES,
     "its image release v2.8.5 is not in releases"),
    ([{"version": "v2.8.1"}], RELEASES, "is missing imageRelease"),
    ([source_patch("v2.8.1"), source_patch("v2.8.1")], RELEASES,
     "it appears twice"),
    ({"v2.8.1": source_patch("v2.8.1")}, RELEASES, "is not a list"),
])
def test_build_graph_refuses_a_graph_that_breaks_a_rule(tmp_path, entries,
                                                        releases, message):
    proc = build(tmp_path, entries, releases=releases)
    assert proc.returncode == 1 and proc.stdout == ""
    assert "graph error: " in proc.stderr and message in proc.stderr


def test_the_kube_vip_pin_of_a_cluster_patch_is_its_image_release_s(tmp_path):
    # the host writes kube-vip from the node's own files: a sync never moves it
    proc = build(tmp_path, [source_patch("v2.8.1")],
                 manifests={"v2.8.1": manifest_text("v2.8.1", kube_vip="v1.3.2"),
                            "v2.8.0": manifest_text("v2.8.0")})
    assert proc.returncode == 1
    assert "cluster patch v2.8.1: its kube-vip pin is" in proc.stderr
    assert "v1.3.2" in proc.stderr and "v1.3.1" in proc.stderr


def test_an_image_release_whose_manifest_cannot_be_read_stops_the_graph(tmp_path):
    # no file for it, and v99.8.0 is no tag: the pin cannot be compared
    releases = [release("v99.8.0", "minor", "v2.8.0", "1.36.8", "1.36", 45)]
    proc = build(tmp_path, [source_patch("v99.8.1", "v99.8.0")],
                 releases=RELEASES[:2] + releases,
                 manifests={"v99.8.1": manifest_text("v99.8.1")})
    assert proc.returncode == 1
    assert ("cannot read the release manifest of its image release v99.8.0"
            in proc.stderr)


@pytest.mark.parametrize("text, message", [
    (manifest_text("v2.8.0"), "its manifest is stamped 'v2.8.0'"),
    (manifest_text("latest"), "its manifest is stamped 'latest'"),
    (manifest_text("v2.8.1", kind="ConfigMap"), "is not a ReleaseManifest"),
    ("- a\n- list\n", "is not a ReleaseManifest"),
])
def test_a_manifest_a_node_would_refuse_is_not_published(tmp_path, text, message):
    proc = build(tmp_path, [source_patch("v2.8.1")],
                 manifests={"v2.8.1": text, "v2.8.0": manifest_text("v2.8.0")})
    assert proc.returncode == 1 and message in proc.stderr


def test_a_manifest_for_a_release_the_graph_does_not_list_is_refused(tmp_path):
    proc = build(tmp_path, [], manifests={"v2.8.9": manifest_text("v2.8.9")})
    assert proc.returncode == 1
    assert "--manifest v2.8.9: no such release in the graph" in proc.stderr
