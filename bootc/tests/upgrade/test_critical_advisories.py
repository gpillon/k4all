"""A critical security advisory starts the node track (#264): what the watch finds, which of it a
node patch repairs, and once for each advisory: release-planner.py critical-advisories,
advisory-repairs.sh and advisory-start.sh. Then what such a run of the node track does, also with a
cluster patch that waits. The advisories are those of test_release_planner_advisories.py."""

import datetime
import json
import os
import re
import shutil
import subprocess
import time

import pytest
import yaml

from conftest import REPO
from planner import DATA, UPGRADE, run
from release_planner import critical, entry
from release_planner.facts import Facts
from release_planner.policy import POLICY, PolicyError, load_critical_advisories
from release_planner.watch_checks import advisories
from test_lab_workflow import WORKFLOWS
from test_node_track_publishes import (Owned, Tagging, ended, log, publishing)     # noqa: F401
from test_ready_workflows import evaluate
from test_release_planner_advisories import World
from test_release_planner_candidates import RELEASES
from test_release_planner_classify import BOT
from test_release_planner_cut import LATER
from test_release_planner_node_track import Node, release

RUNC, CRUN = "CVE-2026-151720", "CVE-2026-133553"       # what is red of v2.7.6 in the fixtures
TODAY = "2026-12-22"
NODE_TRACK, WATCH = (yaml.safe_load(WORKFLOWS[name + ".yaml"]) for name in ("node-track", "release-watch"))
COPIED = ("bootc/Containerfile", "bootc/upgrade/holds.yaml", "bootc/upgrade/releases.yaml",
          "bootc/overlay/usr/local/share/k4all-release.yaml")


# --- what the watch finds, and whether a node patch repairs it -----------------------------------------
class Found(World):
    """The advisories of v2.7.6, on a main that pins its Kubernetes."""

    def __init__(self, path):
        shutil.copytree(os.path.join(DATA, "advisories"), path / "facts")
        super().__init__(path / "facts", path / "repo")
        for name in COPIED:
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(os.path.join(REPO, name), self.repo / name)
        shutil.copytree(os.path.join(REPO, "bootc/overlay/etc/yum.repos.d"),
                        self.repo / "bootc/overlay/etc/yum.repos.d")
        path = self.repo / COPIED[0]
        path.write_text(re.sub(r"(?m)^(ARG KUBERNETES_VERSION=v?).*$", r"\g<1>1.36.7", path.read_text()))
        self.versions([])
        self.image = json.loads((self.path / "advisories-shipped.json").read_text())

    def facts(self):
        return Facts(str(self.path), datetime.date.fromisoformat(TODAY), str(self.repo))

    def versions(self, rows):
        """Upstream's Kubernetes: (version, day)."""
        args = dict(re.findall(r"(?m)^ARG (\w+)=(\S+)$", (self.repo / COPIED[0]).read_text()))
        (self.path / "upstream.json").write_text(json.dumps({"sources": {
            "github:kubernetes/kubernetes": {"versions": [release(version, day + "T00:00:00Z")
                                                          for version, day in [("1.36.7", "2026-11-01"), *rows]]},
            "github:helm/helm": {"versions": [release(args["HELM_VERSION"])]},
            "github:mikefarah/yq": {"versions": [release(args["YQ_VERSION"])]}}}))

    def ask(self, **packages):
        """{advisory: why it waits, or None}, with ``packages`` in main's newest image."""
        self.image["packages"].update({name.replace("_", "-"): each for name, each in packages.items()})
        path = self.path / "image.json"
        path.write_text(json.dumps(dict(self.image, release="main")))
        proc = run("critical-advisories", "repaired", "--facts", self.path, "--today", TODAY,
                   "--repo", self.repo, "--packages", path)
        assert proc.returncode == 0, proc.stderr
        return {each["advisory"]: each["waits"] for each in json.loads(proc.stdout)}


@pytest.fixture
def found(tmp_path):
    return Found(tmp_path)


def test_what_is_red_and_in_the_system_image_counts_and_nothing_else(found):
    found.score("CVE-2026-124275", 9.8)
    found.ship("cri-o1.36", "1.36.5-1.fc45")
    red, _, nodes, _ = advisories.look(found.facts())
    assert nodes == {RUNC: "runc", CRUN: "crun", "CVE-2026-92574": "CRI-O", "CVE-2026-106096": "CRI-O",
                     "CVE-2026-124275": "Kubernetes"}
    # a medium one of CRI-O is listed, and not red
    assert len(red) == 5 and "CVE-2026-76061" not in nodes
    found.acknowledge("acknowledgements:\n  - {advisory: %s, reason: x, decidedBy: gpillon}\n" % RUNC)
    assert RUNC not in advisories.look(found.facts())[2]


def test_the_qemu_of_kubevirt_is_red_and_not_of_the_nodes(found, monkeypatch):
    hole = advisories.guest_escapes.Hole("CVE-2026-9", "x", 9.0, "1", True, "how", None)
    monkeypatch.setattr(advisories.guest_escapes, "qemu", lambda *_: ([hole], []))
    monkeypatch.setattr(advisories.guest_escapes, "launcher", lambda *_: ("9.1", "b", "v2.7.6"))
    red, _, nodes, _ = advisories.look(found.facts())
    assert any("CVE-2026-9 " in reason for reason in red) and "CVE-2026-9" not in nodes


def test_only_what_the_newest_image_of_main_repairs_is_ready(found):
    waits = found.ask(runc="1.5.4-1.fc45")
    assert waits[RUNC] is None and "main's newest image has no repair" in waits[CRUN]
    assert set(found.ask(crun="1.32-1.fc45").values()) == {None}


def test_a_kernel_is_asked_about_its_own_holes(found):
    with open(os.path.join(DATA, "advisories/advisories-osv-kernel.json"), encoding="utf-8") as fh:
        [one, *_] = json.load(fh)["holes"]
    one = dict(one, id="CVE-2026-31000", severity=[
        {"type": "CVSS_V3", "score": "CVSS:3.1/AV:L/AC:L/PR:L/UI:N/S:C/C:H/I:H/A:H"}])
    found.edit("osv-kernel", lambda doc: doc.update(holes=[one]))
    found.edit("bodhi-stable", lambda doc: doc["updates"].append(
        {"builds": [{"nvr": "kernel-7.3.10-300.fc45"}]}))
    assert "no repair" in found.ask()["CVE-2026-31000"]
    assert found.ask(kernel_core="7.3.10-300.fc45")["CVE-2026-31000"] is None
    # nobody knows: it waits
    assert "nobody could check the kernel" in found.ask(kernel_core="nothing")["CVE-2026-31000"]


@pytest.mark.parametrize("day, ready", [("2026-12-15", True), ("2026-12-16", False)])
def test_a_version_of_kubernetes_has_to_be_seven_days_old_here_too(found, day, ready):
    found.score("CVE-2026-124275", 9.8)
    found.versions([("1.36.8", day)])
    assert (found.ask()["CVE-2026-124275"] is None) is ready


# --- once for each advisory ------------------------------------------------------------------------------
def a_run(title="Node track", event="workflow_dispatch", status="completed", conclusion="success", number=1):
    return {"title": title, "event": event, "status": status, "conclusion": conclusion,
            "created": "2026-12-20T06:00:00Z", "url": "https://github.com/gpillon/k4all/actions/runs/%d" % number}


def told(*names, waits=None):
    return [{"advisory": name, "of": "runc", "waits": waits} for name in names]


def decide(found, runs=(), pulls=(), coming=(), on=True, track_on=True):
    decision = critical.decide(found, list(runs), list(pulls), list(coming), on, track_on)
    return decision.action, decision.advisories, "\n".join(decision.lines)


@pytest.mark.parametrize("run_, starts", [
    (a_run("Node track for %s" % RUNC), False), (a_run("Node track for %s, %s" % (CRUN, RUNC)), False),
    # one that is red, and one that waits: a person has its issue
    (a_run("Node track for %s" % RUNC, conclusion="failure"), False),
    (a_run("Node track for %s" % RUNC, status="queued", conclusion=None), False),
    # a start that came to nothing, or that a person took back
    (a_run("Node track for %s" % RUNC, conclusion="cancelled"), True),
    (a_run("Node track for %s" % RUNC, conclusion="startup_failure"), True),
    # of another one, of the clock, a dry run, and a longer number
    (a_run("Node track for %s" % CRUN), True), (a_run(), True), (a_run(event="schedule"), True),
    (a_run("Node track for %s, dry run" % CRUN), True), (a_run("Node track for %s0" % RUNC), True)])
def test_an_advisory_starts_the_track_one_time(run_, starts):
    action, names, said = decide(told(RUNC), [run_])
    assert (action, names) == (("start", [RUNC]) if starts else ("none", []))
    assert starts or "started for it on 2026-12-20" in said and run_["url"] in said and "delete that run" in said


def test_a_dry_run_for_it_is_no_start():
    assert critical.started([a_run("Node track for %s, dry run" % RUNC)]) == {}


BOTS = {"number": 612, "author": BOT, "headRef": "bot/node-track", "sameRepo": True}


@pytest.mark.parametrize("held, why", [
    ({"runs": [a_run(status="in_progress", conclusion=None, event="schedule")]}, "[works]("),
    ({"runs": [a_run(status="queued", conclusion=None)]}, "[works]("),
    ({"pulls": [BOTS]}, "pull request #612 is open"), ({"coming": ["v2.8.4"]}, "`v2.8.4` has a new system image")])
def test_a_track_that_cannot_take_it_is_not_started_and_the_next_watch_looks_again(held, why):
    action, _, said = decide(told(RUNC), **held)
    assert action == "none" and why in said and "The next watch looks again" in said and RUNC in said


def test_what_does_not_hold_it():
    others = [dict(BOTS, author="gpillon"), dict(BOTS, sameRepo=False), dict(BOTS, headRef="bot/cluster-track")]
    dry = a_run("Node track, dry run", status="in_progress", conclusion=None)
    assert decide(told(RUNC), [dry], others)[0] == "start"


@pytest.mark.parametrize("switches, name", [({"on": False}, "criticalAdvisories"), ({"track_on": False}, "nodeTrack")])
def test_with_a_switch_off_it_says_what_it_would_start(switches, name):
    action, names, said = decide(told(RUNC, CRUN), **switches)
    assert (action, names) == ("none", []) and "`%s`" % name in said
    assert "would be started for %s, %s" % (RUNC, CRUN) in said


def test_what_no_node_patch_repairs_yet_and_what_is_too_much_for_one_run():
    action, _, said = decide(told(RUNC, waits="no repair"))
    assert action == "none" and "starts nothing yet: no repair" in said
    many = ["CVE-2026-%d" % (10000 + number) for number in range(12)]
    action, names, said = decide(told(*many))
    assert (action, names) == ("start", many[:10]) and ", ".join(many[10:]) in said
    # and that one is for these
    assert decide(told(*many), [a_run("Node track for " + critical.written(names))])[1] == many[10:]


@pytest.mark.parametrize("name", ["CVE-2026-1234; rm -rf /", "$(id)", "CVE-2026-1234\n", "", "CVE-2026-12", 7, None,
                                  "GHSA-xvf6-j2xc-68w3 x", "[x](https://example.org)"])
def test_a_text_that_is_no_identifier_goes_nowhere(name):
    with pytest.raises(critical.FactError) as said:
        decide(told(name))
    assert "is no list of advisories, as `CVE-2026-1234, CVE-2026-5678`" in str(said.value)


@pytest.mark.parametrize("found_, dry, name", [
    ([RUNC], False, "Node track for " + RUNC), ([RUNC, CRUN], False, "Node track for %s, %s" % (RUNC, CRUN)),
    ([], False, "Node track"), ([RUNC], True, "Node track for %s, dry run" % RUNC), ([], True, "Node track, dry run")])
def test_the_name_of_the_run_is_the_memory(found_, dry, name):
    text = critical.written(found_)
    def named(**asked):
        return evaluate(NODE_TRACK["run-name"], github__ref="refs/heads/main", inputs__dry_run=dry,
                        github__event_name="workflow_dispatch", inputs__advisories=text, **asked)
    assert named() == named(inputs__one_more=False) == name
    assert set(critical.started([a_run(name)])) == (set() if dry else set(found_))
    # a person who asks for one more sees it in the list, and the watch still finds its advisories
    more = named(inputs__one_more=True)
    assert more == name.removesuffix(", dry run") + ", one more node patch" + (", dry run" if dry else "")
    assert set(critical.started([a_run(more)])) == (set() if dry else set(found_))


def test_the_clock_has_the_short_name():
    assert evaluate(NODE_TRACK["run-name"], github__ref="refs/heads/main", github__event_name="schedule",
                    inputs__dry_run=None, inputs__advisories=None, inputs__one_more=None) == "Node track"


# --- the scripts, on a fake GitHub -----------------------------------------------------------------------
GH = r'''#!/usr/bin/env python3
import json, os, sys
path, args = os.environ["GH_STATE"], sys.argv[1:]
state = json.load(open(path))
if args[:2] == ["workflow", "run"]:
    given = json.load(sys.stdin)
    state["started"].append({"args": args[2:], "given": given})
    if state["how"] != "refused":
        state["runs"].insert(0, {"display_title": "Node track for " + given["advisories"], "event": "workflow_dispatch",
            "status": "queued", "conclusion": None, "created_at": "2026-12-22T07:00:00Z",
            "html_url": "https://github.com/gpillon/k4all/actions/runs/9", "head_repository": {"full_name": "g/k"},
            "repository": {"full_name": "g/k"}})
    json.dump(state, open(path, "w"))
    sys.exit(0 if state["how"] == "well" else 1)
asked = args[-1].split("?")[0].split("/", 3)[-1]
json.dump({"actions/workflows/node-track.yaml/runs": {"workflow_runs": state["runs"]}, "pulls": state["pulls"],
           "releases/latest": {"tag_name": state["latest"]}}[asked], sys.stdout)
'''


class Starts:
    """advisory-start.sh in a repository whose Latest release is v2.8.1."""

    def __init__(self, path):
        self.path, self.repo = path, path / "repo"
        shutil.copytree(UPGRADE, self.repo / "bootc/upgrade", ignore=shutil.ignore_patterns("__pycache__"))
        for name in (*COPIED, "bootc/overlay/usr/local/bin/k4all-upgrade"):
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(os.path.join(REPO, name), self.repo / name)
        self.write(criticalAdvisories="node-track", nodeTrack="node-patch")
        world = Node(path / "world")
        (self.repo / RELEASES).write_text(world.files[RELEASES])
        subprocess.run("git init -q . && git -c user.name=x -c user.email=x@x commit -q --allow-empty -m x && "
                       "git tag v2.8.0 && git tag v2.8.1", shell=True, check=True, cwd=self.repo)
        self.day = subprocess.run(["date", "-u", "+%F"], capture_output=True, text=True, check=True).stdout.strip()
        self.state = {"runs": [], "pulls": [], "latest": "v2.8.1", "started": [], "how": "well"}
        (path / "bin").mkdir()
        (path / "bin/gh").write_text(GH)
        (path / "bin/gh").chmod(0o755)

    def write(self, **switches):
        path = self.repo / POLICY
        text = path.read_text()
        for name, value in switches.items():
            text = re.sub("(?m)^%s: .*$" % name, "%s: %s" % (name, value), text)
        path.write_text(text)

    def go(self, *names, kind="start", day=None):
        (self.path / "state.json").write_text(json.dumps(self.state))
        proc = subprocess.run(
            ["bash", str(self.repo / "bootc/upgrade/advisory-start.sh"), kind], cwd=self.repo, capture_output=True,
            text=True, check=False, timeout=60, env=dict(
                os.environ, PATH="%s:%s" % (self.path / "bin", os.environ["PATH"]), GH_TOKEN="x", SEEN_WAIT="0",
                SEEN_LIMIT="1", GH_STATE=str(self.path / "state.json"), GITHUB_STEP_SUMMARY=str(self.path / "summary"),
                TOLD=json.dumps({"day": day or self.day, "advisories": told(*names)})))
        self.state = json.loads((self.path / "state.json").read_text())
        return proc

    def given(self):
        return [each["given"] for each in self.state["started"]]


@pytest.fixture
def starts(tmp_path):
    return Starts(tmp_path)


def test_it_starts_the_node_track_once_also_when_two_watches_look(starts):
    proc = starts.go(RUNC, CRUN)
    assert proc.returncode == 0, proc.stderr
    assert starts.given() == [{"dry_run": "false", "advisories": "%s, %s" % (RUNC, CRUN)}]
    assert starts.state["started"][0]["args"] == ["node-track.yaml", "--ref", "main", "--json"]
    # the other watch, the same one again, and the one of the next week, when that run ended
    for status, conclusion in (("queued", None), ("completed", "failure")):
        starts.state["runs"][0].update(status=status, conclusion=conclusion)
        proc = starts.go(RUNC, CRUN)
        assert proc.returncode == 0 and "started for it on 2026-12-22" in proc.stdout, proc.stderr
    assert len(starts.given()) == 1
    # another one is another start
    starts.go(RUNC, "CVE-2026-92574")
    assert starts.given()[1:] == [{"dry_run": "false", "advisories": "CVE-2026-92574"}]


def test_a_start_that_failed_is_tried_again_and_one_whose_answer_got_lost_is_not(starts):
    starts.state["how"] = "refused"
    assert starts.go(RUNC).returncode != 0 and starts.state["runs"] == []
    starts.state["how"] = "lost"
    assert starts.go(RUNC).returncode != 0 and len(starts.state["runs"]) == 1
    starts.state["how"] = "well"
    assert starts.go(RUNC).returncode == 0 and len(starts.given()) == 2


@pytest.mark.parametrize("switches", [{"criticalAdvisories": "report-only"}, {"nodeTrack": "report-only"}])
def test_the_switches_are_the_ones_of_the_checkout(starts, switches):
    starts.write(**switches)
    proc = starts.go(RUNC)
    assert proc.returncode == 0 and starts.given() == [], proc.stderr
    assert "would be started for %s" % RUNC in (starts.path / "summary").read_text()


def test_another_branch_only_says_it(starts):
    proc = starts.go(RUNC, kind="say")
    assert proc.returncode == 0 and starts.given() == [] and "this run starts nothing" in proc.stdout


def test_an_old_look_a_text_of_somebody_and_a_node_patch_on_its_way_start_nothing(starts):
    proc = starts.go(RUNC, day="2026-01-01")
    assert proc.returncode == 1 and "start it again" in proc.stderr
    proc = starts.go("$(touch %s)" % (starts.path / "x"))
    assert proc.returncode == 1 and not (starts.path / "x").exists() and "touch" not in proc.stderr + proc.stdout
    subprocess.run(["git", "tag", "v2.8.2"], check=True, cwd=starts.repo)       # nobody lists it: it can be one
    proc = starts.go(RUNC)
    assert proc.returncode == 0 and "`v2.8.2` has a new system image" in proc.stdout, proc.stderr
    assert starts.given() == []


def test_the_watch_pulls_an_image_only_with_a_critical_advisory(found, tmp_path):
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/docker").write_text(
        "#!/bin/bash\necho \"$*\" >> %s\n[ \"$1\" != run ] || printf 'runc\\t1.5.4-1.fc45\\ncrun\\t1.31-1.fc45\\n'\n"
        % (tmp_path / "calls"))
    (tmp_path / "bin/docker").chmod(0o755)

    def ask():
        subprocess.run(["bash", os.path.join(UPGRADE, "advisory-repairs.sh"), found.path, tmp_path / "told"],
                       check=True, env=dict(os.environ, PATH="%s:%s" % (tmp_path / "bin", os.environ["PATH"])))
        return {each["advisory"]: each["waits"] for each in json.loads((tmp_path / "told").read_text())["advisories"]}
    waits = ask()
    assert waits[RUNC] is None and "no repair" in waits[CRUN]
    assert "k4all-bootc:main" in (tmp_path / "calls").read_text()
    (tmp_path / "calls").unlink()
    for name in ("runc", "crun"):
        found.edit(name, lambda doc: [each.update(withdrawn_at="x") for each in doc])
    assert ask() == {} and not (tmp_path / "calls").exists()


def test_the_switch_is_off_in_this_repository_and_a_wrong_one_is_no_yes(tmp_path):
    path = os.path.join(REPO, POLICY)
    assert load_critical_advisories(path) is False
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    for line in ("criticalAdvisories: yes", "", "criticalAdvisories: report-only\ncriticalAdvisories: node-track"):
        (tmp_path / "policy.yaml").write_text(text.replace("criticalAdvisories: report-only", line))
        with pytest.raises(PolicyError):
            load_critical_advisories(str(tmp_path / "policy.yaml"))


def test_only_the_job_that_starts_it_may_start_something():
    watch, starts_it = WATCH["jobs"]["watch"], WATCH["jobs"]["node-patch"]
    assert WATCH["permissions"] == {"contents": "read", "issues": "write", "actions": "read"}
    assert "permissions" not in watch and starts_it["permissions"] == {
        "contents": "read", "pull-requests": "read", "actions": "write"}
    # the texts of others reach the shell in the environment alone
    for step in watch["steps"] + starts_it["steps"]:
        assert "${{" not in step.get("run", "")
    kind = starts_it["steps"][-1]["env"]["KIND"]
    assert [evaluate(kind, github__ref=ref) for ref in ("refs/heads/main", "refs/heads/x")] == ["start", "say"]
    assert WATCH["concurrency"] == {"group": "release-watch", "cancel-in-progress": False}
    assert set(NODE_TRACK[True]["workflow_dispatch"]["inputs"]) == {"dry_run", "advisories", "one_more"}


# --- the run that it starts ----------------------------------------------------------------------------
def soaking(node, version="v2.8.2", **fields):
    """A cluster patch that waits for its promotion."""
    node.cluster(version, **fields).tag(version, published=True)


@pytest.fixture
def node(tmp_path):
    return Node(tmp_path)


def test_a_critical_advisory_does_not_wait_for_the_quarter(node):
    node.tags["v2.8.0"] = "2027-01-01T10:00:00Z"
    assert node.plan()[0]["action"] == "nothing"
    node.advisories = [RUNC]
    decision, said, red = node.plan()
    assert red == [] and (decision["go"], decision["version"]) == ("write", "v2.8.2")
    assert "started for a critical security advisory: " + RUNC in said and RUNC in decision["body"]
    # a later run without it goes on with that pull request, and does not close it
    node.pull(head="bot/node-track", author=BOT, created="2027-01-02T00:00:00Z")
    node.advisories = []
    assert node.plan()[0]["go"] == "write"


def test_it_takes_over_a_cluster_patch_that_waits(node):
    soaking(node)
    decision, _, red = node.plan()
    assert (decision["go"], decision["action"], red) == ("", "wait", [])
    node.advisories = [RUNC]
    decision, said, red = node.plan()
    assert red == [] and (decision["go"], decision["version"], decision["over"]) == ("write", "v2.8.3", ["v2.8.2"])
    assert "it takes v2.8.2 over" in said and "it takes v2.8.2 over" in decision["body"]
    doc = yaml.safe_load(node.made()[RELEASES])
    old = doc["clusterPatches"][-1]
    assert (old["version"], old["blocked"], old["takenOverBy"]) == ("v2.8.2", True, "v2.8.3")
    # the cluster gets what v2.8.2 had: the new one syncs its own manifest, also when all have the same
    assert (doc["releases"][-1]["version"], doc["releases"][-1]["syncManifest"]) == ("v2.8.3", True)
    node.same = True
    assert node.plan()[2] == [] and node.row()["syncManifest"] is True
    node.same = False
    decision = node.plan()[0]
    # the job with the key makes the same files, and takes no other release over
    assert node.paths().returncode == 0
    path = node.path / "out/decision.json"
    path.write_text(json.dumps(dict(decision, over=["v2.8.1", "v2.8.2"])))
    assert node.paths().returncode == 1
    path.write_text(json.dumps(dict(decision, over=["v2.8.0"])))
    assert "it takes over what is no cluster patch" in node.paths().stderr


def was_latest(node):
    soaking(node)
    node.records = ["v2.8.2"]


@pytest.mark.parametrize("before, why", [
    (lambda node: node.tag("v2.8.2", when="2026-12-20T00:00:00Z", published=True).cluster("v2.8.2"), "more than 8 days"),
    (lambda node: node.tag("v2.8.2", published=True), "v2.8.2 is on its way"),     # nobody lists it
    (was_latest, "the release v2.8.2 was promoted before"),
    (lambda node: node.pull(releases=node.files[RELEASES].replace("v2.8.1", "v2.8.9")), "#500 is an open"),
    (lambda node: node.builds.append(("failure", "2027-01-04T05:00:00Z")), "main is red")])
def test_what_it_does_not_take_over_is_red_at_once(node, before, why):
    before(node)
    node.advisories = [RUNC]
    decision, _, red = node.plan()
    assert (decision["action"], decision["go"]) == ("stop", ""), red
    assert any(why in reason and '-f advisories="%s"' % RUNC in reason for reason in red), red


@pytest.mark.parametrize("wrong", [["$(id)"], ["CVE-2026-1234", "x"], {}, None])
def test_an_input_that_names_no_advisory_is_red(node, wrong):
    node.advisories = wrong
    decision, _, red = node.plan()
    assert decision["go"] == "" and any("the input `advisories`" in reason for reason in red), red


class Urgent(Owned):
    """The pull request of a node patch that takes v2.8.2 over."""

    def __init__(self, path):
        super().__init__(path)
        self.raw = [(line, path.replace("v2.8.2", "v2.8.3")) for line, path in self.raw]

    def plan(self, *args, **kwargs):
        if "v2.8.2" not in self.tags:
            soaking(self)
        self.advisories = [RUNC]
        return super().plan(*args, **kwargs)


def test_the_bot_merges_it_only_as_long_as_that_one_waits(tmp_path):
    owned = Urgent(tmp_path)
    decision, red, _ = owned.judge()
    assert (decision["merge"], decision["version"], red) == (True, "v2.8.3", [])
    # it became Latest in the meantime
    owned.latest = "v2.8.2"
    owned.releases["v2.8.2"] = (False, False)
    assert owned.judge()[0]["merge"] is False


class UrgentTag(Tagging, Urgent):
    pass


def test_a_later_run_that_only_tags_knows_the_takeover_from_the_merge(tmp_path, monkeypatch):
    monkeypatch.setattr("test_node_track_publishes.NOTES", entry.NOTES % "v2.8.3")
    tagging = UrgentTag(tmp_path)
    assert tagging.tagged(now=LATER)[1] == []
    tagging.advisories = []
    decision, red = tagging.tagged(now=LATER)
    assert (decision["tag"], decision["version"], red) == (True, "v2.8.3", [])
    # one that somebody blocked by hand too, for the same release
    tagging.merge[RELEASES] = tagging.now[RELEASES] = tagging.merge[RELEASES].replace(
        "- version: v2.8.1\n", "- version: v2.8.1\n    blocked: true\n    takenOverBy: v2.8.3\n")
    assert tagging.tagged(now=LATER)[0]["tag"] is False


def test_the_whole_run_takes_a_waiting_cluster_patch_over(publishing):     # noqa: F811
    old = publishing.next
    text = publishing.show(RELEASES).replace(
        "\nreleases:\n", "\n  - version: %s\n    imageRelease: %s\n    notes: by hand\n\nreleases:\n" % (
            old, yaml.safe_load(publishing.show(RELEASES))["releases"][-1]["version"]), 1)
    publishing.pull_seed()
    publishing.commit_on_main(**{RELEASES: text, entry.NOTES % old: "By hand.\n"})
    publishing.tag(old, int(time.time()) - 3600)
    state = json.loads(publishing.state.read_text())
    publishing.save(releases=state["releases"] + [publishing.release(old, prerelease=True)])
    assert ended(publishing.go()) == ["success"] + ["skipped"] * 4 + ["success"]
    track = publishing.go(advisories=RUNC)
    assert ended(track) == ["success"] * 6, log(track)
    new = re.sub(r"\d+$", lambda last: str(int(last[0]) + 1), old)
    doc = yaml.safe_load(publishing.show(RELEASES, new))
    assert doc["releases"][-1]["version"] == new and publishing.head(new) == publishing.head()
    [row] = [row for row in doc["clusterPatches"] if row["version"] == old]
    assert (row["blocked"], row["takenOverBy"]) == (True, new) and publishing.issue() is None
