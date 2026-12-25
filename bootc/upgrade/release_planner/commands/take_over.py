# SPDX-License-Identifier: GPL-3.0-or-later
"""Lets a new release take the place of the one that is on its way (k4all#255): for
the release bot, in the pull request that brings the new release. A person writes
the same two lines by hand.

VERSION is the new release, which releases.yaml lists already. In releases.yaml

  - each release that is on its way gets `blocked: true` and `takenOverBy: VERSION`,
    or `fixedBy: VERSION` with --failed;
  - one that is blocked and does not say which release follows it gets `fixedBy:
    VERSION`: somebody blocked it because it failed, and did not know the number yet;
  - one that was taken over by a minor that was given up names VERSION in its place.

It never blocks a release that was Latest, also when that was taken back: clusters
have it, so a human decides. It never blocks a minor, and takes no entry out. It
deletes nothing.

The facts are of `promote-facts.sh DIR next`. Exit 0 when releases.yaml is right
now, also when there was nothing to do. Exit 1, and nothing written, when VERSION
cannot take over what waits, or a fact is missing.
"""

import datetime

from release_planner import REPO, candidates, cluster_patches, error, promotion, versions
from release_planner.facts import FactError, Facts
from release_planner.manifest_edit import EditError
from release_planner.releases_edit import block

HELP = "block the release that waits, because a new one takes its place"


def add_arguments(parser):
    parser.add_argument("version", metavar="VERSION")
    parser.add_argument("--facts", required=True, metavar="DIR")
    parser.add_argument("--failed", action="append", default=[], metavar="TAG",
                        help="this one failed its tests, and VERSION has the repair")
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the tree with releases.yaml (default: this one)")


def _of(facts, version, failed):
    """The new text of releases.yaml, and {release that it blocks: field}.
    FactError, EditError."""
    import yaml
    releases = promotion.read_releases(facts)
    latest = promotion.the_latest(releases)
    tags = promotion.read_tags(facts, latest)
    listed, _, broken = promotion.read_entries(facts)
    if broken:
        raise FactError("releases.yaml: %s" % "; ".join(broken))
    before = promotion.was_latest(facts, releases, latest)
    key = versions.release_key
    if key(version) is None or version not in listed or key(version) <= key(latest.tag):
        raise FactError("releases.yaml lists no release %s that is newer than the Latest release %s"
                        % (version, latest.tag))
    tagged = {tag for tag in tags if key(tag) and key(latest.tag) < key(tag) < key(version)}
    waiting = candidates.on_its_way(latest.tag, tagged, listed)
    fields = {}
    for old in sorted(tagged, key=key):
        if key(old)[2] == 0:
            continue        # a minor: what to do is in its Problem
        if old in waiting:
            fields[old] = candidates.REPAIRED if old in failed else candidates.TAKEN_OVER
        elif old not in before and listed[old].next != version \
                and candidates.ends(old, tagged, listed):
            fields[old] = (candidates.REPAIRED if old in failed or not listed[old].field
                           else listed[old].field)
    wrong = [old for old in fields if old in before]
    if wrong:
        raise FactError("%s was Latest before, so clusters can have it: only a human blocks it"
                        % wrong[0])
    unknown = sorted(set(failed) - set(fields))
    if unknown:
        raise FactError("%s is not on its way" % " and ".join(unknown))
    with open(facts.repo_path(cluster_patches.RELEASES), encoding="utf-8") as fh:
        text = fh.read()
    for old, field in fields.items():
        text = block(text, old, field, version)
    after, _ = candidates.entries(yaml.safe_load(text))
    left = candidates.problems(version, latest.tag, tags, after, before,
                               {release.tag for release in releases if not release.draft})
    if left:
        raise FactError("; ".join(candidates.advice(version, problem, False) for problem in left))
    return text, fields


def run(args):
    facts = Facts(args.facts, datetime.date.today(), args.repo)
    try:
        text, fields = _of(facts, args.version, args.failed)
    except (FactError, EditError) as exc:
        error("%s takes nothing over: %s" % (args.version, exc))
        return 1
    if not fields:
        print("nothing is on its way before %s" % args.version)
        return 0
    with open(facts.repo_path(cluster_patches.RELEASES), "w", encoding="utf-8") as fh:
        fh.write(text)
    for old, field in fields.items():
        print("%s: blocked, `%s: %s`" % (old, field, args.version))
    return 0
