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
from planner import UPGRADE, run
from release_planner import given_up
from release_planner.versions import release_key
from test_graph import RELEASE_MANIFEST_PATH, missing_tag, rp, shipped_tool

BUILD_GRAPH = os.path.join(UPGRADE, "build-graph.py")
VM_GRAPH = os.path.join(REPO, "bootc", "tests", "vm", "vm-graph.py")
RELEASES = "bootc/upgrade/releases.yaml"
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


V284, V2100 = of_28("v2.8.4"), of_137("v2.10.0", "v2.8.0")


@pytest.mark.parametrize("doc, latest, since", [
    # nobody gave v2.9.0 up: every way to v2.10.0 goes through it
    (doc_of(more=[V284, of_137("v2.9.0", "v2.8.0"), of_137("v2.10.0", "v2.9.0")]), "v2.8.4",
     ["v2.8.4", "v2.9.0"]),
    # it was given up: the last node patch before the minor takes its place
    (doc_of(gave_up(replacedBy="v2.10.0"), more=[V284, V2100]), "v2.8.4", ["v2.8.4"]),
    (doc_of(gave_up(wasLatest=True, replacedBy="v2.10.0"), more=[V284, V2100]), "v2.8.4", ["v2.8.4"]),
    # it stays a prerelease, and its own graph does not know the patch that came after it
    (doc_of(more=[of_137("v2.9.0", "v2.8.0")]), "v2.8.4", ["v2.8.0", "v2.8.4"]),
    # two in a row
    (doc_of(gave_up(replacedBy="v2.11.0"), gave_up("v2.10.0", replacedBy="v2.11.0"),
            more=[V284, of_137("v2.11.0", "v2.8.4")]), "v2.8.4", ["v2.8.4"]),
    # the urgent patch, and a patch that was given up
    (doc_of(gave_up(), more=[V284]), "v2.8.1", ["v2.8.0", "v2.8.1"]),
    (doc_of(gave_up("v2.8.4", replacedBy="v2.8.5"), more=[of_28("v2.8.5")]), "v2.8.0", ["v2.8.0"])])
def test_the_lab_does_not_ask_what_changed_since_a_given_up_release(tmp_path, doc, latest, since):
    rows = [dict(row, indexDigest="sha256:" + "a" * 64) for row in doc["releases"]]
    proc = build(tmp_path, dict(doc, releases=rows))
    assert proc.returncode == 0, proc.stderr
    graph, new = tmp_path / "upgrade-graph.json", doc["releases"][-1]["version"]
    graph.write_text(proc.stdout)
    said = run("lab-since", "--graph", graph, "--version", new, "--latest", latest)
    assert said.returncode == 0, said.stderr
    assert [line.split()[0] for line in said.stdout.splitlines()] == since
    # and no hop of the lab starts there
    hops = subprocess.run([sys.executable, VM_GRAPH, "hops", str(graph), new, "--from", "both"],
                          capture_output=True, text=True, check=False)
    assert hops.returncode == 0, hops.stderr
    starts = {hop["start"] for hop in json.loads(hops.stdout)}
    assert starts & set(since) and not starts & {row["version"] for row in doc["givenUp"]}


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
    (doc_of(gave_up(kubernetesGoesBack="yes")), "it is `true` or not there"),
    (doc_of(gave_up(wasLatest=True, kubernetesGoesBack=True)), "only for a release that was never Latest"),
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
    (doc_of(gave_up(replacedBy="v2.10.0"), gave_up("v2.10.0")),
     "v2.9.0 has `replacedBy: v2.10.0`, which was given up too: take that line out"),
    (doc_of(gave_up(wasLatest=True, replacedBy="v2.10.0"), gave_up("v2.10.0")),
     "v2.10.0 can only be given up in the pull request of the release that takes the place of both"),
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
    # a person accepted that Kubernetes goes back
    doc_of(gave_up(replacedBy="v2.10.0", kubernetesGoesBack=True), more=[of_28("v2.10.0", kind="minor")]),
    # two minors in a row, before and after there is one that takes their place
    doc_of(gave_up(), gave_up("v2.10.0")),
    doc_of(gave_up(replacedBy="v2.11.0"), gave_up("v2.10.0", replacedBy="v2.11.0"),
           more=[of_137("v2.11.0", "v2.8.0")]),
    # what the minor had taken over goes out in the next one
    doc_of(gave_up(), patches=[dict(PATCH, blocked=True, takenOverBy="v2.10.0")])])
def test_what_is_right(tmp_path, doc):
    proc = build(tmp_path, doc)
    assert proc.returncode == 0, proc.stderr


# --- what may be older after it ----------------------------------------------------------------
def goes_back(old, new, kubernetes=("1.37.1", "1.37.2"), version="v2.10.0", **fields):
    (entry,) = given_up.read({"givenUp": [gave_up(replacedBy=version, **fields)]}).values()
    return given_up.goes_back(entry, version, (old, kubernetes[0]), (new, kubernetes[1]))


NEWER = {"cilium": "1.21.0", "k4all-operator": "v0.9.0", "kube-vip": "latest"}


@pytest.mark.parametrize("new, was_latest, found", [
    ({"cilium": "1.21.1", "k4all-operator": "v0.9.1", "kube-vip": "latest"}, True, []),
    # nobody has it by itself: the component that was bad goes back
    ({"cilium": "1.20.6", "k4all-operator": "v0.9.0"}, False, []),
    ({"cilium": "1.20.6", "k4all-operator": "v0.9.0"}, True, ["cilium"]),
    # an older operator does nothing on a cluster that had the newer one
    ({"cilium": "1.20.6", "k4all-operator": "v0.8.2"}, False, ["k4all-operator"]),
    ({"cilium": "1.20.6", "k4all-operator": "v0.8.2"}, True, ["cilium", "k4all-operator"]),
    ({"cilium": "1.21.0"}, False, [])])         # it is taken out, which is another question
def test_which_component_may_go_back(new, was_latest, found):
    said = goes_back(NEWER, new, wasLatest=was_latest)
    assert len(said) == len(found)
    for name, text in zip(found, said):
        assert text == "v2.10.0 pins %s %s, and v2.9.0, which was given up, had %s: a cluster on it " \
            "would go back" % (name, new[name], NEWER[name])


def test_a_person_accepts_that_kubernetes_goes_back_a_minor():
    (said,) = goes_back({}, {}, ("1.37.1", "1.36.9"))
    for word in ("v2.10.0 has Kubernetes 1.36.9, and v2.9.0, which was given up, had 1.37.1",
                 "has to be installed again", "`kubernetesGoesBack: true` on v2.9.0 in `givenUp`",
                 "the text of its GitHub release"):
        assert word in said
    assert goes_back({}, {}, ("1.37.1", "1.36.9"), kubernetesGoesBack=True) == []
    assert goes_back({}, {}, ("1.37.2", "1.37.1")) == []            # a patch is no minor


@pytest.mark.parametrize("new", ["1.36.9", "1.37.0"])
def test_nobody_can_accept_it_for_a_release_that_was_latest(new):
    (said,) = goes_back({}, {}, ("1.37.1", new), wasLatest=True)
    assert "clusters run it, and Kubernetes does not go back" in said and "accept" not in said


def after_a_given_up_release(doc, show):
    """given_up.goes_back() of each release in releases.yaml that is newer than a given-up
    one. show(tag, path): a file at a tag, or of the tree for the newest release, which may
    have no tag yet."""
    def pins(text):
        return {name: str(spec["version"]) for name, spec in yaml.safe_load(text)["spec"]["components"].items()
                if spec.get("version") and spec.get("management") != "Removed"}
    found = []
    for entry in given_up.read(doc).values():
        (kubernetes,) = [row["kubernetes"] for row in yaml.safe_load(show(entry.version, RELEASES))["releases"]
                         if row["version"] == entry.version]
        old = pins(show(entry.version, RELEASE_MANIFEST_PATH)), kubernetes
        for row in doc["releases"]:
            if release_key(row["version"]) > release_key(entry.version) and not row.get("blocked"):
                new = pins(show(row["version"], RELEASE_MANIFEST_PATH)) if row.get("syncManifest") else {}
                found += given_up.goes_back(entry, row["version"], old, (new, row["kubernetes"]))
    return found


def test_no_release_takes_back_what_a_given_up_one_had():
    with open(os.path.join(REPO, RELEASES), encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    newest = max((row["version"] for row in doc["releases"]), key=release_key)

    def show(tag, path):
        text = rp.git_show("refs/tags/" + tag, path)
        if text is None and tag != newest:
            missing_tag(tag)
        if text is None:
            with open(os.path.join(REPO, path), encoding="utf-8") as fh:
                return fh.read()
        return text
    assert after_a_given_up_release(doc, show) == []


def test_that_check_reads_the_tags():
    def show(tag, path):
        old = tag == "v2.9.0"
        if path == RELEASES:
            return yaml.safe_dump({"releases": UNTIL_28 + [of_137("v2.9.0", "v2.8.0")]})
        return yaml.safe_dump({"spec": {"components": {
            "k4all-operator": {"version": "v0.9.0" if old else "v0.8.2"}, "cilium": {"version": "1.21.0"}}}})
    doc = doc_of(gave_up(), more=[of_28("v2.8.4", syncManifest=True)])
    assert after_a_given_up_release(doc, show) == []        # it is older, and brings nothing to v2.9.0
    doc = doc_of(gave_up(), more=[of_28("v2.10.0", kind="minor", syncManifest=True)])
    operator, kubernetes = after_a_given_up_release(doc, show)
    assert "k4all-operator v0.8.2" in operator and "Kubernetes 1.36.8" in kubernetes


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
    # no rule of the graph stops the way back to an older Kubernetes minor: the preflight of
    # the hop does (test_older_kubernetes.py)
    "then the next minor with the older Kubernetes": (
        doc_of(gave_up(replacedBy="v2.10.0", kubernetesGoesBack=True),
               more=[of_28("v2.10.0", kind="minor")]),
        {"v2.8.0": ["v2.10.0"], "v2.9.0": ["v2.10.0"]}),
    # a later release with the newer Kubernetes is no way round it
    "and a minor after it that has the newer one again": (
        doc_of(gave_up(replacedBy="v2.10.0", kubernetesGoesBack=True),
               more=[of_28("v2.10.0", kind="minor"), of_137("v2.11.0", "v2.10.0")]),
        {"v2.9.0": ["v2.10.0", "v2.11.0"]}),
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
