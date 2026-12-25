# SPDX-License-Identifier: GPL-3.0-or-later
"""The table of the releases in docs/upgrades.md. A release that a person made
has a row of its own, written by hand. The automatic patches of a stream share
one row, which is made again from releases.yaml each time: one more patch every
two weeks does not make the table longer.

An automatic patch is an entry of releases.yaml with `automatic: true`. One that
no cluster can take (blocked) is not in the row."""

import re

from release_planner import cluster_patches, versions
from release_planner.release_notes import REPOSITORY

DOCS = "docs/upgrades.md"
HEAD = "| Release | What changes |\n|---|---|\n"
ROW = re.compile(r"^\| v(\d+)\.(\d+)\.\d+[^|]* \|")
MARK = " (automatic)"
SHARED = re.compile(r"^\| v[^|]*%s[^|]*\|" % re.escape(MARK))


def _automatic(doc):
    """{(X, Y): {Z: whether it has an OS image}} of the automatic patches that
    a cluster can take. ValueError."""
    patches, problems = cluster_patches.read(doc)
    if problems:
        raise ValueError("releases.yaml: " + "; ".join(problems))
    withdrawn = {patch.version for patch in patches if patch.withdrawn()}
    streams = {}
    for key in ("releases", "clusterPatches"):
        for entry in doc.get(key) or []:
            version, automatic = entry.get("version"), entry.get("automatic", False)
            if not isinstance(automatic, bool):
                raise ValueError("releases.yaml: automatic of %s is not true or false" % version)
            number = versions.release_key(version) if automatic else None
            if number and not entry.get("blocked") and version not in withdrawn:
                streams.setdefault(number[:2], {})[number[2]] = key == "releases"
    return streams


def _runs(numbers):
    """[1, 2, 4, 5, 6] as [[1, 2], [4, 5, 6]]."""
    runs = []
    for number in sorted(numbers):
        if runs and number == runs[-1][-1] + 1:
            runs[-1].append(number)
        else:
            runs.append([number])
    return runs


def _names(stream, numbers):
    """v2.8.2, v2.8.3, v2.8.5 to v2.8.7"""
    names = []
    for run in _runs(numbers):
        run = ["v%d.%d.%d" % (*stream, number) for number in run]
        names += run if len(run) < 3 else ["%s to %s" % (run[0], run[-1])]
    return ", ".join(names)


def _row(stream, patches):
    """The row of a stream. patches: {Z: whether it has an OS image}. It is
    written before the newest one is tested and published, so it does not speak
    of that; and an update can ask something of the administrator, so it does
    not say that none does."""
    said = ["%s (%s)" % (what, _names(stream, numbers)) for what, numbers in (
        ("component updates with no reboot", [z for z, image in patches.items() if not image]),
        ("a new OS image, and each node reboots", [z for z, image in patches.items() if image]))
        if numbers]
    return ("| %s%s | automatic updates of v%d.%d: %s. You do not have to install each one: an "
            "update goes to the newest, through the releases it needs. What changes in each one "
            "is in its [release notes](%s/releases) |\n"
            % (_names(stream, patches), MARK, *stream, "; ".join(said), REPOSITORY))


def write(text, doc):
    """``text``, the file with the table, with the shared rows as ``doc``, the
    parsed releases.yaml, wants them. ValueError."""
    if text.count(HEAD) != 1:
        raise ValueError("%s has %s with the head %r"
                         % (DOCS, "%d tables" % text.count(HEAD) if HEAD in text else "no table",
                            HEAD.partition("\n")[0]))
    before, _, rest = text.partition(HEAD)
    lines = rest.splitlines(keepends=True)
    size = next((i for i, line in enumerate(lines) if not line.startswith("|")), len(lines))
    rows = [line if line.endswith("\n") else line + "\n"      # the end of the file
            for line in lines[:size] if not SHARED.match(line)]
    for stream, patches in _automatic(doc).items():
        own = [i for i, row in enumerate(rows)
               if ROW.match(row) and tuple(map(int, ROW.match(row).groups())) == stream]
        if not own:
            raise ValueError("%s has no row of the stream v%d.%d" % (DOCS, *stream))
        rows.insert(own[-1] + 1, _row(stream, patches))
    return before + HEAD + "".join(rows + lines[size:])
