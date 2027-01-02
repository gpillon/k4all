# SPDX-License-Identifier: GPL-3.0-or-later
"""The rules of `release-planner.py bump`: pins, policy and upstream
versions in, updates out. Nothing here reads a file or the network."""

import collections
import datetime
import re

from release_planner.policy import PinError, read_app_pins, read_digests, read_pins, read_steps

MINIMUM_AGE_DAYS = 7
TOO_YOUNG = "younger than %d days" % MINIMUM_AGE_DAYS

VERSION = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:\+[0-9A-Za-z.-]+)?$")
APP_LINE = re.compile(r"^v?(\d+)\.(\d+)(?![0-9])")

# A final version of a source: key is its order; date is a datetime, its
# release's. newest is the youngest date of that and of what the pins take: the
# chart or tag itself, and the images pinned by digest. It is what the 7 days
# count from: something can be pushed again under a version of last month.
Version = collections.namedtuple("Version", "key date newest app notes")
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


def _rows(sources, source, prefix="", final=None):
    """{key: row} of the final versions in ``source``. ``final``: what the
    tag of a final version looks like, where its number does not tell."""
    doc = sources.get(source)
    if not isinstance(doc, dict):
        raise CheckError("%s: not fetched" % source)
    if "error" in doc:
        raise CheckError("%s: %s" % (source, doc["error"]))
    rows = {}
    for row in doc.get("versions") or []:
        tag = str(row.get("version"))
        key = parse(tag[len(prefix):]) if tag.startswith(prefix) else None
        if key and not row.get("prerelease") and (final is None or final.search(tag)):
            rows.setdefault(key, row)
    return rows


read_rows = _rows       # for the release notes


class Candidates:
    """The upstream versions of one policy entry. digests: {pin: digest} of
    its images that are pinned by digest. now: a person asked for it, so every
    version is old enough (take_now.py)."""

    def __init__(self, entry, sources, today, digests=None, now=False):
        self.entry = entry
        self.digests = digests or {}
        self.images = {pin: _rows(sources, "oci:" + pin) for pin in self.digests}
        # A version counts once 7 full days passed at the start of today:
        # only the date is known, so never less than 7 days.
        self.start = datetime.datetime.combine(today, datetime.time())
        self.newest_date = (datetime.datetime.max if now else
                            self.start - datetime.timedelta(days=MINIMUM_AGE_DAYS))
        self.rows = _rows(sources, entry.source, "" if entry.releases else entry.tag_prefix,
                          entry.final)
        self.tags = {str(row.get("version")): row for row in sources[entry.source]["versions"]}
        self.releases = (_rows(sources, entry.releases, entry.tag_prefix)
                         if entry.releases else None)

    def too_young(self, version):
        """Why the 7-day rule keeps the version back, or None."""
        if version.newest <= self.newest_date:
            return None
        return TOO_YOUNG if version.date > self.newest_date else "its chart or image is " + TOO_YOUNG

    def age(self, version):
        """The full days that count for the 7-day rule."""
        return max((self.start - version.newest).days, 0)

    def _taken(self, key):
        """(source, row) of each thing that the pins take at the version ``key``:
        what the source or the registry says about it. What is not there is left
        out."""
        row = self.rows[key]
        yield self.entry.source, row
        for variant in self.entry.variants:
            yield self.entry.source, self.tags.get(str(row["version"]) + variant)
        for pin, rows in self.images.items():
            yield "oci:" + pin, rows.get(key if pin in self.entry.pins
                                         else parse(row.get("appVersion")))

    def _dates(self, key):
        """When each of those was made or pushed. CheckError when one does not
        say: it may be of today."""
        for source, row in self._taken(key):
            if row:
                date = read_date(row.get("date"))
                if date is None:
                    raise CheckError("%s: no date for %s" % (source, row["version"]))
                yield date

    def version(self, key):
        """The Version ``key``, dated by its GitHub release where the policy
        names a repository. CheckError without a date of the release, or of
        something that the pins take."""
        row, release = self.rows[key], None
        date = read_date(row.get("date"))
        if self.releases is not None:
            release = self.releases.get(key)
            if release:
                date = read_date(release.get("date"))
            elif date and date <= self.newest_date:
                raise CheckError("%s has no GitHub release in %s"
                                 % (number(key), self.entry.releases))
        for variant in self.entry.variants if date and date <= self.newest_date else ():
            tag = str(row["version"]) + variant
            if tag not in self.tags:
                raise CheckError("%s has no %s" % (self.entry.source, tag))
        if date is None:
            raise CheckError("%s: no date for %s" % (self.entry.source, number(key)))
        notes = (release or row).get("url")
        if not notes and self.entry.notes:
            notes = self.entry.notes.replace("{version}", number(key))
        return Version(key, date, max([date, *self._dates(key)]), row.get("appVersion"), notes)

    def app(self, key):
        """The application's version of the chart ``key``, for appPins."""
        app = parse(self.rows[key].get("appVersion"))
        if not app:
            raise CheckError("%s: the chart %s has no final application version"
                             % (self.entry.source, number(key)))
        return app

    def move(self, pin, text, key):
        """One place to edit: ``pin`` from ``text`` to the version ``key``."""
        move = {"pin": pin, "from": text, "to": restyle(text, key)}
        if pin in self.digests:
            digest = self.images[pin].get(key, {}).get("digest")
            if not digest:
                raise CheckError("no digest for %s:%s" % (pin, move["to"]))
            move["digest"] = {"from": self.digests[pin], "to": digest}
        return move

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
        best = [version for version in versions if not self.too_young(version)]
        young = [version for version in versions if self.too_young(version)]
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


def _update(entry, candidates, pinned, pins, version, app_pins=()):
    """One update, as the output shows it. pins, app_pins: [(pin, version
    text)]; an app pin moves when the chart's application does."""
    app_moves = []
    if app_pins and candidates.app(version.key) != candidates.app(pinned):
        app_moves = [candidates.move(pin, text, candidates.app(version.key))
                     for pin, text in app_pins]
    update = {
        "name": entry.name, "from": pins[0][1], "to": restyle(pins[0][1], version.key),
        "released": write_date(version.date), "notes": version.notes,
        "lab": entry.lab, "nodeImage": entry.node_image, "track": entry.track,
        "byHand": entry.by_hand,
        "pins": [candidates.move(pin, text, version.key) for pin, text in pins] + app_moves,
    }
    if entry.line == "chart":
        update["app"] = {"from": candidates.rows[pinned]["appVersion"], "to": version.app}
    return update


def _not_yet(update, group, why):
    return {"name": update["name"], "group": group, "from": update["from"], "to": update["to"],
            "released": update["released"], "notes": update["notes"], "track": update["track"],
            "pins": update["pins"], "why": why}


def _pinned(pins):
    """The one version that all of ``pins`` have."""
    keys = {parse(text) for _, text in pins}
    if None in keys:
        raise CheckError("not a final version: %s"
                         % ", ".join("%s %s" % pin for pin in pins if not parse(pin[1])))
    if len(keys) > 1:
        raise CheckError("its pins disagree: %s" % ", ".join("%s %s" % pin for pin in pins))
    return keys.pop()


def _check(entry, components, sources, today, now):
    """(moves, out of line) of an entry. moves: [(group, update, why it is too
    young or None)]. now: as for Candidates; then an update in line has its age
    too, and the versions of its line, for the holds."""
    candidates = Candidates(entry, sources, today, read_digests(components, entry), now)
    pins, steps = read_pins(components, entry), read_steps(components, entry)
    app_pins = read_app_pins(components, entry)
    moves, out = [], []

    def in_line(group, pinned, some_pins, line, app_pins=()):
        version = line.best or line.young
        update = _update(entry, candidates, pinned, some_pins, version, app_pins)
        if now:
            update.update(age=candidates.age(version),
                          versions=[number(each.key) for each in line.versions])
        moves.append((group, dict(update, since=write_date(line.since)),
                      candidates.too_young(version)))

    pinned = _pinned(pins)
    lines = candidates.newer(pinned)
    for pin, text in app_pins:
        if parse(text) != candidates.app(pinned):
            raise CheckError("%s is %s, and the pinned chart's application is %s"
                             % (pin, text, number(candidates.app(pinned))))
    for line, keys in lines.items():
        found = candidates.assess(keys)
        if entry.line != "none" and line == candidates.line(pinned):
            in_line(entry.group, pinned, pins, found, app_pins)
        else:
            version = found.best or found.young
            update = _update(entry, candidates, pinned, pins, version, app_pins)
            if not found.best:
                moves.append((None, update, candidates.too_young(version)))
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


def decide(policy, components, sources, today, now=()):
    """The output of `bump` (commands/bump.py documents it). now: the names of the entries
    for which the age does not count."""
    groups, blocked = collections.OrderedDict(), {}
    doc = {"inLine": [], "outOfLine": [], "notYet": [], "errors": [], "checked": []}
    for entry in policy:
        groups.setdefault(entry.group, [])
        try:
            moves, out = _check(entry, components, sources, today, entry.name in now)
            doc["checked"].append({"name": entry.name,
                                   "version": read_pins(components, entry)[0][1]})
        except (CheckError, PinError) as exc:
            doc["errors"].append({"name": entry.name, "error": str(exc)})
            blocked.setdefault(entry.group, []).append(entry.name)
            continue
        doc["outOfLine"] += out
        if (out or any(group is None for group, _, _ in moves)) \
                and entry.group not in [group for group, _, _ in moves]:
            # it has something newer, and nothing of that is in line
            blocked.setdefault(entry.group, []).append(entry.name)
        for group, update, too_young in moves:
            if not too_young:
                groups.setdefault(group, []).append(update)
            else:
                doc["notYet"].append(_not_yet(update, group, too_young))
                if group:
                    blocked.setdefault(group, []).append(entry.name)
    # A group moves whole or not at all (k4all#230, story 24): a part keeps the
    # others back when it could not be checked, or when it has newer versions
    # and cannot take one of its own line now. A part with nothing newer does not.
    for group, updates in groups.items():
        if group in blocked:
            doc["notYet"] += [_not_yet(update, group, "moves with " + ", ".join(blocked[group]))
                               for update in updates]
        elif updates:
            doc["inLine"].append({"group": group, "lab": any(u["lab"] for u in updates),
                                  "track": updates[0]["track"], "updates": updates})
    return doc


def sources_to_fetch(policy, components):
    """{source: [versions it must list]}: the pinned ones and the steps.
    An image pinned by digest needs its registry too."""
    wanted = collections.OrderedDict()
    for entry in policy:
        versions = [read_pins(components, entry)[0][1]]
        versions += [text for _, text in read_steps(components, entry)]
        versions = [text[1:] if text.startswith("v") else text for text in versions]
        for source in filter(None, (entry.source, entry.releases)):
            prefix = entry.tag_prefix if source.startswith("github:") else ""
            listed = wanted.setdefault(source, [])
            listed += [prefix + text for text in versions if prefix + text not in listed]
        texts = dict(read_pins(components, entry) + read_app_pins(components, entry))
        for pin in read_digests(components, entry):
            wanted.setdefault("oci:" + pin, []).append(texts[pin].removeprefix("v"))
    return wanted
