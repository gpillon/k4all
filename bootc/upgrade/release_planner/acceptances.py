# SPDX-License-Identifier: GPL-3.0-or-later
"""The acceptances (bootc/upgrade/acceptances.yaml, which documents its
format): CRD changes that are not additive and that a human accepted for one
minor release. `chart-pins` asks here which ones count in a pull request.

An entry comes with the pull request that moves its pin. That one is of a minor
when its change fragment says `class: minor`, or when it adds the next minor
itself to releases.yaml: a release commit deletes the fragments of what it
ships. When it adds a release, that alone decides, not the fragment.
After the merge the entry waits on main, and the pull request that lists its
release removes it; when that one moved the pin too, the next one does. What
tells these apart is the base branch: an entry it has too was checked when it
came.

A minor that was given up shipped nothing (k4all#413), and its release commit had removed
its entries. The pull request that gives it up puts them back, for the next minor: that is
the only one where an entry comes without its move."""

import collections
import os
import re
import textwrap

from release_planner import fragments, given_up
from release_planner.chart_pins_plan import VERSION, numbers
from release_planner.entries import PUBLIC, EntryError, load_entries, public_of
from release_planner.versions import release_key

ACCEPTANCES = "bootc/upgrade/acceptances.yaml"
RELEASES = "bootc/upgrade/releases.yaml"
NOTES = "docs/release-notes/%s.md"
FIELDS = ("component", "version", "release", "crdChanges", "reason", "decidedBy")
MINOR = re.compile(r"v\d+\.\d+\.0")
# The section that notes() writes, and in it the name() of each entry.
SECTION = "### Changed CRDs"
IN_NOTES = re.compile(r"^- \*\*(\S+) (\S+)\*\*: ", re.M)
# What a printed entry has where a human has to write.
WHY, WHO = "WHY", "WHO"

# changes: the lines of chart_pins_crds.compare. public: the sentence for the status
# page, or None
Acceptance = collections.namedtuple("Acceptance", (
    "component", "version", "release", "changes", "reason", "decided_by", PUBLIC), defaults=(None,))


def _acceptance(fields, need):
    need(VERSION.match(fields["version"]),
         "version %s is not a full version (X.Y.Z)" % fields["version"])
    need(MINOR.fullmatch(fields["release"]),
         "release %s is not a minor release (vX.Y.0): a patch cannot ship such a change"
         % fields["release"])
    need(fields["reason"].strip() != WHY, "write the reason in place of %s" % WHY)
    need(fields["decidedBy"].strip() != WHO, "write who decided in place of %s" % WHO)
    return Acceptance(fields["component"], fields["version"], fields["release"],
                      tuple(fields["crdChanges"]), " ".join(fields["reason"].split()),
                      " ".join(fields["decidedBy"].split()), public_of(fields))


def load_acceptances(path):
    """The acceptances. No file is no acceptance. EntryError."""
    entries = load_entries(path, FIELDS, _acceptance, lists=("crdChanges",))
    moves = [name(entry) for entry in entries]
    for move in moves:
        if moves.count(move) > 1:
            raise EntryError("%s: two entries for %s" % (os.path.basename(path), move))
    return entries


def name(entry):
    return "%s %s" % (entry.component, entry.version)


def notes(entries):
    """The Markdown section of the release notes for ``entries``."""
    if not entries:
        return ""
    parts = [SECTION + "\n\nThese updates change CRDs in a way that existing objects or "
             "manifests may notice. If you set one of these fields yourself, change that "
             "before the upgrade.\n"]
    for entry in entries:
        parts.append("- **%s**: %s" % (name(entry), entry.reason))
        parts += ["  - `%s`" % change for change in entry.changes]
    return "\n".join(parts) + "\n"


def _accepted_in(tree, release):
    """{(component, version)} of the entries in the notes of ``release``."""
    try:
        with open(os.path.join(tree, NOTES % release), encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return set()
    section = text.partition(SECTION + "\n")[2]
    return set(IN_NOTES.findall(re.split(r"^#{1,3} ", section, maxsplit=1, flags=re.M)[0]))


def _releases(tree):
    """(the newest final release that releases.yaml in ``tree`` lists, the minors it
    lists, those it gave up). The newest may be a cluster patch: they have a list of
    their own (ADR-0012). EntryError."""
    import yaml
    path = os.path.join(tree, RELEASES)
    try:
        with open(path, encoding="utf-8") as fh:
            doc = yaml.safe_load(fh)
        releases = doc["releases"]
        tags = [entry["version"] for entry in releases + (doc.get("clusterPatches") or [])]
        minors = {entry["version"] for entry in releases
                  if entry.get("kind") == "minor" and MINOR.fullmatch(entry["version"])}
        return (max((tag for tag in tags if release_key(tag)), key=release_key), minors,
                {tag for tag in given_up.read(doc) if MINOR.fullmatch(tag)})
    except (OSError, ValueError, KeyError, TypeError, AttributeError, yaml.YAMLError) as exc:
        raise EntryError("cannot read the releases of %s: %s"
                         % (path, " ".join(str(exc).split()))) from None


def _not_minor(repo, number):
    """Why pull request ``number`` is not one of a minor, or None."""
    path = fragments.path_of(number)
    try:
        fragment = fragments.load(repo, number)
    except fragments.FragmentError as exc:
        return str(exc)
    if fragment is None:
        return "this pull request has no change fragment `%s`" % path
    if fragment.release_class != "minor":
        return "`%s` says `class: %s`" % (path, fragment.release_class)
    return None


def _next_minors(released):
    """The releases that may be the first minor after ``released``."""
    major, minor = release_key(released)[:2]
    return ["v%d.%d.0" % (major, minor + 1), "v%d.0.0" % (major + 1)]


def _listed_not_minor(listed, minors, following):
    """Why the release that a pull request adds is not the next minor, and what
    to do, or None. minors: those of releases.yaml. following: _next_minors."""
    if not MINOR.fullmatch(listed):
        return ("this pull request releases %s, a patch, which cannot ship such a change: "
                "take the move out of it" % listed)
    if listed not in following:
        return ("this pull request releases %s, which is not the next minor: that is %s"
                % (listed, " or ".join(following)))
    if listed not in minors:
        return ("%s does not say that %s is a minor: list it under `releases:` with "
                "`kind: minor`" % (RELEASES, listed))
    return None


class Acceptances:
    """The acceptances in pull request ``number``.

    repo, base: the tree of the pull request, and bootc/upgrade/ of its base.
    moved: [(component, version)] of the pins the pull request changes.
    pinned: {component: [versions]} of its release manifest. EntryError."""

    def __init__(self, repo, base, number, moved, pinned):
        entries = load_acceptances(os.path.join(repo, ACCEPTANCES))
        self._base = load_acceptances(os.path.join(base, ACCEPTANCES))
        released, _, gone_before = _releases(base)
        # The number of a minor that was given up is not used again. Below it only a patch
        # from a branch is listed, which ships nothing of main.
        self._released = max({released} | gone_before, key=release_key)
        newest, minors, gone = _releases(repo)
        # the release that this pull request lists, or None
        self._listed = newest if release_key(newest) > release_key(self._released) else None
        self._following = _next_minors(self._released)
        # What the minors that this pull request gives up had accepted, and what the notes
        # of the release that it lists have.
        self._back = set().union(*(_accepted_in(repo, tag) for tag in gone - gone_before))
        self._in_new_notes = _accepted_in(repo, self._listed) if self._listed else set()
        self._not_minor = (_listed_not_minor(self._listed, minors, self._following)
                           if self._listed else _not_minor(repo, number))
        self._pinned = pinned
        known = {self._key(entry) for entry in self._base}
        self._waiting = [entry for entry in entries if self._key(entry) in known]
        self._new = {entry[:2]: entry for entry in entries if self._key(entry) not in known}
        self._without_move = [entry for move, entry in self._new.items() if move not in moved]
        self._kept = {self._key(entry) for entry in entries}
        self._to_add = []

    @staticmethod
    def _key(entry):
        """What was checked when the entry came; the rest may be reworded."""
        return entry.component, entry.version, frozenset(entry.changes)

    def _refused(self, entry):
        """Why a new ``entry`` does not count, or None."""
        if self._not_minor:
            return "it counts only in a minor, and " + self._not_minor
        if release_key(entry.release) <= release_key(self._released):
            return ("%s of the base branch already lists %s, so %s cannot ship it any more"
                    % (RELEASES, self._released, entry.release))
        if self._listed and self._listed != entry.release:
            return "this pull request releases %s, not %s" % (self._listed, entry.release)
        return None

    def accept(self, component, version, changes):
        """(changes that stay red, other red reasons, lines) for the CRD
        changes that the move of ``component`` to ``version`` makes."""
        entry = self._new.get((component, version))
        left, red, lines = list(changes), [], []
        if entry:
            refused = self._refused(entry)
            if refused:
                red.append("the acceptance of %s does not count: %s" % (name(entry), refused))
            else:
                left = [change for change in changes if change not in entry.changes]
                lines = ["accepted for %s by %s (%s): %s"
                         % (entry.release, entry.decided_by, entry.reason, change)
                         for change in changes if change in entry.changes]
            red += ["the acceptance of %s lists a change that the move does not make, "
                    "remove the line: %s" % (name(entry), change)
                    for change in entry.changes if change not in changes]
        if left:
            self._to_add.append(self._entry_for(component, version, changes, entry))
        return left, red, lines

    def _entry_for(self, component, version, changes, entry):
        release = self._listed if self._listed in self._following else self._following[0]
        return {"component": component, "version": version,
                "release": entry.release if entry else release,
                "crdChanges": list(changes),
                "reason": entry.reason if entry else WHY,
                "decidedBy": entry.decided_by if entry else WHO,
                **({PUBLIC: entry.public} if entry and entry.public else {})}

    def to_add(self):
        """The text with the entries that would accept what stayed red."""
        import yaml
        if not self._to_add:
            return ""
        rows = textwrap.indent(
            yaml.safe_dump(self._to_add, sort_keys=False, width=float("inf")), "  ")
        if not self._listed:
            how = ("A patch cannot ship these CRD changes. For a minor release, give this pull "
                   "request a change fragment with `class: minor` and put ")
        elif self._not_minor:
            how = ("Only the next minor can ship these CRD changes, and %s. In the pull request "
                   "of a minor, put " % self._not_minor)
        else:
            how = ("This pull request releases %s, a minor, which can ship these CRD changes. "
                   "Put " % self._listed)
        return ("\n%sthis under `acceptances:` in `%s`, in place of `[]` or of the entry for the "
                "same move (CONTRIBUTING.md):\n\n```yaml\n%s```\n" % (how, ACCEPTANCES, rows))

    def _is_pinned(self, entry):
        """Whether the manifest still has the accepted move, or a later one."""
        return any(numbers(version) >= numbers(entry.version)
                   for version in self._pinned.get(entry.component, []))

    def others(self):
        """(red reasons, lines) of the entries without a move in this pull
        request, and of those it removes."""
        red, lines = [], []
        for entry in self._without_move:
            if entry[:2] in self._back and entry.release in self._following \
                    and self._is_pinned(entry):
                lines.append("the acceptance of %s is back, and waits for %s"
                             % (name(entry), entry.release))
                continue
            red.append("the acceptance of %s is new or changed here, and this pull request does "
                       "not move %s to %s: an entry comes with its move"
                       % (name(entry), entry.component, entry.version))
        for entry in self._waiting:
            if release_key(entry.release) <= release_key(self._released):
                red.append("the acceptance of %s was for %s, which is out: remove the entry"
                           % (name(entry), entry.release))
            elif self._listed == entry.release:
                red.append("this pull request releases %s: put the output of `release-planner.py "
                           "acceptances --notes %s` in its release notes, then remove the "
                           "acceptance of %s" % (entry.release, entry.release, name(entry)))
            elif self._listed:
                red.append("this pull request releases %s, which would ship %s, accepted only "
                           "for %s" % (self._listed, name(entry), entry.release))
            elif not self._is_pinned(entry):
                red.append("the release manifest no longer has %s: remove its acceptance"
                           % name(entry))
            else:
                lines.append("the acceptance of %s waits for %s" % (name(entry), entry.release))
        has = {entry[:2] for entry in (*self._new.values(), *self._waiting)} | self._in_new_notes
        for move in sorted(self._back - has):
            if any(numbers(version) >= numbers(move[1]) for version in self._pinned.get(move[0], [])):
                red.append("the minor that is given up here had the acceptance of %s %s, and the "
                           "release manifest still has it: %s" % (
                               *move, "copy it into %s" % NOTES % self._listed if self._listed else
                               "put the entry back, with `release: %s`" % self._following[0]))
        newest = release_key(self._listed or self._released)
        for entry in self._base:
            # a new entry for the same move is judged as one
            if self._key(entry) not in self._kept and entry[:2] not in self._new \
                    and self._is_pinned(entry) and release_key(entry.release) > newest:
                red.append("the acceptance of %s is removed or changed before %s ships it: "
                           "put it back" % (name(entry), entry.release))
        return red, lines
