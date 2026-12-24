# SPDX-License-Identifier: GPL-3.0-or-later
"""The rules of `release-planner.py coupled-pins`: the bump policy and the
pins of two trees in, reasons out. Nothing here reads a file."""

import collections

from release_planner.policy import read_minors, read_places

# What a change did to the places of some pins. old, new: {(place, version, digest)}.
Change = collections.namedtuple("Change", "old new")


def _change(old, new, pins):
    return Change(*(set().union(*(read_places(tree, pin) for pin in pins))
                    for tree in (old, new)))


def _number(version):
    return version.removeprefix("v")


def _versions(places):
    return {_number(version) for _, version, _ in places}


def _moved(change):
    """Whether the version changed; what is new to the pins did not move."""
    return bool(change.old and change.new) and _versions(change.old) != _versions(change.new)


def _listed(places):
    return ", ".join("%s (%s)" % (place, version + ("@" + digest if digest else ""))
                     for place, version, digest in sorted(places, key=str))


def _apart(change, pins, new):
    """Why the places of ``pins`` do not have one version, or None."""
    missing = [pin for pin in pins if not read_places(new, pin)]
    if missing:
        return "no place has %s" % ", ".join(missing)
    digests = [{use[1:] for use in read_places(new, pin)} for pin in pins]
    if len(_versions(change.new)) == 1 and all(len(uses) == 1 for uses in digests):
        return None
    left = change.new & change.old
    if left and left != change.new:
        return "moved: %s; did not move: %s" % (_listed(change.new - left), _listed(left))
    return "its places disagree: %s" % _listed(change.new)


def _same_digest(change):
    """The places whose tag moved while the digest, which decides what
    runs, stayed."""
    before = {(place, digest): version for place, version, digest in change.old if digest}
    return {(place, version, digest) for place, version, digest in change.new
            if before.get((place, digest), version) != version}


def _other_minors(entry, pins, new):
    """Why the places of ``minorPins`` do not have the minor of the entry's
    version, or None. pins: the places of that version."""
    versions = _versions(pins)
    if len(versions) != 1:
        return None     # _apart says it
    minor = ".".join(versions.pop().split(".")[:2])
    wrong = []
    for pin in entry.minor_pins:
        places = read_minors(new, pin)
        wrong += ["%s (%s)" % (place, text) for place, text, found in places if found != minor]
        if not places:
            wrong.append("%s (not found)" % pin)
    if not wrong:
        return None
    return "%s wants the minor %s in: %s" % (_listed(pins), minor, ", ".join(sorted(wrong)))


def _check_entry(entry, old, new):
    """(red, warnings, whether its version moved, its coupled pins changed)."""
    pins, app = _change(old, new, entry.pins), _change(old, new, entry.app_pins)
    minors = Change(*(set().union(*(read_minors(tree, pin) for pin in entry.minor_pins))
                      for tree in (old, new)))
    red, warnings = [], []
    why = _other_minors(entry, pins.new, new)
    if why and (pins.old != pins.new or minors.old != minors.new):
        red.append("%s moved in part: %s" % (entry.name, why))
    elif why:
        warnings.append("%s: %s. This change did not touch them" % (entry.name, why))
    for change, names in ((pins, entry.pins), (app, entry.app_pins)):
        why = _apart(change, names, new) if names else None
        if why and change.old != change.new:
            red.append("%s moved in part: %s" % (entry.name, why))
        elif why:
            warnings.append("%s: %s. This change did not touch them" % (entry.name, why))
        stale = _same_digest(change)
        if stale:
            red.append("%s moved in part: the tag moved and its digest did not: %s"
                       % (entry.name, _listed(stale)))
    if _moved(app) and not _moved(pins) and pins.old:
        red.append("%s moved in part: moved: %s; did not move: %s, the chart that decides "
                   "the image's version" % (entry.name, _listed(app.new), _listed(pins.new)))
    elif _moved(pins) and app.old and not _moved(app):
        warnings.append("%s: the chart moved to %s and its image did not: %s. Right only if "
                        "the new chart has the same application version"
                        % (entry.name, _listed(pins.new), _listed(app.new)))
    coupled = len(pins.new | app.new | minors.new) > 1
    return red, warnings, _moved(pins), coupled and any(
        change.old != change.new for change in (pins, app, minors))


def check(policy, old, new):
    """(red reasons, warnings, other lines). old, new: what
    policy.load_pinned gives for the tree before and after the change."""
    red, warnings, changed = [], [], []
    groups = collections.OrderedDict()
    for entry in policy:
        reasons, doubts, moved, touched = _check_entry(entry, old, new)
        red += reasons
        warnings += doubts
        groups.setdefault(entry.group, []).append((entry, moved))
        if touched:
            changed.append(entry.name)
    for group, parts in groups.items():
        left = [entry for entry, moved in parts if not moved]
        if len(parts) == 1 or len(left) == len(parts):
            continue
        changed += [entry.name for entry, moved in parts if moved and entry.name not in changed]
        if left:
            warnings.append(
                "the group %s moved in part: moved: %s; did not move: %s. Right only if there "
                "is no newer version of it to take" % tuple([group] + [
                    _listed(set().union(*(read_places(new, pin) for entry in side
                                          for pin in entry.pins)))
                    for side in ([entry for entry, moved in parts if moved], left)]))
    lines = (["Coupled pins changed: %s." % ", ".join(changed)] if changed
             else ["No coupled pin changed."])
    return red, warnings, lines
