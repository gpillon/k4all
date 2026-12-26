# SPDX-License-Identifier: GPL-3.0-or-later
"""Checks the acceptances (bootc/upgrade/acceptances.yaml) and lists them.

Exit 1 when one is not complete, names a release that is not a minor, has a
sentence for the status page that is not plain, or when two are about the same
move. Whether they match the CRDs, and whether they are
still needed, is what `chart-pins check` says on a pull request.

With --notes vX.Y.0 it prints their section of the release notes of that minor
instead, or nothing without an entry. The release commit puts it in
docs/release-notes/vX.Y.0.md and removes the entries. Exit 1 when an entry is
for another release.
"""

import os

from release_planner import REPO, error
from release_planner.acceptances import ACCEPTANCES, load_acceptances, name, notes
from release_planner.entries import EntryError, not_public

HELP = "check the accepted CRD changes and list them, or print their release notes"


def add_arguments(parser):
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the repository with the acceptances (default: this one)")
    parser.add_argument("--notes", metavar="RELEASE",
                        help="print their section of this minor's release notes")


def run(args):
    try:
        entries = load_acceptances(os.path.join(args.repo, ACCEPTANCES))
    except EntryError as exc:
        error(str(exc))
        return 1
    wrong = not_public(ACCEPTANCES, entries)
    for message in wrong:
        error(message)
    if wrong:
        return 1
    if args.notes:
        others = [entry for entry in entries if entry.release != args.notes]
        for entry in others:
            error("%s is accepted for %s, not for %s" % (name(entry), entry.release, args.notes))
        if others:
            return 1
        print(notes(entries), end="")
        return 0
    for entry in entries:
        print("%s, for %s, decided by %s: %s"
              % (name(entry), entry.release, entry.decided_by, entry.reason))
        for change in entry.changes:
            print("  " + change)
    return 0
