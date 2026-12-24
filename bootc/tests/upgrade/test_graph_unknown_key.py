"""A top-level list of the upgrade graph that a reader does not know, next to
`releases`, changes no answer of the release automation and of its CI helpers.

Each test gives a reader the repo's own graph with and without a
`clusterPatches` list (ADR-0012), and compares the two answers.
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


def both(tmp_path, name, graph):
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


def test_build_graph_publishes_the_same_releases(tmp_path):
    digests = [arg for rel in GRAPH["releases"]
               for arg in ("--digest", "%s=%s" % (rel["version"], DIGEST))]
    plain, key = [
        subprocess.run([sys.executable, BUILD_GRAPH, str(path), "--require-digests"] + digests,
                       capture_output=True, text=True, check=False)
        for path in both(tmp_path, "releases.yaml", GRAPH)]
    assert plain.returncode == 0, plain.stderr
    # `releases` only: whether the key is published is not decided here
    assert (key.returncode, key.stderr) == (0, plain.stderr)
    assert json.loads(key.stdout)["releases"] == json.loads(plain.stdout)["releases"]


def test_the_registry_check_counts_the_same_releases(tmp_path):
    published = published_graph(GRAPH)
    env = fake_docker(tmp_path, {
        "%s:%s" % (published["image"], rel["version"]): index(rel["indexDigest"])
        for rel in published["releases"]})
    plain, key = [release_checks("graph", str(path), env=env)
                  for path in both(tmp_path, "upgrade-graph.json", published)]
    assert plain.returncode == 0, plain.stderr
    assert "(%d releases)" % len(GRAPH["releases"]) in key.stdout
    assert (key.returncode, key.stdout.replace("/key/", "/plain/"), key.stderr) == answer(plain)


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
