# SPDX-License-Identifier: GPL-3.0-or-later
"""What the program has to know of a Markdown page: where its sections begin and end, the
anchor of each, and its links. Not a renderer: Astro makes the HTML."""

import collections
import re

from docs_site import Problem

FENCE = re.compile(r"[ \t>]*(`{3,}|~{3,})(.*)")
HEADING = re.compile(r" {0,3}(#{1,6})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*")
CODE = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)", re.S)
# the target of [text](target "title"), and of <https://...>
TARGET = re.compile(
    r"(\]\(\s*<?)([^\s()<>]+(?:\([^\s()<>]*\)[^\s()<>]*)*)(?=>?(?:\s+\"[^\"]*\")?\s*\))"
    r"|(<)(https?://[^\s<>]+)(?=>)")

# start and end are lines of the page: the heading, and the line after the last one of the
# section with all its parts. name: the heading as a reader sees it.
Section = collections.namedtuple("Section", "name anchor level start end")


def code_lines(lines, where="the page"):
    """For each line, whether it is in a fenced block, its first and last line included."""
    inside, mark, opened = [], None, 0
    for at, line in enumerate(lines):
        match = FENCE.fullmatch(line)
        if mark is None:
            if match and not (match.group(1)[0] == "`" and "`" in match.group(2)):
                mark, opened = match.group(1), at
                inside.append(True)
            else:
                inside.append(False)
        else:
            inside.append(True)
            if match and match.group(1).startswith(mark) and not match.group(2).strip():
                mark = None
    if mark is not None:
        raise Problem("%s has a block of code that begins in line %d and has no end"
                      % (where, opened + 1))
    return inside


def plain(text):
    """A heading without its marks: `code`, [a link](x), **bold** and _italic_."""
    kept = []

    def keep(match):
        kept.append(match.group(2))
        return "\0%d\0" % (len(kept) - 1)
    text = CODE.sub(keep, text)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1", r"\2", text)
    text = re.sub(r"(?<![\w*_])([*_])(?=\S)(.+?)(?<=\S)\1(?![\w*_])", r"\2", text)
    text = re.sub(r"\\([!-/:-@\[-`{-~])", r"\1", text)
    return re.sub(r"\0(\d+)\0", lambda match: kept[int(match.group(1))], text).strip()


def anchor(name):
    """The anchor that GitHub and Astro give to a heading."""
    return re.sub(r"[^\w\- ]", "", name.lower()).replace(" ", "-")


def sections(text, where="the page"):
    """The Sections of a page, in its order."""
    lines = text.split("\n")
    heads, seen = [], {}
    for at, (line, code) in enumerate(zip(lines, code_lines(lines, where))):
        match = None if code else HEADING.fullmatch(line)
        if match:
            name = plain(match.group(2))
            base = anchor(name)
            count = seen.get(base, 0)
            seen[base] = count + 1
            heads.append((name, "%s-%d" % (base, count) if count else base,
                          len(match.group(1)), at))
    found = []
    for index, (name, its_anchor, level, start) in enumerate(heads):
        end = next((later[3] for later in heads[index + 1:] if later[2] <= level), len(lines))
        found.append(Section(name, its_anchor, level, start, end))
    return found


def title(text, where):
    """(the title, the text without it) of a page that begins with "# Title"."""
    first = next(iter(sections(text, where)), None)
    if first is None or first.level != 1:
        raise Problem("%s does not begin with a title (# Title)" % where)
    lines = text.split("\n")
    return first.name, "\n".join(lines[:first.start] + lines[first.start + 1:]).strip("\n") + "\n"


def without(text, names, where="the page"):
    """(the page without the sections of these names, their anchors and those in them)."""
    gone = set()
    for name in names:
        found = sections(text, where)
        for section in reversed([one for one in found if one.name == name]):
            gone |= {one.anchor for one in found if section.start <= one.start < section.end}
            lines = text.split("\n")
            text = "\n".join(lines[:section.start] + lines[section.end:])
    return text, gone


def _parts(text):
    """(part, whether it is code) of a page: fenced blocks, `code`, and the rest."""
    lines = text.split("\n")
    blocks = []
    for line, code in zip(lines, code_lines(lines)):
        # an empty line ends a paragraph, and so a ` that has no partner
        if not blocks or blocks[-1][1] != code or not code and not line.strip():
            blocks.append(([], code))
        blocks[-1][0].append(line)
    for index, (block, code) in enumerate(blocks):
        whole = "\n".join(block) + ("\n" if index < len(blocks) - 1 else "")
        if code:
            yield whole, True
            continue
        at = 0
        for match in CODE.finditer(whole):
            yield whole[at:match.start()], False
            yield match.group(), True
            at = match.end()
        yield whole[at:], False


def with_links(text, change):
    """The page with change(target) as the target of each link that is not in code."""
    def one(match):
        if match.group(2):
            return match.group(1) + change(match.group(2))
        return match.group(3) + change(match.group(4))
    # a link may have code in its text, so the parts are changed one by one
    return "".join(part if code else TARGET.sub(one, part) for part, code in _parts(text))
