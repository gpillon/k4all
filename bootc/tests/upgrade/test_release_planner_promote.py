"""The promotion of a candidate (#254): release-planner.py promote and
promoted, the two scripts that fetch the facts and change the release, and
what .github/workflows/promotion.yaml may do."""

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
from types import SimpleNamespace

import pytest
import yaml

from conftest import REPO, release
from planner import UPGRADE, run
from test_lab_workflow import WORKFLOWS, triggers

RUN_URL = "https://github.com/gpillon/k4all/actions/runs/7"
PROMOTE, STAY, NOTHING = 0, 1, 3        # the exit codes


def sha(char):
    return "sha256:" + char * 64


ASSETS = {"k4all-release.yaml": sha("a"), "upgrade-graph.json": sha("b"),
          "k4all-bridge.sh": sha("c")}
CLUSTER, NODE = ("kind-e2e", "lab", "vm-sync"), ("kind-e2e", "lab", "vm-test")
RECORD = "promotion.json"
THURSDAY = "2026-12-31T07:37:00Z"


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
        self.records = {}       # {tag: its promotion.json, as GitHub lists it}
        self.node("v2.7.8", prerelease=False)
        self.node("v2.8.0", prerelease=False, isLatest=True)

    def publish(self, tag, prerelease=True, assets=None, **fields):
        self.releases.insert(0, dict(
            {"tagName": tag, "isDraft": False, "isPrerelease": prerelease, "isLatest": False,
             "publishedAt": "2026-12-29T10:00:00Z"}, **fields))
        self.tags.append(tag)
        self.assets[tag] = dict(ASSETS if assets is None else assets)

    def node(self, tag, blocked=False, kind="patch", checks=(), **fields):
        self.publish(tag, **fields)
        self.graph["releases"].append(
            release(tag, kind, "v2.7.0", "1.36.8", "1.36", 45, syncManifest=True,
                    blocked=blocked))
        for check in checks:
            self.passed(tag, check)

    def cluster(self, tag, blocked=False, checks=CLUSTER, **fields):
        self.publish(tag, **fields)
        self.graph["clusterPatches"].append(patch(tag, blocked=blocked))
        for check in checks:
            self.passed(tag, check)

    def passed(self, tag, check, /, **fields):
        self.results.setdefault(tag, {})[check] = dict(
            {"check": check, "version": tag, "result": "passed", "assets": dict(self.assets[tag]),
             "run": RUN_URL}, **fields)

    def promoted_before(self, tag, **fields):
        self.records[tag] = dict({"name": RECORD, "state": "uploaded", "digest": sha("f")},
                                 **fields)

    def listed(self, tag):
        """The assets of a release, as GitHub's API lists them."""
        return [{"name": name, "state": "uploaded", "digest": digest}
                for name, digest in self.assets[tag].items()] + (
                    [self.records[tag]] if tag in self.records else [])

    def write(self):
        """The facts, as files. A result that is a text is written as it is."""
        (self.repo / "bootc" / "upgrade").mkdir(parents=True, exist_ok=True)
        (self.repo / "bootc" / "upgrade" / "releases.yaml").write_text(yaml.safe_dump(self.graph))
        self.facts.mkdir(exist_ok=True)
        (self.facts / "releases.json").write_text(json.dumps(self.releases))
        (self.facts / "tags.json").write_text(json.dumps(self.tags))
        for tag in self.assets:
            results = self.facts / tag / "results"
            shutil.rmtree(results, ignore_errors=True)
            results.mkdir(parents=True, exist_ok=True)
            (self.facts / tag / "release.json").write_text(
                json.dumps({"assets": self.listed(tag)}))
            for check, result in self.results.get(tag, {}).items():
                (results / (check + ".json")).write_text(
                    result if isinstance(result, str) else json.dumps(result))

    def ask(self, candidate="", kind="schedule", now=THURSDAY, write=True):
        """(exit code, the decision, the report)"""
        if write:
            self.write()
        output, verdict = self.path / "decision.json", self.path / "verdict.json"
        proc = run("promote", "--facts", self.facts, "--repo", self.repo,
                   "--kind", kind, "--now", now, "--candidate=%s" % candidate,
                   "--output", output, "--verdict", verdict)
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
    # and not the sync of a cluster patch
    world.node("v2.8.1", assets={"upgrade-graph.json": sha("b"), "k4all-bridge.sh": sha("c"),
                                 "k4all-bootstrap-v2.8.1-x86_64.iso.zst": sha("d")})
    for check in ("kind-e2e", "lab", "vm-sync"):
        world.passed("v2.8.1", check)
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
    world.cluster("v2.8.1", checks=["kind-e2e", "lab"])
    assert len(stays(world, "no result of the check vm-sync")["red"]) == 1


@pytest.mark.parametrize("candidate", ["", "v2.8.1"])
def test_until_the_re_tests_exist_nothing_is_promoted(world, candidate):
    # what a Thursday finds before build.yaml writes results, and a dispatch too
    world.cluster("v2.8.1", checks=[])
    for kind in ("schedule", "dry-run") + (("dispatch",) if candidate else ()):
        decision = stays(world, "no result of the check kind-e2e",
                         "no result of the check vm-sync", "waiting for a lab",
                         candidate=candidate, kind=kind)
        assert decision["version"] == "v2.8.1"


@pytest.mark.parametrize("make", [
    lambda world: world.cluster("v2.8.1", checks=["kind-e2e", "vm-sync"]),
    lambda world: world.node("v2.8.1", checks=["kind-e2e", "vm-test"])])
def test_every_class_waits_for_a_lab(world, make):
    # fail closed, until #259 says who needs none
    make(world)
    for kind in ("schedule", "dry-run", "dispatch"):
        (reason,) = stays(world, "v2.8.1 is waiting for a lab", candidate="v2.8.1",
                          kind=kind)["red"]
    world.passed("v2.8.1", "lab", result="no-lab")
    stays(world, "no-lab")
    world.passed("v2.8.1", "lab")
    assert world.ask()[0] == PROMOTE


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
    world.cluster("v2.8.1")
    world.passed("v2.8.1", "vm-test", result="failed")
    stays(world, "vm-test")
    world.passed("v2.8.1", "vm-test")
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


# --- the 24 hours after the publication -------------------------------------------
@pytest.mark.parametrize("kind, now, code", [
    ("schedule", "2026-12-30T09:59:59Z", STAY),
    ("schedule", "2026-12-30T10:00:00Z", PROMOTE),
    ("schedule", "2026-12-30T10:59:59+01:00", STAY),        # the same moment as the first
    ("schedule", "2026-12-29T09:00:00Z", STAY),             # before its publication
    ("dry-run", "2026-12-30T09:59:59Z", STAY),
    ("dry-run", "2026-12-30T10:00:00Z", PROMOTE),
    ("dispatch", "2026-12-29T10:00:01Z", PROMOTE),
])
def test_only_a_dispatch_does_not_wait_a_day(world, kind, now, code):
    world.cluster("v2.8.1")      # published on 2026-12-29 at 10:00 UTC
    if code == PROMOTE:
        assert world.ask("v2.8.1", kind=kind, now=now)[0] == PROMOTE
        return
    (reason,) = stays(world, "2026-12-30 10:00 UTC", candidate="v2.8.1", kind=kind,
                      now=now)["red"]
    assert "dry_run=false" in reason


def test_a_dispatch_skips_the_wait_and_never_a_check(world):
    world.cluster("v2.8.1")
    world.passed("v2.8.1", "vm-sync", result="failed")
    (reason,) = stays(world, "vm-sync", candidate="v2.8.1", kind="dispatch",
                      now="2026-12-29T10:30:00Z")["red"]


@pytest.mark.parametrize("published", ["", "yesterday", "2026-12-29", "2026-12-29T10:00:00", None])
def test_a_publication_that_cannot_be_read_is_red(world, published):
    world.cluster("v2.8.1", publishedAt=published)
    stays(world, "could not check")


@pytest.mark.parametrize("args", [
    ["--kind", "schedule"], ["--now", THURSDAY], ["--kind", "push", "--now", THURSDAY],
    ["--kind", "schedule", "--now", "2026-12-31T07:37:00"], ["--kind", "schedule", "--now", "x"]])
def test_the_planner_guesses_neither_the_time_nor_the_kind_of_run(world, args):
    world.write()
    proc = run("promote", "--facts", world.facts, "--repo", world.repo, *args)
    assert proc.returncode == 2 and proc.stdout == ""


def test_a_dispatch_has_to_name_the_release(world):
    world.cluster("v2.8.1")
    stays(world, "name the release", kind="dispatch")


# --- a minor ----------------------------------------------------------------------
BY_HAND = "a minor waits for the maintainer: start the promotion by hand"


@pytest.mark.parametrize("checks", [NODE, (), ("kind-e2e",)])
@pytest.mark.parametrize("tag, kind", [
    ("v2.9.0", "minor"), ("v2.9.0", "patch"), ("v2.8.1", "minor")])     # one of the two is enough
def test_the_schedule_never_promotes_a_minor_and_is_not_red(world, tag, kind, checks):
    world.node(tag, kind=kind, checks=checks)
    for now in (THURSDAY, "2026-12-29T11:00:00Z"):
        code, decision, report = world.ask(now=now)
        assert code == NOTHING and BY_HAND in report
    # the promote job asks again, by name
    assert world.ask(tag)[0] == NOTHING


@pytest.mark.parametrize("result", ["{", {"result": "failed"}, {"assets": {}}])
def test_a_red_result_of_a_minor_is_red_on_the_schedule(world, result):
    world.node("v2.9.0", kind="minor", checks=NODE)
    if isinstance(result, dict):
        world.passed("v2.9.0", "vm-test", **result)
    else:
        world.results["v2.9.0"]["vm-test"] = result
    stays(world, "vm-test")


def test_a_dispatch_promotes_a_minor_when_its_checks_are_green(world):
    world.node("v2.9.0", kind="minor", checks=NODE)
    assert world.ask("v2.9.0", kind="dispatch")[0] == PROMOTE
    assert world.ask("v2.9.0", kind="dry-run")[0] == PROMOTE
    assert world.ask(kind="dry-run")[0] == NOTHING      # what Thursday would do
    del world.results["v2.9.0"]["lab"]
    stays(world, "waiting for a lab", candidate="v2.9.0", kind="dispatch")


# --- a release that was promoted before ---------------------------------------------
@pytest.mark.parametrize("record", [{}, {"state": "starter", "digest": None}])
def test_what_was_taken_back_is_not_promoted_by_the_schedule(world, record):
    # a human made it a prerelease again, and did not block it
    world.cluster("v2.8.1")
    world.promoted_before("v2.8.1", **record)
    for candidate, kind in (("", "schedule"), ("v2.8.1", "schedule"), ("", "dry-run")):
        (reason,) = stays(world, "was promoted before", candidate=candidate, kind=kind)["red"]
        assert "a human decides" in reason
        assert "blocked: true" in reason and "releases.yaml" in reason
        assert "gh workflow run promotion.yaml -f version=v2.8.1 -f dry_run=false" in reason


def test_that_is_its_only_reason(world):
    world.cluster("v2.8.1", checks=[], publishedAt=THURSDAY)
    world.promoted_before("v2.8.1")
    assert len(stays(world, "was promoted before")["red"]) == 1


def test_that_goes_for_a_minor_too(world):
    world.node("v2.9.0", kind="minor", checks=NODE)
    world.promoted_before("v2.9.0")
    stays(world, "was promoted before")


def test_a_dispatch_by_name_promotes_it_again_and_says_so(world):
    # also the way to finish a promotion that stopped after its record
    world.cluster("v2.8.1")
    world.promoted_before("v2.8.1")
    for kind in ("dispatch", "dry-run"):
        code, decision, report = world.ask("v2.8.1", kind=kind)
        assert code == PROMOTE and decision["recorded"] is True
        assert "was promoted before" in report
        assert decision["assets"] == ASSETS     # the record is not something to test
    world.passed("v2.8.1", "vm-sync", result="failed")
    stays(world, "vm-sync", candidate="v2.8.1", kind="dispatch")


def test_once_blocked_the_track_is_green_again(world):
    world.cluster("v2.8.1", blocked=True)
    world.promoted_before("v2.8.1")
    assert world.ask()[0] == NOTHING


def test_a_release_without_a_record_says_so(world):
    world.cluster("v2.8.1")
    assert world.ask()[1]["recorded"] is False


def test_a_check_that_ran_after_the_record_may_list_it(world):
    world.cluster("v2.8.1")
    world.promoted_before("v2.8.1")
    world.passed("v2.8.1", "vm-sync", assets=dict(ASSETS, **{RECORD: sha("f")}))
    assert world.ask("v2.8.1", kind="dispatch")[0] == PROMOTE


def test_the_record_changes_nothing_for_who_reads_a_release(tmp_path):
    # the golden disks of the lab: a key of the ISOs' sha256
    isos = "".join("k4all-%s-v2.8.0-x86_64.iso.zst %s\n" % (kind, sha("a"))
                   for kind in ("bootstrap", "worker"))
    key = [subprocess.run([os.path.join(REPO, "bootc", "tests", "lab", "lab-golden.py"), "key",
                           "v2.8.0/lab-3node/none"], input=text, capture_output=True, text=True,
                          check=True).stdout
           for text in (isos, isos + "%s %s\n" % (RECORD, sha("f")))]
    assert key[0] == key[1] != ""
    # and what a test installs for a published release
    graph, releases = tmp_path / "graph.json", tmp_path / "releases.json"
    graph.write_text(json.dumps({"releases": [{"version": "v2.8.0"}]}))
    releases.write_text(json.dumps([{"tag_name": "v2.8.0", "draft": False, "assets": [
        {"name": RECORD}, {"name": "k4all-bootstrap-v2.8.0-x86_64.iso.zst"}]}]))
    proc = run("install-and-sync", "--release", "v2.8.0", "--graph", graph, "--releases", releases)
    assert (proc.returncode, proc.stdout) == (0, "install=v2.8.0\nsync=\n")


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
def promoted(tmp_path, latest=None, graph=b"graph", assets=None, record=True):
    """The process, and its red reasons."""
    tested = dict(ASSETS, **{"upgrade-graph.json":
                             "sha256:" + hashlib.sha256(b"graph").hexdigest()})
    (tmp_path / "decision.json").write_text(json.dumps(
        {"action": "promote", "version": "v2.8.1", "latest": "v2.8.0", "assets": tested,
         "red": [], "lines": []}))
    (tmp_path / "latest.json").write_text(json.dumps(dict(
        {"tag_name": "v2.8.1", "draft": False, "prerelease": False,
         "assets": [{"name": name, "state": "uploaded", "digest": digest}
                    for name, digest in (assets or tested).items()]
         + [{"name": RECORD, "state": "uploaded", "digest": sha("f")}] * record},
        **(latest or {}))))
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
    ({"record": False}, "promotion.json"),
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
elif args[:2] == ["release", "upload"]:
    answer("upload")
    assert args[4:] == ["--repo", "gpillon/k4all"] and os.path.basename(args[3]) == "promotion.json"
    with open(args[3]) as fh:
        world["record"] = json.load(fh)
    for release in (world["repos/gpillon/k4all/releases/tags/" + args[2]], world["after"]):
        if any(asset["name"] == "promotion.json" for asset in release["assets"]):
            sys.exit("asset under the same name already exists: [promotion.json]")
        release["assets"].append(
            {"name": "promotion.json", "state": "uploaded", "digest": "sha256:" + "f" * 64})
    with open(os.environ["GH_WORLD"], "w") as fh:
        json.dump(world, fh)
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
        api = {"releases": world.releases, "edit": "", "upload": "", "graph": "graph",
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
        return dict({"tag_name": tag, "draft": False, "prerelease": True,
                     "assets": [dict(asset, id=1) for asset in world.listed(tag)]}, **fields)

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
                     K4ALL_REPO=str(self.repo), PROMOTED_WAIT="0", RUN_URL=RUN_URL))
        self.api = json.loads((self.path / "github.json").read_text())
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
                            "v2.8.1/results/kind-e2e.json", "v2.8.1/results/lab.json",
                            "v2.8.1/results/vm-sync.json"}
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


def before(world, version="v2.8.1", **api):
    """GitHub before the promotion."""
    github = GitHub(world)
    if version in world.assets:
        github.api["after"] = github.release(world, version, prerelease=False)
    github.api[API + "releases/latest"] = github.release(world, "v2.8.0", prerelease=False)
    github.api.update(api)
    return github


def promotion(world, version="v2.8.1", kind="schedule", github=None, **api):
    """promote-release.sh: the process, the calls that write, the verdict."""
    verdict = world.path / "verdict-promote.json"
    verdict.unlink(missing_ok=True)
    proc, calls = (github or before(world, version, **api)).script(
        "promote-release.sh", version, kind, verdict)
    said = json.loads(verdict.read_text()) if verdict.exists() else None
    writes = [call for call in calls if call[0] == "gh" and call[1] != "api"
              and call[1:3] not in (["release", "list"], ["run", "download"])]
    return proc, writes, said


def verbs(writes):
    return [" ".join(call[1:3]) for call in writes]


@pytest.fixture
def green(world):
    """A candidate whose graph is the one that the fake curl brings."""
    graph = "sha256:" + hashlib.sha256(b"graph").hexdigest()
    world.cluster("v2.8.1", assets=dict(ASSETS, **{"upgrade-graph.json": graph}),
                  publishedAt="2026-12-01T10:00:00Z")   # the script reads the clock
    return world


def test_the_release_becomes_latest_with_one_command_after_its_record(green):
    github = before(green)
    proc, writes, said = promotion(green, github=github)
    assert proc.returncode == 0, proc.stderr
    assert verbs(writes) == ["release upload", "release edit"]
    assert writes[1] == ["gh", "release", "edit", "v2.8.1", "--repo", "gpillon/k4all",
                         "--tag", "v2.8.1", "--verify-tag", "--prerelease=false", "--latest"]
    assert said["red"] == []
    record = github.api["record"]
    assert (record["version"], record["run"]) == ("v2.8.1", RUN_URL)
    assert record["assets"] == green.assets["v2.8.1"]
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", record["time"])


def test_without_its_record_the_release_does_not_change(green):
    proc, writes, said = promotion(green, upload=None)
    assert proc.returncode != 0 and said is None
    assert verbs(writes) == ["release upload"]
    assert "v2.8.1 is not changed" in proc.stderr


def test_a_promotion_that_stopped_halfway_is_finished_by_a_dispatch(green):
    github = before(green, edit=None)
    proc, writes, said = promotion(green, github=github)
    assert proc.returncode != 0 and said is None
    assert verbs(writes) == ["release upload", "release edit"]
    record = github.api["record"]
    github.api["edit"] = ""

    # the next Thursday does not know whether somebody took it back
    proc, writes, said = promotion(green, github=github)
    assert proc.returncode == 1 and writes == []
    assert "was promoted before" in said["red"][0]

    proc, writes, said = promotion(green, github=github, kind="dispatch")
    assert proc.returncode == 0, proc.stderr
    assert verbs(writes) == ["release edit"] and said["red"] == []
    assert github.api["record"] == record       # the first one stays


def test_the_script_waits_a_day_only_on_the_schedule(green):
    green.releases[0]["publishedAt"] = "2999-01-01T00:00:00Z"
    proc, writes, said = promotion(green)
    assert proc.returncode == 1 and writes == [] and "2999-01-02 00:00 UTC" in said["red"][0]
    proc, writes, _ = promotion(green, kind="dispatch")
    assert proc.returncode == 0 and len(writes) == 2, proc.stderr


@pytest.mark.parametrize("kind", ["dry-run", "", "push"])
def test_the_script_runs_for_real_runs_only(green, kind):
    proc, writes, _ = promotion(green, kind=kind)
    assert proc.returncode != 0 and writes == []


@pytest.mark.parametrize("change", [
    lambda world: world.passed("v2.8.1", "vm-sync", result="failed"),
    lambda world: world.results.clear(),
    lambda world: world.tags.append("v2.8.2"),
    lambda world: world.graph["clusterPatches"][0].update(blocked=True),
    lambda world: world.assets["v2.8.1"].update({"k4all-release.yaml": sha("e")}),
])
def test_what_changed_since_the_plan_stops_it(green, change):
    change(green)
    proc, writes, said = promotion(green)
    assert proc.returncode == 1 and writes == []
    assert said["red"]


@pytest.mark.parametrize("version", ["v2.8.1-rc.1", "", "main"])
def test_it_never_writes_without_a_candidate_by_name(green, version):
    proc, writes, _ = promotion(green, version=version)
    assert proc.returncode != 0 and writes == []


def test_what_somebody_promoted_in_the_meantime_stays_as_it_is(green):
    for entry in green.releases:
        entry["isLatest"] = entry["tagName"] == "v2.8.1"
        if entry["isLatest"]:
            entry["isPrerelease"] = False
    proc, writes, said = promotion(green)
    assert proc.returncode == 0 and writes == [] and said["red"] == []


def test_an_edit_that_fails_leaves_no_green_verdict(green):
    proc, writes, said = promotion(green, edit=None)
    assert proc.returncode != 0 and len(writes) == 2 and said is None


def test_a_latest_that_is_not_the_candidate_afterwards_is_red(green):
    old = GitHub(green).release(green, "v2.8.0", prerelease=False)
    proc, writes, said = promotion(green, after=old)
    assert proc.returncode == 1 and len(writes) == 2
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


def value(text, event, ref=MAIN, version="v2.8.1", dry_run=0):
    """GitHub's expression, by hand. GitHub compares with false as with 0, and an
    input that is not there too."""
    text = text.strip()
    assert text.startswith("${{") and text.endswith("}}")
    text = text[3:-2].replace("!cancelled()", "True").replace("&&", " and ")
    text = text.replace("||", " or ").replace("= false", "= 0")
    values = {
        "github": SimpleNamespace(event_name=event, ref=ref),
        "inputs": SimpleNamespace(dry_run=dry_run),
        "needs": SimpleNamespace(plan=SimpleNamespace(outputs=SimpleNamespace(version=version)))}
    return eval(text, {"__builtins__": {}}, values)     # our own file


def kind_of(**facts):
    return value(yaml.safe_load(WORKFLOW)["env"]["KIND"], **facts)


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
    assert bool(value(jobs()["promote"]["if"], **facts)) is expected
    # the issue speaks for real runs, also when there is nothing to promote
    real = expected or facts.get("version") == ""
    assert bool(value(jobs()["report"]["if"], **facts)) is real
    # and the planner, and the reader of any other run, know that it is none
    assert kind_of(**facts) == ({"schedule": "schedule", "workflow_dispatch": "dispatch"}[
        facts["event"]] if real else "dry-run")
    (says,) = [step for step in jobs()["plan"]["steps"] if "dry run" in step["name"]]
    assert says["if"] == "${{ env.KIND == 'dry-run' }}"


def test_both_jobs_tell_the_planner_what_started_the_run():
    # a fixed `dispatch` would promote on Thursday what a person took back
    for job, call in (("plan", '--kind "$KIND" --now'), ("promote", '"$VERSION" "$KIND"')):
        assert "KIND" not in jobs()[job].get("env", {})
        (step,) = [step for step in jobs()[job]["steps"] if call in step.get("run", "")]
        assert "KIND" not in step["env"]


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
    assert len(re.findall(r"gh release upload", texts[1])) == 1
    # --clobber deletes the old record first: a failure then would leave none
    assert not re.search(r"release (create|delete)|clobber|-X|--method|git push", texts[1])
