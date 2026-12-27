# SPDX-License-Identifier: GPL-3.0-or-later
"""GitHub starts a run of the clock hours after its time, and leaves some out. So what runs
once a week or less has more than one time, and a later run does nothing that is done
already (docs/release-automation.md, "GitHub's clock")."""

import datetime
import json
import os
import re
import subprocess

import pytest
import yaml

from conftest import REPO
from planner import UPGRADE, run
from release_planner import last_runs, site, status_texts
from status_facts import Status, a_lab_run, a_run
from test_lab_workflow import WORKFLOWS
from test_release_planner_promote import (
    GRAPH, NOTHING, PROMOTE, STAY, Actions, World, before)

DAY = "2026-12-31"      # a Thursday


def crons(name):
    return [row["cron"].split() for row in yaml.safe_load(WORKFLOWS[name])[True]["schedule"]]


def times(name):
    """The times of a workflow on its day, as HH:MM."""
    return ["%02d:%02d" % (int(hour), int(minute)) for minute, hour, *_ in crons(name)]


TIMES = ["%sT%s:00Z" % (DAY, time) for time in times("promotion.yaml")]


# --- the promotion: its times -------------------------------------------------------------
def test_the_promotion_has_more_than_one_time_on_a_thursday_and_no_other_day():
    assert len(TIMES) >= 3 and len(set(TIMES)) == len(TIMES) and TIMES == sorted(TIMES)
    for minute, _, *days in crons("promotion.yaml"):
        assert days == ["*", "*", "4"]
        # off the full hour, when GitHub's queue is long
        assert int(minute) % 15


def test_its_first_time_leaves_a_late_run_the_whole_day():
    # A run that starts after midnight promotes nothing. GitHub can be late by most of a day, so
    # only a time at the start of the day helps on a bad one, and one in the afternoon is
    # on Friday as a rule.
    hours = [int(hour) for _, hour, *_ in crons("promotion.yaml")]
    assert hours[0] == 0 and hours[-1] <= 12
    # further apart than a run takes: they do not wait for each other
    assert all(later - earlier >= 3 for earlier, later in zip(hours, hours[1:]))


# --- the promotion: a later run on the same day ----------------------------------------------
@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


@pytest.fixture
def green(world):
    """v2.8.1 waits, and all its checks are green."""
    world.cluster("v2.8.1")
    return world


class Thursday:
    """The runs of promotion.yaml on one day, each on the GitHub that the one before left."""

    def __init__(self, world):
        self.world, self.issues, self.comments, self.did, self.runs = world, [], [], [], []

    def run(self, now, **api):
        github = before(self.world, issues=self.issues, **api)
        this = Actions(self.world, github=github, now=now)
        bodies = list(this.github.api["bodies"])
        for call in this.writes:
            what, body = " ".join(call[1:3]), bodies.pop(0) if "--body-file" in call else None
            if what == "release upload":
                name = os.path.basename(call[4])
                self.world.records.setdefault(call[3], {})[name] = (now, this.github.api["records"][-1])
            elif what == "release edit" and api.get("edit", "") is not None:
                self.world.latest(call[3])
            elif what == "issue create":
                self.issues = [{"number": 7, "title": call[call.index("--title") + 1], "body": body}]
            elif what == "issue edit":
                self.issues = [dict(self.issues[0], body=body)]
            elif what == "issue comment":
                self.comments.append(body)
            elif what == "issue close":
                self.issues = []
        self.did += this.did
        self.runs.append(this)
        return this

    @property
    def latest(self):
        (tag,) = [entry["tagName"] for entry in self.world.releases if entry["isLatest"]]
        return tag

    def take_back(self, tag="v2.8.1", old="v2.8.0", prerelease=True):
        """The steps 1 and 3 of docs/releasing.md, "Taking a release back"."""
        self.world.latest(old)
        next(entry for entry in self.world.releases if entry["tagName"] == tag)["isPrerelease"] = prerelease


def test_after_a_promotion_the_later_runs_of_the_day_do_nothing(green):
    day = Thursday(green)
    assert day.run(TIMES[0]).did == ["release upload", "release edit"] and day.latest == "v2.8.1"
    for time in TIMES[1:]:
        later = day.run(time)
        assert later.results == {"plan": "success", "promote": "skipped", "report": "success"}
        assert later.did == [] and "The Latest release is v2.8.1, and no candidate waits" in later.summary
    assert day.latest == "v2.8.1" and len(green.records["v2.8.1"]) == 1


def test_a_day_on_which_nothing_waits_writes_nothing(world):
    day = Thursday(world)
    for time in TIMES:
        assert day.run(time).results == {"plan": "success", "promote": "skipped", "report": "success"}
    assert day.did == []


@pytest.mark.parametrize("how, issue", [
    ("taken back", True), ("half taken back", True), ("taken back and blocked", False)])
def test_what_a_person_takes_back_in_the_morning_stays_back(green, how, issue):
    day = Thursday(green)
    day.run(TIMES[0])
    day.take_back(prerelease=how != "half taken back")
    if how == "taken back and blocked":
        green.block("v2.8.1")
    day.did.clear()
    # also when GitHub starts them all, and one more after midnight
    for time in TIMES[1:] + ["2027-01-01T03:00:00Z"]:
        assert day.run(time).results["promote"] == "skipped"
    assert day.latest == "v2.8.0" and len(green.records["v2.8.1"]) == 1
    # the first one says it, and the others say no more
    assert day.did == (["issue create"] + ["issue edit"] * (len(TIMES) - 1) if issue else [])
    assert day.comments == []


RED = {
    "a red check": lambda world: world.passed("v2.8.1", "vm-sync", result="failed"),
    "no lab yet": lambda world: world.lab.clear(),
    "a missing result": lambda world: world.results["v2.8.1"].pop("vm-sync"),
    "two candidates": lambda world: world.cluster("v2.8.2"),
    "stopped after its record": lambda world: world.promoted_before("v2.8.1", day=DAY),
}


@pytest.mark.parametrize("why", RED)
def test_red_runs_on_one_day_are_one_issue_with_no_comment(green, why):
    RED[why](green)
    day = Thursday(green)
    for time in TIMES:
        assert day.run(time).results == {"plan": "failure", "promote": "skipped", "report": "success"}
    assert day.did == ["issue create"] + ["issue edit"] * (len(TIMES) - 1)
    assert day.comments == [] and len(day.issues) == 1 and day.latest == "v2.8.0"


def test_a_promotion_that_broke_is_not_tried_again_by_the_clock(green):
    # it left its record, and GitHub refused the change
    day = Thursday(green)
    assert day.run(TIMES[0], edit=None).results["promote"] == "failure"
    for time in TIMES[1:]:
        assert day.run(time).results["promote"] == "skipped"
    assert day.did.count("release edit") == 1 and day.latest == "v2.8.0" and len(day.issues) == 1
    # what a person has to do is another text now, and that is told once
    assert len(day.comments) == 1


def red_in_its_last_look(world, graph):
    """v2.8.1 became Latest, and nodes download ``graph``."""
    day = Thursday(world)
    first = day.run(TIMES[0], graph=graph)
    assert first.results["promote"] == "failure" and day.latest == "v2.8.1"
    assert day.did == ["release upload", "release edit", "issue create"]
    world.downloaded = graph
    day.did.clear()
    return day


@pytest.mark.parametrize("graph", ["old", "another graph"])
def test_the_issue_stays_while_nodes_download_a_graph_that_is_not_the_one_of_latest(green, graph):
    day = red_in_its_last_look(green, green.graphs["v2.8.0"] if graph == "old" else graph)
    for time in TIMES[1:]:
        assert day.run(time).results == {"plan": "failure", "promote": "skipped", "report": "success"}
    # one comment, as this run cannot say what the last look said
    assert day.did == ["issue edit", "issue comment"] + ["issue edit"] * (len(TIMES) - 2)
    assert "nodes do not download the upgrade graph of the Latest release v2.8.1" in day.comments[0]
    assert day.latest == "v2.8.1" and len(green.records["v2.8.1"]) == 1
    # and it closes when they get the right one
    green.downloaded = None
    assert day.run("2027-01-07T01:00:00Z").results["plan"] == "success"
    assert day.issues == [] and "Green again" in day.comments[-1]


def test_a_run_that_cannot_see_the_graph_leaves_the_issue_as_it_is(green):
    day = red_in_its_last_look(green, "another graph")
    left = [dict(issue) for issue in day.issues]
    green.downloaded = ""
    for time in TIMES[1:]:
        later = day.run(time)
        assert later.results == {"plan": "success", "promote": "skipped", "report": "success"}
        assert "nobody could see which upgrade graph nodes download" in later.summary
    assert day.did == [] and day.comments == [] and day.issues == left
    green.downloaded = None
    day.run("2027-01-07T01:00:00Z")
    assert day.did == ["issue comment", "issue close"]


def test_a_run_that_cannot_see_the_graph_opens_no_issue(green):
    day = Thursday(green)
    day.run(TIMES[0])
    day.did.clear()
    green.downloaded = ""
    for time in TIMES[1:]:
        assert day.run(time).results["plan"] == "success"
    assert day.did == [] and day.issues == []


def test_a_graph_that_somebody_took_from_the_latest_release_is_one_issue(green):
    day = Thursday(green)
    day.run(TIMES[0])
    day.did.clear()
    del green.assets["v2.8.1"][GRAPH]
    green.downloaded = ""
    for time in TIMES[1:]:
        assert day.run(time).results["plan"] == "failure"
    assert day.did == ["issue create"] + ["issue edit"] * (len(TIMES) - 2) and day.comments == []
    assert "the Latest release v2.8.1 has no upgrade-graph.json" in day.issues[0]["body"]


def test_what_turns_green_during_the_day_is_promoted_on_that_day(green):
    left = green.lab.pop("v2.8.1")
    day = Thursday(green)
    assert day.run(TIMES[0]).results["plan"] == "failure" and len(day.issues) == 1
    green.lab["v2.8.1"] = left
    assert day.run(TIMES[1]).results["promote"] == "success"
    assert day.latest == "v2.8.1" and day.issues == [] and "Green again" in day.comments[-1]


def test_a_release_that_gets_a_day_old_during_the_day_is_promoted_on_that_day(green):
    green.releases[0]["publishedAt"] = "2026-12-30T10:00:00Z"
    day = Thursday(green)
    assert day.run(DAY + "T09:59:59Z").results["promote"] == "skipped" and day.did == []
    assert day.run(DAY + "T10:00:01Z").results["promote"] == "success"


def test_a_run_that_starts_after_midnight_promotes_nothing(green):
    day = Thursday(green)
    night = day.run("2027-01-01T00:00:01Z")
    assert night.results == {"plan": "failure", "promote": "skipped", "report": "success"}
    assert day.did == ["issue create"] and "not on a Thursday" in day.issues[0]["body"]
    # and when one before midnight did the work, it has nothing to say
    done = Thursday(green)
    done.run(TIMES[-1])
    done.did.clear()
    assert done.run("2027-01-01T00:00:01Z").results["plan"] == "success" and done.did == []


def test_the_decision_is_the_same_at_each_time_of_the_day(green):
    for change, code in ((lambda: None, PROMOTE), (lambda: green.lab.clear(), STAY),
                         (lambda: green.block("v2.8.1"), NOTHING)):
        change()
        said = [green.ask(now=time) for time in TIMES + [DAY + "T23:59:59Z"]]
        assert [each[0] for each in said] == [code] * len(said)
        assert all(each == said[0] for each in said)


def test_what_waits_for_a_lab_is_not_told_to_wait_a_week(green):
    # another run of the same day takes it, when the lab has ended
    green.lab.clear()
    [reason] = green.ask(now=TIMES[0])[1]["red"]
    assert "next Thursday" not in reason
    assert "the first run of the promotion on a Thursday that finds all green takes v2.8.1. Sooner: " in reason


# --- the cluster track: once in its week -------------------------------------------------------
def ran(day, conclusion="success", event="schedule", time="13:00:00Z"):
    return {"created_at": "%sT%s" % (day, time), "event": event, "conclusion": conclusion}


def due(tmp_path, today, *runs, event="schedule", text=None):
    """(what cluster-due prints, what it says besides)"""
    if runs or text is not None:
        (tmp_path / "last-runs-cluster.json").write_text(
            text if text is not None else json.dumps({"since": "2026-12-01T00:00:00Z", "runs": list(runs)}))
    proc = run("cluster-due", "--event", event, "--today", today, "--facts", tmp_path)
    assert proc.returncode == 0 and "Traceback" not in proc.stderr
    return proc.stdout.strip(), proc.stderr


def test_the_track_has_more_than_one_time_on_its_monday():
    rows = crons("cluster-track.yaml")
    assert len(rows) >= 2 and all(row[2:] == ["*", "*", "1"] for row in rows)
    hours = [int(hour) for _, hour, *_ in rows]
    # an outage of GitHub that lasts some hours does not take them all, and a late last
    # one is on Tuesday, which is the same week
    assert hours == sorted(hours) and hours[-1] - hours[0] >= 6


@pytest.mark.parametrize("today", ["2026-12-21", "2026-12-22", "2026-12-27"])
@pytest.mark.parametrize("runs, works", [
    ([], "true"),
    # its work of this week is done
    ([ran("2026-12-21")], "false"),
    ([ran("2026-12-21", event="workflow_dispatch")], "false"),
    ([ran("2026-12-21", "failure"), ran("2026-12-21", time="18:00:00Z")], "false"),
    # a red one is tried again, and so is one that was stopped
    ([ran("2026-12-21", "failure")], "true"), ([ran("2026-12-21", "cancelled")], "true"),
    ([ran("2026-12-21", None)], "true"),
    # another week, also the one of a year before
    ([ran("2026-12-20", event="workflow_dispatch")], "true"), ([ran("2026-12-07")], "true"),
    ([ran("2025-12-22")], "true"),
    # a fork can add a trigger to its copy
    ([ran("2026-12-21", event="pull_request")], "true"), ([ran("2026-12-21", event="push")], "true"),
])
def test_a_later_run_of_the_week_works_only_when_none_ended_well(tmp_path, today, runs, works):
    runs = [each for each in runs if each["created_at"][:10] <= today]
    assert due(tmp_path, today, *runs)[0] == works


def test_a_person_starts_it_as_often_as_they_like(tmp_path):
    assert due(tmp_path, "2026-12-21", ran("2026-12-21"), event="workflow_dispatch")[0] == "true"


def test_no_later_run_works_in_an_odd_week(tmp_path):
    assert due(tmp_path, "2026-12-28")[0] == "false"
    assert due(tmp_path, "2026-12-29", ran("2026-12-28", "failure"))[0] == "false"


@pytest.mark.parametrize("text", [None, "", "<html>", "[]", "{}", '{"runs": [{}]}', '{"runs": 7}',
                                  '{"runs": [{"created_at": "x", "event": "schedule", "conclusion": "success"}]}'])
def test_when_nobody_knows_what_ran_it_works(tmp_path, text):
    # twice is harmless, and not at all is not
    said, warned = due(tmp_path, "2026-12-21", text=text)
    assert said == "true" and "could not see whether it ran in this week" in warned


def test_the_track_looks_at_its_runs_before_it_starts_to_work(tmp_path):
    """The step of the workflow, with the script that fetches the runs."""
    job = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])["jobs"]["bump"]
    assert job["permissions"]["actions"] == "read"
    [step] = [step for step in job["steps"] if step.get("id") == "due"]
    assert "if" not in step
    (tmp_path / "bootc").symlink_to(os.path.join(REPO, "bootc"))
    commands = tmp_path / "bin"
    commands.mkdir()
    for name, text in (
            ("date", 'echo 2026-12-21'), ("git", 'echo 2026-12-01T00:00:00Z'),
            ("gh", """printf 'HTTP/2.0 200 OK\\r\\n\\r\\n%s' "$RUNS" """)):
        (commands / name).write_text("#!/bin/bash\n%s\n" % text)
        (commands / name).chmod(0o755)

    def said(event, *rows):
        for name in ("env", "output", "summary"):
            (tmp_path / name).write_text("")
        proc = subprocess.run(
            ["bash", "--noprofile", "--norc", "-e", "-o", "pipefail", "-c", step["run"]], cwd=tmp_path,
            capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60, env=dict(
                os.environ, PATH="%s:%s" % (commands, os.environ["PATH"]), GITHUB_EVENT_NAME=event,
                GITHUB_ENV=str(tmp_path / "env"), GITHUB_OUTPUT=str(tmp_path / "output"),
                GITHUB_STEP_SUMMARY=str(tmp_path / "summary"), HOME=str(tmp_path), GH_TOKEN="t",
                RUNNER_TEMP=str(tmp_path), RUNS=json.dumps({"workflow_runs": rows})))
        assert proc.returncode == 0, proc.stderr
        assert (tmp_path / "env").read_text() == "TODAY=2026-12-21\n"
        return (tmp_path / "output").read_text().strip(), (tmp_path / "summary").read_text()

    done = dict(ran("2026-12-21"), display_title="Cluster track")
    assert said("schedule") == ("due=true", "")
    assert said("schedule", dict(done, display_title="Cluster track, dry run")) == ("due=true", "")
    skipped, why = said("schedule", done)
    assert skipped == "due=false" and "nothing to do" in why
    assert said("workflow_dispatch", done) == ("due=true", "")
    # the facts of the watch, for the next steps
    assert (tmp_path / "facts" / "last-runs-watch.json").exists()


def test_a_run_that_had_nothing_to_do_leaves_the_issue_alone():
    jobs = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])["jobs"]
    assert "needs.bump.outputs.due != 'false'" in jobs["report"]["if"]


# --- the watch ------------------------------------------------------------------------------------
def test_the_watch_has_two_times_on_its_sunday():
    rows = crons("release-watch.yaml")
    assert len(rows) >= 2 and all(row[2:] == ["*", "*", "0"] for row in rows)
    hours = [int(hour) for _, hour, *_ in rows]
    assert hours == sorted(hours) and hours[-1] - hours[0] >= 6


def test_no_long_test_runs_twice():
    # it takes machines for half an hour, and a week without it costs little
    assert len(crons("vm-test-weekly.yaml")) == 1


def look(tmp_path, track, today, *runs):
    """The red reasons of the look at the last runs of ``track``."""
    class Facts:
        def json(self, name):
            assert name == "last-runs-%s.json" % track
            return {"since": "2026-06-01T10:00:00+02:00", "runs": list(runs)}
    facts = Facts()
    facts.today = datetime.date.fromisoformat(today)
    return last_runs.check(track, facts)[0]


def test_one_run_of_a_day_with_more_than_one_time_is_enough(tmp_path):
    before_that = [ran("2026-12-24", time=time) for time in ("07:00:00Z", "11:00:00Z")]
    assert look(tmp_path, "promotion", "2027-01-03", *before_that)
    for conclusion in ("success", "failure"):
        assert look(tmp_path, "promotion", "2027-01-03", ran("2026-12-31", conclusion), *before_that) == []
    # GitHub cancels one that waits when the next one comes: that is no run, and hides none
    cancelled = [ran("2026-12-31", "cancelled", time=time) for time in ("08:00:00Z", "12:00:00Z")]
    assert look(tmp_path, "promotion", "2027-01-03", *cancelled, *before_that)
    assert look(tmp_path, "promotion", "2027-01-03", *cancelled, ran("2026-12-31"), *before_that) == []


def test_a_promotion_that_came_after_midnight_ran(tmp_path):
    # it promotes nothing, and says so by itself: it is red when a release waited for it
    assert look(tmp_path, "promotion", "2027-01-03", ran("2027-01-01", "failure")) == []
    # and the next Thursday is not hidden by it
    assert look(tmp_path, "promotion", "2027-01-10", ran("2027-01-01", "failure"))


def test_a_later_run_of_the_track_with_nothing_to_do_counts_with_the_one_that_worked(tmp_path):
    runs = [ran("2026-12-21"), ran("2026-12-22", time="00:20:00Z")]
    assert look(tmp_path, "cluster", "2027-01-11", *runs) == []
    assert look(tmp_path, "cluster", "2027-01-12", *runs)


# --- who knows the times ------------------------------------------------------------------------------
def test_the_page_asks_what_the_last_run_of_thursday_would_do():
    with open(os.path.join(UPGRADE, "status-facts.sh"), encoding="utf-8") as fh:
        [time] = re.findall(r"date -u -d 'thursday (\d\d:\d\d)'", fh.read())
    assert time == times("promotion.yaml")[-1]


def test_the_lab_makes_its_disks_after_the_first_promotion_of_the_day():
    # and every day, so one that comes later is found on the next morning
    with open(os.path.join(REPO, "bootc/tests/lab/runner/kubevirt/golden-refresh.yaml"), encoding="utf-8") as fh:
        [cron] = [doc["spec"] for doc in yaml.safe_load_all(fh) if doc["kind"] == "CronJob"]
    minute, hour, *days = cron["schedule"].split()
    assert days == ["*", "*", "*"] and "%02d:%02d" % (int(hour), int(minute)) > times("promotion.yaml")[1]


def test_no_workflow_says_that_only_the_full_hour_is_late():
    for name, text in WORKFLOWS.items():
        said = " ".join(line.strip().lstrip("#").strip() for line in text.splitlines())
        assert "when GitHub starts scheduled runs late" not in said, name


# --- the status page: a time that is over, and whose run is still to come --------------------------
EN = status_texts.EN


@pytest.fixture
def page(tmp_path):
    """Everything is well, and the promotion has its times. 2026-12-31 is a Thursday."""
    made = Status(tmp_path)
    made.promotes_on_thursday()
    made.crons.update({"promotion": ["37 0 * * 4", "37 4 * * 4", "37 8 * * 4", "37 12 * * 4"],
                       "cluster-track": ["17 6 * * 1", "17 12 * * 1", "17 18 * * 1"],
                       "release-watch": ["43 5 * * 0", "43 17 * * 0"]})
    return made


def following(page, key, now, *runs):
    page.now = now
    if runs:
        page.runs[key] = list(runs)
    return page.make().machine(key)["next"]


@pytest.mark.parametrize("now, last, day", [
    ("2026-12-30T12:00:00Z", "2026-12-24", "2026-12-31"),
    # GitHub did not start one yet
    ("2026-12-31T06:00:00Z", "2026-12-24", "2026-12-31"), ("2026-12-31T23:59:00Z", "2026-12-24", "2026-12-31"),
    # there is one more time after it
    ("2026-12-31T08:00:00Z", "2026-12-31T07:10:00Z", "2026-12-31"),
    ("2026-12-31T14:00:00Z", "2026-12-31T13:10:00Z", "2027-01-07"),
    # what starts now promotes nothing
    ("2027-01-01T00:00:00Z", "2026-12-24", "2027-01-07"), ("2027-01-01T03:00:00Z", "2026-12-24", "2027-01-07")])
def test_the_next_promotion_is_today_until_its_run_came(page, now, last, day):
    assert following(page, "promotion", now, a_run(last)) == day


def test_a_run_by_hand_or_one_that_goes_on(page):
    # by hand is not by the clock; and one that began is no next one
    assert following(page, "promotion", "2026-12-31T14:00:00Z", a_run("2026-12-24"),
                     a_run("2026-12-31T13:10:00Z", event="workflow_dispatch")) == "2026-12-31"
    assert following(page, "promotion", "2026-12-31T14:00:00Z", a_run("2026-12-31T13:59:00Z", None),
                     a_run("2026-12-24")) == "2027-01-07"


@pytest.mark.parametrize("now, last, day", [
    # its time was 05:23: the run of today is still to come
    ("2026-12-29T09:00:00Z", "2026-12-28T11:00:00Z", "2026-12-29"),
    ("2026-12-29T12:00:00Z", "2026-12-29T11:00:00Z", "2026-12-30"),
    # so late that it is on the next day, and one that never came
    ("2026-12-30T04:00:00Z", "2026-12-28T11:00:00Z", "2026-12-30"),
    ("2026-12-30T06:00:00Z", "2026-12-28T11:00:00Z", "2026-12-30")])
def test_the_next_run_of_a_job_that_runs_each_day(page, now, last, day):
    page.crons["update-answers"] = "23 5 * * *"
    assert following(page, "update-answers", now, a_run(last)) == day


def test_a_workflow_that_came_after_its_time_waits_for_the_next_one(page):
    page.since["promotion"], page.runs["promotion"] = "2026-12-31T13:00:00Z", []
    assert following(page, "promotion", "2026-12-31T14:00:00Z") == "2027-01-07"


def test_without_its_runs_only_the_clock_counts(page):
    page.missing.append("runs-promotion")
    assert following(page, "promotion", "2026-12-31T06:00:00Z") == "2026-12-31"
    assert following(page, "promotion", "2026-12-31T14:00:00Z") == "2027-01-07"


@pytest.mark.parametrize("now, runs, day", [
    ("2026-12-21T09:00:00Z", [], "2026-12-21"),
    # the later times of a day on which the work is done do nothing
    ("2026-12-21T14:00:00Z", [a_run("2026-12-21T13:00:00Z")], "2027-01-11"),
    ("2026-12-21T14:00:00Z", [a_run("2026-12-21T13:00:00Z", event="workflow_dispatch")], "2027-01-11"),
    ("2026-12-21T14:00:00Z", [a_run("2026-12-21T13:00:00Z", "failure")], "2026-12-21"),
    ("2026-12-22T02:00:00Z", [a_run("2026-12-21T13:00:00Z", "failure")], "2026-12-22")])
def test_the_next_run_of_the_cluster_track_that_works(page, now, runs, day):
    assert following(page, "cluster", now, *runs, a_run("2026-12-07")) == day


def promise(page, published, now, decision="promote"):
    """(the kind of the item of a green candidate, the day that it says)"""
    page.a_published_patch(published)
    page.runs["lab"].insert(0, a_lab_run("2026-12-30T21:00:00Z"))
    page.thursday_will(decision)
    page.now = now
    page.make()
    [item] = [each for each in page.state["items"] if each["id"] == "candidate:v2.8.1"]
    return item["kind"], item["data"].get("later") or item["data"].get("next")


@pytest.mark.parametrize("published, now, decision, said", [
    ("2026-12-29T10:00:00Z", "2026-12-30T22:00:00Z", "promote", ("candidate-runs", "2026-12-31")),
    # not a day old at the first time of Thursday, and at a later one it is
    ("2026-12-30T10:00:00Z", "2026-12-30T22:00:00Z", "promote", ("candidate-runs", "2026-12-31")),
    ("2026-12-30T20:00:00Z", "2026-12-30T22:00:00Z", "nothing", ("candidate-early", "2027-01-07")),
    # the runs of today are late, and may take only what is a day old at one of their times
    ("2026-12-29T10:00:00Z", "2026-12-31T14:00:00Z", "promote", ("candidate-runs", "2026-12-31")),
    ("2026-12-30T20:00:00Z", "2026-12-31T14:00:00Z", "promote", ("candidate-runs", "2027-01-07"))])
def test_the_day_that_the_page_promises(page, published, now, decision, said):
    assert promise(page, published, now, decision) == said


def test_the_page_says_that_a_day_has_no_hour(page):
    promise(page, "2026-12-29T10:00:00Z", "2026-12-30T22:00:00Z")
    assert EN["dayNote"] in page.files["index.html"]
    assert EN["clockNote"] in page.files["automation.html"]
    for text in (EN["dayNote"], EN["clockNote"], EN["madeNote"], EN["oldText"]):
        assert not re.search(r"\b(you|your|we|our|maintainer)\b", text, re.I)
    # it is made after the runs of all jobs, and its own times are the least of it
    assert "12 hours" not in page.html and "several times a day" in EN["madeNote"]
    # its build goes on: no day is promised
    page.releases = [each for each in page.releases if each["tagName"] != "v2.8.1"]
    page.builds["v2.8.1"] = page.a_build(None, vm=None, started="2026-12-30T21:00:00Z")
    page.make()
    assert "v2.8.1: tests running" in page.files["index.html"]
    assert EN["dayNote"] not in page.files["index.html"]


@pytest.mark.parametrize("key", ["ready-updates", "update-answers"])
@pytest.mark.parametrize("now, last, late", [
    # one run was left out, and the one of today is hours late: that is no fault
    ("2026-12-30T09:00:00Z", "2026-12-28T11:00:00Z", False),
    ("2026-12-31T09:00:00Z", "2026-12-28T11:00:00Z", True)])
def test_a_job_of_each_day_is_overdue_after_two_that_did_not_come(page, key, now, last, late):
    page.crons[key], page.runs[key], page.now = "23 5 * * *", [a_run(last)], now
    page.make()
    assert (page.machine(key)["result"] == "late") is late


def test_the_page_is_old_when_a_whole_day_brought_no_new_one():
    assert 24 < site.OLD_AFTER_HOURS < 48
