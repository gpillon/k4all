# SPDX-License-Identifier: GPL-3.0-or-later
"""Which candidate becomes the Latest release (k4all#254). Used by `promote`
and `promoted`.

A candidate is a published release with a final name (vX.Y.Z), newer than
Latest, that GitHub shows as a prerelease. A version with a suffix (-rc.1) is a
rehearsal: it is never promoted, whatever GitHub shows.

Facts, written by bootc/upgrade/promote-facts.sh. TAG is each published
prerelease with a final name, LATEST the Latest release:

  releases.json            gh release list --json
                           tagName,isDraft,isPrerelease,isLatest,publishedAt
  tags.json                every tag that begins with v, a list of texts
  TAG/release.json, LATEST/release.json
                           {"assets": [{name, state, digest, created_at}]}, as
                           GitHub's API gives them for the release
  TAG/upgrade-graph.json   the graph that the release publishes
  TAG/results/CHECK.json   the check results that the build of TAG left, and the one of
                           its restore test; the directory is empty when there is none
  LATEST/records/          the records of its promotions, when it has any
  nodes-graph.json         the graph that nodes download now, from the address of the Latest
                           release. It is not there when nobody could download it
  TAG/lab/, and the manifests of TAG and LATEST
                           for the lab test: release_planner/lab_gate.py
  TAG/on-main.json         {"onMain": whether the commit of the tag is on main's own line}
  TAG/branch.json          for a patch of the stream before a minor that was given up. Both:
                           release_planner/older_stream.py
  approval/, TAG/commit.json
                           for the maintainer's yes to a minor:
                           release_planner/approval.py

The check result
----------------
One JSON file for each check of the published artifacts, named after it:

  {"check": "vm-sync",
   "version": "v2.8.1",
   "result": "passed",
   "assets": {"upgrade-graph.json": "sha256:<64 hex digits>", ...},
   "run": "https://github.com/gpillon/k4all/actions/runs/<id>",
   "reason": "<why it is red>"}

  check     one of CHECKS, or another one: a red result counts for every class.
            Not `lab`: a build cannot say what a lab did. That result is in the
            lab's own run, and in no other place (release_planner/lab_gate.py)
  version   the tag of the candidate
  result    `passed` is the only green word. Any other text is red, and shown
  assets    every asset of the release, with the digest that GitHub's API gave
            before the check downloaded anything. The check has to compare what
            it downloads with it. A record of a promotion does not count
  run       the run to look at
  reason    may be missing. Why the check is red, when its workflow can tell. Today
            that is "refused download: ADDRESS (ANSWER), ...": nothing else is wrong,
            and the failed jobs can start again (k4all#398)

The writer is the build of the tag (build.yaml), on a hosted runner: after the
checks its job check-results writes the file of each one (`check-results`,
results.py), also of one that failed, was cancelled or did not run, and uploads it
as the artifact check-result-CHECK of that run. `restore` alone has another writer,
restore-test.yaml (restore_test.py). The other check there is
lint-and-test: it tests the tag and no published file, and its assets only say
which release it belongs to. A file that is missing, cannot be read, or is about
other assets is never green.

The record of a promotion
-------------------------
promote-release.sh leaves an asset promotion-TIME.json on the release before it
changes anything: {"version", "time", "run", "assets"}. A person who promotes by
hand leaves promotion.json, and of that one only the name counts. A candidate
that has a record was promoted before and taken back, or its promotion stopped
halfway. The schedule cannot tell which, and never promotes it; a dispatch by
name does, and leaves another record.

A Latest release has to have the assets of its newest record. If not, a
promotion went wrong, and it stays red until somebody repairs it, whatever else
waits or is red. The same goes for the graph that nodes download: it is the one of the
Latest release, or it is red. When nobody could download it, that is neither red nor
green (`unseen` of verdict.py): an open issue stays, and no new one opens.

The record is on the release because it then lasts as long as the release,
everybody can see it, and nobody needs another permission: a workflow's artifact
expires, and the release's text is edited by people.
"""

import collections
import datetime
import hashlib
import os
import re

from release_planner import (approval, candidates, cluster_patches, code, lab_gate, older_stream,
                             restore_test, versions)
from release_planner.facts import FactError

TITLE = "Promotion"

# What starts a run. Only a dispatch that is no dry run is `dispatch`. `approved`: the
# job of approval.yaml, after somebody approved the release that it names.
SCHEDULE, DISPATCH, DRY_RUN, APPROVED = KINDS = ("schedule", "dispatch", "dry-run", "approved")
# From the publication to the first promotion that nobody asked for by hand.
WAIT = datetime.timedelta(hours=24)
# The day of the schedule, in UTC. A run can start late, and "Re-run" keeps the
# event of the first one: on Friday the first maintenance windows open.
THURSDAY = 3

# The checks that a class needs next to the lab (NEEDS_LAB of lab_gate.py), and
# what each one tests. Also for a release that took over a candidate of another
# class (k4all#255): its hop ends with the sync of its manifest, which has the pins
# of both.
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
NODES_GRAPH = "nodes-graph.json"
RECORD = re.compile(r"promotion(-[0-9TZ-]+)?\.json")
RECORD_BY_HAND = "promotion.json"
PASSED = "passed"
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")

Release = collections.namedtuple("Release", "tag key draft prerelease latest published")


def checks_of(version, entry):
    """{check: what it tests} that the candidate ``version`` of ``entry`` needs."""
    needed = dict(CHECKS[entry.kind])
    if restore_test.needed(version, entry.kind):
        needed[restore_test.CHECK] = restore_test.WHAT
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


def _blocks(doc):
    """{version: whether its own entry blocks it} of releases.yaml or of a
    published graph."""
    normalize = versions.tool().normalize_version
    return {normalize(row["version"]): bool(row.get("blocked"))
            for row in doc["releases"] + (doc.get("clusterPatches") or [])}


def read_entries(facts):
    """({version: candidates.Entry} of releases.yaml, the versions that it blocks or gives
    up, why it cannot use other entries)."""
    try:
        doc = cluster_patches.load(facts.repo_path(cluster_patches.RELEASES))
        blocked = {version for version, is_blocked in _blocks(doc).items() if is_blocked}
        entries, problems = candidates.entries(doc)
        blocked |= {version for version, entry in entries.items() if entry.given_up}
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise FactError("releases.yaml: %s" % exc) from None
    return entries, blocked, problems


def read_assets(facts, version):
    """({asset: sha256} of a release, as GitHub's API gives it; the names of the
    records of its promotions, oldest first). FactError."""
    name = "%s/release.json" % version
    return digests(facts.json(name), name)


def digests(release, name):
    """What read_assets returns, of a release that is named ``name`` in a
    message. FactError."""
    try:
        records = sorted((asset["created_at"], asset["name"]) for asset in release["assets"]
                         if RECORD.fullmatch(asset["name"]))    # in any state
        assets = {}
        for asset in release["assets"]:
            if RECORD.fullmatch(asset["name"]):
                continue
            if asset["state"] != "uploaded" or not DIGEST.fullmatch(asset["digest"] or ""):
                raise FactError("%s: the asset %s is not uploaded, or has no sha256"
                                % (name, asset["name"]))
            assets[asset["name"]] = asset["digest"]
        return assets, [record for _, record in records]
    except (KeyError, TypeError, AttributeError):
        raise FactError("%s is not a release of GitHub's API" % name) from None


def was_latest(facts, releases, latest):
    """The releases newer than ``latest`` that were Latest before, so that clusters
    can have them. FactError."""
    newer = [entry for entry in releases
             if entry.key and entry.key > latest.key and not entry.draft]
    return {entry.tag for entry in newer
            if not entry.prerelease or read_assets(facts, entry.tag)[1]}


def read_graph(facts, version, assets):
    """The blocks, as _blocks(), of the upgrade graph that the candidate
    publishes. FactError."""
    name = "%s/%s" % (version, GRAPH)
    graph = facts.json(name)
    with open(os.path.join(facts.directory, name), "rb") as fh:
        digest = "sha256:" + hashlib.sha256(fh.read()).hexdigest()
    if digest != assets[GRAPH]:
        raise FactError("%s is not the one that the release has now" % name)
    try:
        return _blocks(graph)
    except (KeyError, TypeError, AttributeError, ValueError):
        raise FactError("%s is not an upgrade graph" % name) from None


# --- the decision -----------------------------------------------------------------
def other_assets(tested, assets):
    """The names of the assets that are not the same in both."""
    return sorted(name for name in set(tested) | set(assets)
                  if tested.get(name) != assets.get(name) and not RECORD.fullmatch(name))


def why_not_green(check, version, result, assets):
    """Why the check result does not count as green, or None. FactError."""
    if not (isinstance(result, dict)
            and all(isinstance(result.get(key), str)
                    for key in ("check", "version", "result", "run"))
            and isinstance(result.get("assets"), dict)
            and isinstance(result.get("reason", ""), str)):
        raise FactError("the result of the check %s is not in the format of a check result"
                        % check)
    if (result["check"], result["version"]) != (check, version):
        return "the result of the check %s is the one of %s for %s" % (
            check, result["check"], result["version"])
    if result["result"] != PASSED:
        why = ": " + code(result["reason"]) if result.get("reason") else ""
        return "the check %s is not green: %s%s (%s)" % (
            check, result["result"], why, result["run"])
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
    """(red reasons, the reasons for what has no result yet, the green results
    [{check, result, run}]) of the candidate, from the build of its tag."""
    red = ["%s has no asset %s" % (version, asset)
           for asset in NEEDED_ASSETS[entry.kind] if asset not in assets]
    missing, green, needed, found = [], [], checks_of(version, entry), _results(facts, version)
    found -= {restore_test.CHECK} - set(needed)     # not of a release that does not need it
    for check in sorted((set(needed) | found) - set(lab_gate.CHECK.values())):
        if check not in found:
            missing.append("%s has no result of the check %s (%s)%s"
                           % (version, check, needed[check], "" if check != restore_test.CHECK else
                              ". %s starts it when the build of the tag has ended. By hand: %s"
                              % (restore_test.WORKFLOW, restore_test.by_hand(version))))
            continue
        try:
            result = facts.json("%s/results/%s.json" % (version, check))
            why = why_not_green(check, version, result, assets)
        except FactError as exc:
            why = "could not check: %s" % exc
        if why:
            red.append(why)
        else:
            green.append({key: result[key] for key in ("check", "result", "run")})
    return red, missing, green


def _refused(name, releases, latest, entries, tags):
    """Why the release that the maintainer names is no candidate, or None."""
    if versions.release_key(name) is None:
        if name.startswith("v") and versions.tool().is_version(name) and name == name.strip():
            return "%s is a rehearsal, by its suffix: a rehearsal is never promoted" % name
        return "%r is not a release: give its tag, vX.Y.Z" % name
    # A draft can have the tag of a published release. Not every token sees it.
    entry = min((entry for entry in releases if entry.tag == name),
                key=lambda entry: entry.draft, default=None)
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


def above(latest, releases, entries, tags, blocked_on_main):
    """(the published releases newer than Latest that are not blocked, lines
    about everything else that somebody may take for a candidate)."""
    newer = sorted((entry for entry in releases
                    if entry.key and entry.key > latest.key and not entry.draft),
                   key=lambda entry: entry.key)
    waiting = candidates.on_its_way(latest.tag, [entry.tag for entry in newer], entries)
    lines = ["%s: it is not promoted" % entries[entry.tag].why
             for entry in newer if entry.tag not in waiting]
    lines += ["%s is a prerelease older than the Latest release: it is not promoted" % entry.tag
              for entry in releases if entry.key and entry.key < latest.key and entry.prerelease
              and entry.tag not in blocked_on_main]
    published = {entry.tag for entry in releases if not entry.draft}
    for tag in sorted(filter(versions.release_key, tags), key=versions.release_key):
        if versions.release_key(tag) > latest.key and tag not in published:
            lines.append("%s is tagged and has no published release" % tag)
    tool = versions.tool()
    for entry in releases:
        if entry.key is None and entry.tag.startswith("v") and tool.is_version(entry.tag) \
                and tool.parse_version(entry.tag) > latest.key:
            lines.append("%s is a rehearsal and is never promoted" % entry.tag)
    return [entry for entry in newer if entry.tag in waiting], lines


def overtaken(candidate, releases, entries):
    """Why a newer release stops the candidate, or None. One that is not blocked is
    a second candidate, and is not looked for here. A minor that was given up stops none:
    older_stream.py has the rules for a patch of the stream before."""
    newer = [other for other in releases
             if other.key and other.key > candidate.key and not other.draft
             and not candidates.of_given_up_minor(other.tag, entries)]
    if not newer:
        return None
    return ("%s is published, is newer than %s, and never becomes Latest: %s does not either. "
            "Let the next release take it over (docs/releasing.md, \"One candidate at a time\")"
            % (max(newer, key=lambda other: other.key).tag, candidate.tag, candidate.tag))


def _from_a_branch(facts, version, latest, entries):
    """(red reasons, what a person looks at) of a patch of the stream before a minor that was
    given up. The build asked the same, and main can have changed."""
    wrong, look_at = older_stream.look(facts, "%s/branch.json" % version, version, latest, entries)
    return ["%s: %s. When that is not possible for %s, the next patch has the repair, and %s gets "
            "`fixedBy` (docs/releasing.md, \"Giving up a minor\")"
            % (problem.what, problem.edit, version, version) for problem in wrong], look_at


def _is_newer(tag, candidate):
    return (versions.release_key(tag) or candidate.key) > candidate.key


def _stopped_tag(candidate, tags, entries):
    """The line about a newer tag that has no release, or None. Its build stopped
    before it made anything: it does not take the candidate over, or main would
    block the candidate."""
    newer = candidates.on_its_way(candidate.tag, tags, entries)
    return newer and ("%s is tagged too, and its build does not go on while %s waits. After the "
                      "promotion re-run the failed jobs of that build" % (newer[-1], candidate.tag))


def _not_blocked_in(version, graph, blocked, latest, entries):
    """Why the candidate's own graph keeps it from its promotion, or None. The
    graph is as old as the candidate, and can lack a block that is newer. Or it
    blocks the Latest release: that one was promoted while the build ran, which
    took it for one that no cluster gets."""
    if graph.get(latest) and latest not in blocked:
        return ("the graph of %s blocks %s, which is the Latest release, and main does not block "
                "it: %s was built to take it over. Let the next release take %s over "
                "(docs/releasing.md, \"One candidate at a time\")"
                % (version, latest, version, version))
    late = sorted((other for other in blocked if graph.get(other) is False),
                  key=versions.release_key)
    if not late:
        return None
    gone = [other for other in late if other in entries and entries[other].given_up]
    if gone:
        return ("%s was built before %s was given up: its graph offers it to the nodes. Let the next "
                "release take %s over (docs/releasing.md, \"One candidate at a time\")"
                % (version, " and ".join(gone), version))
    names = " and ".join(late)
    return ("%s was built before %s %s blocked: its graph does not have the block, and it has the "
            "content of %s. Let the next release take %s over (docs/releasing.md, \"One candidate at "
            "a time\")" % (version, names, "were" if len(late) > 1 else "was", names, version))


def _request(facts, decision, published, known, by_hand, lab):
    """What a click stands for. ``known``: what else a person should read. ``by_hand``:
    what only a person can compare, which no test did either."""
    return approval.request_of(facts, decision["version"], decision["latest"], str(published.date()),
                               decision, [line for line in known if line not in by_hand],
                               by_hand + [line for line in lab.lines if line.startswith("NOT TESTED")])


def _decide(facts, name, kind, now, decision):
    """Fills ``decision``. True for a candidate that nothing but a red reason
    keeps from its promotion."""
    red, lines = decision["red"], decision["lines"]
    # A person who names a release has decided what the schedule must not. A click
    # approves a minor, and decides nothing else.
    asked = bool(name) and kind not in (SCHEDULE, APPROVED)
    if kind in (DISPATCH, APPROVED) and not name:
        red.append("name the release to promote, by its tag")
        return False
    releases = read_releases(facts)
    latest = the_latest(releases)
    decision["latest"] = latest.tag
    tags = read_tags(facts, latest)
    entries, blocked, problems = read_entries(facts)
    gone = [entry for entry in releases if entry.tag in entries and entries[entry.tag].given_up]
    red += ["%s: on main, %s" % (problem.what, problem.edit) for problem in
            candidates.wrongly_given_up(latest.tag, entries, was_latest(facts, gone, latest))]
    if name == latest.tag:
        lines.append("%s is already the Latest release" % name)
        return False
    waiting, others = above(latest, releases, entries, tags, blocked)
    lines += others
    refused = _refused(name, releases, latest, entries, tags) if name else None
    if refused:
        red.append(refused)
        return False
    # Published by hand, or taken back from Latest: nobody can tell here
    # whether nodes should have it.
    lost = [entry.tag for entry in waiting if not entry.prerelease]
    if lost:
        # Without a record it would look like a candidate that waits for a person.
        red.append("%s is newer than the Latest release %s, and is neither a prerelease nor "
                   "Latest. If somebody took it back: leave the record `%s` on it if it has none, "
                   "then gh release edit %s --prerelease, and %s (docs/releasing.md, \"Taking a "
                   "release back\"). If nobody did, make it Latest by hand"
                   % (" and ".join(lost), latest.tag, RECORD_BY_HAND, lost[0],
                      candidates.after_taking_back(lost[0])))
        return False
    if not waiting:
        lines.append("The Latest release is %s, and no candidate waits" % latest.tag)
        return False
    if len(waiting) > 1:
        # To block the older one now changes nothing in the graph of the newer.
        red.append("%s are both candidates, and only one may wait: the newer one was built "
                   "without a block of the older one, and its graph offers it. Let the next "
                   "release take both over (docs/releasing.md, \"One candidate at a time\")"
                   % " and ".join(entry.tag for entry in waiting))
        return False
    (candidate,) = waiting
    version = decision["version"] = candidate.tag
    read_tags(facts, candidate)
    published = published_at(candidate)
    lines.append("The candidate is %s, published on %s. The Latest release is %s"
                 % (version, published.date(), latest.tag))
    assets, records = read_assets(facts, version)
    by_hand = "gh workflow run promotion.yaml -f version=%s -f dry_run=false" % version
    if records:
        before = "%s was promoted before (it has the asset %s)" % (version, records[-1])
        if not asked:
            red.append("%s, and was taken back, or that promotion stopped halfway: a human "
                       "decides. If it was taken back: %s (docs/releasing.md, \"Taking a release "
                       "back\"). To make it Latest: %s, or by hand (docs/releasing.md, \"Cutting a "
                       "cluster patch\")"
                       % (before, candidates.after_taking_back(version), by_hand))
            return False
        lines.append(before + ". It goes on because it was asked for by name")
    red += filter(None, [overtaken(candidate, releases, entries)])
    lines += filter(None, [not red and _stopped_tag(candidate, tags, entries)])
    if version not in entries:
        red.append("releases.yaml on main has no entry for %s that can be used%s"
                   % (version, " (%s)" % "; ".join(problems) if problems else ""))
        return False
    # What the build of the candidate asked. This is main, which can have changed.
    once_latest = was_latest(facts, releases, latest)
    wrong, look_at = _from_a_branch(facts, version, latest.tag, entries)
    red += wrong
    compare = candidates.compare_by_hand(version, entries, once_latest)
    lines += compare + look_at
    # A minor waits for its own yes, and whoever asks for a release by its name said it.
    branch = None if asked or entries[version].minor else older_stream.needs_a_person(facts, version, entries)
    back = [] if asked or candidates.is_minor_after(version, latest.tag, entries) else \
        candidates.taken_back(version, entries, once_latest)
    look_first = ". ".join(filter(None, [branch, candidates.needs_a_person(version, back)]))
    red += ["%s: on main, %s" % (problem.what, problem.edit)
            for problem in candidates.problems(
                version, latest.tag, [tag for tag in tags if not _is_newer(tag, candidate)],
                # nor what main prepares: the graph of the candidate is older than that
                {tag: entry for tag, entry in entries.items() if not _is_newer(tag, candidate)},
                once_latest,
                {entry.tag for entry in releases if not entry.draft}) if not problem.wait]
    if GRAPH in assets:
        lacks = _not_blocked_in(version, read_graph(facts, version, assets), blocked, latest.tag,
                                entries)
        if lacks:
            red.append(lacks)
    decision["assets"] = assets
    decision["latestGraph"] = read_assets(facts, latest.tag)[0].get(GRAPH)
    entries[version] = entries[version]._replace(minor=candidates.is_minor_after(version, latest.tag, entries))
    results, missing, green = read_results(facts, version, entries[version], assets)
    lab = lab_gate.verdict(facts, version, latest.tag, entries[version].kind, published.date())
    decision["lab"] = lab.state
    red += results + lab.red
    if kind == SCHEDULE and lab.missing and not (lab.state["needsPerson"] or entries[version].minor or look_first):
        # Nobody has to do anything for it, but the next Thursday is a week away.
        later = " (the first run of the promotion on a Thursday that finds all green takes %s. Sooner: %s)" % (
            version, by_hand)
        lab.missing[:] = [text + later for text in lab.missing]
        lab.state["why"] += later
    missing += lab.missing
    known = [line for line in lines if not line.startswith("The candidate is ")]
    lines += ["%(check)s: %(result)s (%(run)s)" % one for one in green] + lab.lines
    # For "What was tested" in the text of the release: the build's and the lab's.
    decision["results"], waits = green + lab.green, []
    # Nobody has to act on these two, so they are not red, and neither is a
    # check that did not end yet.
    early = kind != DISPATCH and now < published + WAIT
    if entries[version].minor and not asked and kind != APPROVED:
        decision["approval"], why = approval.look(
            facts, _request(facts, decision, published, known, compare, lab), not (red or missing or early))
        red += filter(None, [decision["approval"]["why"]])
        if decision["approval"]["state"] == approval.REJECTED:
            decision["person"].append(why)
            waits.append(why)
        else:
            waits.append("%s is a minor, and a minor waits for the maintainer: %s" % (version, why))
    if early:
        waits.append("%s was published less than %d hours ago: it may be promoted from %s UTC on. "
                     "A dispatch with dry_run=false does not wait"
                     % (version, WAIT.total_seconds() / 3600,
                        (published + WAIT).strftime("%Y-%m-%d %H:%M")))
    if look_first and not red and (early or not missing):
        why = ("%s. This command is the yes, and then each node of its stream gets %s. It makes no red check "
               "green: %s" % (look_first, version, by_hand))
        # The status page says one of the two. A branch has more to look at.
        decision["look"] = {"command": by_hand, **({} if branch else {"takenBack": back})}
        decision["person"] += [why] + look_at
        waits.append(why)
    elif look_first and not red:
        lines.append("%s. The command for that comes when no result is missing" % look_first)
    if waits:
        lines += waits + missing
        return False
    red += missing
    if kind == APPROVED:
        red += filter(None, [approval.not_approved(facts, _request(
            facts, decision, published, known, compare, lab))])
    if kind == SCHEDULE and now.weekday() != THURSDAY and not red:
        red.append("%s is green, but this run is not on a Thursday (UTC), and the schedule "
                   "promotes on no other day: start the promotion by hand, or wait for Thursday. "
                   "By hand: %s" % (version, by_hand))
    return True


def _changed_since(facts, latest):
    """Why the Latest release is not what was promoted, or None."""
    assets, records = read_assets(facts, latest)
    # A person's record has no sha256, and can have any text in it.
    if not records or records[-1] == RECORD_BY_HAND:
        return None
    name = "%s/records/%s" % (latest, records[-1])
    record = facts.json(name)
    if not isinstance(record, dict) or not isinstance(record.get("assets"), dict):
        raise FactError("%s is not the record of a promotion" % name)
    other = other_assets(record["assets"], assets)
    if not other:
        return None
    return ("the Latest release %s does not have the assets that were tested before its promotion "
            "(%s): %s. Nodes read it now. Take the promotion back or, if the change is right, "
            "leave a new record (docs/releasing.md, \"Promoting a candidate\")"
            % (latest, records[-1], ", ".join(other)))


def look_at_the_graph(digest):
    """How a person looks which upgrade graph nodes download."""
    return ("curl -fsSL https://github.com/gpillon/k4all/releases/latest/download/%s | sha256sum "
            "must print %s" % (GRAPH, digest.partition(":")[2]))


class _Unseen(Exception):
    """What nobody could see, and is no fault of a release."""


def _other_graph(facts, latest):
    """Why nodes do not read the upgrade graph of the Latest release, or None. FactError,
    _Unseen."""
    assets, _ = read_assets(facts, latest)
    if GRAPH not in assets:
        return ("the Latest release %s has no %s: no node can see an upgrade. Take the release back "
                "(docs/releasing.md, \"Taking a release back\")" % (latest, GRAPH))
    try:
        with open(os.path.join(facts.directory, NODES_GRAPH), "rb") as fh:
            found = "sha256:" + hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        raise _Unseen("nobody could see which upgrade graph nodes download, see the log of the run: an "
                      "open issue stays as it is, and this opens none") from None
    if found == assets[GRAPH]:
        return None
    return ("nodes do not download the upgrade graph of the Latest release %s: they get an older one, or "
            "one that nobody tested. Look again: %s. When it is an older one, GitHub is late: wait. When "
            "it is any other one, take the release back (docs/releasing.md, \"Taking a release back\")"
            % (latest, look_at_the_graph(assets[GRAPH])))


def decide(facts, name, kind, now):
    """The decision, as `promote` writes it. ``name``: the release that is asked
    for, or empty for the candidate that waits. ``kind``: one of KINDS. ``now``:
    the time, with its time zone. A fact that is missing is a red reason, never
    "nothing to promote"."""
    decision = {"action": "stay", "version": None, "latest": None, "latestGraph": None,
                "assets": {}, "results": [], "lab": None, "approval": None, "look": None,
                "red": [], "person": [],
                "lines": []}
    red, ready = decision["red"], False
    try:
        ready = _decide(facts, name, kind, now, decision)
    except FactError as exc:
        red.append("could not check: %s" % exc)
    if decision["latest"] and (red or not ready):
        # A promotion that went wrong and that nobody repaired. A green verdict
        # closes the issue, and a red one replaces its text: neither may lose
        # it. A candidate that is promoted now repairs it.
        for look in (_changed_since, _other_graph):
            try:
                why = look(facts, decision["latest"])
            except FactError as exc:
                why = "could not check: %s" % exc
            except _Unseen as exc:
                decision["unseen"], why = [str(exc)], None
                decision["lines"].append(str(exc))
            if why and why not in red:
                red.append(why)
    if not red:
        decision["action"] = "promote" if ready else "nothing"
    if decision["action"] != "promote":
        decision["assets"], decision["results"] = {}, []
    return decision


def for_the_lab(facts):
    """(the candidate, the Latest release, the candidate's kind, why no lab has to
    test it) for `lab-due`. The last one is None for a candidate that the promotion
    takes when it is green. FactError."""
    releases = read_releases(facts)
    latest = the_latest(releases)
    tags = read_tags(facts, latest)
    entries, blocked, problems = read_entries(facts)
    waiting, _ = above(latest, releases, entries, tags, blocked)
    if not waiting:
        return None, latest.tag, None, "no candidate is newer than the Latest release %s" % latest.tag
    if len(waiting) > 1 or not waiting[0].prerelease:
        return None, latest.tag, None, (
            "newer than the Latest release %s: %s. It is not one candidate, so a human is needed first"
            % (latest.tag, " and ".join(entry.tag for entry in waiting)))
    (candidate,) = waiting
    version, entry = candidate.tag, entries.get(candidate.tag)
    if entry is None:
        return version, latest.tag, None, "releases.yaml on main has no entry for %s that can be used%s" % (
            version, " (%s)" % "; ".join(problems) if problems else "")
    why = overtaken(candidate, releases, entries)
    if read_assets(facts, version)[1]:
        why = "%s was promoted before: a human decides" % version
    return version, latest.tag, entry.kind, why


def section(decision):
    """The decision as a section of a verdict."""
    version, asked = decision["version"], decision["approval"] or {}
    title = {"promote": "promote %s" % version,
             "stay": "%s stays a prerelease" % version if version else "nothing is promoted",
             "nothing": "%s was rejected on %s, and stays a prerelease" % (version, asked["since"])
                        if asked.get("state") == approval.REJECTED else "nothing to promote"
             }[decision["action"]]
    return "%s: %s" % (TITLE, title), decision["red"], decision["lines"]
