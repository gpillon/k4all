"""Where the release bot's key may go: the workflows that use the environment
release-bot, and what the cluster track must not do."""

import os
import re

import pytest
import yaml

from planner import UPGRADE
from test_lab_workflow import WORKFLOWS, triggers

HOSTED = re.compile(r"ubuntu-(latest|\d\d\.\d\d)(-arm)?")
SECRET = "K4ALL_BOT_PRIVATE_KEY"
BRANCH = "bot/cluster-track"


def misplaced_keys(texts):
    """[(workflow, job)] where the bot's key could reach a runner that is not
    GitHub's, or is asked for outside its environment."""
    wrong = []
    for name, text in texts.items():
        for job_name, job in yaml.safe_load(text)["jobs"].items():
            environment = job.get("environment")
            if isinstance(environment, dict):
                environment = environment.get("name")
            # an expression can become release-bot, and a runner of any kind
            bot = environment == "release-bot" or "${{" in str(environment)
            runner = job.get("runs-on")
            hosted = isinstance(runner, str) and HOSTED.fullmatch(runner)
            # a called workflow with all the secrets gets no environment's
            # secret, but nobody should have to know that
            asks = SECRET in yaml.safe_dump(job) or job.get("secrets") == "inherit"
            if (bot and not hosted) or (asks and not bot):
                wrong.append((name, job_name))
        if SECRET in yaml.safe_dump({key: value for key, value in yaml.safe_load(text).items()
                                     if key != "jobs"}):
            wrong.append((name, None))
    return wrong


def test_the_bots_key_stays_on_hosted_runners():
    assert misplaced_keys(WORKFLOWS) == []
    assert any("release-bot" in text for text in WORKFLOWS.values())


@pytest.mark.parametrize("job", [
    "{environment: release-bot, runs-on: [self-hosted, k4all-lab]}",
    "{environment: release-bot, runs-on: k4all-lab}",
    "{environment: {name: release-bot}, runs-on: {labels: k4all-lab}}",
    "{environment: release-bot, runs-on: '${{ matrix.on }}'}",
    "{environment: '${{ inputs.environment }}', runs-on: k4all-lab}",
    "{runs-on: ubuntu-24.04, env: {KEY: '${{ secrets.K4ALL_BOT_PRIVATE_KEY }}'}}",
    "{uses: ./.github/workflows/lab.yaml, secrets: inherit}",
])
def test_a_misplaced_key_is_found(job):
    assert misplaced_keys({"new.yaml": "on: push\njobs:\n  x: %s\n" % job}) == [("new.yaml", "x")]


def test_the_cluster_track_uses_the_key_on_main_only_and_in_two_jobs():
    workflow = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])
    assert triggers(workflow) == {"schedule", "workflow_dispatch"}
    assert [name for name, job in workflow["jobs"].items() if "environment" in job] == \
        ["pull-request", "merge"]
    for name in ("pull-request", "merge", "report"):
        assert "github.ref == 'refs/heads/main'" in workflow["jobs"][name]["if"]


def test_what_a_pull_request_starts_never_has_the_key():
    # pull_request_target and workflow_run run as main, so the environment
    # would give them the key
    for name, text in WORKFLOWS.items():
        workflow = yaml.safe_load(text)
        if any(on.startswith("pull_request") or on in ("workflow_run", "issue_comment")
               for on in triggers(workflow)):
            assert not any("environment" in job for job in workflow["jobs"].values()), name


def test_the_job_that_judges_has_no_key_and_asks_nobody_else():
    jobs = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])["jobs"]
    judge = jobs["bot-owned"]
    assert set(judge["permissions"].values()) == {"read"}
    # the job before it ran upstream's charts: nothing of it counts here
    assert not any("download-artifact" in step.get("uses", "") for step in judge["steps"])
    assert not any("download-artifact" in step.get("uses", "") for step in jobs["merge"]["steps"])
    assert "always" not in jobs["merge"]["if"]


def test_the_guard_runs_for_every_push_to_the_branch_and_to_main():
    workflow = yaml.safe_load(WORKFLOWS["bot-merge-guard.yaml"])
    on = workflow[True]
    assert set(on) == {"pull_request", "push"}
    assert {"synchronize", "edited"} <= set(on["pull_request"]["types"])
    assert on["push"] == {"branches": ["main"]}
    [guard] = workflow["jobs"].values()
    # a fork can name its branch as it wants
    assert "head.repo.full_name == github.repository" in guard["if"]
    assert "'%s'" % BRANCH in guard["if"]
    checkout = guard["steps"][0]
    assert checkout["uses"].startswith("actions/checkout@") and checkout["with"]["ref"] == "main"


@pytest.mark.parametrize("name", ["cluster-track.yaml", "bot-merge-guard.yaml"])
def test_no_text_of_somebody_else_reaches_a_shell(name):
    for job in yaml.safe_load(WORKFLOWS[name])["jobs"].values():
        for step in job["steps"]:
            assert "${{" not in step.get("run", ""), step["name"]


def test_the_facts_are_of_the_branch_that_the_planner_names():
    with open(os.path.join(UPGRADE, "watch-facts", "bot-owned.sh"), encoding="utf-8") as fh:
        assert "\nBRANCH=%s\n" % BRANCH in fh.read()


def test_the_cluster_track_runs_every_monday_and_the_watch_before_it():
    # the planner leaves out the odd ISO weeks (cluster-due)
    crons = {name: yaml.safe_load(WORKFLOWS[name])[True]["schedule"][0]["cron"].split()
             for name in ("cluster-track.yaml", "release-watch.yaml")}
    assert crons["cluster-track.yaml"][2:] == ["*", "*", "1"]
    assert crons["release-watch.yaml"][2:] == ["*", "*", "0"]


def test_the_default_token_of_the_cluster_track_writes_only_the_issue():
    workflow = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])
    assert workflow["permissions"] == {"contents": "read"}
    writes = {(name, scope) for name, job in workflow["jobs"].items()
              for scope, access in (job.get("permissions") or {}).items() if access == "write"}
    assert writes == {("report", "issues")}


def texts_of_the_bot():
    texts = {name: WORKFLOWS[name] for name in ("cluster-track.yaml", "bot-merge-guard.yaml")}
    for name in ("bot-pull-request.sh", "bot-merge.sh", os.path.join("watch-facts", "bot-owned.sh")):
        with open(os.path.join(UPGRADE, name), encoding="utf-8") as fh:
            texts[name] = fh.read()
    return texts


def test_the_cluster_track_does_not_tag():
    # P0 of k4all#230: no track publishes
    for name, text in texts_of_the_bot().items():
        assert not re.search(r"git tag|refs/tags|--tags|gh release|/releases", text), name


def test_a_merge_is_only_auto_merge_and_only_of_the_commit_that_was_judged():
    calls = [(name, " ".join(call.split())) for name, text in texts_of_the_bot().items()
             for call in re.findall(r"^[^#\n]*?(gh pr merge(?:\\\n|[^\n])*)", text, re.M)]
    on = [(name, call) for name, call in calls if "--disable-auto" not in call]
    assert len(calls) == 3
    [(name, call)] = on
    assert name == "bot-merge.sh"
    assert '--auto --merge --match-head-commit "$head"' in call and "--admin" not in call
    for name, text in texts_of_the_bot().items():       # nor through the API
        assert not re.search(r"/merge\b|mergePullRequest|enablePullRequestAutoMerge", text), name


def test_what_other_people_write_is_pinned_by_sha():
    # a tag can move to other code: near the bot's key every action has a SHA,
    # and in the other workflows of the release automation those that are not
    # GitHub's own
    automation = ["bot-merge-guard.yaml", "change-fragment.yaml", "chart-pins.yaml",
                  "cluster-track.yaml",
                  "coupled-pins.yaml", "kind-e2e.yaml", "lab.yaml", "release-watch.yaml"]
    uses = [(name, "environment" in job, step["uses"])
            for name in automation
            for job in yaml.safe_load(WORKFLOWS[name])["jobs"].values()
            for step in job["steps"] if "uses" in step]
    assert any(near_the_key for _, near_the_key, _ in uses)
    for name, near_the_key, action in uses:
        if near_the_key or not action.startswith("actions/"):
            assert re.search(r"@[0-9a-f]{40}$", action), "%s: %s" % (name, action)
            # with the version, for the next person who moves it
            assert re.search(re.escape(action) + r"  # v\d+\.\d+\.\d+\n", WORKFLOWS[name])
