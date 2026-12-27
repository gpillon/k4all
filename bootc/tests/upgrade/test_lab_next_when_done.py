"""The second lab test of a candidate starts when the first one is green (the jobs `wait` and
`next` of lab-candidate.yaml, lab-wait.sh): the jobs' own scripts, one after the other, on the
fake GitHub of the promotion. Which test is due is the planner's word, and is tested in
test_release_planner_lab_gate.py."""

import json
import os
import re
import stat
import subprocess
from types import SimpleNamespace

import pytest
import yaml

from conftest import REPO
from test_lab_workflow import WORKFLOWS
from test_release_planner_lab_gate import LAB_TITLES, MOVED, NEWEST, OTHERS, Starts, moving
from test_release_planner_promote import API, UPGRADE, World, writes_of

WORKFLOW = yaml.safe_load(WORKFLOWS["lab-candidate.yaml"])
JOBS = WORKFLOW["jobs"]
CALICO = LAB_TITLES["cluster"] % "v2.8.1"
CILIUM = CALICO + ", with Cilium"
WAIT = os.path.join(UPGRADE, "lab-wait.sh")


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def value(text, **needs):
    """GitHub's expression over the outputs of the jobs before."""
    text = text.strip()[3:-2].replace("&&", " and ")
    return eval(text, {"__builtins__": {}}, {"needs": SimpleNamespace(**{        # our own file
        job: SimpleNamespace(outputs=SimpleNamespace(**said)) for job, said in needs.items()})})


class Run:
    """One run of lab-candidate.yaml, whose job `start` is a real one. ``ends``: what the world
    has when the wait is over, or how GitHub says that the started run ended."""

    def __init__(self, world, ends):
        self.world, self.started, self.jobs = world, [], ["start"]
        said = self.job("start", KIND="start")
        self.first = said.get("run", "")
        if not value(JOBS["wait"]["if"], start={"run": self.first}):
            return
        self.jobs.append("wait")
        conclusion = ends(world, int(self.first))
        said = self.job("wait", ended=conclusion, RUN=self.first)
        if value(JOBS["next"]["if"], wait={"green": said.get("green", "")}):
            self.jobs.append("next")
            self.job("next")

    def job(self, name, ended=None, **env):
        [step] = [step for step in JOBS[name]["steps"] if "run" in step]
        assert set(step["env"]) == {"GH_TOKEN", *env}
        world, github = self.world, Starts(self.world)
        known = [run for runs in world.lab.values() for run, _ in runs]
        # GitHub's list after a start, whichever of the two it was
        github.api[NEWEST] = {"workflow_runs": known + [
            {"id": 700 + len(known), "display_title": title, "html_url": "https://new"} for title in (CALICO, CILIUM)]}
        github.api[API + "actions/runs/%s" % self.__dict__.get("first")] = {
            "status": "completed", "conclusion": ended, "display_title": "$(touch pwned)"}
        out = world.path / "output"
        out.write_text("")
        # one look, so an end that the script does not know hangs no test
        script = re.sub(r'(lab-wait\.sh "\$RUN") \d+ ', r"\1 0 ", step["run"])
        proc, calls = github.bash("-e", "-c", script, cwd=REPO, SEEN_WAIT="0", SEEN_LIMIT="0",
                                  LOOK_WAIT="0", GITHUB_OUTPUT=str(out), GITHUB_STEP_SUMMARY=str(world.path / "s"), **env)
        assert proc.returncode == 0, proc.stderr
        self.started += github.api["started"]
        assert len(writes_of(calls)) == len(github.api["started"])
        return dict(line.split("=", 1) for line in out.read_text().splitlines())


def lab(left="passed", conclusion=None, **fields):
    """The started run ends, and leaves LEFT."""
    def ends(world, _):
        world.lab_run("v2.8.1", left, **fields)
        return world.lab["v2.8.1"][-1][0]["conclusion"] if conclusion is None else conclusion
    return ends


def test_the_test_with_cilium_starts_when_the_first_one_is_green(world):
    moving(world, lab=None, cilium=MOVED)
    run = Run(world, lab())
    assert run.jobs == ["start", "wait", "next"]
    assert [inputs.get("cni") for inputs in run.started] == [None, "cilium"]


def test_a_release_that_needs_one_test_gets_one(world):
    world.cluster("v2.8.1", checks=OTHERS["cluster"])
    run = Run(world, lab())
    # it was asked, and nothing was due
    assert run.jobs == ["start", "wait", "next"] and len(run.started) == 1


@pytest.mark.parametrize("ends", [
    lab("failed"), lab("no-start"), lab("incomplete"), lab("error"), lab("no-lab", took=24 * 60),
    lab(None, conclusion="cancelled"), lab(None, conclusion="failure"), lab(None, conclusion="timed_out"),
    lab(None, conclusion="skipped"), lab(None, conclusion="")])
def test_after_any_other_end_nothing_follows_at_once(world, ends):
    moving(world, lab=None, cilium=MOVED)
    run = Run(world, ends)
    assert run.jobs == ["start", "wait"] and len(run.started) == 1


def test_a_green_run_that_is_no_test_does_not_go_round(world):
    # green for GitHub, and its result is of other files: the one retry, and nothing waits for it
    moving(world, lab=None, cilium=MOVED)
    run = Run(world, lab("error", conclusion="success"))
    assert run.jobs == ["start", "wait", "next"] and [one.get("cni") for one in run.started] == [None, None]
    world.lab_run("v2.8.1", "error", after=90)
    assert Run(world, None).started == []


@pytest.mark.parametrize("runs", [
    [{}], [{"left": "failed"}], [{"left": None, "status": "in_progress", "conclusion": None}]])
def test_a_look_that_starts_nothing_waits_for_nothing(world, runs):
    # so the end of a run that a person started starts nothing
    world.cluster("v2.8.1", checks=OTHERS["cluster"])
    for run in runs:
        world.lab_run("v2.8.1", **run)
    run = Run(world, None)
    assert run.jobs == ["start"] and run.started == []


@pytest.mark.parametrize("kind, listed, code", [("dry-run", [CALICO], 0), ("start", [], 1), ("start", ["Lab"], 1)])
def test_only_a_run_that_was_seen_has_a_number(world, kind, listed, code):
    world.cluster("v2.8.1", checks=OTHERS["cluster"])
    github, out = Starts(world), world.path / "output"
    github.api[NEWEST] = {"workflow_runs": [
        {"id": 900, "display_title": title, "html_url": "https://new"} for title in listed]}
    proc, _ = github.script("lab-start.sh", kind, out, SEEN_WAIT="0", SEEN_LIMIT="0")
    assert proc.returncode == code and not out.exists()


# --- the wait -----------------------------------------------------------------------------
def wait(tmp_path, *answers, minutes=1):
    """lab-wait.sh with what GitHub says at each look, the last one for ever. None: no answer.
    Each sleep is one line in the file ``slept``, and takes no time."""
    gh = tmp_path / "gh"
    gh.write_text('#!/bin/bash\necho "$*" >>%s/log\n[ "$*" = "api repos/gpillon/k4all/actions/runs/77" ] || exit 9\n'
                  'n=$(wc -l <%s/log); [ "$n" -le %d ] || n=%d\ncat "%s/$n"\n'
                  % (tmp_path, tmp_path, len(answers), len(answers), tmp_path))
    sleep = tmp_path / "sleep"
    sleep.write_text('#!/bin/bash\necho "$*" >>%s/slept\n' % tmp_path)
    for command in (gh, sleep):
        command.chmod(command.stat().st_mode | stat.S_IXUSR)
    (tmp_path / "slept").touch()
    for number, answer in enumerate(answers, 1):
        if answer is not None:
            (tmp_path / str(number)).write_text(answer if isinstance(answer, str) else json.dumps(
                dict(zip(("status", "conclusion"), answer))))
    env = {key: text for key, text in os.environ.items() if not key.startswith("GITHUB_")}
    proc = subprocess.run(["bash", WAIT, "77", str(minutes), str(tmp_path / "out")], capture_output=True, text=True,
                          check=False, timeout=60, env=dict(
                              env, PATH="%s:%s" % (tmp_path, os.environ["PATH"])))
    assert proc.returncode == 0, proc.stderr
    out = tmp_path / "out"
    return (out.read_text() if out.exists() else ""), len((tmp_path / "log").read_text().splitlines()), proc.stdout


@pytest.mark.parametrize("before", [
    [("queued", None)], [("in_progress", None)] * 3, [None], ["HTTP 502"], ["{}"], [("in_progress", None), None]])
def test_it_waits_until_github_says_that_the_run_ended(tmp_path, before):
    said, looks, _ = wait(tmp_path, *before, ("completed", "success"))
    assert (said, looks) == ("green=true\n", len(before) + 1)
    # a minute between two looks, and one more after the green end: the planner reads GitHub's
    # lists, which may be behind the run
    assert (tmp_path / "slept").read_text().splitlines() == ["60"] * (len(before) + 1)


@pytest.mark.parametrize("how", ["failure", "cancelled", "timed_out", "startup_failure", None])
def test_only_a_green_run_is_green(tmp_path, how):
    said, looks, text = wait(tmp_path, ("completed", how))
    assert (said, looks) == ("", 1) and "The clock asks" in text
    assert (tmp_path / "slept").read_text() == ""


@pytest.mark.parametrize("last", [("in_progress", None), ("queued", "success"), None])
def test_the_wait_has_an_end(tmp_path, last):
    said, _, text = wait(tmp_path, last, minutes=0)
    assert said == "" and "did not end in 0 minutes" in text


# --- the workflow ---------------------------------------------------------------------------
def test_the_wait_ends_before_github_ends_the_job():
    [step] = [step for step in JOBS["wait"]["steps"] if "run" in step]
    [minutes] = map(int, re.findall(r'lab-wait\.sh "\$RUN" (\d+) ', step["run"]))
    # a hosted job has six hours, and the steps before the wait need some of them
    assert minutes + 10 <= JOBS["wait"]["timeout-minutes"] < 360
    # both hops of a node patch, and an install before each
    assert minutes >= 5 * 60


def test_the_end_of_a_lab_run_is_no_trigger():
    # GitHub starts nothing after a run that a workflow started with its own token, so this
    # would only ever answer the runs that a person starts
    assert WORKFLOW[True]["workflow_run"]["workflows"] == ["Build K4All"]
    assert (JOBS["wait"]["needs"], JOBS["next"]["needs"]) == ("start", "wait")
    [start] = [step for step in JOBS["start"]["steps"] if "run" in step]
    assert JOBS["start"]["outputs"] == {"run": "${{ steps.%s.outputs.run }}" % start["id"]}
    [step] = [step for step in JOBS["wait"]["steps"] if "run" in step]
    assert JOBS["wait"]["outputs"] == {"green": "${{ steps.%s.outputs.green }}" % step["id"]}


def test_the_wait_can_only_read_and_holds_nobody_up():
    assert JOBS["wait"]["permissions"] == {"contents": "read", "actions": "read"}
    # hours: in the group, it would hold up the look at another candidate
    assert "concurrency" not in WORKFLOW and "concurrency" not in JOBS["wait"]
    assert JOBS["next"]["concurrency"] == {"group": "lab-candidate", "cancel-in-progress": False}


def test_the_next_look_is_the_first_one_again():
    start, again = JOBS["start"], JOBS["next"]
    assert again["permissions"] == start["permissions"] and again["runs-on"] == start["runs-on"]
    # main as it is after the wait: a release that was blocked meanwhile gets no test
    assert [step.get("with") for step in again["steps"]] == [step.get("with") for step in start["steps"]]
    assert {step.get("uses") for step in again["steps"]} == {step.get("uses") for step in start["steps"]}
    for job in JOBS.values():
        assert job["runs-on"] == "ubuntu-24.04" and "environment" not in job
        for step in job["steps"]:
            assert "${{" not in step.get("run", "")
