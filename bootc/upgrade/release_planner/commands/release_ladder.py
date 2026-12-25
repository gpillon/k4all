# SPDX-License-Identifier: GPL-3.0-or-later
"""Writes the shared rows of the automatic patches into the table of the
releases in docs/upgrades.md.

Each release that a person made has a row of its own there, written by hand.
The patches with `automatic: true` in bootc/upgrade/releases.yaml share one row
for each stream, after the other rows of the stream: this command makes it again
from that file, so a second run changes nothing. A blocked one is left out.

Exit 1, and nothing written, when a file cannot be read, or when the table is
not there once.
"""

import os

from release_planner import REPO, cluster_patches, error, ladder

HELP = "write the rows of the automatic patches in docs/upgrades.md"


def add_arguments(parser):
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the repository with both files (default: this one)")


def run(args):
    path = os.path.join(args.repo, ladder.DOCS)
    try:
        doc = cluster_patches.load(os.path.join(args.repo, cluster_patches.RELEASES))
        with open(path, encoding="utf-8", newline="") as fh:
            old = fh.read()
        new = ladder.write(old, doc)
    except (OSError, ValueError) as exc:
        error(str(exc))
        return 1
    if new != old:
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(new)
    print("%s: %s" % (ladder.DOCS, "written" if new != old else "nothing to change"))
    return 0
