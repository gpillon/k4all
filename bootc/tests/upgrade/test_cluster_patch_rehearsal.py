"""The rehearsal of a cluster patch, before the release it rehearses for.

It runs on nodes of a prerelease image (v2.8.0-rc.2), with a prerelease
cluster patch (v2.8.1-rc.1) in a graph that only the rehearsal cluster reads
(a `test/` branch). So a prerelease cluster patch may name a prerelease of
v2.8.0 or of a later release as its image release. A cluster patch that is
no prerelease keeps its rule: an image release of v2.8.0 or later, never a
prerelease.

The walk below uses real files: releases.yaml and the two manifests on disk,
build-graph.py, release-checks.py graph, then a node that reads the graph it
built and fetches that manifest. No cluster takes a prerelease by itself
(test_cluster_sync.py): the rehearsal asks for it by name.
"""

import hashlib
import json
import os
import subprocess
import sys

import pytest
import yaml

from conftest import REPO, index_digest, ku, release, run_cli
from test_cluster_sync import (  # noqa: F401  (cluster is a fixture)
    DONE, RELEASE, TARGET, TUESDAY, cluster, cluster_release, manifest,
    patch_manifest, printed, state, sync_of)
from test_release_checks import fake_docker, index
from test_release_checks import run as release_checks

BUILD_GRAPH = os.path.join(REPO, "bootc", "upgrade", "build-graph.py")
IMAGE = "ghcr.io/gpillon/k4all-bootc"
RC_IMAGE, RC_PATCH = "v2.8.0-rc.2", "v2.8.1-rc.1"
RELEASES = [
    release("v2.7.8", "patch", "v2.7.0", "1.36.8", "1.36", 45),
    release(RC_IMAGE, "minor", "v2.7.8", "1.36.8", "1.36", 45, syncManifest=True),
]
# What only the rehearsal cluster reads.
GRAPH_URL = ("https://raw.githubusercontent.com/gpillon/k4all/test/rehearsal/"
             "upgrade-graph.json")
ASSET = "https://github.com/gpillon/k4all/releases/download/%s/k4all-release.yaml"


def loaded(patches, releases):
    rels = ku.load_graph({"releases": releases})
    return rels, ku.load_cluster_patches({"clusterPatches": patches}, rels,
                                         need_manifest=False)


def errors(patches, releases):
    rels, read = loaded(patches, releases)
    assert len(read) == len(patches), "a node reads every one of them"
    return ku.validate_cluster_patches(rels, read)


def entry(version, image):
    return {"version": version, "imageRelease": image}


FINAL = release("v2.8.0", "minor", "v2.7.8", "1.36.8", "1.36", 45,
                syncManifest=True)
NEXT_RC = release("v2.9.0-rc.1", "minor", "v2.8.0", "1.37.1", "1.37", 45)


@pytest.mark.parametrize("patch, releases", [
    (entry(RC_PATCH, RC_IMAGE), RELEASES),                  # the rehearsal
    (entry(RC_PATCH, "v2.8.0"), [RELEASES[0], FINAL]),      # after the release
    (entry("v2.9.1-rc.1", "v2.9.0-rc.1"),                   # of a later release
     [RELEASES[0], FINAL, NEXT_RC]),
])
def test_a_prerelease_cluster_patch_may_be_built_on_a_prerelease(patch, releases):
    assert errors([patch], releases) == []


@pytest.mark.parametrize("patch, releases, why", [
    # the release itself is never built on a prerelease
    (entry("v2.8.1", RC_IMAGE), RELEASES,
     "cluster patch v2.8.1: its image release v2.8.0-rc.2 is a prerelease. "
     "Only a prerelease cluster patch, the rehearsal of one, is built on a "
     "prerelease"),
    (entry("v2.9.1", "v2.9.0-rc.1"), [RELEASES[0], FINAL, NEXT_RC],
     "its image release v2.9.0-rc.1 is a prerelease"),
    # the floor holds for a prerelease too: no cluster patch before v2.8.0
    (entry("v2.7.9-rc.1", "v2.7.8"), RELEASES[:1], "is older than v2.8.0"),
    (entry("v2.7.10-rc.1", "v2.7.9-rc.3"),
     [RELEASES[0], release("v2.7.9-rc.3", "patch", "v2.7.8", "1.36.8", "1.36", 45)],
     "is older than v2.8.0"),
])
def test_the_floor_and_the_release_itself_keep_their_rule(patch, releases, why):
    found = errors([patch], releases)
    assert len(found) == 1 and why in found[0]


# --- the walk, with real files ---------------------------------------------------------
@pytest.fixture
def rehearsal(tmp_path):
    """releases.yaml and the manifests on disk, the graph build-graph.py
    makes of them, and what release-checks.py graph says about it."""
    source = tmp_path / "releases.yaml"
    source.write_text(yaml.safe_dump({
        "clusterPatches": [{"version": RC_PATCH, "imageRelease": RC_IMAGE,
                            "notes": "the rehearsal of v2.8.1"}],
        "releases": RELEASES}))
    files = {}
    for version, doc in ((RC_PATCH, patch_manifest(RC_PATCH)),
                         (RC_IMAGE, manifest(RC_IMAGE))):
        files[version] = tmp_path / ("%s.yaml" % version)
        files[version].write_text(yaml.safe_dump(doc))
    graph = tmp_path / "upgrade-graph.json"
    argv = [sys.executable, BUILD_GRAPH, str(source), "-o", str(graph),
            "--require-digests", "--require-manifests"]
    for rel in RELEASES:
        argv += ["--digest", "%s=%s" % (rel["version"], index_digest(rel["version"]))]
    for version, path in files.items():
        argv += ["--manifest", "%s=%s" % (version, path)]
    built = subprocess.run(argv, capture_output=True, text=True, check=False)
    assert built.returncode == 0, built.stderr
    env = fake_docker(tmp_path, {"%s:%s" % (IMAGE, rel["version"]):
                                 index(index_digest(rel["version"])) for rel in RELEASES})
    checked = release_checks("graph", str(graph), "--manifest",
                             "%s=%s" % (RC_PATCH, files[RC_PATCH]), env=env)
    return graph, files[RC_PATCH], checked


def test_the_release_tools_publish_the_graph_of_a_rehearsal(rehearsal):
    graph, built, checked = rehearsal
    doc = json.loads(graph.read_text())
    assert [rel["version"] for rel in doc["releases"]] == ["v2.7.8", RC_IMAGE]
    assert doc["clusterPatches"] == [{
        "version": RC_PATCH, "imageRelease": RC_IMAGE,
        "manifest": ASSET % RC_PATCH,
        "manifestSha256": hashlib.sha256(built.read_bytes()).hexdigest(),
        "blocked": False, "notes": "the rehearsal of v2.8.1"}]
    assert checked.returncode == 0, checked.stderr
    assert "(2 releases)" in checked.stdout
    assert "(1 cluster patches)" in checked.stdout


def on_the_rehearsal_graph(host, rehearsal, mode):
    """The node reads the graph the release tools built, where the
    rehearsal publishes it, and can fetch the manifest it names."""
    graph, built, _ = rehearsal
    host.write(ku.CONFIG_FILE, "mode: %s\ngraphUrl: %s\n" % (mode, GRAPH_URL))
    host.urls.clear()
    host.urls[GRAPH_URL] = graph.read_bytes()
    host.urls[ASSET % RC_PATCH] = built.read_bytes()
    return host


def test_a_node_of_the_prerelease_image_syncs_it_by_name(cluster, rehearsal):  # noqa: F811
    host = on_the_rehearsal_graph(
        cluster(version=RC_IMAGE, graph=RELEASES, patches=()), rehearsal, "manual")
    # not by itself
    assert printed(host, "plan") == (
        0, "v2.8.0-rc.2 is already the latest reachable release\n")
    assert run_cli(host, "run", "--yes") == 0
    assert cluster_release(host) == RC_IMAGE
    # by name
    rc, text = printed(host, "plan", "--to", RC_PATCH)
    assert rc == 0 and text.startswith(
        "v2.8.0-rc.2 -> v2.8.1-rc.1  [cluster patch] manifest sync, no reboot")
    assert run_cli(host, "run", "--yes", "--to", RC_PATCH) == 0
    assert cluster_release(host) == RC_PATCH
    assert sync_of(host)["phase"] == "DONE"
    assert sync_of(host)["imageRelease"] == RC_IMAGE
    assert state(host)["current"] == RC_IMAGE and host.reboots == 0
    assert printed(host, "plan") == (
        0, "v2.8.0-rc.2 is already the latest reachable release; the cluster "
           "runs v2.8.1-rc.1\n")


def test_the_operator_asks_a_node_of_the_prerelease_image_for_it(cluster, rehearsal):  # noqa: F811
    host = on_the_rehearsal_graph(
        cluster(version=RC_IMAGE, graph=RELEASES, patches=()), rehearsal, "managed")
    host.clock = TUESDAY
    assert run_cli(host, "agent") == 0
    assert cluster_release(host) == RC_IMAGE, "no target: nothing is synced"
    host.annotations[TARGET] = RC_PATCH
    assert run_cli(host, "agent") == 0
    assert cluster_release(host) == RC_PATCH
    assert host.annotations[DONE] == RC_PATCH
    assert host.annotations[RELEASE] == RC_IMAGE


def test_a_node_hops_into_the_prerelease_image_and_then_syncs_it(cluster, rehearsal):  # noqa: F811
    """From v2.7.8, as the rehearsal starts: one hop, then the sync."""
    host = on_the_rehearsal_graph(
        cluster(version="v2.7.8", graph=RELEASES, patches=()), rehearsal, "manual")
    assert run_cli(host, "run", "--yes", "--to", RC_PATCH) == 0
    host.write(ku.IMAGE_RELEASE_MANIFEST, yaml.safe_dump(manifest(RC_IMAGE)))
    host.annotations[RELEASE] = RC_IMAGE    # the agent's, after the reboot
    for _ in range(6):
        if not ku._active(state(host)):
            break
        run_cli(host, "resume", "--boot")
    assert host.reboots == 1 and state(host)["current"] == RC_IMAGE
    assert cluster_release(host) == RC_PATCH
    assert [h["result"] for h in state(host)["history"]] == ["ok", "synced"]
