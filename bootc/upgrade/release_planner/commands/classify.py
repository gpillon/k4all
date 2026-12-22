# SPDX-License-Identifier: GPL-3.0-or-later
"""What main would ship on a track: the class of the release and what is in it.

  cluster track   the changes of the release manifest since the latest release
                  whose fragment says `class: cluster`, and the bumps of the
                  release bot. Host changes wait for the next node patch, and
                  never make this track red.
  node track      everything since the last node release (or minor).

Prints one JSON object:

  track, since    the track, and the release it starts from
  class           cluster | node | minor; null when there is nothing to ship
  preReboot       whether the work before the reboot changed: the pre-reboot
                  detector or a fragment says so. null when unknown. When true,
                  every release AFTER this node patch needs a minFrom that names
                  it or a newer one (ADR-0012); its own minFrom stays
  preRebootWhy    what changed, or which fragment says so
  included        the pull requests it ships
  waiting         cluster track: the pull requests that wait for a node patch
                  or a minor, all of them since the last one. Those that touch
                  the release manifest are in main's manifest already: a
                  cluster patch must leave them out
  red             the red reasons: a change nobody classified, a fragment that
                  is not valid or contradicts the diff, a missing fact

Exit 1 when there is a red reason; then `class` and `included` leave out what
is red. The facts are the classify-*.json files that watch-facts/classify.sh
leaves in a directory; the fragments come from the tree.
"""

import datetime
import json

from release_planner import REPO, classifier, error, verdict
from release_planner.facts import Facts

HELP = "tell what main would ship on a track, and in which class of release"


def add_arguments(parser):
    parser.add_argument("--track", required=True, choices=classifier.TRACKS)
    parser.add_argument("--today", required=True, type=datetime.date.fromisoformat,
                        metavar="YYYY-MM-DD")
    parser.add_argument("--facts", required=True, metavar="DIR",
                        help="the directory with the fetched facts")
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the tree with the change fragments (default: this one)")
    parser.add_argument("--verdict", metavar="FILE",
                        help="also write the verdict there, for the issue command")


def run(args):
    facts = Facts(args.facts, args.today, args.repo)
    result = classifier.classify(args.track, facts)
    print(json.dumps(result, indent=2))
    if args.verdict:
        verdict.write(args.verdict, args.track,
                      [("What main would ship", result["red"], classifier.lines(result))])
    for reason in result["red"]:
        error(reason)
    return 1 if result["red"] else 0
