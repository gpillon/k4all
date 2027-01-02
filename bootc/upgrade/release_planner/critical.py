# SPDX-License-Identifier: GPL-3.0-or-later
"""When a critical security advisory starts the node track (k4all#264).

The watch finds the advisories: what makes it red, and is of the system image
(watch_checks/advisories.py). An advisory starts the track one time. What remembers it is the run
of node-track.yaml itself: its name has the identifiers, so a start that failed left nothing, and
two looks see the same. Who cancels or deletes that run takes it back.

An advisory waits, and the next watch looks again, while a node patch would not bring the repair, or
while the track cannot take another one. Of what others wrote only an identifier comes out of here.
"""

import collections
import re

from release_planner import code, in_flight
from release_planner.facts import FactError

IDENTIFIER = re.compile(r"CVE-\d{4}-\d{4,19}|GHSA(?:-[0-9a-z]{4}){3}|FEDORA-\d{4}-[0-9a-f]{6,16}")
# As `run-name` of node-track.yaml has them.
RUN_NAME, DRY_RUN = "Node track for ", ", dry run"
LIMIT = 10      # of the advisories in the name of one run. The next watch starts what is left
# How a run ended that did not do its work, and that nobody has to repair.
NOT_STARTED = ("cancelled", "startup_failure", "stale", "skipped")

# action: start or none. advisories: the identifiers that go with it. lines: what the run says.
Decision = collections.namedtuple("Decision", "action advisories lines")


def identifiers(found):
    """``found``, a list of identifiers as somebody gave them. FactError."""
    if not isinstance(found, list) or not all(
            isinstance(each, str) and IDENTIFIER.fullmatch(each) for each in found):
        raise FactError("the input `advisories` is no list of advisories, as `CVE-2026-1234, CVE-2026-5678`")
    return found


def written(found):
    """The identifiers as the input `advisories` of node-track.yaml."""
    return ", ".join(found)


def start(found=(), one_more=False):
    """The command with which a person starts the node track. one_more: also when the quarter has
    a new system image already."""
    return "`gh workflow run node-track.yaml --ref main -f dry_run=false%s%s`" % (
        ' -f advisories="%s"' % written(found) if found else "", " -f one_more=true" if one_more else "")


def started(runs):
    """{identifier: the newest run that was started for it}. runs: [{title, event, status,
    conclusion, created, url}] of node-track.yaml on main, the newest first. KeyError."""
    found = {}
    for run in runs:
        name = run["title"] or ""
        if run["event"] != "workflow_dispatch" or run["conclusion"] in NOT_STARTED \
                or not name.startswith(RUN_NAME) or name.endswith(DRY_RUN):
            continue
        for each in re.split(" *, *", name[len(RUN_NAME):]):
            if IDENTIFIER.fullmatch(each):
                found.setdefault(each, run)
    return found


def _works(run):
    return run["status"] != "completed" and not (run["title"] or "").endswith(DRY_RUN)


def in_the_way(runs, pulls, coming):
    """Why the node track cannot take another start now, as texts. coming: the releases with a new
    system image that are on their way."""
    branch = in_flight.BRANCHES["node"]
    return ["the node track [works](%s) already" % run["url"] for run in runs if _works(run)][:1] + [
        "its pull request #%d is open" % pull["number"] for pull in pulls
        if in_flight.is_the_bots(pull, branch)] + [
            "%s has a new system image and is on its way" % code(version) for version in coming]


def decide(told, runs, pulls, coming, on, track_on):
    """The Decision. told: [{advisory, of, waits}] of the watch; waits: why a node patch does not
    bring the repair, or None. on: the switch `criticalAdvisories`. track_on: whether `nodeTrack`
    makes something. FactError, KeyError."""
    identifiers([each["advisory"] for each in told])
    before, lines, new = started(runs), [], []
    for each in told:
        name = "%s (%s)" % (each["advisory"], each["of"])
        if each["advisory"] in before:
            run = before[each["advisory"]]
            lines.append("%s: the node track was started for it on %s, in [this run](%s). It is not started "
                         "again by itself. To let the watch start it again, delete that run"
                         % (name, run["created"][:10], run["url"]))
        elif each["waits"]:
            lines.append("%s starts nothing yet: %s. The next watch looks again" % (name, each["waits"]))
        else:
            new.append(each["advisory"])
    if not new:
        return Decision("none", [], lines)
    now, later = new[:LIMIT], new[LIMIT:]
    if later:
        lines.append("For a later watch, because one run takes %d: %s" % (LIMIT, written(later)))
    held = in_the_way(runs, pulls, coming)
    if held:
        why = "%s. The next watch looks again" % "; ".join(held)
    elif not on:
        why = "`criticalAdvisories` in `bootc/upgrade/bump-policy.yaml` is `report-only`. By hand: " + start(now)
    elif not track_on:
        why = "`nodeTrack` in `bootc/upgrade/bump-policy.yaml` is `report-only`, so that run would change nothing"
    else:
        return Decision("start", now, ["The node track is started for %s" % written(now)] + lines)
    return Decision("none", [], ["The node track would be started for %s, but %s" % (written(now), why)] + lines)
