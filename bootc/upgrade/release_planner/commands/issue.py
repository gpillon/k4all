# SPDX-License-Identifier: GPL-3.0-or-later
"""What to do with the one ready-for-human issue of a track.

Reads the track's verdict files and, on stdin, the open ready-for-human
issues as `gh issue list --json number,title,body` prints them. Prints one
JSON object, which bootc/upgrade/track-issue.sh applies:

  action    open | update | close | none
  numbers   the issues to update or close
  title     of the issue to open, or the new one of the issue to update (empty: it
            keeps its own)
  body      of the issue to open or update
  comment   to add when it updates (empty: none) or closes

Red opens the track's issue, or updates the open one, with a comment only
when the reasons changed. So does a reason for a person in a green verdict, and
the title says which of the two it is. Green without one closes it, or leaves it as it is
when a verdict says that something could not be seen (`unseen`). A verdict file that is missing or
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


def reasons_in(paths, track):
    """(the red reasons, the ones for a person, what nobody could see)"""
    red, person, unseen = [], [], []
    for path in paths:
        try:
            more = *verdict.read(path, track), verdict.unseen(path, track)
        except ValueError as exc:
            more = ["could not check: no verdict in %s (%s)" % (os.path.basename(path), exc)], [], []
        red += more[0]
        person += more[1]
        unseen += more[2]
    return red, person, unseen


def decide(track, red, person, unseen, issues, run_url):
    """The decision (see the module) on ``issues``, the open ones."""
    reasons = red + person
    mine = sorted((issue for issue in issues
                   if marker(track) in issue["body"].splitlines()),
                  key=lambda issue: issue["number"])
    reasons = list(dict.fromkeys(reasons))      # two jobs can find the same one
    decision = {"action": "none", "numbers": [], "title": "", "body": "", "comment": ""}
    if not reasons:
        if mine and not unseen:
            decision.update(action="close", numbers=[issue["number"] for issue in mine],
                            comment="Green again: %s" % run_url)
        return decision
    listed = "".join("- %s\n" % reason for reason in reasons)
    titles = ["Release automation: the %s %s" % (TRACKS[track], what)
              for what in ("is red", "waits for a person")]
    text = ("%s\nThe %s of the release automation is red and needs a human:\n\n%s\n"
            "Last red run: %s\n\n"
            "The next red run updates this issue, and the next green run closes it.\n")
    if not red:
        titles.reverse()
        text = ("%s\nThe %s of the release automation is green, and waits for a person:\n\n%s\n"
                "Last run: %s\n\n"
                "The next run updates this issue, or closes it when nobody has to act any more.\n")
    decision["body"] = text % (marker(track), TRACKS[track], listed, run_url)
    if not mine:
        decision.update(action="open", title=titles[0])
        return decision
    decision.update(action="update", numbers=[mine[0]["number"]],
                    # one that a person gave it stays
                    title=titles[0] if mine[0].get("title") == titles[1] else "")
    if "\n\n%s\n" % listed not in mine[0]["body"].replace("\r\n", "\n"):
        decision["comment"] = "The reasons changed (%s):\n\n%s" % (run_url, listed)
    return decision


def run(args):
    try:
        issues = json.loads(sys.stdin.read())
        if not isinstance(issues, list):
            raise ValueError("not a JSON array")
        decision = decide(args.track, *reasons_in(args.verdicts, args.track),
                          issues, args.run_url)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        error("cannot read the list of open issues: %r" % exc)
        return 1
    print(json.dumps(decision, indent=2))
    return 0
