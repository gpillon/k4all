# SPDX-License-Identifier: GPL-3.0-or-later
"""The corrections of the documentation of a release that is out: the files docs/errata/*.md
on main. docs/documentation-site.md says how to write one.

    ---
    versions: ">=2.8.0 <=2.8.2"     # one version alone, such as "2.8.1", is an override
    page: networking                # the page, without .md
    section: "Some heading"         # or its anchor, "#some-heading". Left out: the whole page
    action: notice                  # notice | replace | add
    title: "A short title"
    ---
    The text, in Markdown.

or, for whole pages of another release or of main, which come before all the others:

    ---
    versions: ">=2.8.0 <=2.8.2"
    action: take
    from: main                      # or a release, such as v2.8.3
    pages: [addons/hangar, addons/cairn]
    ---
    For who reads the file: how it is known that the pages are true for these releases.

They work on the Markdown of a release before anything makes HTML of it. A page is a text that
begins with "# Title". The most specific file counts: one version, then a range, then the page
itself. Everything that is not clear stops the publication with a Problem.
"""

import collections
import glob
import html
import os
import re

import yaml

from docs_site import Problem, markdown, number

ACTIONS = ("replace", "add", "notice")      # in the order in which they are applied
TAKE = "take"
FIELDS = {"versions", "page", "section", "action", "title"}
TAKES = {"versions", "action", "from", "pages"}
LIMIT = re.compile(r"(>=|<=|>|<)\s*(\S+)")
HOLDS = {">=": lambda one, other: one >= other, "<=": lambda one, other: one <= other,
         ">": lambda one, other: one > other, "<": lambda one, other: one < other}

# name: of the file, for the sentences. limits: ((sign, version), ...) of a range, or None for
# one version, which is then in `version`.
Erratum = collections.namedtuple("Erratum",
                                 "name limits version page section action title text")
# origin: "main" or the tag of a release. pages: the names of the pages that come from there
Take = collections.namedtuple("Take", "name limits version origin pages")
# What was done to a page, for "Known problems". anchor: None for the top of the page.
Done = collections.namedtuple("Done", "page anchor action title text")


def _versions(name, said):
    """(limits, version) of `versions`."""
    said = str(said).strip()
    if number(said):
        return None, number(said)
    limits, rest = [], said
    while rest:
        match = LIMIT.match(rest)
        version = match and number(match.group(2))
        if not version:
            raise Problem('%s: versions is "%s". It is one version, "2.8.1", or a range, '
                          '">=2.8.0 <=2.8.2"' % (name, said))
        limits.append((match.group(1), version))
        rest = rest[match.end():].strip()
    return tuple(limits), None


def parse(name, text):
    """The Erratum or the Take of one file."""
    lines = text.replace("\r\n", "\n").split("\n")
    if lines[0].strip() != "---":
        raise Problem("%s does not begin with ---" % name)
    end = next((at for at, line in enumerate(lines[1:], 1) if line.strip() == "---"), None)
    if end is None:
        raise Problem("%s: the fields have no end. A second line with --- is missing" % name)
    try:
        said = yaml.safe_load("\n".join(lines[1:end]))
    except yaml.YAMLError as error:
        raise Problem("%s: the fields cannot be read: %s" % (name, " ".join(str(error).split())))
    if not isinstance(said, dict):
        raise Problem("%s has no fields" % name)
    fields, needed = (TAKES, ("versions", "from", "pages")) if said.get("action") == TAKE else (
        FIELDS, ("versions", "page", "action", "title"))
    for field in sorted(set(said) - fields, key=str):
        raise Problem("%s: nothing knows the field %s" % (name, field))
    for field in needed:
        if not str(said.get(field) or "").strip():
            raise Problem("%s: the field %s is missing" % (name, field))
    if said["action"] not in (*ACTIONS, TAKE):
        raise Problem("%s: action is %s. It is notice, replace, add or take" % (name, said["action"]))
    body = "\n".join(lines[end + 1:]).strip("\n")
    if not body.strip():
        raise Problem("%s has no text" % name)
    markdown.code_lines(body.split("\n"), name)     # stops at a block of code without an end
    limits, version = _versions(name, said["versions"])
    if said["action"] == TAKE:
        origin, pages = str(said["from"]).strip(), said["pages"]
        if origin != "main" and not (origin.startswith("v") and number(origin)):
            raise Problem("%s: from is %s. It is main, or a release such as v2.8.3" % (name, origin))
        if not isinstance(pages, list) or not all(isinstance(one, str) for one in pages):
            raise Problem("%s: pages is a list of names, such as [networking]" % name)
        return Take(name, limits, version, origin, tuple(pages))
    section = str(said["section"]).strip() if said.get("section") else None
    return Erratum(name, limits, version, str(said["page"]).strip(), section, said["action"],
                   str(said["title"]).strip(), body)


def read(folder):
    """The Errata of a folder, by the names of their files."""
    found = []
    for path in sorted(glob.glob(os.path.join(folder, "*.md"))):
        with open(path, encoding="utf-8") as fh:
            found.append(parse(os.path.basename(path), fh.read()))
    return found


def holds(erratum, version):
    """Whether it is for this version, (2, 8, 1)."""
    if erratum.limits is None:
        return erratum.version == version
    return all(HOLDS[sign](version, limit) for sign, limit in erratum.limits)


def without_end(erratum):
    """A range that also takes every release to come."""
    return erratum.limits is not None and not any(sign in ("<", "<=")
                                                  for sign, _ in erratum.limits)


def _tag(version):
    return "v%d.%d.%d" % version


def _where(erratum):
    return "the page %s" % erratum.page if erratum.section is None \
        else 'the section "%s" of the page %s' % (erratum.section, erratum.page)


def _find(erratum, text, version):
    """The Section that a file names."""
    named = erratum.section
    found = [one for one in markdown.sections(text, erratum.page) if one.level > 1 and (
        one.anchor == named[1:] if named.startswith("#") else one.name == markdown.plain(named))]
    if not found:
        raise Problem('%s: %s has no section "%s" in the page %s' % (
            erratum.name, _tag(version), named, erratum.page))
    if len(found) > 1:
        raise Problem("%s: %s has %s %d times. Name it by its anchor: %s" % (
            erratum.name, _tag(version), _where(erratum), len(found),
            " or ".join('"#%s"' % one.anchor for one in found)))
    return found[0]


def takes(errata, version):
    """{page: the Take that it comes with} for a release."""
    found = {}
    for one in errata:
        if not isinstance(one, Take) or not holds(one, version):
            continue
        for page in one.pages:
            other = found.get(page)
            if other and (other.limits is None) == (one.limits is None):
                raise Problem("%s and %s both take the page %s for %s" % (
                    other.name, one.name, page, _tag(version)))
            if not other or one.limits is None:
                found[page] = one
    return found


def chosen(errata, pages, version):
    """The files that count for a release: for each place the most specific one."""
    places = {}
    for erratum in errata:
        if isinstance(erratum, Take) or not holds(erratum, version):
            continue
        anchor = None
        adds_a_page = erratum.action == "add" and erratum.section is None
        if adds_a_page and erratum.page in pages:
            raise Problem("%s: %s has the page %s already" % (
                erratum.name, _tag(version), erratum.page))
        if not adds_a_page and erratum.page not in pages:
            raise Problem("%s: %s has no page %s" % (erratum.name, _tag(version), erratum.page))
        if erratum.section is not None:
            anchor = _find(erratum, pages[erratum.page], version).anchor
        places.setdefault((erratum.page, anchor), []).append(erratum)
    count = []
    for files in places.values():
        best = [one for one in files if one.limits is None] or files
        if len(best) > 1:
            raise Problem("%s and %s are both for %s in %s, and none is more specific" % (
                best[0].name, best[1].name, _where(best[0]), _tag(version)))
        count.append(best[0])
    return count


def _mark(sentence, text):
    """A sentence under a heading: this part is not in the text of the tag."""
    return '<p class="corrected">%s</p>\n\n%s' % (sentence, text)


def _box(erratum):
    """A notice. HTML around Markdown: a block of HTML ends at an empty line."""
    return ('<aside class="notice" aria-label="Notice">\n<p class="notice-title">%s</p>\n\n%s\n\n'
            "</aside>" % (html.escape(erratum.title, quote=False), erratum.text))


def _with(lines, at, end, *new):
    """The page with new parts in the place of the lines from `at` to `end`."""
    return "\n".join([*lines[:at], "", *new, "", *lines[end:]])


def _apply(erratum, text, version):
    """(the new text of its page, the anchor of the place)."""
    if erratum.section is None and erratum.action == "add":
        return "# %s\n\n%s\n" % (erratum.title, _mark(
            "This page was added after the release.", erratum.text)), None
    lines = text.split("\n")
    section = markdown.sections(text, erratum.page)[0] if erratum.section is None \
        else _find(erratum, text, version)
    anchor = None if erratum.section is None else section.anchor
    if erratum.action == "notice":
        return _with(lines, section.start + 1, section.start + 1, _box(erratum)), anchor
    if erratum.action == "replace":
        what = "page" if erratum.section is None else "part"
        end = len(lines) if erratum.section is None else section.end
        return _with(lines, section.start + 1, end, _mark(
            "This %s was corrected after the release." % what, erratum.text)), anchor
    heading = "%s %s" % ("#" * section.level, erratum.title)
    return _with(lines, section.end, section.end, heading, "", _mark(
        "This part was added after the release.", erratum.text)), \
        markdown.anchor(markdown.plain(erratum.title))


def apply(errata, pages, version):
    """(the pages with their corrections, [Done]) of a release. pages: {name: Markdown}."""
    pages, done = dict(pages), []
    # a whole page before its sections, so that a section can be one of the new text
    for erratum in sorted(chosen(errata, pages, version), key=lambda one: (
            ACTIONS.index(one.action), one.section is not None, one.name)):
        pages[erratum.page], anchor = _apply(erratum, pages.get(erratum.page), version)
        done.append(Done(erratum.page, anchor, erratum.action, erratum.title, erratum.text))
    return pages, done
