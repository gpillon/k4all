# SPDX-License-Identifier: GPL-3.0-or-later
"""The text of a final release, before and after its promotion (k4all#254).

  candidate  reads the text that the release is made with, and prints it with a
             notice after the title, that clusters do not take it yet, and with
             the marked place for "What was tested" at its end
  promoted   reads the text that the release has now, as `gh release view --json
             body --jq .body` prints it, and prints it without the notice. With
             --decision, the file of `promote --output`, the place gets what was
             tested; without the marks of the place, that comes at the end.
             Everything else stays byte for byte, also what a person changed

The text comes on stdin and goes to stdout. A warning when one of the two comments
around the notice is gone, because then the notice stays. Exit 1, and nothing printed,
when the text is empty, or when the decision has no results: a release never loses
its text.
"""

import sys

from release_planner import error, release_text, warning
from release_planner.facts import read_file

HELP = "print the text of a release for a candidate, or for the promoted one"


def add_arguments(parser):
    parser.add_argument("stage", choices=("candidate", "promoted"))
    parser.add_argument("--decision", metavar="FILE",
                        help="promoted: the decision that `promote --output` wrote")


def run(args):
    # GitHub's form sends CRLF, and it stays: Python changes no line end here.
    body = sys.stdin.read()
    try:
        if args.stage == "candidate":
            text = release_text.candidate(body)
        else:
            found = read_file(args.decision, dict)["results"] if args.decision else None
            # The last line end is the one of gh, not of the text.
            text = release_text.promoted(body.removesuffix("\n"), found)
            if release_text.still_in_test(text):
                warning("Text of the release", "one of the two comments around the notice \"In "
                        "test\" is gone, so it may still be there. Look, and take it out by hand")
    except (KeyError, TypeError) as exc:
        error("%s has no results of checks: %r" % (args.decision, exc))
        return 1
    except ValueError as exc:
        error(str(exc))
        return 1
    sys.stdout.write(text)
    return 0
