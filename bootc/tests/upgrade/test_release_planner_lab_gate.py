"""The lab test of a candidate (#259): which run of lab.yaml counts for the
promotion, when a new one starts, and what the workflows hand to each other."""

import collections
import itertools
import json
import os
import re
import subprocess
import sys
from types import SimpleNamespace

import pytest
import yaml

from conftest import REPO
from planner import UPGRADE, run
from test_lab_workflow import WORKFLOWS, script, triggers
from test_release_planner_promote import (
    API, GRAPH, LAB_INPUTS, LAB_RUNS, LAB_TITLES, NOTHING, PROMOTE, STAY, THURSDAY, GitHub, World, digest_of,
    promotion, sha, stays, value, verbs, writes_of)
from test_vm_test import patched_graph, published_graph, release_list, vm_graph

from release_planner import lab_gate, promotion as rules, versions    # planner.py has put it on the path
from release_planner.facts import FactError, Facts

LAB = os.path.join(REPO, "bootc", "tests", "lab")
DATA = os.path.join(REPO, "bootc", "tests", "upgrade", "data")
MANIFEST = "k4all-release.yaml"
OTHERS = {"cluster": ("kind-e2e", "vm-sync"), "node": ("kind-e2e", "vm-test")}
SYNC = {"scenario": "sync", "size": "lab-3node", "workloads": "ceph-vm", "via": "operator"}
HOP = {"scenario": "hop", "size": "lab-3node", "workloads": "ceph-vm", "start": "both"}


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


@pytest.fixture
def waiting(world):
    """v2.8.1, a cluster patch, has everything but its lab test."""
    world.cluster("v2.8.1", checks=OTHERS["cluster"])
    return world


# --- which run counts ---------------------------------------------------------------
def test_a_green_lab_test_is_the_last_thing_a_candidate_waits_for(waiting):
    before = stays(waiting, "v2.8.1 is waiting for a lab since 2026-12-29: no lab run")
    assert (len(before["red"]), before["results"]) == (1, [])
    waiting.lab_run("v2.8.1", result={"starts": ["v2.8.0"], "notCompared": [
        "cilium 1.20.5 -> 1.20.6: not installed on this cluster"]})
    code, decision, report = waiting.ask()
    assert code == PROMOTE
    # for the text of the release: what was tested, and where
    assert {"check": "lab", "result": "passed",
            "run": "https://github.com/gpillon/k4all/actions/runs/501"} in decision["results"]
    assert "lab: passed (https://github.com/gpillon/k4all/actions/runs/501), sync from v2.8.0" in report
    # green, and still says what this lab did not see
    assert "NOT TESTED in the lab: cilium 1.20.5 -> 1.20.6" in report


def test_a_release_without_the_files_that_the_lab_uses_was_not_tested(waiting):
    for name in ("k4all-release.yaml", GRAPH):
        del waiting.assets["v2.8.1"][name]
    waiting.lab_run("v2.8.1", result={"assets": {}})
    stays(waiting, "waiting for a lab", "has no asset " + GRAPH)


OWN = LAB_TITLES["cluster"] % "v2.8.1"
ON_PURPOSE = OWN + ", broken on purpose: hold"


@pytest.mark.parametrize("fields", [
    {"event": "push"}, {"event": "schedule"}, {"head_branch": "ra/259-lab-gate"},
    {"head_branch": "v2.8.1"}, {"conclusion": "failure"}, {"conclusion": "cancelled"},
    {"conclusion": None, "status": "in_progress"},
    {"title": "Lab"},                                           # from before the run-name
    {"title": OWN.replace("v2.8.1", "v2.8.10")}, {"title": OWN.replace("v2.8.1", "v2.8.2")},
    {"title": OWN.replace("v2.8.1", "the newest release")}, {"title": OWN.replace("sync", "hop")},
    {"title": ON_PURPOSE},
    # what no title says
    {"result": {"size": "lab-2node"}}, {"result": {"workloads": "none"}},
    {"result": {"start": "v2.7.2"}}, {"result": {"via": "command"}}, {"result": {"via": None}},
    {"title": OWN + ", with another graph"}, {"title": OWN + " "}, {"title": "x " + OWN},
    {"title": LAB_TITLES["node"] % "v2.8.1"},                   # the test of another class
    {"run_attempt": 2},                                         # what the first try left
    {"after": -60 * 24 * 60},                                   # before its files were uploaded
])
def test_a_green_result_of_another_run_is_none(waiting, fields):
    waiting.lab_run("v2.8.1", **fields)
    for kind in ("schedule", "dispatch", "dry-run"):
        (reason,) = stays(waiting, "waiting for a lab since 2026-12-29", candidate="v2.8.1",
                          kind=kind)["red"]


@pytest.mark.parametrize("result", [
    {"check": "vm-sync"}, {"version": "v2.8.0"}, {"version": None}, {"attempt": None},
    {"result": "Passed"}, {"result": True}, {"result": None}, {"result": "incomplete"},
    {"result": "no-start"}, {"result": "error"}, {"assets": None}, {"assets": {}},
    {"assets": {GRAPH: sha("0"), MANIFEST: sha("a")}},
    {"assets": {MANIFEST: sha("a")}},                           # nobody knows which graph
])
def test_a_run_whose_result_is_not_clear_is_none(waiting, result):
    waiting.lab_run("v2.8.1", result=result)
    (reason,) = stays(waiting, "waiting for a lab since 2026-12-29")["red"]


@pytest.mark.parametrize("name", [GRAPH, MANIFEST])
def test_a_result_about_files_that_are_not_published_any_more_is_none(waiting, name):
    waiting.lab_run("v2.8.1")
    assert waiting.ask()[0] == PROMOTE
    published = waiting.graphs if name == GRAPH else waiting.manifests
    published["v2.8.1"] += "\n"
    waiting.assets["v2.8.1"][name] = digest_of(published["v2.8.1"])
    stays(waiting, "waiting for a lab")
    assert due(waiting)[0]
    # and a red one of the old files says nothing either
    waiting.lab.clear()
    waiting.lab_run("v2.8.1", "failed", result={"assets": {GRAPH: sha("0"), MANIFEST: sha("0")}})
    stays(waiting, "waiting for a lab")


@pytest.mark.parametrize("left", ["", "{", "[]", "null", '"passed"'])
def test_a_result_that_cannot_be_read_is_none(waiting, left):
    waiting.lab_run("v2.8.1")
    [(entry, _)] = waiting.lab["v2.8.1"]
    waiting.lab["v2.8.1"] = [(entry, left or " ")]
    stays(waiting, "waiting for a lab")


def test_a_failed_test_is_red_and_not_waiting(world):
    # also within the 24 hours, and for a minor that waits for the maintainer
    world.cluster("v2.8.1", checks=OTHERS["cluster"], publishedAt="2026-12-31T00:00:00Z")
    world.lab_run("v2.8.1", "failed")
    (reason,) = stays(world, "the check lab is not green: the test failed (https://")["red"]
    assert "waiting" not in reason and "never starts again by itself" in reason


def test_a_failed_test_of_a_minor_is_red_on_the_schedule(world):
    world.node("v2.9.0", kind="minor", checks=OTHERS["node"])
    assert world.ask()[0] == NOTHING
    world.lab_run("v2.9.0", "failed")
    stays(world, "the check lab is not green")


@pytest.mark.parametrize("words, code", [
    (("passed", "error"), PROMOTE), (("passed", "no-lab"), PROMOTE), (("passed", None), PROMOTE),
    (("failed", "passed"), PROMOTE),        # a person looked, and started it again
    (("passed", "failed"), STAY), (("failed", "error"), STAY)])
def test_the_newest_answer_counts(waiting, words, code):
    for number, word in enumerate(words):
        waiting.lab_run("v2.8.1", word, after=60 * (number + 1))
    waiting.lab["v2.8.1"].reverse()         # whatever the order of the list
    assert waiting.ask()[0] == code


def test_only_the_labs_own_run_speaks_for_the_lab(waiting):
    # not the build of the tag, whatever an artifact there says
    for word in ("passed", "failed"):
        for check in lab_gate.CHECK.values():
            waiting.results["v2.8.1"][check] = {
                "check": check, "version": "v2.8.1", "result": word,
                "assets": waiting.assets["v2.8.1"], "run": "https://x"}
        (reason,) = stays(waiting, "waiting for a lab")["red"]
    # and a lab run speaks for nothing else
    waiting.lab_run("v2.8.1", result={"check": "kind-e2e"})
    del waiting.results["v2.8.1"]["kind-e2e"]
    stays(waiting, "no result of the check kind-e2e", "waiting for a lab")


def test_a_release_with_an_image_is_tested_by_a_hop(world):
    world.node("v2.8.1", checks=OTHERS["node"])
    world.lab_run("v2.8.1", title=OWN)
    stays(world, "waiting for a lab")
    # it says nothing about a manifest: that one is in the image
    world.lab_run("v2.8.1", result={"starts": ["v2.8.0", "v2.7.0"]})
    code, _, report = world.ask()
    assert code == PROMOTE and "hop from v2.8.0 and from v2.7.0" in report


@pytest.mark.parametrize("ran", [
    lambda world: None,
    lambda world: world.lab_run("v2.8.2", "failed", result={"starts": ["v2.8.1", "v2.8.0"]}),
    lambda world: world.lab_run("v2.8.2", None),
    # the green one is of the release before it, also when it has the name of this one
    lambda world: world.lab_run("v2.8.1", result={"starts": ["v2.8.0"]}),
    lambda world: world.lab_run("v2.8.2", result={"version": "v2.8.1", "starts": ["v2.8.0"]}),
    # somebody asked for a hop from the release before it alone, and not from `minFrom` too
    lambda world: world.lab_run("v2.8.2", result={"start": "previous", "starts": ["v2.8.1"]})])
def test_a_node_patch_without_a_green_lab_test_of_its_own_is_never_promoted(world, ran):
    world.cluster("v2.8.1", checks=OTHERS["cluster"])
    world.latest("v2.8.1")
    world.node("v2.8.2", min_from="v2.8.0", checks=OTHERS["node"])
    ran(world)
    code, decision, report = world.ask()
    assert code != PROMOTE and "lab" in " ".join(decision["red"]), report
    # and nothing else is in the way
    world.lab["v2.8.2"] = []
    world.lab_run("v2.8.2", result={"starts": ["v2.8.1", "v2.8.0"]})
    assert world.ask()[0] == PROMOTE


@pytest.mark.parametrize("starts", [["v2.8.0"], ["v2.8.1", "v2.8.0"]])
def test_after_a_cluster_patch_the_hops_that_the_lab_made_count(world, starts):
    # The planner names no release to hop from: the lab reads them in the graph with this
    # sha256. So a release that had other hops when it was tested is not tested again.
    world.cluster("v2.8.1", checks=OTHERS["cluster"])
    world.latest("v2.8.1")
    world.node("v2.8.2", min_from="v2.8.0", checks=OTHERS["node"])
    assert lab_due(world)[1]["inputs"] == dict(HOP, version="v2.8.2")
    world.lab_run("v2.8.2", result={"starts": starts})
    code, decision, report = world.ask()
    assert (code, decision["version"]) == (PROMOTE, "v2.8.2") and "hop from " + " and from ".join(starts) in report
    assert due(world)[0] is False


@pytest.mark.parametrize("break_it", [
    lambda lab: (lab / "runs.json").unlink(),
    lambda lab: (lab / "runs.json").write_text("{}"),
    lambda lab: (lab / "runs.json").write_text('[{"id": 1}]'),
    lambda lab: (lab / "runs.json").write_text((lab / "runs.json").read_text().replace("+00:00", "")),
])
def test_lab_runs_that_cannot_be_read_are_red_and_start_nothing(waiting, break_it):
    waiting.lab_run("v2.8.1")
    waiting.write()
    break_it(waiting.facts / "v2.8.1" / "lab")
    stays(waiting, "could not check", write=False)
    proc, decision = lab_due(waiting, write=False)
    assert proc.returncode == 1 and decision == {"start": False} and "could not check" in proc.stderr


# --- what the promotion says while it waits ---------------------------------------------
@pytest.mark.parametrize("runs, why", [
    ([], "no lab run of it began yet"),
    ([{"left": None, "status": "queued", "conclusion": None}],
     "a lab run did not end yet (https://github.com/gpillon/k4all/actions/runs/501)"),
    ([{"left": "no-lab", "took": 24 * 60}], "no lab took it"),
    ([{"left": "error"}], "it left no clear answer (https://github.com/gpillon/k4all/actions/runs/501). "
                          "Another one starts by itself"),
    ([{"left": "incomplete"}], "checks that a release needs are missing"),
    ([{"left": "no-start"}], "it was red before the candidate had a part in it"),
    ([{"left": "error"}, {"left": "error", "after": 90}],
     "try 2, and no other one starts by itself. Look at the run, then: gh workflow run lab.yaml --ref main "
     "-f scenario=sync -f size=lab-3node -f workloads=ceph-vm -f via=operator -f version=v2.8.1"),
])
def test_it_says_since_when_it_waits_and_what_the_last_run_did(waiting, runs, why):
    for fields in runs:
        waiting.lab_run("v2.8.1", **fields)
    (reason,) = stays(waiting, why)["red"]
    assert reason.startswith("v2.8.1 is waiting for a lab since 2026-12-29: ")
    # the same words next Thursday: another text is another comment on the issue
    assert waiting.ask(now="2027-01-07T07:37:00Z")[1]["red"] == [reason]


QUEUED = {"left": None, "status": "queued", "conclusion": None}
LAB_ONE = "k4all-lab-runner-c7v59"


@pytest.mark.parametrize("runs, state, run, person", [
    ([], "waiting", None, False),
    # no lab is on: the run is in the queue, and nothing is tested
    ([QUEUED], "waiting", 501, False),
    ([dict(QUEUED, status="in_progress")], "waiting", 501, False),
    ([{"left": "no-lab", "took": 24 * 60}], "waiting", 501, False),
    ([{"left": "no-lab", "took": 24 * 60}, dict(QUEUED, after=90)], "waiting", 502, False),
    ([dict(QUEUED, machine=LAB_ONE)], "running", 501, False),
    ([dict(QUEUED, status="in_progress", machine=LAB_ONE)], "running", 501, False),
    ([{"left": "error"}, dict(QUEUED, after=90, machine=LAB_ONE)], "running", 502, False),
    # a lab works, on something else than this test
    ([dict(QUEUED, machine=LAB_ONE, title=ON_PURPOSE)], "waiting", 501, False),
    ([dict(QUEUED, machine=LAB_ONE, head_branch="x")], "waiting", 501, False),
    ([dict(QUEUED, machine=LAB_ONE), dict(QUEUED, after=90, title=ON_PURPOSE)], "running", 501, False),
    ([{"left": "error"}], "waiting", 501, False),
    # nothing starts by itself any more
    ([{"left": "error"}, {"left": "error", "after": 90}], "waiting", 502, True),
    ([{"left": "error"}, {"left": "error", "after": 90}, dict(QUEUED, after=95)], "waiting", 503, False),
    ([{"left": "failed"}], "red", 501, True),
    ([{}], "green", 501, False),
])
def test_the_state_of_the_lab_needs_no_reading_of_a_sentence(waiting, runs, state, run, person):
    for fields in runs:
        waiting.lab_run("v2.8.1", **fields)
    _, decision, _ = waiting.ask()
    lab = dict(decision["lab"])
    why = lab.pop("why")
    assert lab == {"state": state, "since": "2026-12-29", "needsPerson": person,
                   "tests": each_test((state, run)), "run": run and "https://github.com/gpillon/k4all/actions/runs/%d" % run}
    # what else is red is no matter of the lab
    assert [reason for reason in decision["red"] if reason != why] == []


def test_the_state_of_the_lab_stands_beside_what_else_is_red(waiting):
    waiting.results["v2.8.1"]["kind-e2e"]["result"] = "failure"
    decision = stays(waiting, "kind-e2e")
    assert decision["lab"]["state"] == "waiting"
    (other,) = [reason for reason in decision["red"] if reason != decision["lab"]["why"]]
    assert "kind-e2e" in other


@pytest.mark.parametrize("jobs", [None, "{", "{}", "[1]", '[{"labels": ["k4all-lab"]}]',
                                  '[{"labels": null, "runner_name": "x"}]',
                                  '[{"labels": ["k4all-lab"], "runner_name": "x"}]'])
def test_a_run_whose_jobs_cannot_be_read_is_not_said_to_run(waiting, jobs):
    waiting.lab_run("v2.8.1", **dict(QUEUED, machine=LAB_ONE))
    assert waiting.ask()[1]["lab"]["state"] == "running"
    path = waiting.facts / "v2.8.1" / "lab" / "501-jobs.json"
    path.unlink() if jobs is None else path.write_text(jobs)
    assert waiting.ask(write=False)[1]["lab"]["state"] == "waiting"


@pytest.mark.parametrize("second, state", [
    ({"status": "queued", "runner_name": None}, "waiting"),     # the lab went away after the first one
    ({"status": "in_progress", "runner_name": LAB_ONE}, "running")])
def test_between_two_hops_nobody_says_that_a_lab_works(world, second, state):
    world.node("v2.8.1", checks=OTHERS["node"])
    world.lab_run("v2.8.1", **QUEUED)
    lab = {"labels": ["self-hosted", "k4all-lab", "lab-3node"]}
    world.jobs[501][1:] = [dict(lab, name="hop-from-v2.8.0", runner_name=LAB_ONE, status="completed"),
                           dict(lab, name="hop-from-v2.7.0", **second)]
    # one of the two is no answer yet, and no other run starts beside this one
    assert stays(world, "a lab run did not end yet")["lab"]["state"] == state
    assert due(world)[0] is False


@pytest.mark.parametrize("machine, state", [(None, "waiting"), (LAB_ONE, "running")])
def test_a_green_test_waits_for_the_one_that_somebody_started_after_it(waiting, machine, state):
    waiting.lab_run("v2.8.1")
    assert waiting.ask()[0] == PROMOTE
    waiting.lab_run("v2.8.1", **dict(QUEUED, after=90, machine=machine))
    for args in ({}, {"candidate": "v2.8.1", "kind": "dispatch"}):
        decision = stays(waiting, "v2.8.1 is waiting for a lab since 2026-12-29: it has a green test "
                         "(https://github.com/gpillon/k4all/actions/runs/501), and a newer one did not end yet "
                         "(https://github.com/gpillon/k4all/actions/runs/502). Cancel that one if nobody "
                         "needs it", **args)
        assert (decision["lab"]["state"], decision["lab"]["needsPerson"]) == (state, False)
        assert decision["lab"]["run"].endswith("/502") and len(decision["red"]) == 1
    # and no third one starts
    assert due(waiting)[0] is False


def test_of_two_tests_at_the_same_time_the_one_that_began_last_counts(waiting):
    waiting.lab_run("v2.8.1", "failed", after=20, took=200)
    waiting.lab_run("v2.8.1", after=30, took=45)
    assert waiting.ask()[0] == PROMOTE
    waiting.lab_run("v2.8.1", "failed", after=40, took=1)
    stays(waiting, "the check lab is not green: the test failed (https://github.com/gpillon/k4all/actions/runs/503)")


@pytest.mark.parametrize("other", [
    {"after": 1}, {"after": 90, "title": ON_PURPOSE}, {"after": 90, "title": "Lab: sync of v2.8.10"},
    {"after": 90, "head_branch": "x"}, {"after": 90, "status": "completed", "conclusion": "cancelled"}])
def test_any_other_run_beside_a_green_test_changes_nothing(waiting, other):
    waiting.lab_run("v2.8.1")
    waiting.lab_run("v2.8.1", **dict(QUEUED, **other))
    assert waiting.ask()[0] == PROMOTE


def test_a_run_that_has_ended_is_not_at_work_whatever_its_jobs_say(waiting):
    waiting.lab_run("v2.8.1", "error", machine=LAB_ONE)
    waiting.write()
    (waiting.facts / "v2.8.1" / "lab" / "501-jobs.json").write_text(json.dumps(waiting.jobs[501]))
    assert waiting.ask(write=False)[1]["lab"]["state"] == "waiting"


def test_a_release_that_nobody_can_promote_yet_has_the_state_of_the_lab_too(world):
    # a minor, and a release of today: not red, and the lab may be at work
    world.node("v2.9.0", kind="minor", checks=OTHERS["node"])
    world.lab_run("v2.9.0", **dict(QUEUED, machine=LAB_ONE))
    for now in (THURSDAY, "2026-12-29T12:00:00Z"):
        code, decision, _ = world.ask(now=now)
        assert (code, decision["red"], decision["lab"]["state"]) == (NOTHING, [], "running")


def test_without_a_candidate_or_its_facts_there_is_no_state(world):
    assert world.ask()[1]["lab"] is None
    world.cluster("v2.8.1", checks=OTHERS["cluster"])
    world.write()
    (world.facts / "v2.8.1" / "lab" / "runs.json").unlink()
    decision = stays(world, "could not check", write=False)
    assert (decision["version"], decision["lab"]) == ("v2.8.1", None)


# --- a release that changes something about Cilium --------------------------------------------
MOVED = {"version": "1.0.1"}
RUNS = "https://github.com/gpillon/k4all/actions/runs/"
SECOND = "it needs a second lab test, on a cluster with Cilium"


def moving(world, tag="v2.8.1", lab="passed", kind="cluster", checks=None, **components):
    """``tag``, a candidate that moves these components, after a lab run that left ``lab``."""
    world.components = {name: fields for name, fields in dict(world.components, **{
        name.replace("_", "-"): fields for name, fields in components.items()}).items() if fields}
    getattr(world, kind)(tag, checks=OTHERS[kind] if checks is None else checks)
    if lab:
        world.lab_run(tag, lab)
    return world


def each_test(calico, cilium=None):
    """The tests of the state of the lab: (state, number of the run) of each."""
    return [{"cni": cni, "state": one[0], "run": one[1] and RUNS + str(one[1])}
            for cni, one in (("calico", calico), ("cilium", cilium)) if one]


@pytest.mark.parametrize("kind", ["cluster", "node"])
@pytest.mark.parametrize("components, names", [
    ({"cilium": MOVED}, "cilium"), ({"cilium_cli": MOVED}, "cilium-cli"),
    ({"cilium": MOVED, "cilium_cli": MOVED, "calico": MOVED}, "cilium and cilium-cli"),
    # the same version with other values, and one that goes away
    ({"cilium": {"version": "1.0.0", "values": {"hubble": True}}}, "cilium"),
    ({"cilium_cli": None}, "cilium-cli")])
def test_a_release_that_moves_cilium_needs_both_tests_and_then_nobody(world, kind, components, names):
    moving(world, kind=kind, **components)
    waits = "v2.8.1 is waiting for a lab with Cilium since 2026-12-29: "
    decision = stays(world, waits + "no lab run of it began yet. lab-candidate.yaml starts one")
    assert len(decision["red"]) == 1 and "v2.8.1 moves %s: %s" % (names, SECOND) in decision["lines"]
    assert decision["lab"] == {
        "state": "waiting", "since": "2026-12-29", "needsPerson": False, "run": None, "why": decision["red"][0],
        "tests": each_test(("green", 501), ("waiting", None))}
    # a dispatch by its name skips no test
    assert world.ask("v2.8.1", kind="dispatch")[0] == STAY
    # the same inputs, and one more
    start = lab_due(world)[1]
    assert start["inputs"] == dict({"cluster": SYNC, "node": HOP}[kind], version="v2.8.1", cni="cilium")
    assert start["title"] == LAB_TITLES[kind] % "v2.8.1" + ", with Cilium"

    world.lab_run("v2.8.1", cilium=True, after=120)
    code, decision, report = world.ask()
    assert code == PROMOTE and decision["lab"] == {
        "state": "green", "since": "2026-12-29", "needsPerson": False, "why": None, "run": RUNS + "501",
        "tests": each_test(("green", 501), ("green", 502))}
    assert [(one["check"], one["run"]) for one in decision["results"] if "lab" in one["check"]] == [
        ("lab", RUNS + "501"), ("lab-cilium", RUNS + "502")]
    assert "lab: passed (%s501), " % RUNS in report and "lab with Cilium: passed (%s502), " % RUNS in report
    assert due(world) == (False, "v2.8.1 has a green lab test of its files (%s501 and %s502)" % (RUNS, RUNS))


@pytest.mark.parametrize("components", [
    {}, {"calico": MOVED}, {"multus_cni": MOVED, "cert_manager": MOVED, "k4all_operator": MOVED}])
def test_a_release_that_does_not_move_cilium_needs_one_run_as_before(world, components):
    world.compared["v2.8.1"] = COMPARED
    moving(world, lab=None, **components)
    assert lab_due(world)[1]["inputs"] == dict(SYNC, version="v2.8.1")
    world.lab_run("v2.8.1", result={"notCompared": ["multus-cni 1.0.0 -> 1.0.1: not installed"]})
    code, decision, report = world.ask()
    assert code == PROMOTE and "Cilium" not in report
    assert decision["lab"]["tests"] == each_test(("green", 501))
    assert [one["check"] for one in decision["results"]] == ["kind-e2e", "vm-sync", "lab"]
    assert "NOT TESTED in the lab: multus-cni" in report
    assert due(world)[0] is False


# --- since which release: a cluster can skip the ones between ---------------------------------------
IN_ONE_STEP = SECOND + ". That is for a cluster on %s, which takes it in one step"


@pytest.mark.parametrize("kind", ["cluster", "node"])
def test_what_a_release_moves_for_a_cluster_that_skips_one_needs_both_tests(world, kind):
    # a cluster on v2.8.0 gets the Cilium of v2.8.1 with v2.8.2
    moving(world, cilium=MOVED)
    world.latest("v2.8.1")
    moving(world, "v2.8.2", kind=kind, lab=None, cert_manager=MOVED)
    decision = stays(world, "v2.8.2 is waiting for a lab since")
    assert "v2.8.2 moves cilium: " + IN_ONE_STEP % "v2.8.0" in decision["lines"]
    inputs = dict({"cluster": SYNC, "node": HOP}[kind], version="v2.8.2")
    assert lab_due(world)[1]["inputs"] == inputs
    # the first one is not enough, and says so itself
    world.lab_run("v2.8.2", result={"notCompared": ["cilium 1.0.0 -> 1.0.1: not installed on this cluster"]})
    stays(world, "v2.8.2 is waiting for a lab with Cilium since")
    assert lab_due(world)[1]["inputs"] == dict(inputs, cni="cilium")
    # also one that somebody started with these inputs
    world.lab_run("v2.8.2", cilium=True, after=120)
    code, decision, report = world.ask()
    assert code == PROMOTE and "NOT TESTED" not in report
    assert decision["lab"]["tests"] == each_test(("green", 502), ("green", 503)) and not due(world)[0]


def test_after_a_node_patch_no_cluster_skips_what_was_before_it(world):
    moving(world, cilium=MOVED)
    world.latest("v2.8.1")
    moving(world, "v2.8.2", kind="node")
    world.latest("v2.8.2")
    # a cluster gets to v2.8.3 from the image of v2.8.2 only
    world.components = dict(world.components, traefik=MOVED)
    world.cluster("v2.8.3", image="v2.8.2", checks=OTHERS["cluster"])
    world.lab_run("v2.8.3")
    code, decision, _ = world.ask()
    assert (code, decision["version"]) == (PROMOTE, "v2.8.3"), decision["red"]
    assert not any(SECOND in line for line in decision["lines"])


@pytest.mark.parametrize("min_from, both", [("v2.8.0", True), ("v2.8.2", False)])
def test_the_minfrom_of_a_node_patch_says_what_a_node_can_skip(world, min_from, both):
    # two node patches, and only the first one changes something for Cilium
    cilium = {"files": [{"filename": OWN_FILES + "bin/k4all-utils", "patch": "+cilium"}]}
    world.changed = {("v2.8.0", "v2.8.2"): cilium, ("v2.8.0", "v2.8.3"): cilium}
    moving(world, "v2.8.2", kind="node")
    world.latest("v2.8.2")
    world.node("v2.8.3", min_from=min_from, checks=OTHERS["node"])
    world.lab_run("v2.8.3")
    code, decision, _ = world.ask()
    assert (code == STAY) is both
    text = ("v2.8.3 has an image that changes something about Cilium (k4all v2.8.0 -> v2.8.3: "
            "%sbin/k4all-utils): %s" % (OWN_FILES, IN_ONE_STEP % "v2.8.0"))
    assert (text in decision["lines"]) is both


@pytest.mark.parametrize("since, more", [
    ("v2.8.0", ". That is for a cluster on v2.8.0, which takes it in one step"),
    # what the newer one takes back is new only for a cluster that has the older one
    ("v2.8.1", "")])
def test_an_operator_is_compared_with_that_of_each_of_the_two(world, since, more):
    moving(world, k4all_operator=MOVED)
    world.latest("v2.8.1")
    old = {"v2.8.0": "1.0.0", "v2.8.1": "1.0.1"}
    world.compared = {(tag, "v2.8.2"): {
        "from": old[tag], "to": "1.0.2", "status": "ahead",
        "files": [{"filename": "a.go", "patch": "+cilium" if tag == since else "+x"}]} for tag in old}
    moving(world, "v2.8.2", k4all_operator={"version": "1.0.2"})
    decision = stays(world, "v2.8.2 is waiting for a lab with Cilium since")
    assert ("v2.8.2 has an operator that changes something about Cilium (k4all-operator %s -> 1.0.2: a.go): "
            % old[since] + SECOND + more) in decision["lines"]


def test_a_cluster_can_still_be_on_a_release_that_was_taken_back(world):
    moving(world, "v2.8.1", kind="node")
    world.latest("v2.8.1")
    world.block("v2.8.1", fixedBy="v2.8.2")
    moving(world, "v2.8.2", kind="node", cilium=MOVED)
    world.latest("v2.8.2")
    # it leaves v2.8.1 with one hop, and gets the Cilium of v2.8.2 on the way
    world.node("v2.8.3", min_from="v2.8.1", checks=OTHERS["node"])
    world.lab_run("v2.8.3")
    decision = stays(world, "v2.8.3 is waiting for a lab with Cilium since")
    assert "v2.8.3 moves cilium: " + IN_ONE_STEP % "v2.8.1" in decision["lines"]
    # nobody knows what it brings to such a cluster
    (world.facts / "v2.8.1" / MANIFEST).unlink()
    assert "could not check: no v2.8.1/k4all-release.yaml" in "\n".join(world.ask(write=False)[1]["red"])


@pytest.mark.parametrize("change", [
    lambda graph: {}, lambda graph: [], lambda graph: dict(graph, releases=[{}]),
    lambda graph: dict(graph, clusterPatches=[]),
    lambda graph: dict(graph, clusterPatches=[dict(graph["clusterPatches"][0], blocked=True)]),
    lambda graph: dict(graph, clusterPatches=[dict(graph["clusterPatches"][0], imageRelease="v2.8.9")])])
def test_a_graph_that_offers_no_cluster_the_candidate_is_red_and_starts_nothing(waiting, change):
    waiting.graphs["v2.8.1"] = json.dumps(change(json.loads(waiting.graphs["v2.8.1"])))
    waiting.assets["v2.8.1"][GRAPH] = digest_of(waiting.graphs["v2.8.1"])
    waiting.lab_run("v2.8.1")
    decision = stays(waiting, "could not check: v2.8.1/upgrade-graph.json ")
    assert decision["lab"] is None and lab_due(waiting)[0].returncode == 1
    proc = run("lab-since", "--graph", waiting.facts / "v2.8.1" / GRAPH, "--version", "v2.8.1",
               "--latest", "v2.8.0")
    assert (proc.returncode, proc.stdout) == (1, "") and "Traceback" not in proc.stderr


def every_release():
    """The graph of releases.yaml as it is published, and each release that a cluster can take."""
    with open(os.path.join(UPGRADE, "releases.yaml"), encoding="utf-8") as fh:
        graph = yaml.safe_load(fh)
    for entry in graph["releases"]:
        entry["indexDigest"] = sha("a")
    for entry in graph["clusterPatches"]:
        entry.update(manifest="https://x/k4all-release.yaml", manifestSha256="a" * 64)
    return graph, [("node", entry["version"]) for entry in graph["releases"][1:] if not entry.get("blocked")] + [
        ("cluster", entry["version"]) for entry in graph["clusterPatches"] if not entry.get("blocked")]


@pytest.mark.parametrize("kind, version", every_release()[1])
def test_the_lab_starts_from_the_oldest_release_that_takes_it_in_one_step(tmp_path, kind, version):
    # so a component that moves on that way moves in the lab too
    graph = tmp_path / "graph.json"
    graph.write_text(json.dumps(every_release()[0]))
    (since, _), *_ = lab_gate.steps_to(every_release()[0], version, version)
    start = lab_gate.unnamed(kind)["start"]
    if kind == "cluster":
        command = [os.path.join(LAB, "lab-sync-checks.py"), "plan", graph, version, "--from", start,
                   "-o", tmp_path / "sync.json"]
    else:
        command = [os.path.join(LAB, "..", "vm", "vm-graph.py"), "hops", graph, version, "--from", start]
    said = json.loads(subprocess.run(command, capture_output=True, text=True, check=True).stdout)
    assert since in ([said["start"]] if kind == "cluster" else [hop["start"] for hop in said])


def test_the_lab_and_the_gate_have_the_same_start_whatever_is_blocked():
    """Each way to block some of three patches, and each minFrom of the release after them."""
    patches, seen = ["v2.8.1", "v2.8.2", "v2.8.3"], collections.Counter()
    for blocked in itertools.chain.from_iterable(itertools.combinations(patches, n) for n in range(4)):
        for version, kind in (("v2.8.4", "patch"), ("v2.9.0", "minor")):
            for min_from in ["v2.8.0"] + patches:
                rows = [("v2.8.0", "minor", "v2.7.8")] + [(tag, "patch", "v2.8.0") for tag in patches] + [
                    (version, kind, min_from)]
                graph = published_graph(release_list(*rows, blocked=blocked))
                since = lab_gate.steps_to(graph, version, version)[0][0]
                try:
                    hops = vm_graph.lab_hops(versions.tool(), graph, version, "both")
                except ValueError as exc:       # the lab takes no such release
                    assert "no path from" in str(exc) and min_from in blocked
                    seen["refused"] += 1
                    continue
                assert since in [hop["start"] for hop in hops], (blocked, version, min_from)
                seen["blocked" if since in blocked else "not blocked"] += 1
    assert seen == {"not blocked": 45, "blocked": 5, "refused": 14}


@pytest.mark.parametrize("rows, patches, latest, since", [
    ([], ["v2.8.1", "v2.8.2"], "v2.8.2", ["v2.8.0", "v2.8.2"]), ([], ["v2.8.1"], "v2.8.1", ["v2.8.0", "v2.8.1"]),
    # another node patch in between, and what is newer than the candidate
    ([("v2.8.1", "patch", "v2.8.0")], ["v2.8.2"], "v2.8.2", ["v2.8.0", "v2.8.2"]),
    ([], ["v2.8.2", "v2.8.9"], "v2.8.2", ["v2.8.0", "v2.8.2"])])
def test_the_lab_hops_from_both_that_the_gate_compares_with(rows, patches, latest, since):
    rows = [("v2.8.0", "minor", "v2.7.8"), *rows, ("v2.8.3", "patch", "v2.8.0")]
    images = [max(row[0] for row in rows if row[0] < patch) for patch in patches]
    graph = patched_graph(*rows, patches=list(zip(patches, images)))
    assert [release for release, _ in lab_gate.steps_to(graph, "v2.8.3", latest)] == since
    assert sorted(hop["start"] for hop in vm_graph.lab_hops(versions.tool(), graph, "v2.8.3", "both")) == since


def test_what_a_release_took_over_is_moved_by_it(world):
    # no cluster has v2.8.1, so v2.8.2 brings its Cilium, also when it changes nothing there
    moving(world, cilium=MOVED)
    world.block("v2.8.1", takenOverBy="v2.8.2")
    moving(world, "v2.8.2", kind="node", cert_manager=MOVED)
    assert stays(world, "v2.8.2 is waiting for a lab with Cilium since")["version"] == "v2.8.2"
    # the repair of one that failed can take it back
    world.block("v2.8.2", fixedBy="v2.8.3")
    moving(world, "v2.8.3", kind="node", cilium={"version": "1.0.0"})
    code, decision, _ = world.ask()
    assert (code, decision["version"]) == (PROMOTE, "v2.8.3")


@pytest.mark.parametrize("without", [None, "calico", "cilium", *OTHERS["node"]])
def test_a_node_patch_that_took_a_cluster_patch_over_passes_the_gates_of_both(world, without):
    # the cluster patch moved Cilium, which needs the lab with it. The node patch needs its hop, always
    moving(world, lab=None, cilium=MOVED)
    world.block("v2.8.1", takenOverBy="v2.8.2")
    moving(world, "v2.8.2", kind="node", lab=None, checks=[each for each in OTHERS["node"] if each != without])
    for number, cni in enumerate(("calico", "cilium")):
        if cni != without:
            world.lab_run("v2.8.2", after=20 + 60 * number, cilium=cni == "cilium")
    code, decision, _ = world.ask()
    assert decision["version"] == "v2.8.2" and code == (STAY if without else PROMOTE), decision


# (what the run with Calico left, what the one with Cilium left): whether one starts, and with what
@pytest.mark.parametrize("calico, cilium, start, states, person", [
    # one after the other, and Calico first: every release needs that one
    ([], [], "calico", ("waiting", "waiting"), False),
    ([QUEUED], [], None, ("waiting", "waiting"), False),
    ([dict(QUEUED, machine=LAB_ONE)], [], None, ("running", "waiting"), False),
    ([{"left": "error"}], [], "calico", ("waiting", "waiting"), False),
    ([{"left": "error"}] * 2, [], None, ("waiting", "waiting"), True),
    ([{}], [QUEUED], None, ("green", "waiting"), False),
    ([{}], [dict(QUEUED, machine=LAB_ONE)], None, ("green", "running"), False),
    ([{}], [{"left": "incomplete"}], "cilium", ("green", "waiting"), False),
    ([{}], [{"left": "error"}] * 2, None, ("green", "waiting"), True),
    # what one of them says counts for that one alone
    ([], [{}], "calico", ("waiting", "green"), False),
    ([{"left": "error"}], [{"left": "error"}], "calico", ("waiting", "waiting"), False),
    # a red one stops both
    ([{"left": "failed"}], [], None, ("red", "waiting"), True),
    ([{}], [{"left": "failed"}], None, ("green", "red"), True),
    ([], [{"left": "failed"}], None, ("waiting", "red"), True)])
def test_one_test_after_the_other(world, calico, cilium, start, states, person):
    moving(world, lab=None, cilium=MOVED)
    for number, fields in enumerate(calico + [dict(one, cilium=True) for one in cilium]):
        world.lab_run("v2.8.1", **dict({"after": 20 + 60 * number}, **fields))
    decision = lab_due(world)[1]
    assert (decision["inputs"] or {}).get("cni", "calico" if decision["start"] else None) == start, decision
    lab = stays(world)["lab"]
    assert tuple(test["state"] for test in lab["tests"]) == states
    assert lab["needsPerson"] is person
    # each has its own run, and never that of the other one
    numbers = [RUNS + str(501 + number) for number in range(len(calico + cilium))]
    for test, own in zip(lab["tests"], (numbers[:len(calico)], numbers[len(calico):])):
        assert test["run"] in (own or [None])
    assert world.ask("v2.8.1", kind="dispatch")[0] == STAY


def test_a_run_whose_name_says_nothing_may_be_of_each_test(world):
    moving(world, lab=None, cilium=MOVED)
    world.lab_run("v2.8.1", title="Lab", **QUEUED)
    assert stays(world)["lab"]["tests"] == each_test(("waiting", 501), ("waiting", 501))


def test_both_tests_are_red_and_both_are_told(world):
    moving(world, lab="failed", cilium=MOVED)
    world.lab_run("v2.8.1", "failed", cilium=True, after=90)
    assert len(stays(world, "the check lab is not green: the test failed (%s501)" % RUNS,
                     "the check lab with Cilium is not green: the test failed (%s502)" % RUNS)["red"]) == 2


def test_a_test_with_cilium_from_before_the_files_were_uploaded_is_none(world):
    moving(world, cilium=MOVED)
    world.lab_run("v2.8.1", cilium=True, after=-60 * 24 * 60)
    stays(world, "with Cilium since 2026-12-29: no lab run of it began yet")
    assert lab_due(world)[1]["inputs"]["cni"] == "cilium"


def test_the_thursday_that_has_no_result_yet_says_when_the_release_goes_out(world):
    later = ("the first run of the promotion on a Thursday that finds all green takes v2.8.1. Sooner: gh workflow run "
             "promotion.yaml -f version=v2.8.1 -f dry_run=false")
    moving(world, cilium=MOVED)
    assert len(stays(world, "with Cilium since", later)["red"]) == 1
    # who starts it by hand is there, and may do it again
    for kind in ("dispatch", "dry-run"):
        assert later not in str(stays(world, "with Cilium since", candidate="v2.8.1", kind=kind)["red"])
    # and first a person has to look at the test
    for after in (90, 180):
        world.lab_run("v2.8.1", "error", cilium=True, after=after)
    assert later not in str(stays(world, "It was try 2")["red"])


def test_the_thursday_never_takes_a_minor_and_does_not_say_so(world):
    world.node("v2.9.0", kind="minor", checks=OTHERS["node"])
    code, decision, report = world.ask()
    assert code == NOTHING and "a minor waits for the maintainer" in report and "waiting for a lab" in report
    assert "next Thursday" not in report + decision["lab"]["why"]


def test_what_a_person_reads_of_the_second_test(world):
    moving(world, lab=None, cilium=MOVED)
    said = " ".join(stays(world)["red"])
    assert "a lab since 2026-12-29: no lab run of it began yet. lab-candidate.yaml starts one" in said
    assert "with Cilium since 2026-12-29: no lab run of it began yet. It starts when the one with Calico is green" in said
    world.lab_run("v2.8.1", after=90)
    assert "with Cilium since 2026-12-29: no lab run of it began yet. lab-candidate.yaml starts one" in " ".join(
        stays(world)["red"])
    # when one is red nobody waits for the other one
    world.lab["v2.8.1"].pop()
    world.lab_run("v2.8.1", "failed", after=90)
    [red] = stays(world)["red"]
    assert "the check lab is not green" in red


def test_the_second_test_that_gave_no_answer_twice_is_started_by_hand(world):
    moving(world, cilium=MOVED)
    for after in (90, 180):
        world.lab_run("v2.8.1", "error", cilium=True, after=after)
    stays(world, "It was try 2, and no other one starts by itself. Look at the run, then: gh workflow run lab.yaml "
          "--ref main -f scenario=sync -f size=lab-3node -f workloads=ceph-vm -f via=operator -f version=v2.8.1 "
          "-f cni=cilium")


def test_a_red_test_with_cilium_counts_for_a_release_that_does_not_need_it(world):
    # somebody started it by hand
    moving(world)
    assert world.ask()[0] == PROMOTE
    world.lab_run("v2.8.1", cilium=True, after=90, **QUEUED)
    assert stays(world, "a lab with Cilium")["lab"]["tests"] == each_test(("green", 501), ("waiting", 502))
    world.lab["v2.8.1"].pop()
    world.lab_run("v2.8.1", "failed", cilium=True, after=90)
    stays(world, "the check lab with Cilium is not green: the test failed (%s502)" % RUNS)
    assert due(world)[0] is False
    # and none starts to tell more of a release that is red
    calico = world.lab["v2.8.1"].pop(0)
    start, why = due(world)
    assert start is False and "the lab test with Cilium of v2.8.1 failed" in why
    world.lab["v2.8.1"].insert(0, calico)
    world.lab["v2.8.1"].pop()
    # one without an answer is no matter, and a green one is told
    world.lab_run("v2.8.1", "error", cilium=True, after=90)
    assert world.ask()[0] == PROMOTE
    world.lab["v2.8.1"].pop()
    world.lab_run("v2.8.1", cilium=True, after=90)
    code, decision, _ = world.ask()
    assert (code, decision["results"][-1]["check"]) == (PROMOTE, "lab-cilium")


def test_only_the_title_says_that_a_run_had_cilium(world):
    # GitHub makes the title. The other two are words of a file
    moving(world, cilium=MOVED)
    world.lab_run("v2.8.1", result={"cni": "cilium", "check": "lab-cilium"}, after=90)
    stays(world, "waiting for a lab")
    world.lab["v2.8.1"].pop()
    world.lab_run("v2.8.1", result={"cni": "cilium"}, after=90)
    stays(world, "waiting for a lab with Cilium")
    # and what the build of the tag leaves under that name says nothing
    world.passed("v2.8.1", "lab-cilium")
    stays(world, "waiting for a lab with Cilium")


def test_what_one_of_the_two_compared_was_tested(world):
    cilium, calico, velero = ("%s 1.0.0 -> 1.0.1: not installed on this cluster (Skipped), not compared" % name
                              for name in ("cilium", "calico", "velero"))
    moving(world, lab=None, cilium=MOVED, calico=MOVED)
    world.lab_run("v2.8.1", result={"notCompared": [cilium, velero]})
    world.lab_run("v2.8.1", result={"notCompared": [calico, velero]}, cilium=True, after=90)
    code, _, report = world.ask()
    assert code == PROMOTE and report.count("NOT TESTED") == 1
    assert "NOT TESTED in the lab: velero 1.0.0" in report


@pytest.mark.parametrize("checks", [[], ["kind-e2e"]])
def test_the_lab_hides_no_other_check(world, checks):
    moving(world, checks=checks, cilium=MOVED).lab_run("v2.8.1", cilium=True, after=90)
    stays(world, "v2.8.1 has no result of the check vm-sync")
    world.passed("v2.8.1", "vm-sync", result="failure")
    stays(world, "the check vm-sync is not green")


# The operator sets Cilium's values, and the manifest only says that there is a new one.
COMPARED = {"from": "1.0.0", "to": "1.0.1", "status": "ahead", "files": [
    {"filename": "internal/controller/hooks/calico_hook.go", "patch": "@@ -1 +1 @@\n-a\n+b"}]}
WITHOUT = [{"filename": name, "patch": "+Cilium"} for name in (
    "internal/controller/hooks/cilium_hook_test.go", "docs/cilium.yaml", "README.md", "CHANGELOG.md",
    "test/e2e/cilium.go", "internal/controller/testdata/cilium.yaml")] + [
        {"filename": "internal/drain/drain_test.go"}]


def with_operator(world, *files, **fields):
    world.compared["v2.8.1"] = dict(COMPARED, files=COMPARED["files"] + list(files), **fields)
    return moving(world, k4all_operator=MOVED)


@pytest.mark.parametrize("files, names", [
    ([{"filename": "internal/controller/hooks/cilium_hook.go", "patch": "+x"}],
     "internal/controller/hooks/cilium_hook.go"),
    ([{"filename": "internal/engine/deps.go", "patch": "@@\n+  CILIUM: 1"}], "internal/engine/deps.go"),
    # a file that GitHub does not show, one with another name, and one that was a test
    ([{"filename": "internal/drain/drain.go"}], "internal/drain/drain.go (GitHub does not show its change)"),
    ([{"filename": "b.go", "previous_filename": "cilium.go", "patch": None}], "b.go"),
    ([{"filename": "x_test.go", "previous_filename": "cilium.go", "patch": "+x"}], "x_test.go"),
    ([{"filename": "%d.go" % n, "patch": "+cilium"} for n in range(7)], "0.go, 1.go, 2.go, 3.go, 4.go and 2 more"),
])
def test_an_operator_that_changes_what_it_says_of_cilium_needs_both_tests(world, files, names):
    with_operator(world, *files)
    decision = stays(world, "waiting for a lab with Cilium")
    assert ("v2.8.1 has an operator that changes something about Cilium (k4all-operator 1.0.0 -> 1.0.1: %s): %s"
            % (names, SECOND)) in decision["lines"]
    assert lab_due(world)[1]["inputs"]["cni"] == "cilium"
    world.lab_run("v2.8.1", cilium=True, after=90)
    assert world.ask()[0] == PROMOTE


def test_tests_and_texts_about_cilium_need_no_second_one(world):
    with_operator(world, *WITHOUT)
    code, _, report = world.ask()
    assert (code, due(world)[0]) == (PROMOTE, False)
    assert "Cilium" not in report


@pytest.mark.parametrize("compared", [
    None, {"status": "diverged"}, {"status": "behind", "files": []}, {"from": "0.9.0"}, {"to": "1.0.2"},
    {"files": None}, {"files": [1]}, {"files": [{"patch": "x"}]},
    # GitHub lists 300 files of a comparison, and does not say that there are more
    {"files": [{"filename": "%d.go" % n, "patch": "+x"} for n in range(300)]}])
def test_a_comparison_that_says_too_little_needs_both_tests(world, compared):
    with_operator(world)
    assert world.ask()[0] == PROMOTE
    world.compared["v2.8.1"] = compared and dict(COMPARED, **compared)
    decision = stays(world, "waiting for a lab with Cilium")
    assert ("v2.8.1 has an operator that may change something about Cilium (k4all-operator 1.0.0 -> 1.0.1: "
            "GitHub's comparison of the two cannot be used): " + SECOND) in decision["lines"]
    assert lab_due(world)[1]["inputs"]["cni"] == "cilium"


def test_the_same_operator_with_other_fields_needs_both_tests(world):
    # there is nothing to compare, and its values may say anything
    moving(world, k4all_operator={"version": "1.0.0", "values": {"x": 1}})
    stays(world, "waiting for a lab with Cilium")


def test_cilium_and_the_operator_are_one_reason(world):
    world.compared["v2.8.1"] = dict(COMPARED, files=[{"filename": "cilium.go", "patch": "+x"}])
    moving(world, cilium=MOVED, cilium_cli=MOVED, k4all_operator=MOVED)
    [why] = [line for line in world.ask()[1]["lines"] if SECOND in line]
    assert why.startswith(
        "v2.8.1 moves cilium and cilium-cli and has an operator that changes something about Cilium (")


@pytest.mark.parametrize("tag, names", [
    # the devices of the OVS bridge, and the address of the API server without
    # kube-proxy: Cilium's own version was the same in both releases
    ("v2.6.4", "internal/controller/hooks/cilium_hook.go, internal/controller/hooks/registry.go"),
    ("v2.7.1", "internal/controller/hooks/cilium_api_server.go, internal/controller/hooks/cilium_hook.go, "
               "internal/controller/pod_network_overlap.go, internal/engine/values_drop.go"),
    # only a line that did not change says it: one test too many
    ("v2.7.5", "internal/controller/release_controller.go"),
    ("v2.6.5", None), ("v2.7.3", None)])
def test_the_real_operators(world, tag, names):
    compared = real("operator-comparisons.json")[tag]
    world.manifests["v2.8.0"] = world.manifests["v2.8.0"].replace("1.0.0", compared["from"])
    world.assets["v2.8.0"][MANIFEST] = digest_of(world.manifests["v2.8.0"])
    world.components = {name: {"version": compared["from"]} for name in world.components}
    world.compared["v2.8.1"] = compared
    moving(world, k4all_operator={"version": compared["to"]})
    code, decision, _ = world.ask()
    assert code == (STAY if names else PROMOTE), decision
    assert not names or any(": %s): %s" % (names, SECOND) in line for line in decision["lines"])


# k4all's own files in the image: which interfaces and ports the firewall lets through,
# and when Cilium's agents start again.
OWN_FILES = "bootc/overlay/usr/local/"


@pytest.mark.parametrize("files, names", [
    ([{"filename": OWN_FILES + "bin/k4all-utils", "patch": "@@\n+cilium  4244/tcp"}], OWN_FILES + "bin/k4all-utils"),
    ([{"filename": OWN_FILES + "bin/x", "patch": "@@\n+  nft add element lxc+"}], OWN_FILES + "bin/x"),
    ([{"filename": OWN_FILES + "bin/x", "patch": "@@\n+  (lxc.*|cali.*)"}], OWN_FILES + "bin/x"),
    ([{"filename": OWN_FILES + "bin/k4all-upgrade"}],
     OWN_FILES + "bin/k4all-upgrade (GitHub does not show its change)"),
    # what the image has from another place
    ([{"filename": "bootc/systemd/k4all-cilium.service", "patch": "+[Unit]"}], "bootc/systemd/k4all-cilium.service"),
    ([{"filename": "bootc/Containerfile", "patch": "@@\n+RUN cilium version"}], "bootc/Containerfile"),
    # one that left the image
    ([{"filename": "old/x", "previous_filename": OWN_FILES + "bin/cilium-x"}],
     "old/x"),
    ([{"filename": OWN_FILES + "%d" % n, "patch": "+cilium"} for n in range(6)],
     ", ".join(OWN_FILES + "%d" % n for n in range(5)) + " and 1 more"),
])
def test_an_image_that_changes_what_it_does_for_cilium_needs_both_tests(world, files, names):
    world.changed["v2.8.1"] = {"files": files}
    moving(world, kind="node")
    decision = stays(world, "waiting for a lab with Cilium")
    assert ("v2.8.1 has an image that changes something about Cilium (k4all v2.8.0 -> v2.8.1: %s): %s"
            % (names, SECOND)) in decision["lines"]
    # a hop, and nobody has to act
    assert lab_due(world)[1]["title"] == "Lab: hop of v2.8.1, with Cilium"
    assert decision["lab"]["needsPerson"] is False
    world.lab_run("v2.8.1", cilium=True, after=90)
    assert world.ask()[0] == PROMOTE


def test_what_is_not_in_the_image_or_is_compared_already_needs_no_second_test(world):
    world.changed["v2.8.1"] = {"files": [{"filename": name, "patch": "+Cilium lxc+"} for name in (
        "docs/cilium.md", "bootc/tests/vm/cilium.sh", "bootc/upgrade/releases.yaml", "GLOSSARY.md",
        OWN_FILES + "share/" + MANIFEST, OWN_FILES + "share/README.md")] + [
            {"filename": OWN_FILES + "bin/x", "patch": "+LXC containers"}, {"filename": "headlamp-plugin/x"}]}
    moving(world, kind="node")
    code, _, report = world.ask()
    assert (code, due(world)[0]) == (PROMOTE, False)
    assert "Cilium" not in report


@pytest.mark.parametrize("compared", [
    None, {"status": "diverged"}, {"status": "identical"}, {"from": "v2.7.8"}, {"to": "v2.8.2"}, {"files": None},
    {"files": [{"filename": "docs/%d.md" % n, "patch": "+x"} for n in range(300)]}])
def test_an_image_that_nobody_could_compare_needs_both_tests(world, compared):
    world.changed["v2.8.1"] = compared
    moving(world, kind="node")
    decision = stays(world, "waiting for a lab with Cilium")
    assert ("v2.8.1 has an image that may change something about Cilium (k4all v2.8.0 -> v2.8.1: "
            "GitHub's comparison of the two cannot be used): " + SECOND) in decision["lines"]
    assert lab_due(world)[1]["inputs"]["cni"] == "cilium"


def test_a_cluster_patch_has_no_image_and_the_next_image_is_compared_with_the_one_before(world):
    # main had the change when the cluster patch was tagged, and no node has it yet
    cilium = {"files": [{"filename": OWN_FILES + "bin/k4all-utils", "patch": "+cilium"}]}
    world.changed["v2.8.1"] = cilium
    moving(world)
    assert world.ask()[0] == PROMOTE
    world.latest("v2.8.1")
    world.changed["v2.8.2"] = cilium
    moving(world, "v2.8.2", kind="node")
    assert any("(k4all v2.8.0 -> v2.8.2: %sbin/k4all-utils): %s" % (OWN_FILES, SECOND) in line
               for line in stays(world, "a lab with Cilium")["lines"])
    # compared with the cluster patch it says too little
    world.changed["v2.8.2"] = {"from": "v2.8.1"}
    assert any("cannot be used" in line for line in stays(world, "a lab with Cilium")["lines"])


def test_cilium_the_operator_and_the_image_are_one_reason(world):
    world.compared["v2.8.1"] = dict(COMPARED, files=[{"filename": "cilium.go", "patch": "+x"}])
    world.changed["v2.8.1"] = {"files": [{"filename": OWN_FILES + "x", "patch": "+cilium"}]}
    moving(world, kind="node", cilium=MOVED, k4all_operator=MOVED)
    [why] = [line for line in world.ask()[1]["lines"] if SECOND in line]
    assert re.match(r"v2\.8\.1 moves cilium and has an operator that .*\) and has an image that changes ", why)


@pytest.mark.parametrize("tag, names", [
    # the list of Cilium's ports in the firewall, and the interfaces that it lets through
    ("v2.6.5", "bin/k4all-cni-firewalld, bin/k4all-utils, bin/overrides/bootstrap/k8s-config-bootstrap.yaml, "
               "bin/setup-k8s-ph2.sh"),
    ("v2.7.4", "bin/k4all-utils"),
    # only a line that did not change says it: one test too many
    ("v2.6.6", "bin/k4all-upgrade"),
    # too big a change for GitHub to show
    ("v2.8.0", "bin/k4all-cni-switch, bin/k4all-upgrade (GitHub does not show its change)"),
    ("v2.7.3", None), ("v2.7.8", None)])
def test_the_real_images(world, tag, names):
    world.changed["v2.8.1"] = dict(real("image-comparisons.json")[tag], **{"from": "v2.8.0", "to": "v2.8.1"})
    moving(world, kind="node")
    code, decision, _ = world.ask()
    assert code == (STAY if names else PROMOTE), decision
    assert not names or any(": %s): %s" % (", ".join(OWN_FILES + name for name in names.split(", ")), SECOND) in line
                            for line in decision["lines"])


@pytest.mark.parametrize("tag", ["v2.8.0", "v2.8.1"])
def test_nobody_guesses_what_a_release_moves(world, tag):
    moving(world)
    assert world.ask()[0] == PROMOTE
    (world.facts / tag / MANIFEST).unlink()
    decision = stays(world, "could not check: no %s/%s" % (tag, MANIFEST), write=False)
    assert decision["lab"] is None


def test_the_parts_of_cilium_are_components_of_the_release():
    assert set(lab_gate.OF_CILIUM) == {"cilium", "cilium-cli"}
    with open(os.path.join(REPO, "bootc/overlay/usr/local/share", MANIFEST), encoding="utf-8") as fh:
        assert set(lab_gate.OF_CILIUM) <= set(yaml.safe_load(fh)["spec"]["components"])


# --- when a run starts ---------------------------------------------------------------------
def lab_due(world, write=True):
    """The process, and the decision."""
    if write:
        world.write()
    output = world.path / "due.json"
    output.unlink(missing_ok=True)
    proc = run("lab-due", "--facts", world.facts, "--repo", world.repo, "--output", output)
    assert "Traceback" not in proc.stderr, proc.stderr
    decision = json.loads(output.read_text())
    assert decision["start"] is (proc.returncode == 0)
    return proc, decision


def due(world):
    """(whether one starts, why or why not)"""
    proc, decision = lab_due(world)
    assert proc.returncode in (0, 3), proc.stderr
    assert decision["why"] in proc.stdout
    return decision["start"], decision["why"]


def test_a_cluster_patch_starts_the_sync_through_the_operator(waiting):
    decision = lab_due(waiting)[1]
    assert decision["inputs"] == dict(SYNC, version="v2.8.1")
    assert decision["title"] == LAB_TITLES["cluster"] % "v2.8.1"


@pytest.mark.parametrize("tag, kind", [("v2.8.1", "patch"), ("v2.9.0", "minor")])
def test_a_release_with_an_image_starts_the_hops(world, tag, kind):
    # a minor too: the maintainer finds it tested
    world.node(tag, kind=kind)
    decision = lab_due(world)[1]
    assert decision["inputs"] == dict(HOP, version=tag)
    assert decision["title"] == LAB_TITLES["node"] % tag


def test_it_does_not_wait_for_the_other_checks(world):
    world.cluster("v2.8.1", checks=[])
    assert due(world)[0]


NO_LAB = {"left": "no-lab", "took": 24 * 60}
BY_A_PERSON = {"left": "no-lab", "took": 5, "conclusion": "cancelled"}
OPEN = {"left": None, "status": "queued", "conclusion": None}


@pytest.mark.parametrize("runs, start, why", [
    ([{}], False, "has a green lab test"),
    ([{"left": "failed"}], False, "never starts again by itself"),
    # after a failed one nothing brings a new run but a person
    ([{"left": "failed"}, {"left": "error"}], False, "never starts again by itself"),
    ([NO_LAB], True, "no lab took it"),
    ([NO_LAB] * 5, True, "no lab took it"),                     # a lab that is off for a week
    ([dict(NO_LAB, left=None, conclusion="cancelled")], True, "no lab took it"),
    ([{"left": "error"}], True, "no clear answer"),
    ([{"left": None}], True, "no clear answer"),
    ([{"left": "no-start"}], True, "before the candidate had a part"),
    ([{"left": "incomplete"}], True, "are missing"),
    ([{"left": "error"}, NO_LAB, NO_LAB], True, "no lab took it"),
    ([{"left": "error"}] * 2, False, "try 2"),
    ([{"left": "error"}, NO_LAB, {"left": "no-start"}], False, "try 2"),
    ([{"left": "incomplete"}] * 3, False, "try 3"),
    ([BY_A_PERSON], True, "no clear answer"),
    ([BY_A_PERSON] * 2, False, "try 2"),                        # somebody does not want it
    ([dict(BY_A_PERSON, took=20 * 60)] * 2, False, "try 2"),    # nor after a night in the queue
    # one is enough, whoever started it and wherever
    ([OPEN], False, "did not end yet"), ([NO_LAB, OPEN], False, "did not end yet"),
    ([{"left": "error"}, dict(OPEN, status="in_progress")], False, "did not end yet"),
    ([dict(OPEN, head_branch="x", title=ON_PURPOSE)], False, "did not end yet"),
    ([dict(OPEN, status="waiting", title="Lab")], False, "did not end yet"),
    ([dict(OPEN, title=OWN.replace("v2.8.1", "v2.7.8"))], True, "no lab run"),
    ([dict(OPEN), {"after": 60}], False, "has a green lab test"),
    # no test of this candidate: they use up none of its tries
    ([{"left": "error", "head_branch": "x"}] * 3, True, "no lab run"),
    ([{"left": "failed", "title": ON_PURPOSE}], True, "no lab run"),
    ([{"left": "failed", "result": {"size": "lab-2node"}}], True, "no lab run"),
    ([{"result": {"workloads": "none"}}, {"left": "error"}], True, "no clear answer"),
    ([{"left": "error", "result": {"via": "timer"}}] * 2, True, "no lab run"),
])
def test_when_another_run_starts(waiting, runs, start, why):
    for number, fields in enumerate(runs):
        waiting.lab_run("v2.8.1", **dict({"after": 20 + number}, **fields))
    found, said = due(waiting)
    assert (found, why in said) == (start, True), said


@pytest.mark.parametrize("change, why", [
    (lambda world: None, "no candidate is newer than the Latest release v2.8.0"),
    (lambda world: world.publish("v2.8.1-rc.1"), "no candidate"),
    (lambda world: world.cluster("v2.7.9"), "no candidate"),
    (lambda world: world.cluster("v2.8.1", blocked=True), "no candidate"),
    (lambda world: world.cluster("v2.8.1", isDraft=True, prerelease=False), "no candidate"),
    (lambda world: world.cluster("v2.8.1", prerelease=False), "a human is needed first"),
    (lambda world: (world.cluster("v2.8.1"), world.cluster("v2.8.2")), "a human is needed first"),
    (lambda world: (world.cluster("v2.8.1"), world.cluster("v2.8.2", blocked=True)),
     "v2.8.2 is published, is newer than v2.8.1"),
    (lambda world: (world.cluster("v2.8.1"), world.promoted_before("v2.8.1")), "promoted before"),
    (lambda world: world.publish("v2.8.1"), "releases.yaml on main has no entry for v2.8.1"),
    (lambda world: (world.cluster("v2.8.1"), world.assets["v2.8.1"].pop(MANIFEST)), "no asset"),
])
def test_nothing_starts_for_what_the_promotion_would_not_take(world, change, why):
    change(world)
    world.lab.clear()
    start, said = due(world)
    assert not start and why in said, said


def test_a_newer_tag_without_a_release_does_not_keep_the_lab_from_starting(waiting):
    # its build does not go on while v2.8.1 waits (k4all#255)
    waiting.tags.append("v2.8.2")
    assert due(waiting) == (True, "v2.8.1: no lab run of it began yet. lab-candidate.yaml starts one")


@pytest.mark.parametrize("field", ["takenOverBy", "fixedBy"])
def test_of_a_takeover_the_new_release_gets_the_lab_test(waiting, field):
    # a cluster patch waits, and a node patch takes it over: a hop, and no sync
    waiting.block("v2.8.1", **{field: "v2.8.2"})
    waiting.node("v2.8.2", checks=OTHERS["node"])
    proc, decision = lab_due(waiting)
    assert (proc.returncode, decision["version"]) == (0, "v2.8.2")
    assert decision["title"] == LAB_TITLES["node"] % "v2.8.2"
    waiting.lab_run("v2.8.1")       # it says nothing about v2.8.2
    stays(waiting, "v2.8.2 is waiting for a lab")
    waiting.lab_run("v2.8.2")
    assert waiting.ask()[0] == PROMOTE


@pytest.mark.parametrize("name", ["releases.json", "tags.json", "v2.8.1/release.json"])
def test_a_missing_fact_starts_nothing(waiting, name):
    waiting.write()
    (waiting.facts / name).unlink()
    proc, decision = lab_due(waiting, write=False)
    assert proc.returncode == 1 and decision == {"start": False}


# --- which release needs the lab ----------------------------------------------------------------
def in_process(world, kind="schedule"):
    """The decisions of promote and lab-due, with what a test changed in the rules.
    None instead of the second one when it cannot check."""
    from release_planner.commands import lab_due as command
    world.write()
    facts = Facts(str(world.facts), None, str(world.repo))
    decision = rules.decide(facts, "", kind, rules.time_of(THURSDAY))
    try:
        return decision, command.decide(facts)
    except FactError as exc:
        assert "could not check: %s" % exc in decision["red"]
        return decision, None


@pytest.fixture
def by_component(world, monkeypatch):
    """What a cluster patch needs once the maintainer has changed the one word."""
    monkeypatch.setitem(lab_gate.NEEDS_LAB, "cluster", lab_gate.BY_COMPONENT)
    (world.repo / "bootc" / "upgrade").mkdir(parents=True)
    (world.repo / "bootc" / "upgrade" / "bump-policy.yaml").write_text(
        open(os.path.join(UPGRADE, "bump-policy.yaml"), encoding="utf-8").read())
    world.versions = {name: {"version": "1.0.0"} for name in (
        "cert-manager", "metallb", "traefik", "calico", "rook-ceph", "k4all-operator")}

    def cluster(tag="v2.8.1", spec=None, **components):
        def text(tag, spec):
            return yaml.safe_dump({"kind": "ReleaseManifest", "spec": dict(
                {"osImage": {"name": "k4all-bootc", "imageTag": tag}, "components": world.versions},
                **spec)})
        world.manifests["v2.8.0"] = text("latest", {})
        del world.assets["v2.8.0"][MANIFEST]        # it is in the image
        world.versions = {name: fields for name, fields in dict(world.versions, **{
            name.replace("_", "-"): fields for name, fields in components.items()}).items() if fields}
        world.cluster(tag, checks=OTHERS["cluster"])
        world.manifests[tag] = text(tag, spec or {})
        world.assets[tag][MANIFEST] = digest_of(world.manifests[tag])
        for check in OTHERS["cluster"]:
            world.passed(tag, check)
        return in_process(world)
    world.changes = cluster
    return world


NEW = {"version": "1.0.1"}


@pytest.mark.parametrize("components", [
    {"cert_manager": NEW}, {"metallb": NEW}, {"traefik": NEW},
    {"cert_manager": {"version": "1.0.0", "values": {"x": 1}}, "traefik": NEW, "metallb": NEW}])
def test_by_component_three_of_them_need_no_lab(by_component, components):
    promote, start = by_component.changes(**components)
    assert promote["action"] == "promote", promote["red"]
    names = sorted(name.replace("_", "-") for name in components)
    assert "v2.8.1 changes only %s since v2.8.0, and needs no lab" % ", ".join(names) in promote["lines"]
    assert not start["start"] and "needs no lab" in start["why"]


@pytest.mark.parametrize("change, name", [
    ({"rook_ceph": NEW}, "rook-ceph"),
    ({"calico": NEW}, "calico"),                                # the policy says nothing of it
    ({"cert_manager": NEW, "k4all_operator": NEW}, "k4all-operator"),
    ({"brand_new": NEW}, "brand-new"), ({"traefik": NEW, "metallb": None, "calico": None}, "calico"),
    ({"traefik": NEW, "spec": {"featureGates": []}}, "spec.featureGates"),
    ({"spec": {"osImage": {"name": "other", "imageTag": "v2.8.1"}}}, "spec.osImage"),
    ({}, "nothing"),
])
def test_by_component_every_other_change_needs_it(by_component, change, name):
    promote, start = by_component.changes(**change)
    assert any("waiting for a lab" in reason for reason in promote["red"])
    assert start["start"]
    facts = Facts(str(by_component.facts), None, str(by_component.repo))
    needed, why = lab_gate.need(facts, "v2.8.1", "v2.8.0", "cluster")
    assert needed and name in why


def test_by_component_what_a_cluster_skips_counts_too(by_component):
    by_component.changes(rook_ceph=NEW)
    older = by_component.manifests["v2.8.0"]
    by_component.latest("v2.8.1")
    by_component.assets["v2.8.0"][MANIFEST] = digest_of(older)
    by_component.changes("v2.8.2", traefik=NEW)
    by_component.manifests["v2.8.0"] = older
    promote, start = in_process(by_component)
    assert start["inputs"] == dict(SYNC, version="v2.8.2") and promote["action"] == "stay"
    facts = Facts(str(by_component.facts), None, str(by_component.repo))
    assert lab_gate.need(facts, "v2.8.2", "v2.8.1", "cluster") == (True, "v2.8.2 changes rook-ceph")


def test_by_component_the_state_says_that_no_lab_is_needed(by_component):
    by_component.changes(traefik=NEW)
    promote, _ = in_process(by_component)
    assert promote["action"] == "promote"
    assert promote["lab"] == {"state": "not-needed", "since": "2026-12-29", "run": None,
                              "needsPerson": False, "tests": [], "why": None}


def test_by_component_what_needs_no_lab_needs_no_second_test(by_component):
    policy = by_component.repo / "bootc" / "upgrade" / "bump-policy.yaml"
    policy.write_text(policy.read_text().replace(
        "lab: true\n    pins: [cilium.version]", "lab: false\n    pins: [cilium.version]"))
    promote, start = by_component.changes(cilium=NEW)
    assert not start["start"] and "needs no lab" in start["why"]
    assert (promote["action"], promote["lab"]["state"]) == ("promote", "not-needed")


def test_by_component_a_red_lab_test_counts_all_the_same(by_component):
    by_component.changes(traefik=NEW)
    by_component.lab_run("v2.8.1", "failed")
    promote, start = in_process(by_component)
    assert promote["action"] == "stay" and "the check lab is not green" in promote["red"][0]
    assert not start["start"]


@pytest.mark.parametrize("tag", ["v2.8.0", "v2.8.1"])
@pytest.mark.parametrize("text", [None, "", "[]", "spec: {}", "spec: {components: {}, osImage: 1}", "{"])
def test_by_component_a_manifest_that_cannot_be_read_is_red(by_component, tag, text):
    by_component.changes(traefik=NEW)
    path = by_component.facts / tag / MANIFEST
    path.unlink() if text is None else path.write_text(text)
    facts = Facts(str(by_component.facts), None, str(by_component.repo))
    with pytest.raises(FactError):
        lab_gate.need(facts, "v2.8.1", "v2.8.0", "cluster")
    (reason,) = rules.decide(facts, "", "schedule", rules.time_of(THURSDAY))["red"]
    assert "could not check" in reason


def test_by_component_another_manifest_than_the_published_one_is_red(by_component):
    by_component.changes(traefik=NEW)
    by_component.manifests["v2.8.1"] += "# x\n"
    promote, start = in_process(by_component)
    (reason,) = promote["red"]
    assert start is None and "not the one that the release has now" in reason


def test_a_release_with_an_image_always_needs_the_lab(by_component, monkeypatch):
    by_component.node("v2.8.1", checks=OTHERS["node"])
    assert "waiting for a lab" in in_process(by_component)[0]["red"][0]
    # its image can hold anything: the word for a cluster patch is no word for it
    monkeypatch.setitem(lab_gate.NEEDS_LAB, "node", lab_gate.BY_COMPONENT)
    assert "NEEDS_LAB has no rule for the class node" in in_process(by_component)[0]["red"][0]


def test_today_every_release_needs_the_lab():
    # the maintainer decides when this changes: docs/lab-tests.md has the line
    assert lab_gate.NEEDS_LAB == {"cluster": lab_gate.ALWAYS, "node": lab_gate.ALWAYS}
    with open(lab_gate.__file__, encoding="utf-8") as fh:
        [line] = [line for line in fh if line.startswith("NEEDS_LAB")]
    with open(os.path.join(REPO, "docs", "lab-tests.md"), encoding="utf-8") as fh:
        assert line in fh.read()


# --- lab.yaml: the title --------------------------------------------------------------------------
LAB_YAML = yaml.safe_load(WORKFLOWS["lab.yaml"])
INPUTS = LAB_YAML[True]["workflow_dispatch"]["inputs"]


def title(**inputs):
    """The run-name of lab.yaml for a dispatch with these inputs, as GitHub makes it."""
    assert set(inputs) <= set(INPUTS)
    values = SimpleNamespace(**dict({name: field["default"] for name, field in INPUTS.items()}, **inputs))
    return re.sub(r"\$\{\{(.*?)\}\}", lambda match: str(eval(       # our own file
        match[1].strip().replace("&&", " and ").replace("||", " or "),
        {"__builtins__": {}}, {"inputs": values, "format": str.format})), LAB_YAML["run-name"])


@pytest.mark.parametrize("cni", ["calico", "cilium"])
@pytest.mark.parametrize("kind, inputs", [("cluster", SYNC), ("node", HOP)])
def test_github_gives_the_run_the_title_that_the_planner_looks_for(kind, inputs, cni):
    inputs = dict(inputs, version="v2.8.1", **({} if cni == "calico" else {"cni": cni}))
    assert lab_gate.inputs_of(kind, "v2.8.1", cni) == inputs
    # with Calico neither the title nor the inputs say it: they are those of every run before
    assert title(**inputs) == lab_gate.title_of(inputs) == LAB_TITLES[kind] % "v2.8.1" + {
        "calico": "", "cilium": ", with Cilium"}[cni]
    assert lab_gate.test_of({"event": "workflow_dispatch", "head_branch": "main",
                             "display_title": title(**inputs)}) == (kind, "v2.8.1", cni)
    # the defaults of lab.yaml are those of the planner
    assert {name: INPUTS[name]["default"] for name in lab_gate.DEFAULTS} == lab_gate.DEFAULTS
    for name, text in inputs.items():
        assert name == "version" or INPUTS[name].get("type") != "choice" or text in INPUTS[name]["options"]
    subprocess.run([os.path.join(LAB, "lab-inputs.sh"), inputs["scenario"], inputs["size"],
                    inputs["workloads"], "none", inputs.get("via", "command"), cni], check=True)


@pytest.mark.parametrize("change", [
    {"fault": "hold"}, {"graph": "https://x/graph.json"}, {"version": "v2.8.2"}, {"version": ""},
    {"scenario": "install"}, {"scenario": "smoke"}, {"scenario": "hop"},
    {"graph": "https://x/graph.json", "fault": "hold"}, {"cni": "cilium", "fault": "hold"},
    {"cni": "cilium", "graph": "https://x/graph.json", "fault": "hold"}])
def test_the_title_says_scenario_version_graph_and_fault(change):
    inputs = dict(SYNC, version="v2.8.1", **{"fault": "none"})
    text = title(**dict(inputs, **change))
    assert text != LAB_TITLES["cluster"] % "v2.8.1"
    assert (lab_gate.test_of({"event": "workflow_dispatch", "head_branch": "main",
                              "display_title": text}) or ())[:2] != ("cluster", "v2.8.1")
    # the form that the status page reads (k4all#394)
    values = dict(inputs, **change)
    assert text == lab_gate.title_of(values)
    said = "%s of %s" % (values["scenario"], values["version"] or "the newest release")
    said += ", with Cilium" if "cni" in change else ""
    said += ", with another graph" if "graph" in change else ""
    said += ", broken on purpose: hold" if "fault" in change else ""
    assert text == "Lab: " + said
    assert lab_gate.version_of(text) == (values["version"] or "the newest release")


def test_the_inputs_that_no_title_says_are_in_the_result():
    # an input of a new name would be in neither of them
    in_title = {name for name, text in (("scenario", "smoke"), ("version", "v1.0.0"), ("fault", "hold"),
                                        ("graph", "https://x"), ("cni", "cilium")) if title(**{name: text}) != title(
                                            **({"scenario": "hop"} if name == "scenario" else {}))}
    assert in_title == {"scenario", "version", "fault", "graph", "cni"}
    # `fresh` installs the older release and takes no golden disks: the same test, only slower
    assert set(INPUTS) == in_title | set(lab_gate.UNNAMED) | {"fresh"}
    assert lab_gate.unnamed("cluster") == {key: LAB_INPUTS["cluster"][key] for key in lab_gate.UNNAMED}
    assert lab_gate.unnamed("node") == {key: LAB_INPUTS["node"][key] for key in lab_gate.UNNAMED}


# --- lab.yaml: what the job `report` leaves ---------------------------------------------------------
def real(name):
    with open(os.path.join(DATA, name), encoding="utf-8") as fh:
        return json.load(fh)


GIVEN, SHA_MANIFEST = "1" * 64, "2" * 64
OF_THIS = {"graph_sha256": GIVEN}


SINCE_THEN = {"hop": ["old-image", "old-image-avc", "ceph-crash"], "sync": ["ceph-crash"]}


def of_today(result):
    """With the lines that the lab writes since then: whether a daemon of Ceph crashed, and
    after a hop whether the new components ran on the nodes with the old image."""
    return dict(result, checks=result["checks"] + [
        {"node": "cluster", "name": name, "result": "PASS", "text": "crashes of Ceph: none, on 3 nodes"}
        for name in SINCE_THEN[result["scenario"]]])


def real_sync(**fields):
    """The result.json of run 51821197797: the lab test of v2.8.1, by hand."""
    return dict(of_today(real("lab-sync-result-51821197797.json")), **dict(
        OF_THIS, manifest_sha256=SHA_MANIFEST, **fields))


def real_hop(**fields):
    """The one of run 51784554115, a hop from v2.7.2 to v2.7.8."""
    return dict(of_today(real("lab-hop-result-51784554115.json")), **dict(OF_THIS, **fields))


class Report:
    """The step of the job `report` that says what happened, with a GitHub that
    knows the run and its jobs. ``results``: the result.json, or None, or for two
    hops {(name, start): result.json}."""

    def __init__(self, path, inputs, results, run=None, files=None, jobs=None):
        self.path = path
        if results is None or "scenario" in results:
            results = {("sync", "v2.8.0") if inputs["scenario"] == "sync" else
                       ("hop", results["start"]): results}
        self.run = dict({
            "id": 501, "display_title": title(**inputs), "event": "workflow_dispatch",
            "head_branch": "main", "status": "in_progress", "conclusion": None, "run_attempt": 1,
            "html_url": "https://github.com/gpillon/k4all/actions/runs/501"}, **(run or {}))
        answers = {"runs/501": self.run, "runs/501/attempts/1/jobs": {"jobs": [
            dict({"name": name, "runner_name": "k4all-lab-x", "steps": [],
                  "conclusion": "success" if result and result["passed"] else "failure"}, **(jobs or {}))
            for (name, _), result in results.items()]}}
        for name, answer in answers.items():
            answers[name] = json.dumps(answer)
        script(path / "gh", "case \"$2\" in\n" + "".join(
            "repos/gpillon/k4all/actions/%s) cat <<'EOT'\n%s\nEOT\n;;\n" % item for item in answers.items())
            + "*) exit 1 ;;\nesac\n")
        (path / "python3").symlink_to(sys.executable)
        (path / "bootc").symlink_to(os.path.join(REPO, "bootc"))
        for (name, _), result in results.items():
            if result:
                (path / "result" / ("lab-" + name)).mkdir(parents=True)
                (path / "result" / ("lab-" + name) / "result.json").write_text(json.dumps(result))
        [step] = [step for step in LAB_YAML["jobs"]["report"]["steps"] if step.get("id") == "report"]
        if files is None:
            files = {"graph": "0" * 64, "given": GIVEN}
            files.update({"manifest": SHA_MANIFEST} if inputs["scenario"] == "sync" else {})
        env = dict({name.upper(): str(field["default"]) for name, field in INPUTS.items()},
                   **{name.upper(): text for name, text in inputs.items()})
        proc = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=path, capture_output=True, text=True,
                              check=False, env=dict(os.environ, **dict(
                                  env, PATH="%s:%s" % (path, os.environ["PATH"]), UNTESTED="",
                                  HOPS=json.dumps([dict({"name": n, "start": s}, **(
                                      {"image": result["image"]} if inputs["scenario"] == "hop" and result
                                      and "image" in result else {})) for (n, s), result in results.items()]),
                                  FILES=json.dumps(files) if files else "",
                                  GITHUB_OUTPUT=str(path / "out"), GITHUB_STEP_SUMMARY=str(path / "summary"),
                                  GITHUB_REPOSITORY="gpillon/k4all", GITHUB_RUN_ID="501",
                                  GITHUB_RUN_ATTEMPT="1")))
        assert "Traceback" not in proc.stderr, proc.stderr
        self.code, self.said = proc.returncode, proc.stdout
        self.outcome = (path / "out").read_text().strip()
        left = path / "lab.json"
        self.left = json.loads(left.read_text()) if left.exists() else None


def sync_report(path, result, **kwargs):
    return Report(path, dict(SYNC, version="v2.8.1"), result, **kwargs)


def without(result, node, name):
    return dict(result, checks=[check for check in result["checks"]
                                if (check["node"], check["name"]) != (node, name)])


def turned(result, node, name, level):
    return dict(result, checks=[
        dict(check, result=level) if (check["node"], check["name"]) == (node, name) else check
        for check in result["checks"]])


def test_the_real_sync_of_v2_8_1_would_have_been_its_lab_test(tmp_path, waiting):
    # from the lab's result.json to the promotion, with the workflow's own steps
    report = sync_report(tmp_path, real_sync())
    assert (report.code, report.outcome) == (0, "outcome=passed"), report.said
    left = report.left
    assert left["notCompared"][0].startswith("cilium 1.20.5 -> 1.20.6: not installed")
    assert {key: left[key] for key in left if key != "notCompared"} == {
        "check": "lab", "version": "v2.8.1", "result": "passed", "attempt": 1, "missing": [],
        "assets": {GRAPH: "sha256:" + "0" * 64, MANIFEST: "sha256:" + SHA_MANIFEST},
        "run": "https://github.com/gpillon/k4all/actions/runs/501",
        "scenario": "sync", "size": "lab-3node", "workloads": "ceph-vm", "start": "", "via": "operator",
        "starts": ["v2.8.0"]}
    waiting.lab_run("v2.8.1", title=report.run["display_title"])
    [(entry, _)] = waiting.lab["v2.8.1"]
    waiting.lab["v2.8.1"] = [(entry, left)]
    stays(waiting, "waiting for a lab")         # the files of another release
    left["assets"] = {name: waiting.assets["v2.8.1"][name] for name in (GRAPH, MANIFEST)}
    assert waiting.ask()[0] == PROMOTE
    # and with what v2.8.1 really moves it waits for the second test
    doc = yaml.safe_load(waiting.manifests["v2.8.1"])
    doc["spec"]["components"]["cilium"]["version"] = "1.20.6"
    waiting.manifests["v2.8.1"] = yaml.safe_dump(doc)
    waiting.assets["v2.8.1"][MANIFEST] = left["assets"][MANIFEST] = digest_of(waiting.manifests["v2.8.1"])
    for check in OTHERS["cluster"]:
        waiting.passed("v2.8.1", check)
    stays(waiting, "waiting for a lab with Cilium")
    waiting.lab_run("v2.8.1", cilium=True, after=90)
    assert waiting.ask()[0] == PROMOTE


def test_the_words_of_a_lab_are_short_and_no_command(tmp_path):
    # they go into the log of the promotion: ##[ begins a command of the runner anywhere in a line
    result = real_sync()
    line = {"node": "cluster", "name": "component", "result": "WARN", "text": "##[group]\n::error::" + "x" * 5000}
    report = sync_report(tmp_path, dict(result, checks=result["checks"] + [line]))
    assert report.left["result"] == "passed", report.said
    text = report.left["notCompared"][-1]
    assert text.startswith("## [group] ::error::xxx") and text.endswith("xxx ...") and len(text) == 300
    assert "##[" not in report.said
    # and what is missing is said in the lab's words too
    broken = turned(result, "cluster", "guest", "WARN")
    for check in broken["checks"]:
        check["text"] = "##[error]" + "x" * 5000
    (tmp_path / "2").mkdir()
    (why,) = sync_report(tmp_path / "2", broken).left["missing"]
    assert why.startswith("cluster: guest: ## [error]xxx") and len(why) == 300


def test_a_real_hop_would_be_a_lab_test_too(tmp_path):
    # the lines are of 25 December: the run is from before a hop wrote them
    first, second = real_hop(start="v2.7.7"), real_hop()
    velero = {"node": "cluster", "name": "component", "result": "WARN", "text": "velero v1 -> v2: not installed"}
    first["checks"] = first["checks"] + [velero]
    second["checks"] = second["checks"] + [velero, dict(velero, text="kube-vip v1 -> v2: not installed"),
                                           dict(velero, result="PASS", text="headlamp v1 -> v2: installed")]
    results = {("hop-from-v2.7.7", "v2.7.7"): first, ("hop-from-v2.7.2", "v2.7.2"): second}
    report = Report(tmp_path, dict(HOP, version="v2.7.8"), results)
    assert (report.code, report.left["result"]) == (0, "passed"), report.said
    assert report.left["notCompared"] == ["velero v1 -> v2: not installed", "kube-vip v1 -> v2: not installed"]
    assert report.left["starts"] == ["v2.7.7", "v2.7.2"]
    # the graph as the release has it, not the shorter one that the lab gets
    assert report.left["assets"] == {GRAPH: "sha256:" + "0" * 64}


def needed(scenario):
    checks = lab_gate.CHECKS[scenario]
    return [(node, name) for node in ("control", "worker1", "worker2") for name in checks["node"]] + [
        (node, name) for node in ("control", "cluster") for name in checks[node]]


def test_what_the_lab_has_to_look_at():
    # a line that is lost here makes the gate weaker, and nothing else says so
    both = {"cluster: ceph", "cluster: guest", "cluster: nodes", "cluster: pdb", "cluster: readiness-after",
            "cluster: ceph-rollout", "cluster: kubevirt", "cluster: ceph-crash"} | {
        "%s: %s" % (node, name) for node in ("control", "worker1", "worker2")
        for name in ("boots", "image", "release", "pods", "systemd", "manifest", "node", "upgrade-status",
                     "up-to-date", "apiserver", "avc")}
    assert {"%s: %s" % place for place in needed("hop")} == both | {
        "cluster: " + name for name in ("hop", "cluster-upgrade", "readiness-before", "ceph-hop", "old-image",
                                        "old-image-avc")}
    assert {"%s: %s" % place for place in needed("sync")} == both | {
        "cluster: " + name for name in ("sync", "sync-readiness", "cluster-release", "operator-release",
                                        "components", "no-drain", "evidence", "ceph-sync", "conditions")} | {
        "%s: %s" % (node, name) for node in ("control", "worker1", "worker2")
        for name in ("no-reboot", "sync-status", "evidence")} | {
        "control: cluster-sync", "control: sync-asked"}


@pytest.mark.parametrize("place", needed("sync"), ids="-".join)
def test_a_green_sync_without_a_check_is_no_lab_test(place):
    assert lab_gate.missing_checks(real_sync()) == []
    assert lab_gate.missing_checks(without(real_sync(), *place)) == ["%s: %s" % place]


@pytest.mark.parametrize("place", needed("hop"), ids="-".join)
def test_a_green_hop_without_a_check_is_no_lab_test(place):
    assert lab_gate.missing_checks(real_hop()) == []
    assert lab_gate.missing_checks(without(real_hop(), *place)) == ["%s: %s" % place]


CNI = ("cni", "cni-service", "cni-policy", "cni-ingress", "cni-guest", "cni-new-pod", "cni-agents")


def with_cilium(result):
    """The same run on a cluster with Cilium."""
    checks = [dict(check, text="cilium 1.20.5 -> 1.20.6: installed", result="PASS")
              if str(check.get("text")).startswith("cilium ") else check for check in result["checks"]]
    return dict(result, cni="cilium", checks=checks + [
        {"node": "cluster", "name": name, "result": "PASS", "text": "x"} for name in CNI])


@pytest.mark.parametrize("result", [real_sync, real_hop])
def test_a_test_with_cilium_looked_at_cilium(result):
    good = with_cilium(result())
    assert lab_gate.missing_checks(good, "cilium") == []
    for name in CNI:
        assert lab_gate.missing_checks(without(good, "cluster", name), "cilium") == ["cluster: " + name]
        # a probe that nobody could ask is a WARN
        missing = lab_gate.missing_checks(turned(good, "cluster", name, "WARN"), "cilium")
        assert missing == {
            ("cni-new-pod", "hop"): [], ("cni-agents", "hop"): [],
            ("cni-new-pod", "sync"): ["cluster: cni-new-pod: x, and Cilium has a new version"],
        }.get((name, good["scenario"]), ["cluster: %s: x" % name])
    # each of the two has to have its own cluster
    assert lab_gate.missing_checks(good) == ["the lab made a cluster with cilium, not calico"]
    del good["cni"]
    assert lab_gate.missing_checks(good, "cilium") == ["the lab made a cluster with calico, not cilium"]


@pytest.mark.parametrize("text, enough", [
    ("cilium 1.20.5 -> 1.20.6: installed", False), ("cilium: installed", False),
    ("cilium-cli 0.19.6 -> 0.19.7: installed", True), ("k4all-operator v0.8.1 -> v0.8.2: installed", True)])
def test_no_agent_went_away_is_only_true_when_cilium_stays(text, enough):
    result = turned(with_cilium(real_sync()), "cluster", "cni-new-pod", "WARN")
    result["checks"] = [check for check in result["checks"] if not str(check["text"]).startswith("cilium")
                        ] + [{"node": "cluster", "name": "component", "result": "PASS", "text": text}]
    assert (lab_gate.missing_checks(result, "cilium") == []) is enough
    # one that nobody compared has a word of its own
    result["checks"][-1]["result"] = "WARN"
    assert not any("cni-new-pod" in one for one in lab_gate.missing_checks(result, "cilium"))
    # in a hop the one who looks reboots with the control plane
    hop = turned(with_cilium(real_hop()), "cluster", "cni-new-pod", "WARN")
    hop["checks"].append({"node": "cluster", "name": "component", "result": "PASS", "text": text})
    assert lab_gate.missing_checks(hop, "cilium") == []


@pytest.mark.parametrize("name", ["cilium", "cilium-cli"])
def test_a_test_with_cilium_that_did_not_compare_it_is_none(name):
    text = name + " 1.20.5 -> 1.20.6: no pod runs quay.io/cilium/operator-generic, not compared"
    result = with_cilium(real_sync())
    result["checks"].append({"node": "cluster", "name": "component", "result": "WARN", "text": text})
    assert lab_gate.missing_checks(result, "cilium") == ["cluster: component: " + text]
    # Calico is the one that is not there
    result["checks"][-1]["text"] = text.replace(name, "calico")
    assert lab_gate.missing_checks(result, "cilium") == []


def judged(tmp_path, gone, seen):
    """{name: [level, text]} of the two lines about the agents, by lab-cni-checks.py: it is
    named which nodes got a new agent, and at which of them somebody saw the old one go."""
    def pods(new):
        return {"items": [{"metadata": {"uid": node + ("-new" if node in new else ""), "labels": {"k8s-app": "cilium"}},
                           "spec": {"nodeName": node}} for node in ("control", "worker1", "worker2")]}
    facts = tmp_path / "facts"
    facts.mkdir()
    for name, text in (("cni-nodes.txt", "".join("%s %s\n" % (node, node) for node in ("control", "worker1", "worker2"))),
                       ("cni-began.txt", "2026-12-26T02:00:00Z\n"),
                       ("cni-agents-before.json", json.dumps(pods(()))), ("pods.json", json.dumps(pods(gone))),
                       ("cni-agents.txt", "".join("agent %s %s 2026-12-26T02:01:00Z\nnew-pod %s %s 2026-12-26T02:01:00Z "
                                                  "2026-12-26T02:02:00Z\n" % ((node,) * 4) for node in seen))):
        (facts / name).write_text(text)
    proc = subprocess.run([sys.executable, os.path.join(LAB, "lab-cni-checks.py"), "traffic", facts, "--probes", "service",
                           "--now", "2026-12-26T02:05:00Z"], capture_output=True, text=True, check=False)
    return {name: [level, text] for level, name, text in (line.split(None, 2) for line in proc.stdout.splitlines())
            if name in ("cni-new-pod", "cni-agents")}


ALL_THREE = ("control", "worker1", "worker2")


@pytest.mark.parametrize("gone, seen, moved, word", [
    (ALL_THREE, ALL_THREE, True, "passed"), (ALL_THREE, ALL_THREE, False, "passed"),
    # nobody looked: that says nothing of the release, whoever restarted the agents
    (ALL_THREE, (), True, "incomplete"), (ALL_THREE, (), False, "incomplete"),
    (ALL_THREE, ALL_THREE[:2], True, "incomplete"), (ALL_THREE, ALL_THREE[1:], False, "incomplete"),
    # no agent went. That is only good when Cilium stays the same
    ((), (), False, "passed"), ((), (), True, "incomplete")])
def test_an_agent_that_was_replaced_and_not_seen_is_tested_once_more(tmp_path, world, gone, seen, moved, word):
    lines = judged(tmp_path, gone, seen)
    assert len(lines) == 2
    result = with_cilium(real_sync())
    result["checks"] = [
        dict(check, result=lines[check["name"]][0], text=lines[check["name"]][1]) if check["name"] in lines else check
        for check in result["checks"] if moved or not str(check["text"]).startswith("cilium ")]
    report = Report(tmp_path, dict(SYNC, version="v2.8.1", cni="cilium"), result)
    assert report.left["result"] == word, report.said
    moving(world, cilium=MOVED).lab_run("v2.8.1", word, cilium=True, after=90)
    if word == "passed":
        assert world.ask()[0] == PROMOTE
        return
    # one more starts by itself, and no person is asked
    assert stays(world, "with Cilium since", "Another one starts by itself")["lab"]["needsPerson"] is False
    assert lab_due(world)[1]["inputs"]["cni"] == "cilium"


def test_a_green_sync_with_cilium_is_the_second_test(tmp_path, world):
    result = with_cilium(real_sync())
    report = Report(tmp_path, dict(SYNC, version="v2.8.1", cni="cilium"), result)
    assert (report.code, report.left["result"]) == (0, "passed"), report.said
    assert "cni-policy: PASS x" in report.said
    moving(world, cilium=MOVED).lab_run("v2.8.1", title=report.run["display_title"], after=90)
    assert world.ask()[0] == PROMOTE
    # its own word is needed too: a cluster with Calico under this title is a red run
    (tmp_path / "2").mkdir()
    report = Report(tmp_path / "2", dict(SYNC, version="v2.8.1", cni="cilium"), real_sync())
    assert (report.code, report.outcome) == (1, "outcome=error"), report.said


def told_to(world, tag, report, **fields):
    """The promotion of TAG, after the run whose job `report` left this."""
    world.lab_run(tag, title=report.run["display_title"], conclusion="success" if report.code == 0 else "failure", **fields)
    entry, usual = world.lab[tag][-1]
    world.lab[tag][-1] = (entry, dict(report.left, run=entry["html_url"], assets=usual["assets"]))
    return world.ask()


def test_an_ingress_that_waited_for_traefiks_image_stops_no_release(tmp_path, world):
    moving(world, cilium=MOVED).lab_run("v2.8.1")
    asked = dict(SYNC, version="v2.8.1", cni="cilium")
    slow = {"node": "cluster", "name": "cni-traefik", "result": "WARN", "text": "the ingress stood still for 45 s"}
    result = with_cilium(real_sync())
    result["checks"].append(slow)
    report = Report(tmp_path, asked, result)
    assert (report.code, report.left["result"], report.left["missing"]) == (0, "passed", []), report.said
    assert "cni-traefik: WARN the ingress stood still for 45 s" in report.said
    assert told_to(world, "v2.8.1", report, after=90)[0] == PROMOTE
    # for too long, it is red
    (tmp_path / "2").mkdir()
    red = turned(without(result, "cluster", "cni-traefik"), "cluster", "cni-ingress", "FAIL")
    report = Report(tmp_path / "2", asked, dict(red, passed=False, failures=["cluster: FAIL cni-ingress 301 s"]))
    assert (report.code, report.left["result"]) == (1, "failed")
    world.lab["v2.8.1"].pop()
    code, decision, _ = told_to(world, "v2.8.1", report, after=90)
    assert code != PROMOTE and "lab" in decision["red"][0]


REFUSED = "a node refused a live migration (k4all-operator #205), and the guest runs elsewhere: k4all-lab-guest/x"


def hops(**fields):
    """The two hops to v2.8.1, on which the node refused a migration in the second."""
    first, second = (dict(real_hop(start=start), version="v2.8.1", path=["v2.8.1"]) for start in ("v2.8.0", "v2.7.2"))
    second["checks"] = second["checks"] + [
        {"node": node, "name": "pods", "result": "WARN", "text": REFUSED} for node in ("control", "worker1", "worker2")]
    return {("hop-from-v2.8.0", "v2.8.0"): first, ("hop-from-v2.7.2", "v2.7.2"): dict(second, **fields)}


def test_a_hop_in_which_a_node_refused_a_migration_is_a_lab_test(tmp_path, world):
    world.node("v2.8.1", checks=OTHERS["node"])
    asked = dict(HOP, version="v2.8.1")
    report = Report(tmp_path, asked, hops())
    assert (report.code, report.left["result"], report.left["missing"]) == (0, "passed", []), report.said
    # and it is there to read, once
    assert report.said.count("pods: WARN " + REFUSED) == 1
    assert told_to(world, "v2.8.1", report)[0] == PROMOTE


@pytest.mark.parametrize("name, level, word", [
    ("pods", "FAIL", "failed"),                     # any other pod that does not run
    ("guest", "WARN", "incomplete"),                # a migration that failed for another reason
    ("guest", "FAIL", "failed")])
def test_a_hop_with_more_than_that_is_none(tmp_path, world, name, level, word):
    world.node("v2.8.1", checks=OTHERS["node"])
    results = hops()
    key, node = ("hop-from-v2.7.2", "v2.7.2"), "control" if name == "pods" else "cluster"
    checks = [check for check in results[key]["checks"] if check["result"] != "WARN" or check["name"] != "pods"]
    results[key] = turned(dict(results[key], checks=checks), node, name, level)
    if level == "FAIL":
        results[key].update(passed=False, failures=["%s: FAIL %s x" % (node, name)])
    report = Report(tmp_path, dict(HOP, version="v2.8.1"), results)
    assert (report.code, report.left["result"]) == (1, word), report.said
    assert told_to(world, "v2.8.1", report)[0] != PROMOTE


@pytest.mark.parametrize("name, unseen", [
    ("lab-sync-cilium-result-51877290798.json", "k4all-metadata"),      # it has no pod in the lab, with either network
    ("lab-hop-cilium-result-51924805907.json", "kube-vip")])            # no lab cluster has it
def test_the_real_green_runs_with_cilium_have_what_a_release_needs(name, unseen):
    result = real(name)
    # the lines that these runs did not have yet
    absent = ["cni-agents"] + SINCE_THEN[result["scenario"]][:-1]
    assert set(lab_gate.missing_checks(result, "cilium")) == {"cluster: " + line for line in absent}
    result["checks"] += [{"node": "cluster", "name": line, "result": "PASS", "text": "x"} for line in absent]
    assert result["passed"] and lab_gate.missing_checks(result, "cilium") == []
    assert [text.split()[0] for text in lab_gate.not_compared(result)] == [unseen]


def green_runs():
    """The checks of five green lab runs with Ceph, all of 25 December 2026."""
    return {run: dict(result, checks=[
        dict(zip(("result", "name"), line.split()), node=node) for node, lines in result["checks"].items()
        for line in lines]) for run, result in real("lab-checks-of-green-runs.json").items()}


@pytest.mark.parametrize("run, gone", [
    ("51773221795", []), ("51776471282", []), ("51784554115", []), ("51821197797", []),
    # its scripts were older than this check
    ("51751438438", ["cluster: ceph-rollout"])])
def test_the_real_green_runs_have_what_a_release_needs(run, gone):
    assert lab_gate.missing_checks(of_today(green_runs()[run])) == gone
    # none of them had these lines yet: a run with older scripts did not look, and does not count
    old = green_runs()[run]
    assert set(lab_gate.missing_checks(old)) == set(gone) | {"cluster: " + name for name in SINCE_THEN[old["scenario"]]}


@pytest.mark.parametrize("scenario, name", [
    # an update that did not end: "never red" in a sync, or in both. A person read it
    ("sync", "ceph-rollout"), ("hop", "ceph-rollout"), ("sync", "kubevirt"), ("hop", "kubevirt"),
    # the guest stood still, or a migration of it failed
    ("sync", "guest"), ("hop", "guest"),
    # nobody looked at the new components on the old image, or SELinux denied them something
    ("hop", "old-image"), ("hop", "old-image-avc")])
def test_what_only_a_person_read_until_now_stops_a_release(scenario, name):
    result = turned(real_sync() if scenario == "sync" else real_hop(), "cluster", name, "WARN")
    [why] = lab_gate.missing_checks(result)
    assert why.startswith("cluster: %s: " % name)


def test_a_component_that_ran_on_no_old_node_by_chance_stops_no_release():
    line = {"node": "cluster", "name": "old-image-unseen", "result": "WARN", "text": "new, and seen on no node"}
    assert lab_gate.missing_checks(dict(real_hop(), checks=real_hop()["checks"] + [line])) == []


@pytest.mark.parametrize("result", [real_sync, real_hop])
def test_a_console_that_came_late_stops_no_release(result):
    line = {"node": "cluster", "name": "guest-log", "result": "WARN", "text": "late or silent for 63 s"}
    assert lab_gate.missing_checks(dict(result(), checks=result()["checks"] + [line])) == []


def test_a_node_that_was_cordoned_while_rook_was_at_work_stops_no_release():
    line = {"node": "cluster", "name": "ceph-cordon", "result": "WARN", "text": "cordoned while Rook was at work"}
    assert lab_gate.missing_checks(dict(real_hop(), checks=real_hop()["checks"] + [line])) == []


@pytest.mark.parametrize("result", [real_sync, real_hop])
def test_a_label_that_the_policy_does_not_know_stops_a_release(result):
    # the check is there only when it found one
    line = {"node": "worker1", "name": "selinux-label", "result": "WARN", "text": "boot 0: 1 records of labels"}
    assert lab_gate.missing_checks(dict(result(), checks=result()["checks"] + [line])) == [
        "worker1: selinux-label: boot 0: 1 records of labels"]


@pytest.mark.parametrize("result", [real_sync, real_hop])
@pytest.mark.parametrize("level, stops", [("WARN", True), ("PASS", False)])
def test_a_crash_of_ceph_stops_a_release_unless_it_is_from_before_it(result, level, stops):
    # `ceph` is a WARN then, as the operator would say of a cluster in use, and stops nothing
    found = turned(turned(result(), "cluster", "ceph", "WARN"), "cluster", "ceph-crash", level)
    found["checks"][-1]["text"] = "crashes of Ceph: 1"
    assert lab_gate.missing_checks(found) == (["cluster: ceph-crash: crashes of Ceph: 1"] if stops else [])


@pytest.mark.parametrize("scenario, name", [
    ("sync", "ceph"), ("sync", "ceph-settled"), ("sync", "ceph-sync"), ("sync", "no-drain"), ("sync", "images"),
    ("sync", "memory"), ("hop", "ceph"), ("hop", "ceph-settled"), ("hop", "ceph-hop"), ("hop", "memory")])
def test_what_is_only_told_does_not_stop_a_release(scenario, name):
    # the list with the reasons: "What a WARN means for a release" in docs/lab-tests.md
    result = turned(real_sync() if scenario == "sync" else real_hop(), "cluster", name, "WARN")
    assert lab_gate.missing_checks(result) == []


@pytest.mark.parametrize("scenario, change, why", [
    ("sync", lambda result: without(result, "worker2", "image"), "worker2: image"),
    ("hop", lambda result: turned(result, "cluster", "ceph-rollout", "WARN"), "cluster: ceph-rollout: "),
    ("sync", lambda result: turned(result, "cluster", "kubevirt", "WARN"), "cluster: kubevirt: "),
    # the check of the operator, which the sync is for, was never seen
    ("sync", lambda result: turned(result, "cluster", "sync-readiness", "WARN"), "cluster: sync-readiness: "),
    ("sync", lambda result: turned(result, "cluster", "component", "WARN"), "no component"),
    ("sync", lambda result: dict(result, checks=[]), "cluster: guest"),
    ("hop", lambda result: dict(result, migrations=[{"by": "update", "seconds": 3}]), "no drain"),
    ("hop", lambda result: dict(result, migrations=[]), "no drain"),
    ("hop", lambda result: without(result, "control", "boots"), "control: boots"),
])
def test_a_green_run_that_did_not_look_is_a_red_run(tmp_path, scenario, change, why):
    result = change(real_sync() if scenario == "sync" else real_hop())
    report = sync_report(tmp_path, result) if scenario == "sync" else Report(
        tmp_path, dict(HOP, version="v2.7.8"), result)
    # GitHub's own word for the run is then red too
    assert (report.code, report.outcome) == (1, "outcome=error")
    assert report.left["result"] == "incomplete" and any(why in text for text in report.left["missing"])
    assert "No lab test of v2." in report.said and why in report.said


@pytest.mark.parametrize("change", [
    {"size": "lab-2node"}, {"workloads": "none"}, {"via": "command"}, {"start": "v2.8.0"}])
def test_a_sync_with_other_inputs_is_as_green_as_before_and_does_not_count(tmp_path, waiting, change):
    # it has the name of a lab test: only this job knows that it is none
    inputs = dict(SYNC, **dict(change, version="v2.8.1"))
    result = dict(real_sync(), **{key: text for key, text in change.items() if key != "start"})
    report = Report(tmp_path, inputs, without(result, "cluster", "guest"))
    assert (report.code, report.outcome) == (0, "outcome=passed"), report.said
    assert "does not count for v2.8.1: %s is" % next(iter(change)) in report.said
    # and it says so in place of anything that a lab left there
    assert {key: report.left[key] for key in change} == change and report.left["missing"] == []
    waiting.lab_run("v2.8.1", title=report.run["display_title"])
    [(entry, usual)] = waiting.lab["v2.8.1"]
    waiting.lab["v2.8.1"] = [(entry, dict(report.left, assets=usual["assets"]))]
    stays(waiting, "waiting for a lab since 2026-12-29: no lab run of it began yet")
    waiting.lab["v2.8.1"] = [(entry, dict(report.left, assets=usual["assets"], **LAB_INPUTS["cluster"]))]
    assert waiting.ask()[0] == PROMOTE


def test_the_second_of_two_hops_counts_as_the_first(tmp_path):
    results = {("a", "v2.7.7"): real_hop(start="v2.7.7"),
               ("b", "v2.7.2"): without(real_hop(), "cluster", "guest")}
    report = Report(tmp_path, dict(HOP, version="v2.7.8"), results)
    assert (report.code, report.left["result"]) == (1, "incomplete")


@pytest.mark.parametrize("field", ["graph_sha256", "manifest_sha256"])
@pytest.mark.parametrize("text", ["3" * 64, None])
@pytest.mark.parametrize("passed", [True, False])
def test_a_lab_that_used_another_file_gave_no_answer(tmp_path, field, text, passed):
    report = sync_report(tmp_path, dict(real_sync(passed=passed), **{field: text}))
    assert (report.code, report.left["result"]) == (1, "error")
    assert "The result is of another test: %s" % field in report.said


STARTED = {"node": "cluster", "name": "start", "result": "PASS", "text": "x"}


@pytest.mark.parametrize("checks, word", [
    ([], "no-start"),                                                   # the install, or Ceph on it
    ([dict(STARTED, result="FAIL")], "no-start"),
    ([dict(STARTED, name="ceph-rollout")], "no-start"),
    ([dict(STARTED, node="control")], "no-start"),
    ([STARTED], "failed"),
    ([dict(STARTED, name="can-start", result="FAIL")], "failed"),       # with the candidate's graph
    ([STARTED, dict(STARTED, name="sync", result="FAIL")], "failed"),
])
def test_a_test_fails_only_from_where_the_candidate_has_a_part_in_it(tmp_path, checks, word):
    report = sync_report(tmp_path, real_sync(passed=False, failures=["x"], checks=checks))
    assert (report.code, report.outcome, report.left["result"]) == (1, "outcome=failed", word)


def after_a_sync(passed=True, **fields):
    """The real hop as one from v2.7.7, a cluster patch: its sync comes first."""
    first = {"scenario": "sync", "version": "v2.7.7", "start": "v2.7.2", "image": "v2.7.2", "hops": [], "seconds": 700,
             "sync_seconds": 355 if passed else None, "via": "operator", "nodes": 3, "passed": passed, "failures": [],
             "checks": []}
    return real_hop(start="v2.7.7", image="v2.7.2", sync=first, **fields)


def test_a_hop_from_a_cluster_patch_is_one_of_the_two(tmp_path):
    results = {("hop-from-v2.7.7", "v2.7.7"): after_a_sync(), ("hop-from-v2.7.2", "v2.7.2"): real_hop()}
    report = Report(tmp_path, dict(HOP, version="v2.7.8"), results)
    assert (report.code, report.left["result"], report.left["starts"]) == (0, "passed", ["v2.7.7", "v2.7.2"])
    assert "Before the hop: v2.7.7 synced on image release v2.7.2 in 6 minutes" in report.said


def test_a_red_sync_before_the_hop_says_nothing_about_the_candidate(tmp_path):
    red = after_a_sync(passed=False, failures=["the sync to v2.7.7, before the hop: cluster: FAIL sync  x"], checks=[],
                       hop_seconds=None)
    red["passed"] = False
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
    results = {("a", "v2.7.7"): red, ("b", "v2.7.2"): real_hop()}
    report = Report(tmp_path / "one", dict(HOP, version="v2.7.8"), results)
    # so one more run starts by itself, and the candidate has no red test
    assert (report.code, report.outcome, report.left["result"]) == (1, "outcome=error", "no-start"), report.said
    assert "The hop never began: the sync to v2.7.7" in report.said and "nothing about v2.7.8" in report.said
    # the other hop was red, and that one is about the candidate
    results["b", "v2.7.2"] = real_hop(passed=False, checks=[STARTED])
    report = Report(tmp_path / "two", dict(HOP, version="v2.7.8"), results)
    assert (report.code, report.outcome, report.left["result"]) == (1, "outcome=failed", "failed"), report.said


@pytest.mark.parametrize("sync,word", [({"version": "v2.7.7", "passed": False}, "no-start"), ({}, "error")])
def test_a_green_hop_whose_sync_was_not_green_is_no_answer(tmp_path, sync, word):
    results = {("a", "v2.7.7"): after_a_sync(), ("b", "v2.7.2"): real_hop()}
    results["a", "v2.7.7"]["sync"] = sync
    report = Report(tmp_path, dict(HOP, version="v2.7.8"), results)
    assert (report.code, report.outcome, report.left["result"]) == (1, "outcome=error", word), report.said


def test_one_hop_that_failed_is_enough(tmp_path):
    results = {("a", "v2.7.7"): real_hop(start="v2.7.7", passed=False, checks=[]),
               ("b", "v2.7.2"): real_hop(passed=False, checks=[STARTED])}
    assert Report(tmp_path, dict(HOP, version="v2.7.8"), results).left["result"] == "failed"


@pytest.mark.parametrize("jobs, word", [
    ({"runner_name": "", "conclusion": "cancelled"}, "no-lab"), ({}, "error")])
def test_a_run_without_an_answer_says_that_too(tmp_path, jobs, word):
    report = sync_report(tmp_path, None, jobs=jobs)
    assert (report.code, report.left["result"], report.left["starts"]) == (1, word, [])


@pytest.mark.parametrize("fields", [
    {"head_branch": "ra/259-lab-gate"}, {"event": "push"}, {"display_title": "Lab"},
    {"display_title": OWN + ", with another graph"}])
def test_a_run_that_is_no_lab_test_of_a_candidate_leaves_nothing(tmp_path, fields):
    # and is as green as before
    report = sync_report(tmp_path, without(real_sync(), "cluster", "guest"), run=fields)
    assert (report.code, report.left, report.outcome) == (0, None, "outcome=passed")


def test_a_run_that_github_does_not_name_is_not_green(tmp_path):
    report = sync_report(tmp_path, real_sync(), run={"display_title": None})
    assert (report.code, report.left, report.outcome) == (1, None, "outcome=error")


def test_the_last_word_has_a_hosted_job():
    job = LAB_YAML["jobs"]["report"]
    assert job["runs-on"] == "ubuntu-24.04" and set(job["permissions"].values()) == {"read"}
    keeps = [(name, step) for name, job in LAB_YAML["jobs"].items() for step in job["steps"]
             if (step.get("with") or {}).get("name") == "check-result-lab"]
    [(name, step)] = keeps
    # a lab can upload an artifact of any name while its job runs
    assert name == "report" and step == job["steps"][-1] and step["with"]["overwrite"] is True
    assert "github.ref == 'refs/heads/main'" in step["if"] and "always()" in step["if"]
    assert step["with"]["path"] == "lab.json" and "scenario" in job["needs"]
    # GitHub drops what waits for a lab after a day, and a candidate can wait for weeks
    assert step["with"]["retention-days"] == 90
    # nothing that a lab made may come to that path
    [download] = [step for step in job["steps"] if "download" in step.get("uses", "")]
    assert download["with"]["path"] == "result"


# --- the scripts and the workflow that start it ----------------------------------------------------
class Starts(GitHub):
    """The fake GitHub, with lab.yaml: a run that is started gets its title from
    lab.yaml's own run-name, and is in the list after ``late`` looks."""

    def __init__(self, world, late=0):
        super().__init__(world)
        self.api.update(start="", started=[], late=late)

    def look(self):
        """What GitHub's list shows for each run that was started."""
        return [{"id": 900 + number, "display_title": title(**inputs), "event": "workflow_dispatch",
                 "head_branch": "main", "status": "queued", "conclusion": None, "run_attempt": 1,
                 "run_started_at": THURSDAY, "updated_at": THURSDAY,
                 "html_url": "https://github.com/gpillon/k4all/actions/runs/%d" % (900 + number)}
                for number, inputs in enumerate(self.api["started"])]


NEWEST = API + "actions/workflows/lab.yaml/runs?branch=main&event=workflow_dispatch&per_page=20"


def start_lab(world, kind="start", github=None, listed=None, **env):
    """lab-start.sh. ``listed``: the titles that the list shows afterwards."""
    github = github or Starts(world)
    known = [run for runs in world.lab.values() for run, _ in runs]
    if listed is None:
        listed = [LAB_TITLES["cluster"] % "v2.8.1"]
    github.api[NEWEST] = {"workflow_runs": [
        {"id": 900 + number, "display_title": text, "html_url": "https://new/%d" % number}
        for number, text in enumerate(listed)] + known}
    proc, calls = github.script("lab-start.sh", kind, **dict({"SEEN_WAIT": "0", "SEEN_LIMIT": "0"}, **env))
    return proc, writes_of(calls), github


def test_it_starts_the_lab_test_of_the_candidate_on_main(waiting):
    proc, writes, github = start_lab(waiting)
    assert proc.returncode == 0, proc.stderr
    assert writes == [["gh", "workflow", "run", "lab.yaml", "--repo", "gpillon/k4all", "--ref", "main", "--json"]]
    assert github.api["started"] == [dict(SYNC, version="v2.8.1")]
    assert "Started: https://new/0" in proc.stdout
    # its title is the one that the planner waits for, and the next look finds it
    waiting.lab["v2.8.1"] = [(run, None) for run in github.look()]
    proc, writes, _ = start_lab(waiting)
    assert (proc.returncode, writes) == (0, []) and "one is enough" in proc.stdout


@pytest.mark.parametrize("make", [
    lambda world: None, lambda world: world.lab_run("v2.8.1", **OPEN),
    lambda world: world.lab_run("v2.8.1"), lambda world: world.lab_run("v2.8.1", "failed"),
    lambda world: world.block("v2.8.1")])
def test_a_dry_run_starts_nothing(waiting, make):
    make(waiting)
    proc, writes, _ = start_lab(waiting, kind="dry-run")
    assert (proc.returncode, writes) == (0, []), proc.stderr
    if not waiting.lab and not waiting.graph["clusterPatches"][0]["blocked"]:
        assert "nothing was started" in proc.stdout and '"scenario": "sync"' in proc.stdout


@pytest.mark.parametrize("make", [
    lambda world: world.lab_run("v2.8.1", **OPEN), lambda world: world.lab_run("v2.8.1"),
    lambda world: world.lab_run("v2.8.1", "failed"), lambda world: world.block("v2.8.1")])
def test_with_nothing_to_start_it_is_green(waiting, make):
    make(waiting)
    proc, writes, _ = start_lab(waiting)
    assert (proc.returncode, writes) == (0, []), proc.stderr


@pytest.mark.parametrize("gone", ["releases", "tags", LAB_RUNS % "2026-12-29T10:00:00Z", "lab.json 501"])
def test_it_never_starts_one_blindly(waiting, gone):
    # what it could not read may be a run that is going on, or a red result
    waiting.lab_run("v2.8.1", "failed")
    github = Starts(waiting)
    assert gone in github.api
    github.api[gone] = None
    proc, writes, _ = start_lab(waiting, github=github)
    assert proc.returncode == 1 and writes == [] and "could not check" in proc.stdout


@pytest.mark.parametrize("fields", [
    {"head_branch": "x"}, {"event": "schedule"}, {"title": OWN.replace("v2.8.1", "v2.7.8")},
    {"status": "in_progress", "conclusion": None}])
def test_what_another_run_left_is_not_even_fetched(waiting, fields):
    waiting.lab_run("v2.8.1", "failed", **fields)
    github = GitHub(waiting)
    left = API + "actions/runs/501/artifacts?name=check-result-lab"
    assert {left, "lab.json 501"} <= set(github.api)
    github.api.update({left: None, "lab.json 501": None})
    proc, calls = github.script("promote-facts.sh", waiting.path / "fetched")
    assert proc.returncode == 0, proc.stderr
    # GitHub gives 100 runs at a time, and one that goes on may be on the next page
    [runs] = [call for call in calls if any("lab.yaml/runs" in word for word in call)]
    assert "--paginate" in runs


@pytest.mark.parametrize("machine, state", [(None, "waiting"), (LAB_ONE, "running")])
def test_the_facts_say_whether_a_lab_took_the_run(waiting, machine, state):
    waiting.lab_run("v2.8.1", **dict(QUEUED, machine=machine))
    waiting.lab_run("v2.8.1", "error", after=5)
    github = GitHub(waiting)
    # only of a run that goes on: the others have their result
    github.api[API + "actions/runs/502/jobs?per_page=100"] = None
    waiting.facts = waiting.path / "fetched"
    proc, _ = github.script("promote-facts.sh", waiting.facts)
    assert proc.returncode == 0, proc.stderr
    assert waiting.ask(write=False)[1]["lab"]["state"] == state


def test_a_start_that_github_refuses_is_red(waiting):
    github = Starts(waiting)
    github.api["start"] = None
    proc, writes, _ = start_lab(waiting, github=github)
    assert proc.returncode != 0 and len(writes) == 1 and "Started" not in proc.stdout


@pytest.mark.parametrize("listed", [[], ["Lab"], [LAB_TITLES["cluster"] % "v2.8.2"]])
def test_a_run_that_never_shows_up_is_red(waiting, listed):
    # the runs before it have its title too
    waiting.lab_run("v2.8.1", "error")
    proc, writes, _ = start_lab(waiting, listed=listed)
    assert proc.returncode == 1 and len(writes) == 1
    assert "does not list the run" in proc.stderr


@pytest.mark.parametrize("kind", ["", "schedule", "dispatch"])
def test_the_script_guesses_no_kind(waiting, kind):
    proc, writes, _ = start_lab(waiting, kind=kind)
    assert proc.returncode != 0 and writes == []


CANDIDATE = yaml.safe_load(WORKFLOWS["lab-candidate.yaml"])
START, WAIT, NEXT = (CANDIDATE["jobs"][name] for name in ("start", "wait", "next"))


@pytest.mark.parametrize("facts, kind", [
    ({"event": "schedule"}, "start"), ({"event": "workflow_run"}, "start"),
    ({"event": "workflow_run", "ref": "refs/heads/x"}, "dry-run"),
    ({"event": "workflow_dispatch", "dry_run": False}, "start"),
    ({"event": "workflow_dispatch", "dry_run": True}, "dry-run"),
    ({"event": "workflow_dispatch", "dry_run": "false"}, "dry-run"),
    ({"event": "workflow_dispatch", "dry_run": False, "ref": "refs/heads/x"}, "dry-run"),
    ({"event": "workflow_dispatch", "dry_run": False, "ref": "refs/tags/main"}, "dry-run"),
    ({"event": "push"}, "dry-run"), ({"event": "pull_request"}, "dry-run"),
])
def test_only_main_starts_a_lab_run(facts, kind):
    [step] = [step for step in START["steps"] if "run" in step]
    assert value(step["env"]["KIND"], **facts) == kind
    group = value(START["concurrency"]["group"], **facts)
    assert group == ("lab-candidate" if kind == "start" else "lab-candidate-dry-run")
    assert START["concurrency"]["cancel-in-progress"] is False
    assert 'lab-start.sh "$KIND"' in step["run"] and "${{" not in step["run"]


def test_it_runs_by_itself_and_by_hand_and_for_no_pull_request():
    assert triggers(CANDIDATE) == {"schedule", "workflow_dispatch", "workflow_run"}
    [schedule] = CANDIDATE[True]["schedule"]
    minute, hour, *days = schedule["cron"].split()
    # a lab that comes back finds the test on the same day
    assert int(minute) % 15 and hour == "*/3" and days == ["*", "*", "*"]
    inputs = CANDIDATE[True]["workflow_dispatch"]["inputs"]
    assert inputs["dry_run"]["type"] == "boolean" and inputs["dry_run"]["default"] is True


@pytest.mark.parametrize("event, build, looks", [
    ("schedule", None, True), ("workflow_dispatch", None, True),
    ("workflow_run", ("push", "v2.8.1"), True),
    # the nightly build, a merge to main, and a dispatch for a tag publish no release
    ("workflow_run", ("schedule", "main"), False), ("workflow_run", ("push", "main"), False),
    ("workflow_run", ("workflow_dispatch", "v2.8.1"), False)])
def test_it_looks_as_soon_as_the_build_of_a_tag_has_ended(event, build, looks):
    end = CANDIDATE[True]["workflow_run"]
    assert end["types"] == ["completed"]
    # that workflow: by its name, with tags, and never for a pull request
    [source] = [doc for doc in map(yaml.safe_load, WORKFLOWS.values()) if [doc["name"]] == end["workflows"]]
    assert "v*" in source[True]["push"]["tags"] and "release-cluster-patch" in source["jobs"]
    assert triggers(source) == {"push", "schedule", "workflow_dispatch"}
    asked = build and SimpleNamespace(event=build[0], head_branch=build[1])
    text = START["if"].strip()[3:-2].replace("&&", " and ").replace("||", " or ")
    assert bool(eval(text, {"__builtins__": {}}, {      # our own file
        "github": SimpleNamespace(event_name=event, event=SimpleNamespace(workflow_run=asked)),
        "startsWith": str.startswith})) is looks


def test_the_job_that_starts_it_can_do_little_else():
    assert CANDIDATE["permissions"] == {"contents": "read"}
    assert START["permissions"] == {"contents": "read", "actions": "write"}
    assert START["runs-on"] == "ubuntu-24.04" and "environment" not in START
    assert "secrets." not in WORKFLOWS["lab-candidate.yaml"]
    checkout = START["steps"][0]
    assert checkout["with"] == {"ref": "${{ github.ref }}", "persist-credentials": False}
    for step in START["steps"]:
        assert "uses" not in step or re.search(r"@[0-9a-f]{40}$", step["uses"])
    with open(os.path.join(UPGRADE, "lab-start.sh"), encoding="utf-8") as fh:
        text = "\n".join(line for line in fh if not line.lstrip().startswith("#"))
    assert len(re.findall(r"gh workflow", text)) == 1 and "--ref main" in text
    assert not re.search(r"gh (release|pr|issue|run)|--method|-X |git push", text)


@pytest.mark.parametrize("code", [0, 1])
def test_a_start_that_fails_is_a_red_run(tmp_path, code):
    [step] = [step for step in START["steps"] if "run" in step]
    script = tmp_path / "bootc" / "upgrade" / "lab-start.sh"
    script.parent.mkdir(parents=True)
    script.write_text('echo "asked: $1"\nexit %d\n' % code)
    proc = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=tmp_path, check=False, capture_output=True,
                          text=True, env=dict(os.environ, KIND="start", GITHUB_STEP_SUMMARY=str(tmp_path / "summary")))
    assert (proc.returncode, proc.stdout, (tmp_path / "summary").read_text()) == (
        code, "asked: start\n", "asked: start\n")


def test_nobody_else_starts_the_lab_test():
    # two places that start it would start it twice
    for name, text in WORKFLOWS.items():
        assert name == "lab-candidate.yaml" or "lab-start.sh" not in text


def test_a_lab_run_that_was_started_leads_to_the_promotion(waiting):
    """Published, tested, promoted: with the fake GitHub of the promotion."""
    proc, _, github = start_lab(waiting)
    assert proc.returncode == 0
    [seen] = github.look()
    waiting.lab_run("v2.8.1", title=seen["display_title"], after=30)
    proc, writes, said = promotion(waiting)
    assert proc.returncode == 0, proc.stderr
    assert verbs(writes) == ["release upload", "release edit"] and said["red"] == []
