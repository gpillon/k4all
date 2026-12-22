# SPDX-License-Identifier: GPL-3.0-or-later
"""The weekly watch: what needs a human, or nothing.

Runs every check of release_planner/watch_checks/ on the facts and prints
their report in Markdown, for the run's summary. Exit 1 when a check gives a
red reason, or cannot tell. The facts are the files that the scripts of
bootc/upgrade/watch-facts/ leave in a directory.

A check is one module of that package, with TITLE and check(facts), which
returns (red reasons, other lines of the report). facts is a Facts of
release_planner/facts.py; a check that raises FactError, or crashes, is red.
"""

import datetime

from release_planner import REPO, modules_of, verdict, watch_checks
from release_planner.facts import Facts

HELP = "print what needs a human, from the facts of the weekly watch"


def add_arguments(parser):
    parser.add_argument("--today", required=True, type=datetime.date.fromisoformat,
                        metavar="YYYY-MM-DD")
    parser.add_argument("--facts", required=True, metavar="DIR",
                        help="the directory with the fetched facts")
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the repository with the pins (default: this one)")
    parser.add_argument("--verdict", metavar="FILE",
                        help="also write the verdict there, for the issue command")


def run_checks(checks, facts):
    """[(title, red reasons, lines)] of the checks."""
    sections = []
    for check in checks:
        try:
            red, lines = check.check(facts)
        except Exception as exc:    # one broken check must not hide the others
            red, lines = ["could not check: %s: %s" % (type(exc).__name__, exc)], []
        sections.append((check.TITLE, red, lines))
    return sections


def run(args):
    facts = Facts(args.facts, args.today, args.repo)
    sections = run_checks([module for _, module in modules_of(watch_checks)], facts)
    print(verdict.markdown(sections))
    if args.verdict:
        verdict.write(args.verdict, "watch", sections)
    return 1 if any(red for _, red, _ in sections) else 0
