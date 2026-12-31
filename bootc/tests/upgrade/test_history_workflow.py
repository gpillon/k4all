"""Who may write the history (k4all#399), and from what: .github/workflows/history.yaml,
and what every other workflow must not do."""

import os
import re
import subprocess

import pytest
import yaml

from planner import UPGRADE
from release_planner import history
from test_lab_workflow import WORKFLOWS, triggers

TEXT = WORKFLOWS["history.yaml"]
WORKFLOW = yaml.safe_load(TEXT)
EVENTS, WRITE = WORKFLOW["jobs"]["events"], WORKFLOW["jobs"]["write"]
WRITER = "history-write.sh"
# How a program or a workflow could name the branch to write it.
NAMES_IT = re.compile(r"refs/heads/%s\b|\bref: *['\"]?%s\b|(push|checkout|switch)\b[^\n]*\b%s\b(?!-|/|\.)"
                      % ((history.BRANCH,) * 3))


def step_of(job, name):
    [step] = [step for step in job["steps"] if step["name"] == name]
    return step


def writers(texts):
    """[(workflow, job)] of the jobs that use the writer, or that name the branch."""
    found = []
    for name, text in texts.items():
        for job_name, job in yaml.safe_load(text)["jobs"].items():
            code = yaml.safe_dump(job, width=10_000)
            if WRITER in code or NAMES_IT.search(code):
                found.append((name, job_name))
    return found


def test_one_job_of_all_workflows_writes_the_history():
    assert writers(WORKFLOWS) == [("history.yaml", "write")]


@pytest.mark.parametrize("step", [
    "bash bootc/upgrade/history-write.sh x", "git push origin HEAD:refs/heads/history",
    "git push origin history", "git checkout history && git commit"])
def test_another_writer_is_found(step):
    text = yaml.safe_dump({"on": "push", "jobs": {"x": {"steps": [{"run": step}]}}})
    assert writers({"new.yaml": text}) == [("new.yaml", "x")]


def test_no_other_program_names_the_branch():
    named = []
    for folder, _, names in os.walk(UPGRADE):
        for name in names:
            if name.endswith((".sh", ".py")):
                with open(os.path.join(folder, name), encoding="utf-8") as fh:
                    if NAMES_IT.search(re.sub(r"^\s*#.*$", "", fh.read(), flags=re.M)):
                        named.append(name)
    assert named == []      # the two scripts have it in a variable
    for name in ("history-read.sh", WRITER):
        with open(os.path.join(UPGRADE, name), encoding="utf-8") as fh:
            assert "branch=%s " % history.BRANCH in fh.read()


def test_the_writer_has_one_permission_and_runs_on_main_only():
    assert WRITE["permissions"] == {"contents": "write"}
    assert "github.ref == 'refs/heads/main'" in WRITE["if"] and "||" not in WRITE["if"]
    assert WRITE["needs"] == "events" and "environment" not in WRITE
    # everything else reads
    assert WORKFLOW["permissions"] == {"contents": "read"}
    assert EVENTS["permissions"] == {"contents": "read", "actions": "read", "issues": "read",
                                     "pull-requests": "read"}
    assert set(WORKFLOW["jobs"]) == {"events", "write"}


def test_no_pull_request_can_start_it_or_give_it_anything():
    assert triggers(WORKFLOW) == {"workflow_run", "schedule", "workflow_dispatch"}
    assert WORKFLOW[True]["workflow_dispatch"] is None
    code = re.sub(r"^\s*#.*$", "", TEXT, flags=re.M)
    # but whether it did anything at all: GitHub says that, and no text of anybody is in it
    assert set(re.findall(r"github\.event[\w.]*", code)) == {"github.event.workflow_run.conclusion"}
    assert "head_ref" not in code and "secrets." not in code
    assert not [step["run"] for job in WORKFLOW["jobs"].values() for step in job["steps"]
                if "${{" in step.get("run", "")]
    # it takes the code of the branch that it runs on, which is main for the writer
    assert not [step for job in WORKFLOW["jobs"].values() for step in job["steps"]
                if "checkout" in step.get("uses", "") and {"ref", "repository"} & set(step["with"])]
    # and only what its own run left
    assert set(step_of(WRITE, "Take the new events")["with"]) == {"name", "path"}


def test_it_runs_after_the_same_workflows_as_the_page_and_the_page_after_it():
    page = yaml.safe_load(WORKFLOWS["status-page.yaml"])[True]
    listed = WORKFLOW[True]["workflow_run"]["workflows"]
    assert page["workflow_run"]["workflows"] == listed + [WORKFLOW["name"], "Documentation site"]
    assert not {WORKFLOW["name"], "Status page"} & set(listed)
    hours = [sorted(cron["cron"].split()[1] for cron in on["schedule"]) for on in (WORKFLOW[True], page)]
    assert [int(hour) + 1 for hour in hours[0]] == [int(hour) for hour in hours[1]]


def test_the_page_reads_the_history():
    steps = yaml.safe_load(WORKFLOWS["status-page.yaml"])["jobs"]["page"]["steps"]
    # in a step of its own: a call for another fact that gets no answer does not cost it
    [fetch] = [step["run"] for step in steps if "history-read.sh" in step.get("run", "")]
    assert fetch.startswith("bash bootc/upgrade/history-read.sh facts/history ||") and "status-facts" not in fetch


def test_its_actions_are_pinned():
    uses = [step["uses"] for job in WORKFLOW["jobs"].values() for step in job["steps"] if "uses" in step]
    assert len(uses) == 4
    for action in uses:
        assert re.search(re.escape(action) + r"  # v\d+\.\d+\.\d+\n", TEXT)
        assert re.search(r"@[0-9a-f]{40}$", action), action
    # the token stays out of the job that reads other people's texts
    assert step_of(EVENTS, "Check out the repository")["with"]["persist-credentials"] is False


@pytest.mark.parametrize("known, planner, new, code, output", [
    ('{"branch": true}', "mkdir new", True, 0, "new=true\nbranch=true\n"),
    ('{"branch": true}', "true", False, 0, "branch=true\n"),
    ('{"branch": false}', "mkdir new", True, 0, "new=true\n"),
    ("", "exit 1", False, 1, "")], ids=["new", "nothing", "no-branch", "not-known"])
def test_the_writer_runs_only_for_something_new_and_with_a_branch(tmp_path, known, planner, new, code,
                                                                 output):
    (tmp_path / "facts").mkdir()
    (tmp_path / "facts/known.json").write_text(known)
    (tmp_path / "python3").write_text("#!/bin/bash\n%s\n" % planner)
    (tmp_path / "python3").chmod(0o755)
    (tmp_path / "output").write_text("")
    proc = subprocess.run(
        ["/bin/bash", "-e", "-c", step_of(EVENTS, "Find the new events")["run"]], cwd=tmp_path,
        capture_output=True, text=True, check=False, env=dict(
            os.environ, PATH="%s:%s" % (tmp_path, os.environ["PATH"]),
            GITHUB_OUTPUT=str(tmp_path / "output"), GITHUB_STEP_SUMMARY=str(tmp_path / "summary")))
    assert proc.returncode == code, proc.stderr
    assert (tmp_path / "output").read_text() == output and (tmp_path / "new").exists() is new
    assert ("::notice" in proc.stdout) is (known == '{"branch": false}')
