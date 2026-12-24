"""release-planner.py lab: what a run of the lab workflow says. "No lab was
on" is not "the test failed", and a lab that vanished is neither."""

import json

import pytest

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


def report(tmp_path, jobs, result=None, version="v2.7.6", start="", fault="none", name="smoke"):
    facts = tmp_path / "jobs.json"
    facts.write_text(json.dumps({"total_count": len(jobs), "jobs": jobs}))
    path = tmp_path / "result.json"
    if result is not None:
        path.write_text(result if isinstance(result, str) else json.dumps(result))
    output = tmp_path / "output"
    proc = run("lab", "--jobs", facts, "--job", name, "--result", path, "--output", output,
               "--version", version, "--start", start, "--fault", fault)
    return proc, output.read_text() if output.exists() else ""


def test_a_green_lab_run_passes(tmp_path):
    proc, output = report(tmp_path, [job(name="latest"), job()], PASSED)
    assert proc.returncode == 0, proc.stderr
    assert output == "outcome=passed\n"
    assert "smoke of v2.7.6, 15 minutes" in proc.stdout


def test_an_install_says_how_long_it_took(tmp_path):
    result = dict(PASSED, scenario="install", size="lab-2node", nodes=2, seconds=3000,
                  download_seconds=600, install_seconds=1260)
    proc, _ = report(tmp_path, [job(name="install")], result, name="install")
    assert "install of v2.7.6, 50 minutes" in proc.stdout
    assert "2 nodes (lab-2node) installed, joined and Ready in 21 minutes" in proc.stdout
    assert "after 10 minutes of downloads" in proc.stdout
    proc, _ = report(tmp_path, [job(name="install", conclusion="failure")],
                     dict(result, passed=False, failures=["x"], install_seconds=None), name="install")
    assert "The nodes were never all Ready" in proc.stdout


def test_a_hop_says_where_it_went_and_how_long_it_took(tmp_path):
    result = dict(PASSED, scenario="hop", version="v2.7.7", start="v2.7.1", size="lab-3node",
                  path=["v2.7.2", "v2.7.7"], nodes=3, seconds=6000, download_seconds=600,
                  install_seconds=720, hop_seconds=1500)
    asked = {"name": "hop", "version": "v2.7.7", "start": "v2.7.1"}
    proc, _ = report(tmp_path, [job(name="hop")], result, **asked)
    assert "hop of v2.7.7, 100 minutes" in proc.stdout
    assert "v2.7.1 -> v2.7.2 -> v2.7.7 through the ClusterUpgrade in 25 minutes" in proc.stdout
    proc, _ = report(tmp_path, [job(name="hop", conclusion="failure")],
                     dict(result, passed=False, failures=["x"], hop_seconds=None), **asked)
    assert "The hop v2.7.1 -> v2.7.2 -> v2.7.7 did not end" in proc.stdout


def test_a_failed_test_names_its_failures(tmp_path):
    proc, output = report(tmp_path, [job(conclusion="failure")], FAILED)
    assert proc.returncode == 1
    assert output == "outcome=failed\n"
    assert "not Running and ready: x/y" in proc.stdout


@pytest.mark.parametrize("change", [
    {"scenario": "install"}, {"version": "v2.7.5"}, {"start": "v2.7.4"}, {"fault": "failed-unit"},
    {"version": None}, {"fault": None},
])
@pytest.mark.parametrize("passed", [True, False])
def test_a_result_of_another_test_is_no_answer(tmp_path, change, passed):
    result = dict(PASSED if passed else FAILED, start="v2.7.5", scenario="hop", version="v2.7.6")
    result.update(change)
    result = {key: value for key, value in result.items() if value is not None}
    proc, output = report(tmp_path, [job(name="hop", conclusion="success" if passed else "failure")],
                          result, name="hop", start="v2.7.5")
    assert proc.returncode == 1 and output == "outcome=error\n"
    [(field, value)] = change.items()
    assert "%s %s" % (field, value or "missing") in proc.stdout


@pytest.mark.parametrize("passed", [True, False])
def test_a_test_that_was_broken_on_purpose_says_so(tmp_path, passed):
    result = dict(PASSED if passed else FAILED, scenario="install", fault="no-join")
    proc, _ = report(tmp_path, [job(name="install", conclusion="success" if passed else "failure")],
                     result, name="install", fault="no-join")
    assert "Broken on purpose: fault no-join" in proc.stdout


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
               "--version", "v2.7.6", "--start", "", "--fault", "none")
    assert proc.returncode == 1
    assert "could not check" in proc.stdout
