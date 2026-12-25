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
# edit: what to write in releases.yaml, or None. wait: what to wait for in its
# place, "v2.8.2 is Latest", or None.
Problem = collections.namedtuple("Problem", "what edit wait")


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


def _minor(old, version, listed, was_latest, state):
    """The Problem of the minor ``old``, or None. It cannot be blocked: every
    published tool stops the nodes before a blocked minor."""
    if old in was_latest:
        return Problem("%s is a minor that was Latest before, and no release can replace one "
                       "(ADR-0010)" % old, None, _latest(old))
    edit = None if listed[version].minor else "make this release the next minor, %s" \
        % _minor_after(old)
    if old not in listed:
        return edit and Problem("%s is a minor that never became Latest, and its changes are in "
                                "%s too" % (old, version), edit, None)
    out = "take the entry of %s out of `releases`" % old
    edit = "%s, and %s" % (out, edit) if edit else out
    if listed[old].why:
        return Problem("%s is a blocked minor, and no node can pass one" % old, edit, None)
    return Problem("%s is a minor that %s" % (old, state), edit, _latest(old))


def _blocked(old, version, listed, was_latest, older, published):
    """The Problem of ``old``, which is blocked, or None."""
    entry = listed[old]
    if old in was_latest:
        if not entry.next and not entry.wrong:
            return None
        return Problem("%s was Latest before, so clusters can have it, and its entry says that "
                       "none has" % old, "leave only `blocked: true` on %s" % old, None)
    if entry.wrong:
        return Problem(entry.wrong, _say(old, version, listed), None)
    if not entry.next:
        return Problem("%s is blocked, and its entry does not say which release follows it" % old,
                       _say(old, version, listed), None)
    end = _follow(old, listed)
    if end != version:
        # one of the others has the problem then, and gets its own
        return None if end in older else Problem(
            "%s names %s as the release that follows it, not %s" % (old, end, version),
            _say(old, version, listed), None)
    why = entry.field == TAKEN_OVER and _cannot_carry(listed[entry.next], entry)
    if why:
        return Problem("%s cannot take over %s: %s" % (entry.next, old, why),
                       "let a node patch take %s over, or take `blocked` and `%s` off it and wait "
                       "until it is Latest" % (old, TAKEN_OVER), None)
    if old == sync_of(version, listed) and old not in published:
        return Problem("%s takes over %s, and the sync of that one cannot be tested, because it is "
                       "not published" % (version, old),
                       _say(old, version, listed, only=True), "%s is published" % old)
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


def problems(version, latest, tags, listed, was_latest=(), published=()):
    """[Problem]: why ``version`` cannot be the release after ``latest``. ``listed``:
    {version: Entry} of its own releases.yaml. ``was_latest``: the releases newer
    than ``latest`` that were promoted before. ``published``: those with a GitHub
    release. An exit patch, which is older than ``latest``, has none."""
    key = versions.release_key
    if key(version) <= key(latest):
        return []
    if version not in listed:
        return [Problem("releases.yaml does not list %s" % version, "add its entry", None)]
    if listed[version].why:
        return [Problem(listed[version].why, "give this release the next number", None)]
    if latest in listed and (listed[latest].next or listed[latest].wrong):
        # it was promoted after somebody wrote this
        return [Problem("%s is the Latest release, so clusters have it, and its entry says that "
                        "none has" % latest, "take `blocked`, `%s` and `%s` off %s"
                        % (TAKEN_OVER, REPAIRED, latest), None)]
    tagged = {tag for tag in tags if key(tag) and key(tag) > key(latest)}
    higher = max((tag for tag in tagged if key(tag) > key(version)), key=key, default=None)
    if higher:
        return [Problem("%s is tagged already and is higher than %s, so %s would never become "
                        "Latest (ADR-0010)" % (higher, version, version),
                        "give this release a number above %s" % higher, None)]
    waiting = on_its_way(latest, tagged | set(listed), listed)
    found, older = [], sorted((old for old in tagged | set(waiting) if key(old) < key(version)),
                              key=key)
    for old in older:
        state = ("waits for its promotion" if old in published else
                 "is tagged and not published yet" if old in tagged else
                 "is listed before it, and is neither promoted nor blocked")
        if _is_minor(old):
            found.append(_minor(old, version, listed, was_latest, state))
        elif old in waiting:
            found.append(_not_blocked(old, version, listed, was_latest, state))
        else:
            found.append(_blocked(old, version, listed, was_latest, older, published))
    return [problem for problem in found if problem]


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
    what, edit, wait = problem
    if not tagged:
        ways = [edit and "in this pull request %s" % edit,
                wait and "merge this after %s" % wait]
        return "%s: %s" % (what, ", or ".join(filter(None, ways)))
    text = "%s. Nothing is built." % what
    if wait:
        text += " When %s, re-run the failed jobs of this run." % wait
    if edit:
        text += " %s %s. Then delete the tag %s, which published nothing, and tag again." % (
            "If %s cannot wait: on main," % version if wait else "On main,", edit, version)
    return text + " See docs/upgrades.md, \"%s\"" % DOCS
