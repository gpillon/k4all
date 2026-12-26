# SPDX-License-Identifier: GPL-3.0-or-later
"""What to do with the one ready-for-human issue of a track.

Reads the track's verdict files and, on stdin, the open ready-for-human
issues as `gh issue list --json number,title,body` prints them. Prints one
JSON object, which bootc/upgrade/track-issue.sh applies:

  action    open | update | close | none
  numbers   the issues to update or close
  title     of the issue to open
  body      of the issue to open or update
  comment   to add when it updates (empty: none) or closes

Red opens the track's issue, or updates the open one, with a comment only
when the reasons changed. Green closes it. A verdict file that is missing or
cannot be read is a red reason: a job that died never looks green. The issue
is found by a marker line in its body, never by its title. Exit 1, and no
decision, when the issue list cannot be read.
"""

import json
import os
import sys

from release_planner import TRACKS, error, verdict

HELP = "decide what to do with a track's ready-for-human issue"


def add_arguments(parser):
    parser.add_argument("track", choices=sorted(TRACKS))
    parser.add_argument("verdicts", nargs="+", metavar="VERDICT",
                        help="a verdict file; the reasons of several add up")
    parser.add_argument("--run-url", required=True, help="the workflow run, to link to")


def marker(track):
    return "<!-- k4all-track: %s -->" % track


def red_reasons(paths, track):
    reasons = []
    for path in paths:
        try:
            reasons += verdict.read_red(path, track)
        except ValueError as exc:
            reasons.append("could not check: no verdict in %s (%s)"
                           % (os.path.basename(path), exc))
    return reasons


def decide(track, reasons, issues, run_url):
    """The decision (see the module) on ``issues``, the open ones."""
    mine = sorted((issue for issue in issues
                   if marker(track) in issue["body"].splitlines()),
                  key=lambda issue: issue["number"])
    reasons = list(dict.fromkeys(reasons))      # two jobs can find the same one
    decision = {"action": "none", "numbers": [], "title": "", "body": "", "comment": ""}
    if not reasons:
        if mine:
            decision.update(action="close", numbers=[issue["number"] for issue in mine],
                            comment="Green again: %s" % run_url)
        return decision
    listed = "".join("- %s\n" % reason for reason in reasons)
    decision["body"] = (
        "%s\nThe %s of the release automation is red and needs a human:\n\n%s\n"
        "Last red run: %s\n\n"
        "The next red run updates this issue, and the next green run closes it.\n"
        % (marker(track), TRACKS[track], listed, run_url))
    if not mine:
        decision.update(action="open",
                        title="Release automation: the %s is red" % TRACKS[track])
        return decision
    decision.update(action="update", numbers=[mine[0]["number"]])
    if "\n\n%s\n" % listed not in mine[0]["body"].replace("\r\n", "\n"):
        decision["comment"] = "The reasons changed (%s):\n\n%s" % (run_url, listed)
    return decision


def run(args):
    try:
        issues = json.loads(sys.stdin.read())
        if not isinstance(issues, list):
            raise ValueError("not a JSON array")
        decision = decide(args.track, red_reasons(args.verdicts, args.track),
                          issues, args.run_url)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        error("cannot read the list of open issues: %r" % exc)
        return 1
    print(json.dumps(decision, indent=2))
    return 0
