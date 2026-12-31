# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether a release needs the restore test (k4all#572; release_planner/restore_test.py).

Reads the release from GitHub's API (`gh api repos/OWNER/REPO/releases/tags/TAG`)
on stdin and its class in releases.yaml of this checkout. Prints one line of JSON,
{asset: "sha256:..."}, the files to test, as `published-assets` does. For a release
that does not need the test it prints nothing, says why on stderr, and the exit code
is 0 too. With --needed it reads no release, and prints `yes` in place of the files.

Exit 1, and nothing printed, when it cannot tell.
"""

import os
import sys

from release_planner import REPO, candidates, cluster_patches, error, restore_test
from release_planner.commands import published_assets

HELP = "print the files that the restore test of a release takes, if it needs one"


def add_arguments(parser):
    parser.add_argument("version", metavar="VERSION")
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the tree with releases.yaml (default: this one)")

    parser.add_argument("--needed", action="store_true", help="only say whether it needs the test")


def run(args):
    try:
        entries, problems = candidates.entries(
            cluster_patches.load(os.path.join(args.repo, cluster_patches.RELEASES)))
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        error("releases.yaml: %s" % exc)
        return 1
    entry = entries.get(args.version)
    if entry is None and problems:
        error("releases.yaml has no entry for %s that can be used (%s)" % (args.version, "; ".join(problems)))
        return 1
    if entry is None or not restore_test.needed(args.version, entry.kind):
        print("%s needs no restore test: only a node patch or a minor does, from %s on"
              % (args.version, restore_test.SINCE), file=sys.stderr)
        return 0
    if args.needed:
        print("yes")
        return 0
    return published_assets.run(args)
