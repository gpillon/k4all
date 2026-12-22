# SPDX-License-Identifier: GPL-3.0-or-later
"""The verdict a planner command leaves for `release-planner.py issue`.

A JSON file: {"track": "watch", "red": ["reason", ...], "sections": [...]}.
No red reason is green. A reason is one line of Markdown. Keep it the same
from run to run while nothing changes (a date, not "in 12 days"): a new text
is a new comment on the track's issue.
"""

import json


def write(path, track, sections):
    """Writes the verdict of ``sections``, [(title, red reasons, lines)]."""
    doc = {
        "track": track,
        "red": [reason for _, red, _ in sections for reason in red],
        "sections": [{"title": title, "red": red, "lines": lines}
                     for title, red, lines in sections],
    }
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")


def read_red(path, track):
    """The red reasons in the verdict file. ValueError when there is no
    verdict of ``track`` in it."""
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except OSError as exc:
        raise ValueError(exc.strerror) from None
    if not isinstance(doc, dict) or doc.get("track") != track:
        raise ValueError("not a verdict of the track %s" % track)
    red = doc.get("red")
    if not isinstance(red, list) or not all(isinstance(reason, str) for reason in red):
        raise ValueError("no list of red reasons")
    return red


def markdown(sections):
    """``sections`` for a run summary: red reasons first in each."""
    parts = []
    for title, red, lines in sections:
        rows = ["- **RED** " + reason for reason in red] + ["- " + line for line in lines]
        parts.append("## %s\n\n%s\n" % (title, "\n".join(rows or ["Nothing to report."])))
    return "\n".join(parts)
