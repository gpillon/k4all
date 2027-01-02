# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether the cluster track, or with `--track node` the node track, works today:
prints true or false.

The node track works on the Mondays of January, April, July and October. A quarter gets
one node patch by itself, and `node-track plan` looks at that. The rest is the same for both.

The workflow of the cluster track starts every Monday, because cron has no "every second week".
A scheduled run works in even ISO weeks and does nothing in the others; a run
that somebody dispatched always works.

GitHub starts a run hours after its time and leaves some out, so the workflow has more
than one time. With --facts a scheduled run does nothing when one of the same week
ended well before it. Facts: last-runs-TRACK.json, written by
watch-facts/last-runs.sh. When it is missing or cannot be read, the run works: to work
twice makes no second pull request and no second tag, and to work not at all costs two
weeks. It writes the open pull request new: its checks start again, and an auto-merge that a
person turned on since is off (bot_pull_request.py).
"""

import datetime

from release_planner import REPO, TRACKS, last_runs, warning
from release_planner.facts import FactError, Facts

HELP = "print whether the cluster track, or the node track, works today"


def add_arguments(parser):
    parser.add_argument("--event", required=True, help="github.event_name of the run")
    parser.add_argument("--today", required=True, type=datetime.date.fromisoformat,
                        metavar="YYYY-MM-DD")
    parser.add_argument("--track", choices=sorted(last_runs.DUE), default="cluster")
    parser.add_argument("--facts", metavar="DIR",
                        help="the directory that last-runs.sh wrote; without it, only the week counts")


def _worked(args):
    if args.event != "schedule" or not args.facts:
        return False
    try:
        return last_runs.worked(args.track, Facts(args.facts, args.today, REPO), args.today)
    except FactError as exc:
        warning(TRACKS[args.track].capitalize(), "could not see whether it ran in this week, so it works: %s" % exc)
        return False


def run(args):
    due = last_runs.is_due(args.track, args.event, args.today) and not _worked(args)
    print("true" if due else "false")
    return 0
