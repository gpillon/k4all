# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether the kind e2e has something to test: prints true or false.

Reads the paths of the diff on stdin, each ended by a NUL. A pull request runs
the test when it touches the release manifest, or the test itself (kindE2e in
bootc/upgrade/change-areas.yaml). A run of any other event always tests:
somebody asked for it.
"""

import sys

from release_planner import REPO, fragments

HELP = "print whether the kind e2e has something to test"


def add_arguments(parser):
    parser.add_argument("--event", required=True, help="github.event_name of the run")
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the tree with the path rules (default: this one)")


def run(args):
    paths = [path for path in sys.stdin.read().split("\0") if path]
    due = args.event != "pull_request" or fragments.touches_kind(args.repo, paths)
    print("true" if due else "false")
    return 0
