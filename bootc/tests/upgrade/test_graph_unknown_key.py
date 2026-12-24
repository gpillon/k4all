"""A top-level list of the upgrade graph that a reader does not know, next to
`releases`, changes no answer of the release automation and of its CI helpers.

Each test gives a reader the repo's own graph with and without a
`clusterPatches` list (ADR-0012), and compares the two answers.

From v2.8.0 build-graph.py and release-checks.py know that list (k4all#300):
they publish it and check it, and refuse one that breaks its rules. For
them the same answer is asked twice: with a list they do not know, and, for
`releases`, with a `clusterPatches` list that keeps the rules. The shipped
upgrade tools are in test_shipped_tools.py.
"""

import json
import os
import subprocess
import sys

import pytest
import yaml

from conftest import REPO, ku
from planner import run as planner
from test_release_checks import fake_docker, index
from test_release_checks import run as release_checks
from test_vm_test import (DIGEST, evidence, next_patch, published_graph, releases_yaml,
                          run_check, vm_graph, with_candidate)

BUILD_GRAPH = os.path.join(REPO, "bootc", "upgrade", "build-graph.py")

GRAPH = {key: value for key, value in releases_yaml().items() if key != "clusterPatches"}
LAST = ku.load_graph(GRAPH)[-1].version
# Newer than every release: a reader that counts it gives another answer.
CLUSTER_PATCH = next_patch(LAST)
CLUSTER_PATCHES = [
    {"version": CLUSTER_PATCH, "imageRelease": LAST,
     "manifest": "https://example.invalid/%s/k4all-release.yaml" % CLUSTER_PATCH,
     "manifestSha256": "ab" * 32, "blocked": False, "notes": "a cluster patch"},
    {"version": next_patch(CLUSTER_PATCH)},     # one with nothing else in it
]


def with_key(graph):
    return dict(graph, clusterPatches=CLUSTER_PATCHES)


def with_unknown_key(graph):
    """A list that no reader knows, with the entries of CLUSTER_PATCHES."""
    return dict(graph, somethingNew=CLUSTER_PATCHES)


def with_floor(graph):
    """``graph`` with a v2.8.0 when it has none: a cluster patch is built on
    v2.8.0 or a later release."""
    if ku.parse_version(LAST) >= ku.parse_version("v2.8.0"):
        return graph
    last = graph["releases"][-1]
    return dict(graph, releases=graph["releases"] + [
        dict(last, version="v2.8.0", kind="minor", minFrom=LAST, notes="next")])


def both(tmp_path, name, graph, with_key=with_key):
    """The files of ``graph`` without and with the key: DIR/{plain,key}/name."""
    paths = []
    for directory, doc in (("plain", graph), ("key", with_key(graph))):
        path = tmp_path / directory / name
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(doc) if name.endswith(".json") else yaml.safe_dump(doc))
        paths.append(path)
    return paths


def answer(proc):
    return proc.returncode, proc.stdout, proc.stderr


def test_the_rules_of_the_graph_see_the_same_releases():
    plain, key = ku.load_graph(GRAPH), ku.load_graph(with_key(GRAPH))
    assert [rel.to_dict() for rel in key] == [rel.to_dict() for rel in plain]
    assert ku.validate_graph(key) == ku.validate_graph(plain) == []


def build_graph(path, graph):
    digests = [arg for rel in graph["releases"]
               for arg in ("--digest", "%s=%s" % (rel["version"], DIGEST))]
    return subprocess.run(
        [sys.executable, BUILD_GRAPH, str(path), "--require-digests"] + digests,
        capture_output=True, text=True, check=False)


def test_build_graph_publishes_the_same_graph_with_a_list_it_does_not_know(tmp_path):
    plain, key = [build_graph(path, GRAPH) for path in both(
        tmp_path, "releases.yaml", GRAPH, with_unknown_key)]
    assert plain.returncode == 0, plain.stderr
    assert answer(key) == answer(plain)
    assert "somethingNew" not in json.loads(key.stdout)


def test_build_graph_publishes_the_same_releases_with_cluster_patches(tmp_path):
    # the list keeps its rules here: test_cluster_patches.py has the others
    graph = with_floor(GRAPH)
    floor = graph["releases"][-1]["version"]
    patches = [{"version": next_patch(floor), "imageRelease": floor, "notes": "n"}]
    plain, key = [build_graph(path, graph) for path in both(
        tmp_path, "releases.yaml", graph, lambda doc: dict(doc, clusterPatches=patches))]
    assert plain.returncode == 0, plain.stderr
    assert (key.returncode, key.stderr) == (0, plain.stderr)
    assert json.loads(key.stdout)["releases"] == json.loads(plain.stdout)["releases"]
    assert json.loads(plain.stdout)["clusterPatches"] == []
    assert [p["version"] for p in json.loads(key.stdout)["clusterPatches"]] == [
        next_patch(floor)]


def registry_check(tmp_path, graph, with_key, plain=lambda doc: doc):
    """release-checks.py graph on ``graph`` as published, without and with
    the key, against a registry that has every release."""
    published = plain(published_graph(graph))
    env = fake_docker(tmp_path, {
        "%s:%s" % (published["image"], rel["version"]): index(rel["indexDigest"])
        for rel in published["releases"]})
    return [release_checks("graph", str(path), env=env)
            for path in both(tmp_path, "upgrade-graph.json", published, with_key)]


def test_the_registry_check_counts_the_same_releases(tmp_path):
    # with the empty list that build-graph.py always writes: from v2.8.0 on the
    # check wants it
    plain, key = registry_check(tmp_path, GRAPH, with_unknown_key,
                                plain=lambda doc: dict(doc, clusterPatches=[]))
    assert plain.returncode == 0, plain.stderr
    assert "(%d releases)" % len(GRAPH["releases"]) in key.stdout
    assert (key.returncode, key.stdout.replace("/key/", "/plain/"), key.stderr) == answer(plain)


def test_the_registry_check_counts_the_same_releases_with_cluster_patches(tmp_path):
    # a blocked one: it has no manifest to read (test_release_checks.py has
    # the ones that do)
    graph = with_floor(GRAPH)
    floor = graph["releases"][-1]["version"]
    patches = [{"version": next_patch(floor), "imageRelease": floor, "blocked": True}]
    # from the floor on build-graph.py always writes the list: the graph
    # without a cluster patch has an empty one
    plain, key = registry_check(tmp_path, graph,
                                lambda doc: dict(doc, clusterPatches=patches),
                                plain=lambda doc: dict(doc, clusterPatches=[]))
    assert plain.returncode == 0, plain.stderr
    assert "(%d releases)" % len(graph["releases"]) in key.stdout
    assert key.returncode == 0, key.stderr
    assert key.stdout.replace("/key/", "/plain/").startswith(plain.stdout)
    assert "(1 cluster patches)" in key.stdout


@pytest.mark.parametrize("latest", [LAST, CLUSTER_PATCH])
def test_each_track_starts_at_the_same_release(tmp_path, latest):
    plain, key = [
        planner("classify-since", "--latest", latest, "--repo", path.parents[2])
        for path in both(tmp_path, os.path.join("bootc", "upgrade", "releases.yaml"), GRAPH)]
    assert plain.returncode == 0, plain.stderr
    assert json.loads(key.stdout) == {"cluster": latest, "node": LAST}
    assert answer(key) == answer(plain)


@pytest.mark.parametrize("candidate, code", [
    ("", 0),
    (LAST, 0),              # an entry of `releases` that is not a tag yet
    (next_patch(CLUSTER_PATCHES[-1]["version"]), 1),    # not a tag, and no entry
])
def test_the_kind_e2e_tests_the_same_manifests(tmp_path, candidate, code):
    published = tmp_path / "published.json"
    published.write_text(json.dumps([
        {"tagName": rel["version"], "isDraft": False, "isPrerelease": False}
        for rel in GRAPH["releases"][:-1]]))
    plain, key = [
        planner("kind-manifests", "--releases", published, "--graph", path,
                "--candidate", candidate)
        for path in both(tmp_path, "releases.yaml", GRAPH)]
    assert plain.returncode == code, plain.stderr
    assert answer(key) == answer(plain)


def test_the_vm_test_starts_from_the_same_releases(tmp_path, capsys):
    # the candidate comes after the cluster patches: none of them is a start
    candidate = next_patch(CLUSTER_PATCHES[-1]["version"])
    source = with_candidate(GRAPH, candidate, LAST)
    answers = []
    for paths in zip(both(tmp_path / "published", "upgrade-graph.json", published_graph(GRAPH)),
                     both(tmp_path / "source", "releases.yaml", source)):
        assert vm_graph.main(["starts", str(paths[0]), str(paths[1]), candidate]) == 0
        answers.append(capsys.readouterr())
    assert json.loads(answers[0].out) == [LAST]
    assert answers[1] == answers[0]


def test_the_vm_test_hops_through_the_same_releases(tmp_path, capsys):
    start = GRAPH["releases"][0]["version"]
    before = published_graph({"releases": GRAPH["releases"][:-1]})
    answers = []
    for published, source in zip(both(tmp_path / "published", "upgrade-graph.json", before),
                                 both(tmp_path / "source", "releases.yaml", GRAPH)):
        assert vm_graph.main(["graph", str(published), str(source), LAST, DIGEST,
                              "--from", start]) == 0
        out, err = capsys.readouterr()
        answers.append((json.loads(out)["releases"], err))      # err: the plan
    assert "plan: %s -> " % start in answers[0][1]
    assert answers[1] == answers[0]


def test_the_node_checks_give_the_same_verdict(tmp_path, capsys):
    # the VM test and the lab: the node's versions against its graph entry
    node, _ = evidence(tmp_path)
    answers = []
    for path in both(tmp_path, "upgrade-graph.json", published_graph(GRAPH)):
        answers.append((run_check(node, path), capsys.readouterr()))
    assert answers[0][0] == 0, answers[0][1].out
    assert answers[1] == answers[0]
