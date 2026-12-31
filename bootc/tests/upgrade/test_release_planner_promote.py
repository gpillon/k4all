"""The promotion of a candidate (#254): release-planner.py promote and
promoted, the two scripts that fetch the facts and change the release, and
what .github/workflows/promotion.yaml may do."""

import datetime
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from types import SimpleNamespace

import pytest
import yaml

from conftest import REPO, release
from older_stream_repo import Repository
from planner import UPGRADE, run
from release_planner import lab_gate, restore_test, status
from release_planner import promotion as rules
from release_planner.commands import promoted as promoted_command
from release_planner.facts import Facts
from release_planner.release_text import candidate as candidate_text
from test_lab_workflow import WORKFLOWS, triggers

RUN_URL = "https://github.com/gpillon/k4all/actions/runs/7"
PROMOTE, STAY, NOTHING = 0, 1, 3        # the exit codes


def sha(char):
    return "sha256:" + char * 64


def digest_of(text):
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


GRAPH = "upgrade-graph.json"
ASSETS = {"k4all-release.yaml": sha("a"), GRAPH: sha("b"), "k4all-bridge.sh": sha("c")}
CLUSTER, NODE = ("kind-e2e", "lab", "vm-sync"), ("kind-e2e", "lab", "vm-test")
# The record of a promotion: of the workflow, and of a person.
RECORD, BY_A_PERSON = "promotion-2026-12-24T073700Z.json", "promotion.json"
THURSDAY = "2026-12-31T07:37:00Z"
# The lab runs that count: the title, as GitHub shows it, and the other inputs, as
# the hosted job of the run writes them.
LAB_URL = "https://github.com/gpillon/k4all/actions/runs/501"      # of the first one
LAB_TITLES = {"cluster": "Lab: sync of %s", "node": "Lab: hop of %s"}
CILIUM = ", with Cilium"
LAB_INPUTS = {"cluster": {"scenario": "sync", "size": "lab-3node", "workloads": "ceph-vm", "start": "",
                          "via": "operator"},
              "node": {"scenario": "hop", "size": "lab-3node", "workloads": "ceph-vm", "start": "both",
                       "via": "command"}}


COMMIT = "c" * 40
# The environment in which a job waits for the yes to a release (#434).
ENVIRONMENT = "release-approval"
PROTECTED = {"name": ENVIRONMENT, "can_admins_bypass": False, "protection_rules": [
    {"type": "required_reviewers", "reviewers": ["User", "User"]}, {"type": "branch_policy"}]}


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
        self.graphs = {}        # {tag: its upgrade-graph.json}
        self.downloaded = None  # what nodes download, when it is not the graph of Latest. "": nobody saw it
        self.records = {}       # {tag: {name: (when it was uploaded, what is in it)}}
        self.manifests = {}     # {tag: its k4all-release.yaml}
        self.lab = {}           # {tag: [(a run of lab.yaml, its lab.json or None)]}
        self.lab_sizes = "options: [lab-2node, lab-3node, lab-3control]"        # of lab.yaml on main
        self.jobs = {}          # {id of a run of lab.yaml that did not end: its jobs}
        # GitHub's comparisons of the operator of a release, and fields of those of its image,
        # by {tag}, or by {(an older release, tag)} for the one with that release only
        self.compared, self.changed = {}, {}
        self.commits = {}       # {tag: its commit, when it is not COMMIT}
        self.branches = {}      # {tag: where its commits come from, of branch-facts.py}
        self.on_main = {}       # {tag: whether it is on main's own line, or None: nobody could read it}
        self.environment = PROTECTED        # None: GitHub does not have it
        self.requests = []      # [(a run of approval.yaml, what it asked for, its reviews)]
        self.components = {name: {"version": "1.0.0"} for name in (     # of the next release
            "calico", "cilium", "cilium-cli", "cert-manager", "multus-cni", "k4all-operator")}
        self.node("v2.7.8", prerelease=False)
        self.node("v2.8.0", kind="minor", prerelease=False, isLatest=True)

    def publish(self, tag, prerelease=True, assets=None, **fields):
        self.releases.insert(0, dict(
            {"tagName": tag, "isDraft": False, "isPrerelease": prerelease, "isLatest": False,
             "publishedAt": "2026-12-29T10:00:00Z"}, **fields))
        self.tags.append(tag)
        self.assets[tag] = dict(ASSETS if assets is None else assets)
        # what main says when it is built, and build-graph.py adds
        self.graphs[tag] = json.dumps(dict(self.graph, clusterPatches=[
            dict(entry, manifest="https://x/k4all-release.yaml", manifestSha256="a" * 64)
            for entry in self.graph["clusterPatches"]]))
        self.manifests[tag] = yaml.safe_dump({"kind": "ReleaseManifest", "spec": {
            "osImage": {"name": "k4all-bootc", "imageTag": tag}, "components": self.components}})
        if "k4all-release.yaml" in self.assets[tag]:
            self.assets[tag]["k4all-release.yaml"] = digest_of(self.manifests[tag])
        if GRAPH in self.assets[tag]:
            self.assets[tag][GRAPH] = digest_of(self.graphs[tag])

    def node(self, tag, blocked=False, kind="patch", checks=(), min_from="v2.7.0", **fields):
        self.graph["releases"].append(
            release(tag, kind, min_from, "1.36.8", "1.36", 45, syncManifest=True,
                    blocked=blocked))
        self.publish(tag, **fields)
        for check in checks:
            self.passed(tag, check)
        if "vm-test" in checks and restore_test.needed(tag, "node"):
            self.passed(tag, restore_test.CHECK)

    def cluster(self, tag, blocked=False, checks=CLUSTER, image="v2.8.0", **fields):
        self.graph["clusterPatches"].append(patch(tag, blocked=blocked, imageRelease=image))
        self.publish(tag, **fields)
        for check in checks:
            self.passed(tag, check)

    def block(self, tag, blocked=True, **fields):
        """On main, after it was published. ``fields``: which release follows it."""
        (entry,) = [entry for entry in self.graph["releases"] + self.graph["clusterPatches"]
                    if entry["version"] == tag]
        entry.update(fields, blocked=blocked)

    def give_up(self, tag, **fields):
        """On main, after it was published: its entry moves to `givenUp` (k4all#413).
        Returns the entry that it had."""
        (entry,) = [entry for entry in self.graph["releases"] if entry["version"] == tag]
        self.graph["releases"].remove(entry)
        self.graph.setdefault("givenUp", []).append(dict(
            {"version": tag, "date": "2027-01-08", "reason": "It loses routes.", "wasLatest": False},
            **fields))
        return entry

    def latest(self, tag):
        """``tag`` is Latest, and so no prerelease."""
        for entry in self.releases:
            entry["isLatest"] = entry["tagName"] == tag
            entry["isPrerelease"] = entry["isPrerelease"] and not entry["isLatest"]

    def lab_run(self, tag, left="passed", after=20, took=45, title=None, result=None, machine=None,
                cilium=False, **fields):
        """A run of lab.yaml, and what its job `report` left: ``left`` is the word of
        the result, or None. It began ``after`` minutes after the publication of
        ``tag`` and took ``took``. ``result``: other fields of the result.
        ``machine``: the lab that took its job. ``cilium``: the test on a cluster with it."""
        published = next(entry["publishedAt"] for entry in self.releases if entry["tagName"] == tag)
        kind = "cluster" if any(entry["version"] == tag
                                for entry in self.graph["clusterPatches"]) else "node"
        try:
            began = datetime.datetime.fromisoformat(published) + datetime.timedelta(minutes=after)
        except (TypeError, ValueError):
            began = datetime.datetime.fromisoformat("2026-12-29T10:20:00Z")
        runs = self.lab.setdefault(tag, [])
        number = 501 + sum(map(len, self.lab.values()))
        self.jobs[number] = [
            {"name": "Release", "labels": ["ubuntu-24.04"], "runner_name": "GitHub Actions 1", "status": "completed"},
            {"name": "sync", "labels": ["self-hosted", "k4all-lab", "lab-3node"],
             "runner_name": machine, "status": "in_progress" if machine else "queued"}]
        this = dict({"id": number, "display_title": title or LAB_TITLES[kind] % tag + CILIUM * cilium,
                    "event": "workflow_dispatch", "head_branch": "main", "status": "completed",
                    "conclusion": "success" if left == "passed" else "failure", "run_attempt": 1,
                    "run_started_at": began.isoformat(),
                    "updated_at": (began + datetime.timedelta(minutes=took)).isoformat(),
                    "html_url": "https://github.com/gpillon/k4all/actions/runs/%d" % number}, **fields)
        files = [GRAPH] + ["k4all-release.yaml"] * (kind == "cluster")
        runs.append((this, left and dict(
            {"check": "lab", "version": tag, "result": left, "run": this["html_url"], "attempt": 1,
             **LAB_INPUTS[kind],
             "assets": {name: self.assets[tag][name] for name in files if name in self.assets[tag]},
             "starts": ["v2.8.0"], "missing": [], "notCompared": []}, **(result or {}))))

    def passed(self, tag, check, /, **fields):
        if check == "lab":
            self.lab_run(tag, **fields)
            newest = [entry["tagName"] for entry in self.releases if entry["isLatest"]]
            if newest and lab_gate.is_minor(tag, newest[0]) and not fields:
                self.lab_run(tag, after=80, cilium=True)        # a minor needs all three (#265)
                self.lab_run(tag, after=140, title=lab_gate.title_of(lab_gate.inputs_of(
                    "node", tag, lab_gate.CONTROLS)), result={"size": lab_gate.THREE_CONTROL, "start": ""})
            return
        self.results.setdefault(tag, {})[check] = dict(
            {"check": check, "version": tag, "result": "passed", "assets": dict(self.assets[tag]),
             "run": RUN_URL}, **fields)

    def promoted_before(self, tag, name=RECORD, day="2026-12-24", **fields):
        """``fields``: what the record has. By default what the workflow writes."""
        self.records.setdefault(tag, {})[name] = (day + "T07:37:09Z", dict(
            {"version": tag, "assets": dict(self.assets[tag])}, **fields))

    def listed(self, tag):
        """The assets of a release, as GitHub's API lists them."""
        return [{"name": name, "state": "uploaded", "digest": digest,
                 "created_at": "2026-12-01T10:00:00Z"}
                for name, digest in self.assets[tag].items()] + [
                    {"name": name, "state": "uploaded", "digest": sha("f"), "created_at": time}
                    for name, (time, _) in self.records.get(tag, {}).items()]

    def operator_changes(self, since, tag):
        """GitHub's comparison of the operators of two releases, or None."""
        return self.compared.get((since, tag), self.compared.get(tag))

    def image_changes(self, since, tag):
        """GitHub's comparison of the image of ``tag`` with the one that clusters on
        ``since`` run, or None: a cluster patch has no image, and with None in
        ``changed`` nobody could read it. A test can break either list on purpose."""
        changed = self.changed.get((since, tag), self.changed.get(tag, {}))
        nodes = [*self.graph["releases"], *(self.graph.get("givenUp") or [])]
        if tag not in [entry["version"] for entry in nodes
                       if isinstance(entry, dict)] or changed is None:
            return None
        images = {entry["version"]: entry["imageRelease"] for entry in self.graph["clusterPatches"]
                  if isinstance(entry, dict)}
        return dict({"from": images.get(since, since), "to": tag, "status": "ahead", "files": []}, **changed)

    def nodes_graph(self):
        """What nodes download, or None when nobody could see it."""
        latest = [entry["tagName"] for entry in self.releases
                  if isinstance(entry, dict) and entry.get("isLatest")]
        return (self.graphs.get(*latest[:1]) if latest else None) if self.downloaded is None \
            else self.downloaded or None

    def write_requests(self):
        shutil.rmtree(self.facts / "approval", ignore_errors=True)
        requests = self.facts / "approval" / "requests"
        requests.mkdir(parents=True)
        (self.facts / "approval" / "environment.json").write_text(json.dumps(self.environment))
        (requests / "runs.json").write_text(json.dumps([row for row, _, _ in self.requests]))
        for row, request, reviews in self.requests:
            (requests / ("%d-request.json" % row["id"])).write_text(json.dumps(request))
            (requests / ("%d-reviews.json" % row["id"])).write_text(json.dumps(reviews))

    def write(self):
        """The facts, as files. A result that is a text is written as it is."""
        (self.repo / "bootc" / "upgrade").mkdir(parents=True, exist_ok=True)
        (self.repo / "bootc" / "upgrade" / "releases.yaml").write_text(yaml.safe_dump(self.graph))
        (self.repo / ".github" / "workflows").mkdir(parents=True, exist_ok=True)
        (self.repo / ".github" / "workflows" / "lab.yaml").write_text(self.lab_sizes)
        self.facts.mkdir(exist_ok=True)
        (self.facts / "releases.json").write_text(json.dumps(self.releases))
        (self.facts / "tags.json").write_text(json.dumps(self.tags))
        (self.facts / "nodes-graph.json").unlink(missing_ok=True)
        if self.nodes_graph():
            (self.facts / "nodes-graph.json").write_text(self.nodes_graph())
        self.write_requests()
        for tag in self.assets:
            results = self.facts / tag / "results"
            shutil.rmtree(results, ignore_errors=True)
            results.mkdir(parents=True, exist_ok=True)
            (self.facts / tag / "release.json").write_text(
                json.dumps({"assets": self.listed(tag)}))
            (self.facts / tag / "commit.json").write_text(
                json.dumps({"sha": self.commits.get(tag, COMMIT)}))
            on_main = self.on_main.get(tag, True)
            (self.facts / tag / "on-main.json").write_text(json.dumps({"onMain": on_main}))
            if on_main is None:
                (self.facts / tag / "on-main.json").unlink()
            (self.facts / tag / "branch.json").unlink(missing_ok=True)
            if tag in self.branches:
                (self.facts / tag / "branch.json").write_text(json.dumps(self.branches[tag]))
            (self.facts / tag / GRAPH).write_text(self.graphs[tag])
            (self.facts / tag / "k4all-release.yaml").write_text(self.manifests[tag])
            shutil.rmtree(self.facts / tag / "since", ignore_errors=True)
            for since in self.assets:
                compared = self.facts / tag / "since" / since
                compared.mkdir(parents=True)
                for name, changes in (("operator.json", self.operator_changes(since, tag)),
                                      ("image.json", self.image_changes(since, tag))):
                    if changes:
                        (compared / name).write_text(json.dumps(changes))
            shutil.rmtree(self.facts / tag / "lab", ignore_errors=True)
            (self.facts / tag / "lab").mkdir()
            runs = self.lab.get(tag, [])
            (self.facts / tag / "lab" / "runs.json").write_text(json.dumps([row for row, _ in runs]))
            for row, left in runs:
                if left:
                    (self.facts / tag / "lab" / ("%d.json" % row["id"])).write_text(
                        left if isinstance(left, str) else json.dumps(left))
                if row["status"] != "completed":
                    (self.facts / tag / "lab" / ("%d-jobs.json" % row["id"])).write_text(
                        json.dumps(self.jobs.get(row["id"], [])))
            for check, result in self.results.get(tag, {}).items():
                (results / (check + ".json")).write_text(
                    result if isinstance(result, str) else json.dumps(result))
            shutil.rmtree(self.facts / tag / "records", ignore_errors=True)
            for name, (_, record) in self.records.get(tag, {}).items():
                (self.facts / tag / "records").mkdir(exist_ok=True)
                (self.facts / tag / "records" / name).write_text(json.dumps(record))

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
        assert (said["track"], said["red"], said["person"]) == (
            "promotion", decision["red"], decision["person"])
        assert {PROMOTE: "promote", STAY: "stay", NOTHING: "nothing"}[proc.returncode] == \
            decision["action"]
        # a red verdict opens the issue, or one that waits for a person; only a
        # promotion has assets
        assert bool(decision["red"]) == (proc.returncode == STAY)
        assert not decision["person"] or proc.returncode != PROMOTE
        assert bool(decision["assets"]) == (proc.returncode == PROMOTE)
        assert bool(decision["results"]) == (proc.returncode == PROMOTE)
        # the state of the lab says the same as the reasons, in every test here
        lab = decision["lab"]
        assert lab or proc.returncode != PROMOTE
        if lab:
            assert lab["state"] in ("waiting", "running", "red", "green", "not-needed")
            fine = lab["state"] in ("green", "not-needed")
            assert fine or proc.returncode != PROMOTE
            assert fine == (lab["why"] is None) and not (fine and lab["needsPerson"])
            # and of its tests: all are green, or the worst one speaks for all
            states = [test["state"] for test in lab["tests"]]
            assert lab["state"] == next((state for state in ("red", "running", "waiting", "green")
                                         if state in states), "not-needed")
            assert not states or lab["run"] in [test["run"] for test in lab["tests"]]
            assert lab["why"] is None or lab["why"] in decision["red"] + decision["lines"]
        return proc.returncode, decision, proc.stdout


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def says_where_to_look(reason, title):
    """A red reason names a part of the docs, and the part is there."""
    with open(os.path.join(REPO, "docs", "releasing.md"), encoding="utf-8") as fh:
        assert title in fh.read()
    assert 'docs/releasing.md, "%s"' % title in reason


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
    assert decision["assets"] == world.assets["v2.8.1"] != ASSETS
    assert decision["latestGraph"] == world.assets["v2.8.0"][GRAPH]
    # what the text of the release says then: the results of the build, and the lab's
    assert decision["results"] == [
        {"check": "kind-e2e", "result": "passed", "run": RUN_URL},
        {"check": "vm-sync", "result": "passed", "run": RUN_URL},
        {"check": "lab", "result": "passed", "run": LAB_URL}]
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


# --- the restore test (k4all#572) -------------------------------------------------
# The release that is a candidate now, and what its line of releases has before it.
def candidate(world, tag, make="node", **kwargs):
    for before in ("v2.8.%d" % number for number in range(2, int(tag.rpartition(".")[2]))):
        world.node(before)
        world.latest(before)
    getattr(world, make)(tag, **kwargs)


BEFORE_IT = ["v2.8.2", "v2.8.3", "v2.8.4"]


@pytest.mark.parametrize("tag", BEFORE_IT)
@pytest.mark.parametrize("make, checks", [("node", NODE), ("cluster", CLUSTER)])
def test_a_release_before_v2_8_5_knows_no_restore_test(world, tag, make, checks):
    candidate(world, tag, make, checks=checks)
    code, decision, report = world.ask()
    assert (code, decision["version"]) == (PROMOTE, tag), report
    assert {one["check"] for one in decision["results"]} == set(checks) and "restore" not in report
    # nor a result of one, whatever it says
    world.passed(tag, "restore", result="failure")
    assert world.ask()[1:] == (decision, report)


@pytest.mark.parametrize("tag", BEFORE_IT)
def test_nobody_asks_github_about_the_restore_test_of_such_a_release(world, tag):
    candidate(world, tag, checks=NODE)
    world.passed(tag, "restore", result="failure")
    out = world.path / "fetched"
    proc, calls = GitHub(world).script("promote-facts.sh", out)
    assert proc.returncode == 0, proc.stderr
    assert not any("restore" in word for call in calls for word in call)
    assert not (out / tag / "results" / "restore.json").exists()


def test_a_node_patch_needs_the_restore_test_from_v2_8_5_on(world):
    candidate(world, "v2.8.5", checks=NODE)
    code, decision, _ = world.ask()
    assert code == PROMOTE
    assert [one["check"] for one in decision["results"]] == ["kind-e2e", "restore", "vm-test", "lab"]
    del world.results["v2.8.5"]["restore"]
    (reason,) = stays(world)["red"]
    assert reason == (
        "v2.8.5 has no result of the check restore (a backup, restored on a new installation from the "
        "published ISO). restore-test.yaml starts it when the build of the tag has ended. By hand: "
        "gh workflow run restore-test.yaml --ref main -f version=v2.8.5")


def test_a_minor_needs_it_and_a_cluster_patch_does_not(world):
    world.node("v2.9.0", kind="minor", checks=NODE)
    del world.results["v2.9.0"]["restore"]
    stays(world, "v2.9.0 has no result of the check restore", candidate="v2.9.0", kind="dispatch")
    world = World(world.path)
    candidate(world, "v2.8.6", "cluster", checks=CLUSTER, image="v2.8.5")
    assert world.ask()[0] == PROMOTE


@pytest.mark.parametrize("fields, why", [
    ({"result": "failure"}, "the check restore is not green: failure (%s)" % RUN_URL),
    ({"result": "cancelled"}, "the check restore is not green: cancelled"),
    ({"assets": dict(ASSETS, **{"k4all-bridge.sh": sha("e")})},
     "the check restore did not test the assets that are published now: k4all-bridge.sh"),
    ({"version": "v2.8.4"}, "the result of the check restore is the one of restore for v2.8.4")])
def test_a_restore_test_that_is_not_green_keeps_it_a_prerelease(world, fields, why):
    candidate(world, "v2.8.5", checks=NODE)
    world.passed("v2.8.5", "restore", **dict({"assets": dict(world.assets["v2.8.5"])}, **fields))
    assert len(stays(world, why)["red"]) == 1


def test_the_result_is_the_one_of_the_newest_restore_test_and_not_of_a_build(world):
    candidate(world, "v2.8.5", checks=NODE)
    github, out = GitHub(world), world.path / "fetched"
    address = RESTORE_RUNS % "2026-12-29T10:00:00Z"
    (old,) = [dict(run) for run in github.api[address]["workflow_runs"]]
    newer = lambda number, **fields: dict(old, id=number, **fields)     # noqa: E731
    github.api[address]["workflow_runs"] = [
        newer(990, display_title="Restore test of v2.8.50"), newer(980, event="pull_request"),
        newer(970, event="workflow_dispatch"), old]
    github.api[API + "actions/runs/970/artifacts?name=check-result-restore"] = {
        "artifacts": [{"name": "check-result-restore", "expired": False}]}
    github.api["restore.json 970"] = {"restore.json": json.dumps(
        dict(world.results["v2.8.5"]["restore"], result="failure"))}
    # a build that says so counts for nothing
    github.api["artifacts"]["check-result-restore/restore.json"] = json.dumps({"result": "passed"})
    proc, _ = github.script("promote-facts.sh", out)
    assert proc.returncode == 0, proc.stderr
    assert json.loads((out / "v2.8.5/results/restore.json").read_text())["result"] == "failure"
    # one that did not end yet left nothing
    github.api[API + "actions/runs/970/artifacts?name=check-result-restore"] = {"artifacts": []}
    out = world.path / "again"
    assert github.script("promote-facts.sh", out)[0].returncode == 0
    world.facts = out
    stays(world, "v2.8.5 has no result of the check restore", write=False)
    # and an answer that did not come is no missing result
    github.api[address] = None
    assert github.script("promote-facts.sh", out)[0].returncode == 1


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
    make(world)
    for kind in ("schedule", "dry-run", "dispatch"):
        (reason,) = stays(world, "v2.8.1 is waiting for a lab since 2026-12-29: ",
                          candidate="v2.8.1", kind=kind)["red"]
    # nobody took it for a day: still waiting, since the same day
    world.lab_run("v2.8.1", "no-lab", took=24 * 60)
    (reason,) = stays(world, "v2.8.1 is waiting for a lab since 2026-12-29: ")["red"]
    assert "no lab took it" in reason
    world.lab_run("v2.8.1", after=25 * 60)
    code, _, report = world.ask()
    assert code == PROMOTE and "lab: passed (https://github.com/" in report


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
    ({"reason": ["429"]}, "format"),
    ({"reason": None}, "format"),
    ({"assets": {}}, "k4all-release.yaml"),
    ({"assets": None}, "format"),
    ({"assets": ["k4all-release.yaml"]}, "format"),
])
def test_a_result_of_something_else_is_not_green(world, fields, why):
    world.cluster("v2.8.1")
    world.passed("v2.8.1", "vm-sync", **fields)
    stays(world, why)


@pytest.mark.parametrize("name, digest", [
    (GRAPH, sha("0")), ("k4all-bridge.sh", None), ("more", sha("0"))])
def test_a_result_about_other_assets_is_not_green(world, name, digest):
    world.cluster("v2.8.1")
    tested = dict(world.assets["v2.8.1"], **{name: digest})
    world.passed("v2.8.1", "vm-sync", assets={
        name: digest for name, digest in tested.items() if digest})
    (reason,) = stays(world, name)["red"]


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
@pytest.mark.parametrize("make, tag", [
    (lambda world: world.cluster("v2.8.1"), "v2.8.2"),
    (lambda world: world.node("v2.8.1", checks=NODE), "v2.9.0")])
def test_a_newer_tag_without_a_release_waits_for_the_candidate(world, make, tag):
    # its build stopped at once, because it does not take the candidate over (#255)
    make(world)
    world.tags.append(tag)
    for kind in ("schedule", "dispatch", "dry-run"):
        code, _, report = world.ask("v2.8.1", kind=kind)
        assert code == PROMOTE, report
        assert "%s is tagged too, and its build does not go on while v2.8.1 waits" % tag in report
        assert "re-run the failed jobs" in report


def test_a_newer_draft_is_no_published_release(world):
    # its release job did not end: nobody can tell yet that it is there
    world.cluster("v2.8.1")
    world.cluster("v2.8.2", isDraft=True, prerelease=False)
    code, decision, report = world.ask()
    assert (code, decision["version"]) == (PROMOTE, "v2.8.1"), report
    assert "v2.8.2 is tagged and has no published release" in report


@pytest.mark.parametrize("kind", ["patch", "minor"])
def test_a_newer_entry_without_a_tag_waits_too(world, kind):
    # main prepares the next release. The graph of v2.8.1 does not list it
    world.cluster("v2.8.1")
    world.node("v2.8.2" if kind == "patch" else "v2.9.0", kind=kind)
    world.releases.pop(0), world.tags.pop()
    assert world.ask()[0] == PROMOTE


def test_a_newer_release_that_is_blocked_takes_nobodys_place(world):
    world.cluster("v2.8.1")
    world.cluster("v2.8.2", blocked=True)
    (reason,) = stays(world, "v2.8.2 is published, is newer than v2.8.1")["red"]
    says_where_to_look(reason, "One candidate at a time")


@pytest.mark.parametrize("tag", ["v2.8.2-rc.1", "v2.9.0-alpha", "v2.8", "headlamp-plugin-v9.0.0"])
def test_a_tag_that_is_no_final_release_stops_nothing(world, tag):
    world.cluster("v2.8.1")
    world.tags.append(tag)
    assert world.ask()[0] == PROMOTE


@pytest.mark.parametrize("candidate", ["", "v2.8.1", "v2.8.2"])
def test_two_candidates_are_never_promoted(world, candidate):
    world.cluster("v2.8.1")
    world.cluster("v2.8.2")
    (reason,) = stays(world, "v2.8.1 and v2.8.2", candidate=candidate)["red"]
    assert "Let the next release take both over" in reason
    says_where_to_look(reason, "One candidate at a time")


def test_to_block_the_older_of_two_candidates_afterwards_is_no_way_out(world):
    # the graph of the newer one was built before, and offers the untested one
    world.cluster("v2.8.1", checks=[])
    world.cluster("v2.8.2")
    world.block("v2.8.1", takenOverBy="v2.8.2")
    stays(world, "v2.8.2 was built before v2.8.1 was blocked")


@pytest.mark.parametrize("kind", ["schedule", "dispatch", "dry-run"])
@pytest.mark.parametrize("latest", ["v2.8.0", "v2.8.1"])
def test_a_block_that_the_candidates_graph_does_not_have_stops_it(world, kind, latest):
    # v2.8.1 was Latest and was bad: it was blocked on main, after v2.8.2 was cut from it
    world.cluster("v2.8.1", prerelease=False)
    world.cluster("v2.8.2")
    world.latest(latest)
    world.block("v2.8.1")
    (reason,) = stays(world, candidate="v2.8.2", kind=kind)["red"]
    assert reason == ("v2.8.2 was built before v2.8.1 was blocked: its graph does not have the "
                      "block, and it has the content of v2.8.1. Let the next release take v2.8.2 "
                      "over (docs/releasing.md, \"One candidate at a time\")")
    # the next release has it, and blocks both
    world.block("v2.8.2", takenOverBy="v2.8.3")
    world.cluster("v2.8.3")
    code, decision, _ = world.ask("v2.8.3", kind=kind)
    # with v2.8.0 as Latest, v2.8.1 was taken back: whether v2.8.3 has the repair, a person says
    waits = kind == "schedule" and latest == "v2.8.0"
    assert code == (NOTHING if waits else PROMOTE)
    assert (decision["look"] or {}).get("takenBack") == (["v2.8.1"] if waits else None)


def test_that_goes_for_a_release_with_an_image_and_for_several(world):
    world.cluster("v2.8.1", prerelease=False)
    world.latest("v2.8.1")
    world.node("v2.8.2", checks=NODE)
    world.block("v2.7.8")
    stays(world, "before v2.7.8 was blocked")
    world.block("v2.8.1")
    (reason,) = stays(world, "before v2.7.8 and v2.8.1 were blocked")["red"]


def test_an_unblocked_entry_and_one_that_the_graph_never_had_stop_nothing(world):
    world.block("v2.7.8")
    world.cluster("v2.8.1")
    world.block("v2.7.8", False)        # stricter than main is no danger
    world.graph["releases"].append(release("v2.7.9", "patch", "v2.7.0", "1.36.8", "1.36", 45,
                                           syncManifest=True, blocked=True))
    assert world.ask()[0] == PROMOTE


@pytest.mark.parametrize("text", [None, "", "{", "[]", "{}", '{"releases": [{}]}', "another"])
def test_a_graph_of_the_candidate_that_cannot_be_read_is_red(world, text):
    world.cluster("v2.8.1")
    if text == "another":       # not the one that the release has now
        world.graphs["v2.8.1"] = json.dumps(world.graph, indent=1)
    elif text is not None:
        world.graphs["v2.8.1"] = text
        world.assets["v2.8.1"][GRAPH] = digest_of(text)
        for check in CLUSTER:
            world.passed("v2.8.1", check)
    world.write()
    if text is None:
        (world.facts / "v2.8.1" / GRAPH).unlink()
    for kind in ("schedule", "dispatch"):
        stays(world, "could not check", candidate="v2.8.1", kind=kind, write=False)


def test_a_blocked_candidate_makes_room_for_the_next_one(world):
    world.cluster("v2.8.1")
    world.block("v2.8.1", fixedBy="v2.8.2")
    world.cluster("v2.8.2")
    code, decision, report = world.ask()
    assert (code, decision["version"]) == (PROMOTE, "v2.8.2")
    assert "v2.8.1 is blocked" in report


def test_a_release_that_is_neither_a_candidate_nor_latest_needs_a_human(world):
    # half a promotion by hand, or Latest was given back to the release before
    world.cluster("v2.8.1", prerelease=False)
    (reason,) = stays(world, "neither")["red"]
    # The record is first: with the other two alone it looks like a candidate
    # that waits for a person.
    steps = ["leave the record `promotion.json` on it", "gh release edit v2.8.1 --prerelease", "`blocked: true`",
             "make it Latest by hand"]
    assert sorted(steps, key=reason.index) == steps
    says_where_to_look(reason, "Taking a release back")
    stays(world, "neither", candidate="v2.8.1")
    world.cluster("v2.8.2")
    stays(world, "v2.8.1", candidate="v2.8.2")


@pytest.mark.parametrize("prerelease", [False, True])
def test_a_minor_that_was_taken_back_is_blocked_until_its_replacement(world, prerelease):
    # nodes can have a saved plan that names it, and none can pass a blocked minor
    world.node("v2.9.0", kind="minor", checks=NODE, prerelease=prerelease)
    if prerelease:
        world.promoted_before("v2.9.0")
    (reason,) = stays(world)["red"]
    assert ("set `blocked: true` for v2.9.0 in releases.yaml on main, make the next release the next "
            "minor, v2.10.0, and in its pull request move the entry of v2.9.0 from `releases` to "
            "`givenUp`, with `wasLatest: true` and `replacedBy: v2.10.0`") in reason
    says_where_to_look(reason, "Taking a release back")
    # once it is blocked it is no question any more
    world.promoted_before("v2.9.0")
    world.block("v2.9.0")
    assert world.ask()[0] == NOTHING
    world.give_up("v2.9.0", wasLatest=True, replacedBy="v2.10.0")
    world.node("v2.10.0", kind="minor", checks=NODE)
    code, _, report = world.ask("v2.10.0", kind="dispatch")
    assert code == PROMOTE, report
    assert "no test compares it with v2.10.0" in report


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
    world.node("v2.8.1", checks=NODE)
    world.block("v2.8.1")
    assert world.ask()[0] == NOTHING
    stays(world, "v2.8.1 is blocked", candidate="v2.8.1")
    world.block("v2.8.1", False)
    assert world.ask()[0] == PROMOTE


def test_a_cluster_patch_is_blocked_with_its_image_release(world):
    world.cluster("v2.8.1")
    world.block("v2.8.0")
    assert world.ask()[0] == NOTHING
    stays(world, "blocked", candidate="v2.8.1")


# --- a candidate that took another one over (#255) ----------------------------------
def took_over(world, checks=NODE, field="takenOverBy"):
    """The cluster patch v2.8.2 waits, and the node patch v2.8.3 takes it over."""
    world.cluster("v2.8.1")
    world.latest("v2.8.1")
    world.cluster("v2.8.2")
    world.block("v2.8.2", **{field: "v2.8.3"})
    world.node("v2.8.3", checks=checks)


@pytest.mark.parametrize("kind", ["schedule", "dispatch", "dry-run"])
@pytest.mark.parametrize("field", ["takenOverBy", "fixedBy"])
def test_a_takeover_needs_the_checks_of_its_own_class(world, kind, field):
    # its hop ends with the sync of the pins of both
    took_over(world, field=field)
    code, decision, report = world.ask("v2.8.3", kind=kind)
    assert (code, decision["version"]) == (PROMOTE, "v2.8.3"), report
    assert [one["check"] for one in decision["results"]] == ["kind-e2e", "vm-test", "lab"]


@pytest.mark.parametrize("check", NODE)
def test_and_every_one_of_them(world, check):
    took_over(world, checks=[name for name in NODE if name != check])
    # a result of v2.8.2 is not about this release
    world.passed("v2.8.2", check)
    (reason,) = stays(world, candidate="v2.8.3")["red"]
    assert ("v2.8.3 is waiting for a lab" if check == "lab" else
            "v2.8.3 has no result of the check %s (" % check) in reason


@pytest.mark.parametrize("fields, why", [
    ({}, "v2.8.2 is blocked, and its entry does not say which release follows it"),
    ({"takenOverBy": "v2.8.4"}, "v2.8.2 names v2.8.4"),
    ({"takenOverBy": "v2.8.3", "fixedBy": "v2.8.3"}, "has both")])
def test_what_main_says_of_the_one_before_has_to_be_right(world, fields, why):
    # did a cluster have it, and is its content in v2.8.3 as it was?
    took_over(world)
    (entry,) = [entry for entry in world.graph["clusterPatches"] if entry["version"] == "v2.8.2"]
    del entry["takenOverBy"]
    entry.update(fields)
    (reason,) = stays(world, why, candidate="v2.8.3")["red"]
    assert ": on main, set `takenOverBy: v2.8.3` on v2.8.2" in reason
    world.block("v2.8.2", takenOverBy="v2.8.3")
    entry.pop("fixedBy", None)
    assert world.ask("v2.8.3")[0] == PROMOTE


def test_a_release_that_was_latest_has_no_line_that_says_nobody_has_it(world):
    took_over(world)
    world.promoted_before("v2.8.2")
    (reason,) = stays(world, "v2.8.2 was Latest before", candidate="v2.8.3")["red"]
    assert "leave only `blocked: true` on v2.8.2" in reason
    (entry,) = [entry for entry in world.graph["clusterPatches"] if entry["version"] == "v2.8.2"]
    del entry["takenOverBy"]
    code, decision, _ = world.ask("v2.8.3")
    assert code == NOTHING and decision["look"]["takenBack"] == ["v2.8.2"]
    assert world.ask("v2.8.3", kind="dispatch")[0] == PROMOTE


def test_a_takeover_that_was_slower_than_the_promotion_stops(world):
    # v2.8.3 was built to take v2.8.2 over, from a commit that is not on main
    took_over(world)
    (entry,) = [entry for entry in world.graph["clusterPatches"] if entry["version"] == "v2.8.2"]
    del entry["takenOverBy"], entry["blocked"]
    world.latest("v2.8.2")
    (reason,) = stays(world, "the graph of v2.8.3 blocks v2.8.2, which is the Latest release",
                      candidate="v2.8.3")["red"]
    assert "Let the next release take v2.8.3 over" in reason
    # a bad release that is still Latest is blocked on main too: its fix goes out
    world.block("v2.8.2")
    assert world.ask("v2.8.3")[0] == PROMOTE


# --- a minor that was given up ------------------------------------------------------
@pytest.mark.parametrize("name", ["", "v2.10.0", "v2.9.0"])
def test_a_minor_that_was_given_up_is_no_candidate(world, name):
    world.node("v2.9.0", kind="minor", checks=NODE)
    minor = world.give_up("v2.9.0")
    world.node("v2.10.0", kind="minor", checks=NODE)
    kind = "dispatch" if name else "schedule"
    code, decision, report = world.ask(name, kind=kind)
    if name == "v2.9.0":        # and nothing else goes out in its place
        assert code == STAY and "it is never promoted" in report
        assert decision["version"] != "v2.10.0"
    else:
        assert "v2.9.0 was given up: it is not promoted" in report
        assert decision["version"] == "v2.10.0"
        assert (code == PROMOTE) is bool(name)      # the schedule promotes no minor
    # blocked in its place, no node could reach v2.10.0
    world.graph["givenUp"].clear()
    world.graph["releases"].insert(-1, dict(minor, blocked=True))
    (reason,) = stays(world, candidate="v2.10.0", kind="dispatch")["red"]
    assert "v2.9.0 is a blocked minor, and no node can pass one" in reason


def test_an_entry_that_is_only_taken_out_gives_nothing_up(world):
    world.node("v2.9.0", kind="minor", checks=NODE)
    world.graph["releases"].pop()
    for name in "v2.9.0", "":
        stays(world, "releases.yaml on main has no entry for v2.9.0", candidate=name,
              kind="dispatch" if name else "schedule")
    world.node("v2.10.0", kind="minor", checks=NODE)
    stays(world, "v2.9.0 and v2.10.0 are both candidates", candidate="v2.10.0", kind="dispatch")


def test_no_lab_tests_a_release_that_was_given_up(world):
    world.node("v2.9.0", kind="minor", checks=NODE)

    def due():
        world.write()
        return rules.for_the_lab(Facts(str(world.facts), None, str(world.repo)))
    assert due()[0] == "v2.9.0"
    world.give_up("v2.9.0")
    assert due() == (None, "v2.8.0", None, "no candidate is newer than the Latest release v2.8.0")


def from_a_branch(world, **fields):
    """v2.9.0 is given up, and v2.8.1 is a patch from a branch at v2.8.0."""
    world.node("v2.9.0", kind="minor", checks=NODE)
    world.give_up("v2.9.0")
    world.node("v2.8.1", checks=NODE)
    pins = {name: spec["version"] for name, spec in world.components.items()}
    commit = {"commit": "a" * 40, "subject": "fix: the bug", "paths": ["bootc/overlay/x"], "sources": [
        {"commit": "b" * 40, "onMain": True, "fragments": [], "pull": []}], "reverts": [], "same": True}
    world.branches["v2.8.1"] = dict({"latest": "v2.8.0", "hasLatest": True, "fromMain": [], "own": [commit],
                                     "image": None, "unshipped": [], "takenBack": [], "gaveUp": {
                                         "v2.9.0": {"before": pins, "own": pins}},
                                     "pins": {"own": pins, "main": pins, "latest": pins}}, **fields)
    return pins


@pytest.mark.parametrize("prepares", [False, True])
def test_a_person_promotes_a_patch_from_a_branch_below_a_given_up_minor(world, prepares):
    from_a_branch(world)
    if prepares:    # main is already on the way to the next minor, which has no tag
        world.graph["releases"].append(release("v2.10.0", "minor", "v2.7.0", "1.36.8", "1.36", 45,
                                               syncManifest=True))
    code, decision, report = world.ask("v2.8.1", kind="dispatch")
    assert (code, decision["version"]) == (PROMOTE, "v2.8.1"), report
    assert "v2.8.1, to look at: `fix: the bug` (aaaaaaaaaaaa) is picked from main" in report
    assert rules.for_the_lab(Facts(str(world.facts), None, str(world.repo)))[0::3] == ("v2.8.1", None)


def test_the_content_of_a_given_up_minor_is_never_promoted(world):
    from_a_branch(world, fromMain=[{"commit": "d" * 40, "subject": "feat!: Cilium 1.21"}])
    for name in ("", "v2.8.1"):
        (reason,) = stays(world, candidate=name, kind="dispatch" if name else "schedule")["red"]
        assert "v2.8.1 has 1 commit of main that v2.8.0 does not have" in reason
        assert "main has the content of v2.9.0, which was given up: `feat!: Cilium 1.21`" in reason
        assert "the next patch has the repair, and v2.8.1 gets `fixedBy`" in reason
        says_where_to_look(reason, "Giving up a minor")


def test_nobody_promotes_a_patch_when_git_could_not_be_asked(world):
    from_a_branch(world)
    del world.branches["v2.8.1"]
    assert "could not check: no v2.8.1/branch.json" in stays(world)["red"][0]


def test_a_cluster_patch_below_a_given_up_minor_is_not_promoted(world):
    world.node("v2.9.0", kind="minor", checks=NODE)
    world.give_up("v2.9.0")
    world.cluster("v2.8.1")
    stays(world, "v2.8.1 is a cluster patch, which only main can build")


YES = "gh workflow run promotion.yaml -f version=v2.8.1 -f dry_run=false"
# What starts without a person: the schedule, "Re-run" of it, what the page shows of the next
# Thursday, and the job after the click for a minor
CLOCK = [("schedule", ""), ("schedule", "v2.8.1"), ("dry-run", ""), ("approved", "v2.8.1")]


@pytest.mark.parametrize("kind, name", CLOCK)
@pytest.mark.parametrize("listed, on_main", [(True, True), (True, False), (True, None), (False, False),
                                             (False, None), (False, "yes")])
def test_the_clock_promotes_no_patch_of_an_older_stream(world, monkeypatch, kind, name, listed, on_main):
    """Whatever the report says of it. listed: whether main gives v2.9.0 up. on_main: whether the
    commit of v2.8.1 is on main's own line, as far as git said it."""
    if listed:
        from_a_branch(world)
    else:       # somebody took the entry of v2.9.0 out, and its release and its tag are gone
        world.node("v2.8.1", checks=NODE)
    world.on_main["v2.8.1"] = on_main
    monkeypatch.setattr(rules.older_stream, "look", lambda *_: ([], []))
    world.write()
    facts = Facts(str(world.facts), None, str(world.repo))
    decision = rules.decide(facts, name, kind, rules.time_of(THURSDAY))
    assert (decision["action"], decision["red"], decision["look"]) == ("nothing", [], {"command": YES})
    (why,) = decision["person"]
    assert re.match(r"v2\.8\.1 (comes|may come) from a branch, and a person looks at it before it is Latest: ", why)
    assert why.endswith(YES) and why in decision["lines"]
    assert rules.decide(facts, "v2.8.1", "dispatch", rules.time_of(THURSDAY))["action"] == "promote"


# --- the first release after one that was taken back --------------------------------------------------
def follows_one_that_was_taken_back(world, *back):
    """Each of ``back`` was Latest, and main blocks it. v2.8.4 is green and has these blocks."""
    for version in back or ["v2.8.3"]:
        world.cluster(version, blocked=True)
        world.promoted_before(version)
    world.cluster("v2.8.4")


@pytest.mark.parametrize("kind, name", [(kind, name and "v2.8.4") for kind, name in CLOCK])
def test_the_clock_does_not_promote_the_first_release_after_one_that_was_taken_back(world, kind, name):
    """v2.8.4 can have been prepared before the block and tagged after it: then it has the block
    and not the repair, and every test is as green as the ones of v2.8.3 were."""
    follows_one_that_was_taken_back(world)
    code, decision, report = world.ask(name, kind=kind)
    command = YES.replace("v2.8.1", "v2.8.4")
    assert (code, decision["red"]) == (NOTHING, [])
    assert decision["look"] == {"command": command, "takenBack": ["v2.8.3"]}
    (why,) = decision["person"]
    assert why == (
        "v2.8.4 follows v2.8.3, which was promoted before and is blocked, and a person looks at it before it is "
        "Latest: no check can tell whether it has the repair. This command is the yes, and then each node of "
        "its stream gets v2.8.4. It makes no red check green: " + command)
    assert "- %s\n" % why in report
    assert "v2.8.3 was promoted before and is blocked: check by hand that v2.8.4 has the repair" in report
    # the status page knows it, and does not take it for a fault
    assert status.reason_kind(why) == ("look", {"version": "v2.8.4"})


def test_the_command_promotes_it_and_makes_no_red_check_green(world):
    follows_one_that_was_taken_back(world)
    code, decision, report = world.ask("v2.8.4", kind="dispatch")
    assert code == PROMOTE and decision["look"] is None, report
    assert "v2.8.3 was promoted before and is blocked: check by hand that v2.8.4 has the repair" in report
    world.results["v2.8.4"]["vm-sync"]["result"] = "failed"
    assert stays(world, "vm-sync", candidate="v2.8.4", kind="dispatch")["look"] is None
    assert stays(world, "vm-sync")["person"] == []


@pytest.mark.parametrize("back", [["v2.8.3"], ["v2.8.2", "v2.8.3"]], ids=["one", "two"])
def test_the_waiting_ends_after_that_one_release(world, back):
    """Also when two were taken back, one after the other: v2.8.4 has the repair of both."""
    follows_one_that_was_taken_back(world, *back)
    decision = world.ask()[1]
    assert decision["look"]["takenBack"] == back
    assert " and ".join(back) + (", which were promoted before and are blocked, "
                                 if len(back) > 1 else ", which was promoted before and is blocked, "
                                 ) in decision["person"][0]
    world.latest("v2.8.4")
    world.promoted_before("v2.8.4")
    world.cluster("v2.8.5")
    code, decision, report = world.ask()
    assert (code, decision["version"], decision["look"]) == (PROMOTE, "v2.8.5", None), report
    assert "promoted before" not in report


def test_a_release_that_was_taken_back_to_the_one_before_it_counts_alone(world):
    # v2.8.2 is good and Latest again. That it has the record of its own promotion says nothing
    world.cluster("v2.8.2")
    world.promoted_before("v2.8.2")
    world.latest("v2.8.2")
    follows_one_that_was_taken_back(world, "v2.8.3")
    assert world.ask()[1]["look"]["takenBack"] == ["v2.8.3"]


def test_one_that_failed_in_between_does_not_end_it(world):
    follows_one_that_was_taken_back(world, "v2.8.2")
    world.releases = [entry for entry in world.releases if entry["tagName"] != "v2.8.4"]
    world.tags.remove("v2.8.4")
    world.graph["clusterPatches"].pop()
    world.cluster("v2.8.3", blocked=True)
    world.block("v2.8.3", fixedBy="v2.8.4")
    world.cluster("v2.8.4")
    assert world.ask()[1]["look"]["takenBack"] == ["v2.8.2"]


def test_a_release_after_one_that_never_was_latest_waits_for_nobody(world):
    world.cluster("v2.8.1", blocked=True)
    world.block("v2.8.1", fixedBy="v2.8.2")
    world.cluster("v2.8.2")
    code, decision, report = world.ask()
    assert (code, decision["look"], decision["person"]) == (PROMOTE, None, []), report
    assert "promoted before" not in report


def test_a_minor_after_one_that_was_taken_back_has_one_yes(world):
    # and the request shows what nobody tested
    world.cluster("v2.8.3", blocked=True)
    world.promoted_before("v2.8.3")
    world.node("v2.9.0", kind="minor", checks=NODE)
    _, decision, report = world.ask()
    assert decision["look"] is None and decision["approval"]["state"] == "due"
    look = "v2.8.3 was promoted before and is blocked: check by hand that v2.9.0 has the repair"
    assert look in report and look in json.dumps(decision["approval"]["request"])


def test_the_click_is_enough_for_a_minor_with_the_number_of_a_patch(world):
    # the first one of its stream is a minor for the nodes, whatever its `kind` says
    world.cluster("v2.8.3", blocked=True)
    world.promoted_before("v2.8.3")
    world.node("v2.9.1", checks=NODE)
    decision = world.ask()[1]
    assert decision["look"] is None and decision["approval"]["state"] == "due"


def test_a_patch_from_a_branch_says_both_reasons(world):
    from_a_branch(world)
    world.cluster("v2.8.2", blocked=True)
    world.promoted_before("v2.8.2")
    world.block("v2.8.1", takenOverBy="v2.8.3")
    world.node("v2.8.3", checks=NODE)
    world.branches["v2.8.3"] = world.branches.pop("v2.8.1")
    decision = world.ask()[1]
    assert decision["red"] == [] and list(decision["look"]) == ["command"]
    assert decision["person"][0].startswith("v2.8.3 comes from a branch, ")
    assert ". v2.8.3 follows v2.8.2, which was promoted before and is blocked, and a person" in decision["person"][0]


def test_what_is_missing_comes_before_the_look_at_the_repair(world):
    follows_one_that_was_taken_back(world)
    world.results["v2.8.4"].popitem()
    decision = stays(world)
    assert decision["look"] is None and decision["person"] == []
    (line,) = [line for line in decision["lines"] if "a person looks at it" in line]
    assert line.endswith(". The command for that comes when no result is missing")
    world.passed("v2.8.4", "vm-sync"), world.passed("v2.8.4", "kind-e2e")
    world.lab.clear()
    assert "the promotion of the next Thursday takes" not in stays(world, "is waiting for a lab")["red"][0]


def test_what_the_yes_means_is_said(world):
    from_a_branch(world)
    why, *points = world.ask()[1]["person"]
    assert "it is a patch of the stream before v2.9.0, which was given up" in why
    assert "This command is the yes, and then each node of its stream gets v2.8.1. It makes no red check green" in why
    assert points == ["v2.8.1, to look at: `fix: the bug` (aaaaaaaaaaaa) is picked from main, no class known"]
    report = world.ask()[2]
    assert "- %s\n" % points[0] in report and "- %s\n" % why in report
    # the status page knows both, and does not take them for a fault
    assert [status.reason_kind(reason) for reason in (why, *points)] == [("look", {"version": "v2.8.1"})] * 2


def test_a_release_from_a_branch_waits_for_the_command_and_for_no_merge(world):
    world.node("v2.8.1", checks=NODE)
    world.on_main["v2.8.1"] = False
    (why,) = world.ask()[1]["person"]
    assert "the commit of its tag is not on main's own line, and a merge of its branch does not change that" in why
    assert "Thursday" not in why and why.endswith(YES)
    assert "`givenUp`" in why
    says_where_to_look(why, "Giving up a minor")


def merge_the_branch(repo):
    """As a pull request of the release branch into main. Its merge."""
    repo.git("checkout", "-q", "main")
    repo.git("merge", "-q", "--no-ff", "-s", "ours", "-m", "Merge pull request #1 from " + repo.branch, repo.branch)
    repo.push("main")
    return repo.head()


def tag_main(repo, commit):
    repo.git("tag", "-f", repo.patch, commit)
    repo.push(repo.patch)


def no_origin(repo):
    repo.origin.rename(repo.origin.with_name("gone.git"))


def cut_short(repo):
    """`origin` lost what is older than the tip of main: the checkout stays shallow."""
    merge_the_branch(repo)
    whole = repo.origin.with_name("whole.git")
    repo.origin.rename(whole)
    subprocess.run(["git", "clone", "-q", "--bare", "--depth=1", "file://%s" % whole, str(repo.origin)], check=True)


NOT_ON_MAIN, NOBODY_KNOWS = "v2.8.1 comes from a branch, ", "v2.8.1 may come from a branch, "


@pytest.mark.parametrize("then, why", [
    (lambda repo: None, NOT_ON_MAIN),
    (merge_the_branch, NOT_ON_MAIN),
    (lambda repo: tag_main(repo, repo.fix), None),
    (lambda repo: tag_main(repo, merge_the_branch(repo)), None),        # how a release pull request is tagged
    (no_origin, NOBODY_KNOWS), (cut_short, NOBODY_KNOWS)],
    ids=["branch", "merged", "main", "merge", "no-origin", "shallow"])
def test_git_says_whether_the_tag_is_on_the_line_of_main(world, tmp_path, then, why):
    """The real promote-facts.sh and the real git, and main's list does not have the given-up minor."""
    (tmp_path / "git").mkdir()
    repo = Repository(tmp_path / "git", "v2.8.0", "v2.8.1")
    repo.start().pick(repo.fix).release()
    tree = repo.as_the_runner_has_it(tmp_path / "runner", "main")
    then(repo)
    world.node("v2.8.1", checks=NODE)
    world.commits["v2.8.1"] = repo.git("rev-parse", "v2.8.1^{commit}")
    out = tmp_path / "fetched"
    proc, _ = GitHub(world).script("promote-facts.sh", out, cwd=tree, REAL_GIT=shutil.which("git"))
    assert proc.returncode == (why == NOBODY_KNOWS), proc.stderr
    world.facts = out
    code, decision, _ = world.ask(write=False)
    assert code == (NOTHING if why else PROMOTE)
    assert [text.startswith(why) for text in decision["person"]] == [True] * bool(why)


def test_a_main_that_was_fetched_before_says_nothing(world, tmp_path):
    (tmp_path / "git").mkdir()
    repo = Repository(tmp_path / "git", "v2.8.0", "v2.8.1")
    tag_main(repo, repo.fix)
    no_origin(repo)
    assert repo.git("rev-parse", "origin/main") == repo.fix
    world.node("v2.8.1", checks=NODE)
    world.commits["v2.8.1"] = repo.fix
    proc, _ = GitHub(world).script("promote-facts.sh", tmp_path / "fetched", cwd=repo.path,
                                   REAL_GIT=shutil.which("git"))
    assert proc.returncode == 1 and not (tmp_path / "fetched" / "v2.8.1" / "on-main.json").exists()


def test_an_empty_line_of_main_says_nothing(world):
    world.node("v2.8.1", checks=NODE)
    github, out = GitHub(world), world.path / "fetched"
    github.api["line of main"] = ""
    assert github.script("promote-facts.sh", out)[0].returncode == 1
    assert not (out / "v2.8.1" / "on-main.json").exists()


@pytest.mark.parametrize("complete", [True, False])
def test_a_person_can_look_on_the_first_day(world, complete):
    from_a_branch(world)
    next(entry for entry in world.releases if entry["tagName"] == "v2.8.1")["publishedAt"] = "2026-12-31T01:00:00Z"
    if not complete:        # a check did not end yet
        world.results["v2.8.1"].popitem()
    code, decision, report = world.ask()
    assert code == NOTHING and decision["look"] and "less than 24 hours ago" in report


def test_what_is_red_or_missing_comes_before_the_look(world):
    from_a_branch(world)
    world.results["v2.8.1"].popitem()
    decision = stays(world)
    assert decision["look"] is None and decision["person"] == []
    # that a person is needed then is said already, once, and without the command
    (line,) = [line for line in decision["lines"] if "a person looks at it" in line]
    assert line.endswith(". The command for that comes when no result is missing") and YES not in line
    next(iter(world.results["v2.8.1"].values()))["result"] = "failed"       # and not of a release that is red
    assert not [line for line in stays(world)["lines"] if "a person looks at it" in line]


def test_no_later_thursday_takes_it_either(world):
    from_a_branch(world)
    world.lab.clear()
    assert "the first run of the promotion on a Thursday" not in stays(world, "is waiting for a lab")["red"][0]


@pytest.mark.parametrize("how", ["a record", "no prerelease"])
def test_who_gave_a_release_up_that_was_latest_is_told(world, how):
    from_a_branch(world)
    if how == "a record":
        world.promoted_before("v2.9.0")
    else:
        next(entry for entry in world.releases if entry["tagName"] == "v2.9.0")["isPrerelease"] = False
    (reason,) = stays(world)["red"]
    assert "v2.9.0 was given up with `wasLatest: false`, and it was Latest before" in reason
    assert "on main, put its entry back into `releases`, with `blocked: true`. It moves to `givenUp` in " \
        "the pull request of the next minor" in reason
    world.graph["givenUp"][0].update(wasLatest=True, replacedBy="v2.10.0")
    assert not any("wasLatest" in reason for reason in world.ask()[1]["red"])


def test_the_latest_release_is_not_given_up(world):
    world.node("v2.9.0", kind="minor", prerelease=False)
    world.latest("v2.9.0")
    world.give_up("v2.9.0")
    stays(world, "v2.9.0 was given up, and it is the Latest release: clusters take it now")


def test_a_given_up_patch_still_stops_an_older_candidate(world):
    world.cluster("v2.8.1")
    world.node("v2.8.2", checks=NODE)
    world.give_up("v2.8.2")
    stays(world, "v2.8.2 is published, is newer than v2.8.1, and never becomes Latest")


def test_a_graph_that_offers_a_given_up_release_is_not_promoted(world):
    world.node("v2.9.0", kind="minor", checks=NODE)
    world.node("v2.10.0", kind="minor", checks=NODE)      # its graph has v2.9.0 as a good one
    world.give_up("v2.9.0")
    stays(world, "v2.10.0 was built before v2.9.0 was given up: its graph offers it to the nodes")


def test_a_given_up_release_is_no_question_after_its_replacement(world):
    world.node("v2.9.0", kind="minor", checks=NODE)
    world.give_up("v2.9.0")
    world.node("v2.10.0", kind="minor", checks=NODE, prerelease=False)
    world.latest("v2.10.0")
    code, _, report = world.ask()
    assert code == NOTHING and "v2.9.0" not in report


def test_git_is_asked_for_a_patch_of_the_older_stream(world, tmp_path):
    """The real promote-facts.sh and the real git."""
    from_a_branch(world)
    del world.branches["v2.8.1"]
    (tmp_path / "git").mkdir()
    repo = Repository(tmp_path / "git", "v2.8.0", "v2.8.1")
    repo.start().pick(repo.fix).release()
    tree = repo.as_the_runner_has_it(tmp_path / "runner", "main")
    github, out = GitHub(world), tmp_path / "fetched"
    proc, _ = github.script("promote-facts.sh", out, cwd=tree, REAL_GIT=shutil.which("git"),
                            BRANCH_FACTS_REPO=str(tree))
    assert proc.returncode == 0, proc.stderr
    found = json.loads((out / "v2.8.1" / "branch.json").read_text())
    assert [row["subject"] for row in found["own"]] == ["fix: the bug", "release: v2.8.1"]
    assert not (out / "v2.9.0" / "branch.json").exists()
    world.facts = out
    assert world.ask(write=False)[0] == NOTHING
    assert world.ask("v2.8.1", kind="dispatch", write=False)[0] == PROMOTE


def test_a_list_that_cannot_be_read_promotes_nothing(world):
    world.cluster("v2.8.1")
    world.graph["givenUp"] = [{"version": "v2.9.0"}]
    assert "could not check: releases.yaml: v2.9.0 in `givenUp` has no `date`" in stays(world)["red"][0]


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


def test_a_draft_with_the_same_tag_does_not_hide_the_release(world):
    # only a token that may write sees it: the plan and the promotion must agree
    world.cluster("v2.8.1")
    world.releases.insert(0, dict(world.releases[0], isDraft=True, isPrerelease=False))
    assert world.ask("v2.8.1", kind="dispatch")[0] == PROMOTE
    assert world.ask()[0] == PROMOTE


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


def test_a_prerelease_that_was_overtaken_is_named(world):
    world.cluster("v2.7.9")
    assert "v2.7.9 is a prerelease older than the Latest release" in world.ask()[2]
    world.block("v2.7.9")
    assert "v2.7.9" not in world.ask()[2]


def test_a_tag_with_no_published_release_is_named(world):
    world.tags.append("v2.8.1")
    code, _, report = world.ask()
    assert code == NOTHING
    assert "v2.8.1 is tagged and has no published release" in report


# --- the 24 hours after the publication -------------------------------------------
@pytest.mark.parametrize("kind, published, now, code", [
    ("schedule", "2026-12-30T07:37:01Z", THURSDAY, NOTHING),
    ("schedule", "2026-12-30T07:37:00Z", THURSDAY, PROMOTE),
    ("schedule", "2026-12-30T07:37:01Z", "2026-12-31T08:37:00+01:00", NOTHING),     # the same moment
    ("schedule", "2026-12-31T08:00:00Z", THURSDAY, NOTHING),        # before its publication
    ("dry-run", "2026-12-30T07:37:01Z", THURSDAY, NOTHING),
    ("dry-run", "2026-12-30T07:37:00Z", THURSDAY, PROMOTE),
    ("dispatch", "2026-12-31T07:36:00Z", THURSDAY, PROMOTE),
])
@pytest.mark.parametrize("checks", [CLUSTER, ("kind-e2e",)])
def test_only_a_dispatch_does_not_wait_a_day(world, kind, published, now, code, checks):
    world.cluster("v2.8.1", checks=checks, publishedAt=published)
    if code == PROMOTE and checks != CLUSTER:
        code = STAY
    found, _, report = world.ask("v2.8.1", kind=kind, now=now)
    assert found == code
    if code == NOTHING:
        # nobody has to act, and that goes for the tests that did not end yet
        assert "from %s UTC on" % (
            "2027-01-01 08:00" if "08:00" in published else "2026-12-31 07:37") in report
        assert "dry_run=false" in report
        assert ("waiting for a lab" in report) is (checks != CLUSTER)


@pytest.mark.parametrize("change, why", [
    (lambda world: world.passed("v2.8.1", "vm-sync", result="failed"), "vm-sync"),
    (lambda world: world.cluster("v2.8.2"), "v2.8.1 and v2.8.2 are both candidates"),
    (lambda world: world.promoted_before("v2.8.1"), "was promoted before"),
    (lambda world: world.block("v2.7.8"), "before v2.7.8 was blocked"),
    (lambda world: world.releases[0].update(isPrerelease=False), "neither"),
    (lambda world: world.assets["v2.8.1"].pop("k4all-bridge.sh"), "no asset"),
])
def test_what_a_person_must_do_is_red_within_the_24_hours_too(world, change, why):
    world.cluster("v2.8.1", checks=["kind-e2e", "vm-sync"], publishedAt="2026-12-30T20:00:00Z")
    change(world)
    stays(world, why)


# --- only on Thursday ----------------------------------------------------------------
@pytest.mark.parametrize("now, code", [
    ("2026-12-30T23:59:59Z", STAY), ("2026-12-31T00:00:00Z", PROMOTE),
    ("2026-12-31T23:59:59Z", PROMOTE), ("2027-01-01T00:00:00Z", STAY),
    ("2027-01-01T00:30:00+01:00", PROMOTE),     # still Thursday in UTC
    ("2027-01-02T02:00:00Z", STAY)])            # Saturday, just before the window
def test_a_schedule_that_runs_on_another_day_promotes_nothing(world, now, code):
    # "Re-run" on Friday evening keeps the event of Thursday
    world.cluster("v2.8.1", publishedAt="2026-12-20T10:00:00Z")
    assert world.ask(now=now)[0] == world.ask("v2.8.1", now=now)[0] == code
    if code == STAY:
        (reason,) = stays(world, "not on a Thursday", now=now)["red"]
        assert "start the promotion by hand, or wait" in reason
        assert "gh workflow run promotion.yaml -f version=v2.8.1 -f dry_run=false" in reason
    for kind in ("dispatch", "dry-run"):
        assert world.ask("v2.8.1", kind=kind, now=now)[0] == PROMOTE


FRIDAY = "2027-01-01T12:40:00Z"


def test_the_day_is_no_reason_when_nothing_green_waits(world):
    assert world.ask(now=FRIDAY)[0] == NOTHING
    world.cluster("v2.8.1", publishedAt="2027-01-01T10:00:00Z")
    assert world.ask(now=FRIDAY)[0] == NOTHING
    world.releases[0]["publishedAt"] = "2026-12-20T10:00:00Z"
    world.passed("v2.8.1", "vm-sync", result="failed")
    (reason,) = stays(world, "vm-sync", now=FRIDAY)["red"]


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
BY_HAND = "a minor waits for the maintainer: "


@pytest.mark.parametrize("checks", [NODE, (), ("kind-e2e",)])
@pytest.mark.parametrize("tag, kind", [
    ("v2.9.0", "minor"), ("v2.9.0", "patch"), ("v2.8.1", "minor")])     # one of the two is enough
def test_the_schedule_never_promotes_a_minor_and_is_not_red(world, tag, kind, checks):
    world.node(tag, kind=kind, checks=checks)
    for now in (THURSDAY, "2026-12-29T11:00:00Z", FRIDAY):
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
    world.lab.clear()
    stays(world, "waiting for a lab", candidate="v2.9.0", kind="dispatch")


# --- a release that was promoted before ---------------------------------------------
@pytest.mark.parametrize("name", [RECORD, BY_A_PERSON])
def test_what_was_taken_back_is_not_promoted_by_the_schedule(world, name):
    # a human made it a prerelease again, and did not block it
    world.cluster("v2.8.1")
    world.promoted_before("v2.8.1", name=name)
    for candidate, kind in (("", "schedule"), ("v2.8.1", "schedule"), ("", "dry-run")):
        (reason,) = stays(world, "was promoted before", candidate=candidate, kind=kind)["red"]
        assert "a human decides" in reason
        assert "blocked: true" in reason and "releases.yaml" in reason
        assert "gh workflow run promotion.yaml -f version=v2.8.1 -f dry_run=false" in reason
        # that dispatch refuses a release without results; a person can go on
        assert "or by hand" in reason
        says_where_to_look(reason, "Cutting a cluster patch")


def test_a_record_whose_upload_did_not_end_counts(world):
    world.cluster("v2.8.1")
    world.write()
    assets = world.listed("v2.8.1") + [
        {"name": RECORD, "state": "starter", "digest": None, "created_at": THURSDAY}]
    (world.facts / "v2.8.1" / "release.json").write_text(json.dumps({"assets": assets}))
    stays(world, "was promoted before", write=False)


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
        assert code == PROMOTE
        assert "was promoted before" in report
        # the record is not something to test
        assert decision["assets"] == world.assets["v2.8.1"]
    world.passed("v2.8.1", "vm-sync", result="failed")
    stays(world, "vm-sync", candidate="v2.8.1", kind="dispatch")


def test_once_blocked_the_track_is_green_again(world):
    world.cluster("v2.8.1", blocked=True)
    world.promoted_before("v2.8.1")
    assert world.ask()[0] == NOTHING


def test_a_check_that_ran_after_the_record_may_list_it(world):
    world.cluster("v2.8.1")
    world.promoted_before("v2.8.1")
    world.passed("v2.8.1", "vm-sync", assets=dict(
        world.assets["v2.8.1"], **{RECORD: sha("f"), BY_A_PERSON: sha("f")}))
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


# --- the Latest release is still what was promoted -----------------------------------
def another_graph(world):
    """Somebody replaced the graph of v2.8.0. Nodes download the new one."""
    world.graphs["v2.8.0"] += "\n"
    world.assets["v2.8.0"][GRAPH] = digest_of(world.graphs["v2.8.0"])


def other_latest(world):
    """v2.8.0 was promoted, and has another graph than the one that was tested."""
    world.promoted_before("v2.8.0")
    another_graph(world)


def test_a_promotion_that_went_wrong_stays_red_when_nothing_waits(world):
    # the next Thursday must not close the issue as if somebody had repaired it
    world.promoted_before("v2.8.0")
    assert world.ask()[0] == NOTHING
    other_latest(world)
    for candidate, kind in (("", "schedule"), ("v2.8.0", "dispatch"), ("", "dry-run")):
        (reason,) = stays(world, "v2.8.0", candidate=candidate, kind=kind)["red"]
        assert GRAPH in reason and RECORD in reason
        assert "docs/releasing.md" in reason


OTHER_GRAPH = "nodes do not download the upgrade graph of the Latest release v2.8.0"


@pytest.mark.parametrize("candidate, kind", [("", "schedule"), ("v2.8.0", "dispatch"), ("", "dry-run")])
@pytest.mark.parametrize("found", ["v2.7.8", "something else"])
def test_nodes_download_the_graph_of_the_latest_release(world, found, candidate, kind):
    # a release that a person promoted has no record, and nodes read its graph all the same
    assert world.ask(candidate, kind=kind)[0] == NOTHING
    world.downloaded = world.graphs.get(found, found)
    (reason,) = stays(world, OTHER_GRAPH, candidate=candidate, kind=kind)["red"]
    assert "sha256sum must print " + world.assets["v2.8.0"][GRAPH].removeprefix("sha256:") in reason
    says_where_to_look(reason, "Taking a release back")
    world.promoted_before("v2.8.0")
    assert stays(world, OTHER_GRAPH, candidate=candidate, kind=kind)["red"] == [reason]


def test_a_latest_release_without_a_graph_to_compare_is_red(world):
    digest = world.assets["v2.8.0"].pop(GRAPH)
    (reason,) = stays(world, "the Latest release v2.8.0 has no upgrade-graph.json")["red"]
    # also when nobody could download it: that is what nodes see then
    world.downloaded = ""
    assert stays(world, "the Latest release v2.8.0 has no")["red"] == [reason]
    for broken in (None, "", "md5:x"):
        world.assets["v2.8.0"][GRAPH] = broken
        (reason,) = stays(world, "upgrade-graph.json is not uploaded, or has no sha256")["red"]
        assert reason.startswith("could not check: ")
    world.assets["v2.8.0"][GRAPH], world.downloaded = digest, None
    assert world.ask()[0] == NOTHING


def unseen(world):
    return json.loads((world.path / "verdict.json").read_text()).get("unseen")


def test_a_graph_that_nobody_could_see_is_neither_red_nor_green(world):
    assert world.ask()[0] == NOTHING and unseen(world) is None
    world.downloaded = ""
    code, decision, report = world.ask()
    assert code == NOTHING and decision["red"] == []
    (why,) = unseen(world)
    assert why == decision["unseen"][0] and "nobody could see which upgrade graph nodes download" in why
    assert "an open issue stays as it is" in report
    # another reason is red without it, and the run says both
    world.cluster("v2.8.1", checks=[])
    decision = stays(world, "no result of the check vm-sync")
    assert decision["unseen"] == [why] and not any("nobody could see" in reason for reason in decision["red"])


@pytest.mark.parametrize("downloaded", ["", "something else"])
def test_what_nodes_download_now_does_not_hold_a_candidate_that_is_promoted(world, downloaded):
    # with it they get the next graph. The decision is the same, byte for byte
    world.cluster("v2.8.1")
    said = [world.ask(), (world.path / "decision.json").read_bytes(), (world.path / "verdict.json").read_bytes()]
    world.downloaded = downloaded
    assert [world.ask(), (world.path / "decision.json").read_bytes(),
            (world.path / "verdict.json").read_bytes()] == said and said[0][0] == PROMOTE
    # one that stays does not hide it
    world.results.clear()
    assert any(OTHER_GRAPH in reason for reason in world.ask()[1]["red"]) is bool(downloaded)


def two_candidates(world):
    world.cluster("v2.8.1")
    world.cluster("v2.8.2")


def taken_back(world):
    world.cluster("v2.8.1")
    world.promoted_before("v2.8.1")


@pytest.mark.parametrize("make", [
    lambda world: world.cluster("v2.8.1", checks=["kind-e2e", "vm-sync"]),
    lambda world: world.cluster("v2.8.1", prerelease=False),
    lambda world: world.cluster("v2.8.1", assets={"k4all-bridge.sh": sha("c")}),
    lambda world: world.publish("v2.8.1"),      # main does not list it
    two_candidates, taken_back])
def test_another_red_reason_does_not_hide_it(world, make):
    # the text of the issue is replaced, and nodes still read the wrong files
    make(world)
    others = stays(world)["red"]
    other_latest(world)
    red = stays(world, "the Latest release v2.8.0 does not have the assets")["red"]
    assert red[:-1] == others and "v2.8.0" in red[-1]


def test_a_fact_of_the_candidate_that_is_missing_does_not_hide_it(world):
    world.cluster("v2.8.1")
    other_latest(world)
    world.write()
    (world.facts / "v2.8.1" / "results").rename(world.facts / "elsewhere")
    red = stays(world, "the results of v2.8.1", write=False)["red"]
    assert len(red) == 2 and "the Latest release v2.8.0 does not have" in red[1]


def test_a_green_candidate_replaces_it(world):
    other_latest(world)
    world.cluster("v2.8.1")
    assert world.ask()[0] == PROMOTE


@pytest.mark.parametrize("make", [
    lambda world: world.node("v2.9.0", kind="minor", checks=NODE),
    lambda world: world.cluster("v2.8.1", publishedAt="2026-12-30T20:00:00Z"),
    lambda world: world.cluster("v2.8.1", blocked=True)])
def test_that_is_red_too_while_something_waits_that_needs_nobody(world, make):
    make(world)
    assert world.ask()[0] == NOTHING
    other_latest(world)
    stays(world, GRAPH)


def test_the_newest_record_is_the_one_that_counts(world):
    # promoted by a person, who left a record without a sha256
    world.promoted_before("v2.8.0", name=BY_A_PERSON, day="2026-12-20")
    # promoted, taken back, built and tested again, and promoted by a dispatch
    world.promoted_before("v2.8.0", assets=dict(ASSETS, **{GRAPH: sha("0")}))
    stays(world, GRAPH)
    world.promoted_before("v2.8.0", name="promotion-2026-12-28T100000Z.json", day="2026-12-28")
    assert world.ask()[0] == NOTHING
    # a person's record has no sha256: there is nothing to compare
    another_graph(world)
    stays(world, GRAPH)
    world.records["v2.8.0"][BY_A_PERSON] = ("2026-12-29T10:00:00Z", {"version": "v2.8.0"})
    assert world.ask()[0] == NOTHING


@pytest.mark.parametrize("text", ["by hand", "[]", "", '{"assets": 1}', None])
def test_only_the_name_of_a_persons_record_counts(world, text):
    world.promoted_before("v2.8.0", name=BY_A_PERSON)
    world.write()
    record = world.facts / "v2.8.0" / "records" / BY_A_PERSON
    record.unlink()
    if text is not None:
        record.write_text(text)
    assert world.ask(write=False)[0] == NOTHING


@pytest.mark.parametrize("break_it", [
    lambda facts: (facts / "release.json").unlink(),
    lambda facts: shutil.rmtree(facts / "records"),
    lambda facts: (facts / "records" / RECORD).write_text("[]"),
    lambda facts: (facts / "records" / RECORD).write_text("{}"),
    lambda facts: (facts / "records" / RECORD).write_text('{"assets": 1}')])
def test_a_record_that_cannot_be_read_is_red(world, break_it):
    world.promoted_before("v2.8.0")
    world.write()
    break_it(world.facts / "v2.8.0")
    stays(world, "could not check", write=False)


# --- facts that are missing --------------------------------------------------------
@pytest.mark.parametrize("name", ["releases.json", "tags.json", "v2.8.1/release.json",
                                  "v2.8.0/release.json"])
def test_a_missing_fact_is_never_nothing_to_promote(world, name):
    world.cluster("v2.8.1")
    world.write()
    (world.facts / name).unlink()
    assert len(stays(world, "could not check", write=False)["red"]) == 1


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
TESTED = dict(ASSETS, **{GRAPH: digest_of("graph")})
GO_BACK = ("gh release edit v2.8.0 --latest", "gh release edit v2.8.1 --prerelease,",
           "`blocked: true` for v2.8.1 in releases.yaml on main")


def test_the_way_back_from_a_minor_names_the_next_one():
    way = promoted_command.go_back({"latest": "v2.8.3", "version": "v2.9.0"})
    assert "gh release edit v2.9.0 --prerelease, then set `blocked: true` for v2.9.0 in releases.yaml " \
        "on main, make the next release the next minor, v2.10.0, and in its pull request move" in way


def says_how_to_go_back(red):
    """In that order: with the mark first, GitHub chooses the next Latest."""
    places = [" ".join(red).find(part) for part in GO_BACK]
    assert places == sorted(places) and (min(places) >= 0 or max(places) < 0), red
    return places[0] >= 0


def promoted(tmp_path, *args, latest=None, graph=b"graph", assets=None, record=True):
    """The process, and its red reasons. ``latest`` None: a file that is not there."""
    (tmp_path / "decision.json").write_text(json.dumps(
        {"action": "promote", "version": "v2.8.1", "latest": "v2.8.0", "assets": TESTED,
         "latestGraph": digest_of("old"), "red": [], "lines": []}))
    if latest is not None:
        (tmp_path / "latest.json").write_text(json.dumps(dict(
            {"tag_name": "v2.8.1", "draft": False, "prerelease": False,
             "assets": [{"name": name, "state": "uploaded", "digest": digest, "created_at": "x"}
                        for name, digest in dict(TESTED, **(assets or {}),
                                                 **{RECORD: sha("f")} if record else {}).items()]},
            **latest)))
    if graph is not None:
        (tmp_path / "graph.json").write_bytes(graph)
    proc = run("promoted", "--decision", tmp_path / "decision.json",
               "--verdict", tmp_path / "verdict.json",
               *(args or ("--latest", tmp_path / "latest.json",
                          "--graph", tmp_path / "graph.json")))
    assert "Traceback" not in proc.stderr, proc.stderr
    said = json.loads((tmp_path / "verdict.json").read_text())
    assert said["track"] == "promotion"
    return proc, said["red"]


def test_the_promotion_is_done_when_latest_is_what_was_tested(tmp_path):
    proc, red = promoted(tmp_path, latest={})
    assert proc.returncode == 0 and red == []
    assert "v2.8.1 is the Latest release" in proc.stdout


@pytest.mark.parametrize("wrong, why", [
    ({"latest": {"assets": []}}, "k4all-release.yaml"),
    ({"latest": {}, "assets": {GRAPH: sha("b")}}, GRAPH),
    ({"latest": {}, "graph": b"another"}, "nodes"),
])
def test_a_latest_that_was_not_tested_says_how_to_go_back(tmp_path, wrong, why):
    proc, red = promoted(tmp_path, **wrong)
    assert proc.returncode == 1
    assert any(why in reason for reason in red) and says_how_to_go_back(red)


@pytest.mark.parametrize("wrong, why", [
    ({}, "could not be read"),                                          # no answer of the API
    ({"latest": {"assets": None}}, "could not check"),
    ({"latest": {"tag_name": "v2.8.0"}, "graph": b"old"}, "still v2.8.0"),
    ({"latest": {"tag_name": "v2.8.0"}}, "still v2.8.0"),               # one address is late
    ({"latest": {"tag_name": "v2.8.9"}, "graph": b"new"}, "is v2.8.9"),
    ({"latest": {"prerelease": True}}, "prerelease"),
    ({"latest": {}, "graph": b"old"}, "still get the upgrade graph of v2.8.0"),
    ({"latest": {}, "graph": b""}, "could not be read"),
    ({"latest": {}, "graph": None}, "could not be read"),
    ({"latest": {}, "record": False}, "no record"),
])
def test_what_is_only_late_or_unknown_is_red_and_no_reason_to_go_back(tmp_path, wrong, why):
    # a good release would be taken back, and blocked
    proc, red = promoted(tmp_path, **wrong)
    assert proc.returncode == 1
    assert any(why in reason for reason in red), red
    assert not says_how_to_go_back(red)


def test_a_change_that_did_not_happen_says_how_to_do_it_again(tmp_path):
    _, red = promoted(tmp_path, latest={"tag_name": "v2.8.0"}, graph=b"old")
    assert "gh release edit v2.8.1 --prerelease=false --latest" in " ".join(red)


def test_before_the_change_there_is_a_red_verdict_already(tmp_path):
    # for a run that ends in the middle: nodes may read v2.8.1, and nobody looked
    proc, red = promoted(tmp_path, "--began", graph=None)
    assert proc.returncode == 0
    (reason,) = red
    assert "v2.8.1" in reason and "began" in reason and "releases/latest" in reason
    assert says_how_to_go_back(red)


# --- the scripts ------------------------------------------------------------------
# gh, git, curl and date on a small GitHub: $GH_WORLD is {path or command:
# answer}. None is an error; of a list, each call gets the next one.
FAKE = r"""#!/usr/bin/env python3
import fnmatch, json, os, sys
name, args = os.path.basename(sys.argv[0]), sys.argv[1:]
with open(os.environ["GH_LOG"], "a") as fh:
    fh.write(json.dumps([name] + args) + "\n")
with open(os.environ["GH_WORLD"]) as fh:
    world = json.load(fh)
def save():
    with open(os.environ["GH_WORLD"], "w") as fh:
        json.dump(world, fh)
def answer(key):
    found = world.get(key)
    if key in ("graph", "repos/gpillon/k4all/releases/latest") and isinstance(found, list):
        found = found.pop(0) if len(found) > 1 else found[0]
        save()
    if found is None:
        sys.exit("HTTP 502: " + key)
    if found == "404":
        sys.exit("gh: Not Found (HTTP 404)")
    return found
def option(name):
    return args[args.index(name) + 1]
if name == "date":
    assert args == ["-u", "+%FT%TZ"], args
    print(os.environ["NOW"])
elif name == "git" and args[0] == "ls-remote":
    sys.stdout.write(answer("tags"))
elif name == "git" and "REAL_GIT" in os.environ:
    os.execv(os.environ["REAL_GIT"], ["git"] + args)
elif name == "git" and args[0] == "-C":        # branch-facts.py --fragments
    print({"show": '{"clusterPatches": []}', "rev-parse": "false"}.get(args[2], ""))
elif name == "git" and args[0] != "fetch":
    print({"rev-parse": lambda: "false", "rev-list": lambda: answer("line of main")}[args[0]]())
elif name == "git":
    pass
elif name == "curl":
    # of the Latest release, and of what a promotion made of it
    assert args[-1] == "https://github.com/gpillon/k4all/releases/latest/download/upgrade-graph.json"
    with open(args[args.index("-o") + 1], "w") as fh:
        fh.write(answer("graph" if world.get("edited") else "nodes graph"))
elif args[:2] == ["release", "list"]:
    print(json.dumps(answer("releases")))
elif args[:2] == ["release", "download"]:
    files = answer("download " + args[2])
    names = fnmatch.filter(files, option("--pattern"))
    if not names:
        sys.exit("no assets match the file pattern")
    if "--output" in args:
        assert option("--output") == "-"
        sys.stdout.write(files[names[0]])
    else:
        for file in names:
            os.makedirs(option("--dir"), exist_ok=True)
            with open(os.path.join(option("--dir"), file), "w") as fh:
                fh.write(files[file])
elif args[:2] == ["release", "upload"]:
    answer("upload")
    assert args[4:] == ["--repo", "gpillon/k4all"]
    file, tag = os.path.basename(args[3]), "repos/gpillon/k4all/releases/tags/" + args[2]
    if any(asset["name"] == file for asset in world[tag]["assets"]):
        sys.exit("asset under the same name already exists: [%s]" % file)
    with open(args[3]) as fh:
        world["records"].append(json.load(fh))
    for release in (world[tag], world["after"]):
        release["assets"].append({"name": file, "state": "uploaded", "created_at":
                                  os.environ["NOW"], "digest": "sha256:" + "f" * 64})
    save()
elif args[:2] == ["release", "view"]:
    assert args[3:] == ["--repo", "gpillon/k4all", "--json", "body", "--jq", ".body"], args
    print(answer("body " + args[2]))
elif args[:2] == ["release", "edit"]:
    with open(option("--notes-file"), newline="") as fh:
        world["notes"] = fh.read()
    if os.path.exists(os.environ.get("VERDICT_FILE", "")):
        with open(os.environ["VERDICT_FILE"]) as fh:
            world["said before the edit"] = json.load(fh)["red"]
    if world["edit"] is not None:
        world["edited"] = True
        seen = world.get("seen after") or [world["after"]]
        seen[-1] = world["after"]
        world["repos/gpillon/k4all/releases/latest"] = seen
    save()
    if world["edit"] != "":
        sys.exit("HTTP 502: edit")
elif args[:2] == ["issue", "list"]:
    print(json.dumps(answer("issues")))
elif args[0] == "issue":
    if "--body-file" in args:
        with open(option("--body-file")) as fh:
            world["bodies"].append(fh.read())
    save()
elif args[:3] == ["workflow", "run", "lab.yaml"]:
    answer("start")
    assert args[3:] == ["--repo", "gpillon/k4all", "--ref", "main", "--json"], args
    world["started"].append(json.load(sys.stdin))
    save()
elif args[:2] == ["run", "cancel"]:
    assert args[3:] == ["--repo", "gpillon/k4all"], args
    answer("cancel")
elif args[:2] == ["run", "download"]:
    root = option("--dir")
    found = answer("artifacts") if "--name" not in args else answer(
        {"check-result-lab": "lab.json ", "check-result-restore": "restore.json ",
         "release-request": "request.json "}[option("--name")] + args[2])
    for path, text in found.items():
        path = os.path.join(root, path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(text)
elif args[0] == "api":
    import subprocess
    args = [arg for arg in args[1:] if arg != "--paginate"]
    if args[0] == "-H":
        assert args[1] == "Accept: application/vnd.github.raw+json"
        sys.stdout.write(answer(args[2]))
        sys.exit()
    doc = json.dumps(answer(args[0]))
    if "--jq" in args:
        doc = subprocess.run(["jq", "-r", option("--jq")], input=doc, text=True,
                             check=True, stdout=subprocess.PIPE).stdout
    sys.stdout.write(doc)
else:
    sys.exit("unknown: %r" % args)
"""
API = "repos/gpillon/k4all/"
ENVIRONMENTS = API + "environments/release-approval"
OLDER_STREAM = API + "contents/bootc/upgrade/release_planner/older_stream.py?ref=%s"
REQUESTS = API + "actions/artifacts?name=release-request&per_page=100"
LAB_RUNS = API + "actions/workflows/lab.yaml/runs?created=%%3E%%3D%s&per_page=100"
RESTORE_RUNS = API + "actions/workflows/restore-test.yaml/runs?branch=main&created=%%3E%%3D%s&per_page=100"


class GitHub:
    """The world of World behind fake commands."""

    def __init__(self, world):
        self.path, self.repo = world.path, world.repo
        world.write()
        api = {"releases": world.releases, "edit": "", "upload": "", "records": [],
               "issues": [], "bodies": [], "cancel": "", "nodes graph": world.nodes_graph(),
               "tags": "".join("%040d\trefs/tags/%s\n" % (1, tag) for tag in world.tags)}
        for number, tag in enumerate(world.tags, 100):
            names = ["check-result-" + check for check in world.results.get(tag, {}) if check != restore_test.CHECK]
            if tag in world.assets:
                api[API + "releases/tags/" + tag] = self.release(world, tag)
                api["body " + tag] = candidate_text("## K4All %s\n\nThe notes.\n" % tag)
                api["download " + tag] = dict(
                    {GRAPH: world.graphs[tag], "k4all-release.yaml": world.manifests[tag]},
                    **{name: json.dumps(record)
                       for name, (_, record) in world.records.get(tag, {}).items()})
            api[API + "actions/workflows/build.yaml/runs?branch=%s&event=push&per_page=1" % tag] \
                = {"workflow_runs": [{"id": number}]}
            api[API + "actions/runs/%d/artifacts?per_page=100" % number] = {"artifacts": [
                {"name": name, "expired": False} for name in ["cluster-patch"] + names]}
        for entry in world.releases:
            runs = world.lab.get(entry["tagName"], [])
            api.setdefault(LAB_RUNS % entry["publishedAt"], {"workflow_runs": []})[
                "workflow_runs"] += [row for row, _ in runs]
            for row, left in runs:
                api[API + "actions/runs/%d/artifacts?name=check-result-lab" % row["id"]] = {
                    "artifacts": [{"name": "check-result-lab", "expired": False}] if left else []}
                api[API + "actions/runs/%d/jobs?per_page=100" % row["id"]] = {
                    "jobs": world.jobs.get(row["id"], [])}
                api["lab.json %d" % row["id"]] = {
                    "lab.json": left if isinstance(left, str) else json.dumps(left)}
        for repository, compared in [
                ("k4all-operator", compared) for compared in world.compared.values()] + [
                ("k4all", world.image_changes(since, tag)) for tag in world.assets for since in world.assets
                if world.image_changes(since, tag)]:
            api["repos/gpillon/%s/compare/%s...%s" % (repository, compared["from"], compared["to"])] = {
                "status": compared["status"], "total_commits": 1, "files": [
                    dict(file, status="modified", sha="0") for file in compared["files"]]}
        api["artifacts"] = {
            "check-result-%s/%s.json" % (check, check): json.dumps(result)
            for results in world.results.values() for check, result in results.items()
            if check != restore_test.CHECK}
        for number, entry in enumerate(world.releases, 900):
            # only what the promotion may ask about: an older release has no such address here
            tag, result = entry["tagName"], world.results.get(entry["tagName"], {}).get(restore_test.CHECK)
            if restore_test.needed(tag, "node"):
                api[RESTORE_RUNS % entry["publishedAt"]] = {"workflow_runs": [
                    {"id": number, "display_title": "Restore test of " + tag, "event": "workflow_run"}] if result else []}
                api[API + "actions/runs/%d/artifacts?name=check-result-restore" % number] = {
                    "artifacts": [{"name": "check-result-restore", "expired": False}]}
                api["restore.json %d" % number] = {"restore.json": json.dumps(result)}
        for tag in world.assets:
            api[API + "commits/refs/tags/" + tag] = {
                "sha": world.commits.get(tag, COMMIT), "commit": {"message": "m"}}
        api["line of main"] = "\n".join([COMMIT, *world.commits.values()])
        for entry in world.releases:
            if entry["isLatest"]:
                api[OLDER_STREAM % entry["tagName"]] = {"sha": "0"}
        api[ENVIRONMENTS] = "404" if world.environment is None else dict(
            world.environment, id=1, protection_rules=[
                dict(rule, id=2, **({"reviewers": [
                    {"type": kind, "reviewer": {"login": "somebody"}} for kind in rule["reviewers"]]}
                    if "reviewers" in rule else {})) for rule in world.environment["protection_rules"]])
        api[REQUESTS] = {"artifacts": []}
        for row, request, reviews in world.requests:
            self.asked(api, row, request, reviews)
        self.api = api
        self.log = self.path / "gh.log"

    @staticmethod
    def asked(api, row, request, reviews):
        """The run ``row`` of approval.yaml left ``request``."""
        api[REQUESTS]["artifacts"].append({"name": "release-request", "expired": False, "workflow_run": {
            "id": row["id"], "head_branch": row["head_branch"]}})
        run = API + "actions/runs/%d" % row["id"]
        # The first attempt asked. What the run itself says is of the last one.
        api[run + "/attempts/1"] = {
            key: value for key, value in dict(row, name="Approval").items() if key != "own"}
        api[run + "/approvals"] = [
            {"state": review["state"], "comment": "$(id)",
             "user": {"login": "somebody", "type": review["by"]},
             "environments": [{"id": 1, "name": name} for name in review["environments"]]}
            for review in reviews]
        api["request.json %d" % row["id"]] = {"request.json": json.dumps(request)}

    def release(self, world, tag, **fields):
        return dict({"tag_name": tag, "draft": False, "prerelease": True,
                     "assets": [dict(asset, id=1) for asset in world.listed(tag)]}, **fields)

    def bash(self, *command, cwd=None, **env):
        """The process, and the calls it made."""
        for name in ("gh", "git", "curl", "date"):
            path = self.path / "bin" / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(FAKE)
            path.chmod(path.stat().st_mode | stat.S_IXUSR)
        (self.path / "github.json").write_text(json.dumps(self.api))
        self.log.write_text("")
        clean = {key: value for key, value in os.environ.items() if not key.startswith("GITHUB_")}
        proc = subprocess.run(
            ["bash", *command], capture_output=True, text=True, check=False, cwd=cwd, env=dict(
                clean, PATH="%s:%s" % (self.path / "bin", os.environ["PATH"]),
                GH_WORLD=str(self.path / "github.json"), GH_LOG=str(self.log), **dict(
                    dict(K4ALL_REPO=str(self.repo), PROMOTED_WAIT="0", PROMOTED_LIMIT="0",
                         RUN_URL=RUN_URL, NOW=THURSDAY), **env)))
        self.api = json.loads((self.path / "github.json").read_text())
        return proc, [json.loads(line) for line in self.log.read_text().splitlines()]

    def script(self, name, *args, **env):
        return self.bash(os.path.join(UPGRADE, name), *(str(arg) for arg in args), **env)


def tree(path):
    return {str(file.relative_to(path)): yaml.safe_load(file.read_text())
            for file in path.rglob("*") if file.is_file()}


def test_the_facts_are_the_ones_the_planner_reads(world):
    world.cluster("v2.8.1")
    world.publish("v2.8.2-rc.1")
    github = GitHub(world)
    out = world.path / "fetched"
    proc, _ = github.script("promote-facts.sh", out)
    assert proc.returncode == 0, proc.stderr
    fetched = tree(out)
    assert set(fetched) == {"releases.json", "tags.json", "v2.8.0/release.json",
                            "v2.8.0/k4all-release.yaml", "v2.8.1/release.json",
                            "v2.8.1/k4all-release.yaml", "v2.8.1/upgrade-graph.json",
                            "v2.8.1/results/kind-e2e.json", "v2.8.1/results/vm-sync.json",
                            "v2.8.1/lab/runs.json", "v2.8.1/lab/501.json", "v2.8.1/commit.json",
                            "v2.8.1/on-main.json", "nodes-graph.json",
                            "approval/environment.json", "approval/requests/runs.json"}
    assert fetched["tags.json"] == world.tags
    assert (out / "nodes-graph.json").read_text() == world.graphs["v2.8.0"]
    world.facts = out
    assert world.ask(write=False)[0] == PROMOTE


def test_the_build_fetches_only_what_says_what_is_on_its_way(world):
    # k4all#255: before anything is built, and with no result to read
    world.cluster("v2.8.1")
    world.publish("v2.8.2-rc.1")
    world.promoted_before("v2.8.1")
    github, out = GitHub(world), world.path / "fetched"
    proc, calls = github.script("promote-facts.sh", out, "next")
    assert proc.returncode == 0, proc.stderr
    assert set(tree(out)) == {"releases.json", "tags.json", "older-stream.json", "fragments.json",
                              "v2.8.1/release.json"}
    assert tree(out)["fragments.json"] == {"latest": "v2.8.0", "fragments": []}
    assert tree(out)["older-stream.json"] == {"latest": "v2.8.0", "olderStream": True}
    assert not writes_of(calls) and not any(call[2:3] == ["download"] for call in calls)
    for gone, name in (("releases", "releases.json"), ("tags", "tags.json"),
                       (API + "releases/tags/v2.8.1", "v2.8.1/release.json"),
                       (OLDER_STREAM % "v2.8.0", "older-stream.json")):
        github = GitHub(world)
        github.api[gone] = None
        out = world.path / ("without-" + gone.replace("/", "-"))
        assert github.script("promote-facts.sh", out, "next")[0].returncode == 1
        assert name not in tree(out)


# --- a directory that was used before -----------------------------------------------------------
def away(world):
    """GitHub, when it does not answer."""
    github = GitHub(world)
    github.api = dict.fromkeys(github.api)
    return github


@pytest.mark.parametrize("mode", [(), ("next",)])
def test_nothing_of_an_earlier_run_stays_when_github_does_not_answer(world, mode):
    with open(os.path.join(UPGRADE, "promote-facts.sh"), encoding="utf-8") as fh:
        text = fh.read()
    # every file and directory that the script keeps, so that a new one is not forgotten here
    names = {re.sub(r"\$\w+", "v2.8.1", name) for name in re.findall(
        r'\b(?:keep|all_or_nothing) "?([a-z$][\w$./-]*[./][\w$./-]+)"?', text)}
    assert {"releases.json", "v2.8.1/release.json", "v2.8.1/lab", "v2.8.1/since/v2.8.1/image.json",
            "approval/requests"} <= names and len(names) > 15
    assert '--dir "$OUT/$tag/records"' in text
    out = world.path / "fetched"
    for name in names | {"v2.8.1/records"}:
        path = out / (name if name.endswith((".json", ".yaml")) else name + "/x.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}")
    # a person named the directory, and can have more in it
    mine = {"v2.8.1/k4all-v2.8.1-amd64.iso", "v2.8.1.md", "notes/releases.json"}
    for name in mine:
        (out / name).parent.mkdir(exist_ok=True)
        (out / name).write_text("{}")
    assert away(world).script("promote-facts.sh", out, *mode)[0].returncode == 1
    assert {str(path.relative_to(out)) for path in out.rglob("*") if path.is_file()} == mine


def test_a_command_by_hand_does_not_believe_an_earlier_run(world):
    # v2.8.1 waited then. Whether it still does, nobody can say now
    world.cluster("v2.8.1")
    world.node("v2.8.2")
    world.releases = [entry for entry in world.releases if entry["tagName"] != "v2.8.2"]
    out = world.path / "fetched"
    assert GitHub(world).script("promote-facts.sh", out, "next")[0].returncode == 0
    releases = world.repo / "bootc/upgrade/releases.yaml"
    before = releases.read_text()
    assert away(world).script("promote-facts.sh", out, "next")[0].returncode == 1
    proc = run("take-over", "v2.8.2", "--facts", out, "--repo", world.repo)
    assert proc.returncode == 1 and "no releases.json: its fetch failed" in proc.stderr
    assert releases.read_text() == before
    # and with an answer the same command writes the lines
    assert GitHub(world).script("promote-facts.sh", out, "next")[0].returncode == 0
    assert run("take-over", "v2.8.2", "--facts", out, "--repo", world.repo).returncode == 0
    assert "takenOverBy: v2.8.2" in releases.read_text()


@pytest.mark.parametrize("fields, code", [(None, 1), ({"takenOverBy": "v2.8.2"}, 0)])
def test_the_planner_reads_what_the_build_fetched(world, fields, code):
    world.cluster("v2.8.1")
    world.node("v2.8.2")
    world.graph["releases"][-1]["notes"] = "with k4all-operator v0.8.1"
    world.releases = [entry for entry in world.releases if entry["tagName"] != "v2.8.2"]
    if fields:
        world.block("v2.8.1", **fields)
    world.write()
    manifest = world.repo / "bootc/overlay/usr/local/share/k4all-release.yaml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("spec: {components: {k4all-operator: {version: v0.8.1}}}")
    out = world.path / "fetched"
    assert GitHub(world).script("promote-facts.sh", out, "next")[0].returncode == 0
    proc = run("next-release", "--tag", "v2.8.2", "--facts", out, "--repo", world.repo)
    assert proc.returncode == code, proc.stderr
    assert ("v2.8.1 waits for its promotion" in proc.stderr) is bool(code)


def test_the_records_of_the_latest_release_are_fetched(world):
    world.promoted_before("v2.8.0")
    world.records["v2.8.0"][BY_A_PERSON] = ("2026-12-01T10:00:00Z", {})
    github = GitHub(world)
    world.facts = world.path / "fetched"
    proc, _ = github.script("promote-facts.sh", world.facts)
    assert proc.returncode == 0, proc.stderr
    assert {name for name in tree(world.facts) if "records" in name} == {
        "v2.8.0/records/" + RECORD, "v2.8.0/records/" + BY_A_PERSON}
    assert world.ask(write=False)[0] == NOTHING


def test_a_run_without_results_leaves_an_empty_list(world):
    world.cluster("v2.8.1", checks=[])
    github = GitHub(world)
    out = world.path / "fetched"
    proc, calls = github.script("promote-facts.sh", out)
    assert proc.returncode == 0, proc.stderr
    assert list((out / "v2.8.1" / "results").iterdir()) == []
    assert not any(call[1:3] == ["run", "download"] for call in calls)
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
    assert not any(call[1:3] == ["run", "download"] for call in calls)


def test_a_lab_result_that_expired_makes_room_for_a_new_test(world):
    # GitHub keeps it for 90 days. A candidate that waits longer is tested again, and
    # is not one that nobody could check
    world.cluster("v2.8.1")
    github = GitHub(world)
    (artifact,) = github.api[API + "actions/runs/501/artifacts?name=check-result-lab"]["artifacts"]
    artifact["expired"] = True
    github.api["lab.json 501"] = None
    world.facts = world.path / "fetched"
    proc, _ = github.script("promote-facts.sh", world.facts)
    assert proc.returncode == 0, proc.stderr
    decision = stays(world, "v2.8.1 is waiting for a lab since", write=False)
    assert decision["lab"]["state"] == "waiting"


def new_operator(world, *files, **fields):
    """The next release has another operator, and GitHub says what changed in it."""
    world.components = dict(world.components, **{"k4all-operator": {"version": "1.0.1"}})
    world.compared["v2.8.1"] = dict({"from": "1.0.0", "to": "1.0.1", "status": "ahead", "files": [
        {"filename": name, "patch": patch} for name, patch in files]}, **fields)


def test_the_two_operators_are_compared_when_they_are_not_the_same(world):
    new_operator(world, ("internal/hook.go", "+x"))
    world.compared["v2.8.1"]["files"].append({"filename": "b.go", "previous_filename": "a.go"})
    world.cluster("v2.8.1")
    github = GitHub(world)
    world.facts = world.path / "fetched"
    proc, _ = github.script("promote-facts.sh", world.facts)
    assert proc.returncode == 0, proc.stderr
    assert json.loads((world.facts / "v2.8.1" / "since" / "v2.8.0" / "operator.json").read_text()) == {
        "from": "1.0.0", "to": "1.0.1", "status": "ahead", "files": [
            {"filename": "internal/hook.go", "previous_filename": None, "patch": "+x"},
            {"filename": "b.go", "previous_filename": "a.go", "patch": None}]}


@pytest.mark.parametrize("latest", ["v2.8.0", "v2.8.1"])
def test_a_new_image_is_compared_with_the_one_that_clusters_run(world, latest):
    # a cluster patch leaves the image of its image release on the nodes, whatever else
    # main had when it was tagged
    world.cluster("v2.8.1")
    world.latest(latest)
    tag = "v2.8.2"
    world.changed[tag] = {"files": [{"filename": "bootc/overlay/a", "patch": "+x"}]}
    world.node(tag, checks=NODE)
    github = GitHub(world)
    world.facts = world.path / "fetched"
    proc, _ = github.script("promote-facts.sh", world.facts)
    assert proc.returncode == 0, proc.stderr
    assert json.loads((world.facts / tag / "since" / latest / "image.json").read_text()) == {
        "from": "v2.8.0", "to": tag, "status": "ahead", "files": [
            {"filename": "bootc/overlay/a", "previous_filename": None, "patch": "+x"}]}
    # a cluster patch has no image to compare
    assert not (world.facts / "v2.8.1" / "since" / "v2.8.0" / "image.json").exists()


@pytest.mark.parametrize("gone, why", [
    ("repos/gpillon/k4all/compare/v2.8.0...v2.8.1", "no v2.8.1/since/v2.8.0/image.json"),
    ("download v2.8.1", "no v2.8.1/upgrade-graph.json")])
def test_an_image_that_cannot_be_compared_leaves_a_gap(world, gone, why):
    world.node("v2.8.1", checks=NODE)
    github = GitHub(world)
    github.api[gone] = None
    world.facts = world.path / "fetched"
    proc, _ = github.script("promote-facts.sh", world.facts)
    assert proc.returncode == 1 and why in proc.stderr
    assert not (world.facts / "v2.8.1" / "since" / "v2.8.0" / "image.json").exists()


def test_a_graph_that_does_not_offer_the_candidate_leaves_a_gap(world):
    world.cluster("v2.8.1")
    world.graphs["v2.8.1"] = world.graphs["v2.8.0"]
    world.assets["v2.8.1"][GRAPH] = digest_of(world.graphs["v2.8.1"])
    github = GitHub(world)
    world.facts = world.path / "fetched"
    proc, _ = github.script("promote-facts.sh", world.facts)
    assert proc.returncode == 1 and "nothing to compare v2.8.1 with" in proc.stderr
    # the rest is there all the same
    assert (world.facts / "v2.8.1" / "lab" / "runs.json").exists()
    stays(world, "v2.8.1/upgrade-graph.json does not say from which releases a cluster takes v2.8.1: "
                 "it offers no cluster v2.8.1", write=False)


@pytest.mark.parametrize("version", ["1.0.1", "../x", "1.0.1?a=b", "", None])
def test_operators_that_cannot_be_compared_leave_a_gap(world, version):
    new_operator(world)
    world.components["k4all-operator"]["version"] = version
    world.cluster("v2.8.1")
    github = GitHub(world)
    github.api["repos/gpillon/k4all-operator/compare/1.0.0...1.0.1"] = None
    world.facts = world.path / "fetched"
    proc, calls = github.script("promote-facts.sh", world.facts)
    assert proc.returncode == 1 and "no v2.8.1/since/v2.8.0/operator.json" in proc.stderr
    assert not (world.facts / "v2.8.1" / "since" / "v2.8.0" / "operator.json").exists()
    # and no text of a manifest gets into an address of GitHub
    assert len([call for call in calls if "k4all-operator/compare/" in " ".join(call)]) == (version == "1.0.1")
    # what nobody can read may be about Cilium: it is tested there, and nobody is asked
    decision = stays(world, "v2.8.1 is waiting for a lab with Cilium since", write=False)
    assert len(decision["red"]) == 1 and not decision["lab"]["needsPerson"]


def after_a_cluster_patch(world, kind):
    """v2.8.2 waits, Latest is v2.8.1, and a cluster on v2.8.0 can take v2.8.2 too. Each
    has an operator of its own."""
    def operator(version):
        world.components = dict(world.components, **{"k4all-operator": {"version": version}})
    operator("1.0.1")
    world.cluster("v2.8.1", checks=[])
    world.latest("v2.8.1")
    operator("1.0.2")
    getattr(world, kind)("v2.8.2", checks={"cluster": CLUSTER, "node": NODE}[kind])
    world.compared = {(since, "v2.8.2"): {
        "from": version, "to": "1.0.2", "status": "ahead", "files": [{"filename": "a.go", "patch": "+x"}]}
        for since, version in (("v2.8.0", "1.0.0"), ("v2.8.1", "1.0.1"))}


@pytest.mark.parametrize("kind", ["cluster", "node"])
def test_the_facts_have_each_release_that_the_candidate_is_compared_with(world, kind):
    after_a_cluster_patch(world, kind)
    github = GitHub(world)
    world.facts = world.path / "fetched"
    proc, _ = github.script("promote-facts.sh", world.facts)
    assert proc.returncode == 0, proc.stderr
    fetched = tree(world.facts)
    assert {"v2.8.0/release.json", "v2.8.0/k4all-release.yaml", "v2.8.1/k4all-release.yaml"} <= set(fetched)
    assert {name: (doc["from"], doc["to"]) for name, doc in fetched.items() if "/since/" in name} == dict({
        "v2.8.2/since/v2.8.0/operator.json": ("1.0.0", "1.0.2"),
        "v2.8.2/since/v2.8.1/operator.json": ("1.0.1", "1.0.2")}, **({} if kind == "cluster" else {
            "v2.8.2/since/v2.8.0/image.json": ("v2.8.0", "v2.8.2"),
            "v2.8.2/since/v2.8.1/image.json": ("v2.8.0", "v2.8.2")}))
    # and the planner misses nothing
    code, decision, _ = world.ask(write=False)
    assert (code, decision["version"]) == (PROMOTE, "v2.8.2"), decision["red"]


@pytest.mark.parametrize("gone, why", [
    (API + "releases/tags/v2.8.0", "could not check: no v2.8.0/"),
    ("download v2.8.0", "could not check: no v2.8.0/k4all-release.yaml"),
    # what nobody can read may be about Cilium
    ("repos/gpillon/k4all-operator/compare/1.0.0...1.0.2", "waiting for a lab with Cilium")])
def test_what_an_older_release_does_not_say_is_no_green(world, gone, why):
    after_a_cluster_patch(world, "cluster")
    github = GitHub(world)
    github.api[gone] = None
    world.facts = world.path / "fetched"
    assert github.script("promote-facts.sh", world.facts)[0].returncode == 1
    stays(world, why, write=False)


@pytest.mark.parametrize("gone, why", [
    ("releases", "releases.json"), ("tags", "tags.json"),
    (API + "releases/tags/v2.8.1", "v2.8.1/release.json"),
    (API + "releases/tags/v2.8.0", "v2.8.0/release.json"),
    ("download v2.8.1", "v2.8.1/upgrade-graph.json"),
    (API + "actions/workflows/build.yaml/runs?branch=v2.8.1&event=push&per_page=1",
     "the results of v2.8.1"),
    (API + "actions/runs/102/artifacts?per_page=100", "the results of v2.8.1"),
    ("artifacts", "the results of v2.8.1"),
    (LAB_RUNS % "2026-12-29T10:00:00Z", "v2.8.1/lab/runs.json"),
    # a green test that nobody could read is not one that is missing
    (API + "actions/runs/501/artifacts?name=check-result-lab", "v2.8.1/lab/runs.json"),
    ("lab.json 501", "v2.8.1/lab/runs.json"),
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


@pytest.mark.parametrize("found", [None, ""])
def test_a_graph_that_cannot_be_downloaded_is_no_error(world, found):
    github = GitHub(world)
    github.api["nodes graph"] = found
    world.facts = world.path / "fetched"
    world.facts.mkdir()
    # of another day: nobody could tell the two apart
    (world.facts / "nodes-graph.json").write_text("old")
    proc, _ = github.script("promote-facts.sh", world.facts)
    assert proc.returncode == 0 and "could not see which upgrade graph nodes download" in proc.stderr
    assert not (world.facts / "nodes-graph.json").exists()
    assert world.ask(write=False)[0] == NOTHING


def test_a_record_that_cannot_be_fetched_is_red(world):
    world.promoted_before("v2.8.0")
    github = GitHub(world)
    github.api["download v2.8.0"] = None
    world.facts = world.path / "fetched"
    assert github.script("promote-facts.sh", world.facts)[0].returncode == 1
    stays(world, "v2.8.0/records", write=False)


def before(world, version="v2.8.1", **api):
    """GitHub before the promotion."""
    github = GitHub(world)
    if version in world.assets:
        github.api["after"] = github.release(world, version, prerelease=False)
        github.api["graph"] = world.graphs[version]
    github.api[API + "releases/latest"] = github.release(world, "v2.8.0", prerelease=False)
    github.api.update(api)
    return github


def writes_of(calls):
    return [call for call in calls if call[0] == "gh" and call[1] != "api" and call[1:3] not in (
        ["release", "list"], ["release", "view"], ["release", "download"], ["run", "download"],
        ["issue", "list"])]


def promotion(world, version="v2.8.1", kind="schedule", github=None, env=None, **api):
    """promote-release.sh: the process, the calls that write, the verdict."""
    verdict = world.path / "verdict-promote.json"
    verdict.unlink(missing_ok=True)
    proc, calls = (github or before(world, version, **api)).script(
        "promote-release.sh", version, kind, verdict, VERDICT_FILE=str(verdict), **(env or {}))
    said = json.loads(verdict.read_text()) if verdict.exists() else None
    return proc, writes_of(calls), said


def verbs(writes):
    return [" ".join(call[1:3]) for call in writes]


@pytest.fixture
def green(world):
    world.cluster("v2.8.1")
    return world


def test_the_release_becomes_latest_with_one_command_after_its_record(green):
    github = before(green)
    proc, writes, said = promotion(green, github=github)
    assert proc.returncode == 0, proc.stderr
    assert verbs(writes) == ["release upload", "release edit"]
    assert os.path.basename(writes[0][4]) == "promotion-2026-12-31T073700Z.json"
    assert writes[1][:-1] == [
        "gh", "release", "edit", "v2.8.1", "--repo", "gpillon/k4all", "--tag", "v2.8.1",
        "--verify-tag", "--prerelease=false", "--latest", "--notes-file"]
    assert said["red"] == [] and "v2.8.1 is the Latest release" in proc.stdout
    assert github.api["records"] == [{"version": "v2.8.1", "time": THURSDAY, "run": RUN_URL,
                                      "assets": green.assets["v2.8.1"]}]
    # the next Thursday finds what was promoted
    after = dict(github.api["after"]["assets"][-1])
    green.latest("v2.8.1")
    green.records["v2.8.1"] = {after["name"]: (after["created_at"], github.api["records"][0])}
    assert green.ask(now="2027-01-07T07:37:00Z")[0] == NOTHING


def test_the_same_command_changes_the_text_of_the_release(green):
    github = before(green)
    body = github.api["body v2.8.1"] = github.api["body v2.8.1"].replace(
        "The notes.", "The notes, `$(id)` \u00e8 \\n, changed by hand.") + "\n## What's Changed\n"
    assert "clusters do not take it yet" in body
    promotion(green, github=github)
    notes = github.api["notes"]
    assert "In test" not in notes and "not take it yet" not in notes
    assert notes.startswith("## K4All v2.8.1\n\nThe notes, `$(id)` \u00e8 \\n, changed by hand.\n")
    # each check, with its run (release_notes.py), and nothing that was not tested
    tested = notes[notes.index("### What was tested"):notes.index("<!-- /k4all:tested -->")]
    # the two results of the build, and the lab's with the lab's own run
    assert tested.count("| [passed](%s) |" % RUN_URL) == len(CLUSTER) - 1 == 2
    assert tested.count("| [passed](%s) |" % LAB_URL) == 1
    assert "| Unit tests and static checks | not tested |" in tested
    # byte for byte: gh ends the text with one more line end, and this takes it off
    assert notes.endswith("\n## What's Changed\n") and not notes.endswith("\n\n")


def test_a_text_without_the_marks_does_not_stop_the_promotion(green):
    # v2.8.1 was published before there were marks, and people correct it by hand
    body = "## K4All v2.8.1\n\nCorrected by hand.  \n\n### What's Changed\n* a, by @b"
    github = before(green, **{"body v2.8.1": body})
    proc, writes, _ = promotion(green, github=github)
    assert proc.returncode == 0, proc.stderr
    assert verbs(writes) == ["release upload", "release edit"]
    assert github.api["notes"].startswith(body + "\n\n<!-- k4all:tested -->\n### What was tested\n")


@pytest.mark.parametrize("body", [None, ""])
def test_a_text_that_cannot_be_read_stops_the_promotion_before_any_change(green, body):
    proc, writes, _ = promotion(green, **{"body v2.8.1": body})
    assert proc.returncode != 0 and writes == []
    assert "v2.8.1 is not changed" in proc.stderr


def test_without_its_record_the_release_does_not_change(green):
    proc, writes, said = promotion(green, upload=None)
    assert proc.returncode != 0 and said is None
    assert verbs(writes) == ["release upload"]
    assert "v2.8.1 is not changed" in proc.stderr


def test_a_verdict_is_there_before_the_change(green):
    github = before(green)
    promotion(green, github=github)
    (reason,) = github.api["said before the edit"]
    assert "began" in reason and says_how_to_go_back([reason])


def test_a_promotion_that_stopped_halfway_is_finished_by_a_dispatch(green):
    github = before(green, edit=None)
    proc, writes, said = promotion(green, github=github)
    assert proc.returncode == 1 and verbs(writes) == ["release upload", "release edit"]
    # GitHub refused: nodes read what they read before, and there is no way back
    assert "still v2.8.0" in said["red"][0] and not says_how_to_go_back(said["red"])
    (record,) = github.api["records"]
    github.api["edit"] = ""

    # the next Thursday does not know whether somebody took it back
    proc, writes, said = promotion(green, github=github)
    assert proc.returncode == 1 and writes == []
    assert "was promoted before" in said["red"][0]

    # each promotion has its own record: the assets can be others by then
    proc, writes, said = promotion(green, github=github, kind="dispatch",
                                   env={"NOW": "2027-01-01T10:00:00Z"})
    assert proc.returncode == 0, proc.stderr
    assert verbs(writes) == ["release upload", "release edit"] and said["red"] == []
    assert github.api["records"][0] == record
    assert os.path.basename(writes[0][4]) == "promotion-2027-01-01T100000Z.json"


def test_an_error_after_the_change_was_made_does_not_stop_the_look(green):
    proc, writes, said = promotion(green, edit="made, and then an error")
    assert proc.returncode == 0, proc.stderr
    assert said["red"] == []


@pytest.mark.parametrize("late", ["graph", "latest"])
def test_github_gets_its_time_before_anybody_is_told_to_go_back(green, late):
    github = before(green)
    if late == "graph":
        github.api["graph"] = [None, "another graph", green.graphs["v2.8.0"], green.graphs["v2.8.1"]]
    else:
        old = github.api[API + "releases/latest"]
        github.api["seen after"] = [None, dict(github.api["after"], assets=[]), old,
                                    github.api["after"]]
    proc, _, said = promotion(green, github=github, env={"PROMOTED_LIMIT": "60"})
    assert proc.returncode == 0 and said["red"] == [], proc.stderr
    assert "gh release edit" not in proc.stdout + proc.stderr
    assert proc.stderr.count("not seen yet") == 3


def test_it_looks_for_ten_minutes(green):
    with open(os.path.join(UPGRADE, "promote-release.sh"), encoding="utf-8") as fh:
        assert "${PROMOTED_LIMIT:-600}" in fh.read()
    assert jobs()["promote"]["timeout-minutes"] >= 20


def test_a_graph_that_nobody_can_download_leaves_a_verdict(green):
    proc, _, said = promotion(green, graph=None)
    assert proc.returncode == 1
    assert "could not be read" in said["red"][0] and not says_how_to_go_back(said["red"])


def test_the_script_waits_a_day_only_on_the_schedule(green):
    green.releases[0]["publishedAt"] = "2026-12-30T10:00:00Z"
    proc, writes, said = promotion(green)
    assert proc.returncode == 0 and writes == [] and said["red"] == []
    assert "2026-12-31 10:00 UTC" in proc.stdout
    proc, writes, _ = promotion(green, kind="dispatch")
    assert proc.returncode == 0 and len(writes) == 2, proc.stderr


def test_a_promote_job_that_starts_on_friday_changes_nothing(green):
    proc, writes, said = promotion(green, env={"NOW": "2027-01-01T00:00:01Z"})
    assert proc.returncode == 1 and writes == []
    assert "not on a Thursday" in said["red"][0]


@pytest.mark.parametrize("kind", ["dry-run", "", "push"])
def test_the_script_runs_for_real_runs_only(green, kind):
    proc, writes, _ = promotion(green, kind=kind)
    assert proc.returncode != 0 and writes == []


@pytest.mark.parametrize("change", [
    lambda world: world.passed("v2.8.1", "vm-sync", result="failed"),
    lambda world: world.results.clear(),
    lambda world: world.cluster("v2.8.2"),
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


def test_only_the_last_look_is_reported(green):
    old = GitHub(green).release(green, "v2.8.0", prerelease=False)
    proc, writes, said = promotion(green, after=old, env={"PROMOTED_LIMIT": "1"})
    assert proc.returncode == 1 and len(writes) == 2
    assert proc.stdout.count("may not be the Latest release") == 1
    assert "still v2.8.0" in said["red"][0]


# --- the workflow -----------------------------------------------------------------
WORKFLOW = WORKFLOWS.get("promotion.yaml", "")
MAIN = "refs/heads/main"


def jobs():
    return yaml.safe_load(WORKFLOW)["jobs"]


def value(text, event, ref=MAIN, dry_run=0, asked=None, version="v2.8.1", candidate="v2.8.1",
          promote="success", who="gpillon"):
    """GitHub's expression, by hand. GitHub compares with false as with 0, and an
    input that is not there too. ``version`` and ``candidate``: the outputs of plan.
    ``who``: started the run, or this attempt of it."""
    text = text.strip()
    if not text.startswith("${{"):
        return text
    assert text.endswith("}}") and text.count("${{") == 1
    text = text[3:-2].replace("!cancelled()", "True").replace("&&", " and ")
    text = text.replace("||", " or ").replace("= false", "= 0").replace("!endsWith", " not endsWith")
    values = {
        "endsWith": lambda text, end: text.lower().endswith(end.lower()),
        "github": SimpleNamespace(event_name=event, ref=ref, token="t", triggering_actor=who),
        "inputs": SimpleNamespace(dry_run=dry_run, version=asked),
        "needs": SimpleNamespace(
            plan=SimpleNamespace(outputs=SimpleNamespace(version=version, candidate=candidate)),
            promote=SimpleNamespace(result=promote))}
    return eval(text, {"__builtins__": {}}, values)     # our own file


def kind_of(**facts):
    return value(yaml.safe_load(WORKFLOW)["env"]["KIND"], **facts)


def step_of(job, name):
    (step,) = [step for step in jobs()[job]["steps"] if step["name"] == name]
    return step


class Actions:
    """promotion.yaml on the fake GitHub: the jobs' own scripts, each job in its
    own checkout, and what one job hands to the next. ``results``: of the jobs."""

    def __init__(self, world, github=None, now=THURSDAY, **facts):
        self.world, self.now, self.facts = world, now, dict({"event": "schedule"}, **facts)
        self.github = github or before(world)
        self.writes, self.outputs, self.summary = [], {}, ""
        self.verdicts = world.path / "artifacts"
        shutil.rmtree(self.verdicts, ignore_errors=True)
        self.verdicts.mkdir()
        # the workflow has no reason to name the tree with releases.yaml
        python = world.path / "bin" / "python3"
        python.parent.mkdir(exist_ok=True)
        python.write_text("""#!/bin/bash
for arg; do [ "$arg" != promote ] || set -- "$@" --repo "$K4ALL_REPO"; done
exec %s "$@"
""" % sys.executable)
        python.chmod(0o755)
        self.results = {"plan": self.job("plan", "Fetch the facts", "Decide")}
        self.facts.update(version=self.outputs.get("version", ""),
                          candidate=self.outputs.get("candidate", ""))
        # `if` of a job has success() in it, when it names no other function
        run = self.results["plan"] == "success" and value(jobs()["promote"]["if"], **self.facts)
        self.results["promote"] = self.job(
            "promote", "Make the candidate the Latest release") if run else "skipped"
        self.facts["promote"] = self.results["promote"]
        assert "!cancelled()" in jobs()["report"]["if"]
        self.results["report"] = self.job(
            "report", "Open, update or close the issue of the promotion") if value(
                jobs()["report"]["if"], **self.facts) else "skipped"

    def job(self, name, *steps):
        cwd = self.world.path / "jobs" / name
        shutil.rmtree(cwd, ignore_errors=True)
        cwd.mkdir(parents=True)
        (cwd / "bootc").symlink_to(os.path.join(REPO, "bootc"))
        if name == "report":
            download = step_of(name, "Download the verdicts")["with"]
            assert download["merge-multiple"] is True
            # outside of the checkout, whose scripts the next step runs
            assert download["path"] == "${{ runner.temp }}/verdicts"
            shutil.copytree(self.verdicts, cwd / "temp" / "verdicts")
        output, summary = cwd / "output", cwd / "summary"
        output.touch()
        result = "success"
        for step in (step_of(name, step) for step in steps):
            env = {key: str(value(text, **self.facts) or "")
                   for key, text in step.get("env", {}).items()}
            proc, calls = self.github.bash("-e", "-c", step["run"], cwd=cwd, **dict(
                env, KIND=kind_of(**self.facts), NOW=self.now, GITHUB_OUTPUT=str(output),
                GITHUB_STEP_SUMMARY=str(summary), RUNNER_TEMP=str(cwd / "temp")))
            assert "Traceback" not in proc.stderr, proc.stderr
            self.writes += writes_of(calls)
            if proc.returncode:
                result = "failure"
                break
        self.outputs.update(line.split("=", 1) for line in output.read_text().splitlines())
        self.summary += summary.read_text() if summary.exists() else ""
        if name != "report":
            verdict = cwd / step_of(name, "Upload the verdict")["with"]["path"]
            if verdict.exists():
                shutil.copy(verdict, self.verdicts)
        return result

    @property
    def did(self):
        return verbs(self.writes)


def open_issue(world):
    """The issue of the promotion, as a red run opens it."""
    first = Actions(world, github=before(world, edit=None))
    assert first.did[-1] == "issue create"
    title = first.writes[-1][first.writes[-1].index("--title") + 1]
    assert "promotion" in title
    return [{"number": 7, "title": title, "body": first.github.api["bodies"][-1]}]


def test_on_thursday_a_green_candidate_becomes_latest(green):
    run = Actions(green)
    assert run.results == {"plan": "success", "promote": "success", "report": "success"}
    assert run.did == ["release upload", "release edit"]
    assert "v2.8.1 is the Latest release" in run.summary


def test_a_red_candidate_is_a_red_run_and_an_issue(green):
    green.passed("v2.8.1", "vm-sync", result="failed")
    run = Actions(green)
    assert run.results == {"plan": "failure", "promote": "skipped", "report": "success"}
    assert run.did == ["issue create"]
    (body,) = run.github.api["bodies"]
    assert "the check vm-sync is not green" in body and "no verdict" not in body
    assert "promotion" in run.writes[0][run.writes[0].index("--title") + 1].lower()


def test_the_issue_keeps_the_fault_of_latest_while_another_candidate_is_red(green):
    issues = open_issue(green)
    other_latest(green)
    del green.results["v2.8.1"]["vm-sync"]
    run = Actions(green, github=before(green, issues=issues))
    assert run.results == {"plan": "failure", "promote": "skipped", "report": "success"}
    assert run.did == ["issue edit", "issue comment"]
    body = run.github.api["bodies"][0]
    assert "no result of the check vm-sync" in body
    assert "the Latest release v2.8.0 does not have the assets" in body


def test_a_release_that_moves_cilium_becomes_latest_and_nobody_is_asked(world):
    world.components = dict(world.components, cilium={"version": "1.0.1"})
    world.cluster("v2.8.1")
    first = Actions(world)
    assert first.results["promote"] == "skipped"
    assert "waiting for a lab with Cilium" in first.github.api["bodies"][0]
    world.lab_run("v2.8.1", cilium=True, after=120)
    last = Actions(world, now="2027-01-07T07:37:00Z", github=before(world))
    assert last.results["promote"] == "success"
    # "What was tested" has both
    assert "| Several nodes in a lab | [passed](" in last.github.api["notes"]
    assert "| Several nodes in a lab: with Cilium as the network | [passed](" in last.github.api["notes"]


def test_a_promotion_that_failed_is_a_red_run_and_an_issue(green):
    run = Actions(green, github=before(green, graph="another"))
    assert run.results == {"plan": "success", "promote": "failure", "report": "success"}
    assert run.did == ["release upload", "release edit", "issue create"]
    (body,) = run.github.api["bodies"]
    assert says_how_to_go_back([body]) and "no verdict" not in body


def test_a_promote_job_that_left_no_verdict_is_an_issue(green):
    run = Actions(green, github=before(green, upload=None))
    assert run.results["promote"] == "failure" and run.did[-1] == "issue create"
    assert "no verdict" in run.github.api["bodies"][0]


def test_a_thursday_with_nothing_to_do_closes_the_issue(green):
    issues = open_issue(green)
    green.block("v2.8.1")
    run = Actions(green, github=before(green, issues=issues))
    assert run.results == {"plan": "success", "promote": "skipped", "report": "success"}
    assert run.did == ["issue comment", "issue close"]


@pytest.mark.parametrize("asked, plan", [
    ("v2.8.0", "success"), ("v2.7.8", "failure"), ("v2.8.2", "failure"), ("main", "failure")])
def test_a_dispatch_with_a_wrong_name_leaves_the_issue_alone(green, asked, plan):
    # the issue is about v2.8.1, which is still red
    run = Actions(green, github=before(green, issues=open_issue(green)),
                  event="workflow_dispatch", asked=asked)
    assert run.results == {"plan": plan, "promote": "skipped", "report": "skipped"}
    assert run.did == []


def test_a_dispatch_of_the_candidate_writes_its_issue(green):
    issues = open_issue(green)
    green.passed("v2.8.1", "vm-sync", result="failed")
    run = Actions(green, github=before(green, issues=issues), event="workflow_dispatch",
                  asked="v2.8.1")
    assert run.results == {"plan": "failure", "promote": "skipped", "report": "success"}
    assert run.did[0] == "issue edit"


def test_a_dispatch_promotes_the_release_that_it_names_on_any_day(green):
    # two rules of the schedule would stop it
    run = Actions(green, now="2026-12-29T10:30:00Z", event="workflow_dispatch", asked="v2.8.1")
    assert run.results["promote"] == "success"
    assert run.did == ["release upload", "release edit"]


@pytest.mark.parametrize("facts", [
    {"dry_run": True}, {"ref": "refs/heads/x"}, {"dry_run": True, "asked": "v2.8.0"},
    # a workflow with the token of its run, or an app: "by hand" means a person
    {"who": "github-actions[bot]"}, {"who": "some-app[bot]"}])
def test_a_dry_run_changes_nothing(green, facts):
    run = Actions(green, **dict({"event": "workflow_dispatch", "asked": "v2.8.1"}, **facts))
    assert run.results == {"plan": "success", "promote": "skipped", "report": "skipped"}
    assert run.did == []


def test_a_kind_of_run_that_the_planner_does_not_know_is_a_red_run(green, monkeypatch):
    monkeypatch.setitem(globals(), "kind_of", lambda **facts: "x")
    run = Actions(green)
    assert run.results["plan"] == "failure" and "release edit" not in run.did


def test_real_runs_wait_for_each_other_and_a_dry_run_cancels_none():
    # in the group of the real ones a dry run would hold them up
    group = yaml.safe_load(WORKFLOW)["concurrency"]["group"]
    real = {value(group, event="schedule"), value(group, event="workflow_dispatch")}
    assert len(real) == 1
    assert not real & {value(group, event="workflow_dispatch", dry_run=True),
                       value(group, event="workflow_dispatch", ref="refs/heads/x"),
                       value(group, event="workflow_dispatch", who="github-actions[bot]")}


def test_it_starts_on_thursday_and_by_hand_only():
    workflow = yaml.safe_load(WORKFLOW)
    assert triggers(workflow) == {"schedule", "workflow_dispatch"}
    # test_late_schedules.py has its times
    assert {row["cron"].split(maxsplit=2)[2] for row in workflow[True]["schedule"]} == {"* * 4"}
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
    ({"event": "workflow_dispatch", "dry_run": False, "who": "github-actions[bot]"}, False),
    ({"event": "workflow_dispatch", "dry_run": False, "who": "renovate[bot]"}, False),
    # who runs the schedule is nobody's choice
    ({"event": "schedule", "who": "github-actions[bot]"}, True),
    ({"event": "schedule", "version": ""}, False),
    ({"event": "schedule", "version": "", "candidate": ""}, False),
    ({"event": "workflow_dispatch", "dry_run": False, "version": ""}, False),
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
