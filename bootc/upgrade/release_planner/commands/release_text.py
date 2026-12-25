# SPDX-License-Identifier: GPL-3.0-or-later
"""The text of a final release, before and after its promotion (k4all#254).

  candidate  reads the text that the release is made with, and prints it with a
             notice after the title, that clusters do not take it yet, and with
             the marked place for "What was tested" at its end
  promoted   reads the text that the release has now, and prints it without the
             notice. With --decision, the file of `promote --output`, the place
             gets the checks of the release. Everything else stays, so also what
             a person changed. A text without the marks stays as it is

The text comes on stdin and goes to stdout. Exit 1, and nothing printed, when it
is empty, or when the decision has no results: a release never loses its text.
"""

import sys

from release_planner import error, release_text
from release_planner.facts import read_file

HELP = "print the text of a release for a candidate, or for the promoted one"


def add_arguments(parser):
    parser.add_argument("stage", choices=("candidate", "promoted"))
    parser.add_argument("--decision", metavar="FILE",
                        help="promoted: the decision that `promote --output` wrote")


def run(args):
    # As they are: the text may have CRLF.
    sys.stdin.reconfigure(newline="")
    sys.stdout.reconfigure(newline="")
    body = sys.stdin.read()
    try:
        if args.stage == "candidate":
            text = release_text.candidate(body)
        else:
            found = read_file(args.decision, dict)["results"] if args.decision else None
            text = release_text.promoted(body, found)
    except (KeyError, TypeError) as exc:
        error("%s has no results of checks: %r" % (args.decision, exc))
        return 1
    except ValueError as exc:
        error(str(exc))
        return 1
    sys.stdout.write(text)
    return 0
