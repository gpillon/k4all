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
    # would give them the key. The one of GitHub Pages has none.
    for name, text in WORKFLOWS.items():
        workflow = yaml.safe_load(text)
        if any(on.startswith("pull_request") or on in ("workflow_run", "issue_comment")
               for on in triggers(workflow)):
            environments = [job["environment"] for job in workflow["jobs"].values()
                            if "environment" in job]
            pages = [{"name": "github-pages", "url": "${{ steps.deploy.outputs.page_url }}"}]
            assert environments == (pages if name == "status-page.yaml" else []), name


def steps_with(job, text):
    return [step for step in job["steps"] if text in step.get("uses", "") + step.get("run", "")]


def test_the_job_that_judges_has_no_key_and_asks_nobody_else():
    jobs = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])["jobs"]
    judge, merge = jobs["bot-owned"], jobs["merge"]
    assert judge["permissions"] == {"contents": "read", "pull-requests": "read", "checks": "read"}
    # the job before it ran upstream's charts: nothing of it counts here
    assert not steps_with(judge, "download-artifact") and not steps_with(merge, "download-artifact")
    [fetch] = steps_with(judge, "watch-facts/upstream.sh")
    assert "bot-owned-facts.sh" in fetch["run"]
    assert judge["steps"].index(fetch) > \
        judge["steps"].index(steps_with(judge, "wait-for-checks.sh")[0])


def test_the_scripts_that_judge_and_merge_are_never_the_ones_of_the_pull_request():
    # One checkout in each job: of the run's own commit, or of main. git gets
    # the commits of the pull request, and no work tree does.
    jobs = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])["jobs"]
    for name, options in (("bot-owned", {}), ("merge", {"ref": "main"})):
        [checkout] = steps_with(jobs[name], "actions/checkout")
        assert checkout == jobs[name]["steps"][0 if name == "bot-owned" else 1]
        assert checkout["with"] == dict(options, **{"fetch-depth": 0,
                                                    "persist-credentials": False})
    for name in ("bot-owned", "merge"):
        for step in jobs[name]["steps"]:
            assert not re.search(r"\bgit\b|\bgh\b", step.get("run", ""))
    # and of their scripts, only the one that writes the pull request changes its
    # work tree, before anybody can have pushed to it
    for name, text in texts_of_the_bot().items():
        if name != "bot-pull-request.sh":
            assert not re.search(r"\bgit (-\S+ )*(checkout|switch|restore|reset|merge(?!-)|pull|worktree|"
                                 r"stash|apply|am|rebase|cherry-pick)\b", text), name


def test_the_judge_installs_nothing():
    for name, text in texts_of_the_bot().items():
        if name != "cluster-track.yaml":
            assert not re.search(r"\bpip3?\b|\bnpm\b|\bapt", text), name
    jobs = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])["jobs"]
    for name in ("pull-request", "bot-owned", "merge"):
        assert not steps_with(jobs[name], "pip install")


def test_the_key_comes_after_the_wait_and_only_for_the_merge():
    jobs = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])["jobs"]
    # the token lives one hour, and the wait can be longer
    assert "wait-for-checks.sh" not in yaml.safe_dump(jobs["merge"])
    assert jobs["merge"]["needs"] == "bot-owned"
    [merge] = steps_with(jobs["merge"], "bot-merge.sh")
    assert merge["env"]["GH_TOKEN"] == "${{ github.token }}"
    assert merge["env"]["BOT_TOKEN"] == "${{ steps.app.outputs.token }}"
    assert set(jobs["merge"]["permissions"].values()) == {"read"}
    # the wait, and what comes after it, fit in the time of their job
    judge = jobs["bot-owned"]
    assert judge["timeout-minutes"] >= judge["env"]["WAIT_MINUTES"] + 15
    kind = yaml.safe_load(WORKFLOWS["kind-e2e.yaml"])["jobs"]["kind-e2e"]
    assert judge["env"]["WAIT_MINUTES"] > kind["timeout-minutes"]


def test_the_key_gives_what_the_two_jobs_need_and_no_more():
    jobs = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])["jobs"]
    for name in ("pull-request", "merge"):
        [token] = steps_with(jobs[name], "create-github-app-token")
        assert {key: value for key, value in token["with"].items()
                if key.startswith("permission-") or key in ("owner", "repositories")} == {
                    "permission-contents": "write", "permission-pull-requests": "write"}


def test_a_red_job_does_not_stop_what_says_so():
    jobs = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])["jobs"]
    for name in ("pull-request", "bot-owned", "merge", "report"):
        assert "!cancelled()" in jobs[name]["if"], name
    # the issue gets the verdict of every job before it
    [report] = steps_with(jobs["report"], "track-issue.sh")
    assert jobs["report"]["needs"] == [name for name in jobs if name != "report"]
    for name in jobs["report"]["needs"]:
        assert "verdicts/verdict-%s.json" % name in report["run"]
        [upload] = steps_with(jobs[name], "upload-artifact")
        assert upload["if"].startswith("${{ !cancelled()") and upload["with"]["name"] == name


def test_the_watch_does_not_run_the_scripts_of_the_track():
    # it runs whatever is in watch-facts
    assert not [name for name in os.listdir(os.path.join(UPGRADE, "watch-facts"))
                if name.startswith("bot-")]


def test_no_text_of_somebody_else_reaches_a_shell():
    for job in yaml.safe_load(WORKFLOWS["cluster-track.yaml"])["jobs"].values():
        for step in job["steps"]:
            assert "${{" not in step.get("run", ""), step["name"]


def test_the_facts_are_of_the_branch_that_the_planner_names():
    with open(os.path.join(UPGRADE, "bot-owned-facts.sh"), encoding="utf-8") as fh:
        assert "\nBRANCH=%s\n" % BRANCH in fh.read()


def test_the_cluster_track_runs_every_monday_and_the_watch_before_it():
    # the planner leaves out the odd ISO weeks (cluster-due)
    crons = {name: yaml.safe_load(WORKFLOWS[name])[True]["schedule"][0]["cron"].split()
             for name in ("cluster-track.yaml", "release-watch.yaml")}
    assert crons["cluster-track.yaml"][2:] == ["*", "*", "1"]
    assert crons["release-watch.yaml"][2:] == ["*", "*", "0"]


def test_a_second_run_of_the_cluster_track_waits_for_the_first():
    # it must not cut the merge in the middle
    assert yaml.safe_load(WORKFLOWS["cluster-track.yaml"])["concurrency"] == {
        "group": "cluster-track", "cancel-in-progress": False}


def test_the_default_token_of_the_cluster_track_writes_only_the_issue():
    workflow = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])
    assert workflow["permissions"] == {"contents": "read"}
    writes = {(name, scope) for name, job in workflow["jobs"].items()
              for scope, access in (job.get("permissions") or {}).items() if access == "write"}
    assert writes == {("report", "issues")}


def texts_of_the_bot():
    texts = {"cluster-track.yaml": WORKFLOWS["cluster-track.yaml"]}
    for name in ("bot-pull-request.sh", "bot-merge.sh", "bot-owned-facts.sh", "wait-for-checks.sh",
                 os.path.join("watch-facts", "upstream.sh")):
        with open(os.path.join(UPGRADE, name), encoding="utf-8") as fh:
            texts[name] = fh.read()
    return texts


def test_the_cluster_track_does_not_tag():
    # P0 of k4all#230: no track publishes. It only reads the tags, and which
    # release is Latest
    for name, text in texts_of_the_bot().items():
        text = text.replace("repos/{owner}/{repo}/releases/latest", "")
        assert not re.search(r"git tag|push.*tags|--tags|gh release|/releases(?!\.yaml)", text), name


def test_a_merge_is_at_once_and_only_of_the_commit_that_was_judged():
    calls = [(name, " ".join(call.replace("\\\n", " ").split()))
             for name, text in texts_of_the_bot().items()
             for call in re.findall(r"^[^#\n]*?(gh pr merge(?:\\\n|[^\n])*)", text, re.M)]
    # what a person turned on for the lines before an update goes off
    assert [call for name, call in calls if name == "bot-pull-request.sh"] == [
        'gh pr merge "$NUMBER" --disable-auto; fi']
    [(name, call)] = [each for each in calls if each[0] != "bot-pull-request.sh"]
    assert name == "bot-merge.sh"
    assert call.startswith('gh pr merge "$NUMBER" --merge --match-head-commit "$(field .head)" ')
    # with --auto the yes would stay while the world moves
    assert "--auto" not in call and "--admin" not in call
    for name, text in texts_of_the_bot().items():       # nor through the API
        assert not re.search(r"/merge\b|mergePullRequest|enablePullRequestAutoMerge", text), name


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
