# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether a new release may be built while another one is on its way (k4all#255).

On its way is a final release that is newer than Latest and that releases.yaml does
not block: a candidate that waits for its promotion, or a tag that is not published
yet. Only one may be. So the new release waits, or its own releases.yaml says that
it takes the other one over, or has its repair (release_planner/candidates.py).

With --tag it answers for the build of that tag, before anything is built. A
release that is published already, a rehearsal and an exit patch always pass.

Without --tag it answers for a pull request: for each release that releases.yaml
prepares, which is one with no tag that is newer than Latest and not blocked. The
build of a tag answers for a release that has one.

It also has to bring the k4all-operator that its tree pins, by name: `main` may pin a
new one before the release that brings it to the clusters.

The facts are of `promote-facts.sh DIR next`. Exit 1 when a release may not be
built, and when a fact is missing.
"""

import datetime

from release_planner import REPO, candidates, cluster_patches, error, promotion, versions
from release_planner import warning
from release_planner.facts import FactError, Facts
from release_planner.policy import MANIFEST, PolicyError, load_components

HELP = "tell whether a new release may be built while another one waits"


def add_arguments(parser):
    parser.add_argument("--facts", required=True, metavar="DIR")
    parser.add_argument("--tag", metavar="VERSION",
                        help="the tag that is built (default: what releases.yaml prepares)")
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the tree with releases.yaml (default: this one)")


def look(args):
    """([(version, [Problem], what to compare by hand)], {version: Entry}, the
    releases whose own build answers). FactError."""
    facts = Facts(args.facts, datetime.date.today(), args.repo)
    releases = promotion.read_releases(facts)
    latest = promotion.the_latest(releases)
    tags = promotion.read_tags(facts, latest)
    listed, _, broken = promotion.read_entries(facts)
    if broken:
        raise FactError("releases.yaml: %s" % "; ".join(broken))
    published = {release.tag for release in releases if not release.draft}
    coming = candidates.on_its_way(latest.tag, listed, listed)
    asked = [args.tag] if args.tag else [version for version in coming if version not in tags]
    before = promotion.was_latest(facts, releases, latest)

    try:
        doc = cluster_patches.load(facts.repo_path(cluster_patches.RELEASES))
        operator = load_components(facts.repo_path(MANIFEST))["k4all-operator"]["version"]
    except (PolicyError, KeyError, TypeError) as exc:
        raise FactError("the k4all-operator of the release manifest: %r" % exc) from None

    both = [candidates.only_one(asked)] if len(asked) > 1 else []

    def reasons(version):
        if version in published:
            return []
        # What is wrong with the other ones that it asks about is in ``both``.
        alone = {tag: entry for tag, entry in listed.items()
                 if tag == version or tag not in asked}
        return both + candidates.problems(version, latest.tag, tags, alone, before, published) + \
            candidates.missing_operator(version, latest.tag, doc, operator)

    return [(version, reasons(version), candidates.compare_by_hand(version, listed, before))
            for version in asked], listed, [
                version for version in coming if version in tags and version not in published]


def run(args):
    if args.tag and versions.release_key(args.tag) is None:
        print("%s is not a final release: it never becomes Latest, and waits for none" % args.tag)
        return 0
    try:
        found, listed, others = look(args)
    except FactError as exc:
        error("could not check which release is on its way: %s" % exc)
        return 1
    red = [candidates.advice(version, problem, bool(args.tag))
           for version, problems, _ in found for problem in problems]
    for reason in dict.fromkeys(red):       # two versions can have one in common
        error(reason)
    for version, problems, by_hand in found:
        if problems:
            print("%s has to wait, or to take another release over:\n" % version)
            print("".join("- %s\n" % candidates.advice(version, problem, bool(args.tag))
                          for problem in problems))
            continue
        taken = [old for old, entry in listed.items() if entry.next == version]
        print("%s may be built%s" % (version, "".join(
            ". It %s %s" % ("takes over" if listed[old].field == candidates.TAKEN_OVER
                            else "repairs", old) for old in taken)))
        for text in by_hand:
            print("\n%s" % text)
            warning("Compare by hand", text)
    if not args.tag:
        for version in others:
            print("%s is tagged already: the build of its tag answers" % version)
        if not found and not others:
            print("releases.yaml prepares no release")
    return 1 if red else 0
