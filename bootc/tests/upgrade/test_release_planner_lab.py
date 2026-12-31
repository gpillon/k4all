"""release-planner.py lab: what a run of the lab workflow says. "No lab was
on" is not "the test failed", and a lab that vanished is neither."""

import ast
import json
import os

import pytest
import yaml

from conftest import REPO
from planner import run

PASSED = {"scenario": "smoke", "version": "v2.7.6", "passed": True, "seconds": 900,
          "fault": "none", "failures": []}
FAILED = dict(PASSED, passed=False, failures=["FAIL pods  not Running and ready: x/y"])


def job(**fields):
    """A job as GET /repos/O/R/actions/runs/N/jobs returns it."""
    return dict({"name": "smoke", "status": "completed", "conclusion": "success",
                 "runner_id": 21, "runner_name": "k4all-lab-0a1b2c3d",
                 "created_at": "2026-12-22T03:18:12Z", "started_at": "2026-12-22T03:20:12Z",
                 "completed_at": "2026-12-22T04:18:12Z",
                 "steps": [{"name": "Set up job", "conclusion": "success"}]}, **fields)


# As the spike of #247 recorded it: no runner, no steps.
NOBODY = {"runner_id": 0, "runner_name": "", "steps": [],
          "started_at": "2026-12-22T03:18:12Z", "completed_at": "2026-12-23T03:18:30Z"}


def report(tmp_path, jobs, result=None, version="v2.7.6", start="", fault="none", name="smoke",
           size="lab-3node", workloads="none", untested=None, image="", more=()):
    facts = tmp_path / "jobs.json"
    facts.write_text(json.dumps({"total_count": len(jobs), "jobs": jobs}))
    path = tmp_path / "result.json"
    if result is not None:
        path.write_text(result if isinstance(result, str) else json.dumps(result))
    output = tmp_path / "output"
    proc = run("lab", "--jobs", facts, "--job", name, "--result", path, "--output", output,
               "--scenario", name.split("-")[0], "--version", version, "--start", start, "--image", image, "--fault", fault,
               "--size", size, "--workloads", workloads,
               *(["--untested", untested] if untested else []), *more)
    return proc, output.read_text() if output.exists() else ""


def test_a_green_lab_run_passes(tmp_path):
    proc, output = report(tmp_path, [job(name="latest"), job()], PASSED)
    assert proc.returncode == 0, proc.stderr
    assert output == "outcome=passed\n"
    assert "smoke of v2.7.6, 15 minutes" in proc.stdout


@pytest.mark.parametrize("jobs,result,version,outcome", [
    ([job()], dict(PASSED, version="v2.8.0"), "v2.8.0", "passed"),
    ([job(**NOBODY)], None, "v2.8.0", "no-lab"),
    ([], None, "", "error")])                       # the job Release failed
def test_a_run_that_could_not_test_latest_says_so_first(tmp_path, jobs, result, version, outcome):
    proc, output = report(tmp_path, jobs, result, version=version, untested="v2.8.1")
    assert output == "outcome=%s\n" % outcome
    first, second = proc.stdout.split("\n## ")
    assert first.startswith("## NOT TESTED: v2.8.1, the Latest release\n")
    assert second.startswith("Lab test: %s\n" % outcome)
    for word in ("cluster patch", "no ISO", "scenario `sync`", "version `v2.8.1`"):
        assert word in first
    assert ("its image release v2.8.0" in first) is bool(version)


def test_a_run_of_what_was_asked_for_has_no_such_section(tmp_path):
    assert "NOT TESTED" not in report(tmp_path, [job()], PASSED)[0].stdout


def test_an_install_says_how_long_it_took(tmp_path):
    result = dict(PASSED, scenario="install", size="lab-2node", nodes=2, seconds=3000,
                  download_seconds=600, install_seconds=1260)
    proc, _ = report(tmp_path, [job(name="install")], result, name="install", size="lab-2node")
    assert "install of v2.7.6, 50 minutes" in proc.stdout
    assert "2 nodes (lab-2node) installed, joined and Ready in 21 minutes" in proc.stdout
    assert "after 10 minutes of downloads" in proc.stdout
    proc, _ = report(tmp_path, [job(name="install", conclusion="failure")],
                     dict(result, passed=False, failures=["x"], install_seconds=None), name="install",
                     size="lab-2node")
    assert "The nodes were never all Ready" in proc.stdout


def test_an_install_that_stood_still_shows_in_a_green_run(tmp_path):
    result = dict(PASSED, scenario="install", size="lab-2node", nodes=2, download_seconds=600,
                  install_seconds=1260, install_stalls=["worker1: the install stood still"])
    proc, output = report(tmp_path, [job(name="install")], result, name="install", size="lab-2node")
    assert output == "outcome=passed\n"
    assert "Not a clean install: worker1: the install stood still" in proc.stdout
    proc, _ = report(tmp_path, [job(name="install")], dict(result, install_stalls=[]), name="install",
                     size="lab-2node")
    assert "Not a clean install" not in proc.stdout


def test_a_hop_says_where_it_went_and_how_long_it_took(tmp_path):
    result = dict(PASSED, scenario="hop", version="v2.7.7", start="v2.7.1", size="lab-3node",
                  path=["v2.7.2", "v2.7.7"], nodes=3, seconds=6000, download_seconds=600,
                  install_seconds=720, hop_seconds=1500, workloads="none")
    asked = {"name": "hop", "version": "v2.7.7", "start": "v2.7.1"}
    proc, _ = report(tmp_path, [job(name="hop")], result, **asked)
    assert "hop of v2.7.7, 100 minutes" in proc.stdout
    assert "v2.7.1 -> v2.7.2 -> v2.7.7 through the ClusterUpgrade in 25 minutes" in proc.stdout
    proc, _ = report(tmp_path, [job(name="hop", conclusion="failure")],
                     dict(result, passed=False, failures=["x"], hop_seconds=None), **asked)
    assert "The hop v2.7.1 -> v2.7.2 -> v2.7.7 did not end" in proc.stdout


def test_a_hop_from_a_cluster_patch_has_the_time_of_both_steps(tmp_path):
    checks = [{"node": "cluster", "name": "ceph-progress", "result": "PASS", "text": "all went on"},
              {"node": "cluster", "name": "guest", "result": "WARN", "text": "one migration failed before"},
              {"node": "cluster", "name": "ceph", "result": "PASS", "text": "HEALTH_OK, 3 OSDs"}]
    sync = {"scenario": "sync", "version": "v2.8.2", "start": "v2.8.0", "image": "v2.8.0", "passed": True, "hops": [],
            "via": "operator", "workloads": "ceph-vm", "seconds": 1500, "sync_seconds": 360, "checks": checks}
    result = dict(PASSED, scenario="hop", version="v2.8.3", start="v2.8.2", image="v2.8.0", size="lab-3node", nodes=3,
                  path=["v2.8.3"], seconds=3900, hop_seconds=1200, workloads="none", sync=sync, checks=[])
    asked = {"name": "hop", "version": "v2.8.3", "start": "v2.8.2", "image": "v2.8.0"}
    proc, output = report(tmp_path, [job(name="hop")], result, **asked)
    assert output == "outcome=passed\n", proc.stdout
    said = proc.stdout.splitlines()
    first = said.index("- Before the hop: v2.8.2 synced on image release v2.8.0 in 6 minutes, through the ClusterUpgrade. "
                       "That step took 25 minutes in all")
    assert said[first + 1] == "- In that sync, guest: WARN one migration failed before"
    assert said[first + 2].startswith("- v2.8.2 -> v2.8.3 through the ClusterUpgrade in 20 minutes")
    # the sync left nothing at all
    red = dict(result, passed=False, failures=["the sync to v2.8.2, before the hop: it left no reason, see the job's log"],
               sync={"version": "v2.8.2", "passed": False, "failures": ["x"]}, hop_seconds=None)
    proc, output = report(tmp_path, [job(name="hop", conclusion="failure")], red, **asked)
    assert output.splitlines()[-1] == "outcome=error"
    assert "- Before the hop: the sync to v2.8.2, which left no result\n" in proc.stdout
    assert "This says nothing about v2.8.3" in proc.stdout and "did not end" not in proc.stdout


@pytest.mark.parametrize("image,fields,text", [
    ("v2.8.0", {}, None),
    # a green hop is one from the cluster patch only when it says that it was on it
    ("v2.8.0", {"sync": {"version": "v2.8.2", "passed": False}}, "does not say that the sync to v2.8.2"),
    ("v2.8.0", {"sync": {"version": "v2.8.2"}}, "does not say that the sync to v2.8.2"),
    ("v2.8.0", {"sync": None}, "does not say that the sync to v2.8.2"),
    ("v2.8.0", {"sync": None, "image": None}, "image missing, not v2.8.0"),
    ("v2.8.0", {"image": "v2.7.7"}, "image v2.7.7, not v2.8.0"),
    ("", {}, "image v2.8.0, not none")])
def test_a_green_hop_from_a_cluster_patch_has_a_green_sync(tmp_path, image, fields, text):
    result = dict(PASSED, scenario="hop", version="v2.8.3", start="v2.8.2", image="v2.8.0", size="lab-3node",
                  workloads="none", sync={"version": "v2.8.2", "passed": True}, checks=[])
    result = {key: value for key, value in dict(result, **fields).items() if value is not None}
    proc, output = report(tmp_path, [job(name="hop")], result, name="hop", version="v2.8.3", start="v2.8.2", image=image)
    assert output == "outcome=%s\n" % ("error" if text else "passed"), proc.stdout + proc.stderr
    assert proc.returncode == (1 if text else 0) and (text or "") in proc.stdout


def test_a_hop_names_its_golden_disks_ceph_and_the_guest(tmp_path):
    golden = {"used": True, "set": "v2.7.6/lab-3node/ceph-vm", "built": "2026-12-24", "reason": ""}
    result = dict(PASSED, scenario="hop", version="v2.7.7", start="v2.7.6", size="lab-3node",
                  path=["v2.7.7"], nodes=3, download_seconds=None, install_seconds=None, boot_seconds=300,
                  hop_seconds=1500, workloads="ceph-vm", golden=golden, checks=[
                      {"node": "cluster", "name": "ceph", "result": "PASS", "text": "HEALTH_OK, 3 OSDs"},
                      {"node": "cluster", "name": "guest", "result": "PASS", "text": "migrated live"},
                      {"node": "cluster", "name": "component", "result": "PASS", "text": "headlamp v1 -> v2: installed"},
                      {"node": "cluster", "name": "component", "result": "WARN", "text": "velero v1 -> v2: not installed"},
                      {"node": "control", "name": "pods", "result": "PASS", "text": "all"}])
    asked = {"name": "hop", "version": "v2.7.7", "start": "v2.7.6", "workloads": "ceph-vm"}
    proc, output = report(tmp_path, [job(name="hop")], result, **asked)
    assert output == "outcome=passed\n", proc.stdout
    assert "started from the golden disks of v2.7.6/lab-3node/ceph-vm, built 2026-12-24, in 5 minutes" \
        in proc.stdout
    assert "never all Ready" not in proc.stdout
    assert "ceph: PASS HEALTH_OK, 3 OSDs" in proc.stdout and "guest: PASS migrated live" in proc.stdout
    # a green hop says nothing about what its cluster does not have
    assert "- NOT TESTED: velero v1 -> v2: not installed\n" in proc.stdout and "headlamp" not in proc.stdout
    assert "WARN" not in proc.stdout and "No golden disks" not in proc.stdout


@pytest.mark.parametrize("warn,want", [
    ({"warn": True}, "WARN, the golden disks should have worked and did not: the reason"),
    ({"warn": False}, "No golden disks: the reason"),
    # a result from before this field
    ({}, "WARN, the golden disks should have worked and did not: the reason")])
def test_golden_disks_that_should_have_worked_are_marked_in_a_green_run(tmp_path, warn, want):
    result = dict(PASSED, scenario="hop", version="v2.7.7", start="v2.7.6", size="lab-3node", path=["v2.7.7"], nodes=3,
                  download_seconds=600, install_seconds=700, hop_seconds=1500, workloads="none",
                  golden=dict({"used": False, "set": "s", "built": None, "reason": "the reason"}, **warn))
    proc, output = report(tmp_path, [job(name="hop")], result, name="hop", version="v2.7.7", start="v2.7.6")
    assert output == "outcome=passed\n" and "- %s\n" % want in proc.stdout, proc.stdout


@pytest.mark.parametrize("second,outcome", [
    ({}, "passed"), ({"conclusion": "failure"}, "failed"), (dict(NOBODY, conclusion="cancelled"), "no-lab"),
    ({"conclusion": "cancelled"}, "error")])
def test_a_run_with_two_hops_is_as_good_as_its_worst(tmp_path, second, outcome):
    jobs, args = [job(name="a"), job(name="b", **second)], []
    for name, result in (("a", PASSED), ("b", {"passed": PASSED, "failed": FAILED}.get(outcome))):
        (tmp_path / name).write_text(json.dumps(result))
        args += ["--job", name, "--start", "", "--image", "", "--result", tmp_path / name]
    (tmp_path / "jobs.json").write_text(json.dumps({"jobs": jobs}))
    proc = run("lab", "--jobs", tmp_path / "jobs.json", *args, "--output", tmp_path / "output",
               "--scenario", "smoke", "--version", "v2.7.6", "--size", "x", "--workloads", "none", "--fault", "none")
    assert proc.returncode == (0 if outcome == "passed" else 1)
    assert (tmp_path / "output").read_text() == "outcome=%s\n" % outcome
    assert "Lab test a: passed" in proc.stdout and "Lab test b: " + outcome in proc.stdout


def test_each_hop_is_compared_with_its_own_start(tmp_path):
    result = dict(PASSED, scenario="hop", size="lab-3node", workloads="none")
    names = {"hop-from-v2.7.5": "v2.7.5", "hop-from-v2.7.2": "v2.7.2"}
    (tmp_path / "jobs.json").write_text(json.dumps({"jobs": [job(name=name) for name in names]}))
    for swapped in (False, True):
        args = []
        for name, start in names.items():
            [other] = set(names.values()) - {start}
            (tmp_path / name).write_text(json.dumps(dict(result, start=other if swapped else start)))
            args += ["--job", name, "--start", start, "--image", "", "--result", tmp_path / name]
        proc = run("lab", "--jobs", tmp_path / "jobs.json", *args, "--scenario", "hop", "--version", "v2.7.6",
                   "--size", "lab-3node", "--workloads", "none", "--fault", "none")
        assert (proc.returncode == 1) is swapped, proc.stdout
        assert ("start v2.7.2, not v2.7.5" in proc.stdout) is swapped


def test_each_hop_of_a_run_has_its_own_blocked_drains_next_to_the_workloads(tmp_path):
    names, args = {"hop-from-v2.7.5": "v2.7.5", "hop-from-v2.7.2": "v2.7.2"}, []
    (tmp_path / "jobs.json").write_text(json.dumps({"jobs": [job(name=name) for name in names]}))
    for name, start in names.items():
        checks = [{"node": "cluster", "name": check, "result": "PASS", "text": "%s of %s" % (check, start)}
                  for check in ("drain-blocked", "ceph-hop", "ceph-cordon", "memory")]
        (tmp_path / name).write_text(json.dumps(dict(
            PASSED, scenario="hop", size="lab-3node", workloads="ceph-vm", start=start, hop_seconds=60,
            checks=checks)))
        args += ["--job", name, "--start", start, "--image", "", "--result", tmp_path / name]
    proc = run("lab", "--jobs", tmp_path / "jobs.json", *args, "--scenario", "hop", "--version", "v2.7.6",
               "--size", "lab-3node", "--workloads", "ceph-vm", "--fault", "none")
    assert proc.returncode == 0, proc.stdout
    sections = proc.stdout.split("## Lab test ")[1:]
    assert [section.split(":")[0] for section in sections] == list(names)
    for section, start in zip(sections, names.values()):
        for line in ("Drain blocked: drain-blocked", "ceph-hop: PASS ceph-hop", "ceph-cordon: PASS ceph-cordon",
                     "memory: PASS memory"):
            assert section.count(line) == 1 and "- %s of %s\n" % (line, start) in section


def test_a_failed_test_names_its_failures(tmp_path):
    proc, output = report(tmp_path, [job(conclusion="failure")], FAILED)
    assert proc.returncode == 1
    assert output == "outcome=failed\n"
    assert "not Running and ready: x/y" in proc.stdout


@pytest.mark.parametrize("made,wanted,outcome", [
    (None, "calico", "passed"), ("cilium", "cilium", "passed"),
    (None, "cilium", "error"), ("cilium", "calico", "error")])
def test_a_result_with_the_other_network_is_no_answer(tmp_path, made, wanted, outcome):
    result = dict(PASSED, scenario="hop", size="lab-3node", workloads="none",
                  **({"cni": made} if made else {}))
    proc, output = report(tmp_path, [job(name="hop")], result, name="hop", more=("--cni", wanted))
    assert output == "outcome=%s\n" % outcome, proc.stdout


@pytest.mark.parametrize("change", [
    {"scenario": "install"}, {"version": "v2.7.5"}, {"start": "v2.7.4"}, {"fault": "failed-unit"},
    {"version": None}, {"fault": None}, {"size": "lab-2node"}, {"size": None},
    {"workloads": "none"}, {"workloads": None},       # a hop without the Ceph that was asked for
])
@pytest.mark.parametrize("passed", [True, False])
def test_a_result_of_another_test_is_no_answer(tmp_path, change, passed):
    result = dict(PASSED if passed else FAILED, start="v2.7.5", scenario="hop", version="v2.7.6",
                  size="lab-3node", workloads="ceph-vm")
    result.update(change)
    result = {key: value for key, value in result.items() if value is not None}
    proc, output = report(tmp_path, [job(name="hop", conclusion="success" if passed else "failure")],
                          result, name="hop", start="v2.7.5", workloads="ceph-vm")
    assert proc.returncode == 1 and output == "outcome=error\n"
    [(field, value)] = change.items()
    assert "%s %s" % (field, value or "missing") in proc.stdout


@pytest.mark.parametrize("passed", [True, False])
def test_a_test_that_was_broken_on_purpose_says_so_and_never_passes(tmp_path, passed):
    result = dict(PASSED if passed else FAILED, scenario="install", fault="no-join", size="lab-3node")
    proc, output = report(tmp_path, [job(name="install", conclusion="success" if passed else "failure")],
                          result, name="install", fault="no-join")
    assert proc.returncode == 1 and output == "outcome=failed\n"
    assert ("The fault no-join broke nothing" in proc.stdout) is passed
    assert "Broken on purpose: fault no-join. It must turn red: the start of the cluster" in proc.stdout


def test_the_report_knows_what_every_fault_must_turn_red():
    with open(os.path.join(REPO, ".github", "workflows", "lab.yaml"), encoding="utf-8") as fh:
        faults = yaml.safe_load(fh)[True]["workflow_dispatch"]["inputs"]["fault"]["options"]
    with open(os.path.join(REPO, "bootc", "upgrade", "release_planner", "commands", "lab.py"),
              encoding="utf-8") as fh:
        source = fh.read()
    [table] = [node.value for node in ast.parse(source).body if isinstance(node, ast.Assign)
               and node.targets[0].id == "MUST_BE_RED"]
    assert set(ast.literal_eval(table)) == set(faults) - {"none"}


def test_a_hop_says_when_a_drain_was_blocked(tmp_path):
    checks = [{"node": "cluster", "name": "drain-blocked", "result": level, "text": text}
              for level, text in (("PASS", "12 s (+/- 10 s, limit 900 s) DrainBlocked: b: x"),
                                  ("WARN", "30 s, still so at the end of the hop, DrainBlocked: w: y"))]
    result = dict(PASSED, scenario="hop", version="v2.7.7", start="v2.7.6", path=["v2.7.7"], nodes=3,
                  size="lab-3node", download_seconds=1, install_seconds=1, hop_seconds=1500,
                  checks=checks + [{"node": "cluster", "name": "approval-wait", "result": "PASS", "text": "9 s"},
                                   {"node": "cluster", "name": "pdb", "result": "PASS", "text": "fine"}])
    proc, _ = report(tmp_path, [job(name="hop")], result, name="hop", version="v2.7.7", start="v2.7.6")
    for check in checks:
        assert "- Drain blocked: %s\n" % check["text"] in proc.stdout
    assert "- Waited for an approval: 9 s\n" in proc.stdout
    assert "fine" not in proc.stdout


def test_a_hop_says_when_a_node_refused_a_migration(tmp_path):
    text = "a node refused a live migration (k4all-operator #205), and the guest runs elsewhere: k4all-lab-guest/x"
    checks = [{"node": node, "name": "pods", "result": level, "text": said}
              for node in ("control", "worker1", "worker2") for level, said in (("PASS", "105 pods"), ("WARN", text))]
    result = dict(PASSED, scenario="hop", version="v2.7.7", start="v2.7.6", path=["v2.7.7"], nodes=3,
                  size="lab-3node", download_seconds=1, install_seconds=1, hop_seconds=1500, workloads="none",
                  checks=checks)
    asked = {"name": "hop", "version": "v2.7.7", "start": "v2.7.6"}
    proc, output = report(tmp_path, [job(name="hop")], result, **asked)
    # once, though every node saw it
    assert output == "outcome=passed\n" and proc.stdout.count("- pods: WARN %s\n" % text) == 1
    assert "105 pods" not in proc.stdout
    # in the hop before a sync too
    sync = dict(result, scenario="sync", version="v2.7.8", hop=dict(result), checks=[], sync_seconds=60, image="v2.7.7")
    proc, _ = report(tmp_path, [job(name="sync")], sync, name="sync", version="v2.7.8", start="v2.7.6")
    assert "- In that hop, pods: WARN %s\n" % text in proc.stdout


# GitHub's docs disagree on the conclusion of a job nobody took in 24 hours.
@pytest.mark.parametrize("conclusion", ["cancelled", "failure"])
def test_no_lab_was_on(tmp_path, conclusion):
    proc, output = report(tmp_path, [job(conclusion=conclusion, **NOBODY)])
    assert proc.returncode == 1
    assert output == "outcome=no-lab\n"
    assert "No lab took the job" in proc.stdout and "24 h" in proc.stdout
    assert "The test failed" not in proc.stdout


def test_no_lab_names_the_size_nobody_offered(tmp_path):
    labels = ["self-hosted", "k4all-lab", "lab-3node"]
    proc, output = report(tmp_path, [job(conclusion="cancelled", labels=labels, **NOBODY)])
    assert output == "outcome=no-lab\n"
    assert "no lab that offers lab-3node was on" in proc.stdout


@pytest.mark.parametrize("fields,result", [
    ({"conclusion": "failure"}, None),              # the lab was switched off
    ({"conclusion": "success"}, None),
    ({"conclusion": "success"}, "{"),
    ({"conclusion": "success"}, dict(PASSED, passed="yes")),
    ({"conclusion": "success"}, FAILED),            # the two disagree
    ({"conclusion": "failure"}, PASSED),            # for example the redaction refused
])
def test_a_lab_that_left_no_answer_is_an_error(tmp_path, fields, result):
    steps = [{"name": "Redact", "conclusion": "failure"}]
    proc, output = report(tmp_path, [job(steps=steps, **fields)], result)
    assert proc.returncode == 1
    assert output == "outcome=error\n"
    assert "Redact" in proc.stdout


@pytest.mark.parametrize("jobs", [
    [],
    [job(name="latest")],
    [job(conclusion="skipped", **NOBODY)],          # a job before it failed
])
def test_a_lab_job_that_never_queued_is_not_a_missing_lab(tmp_path, jobs):
    proc, output = report(tmp_path, jobs)
    assert proc.returncode == 1
    assert output == "outcome=error\n"


def test_unreadable_jobs_are_an_error(tmp_path):
    proc = run("lab", "--jobs", tmp_path / "none", "--job", "smoke", "--result", tmp_path / "r",
               "--scenario", "smoke", "--size", "x", "--workloads", "none",
               "--version", "v2.7.6", "--start", "", "--image", "", "--fault", "none")
    assert proc.returncode == 1
    assert "could not check" in proc.stdout
