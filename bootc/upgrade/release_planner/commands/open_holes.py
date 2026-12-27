# SPDX-License-Identifier: GPL-3.0-or-later
"""The names of the holes that the watch only counts.

A run of the watch is public. Of the holes that cross a security border it names the
ones that k4all can repair, and of the others only says how many there are. This names
those too, on the computer of a maintainer: it refuses to run in GitHub Actions.

    facts="$(mktemp -d)"
    GH_TOKEN="$(gh auth token)" bash bootc/upgrade/watch-facts/advisories.sh "$facts"
    python3 bootc/upgrade/release-planner.py open-holes --facts "$facts"
    rm -rf "$facts"

Exit 1 when it could not look at one of the two.
"""

import datetime
import os

from release_planner import REPO, error, feed_text, guest_escapes
from release_planner.facts import FactError, Facts
from release_planner.watch_checks import advisories

HELP = "name the holes without a repair, which the watch only counts (never in a run)"


def add_arguments(parser):
    parser.add_argument("--facts", required=True, metavar="DIR",
                        help="the directory with the facts of watch-facts/advisories.sh")


def _kernel(facts):
    shipped = facts.json("advisories-shipped.json")
    build = advisories.package(shipped["packages"], advisories.KERNEL_PACKAGE)
    return ("%s, %s" % (build, shipped["release"]),
            guest_escapes.kernel(facts, build, advisories.FIRST_YEAR)[0])


def _qemu(facts):
    version, build, release = guest_escapes.launcher(facts, feed_text.MANIFEST)
    return ("%s: %s, %s" % (version, build, release),
            guest_escapes.qemu(facts, version, advisories.FIRST_YEAR)[0])


def run(args):
    if os.environ.get("GITHUB_ACTIONS"):
        error("a run is public: open-holes is only for the computer of a maintainer")
        return 1
    facts, failed = Facts(args.facts, datetime.date.today(), REPO), 0
    for name, look, link in (("the kernel", _kernel, advisories.record_link),
                             ("the QEMU of KubeVirt", _qemu, advisories.red_hat_link)):
        try:
            asked, holes = look(facts)
        except (FactError, AttributeError, KeyError, TypeError, ValueError, IndexError) as exc:
            error("could not check %s: %s" % (
                name, exc if isinstance(exc, FactError) else "a fact is not in the known format"))
            failed = 1
            continue
        counted = [each for each in advisories.border_advisories(holes, link) if each.counted]
        print("%s (%s): %d without a repair" % (name, asked, len(counted)))
        for each in counted:
            print("- %s (%s)%s%s: %s\n  %s" % (
                each.name, each.rating, each.title, ", fixed in " + each.fixed if each.fixed else "",
                each.link, each.how or each.counted))
    return failed
