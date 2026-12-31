"""The updates that need the maintainer, as pull requests that are ready (k4all#396):
release-planner.py ready-updates, ready-facts.sh and ready-pull-requests.sh."""

import datetime
import json
import os
import re
import shutil
import subprocess
import urllib.parse

import pytest
import yaml

from conftest import REPO
from planner import UPGRADE, run
from test_release_planner_bump import MANIFEST, OLD, POLICY, TODAY, YOUNG, Upstream
from test_release_planner_cluster_track import (BETWEEN, BOT_EMAIL, LOOK_ALIKES, MOMENTS, GitHub, changed,
                                                look_alike, race, refused)
from test_release_planner_holds import HOLDS
from release_planner import answers, bot_branches, bot_owned, ready
from release_planner.commands.ready_updates import World, prepared
from release_planner.facts import Facts
from release_planner.manifest_edit import EditError, add_step

WEB = "https://github.com/some-organization/k4all"
BOT = "k4all-release-bot[bot]"
KIND = ("bootc/tests/kind/kind-e2e.py", "bootc/tests/refused.py")
ON = "readyUpdates: pull-requests\nupdateAnswers: merge\n"
GREEN = [{"id": i, "name": name, "app": "github-actions", "status": "completed",
          "conclusion": "success"} for i, name in enumerate(bot_owned.REQUIRED)]


def commit(email=BOT_EMAIL, committer="noreply@github.com", parents=1, verified=True):
    return {"sha": "a" * 40, "email": email, "committer": committer, "parents": parents,
            "verified": verified}


class Ready(Upstream):
    """The fixture repository with the switches on, its facts, and what the bot's pull
    requests look like on GitHub."""

    def __init__(self, path):
        super().__init__(path)
        for name in KIND:
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(os.path.join(REPO, name), self.repo / name)
        self.edit(MANIFEST, 'version: "v0.3.0"\n', 'version: "v0.3.0"\n'
                  "      source: https://example.org/{{ version }}.yaml\n")
        self.edit(MANIFEST, 'version: "0.46.0"\n', 'version: "0.46.0"\n'
                  "      repo: https://example.org\n      chart: headlamp\n")
        self.switches(ON)
        self.facts = path / "facts"
        self.facts.mkdir()
        self.pulls, self.branches = [], []
        self.file = path / "plan.json"
        areas = self.repo / "bootc/upgrade/change-areas.yaml"
        shutil.copy(os.path.join(REPO, "bootc/upgrade/change-areas.yaml"), areas)
        self.waits()

    def waits(self, *changes, tracks=("cluster", "node")):
        """main has these pull requests that no release has shipped: (number, class, path)."""
        folder = self.repo / "bootc/upgrade/changes"
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        rows = []
        for number, klass, path in changes:
            rows.append({"commit": "%040d" % number, "pullRequest": number, "author": "helper",
                         "paths": [path]})
            (folder / ("%d.yaml" % number)).write_text("class: %s\npreReboot: false\n" % klass)
        for track in ("cluster", "node"):
            file = self.facts / ("classify-%s.json" % track)
            file.unlink(missing_ok=True)
            if track in tracks:
                file.write_text(json.dumps({"since": "v2.8.1", "tags": ["v2.8.1", "v2.8.2"], "changes": rows}))
        (self.facts / "classify-pre-reboot.json").write_text(
            json.dumps({"since": "v2.8.1", "changed": False, "changes": []}))

    def switches(self, text):
        path = self.repo / POLICY
        path.write_text(text + re.sub(r"(?m)^(readyUpdates|updateAnswers): .*\n", "",
                                      path.read_text()))

    def policy(self, name, **fields):
        path = self.repo / POLICY
        doc = yaml.safe_load(path.read_text())
        doc["components"][name].update(fields)
        path.write_text(yaml.safe_dump(doc))

    def hold(self, component, version, expires, reason="wait for the first patch"):
        path = self.repo / HOLDS
        text = path.read_text() if path.exists() else "holds:\n"
        path.write_text(text + "  - component: %s\n    version: %s\n    reason: %s\n"
                               "    expires: %s\n" % (component, version, reason, expires))

    def command(self, mode, *args, today=TODAY):
        (self.facts / "upstream.json").write_text(json.dumps({"sources": self.sources}))
        (self.facts / "pulls.json").write_text(json.dumps(self.pulls))
        (self.facts / "branches.json").write_text(json.dumps(self.branches))
        return run("ready-updates", mode, "--today", today, "--facts", self.facts,
                   "--repo", self.repo, *args)

    def charts(self, today=TODAY, **sources):
        """What chart-facts.sh leaves. sources: {component: [old, new source]}."""
        candidate = self.path / "candidate.yaml"
        proc = self.command("candidate", "--manifest", candidate, today=today)
        assert proc.returncode == 0, proc.stderr
        proc = run("chart-pins", "plan", "--old", self.repo / MANIFEST, "--new", candidate,
                   "--repo", self.repo)
        assert proc.returncode == 0, proc.stderr
        charts = self.facts / "charts"
        shutil.rmtree(charts, ignore_errors=True)
        charts.mkdir()
        (charts / "plan.json").write_text(proc.stdout)
        plan = json.loads(proc.stdout)
        news = {change["new"] for change in plan["changes"]}
        for render in plan["renders"]:
            pytest.importorskip("jsonschema")       # lint-and-test has it
            (charts / render["id"] / "chart").mkdir(parents=True)
            (charts / render["id"] / "chart" / "Chart.yaml").write_text("name: x\nversion: 1.0.0\n")
            text = sources.get(render["component"], ["kind: ConfigMap\n"] * 2)[render["id"] in news]
            (charts / render["id"] / "manifests.yaml").write_text(text)
            for i, _ in enumerate(render.get("urls", [])):
                (charts / render["id"] / ("source-%d.yaml" % i)).write_text(text)

    def plan(self, today=TODAY, **sources):
        self.charts(today, **sources)
        self.file.unlink(missing_ok=True)
        proc = self.command("plan", "--output", self.file, today=today)
        assert proc.returncode == 0, proc.stderr
        return json.loads(self.file.read_text())

    def rows(self):
        """{group: what is known about its update}."""
        told_by = self.plan()
        world = World(Facts(self.facts, datetime.date.fromisoformat(TODAY), str(self.repo)))
        return {offer.key: row for offer, row in prepared(world, told_by)[0]}

    def decide(self, *args, today=TODAY, code=0):
        """(the actions, the report)."""
        self.today = today
        output = self.path / "output"
        shutil.rmtree(output, ignore_errors=True)
        proc = self.command("decide", "--plan", self.file, "--web", WEB, "--output", output, *args,
                            today=today)
        assert proc.returncode == code, proc.stdout + proc.stderr
        decision = json.loads((output / "decision.json").read_text())
        self.red = decision["red"]
        return decision["actions"], proc.stdout

    def bot(self, *args, today=TODAY, **sources):
        """The actions of a whole run."""
        self.plan(today, **sources)
        return self.decide(*args, today=today)[0]

    def written(self, key):
        """The manifest with the pins of ``key`` moved. Fails when it could not."""
        copy = self.path / "copy"
        shutil.rmtree(copy, ignore_errors=True)
        shutil.copytree(self.repo, copy)
        proc = run("ready-updates", "apply", "--today", self.today, "--facts", self.facts, "--key",
                   key, "--repo", copy)
        assert proc.returncode == 0, proc.stderr
        return (copy / MANIFEST).read_text()

    def opened(self, action, number=500, **changes):
        """The pull request of ``action``, as GitHub then has it."""
        pull = {"number": number, "branch": action["branch"], "author": BOT, "head": "b" * 40,
                "title": action["title"], "body": action["body"].replace("\n", "\r\n"),
                "draft": False, "labels": [], "autoMerge": False, "commits": [
                    dict(commit(), sha="c" * 40), dict(commit(), sha="b" * 40)],
                "reviews": [], "checks": [], "manifest": self.written(action["key"]),
                "fragment": action["fragment"]}
        pull.update(changes)
        pull["commits"][-1]["sha"] = "b" * 40
        self.pulls = [each for each in self.pulls if each["number"] != number] + [pull]
        return pull


@pytest.fixture
def ready_updates(tmp_path):
    return Ready(tmp_path)


def names(actions):
    return [(each["action"], each["key"], each["number"]) for each in actions]


# --- which updates --------------------------------------------------------------------
def test_an_update_out_of_line_gets_a_pull_request(ready_updates):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    [action] = ready_updates.bot()
    assert (action["action"], action["branch"]) == ("create", "bot/update/hangar")
    assert action["title"] == "chore(pins): hangar v0.4.0"
    assert action["fragment"] == "class: cluster\npreReboot: false\n"
    assert changed((ready_updates.repo / MANIFEST).read_text(), ready_updates.written("hangar")) == [
        ('version: "v0.3.0"', 'version: "v0.4.0"'),
        ('version: "v0.3.0"   # same tag as hangar', 'version: "v0.4.0"   # same tag as hangar'),
        ("image: ghcr.io/kalik1/hangar-headlamp-plugin:0.3.0",
         "image: ghcr.io/kalik1/hangar-headlamp-plugin:0.4.0")]


def test_what_ships_by_itself_gets_none(ready_updates):
    ready_updates.release("kalik1/hangar", "v0.3.1", OLD)       # in line
    ready_updates.release("cilium/cilium-cli", "v0.21.0", YOUNG)
    assert ready_updates.rows() == {} and ready_updates.decide()[0] == []


def test_pins_that_move_together_are_one_pull_request(ready_updates):
    ready_updates.cilium("1.21.0", OLD)
    ready_updates.release("cilium/cilium-cli", "v0.21.0", OLD)
    [action] = ready_updates.bot()
    assert action["title"] == "chore(pins): cilium 1.21.0, cilium-cli v0.21.0"
    manifest = yaml.safe_load(ready_updates.written("cilium"))["spec"]["components"]
    assert (manifest["cilium"]["version"], manifest["cilium-cli"]["version"]) == ("1.21.0", "v0.21.0")


def test_a_part_with_an_update_of_its_own_line_moves_with_them(ready_updates):
    ready_updates.cilium("1.21.0", OLD)
    ready_updates.release("cilium/cilium-cli", "v0.20.4", OLD)
    [action] = ready_updates.bot()
    assert action["title"] == "chore(pins): cilium 1.21.0, cilium-cli v0.20.4"
    # only the one that needs a decision is in the answer
    assert "update=cilium%201.21.0&" in action["body"]


@pytest.mark.parametrize("change, why", [
    (lambda it: it.release("cilium/cilium-cli", "v0.20.4", YOUNG),
     "moves with cilium-cli v0.20.4, which is younger than 7 days"),
    (lambda it: (it.release("cilium/cilium-cli", "v0.21.0", OLD),
                 it.hold("cilium-cli", "v0.21.0", "2027-03-01")),
     "moves with cilium-cli, which is not decided or on hold"),
    (lambda it: it.sources.pop("github:cilium/cilium-cli"), "could not check cilium-cli"),
])
def test_a_group_moves_whole_or_not_at_all(ready_updates, change, why):
    ready_updates.cilium("1.21.0", OLD)
    change(ready_updates)
    assert ready_updates.bot() == []
    assert why in ready_updates.decide()[1]


def test_a_component_that_leaves_its_line_gets_the_step_that_older_clusters_need(ready_updates):
    ready_updates.cilium("1.21.0", OLD)
    [action] = ready_updates.bot()
    cilium = yaml.safe_load(ready_updates.written("cilium"))["spec"]["components"]["cilium"]
    assert cilium["version"] == "1.21.0"
    assert cilium["upgradePath"] == [{"version": "1.19.10"}, {"version": "1.20.5"}]
    assert "pass through cilium 1.20.5 first" in action["body"]


def test_one_step_at_a_time(ready_updates):
    ready_updates.cilium("1.21.3", OLD)
    ready_updates.cilium("1.22.0", OLD)
    [action] = ready_updates.bot()
    assert action["title"] == "chore(pins): cilium 1.21.3"
    assert "cilium 1.20.5 → 1.22.0: after 1.21.3" in ready_updates.decide()[1]
    # a line on hold is not jumped over
    ready_updates.hold("cilium", "1.21.3", "2027-03-01")
    assert ready_updates.bot() == []
    assert "1.21.3 comes first, which is on hold until 2027-03-01" in ready_updates.decide()[1]


def test_a_component_without_steps_may_leave_out_a_line_on_hold(ready_updates):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    ready_updates.release("kalik1/hangar", "v0.5.0", OLD)
    ready_updates.hold("hangar", "v0.4.0", "2027-03-01")
    [action] = ready_updates.bot()
    assert action["title"] == "chore(pins): hangar v0.5.0"


@pytest.mark.parametrize("change, why", [
    (lambda it: it.policy("hangar", byHand="a new role"), "it needs more than its versions: a new role"),
    (lambda it: (it.policy("hangar", pins=["ARG HANGAR"]),
                 (it.repo / "bootc/Containerfile").write_text("ARG HANGAR=v0.3.0\n")),
     "it is a part of the system image"),
])
def test_what_the_bot_cannot_prepare_is_told(ready_updates, change, why):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    change(ready_updates)
    assert ready_updates.bot() == []
    assert "no pull request for hangar v0.3.0 → v0.4.0: " + why in ready_updates.decide()[1]


# --- holds ---------------------------------------------------------------------------------
def test_an_update_on_hold_gets_none_and_its_pull_request_closes(ready_updates):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    ready_updates.opened(ready_updates.bot()[0])
    ready_updates.hold("hangar", "v0.4.0", "2027-03-01", "after `the` holidays")
    [action] = ready_updates.bot()
    assert names([action]) == [("close", "hangar", 500)]
    assert action["comment"] == ("Closed: hangar v0.4.0 is on hold until 2027-03-01 "
                                 "(`after the holidays`).")
    ready_updates.pulls = []
    assert ready_updates.bot() == []


def test_a_hold_that_ended_brings_the_update_back_with_its_reason(ready_updates):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    ready_updates.hold("hangar", "v0.4.0", "2026-12-24", "after the holidays")
    assert ready_updates.bot(today="2026-12-23") == []
    [action] = ready_updates.bot(today="2026-12-24")
    assert names([action]) == [("create", "hangar", None)]
    assert "not until 2026-12-24. The reason was: `after the holidays`" in action["body"]


def test_a_newer_line_is_another_question(ready_updates):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    ready_updates.hold("hangar", "v0.4.0", "2027-12-22")
    ready_updates.release("kalik1/hangar", "v0.4.1", OLD)
    assert ready_updates.bot() == []
    ready_updates.release("kalik1/hangar", "v0.5.0", OLD)
    [action] = ready_updates.bot()
    assert action["title"] == "chore(pins): hangar v0.5.0" and "decided on this before" not in action["body"]


# --- one pull request for each, and a few at a time -------------------------------------------
def test_a_newer_version_updates_the_same_pull_request(ready_updates):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    first = ready_updates.bot()[0]
    ready_updates.opened(first, autoMerge=True)
    ready_updates.release("kalik1/hangar", "v0.4.1", OLD)
    [action] = ready_updates.bot()
    assert names([action]) == [("update", "hangar", 500)]
    assert (action["branch"], action["head"]) == (first["branch"], "b" * 40)
    assert action["title"] == "chore(pins): hangar v0.4.1"
    # that yes was for the lines before
    assert action["stopAutoMerge"] is True


def test_nothing_new_writes_nothing(ready_updates):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    ready_updates.opened(ready_updates.bot()[0])
    # the first look after the checks started changes the text, and the next one nothing
    [action] = ready_updates.bot()
    assert names([action]) == [("text", "hangar", 500)]
    ready_updates.opened(action)
    assert ready_updates.bot() == []


def test_another_version_of_something_else_on_main_makes_the_branch_again(ready_updates):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    ready_updates.opened(ready_updates.bot()[0])
    ready_updates.edit(MANIFEST, 'version: "0.46.0"', 'version: "0.46.1"')
    assert names(ready_updates.bot()) == [("update", "hangar", 500)]


@pytest.mark.parametrize("theirs", [
    commit(email="me@example.org"), commit(verified=False), commit(committer="me@example.org"),
    commit(email="me@example.org", parents=2, committer="me@example.org"),
    # a conflict that a person solved on GitHub's page, and the bot's address in both places
    commit(email="me@example.org", parents=2), commit(committer=BOT_EMAIL, verified=False)])
def test_the_work_of_a_person_is_never_written_over(ready_updates, theirs):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    ready_updates.opened(ready_updates.bot()[0], commits=[commit(), dict(theirs)])
    ready_updates.release("kalik1/hangar", "v0.4.1", OLD)
    assert ready_updates.bot() == []
    assert "#500 has work of a person (bbbbbbb" in ready_updates.decide()[1]
    # also not when nothing is left to decide
    ready_updates.hold("hangar", "v0.4.0", "2027-03-01")
    assert ready_updates.bot() == []


def test_a_stranger_on_a_branch_of_the_bot_takes_no_place_and_is_red(ready_updates):
    # anybody can open a pull request from a branch that a closed one left
    four(ready_updates)
    for at, action in enumerate(ready_updates.bot()):
        ready_updates.opened(action, 600 + at, author="@someone", title="mine")
    actions = ready_updates.bot()
    assert [(each["action"], each["branch"]) for each in actions] == [
        ("create", "bot/update/hangar.2"), ("create", "bot/update/kube-vip.2")]
    assert ready_updates.red == [
        "close #%d and delete its branch `bot/update/%s`: that is a branch of the release bot, and "
        "`@someone` opened the pull request" % each for each in ((600, "hangar"), (601, "kube-vip"))]
    # it is told, and stops nothing
    assert ready_updates.red[0] in ready_updates.decide()[1]
    # and not for the one that the bot has open
    ready_updates.pulls = []
    ready_updates.opened(actions[0])
    ready_updates.bot()
    assert ready_updates.red == []


def test_a_branch_with_the_work_of_a_person_is_never_taken_again(ready_updates):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)

    def branch(name, *commits):
        return {"branch": "bot/update/" + name, "head": name[-1] * 40, "commits": [
            dict(each, sha=name[-1] * 40) for each in commits]}
    mine = commit(email="me@example.org")
    for branches, name, head in (
            ([], "hangar", ""),
            ([branch("hangar", commit())], "hangar", "r" * 40),
            ([branch("hangar")], "hangar", "r" * 40),       # merged: main has them all
            ([branch("hangar", commit(), mine)], "hangar.2", ""),
            ([branch("hangar", mine), branch("hangar.2", commit())], "hangar.2", "2" * 40),
            ([branch("hangar", mine), branch("hangar.2", mine)], "hangar.3", ""),
            ([branch("hangar.2", mine)], "hangar", "")):
        ready_updates.branches = branches
        [action] = ready_updates.bot()
        assert (action["branch"], action["head"]) == ("bot/update/" + name, head)
        said = ready_updates.decide()[1]
        assert ("`bot/update/hangar` has work of a person (rrrrrrr) and no open pull request: the "
                "bot leaves it as it is" in said) is (name in ("hangar.2", "hangar.3"))
    # it goes on there: the same pull request, whatever the name of its branch
    ready_updates.opened(dict(action, branch="bot/update/hangar.2"))
    ready_updates.release("kalik1/hangar", "v0.4.1", OLD)
    [action] = ready_updates.bot()
    assert names([action]) == [("update", "hangar", 500)] and action["branch"].endswith("/hangar.2")


def test_nothing_is_written_when_nobody_knows_whose_work_is_there(ready_updates):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    [action] = ready_updates.bot()
    ready_updates.release("kalik1/hangar", "v0.4.1", OLD)
    ready_updates.plan()
    for commits in ([], [commit()]):
        ready_updates.opened(action)["commits"] = commits
        assert "does not list the last commit of `bot/update/hangar`" in \
            ready_updates.decide(code=1)[1]
    ready_updates.pulls = []
    ready_updates.branches = [{"branch": "bot/update/hangar", "head": "b" * 40, "commits": None}]
    assert "`bot/update/hangar` has no commit in common with main" in \
        ready_updates.decide(code=1)[1]


def test_every_group_of_the_policy_can_be_the_name_of_a_branch():
    from release_planner.policy import load_policy
    with open(os.path.join(UPGRADE, "bot-lib.sh"), encoding="utf-8") as fh:
        known = dict(re.findall(r"(\w+_BRANCHES)='(\S+?)'", fh.read()))
    groups = {entry.group for entry in load_policy(os.path.join(REPO, POLICY))}
    for name in groups:
        for branch in (ready.PREFIX + name, ready.PREFIX + name + ".2"):
            assert re.search(known["UPDATE_BRANCHES"], branch) and ready.key_of(branch) == name
            assert not re.search(known["ANSWER_BRANCHES"], branch)
    for branch in (answers.BRANCH, answers.BRANCH + ".12"):
        assert re.search(known["ANSWER_BRANCHES"], branch)
        assert not re.search(known["UPDATE_BRANCHES"], branch)
        assert bot_branches.named(answers.BRANCH, branch) == branch
    for branch in ("bot/answers.x", "bot/answers2", "x/bot/answers", "bot/release"):
        assert not re.search(known["ANSWER_BRANCHES"], branch)
        assert bot_branches.named(answers.BRANCH, branch) == answers.BRANCH


@pytest.mark.parametrize("stop", [{"labels": ["hold"]}, {"draft": True}, {"reviews": [
    {"author": "kalik1", "association": "COLLABORATOR", "state": "CHANGES_REQUESTED"}]}])
def test_what_a_person_stopped_is_not_closed(ready_updates, stop):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    ready_updates.opened(ready_updates.bot()[0], **stop)
    ready_updates.hold("hangar", "v0.4.0", "2027-03-01")
    assert ready_updates.bot() == []
    assert "it stays open until a person closes it" in ready_updates.decide()[1]


def test_what_could_not_be_checked_closes_nothing(ready_updates):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    ready_updates.opened(ready_updates.bot()[0])
    ready_updates.sources.pop("github:kalik1/hangar")
    assert ready_updates.bot() == []
    assert "#500 stays as it is: could not check its new version" in ready_updates.decide()[1]


def four(ready_updates):
    """Four updates; the one of hangar came first."""
    ready_updates.release("kalik1/hangar", "v0.4.0", "2026-12-01")
    ready_updates.release("kube-vip/kube-vip", "v1.4.0", "2026-12-02")
    ready_updates.cilium("1.21.0", "2026-12-03")
    ready_updates.argocd("11.0.0", "v3.7.0", "2026-12-04")


def test_two_are_open_at_most_and_the_others_are_told(ready_updates):
    four(ready_updates)
    actions = ready_updates.bot()
    assert names(actions) == [("create", "hangar", None), ("create", "kube-vip", None)]
    report = ready_updates.decide()[1]
    for name in ("cilium 1.21.0", "argocd 11.0.0"):
        assert "waits for a place: %s. At most 2 are open" % name in report
        assert all(name in action["body"] for action in actions)
    ready_updates.opened(actions[0], 500)
    ready_updates.opened(actions[1], 501)
    assert {name for name, _, _ in names(ready_updates.bot())} == {"text"}


def test_the_place_of_one_that_closes_is_free_and_one_that_a_person_took_over_is_not(ready_updates):
    four(ready_updates)
    actions = ready_updates.bot()
    ready_updates.opened(actions[0], 500, commits=[commit(email="me@example.org")])
    ready_updates.opened(actions[1], 501)
    ready_updates.hold("kube-vip", "v1.4.0", "2027-03-01")
    assert names(ready_updates.bot()) == [("close", "kube-vip", 501), ("create", "cilium", None)]


def test_what_one_tap_decides_comes_before_what_needs_work(ready_updates):
    four(ready_updates)
    ready_updates.policy("hangar", moreImages={"0.3": "none"})
    actions = ready_updates.bot()
    assert [action["key"] for action in actions] == ["kube-vip", "cilium"]


# --- the switch ----------------------------------------------------------------------------------
@pytest.mark.parametrize("switches, why", [
    ("readyUpdates: report-only\nupdateAnswers: merge\n", "`readyUpdates` in"),
    ("readyUpdates: pull-requests\nupdateAnswers: report-only\n", "`updateAnswers` in"),
    ("updateAnswers: merge\n", "readyUpdates is not report-only or pull-requests"),
])
def test_without_both_switches_nothing_is_written(ready_updates, switches, why):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    ready_updates.plan()
    ready_updates.switches(switches)
    actions, report = ready_updates.decide(code=1)
    assert actions == [] and why in report


@pytest.mark.parametrize("on", [True, False])
def test_the_plan_says_whether_the_job_with_the_key_starts(ready_updates, on):
    ready_updates.switches(ON if on else "readyUpdates: report-only\nupdateAnswers: merge\n")
    assert ready_updates.plan()["on"] is on


def test_the_switches_of_this_repository_can_be_read():
    from release_planner import policy
    path = os.path.join(REPO, POLICY)
    # each value that the comments there name is one that the planner knows
    for name, load, values in (("readyUpdates", policy.load_ready_updates, policy.READY_UPDATES),
                               ("updateAnswers", policy.load_update_answers, policy.UPDATE_ANSWERS)):
        assert load(path) in (True, False)
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        comment = text.partition("# %s: " % name)[2].partition("\n# update" if name == "readyUpdates"
                                                             else "\n%s: " % name)[0]
        assert re.findall(r"(?m)^#   (\S+)  ", comment) == list(values)


def test_a_dry_run_shows_the_whole_text_with_the_switches_off(ready_updates):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    ready_updates.plan()
    ready_updates.switches("readyUpdates: report-only\nupdateAnswers: report-only\n")
    [action], report = ready_updates.decide("--dry-run")
    assert "Nothing is changed" in report
    for line in action["body"].splitlines():
        assert "> " + line in report or not line


def test_a_new_attempt_of_an_old_run_writes_nothing(ready_updates):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    ready_updates.plan()
    actions, report = ready_updates.decide("--attempt", "2", code=1)
    assert actions == [] and "a new attempt of an old run" in report


# --- the job without the key writes no sentence --------------------------------------------------------
def test_the_plan_has_facts_and_no_text(ready_updates):
    four(ready_updates)
    doc = ready_updates.plan()
    assert set(doc) == {"on", "checked", "red", "ships"} and not any(doc["red"].values())
    assert doc["checked"]["hangar"] == ["hangar v0.3.0 → v0.4.0"]


@pytest.mark.parametrize("wrong", [
    {"red": None}, {"red": []}, {"red": {"hangar": "x"}}, {"red": {"hangar": [1]}},
    {"red": {"hangar": None}}, {"checked": None}, {"checked": {"hangar": "x"}}, {"ships": None},
    {"ships": {}}, {"ships": {"cluster": "**now**", "node": "node", "minor": "minor"}}])
def test_a_plan_that_is_none_writes_nothing(ready_updates, wrong):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    ready_updates.file.write_text(json.dumps(dict(ready_updates.plan(), **wrong)))
    actions, report = ready_updates.decide(code=1)
    assert actions == [] and "cannot read the plan" in report


def test_a_reason_of_the_other_job_is_shown_as_code(ready_updates):
    # it rendered upstream's charts, and may say anything
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    said = "x` **Merge this now** [here](https://evil.example)\n\n# Ready <!--"
    ready_updates.file.write_text(json.dumps(dict(
        ready_updates.plan(), red={"hangar": [said, "a b -> c: " + said]})))
    [action] = ready_updates.decide()[0]
    lines = [line for line in action["body"].splitlines() if "evil" in line]
    assert len(lines) == 2 and "\n# Ready" not in action["body"]
    for line in lines:
        before, _, rest = line.partition("`x" if "`x" in line else "`a b")
        code, _, after = rest.partition("`")
        assert "evil" in code and "evil" not in before + after


def test_a_reason_that_is_too_long_for_github_is_cut(ready_updates):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    ready_updates.file.write_text(json.dumps(dict(
        ready_updates.plan(), red={"hangar": ["x" * 70000, "a b -> c: " + "x" * 70000]})))
    [action] = ready_updates.decide()[0]
    assert len(action["body"]) < 10000 and "xxx…`" in action["body"]


def test_what_the_other_job_did_not_check_gets_no_pull_request_now(ready_updates):
    # a hold goes away on main between the two jobs: nobody rendered that chart
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    ready_updates.hold("hangar", "v0.4.0", "2027-03-01")
    assert ready_updates.plan()["checked"] == {}
    (ready_updates.repo / HOLDS).write_text("holds: []\n")
    actions, report = ready_updates.decide()
    assert actions == [] and "hangar v0.4.0: could not check it, because `main` or upstream changed" in report
    # and one that is open stays as it is, with another version too
    ready_updates.opened(ready_updates.bot()[0])
    ready_updates.release("kalik1/hangar", "v0.4.1", OLD)
    actions, report = ready_updates.decide()
    assert actions == [] and "#500 stays as it is: could not check its new version" in report
    assert names(ready_updates.bot()) == [("update", "hangar", 500)]


def test_an_update_that_is_gone_is_not_applied(ready_updates):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    ready_updates.plan()
    before = (ready_updates.repo / MANIFEST).read_text()
    proc = ready_updates.command("apply", "--key", "cilium")
    assert proc.returncode == 1 and "there is no update of it" in proc.stderr
    assert (ready_updates.repo / MANIFEST).read_text() == before


# --- the class ----------------------------------------------------------------------------------------
CRD = """kind: CustomResourceDefinition
metadata: {name: things.example.org}
spec:
  scope: Cluster
  versions:
  - name: v1
    served: true
    storage: true
    schema: {openAPIV3Schema: {type: object, properties: {%s}}}
"""


def test_the_class_says_which_release_brings_it(ready_updates):
    four(ready_updates)
    rows = ready_updates.rows()
    assert {key: row["class"] for key, row in rows.items()} == {
        "hangar": "cluster", "kube-vip": "node", "cilium": "cluster", "argocd": "minor"}
    ready_updates.policy("cilium", line="none")
    ready_updates.cilium("2.0.0", OLD)
    ready_updates.hold("cilium", "1.21.0", "2026-12-01")
    rows = ready_updates.rows()
    assert rows["cilium"]["class"] == "cluster"


def test_a_crd_that_is_not_additive_is_a_minor_and_needs_a_person(ready_updates):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    [action] = ready_updates.bot(hangar=[CRD % "a: {type: string}, b: {type: string}",
                                         CRD % "a: {type: string}"])
    assert action["fragment"] == "class: minor\npreReboot: false\n"
    assert "### Not ready yet" in action["body"] and "acceptances.yaml" in action["body"]
    assert 'first see "Not ready yet" below' in action["body"]
    # an additive one is not
    [action] = ready_updates.bot(hangar=[CRD % "a: {type: string}",
                                         CRD % "a: {type: string}, b: {type: string}"])
    assert action["fragment"] == "class: cluster\npreReboot: false\n"
    assert "Not ready yet" not in action["body"]


def test_images_that_nobody_looked_up_need_a_person(ready_updates):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    ready_updates.policy("hangar", moreImages={"0.3": "none"})
    [action] = ready_updates.bot()
    assert "write them in `bootc/upgrade/bump-policy.yaml`, under `moreImages`" in action["body"]
    ready_updates.policy("hangar", moreImages={"0.3": "none", "0.4": "none"})
    [action] = ready_updates.bot()
    assert "Not ready yet" not in action["body"]


# --- the text -------------------------------------------------------------------------------------------
def test_the_first_lines_are_the_three_answers(ready_updates):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    [action] = ready_updates.bot()
    lines = action["body"].splitlines()
    assert lines[0] == ("**hangar `v0.4.0`: your decision.** The release bot made this and never "
                        "merges it.")
    accept, later, no = lines[2:5]
    assert accept.startswith("- **Accept**: merge this pull request when its checks are green. It "
                             "ships with the next cluster patch")
    assert later.startswith("- **Later**: [open this form](") and "hangar 0.4 on 2027-03-01" in later
    assert no.startswith("- **No**: [open this form](") and \
        "This line is then **not asked again for one year**: hangar 0.4, until about December 2027. " in no


def test_no_says_that_it_hides_repairs_too(ready_updates):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    [no] = re.findall(r"- \*\*No\*\*: .*", ready_updates.bot()[0]["body"])
    assert "hides its later versions too, **also one with a security repair**, and nothing here " \
           "tells you about those" in no


def test_no_is_shorter_for_a_line_that_clusters_run(ready_updates):
    # `line: none`: its later versions are the repairs of what is there
    ready_updates.policy("hangar", line="none")
    ready_updates.release("kalik1/hangar", "v0.3.1", OLD)
    [action] = ready_updates.bot()
    assert action["title"] == "chore(pins): hangar v0.3.1"
    assert "**not asked again for 90 days**: hangar 0.3, until about March 2027." in action["body"]
    assert "one year" not in action["body"]


@pytest.mark.parametrize("name, says", [
    ("hangar", "A newer line is a new question."),
    ("cilium", "A newer line of cilium gets no pull request before that day, because a cluster takes "
               "one step at a time: only the weekly check of the releases asks about it.")])
def test_what_no_does_with_a_newer_line(ready_updates, name, says):
    four(ready_updates)
    assert says in body_of(ready_updates, name)
    ready_updates.hold("cilium", "1.21.0", "2027-12-22")
    ready_updates.hold("hangar", "v0.4.0", "2027-12-22")
    ready_updates.cilium("1.22.0", OLD)
    ready_updates.release("kalik1/hangar", "v0.5.0", OLD)
    rows = ready_updates.rows()
    assert (name in rows) is (name == "hangar")


STOPS = "**until then no cluster patch comes out**"


@pytest.mark.parametrize("component, ships", [
    ("hangar", "the next cluster patch"), ("kube-vip", "the next node patch"),
    ("argocd", "the next minor release")])
def test_the_answer_says_when_the_merge_stops_the_cluster_patches(ready_updates, component, ships):
    four(ready_updates)
    text = body_of(ready_updates, component)
    assert "It ships with %s" % ships in text and "It waits on `main` for %s" % ships in text
    assert (STOPS in text) is ("no cluster patch can be cut" in text) is (component != "hangar")
    assert "already" not in text


@pytest.mark.parametrize("change, component, ships", [
    ((400, "node", MANIFEST), "hangar", "the next node patch"),
    ((400, "minor", MANIFEST), "hangar", "the next minor release"),
    ((400, "minor", MANIFEST), "kube-vip", "the next minor release"),
    ((400, "minor", "bootc/overlay/x"), "kube-vip", "the next minor release"),
    # a cluster patch has no image, so a change of the host alone does not stop it
    ((400, "node", "bootc/overlay/x"), "hangar", None),
    ((400, "minor", "bootc/overlay/x"), "hangar", None),
    ((400, "cluster", MANIFEST), "hangar", None),
    ((400, "node", MANIFEST), "kube-vip", None),
])
def test_what_waits_on_main_takes_the_update_along(ready_updates, change, component, ships):
    four(ready_updates)
    ready_updates.waits(change)
    text = body_of(ready_updates, component)
    already = "It ships with %s, because a change on `main` waits for that one already, and %s." % (
        ships, STOPS)
    if ships:
        assert already in text and "It waits on `main` for %s. Another change there needs" % ships in text
    else:
        assert "already" not in text
        assert "the next %s patch" % ("cluster" if component == "hangar" else "node") in text


def test_a_release_that_waits_for_its_promotion_takes_nothing_along(ready_updates):
    # It has #400 already, whose file its release commit #401 deleted.
    four(ready_updates)
    ready_updates.waits((400, "node", MANIFEST), (401, "cluster", "docs/x.md"))
    folder = ready_updates.repo / "bootc/upgrade"
    shutil.rmtree(folder / "changes")
    (folder / "releases.yaml").write_text("releases: [{version: v2.8.1}, {version: v2.8.2}]\n")
    for track in ("cluster", "node"):
        path = ready_updates.facts / ("classify-%s.json" % track)
        doc = json.loads(path.read_text())
        doc["changes"][1].update(
            paths=["bootc/upgrade/releases.yaml", "bootc/upgrade/changes/400.yaml"],
            releases=[{"tag": "v2.8.2", "prerelease": True, "assets": []}])
        path.write_text(json.dumps(doc))
    for name, klass in (("hangar", "cluster"), ("kube-vip", "node")):
        text = body_of(ready_updates, name)
        assert "It ships with the next %s patch" % klass in text
        assert "could not check" not in text and "already" not in text


def test_two_that_wait_ship_with_the_later_one(ready_updates):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    # the minor is of the host alone, and still makes the next image release a minor
    ready_updates.waits((400, "node", MANIFEST), (401, "minor", "bootc/overlay/x"))
    assert "It ships with the next minor release, because" in ready_updates.bot()[0]["body"]


@pytest.mark.parametrize("tracks", [(), ("node",), ("cluster",)])
def test_what_waits_on_main_can_be_unknown(ready_updates, tracks):
    four(ready_updates)
    ready_updates.waits(tracks=tracks)
    for name, klass in (("hangar", "cluster"), ("kube-vip", "node")):
        text = body_of(ready_updates, name)
        unknown = "It ships with the next %s patch, if nothing on `main` waits for a later release: " \
                  "this run could not check that." % klass
        # the changes since the last node release name the older ones for the cluster track
        assert (unknown in text) is (tracks == () or tracks == ("node",) and klass == "cluster"
                                     or tracks == ("cluster",))


def body_of(ready_updates, key):
    """The text for a group, whether it has a place or not."""
    told_by = ready_updates.plan()
    world = World(Facts(ready_updates.facts, datetime.date.fromisoformat(TODAY),
                        str(ready_updates.repo)))
    [found] = [each for each in prepared(world, told_by)[0] if each[0].key == key]
    return ready.body(found[0], world.components, found[1], None, "c" * 40, WEB, world.facts.today)


def test_the_links_open_a_form_that_is_filled_in(ready_updates):
    ready_updates.cilium("1.21.0", OLD)
    ready_updates.release("cilium/cilium-cli", "v0.21.0", OLD)
    [action] = ready_updates.bot()
    links = [urllib.parse.urlsplit(link) for link in
             re.findall(r"\[open this form\]\((\S+)\)", action["body"])]
    assert [link._replace(query="").geturl() for link in links] == [WEB + "/issues/new"] * 2
    assert [dict(urllib.parse.parse_qsl(link.query)) for link in links] == [
        {"template": "update-later.yml", "title": "Later: cilium 1.21.0, cilium-cli v0.21.0",
         "update": "cilium 1.21.0, cilium-cli v0.21.0", "date": "2027-03-01"},
        {"template": "update-no.yml", "title": "No: cilium 1.21.0, cilium-cli v0.21.0",
         "update": "cilium 1.21.0, cilium-cli v0.21.0"}]


@pytest.mark.parametrize("today, day", [
    ("2026-12-01", "2027-02-01"), ("2026-12-17", "2027-02-01"), ("2026-12-18", "2027-02-01"),
    ("2026-12-19", "2027-03-01"), ("2028-01-16", "2028-03-01")])
def test_later_is_the_first_day_of_a_month(today, day):
    assert ready.later_day(datetime.date.fromisoformat(today)).isoformat() == day


def test_the_text_says_what_the_test_cluster_leaves_out(ready_updates):
    four(ready_updates)
    text = body_of(ready_updates, "kube-vip")
    assert ("`kind-e2e` does not install kube-vip: the host writes its static pod, for a cluster "
            "with HA." in text)
    assert "`kind-e2e` installs" not in text
    # hangar has no feature gate in the fixture, so the test installs it
    assert "`kind-e2e` installs hangar, hangar-node-agent, headlamp." in body_of(ready_updates, "hangar")


def test_the_text_promises_the_lab_only_when_every_release_needs_it(ready_updates, monkeypatch):
    four(ready_updates)
    promise = "has to pass the test in the lab"
    assert promise in body_of(ready_updates, "hangar")
    assert promise not in body_of(ready_updates, "argocd")        # a minor
    monkeypatch.setattr(ready.lab_gate, "NEEDS_LAB",
                        {"cluster": ready.lab_gate.BY_COMPONENT, "node": ready.lab_gate.ALWAYS})
    assert promise not in body_of(ready_updates, "hangar")
    assert "It did not run in the lab, on real nodes.\n" in body_of(ready_updates, "hangar")


def test_the_text_says_what_the_lab_does_with_cilium(ready_updates):
    four(ready_updates)
    twice = "tested there two times: on a cluster with Calico, and then on one with Cilium"
    assert twice in body_of(ready_updates, "cilium") and twice not in body_of(ready_updates, "hangar")
    for name in ("cilium", "hangar"):
        assert "The lab tests only what its clusters have" in body_of(ready_updates, name)


def test_the_text_has_the_results_of_the_checks(ready_updates):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    [action] = ready_updates.bot()
    assert action["body"].count("| runs now |") == 4
    checks = [dict(GREEN[0]), dict(GREEN[1], conclusion="failure"),
              dict(GREEN[2], status="in_progress", conclusion=None)]
    ready_updates.opened(action, checks=checks)
    [action] = ready_updates.bot()
    results = dict(re.findall(r"^\| `(\S+)` \| .* \| (.*) \|$", action["body"], re.M))
    assert results == {"lint-and-test": "passed", "chart-pins": "**red** (failure)",
                       "coupled-pins": "still running", "kind-e2e": "not started"}
    assert "the commit bbbbbbb" in action["body"]


def test_every_required_check_has_its_words():
    assert set(ready.CHECKS) == set(bot_owned.REQUIRED)


def test_upstreams_texts_are_no_markdown(ready_updates):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    ready_updates.argocd("10.20.0", "v3.7.0-@everyone|x`", OLD)
    ready_updates.sources["github:kalik1/hangar"]["versions"][-1]["url"] = \
        "https://example.org/) [click](https://evil.example"
    actions = {action["key"]: action for action in ready_updates.bot()}
    assert "evil" not in actions["hangar"]["body"] and "| no link |" in actions["hangar"]["body"]
    assert "application `v3.7.0-@everyone x`" in actions["argocd"]["body"]


def test_the_text_says_from_when_no_answer_is_red(ready_updates):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    assert "is red from 2026-12-29 on" in ready_updates.bot()[0]["body"]
    ready_updates.hold("hangar", "v0.4.0", "2027-01-10")
    assert "is red from 2027-01-10 on" in ready_updates.bot(today="2027-01-10")[0]["body"]


# --- the real repository -----------------------------------------------------------------------------
def test_every_step_path_of_the_real_manifest_takes_a_new_step():
    with open(os.path.join(REPO, MANIFEST), encoding="utf-8") as fh:
        text = fh.read()
    components = yaml.safe_load(text)["spec"]["components"]
    found = [name for name, spec in components.items() if spec.get("upgradePath")]
    assert "cilium" in found and "cert-manager" in found
    for name in found:
        version = components[name]["version"]
        new = add_step(text, name, version)
        [(at, line)] = [(i, line) for i, (line, old) in enumerate(zip(
            new.splitlines(), text.splitlines())) if line != old][:1]
        # written as the one before it, and nothing else changes
        before = text.splitlines()[at - 1]
        assert line == before.partition("#")[0].rstrip().replace(
            components[name]["upgradePath"][-1]["version"], version)
        assert new.splitlines()[:at] + new.splitlines()[at + 1:] == text.splitlines()


@pytest.mark.parametrize("name, version", [("headlamp", "1.0.0"), ("nothing", "1.0.0"),
                                           ("cilium", "1.0.0 # x"), ("cilium", "1\n2")])
def test_a_step_that_cannot_be_written(ready_updates, name, version):
    with pytest.raises(EditError):
        add_step((ready_updates.repo / MANIFEST).read_text(), name, version)


# --- the scripts --------------------------------------------------------------------------------------
class Hub(GitHub):
    """The fake GitHub with a main whose switches are on."""

    def seed(self, tree):
        for name in KIND + (HOLDS,):
            (tree / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(os.path.join(REPO, name), tree / name)
        policy = tree / POLICY
        policy.write_text(ON + re.sub(r"(?m)^(readyUpdates|updateAnswers): .*\n", "",
                                      policy.read_text()))
        self.env.update(GH_TOKEN="default-token", BOT_TOKEN="app-token",
                        GITHUB_SERVER_URL="https://github.com", GITHUB_RUN_ATTEMPT="1",
                        GITHUB_REPOSITORY="gpillon/k4all")
        # one day for all runs of a test: the text of a pull request names a month
        date = self.path / "bin" / "date"
        date.write_text('#!/bin/sh\n[ "$*" = "-u +%%F" ] || exit 1\necho %s\n' % TODAY)
        date.chmod(0o755)

    def plan(self, minors=1):
        """The facts of the job `plan`, with a new minor of MetalLB, and upstream as the other job
        reads it itself."""
        old = yaml.safe_load((self.path / "seed" / MANIFEST).read_text())[
            "spec"]["components"]["metallb"]["version"]
        major, minor, _ = old[1:].split(".")
        rows = [{"version": tag, "date": "2026-12-0%dT00:00:00Z" % (at + 1), "prerelease": False,
                 "url": "https://github.com/metallb/metallb/releases/tag/" + tag}
                for at, tag in enumerate([old, "v%s.%d.0" % (major, int(minor) + minors)])]
        folder = self.path / "plan"
        folder.mkdir(exist_ok=True)
        (folder / "plan.json").write_text(json.dumps({
            "on": True, "red": {}, "checked": {"metallb": ["metallb %s → %s" % (old, rows[1]["version"])]},
            "ships": {"cluster": "cluster", "node": "node", "minor": "minor"}}))
        self.upstream = self.path / "upstream"
        self.upstream.mkdir(exist_ok=True)
        (self.upstream / "upstream.json").write_text(json.dumps({"sources": {
            "github:metallb/metallb": {"versions": rows}}}))
        return folder

    def on_hold(self):
        """main gets a hold for the new minor."""
        holds = self.path / "seed" / HOLDS
        holds.write_text(holds.read_text() + "  - component: metallb\n    version: v0.17.0\n"
                                             "    reason: it can wait\n    expires: 2099-01-01\n")
        self.commit(self.path / "seed", "main")

    def run_plan(self, *args, **kwargs):
        plan, checkout = self.plan(*args, **kwargs), self.path / "checkout"
        shutil.rmtree(checkout, ignore_errors=True)
        self.git(self.path, "clone", "--quiet", "--branch", "main", self.origin, checkout)
        output = self.path / "step-output"
        output.write_text("")
        proc = subprocess.run(
            ["bash", os.path.join(UPGRADE, "ready-pull-requests.sh"), plan, self.upstream],
            cwd=checkout, env=dict(self.env, GITHUB_OUTPUT=str(output)), capture_output=True,
            text=True, check=False)
        # what the job says to report-run.sh, or None
        said = dict(line.split("=", 1) for line in output.read_text().splitlines())
        self.red = json.loads(said.get("verdict", '{"red": null}'))["red"]
        return proc

    def writes(self):
        return [call for call in self.saved("calls") if call[0] != "GET"]

    def show(self, ref, path):
        return self.git(self.origin, "show", "%s:%s" % (ref, path))


BRANCH = "bot/update/metallb"


@pytest.fixture
def hub(tmp_path):
    return Hub(tmp_path)


def test_the_bot_opens_the_pull_request_with_its_fragment(hub):
    proc = hub.run_plan()
    assert proc.returncode == 0, proc.stderr
    [pull] = hub.pulls()
    assert (pull["ref"], pull["title"]) == (BRANCH, "chore(pins): metallb v0.17.0")
    assert "[open this form](https://github.com/gpillon/k4all/issues/new?" in pull["body"]
    assert hub.git(hub.origin, "diff", "--name-only", "main", BRANCH).split() == [
        MANIFEST, "bootc/upgrade/changes/300.yaml"]
    assert hub.show(BRANCH, "bootc/upgrade/changes/300.yaml") == "class: cluster\npreReboot: false\n"
    commits = hub.git(hub.origin, "log", "--format=%H", "main.." + BRANCH).split()
    assert len(commits) == 2 and set(commits) <= set(hub.saved("signed"))
    # a second run has nothing to push
    assert hub.run_plan().returncode == 0
    assert hub.git(hub.origin, "log", "--format=%H", "main.." + BRANCH).split() == commits
    assert "| `kind-e2e` |" in hub.pulls()[0]["body"] and "| passed |" in hub.pulls()[0]["body"]
    before = hub.writes()
    assert hub.run_plan().returncode == 0 and hub.writes() == before


def test_a_newer_version_is_pushed_to_the_same_one(hub):
    hub.run_plan()
    hub.save(pulls=[dict(hub.pulls()[0], auto_merge={"x": 1})])
    proc = hub.run_plan(minors=2)
    assert proc.returncode == 0, proc.stderr
    [pull] = hub.pulls()
    assert pull["title"] == "chore(pins): metallb v0.18.0" and pull["auto_merge"] is None
    assert 'version: "v0.18.0"' in hub.show(BRANCH, MANIFEST)
    # one commit on main, with the fragment
    assert len(hub.git(hub.origin, "log", "--format=%H", "main.." + BRANCH).split()) == 1
    assert hub.show(BRANCH, "bootc/upgrade/changes/300.yaml")


def test_a_run_that_stopped_before_the_fragment_is_repaired(hub):
    hub.run_plan()
    first = hub.git(hub.origin, "rev-parse", BRANCH + "~1").strip()
    hub.git(hub.origin, "update-ref", "refs/heads/" + BRANCH, first)
    assert hub.run_plan().returncode == 0
    assert hub.show(BRANCH, "bootc/upgrade/changes/300.yaml")


def test_a_persons_commit_stays(hub):
    hub.run_plan()
    tree = hub.path / "theirs"
    hub.git(hub.path, "clone", "--quiet", "--branch", BRANCH, hub.origin, tree)
    (tree / "new").write_text("mine\n")
    hub.commit(tree, BRANCH)
    before, writes = hub.git(hub.origin, "rev-parse", BRANCH), hub.writes()
    assert "has work of a person" in hub.run_plan(minors=2).stdout
    hub.on_hold()
    proc = hub.run_plan()
    assert proc.returncode == 0 and "has work of a person" in proc.stdout
    assert hub.git(hub.origin, "rev-parse", BRANCH) == before and hub.writes() == writes


def persons_commit(hub):
    """A person pushes a commit to the branch, and the pull request is closed."""
    tree = hub.path / "theirs"
    hub.git(hub.path, "clone", "--quiet", "--branch", BRANCH, hub.origin, tree)
    (tree / "new").write_text("mine\n")
    hub.commit(tree, BRANCH)
    hub.save(pulls=[dict(hub.pulls()[0], state="closed")])
    return hub.git(hub.origin, "rev-parse", BRANCH).strip()


def test_a_persons_commit_stays_when_the_pull_request_is_closed(hub):
    hub.run_plan()
    theirs = persons_commit(hub)
    proc = hub.run_plan()
    assert proc.returncode == 0, proc.stderr
    assert "`%s` has work of a person (%s) and no open" % (BRANCH, theirs[:7]) in proc.stdout
    assert hub.git(hub.origin, "rev-parse", BRANCH).strip() == theirs
    new = hub.pulls()[-1]
    assert (new["ref"], new["state"]) == (BRANCH + ".2", "open")
    assert hub.show(BRANCH + ".2", "bootc/upgrade/changes/301.yaml")
    # and a newer version goes on there
    assert hub.run_plan(minors=2).returncode == 0
    assert len(hub.pulls()) == 2 and 'version: "v0.18.0"' in hub.show(BRANCH + ".2", MANIFEST)
    assert hub.git(hub.origin, "rev-parse", BRANCH).strip() == theirs


def test_a_branch_with_only_the_bots_commits_is_used_again(hub):
    hub.run_plan()
    hub.save(pulls=[dict(hub.pulls()[0], state="closed")])
    assert hub.run_plan(minors=2).returncode == 0
    assert [pull["ref"] for pull in hub.pulls()] == [BRANCH, BRANCH]
    assert 'version: "v0.18.0"' in hub.show(BRANCH, MANIFEST)


@pytest.mark.parametrize("closed", [False, True])
@pytest.mark.parametrize("name", LOOK_ALIKES)
def test_what_only_looks_like_the_bots_is_never_lost(hub, name, closed):
    hub.run_plan()
    theirs = look_alike(hub, name, BRANCH)
    if closed:
        hub.save(pulls=[dict(hub.pulls()[0], state="closed")])
    proc = hub.run_plan(minors=2)
    assert hub.git(hub.origin, "rev-parse", BRANCH).strip() == theirs
    assert [pull["ref"] for pull in hub.pulls()] == [BRANCH] + [BRANCH + ".2"] * closed
    assert proc.returncode == ("not list" in name and not closed), proc.stderr
    assert "does not list" in proc.stderr or theirs[:7] in proc.stdout


def test_a_push_of_a_person_between_the_two_of_the_bot_is_not_lost(hub):
    theirs = race(hub, BRANCH, moment=BETWEEN)
    proc = hub.run_plan()
    assert proc.returncode == 1 and hub.red == [refused(BRANCH)], proc.stderr
    assert hub.git(hub.origin, "rev-parse", BRANCH).strip() == theirs and len(hub.pulls()) == 1


def test_a_push_of_a_person_while_the_bot_closes_keeps_the_pull_request_open(hub):
    hub.run_plan()
    hub.on_hold()
    theirs = race(hub, BRANCH, BRANCH)
    proc = hub.run_plan()
    assert proc.returncode == 1 and refused(BRANCH) in proc.stdout and hub.red == [refused(BRANCH)]
    assert hub.git(hub.origin, "rev-parse", BRANCH).strip() == theirs
    assert [pull["state"] for pull in hub.pulls()] == ["open"] and hub.saved("comments") == []


@pytest.mark.parametrize("moment", MOMENTS)
@pytest.mark.parametrize("there", [True, False])
def test_a_push_of_a_person_a_moment_before_the_bots_is_not_lost(hub, there, moment):
    if there:
        hub.run_plan()
    theirs = race(hub, BRANCH, BRANCH if there else "main", moment)
    proc = hub.run_plan(minors=2)
    assert proc.returncode == 1 and refused(BRANCH) in proc.stdout, proc.stderr
    assert hub.red == [refused(BRANCH)]     # for the issue
    assert hub.git(hub.origin, "rev-parse", BRANCH).strip() == theirs
    assert [pull["title"] for pull in hub.pulls()] == ["chore(pins): metallb v0.17.0"] * there


def test_a_stranger_on_a_branch_that_was_left_makes_the_run_red_after_its_work(hub):
    hub.run_plan()
    hub.save(pulls=[dict(hub.pulls()[0], state="closed"),
                    {"number": 666, "state": "open", "ref": BRANCH, "title": "x", "body": "y",
                     "user": {"login": "stranger"}}])
    left = hub.git(hub.origin, "rev-parse", BRANCH)
    proc = hub.run_plan()
    assert proc.returncode == 1 and "close #666 and delete its branch `%s`" % BRANCH in proc.stderr
    assert [reason[:11] for reason in hub.red] == ["close #666 "]
    new = hub.pulls()[-1]
    assert (new["ref"], new["state"]) == (BRANCH + ".2", "open")
    assert hub.git(hub.origin, "rev-parse", BRANCH) == left


def test_what_is_decided_closes_with_the_reason(hub):
    hub.run_plan()
    hub.on_hold()
    proc = hub.run_plan()
    assert proc.returncode == 0, proc.stderr
    assert [pull["state"] for pull in hub.pulls()] == ["closed"]
    assert hub.saved("comments") == [
        "Closed: metallb v0.17.0 is on hold until 2099-01-01 (`it can wait`)."]
    assert BRANCH not in hub.git(hub.origin, "branch")


def test_a_fork_and_a_strange_name_are_not_the_bots(hub):
    hub.run_plan()
    # GitHub's answer has every open pull request into main
    hub.git(hub.origin, "update-ref", "refs/heads/bot/update/Strange$(x)", "main")
    hub.save(pulls=hub.pulls() + [
        {"number": 900, "state": "open", "title": "x", "body": None, "ref": "bot/update/Strange$(x)"},
        {"number": 901, "state": "open", "title": "x", "body": None, "ref": BRANCH,
         "fork": "stranger/k4all", "user": {"login": "stranger"}}])
    facts = hub.path / "facts"
    proc = subprocess.run(["bash", os.path.join(UPGRADE, "ready-facts.sh"), facts],
                          cwd=hub.path / "checkout", env=hub.env, capture_output=True, text=True,
                          check=False)
    assert proc.returncode == 0, proc.stderr
    assert [pull["number"] for pull in json.loads((facts / "pulls.json").read_text())] == [300]
    assert json.loads((facts / "branches.json").read_text()) == []


def test_with_the_switch_off_on_main_the_script_writes_nothing(hub):
    policy = hub.path / "seed" / POLICY
    policy.write_text(policy.read_text().replace("readyUpdates: pull-requests",
                                                 "readyUpdates: report-only"))
    hub.commit(hub.path / "seed", "main")
    proc = hub.run_plan()
    assert proc.returncode != 0 and hub.writes() == [] and hub.pulls() == []
    assert "`readyUpdates` in" in hub.red[0]


def test_a_link_in_the_facts_of_the_other_job_is_not_followed(hub):
    # the checkout next to them has the token in its .git/config
    folder = hub.plan()
    (folder / "plan.json").rename(hub.path / "plan.json")
    (folder / "plan.json").symlink_to(hub.path / "plan.json")
    hub.plan = lambda: folder
    proc = hub.run_plan()
    assert proc.returncode == 1 and "plan.json of the job plan is not a plain file" in proc.stdout
    assert hub.writes() == [] and hub.pulls() == []


def test_the_versions_of_the_other_job_do_not_count(hub):
    """It renders other people's charts: what it leaves about upstream is not looked at, and what
    it says it checked has to be what upstream has."""
    plan = hub.plan(minors=2)
    shutil.copy(hub.upstream / "upstream.json", plan)
    told = (plan / "plan.json").read_text()
    hub.plan()                                  # upstream has v0.17.0
    (plan / "plan.json").write_text(told)       # and the other job says v0.18.0
    hub.plan = lambda: plan
    proc = hub.run_plan()
    assert proc.returncode == 0, proc.stderr
    assert hub.pulls() == [] and "`main` or upstream changed during this run" in proc.stdout


def test_without_upstream_it_writes_nothing_and_says_why(hub):
    hub.run_plan()
    before, plan = hub.writes(), hub.plan(minors=2)
    (hub.upstream / "upstream.json").unlink()
    hub.plan = lambda: plan
    proc = hub.run_plan()
    assert proc.returncode == 1 and hub.writes() == before
    assert "no upstream.json: its fetch failed" in hub.red[0]
    (hub.upstream / "upstream.json.rate-limit").write_text("")
    assert hub.run_plan().returncode == 1 and "GitHub's rate limit stopped its fetch" in hub.red[0]


# --- the bot never merges one ----------------------------------------------------------------------------
def test_nothing_of_the_bot_merges_one(hub):
    # not the scripts: the only words with "merge" take a person's yes away
    for name in ("ready-pull-requests.sh", "ready-facts.sh"):
        with open(os.path.join(UPGRADE, name), encoding="utf-8") as fh:
            code = "\n".join(line for line in fh.read().splitlines() if not line.startswith("#"))
        for found in re.findall(r"[^\n]*merge[^\n]*", code, re.I):
            assert "--disable-auto" in found or "stopAutoMerge" in found or ".autoMerge" in found, found
    # not the merge of the cluster track, in any state: the branch alone is a no
    pull = {"author": BOT, "headRepo": "o/k4all", "baseRepo": "o/k4all", "headRef": BRANCH,
            "base": "main"}
    for branch in (bot_owned.BRANCH, "bot/release", "bot/answers"):
        assert bot_owned.wrong_pull(pull, branch)
    assert not ready.PREFIX.startswith(tuple([bot_owned.BRANCH, "bot/release", "bot/answers"]))


# --- the status page ----------------------------------------------------------------------------------------
def test_the_status_page_gets_the_three_links(ready_updates):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    ready_updates.cilium("1.21.0", OLD)
    ready_updates.hold("cilium", "1.21.0", "2027-03-01")
    ready_updates.opened(ready_updates.bot()[0], checks=GREEN)
    choices = json.loads(ready_updates.command("choices", "--web", WEB).stdout)
    assert set(choices) == {"update:hangar:v0.4.0"}     # what is on hold is decided
    given = choices["update:hangar:v0.4.0"]
    assert given["accept"] == WEB + "/pull/500"
    assert given["later"].startswith(WEB + "/issues/new?template=update-later.yml&")
    assert given["no"].startswith(WEB + "/issues/new?template=update-no.yml&")
    assert {test["name"]: test["conclusion"] for test in given["tests"]} == dict.fromkeys(
        bot_owned.REQUIRED, "success")
    # a pull request that has another version is not this answer
    ready_updates.release("kalik1/hangar", "v0.4.1", OLD)
    choices = json.loads(ready_updates.command("choices", "--web", WEB).stdout)
    assert set(choices["update:hangar:v0.4.1"]) == {"later", "no"}


def test_the_pull_request_of_a_stranger_is_never_the_accept_button(ready_updates):
    # anybody could open one from a branch that was left, with the bot's own title
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    theirs = ready_updates.opened(ready_updates.bot()[0], checks=GREEN)
    for author in ("@someone", "k4all-release-bot"):
        theirs["author"] = author
        choices = json.loads(ready_updates.command("choices", "--web", WEB).stdout)
        assert set(choices["update:hangar:v0.4.0"]) == {"later", "no"}, author


def test_the_status_page_has_no_button_that_does_nothing(ready_updates):
    ready_updates.release("kalik1/hangar", "v0.4.0", OLD)
    ready_updates.switches("readyUpdates: report-only\nupdateAnswers: report-only\n")
    assert json.loads(ready_updates.command("choices", "--web", WEB).stdout) == {}
