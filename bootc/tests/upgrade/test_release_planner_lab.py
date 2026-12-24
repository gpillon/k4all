"""release-planner.py lab: what a run of the lab workflow says. "No lab was
on" is not "the test failed", and a lab that vanished is neither."""

import json

import pytest

from planner import run

PASSED = {"scenario": "smoke", "version": "v2.7.6", "passed": True, "seconds": 900,
          "failures": []}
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


def report(tmp_path, jobs, result=None):
    facts = tmp_path / "jobs.json"
    facts.write_text(json.dumps({"total_count": len(jobs), "jobs": jobs}))
    path = tmp_path / "result.json"
    if result is not None:
        path.write_text(result if isinstance(result, str) else json.dumps(result))
    output = tmp_path / "output"
    proc = run("lab", "--jobs", facts, "--job", "smoke", "--result", path, "--output", output)
    return proc, output.read_text() if output.exists() else ""


def test_a_green_lab_run_passes(tmp_path):
    proc, output = report(tmp_path, [job(name="latest"), job()], PASSED)
    assert proc.returncode == 0, proc.stderr
    assert output == "outcome=passed\n"
    assert "smoke of v2.7.6, 15 minutes" in proc.stdout


def test_an_install_says_how_long_it_took(tmp_path):
    result = dict(PASSED, scenario="install", size="lab-2node", nodes=2, seconds=3000,
                  download_seconds=600, install_seconds=1260)
    proc, _ = report(tmp_path, [job()], result)
    assert "install of v2.7.6, 50 minutes" in proc.stdout
    assert "2 nodes (lab-2node) installed, joined and Ready in 21 minutes" in proc.stdout
    assert "after 10 minutes of downloads" in proc.stdout
    proc, _ = report(tmp_path, [job(conclusion="failure")],
                     dict(result, passed=False, failures=["x"], install_seconds=None))
    assert "The nodes were never all Ready" in proc.stdout


def test_a_hop_says_where_it_went_and_how_long_it_took(tmp_path):
    result = dict(PASSED, scenario="hop", version="v2.7.7", start="v2.7.1", size="lab-3node",
                  path=["v2.7.2", "v2.7.7"], nodes=3, seconds=6000, download_seconds=600,
                  install_seconds=720, hop_seconds=1500)
    proc, _ = report(tmp_path, [job()], result)
    assert "hop of v2.7.7, 100 minutes" in proc.stdout
    assert "v2.7.1 -> v2.7.2 -> v2.7.7 through the ClusterUpgrade in 25 minutes" in proc.stdout
    proc, _ = report(tmp_path, [job(conclusion="failure")],
                     dict(result, passed=False, failures=["x"], hop_seconds=None))
    assert "The hop v2.7.1 -> v2.7.2 -> v2.7.7 did not end" in proc.stdout


def test_a_hop_names_its_golden_disks_ceph_and_the_guest(tmp_path):
    golden = {"used": True, "set": "v2.7.6/lab-3node/ceph-vm", "built": "2026-12-24", "reason": ""}
    result = dict(PASSED, scenario="hop", version="v2.7.7", start="v2.7.6", size="lab-3node",
                  path=["v2.7.7"], nodes=3, download_seconds=None, install_seconds=None, boot_seconds=300,
                  hop_seconds=1500, workloads="ceph-vm", golden=golden, checks=[
                      {"node": "cluster", "name": "ceph", "result": "PASS", "text": "HEALTH_OK, 3 OSDs"},
                      {"node": "cluster", "name": "guest", "result": "PASS", "text": "migrated live"},
                      {"node": "control", "name": "pods", "result": "PASS", "text": "all"}])
    proc, _ = report(tmp_path, [job()], result)
    assert "started from the golden disks of v2.7.6/lab-3node/ceph-vm, built 2026-12-24, in 5 minutes" \
        in proc.stdout
    assert "never all Ready" not in proc.stdout
    assert "ceph: PASS HEALTH_OK, 3 OSDs" in proc.stdout and "guest: PASS migrated live" in proc.stdout
    proc, _ = report(tmp_path, [job()], dict(result, install_seconds=700, download_seconds=600, golden=dict(
        golden, used=False, reason="the golden disks are half-written")))
    assert "No golden disks: the golden disks are half-written" in proc.stdout


@pytest.mark.parametrize("second,outcome", [
    ({}, "passed"), ({"conclusion": "failure"}, "failed"), (dict(NOBODY, conclusion="cancelled"), "no-lab"),
    ({"conclusion": "cancelled"}, "error")])
def test_a_run_with_two_hops_is_as_good_as_its_worst(tmp_path, second, outcome):
    jobs, args = [job(name="a"), job(name="b", **second)], []
    for name, result in (("a", PASSED), ("b", {"passed": PASSED, "failed": FAILED}.get(outcome))):
        (tmp_path / name).write_text(json.dumps(result))
        args += ["--job", name, "--result", tmp_path / name]
    (tmp_path / "jobs.json").write_text(json.dumps({"jobs": jobs}))
    proc = run("lab", "--jobs", tmp_path / "jobs.json", *args, "--output", tmp_path / "output")
    assert proc.returncode == (0 if outcome == "passed" else 1)
    assert (tmp_path / "output").read_text() == "outcome=%s\n" % outcome
    assert "Lab test a: passed" in proc.stdout and "Lab test b: " + outcome in proc.stdout


def test_a_failed_test_names_its_failures(tmp_path):
    proc, output = report(tmp_path, [job(conclusion="failure")], FAILED)
    assert proc.returncode == 1
    assert output == "outcome=failed\n"
    assert "not Running and ready: x/y" in proc.stdout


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
    proc = run("lab", "--jobs", tmp_path / "none", "--job", "smoke", "--result", tmp_path / "r")
    assert proc.returncode == 1
    assert "could not check" in proc.stdout
