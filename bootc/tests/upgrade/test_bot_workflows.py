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


def test_the_cluster_track_uses_the_key_on_main_only_and_in_one_job():
    workflow = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])
    assert triggers(workflow) == {"schedule", "workflow_dispatch"}
    assert [name for name, job in workflow["jobs"].items() if "environment" in job] == \
        ["pull-request"]
    for name in ("pull-request", "report"):
        assert "github.ref == 'refs/heads/main'" in workflow["jobs"][name]["if"]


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


def test_the_cluster_track_neither_merges_nor_tags():
    # P0 of k4all#230: a human merges, and no track publishes
    with open(os.path.join(UPGRADE, "bot-pull-request.sh"), encoding="utf-8") as fh:
        text = WORKFLOWS["cluster-track.yaml"] + fh.read()
    assert not re.search(r"/merge\b|pr merge|auto-merge|git tag|refs/tags|--tags|gh release"
                         r"|/releases", text)


def test_what_other_people_write_is_pinned_by_sha():
    # a tag can move to other code: near the bot's key every action has a SHA,
    # and in the other workflows of the release automation those that are not
    # GitHub's own
    automation = ["change-fragment.yaml", "chart-pins.yaml", "cluster-track.yaml",
                  "coupled-pins.yaml", "kind-e2e.yaml", "lab-candidate.yaml", "lab.yaml",
                  "promotion.yaml", "release-watch.yaml"]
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
