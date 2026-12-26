# SPDX-License-Identifier: GPL-3.0-or-later
"""Checks the holds (bootc/upgrade/holds.yaml) and lists them.

Exit 1 when a hold has no component, version, reason or expiry date, names a
component that the bump policy does not have, or has a sentence for the status
page that is not plain. An expired hold is valid: the
watch, not this check, says that its update counts again.
"""

import os

from release_planner import REPO, error
from release_planner.entries import EntryError, not_public
from release_planner.holds import HOLDS, load_holds
from release_planner.policy import POLICY, PolicyError, load_policy

HELP = "check the holds and list them"


def add_arguments(parser):
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the repository with the holds and the policy (default: this one)")


def run(args):
    try:
        names = {entry.name for entry in load_policy(os.path.join(args.repo, POLICY))}
        holds = load_holds(os.path.join(args.repo, HOLDS), names)
    except (PolicyError, EntryError) as exc:
        error(str(exc))
        return 1
    wrong = not_public(HOLDS, holds)
    for message in wrong:
        error(message)
    if wrong:
        return 1
    for hold in holds:
        print("%s %s, expires %s: %s" % (hold.component, hold.version, hold.expires, hold.reason))
    return 0
