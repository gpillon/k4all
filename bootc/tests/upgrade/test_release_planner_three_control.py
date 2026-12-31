"""The lab test on three control planes (#437) in the rules of the promotion: with the switch
off (CONTROLS_FOR), as it is, no release waits for it. With it on, a release with an image does.
And the pages that tell what the lab tested."""

import json
import os
import re
import subprocess

import pytest

import test_lab_three_control as layout
from conftest import REPO
from test_lab_workflow import WORKFLOWS
from test_release_planner_lab_gate import (
    COMPARED, HOP, INPUTS, MOVED, QUEUED, RUNS, SYNC, Report, in_process, lab_due, moving, real_hop, real_sync, title,
    turned, without, world)  # noqa: F401
from test_release_planner_promote import GRAPH, LAB_TITLES, PROMOTE, STAY, stays

from release_planner import history, history_texts, lab_gate, results, status     # planner.py has put it on the path

LAB = os.path.join(REPO, "bootc", "tests", "lab")
WHERE = ", on three control planes"
SIZE = {"size": "lab-3control"}
OWN = ("controls", "api-address", "etcd-members", "ingress-nodes")
HOP_THREE = {"scenario": "hop", "size": "lab-3control", "workloads": "ceph-vm"}


@pytest.fixture
def on(monkeypatch):
    """The switch, as the change of one word turns it on."""
    monkeypatch.setattr(lab_gate, "CONTROLS_FOR", ("node",))


def controls_run(world, tag, left="passed", kind="node", result=None, cilium=False, **fields):  # noqa: F811
    """A run on three control planes for ``tag``."""
    world.lab_run(tag, **dict({"left": left}, **fields), title=LAB_TITLES[kind] % tag + WHERE + ", with Cilium" * cilium,
                  result=dict({"size": "lab-3control", "start": "", "starts": ["v2.8.0"]}, **(result or {})))


def candidate(world, kind="node", tag="v2.8.1"):  # noqa: F811
    """A candidate that has all but this test."""
    return moving(world, tag, kind=kind)


# --- the name of the run and its inputs --------------------------------------------------------
@pytest.mark.parametrize("kind, inputs", [("cluster", SYNC), ("node", HOP)])
def test_github_gives_the_run_the_title_that_the_planner_looks_for(kind, inputs):
    ours = lab_gate.inputs_of(kind, "v2.8.1", "three-control")
    assert ours == dict({key: text for key, text in inputs.items() if key != "start"}, version="v2.8.1", **SIZE)
    assert title(**ours) == lab_gate.title_of(ours) == LAB_TITLES[kind] % "v2.8.1" + WHERE
    run = {"event": "workflow_dispatch", "head_branch": "main", "display_title": title(**ours)}
    assert lab_gate.test_of(run) == (kind, "v2.8.1", "three-control")
    assert lab_gate.test_of(dict(run, head_branch="ra/x")) is None
    # one hop, from the newest release with an image: that is the default of the input
    assert lab_gate.unnamed(kind, "three-control") == dict(lab_gate.unnamed(kind), start="", **SIZE)
    for name, text in ours.items():
        assert name == "version" or text in INPUTS[name]["options"]
    subprocess.run([os.path.join(LAB, "lab-inputs.sh"), ours["scenario"], ours["size"], ours["workloads"], "none",
                    ours.get("via", "command"), "calico"], check=True)


@pytest.mark.parametrize("change, more", [
    ({}, ""), ({"cni": "cilium"}, ", with Cilium"), ({"graph": "https://x/g.json"}, ", with another graph"),
    ({"scenario": "install", "fault": "etcd-away"}, ", broken on purpose: etcd-away"),
    ({"cni": "cilium", "graph": "https://x/g.json", "fault": "hold"},
     ", with Cilium, with another graph, broken on purpose: hold")])
def test_the_title_says_the_layout_first(change, more):
    inputs = dict(HOP_THREE, version="v2.9.0", **change)
    text = title(**inputs)
    assert text == lab_gate.title_of(inputs) == "Lab: %s of v2.9.0%s%s" % (inputs["scenario"], WHERE, more)
    assert lab_gate.version_of(text) == "v2.9.0"
    found = lab_gate.test_of({"event": "workflow_dispatch", "head_branch": "main", "display_title": text})
    assert found == (None if change else ("node", "v2.9.0", "three-control"))


@pytest.mark.parametrize("inputs", [
    dict(kind, version="v2.8.3", **more) for kind in (SYNC, HOP, {"scenario": "install", "size": "lab-2node"},
                                                      {"scenario": "smoke"})
    for more in ({}, {"cni": "cilium"}, {"fault": "hold"})])
def test_no_other_run_has_another_name_than_before(inputs):
    assert "control" not in title(**inputs) and title(**inputs) == lab_gate.title_of(inputs)


def test_a_smoke_test_has_no_size():
    inputs = {"scenario": "smoke", "version": "v2.9.0", **SIZE}
    assert title(**inputs) == lab_gate.title_of(inputs) == "Lab: smoke of v2.9.0"


# --- the switch is off -------------------------------------------------------------------------
def test_the_switch_is_off():
    """No release waits for a test that has not been green in the lab yet."""
    assert lab_gate.CONTROLS_FOR == ()
    assert [lab_gate.tests_for(kind) for kind in lab_gate.TESTS] == [["calico", "cilium"]] * 2


@pytest.mark.parametrize("kind", ["cluster", "node"])
@pytest.mark.parametrize("runs", [
    [], [("failed", {})], [("error", {})] * 3, [(None, QUEUED)], [(None, dict(QUEUED, machine="k4all-lab-x"))],
    [("incomplete", {})], [("failed", {}), (None, QUEUED)]])
def test_off_nothing_waits_for_it_and_nothing_is_held(world, kind, runs):  # noqa: F811
    candidate(world, kind)
    before, start = world.ask()[1], lab_due(world)[1]
    for number, (left, fields) in enumerate(runs):
        controls_run(world, "v2.8.1", **dict({"after": 60 + 60 * number, "left": left}, **fields), kind=kind)
    code, decision, report = world.ask()
    assert (code, decision["red"], decision["results"], decision["lab"]) == (
        PROMOTE, [], before["results"], before["lab"])
    red = [line for line in decision["lines"] if "three control planes" in line]
    assert red == (["the lab test on three control planes failed (%s502). No release waits for that test" % RUNS]
                   if runs and runs[0][0] == "failed" else [])
    assert [line for line in decision["lines"] if line not in red] == before["lines"]
    assert lab_due(world)[1] == start


@pytest.mark.parametrize("left, cilium", [("passed", False), (None, False), (None, True)])
def test_off_a_run_of_it_keeps_no_other_test_from_starting(world, left, cilium):  # noqa: F811
    moving(world, lab=None, cilium=MOVED)
    before = lab_due(world)[1]
    assert before["start"] and before["inputs"]["size"] == "lab-3node"
    waits = stays(world)["red"]
    controls_run(world, "v2.8.1", kind="cluster", cilium=cilium, **({} if left else QUEUED))
    after = lab_due(world)[1]
    assert dict(after, runs=[]) == dict(before, runs=[])
    assert stays(world)["red"] == waits


def test_a_run_that_does_not_say_what_it_is_still_holds(world):  # noqa: F811
    moving(world, lab=None)
    world.lab_run("v2.8.1", title="Lab: hop of v2.8.1, on four control planes", **QUEUED)
    assert not lab_due(world)[1]["start"]


@pytest.mark.parametrize("kind", ["cluster", "node"])
def test_off_a_green_one_is_told_in_what_was_tested(world, kind):  # noqa: F811
    candidate(world, kind)
    controls_run(world, "v2.8.1", kind=kind, after=90)
    code, decision, report = world.ask()
    assert code == PROMOTE
    assert decision["results"][-1] == {"check": "lab-three-control", "result": "passed", "run": RUNS + "502"}
    assert "lab on three control planes: passed (%s502), %s from v2.8.0" % (
        RUNS, {"cluster": "sync", "node": "hop"}[kind]) in report
    # the text of the release names it
    text = results.tested(decision["results"])
    assert "with three control planes behind one address (kube-vip)" in text and RUNS + "502" in text
    # and the state is that of the test that counts
    assert (decision["lab"]["state"], [one["cni"] for one in decision["lab"]["tests"]]) == ("green", ["calico"])


@pytest.mark.parametrize("change", [
    {"result": {"size": "lab-3node"}}, {"result": {"workloads": "none"}}, {"result": {"start": "both"}},
    {"head_branch": "ra/437"}, {"conclusion": "failure"}])
def test_a_green_one_that_is_another_test_is_not_told(world, change):  # noqa: F811
    candidate(world)
    controls_run(world, "v2.8.1", after=90, **change)
    code, decision, report = world.ask()
    assert code == PROMOTE and "three control planes" not in report


def test_a_run_on_three_control_planes_is_not_the_test_on_one(world):  # noqa: F811
    moving(world, lab=None, kind="node")
    controls_run(world, "v2.8.1")
    decision = stays(world, "v2.8.1 is waiting for a lab since")
    assert not [one for one in decision["results"] if "lab" in one["check"]]
    assert lab_due(world)[1]["inputs"] == dict(HOP, version="v2.8.1")


# --- the switch is on --------------------------------------------------------------------------
@pytest.mark.parametrize("tag, kind", [("v2.8.1", "patch")])
def test_on_a_release_with_an_image_needs_it_as_the_last_one(world, on, tag, kind):  # noqa: F811
    world.node(tag, kind=kind, checks=("kind-e2e", "vm-test"))
    decision, start = in_process(world)
    assert start["inputs"] == dict(HOP, version=tag)
    assert "%s is waiting for a lab on three control planes since 2026-12-29: no lab run of it began yet. " \
        "It starts when the others are green" % tag in " ".join(decision["red"] + decision["lines"])
    world.lab_run(tag)
    decision, start = in_process(world)
    assert start["start"] and start["inputs"] == dict(HOP_THREE, version=tag)
    assert start["title"] == "Lab: hop of %s, on three control planes" % tag
    assert [(one["cni"], one["state"]) for one in decision["lab"]["tests"]] == [
        ("calico", "green"), ("three-control", "waiting")]
    controls_run(world, tag, after=120)
    decision, start = in_process(world)
    assert not start["start"] and decision["lab"]["state"] == "green"
    assert "lab-three-control" in [one["check"] for one in decision["results"]] or kind == "minor"


@pytest.mark.parametrize("left, fields, start, why", [
    ("failed", {}, False, "the check lab on three control planes is not green: the test failed"),
    ("error", {}, True, "is waiting for a lab on three control planes since"),
    ("incomplete", {}, True, "is waiting for a lab on three control planes since"),
    (None, QUEUED, False, "is waiting for a lab on three control planes since")])
def test_on_a_red_or_a_missing_one_holds_the_release(world, on, left, fields, start, why):  # noqa: F811
    candidate(world)
    controls_run(world, "v2.8.1", **dict({"left": left, "after": 90}, **fields))
    decision, due = in_process(world)
    assert decision["action"] == "stay" and any(why in reason for reason in decision["red"]), decision["red"]
    assert due["start"] is start


def test_on_with_cilium_there_are_three_one_after_the_other(world, on):  # noqa: F811
    moving(world, kind="node", lab=None, cilium=MOVED)
    want = [("calico", {}), ("cilium", {"cilium": True}), ("three-control", None)]
    for number, (name, fields) in enumerate(want):
        decision, start = in_process(world)
        assert start["title"] == lab_gate.title_of(lab_gate.inputs_of("node", "v2.8.1", name)), start
        assert [one["state"] for one in decision["lab"]["tests"]] == ["green"] * number + ["waiting"] * (3 - number)
        if fields is None:
            controls_run(world, "v2.8.1", after=20 + 60 * number)
        else:
            world.lab_run("v2.8.1", after=20 + 60 * number, **fields)
    decision, start = in_process(world)
    assert (decision["action"], start["start"]) == ("promote", False)
    assert [one["check"] for one in decision["results"] if "lab" in one["check"]] == ["lab", "lab-cilium", "lab-three-control"]


def test_on_a_cluster_patch_needs_none(world, on):  # noqa: F811
    world.compared["v2.8.1"] = COMPARED
    candidate(world, "cluster")
    controls_run(world, "v2.8.1", "failed", kind="cluster", after=90)
    decision, start = in_process(world)
    assert (decision["action"], start["start"]) == ("promote", False)


def test_on_a_second_run_without_an_answer_is_the_last_that_starts_by_itself(world, on):  # noqa: F811
    candidate(world)
    for after in (90, 180):
        controls_run(world, "v2.8.1", "error", after=after)
    decision, start = in_process(world)
    assert not start["start"]
    assert any("gh workflow run lab.yaml --ref main -f scenario=hop -f size=lab-3control -f workloads=ceph-vm "
               "-f version=v2.8.1" in reason for reason in decision["red"]), decision["red"]


# --- what the run has to have looked at ----------------------------------------------------------
def three(result):
    """The same run on three control planes"""
    names = {"worker1": "control2", "worker2": "control3"}
    checks = [dict(check, node=names.get(check["node"], check["node"])) for check in result["checks"]]
    return dict(result, size="lab-3control", checks=checks + [
        {"node": "cluster", "name": name, "result": "PASS", "text": name + " is well"} for name in OWN])


@pytest.mark.parametrize("result", [real_sync, real_hop])
def test_it_looked_at_the_three_control_planes(result):
    good = three(result())
    assert lab_gate.missing_checks(good, "three-control") == []
    for name in OWN:
        assert lab_gate.missing_checks(without(good, "cluster", name), "three-control") == ["cluster: " + name]
        for level in ("WARN", "FAIL"):
            assert lab_gate.missing_checks(turned(good, "cluster", name, level), "three-control") == [
                "cluster: %s: %s is well" % (name, name)]
    # each of the three nodes, by its own name
    for node in ("control", "control2", "control3"):
        assert lab_gate.missing_checks(without(good, node, "node"), "three-control") == [node + ": node"]
    assert lab_gate.missing_checks(dict(good, cni="cilium"), "three-control") == [
        "the lab made a cluster with cilium, not calico"]
    # a run on one control plane has none of it, and needs none
    assert lab_gate.missing_checks(result()) == []


def test_the_script_writes_the_checks_that_the_gate_asks_for():
    with open(os.path.join(LAB, "lab-control-checks.py"), encoding="utf-8") as fh:
        text = fh.read()
    assert lab_gate.WITH_CONTROLS == OWN and set(OWN) <= lab_gate.MUST_PASS
    for name in OWN:
        assert '"%s"' % name in text


def report(path, result, **inputs):
    path.mkdir(exist_ok=True)
    return Report(path, dict(HOP_THREE, version="v2.7.8", **inputs), result)


def test_a_green_hop_on_three_control_planes_is_the_test(tmp_path, world):  # noqa: F811
    said = report(tmp_path / "good", three(real_hop()))
    assert (said.code, said.left["result"], said.left["size"], said.left["start"]) == (0, "passed", "lab-3control", ""), said.said
    assert "api-address: PASS api-address is well" in said.said and "The lab test of a candidate: passed" in said.said
    said = report(tmp_path / "blind", without(three(real_hop()), "cluster", "etcd-members"))
    assert (said.code, said.left["result"]) == (1, "incomplete") and "cluster: etcd-members" in said.said
    # one from two releases is a test for a person
    said = report(tmp_path / "both", three(real_hop()), start="both")
    assert "This run does not count for v2.7.8: start is 'both', and the lab test of a candidate has ''" in said.said


# --- a minor, from the start of the run to the promotion ----------------------------------------------
def seen_in_a_hop(path, stops):
    """The checks that lab-control-checks.py itself writes about a hop with these stops"""
    found = dict(layout.seen(path / "looks", stops)[1])
    layout.base.write(path / "whole", layout.whole_cluster())
    found.update(layout.said(layout.checks("cluster", path / "whole", "--api", layout.API)))
    return [{"node": "cluster", "name": name, "result": level, "text": text} for name, (level, text) in found.items()]


@pytest.mark.parametrize("stayed, word", [(None, "passed"), ("control3", "incomplete")])
def test_a_green_run_of_this_size_is_the_last_thing_that_a_minor_waits_for(world, tmp_path, stayed, word):  # noqa: F811
    # The rule, lab.yaml, the scripts of the lab and the report each have the size, the title and the checks
    # by themselves. Here each one gets them from the one before it.
    assert lab_gate.CONTROLS_FOR == ()
    world.lab_sizes = WORKFLOWS["lab.yaml"]
    world.node("v2.9.0", kind="minor", min_from="v2.8.0", checks=("vm-test", "kind-e2e", "lab"))
    world.lab["v2.9.0"].pop()
    code, decision, _ = world.ask("v2.9.0", kind="dispatch")
    assert code == STAY and [red for red in decision["red"] if "is waiting for a lab on three control planes" in red] == decision["red"]
    asked = lab_due(world)[1]
    assert asked["start"] and asked["inputs"] == dict(HOP_THREE, version="v2.9.0")
    given = {name: asked["inputs"].get(name, INPUTS[name]["default"]) for name in ("scenario", "size", "workloads", "fault", "via", "cni")}
    assert all(text in INPUTS[name]["options"] for name, text in given.items())
    subprocess.run([os.path.join(LAB, "lab-inputs.sh"), *given.values()], check=True)

    result = three(real_hop(start="v2.8.0"))
    result["checks"] = [check for check in result["checks"] if check["name"] not in OWN] + seen_in_a_hop(
        tmp_path, {key: spells for key, spells in layout.GOOD_HOP.items() if key[0] != stayed})
    (tmp_path / "run").mkdir()
    ran = Report(tmp_path / "run", asked["inputs"], dict(result, version="v2.9.0"))
    assert ran.left["result"] == word and ran.run["display_title"] == asked["title"], ran.said
    world.lab_run("v2.9.0", title=ran.run["display_title"], after=200, conclusion="success" if ran.code == 0 else "failure")
    run, _ = world.lab["v2.9.0"].pop()
    world.lab["v2.9.0"].append((run, dict(ran.left, assets={GRAPH: world.assets["v2.9.0"][GRAPH]})))
    code, decision, _ = world.ask("v2.9.0", kind="dispatch")
    assert code == (STAY if stayed else PROMOTE), decision["red"]
    assert ("lab-three-control" in [one["check"] for one in decision["results"]]) is not bool(stayed)


def test_the_size_that_was_asked_for_is_the_one_that_was_tested(tmp_path):
    said = report(tmp_path / "x", dict(three(real_hop()), size="lab-3node"))
    assert said.code == 1 and "The result is of another test: size lab-3node, not lab-3control" in said.said


@pytest.mark.parametrize("fault, word", [("etcd-away", "etcd-members"), ("address-away", "api-address")])
def test_the_report_says_what_a_fault_has_to_turn_red(tmp_path, fault, word):
    result = turned(three(real_hop()), "cluster", word, "FAIL")
    result = dict(result, scenario="install", passed=False, fault=fault, failures=["cluster: FAIL %s" % word])
    result = {key: text for key, text in result.items() if key not in ("workloads", "image", "start", "hop_seconds", "path")}
    said = Report(tmp_path, {"scenario": "install", "version": "v2.7.8", "size": "lab-3control", "fault": fault},
                  {("install", ""): result}, files={})
    assert said.code == 1 and said.outcome == "outcome=failed" and said.left is None
    assert "Broken on purpose: fault %s. It must turn red: %s" % (fault, word) in said.said, said.said


@pytest.mark.parametrize("level, text", [("FAIL", "the hop WENT ON: x"), ("PASS", "the hop HELD: x")])
def test_the_report_says_what_the_hop_did_without_an_etcd_and_the_run_never_counts(tmp_path, level, text):
    result = turned(three(real_hop()), "cluster", "etcd-members", "FAIL")
    result["checks"] = result["checks"] + [{"node": "cluster", "name": "etcd-pods", "result": "WARN", "text": "two"},
                                           {"node": "cluster", "name": "etcd-next", "result": level, "text": text}]
    result = dict(result, passed=False, fault="etcd-stays-away", workloads="none", failures=["cluster: FAIL etcd-members"])
    said = report(tmp_path, result, fault="etcd-stays-away", workloads="none")
    assert said.code == 1 and said.outcome == "outcome=failed" and said.left is None
    assert "Broken on purpose: fault etcd-stays-away. It must turn red: etcd-members" in said.said
    assert "etcd-next: %s %s" % (level, text) in said.said and "etcd-pods: WARN two" in said.said


# --- the pages -----------------------------------------------------------------------------------
def lab_test(script_name, text):
    """What status-facts.sh or history-facts.sh reads in the name of a run."""
    with open(os.path.join(REPO, "bootc", "upgrade", script_name), encoding="utf-8") as fh:
        [program] = re.findall(r"^lab_test='(.*?)'$", fh.read(), re.M | re.S)
    proc = subprocess.run(["jq", "-c", program], input=json.dumps(text), capture_output=True, text=True, check=True)
    return json.loads(proc.stdout)


@pytest.mark.parametrize("name", ["status-facts.sh", "history-facts.sh"])
def test_the_facts_say_the_layout_and_change_nothing_else(name):
    for more in ("", ", with Cilium", ", with another graph", ", with Cilium, broken on purpose: hold"):
        plain = lab_test(name, "Lab: hop of v2.8.1" + more)
        assert plain and "controls" not in plain
        assert lab_test(name, "Lab: hop of v2.8.1" + WHERE + more) == dict(plain, controls=True)
    assert lab_test(name, "Lab: hop of v2.8.1, on four control planes") is None


def lab_run_of(day, good=True, **test):
    return status.Run(**dict(dict.fromkeys(status.Run._fields), good=good, time=status.read_time("2026-12-%02dT10:00:00Z" % day), test=dict(
        {"scenario": "hop", "version": "v2.8.1", "fault": None, "graph": False, "cni": "calico"}, **test)))


def test_the_status_page_keeps_the_two_layouts_apart():
    one, three_of_them = lab_run_of(29), lab_run_of(30, controls=True)
    assert status._lab_test(three_of_them.test) and not status._lab_test(dict(one.test, controls="x"))
    page = object.__new__(status.State)
    page.releases, page.lab_now = [{"tag": "v2.8.1", "time": status.read_time("2026-12-28T10:00:00Z")}], []
    for runs, said in (([one], "passed"), ([three_of_them], None), ([three_of_them, one], "passed"),
                       ([lab_run_of(30, False, controls=True), one], "failed"),
                       ([three_of_them, lab_run_of(29, False)], "failed")):
        page.lab = runs
        assert page._lab_of("v2.8.1", "node") == said
        assert bool(page._failed_in_the_lab("v2.8.1")) is (said == "failed")


def test_the_status_page_knows_what_the_promotion_says_of_it(world, on):  # noqa: F811
    candidate(world)
    controls_run(world, "v2.8.1", "failed", after=90)
    [red] = in_process(world)[0]["red"]
    assert status.reason_kind(red)[0] == "waits-for-lab"
    world.lab["v2.8.1"].pop()
    controls_run(world, "v2.8.1", after=90)
    controls_run(world, "v2.8.1", after=180, **QUEUED)
    [red] = in_process(world)[0]["red"]
    assert status.AGAIN.match(red) and status.reason_kind(red)[0] == "waits-for-lab"


def test_the_history_has_a_word_for_each_test():
    assert set(history.SCENARIOS) == set(history_texts.EN["scenario"])
    assert {name + "-three-control" for name in ("install", "hop", "sync")} < set(history.SCENARIOS)
