# SPDX-License-Identifier: GPL-3.0-or-later
"""The releases that a candidate is compared with, to know which lab tests it needs.

For promote-facts.sh, which fetches what differs. The rule is steps_to() of
release_planner/lab_gate.py: the oldest release from which a cluster takes the
candidate in one step, and the Latest one. Prints one line for each, the oldest
first:

  RELEASE IMAGE    IMAGE is the release whose image the nodes of a cluster on
                   RELEASE have, or - for a cluster patch, which has none to compare

Exit 1, and no line, when the graph does not say it.
"""

from release_planner import error, lab_gate
from release_planner.facts import read_file

HELP = "print the releases that a candidate is compared with"


def add_arguments(parser):
    parser.add_argument("--graph", required=True, metavar="FILE",
                        help="the upgrade-graph.json that the candidate publishes")
    parser.add_argument("--version", required=True, metavar="TAG", help="the candidate")
    parser.add_argument("--latest", required=True, metavar="TAG", help="the Latest release")


def run(args):
    try:
        steps = lab_gate.steps_to(read_file(args.graph, dict), args.version, args.latest)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        error("cannot tell from which releases a cluster takes %s: %s" % (args.version, exc))
        return 1
    for release, image in steps:
        print(release, image or "-")
    return 0
