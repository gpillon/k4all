# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether a release is being made, so that the release automation cuts none now.

Prints one line for each thing that stands in the way:
  - a final version that is tagged, newer than the Latest release and neither blocked
    nor given up: a candidate that waits for its promotion, or whose release job did not end;
  - the tag of a rehearsal (v2.9.0-rc.1) that is newer than every final release;
  - a draft release, an entry of releases.yaml with no tag, a release branch
    (release/..., release-...), and an open pull request that adds a version to
    releases.yaml or comes from such a branch: somebody makes a release by hand, and
    that one goes first. The release bot's own pull request and entry do not count. One of
    an author who cannot write here does not either, and a line says that it is left out;
  - an open pull request with the versions that a person asked the cluster track for
    (take_now.py): a release now would come without them.

Exit 0 when nothing does, 3 when something does, and 1 when a person has to look, or when
a fact is missing. That is for a tag, a pull request and an entry after 8 days, for what a
person asked for after 14, for a branch and a draft after 28, and at once for an entry that the release bot made and
somebody changed. The facts are of bootc/upgrade/cut-facts.sh (release_planner/cut.py has
their format).
"""

from release_planner import REPO, cut, error
from release_planner.commands.bot_owned import time_of
from release_planner.facts import FactError, Facts

HELP = "tell whether a release is being made, so that no other one is cut"


def add_arguments(parser):
    parser.add_argument("--facts", required=True, metavar="DIR")
    parser.add_argument("--now", required=True, type=time_of, metavar="YYYY-MM-DDTHH:MM:SSZ")
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the checkout of main (default: this one)")


def run(args):
    try:
        world = cut.read_world(Facts(args.facts, args.now.date(), args.repo), args.now)
    except FactError as exc:
        error("could not check: %s" % exc)
        return 1
    for line in world.left_out:
        print("- " + line)
    for hold in world.holds:
        print("- " + hold.why + cut.since(hold.since))
        if hold.hangs:
            error("a person has to look: " + hold.why)
    if not world.holds:
        print("No release is being made. The Latest release is %s" % world.latest)
        return 0
    return 1 if any(hold.hangs for hold in world.holds) else cut.OTHER
