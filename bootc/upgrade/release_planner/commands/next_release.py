# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether a new release may be built while another one is on its way (k4all#255).

On its way is a final release that is newer than Latest and that releases.yaml does
not block: a candidate that waits for its promotion, or a tag that is not published
yet. Only one may be. So the new release waits, or its own releases.yaml says that
it takes the other one over, or has its repair (release_planner/candidates.py).

With --tag it answers for the build of that tag, before anything is built. A
release that is published already, a rehearsal of a patch and an exit patch always pass.

Without --tag it answers for a pull request: for each release that releases.yaml
prepares, which is one with no tag that is newer than Latest and not blocked. The
build of a tag answers for a release that has one.

A patch of the stream before a minor that was given up comes from a branch, and has
rules of its own (release_planner/older_stream.py). So a minor, and a rehearsal of one,
waits until the Latest release has these rules.

A minor has the number vX.Y.0. So a release with another number is refused before all other
questions when it would open a stream, and a patch with an image of its own when it ships a
change whose fragment says `class: minor`, also one that a release deleted which never came
out. For a cluster patch `classify --track cluster` answers that.

A release also has to bring the k4all-operator that its tree pins, by name: `main` may
pin a new one before the release that brings it to the clusters.

The facts are of `promote-facts.sh DIR next`. Exit 1 when a release may not be
built, and when a fact is missing.
"""

import datetime
import re

from release_planner import (REPO, candidates, cluster_patches, error, fragments, older_stream,
                             promotion, versions, warning)
from release_planner.facts import FactError, Facts
from release_planner.policy import MANIFEST, PolicyError, load_components

HELP = "tell whether a new release may be built while another one waits"
REHEARSAL = re.compile(r"(v\d+\.\d+\.0)-.+")


def add_arguments(parser):
    parser.add_argument("--facts", required=True, metavar="DIR")
    parser.add_argument("--tag", metavar="VERSION",
                        help="the tag that is built (default: what releases.yaml prepares)")
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the tree with releases.yaml (default: this one)")


def minors_in(facts, latest, entry):
    """The pull requests of `class: minor` that a release with this Entry ships. FactError: a
    class that nobody can read is not the one of a patch."""
    if not entry or entry.kind == "cluster":
        return []
    found = facts.json("fragments.json")
    try:
        if found["latest"] != latest:
            raise FactError("fragments.json is not about %s" % latest)
        return [fragments.number_of(each["path"]) for each in found["fragments"]
                if fragments.parse(each["text"], each["path"]).release_class == "minor"]
    except fragments.FragmentError as exc:
        raise FactError("the classes of the changes that it ships: %s. Put that file back with a class"
                        % exc) from None
    except (KeyError, TypeError, AttributeError) as exc:
        raise FactError("the classes of the changes that it ships: %s" % exc) from None


def look(args):
    """([(version, [Problem], what to compare by hand)], {version: Entry},
    the releases whose own build answers). version: None for what is wrong when no release
    is prepared. FactError."""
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

    both = candidates.wrongly_given_up(latest.tag, listed, before)
    if both and not asked:
        asked = [None]
    both += [candidates.only_one(asked)] if len(asked) > 1 else []

    def answer(version):
        if version is None:
            return version, both, []
        by_hand = candidates.compare_by_hand(version, listed, before) + \
            candidates.while_latest_is_blocked(version, latest.tag, listed)
        if version in published:
            return version, [], by_hand
        # What is wrong with the other ones that it asks about is in ``both``.
        alone = {tag: entry for tag, entry in listed.items()
                 if tag == version or tag not in asked}
        # The other questions are about a release with the right number.
        minors = minors_in(facts, latest.tag, listed.get(version)) \
            if versions.release_key(version) > latest.key else []
        found = both + (candidates.is_no_patch(version, latest.tag, tags, listed, minors) or
                        candidates.problems(version, latest.tag, tags, alone, before, published) +
                        candidates.missing_operator(version, latest.tag, doc, operator))
        if version in listed and listed[version].minor and versions.release_key(version) > latest.key:
            found += filter(None, [older_stream.too_early(
                version, latest.tag, older_stream.read_rules(facts, latest.tag))])
        if found or versions.release_key(version) < latest.key:     # an exit patch
            return version, found, by_hand
        wrong, look_at = older_stream.look(facts, "branch.json", version, latest.tag, listed)
        return version, wrong, by_hand + look_at

    return [answer(version) for version in asked], listed, [
        version for version in coming if version in tags and version not in published]


def rehearsal(args):
    """The exit code for a tag that is no final release."""
    print("%s is not a final release: it never becomes Latest, and waits for none" % args.tag)
    minor = REHEARSAL.fullmatch(args.tag)
    if not minor:
        return 0
    facts = Facts(args.facts, datetime.date.today(), args.repo)
    latest = promotion.the_latest(promotion.read_releases(facts))
    if versions.release_key(minor[1]) < latest.key:
        return 0
    early = older_stream.too_early(minor[1], latest.tag, older_stream.read_rules(facts, latest.tag))
    if early:
        error(candidates.advice(args.tag, early, True))
    return 1 if early else 0


def run(args):
    try:
        if args.tag and versions.release_key(args.tag) is None:
            return rehearsal(args)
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
            print("%s\n" % ("%s has to wait, or to take another release over:" % version if version
                            else "The list `givenUp` of releases.yaml is wrong:"))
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
