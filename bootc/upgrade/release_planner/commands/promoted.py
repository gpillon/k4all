# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether the promotion that `promote` decided is done (k4all#254).

Compares the Latest release with the decision, the file of `promote --output`:
Latest is the candidate, it has the assets that were tested and a record of its
promotion, and nodes download the graph that was tested, which is the upgrade
graph of the Latest release. A file of --latest or --graph that is missing is
what GitHub did not give.

A reason says how to go back only when nodes may read something that was not
tested. That GitHub is late, or refused the change, is red too, but going back
would take a good release from the nodes and block it.

With --began it compares nothing: it writes the red verdict for a run that ends
between the change and this command, and the caller runs it before the change.

Exit 0 when the promotion is done, or with --began when the verdict is written.
Exit 1 otherwise.
"""

import hashlib

from release_planner import error, promotion, verdict
from release_planner.facts import FactError, read_file

HELP = "tell whether the Latest release is what was promoted"


def add_arguments(parser):
    parser.add_argument("--decision", required=True, metavar="FILE",
                        help="the decision that `promote --output` wrote")
    parser.add_argument("--began", action="store_true",
                        help="only write the verdict for a change that nobody looked at")
    parser.add_argument("--latest", metavar="FILE", default="",
                        help="GitHub's Latest release")
    parser.add_argument("--graph", metavar="FILE", default="",
                        help="the upgrade-graph.json that nodes download")
    parser.add_argument("--verdict", metavar="FILE",
                        help="also write the verdict there, for the issue command")


def go_back(decision):
    """In this order: with the mark first, GitHub chooses the next Latest."""
    return ("gh release edit %s --latest, then gh release edit %s --prerelease, then set "
            "`blocked: true` for %s in releases.yaml on main"
            % (decision["latest"], decision["version"], decision["version"]))


def problems(decision, latest, graph):
    """(why the promotion is not done, whether nodes may read something that was
    not tested). ``latest``, ``graph``: what GitHub gave, or None."""
    version, before = decision["version"], decision["latest"]
    if latest is None:
        return ["the Latest release could not be read: look at releases/latest"], False
    tag = latest.get("tag_name")
    if tag == before:
        return ["the Latest release is still %s: the change did not happen, or GitHub is late. If "
                "releases/latest does not show %s now: gh release edit %s --prerelease=false "
                "--latest" % (before, version, version)], False
    if tag != version:
        return ["the Latest release is %s, not %s: somebody changed it since" % (tag, version)], \
            False
    red, untested = [], False
    if latest.get("draft") is not False or latest.get("prerelease") is not False:
        red.append("%s is still a draft or a prerelease" % version)
    try:
        assets, records = promotion.digests(latest, "the Latest release")
    except FactError as exc:
        red.append("could not check: %s" % exc)
    else:
        if not records:
            red.append("%s has no record of its promotion: once taken back, the schedule could "
                       "promote it again" % version)
        other = promotion.other_assets(decision["assets"], assets)
        if other:
            untested = True
            red.append("the Latest release does not have the assets that were tested: %s"
                       % ", ".join(other))
    tested = decision["assets"][promotion.GRAPH]
    look = ("curl -fsSL https://github.com/gpillon/k4all/releases/latest/download/%s | sha256sum "
            "must print %s" % (promotion.GRAPH, tested.partition(":")[2]))
    found = "sha256:" + hashlib.sha256(graph).hexdigest() if graph else None
    if found is None:
        red.append("the upgrade graph that nodes download could not be read. Look again: " + look)
    elif found == decision["latestGraph"] != tested:
        red.append("nodes still get the upgrade graph of %s: they do not know %s yet. Look again: "
                   "%s" % (before, version, look))
    elif found != tested:
        untested = True
        red.append("the upgrade graph that nodes download is not the one that was tested")
    return red, untested


def _given(read, *args):
    """What ``read`` gives, or None when GitHub did not give the file."""
    try:
        return read(*args)
    except (OSError, ValueError):
        return None


def _bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


def run(args):
    try:
        decision = read_file(args.decision, dict)
        if args.began:
            red = ["the change of %s to the Latest release began, and nobody looked at the result: "
                   "look at releases/latest. If nodes must not take it, go back: %s"
                   % (decision["version"], go_back(decision))]
        else:
            red, untested = problems(decision, _given(read_file, args.latest, dict),
                                     _given(_bytes, args.graph))
            if untested:
                red.append("to go back: " + go_back(decision))
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        error("cannot read the decision: %r" % exc)
        return 1
    title = "%s: %s %s the Latest release" % (promotion.TITLE, decision["version"],
                                              "may not be" if red else "is")
    sections = [(title, red, [])]
    if args.verdict:
        verdict.write(args.verdict, "promotion", sections)
    if args.began:
        return 0
    print(verdict.markdown(sections))
    for reason in red:
        error(reason)
    return 1 if red else 0
