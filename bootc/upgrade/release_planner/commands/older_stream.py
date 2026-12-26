# SPDX-License-Identifier: GPL-3.0-or-later
"""The releases that need the facts of branch-facts.py (k4all#413).

For promote-facts.sh. Prints, one in a line, each release that is newer than Latest and
older than a minor that releases.yaml gives up: such a release has to come from a branch
(release_planner/older_stream.py), and git knows whether it does. Nearly always it prints
nothing. Exit 1 when releases.json or releases.yaml cannot be read.
"""

import datetime

from release_planner import REPO, candidates, error, older_stream, promotion
from release_planner.facts import FactError, Facts

HELP = "print the releases that have to come from a branch of an older stream"


def add_arguments(parser):
    parser.add_argument("--facts", required=True, metavar="DIR",
                        help="the directory with releases.json")
    parser.add_argument("--unpublished", action="store_true",
                        help="only those with no GitHub release")
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the tree with releases.yaml (default: this one)")


def run(args):
    facts = Facts(args.facts, datetime.date.today(), args.repo)
    try:
        releases = promotion.read_releases(facts)
        latest = promotion.the_latest(releases)
        listed = promotion.read_entries(facts)[0]
    except FactError as exc:
        error(str(exc))
        return 1
    published = {release.tag for release in releases if not release.draft}
    for version in candidates.on_its_way(latest.tag, listed, listed):
        if older_stream.above(version, listed) and not (args.unpublished and version in published):
            print(version)
    return 0
