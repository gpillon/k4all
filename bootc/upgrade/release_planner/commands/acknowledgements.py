# SPDX-License-Identifier: GPL-3.0-or-later
"""Checks the acknowledgements (bootc/upgrade/acknowledgements.yaml) and lists
them.

Exit 1 when one has no advisory, reason or decidedBy, or has a sentence for the
status page that is not plain. A stale one is valid: the watch, not this check,
knows which advisories affect the Latest release.
"""

import os

from release_planner import REPO, error
from release_planner.acknowledgements import ACKNOWLEDGEMENTS, load_acknowledgements
from release_planner.entries import EntryError, not_public

HELP = "check the acknowledged security advisories and list them"


def add_arguments(parser):
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the repository with the acknowledgements (default: this one)")


def run(args):
    try:
        entries = load_acknowledgements(os.path.join(args.repo, ACKNOWLEDGEMENTS))
    except EntryError as exc:
        error(str(exc))
        return 1
    wrong = not_public(ACKNOWLEDGEMENTS, entries)
    for message in wrong:
        error(message)
    if wrong:
        return 1
    for entry in entries:
        print("%s, decided by %s: %s" % (entry.advisory, entry.decided_by, entry.reason))
    return 0
