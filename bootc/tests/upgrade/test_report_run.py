"""report-run.sh and "release-planner.py switch" (k4all#396): the one issue of the workflows "Ready
updates" and "Update answers"."""

import json
import os
import shutil
import stat
import subprocess

import pytest

from conftest import REPO
from planner import UPGRADE, run
from test_release_planner_bump import POLICY
from test_release_planner_issue import FAKE_GH, OTHERS, RUN_URL

BOTH = pytest.mark.parametrize("track, switch, on", [
    ("ready-updates", "readyUpdates", "pull-requests"), ("update-answers", "updateAnswers", "merge")])
OFF = "autoMerge: report-only\nreadyUpdates: report-only\nupdateAnswers: report-only\ncomponents: {}\n"


def job(result="success", *red, **outputs):
    if red or result == "success":
        outputs["verdict"] = json.dumps({"red": list(red)})
    return {"result": result, "outputs": outputs}


class Report:
    def __init__(self, path):
        self.path = path
        self.issues = OTHERS
        # its own repository, with its policy
        self.repo = path / "repo"
        shutil.copytree(UPGRADE, self.repo / "bootc" / "upgrade",
                        ignore=shutil.ignore_patterns("__pycache__"))
        self.policy = self.repo / POLICY

    def switches(self, text):
        self.policy.write_text(text)

    def __call__(self, track, switch, waits=None, **jobs):
        """(the process, the calls that write)."""
        gh = self.path / "bin" / "gh"
        gh.parent.mkdir(exist_ok=True)
        gh.write_text(FAKE_GH)
        gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
        log = self.path / "gh.log"
        log.write_text("")
        env = dict(os.environ, PATH="%s:%s" % (gh.parent, os.environ["PATH"]), RUN_URL=RUN_URL,
                   GH_ISSUES=json.dumps(self.issues), GH_LOG=str(log),
                   NEEDS=json.dumps({name.replace("_", "-"): each for name, each in jobs.items()}))
        env.pop("GITHUB_STEP_SUMMARY", None)
        if waits is not None:
            env["WAITS"] = waits
        proc = subprocess.run(["bash", self.repo / "bootc/upgrade/report-run.sh", track, switch],
                              env=env, capture_output=True, text=True, check=False)
        return proc, [json.loads(line) for line in log.read_text().splitlines()]

    def opened(self, call):
        """The issue of ``call`` is open from now on."""
        self.issues = OTHERS + [{"number": 300, "title": call[call.index("--title") + 1],
                                 "body": call[call.index("--body-file") + 1]}]


@pytest.fixture
def report(tmp_path):
    return Report(tmp_path)


@BOTH
def test_red_opens_the_issue_updates_it_and_green_closes_it(report, track, switch, on):
    report.switches(OFF.replace(switch + ": report-only", "%s: %s" % (switch, on)))
    proc, [create] = report(track, switch, read=job(), write=job("failure", "close #7", "$(x) `y`"))
    assert proc.returncode == 0, proc.stderr
    assert create[:2] == ["issue", "create"]
    assert create[create.index("--title") + 1] == 'Release automation: the workflow "%s" is red' % (
        track.replace("-", " ").capitalize())
    body = create[create.index("--body-file") + 1]
    assert "\n\n- close #7\n- $(x) `y`\n\n" in body and RUN_URL in body
    report.opened(create)
    # the same again, and then something else
    assert [call[:2] for call in report(track, switch, write=job("failure", "close #7", "$(x) `y`"))[1]] \
        == [["issue", "edit"]]
    assert [call[:2] for call in report(track, switch, write=job("failure", "close #8"))[1]] == [
        ["issue", "edit"], ["issue", "comment"]]
    # a run that had nothing to do is green too
    _, calls = report(track, switch, read=job(), write={"result": "skipped", "outputs": {}})
    assert [call[:3] for call in calls] == [["issue", "comment", "300"], ["issue", "close", "300"]]


@BOTH
def test_a_run_with_the_switch_off_does_not_touch_the_issue(report, track, switch, on):
    report.switches(OFF.replace(switch + ": report-only", "%s: %s" % (switch, on)))
    _, [create] = report(track, switch, read=job("failure", "x"))
    report.switches(OFF)
    for issues in (OTHERS, None):
        if issues is None:
            report.opened(create)
        for each in (job(), job("failure", "y")):
            proc, calls = report(track, switch, read=each)
            assert proc.returncode == 0 and calls == [], proc.stderr
            assert "No issue is touched: %s is off." % switch in proc.stdout


def test_a_job_that_left_no_reason_is_told(report):
    report.switches(OFF.replace("updateAnswers: report-only", "updateAnswers: merge"))
    _, [create] = report("update-answers", "updateAnswers",
                         read=job("failure"), wait=job("cancelled"), reply=job("failure", verdict=""),
                         merge=job("failure", verdict='{"red": []}'), pull_request=job("failure", "why"),
                         last=job("failure", verdict="no JSON"), other=job("failure", verdict="[]"),
                         text=job("failure", verdict='{"red": "x"}'))
    body = create[create.index("--body-file") + 1]
    reasons = [line for line in body.splitlines() if line.startswith("- ")]
    assert reasons == ["- the job `%s` ended with `%s` and left no reason: the run has more" % each
                       for each in (("read", "failure"), ("wait", "cancelled"), ("reply", "failure"),
                                    ("merge", "failure"))] + ["- why"] + [
        "- the job `%s` ended with `failure` and left no reason: the run has more" % name
        for name in ("last", "other", "text")]


def test_a_reason_counts_also_when_its_job_is_green(report):
    # a step that loses its exit code must not close the issue
    report.switches(OFF.replace("updateAnswers: report-only", "updateAnswers: merge"))
    [create] = report("update-answers", "updateAnswers", read=job("success", "close #7"))[1]
    assert "\n\n- close #7\n\n" in create[create.index("--body-file") + 1]


def test_an_answer_that_waits_neither_opens_nor_closes_the_issue(report):
    report.switches(OFF.replace("updateAnswers: report-only", "updateAnswers: merge"))
    waits = {"read": job(), "wait": job()}
    proc, calls = report("update-answers", "updateAnswers", waits="true", **waits)
    assert proc.returncode == 0 and calls == [] and "an answer waits" in proc.stdout
    _, [create] = report("update-answers", "updateAnswers", waits="false",
                         wait=job("failure", "a check is red"))
    report.opened(create)
    assert report("update-answers", "updateAnswers", waits="true", **waits)[1] == []
    # another job that is red is told all the same
    _, calls = report("update-answers", "updateAnswers", waits="true",
                      reply=job("failure"), **waits)
    assert [call[:2] for call in calls] == [["issue", "edit"], ["issue", "comment"]]
    # and without anything that waits it is green
    for value in ("false", ""):
        assert [call[:2] for call in report("update-answers", "updateAnswers", waits=value,
                                            read=job())[1]] == [["issue", "comment"], ["issue", "close"]]


def test_a_policy_that_nobody_can_read_is_no_silence(report):
    report.switches("components: {}\n")
    proc, calls = report("ready-updates", "readyUpdates", plan=job("failure", "x"))
    # the job is red, and with it the run
    assert proc.returncode != 0 and calls == []
    assert "readyUpdates is not" in proc.stderr


@pytest.mark.parametrize("name", ["readyUpdates", "updateAnswers"])
def test_the_switch_command(tmp_path, name):
    path = tmp_path / POLICY
    path.parent.mkdir(parents=True)
    for text, said in ((OFF, "false\n"), (OFF.replace("Updates: report-only", "Updates: pull-requests")
                                          .replace("Answers: report-only", "Answers: merge"), "true\n")):
        path.write_text(text)
        proc = run("switch", name, "--repo", tmp_path)
        assert (proc.returncode, proc.stdout) == (0, said), proc.stderr
    # there twice: YAML takes the last one
    path.write_text(OFF + "%s: %s\n" % (name, "merge" if name == "updateAnswers" else "pull-requests"))
    proc = run("switch", name, "--repo", tmp_path)
    assert (proc.returncode, proc.stdout) == (1, "")
    assert run("switch", name, "--repo", REPO).stdout in ("true\n", "false\n")
