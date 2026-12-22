# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether the cluster track works today: prints true or false.

Its workflow starts every Monday, because cron has no "every second week".
A scheduled run works on the Mondays of even ISO weeks and does nothing on
the others; a run that somebody dispatched always works.
"""

import datetime

from release_planner.last_runs import cluster_track_is_due

HELP = "print whether the cluster track works today"


def add_arguments(parser):
    parser.add_argument("--event", required=True, help="github.event_name of the run")
    parser.add_argument("--today", required=True, type=datetime.date.fromisoformat,
                        metavar="YYYY-MM-DD")


def run(args):
    print("true" if cluster_track_is_due(args.event, args.today) else "false")
    return 0
