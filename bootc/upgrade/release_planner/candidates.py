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

Either field also says that no cluster ever had v2.8.2. A release that was Latest
and was taken back has `blocked: true` and none of them. They are for the planner:
the published graph has only `blocked`.
"""

import collections

from release_planner import cluster_patches, versions

TAKEN_OVER, REPAIRED = "takenOverBy", "fixedBy"
DOCS = "One candidate at a time"        # the part of docs/upgrades.md

# An entry of releases.yaml. kind: cluster or node. syncs: whether a cluster gets
# its release manifest. why: why no cluster may take
# it, or None. image: the image release of a cluster patch. next: the release that
# TAKEN_OVER or REPAIRED names, field: which of the two. wrong: why that cannot be
# used, or None.
Entry = collections.namedtuple("Entry", "kind minor syncs why image next field wrong")

# Why a release cannot be the next one. what: a sentence without its full stop.
# edit: what to change, or None. wait: what to wait for in its place, "v2.8.2 is
# Latest", or None. delete: a tag that has to go, and then neither of the two.
Problem = collections.namedtuple("Problem", "what edit wait delete", defaults=(None, None, None))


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
    """({version: Entry} of the final releases in releases.yaml, why other entries
    cannot be used). ``doc``: of cluster_patches.load. ValueError."""
    tool, found = versions.tool(), {}
    for row in doc["releases"]:
        version = tool.normalize_version(row["version"])
        if versions.release_key(version):
            found[version] = Entry(
                "node", row.get("kind") == "minor" or tool.parse_version(version)[2] == 0,
                bool(row.get("syncManifest")),
                "%s is blocked" % version if row.get("blocked") else None, None,
                *_next(row, version))
    patches, problems = cluster_patches.read(doc)
    # what the tool's own object does not have
    rows = {tool.normalize_version(str(row["version"])): row
            for row in doc.get("clusterPatches") or []
            if isinstance(row, dict) and tool.is_version(str(row.get("version")))}
    found.update({patch.version: Entry("cluster", False, True, patch.withdrawn(), patch.image_release,
                                       *_next(rows[patch.version], patch.version))
                  for patch in patches if versions.release_key(patch.version)})
    return found, problems


def never_latest(doc):
    """The versions that no cluster ever had, as releases.yaml says."""
    return {version for version, entry in entries(doc)[0].items() if entry.next}


# --- what is on its way --------------------------------------------------------------
def _is_minor(version):
    return versions.release_key(version)[2] == 0


def _minor_after(version):
    return "v%d.%d.0" % (versions.release_key(version)[0], versions.release_key(version)[1] + 1)


def _left_out(version, listed):
    """Whether ``version`` is a minor that was given up. Its entry goes away,
    because no node can pass a blocked minor, so what says it is a newer one."""
    key = versions.release_key(version)
    return version not in listed and _is_minor(version) and any(
        versions.release_key(other) > key for other in listed)


def on_its_way(latest, known, listed):
    """Those of the versions ``known`` that are on their way to become Latest, the
    oldest first: a final one, newer than ``latest``, that nobody gave up. Published
    or not: that is a question of what ``known`` is. listed: {version: Entry}."""
    newer = {version for version in known if versions.release_key(version)
             and versions.release_key(version) > versions.release_key(latest)}
    return sorted((version for version in newer
                   if not (version in listed and listed[version].why)
                   and not _left_out(version, listed)), key=versions.release_key)


# --- what a new release may do ---------------------------------------------------------
def _follow(version, listed):
    """The release at the end of the line that starts at ``version``."""
    while version in listed and listed[version].next:
        version = listed[version].next      # always a newer one
    return version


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


def _say(old, version, listed, block="set ", only=False):
    """What to write on the entry of ``old``."""
    if only or old in listed and _cannot_carry(listed[version], listed[old]):
        # its content must not be in it as it is
        return "%s`%s: %s` on %s, if that one failed its tests" % (block, REPAIRED, version, old)
    return "%s`%s: %s` on %s (`%s` in its place, if that one failed its tests)" % (
        block, TAKEN_OVER, version, old, REPAIRED)


def _without(old, where="releases.yaml"):
    return "take the entry of %s out of %s" % (old, where)


def _minor(old, version, listed, was_latest, state):
    """The Problem of the minor ``old``, or None. It cannot be blocked: every
    published tool stops the nodes before a blocked minor. So its entry goes away,
    and the next minor follows it, also when it was Latest: see compare_by_hand()."""
    edits = ([_without(old, "`releases`")] if old in listed else []) + (
        [] if listed[version].minor else ["make this release the next minor, %s"
                                          % _minor_after(old)])
    if not edits:
        return None
    wait = None
    if old in was_latest:
        what = "%s is a minor that was Latest before, and was taken back" % old
    elif old not in listed:
        what = "%s is a minor that never became Latest, and its changes are in %s too" % (
            old, version)
    elif listed[old].why:
        what = "%s is a blocked minor, and no node can pass one" % old
    else:
        what, wait = "%s is a minor that %s" % (old, state), _latest(old)
    return Problem(what, ", and ".join(edits), wait)


def _blocked(old, version, tagged, listed, was_latest, published):
    """The Problem of ``old``, which is blocked, or None."""
    entry = listed[old]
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
    why = entry.field == TAKEN_OVER and entry.next in listed and _cannot_carry(
        listed[entry.next], entry)
    if why:
        return Problem("%s cannot take over %s: %s" % (entry.next, old, why),
                       "let a node patch take %s over, or take `blocked` and `%s` off it and wait "
                       "until it is Latest" % (old, TAKEN_OVER))
    if entry.next != version:
        if _goes_on(entry.next, tagged, listed):
            return None     # that one has the problem, if there is one
        return Problem("%s names %s as the release that follows it, and not %s"
                       % (old, entry.next, version), _say(old, version, listed))
    if old == sync_of(version, listed) and old not in published:
        return Problem("%s takes over %s, and the sync of that one cannot be tested, because it is "
                       "not published" % (version, old),
                       _say(old, version, listed, only=True), "%s is published" % old)
    return None


def _goes_on(following, tagged, listed):
    """Whether the line of a release that was taken over can go on after
    ``following``. A minor that was given up is the end: its entry is gone, or has
    to go, and what it took over is nobody's then."""
    return following in tagged and following in listed and not _is_minor(following)


def ends(old, tagged, listed):
    """Whether ``old``, a blocked release, needs the name of the release that
    follows it: it has none, or the one that it names was given up."""
    entry = listed[old]
    return not entry.next or not _goes_on(entry.next, tagged, listed)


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


def _higher(version, tagged, published):
    """The Problem of the tags that are higher than ``version``, or None."""
    key = versions.release_key
    tags = sorted((tag for tag in tagged if key(tag) > key(version)), key=key)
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
    higher = _higher(version, tagged, published)
    if higher:
        return [higher]
    found = []
    for old in sorted((old for old in tagged | set(listed) if key(latest) < key(old) < key(version)),
                      key=key):
        state = "waits for its promotion" if old in published else "is tagged and not published yet"
        if old not in tagged:
            # Its own tag is no way out any more when ``version`` has one.
            found.append(Problem(
                "%s is listed before %s and has no tag, so nobody ever had it" % (old, version),
                "%s, with its file in docs/release-notes" % _without(old),
                None if version in tagged else _latest(old)))
        elif _is_minor(old):
            found.append(_minor(old, version, listed, was_latest, state))
        elif old in listed and listed[old].why:
            found.append(_blocked(old, version, tagged, listed, was_latest, published))
        else:
            found.append(_not_blocked(old, version, listed, was_latest, state))
    return [problem for problem in found if problem]


def compare_by_hand(version, listed, was_latest):
    """[a sentence for each release that ``version`` follows, that was Latest before
    and that has no entry]: a minor. The check of the pins (ADR-0010) does not see it."""
    key = versions.release_key
    return ["%s was Latest before, so clusters can run it, and no test compares it with %s: check "
            "by hand that no component of %s is older than in %s" % (old, version, version, old)
            for old in sorted(was_latest, key=key)
            if key(old) < key(version) and old not in listed]


def after_taking_back(version):
    """What a person does with a release that was Latest and was taken back."""
    if _is_minor(version):
        return ("make the next release the next minor, %s, and take the entry of %s out of "
                "releases.yaml in the same pull request" % (_minor_after(version), version))
    return "set `blocked: true` for %s in releases.yaml on main" % version


def sync_of(version, listed):
    """The cluster patch whose content the node release ``version`` took over as it
    was, or None. Its sync is then tested too: the gate of its own class. Only the
    newest one, because each cluster patch has the whole manifest; and not one that
    failed, because then the repair is in no published manifest."""
    if version not in listed or listed[version].kind == "cluster":
        return None
    taken = [old for old, entry in listed.items()
             if entry.kind == "cluster" and _follow(old, listed) == version]
    newest = max(taken, key=versions.release_key, default=None)
    return newest if newest and listed[newest].field == TAKEN_OVER else None


def advice(version, problem, tagged):
    """The Problem of ``version`` as a text: for the build of its tag, or for the
    pull request that brings it."""
    what, edit, wait, delete = problem
    gone = delete and ("f the build of %s does not run any more, delete that tag, which published "
                       "nothing, then re-run" % delete)
    if not tagged:
        ways = [gone and "i%s this check" % gone,
                edit and "in this pull request %s" % edit,
                wait and "merge this after %s" % wait]
        return "%s: %s" % (what, ", or ".join(filter(None, ways)))
    text = "%s. Nothing is built." % what
    if gone:
        text += " I%s the failed jobs of this run." % gone
    if wait:
        text += " When %s, re-run the failed jobs of this run." % wait
    if edit:
        text += " %s %s. Then delete the tag %s, which published nothing, and tag again." % (
            "If %s cannot wait: on main," % version if wait else "On main,", edit, version)
    return text + " See docs/upgrades.md, \"%s\"" % DOCS
