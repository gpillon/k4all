# SPDX-License-Identifier: GPL-3.0-or-later
"""Which candidate becomes the Latest release (k4all#254). Used by `promote`
and `promoted`.

A candidate is a published release with a final name (vX.Y.Z), newer than
Latest, that GitHub shows as a prerelease. A version with a suffix (-rc.1) is a
rehearsal: it is never promoted, whatever GitHub shows.

Facts, written by bootc/upgrade/promote-facts.sh. TAG is each published
prerelease with a final name:

  releases.json            gh release list --json
                           tagName,isDraft,isPrerelease,isLatest,publishedAt
  tags.json                every tag that begins with v, a list of texts
  TAG/release.json         {"assets": [{name, state, digest}]}, as GitHub's API
                           gives them for the release
  TAG/results/CHECK.json   the check results that the build of TAG left; the
                           directory is empty when it left none

The check result
----------------
One JSON file for each check of the published artifacts, named after it:

  {"check": "vm-sync",
   "version": "v2.8.1",
   "result": "passed",
   "assets": {"upgrade-graph.json": "sha256:<64 hex digits>", ...},
   "run": "https://github.com/gpillon/k4all/actions/runs/<id>"}

  check     one of CHECKS, `lab`, or another one: a red result counts for every
            class
  version   the tag of the candidate
  result    `passed` is the only green word. Any other text is red, and shown
  assets    every asset of the release, with the digest that GitHub's API gave
            before the check downloaded anything. The check has to compare what
            it downloads with it. promotion.json does not count
  run       the run to look at

The writer is the build of the tag (build.yaml), on a hosted runner: the job
that ends a check writes the file, also when the check failed or was cancelled,
and uploads it as the artifact check-result-CHECK of that run. A file that is
missing, cannot be read, or is about other assets is never green.

The record of a promotion
-------------------------
promote-release.sh leaves an asset promotion.json on the release before it
changes anything: {"version", "time", "run", "assets"}. A candidate that has it
was promoted before and taken back, or its promotion stopped halfway. The
schedule cannot tell which, and never promotes it; a dispatch by name does. That
the asset is there is all that counts, so a person who promotes by hand can
leave any file of that name. It is on the release because it then lasts as long
as the release, everybody can see it, and nobody needs another permission: a
workflow's artifact expires, and the release's text is edited by people.
"""

import collections
import datetime
import os
import re

from release_planner import cluster_patches, versions
from release_planner.facts import FactError

TITLE = "Promotion"

# What starts a run. Only a dispatch that is no dry run is `dispatch`.
SCHEDULE, DISPATCH, DRY_RUN = KINDS = ("schedule", "dispatch", "dry-run")
# From the publication to the first promotion that nobody asked for by hand.
WAIT = datetime.timedelta(hours=24)

# Which class needs a green result of the lab. k4all#259 replaces this table with
# the real rule (which components moved). Until then every class needs it: a
# release never becomes Latest without the lab because nobody could tell.
NEEDS_LAB = {"cluster": True, "node": True}
LAB = "lab"

# The other checks that a class needs, and what each one tests. k4all#255 has
# its place in checks_of(): a release that takes over a candidate of another
# class needs the checks of both classes.
CHECKS = {
    "cluster": {
        "kind-e2e": "the operator's end-to-end test, with the published manifest",
        "vm-sync": "the sync of the published manifest, on a node in a VM",
    },
    "node": {
        "kind-e2e": "the operator's end-to-end test, with the published manifest",
        "vm-test": "a fresh install and the hops, from the published ISOs",
    },
}
# What nodes and people read from the Latest release.
NEEDED_ASSETS = {
    "cluster": ("k4all-bridge.sh", "k4all-release.yaml", "upgrade-graph.json"),
    "node": ("k4all-bridge.sh", "upgrade-graph.json"),
}
GRAPH = "upgrade-graph.json"
RECORD = "promotion.json"
PASSED = "passed"
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")

Release = collections.namedtuple("Release", "tag key draft prerelease latest published")
# kind: cluster or node. why: why no cluster may take it, or None.
Entry = collections.namedtuple("Entry", "kind minor why")


def checks_of(entry):
    """{check: what it tests} that the candidate of ``entry`` needs."""
    needed = dict(CHECKS[entry.kind])
    if NEEDS_LAB[entry.kind]:
        needed[LAB] = "the release on several nodes, in a lab"
    return needed


# --- the facts ------------------------------------------------------------------
def read_releases(facts):
    """[Release], those with a final name and the rehearsals. key is None for a
    rehearsal and for the release of something else."""
    try:
        releases = []
        for row in facts.json("releases.json"):
            flags = row["isDraft"], row["isPrerelease"], row["isLatest"]
            if not all(isinstance(flag, bool) for flag in flags):
                raise TypeError
            releases.append(Release(row["tagName"], versions.release_key(row["tagName"]), *flags,
                                    published=row["publishedAt"]))
        return releases
    except (KeyError, TypeError, AttributeError):
        raise FactError("releases.json is not the output of `gh release list`") from None


def the_latest(releases):
    marked = [entry for entry in releases if entry.latest]
    if len(marked) != 1:
        raise FactError("releases.json has %d Latest releases, not one" % len(marked))
    if marked[0].key is None:
        raise FactError("the Latest release %s is not a final k4all release" % marked[0].tag)
    return marked[0]


def read_tags(facts, *known):
    """The tags. ``known``: releases, so their tags have to be there."""
    tags = facts.json("tags.json")
    if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
        raise FactError("tags.json is not a list of tags")
    gone = [entry.tag for entry in known if entry.tag not in tags]
    if gone:
        raise FactError("tags.json does not have the tag of the release %s" % ", ".join(gone))
    return tags


def time_of(text):
    """The ISO 8601 time ``text``, which says its time zone. ValueError."""
    time = datetime.datetime.fromisoformat(text)
    if time.tzinfo is None:
        raise ValueError("%r has no time zone" % text)
    return time.astimezone(datetime.timezone.utc)


def published_at(release):
    try:
        return time_of(release.published)
    except (TypeError, ValueError):
        raise FactError("the time when %s was published, %r"
                        % (release.tag, release.published)) from None


def read_entries(facts):
    """({version: Entry} of releases.yaml, why it cannot use other entries)."""
    try:
        doc = cluster_patches.load(facts.repo_path(cluster_patches.RELEASES))
    except ValueError as exc:
        raise FactError(str(exc)) from None
    normalize = versions.tool().normalize_version
    entries = {}
    for row in doc["releases"]:
        version = normalize(row["version"])
        minor = row.get("kind") == "minor" or versions.tool().parse_version(version)[2] == 0
        entries[version] = Entry("node", minor,
                                 "%s is blocked" % version if row.get("blocked") else None)
    patches, problems = cluster_patches.read(doc)
    entries.update({patch.version: Entry("cluster", False, patch.withdrawn())
                    for patch in patches})
    return entries, problems


def digests(release, name):
    """({asset: sha256} of a release as GitHub's API gives it, whether it has the
    record of a promotion, which is not one of them). FactError."""
    try:
        assets, recorded = {}, False
        for asset in release["assets"]:
            if asset["name"] == RECORD:     # in any state: its upload had begun
                recorded = True
                continue
            if asset["state"] != "uploaded" or not DIGEST.fullmatch(asset["digest"] or ""):
                raise FactError("%s: the asset %s is not uploaded, or has no sha256"
                                % (name, asset["name"]))
            assets[asset["name"]] = asset["digest"]
        return assets, recorded
    except (KeyError, TypeError, AttributeError):
        raise FactError("%s is not a release of GitHub's API" % name) from None


# --- the decision -----------------------------------------------------------------
def other_assets(tested, assets):
    """The names of the assets that are not the same in both."""
    return sorted(name for name in (set(tested) | set(assets)) - {RECORD}
                  if tested.get(name) != assets.get(name))


def why_not_green(check, version, result, assets):
    """Why the check result does not count as green, or None. FactError."""
    if not (isinstance(result, dict)
            and all(isinstance(result.get(key), str)
                    for key in ("check", "version", "result", "run"))
            and isinstance(result.get("assets"), dict)):
        raise FactError("the result of the check %s is not in the format of a check result"
                        % check)
    if (result["check"], result["version"]) != (check, version):
        return "the result of the check %s is the one of %s for %s" % (
            check, result["check"], result["version"])
    if result["result"] != PASSED:
        return "the check %s is not green: %s (%s)" % (check, result["result"], result["run"])
    other = other_assets(result["assets"], assets)
    if other:
        return "the check %s did not test the assets that are published now: %s" % (
            check, ", ".join(other))
    return None


def _results(facts, version):
    """The names of the checks with a result."""
    try:
        names = os.listdir(os.path.join(facts.directory, version, "results"))
    except OSError:
        raise FactError("the results of %s: their fetch failed, see the log of the run"
                        % version) from None
    return {os.path.splitext(name)[0] for name in names}


def read_results(facts, version, entry, assets):
    """(red reasons, the reasons for what has no result yet, lines) of the
    candidate."""
    red = ["%s has no asset %s" % (version, asset)
           for asset in NEEDED_ASSETS[entry.kind] if asset not in assets]
    missing, lines, needed, found = [], [], checks_of(entry), _results(facts, version)
    for check in sorted(set(needed) | found):
        if check not in found:
            missing.append("%s %s no result of the check %s (%s)" % (
                version, "is waiting for a lab: it has" if check == LAB else "has",
                check, needed[check]))
            continue
        try:
            result = facts.json("%s/results/%s.json" % (version, check))
            why = why_not_green(check, version, result, assets)
        except FactError as exc:
            why = "could not check: %s" % exc
        if why:
            red.append(why)
        else:
            lines.append("%s: %s (%s)" % (check, result["result"], result["run"]))
    return red, missing, lines


def _refused(name, releases, latest, entries, tags):
    """Why the release that the maintainer names is no candidate, or None."""
    if versions.release_key(name) is None:
        if name.startswith("v") and versions.tool().is_version(name) and name == name.strip():
            return "%s is a rehearsal, by its suffix: a rehearsal is never promoted" % name
        return "%r is not a release: give its tag, vX.Y.Z" % name
    entry = next((entry for entry in releases if entry.tag == name), None)
    if entry is None:
        return "%s has no GitHub release%s" % (
            name, ": its release job did not end, or it failed" if name in tags else "")
    if entry.draft:
        return "%s is still a draft: its release job did not publish it" % name
    if entry.key < latest.key:
        return ("%s is older than the Latest release %s: releases go up in version order "
                "(ADR-0010)" % (name, latest.tag))
    if name in entries and entries[name].why:
        return "%s: it is never promoted" % entries[name].why
    return None


def _above(latest, releases, entries, tags):
    """(the published releases newer than Latest that are not blocked, lines
    about everything else that is newer)."""
    newer = sorted((entry for entry in releases
                    if entry.key and entry.key > latest.key and not entry.draft),
                   key=lambda entry: entry.key)
    blocked = {entry.tag: entries[entry.tag].why for entry in newer
               if entry.tag in entries and entries[entry.tag].why}
    lines = ["%s: it is not promoted" % why for why in blocked.values()]
    published = {entry.tag for entry in releases if not entry.draft}
    for tag in sorted(filter(versions.release_key, tags), key=versions.release_key):
        if versions.release_key(tag) > latest.key and tag not in published:
            lines.append("%s is tagged and has no published release" % tag)
    tool = versions.tool()
    for entry in releases:
        if entry.key is None and entry.tag.startswith("v") and tool.is_version(entry.tag) \
                and tool.parse_version(entry.tag) > latest.key:
            lines.append("%s is a rehearsal and is never promoted" % entry.tag)
    return [entry for entry in newer if entry.tag not in blocked], lines


def _decide(facts, name, kind, now, decision):
    """Fills ``decision``. True for a candidate that nothing but a red reason
    keeps from its promotion."""
    red, lines = decision["red"], decision["lines"]
    # A person who names a release has decided what the schedule must not.
    asked = bool(name) and kind != SCHEDULE
    if kind == DISPATCH and not name:
        red.append("name the release to promote, by its tag")
        return False
    releases = read_releases(facts)
    latest = the_latest(releases)
    decision["latest"] = latest.tag
    tags = read_tags(facts, latest)
    entries, problems = read_entries(facts)
    if name == latest.tag:
        lines.append("%s is already the Latest release" % name)
        return False
    waiting, others = _above(latest, releases, entries, tags)
    lines += others
    refused = _refused(name, releases, latest, entries, tags) if name else None
    if refused:
        red.append(refused)
        return False
    # Published by hand, or taken back from Latest: nobody can tell here
    # whether nodes should have it.
    lost = [entry.tag for entry in waiting if not entry.prerelease]
    if lost:
        red.append("%s is newer than the Latest release %s, and is neither a prerelease nor "
                   "Latest: block it in releases.yaml, or make it Latest by hand"
                   % (" and ".join(lost), latest.tag))
        return False
    if not waiting:
        lines.append("The Latest release is %s, and no candidate waits" % latest.tag)
        return False
    if len(waiting) > 1:
        red.append("%s are both candidates, and only one may wait: the newer one has the content "
                   "of the older one, so block the older one in releases.yaml"
                   % " and ".join(entry.tag for entry in waiting))
        return False
    (candidate,) = waiting
    version = decision["version"] = candidate.tag
    read_tags(facts, candidate)
    published = published_at(candidate)
    lines.append("The candidate is %s, published on %s. The Latest release is %s"
                 % (version, published.date(), latest.tag))
    release = "%s/release.json" % version
    assets, decision["recorded"] = digests(facts.json(release), release)
    if decision["recorded"]:
        before = "%s was promoted before (it has the asset %s)" % (version, RECORD)
        if not asked:
            red.append("%s, and was taken back, or that promotion stopped halfway: a human "
                       "decides. Set `blocked: true` for it in releases.yaml on main. Or, to make "
                       "it Latest: gh workflow run promotion.yaml -f version=%s -f dry_run=false"
                       % (before, version))
            return False
        lines.append(before + ". It goes on because it was asked for by name")
    newer = [tag for tag in tags if (versions.release_key(tag) or candidate.key) > candidate.key]
    if newer:
        red.append("%s is tagged, and is newer than %s: it has the content of %s and is promoted "
                   "in its place. Block %s in releases.yaml"
                   % (max(newer, key=versions.release_key), version, version, version))
    if version not in entries:
        red.append("releases.yaml on main has no entry for %s that can be used%s"
                   % (version, " (%s)" % "; ".join(problems) if problems else ""))
        return False
    decision["assets"] = assets
    results, missing, said = read_results(facts, version, entries[version], assets)
    red += results
    lines += said
    if entries[version].minor and not asked:
        # Not red, also when a check did not run yet: nobody has to repair it.
        lines.append("%s is a minor, and a minor waits for the maintainer: start the promotion by "
                     "hand" % version)
        lines += missing
        return False
    red += missing
    if kind != DISPATCH and now < published + WAIT:
        red.append("%s was published less than %d hours ago: it may be promoted from %s UTC on. A "
                   "dispatch with dry_run=false does not wait"
                   % (version, WAIT.total_seconds() / 3600,
                      (published + WAIT).strftime("%Y-%m-%d %H:%M")))
    return True


def decide(facts, name, kind, now):
    """The decision, as `promote` writes it. ``name``: the release that is asked
    for, or empty for the candidate that waits. ``kind``: one of KINDS. ``now``:
    the time, with its time zone. A fact that is missing is a red reason, never
    "nothing to promote"."""
    decision = {"action": "stay", "version": None, "latest": None, "recorded": False,
                "assets": {}, "red": [], "lines": []}
    ready = False
    try:
        ready = _decide(facts, name, kind, now, decision)
    except FactError as exc:
        decision["red"].append("could not check: %s" % exc)
    if not decision["red"]:
        decision["action"] = "promote" if ready else "nothing"
    if decision["action"] != "promote":
        decision["assets"] = {}
    return decision


def section(decision):
    """The decision as a section of a verdict."""
    version = decision["version"]
    title = {"promote": "promote %s" % version,
             "stay": "%s stays a prerelease" % version if version else "nothing is promoted",
             "nothing": "nothing to promote"}[decision["action"]]
    return "%s: %s" % (TITLE, title), decision["red"], decision["lines"]
