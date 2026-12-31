# SPDX-License-Identifier: GPL-3.0-or-later
"""Which release is on its way to become the Latest one, and what the next
release may do about it (k4all#255). Nothing here reads a file or the network.

Only one is on its way at a time: the graph of a second one would offer the first
one to the nodes, and neither could be promoted. So a new release waits, or its own
releases.yaml says that the one before it never becomes Latest, and why:

    - version: v2.8.2
      blocked: true
      takenOverBy: v2.8.3     # its content goes out as it is, in v2.8.3
      fixedBy: v2.8.3         # or this one: it failed, and v2.8.3 has the repair

Either field also says that v2.8.2 was never Latest: no cluster got it by itself, only
somebody by hand. A release that was Latest and was taken back has `blocked: true`
and none of them. They are for the planner: the published graph has only `blocked`.

A minor that never became Latest cannot be blocked, because no node gets past a blocked
minor. It is given up: its entry moves to the list `givenUp` (given_up.py).
"""

import collections
import re

from release_planner import cluster_patches, given_up, versions
from release_planner.given_up import is_minor

TAKEN_OVER, REPAIRED = "takenOverBy", "fixedBy"
DOCS = "One candidate at a time"        # the part of docs/releasing.md

# An entry of releases.yaml. kind: cluster or node. syncs: whether a cluster gets
# its release manifest. why: why no cluster may take it, or None. next: the release
# that TAKEN_OVER or REPAIRED names, field: which of the two. wrong: why that cannot
# be used, or None. given_up: its GivenUp when it is in that list, and in no graph.
Entry = collections.namedtuple("Entry", "kind minor syncs why next field wrong given_up",
                               defaults=(None,))

# Why a release cannot be the next one. what: a sentence without its full stop.
# edit: what to change, or None. wait: what to wait for in its place, "v2.8.2 is
# Latest", or None. delete: a tag that has to go, and then neither of the two. branch:
# whether the edit is one on the release's own branch, and not on main.
Problem = collections.namedtuple("Problem", "what edit wait delete branch",
                                 defaults=(None, None, None, False))


# --- releases.yaml ----------------------------------------------------------------
def _next(row, version):
    """(the release that follows, the field that names it, what is wrong)."""
    named = [field for field in (TAKEN_OVER, REPAIRED) if row.get(field) is not None]
    if not named:
        return None, None, None
    if len(named) == 2:
        return None, None, "%s has both `%s` and `%s`" % (version, TAKEN_OVER, REPAIRED)
    (field,), key = named, versions.release_key(str(row[named[0]]))
    if key is None or key <= versions.release_key(version):
        return None, None, "%s has `%s: %s`, which is no newer release" % (
            version, field, row[field])
    if not row.get("blocked"):
        return None, None, "%s has `%s: %s`, and is not blocked" % (version, field, row[field])
    return str(row[field]), field, None


def entries(doc):
    """({version: Entry} of the final releases in releases.yaml, also of those that were
    given up; why other entries cannot be used). ``doc``: of cluster_patches.load.
    ValueError."""
    tool, found = versions.tool(), {}
    for row in doc["releases"]:
        version = tool.normalize_version(row["version"])
        if versions.release_key(version):
            found[version] = Entry(
                "node", row.get("kind") == "minor" or tool.parse_version(version)[2] == 0,
                bool(row.get("syncManifest")),
                "%s is blocked" % version if row.get("blocked") else None,
                *_next(row, version))
    patches, problems = cluster_patches.read(doc)
    # what the tool's own object does not have
    rows = {tool.normalize_version(str(row["version"])): row
            for row in doc.get("clusterPatches") or []
            if isinstance(row, dict) and tool.is_version(str(row.get("version")))}
    found.update({patch.version: Entry("cluster", False, True, patch.withdrawn(),
                                       *_next(rows[patch.version], patch.version))
                  for patch in patches if versions.release_key(patch.version)})
    found.update({version: Entry("node", is_minor(version), False, "%s was given up" % version,
                                 None, None, None, gone)
                  for version, gone in given_up.read(doc).items()})
    return found, problems


def failed(doc):
    """The versions that failed, as releases.yaml says, and those whose content went
    out in one that failed. The release with the repair may take a pin back
    (ADR-0010)."""
    listed, found = entries(doc)[0], set()
    for version in sorted(listed, key=versions.release_key, reverse=True):
        entry = listed[version]
        if entry.field == REPAIRED or entry.next in found:
            found.add(version)
    return found


# --- what is on its way --------------------------------------------------------------
def minor_after(version):
    return "v%d.%d.0" % (versions.release_key(version)[0], versions.release_key(version)[1] + 1)


def is_newer_stream(version, latest):
    return versions.release_key(version)[:2] > versions.release_key(latest)[:2]


def is_minor_after(version, latest, listed):
    """Whether the nodes of ``latest``, the Latest release, get ``version`` as a minor. They
    count the numbers, and `kind` is what somebody wrote. listed: {version: Entry}."""
    return listed[version].minor or is_newer_stream(version, latest)


def on_its_way(latest, known, listed):
    """Those of the versions ``known`` that are on their way to become Latest, the
    oldest first: a final one, newer than ``latest``, that nobody blocked or gave up.
    Published or not: that is a question of what ``known`` is. listed: {version: Entry}."""
    newer = {version for version in known if versions.release_key(version)
             and versions.release_key(version) > versions.release_key(latest)}
    return sorted((version for version in newer
                   if not (version in listed and listed[version].why)), key=versions.release_key)


# --- what a new release may do ---------------------------------------------------------
def _cannot_carry(new, old):
    """Why the content of ``old`` cannot go out in ``new`` as it is, or None. Both
    are Entries."""
    if new.kind == "cluster" and old.kind == "node":
        return "a cluster patch has no image"
    if old.syncs and not new.syncs:
        return "it does not sync its manifest"      # as many a minor (ADR-0010)
    return None


def _latest(old):
    return "%s is Latest" % old


def _say(old, version, listed, block="set "):
    """What to write on the entry of ``old``."""
    if old in listed and _cannot_carry(listed[version], listed[old]):
        # its content must not be in it as it is
        return "%s`%s: %s` on %s, if that one failed its tests" % (block, REPAIRED, version, old)
    return "%s`%s: %s` on %s (`%s` in its place, if that one failed its tests)" % (
        block, TAKEN_OVER, version, old, REPAIRED)


def _sync(version):
    return "`syncManifest: true` on %s" % version


def _without(old, where="releases.yaml"):
    return "take the entry of %s out of %s" % (old, where)


NOTES = "with its file in docs/release-notes"


def _give_up(old, is_listed=True, replaced_by=None):
    """What to do with the entry of the minor ``old``. replaced_by: the release that takes
    its place, when it was Latest."""
    what = "move the entry of %s from `releases` to `%s`" if is_listed else "put %s into `%s`"
    return what % (old, given_up.LIST) + (
        ", with `wasLatest: true` and `replacedBy: %s`" % replaced_by if replaced_by else "")


def _minor(old, version, listed, was_latest, state):
    """The Problem of the minor ``old``, or None. It cannot be blocked: every
    published tool stops the nodes before a blocked minor. So it is given up, and the
    next minor follows it, also when it was Latest: see compare_by_hand()."""
    gone = old in listed and listed[old].given_up
    following = version if listed[version].minor else minor_after(old)
    edits = ([] if gone else [
        _give_up(old, old in listed, following if old in was_latest else None)]) + (
        [] if listed[version].minor else ["make this release the next minor, %s" % following])
    if not edits:
        return None
    wait = None
    if gone:
        what = "%s was given up, and its changes are in %s too" % (old, version)
    elif old in was_latest:
        what = "%s is a minor that was Latest before, and was taken back" % old
    elif old not in listed:
        what, wait = "%s is a minor that %s, and releases.yaml does not list it" % (
            old, state), _latest(old)
    elif listed[old].why:
        what = "%s is a blocked minor, and no node can pass one" % old
    else:
        what, wait = "%s is a minor that %s" % (old, state), _latest(old)
    return Problem(what, ", and ".join(edits), wait)


def _blocked(old, version, tagged, listed, was_latest):
    """The Problem of ``old``, which is blocked, or None."""
    entry = listed[old]
    if entry.given_up:
        return None             # a patch: a minor is _minor()'s
    follower = listed.get(entry.next)
    if follower and follower.given_up:
        follower = None
    if old in was_latest:
        if not entry.next and not entry.wrong:
            return None
        return Problem("%s was Latest before, so clusters can have it, and its entry says that "
                       "none has" % old, "leave only `blocked: true` on %s" % old)
    if entry.wrong:
        return Problem(entry.wrong, _say(old, version, listed))
    if not entry.next:
        return Problem("%s is blocked, and its entry does not say which release follows it" % old,
                       _say(old, version, listed))
    why = entry.field == TAKEN_OVER and follower and _cannot_carry(follower, entry)
    if why:
        ways = ["let a node patch take %s over" % old,
                "take `blocked` and `%s` off it and wait until it is Latest" % TAKEN_OVER]
        if entry.syncs and not follower.syncs:
            # after a minor that was given up, no patch follows and no older one is promoted
            ways.append("when neither is possible, set %s" % _sync(entry.next))
        return Problem("%s cannot take over %s: %s" % (entry.next, old, why), ", or ".join(ways))
    if entry.next != version:
        if entry.next in tagged and follower and not is_minor(entry.next):
            return None     # that one has the problem, if there is one
        # The line ends at a minor that was given up: what it took over is nobody's.
        how = _say(old, version, listed)
        if entry.syncs and not listed[version].syncs:
            how += ", or `%s: %s` and %s" % (TAKEN_OVER, version, _sync(version))
        return Problem("%s names %s as the release that follows it, and not %s"
                       % (old, entry.next, version), how)
    return None


def _not_blocked(old, version, listed, was_latest, state):
    """The Problem of ``old``, which can still become Latest."""
    if old in was_latest:
        return Problem("%s was Latest before, and is not blocked" % old,
                       "set `blocked: true` on %s" % old, _latest(old))
    what = "%s %s, and %s does not take it over" % (old, state, version)
    if old not in listed:
        what += ". releases.yaml does not list it"
    elif _cannot_carry(listed[version], listed[old]):
        what += ". It cannot: %s" % _cannot_carry(listed[version], listed[old])
    return Problem(what, _say(old, version, listed, "set `blocked: true` and "),
                   _latest(old))


def of_given_up_minor(version, listed):
    """Whether ``version`` is a minor that was given up, or a patch of one that was given up
    with it. A patch of the stream before may follow it: see older_stream.py."""
    return all(other in listed and listed[other].given_up
               for other in (version, given_up.minor_of(version)))


def _higher(version, tagged, published, listed):
    """The Problem of the tags that are higher than ``version``, or None."""
    key = versions.release_key
    tags = sorted((tag for tag in tagged if key(tag) > key(version)
                   and not of_given_up_minor(tag, listed)), key=key)
    if not tags:
        return None
    final = [tag for tag in tags if tag in published]
    if final:
        return Problem("%s is published already and is higher than %s, so %s would never become "
                       "Latest (ADR-0010)" % (final[-1], version, version),
                       "give this release a number above %s" % tags[-1])
    # Its build stopped, because it waits for this one, or it failed.
    return Problem("%s is tagged already, is higher than %s, and has no release, and only one of "
                   "the two can be built" % (tags[-1], version), delete=tags[-1])


def problems(version, latest, tags, listed, was_latest=(), published=()):
    """[Problem]: why ``version`` cannot be the release after ``latest``. ``listed``:
    {version: Entry} of its own releases.yaml. ``was_latest``: the releases newer
    than ``latest`` that were promoted before. ``published``: those with a GitHub
    release. An exit patch, which is older than ``latest``, has none."""
    key = versions.release_key
    if key(version) <= key(latest):
        return []
    if version not in listed:
        return [Problem("releases.yaml does not list %s" % version, "add its entry")]
    if listed[version].why:
        return [Problem(listed[version].why, "give this release the next number")]
    if latest not in listed:
        return [Problem("releases.yaml does not list %s, the Latest release: this commit is older "
                        "than that one, or the entry is gone" % latest,
                        "add the entry of %s, if it is not there" % latest)]
    if listed[latest].next or listed[latest].wrong:
        # it was promoted after somebody wrote this
        return [Problem("%s is the Latest release, so clusters have it, and its entry says that "
                        "none has" % latest, "take `blocked`, `%s` and `%s` off %s"
                        % (TAKEN_OVER, REPAIRED, latest))]
    tagged = {tag for tag in tags if key(tag) and key(tag) > key(latest)}
    higher = _higher(version, tagged, published, listed)
    if higher:
        return [higher]
    found = []
    for old in sorted((old for old in tagged | set(listed)
                       if key(old) > key(latest) and old != version
                       and not (key(old) > key(version) and of_given_up_minor(old, listed))), key=key):
        state = "waits for its promotion" if old in published else "is tagged and not published yet"
        if key(old) > key(version):
            # The graph of ``version`` would offer it. One with a tag: _higher().
            found.append(Problem("releases.yaml lists %s, which is newer than %s and is not published"
                                 % (old, version), "%s, %s" % (_without(old), NOTES)))
        elif old not in tagged and old in listed and listed[old].given_up:
            found.append(Problem(
                "%s is in `%s` and has no tag. An entry there stays for good, and so does the tag of its "
                "release" % (old, given_up.LIST),
                wait="the tag %s is back on the commit that it was built from" % old))
        elif old not in tagged:
            # Its own tag is no way out any more when ``version`` has one.
            found.append(Problem(
                "%s is listed before %s and has no tag, so nobody ever had it" % (old, version),
                "%s, %s" % (_without(old), NOTES),
                None if version in tagged else _latest(old)))
        elif is_minor(old):
            found.append(_minor(old, version, listed, was_latest, state))
        elif old in listed and listed[old].why:
            found.append(_blocked(old, version, tagged, listed, was_latest))
        else:
            found.append(_not_blocked(old, version, listed, was_latest, state))
    return [problem for problem in found if problem]


def is_no_patch(version, latest, tags, listed, minors):
    """[Problem]: ``version`` is a minor, and its number is the one of a patch. minors: the pull
    requests of `class: minor` that it ships. Where the minor itself has a tag or an entry,
    problems() says what to do with it."""
    newer = is_newer_stream(version, latest)
    minor = given_up.minor_of(version) if newer else minor_after(latest)
    if version == minor or minor in listed or minor in tags or not (newer or minors):
        return []
    if newer:
        return [Problem("%s would be the first release of its stream, and a stream begins with a minor"
                        % version, "give this release the number %s, with `kind: minor`" % minor)]
    # The nodes that allow only patches would take it, also after a yes of the maintainer.
    return [Problem("%s is no patch: it ships changes of `class: minor` (%s), which no node may skip"
                    % (version, ", ".join("#%d" % number for number in minors)),
                    "make it the next minor, %s, with `kind: minor`. An urgent patch without them comes from a "
                    "branch that starts at the tag %s: revert there what that tag has of them. After a revert "
                    "put the fragment back with `class: node`, and when a class is wrong with the right one"
                    % (minor, latest))]


def wrongly_given_up(latest, listed, was_latest):
    """[Problem]: the given-up releases of which GitHub knows better than the person who gave
    them up. was_latest: as in problems(). Nodes can have a saved plan that names a release
    that was Latest, and only the blocked entry stops that."""
    found = []
    if listed.get(latest) and listed[latest].given_up:
        found.append(Problem("%s was given up, and it is the Latest release: clusters take it now"
                             % latest, "leave it in `releases` until its promotion is taken back "
                             "(docs/releasing.md, \"Taking a release back\")"))
    for version in sorted(was_latest, key=versions.release_key):
        gone = version in listed and listed[version].given_up
        if gone and not gone.was_latest:
            found.append(Problem(
                "%s was given up with `wasLatest: false`, and it was Latest before: it has the record "
                "of a promotion, or GitHub does not show it as a prerelease" % version,
                "put its entry back into `releases`, with `blocked: true`" + (
                    ". It moves to `%s` in the pull request of the next minor" % given_up.LIST
                    if of_given_up_minor(version, listed) else "")))
    return found


def only_one(prepared):
    """The Problem of the versions ``prepared``, the oldest first: releases.yaml of a
    pull request lists each of them, and none has a tag. Which one it brings, only its
    author knows."""
    return Problem("releases.yaml prepares %s, which have no tag, and only one release can be the "
                   "next one" % " and ".join(prepared),
                   "take out each of these entries that it does not bring, %s" % NOTES,
                   _latest("the older one"))


def _went_out_in(old, version, listed):
    """The release that had taken ``old`` over and failed, when ``version`` follows
    both, or None."""
    bad = None
    while old in listed and listed[old].next and old != version:
        if listed[old].field == REPAIRED:
            bad = bad or old
        old = listed[old].next
    return bad if old == version else None


def taken_back(version, listed, was_latest):
    """The releases that ``version`` follows and that were taken back from Latest, the oldest
    first. ``version`` can have what was wrong with them: it can be older than the repair, and
    its tests are as green as theirs were. A release that was given up has rules of its own."""
    key = versions.release_key
    return [old for old in sorted(was_latest, key=key)
            if key(old) < key(version) and old in listed and not listed[old].given_up]


def needs_a_person(version, back):
    """Why the schedule does not promote ``version``, or None. back: of taken_back(). When
    ``version`` is Latest nothing newer was taken back, so this is over after one release.

    One whose promotion stopped halfway was never Latest, and looks the same. While one of
    them is not blocked, that is red, and the promotion does not ask this."""
    if not back:
        return None
    return ("%s follows %s, which %s, and a person looks at it before it is Latest: "
            "no check can tell whether it has the repair" % (
                version, " and ".join(back), "were promoted before and are blocked" if len(back) > 1 else
                "was promoted before and is blocked"))


def compare_by_hand(version, listed, was_latest):
    """[a sentence for each release that ``version`` follows, and of which no check sees
    enough]: a minor that was Latest before and was given up, which the check of the pins
    (ADR-0010) does not see, one that was taken back from Latest, and one whose content went
    out in a release that failed."""
    key = versions.release_key
    lost = [(old, _went_out_in(old, version, listed)) for old in sorted(listed, key=key)]
    return ["%s was Latest before, so clusters can run it, and no test compares it with %s: check "
            "by hand that no component of %s is older than in %s" % (old, version, version, old)
            for old in sorted(was_latest, key=key)
            if key(old) < key(version) and (old not in listed or listed[old].given_up)] + [
                "%s was promoted before%s: check by hand that %s has the repair" % (
                    old, " and is blocked" if listed[old].why else "", version)
                for old in taken_back(version, listed, was_latest)] + [
                "%s went out in %s, which failed, and no test compares it with %s: check by hand "
                "that %s loses no fix of %s" % (old, bad, version, version, old)
                for old, bad in lost if bad not in (None, old)]


def while_latest_is_blocked(version, latest, listed):
    """[a sentence for ``version``, the next release, when main blocks ``latest``, the Latest
    one]. Nobody took that one back, so the schedule promotes ``version``, and no check knows
    whether it has the repair. One that was given up refuses it: wrongly_given_up()."""
    bad = listed.get(latest)
    if not bad or not bad.why or bad.given_up or versions.release_key(version) <= versions.release_key(latest):
        return []
    return ["%s is the Latest release, and main blocks it: check by hand that %s has the repair" % (latest, version)]


def after_taking_back(version):
    """What a person does with a release that was Latest and was taken back."""
    if is_minor(version):
        following = minor_after(version)
        return ("set `blocked: true` for %s in releases.yaml on main, make the next release the next "
                "minor, %s, and in its pull request %s"
                % (version, following, _give_up(version, replaced_by=following)))
    return "set `blocked: true` for %s in releases.yaml on main" % version


def advice(version, problem, tagged):
    """The Problem of ``version`` as a text: for the build of its tag, or for the
    pull request that brings it."""
    what, edit, wait, delete, branch = problem
    gone = delete and ("f the build of %s does not run any more, delete that tag, which published "
                       "nothing, then re-run" % delete)
    if not tagged:
        ways = [gone and "i%s this check" % gone,
                edit and (edit if branch else "in this pull request %s" % edit),
                wait and "merge this after %s" % wait]
        return "%s: %s" % (what, ", or ".join(filter(None, ways)))
    text = "%s. Nothing is built." % what
    if gone:
        text += " I%s the failed jobs of this run." % gone
    if wait:
        text += " When %s, re-run the failed jobs of this run." % wait
    if edit:
        where = "On its branch:" if branch else "On main,"
        text += " %s %s. Then delete the tag %s, which published nothing, and tag again." % (
            "If %s cannot wait: on main," % version if wait else where, edit, version)
    return text + " See docs/releasing.md, \"%s\"" % DOCS


# --- the operator that it brings --------------------------------------------------------
def names_operator(notes, operator):
    """Whether the notes of an entry name ``operator``, a version."""
    return re.search(r"operator %s(?![\w-])" % re.escape(operator), " ".join(notes.split()))


def missing_operator(version, latest, doc, operator):
    """[Problem]: why no cluster would get ``operator``, the k4all-operator that the
    release manifest of ``version`` pins, or nobody would hear of it. Clusters get one
    only through a release that syncs its manifest, and its notes say so. `main` may pin a
    new one before the release that brings it. doc: releases.yaml of ``version``. An exit
    patch, which is older than ``latest``, has none: it syncs nothing."""
    if versions.release_key(version) <= versions.release_key(latest):
        return []
    tool = versions.tool()
    syncs = {release.version: release.notes for release in tool.load_graph(doc)
             if release.sync_manifest and not release.blocked}
    syncs.update({patch.version: patch.notes for patch in cluster_patches.read(doc)[0]
                  if not patch.blocked})
    before = [each for each in syncs if tool.parse_version(each) <= tool.parse_version(version)]
    newest = max(before, key=tool.parse_version, default=None)
    if newest and names_operator(syncs[newest], operator):
        return []
    if newest == version:
        return [Problem("%s brings k4all-operator %s, and its entry does not say so"
                        % (version, operator),
                        "name `k4all-operator %s` in its notes in releases.yaml" % operator)]
    return [Problem("%s pins k4all-operator %s and does not sync its release manifest, so no "
                    "cluster would get that operator" % (version, operator),
                    "set `syncManifest: true` in its entry and name the operator in its notes")]
