"""The promotion of a candidate (#254): release-planner.py promote and
promoted, the two scripts that fetch the facts and change the release, and
what .github/workflows/promotion.yaml may do."""

import json
import os
import re
import stat
import subprocess
from types import SimpleNamespace

import pytest
import yaml

from conftest import release
from planner import UPGRADE, run
from test_lab_workflow import WORKFLOWS, triggers

RUN_URL = "https://github.com/gpillon/k4all/actions/runs/7"
PROMOTE, STAY, NOTHING = 0, 1, 3        # the exit codes


def sha(char):
    return "sha256:" + char * 64


ASSETS = {"k4all-release.yaml": sha("a"), "upgrade-graph.json": sha("b"),
          "k4all-bridge.sh": sha("c")}
CLUSTER, NODE = ("kind-e2e", "vm-sync"), ("kind-e2e", "vm-test")


def patch(version, **fields):
    return dict({"version": version, "imageRelease": "v2.8.0", "notes": "n"}, **fields)


class World:
    """GitHub's releases, the tags, releases.yaml of main and the check
    results, as promote-facts.sh lays them out. v2.8.0 is Latest."""

    def __init__(self, path):
        self.path = path
        self.facts, self.repo = path / "facts", path / "repo"
        self.releases = [
            {"tagName": "headlamp-plugin-v0.6.0", "isDraft": False, "isPrerelease": False,
             "isLatest": False, "publishedAt": "2026-12-24T19:00:00Z"}]
        self.tags = []
        self.graph = {"releases": [], "clusterPatches": []}
        self.assets, self.results = {}, {}
        self.node("v2.7.8", prerelease=False)
        self.node("v2.8.0", prerelease=False, isLatest=True)

    def publish(self, tag, prerelease=True, assets=None, **fields):
        self.releases.insert(0, dict(
            {"tagName": tag, "isDraft": False, "isPrerelease": prerelease, "isLatest": False,
             "publishedAt": "2026-12-29T10:00:00Z"}, **fields))
        self.tags.append(tag)
        self.assets[tag] = dict(ASSETS if assets is None else assets)

    def node(self, tag, blocked=False, **fields):
        self.publish(tag, **fields)
        self.graph["releases"].append(
            release(tag, "patch", "v2.7.0", "1.36.8", "1.36", 45, syncManifest=True,
                    blocked=blocked))

    def cluster(self, tag, blocked=False, checks=CLUSTER, **fields):
        self.publish(tag, **fields)
        self.graph["clusterPatches"].append(patch(tag, blocked=blocked))
        for check in checks:
            self.passed(tag, check)

    def passed(self, tag, check, /, **fields):
        self.results.setdefault(tag, {})[check] = dict(
            {"check": check, "version": tag, "result": "passed", "assets": dict(self.assets[tag]),
             "run": RUN_URL}, **fields)

    def write(self):
        """The facts, as files. A result that is a text is written as it is."""
        (self.repo / "bootc" / "upgrade").mkdir(parents=True, exist_ok=True)
        (self.repo / "bootc" / "upgrade" / "releases.yaml").write_text(yaml.safe_dump(self.graph))
        self.facts.mkdir(exist_ok=True)
        (self.facts / "releases.json").write_text(json.dumps(self.releases))
        (self.facts / "tags.json").write_text(json.dumps(self.tags))
        for tag, assets in self.assets.items():
            results = self.facts / tag / "results"
            results.mkdir(parents=True, exist_ok=True)
            (self.facts / tag / "release.json").write_text(json.dumps({"assets": [
                {"name": name, "state": "uploaded", "digest": digest}
                for name, digest in assets.items()]}))
            for check, result in self.results.get(tag, {}).items():
                (results / (check + ".json")).write_text(
                    result if isinstance(result, str) else json.dumps(result))

    def ask(self, candidate="", write=True):
        """(exit code, the decision, the report)"""
        if write:
            self.write()
        output, verdict = self.path / "decision.json", self.path / "verdict.json"
        proc = run("promote", "--facts", self.facts, "--repo", self.repo,
                   "--candidate=%s" % candidate, "--output", output, "--verdict", verdict)
        assert "Traceback" not in proc.stderr, proc.stderr
        decision = json.loads(output.read_text())
        said = json.loads(verdict.read_text())
        assert (said["track"], said["red"]) == ("promotion", decision["red"])
        assert {PROMOTE: "promote", STAY: "stay", NOTHING: "nothing"}[proc.returncode] == \
            decision["action"]
        # only a red verdict opens the issue, and only a promotion has assets
        assert bool(decision["red"]) == (proc.returncode == STAY)
        assert bool(decision["assets"]) == (proc.returncode == PROMOTE)
        return proc.returncode, decision, proc.stdout


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def stays(world, *whys, candidate="", **kwargs):
    code, decision, report = world.ask(candidate, **kwargs)
    assert code == STAY, report
    for why in whys:
        assert any(why in reason for reason in decision["red"]), decision["red"]
    return decision


# --- promote ------------------------------------------------------------------
@pytest.mark.parametrize("candidate", ["", "v2.8.1"])
def test_a_cluster_patch_with_every_result_green_is_promoted(world, candidate):
    world.cluster("v2.8.1")
    code, decision, report = world.ask(candidate)
    assert (code, decision["version"], decision["latest"]) == (PROMOTE, "v2.8.1", "v2.8.0")
    assert decision["assets"] == ASSETS
    assert "promote v2.8.1" in report
    assert "vm-sync" in report and RUN_URL in report


def test_a_node_patch_needs_the_vm_test_of_its_own_isos(world):
    world.node("v2.8.1", assets={"upgrade-graph.json": sha("b"), "k4all-bridge.sh": sha("c"),
                                 "k4all-bootstrap-v2.8.1-x86_64.iso.zst": sha("d")})
    world.passed("v2.8.1", "kind-e2e")
    world.passed("v2.8.1", "vm-sync")
    stays(world, "no result of the check vm-test")
    world.passed("v2.8.1", "vm-test")
    assert world.ask()[0] == PROMOTE


# --- stay: the results ----------------------------------------------------------
def test_one_red_result_keeps_it_a_prerelease(world):
    world.cluster("v2.8.1")
    world.passed("v2.8.1", "vm-sync", result="failed")
    decision = stays(world, "vm-sync", RUN_URL)
    assert len(decision["red"]) == 1


def test_a_missing_result_is_not_green(world):
    world.cluster("v2.8.1", checks=["kind-e2e"])
    assert len(stays(world, "no result of the check vm-sync")["red"]) == 1


@pytest.mark.parametrize("candidate", ["", "v2.8.1"])
def test_until_the_re_tests_exist_nothing_is_promoted(world, candidate):
    # what a Thursday finds before build.yaml writes results, and a dispatch too
    world.cluster("v2.8.1", checks=[])
    decision = stays(world, "no result of the check kind-e2e", "no result of the check vm-sync",
                     candidate=candidate)
    assert decision["version"] == "v2.8.1"


@pytest.mark.parametrize("result", [
    "", "null", "[]", "{}", "{", "passed", '{"result": "passed"}'])
def test_a_result_that_cannot_be_read_is_not_green(world, result):
    world.cluster("v2.8.1")
    world.results["v2.8.1"]["vm-sync"] = result
    stays(world, "vm-sync")


@pytest.mark.parametrize("fields, why", [
    ({"version": "v2.8.0"}, "v2.8.0"),
    ({"check": "kind-e2e"}, "kind-e2e"),
    ({"result": "Passed"}, "Passed"),
    ({"result": "skipped"}, "skipped"),
    ({"result": True}, "format"),
    ({"result": None}, "format"),
    ({"run": None}, "format"),
    ({"assets": {}}, "k4all-release.yaml"),
    ({"assets": None}, "format"),
    ({"assets": ["k4all-release.yaml"]}, "format"),
    ({"assets": dict(ASSETS, **{"upgrade-graph.json": sha("0")})}, "upgrade-graph.json"),
    ({"assets": {"k4all-release.yaml": sha("a"), "upgrade-graph.json": sha("b")}},
     "k4all-bridge.sh"),
    ({"assets": dict(ASSETS, more=sha("0"))}, "more"),
])
def test_a_result_of_something_else_is_not_green(world, fields, why):
    world.cluster("v2.8.1")
    world.passed("v2.8.1", "vm-sync", **fields)
    stays(world, why)


def test_an_asset_that_changed_after_the_tests_is_not_promoted(world):
    world.cluster("v2.8.1")
    world.assets["v2.8.1"]["k4all-release.yaml"] = sha("e")
    stays(world, "k4all-release.yaml")


@pytest.mark.parametrize("asset", sorted(ASSETS))
def test_a_release_without_what_the_nodes_read_is_not_promoted(world, asset):
    # the tests say that they saw the same release: it is still not complete
    assets = {name: digest for name, digest in ASSETS.items() if name != asset}
    world.cluster("v2.8.1", assets=assets)
    stays(world, "no asset " + asset)


@pytest.mark.parametrize("text", [
    "[]", "{}", '{"assets": null}', '{"assets": [{"name": "k4all-release.yaml"}]}',
    json.dumps({"assets": [{"name": name, "state": "starter", "digest": digest}
                           for name, digest in ASSETS.items()]}),
    json.dumps({"assets": [{"name": name, "state": "uploaded", "digest": None}
                           for name in ASSETS]})])
def test_assets_that_cannot_be_read_are_not_green(world, text):
    world.cluster("v2.8.1")
    world.write()
    (world.facts / "v2.8.1" / "release.json").write_text(text)
    stays(world, "could not check", write=False)


def test_a_red_result_counts_also_when_the_class_does_not_need_the_check(world):
    # as the lab's will, before #259 says who needs it
    world.cluster("v2.8.1")
    world.passed("v2.8.1", "lab", result="failed")
    stays(world, "lab")
    world.passed("v2.8.1", "lab")
    assert world.ask()[0] == PROMOTE


# --- stay: which release --------------------------------------------------------
def test_a_newer_tag_stops_the_candidate_before_its_release_exists(world):
    world.cluster("v2.8.1")
    world.tags.append("v2.8.2")
    stays(world, "v2.8.2")
    stays(world, "v2.8.2", candidate="v2.8.1")


@pytest.mark.parametrize("tag", ["v2.8.2-rc.1", "v2.9.0-alpha", "v2.8", "headlamp-plugin-v9.0.0"])
def test_a_tag_that_is_no_final_release_stops_nothing(world, tag):
    world.cluster("v2.8.1")
    world.tags.append(tag)
    assert world.ask()[0] == PROMOTE


@pytest.mark.parametrize("candidate", ["", "v2.8.1", "v2.8.2"])
def test_two_candidates_are_never_promoted(world, candidate):
    world.cluster("v2.8.1")
    world.cluster("v2.8.2")
    stays(world, "v2.8.1 and v2.8.2", candidate=candidate)


def test_a_blocked_candidate_makes_room_for_the_next_one(world):
    world.cluster("v2.8.1", blocked=True)
    world.cluster("v2.8.2")
    code, decision, report = world.ask()
    assert (code, decision["version"]) == (PROMOTE, "v2.8.2")
    assert "v2.8.1 is blocked" in report


def test_a_release_that_is_neither_a_candidate_nor_latest_needs_a_human(world):
    # half a promotion by hand, or Latest was given back to the release before
    world.cluster("v2.8.1", prerelease=False)
    stays(world, "neither")
    stays(world, "neither", candidate="v2.8.1")
    world.cluster("v2.8.2")
    stays(world, "v2.8.1", candidate="v2.8.2")


def test_once_blocked_it_does_not(world):
    world.cluster("v2.8.1", prerelease=False, blocked=True)
    assert world.ask()[0] == NOTHING


def test_a_candidate_that_main_does_not_list_stays(world):
    world.cluster("v2.8.1")
    world.graph["clusterPatches"] = []
    stays(world, "releases.yaml")
    world.graph["clusterPatches"] = [patch("v2.8.1", imageRelease="v2.8.9")]
    stays(world, "image release v2.8.9 is not in releases")


def test_a_blocked_node_patch_with_green_results_is_not_promoted(world):
    world.node("v2.8.1", blocked=True)
    for check in NODE:
        world.passed("v2.8.1", check)
    assert world.ask()[0] == NOTHING
    stays(world, "v2.8.1 is blocked", candidate="v2.8.1")
    world.graph["releases"][-1]["blocked"] = False
    assert world.ask()[0] == PROMOTE


def test_a_cluster_patch_is_blocked_with_its_image_release(world):
    world.cluster("v2.8.1")
    world.graph["releases"][1]["blocked"] = True
    assert world.ask()[0] == NOTHING
    stays(world, "blocked", candidate="v2.8.1")


# --- stay: the release that the maintainer names ---------------------------------
@pytest.mark.parametrize("candidate, why", [
    ("v2.8.2-rc.1", "rehearsal"),
    ("v2.8.3-rc.1", "rehearsal"),       # nobody marked it as a prerelease
    ("v2.8.2", "no GitHub release"),
    ("v2.8.4", "draft"),
    ("v2.7.8", "older than the Latest release v2.8.0"),
    ("v2.7.9", "older than the Latest release v2.8.0"),
    ("v2.8.1", "blocked"),
    ("2.8.1", "not a release"),
    ("main", "not a release"),
    ("v2.8.1 ", "not a release"),
    ("v2.8.1\n::error::x", "not a release"),
    ("--facts=/", "not a release"),
    ("$(id)", "not a release"),
])
def test_what_is_no_candidate_is_refused_by_name(world, candidate, why):
    world.cluster("v2.7.9")
    world.cluster("v2.8.1", blocked=True)
    world.publish("v2.8.2-rc.1")
    world.publish("v2.8.3-rc.1", prerelease=False)
    world.publish("v2.8.4", prerelease=False, isDraft=True)
    decision = stays(world, why, candidate=candidate)
    assert all("\n" not in reason for reason in decision["red"])


# --- nothing to promote ---------------------------------------------------------
def test_with_no_candidate_there_is_nothing_to_promote(world):
    code, decision, report = world.ask()
    assert (code, decision["version"]) == (NOTHING, None)
    assert "nothing to promote" in report


def test_what_is_already_latest_is_not_promoted_again(world):
    code, decision, report = world.ask("v2.8.0")
    assert (code, decision["version"]) == (NOTHING, None)
    assert "already" in report


@pytest.mark.parametrize("prerelease", [True, False])
def test_a_rehearsal_is_never_promoted(world, prerelease):
    world.publish("v2.8.1-rc.1", prerelease=prerelease)
    world.graph["clusterPatches"].append(patch("v2.8.1-rc.1"))
    for check in CLUSTER:
        world.passed("v2.8.1-rc.1", check)
    code, _, report = world.ask()
    assert code == NOTHING
    assert "v2.8.1-rc.1 is a rehearsal" in report


@pytest.mark.parametrize("make", [
    lambda world: world.cluster("v2.7.9"),                      # older than Latest
    lambda world: world.cluster("v2.8.1", blocked=True),
    lambda world: world.cluster("v2.8.1", isDraft=True, prerelease=False),
    lambda world: world.cluster("v2.8.1", isDraft=True),
])
def test_what_is_no_candidate_is_nothing_to_promote(world, make):
    make(world)
    assert world.ask()[0] == NOTHING


def test_a_tag_with_no_published_release_is_named(world):
    world.tags.append("v2.8.1")
    code, _, report = world.ask()
    assert code == NOTHING
    assert "v2.8.1 is tagged and has no published release" in report


# --- facts that are missing --------------------------------------------------------
@pytest.mark.parametrize("name", ["releases.json", "tags.json", "v2.8.1/release.json"])
def test_a_missing_fact_is_never_nothing_to_promote(world, name):
    world.cluster("v2.8.1")
    world.write()
    (world.facts / name).unlink()
    stays(world, "could not check", write=False)


def test_results_that_were_not_fetched_are_not_an_empty_list(world):
    world.cluster("v2.8.1", checks=[])
    world.write()
    (world.facts / "v2.8.1" / "results").rmdir()
    stays(world, "could not check: the results of v2.8.1", write=False)


@pytest.mark.parametrize("releases", [
    [], {}, [{}], ["v2.8.0"], "x",
    [{"tagName": "v2.8.0", "isDraft": False, "isPrerelease": False, "isLatest": False,
      "publishedAt": "2026-12-24T17:49:47Z"}],
    [{"tagName": "v2.8.0", "isDraft": False, "isPrerelease": "false", "isLatest": True,
      "publishedAt": "2026-12-24T17:49:47Z"}]])
def test_a_release_list_that_cannot_be_read_is_red(world, releases):
    world.releases = releases
    stays(world, "could not check")


def test_a_latest_release_of_something_else_is_red(world):
    # nobody can tell what is newer than it
    for entry in world.releases:
        entry["isLatest"] = entry["tagName"].startswith("headlamp")
    stays(world, "headlamp-plugin-v0.6.0")


@pytest.mark.parametrize("tags", [[], {}, [1], ["v2.8.1"], ["v2.8.0"]])
def test_a_list_of_tags_that_is_not_complete_is_red(world, tags):
    world.cluster("v2.8.1")
    world.tags = tags
    stays(world, "could not check")


def test_a_releases_yaml_that_cannot_be_read_is_red(world):
    world.graph = {"releases": "x"}
    stays(world, "could not check")


# --- promoted -------------------------------------------------------------------
def promoted(tmp_path, latest=None, graph=b"graph", assets=None):
    """The process, and its red reasons."""
    import hashlib
    tested = dict(ASSETS, **{"upgrade-graph.json":
                             "sha256:" + hashlib.sha256(b"graph").hexdigest()})
    (tmp_path / "decision.json").write_text(json.dumps(
        {"action": "promote", "version": "v2.8.1", "latest": "v2.8.0", "assets": tested,
         "red": [], "lines": []}))
    (tmp_path / "latest.json").write_text(json.dumps(dict(
        {"tag_name": "v2.8.1", "draft": False, "prerelease": False,
         "assets": [{"name": name, "state": "uploaded", "digest": digest}
                    for name, digest in (assets or tested).items()]}, **(latest or {}))))
    (tmp_path / "graph.json").write_bytes(graph)
    proc = run("promoted", "--decision", tmp_path / "decision.json", "--latest",
               tmp_path / "latest.json", "--graph", tmp_path / "graph.json",
               "--verdict", tmp_path / "verdict.json")
    assert "Traceback" not in proc.stderr, proc.stderr
    said = json.loads((tmp_path / "verdict.json").read_text())
    assert said["track"] == "promotion"
    assert bool(said["red"]) == (proc.returncode == 1)
    return proc, said["red"]


def test_the_promotion_is_done_when_latest_is_what_was_tested(tmp_path):
    proc, red = promoted(tmp_path)
    assert proc.returncode == 0 and red == []
    assert "v2.8.1 is the Latest release" in proc.stdout


@pytest.mark.parametrize("wrong, why", [
    ({"latest": {"tag_name": "v2.8.0"}}, "v2.8.0"),
    ({"latest": {"prerelease": True}}, "prerelease"),
    ({"latest": {"assets": []}}, "k4all-release.yaml"),
    ({"latest": {"assets": None}}, "could not check"),
    ({"assets": ASSETS}, "upgrade-graph.json"),
    ({"graph": b"another"}, "nodes"),
    ({"graph": b""}, "nodes"),
])
def test_anything_else_is_red_and_says_how_to_go_back(tmp_path, wrong, why):
    proc, red = promoted(tmp_path, **wrong)
    assert proc.returncode == 1
    assert any(why in reason for reason in red), red
    assert "gh release edit v2.8.0 --latest" in " ".join(red)


# --- the scripts ------------------------------------------------------------------
# gh, git and curl on a small GitHub: $GH_WORLD is {path or command: answer}.
FAKE = r"""#!/usr/bin/env python3
import json, os, sys
name, args = os.path.basename(sys.argv[0]), sys.argv[1:]
with open(os.environ["GH_LOG"], "a") as fh:
    fh.write(json.dumps([name] + args) + "\n")
with open(os.environ["GH_WORLD"]) as fh:
    world = json.load(fh)
def answer(key):
    if world.get(key) is None:
        sys.exit("HTTP 502: " + key)
    return world[key]
if name == "git":
    assert args[0] == "ls-remote", args
    sys.stdout.write(answer("tags"))
elif name == "curl":
    with open(args[args.index("-o") + 1], "w") as fh:
        fh.write(answer("graph"))
elif args[:2] == ["release", "list"]:
    print(json.dumps(answer("releases")))
elif args[:2] == ["release", "edit"]:
    answer("edit")
    world["repos/gpillon/k4all/releases/latest"] = world["after"]
    with open(os.environ["GH_WORLD"], "w") as fh:
        json.dump(world, fh)
elif args[:2] == ["run", "download"]:
    root = args[args.index("--dir") + 1]
    for path, text in answer("artifacts").items():
        path = os.path.join(root, path)
        os.makedirs(os.path.dirname(path))
        with open(path, "w") as fh:
            fh.write(text)
elif args[0] == "api":
    import subprocess
    args = [arg for arg in args[1:] if arg != "--paginate"]
    doc = json.dumps(answer(args[0]))
    if "--jq" in args:
        doc = subprocess.run(["jq", "-r", args[args.index("--jq") + 1]], input=doc, text=True,
                             check=True, stdout=subprocess.PIPE).stdout
    sys.stdout.write(doc)
else:
    sys.exit("unknown: %r" % args)
"""
API = "repos/gpillon/k4all/"


class GitHub:
    """The world of World behind fake commands."""

    def __init__(self, world):
        self.path, self.repo = world.path, world.repo
        world.write()
        api = {"releases": world.releases, "edit": "", "graph": "graph",
               "tags": "".join("%040d\trefs/tags/%s\n" % (1, tag) for tag in world.tags)}
        for number, tag in enumerate(world.tags, 100):
            names = ["check-result-" + check for check in world.results.get(tag, {})]
            if tag in world.assets:
                api[API + "releases/tags/" + tag] = self.release(world, tag)
            api[API + "actions/workflows/build.yaml/runs?branch=%s&event=push&per_page=1" % tag] \
                = {"workflow_runs": [{"id": number}]}
            api[API + "actions/runs/%d/artifacts?per_page=100" % number] = {"artifacts": [
                {"name": name, "expired": False} for name in ["cluster-patch"] + names]}
        api["artifacts"] = {
            "check-result-%s/%s.json" % (check, check): json.dumps(result)
            for results in world.results.values() for check, result in results.items()}
        self.api = api
        self.log = self.path / "gh.log"

    def release(self, world, tag, **fields):
        return dict({"tag_name": tag, "draft": False, "prerelease": True, "assets": [
            {"name": name, "state": "uploaded", "digest": digest, "id": 1}
            for name, digest in world.assets[tag].items()]}, **fields)

    def script(self, name, *args):
        """The process, and the calls it made."""
        for command in ("gh", "git", "curl"):
            path = self.path / "bin" / command
            path.parent.mkdir(exist_ok=True)
            path.write_text(FAKE)
            path.chmod(path.stat().st_mode | stat.S_IXUSR)
        (self.path / "github.json").write_text(json.dumps(self.api))
        self.log.write_text("")
        env = {key: value for key, value in os.environ.items() if not key.startswith("GITHUB_")}
        proc = subprocess.run(
            ["bash", os.path.join(UPGRADE, name)] + [str(arg) for arg in args],
            capture_output=True, text=True, check=False,
            env=dict(env, PATH="%s:%s" % (self.path / "bin", os.environ["PATH"]),
                     GH_WORLD=str(self.path / "github.json"), GH_LOG=str(self.log),
                     K4ALL_REPO=str(self.repo), PROMOTED_WAIT="0"))
        return proc, [json.loads(line) for line in self.log.read_text().splitlines()]


def tree(path):
    return {str(file.relative_to(path)): json.loads(file.read_text())
            for file in path.rglob("*") if file.is_file()}


def test_the_facts_are_the_ones_the_planner_reads(world):
    world.cluster("v2.8.1")
    world.publish("v2.8.2-rc.1")
    github = GitHub(world)
    out = world.path / "fetched"
    proc, _ = github.script("promote-facts.sh", out)
    assert proc.returncode == 0, proc.stderr
    fetched = tree(out)
    assert set(fetched) == {"releases.json", "tags.json", "v2.8.1/release.json",
                            "v2.8.1/results/kind-e2e.json", "v2.8.1/results/vm-sync.json"}
    assert fetched["tags.json"] == world.tags
    world.facts = out
    assert world.ask(write=False)[0] == PROMOTE


def test_a_run_without_results_leaves_an_empty_list(world):
    world.cluster("v2.8.1", checks=[])
    github = GitHub(world)
    out = world.path / "fetched"
    proc, calls = github.script("promote-facts.sh", out)
    assert proc.returncode == 0, proc.stderr
    assert list((out / "v2.8.1" / "results").iterdir()) == []
    assert not any("download" in call for call in calls)
    world.facts = out
    stays(world, "no result of the check vm-sync", write=False)


def test_a_result_that_expired_is_not_downloaded(world):
    world.cluster("v2.8.1", checks=["vm-sync"])
    github = GitHub(world)
    for key, value in github.api.items():
        if "/artifacts" in key:
            for artifact in value["artifacts"]:
                artifact["expired"] = True
    proc, calls = github.script("promote-facts.sh", world.path / "fetched")
    assert proc.returncode == 0, proc.stderr
    assert not any("download" in call for call in calls)


@pytest.mark.parametrize("gone, why", [
    ("releases", "releases.json"), ("tags", "tags.json"),
    (API + "releases/tags/v2.8.1", "v2.8.1/release.json"),
    (API + "actions/workflows/build.yaml/runs?branch=v2.8.1&event=push&per_page=1",
     "the results of v2.8.1"),
    (API + "actions/runs/102/artifacts?per_page=100", "the results of v2.8.1"),
    ("artifacts", "the results of v2.8.1"),
])
def test_a_fetch_that_fails_leaves_a_gap_and_the_planner_is_red(world, gone, why):
    world.cluster("v2.8.1")
    github = GitHub(world)
    assert gone in github.api
    github.api[gone] = None
    out = world.path / "fetched"
    proc, _ = github.script("promote-facts.sh", out)
    assert proc.returncode == 1
    world.facts = out
    stays(world, why, write=False)


def promotion(world, version="v2.8.1", **api):
    """promote-release.sh: the process, the calls that write, the verdict."""
    github = GitHub(world)
    if version in world.assets:
        github.api["after"] = github.release(world, version, prerelease=False)
    github.api[API + "releases/latest"] = github.release(world, "v2.8.0", prerelease=False)
    github.api.update(api)
    verdict = world.path / "verdict-promote.json"
    proc, calls = github.script("promote-release.sh", version, verdict)
    said = json.loads(verdict.read_text()) if verdict.exists() else None
    return proc, [call for call in calls if call[1:3] == ["release", "edit"]], said


@pytest.fixture
def green(world):
    """A candidate whose graph is the one that the fake curl brings."""
    import hashlib
    graph = "sha256:" + hashlib.sha256(b"graph").hexdigest()
    world.cluster("v2.8.1", assets=dict(ASSETS, **{"upgrade-graph.json": graph}))
    return world


def test_the_release_becomes_latest_with_one_command(green):
    proc, edits, said = promotion(green)
    assert proc.returncode == 0, proc.stderr
    assert edits == [["gh", "release", "edit", "v2.8.1", "--repo", "gpillon/k4all",
                      "--tag", "v2.8.1", "--verify-tag", "--prerelease=false", "--latest"]]
    assert said["red"] == []


@pytest.mark.parametrize("change", [
    lambda world: world.passed("v2.8.1", "vm-sync", result="failed"),
    lambda world: world.results.clear(),
    lambda world: world.tags.append("v2.8.2"),
    lambda world: world.graph["clusterPatches"][0].update(blocked=True),
    lambda world: world.assets["v2.8.1"].update({"k4all-release.yaml": sha("e")}),
])
def test_what_changed_since_the_plan_stops_it(green, change):
    change(green)
    proc, edits, said = promotion(green)
    assert proc.returncode == 1 and edits == []
    assert said["red"]


@pytest.mark.parametrize("version", ["v2.8.1-rc.1", "", "main"])
def test_it_never_writes_without_a_candidate_by_name(green, version):
    proc, edits, _ = promotion(green, version=version)
    assert proc.returncode != 0 and edits == []


def test_what_somebody_promoted_in_the_meantime_stays_as_it_is(green):
    for entry in green.releases:
        entry["isLatest"] = entry["tagName"] == "v2.8.1"
        if entry["isLatest"]:
            entry["isPrerelease"] = False
    proc, edits, said = promotion(green)
    assert proc.returncode == 0 and edits == [] and said["red"] == []


def test_an_edit_that_fails_leaves_no_green_verdict(green):
    proc, edits, said = promotion(green, edit=None)
    assert proc.returncode != 0 and len(edits) == 1 and said is None


def test_a_latest_that_is_not_the_candidate_afterwards_is_red(green):
    old = GitHub(green).release(green, "v2.8.0", prerelease=False)
    proc, edits, said = promotion(green, after=old)
    assert proc.returncode == 1 and len(edits) == 1
    assert "gh release edit v2.8.0 --latest" in " ".join(said["red"])


def test_only_the_last_look_is_reported(green):
    old = GitHub(green).release(green, "v2.8.0", prerelease=False)
    proc, _, _ = promotion(green, after=old)
    assert proc.stdout.count("may not be the Latest release") == 1


# --- the workflow -----------------------------------------------------------------
WORKFLOW = WORKFLOWS.get("promotion.yaml", "")
MAIN = "refs/heads/main"


def jobs():
    return yaml.safe_load(WORKFLOW)["jobs"]


def runs(text, event, ref=MAIN, version="v2.8.1", dry_run=0):
    """Whether an `if` lets its job or step run: GitHub's expression, by hand.
    GitHub compares with false as with 0, and an input that is not there too."""
    text = text.strip()
    assert text.startswith("${{") and text.endswith("}}")
    text = text[3:-2].replace("!cancelled()", "True").replace("&&", " and ")
    text = text.replace("||", " or ").replace("= false", "= 0")
    values = {
        "github": SimpleNamespace(event_name=event, ref=ref),
        "inputs": SimpleNamespace(dry_run=dry_run),
        "needs": SimpleNamespace(plan=SimpleNamespace(outputs=SimpleNamespace(version=version)))}
    return bool(eval(text, {"__builtins__": {}}, values))   # our own file


def test_it_starts_on_thursday_and_by_hand_only():
    workflow = yaml.safe_load(WORKFLOW)
    assert triggers(workflow) == {"schedule", "workflow_dispatch"}
    (schedule,) = workflow[True]["schedule"]
    minute, hour, *days = schedule["cron"].split()
    assert days == ["*", "*", "4"]
    # off the full hour, when GitHub's queue is long
    assert int(minute) % 15 and 0 <= int(hour) < 24
    assert workflow["concurrency"]["cancel-in-progress"] is False


def test_a_dispatch_names_the_release_and_is_a_dry_run_unless_told_otherwise():
    inputs = yaml.safe_load(WORKFLOW)[True]["workflow_dispatch"]["inputs"]
    assert inputs["version"]["required"] is True and "default" not in inputs["version"]
    assert (inputs["dry_run"]["type"], inputs["dry_run"]["default"]) == ("boolean", True)


@pytest.mark.parametrize("facts, expected", [
    ({"event": "schedule"}, True),
    ({"event": "workflow_dispatch", "dry_run": False}, True),
    ({"event": "workflow_dispatch", "dry_run": True}, False),
    ({"event": "workflow_dispatch", "dry_run": "false"}, False),
    ({"event": "workflow_dispatch", "dry_run": False, "ref": "refs/heads/x"}, False),
    ({"event": "workflow_dispatch", "dry_run": False, "ref": "refs/tags/main"}, False),
    ({"event": "schedule", "version": ""}, False),
    ({"event": "push"}, False),
    ({"event": "pull_request"}, False),
])
def test_only_a_real_run_on_main_changes_a_release(facts, expected):
    assert runs(jobs()["promote"]["if"], **facts) is expected
    # the issue speaks for real runs, also when there is nothing to promote
    real = expected or facts.get("version") == ""
    assert runs(jobs()["report"]["if"], **facts) is real
    # and every other run says that it changes nothing
    (says,) = [step for step in jobs()["plan"]["steps"] if "dry run" in step["name"]]
    if facts["event"] in ("schedule", "workflow_dispatch"):
        assert runs(says["if"], **facts) is not real


def test_one_job_may_write_the_release_and_one_the_issue():
    workflow = yaml.safe_load(WORKFLOW)
    assert workflow["permissions"] == {"contents": "read"}
    writes = {(name, scope) for name, job in jobs().items()
              for scope, access in job["permissions"].items() if access == "write"}
    assert writes == {("promote", "contents"), ("report", "issues")}
    assert jobs()["promote"]["needs"] in ("plan", ["plan"])
    assert "secrets." not in WORKFLOW


def test_every_job_reads_the_tip_of_the_branch():
    # a re-run has the commit of its first run, where a release that was
    # blocked since is not blocked
    for job in jobs().values():
        (checkout,) = [step for step in job["steps"]
                       if step.get("uses", "").startswith("actions/checkout@")]
        assert checkout["with"]["ref"] == "${{ github.ref }}"
        assert checkout["with"]["persist-credentials"] is False


def test_nothing_from_outside_is_written_into_a_script():
    for job in jobs().values():
        for step in job["steps"]:
            assert "${{" not in step.get("run", "")
    assert not re.search(r"release (edit|create|delete|upload)|git (tag|push)", WORKFLOW)


def test_every_action_is_pinned_by_sha():
    uses = re.findall(r"uses: (\S+)(.*)", WORKFLOW)
    assert uses
    for action, comment in uses:
        assert re.search(r"@[0-9a-f]{40}$", action), action
        assert re.fullmatch(r"  # v\d+\.\d+\.\d+", comment), action


def test_the_only_change_to_a_release_is_the_promotion():
    texts = []
    for name in ("promote-facts.sh", "promote-release.sh"):
        with open(os.path.join(UPGRADE, name), encoding="utf-8") as fh:
            texts.append("\n".join(line for line in fh if not line.lstrip().startswith("#")))
    assert not re.search(r"release (edit|create|delete|upload)|-X|--method", texts[0])
    assert len(re.findall(r"gh release edit", texts[1])) == 1
    assert not re.search(r"release (create|delete|upload)|-X|--method|git push", texts[1])
