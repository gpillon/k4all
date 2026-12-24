"""The watch's check of the published release manifests of the cluster patches
against the sha256 in Latest's upgrade graph, and the script that fetches its
facts (k4all#300)."""

import datetime
import hashlib
import json
import os
import subprocess
import sys

import pytest

from planner import UPGRADE, run
from release_planner.facts import FactError, Facts
from release_planner.watch_checks import manifests
from test_release_checks import checks
from test_release_planner_cluster_patches import SHA, graph, patch, url

OTHER = "cd" * 32
ASSETS = {url(version): SHA for version in ("v2.8.1", "v2.8.4", "v2.8.6")}


@pytest.fixture
def check(tmp_path):
    def check(doc=None, assets=None):
        (tmp_path / "manifests.json").write_text(json.dumps({
            "release": "v2.8.6", "graph": doc or graph(),
            "assets": ASSETS if assets is None else assets}))
        return manifests.check(Facts(str(tmp_path), datetime.date(2027, 3, 7), str(tmp_path)))
    return check


def test_the_published_manifests_are_green(check):
    red, lines = check()
    assert red == []
    [blocked] = [line for line in lines if "v2.8.2" in line]
    assert "blocked" in blocked


def test_a_graph_from_before_the_cluster_patches_is_green(check):
    red, [line] = check({"releases": [{"version": "v2.7.8"}]}, {})
    assert red == [] and "no cluster patch" in line


def test_a_manifest_that_changed_is_red(check):
    [reason], _ = check(assets=dict(ASSETS, **{url("v2.8.4"): OTHER}))
    for word in ("v2.8.4", "graph of v2.8.6", SHA, OTHER, url("v2.8.4"), "wait"):
        assert word in reason


def test_a_missing_asset_is_red(check):
    [reason], _ = check(assets=dict(ASSETS, **{url("v2.8.1"): None}))
    assert "v2.8.1" in reason and "missing" in reason and url("v2.8.1") in reason


def test_an_asset_that_could_not_be_fetched_is_red_and_not_missing(check):
    [reason], _ = check(assets={key: sha for key, sha in ASSETS.items() if "v2.8.1/" not in key})
    assert "could not check" in reason and "v2.8.1" in reason and "missing" not in reason


@pytest.mark.parametrize("assets", [{}, {url("v2.8.1"): None}, {url("v2.8.1"): OTHER}])
@pytest.mark.parametrize("fields", [{}, {"manifest": None}])
def test_the_asset_of_a_blocked_one_does_not_matter(check, assets, fields):
    # nothing reads it, and its release may be made dark: red would never end
    doc = {"releases": [{"version": "v2.8.0"}],
           "clusterPatches": [patch("v2.8.1", blocked=True, **fields)]}
    red, [line] = check(doc, assets)
    assert red == [] and "v2.8.1 is blocked" in line


@pytest.mark.parametrize("change", [
    {}, {"v2.8.1": b"other"}, {"v2.8.4": None}, {"v2.8.1": b"other", "v2.8.6": None}])
def test_the_watch_and_the_release_job_agree(check, change):
    # release-checks.py graph compares the same assets before a graph is published
    files = {"v2.8.1": b"1", "v2.8.4": b"4", "v2.8.6": b"6"}
    doc = graph()
    for entry in doc["clusterPatches"]:
        if entry["version"] in files:
            entry["manifestSha256"] = hashlib.sha256(files[entry["version"]]).hexdigest()
    files.update(change)

    def read(address):
        [data] = [data for version, data in files.items() if url(version) == address]
        if data is None:
            raise LookupError("HTTP 404")
        return data

    job = checks.cluster_patch_errors(doc, checks.load_tool(), read=read)
    red, _ = check(doc, {url(version): data and hashlib.sha256(data).hexdigest()
                         for version, data in files.items()})
    assert len(red) == len(job) == len(change)
    for version, reason, error in zip(sorted(change), red, job):
        assert version in reason and version in error


@pytest.mark.parametrize("missing", ["manifest", "manifestSha256"])
def test_an_entry_that_no_node_can_use_is_red(check, missing):
    doc = {"releases": [{"version": "v2.8.0"}],
           "clusterPatches": [patch("v2.8.1", **{missing: None})]}
    [reason], _ = check(doc, {url("v2.8.1"): SHA})
    assert "v2.8.1" in reason and missing in reason


@pytest.mark.parametrize("doc", [[], {"release": "v2.8.6"},
                                 {"release": "v2.8.6", "graph": [], "assets": {}},
                                 {"release": "v2.8.6", "graph": {}, "assets": {}},
                                 {"release": "v2.8.6", "graph": {"releases": []}, "assets": 5}])
def test_facts_of_another_shape_are_no_answer(tmp_path, doc):
    (tmp_path / "manifests.json").write_text(json.dumps(doc))
    with pytest.raises(FactError):
        manifests.check(Facts(str(tmp_path), datetime.date(2027, 3, 7), str(tmp_path)))


# --- the script -----------------------------------------------------------------
GRAPH_URL = "https://github.com/gpillon/k4all/releases/download/v2.8.6/upgrade-graph.json"


@pytest.fixture
def fetch(tmp_path, monkeypatch):
    """Runs manifests.sh with a `gh` whose Latest release is v2.8.6 and a
    `curl` that knows {url: text, or the HTTP code of an error, 0 for none}."""
    bin_dir, facts = tmp_path / "bin", tmp_path / "facts"
    bin_dir.mkdir()
    facts.mkdir()
    (bin_dir / "gh").write_text(
        "#!/bin/sh\nprintf 'HTTP/2.0 200 OK\\r\\n\\r\\n{\"tag_name\": \"v2.8.6\"}'\n")
    (bin_dir / "curl").write_text("""#!%s
import json, sys
args = sys.argv[1:]
answer = json.load(open(%r)).get(args[args.index("--url") + 1], 404)
if answer == 0:
    sys.exit(6)
if isinstance(answer, str):
    open(args[args.index("-o") + 1], "w").write(answer)
code = 200 if isinstance(answer, str) else answer
if "-w" in args:
    print(code, end="")
sys.exit(22 if code >= 400 and any(a.startswith("-f") for a in args) else 0)
""" % (sys.executable, str(tmp_path / "web.json")))
    for tool in bin_dir.iterdir():
        tool.chmod(0o755)
    monkeypatch.setenv("PATH", "%s:%s" % (bin_dir, os.environ["PATH"]))
    monkeypatch.delenv("REPOSITORY", raising=False)

    def fetch(web):
        (tmp_path / "web.json").write_text(json.dumps(web))
        proc = subprocess.run(["bash", os.path.join(UPGRADE, "watch-facts", "manifests.sh"), facts],
                              capture_output=True, text=True, check=False, timeout=60)
        path = facts / "manifests.json"
        return proc, json.loads(path.read_text()) if path.exists() else None
    return fetch


def test_the_script_gives_the_sha256_of_each_asset(fetch):
    doc = graph()
    proc, facts = fetch({GRAPH_URL: json.dumps(doc), url("v2.8.1"): "one\n", url("v2.8.6"): "six\n"})
    assert proc.returncode == 0, proc.stderr
    assert facts == {"release": "v2.8.6", "graph": doc, "assets": {
        url("v2.8.1"): hashlib.sha256(b"one\n").hexdigest(),
        url("v2.8.4"): None,        # 404
        url("v2.8.6"): hashlib.sha256(b"six\n").hexdigest()}}


def test_the_script_does_not_fetch_the_asset_of_a_blocked_one(fetch):
    doc = {"releases": [{"version": "v2.8.0"}], "clusterPatches": [patch("v2.8.1", blocked=True)]}
    proc, facts = fetch({GRAPH_URL: json.dumps(doc), url("v2.8.1"): 0})
    assert proc.returncode == 0, proc.stderr
    assert facts["assets"] == {}


@pytest.mark.parametrize("answer", [0, 503])
def test_an_asset_with_no_answer_is_left_out_of_the_facts(fetch, answer):
    proc, facts = fetch({GRAPH_URL: json.dumps(graph()), url("v2.8.1"): answer})
    assert proc.returncode == 1 and url("v2.8.1") in proc.stderr
    assert url("v2.8.1") not in facts["assets"] and facts["assets"][url("v2.8.4")] is None


@pytest.mark.parametrize("answer", [404, 0, "not JSON"])
def test_without_the_graph_there_is_no_fact(fetch, answer):
    fetch({GRAPH_URL: json.dumps(graph())})     # the facts of an earlier run
    proc, facts = fetch({GRAPH_URL: answer})
    assert proc.returncode == 1 and facts is None


def test_a_graph_without_cluster_patches_needs_no_asset(fetch):
    proc, facts = fetch({GRAPH_URL: json.dumps({"releases": [{"version": "v2.8.6"}],
                                                "clusterPatches": []})})
    assert proc.returncode == 0, proc.stderr
    assert facts["assets"] == {}


def test_the_watch_runs_the_check(tmp_path):
    (tmp_path / "manifests.json").write_text(json.dumps(
        {"release": "v2.8.6", "graph": graph(), "assets": dict(ASSETS, **{url("v2.8.4"): None})}))
    out = run("watch", "--today", "2027-03-07", "--facts", tmp_path).stdout
    assert "## " + manifests.TITLE in out
    assert any(line.startswith("- **RED**") and "v2.8.4" in line for line in out.splitlines())
