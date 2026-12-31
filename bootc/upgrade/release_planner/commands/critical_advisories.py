# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether a critical security advisory starts the node track (k4all#264).

  found     --facts DIR --today DAY
            prints the red advisories of the watch that are about the system image, as
            [{advisory, of, waits}]. `waits` is null here. The facts are the ones of the watch
  repaired  --facts DIR --today DAY --packages FILE
            the same, and `waits` says why a node patch would not bring the repair: the image of
            FILE, main's newest one, is still affected. The versions that the node track moves
            itself count as moved. FILE is as advisories-shipped.json, of
            bootc/upgrade/advisory-repairs.sh
  decide    --told FILE --facts DIR --today DAY --output FILE
            what happens now. FILE is {day, advisories} of `repaired`. The facts are of
            bootc/upgrade/advisory-start.sh: runs.json, pulls.json, tags.json, latest.json. Writes
            {action, advisories, name}: `start` or `none`, the input of node-track.yaml, and the
            name of that run

release_planner/critical.py has the rules. Exit 1 when a fact is missing or wrong.
"""

import copy
import datetime
import json

from release_planner import REPO, bumps, candidates, cluster_patches, critical, error, guest_escapes, node_track
from release_planner import verdict, versions
from release_planner.facts import FactError, Facts, read_file
from release_planner.policy import (POLICY, PinError, PolicyError, load_critical_advisories, load_node_track)
from release_planner.watch_checks import advisories

HELP = "whether a critical security advisory starts the node track"
TITLE = "Critical advisories and the node track"


def add_arguments(parser):
    modes = parser.add_subparsers(dest="mode", required=True)
    for name, text in (("found", "the red advisories that are about the system image"),
                       ("repaired", "which of them a node patch repairs"),
                       ("decide", "whether the node track starts now")):
        mode = modes.add_parser(name, help=text)
        mode.add_argument("--facts", required=True, metavar="DIR")
        mode.add_argument("--today", required=True, type=datetime.date.fromisoformat, metavar="YYYY-MM-DD")
        mode.add_argument("--repo", default=REPO, metavar="DIR")
        if name == "repaired":
            mode.add_argument("--packages", required=True, metavar="FILE")
        if name == "decide":
            mode.add_argument("--told", required=True, metavar="FILE")
            mode.add_argument("--output", required=True, metavar="FILE")


class _Other(Facts):
    """The facts of the watch, about another image."""

    def __init__(self, facts, documents):
        super().__init__(facts.directory, facts.today, facts.repo)
        self.documents = documents

    def json(self, name):
        return copy.deepcopy(self.documents[name]) if name in self.documents else super().json(name)


def _moved(facts, packages):
    """``packages`` with the Kubernetes that the node track gives the image. FactError."""
    for each in node_track.updates(facts, "upstream.json")[0]:
        if each["name"] == "kubernetes":
            version = ".".join(map(str, bumps.parse(each["to"])))
            packages = dict(packages, **{name: version + "-0" for name in node_track.PINNED if name in packages})
    return packages


def _with(facts, image):
    """The facts for the packages ``image``. FactError."""
    packages = _moved(facts, image["packages"])
    documents = {"advisories-shipped.json": dict(image, packages=packages)}
    try:
        documents["advisories-osv-kernel.json"] = guest_escapes.of_kernel(
            facts.json("advisories-osv-kernel.json"), packages["kernel-core"])
    except (FactError, KeyError, TypeError):
        pass        # it is about another kernel then, and that cannot be checked
    return _Other(facts, documents)


def _found(facts):
    return [{"advisory": advisory, "of": name, "waits": None}
            for advisory, name in advisories.look(facts)[2].items()]


def repaired(facts, image):
    """_found(), with what waits. FactError."""
    found = _found(facts)
    _, _, still, unread = advisories.look(_with(facts, image))
    for each in found:
        if each["of"] in unread:
            each["waits"] = "nobody could check %s in main's newest image" % each["of"]
        elif each["advisory"] in still:
            each["waits"] = "main's newest image has no repair of it, and no version that the node track may " \
                "take now has one"
    return found


def _coming(facts, latest):
    """The releases with a new system image between ``latest`` and the next one. FactError."""
    listed = candidates.entries(cluster_patches.load(facts.repo_path(cluster_patches.RELEASES)))[0]
    if versions.release_key(latest) is None:
        raise FactError("the Latest release has no version")
    known = set(listed) | set(facts.json("tags.json"))
    return [version for version in candidates.on_its_way(latest, known, listed)
            if version not in listed or listed[version].kind == "node"]


def _decide(facts, told):
    if abs((facts.today - datetime.date.fromisoformat(told["day"])).days) > 1:
        raise FactError("the watch looked on %s: start it again, and not this job alone" % told["day"])
    policy = facts.repo_path(POLICY)
    return critical.decide(
        told["advisories"], facts.json("runs.json"), facts.json("pulls.json"),
        _coming(facts, facts.json("latest.json")), load_critical_advisories(policy), load_node_track(policy))


def run(args):
    facts = Facts(args.facts, args.today, args.repo)
    try:
        if args.mode == "decide":
            action, found, lines = _decide(facts, read_file(args.told, dict))
            print(verdict.markdown([(TITLE, [], lines)]))
            with open(args.output, "w", encoding="utf-8") as fh:
                json.dump({"action": action, "advisories": critical.written(found),
                           "name": critical.RUN_NAME + critical.written(found)}, fh)
        else:
            found = _found(facts) if args.mode == "found" else repaired(facts, read_file(args.packages, dict))
            print(json.dumps(found))
    except (FactError, PolicyError, PinError) as exc:
        error(str(exc))
        return 1
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        error("the facts are not in the known format: %r" % exc)
        return 1
    return 0
