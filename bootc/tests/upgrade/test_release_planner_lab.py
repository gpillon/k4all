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
