# SPDX-License-Identifier: GPL-3.0-or-later
"""An entry of the Kubernetes CVE feed that has no CVE record with versions,
compared with the release manifest of the Latest release by its own text
(watch_checks/advisories.py).

People write that text, along a template: "Affected Versions" and "Fixed
Versions", each with lines like "Headlamp <= v0.38.0". It is about one project,
which is one of k4all's components or a CSI driver that k4all does not ship.
Only the forms that the feed has are read. For all else there is no answer, and
a person has to look: a doubt must never become "not affected".
"""

import collections
import re

from release_planner import bumps
from release_planner.facts import FactError
from release_planner.policy import (POLICY, PinError, PolicyError, load_policy, read_pins,
                                    texts)

MANIFEST = "advisories-manifest.json"
UPSTREAM = "upstream.json"

# What an entry says: the project, {(first or None, last, whether last is in it)}
# of the affected versions, and the versions with the fix.
Said = collections.namedtuple("Said", "project ranges fixes")
# What that means for a release. For a project that k4all does not ship, name is
# the entry's, and the others are None.
Answer = collections.namedtuple("Answer", "name version release affected fixed")

V = r"v?[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}"
NAME = r"(?P<name>[A-Za-z0-9][A-Za-z0-9 ./#+_-]*?)"
AFFECTED = (        # the range first: "v0.1.0 -" can be the end of a name
    re.compile(NAME + r":?(?: versions?)?:? (?P<first>%s) ?(?:-|to) ?(?P<last>%s)" % (V, V)),
    re.compile(NAME + r":?(?: versions?)?:? (?:(?P<sign><=|<|=) ?)?(?P<last>%s)" % V),
    re.compile(r"All versions of (?:the )?%s prior to (?:the )?(?P<before>%s)"
               r"(?: release(?: containing the fix(?: for [A-Za-z -]+)?)?)? are affected\.?"
               % (NAME, V)),
)
FIXED = re.compile(NAME + r":?(?: versions?)?:? (?:>= ?)?(?P<fix>%s)"
                   r"(?: - fixed by \S+| https://\S+)?" % V)
# Lines of "Fixed Versions" that name no version.
NO_FIX = re.compile(r"%s (?:main|master) - fixed by \S+|To upgrade, refer to the documentation: \S+"
                    % NAME)
SECTIONS = ("affected versions", "fixed versions")
HEADING = re.compile(r"(#{1,6})\s+(.*)")
# People write a heading as a bold or an italic line too.
SMALL = re.compile(r"(\*\*|__|_)(.*)\1:?")
COMMAND = re.compile(r"/[a-z][a-z-]*( .*)?")        # for a bot, at the end of a text
# A version anywhere in the text; one with two numbers only with its v, because
# a CVSS score has two.
ANY_VERSION = re.compile(
    r"(?<![\w.])(?:v?(\d{1,6})\.(\d{1,6})\.(\d{1,6})|v(\d{1,6})\.(\d{1,6}))(?!\d)")
# What says, outside of the two sections, that they are not all: a heading about
# versions, and words that people add when a fix was not enough.
ABOUT = re.compile(r"\b(versions?|affected|(un)?fix(ed|es)?)\b")
DOUBT = re.compile(
    r"\b((all|later|newer|unsupported) (\w+ )?(versions?|releases?)|versions? v?\d+\.\d+(?!\.?\d)|"
    r"\d+\.x|incomplete|partial(ly)?|not (yet )?(complete|fixed)|no (\w+ )?fix|unfixed|unpatched|"
    r"again|re-?introduced|regressions?|revert(ed|s)?|still (affected|vulnerable))\b|\bupdate:")

# Words that do not tell one project of Kubernetes from another.
COMMON = {"kubernetes", "k8s", "csi", "driver"}
FILLERS = {"the", "for"}
# An entry about anything can tell its reader to run it.
COMMANDS = {"kubernetes", "kubectl"}


def words(text):
    """The words of a name or a text: "CSI Driver for NFS" is csi-driver-nfs."""
    return tuple(word for word in re.findall(r"[a-z0-9]+", str(text).lower())
                 if word not in FILLERS)


def names(text, project):
    """Whether ``text`` has the words of ``project``, one after the other."""
    return " %s " % " ".join(words(project)) in " %s " % " ".join(words(text))


def _sections(text):
    """The lines of "Affected Versions" and of "Fixed Versions" without their list
    marks; None when there is not exactly one of each, or when something else in
    the text can be about versions."""
    found, others, inside, level = {}, [], None, 0
    for line in filter(None, map(str.strip, text.split("\n"))):
        heading, plain = HEADING.fullmatch(line), not ANY_VERSION.search(line)
        # a smaller one is a line of the section, and so is one with a version
        if heading and (inside is None or (len(heading[1]) <= level and plain)):
            title, inside = heading[2].rstrip(" #:").lower(), None
            if title in SECTIONS and title not in found:
                inside, level = found.setdefault(title, []), len(heading[1])
                continue
        elif inside is None or (COMMAND.fullmatch(line) and plain):
            small = SMALL.fullmatch(line)
            title = small[2].lower() if small else ""
        else:
            inside.append(re.sub(r"\*\*|`|^[-*] +", "", line).replace("\\-", "-").strip())
            continue
        if ABOUT.search(title):
            return None
        others.append(line)
    if len(found) != len(SECTIONS) or DOUBT.search(
            " ".join(re.sub(r"[*_`]", "", " ".join(others)).lower().split())):
        return None
    return [found[title] for title in SECTIONS]


def _range(line):
    """(project, (first, last, whether last is affected)) of a line, or None."""
    for form in AFFECTED:
        found = form.fullmatch(line)
        if not found:
            continue
        part = found.groupdict()
        if part.get("before"):
            return part["name"], (None, bumps.parse(part["before"]), False)
        last = bumps.parse(part["last"])
        first = bumps.parse(part.get("first")) if "first" in part else \
            None if part["sign"] in ("<", "<=") else last
        if first and first > last:
            return None
        return part["name"], (first, last, part.get("sign") != "<")
    return None


def read(title, text):
    """The Said of an entry, or None when anything in it is not certain."""
    sections = _sections(text)
    if not sections:
        return None
    ranges = [_range(line) for line in sections[0]]
    fixes = [FIXED.fullmatch(line) for line in sections[1] if not NO_FIX.fullmatch(line)]
    if not ranges or not fixes or None in ranges + fixes:
        return None
    said = Said(ranges[0][0], [each for _, each in ranges],
                [bumps.parse(found["fix"]) for found in fixes])
    projects = {words(name) for name, _ in ranges} | {words(found["name"]) for found in fixes}
    if len(projects) != 1 or not names(title, said.project):
        return None
    # a later version anywhere: the fix did not help, or it is about more
    mentioned = [tuple(int(number or 0) for number in (found[:3] if found[0] else found[3:] + ("",)))
                 for found in ANY_VERSION.findall(text)]
    return None if max(mentioned, default=(0,)) > max(said.fixes) else said


def affects(said, version):
    """(whether it affects ``version``, the version with the fix), or None when
    the affected and the fixed versions do not say the same."""
    inside = any((first is None or first <= version)
                 and (version < last or (closed and version == last))
                 for first, last, closed in said.ranges)
    line = [fix for fix in said.fixes if fix[:2] == version[:2]] or said.fixes
    if inside == (version >= max(line)):
        return None
    return inside, min(fix for fix in line if fix > version) if inside else max(line)


class Shipped:
    """The components in the manifest of the Latest release. FactError when they
    cannot be read. programs: the names of Kubernetes' own programs; packages:
    of the packages in the system image."""

    def __init__(self, facts, programs, packages):
        doc = facts.json(MANIFEST)
        try:
            self.release, self.components = doc["release"], doc["components"]
            known = re.fullmatch(r"v[0-9.]+", self.release) and dict(self.components)
        except (KeyError, TypeError, ValueError):
            known = None
        if not known:
            raise FactError("%s is not in the format of advisories.sh" % MANIFEST)
        try:
            policy = load_policy(facts.repo_path(POLICY))
        except PolicyError as exc:
            raise FactError(str(exc)) from None
        self.facts, self.programs = facts, set(programs) - COMMANDS
        self.policy = [entry for entry in policy if entry.track == "cluster"]
        ours = [*programs, *packages, *texts(self.components), *self.components]
        for entry in policy:
            ours += [entry.name, entry.source, entry.releases or "", *entry.pins, *entry.app_pins,
                     *entry.more_images.values()]
        self.words = set().union(*map(words, ours)) - COMMON

    def _of(self, entry):
        """The names of a policy entry."""
        return {words(name) for name in [entry.name] + [
            pin[:-len(".version")] for pin in entry.pins if pin.endswith(".version")]}

    def _versions(self, entry):
        """The versions of an entry in the manifest, the one that people know
        first; None when that is not known. A chart with numbers of its own has
        two, and nobody says which one a text means."""
        versions = [version for _, version in read_pins(self.components, entry)]
        if entry.line == "chart":
            versions[:0] = [row["appVersion"] for row in
                            self.facts.json(UPSTREAM)["sources"][entry.source]["versions"]
                            if row["version"] == versions[0]] or [None]
        keys = [bumps.parse(version) for version in versions]
        return None if None in keys else keys

    def answer(self, title, text, products=()):
        """The Answer for an entry of the feed, or None: a person has to look.
        products: the ones that its CVE record names."""
        said = read(title, text)
        if not said or any(words(name) != words(said.project) for name in products):
            return None
        entries = [entry for entry in self.policy if words(said.project) in self._of(entry)]
        others = self.programs.union(*(
            {entry.name} for entry in self.policy if entry not in entries))
        if any(names(title + " " + text, other) for other in others):
            return None
        if not entries:
            # Of all that Kubernetes makes, only a CSI driver is never built into
            # something else, or there under another name: it has to be installed.
            project = set(words(said.project)) - COMMON
            return Answer(said.project, None, None, None, None) if project and \
                names(said.project, "CSI driver") and not project & self.words else None
        try:
            versions = self._versions(entries[0]) if len(entries) == 1 else None
        except (FactError, PinError, KeyError, TypeError):
            versions = None
        answers = {affects(said, version) for version in versions or ()}
        if len(answers) != 1 or None in answers:
            return None
        affected, fixed = answers.pop()
        return Answer(entries[0].name, bumps.number(versions[0]), self.release, affected,
                      bumps.number(fixed))
