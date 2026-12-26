# SPDX-License-Identifier: GPL-3.0-or-later
"""When the tracks run, and whether one of them stopped running.

A workflow cannot report its own absence, so the watch checks the cluster
track and the cluster track checks the watch (k4all#230, story 18). The watch
checks the promotion (promotion.yaml) too. Facts,
written by watch-facts/last-runs.sh: last-runs-<track>.json, {"since": when
the workflow file came to main, "runs": [{created_at, event, conclusion}]},
the completed runs on main. A dry run of the cluster track is not in them.
"""

import datetime

from release_planner import TRACKS
from release_planner.facts import FactError

DAY = datetime.timedelta(days=1)
# Red when the last run is this many days ago.
LIMITS = {"watch": 8, "cluster": 15, "promotion": 8}
# Any other conclusion (cancelled, timed_out, ...) left no verdict.
DONE = ("success", "failure")
# What starts the workflows. A fork's branch can be named main too, and a
# pull request from it can add a trigger to the workflow file.
EVENTS = {"watch": ("schedule", "workflow_dispatch"), "cluster": ("schedule", "workflow_dispatch"),
          # a dispatch is about one release, and most often a dry run
          "promotion": ("schedule",)}
# How a person makes up for a run that did not come.
START = {"watch": ", and start it by hand",
         "cluster": ", and start it by hand, with dry_run turned off", "promotion": ""}


def cluster_track_is_due(event, day):
    """Whether the cluster track works on ``day``. Its workflow starts every
    Monday, because cron has no "every second week"; it works in the even ISO
    weeks, and whenever somebody dispatches it."""
    return event != "schedule" or day.isocalendar()[1] % 2 == 0


def _next_scheduled(day):
    """The first Monday after ``day`` on which the cluster track is due."""
    monday = day + DAY * (7 - day.weekday())
    while not cluster_track_is_due("schedule", monday):
        monday += 7 * DAY
    return monday


def _day(text):
    """The UTC day of an ISO 8601 time."""
    time = datetime.datetime.fromisoformat(text)
    return time.astimezone(datetime.timezone.utc).date()


def red_from(track, last):
    """The first day on which a last run on ``last`` is too old. Three weeks
    lie between two even weeks when the odd week 53 ends the year: the
    cluster track is never late before the day after its next Monday."""
    limit = last + LIMITS[track] * DAY
    return max(limit, _next_scheduled(last) + DAY) if track == "cluster" else limit


def check(track, facts):
    """(red reasons, lines) about the last run of ``track``. FactError."""
    doc = facts.json("last-runs-%s.json" % track)
    try:
        since = _day(doc["since"])
        runs = [(_day(run["created_at"]), run["event"]) for run in doc["runs"]
                if run["conclusion"] in DONE and run["event"] in EVENTS[track]]
    except (KeyError, TypeError, ValueError):
        raise FactError("the runs of the %s are not in the format of last-runs.sh"
                        % TRACKS[track]) from None
    days = [day for day, event in runs
            if track != "cluster" or cluster_track_is_due(event, day)]
    # a workflow that is new on main gets the time of one run
    late = red_from(track, max(days + [since]))
    last = ("its last run is from %s" % max(days) if days
            else "it never ran, and is on main since %s" % since)
    if facts.today >= late:
        return ["The %s did not run for %d days or more: %s. Look at its scheduled runs%s"
                % (TRACKS[track], LIMITS[track], last, START[track])], []
    return [], ["The %s: %s. With no other run it is red from %s" % (TRACKS[track], last, late)]
