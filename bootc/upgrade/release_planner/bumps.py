# SPDX-License-Identifier: GPL-3.0-or-later
"""The rules of `release-planner.py bump`: pins, policy and upstream
versions in, updates out. Nothing here reads a file or the network."""

import collections
import datetime
import re

from release_planner.policy import PinError, read_pins, read_steps

MINIMUM_AGE_DAYS = 7
TOO_YOUNG = "younger than %d days" % MINIMUM_AGE_DAYS

VERSION = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:\+[0-9A-Za-z.-]+)?$")
APP_LINE = re.compile(r"^v?(\d+)\.(\d+)(?![0-9])")

# A final version of a source: key is its order; date is a datetime.
Version = collections.namedtuple("Version", "key date app notes")
# What a pin can move to in one line: the newest version old enough (or
# None), the newest one that is too young (or None), the date of the first.
Line = collections.namedtuple("Line", "versions best young since")


class CheckError(Exception):
    """Something about an entry could not be checked: never "no update"."""


def parse(version):
    """The order of a final version, or None (a prerelease, another tag)."""
    match = VERSION.match(version) if isinstance(version, str) else None
    return tuple(int(part) for part in match.groups()) if match else None


def number(key):
    return "%d.%d.%d" % key


def restyle(old, key):
    """The version ``key`` written as ``old`` is: with its v, or without."""
    return ("v" if old.startswith("v") else "") + number(key)


def read_date(text):
    try:
        date = datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError):
        return None
    return date


def write_date(date):
    return date.strftime("%Y-%m-%dT%H:%M:%SZ")


def _rows(sources, source, prefix=""):
    """{key: row} of the final versions in ``source``."""
    doc = sources.get(source)
    if not isinstance(doc, dict):
        raise CheckError("%s: not fetched" % source)
    if "error" in doc:
        raise CheckError("%s: %s" % (source, doc["error"]))
    rows = {}
    for row in doc.get("versions") or []:
        tag = str(row.get("version"))
        key = parse(tag[len(prefix):]) if tag.startswith(prefix) else None
        if key and not row.get("prerelease"):
            rows.setdefault(key, row)
    return rows


class Candidates:
    """The upstream versions of one policy entry."""

    def __init__(self, entry, sources, today):
        self.entry = entry
        # A version counts once 7 full days passed at the start of today:
        # only the date is known, so never less than 7 days.
        self.newest_date = (datetime.datetime.combine(today, datetime.time())
                            - datetime.timedelta(days=MINIMUM_AGE_DAYS))
        self.rows = _rows(sources, entry.source, "" if entry.releases else entry.tag_prefix)
        self.releases = (_rows(sources, entry.releases, entry.tag_prefix)
                         if entry.releases else None)

    def old_enough(self, version):
        return version.date <= self.newest_date

    def version(self, key):
        """The Version ``key``, dated by its GitHub release where the policy
        names a repository. CheckError without a date."""
        row, release = self.rows[key], None
        date = read_date(row.get("date"))
        if self.releases is not None:
            release = self.releases.get(key)
            if release:
                date = read_date(release.get("date"))
            elif date and date <= self.newest_date:
                raise CheckError("%s has no GitHub release in %s"
                                 % (number(key), self.entry.releases))
        if date is None:
            raise CheckError("%s: no date for %s" % (self.entry.source, number(key)))
        notes = (release or row).get("url")
        if not notes and self.entry.notes:
            notes = self.entry.notes.replace("{version}", number(key))
        return Version(key, date, row.get("appVersion"), notes)

    def _app_line(self, key):
        match = APP_LINE.match(str(self.rows[key].get("appVersion") or ""))
        if not match:
            raise CheckError("%s: no application version for the chart %s"
                             % (self.entry.source, number(key)))
        return tuple(int(part) for part in match.groups())

    def line(self, key):
        """What versions of the same line share."""
        if self.entry.line == "chart":
            return key[:1] + self._app_line(key)
        return key[:2]

    def line_name(self, key):
        if self.entry.line == "chart":
            return "chart %d, application %d.%d" % self.line(key)
        return "%d.%d" % key[:2]

    def newer(self, pinned):
        """{line: Line} of the versions newer than ``pinned``."""
        if pinned not in self.rows:
            raise CheckError("%s does not list the pinned version %s"
                             % (self.entry.source, number(pinned)))
        lines = {}
        for key in sorted(key for key in self.rows if key > pinned):
            lines.setdefault(self.line(key), []).append(key)
        return lines

    def assess(self, keys):
        versions = [self.version(key) for key in keys]
        best = [version for version in versions if self.old_enough(version)]
        young = [version for version in versions if not self.old_enough(version)]
        return Line(versions, best[-1] if best else None, young[-1] if young else None,
                    min(version.date for version in versions))

    def why_out_of_line(self, pinned, key, has_steps):
        old, new = pinned[:2], key[:2]
        why = []
        if self.entry.line == "chart":
            if old[0] != new[0]:
                why.append("chart major")
            old, new = self._app_line(pinned), self._app_line(key)
        if old != new:
            why.append("component major" if old[0] != new[0] else "component minor")
            if has_steps:
                why.append("new component upgrade path step")
        return why or ["the policy leaves every update to a human"]


def _update(entry, candidates, pinned, pins, version):
    """One update, as the output shows it. pins: [(pin, version text)]."""
    update = {
        "name": entry.name, "from": pins[0][1], "to": restyle(pins[0][1], version.key),
        "released": write_date(version.date), "notes": version.notes,
        "lab": entry.lab, "nodeImage": entry.node_image,
        "pins": [{"pin": pin, "from": text, "to": restyle(text, version.key)}
                 for pin, text in pins],
    }
    if entry.line == "chart":
        update["app"] = {"from": candidates.rows[pinned]["appVersion"], "to": version.app}
    return update


def _waiting(update, group, why):
    return {"name": update["name"], "group": group, "from": update["from"], "to": update["to"],
            "released": update["released"], "notes": update["notes"], "why": why}


def _pinned(pins):
    """The one version that all of ``pins`` have."""
    keys = {parse(text) for _, text in pins}
    if None in keys:
        raise CheckError("not a final version: %s"
                         % ", ".join("%s %s" % pin for pin in pins if not parse(pin[1])))
    if len(keys) > 1:
        raise CheckError("its pins disagree: %s" % ", ".join("%s %s" % pin for pin in pins))
    return keys.pop()


def _check(entry, components, sources, today):
    """(moves, out of line) of an entry. moves: [(group, update, usable)],
    not usable when the version is too young."""
    candidates = Candidates(entry, sources, today)
    pins, steps = read_pins(components, entry), read_steps(components, entry)
    moves, out = [], []

    def in_line(group, pinned, some_pins, line):
        version = line.best or line.young
        moves.append((group, _update(entry, candidates, pinned, some_pins, version),
                      bool(line.best)))

    pinned = _pinned(pins)
    for line, keys in candidates.newer(pinned).items():
        found = candidates.assess(keys)
        if entry.line != "none" and line == candidates.line(pinned):
            in_line(entry.group, pinned, pins, found)
        else:
            version = found.best or found.young
            update = _update(entry, candidates, pinned, pins, version)
            if not found.best:
                moves.append((None, update, False))
                continue
            update.update(line=candidates.line_name(version.key), since=write_date(found.since),
                          versions=[number(version.key) for version in found.versions],
                          why=candidates.why_out_of_line(pinned, version.key, bool(steps)))
            out.append(update)
    for step in steps if entry.line != "none" else []:
        pinned = _pinned([step])
        keys = candidates.newer(pinned).get(candidates.line(pinned))
        if keys:
            in_line("%s step %s" % (entry.name, candidates.line_name(pinned)), pinned, [step],
                    candidates.assess(keys))
    return moves, out


def decide(policy, components, sources, today):
    """The output of `bump` (commands/bump.py documents it)."""
    groups, blocked = collections.OrderedDict(), {}
    doc = {"inLine": [], "outOfLine": [], "waiting": [], "errors": [], "checked": []}
    for entry in policy:
        groups.setdefault(entry.group, [])
        try:
            moves, out = _check(entry, components, sources, today)
            doc["checked"].append({"name": entry.name,
                                   "version": read_pins(components, entry)[0][1]})
        except (CheckError, PinError) as exc:
            doc["errors"].append({"name": entry.name, "error": str(exc)})
            blocked.setdefault(entry.group, []).append(entry.name)
            continue
        doc["outOfLine"] += out
        for group, update, usable in moves:
            if usable:
                groups.setdefault(group, []).append(update)
            else:
                doc["waiting"].append(_waiting(update, group, TOO_YOUNG))
                if group:
                    blocked.setdefault(group, []).append(entry.name)
    # A group moves whole or not at all: a part that has a newer version it
    # cannot take, or that could not be checked, holds the others.
    for group, updates in groups.items():
        if group in blocked:
            doc["waiting"] += [_waiting(update, group, "moves with " + ", ".join(blocked[group]))
                               for update in updates]
        elif updates:
            doc["inLine"].append({"group": group, "lab": any(u["lab"] for u in updates),
                                  "updates": updates})
    return doc


def sources_to_fetch(policy, components):
    """{source: [versions it must list]}: the pinned ones and the steps."""
    wanted = collections.OrderedDict()
    for entry in policy:
        versions = [read_pins(components, entry)[0][1]]
        versions += [text for _, text in read_steps(components, entry)]
        versions = [text[1:] if text.startswith("v") else text for text in versions]
        for source in filter(None, (entry.source, entry.releases)):
            prefix = entry.tag_prefix if source.startswith("github:") else ""
            listed = wanted.setdefault(source, [])
            listed += [prefix + text for text in versions if prefix + text not in listed]
    return wanted
