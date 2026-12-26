# SPDX-License-Identifier: GPL-3.0-or-later
"""The releases that a person gave up: the list `givenUp` of releases.yaml (k4all#413,
ADR-0019). Nothing here reads a file or the network.

    givenUp:
      - version: v2.9.0
        date: 2027-01-08
        reason: Cilium 1.21 loses the routes of a node that restarts.
        wasLatest: false
        replacedBy: v2.10.0     # once that one is listed

A minor cannot be blocked: no node gets past a blocked minor. So a bad one leaves
`releases`, for good, and the next minor number takes its place. Its patches leave with
it. A node patch can leave too, when it was never Latest.

build-graph.py copies the list into the published graph. The published tools do not
read it. Everybody can read the reason there, so it is a sentence for everybody.
"""

import collections
import datetime

from release_planner import versions

LIST = "givenUp"
FIELDS = ("version", "date", "reason", "wasLatest", "replacedBy")

# An entry of the list. was_latest: whether a cluster can have got it by itself, as the
# person says who wrote it. replaced_by: the release that took its place, or None.
GivenUp = collections.namedtuple("GivenUp", "version date reason was_latest replaced_by")


def _day(value):
    """The date of an entry, YYYY-MM-DD: YAML makes a date of it, a quoted one is a text."""
    if isinstance(value, datetime.datetime) or not isinstance(value, (datetime.date, str)):
        raise ValueError
    return datetime.date.fromisoformat(str(value)).isoformat()


def _read(row, number):
    """The GivenUp of an entry. ValueError, a sentence without its full stop."""
    if not isinstance(row, dict) or not isinstance(row.get("version"), str) \
            or versions.release_key(row["version"]) is None:
        raise ValueError("entry %d of `%s` has no version vX.Y.Z" % (number, LIST))
    version, reason = row["version"], row.get("reason")
    unknown = sorted(str(key) for key in set(row) - set(FIELDS))
    if unknown:
        raise ValueError("%s in `%s` has a field that is none of its own: %s"
                         % (version, LIST, ", ".join(unknown)))
    try:
        date = _day(row.get("date"))
    except ValueError:
        raise ValueError("%s in `%s` has no `date` of the form 2027-01-08"
                         % (version, LIST)) from None
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("%s in `%s` has no `reason`: say in one sentence why it was given up"
                         % (version, LIST))
    if not isinstance(row.get("wasLatest"), bool):
        raise ValueError("%s in `%s` needs `wasLatest: true` or `wasLatest: false`. When it is "
                         "not sure, it was Latest" % (version, LIST))
    replaced_by = row.get("replacedBy")
    if replaced_by is not None and not (isinstance(replaced_by, str)
                                        and versions.release_key(replaced_by)):
        raise ValueError("%s in `%s` has `replacedBy: %s`, which is no version vX.Y.Z"
                         % (version, LIST, replaced_by))
    return GivenUp(version, date, " ".join(reason.split()), row["wasLatest"], replaced_by)


def read(doc):
    """{version: GivenUp} of releases.yaml or of a published graph. ValueError: an entry
    that cannot be read is no reason to take its release for a good one."""
    rows, found = doc.get(LIST), {}
    if rows is None:
        return found
    if not isinstance(rows, list):
        raise ValueError("`%s` is not a list" % LIST)
    for number, row in enumerate(rows, 1):
        entry = _read(row, number)
        if entry.version in found:
            raise ValueError("%s is in `%s` twice" % (entry.version, LIST))
        found[entry.version] = entry
    return found


def as_rows(found):
    """The list as the published graph has it."""
    return [{"version": entry.version, "date": entry.date, "reason": entry.reason,
             "wasLatest": entry.was_latest,
             **({"replacedBy": entry.replaced_by} if entry.replaced_by else {})}
            for entry in found.values()]


def is_minor(version):
    return versions.release_key(version)[2] == 0


def minor_of(version):
    """The release that opens the stream of ``version``."""
    return "v%d.%d.0" % versions.release_key(version)[:2]


def _names(row, kind):
    """[(field, the release that it names)] of an entry of another list."""
    tool, fields = versions.tool(), ("minFrom",) if kind == "releases" else ("imageRelease",)
    return [(field, tool.normalize_version(str(row[field])))
            for field in fields + ("takenOverBy", "fixedBy") if tool.is_version(str(row.get(field)))]


def _replaced(entry, listed):
    """What is wrong with `replacedBy` of ``entry``, or None. listed: the versions of the
    two other lists."""
    version, after = entry.version, entry.replaced_by
    if after is None:
        # A saved plan of a node can name it, and the tool starts that hop when the graph
        # does not list the release any more.
        return entry.was_latest and (
            "%s was Latest, so nodes can have a saved plan that names it: it stays in `releases` "
            "with `blocked: true` until the pull request of the release that takes its place, "
            "which `replacedBy` names" % version) or None
    if versions.release_key(after) <= versions.release_key(version):
        return "%s has `replacedBy: %s`, which is no newer release" % (version, after)
    if is_minor(version) and not is_minor(after):
        return ("%s has `replacedBy: %s`: only the next minor takes the place of a minor, because "
                "a patch cannot change the Kubernetes minor" % (version, after))
    if after not in listed:
        return ("%s has `replacedBy: %s`, which releases.yaml does not list: write it in the pull "
                "request that lists that release" % (version, after))
    return None


def _rows(doc):
    """[(list, version, entry)] of the two other lists. What cannot be read there is for the
    rules of the upgrade tool."""
    tool = versions.tool()
    return [(kind, tool.normalize_version(str(row["version"])), row)
            for kind in ("releases", "clusterPatches") for row in doc.get(kind) or []
            if isinstance(row, dict) and tool.is_version(str(row.get("version")))]


def problems(doc):
    """What the file alone shows to be wrong, as sentences without their full stop. doc:
    releases.yaml."""
    try:
        found = read(doc)
    except ValueError as exc:
        return [str(exc)]
    rows, wrong = _rows(doc), []
    listed = {version for _, version, _ in rows}
    for version, entry in found.items():
        if version in listed:
            wrong.append("%s was given up, and is listed as a release too: a number is never used "
                         "again" % version)
        if entry.was_latest and not is_minor(version) and minor_of(version) not in found:
            wrong.append("%s is a patch that was Latest: it stays listed, with `blocked: true`, "
                         "and is not given up" % version)
            continue
        wrong += filter(None, [_replaced(entry, listed - set(found))])
    for kind, version, row in rows:
        if version not in found and versions.release_key(version) and minor_of(version) in found:
            wrong.append("%s is a patch of %s, which was given up: the next release is the next "
                         "minor" % (version, minor_of(version)))
        wrong += ["%s has `%s: %s`, which was given up" % (version, field, named)
                  for field, named in _names(row, kind) if named in found]
    return wrong


def lost(before, doc):
    """The releases that the graph ``before``, of the release before, gave up and that
    ``doc`` does not, as sentences. The number of a lost one could be used again."""
    now = read(doc)
    return ["%s was given up in the graph of the release before, and `%s` does not have it: it "
            "stays there for good" % (version, LIST) for version in read(before) if version not in now]
