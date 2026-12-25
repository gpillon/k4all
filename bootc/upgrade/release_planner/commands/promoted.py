# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether the promotion did what was decided: the Latest release is the
candidate, and it has the assets that were tested and the record of its
promotion.

Reads the decision of `promote --output`, the Latest release as GitHub's API
gives it (GET repos/OWNER/REPO/releases/latest), and the upgrade graph that
nodes download from it. Exit 0 when all three agree. Exit 1 when they do not, or
when one cannot be read: a human has to look at once, because nodes read the
graph of the Latest release. The reasons say how to go back.
"""

import hashlib

from release_planner import error, promotion, verdict
from release_planner.facts import FactError, read_file

HELP = "tell whether the Latest release is the candidate that was tested"


def add_arguments(parser):
    parser.add_argument("--decision", required=True, metavar="FILE",
                        help="what promote --output wrote")
    parser.add_argument("--latest", required=True, metavar="FILE",
                        help="GitHub's Latest release")
    parser.add_argument("--graph", required=True, metavar="FILE",
                        help="the upgrade-graph.json that nodes download")
    parser.add_argument("--verdict", metavar="FILE",
                        help="also write the verdict there, for the issue command")


def problems(decision, latest, graph):
    """Why the promotion is not done, as texts. ``graph``: the bytes."""
    version, red = decision["version"], []
    if latest.get("tag_name") != version:
        red.append("the Latest release is %s, not %s" % (latest.get("tag_name"), version))
    if latest.get("draft") is not False or latest.get("prerelease") is not False:
        red.append("%s is still a draft or a prerelease" % latest.get("tag_name"))
    try:
        assets, recorded = promotion.digests(latest, "the Latest release")
    except FactError as exc:
        red.append("could not check: %s" % exc)
    else:
        if not recorded:
            red.append("%s has no asset %s: once taken back, the schedule could promote it again"
                       % (latest.get("tag_name"), promotion.RECORD))
        other = promotion.other_assets(decision["assets"], assets)
        if other:
            red.append("the Latest release does not have the assets that were tested: %s"
                       % ", ".join(other))
    if "sha256:" + hashlib.sha256(graph).hexdigest() != decision["assets"].get(promotion.GRAPH):
        red.append("the upgrade graph that nodes download is not the one that was tested")
    return red


def run(args):
    try:
        decision = read_file(args.decision, dict)
        with open(args.graph, "rb") as fh:
            red = problems(decision, read_file(args.latest, dict), fh.read())
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        error("cannot read the decision, the Latest release or its graph: %r" % exc)
        return 1
    if red:
        red.append("to go back: gh release edit %s --latest. Then set `blocked: true` for %s in "
                   "releases.yaml on main" % (decision["latest"], decision["version"]))
    title = "%s: %s %s the Latest release" % (promotion.TITLE, decision["version"],
                                              "may not be" if red else "is")
    sections = [(title, red, [])]
    print(verdict.markdown(sections))
    if args.verdict:
        verdict.write(args.verdict, "promotion", sections)
    for reason in red:
        error(reason)
    return 1 if red else 0
