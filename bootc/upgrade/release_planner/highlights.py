# SPDX-License-Identifier: GPL-3.0-or-later
"""What a release is and what it brings, out of its notes, for the status page.

The notes are written by hand for the admins of a cluster, and their form
changes. So only what can be read without doubt gets out: the first paragraph
when it is about the release, and the words in bold that a point of the sections
"Security", "New", "Fixed" and "Changed" starts with. What gets out is text,
never Markdown, and the page has a link to the notes."""

import itertools
import re

SECTIONS = (
    (re.compile(r"### Security"), "fixed"),
    (re.compile(r"### New(?: in v[\d.]+)?"), "new"),
    (re.compile(r"### Fixed(?: in v[\d.]+)?"), "fixed"),
    (re.compile(r"### Changed"), "changed"),
)
GROUPS = ("new", "fixed", "changed")
SHOWN = 8                       # points of one release, of all groups together
POINT, SUMMARY = 150, 220       # characters

LEAD = re.compile(r"- \*\*(.+?)\*\*(.*)")
SENTENCE = re.compile(r"[.!?](?=\s|$)")
# (#231, docs/velero.md): for who works on k4all
REFERENCE = re.compile(r"\s*\([^()]*(?:#\d|docs/|ADR)[^()]*\)")
LINK = re.compile(r"!?\[([^\]]*)\]\([^()\s]*\)")
EMPHASIS = re.compile(r"(?<![\w*])\*(?=\S)([^*]+)(?<=\S)\*(?![\w*])")
# The page speaks to nobody, and a point is read without the one before it.
ADDRESS = re.compile(r"\b(?:you|your|yours|yourself|we|our|ours|us|my|me)\b|\bI\b", re.I)
POINTS_BACK = re.compile(r"(?:it|this|that|these|those|they|the details)\b", re.I)
# The type of the release says the same.
TYPE = re.compile(r"[-* ]*a node patch\b", re.I)


def _plain(text):
    text = REFERENCE.sub("", LINK.sub(r"\1", text))
    return EMPHASIS.sub(r"\1", text.replace("**", "").replace("`", ""))


def _lines(text):
    """The lines that are no part of a block of code."""
    code = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            code = not code
        elif not code:
            yield line.rstrip()


def _point(text):
    """The words that say what a point is about, or None."""
    match = LEAD.match(text)
    if not match or TYPE.match(text):
        return None
    lead, rest = _plain(match[1]).strip(), _plain(match[2])
    if not rest.strip() and lead.endswith(":"):
        return None
    if SENTENCE.search(lead[-1:]) or re.match(r"[.!]|\s*$", rest):
        found = lead
    else:       # the words in bold are only the start of a sentence
        explains = lead.endswith(":") or rest.startswith(":")
        found = lead + rest
        end = SENTENCE.search(found, len(lead))
        end = end.start() if end else len(found)
        if not explains:
            colon = re.compile(r"[:;](?=\s|$)").search(found, len(lead), end)
            end = colon.start() if colon else end
        found = found[:end]
    found = " ".join(found.split()).rstrip(".:")
    if len(found) > POINT or ADDRESS.search(found) or POINTS_BACK.match(found):
        return None
    return found


def _points(lines):
    """[(group, the words of a point)]; the points below another one are a part of it."""
    group, found = None, []
    for line in lines:
        if line.startswith("#"):
            group = next((name for title, name in SECTIONS if title.fullmatch(line)), None)
        elif group and line.startswith("- "):
            found.append([group, line])
        elif group and found and re.match(r"  (?![-*] )\S", line):
            found[-1][1] += " " + line.strip()      # the line was broken
    return [(name, words) for name, words in ((name, _point(text)) for name, text in found) if words]


def _summary(lines, version):
    """The first sentences, when the notes start with a paragraph about the release."""
    lines = itertools.dropwhile(lambda line: not line or line.startswith("#"), lines)
    text = " ".join(_plain(" ".join(itertools.takewhile(bool, lines))).split())
    if not text.startswith(version + " "):
        return None
    end = 0
    for match in SENTENCE.finditer(text):
        if match.end() > SUMMARY or ADDRESS.search(text, end, match.end()):
            break
        end = match.end()
    return text[:end] or None


def read(text, version):
    """{summary, highlights} of the notes of ``version``. highlights: [{group,
    text}], some of each group."""
    lines = list(_lines(text))
    points = _points(lines)
    turns = itertools.chain.from_iterable(itertools.zip_longest(*(
        [point for point in points if point[0] == group] for group in GROUPS)))
    shown = list(itertools.islice(filter(None, turns), SHOWN))
    return {"summary": _summary(lines, version),
            "highlights": [{"group": group, "text": text} for group in GROUPS
                           for name, text in shown if name == group]}
