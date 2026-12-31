# SPDX-License-Identifier: GPL-3.0-or-later
"""Changes releases.yaml as a text, for the release bot: it blocks a release
(k4all#255), or writes the entry of a cluster patch that the cluster track cuts
(k4all#257), or of a node patch that the node track prepares (k4all#262). Only the lines of that entry change: a YAML round trip would lose the
comments and the layout."""

import copy
import textwrap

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
    ``version``. EditError, and no text, when that cannot be done."""
    import yaml
    doc = yaml.safe_load(text)
    found = _rows(doc, version)
    if len(found) != 1:
        raise EditError("releases.yaml has %d entries of %s" % (len(found), version))
    ((name, number),) = found
    lists = {key.value: value for key, value in yaml.compose(text, Loader=yaml.SafeLoader).value}
    entry = {key.value: (key, value) for key, value in lists[name].value[number].value}
    key, value = entry["version"]
    new = "".join("\n%s%s: %s" % (" " * key.start_mark.column, *line) for line in (
        [] if "blocked" in entry else [("blocked", "true")]) + [(field, release)])
    end = text.find("\n", value.end_mark.index)
    edits = [(end, end, new)] if end >= 0 else []
    if "blocked" in entry:
        mark = entry["blocked"][1]
        edits.append((mark.start_mark.index, mark.end_mark.index, "true"))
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


WIDTH = 78      # of the lines of releases.yaml


def _notes_text(notes):
    return "    notes: >-\n%s\n" % textwrap.fill(
        " ".join(notes.split()), WIDTH, initial_indent=" " * 6, subsequent_indent=" " * 6,
        break_long_words=False, break_on_hyphens=False)


def _entry_text(version, image, notes):
    return "  - version: %s\n    imageRelease: %s\n    automatic: true\n%s" % (
        version, image, _notes_text(notes))


def put_node_patch(text, fields, notes):
    """``text`` with the entry of a node patch at the end of `releases`, which is the end of
    the file. fields: what it has besides its notes, `version` first. EditError, and no text,
    when that cannot be done."""
    import yaml
    doc = yaml.safe_load(text)
    if _rows(doc, fields["version"]):
        raise EditError("releases.yaml lists %s already" % fields["version"])
    lines = "".join("%s%s: %s\n" % ("    " if number else "  - ", name, value if name != "kubernetes"
                                    and name != "crio" else '"%s"' % value)
                    for number, (name, value) in enumerate(
                        (name, str(value).lower() if isinstance(value, bool) else value)
                        for name, value in fields.items()))
    text = text.rstrip("\n") + "\n\n" + lines + _notes_text(notes)
    wanted = copy.deepcopy(doc)
    wanted["releases"].append(dict(fields, notes=" ".join(notes.split())))
    try:
        written = yaml.safe_load(text)
    except yaml.YAMLError:
        written = None
    if written != wanted:
        raise EditError("the list `releases` is not the end of releases.yaml, or it is not written as "
                        "before: add the entry of %s by hand" % fields["version"])
    return text


def put_cluster_patch(text, version, image, notes):
    """``text`` with the entry of the cluster patch ``version`` at the end of
    `clusterPatches`, with `automatic: true`. An entry of it that is the last one
    there is written again. EditError, and no text, when that cannot be done."""
    import yaml
    doc = yaml.safe_load(text)
    found, patches = _rows(doc, version), doc.get("clusterPatches")
    if not isinstance(patches, list) or not patches:
        raise EditError("releases.yaml has no list `clusterPatches`")
    if found not in ([], [("clusterPatches", len(patches) - 1)]):
        raise EditError("releases.yaml lists %s already, and not as its last cluster patch" % version)
    lists = {key.value: (key, value)
             for key, value in yaml.compose(text, Loader=yaml.SafeLoader).value}
    # The line of the key that comes after the list, or the end of the file.
    after = min((key.start_mark.line for key, _ in lists.values()
                 if key.start_mark.line > lists["clusterPatches"][0].start_mark.line),
                default=None)
    lines = text.splitlines(keepends=True)
    after = len(lines) if after is None else after
    last = lists["clusterPatches"][1].value[-1].start_mark.line
    end = after
    # A comment there is about what follows the list.
    while end > last + 1 and (not lines[end - 1].strip() or lines[end - 1].startswith("#")):
        end -= 1
    start = last if found else end
    text = ("".join(lines[:start]) + ("" if found else "\n") + _entry_text(version, image, notes)
            + "".join(lines[end:]))
    wanted = copy.deepcopy(doc)
    del wanted["clusterPatches"][len(patches) - len(found):]
    wanted["clusterPatches"].append({"version": version, "imageRelease": image, "automatic": True,
                                     "notes": " ".join(notes.split())})
    try:
        written = yaml.safe_load(text)
    except yaml.YAMLError:
        written = None
    if written != wanted:
        raise EditError("the list `clusterPatches` of releases.yaml is not written as before: add "
                        "the entry of %s by hand" % version)
    return text
