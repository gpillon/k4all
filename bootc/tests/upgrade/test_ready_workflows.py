"""ready-updates.yaml and update-answers.yaml (k4all#396): when they start, what each job may
do, and where the release bot's key may go."""

import json
import os
import re
import shutil
import subprocess

import pytest
import yaml

from conftest import REPO
from planner import UPGRADE
from test_bot_workflows import steps_with
from test_lab_workflow import WORKFLOWS, triggers
from release_planner import answers

READY = yaml.safe_load(WORKFLOWS["ready-updates.yaml"])
ANSWERS = yaml.safe_load(WORKFLOWS["update-answers.yaml"])
BOTH = pytest.mark.parametrize("workflow", [READY, ANSWERS], ids=["ready", "answers"])
SCRIPTS = ("ready-facts.sh", "ready-pull-requests.sh", "answer-facts.sh", "answer-pull-request.sh",
           "answer-replies.sh")
WRITES = ("github.ref == 'refs/heads/main' && (github.event_name != 'workflow_dispatch' || "
          "inputs.dry_run == false)")
STRANGERS = ("NONE", "FIRST_TIMER", "FIRST_TIME_CONTRIBUTOR", "MANNEQUIN")


def script(name):
    with open(os.path.join(UPGRADE, name), encoding="utf-8") as fh:
        return fh.read()


def with_the_key(workflow):
    return [name for name, job in workflow["jobs"].items() if "environment" in job]


# --- GitHub's expressions ------------------------------------------------------------------
class Value:
    """A value of an expression, with GitHub's equality: two types are compared as numbers, so
    an input that is not there (null) is equal to false."""

    def __init__(self, value):
        self.value = value.value if isinstance(value, Value) else value

    def number(self):
        try:
            return float(self.value or 0)
        except ValueError:
            return float("nan")

    def __eq__(self, other):
        other = Value(other)
        if isinstance(self.value, str) and isinstance(other.value, str):
            return self.value.lower() == other.value.lower()
        return self.number() == other.number()

    def __ne__(self, other):
        return not self == other

    def __bool__(self):
        return bool(self.value)

    __hash__ = None


def evaluate(text, **given):
    """What GitHub makes of the expression ``text``. given: the contexts, "." as "__"."""
    text = " ".join(text.split()).removeprefix("${{").removesuffix("}}")
    known = {name.replace("__", ".").replace("pull_request", "pull-request"): value
             for name, value in given.items()}
    text = re.sub(r"\b(?:github|inputs|needs|steps)\.[\w.-]+",
                  lambda found: "Value(%r)" % (known.get(found[0]),), text)
    for old, new in (("!cancelled()", "True"), ("!(", "not ("), ("&&", " and "), ("||", " or ")):
        text = text.replace(old, new)
    text = re.sub(r"\bfalse\b", "Value(False)", text)
    found = eval(text.strip(), {     # the text is of this repository
        "__builtins__": {}, "Value": Value, "fromJSON": json.loads,
        "contains": lambda items, item: any(Value(each) == item for each in items),
        "startsWith": lambda value, start: str(value.value or "").lower().startswith(start.lower()),
        "format": lambda text, *args: text.format(*(Value(arg).value for arg in args))})
    return found.value if isinstance(found, Value) else found


def an_issue(association="OWNER", body="### Update to postpone\n\nx", ref="refs/heads/main"):
    return {"github__event_name": "issues", "github__ref": ref, "github__run_id": "7",
            "github__event__issue__author_association": association,
            "github__event__issue__body": body}


def started(event, dry_run=None, ref="refs/heads/main"):
    return {"github__event_name": event, "github__ref": ref, "github__run_id": "7",
            "inputs__dry_run": dry_run}


def test_the_equality_is_githubs():
    assert evaluate("${{ inputs.dry_run == false }}") is True
    assert evaluate("${{ inputs.dry_run != false && 'a' || 'b' }}", inputs__dry_run=True) == "a"


@pytest.mark.parametrize("given, runs, group", [
    (an_issue(), True, "update-answers"),
    (an_issue("COLLABORATOR", "### Update to decline\n\nx"), True, "update-answers"),
    (an_issue("NONE"), False, "update-answers-7"),
    (an_issue("FIRST_TIME_CONTRIBUTOR"), False, "update-answers-7"),
    (an_issue(body="a bug"), False, "update-answers-7"),
    (an_issue(body=None), False, "update-answers-7"),
    (started("schedule"), True, "update-answers"),
    (started("workflow_dispatch", False), True, "update-answers"),
    (started("workflow_dispatch", True), True, "update-answers-7"),
    (started("workflow_dispatch", False, "refs/heads/x"), True, "update-answers-7"),
])
def test_who_starts_a_run_and_who_can_cancel_one_that_waits(given, runs, group):
    # GitHub cancels the run that waits in a group when another one comes
    assert bool(evaluate(ANSWERS["jobs"]["read"]["if"], **given)) is runs
    assert evaluate(ANSWERS["concurrency"]["group"], **given) == group
    [plan] = steps_with(ANSWERS["jobs"]["read"], "answers plan")
    if runs:
        assert (evaluate(plan["env"]["DRY_RUN"], **given) == "") is (group == "update-answers")


@pytest.mark.parametrize("given, writes", [
    (started("schedule"), True), (started("push"), True),
    (started("workflow_dispatch", False), True), (started("workflow_dispatch", True), False),
    (started("workflow_dispatch", False, "refs/heads/x"), False)])
def test_which_run_opens_pull_requests(given, writes):
    [says] = steps_with(READY["jobs"]["plan"], "--dry-run")
    for on in ("true", "false", ""):
        starts = evaluate(READY["jobs"]["pull-requests"]["if"], needs__plan__outputs__on=on, **given)
        assert bool(starts) is (writes and on == "true")
        # it says what it would do, or it does it
        assert bool(evaluate(says["if"], steps__plan__outputs__on=on, **given)) is not bool(starts)
    assert evaluate(READY["concurrency"]["group"], **given) == (
        "ready-updates" if writes else "ready-updates-dry-run")
    assert evaluate(READY["run-name"], **given) == (
        "Ready updates" if writes else "Ready updates, dry run")


def test_the_title_of_an_issue_is_not_the_name_of_a_run():
    assert evaluate(ANSWERS["run-name"], **an_issue()) == "Update answers"
    assert evaluate(ANSWERS["run-name"], **started("workflow_dispatch", True)) == \
        "Update answers, dry run"


# --- when they start ----------------------------------------------------------------------
def test_what_starts_them():
    assert triggers(READY) == {"schedule", "push", "workflow_dispatch"}
    assert READY[True]["push"]["branches"] == ["main"]
    # a merged answer has to close the pull request of its update
    assert "bootc/upgrade/holds.yaml" in READY[True]["push"]["paths"]
    # nothing that a pull request, a comment or an edit starts
    assert triggers(ANSWERS) == {"issues", "schedule", "workflow_dispatch"}
    assert ANSWERS[True]["issues"] == {"types": ["opened"]}


@BOTH
def test_a_dispatch_is_a_dry_run_unless_somebody_says_so(workflow):
    given = workflow[True]["workflow_dispatch"]["inputs"]["dry_run"]
    assert (given["type"], given["default"]) == ("boolean", True)
    assert "write nothing" in given["description"]


def test_a_dry_run_and_the_switch_that_is_off_start_no_job_with_the_key():
    assert READY["jobs"]["pull-requests"]["if"] == \
        "${{ needs.plan.outputs.on == 'true' && %s }}" % WRITES
    [says] = steps_with(READY["jobs"]["plan"], "--dry-run")
    assert says["if"] == "${{ steps.plan.outputs.on != 'true' || !(%s) }}" % WRITES
    # the planner says "write" only without --dry-run, and with the switch on
    [plan] = steps_with(ANSWERS["jobs"]["read"], "answers plan")
    assert plan["env"]["DRY_RUN"] == (
        "${{ (github.ref != 'refs/heads/main' || (github.event_name == 'workflow_dispatch' && "
        "inputs.dry_run != false)) && '--dry-run' || '' }}")
    assert '${DRY_RUN:+"$DRY_RUN"}' in plan["run"]
    jobs = ANSWERS["jobs"]
    assert jobs["pull-request"]["if"].startswith("${{ needs.read.outputs.write == 'true' && ")
    assert jobs["wait"]["if"] == \
        "${{ !cancelled() && needs.pull-request.outputs.head != '' }}"
    assert "needs.wait.outputs.decision != ''" in jobs["merge"]["if"]
    assert "needs.read.outputs.reply == 'true'" in jobs["reply"]["if"]


# --- strangers -------------------------------------------------------------------------------
def test_an_issue_of_a_stranger_starts_no_runner():
    first = ANSWERS["jobs"]["read"]["if"]
    known = re.search(r"fromJSON\('(\[.*?\])'\), github\.event\.issue\.author_association", first)
    assert set(yaml.safe_load(known[1])).isdisjoint(STRANGERS)
    # and only the two forms: their first heading
    headings = re.findall(r"startsWith\(github\.event\.issue\.body, '### (.*?)'\)", first)
    assert headings == [labels[0] for labels in answers.FORMS.values()]
    # every other job needs that one
    needs = {name: job.get("needs") for name, job in ANSWERS["jobs"].items()}
    assert needs == {"read": None, "pull-request": "read", "wait": "pull-request", "merge": "wait",
                     "reply": ["read", "merge"],
                     "report": ["read", "pull-request", "wait", "merge", "reply"]}
    # the facts leave the same people out, and look for the same headings
    text = script("answer-facts.sh")
    assert 'IN(%s) | not)' % ", ".join('"%s"' % each for each in STRANGERS) in text
    for heading in headings:
        assert 'startswith("### %s")' % heading in text


def test_no_run_is_cut_in_the_middle():
    assert ANSWERS["concurrency"]["cancel-in-progress"] is False
    assert READY["concurrency"]["cancel-in-progress"] is False


# --- the key --------------------------------------------------------------------------------------
@BOTH
def test_the_key_is_in_the_jobs_that_write_and_gives_no_more(workflow):
    assert with_the_key(workflow) == (["pull-requests"] if workflow is READY
                                      else ["pull-request", "merge"])
    for name in with_the_key(workflow):
        job = workflow["jobs"][name]
        assert job["environment"] == "release-bot" and job["runs-on"] == "ubuntu-24.04"
        assert "github.ref == 'refs/heads/main'" in job["if"]
        [token] = steps_with(job, "create-github-app-token")
        assert {key: value for key, value in token["with"].items()
                if key.startswith("permission-") or key in ("owner", "repositories")} == {
                    "permission-contents": "write", "permission-pull-requests": "write"}
        # only the checkout that pushes, and the step that writes, get the token
        users = [step for step in job["steps"] if "steps.app.outputs.token" in str(step)]
        assert {step.get("uses", "script").partition("@")[0] for step in users} <= {
            "actions/checkout", "script"}
        assert set(job["permissions"].values()) == {"read"}


@BOTH
def test_near_the_key_runs_only_the_code_of_main(workflow):
    for name in with_the_key(workflow):
        steps = workflow["jobs"][name]["steps"]
        checkouts = steps_with(workflow["jobs"][name], "actions/checkout")
        assert [each["with"]["ref"] for each in checkouts] == ["main"] * (1 + (workflow is READY))
        # no installation from outside, no chart, no other program
        for step in steps:
            assert not re.search(r"\bpip\b|\bnpm\b|\bapt\b|\bhelm\b|chart-facts", step.get("run", ""))
            assert "uses" not in step or re.search(r"@[0-9a-f]{40}$", step["uses"])


@BOTH
def test_every_job_after_the_first_has_the_code_of_main(workflow):
    # the branch of a pull request must not bring the scripts that judge it
    first, *others = workflow["jobs"]
    assert (first, bool(others)) == ("plan" if workflow is READY else "read", True)
    for name in others:
        refs = {each["with"]["ref"] for each in steps_with(workflow["jobs"][name], "actions/checkout")}
        assert refs == {"main"}, name
    [checkout] = steps_with(workflow["jobs"][first], "actions/checkout")
    assert "ref" not in checkout["with"]


def test_the_plan_knows_what_waits_on_main():
    job = READY["jobs"]["plan"]
    [checkout] = steps_with(job, "actions/checkout")
    assert checkout["with"]["fetch-depth"] == 0     # the tags, and the merges since them
    [facts] = steps_with(job, "watch-facts/upstream.sh")
    assert "watch-facts/classify.sh facts ||" in facts["run"]


def test_the_job_with_the_key_reads_upstream_itself_before_it_has_the_key():
    """The other job renders other people's charts, so nothing that it says is a version, a digest
    or a link of a pull request."""
    steps = READY["jobs"]["pull-requests"]["steps"]
    [reads], [token] = [[at for at, step in enumerate(steps) if text in str(step)]
                        for text in ("watch-facts/upstream.sh", "actions/create-github-app-token")]
    assert reads < token and steps[reads]["env"] == {"GH_TOKEN": "${{ github.token }}"}
    [write] = steps_with(READY["jobs"]["pull-requests"], "ready-pull-requests.sh")
    assert write["run"].endswith('ready-pull-requests.sh "$RUNNER_TEMP/ready" "$RUNNER_TEMP/upstream"')
    assert '"$RUNNER_TEMP/upstream"' in steps[reads]["run"]
    # and the other one gives it the plan alone
    [upload] = steps_with(READY["jobs"]["plan"], "actions/upload-artifact")
    [plan] = steps_with(READY["jobs"]["plan"], "ready-updates plan")
    assert upload["with"]["path"] == "ready/"
    assert set(re.findall(r"\bready/[\w.*-]*", plan["run"])) == {"ready/plan.json"}


# --- the issue of the workflow ------------------------------------------------------------------
@BOTH
def test_the_last_job_keeps_the_issue_of_the_workflow(workflow):
    *others, last = workflow["jobs"]
    job = workflow["jobs"][last]
    assert last == "report" and job["needs"] == others and "environment" not in job
    assert job["permissions"] == {"contents": "read", "issues": "write"}
    *_, step = job["steps"]
    name, switch = (("ready-updates", "readyUpdates") if workflow is READY
                    else ("update-answers", "updateAnswers"))
    assert step["run"] == "bash bootc/upgrade/report-run.sh %s %s" % (name, switch)
    assert step["env"]["NEEDS"] == "${{ toJSON(needs) }}"
    assert ("WAITS" in step["env"]) is (workflow is ANSWERS)


@pytest.mark.parametrize("head, commit, waits", [
    ("b" * 40, "", True),       # not merged: the tests run, or a person stopped it, in any of the looks
    ("b" * 40, None, True),     # `merge` did not start
    ("b" * 40, "c" * 40, False), ("", None, False), (None, None, False)])
def test_an_answer_waits_until_it_is_merged(head, commit, waits):
    *_, step = ANSWERS["jobs"]["report"]["steps"]
    assert evaluate(step["env"]["WAITS"], needs__pull_request__outputs__head=head,
                    needs__merge__outputs__commit=commit) is waits
    assert ANSWERS["jobs"]["merge"]["outputs"]["commit"] == "${{ steps.merge.outputs.commit }}"
    assert re.search(r'^    echo "commit=\$\{COMMIT\}" >> "\$\{GITHUB_OUTPUT', script("bot-merge.sh"), re.M)


@pytest.mark.parametrize("given, reports", [
    (started("schedule"), True), (started("workflow_dispatch", False), True),
    (started("workflow_dispatch", True), False),
    (started("workflow_dispatch", False, "refs/heads/x"), False)])
@BOTH
def test_a_dry_run_and_a_new_attempt_do_not_touch_the_issue(workflow, given, reports):
    condition = workflow["jobs"]["report"]["if"]
    assert "!cancelled()" in condition      # it has to start after a red job
    for attempt in (1, 2):
        for read in ("success", "failure"):
            assert bool(evaluate(condition, github__run_attempt=attempt, needs__read__result=read,
                                 **given)) is (reports and attempt == 1)


def test_an_issue_that_is_no_answer_does_not_start_the_report():
    condition = ANSWERS["jobs"]["report"]["if"]
    for result in ("skipped", "success", "failure"):
        assert bool(evaluate(condition, github__run_attempt=1, needs__read__result=result,
                             **an_issue())) is (result != "skipped")


@BOTH
def test_the_reasons_come_from_each_job_but_not_from_the_one_with_the_charts(workflow):
    told = {name for name, job in workflow["jobs"].items() if "verdict" in job.get("outputs", {})}
    # `reply` has no planner command with a verdict: its result is told
    assert told == ({"pull-requests"} if workflow is READY
                    else {"read", "pull-request", "wait", "merge"})
    for name in told:
        value = re.fullmatch(r"\$\{\{ steps\.(\w+)\.outputs\.verdict \}\}",
                             workflow["jobs"][name]["outputs"]["verdict"])
        [step] = [step for step in workflow["jobs"][name]["steps"] if step.get("id") == value[1]]
        writes = step["run"] + "".join(script(each) for each in SCRIPTS if each in step["run"])
        assert re.search(r"verdict=\$\(jq -c '\{red\}' ", writes), name


PLAN, NO = {"write": False, "close": False, "reply": True}, {"merge": False}


@pytest.mark.parametrize("job, code, decision, red, outputs", [
    ("read", 0, dict(PLAN, write=True), [], {"verdict": {"red": []}, "write": True, "reply": True}),
    ("read", 0, dict(PLAN, close=True), [], {"verdict": {"red": []}, "write": True, "reply": True}),
    # an issue gets its comment also when the run is red
    ("read", 1, PLAN, ["why"], {"verdict": {"red": ["why"]}, "write": False, "reply": True}),
    ("read", 1, None, ["no facts"], {"verdict": {"red": ["no facts"]}}),
    ("read", 2, None, None, {"verdict": ""}),
    ("wait", 0, NO, [], {"decision": NO, "verdict": {"red": []}}),
    ("wait", 1, NO, ["a", "b"], {"decision": NO, "verdict": {"red": ["a", "b"]}}),
    ("wait", 2, None, None, {"decision": "", "verdict": ""}),
    ("merge", 0, None, [], {"verdict": {"red": []}}),
    ("merge", 1, None, ["no"], {"verdict": {"red": ["no"]}}),
    ("merge", 1, None, None, {})])
def test_a_job_is_red_when_its_planner_is_and_says_why(tmp_path, job, code, decision, red, outputs):
    """The scripts in the workflow, with a planner and a bot-merge.sh that only leave their files."""
    [step] = [step for step in ANSWERS["jobs"][job]["steps"]
              if step.get("id") in ("plan", "judge", "merge")]
    upgrade = tmp_path / "bootc" / "upgrade"
    upgrade.mkdir(parents=True)
    (tmp_path / "answers").mkdir()
    leaves = "#!/bin/bash\necho told\n"
    for name, doc in (("answers/decision.json" if job == "read" else "decision.json", decision),
                      ("verdict.json", red if red is None else {"track": "x", "red": red, "sections": []})):
        if doc is not None:
            leaves += "cat > %s <<'X'\n%s\nX\n" % (name, json.dumps(doc, indent=1))
    for path in (tmp_path / "python3", upgrade / "bot-merge.sh"):
        path.write_text(leaves + "exit %d\n" % code)
        path.chmod(0o755)
    (upgrade / "answer-facts.sh").write_text("exit 1\n")       # a gap is a reason of the planner
    # as GitHub runs a step
    proc = subprocess.run(
        [shutil.which("bash"), "-e", "-c", step["run"]], cwd=tmp_path, capture_output=True, text=True,
        check=False, env=dict(
            os.environ, PATH="%s:%s" % (tmp_path, os.environ["PATH"]), RUNNER_TEMP=str(tmp_path),
            GITHUB_OUTPUT=str(tmp_path / "output"), GITHUB_STEP_SUMMARY=str(tmp_path / "summary"),
            GITHUB_RUN_ATTEMPT="1", DRY_RUN="", WRITTEN="a", ANSWERS="1", DECISION="{}"))
    assert (proc.returncode != 0) is (code != 0), proc.stdout + proc.stderr
    left = tmp_path / "output"
    found = dict(line.split("=", 1) for line in (left.read_text() if left.exists() else "").splitlines())
    assert {name: value and json.loads(value) for name, value in found.items()} == outputs
    assert set(found) <= set(ANSWERS["jobs"][job]["outputs"])


@BOTH
def test_only_the_checkouts_that_push_keep_a_token(workflow):
    keeps = [(name, checkout["with"].get("token")) for name, job in workflow["jobs"].items()
             for checkout in steps_with(job, "actions/checkout")
             if checkout["with"].get("persist-credentials") is not False]
    assert keeps == [("pull-requests" if workflow is READY else "pull-request",
                      "${{ steps.app.outputs.token }}")]


def test_the_plan_cannot_replace_a_script_of_main():
    """download-artifact up to v6.0.0 lets `x/../../../y` out of its folder, and the job that
    unpacks has the key. This is the version that was tried with such archives."""
    [step] = [step for step in READY["jobs"]["pull-requests"]["steps"]
              if "download-artifact" in step.get("uses", "")]
    assert step["uses"] == "actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333"
    assert step["with"] == {"name": "ready-updates", "path": "${{ runner.temp }}/ready"}
    assert WORKFLOWS["ready-updates.yaml"].count("download-artifact") == 1


def test_the_judge_of_the_answers_has_no_key_and_takes_nothing_from_an_artifact():
    jobs = ANSWERS["jobs"]
    assert set(jobs["wait"]["permissions"].values()) == {"read"}
    assert "artifact" not in WORKFLOWS["update-answers.yaml"].replace("not an artifact", "")
    # the pull request that this run wrote, whatever its branch is called
    for output, name in (("branch", "BOT_BRANCH"), ("head", "WRITTEN"), ("answers", "ANSWERS")):
        assert jobs["wait"]["env"][name] == "${{ needs.pull-request.outputs.%s }}" % output
        assert jobs["pull-request"]["outputs"][output] == "${{ steps.write.outputs.%s }}" % output
        assert 'echo "%s=' % output in script("answer-pull-request.sh")
    assert jobs["wait"]["timeout-minutes"] >= jobs["wait"]["env"]["WAIT_MINUTES"] + 15
    # the token lives one hour, and the wait can be longer
    assert "wait-for-checks" not in yaml.safe_dump(jobs["merge"])


@BOTH
def test_the_default_token_writes_only_the_comments_and_the_issue_of_the_workflow(workflow):
    assert workflow["permissions"] == {"contents": "read"}
    writes = {(name, scope) for name, job in workflow["jobs"].items()
              for scope, access in job["permissions"].items() if access == "write"}
    assert writes == {("report", "issues")} | (set() if workflow is READY else {("reply", "issues")})
    assert "environment" not in ANSWERS["jobs"]["reply"]


@BOTH
def test_no_text_of_somebody_else_reaches_a_shell(workflow):
    for job in workflow["jobs"].values():
        for step in job["steps"]:
            assert "${{" not in step.get("run", ""), step["name"]
            assert "github.event." not in str(step.get("env", "")) + str(step.get("with", ""))


@BOTH
def test_every_action_has_a_sha(workflow):
    text = WORKFLOWS["ready-updates.yaml" if workflow is READY else "update-answers.yaml"]
    for action in re.findall(r"uses: (.*)", text):
        assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}  # v\d+\.\d+\.\d+", action), action


# --- the pushes ------------------------------------------------------------------------------------
def test_no_push_goes_over_a_commit_that_the_run_did_not_see():
    for name in ("ready-pull-requests.sh", "answer-pull-request.sh"):
        code = script(name).replace("\\\n", " ")
        pushes = re.findall(r"git push [^\n]*", code)
        assert pushes, name
        for push in pushes:
            assert re.search(r'--force-with-lease="refs/heads/\$\{(branch|BRANCH)\}:\$\{(head|HEAD)\}" ', push) \
                or push.split() == ["git", "push", "--quiet", "origin", '"HEAD:refs/heads/${branch}"'], push


# --- the merge -------------------------------------------------------------------------------------
def test_only_the_answers_are_merged_and_never_an_update():
    assert "merge" not in " ".join(READY["jobs"]) and "bot-merge" not in WORKFLOWS["ready-updates.yaml"]
    [merges] = [step for job in ANSWERS["jobs"].values() for step in steps_with(job, "bot-merge.sh")]
    assert '"$RUNNER_TEMP/verdict.json" answers || status=$?' in merges["run"]
    for name in SCRIPTS:
        code = re.sub(r"(?m)^\s*#.*$", "", script(name))
        calls = re.findall(r"gh pr merge[^\n]*", code)
        assert all(call.endswith("--disable-auto; fi") for call in calls), name
        assert not re.search(r"/merge\b|mergePullRequest|enablePullRequestAutoMerge|--auto\b|--admin", code)


def test_the_scripts_tag_and_publish_nothing():
    for name in SCRIPTS:
        text = script(name)
        assert not re.search(r"\bgit (-\S+ )*tag\b|--follow-tags|gh release|/git/(tags|refs)\b", text)
        assert not re.search(r"refs/heads/main\"?$", "\n".join(
            line for line in text.splitlines() if "git push" in line))


# --- the docs ----------------------------------------------------------------------------------------
def test_the_docs_describe_the_three_answers_and_how_to_stop():
    with open(os.path.join(REPO, "docs", "upgrades.md"), encoding="utf-8") as fh:
        text = fh.read()
    # the text of each pull request links to this heading
    section = text.split("\n### Updates that need the maintainer\n")[1].split("\n### ")[0]
    with open(os.path.join(UPGRADE, "release_planner", "ready.py"), encoding="utf-8") as fh:
        assert "#updates-that-need-the-maintainer" in fh.read()
    for said in ("| **Accept** |", "| **Later** |", "| **No** |", "a hold of one year",
                 "after 90 days", "**No hides repairs too.**", "close old ones first",
                 "close its issue before the bot has merged it", "`bot/update/metallb.2`",
                 "**never merges**", "`updateAnswers: merge`", "`readyUpdates: pull-requests`",
                 "gh workflow run ready-updates.yaml", "gh workflow run update-answers.yaml",
                 "gh workflow disable", "the label `hold`", "#### When a run is red",
                 "#### Before a switch is turned on"):
        assert said in section, said
