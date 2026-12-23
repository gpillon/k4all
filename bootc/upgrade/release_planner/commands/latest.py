# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether GitHub's Latest release can be taken for k4all's latest release.

Prints --tag when it is a final release, vX.Y.Z. Exit 1, and nothing printed,
for a prerelease or for the tag of something else: this repository publishes
the Headlamp plugin as a release too.
"""

from release_planner import error, versions

HELP = "print the Latest release, when it is a final k4all release"


def add_arguments(parser):
    parser.add_argument("--tag", required=True, help="the release that GitHub marks as Latest")


def run(args):
    if versions.release_key(args.tag) is None:
        error("the Latest release %r is not a final k4all release" % args.tag)
        return 1
    print(args.tag)
    return 0
