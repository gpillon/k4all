# SPDX-License-Identifier: GPL-3.0-or-later
"""Blocks a release in the text of releases.yaml, for the release bot (k4all#255).
Only the lines of its entry change: a YAML round trip would lose the comments and
the layout."""

import copy

from release_planner import versions
from release_planner.manifest_edit import EditError

LISTS = ("releases", "clusterPatches")


def _rows(doc, version):
    """[(list, number)] of the entries of ``version``."""
    normalize = versions.tool().normalize_version
    return [(name, number) for name in LISTS for number, row in enumerate(doc.get(name) or [])
            if normalize(str(row["version"])) == version]


def block(text, version, field, release):
    """``text`` with `blocked: true` and ``field``: ``release`` on the entry of
    ``version``, in the place of what it has. EditError, and no text, when that
    cannot be done."""
    import yaml
    doc = yaml.safe_load(text)
    found = _rows(doc, version)
    if len(found) != 1:
        raise EditError("releases.yaml has %d entries of %s" % (len(found), version))
    ((name, number),) = found
    lists = {key.value: value for key, value in yaml.compose(text, Loader=yaml.SafeLoader).value}
    entry = {key.value: (key, value) for key, value in lists[name].value[number].value}
    key, value = entry["version"]
    fields = {"blocked": "true", field: release}
    new = "".join("\n%s%s: %s" % (" " * key.start_mark.column, *one)
                  for one in fields.items() if one[0] not in entry)
    end = text.find("\n", value.end_mark.index)
    edits = [(end, end, new)] if end >= 0 else []
    for one in fields.keys() & entry.keys():
        mark = entry[one][1]
        edits.append((mark.start_mark.index, mark.end_mark.index, fields[one]))
    for start, end, new in sorted(edits, reverse=True):
        text = text[:start] + new + text[end:]
    wanted = copy.deepcopy(doc)
    wanted[name][number].update({"blocked": True, field: release})
    try:
        written = yaml.safe_load(text)
    except yaml.YAMLError:
        written = None
    if written != wanted:
        raise EditError("the entry of %s in releases.yaml is not written as the others: block it "
                        "by hand" % version)
    return text
