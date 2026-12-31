# SPDX-License-Identifier: GPL-3.0-or-later
"""What main would ship on a track: the class of the release and what is in it.

  cluster track   the changes of the release manifest since the latest release
                  whose fragment says `class: cluster`, and the bumps of the
                  release bot. Host changes are for the next node patch, and
                  never make this track red or make it wait.
  node track      everything since the last node patch or minor.

Prints one JSON object:

  track, since    the track, and the release it starts from
  class           cluster | node | minor; null when there is nothing to ship.
                  A pull request that collected others in its branch counts
                  with the latest class among them and its own
  preReboot       whether the work before the reboot changed: the pre-reboot
                  detector or a fragment says so. null when unknown. When true,
                  every release AFTER this node patch needs a minFrom that names
                  it or a newer one (ADR-0012); its own minFrom stays
  preRebootWhy    what changed, or which fragment says so
  included        the pull requests it ships
  later           cluster track: the pull requests that ship with a node patch
                  or a minor, all of them since the last one
  waitsFor        cluster track only: those of `later` that touch the release
                  manifest, each {pullRequest, class, since, reason}. A cluster
                  patch ships main's whole manifest, so none is cut while one
                  waits (k4all#300, R-11). since: when it was merged
  onItsWay        {release: the pull requests that it ships}: a node patch or a
                  minor on main that waits for its tag, or to become the Latest release.
                  Its release commit deleted their fragments, and nobody puts
                  them back. On the cluster track only those that touch the
                  release manifest, and no cluster patch is cut while there is one
  gaveUp          the newest minor after `since` that releases.yaml gives up, or
                  null (k4all#413). main has its content, so no patch is cut from
                  main before the next minor is Latest
  mayCut          cluster track only: whether a cluster patch may be cut from
                  this tree. false when red and when it waits, so true exactly
                  when the exit code is 0; with nothing to ship `class` is null
  red             the red reasons: a change nobody classified, a fragment that
                  is not valid or contradicts the diff, a `class: cluster` pull
                  request with one of a later class inside, a wrong fragment
                  inside any pull request, a missing fact. Also a change whose
                  fragment is gone, when no release under `onItsWay` ships it

Exit 1 when there is a red reason; then `class` and `included` leave out what
is red. Exit 3 when nothing is red and the cluster track waits: no cluster
patch may be cut, and nobody has to repair anything. Exit 0 otherwise, also
when there is nothing to ship. A caller must use the exit code: the verdict of
`--verdict FILE` is red for red reasons only, so when the track waits it looks
green. The facts are the classify-*.json files that watch-facts/classify.sh
leaves in a directory; the fragments come from the tree.

With `--track cluster` this is the one check before a cluster patch is cut: the
cluster track runs it on main before it tags, and the release job on the tag,
before it publishes. Both need the full history and the tags, because the facts
are about HEAD. When the Latest release is a cluster patch, a waiting change is
still looked for since the last node patch or minor: a cluster patch ships none.
"""

import datetime
import json

from release_planner import REPO, classifier, error, verdict
from release_planner.facts import Facts

WAITS = 3       # the exit code; 2 is a wrong command line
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
    waits = [held["reason"] for held in result.get("waitsFor", [])]
    if args.track == "cluster" and result["gaveUp"]:
        waits.append(classifier.waits_for_a_minor(result))
    if args.track == "cluster":
        waits += classifier.waits_for_the_promotion(result)
    for why in waits:
        error("no cluster patch may be cut: " + why)
    return 1 if result["red"] else WAITS if waits else 0
