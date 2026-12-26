"""The releases that a person gave up (k4all#413, ADR-0019): the list `givenUp` of
releases.yaml, what build-graph.py says about it, and what the published upgrade tools do
with a graph that has it.
"""

import json
import os
import subprocess
import sys

import pytest
import yaml

from conftest import REPO, release
from planner import UPGRADE
from release_planner import given_up
from test_graph import shipped_tool

BUILD_GRAPH = os.path.join(UPGRADE, "build-graph.py")
WHY = "Cilium 1.21 loses the routes of a node that restarts."


def gave_up(version="v2.9.0", **fields):
    return dict({"version": version, "date": "2027-01-08", "reason": WHY, "wasLatest": False},
                **fields)


def of_28(version, min_from="v2.8.0", kind="patch", **fields):
    return release(version, kind, min_from, "1.36.8", "1.36", 45, **fields)


def of_137(version, min_from, kind="minor", **fields):
    return release(version, kind, min_from, "1.37.1", "1.37", 45, **fields)


V280 = of_28("v2.8.0", "v2.7.8", "minor")
UNTIL_28 = [of_28("v2.7.8", "v2.7.0"), V280]
PATCH = {"version": "v2.8.1", "imageRelease": "v2.8.0", "notes": "n"}


def doc_of(*given, more=(), patches=(PATCH,)):
    return {"givenUp": list(given), "clusterPatches": list(patches), "releases": UNTIL_28 + list(more)}


def build(tmp_path, doc, *args):
    path = tmp_path / "releases.yaml"
    path.write_text(doc if isinstance(doc, str) else yaml.safe_dump(doc))
    return subprocess.run([sys.executable, BUILD_GRAPH, str(path), *args],
                          capture_output=True, text=True, check=False)


# --- what build-graph.py publishes ------------------------------------------------------
def test_the_published_graph_has_the_list_and_not_the_release(tmp_path):
    proc = build(tmp_path, doc_of(gave_up(), more=[of_28("v2.8.4")]))
    assert proc.returncode == 0, proc.stderr
    graph = json.loads(proc.stdout)
    assert graph["givenUp"] == [gave_up()]
    assert [row["version"] for row in graph["releases"]] == ["v2.7.8", "v2.8.0", "v2.8.4"]


def test_the_replacement_is_in_the_published_graph(tmp_path):
    proc = build(tmp_path, doc_of(gave_up(replacedBy="v2.10.0"), more=[of_137("v2.10.0", "v2.8.0")]))
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["givenUp"] == [gave_up(replacedBy="v2.10.0")]


def test_a_date_is_a_text_in_the_graph_with_and_without_quotes(tmp_path):
    for date in ("2027-01-08", "'2027-01-08'"):
        text = yaml.safe_dump(doc_of()).replace("givenUp: []", "givenUp:\n- version: v2.9.0\n"
                                                "  date: %s\n  reason: >-\n    One\n    sentence.\n"
                                                "  wasLatest: false" % date)
        proc = build(tmp_path, text)
        assert proc.returncode == 0, proc.stderr
        assert json.loads(proc.stdout)["givenUp"] == [gave_up(reason="One sentence.")]


@pytest.mark.parametrize("doc", [{}, {"givenUp": None}, {"givenUp": []}])
def test_a_file_without_the_list_gives_an_empty_one(tmp_path, doc):
    proc = build(tmp_path, dict(doc, releases=UNTIL_28))
    assert proc.returncode == 0 and json.loads(proc.stdout)["givenUp"] == [], proc.stderr


# --- what the file alone shows ----------------------------------------------------------------
@pytest.mark.parametrize("doc, why", [
    # an entry that cannot be read
    (doc_of("v2.9.0"), "entry 1 of `givenUp` has no version"),
    (doc_of(gave_up("2.9")), "entry 1 of `givenUp` has no version"),
    (doc_of(gave_up("v2.9.0-rc.1")), "entry 1 of `givenUp` has no version"),
    (dict(doc_of(), givenUp={"v2.9.0": {}}), "`givenUp` is not a list"),
    (doc_of(gave_up(date="yesterday")), "no `date`"), (doc_of(gave_up(date=None)), "no `date`"),
    (doc_of(gave_up(reason=" ")), "no `reason`"), (doc_of(gave_up(reason=["x"])), "no `reason`"),
    (doc_of(gave_up(wasLatest=None)), "When it is not sure, it was Latest"),
    (doc_of(gave_up(wasLatest="false")), "When it is not sure, it was Latest"),
    (doc_of(gave_up(waslatest=False)), "none of its own: waslatest"),
    (doc_of(gave_up(replacedBy="2.10")), "is no version"),
    (doc_of(gave_up(), gave_up()), "in `givenUp` twice"),
    # a number is never used again
    (doc_of(gave_up(), more=[of_137("v2.9.0", "v2.8.0")]), "v2.9.0 was given up, and is listed"),
    (doc_of(gave_up("v2.8.1")), "v2.8.1 was given up, and is listed"),
    # its patches leave with it
    (doc_of(gave_up(), more=[of_137("v2.9.1", "v2.9.0", "patch")]), "v2.9.1 is a patch of v2.9.0"),
    (doc_of(gave_up(), patches=[dict(PATCH, version="v2.9.1")]), "v2.9.1 is a patch of v2.9.0"),
    # nothing names it
    (doc_of(gave_up(), more=[of_137("v2.10.0", "v2.9.0")]), "v2.10.0 has `minFrom: v2.9.0`"),
    (doc_of(gave_up("v2.8.4"), patches=[dict(PATCH, version="v2.8.5", imageRelease="v2.8.4")]),
     "v2.8.5 has `imageRelease: v2.8.4`"),
    (doc_of(gave_up(), patches=[dict(PATCH, blocked=True, takenOverBy="v2.9.0")]),
     "v2.8.1 has `takenOverBy: v2.9.0`"),
    (doc_of(gave_up(), patches=[dict(PATCH, blocked=True, fixedBy="v2.9.0")]),
     "v2.8.1 has `fixedBy: v2.9.0`"),
    # who takes its place
    (doc_of(gave_up(replacedBy="v2.10.0")), "releases.yaml does not list"),
    (doc_of(gave_up(replacedBy="v2.8.4"), more=[of_28("v2.8.4")]), "no newer release"),
    (doc_of(gave_up(replacedBy="v2.9.1")), "only the next minor takes the place"),
    # one that was Latest
    (doc_of(gave_up(wasLatest=True)), "it stays in `releases` with `blocked: true` until"),
    (doc_of(gave_up("v2.8.4", wasLatest=True, replacedBy="v2.8.5"), more=[of_28("v2.8.5")]),
     "v2.8.4 is a patch that was Latest: it stays listed")])
def test_what_is_wrong_with_the_list_stops_the_graph(tmp_path, doc, why):
    proc = build(tmp_path, doc)
    assert proc.returncode == 1 and why in proc.stderr and proc.stdout == ""


@pytest.mark.parametrize("doc", [
    # a node patch that raised the Kubernetes version, and the one that goes back
    doc_of(gave_up("v2.8.4", replacedBy="v2.8.5"), more=[of_28("v2.8.5")]),
    # a minor that was Latest leaves with its patches, in the pull request of its replacement
    doc_of(gave_up(wasLatest=True, replacedBy="v2.10.0"),
           gave_up("v2.9.1", wasLatest=True, replacedBy="v2.10.0"),
           more=[of_137("v2.10.0", "v2.8.0")]),
    # two minors in a row
    doc_of(gave_up(replacedBy="v2.11.0"), gave_up("v2.10.0", replacedBy="v2.11.0"),
           more=[of_137("v2.11.0", "v2.8.0")]),
    # what the minor had taken over goes out in the next one
    doc_of(gave_up(), patches=[dict(PATCH, blocked=True, takenOverBy="v2.10.0")])])
def test_what_is_right(tmp_path, doc):
    proc = build(tmp_path, doc)
    assert proc.returncode == 0, proc.stderr


def test_a_given_up_release_is_never_forgotten(tmp_path):
    before = tmp_path / "before.json"
    args = "--previous-graph", str(before)
    before.write_text(json.dumps({"schema": 1, "givenUp": [gave_up()], "clusterPatches": []}))
    proc = build(tmp_path, doc_of(), *args)
    assert proc.returncode == 1 and "v2.9.0 was given up in the graph of the release before" in proc.stderr
    # it can get a replacement
    now = doc_of(gave_up(replacedBy="v2.10.0"), more=[of_137("v2.10.0", "v2.8.0")])
    assert build(tmp_path, now, *args).returncode == 0
    # and a graph from before the list has none
    before.write_text(json.dumps({"schema": 1, "clusterPatches": []}))
    assert build(tmp_path, doc_of(), *args).returncode == 0


def test_the_list_of_this_repository_is_right():
    with open(os.path.join(REPO, "bootc", "upgrade", "releases.yaml"), encoding="utf-8") as fh:
        assert given_up.problems(yaml.safe_load(fh)) == []


# --- the published tools ----------------------------------------------------------------------
# What a node does with such a graph is up to the tool that it runs, and no release can
# change that any more.
GRAPHS = {
    "given up": (doc_of(gave_up()), {"v2.8.0": [], "v2.9.0": []}),
    "then the urgent patch": (doc_of(gave_up(), more=[of_28("v2.8.4")]),
                              {"v2.7.8": ["v2.8.0", "v2.8.4"], "v2.8.0": ["v2.8.4"], "v2.9.0": []}),
    "then the next minor": (
        doc_of(gave_up(replacedBy="v2.10.0"), more=[of_28("v2.8.4"), of_137("v2.10.0", "v2.8.4")]),
        {"v2.7.8": ["v2.8.0", "v2.8.4", "v2.10.0"], "v2.8.0": ["v2.8.4", "v2.10.0"],
         "v2.9.0": ["v2.10.0"]}),
    # the bad patch had raised the Kubernetes version
    "a node patch": (doc_of(gave_up("v2.8.4", replacedBy="v2.8.5"), more=[of_28("v2.8.5")]),
                     {"v2.8.0": ["v2.8.5"], "v2.8.4": ["v2.8.5"]}),
}


@pytest.mark.parametrize("name", GRAPHS)
@pytest.mark.parametrize("tag", ["v2.2.4", "v2.7.2", "v2.7.8", "v2.8.0", "v2.8.1"])
def test_the_published_tools_read_the_graph(tmp_path, tag, name):
    tool, (doc, paths) = shipped_tool(tag, tmp_path), GRAPHS[name]
    graph = json.loads(build(tmp_path, doc).stdout)
    releases = tool.load_graph(graph)
    assert tool.validate_graph(releases) == []
    assert {start: [rel.version for rel in tool.plan_path(releases, start)]
            for start in paths} == paths
    # by itself a node takes the urgent patch, and no minor
    for start, path in paths.items():
        first = tool.auto_allowed(tool.plan_path(releases, start), start, "patch")
        assert [rel.version for rel in first] == [
            version for version in path[:1] if not version.endswith(".0")]
