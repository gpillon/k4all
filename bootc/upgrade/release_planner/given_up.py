# SPDX-License-Identifier: GPL-3.0-or-later
"""The releases that a person gave up: the list `givenUp` of releases.yaml (k4all#413,
ADR-0019). Nothing here reads a file or the network.

    givenUp:
      - version: v2.9.0
        date: 2027-01-08
        reason: Cilium 1.21 loses the routes of a node that restarts.
        wasLatest: false
        replacedBy: v2.10.0     # once that one is listed
        kubernetesGoesBack: true    # only then, and only when a person accepts it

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
DOCS = "Giving up a minor"      # the part of docs/releasing.md
FIELDS = ("version", "date", "reason", "wasLatest", "replacedBy", "kubernetesGoesBack")
OPERATOR = "k4all-operator"

# An entry of the list. was_latest: whether a cluster can have got it by itself, as the
# person says who wrote it. replaced_by: the release that took its place, or None.
# kubernetes_back: a person accepted that a cluster that was installed from it cannot go
# on: see goes_back().
GivenUp = collections.namedtuple("GivenUp", "version date reason was_latest replaced_by kubernetes_back",
                                 defaults=(False,))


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
    back = row.get("kubernetesGoesBack", False)
    if not isinstance(back, bool) or back and row["wasLatest"]:
        raise ValueError("%s in `%s` has `kubernetesGoesBack: %s`: it is `true` or not there, and "
                         "only for a release that was never Latest" % (version, LIST, back))
    return GivenUp(version, date, " ".join(reason.split()), row["wasLatest"], replaced_by, back)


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
             **({"replacedBy": entry.replaced_by} if entry.replaced_by else {}),
             **({"kubernetesGoesBack": True} if entry.kubernetes_back else {})}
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


def _replaced(entry, listed, found):
    """What is wrong with `replacedBy` of ``entry``, or None. listed: the versions of the
    two other lists. found: read()."""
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
    if after in found and entry.was_latest:
        return ("%s was Latest, so `replacedBy` has to name a release that is listed: %s can only "
                "be given up in the pull request of the release that takes the place of both"
                % (version, after))
    if after in found:
        return ("%s has `replacedBy: %s`, which was given up too: take that line out, until the "
                "release that takes the place of both is listed" % (version, after))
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
        wrong += filter(None, [_replaced(entry, listed - set(found), found)])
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


def _is_older(new, old):
    """Whether the version ``new`` of a component is older than ``old``. One that is no
    version, as latest, is no older one: nothing can be said of it."""
    tool = versions.tool()
    keys = [tool.parse_version(text.split("+", 1)[0]) if tool.is_version(text.split("+", 1)[0])
            else None for text in (new, old)]
    return None not in keys and keys[0] < keys[1]


def goes_back(entry, version, old, new):
    """[a sentence]: what ``version``, a release after the given-up ``entry``, may not take
    back. old, new: ({component: version}, the version of Kubernetes) of the two.

    A release that was never Latest is on no cluster by itself, so its components may go
    back. Not the operator: an older one that finds the migrations of a newer one does
    nothing any more. And Kubernetes only when a person accepts what that means."""
    names = [name for name in sorted(old[0]) if name in new[0]
             and (entry.was_latest or name == OPERATOR) and _is_older(new[0][name], old[0][name])]
    found = ["%s pins %s %s, and %s, which was given up, had %s: a cluster on it would go back"
             % (version, name, new[0][name], entry.version, old[0][name]) for name in names]
    minors = [versions.tool().k8s_minor(kubernetes) for kubernetes in (new[1], old[1])]
    if entry.was_latest and _is_older(new[1], old[1]):
        found.append("%s has Kubernetes %s, and %s, which was Latest and was given up, had %s: "
                     "clusters run it, and Kubernetes does not go back"
                     % (version, new[1], entry.version, old[1]))
    elif minors[0] < minors[1] and not entry.kubernetes_back:
        found.append(
            "%s has Kubernetes %s, and %s, which was given up, had %s. Kubernetes does not go back to "
            "an older minor, and the tool of a node refuses that hop: a cluster that somebody "
            "installed from %s cannot go to %s, and has to be installed again. When a person accepts "
            "that: write `kubernetesGoesBack: true` on %s in `%s`, and put it into the text of its "
            "GitHub release (docs/releasing.md, \"%s\")" % (
                version, new[1], entry.version, old[1], entry.version, version, entry.version, LIST,
                DOCS))
    return found
