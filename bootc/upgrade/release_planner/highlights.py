# SPDX-License-Identifier: GPL-3.0-or-later
"""What a release is and what it brings, out of its notes, for the status page.

The notes are written by hand for the admins of a cluster, and their form
changes. So only what can be read without doubt gets out: the first paragraph
when it is about the release, and the words in bold that a point of the sections
"Security", "New", "Fixed" and "Changed" starts with. A release without them
has parts, "**Cilium 1.20.6**" and a list: the first point of each. What gets out
is text, never Markdown, and the page has a link to the notes. A point that is
not sure to be that is left out."""

import itertools
import re

from release_planner import site

SECTIONS = (
    (re.compile(r"### Security"), "fixed"),
    (re.compile(r"### New(?: in v[\d.]+)?"), "new"),
    (re.compile(r"### Fixed(?: in v[\d.]+)?"), "fixed"),
    (re.compile(r"### Changed"), "changed"),
)
GROUPS = ("new", "fixed", "changed")
SHOWN = 8                       # points of one release, of all groups together
POINT, SUMMARY = 150, 220       # characters
LONG = 4000                     # nobody writes a point or a line like that, and the
                                # expressions below would take long for it
LEAD = re.compile(r"- \*\*(.+?)\*\*(.*)")
PART = re.compile(r"\*\*([^*]* v?\d+(?:\.\d+)+)\*\*")
# at the start of a point of a part: what it fixes
ADVISORY = re.compile(r"(?:GHSA|CVE)-[\w-]+(?: \(\w+\))?: ")
SENTENCE = re.compile(r"(?<!\be\.g)(?<!\bi\.e)(?<!\betc)(?<!\bvs)[.!?](?=\s|$)")
# (#231, docs/velero.md): for who works on k4all
REFERENCE = re.compile(r"\s*\([^()]*(?:#\d|docs/|ADR|\bsee\b)[^()]*\)")
LINK = re.compile(r"!?\[([^\]]*)\]\([^()\s]*\)")
EMPHASIS = re.compile(r"(?<![\w*])\*(?=\S)([^*]+)(?<=\S)\*(?![\w*])")
# The page speaks to nobody, and a point is read without the one before it.
ADDRESS = re.compile(r"\b(?:you|your|yours|yourself|we|our|ours|us|my|me)\b|\bI\b", re.I)
POINTS_BACK = re.compile(r"(?:it|this|that|these|those|they|the details)\b", re.I)
# Words that only who works on k4all understands.
INTERNAL = re.compile(
    r"\b(?:track|L[1-4]|hops?|hopped|soak\w*|prerelease|verdict|HOLD|completedAt)\b", re.I)
# What is left of Markdown or HTML, a link, and a file of the repository.
SIGNS = re.compile(r"[*`<>|\\]|\]\s?[(\[]|&#?\w+;|://|\bdocs/|(?<!\w)_|_(?!\w)")
# Only a name, or a name and its version: it does not say what is new.
NAME = re.compile(r"\S*|(?:\S+ ){1,3}v?\d+(?:\.\d+)+")
# The type of the release says the same.
TYPE = re.compile(r"[-* ]*a node patch\b", re.I)


def _without_comments(text):
    found, at = [], 0
    while (start := text.find("<!--", at)) >= 0 and (end := text.find("-->", start + 4)) >= 0:
        found.append(text[at:start])
        at = end + 3
    return "".join(found) + text[at:]


def _plain(text):
    text = REFERENCE.sub("", LINK.sub(r"\1", text))
    return EMPHASIS.sub(r"\1", text.replace("**", "").replace("`", ""))


def _sure(text):
    """Whether everybody may read ``text``, and can."""
    return not (ADDRESS.search(text) or INTERNAL.search(text) or SIGNS.search(text)
                or site.without_secrets(text) != text)


def _lines(text):
    """The lines that are no part of a block of code."""
    code = None
    for line in _without_comments(text).splitlines():
        fence = re.match(r"\s*(```|~~~)", line)
        if fence and code in (None, fence[1]):
            code = None if code else fence[1]
        elif not code:
            yield line.rstrip()


def _point(text):
    """The words that say what a point is about, or None."""
    match = LEAD.match(text) if len(text) <= LONG else None
    if not match or TYPE.match(text):
        return None
    lead, rest = _plain(match[1]).strip(), _plain(match[2])
    if not rest.strip() and lead.endswith(":"):
        return None
    if SENTENCE.search(lead[-1:]) or re.match(r"[.!]|\s*$", rest):
        found = lead
    else:       # the words in bold are only the start of a sentence
        explains = lead.endswith(":") or rest.startswith(":") and len(lead.split()) <= 3
        found = lead + rest
        end = SENTENCE.search(found, len(lead))
        end = end.start() if end else len(found)
        if not explains:
            colon = re.compile(r"[:;](?=\s|$)").search(found, len(lead), end)
            end = colon.start() if colon else end
        found = found[:end]
    found = " ".join(found.split()).rstrip(".:")
    return _checked(found)


def _checked(found):
    if len(found) > POINT or POINTS_BACK.match(found) or not _sure(found) \
            or NAME.fullmatch(re.sub(r"\s*\([^()]*\)", "", found)):
        return None
    return found


def _of_a_part(name, text):
    """(group, the first sentence of a part of the release, with its name)."""
    if len(text) > LONG:
        return None, None
    text = " ".join(_plain(text[2:]).split())
    fixed, text = ADVISORY.match(text), ADVISORY.sub("", text, count=1)
    end = SENTENCE.search(text)
    if not end or POINTS_BACK.match(text):
        return None, None
    return "fixed" if fixed else "changed", _checked("%s: %s" % (name, text[:end.start()]))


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


def _parts(lines):
    """The same of a release whose notes have only parts."""
    part, found = None, []
    for line in filter(None, lines):
        if part and line.startswith("- "):
            found.append(_of_a_part(part[1], line))
        part = PART.fullmatch(line) if len(line) <= LONG else None
    return [(name, words) for name, words in found if words]


def _summary(lines, version):
    """The first sentences, when the notes start with a paragraph about the release."""
    lines = itertools.dropwhile(lambda line: not line or line.startswith("#"), lines)
    text = " ".join(itertools.takewhile(bool, lines))
    text = " ".join(_plain(text).split()) if len(text) <= LONG else ""
    if not text.startswith(version + " "):
        return None
    end = 0
    for match in SENTENCE.finditer(text):
        if match.end() > SUMMARY or not _sure(text[end:match.end()]):
            break
        end = match.end()
    return text[:end] or None


def read(text, version):
    """{summary, highlights} of the notes of ``version``. highlights: [{group,
    text}], some of each group."""
    lines = list(_lines(text))
    points = _points(lines) or _parts(lines)
    turns = itertools.chain.from_iterable(itertools.zip_longest(*(
        [point for point in points if point[0] == group] for group in GROUPS)))
    shown = list(itertools.islice(filter(None, turns), SHOWN))
    return {"summary": _summary(lines, version),
            "highlights": [{"group": group, "text": text} for group in GROUPS
                           for name, text in shown if name == group]}
