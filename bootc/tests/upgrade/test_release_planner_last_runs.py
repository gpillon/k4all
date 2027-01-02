"""The watch and the cluster track check each other's last run, and the watch
checks the promotion's (release_planner/last_runs.py)."""

import json

import pytest

from planner import run

DAY = "T06:00:00Z"


def ran(*days, event="schedule", conclusion="success"):
    return [{"created_at": day + DAY, "event": event, "conclusion": conclusion} for day in days]


def red(tmp_path, checker, today, runs, since="2026-06-01T10:00:00+02:00", other=None):
    """The red reasons of ``checker`` about the last run of ``other``."""
    other = other or {"watch": "cluster", "cluster": "watch"}[checker]
    for track in ("cluster", "node", "promotion"):      # the ones that this test is not about
        if checker == "watch" and track != other:
            (tmp_path / ("last-runs-%s.json" % track)).write_text(
                json.dumps({"since": today + DAY, "runs": []}))
    text = runs if isinstance(runs, str) else json.dumps({"since": since, "runs": runs})
    if text:
        (tmp_path / ("last-runs-%s.json" % other)).write_text(text)
    (tmp_path / "upstream.json").write_text('{"sources": {}}')
    (tmp_path / "take-now.json").write_text("[]")
    verdict = tmp_path / "verdict.json"
    if checker == "watch":
        run("watch", "--today", today, "--facts", tmp_path, "--verdict", verdict)
    else:
        run("cluster-bump", "decide", "--today", today, "--facts", tmp_path, "--output", tmp_path,
            "--run-url", "https://example.org", "--verdict", verdict)
    return [reason for reason in json.loads(verdict.read_text())["red"]
            if "did not run" in reason or "last run" in reason or "last-runs" in reason]


# --- the cluster track checks the watch: 8 days -----------------------------------
def test_a_watch_that_ran_on_sunday_is_fine_on_monday(tmp_path):
    assert red(tmp_path, "cluster", "2026-12-21", ran("2026-12-13", "2026-12-20")) == []


def test_a_watch_that_missed_its_sunday_is_red_on_monday(tmp_path):
    [reason] = red(tmp_path, "cluster", "2026-12-21", ran("2026-12-06", "2026-12-13"))
    assert "The watch did not run" in reason and "8 days" in reason and "2026-12-13" in reason


def test_seven_days_are_not_eight(tmp_path):
    assert red(tmp_path, "cluster", "2026-12-20", ran("2026-12-13")) == []


# --- the watch checks the cluster track: 15 days ------------------------------------
def test_a_cluster_track_that_missed_its_monday_is_red_on_the_next_sunday(tmp_path):
    runs = ran("2026-11-23", "2026-12-07")
    assert red(tmp_path, "watch", "2026-12-20", runs) == []
    assert red(tmp_path, "watch", "2026-12-21", runs) == []
    [reason] = red(tmp_path, "watch", "2026-12-27", runs)
    assert "cluster track" in reason and "15 days" in reason and "2026-12-07" in reason
    assert reason.endswith("start it by hand, with dry_run turned off")


def test_a_monday_on_which_the_track_does_nothing_is_no_run(tmp_path):
    # 2026-12-14 is in week 51: the workflow started and stopped at once
    assert red(tmp_path, "watch", "2026-12-27", ran("2026-12-07", "2026-12-14"))
    dispatched = ran("2026-12-07") + ran("2026-12-14", event="workflow_dispatch")
    assert red(tmp_path, "watch", "2026-12-27", dispatched) == []


def test_three_weeks_around_an_odd_week_53_are_not_red(tmp_path):
    # after 2026-12-21 the next even week starts on 2027-01-11
    assert red(tmp_path, "watch", "2027-01-10", ran("2026-12-21")) == []
    assert red(tmp_path, "watch", "2027-01-17", ran("2026-12-21"))
    assert red(tmp_path, "watch", "2027-01-17", ran("2026-12-21", "2027-01-11")) == []


# --- the watch checks the promotion: 8 days --------------------------------------------
def promotion(tmp_path, today, runs, **fields):
    return red(tmp_path, "watch", today, runs, other="promotion", **fields)


def test_a_promotion_that_missed_its_thursday_is_red_on_sunday(tmp_path):
    assert promotion(tmp_path, "2027-01-10", ran("2026-12-31", "2027-01-07")) == []
    [reason] = promotion(tmp_path, "2027-01-10", ran("2026-12-24", "2026-12-31"))
    assert "The promotion did not run" in reason and "2026-12-31" in reason


@pytest.mark.parametrize("merged, first", [
    ("2026-12-30", "2026-12-31"), ("2026-12-31", "2027-01-07"), ("2027-01-01", "2027-01-07"),
    ("2027-01-03", "2027-01-07"), ("2027-01-06", "2027-01-07")])
def test_the_promotion_is_not_red_before_its_first_thursday(tmp_path, merged, first):
    # merged after 07:37 UTC on a Thursday, it waits a whole week
    since = merged + "T09:00:00Z"
    for sunday in ("2027-01-03", "2027-01-10"):
        if sunday >= merged:
            runs = ran(*(day for day in {first, "2027-01-07"} if day < sunday))
            assert promotion(tmp_path, sunday, runs, since=since) == []
    [reason] = promotion(tmp_path, "2027-01-17", [], since=since)
    assert "never ran" in reason


def test_only_the_schedule_is_a_run_of_the_promotion(tmp_path):
    # a dispatch is about one release, and most often a dry run
    runs = ran("2026-12-31") + ran("2027-01-08", event="workflow_dispatch")
    [reason] = promotion(tmp_path, "2027-01-10", runs)
    assert "2026-12-31" in reason and "by hand" not in reason


def test_a_red_promotion_ran(tmp_path):
    # each Thursday that a candidate waits for something is red
    assert promotion(tmp_path, "2027-01-10", ran("2027-01-07", conclusion="failure")) == []


# --- both --------------------------------------------------------------------------
@pytest.mark.parametrize("checker, today", [("cluster", "2026-12-21"), ("watch", "2026-12-27")])
def test_a_red_run_is_a_run_and_a_cancelled_one_is_not(tmp_path, checker, today):
    last = "2026-12-20" if checker == "cluster" else "2026-12-21"
    assert red(tmp_path, checker, today, ran(last, conclusion="failure")) == []
    for conclusion in ("cancelled", "timed_out", "startup_failure", None):
        assert red(tmp_path, checker, today, ran(last, conclusion=conclusion))


@pytest.mark.parametrize("checker, today, last, fork", [
    ("cluster", "2026-12-21", "2026-12-13", "2026-12-20"),
    ("watch", "2026-12-27", "2026-12-07", "2026-12-22")])
@pytest.mark.parametrize("event", ["pull_request", "pull_request_target", "push"])
def test_a_run_that_nobody_scheduled_or_dispatched_is_no_run(
        tmp_path, checker, today, last, fork, event):
    # a fork's branch can be named main, and its workflow can add a trigger
    [reason] = red(tmp_path, checker, today, ran(last) + ran(fork, event=event))
    assert last in reason


@pytest.mark.parametrize("checker", ["watch", "cluster"])
def test_a_workflow_that_is_new_on_main_has_the_time_of_one_run(tmp_path, checker):
    new = "2026-12-22T23:30:00-05:00"       # the 23rd, in UTC
    assert red(tmp_path, checker, "2026-12-27", [], since=new) == []
    [reason] = red(tmp_path, checker, "2027-01-17", [], since=new)
    assert "never ran" in reason and "2026-12-23" in reason


@pytest.mark.parametrize("checker", ["watch", "cluster"])
@pytest.mark.parametrize("text", ["", "<html>", "[]", '{"runs": []}',
                                  '{"since": "x", "runs": []}',
                                  '{"since": "2026-06-01T10:00:00Z", "runs": [{}]}'])
def test_runs_that_cannot_be_read_are_red_never_fine(tmp_path, checker, text):
    [reason] = red(tmp_path, checker, "2026-12-21", text)
    assert "could not check" in reason
