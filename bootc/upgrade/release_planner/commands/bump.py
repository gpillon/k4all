# SPDX-License-Identifier: GPL-3.0-or-later
"""The updates of the pinned components, in line and out of line.

Reads the bump policy, the release manifest and the upstream versions that
bootc/upgrade/fetch-upstream.py wrote, and prints a JSON object:

    inLine     [{group, lab, track, updates}]: what may ship by itself. A
               group moves whole or not at all: a part whose newer versions are
               all out of line, or too young, keeps the other parts back.
               track: cluster, or node for a pin of the Containerfile. Such
               an update has since too: the date of the oldest version of its
               line that is newer than the pin.
    outOfLine  [update + {line, since, versions, why}]: what needs a human,
               one per newer line. since is the date of the first version of
               the line, so a new patch of it does not make it look new.
               versions are all of the line, young ones too. The holds are
               not applied here: the watch does it.
    notYet     [{name, group, from, to, released, notes, track, pins, why}]:
               too young, or kept back by another part of its group. Nothing
               to do. group is null for a version that is out of line too.
    errors     [{name, error}]: could not be checked. Never "no update".
    checked    [{name, version}]: the entries that were checked.
    notBumped  [{pin, version, why}]: the pins the policy never moves.

An update is {name, from, to, released, notes, lab, nodeImage, track, byHand,
pins} and, for a chart, app {from, to}. byHand is what else the pull request
needs, for an update that the cluster track leaves to a human, or null. pins is every place to edit, [{pin, from,
to}], with digest {from, to} for an image pinned by digest.

Rules: an update is out of line when it is a component minor or major, a
chart major, a new component upgrade path step, or a pin whose policy says
`line: none`. A version counts when it is at least 7 days old; its date is
the one of the project's GitHub release where the policy names one. The chart,
the tag in the registry and the images pinned by digest must be 7 days old too,
and one of them without a date is an error. The dates of a Helm index and of
ghcr.io are what the publisher wrote. What a manifest from GitHub is made of has
no date here.

Exit 1 when there is an error, with the output complete all the same.
"""

import datetime
import json
import os
import sys

from release_planner import REPO, bumps, error
from release_planner.facts import FactError, Facts
from release_planner.policy import (POLICY, PolicyError, load_not_bumped, load_pinned,
                                    load_policy, read_not_bumped)

HELP = "print the in-line and out-of-line updates of the pinned components"


def add_arguments(parser):
    parser.add_argument("--today", required=True, type=datetime.date.fromisoformat,
                        metavar="YYYY-MM-DD")
    parser.add_argument("--upstream", required=True, metavar="FILE",
                        help="the upstream versions (upstream.json)")
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the repository with the pins and the policy (default: this one)")


def decide(facts, upstream, now=()):
    """The updates, from the repository of ``facts`` and the file
    ``upstream`` of its directory. now: as for bumps.decide(). PolicyError, FactError."""
    policy = load_policy(facts.repo_path(POLICY))
    components = load_pinned(facts.repo_path)
    not_bumped = read_not_bumped(components, load_not_bumped(facts.repo_path(POLICY)))
    doc = facts.json(upstream)
    sources = doc.get("sources") if isinstance(doc, dict) else None
    if not isinstance(sources, dict):
        raise FactError("no sources in %s" % upstream)
    return dict(bumps.decide(policy, components, sources, facts.today, now),
                notBumped=not_bumped)


def run(args):
    directory, name = os.path.split(os.path.abspath(args.upstream))
    try:
        doc = decide(Facts(directory, args.today, args.repo), name)
    except (PolicyError, FactError) as exc:
        error(str(exc))
        return 1
    json.dump(doc, sys.stdout, indent=1, ensure_ascii=False)
    print()
    return 1 if doc["errors"] else 0
