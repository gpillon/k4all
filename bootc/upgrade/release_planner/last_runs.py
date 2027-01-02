# SPDX-License-Identifier: GPL-3.0-or-later
"""When the tracks run, and whether one of them stopped running.

A workflow cannot report its own absence, so the watch checks the cluster
track and the cluster track checks the watch (k4all#230, story 18). The watch
checks the promotion (promotion.yaml) and the node track too. GitHub starts a run hours after its time and
leaves some out, so each of them has more than one time: a day counts when one run
of it left a verdict. Facts,
written by watch-facts/last-runs.sh: last-runs-<track>.json, {"since": when
the workflow file came to main, "runs": [{created_at, event, conclusion}]},
the completed runs on main. A dry run of a track is not in them.
"""

import datetime

from release_planner import TRACKS
from release_planner.facts import FactError

DAY = datetime.timedelta(days=1)
# Red when the last run is this many days ago. For the two tracks the next day on which
# they have to run counts too (red_from), and for the node track nothing else.
LIMITS = {"watch": 8, "cluster": 15, "node": 0, "promotion": 8}
# Any other conclusion (cancelled, timed_out, ...) left no verdict.
DONE = ("success", "failure")
# What starts the workflows. A fork's branch can be named main too, and a
# pull request from it can add a trigger to the workflow file.
EVENTS = {"watch": ("schedule", "workflow_dispatch"), "cluster": ("schedule", "workflow_dispatch"),
          "node": ("schedule", "workflow_dispatch"),
          # a dispatch is about one release, and most often a dry run
          "promotion": ("schedule",)}
# How a person makes up for a run that did not come.
START = {"watch": ", and start it by hand",
         "cluster": ", and start it by hand, with dry_run turned off",
         "node": ", and start it by hand, with dry_run turned off", "promotion": ""}
# The node track works in the first month of each quarter.
NODE_MONTHS = (1, 4, 7, 10)


def cluster_track_is_due(event, day):
    """Whether ``day`` is one of the cluster track. Its workflow starts every
    Monday, because cron has no "every second week"; it works in the even ISO
    weeks, and whenever somebody dispatches it. A run that GitHub starts on the
    Tuesday is in the same week."""
    return event != "schedule" or day.isocalendar()[1] % 2 == 0


def node_track_is_due(event, day):
    """Whether ``day`` is one of the node track: the first Monday of January, April,
    July and October starts the quarter's node patch, and the later Mondays of that month
    go on with what was in the way (node_track.py: a quarter gets one, and one more when a
    person asks for it). It works whenever somebody dispatches it."""
    return event != "schedule" or (day - DAY * day.weekday()).month in NODE_MONTHS


# The tracks that do not work on each day of their schedule.
DUE = {"cluster": cluster_track_is_due, "node": node_track_is_due}


def is_due(track, event, day):
    return track not in DUE or DUE[track](event, day)


def worked(track, facts, day):
    """Whether a run of ``track`` ended well already in the ISO week of ``day``, so
    that a later one of the clock has nothing to do. A red run or one that was stopped
    does not count. FactError."""
    _, runs = _runs(track, facts)
    return any(good and ran.isocalendar()[:2] == day.isocalendar()[:2] for ran, _, good in runs)


def _next_scheduled(track, day):
    """The first Monday after ``day`` on which ``track`` has to run. For the node track that
    is in another quarter: a run on one Monday of its month is enough."""
    monday = day + DAY * (7 - day.weekday())
    quarter = (day.year, (day.month - 1) // 3)
    while not DUE[track]("schedule", monday) or (
            track == "node" and (monday.year, (monday.month - 1) // 3) == quarter):
        monday += 7 * DAY
    return monday


def _day(text):
    """The UTC day of an ISO 8601 time."""
    time = datetime.datetime.fromisoformat(text)
    return time.astimezone(datetime.timezone.utc).date()


def red_from(track, last):
    """The first day on which a last run on ``last`` is too old. Three weeks
    lie between two even weeks when the odd week 53 ends the year: the
    cluster track is never late before the day after its next Monday, and the node track is
    late then."""
    limit = last + LIMITS[track] * DAY
    return max(limit, _next_scheduled(track, last) + DAY) if track in DUE else limit


def _runs(track, facts):
    """(the day on which ``track`` came to main, [(day, event, whether it was green)]
    of its runs that left a verdict). FactError."""
    doc = facts.json("last-runs-%s.json" % track)
    try:
        return _day(doc["since"]), [
            (_day(run["created_at"]), run["event"], run["conclusion"] == "success") for run in doc["runs"]
            if run["conclusion"] in DONE and run["event"] in EVENTS[track]]
    except (KeyError, TypeError, ValueError):
        raise FactError("the runs of the %s are not in the format of last-runs.sh"
                        % TRACKS[track]) from None


def check(track, facts):
    """(red reasons, lines) about the last run of ``track``. FactError."""
    since, runs = _runs(track, facts)
    days = [day for day, event, _ in runs
            if is_due(track, event, day)]
    # a workflow that is new on main gets the time of one run
    late = red_from(track, max(days + [since]))
    last = ("its last run is from %s" % max(days) if days
            else "it never ran, and is on main since %s" % since)
    if facts.today >= late:
        return ["The %s did not run for %d days or more: %s. Look at its scheduled runs%s"
                % (TRACKS[track], LIMITS[track] or (late - max(days + [since])).days, last,
                   START[track])], []
    return [], ["The %s: %s. With no other run it is red from %s" % (TRACKS[track], last, late)]
