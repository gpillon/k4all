# SPDX-License-Identifier: GPL-3.0-or-later
"""The verdict a planner command leaves for `release-planner.py issue`.

A JSON file: {"track": "watch", "red": ["reason", ...], "person": ["reason", ...],
"sections": [...]}. No red reason is green. `person` is why somebody has to act
although nothing is red; it may be missing. A reason is one line of Markdown: this module puts it
on one line, so its writers need not. Keep it the same from run to run while
nothing changes (a date, not "in 12 days"): a new text is a new comment on the
track's issue.
"""

import json

from release_planner import one_line


def _one_line_each(sections):
    return [(title, [one_line(reason) for reason in red], [one_line(line) for line in lines])
            for title, red, lines in sections]


def write(path, track, sections, person=()):
    """Writes the verdict of ``sections``, [(title, red reasons, lines)]."""
    sections = _one_line_each(sections)
    doc = {
        "track": track,
        "red": [reason for _, red, _ in sections for reason in red],
        "person": [one_line(reason) for reason in person],
        "sections": [{"title": title, "red": red, "lines": lines}
                     for title, red, lines in sections],
    }
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")


def read(path, track):
    """(the red reasons, the ones for a person) in the verdict file. ValueError
    when there is no verdict of ``track`` in it."""
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except OSError as exc:
        raise ValueError(exc.strerror) from None
    if not isinstance(doc, dict) or doc.get("track") != track:
        raise ValueError("not a verdict of the track %s" % track)
    lists = doc.get("red"), doc.get("person", [])
    if not all(isinstance(reasons, list) and all(isinstance(reason, str) for reason in reasons)
               for reasons in lists):
        raise ValueError("no list of red reasons")
    red, person = lists
    return [one_line(reason) for reason in red], [one_line(reason) for reason in person]


def markdown(sections):
    """``sections`` for a run summary: red reasons first in each."""
    parts = []
    for title, red, lines in _one_line_each(sections):
        rows = ["- **RED** " + reason for reason in red] + ["- " + line for line in lines]
        parts.append("## %s\n\n%s\n" % (title, "\n".join(rows or ["Nothing to report."])))
    return "\n".join(parts)
