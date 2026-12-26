# SPDX-License-Identifier: GPL-3.0-or-later
"""What a request for approval shows to the maintainer (k4all#434).

Prints Markdown for the summary of the run, made from the request itself, the file
`request` of `approval-request --output`, so that nothing is approved that was not
shown: what the release is, what the two buttons do, what was tested and what was
not, the text of the release, and its files with their sha256.

--notes is the text of the release, as `gh release view --json body --jq .body`
prints it. It is shown and is not part of what is approved: a repaired sentence
needs no new request. It belongs in the summary and not in the log of the run, where a
line of it could be read as a command.

Exit 1, and nothing printed, when a part of the request cannot be shown.
"""

import sys

from release_planner import approval, error
from release_planner.facts import read_file

HELP = "print what a request for approval shows"


def add_arguments(parser):
    parser.add_argument("--request", required=True, metavar="FILE", help="what is asked for")
    parser.add_argument("--notes", required=True, metavar="FILE", help="the text of the release")
    parser.add_argument("--url", required=True, help="the repository on GitHub, for the links")


def run(args):
    try:
        with open(args.notes, encoding="utf-8") as fh:
            notes = fh.read()
        text = approval.markdown(read_file(args.request, dict), notes, args.url)
    except (OSError, ValueError) as exc:
        error("nothing to show: %s" % exc)
        return 1
    sys.stdout.write(text)
    return 0
