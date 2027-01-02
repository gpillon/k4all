"""Where the release bot's key may go: the workflows that use the environment
release-bot, and what the cluster track must not do."""

import os
import re
import subprocess

import pytest
import yaml

from planner import UPGRADE
from test_lab_workflow import WORKFLOWS, triggers
from release_planner import answers, bot_branches, bot_owned, in_flight, ready, take_now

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


# The jobs with the key: each writes a pull request, or merges it. The jobs that judge
# have none.
WITH_THE_KEY = ["pull-request", "merge", "release-pull-request", "cut"]
JUDGES = {"bot-owned": "merge", "release-owned": "cut"}
# When a run writes. In every other one, a dry run, no job starts that can write.
WRITES = ("github.ref == 'refs/heads/main' && (github.event_name == 'schedule' || "
          "inputs.dry_run == false)")


def test_the_cluster_track_uses_the_key_on_main_only_and_in_four_jobs():
    workflow = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])
    assert triggers(workflow) == {"schedule", "workflow_dispatch"}
    assert [name for name, job in workflow["jobs"].items() if "environment" in job] == WITH_THE_KEY
    for name in WITH_THE_KEY + ["report"]:
        assert workflow["jobs"][name]["if"].endswith(" && %s }}" % WRITES), name


def test_what_a_pull_request_starts_never_has_the_key():
    # pull_request_target and workflow_run run as main, so the environment
    # would give them the key. The one of GitHub Pages has none.
    for name, text in WORKFLOWS.items():
        workflow = yaml.safe_load(text)
        if any(on.startswith("pull_request") or on in ("workflow_run", "issue_comment")
               for on in triggers(workflow)):
            environments = [job["environment"] for job in workflow["jobs"].values()
                            if "environment" in job]
            assert [each["name"] for each in environments] == (
                ["github-pages"] if name == "status-page.yaml" else []), name


def steps_with(job, text):
    return [step for step in job["steps"] if text in step.get("uses", "") + step.get("run", "")]


@pytest.mark.parametrize("judge, merge", JUDGES.items())
def test_the_job_that_judges_has_no_key_and_asks_nobody_else(judge, merge):
    jobs = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])["jobs"]
    judge, merge = jobs[judge], jobs[merge]
    assert judge["permissions"] == {"contents": "read", "pull-requests": "read", "checks": "read"}
    # the job before it ran upstream's charts: nothing of it counts here
    assert not steps_with(judge, "download-artifact") and not steps_with(merge, "download-artifact")
    [fetch] = steps_with(judge, "cut-facts.sh" if merge is jobs["cut"] else "watch-facts/upstream.sh")
    if merge is not jobs["cut"]:
        assert "bot-owned-facts.sh" in fetch["run"]
    assert judge["steps"].index(fetch) > \
        judge["steps"].index(steps_with(judge, "wait-for-checks.sh")[0])


def test_upstreams_charts_are_never_rendered_next_to_the_key():
    jobs = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])["jobs"]
    for name in WITH_THE_KEY:
        assert not steps_with(jobs[name], "helm"), name
    # what these jobs run asks cut-facts.sh for no notes, and only `notes` renders them. The
    # commit is of another job: it stays one word, which cannot ask for more.
    texts = texts_of_the_bot()
    for name, asks in (("bot-merge.sh", ["pull", "node pull build"]), ("cut-release.sh", ['"${parts[@]}"'])):
        assert re.findall(r'cut-facts\.sh" (.*(?:\\\n.*)?) \|\| true$', texts[name], re.M) == [
            '"$WORK/facts" ' + each for each in asks], name
    assert re.findall(r"\bparts\+?=\((.*)\)", texts["cut-release.sh"]) == [
        "", "node", 'merge "$commit"', 'commit "$commit"']
    assert re.findall(r"^(\w+)\(\)(?=.*\n(?:  .*\n|\n)*?.*chart-facts)", texts["cut-facts.sh"], re.M) == \
        ["notes"]


def test_the_scripts_that_judge_and_merge_are_never_the_ones_of_the_pull_request():
    # Each checkout is of the run's own commit, or of main. git gets the commits of the
    # pull request, and no work tree does.
    jobs = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])["jobs"]
    for name, options in (("bot-owned", {}), ("merge", {"ref": "main"}),
                          ("release", {"ref": "${{ github.ref }}"}),
                          ("release-owned", {"ref": "main"}), ("cut", {"ref": "main"})):
        checkouts = steps_with(jobs[name], "actions/checkout")
        assert checkouts[0] == jobs[name]["steps"][name in WITH_THE_KEY]
        # after the wait main is another one, and the files are compared with that
        assert len(checkouts) == 1 + (name == "release-owned")
        for checkout in checkouts:
            assert checkout["with"] == dict(options, **{"fetch-depth": 0,
                                                        "persist-credentials": False})
        for step in jobs[name]["steps"]:
            assert not re.search(r"\bgit\b|\bgh\b", step.get("run", ""))
    steps = jobs["release-owned"]["steps"]
    order = [steps.index(steps_with(jobs["release-owned"], text)[at])
             for text, at in (("wait-for-checks.sh", 0), ("actions/checkout", 1), ("cut-facts.sh", 0))]
    assert order == sorted(order)
    # and of their scripts, only those that write a pull request change their
    # work tree, before anybody can have pushed to it
    texts = texts_of_the_bot()
    # after the merge a second work tree has main, and nothing else: for a node patch the one
    # right before a merge that git found on main
    assert re.findall(r"\bat=(\S+?);?(?:\s|$)", texts["cut-release.sh"]) == ["FETCH_HEAD", '"${commit}^1"']
    assert 'if is_on_main "$commit"; then at="${commit}^1"; fi' in texts["cut-release.sh"]
    main = '  git worktree add --quiet --detach "$WORK/main" "$at"\n'
    assert main in texts["cut-release.sh"]
    texts["cut-release.sh"] = texts["cut-release.sh"].replace(main, "").replace(
        'git worktree remove --force "$WORK/main"', "")
    for name, text in texts.items():
        if name not in ("bot-pull-request.sh", "release-pull-request.sh", "bot-lib.sh"):
            assert not re.search(r"\bgit (-\S+ )*(checkout|switch|restore|reset|merge(?!-)|pull|worktree|"
                                 r"stash|apply|am|rebase|cherry-pick)\b", text), name


def test_no_job_with_the_key_runs_what_another_job_names():
    # The job `release` renders upstream's charts, and may say anything. What runs next to
    # the key is main's, by its name, or the run's own commit.
    jobs = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])["jobs"]
    for name in WITH_THE_KEY:
        [checkout] = steps_with(jobs[name], "actions/checkout")
        assert checkout["with"].get("ref", "main") == "main", name
        assert ("ref" in checkout["with"]) is (name != "pull-request")
    # the first job after it asks GitHub before anything else, and with nothing of the
    # repository: there is no token of the bot before the yes, and no checkout
    may, *others, upload = jobs["release-pull-request"]["steps"]
    assert may["id"] == "may" and "uses" not in may and "if" not in may
    assert not re.search(r"python|bash |\.sh\b|\.py\b", may["run"])
    assert may["env"] == {"GH_TOKEN": "${{ github.token }}",
                          "COMMIT": "${{ needs.release.outputs.commit }}"}
    assert [step.get("if") for step in others] == ["steps.may.outputs.write == 'true'"] * 4
    assert "upload-artifact" in upload["uses"]


def test_the_judge_installs_nothing():
    for name, text in texts_of_the_bot().items():
        if name != "cluster-track.yaml":
            assert not re.search(r"\bpip3?\b|\bnpm\b|\bapt", text), name
    jobs = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])["jobs"]
    for name in jobs:
        assert name == "bump" or not steps_with(jobs[name], "pip install")


@pytest.mark.parametrize("judge, merge", JUDGES.items())
def test_the_key_comes_after_the_wait_and_only_for_the_merge(judge, merge):
    jobs = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])["jobs"]
    # the token lives one hour, and the wait can be longer
    assert "wait-for-checks.sh" not in yaml.safe_dump(jobs[merge])
    assert judge in jobs[merge]["needs"]
    [step] = steps_with(jobs[merge], "bot-merge.sh" if merge == "merge" else "cut-release.sh")
    env = dict(jobs[merge].get("env", {}), **step["env"])
    assert env["GH_TOKEN"] == "${{ github.token }}"
    assert env["BOT_TOKEN"] == "${{ steps.app.outputs.token }}"
    assert set(jobs[merge]["permissions"].values()) == {"read"}
    # the wait, and what comes after it, fit in the time of their job
    judge = jobs[judge]
    assert judge["timeout-minutes"] >= judge["env"]["WAIT_MINUTES"] + 15
    kind = yaml.safe_load(WORKFLOWS["kind-e2e.yaml"])["jobs"]["kind-e2e"]
    assert judge["env"]["WAIT_MINUTES"] > kind["timeout-minutes"]


def test_the_key_gives_what_its_jobs_need_and_no_more():
    jobs = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])["jobs"]
    for name in WITH_THE_KEY:
        [token] = steps_with(jobs[name], "create-github-app-token")
        assert {key: value for key, value in token["with"].items()
                if key.startswith("permission-") or key in ("owner", "repositories")} == {
                    "permission-contents": "write", "permission-pull-requests": "write"}


# --- the release (k4all#257) ----------------------------------------------------------------
def test_a_dispatch_writes_nothing_unless_somebody_says_so():
    workflow = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])
    given = workflow[True]["workflow_dispatch"]["inputs"]["dry_run"]
    assert (given["type"], given["default"]) == ("boolean", True)
    assert "write nothing" in given["description"]
    [plan] = steps_with(workflow["jobs"]["release"], "cut plan")
    assert plan["env"]["DRY_RUN"] == "${{ %s && 'false' || 'true' }}" % WRITES
    # what a run did not write has no verdict
    assert WRITES in workflow["jobs"]["bot-owned"]["if"]
    # in every other run the job that makes the bump says what the bot would do
    [says] = steps_with(workflow["jobs"]["bump"], "bot-pull-request.sh")
    assert says["run"] == "bash bootc/upgrade/bot-pull-request.sh bump dry-run"
    assert says["if"].endswith(" && !(%s) }}" % WRITES)
    # no job that writes starts without the planner's word
    for name, wants in (("release-pull-request", "(needs.release.outputs.go == 'write' || "
                                                 "needs.release.outputs.go == 'close')"),
                        ("release-owned", "needs.release.outputs.go == 'write'"),
                        ("cut", "(needs.release.outputs.go == 'tag' || "
                                "needs.release-owned.outputs.decision != '')")):
        assert wants in workflow["jobs"][name]["if"], name


def test_only_one_script_tags_and_only_after_it_asked():
    # with GitHub's API, which refuses a name that exists; never with a push
    text = texts_of_the_bot()["cut-release.sh"]
    asked, made = text.index("\nat_main tag "), text.index('repos/{owner}/{repo}/git/tags"')
    assert asked < text.index('[ "$(field tag)" = true ] || finish') < made
    assert made < text.index('repos/{owner}/{repo}/git/refs"')
    assert "force" not in text[made:]
    # the bot's token makes it: a tag of the default token starts no build
    assert re.search(r'^bot\(\) \{ GH_TOKEN="\$\{BOT_TOKEN:\?\}" gh api "\$@"; \}$', text, re.M)
    assert text.count("-X POST") == text.count("bot -X POST") == 2


def test_a_red_job_does_not_stop_what_says_so():
    jobs = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])["jobs"]
    for name in jobs:
        assert name == "bump" or "!cancelled()" in jobs[name]["if"], name
    # the issue gets the verdict of every job before it
    [report] = steps_with(jobs["report"], "track-issue.sh")
    assert jobs["report"]["needs"] == [name for name in jobs if name != "report"]
    for name in jobs["report"]["needs"]:
        cuts = '"%s"' % name in report["run"]       # one of those that a run can leave out
        assert cuts or "verdicts/verdict-%s.json" % name in report["run"]
        assert cuts == name.startswith(("release", "cut")), name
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
        assert '\nBRANCH="${BOT_BRANCH:-%s}"\n' % BRANCH in fh.read()
    # the other one is named in the job, and in cut-facts.sh
    owned = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])["jobs"]["release-owned"]
    assert owned["env"]["BOT_BRANCH"] == in_flight.BRANCH


def test_the_scripts_know_the_names_that_the_planner_gives():
    kinds = {"CLUSTER_BRANCHES": BRANCH, "RELEASE_BRANCHES": in_flight.BRANCH,
             "TAKE_NOW_BRANCHES": take_now.BRANCH,
             "NODE_BRANCHES": in_flight.BRANCHES["node"],
             "ANSWER_BRANCHES": answers.BRANCH, "UPDATE_BRANCHES": ready.PREFIX + "metallb"}
    assert BRANCH == bot_owned.BRANCH
    for name, first in kinds.items():
        ends = ("", ".2", ".10", ".", ".x", ".2.2", ".2/x", "/2", ".\u0663") + (
            () if first.startswith(ready.PREFIX) else ("2", "-x"))      # another component
        proc = subprocess.run(["bash", "-c", '. "$1"; jq -R --arg names "${!2}" "test(\\$names)"', "x",
                               os.path.join(UPGRADE, "bot-lib.sh"), name], text=True, check=True,
                              input="".join(first + end + "\n" for end in ends), capture_output=True)
        said = [end for end, line in zip(ends, proc.stdout.split()) if line == "true"]
        assert said == ["", ".2", ".10"], name
        assert said == [end for end in ends if bot_branches.is_one_of(first, first + end)], name


def test_no_push_of_the_bot_goes_over_a_commit_that_it_did_not_see():
    # a person can push to a branch of the bot at any time (k4all#396)
    scripts = sorted(name for name in os.listdir(UPGRADE) if name.endswith(".sh"))
    pushes = []
    for name in scripts:
        with open(os.path.join(UPGRADE, name), encoding="utf-8") as fh:
            text = re.sub(r"\\\n\s*", "", re.sub(r"(?m)^\s*#.*$", "", fh.read()))
        pushes += [(name, push) for push in re.findall(r"\bgit push .*", text)]
    # push of bot-lib.sh is the one for the branches of the bot. docs-site-write.sh replaces the
    # branch with the built documentation. The one of the history only adds commits
    assert [name for name, _ in pushes] == ["bot-lib.sh", "docs-site-write.sh", "history-write.sh"]
    lease = '--force-with-lease="refs/heads/${branch}:${head}"'
    assert pushes[0][1].count(lease) == 1 and '"$3:refs/heads/${branch}"' in pushes[0][1]
    # its one branch, by name, and only over the commit that this run has read
    with open(os.path.join(UPGRADE, "docs-site-write.sh"), encoding="utf-8") as fh:
        docs = fh.read()
    assert re.findall(r"(?m)^\s*(?:export |local )?branch=(\S+)", docs) == ["docs-site"]
    assert re.findall(r"(?m)^\s*tip=(.*)$", docs) == [
        '"$(bash bootc/upgrade/docs-site-read.sh "${work}/before")"']
    assert pushes[1][1].split() == [
        "git", "push", "--quiet", '--force-with-lease="refs/heads/${branch}:${tip}"', "origin",
        '"${commit}:refs/heads/${branch}"']
    pushes[1] = (pushes[1][0], pushes[1][1].replace("${tip}", "${head}"))
    for name, push in pushes:
        assert not re.search(r"--force|--mirror|--delete| -\w*[fd]\b| \W?\+| \W?:",
                             push.replace(lease, "")), (name, push)


def test_the_verdict_never_takes_the_place_of_a_device(tmp_path):
    # a pipe of the test, never a device of this computer
    pipe, plain = tmp_path / "pipe", tmp_path / "verdict.json"
    os.mkfifo(pipe)
    plain.write_text("")
    for verdict, code in ((pipe, 1), (tmp_path, 1), (plain, 0), (tmp_path / "new", 0), ("", 0)):
        proc = subprocess.run(["bash", "-c", 'WORK="$2" VERDICT="$3"; . "$1"', "x",
                               os.path.join(UPGRADE, "bot-lib.sh"), tmp_path, verdict],
                              text=True, capture_output=True, stdin=subprocess.DEVNULL)
        assert (proc.returncode, "not a plain file: %s" % verdict in proc.stdout) == (code, code == 1)
    for name in ("bot-pull-request.sh", "release-pull-request.sh"):
        with open(os.path.join(UPGRADE, name), encoding="utf-8") as fh:
            text = fh.read()
        assert text.index('\nVERDICT="$(realpath ') < text.index('/bot-lib.sh"\n'), name


def test_the_cluster_track_runs_every_monday_and_the_watch_before_it():
    # the planner leaves out the odd ISO weeks (cluster-due)
    days = {name: {row["cron"].split(maxsplit=2)[2] for row in yaml.safe_load(WORKFLOWS[name])[True]["schedule"]}
            for name in ("cluster-track.yaml", "release-watch.yaml")}
    assert days == {"cluster-track.yaml": {"* * 1"}, "release-watch.yaml": {"* * 0"}}


def test_a_second_run_of_the_cluster_track_waits_for_the_first():
    # it must not cut the merge in the middle. A dry run has a group of its own: in the
    # same one it would cancel a run of Monday that waits
    assert yaml.safe_load(WORKFLOWS["cluster-track.yaml"])["concurrency"] == {
        "group": "${{ %s && (inputs.take_now && 'cluster-track-take-now' || 'cluster-track') || "
                 "'cluster-track-dry-run' }}" % WRITES,
        "cancel-in-progress": False}


def test_a_dry_run_is_no_run_of_the_track():
    # it would hide that the track stopped: the facts leave it out, by its name
    assert yaml.safe_load(WORKFLOWS["cluster-track.yaml"])["run-name"] == (
        "${{ format('Cluster track{0}{1}{2}', inputs.take_now && ', a person asked for ' || '', "
        "inputs.take_now, !(%s) && ', dry run' || '') }}" % WRITES)
    for name in ("status-facts.sh", os.path.join("watch-facts", "last-runs.sh")):
        with open(os.path.join(UPGRADE, name), encoding="utf-8") as fh:
            assert 'select((.display_title // "") | endswith(", dry run") | not)' in fh.read()


def test_the_default_token_of_the_cluster_track_writes_only_the_issue():
    workflow = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])
    assert workflow["permissions"] == {"contents": "read"}
    writes = {(name, scope) for name, job in workflow["jobs"].items()
              for scope, access in (job.get("permissions") or {}).items() if access == "write"}
    assert writes == {("report", "issues")}


def texts_of_the_bot():
    texts = {"cluster-track.yaml": WORKFLOWS["cluster-track.yaml"]}
    for name in ("bot-pull-request.sh", "bot-merge.sh", "bot-owned-facts.sh", "bot-lib.sh",
                 "release-pull-request.sh", "cut-facts.sh", "cut-release.sh", "chart-facts.sh",
                 "image-facts.sh", "promote-facts.sh", "wait-for-checks.sh", "take-now-facts.sh",
                 os.path.join("watch-facts", "upstream.sh")):
        with open(os.path.join(UPGRADE, name), encoding="utf-8") as fh:
            texts[name] = fh.read()
    return texts


def test_the_cluster_track_publishes_nothing():
    # it reads the tags and the releases; the build of the tag publishes (build.yaml). Only
    # cut-release.sh makes a tag, and only through the API
    for name, text in texts_of_the_bot().items():
        assert not re.search(r"\bgit (-\S+ )*tag\b|push.*tags|--follow-tags|"
                             r"gh release (create|edit|upload|delete)", text), name
        assert name == "cut-release.sh" or not re.search(r"/git/(tags|refs)\b", text), name
        assert not re.search(r"(POST|PATCH|PUT|DELETE)\W+repos/\{owner\}/\{repo\}/releases", text), name


def test_a_merge_is_at_once_and_only_of_the_commit_that_was_judged():
    calls = [(name, " ".join(call.replace("\\\n", " ").split()))
             for name, text in texts_of_the_bot().items()
             for call in re.findall(r"^[^#\n]*?(gh pr merge(?:\\\n|[^\n])*)", text, re.M)]
    # what a person turned on for the lines before an update goes off
    writers = ("bot-pull-request.sh", "release-pull-request.sh")
    assert [each for each in calls if each[0] in writers] == [
        (name, 'gh pr merge "$NUMBER" --disable-auto; fi') for name in writers]
    [(name, call)] = [each for each in calls if each[0] not in writers]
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
