# SPDX-License-Identifier: GPL-3.0-or-later
"""The text of the documentation of one release, as Markdown that Astro makes a site of.

It is what the tag has in docs/, with the errata of main, and with links that work on the site.
A tag has one of two forms:

    docs/<page>.md        docs-site/pages.yaml says which pages are for users. A page in none of
                          its lists stops everything, so a new one is never on the wrong side
                          without a word
    docs/user/<page>.md   everything in that folder is for users, and nothing else is

The address of a page is the same in both: v2.8.1/<page>/. Three pages are made here: the
start page, "Install" from README.md, and "Known problems" from the notices.
"""

import collections
import html
import json
import os
import posixpath
import re
import urllib.parse

from docs_site import BASE, HOST, REPOSITORY, STATUS, Problem, errata, markdown, number
from release_planner import site

USER, OLD, NOTES = "docs/user/", "docs/", "docs/release-notes/"
# The folders of docs/ that have no page of the site, but for the notes.
FOLDERS = {"adr", "agents", "development", "errata", "release-notes", "user"}
INSTALL, KNOWN, START = "install", "known-problems", ""
OURS = re.compile(re.escape(REPOSITORY) + r"/(?:blob|tree)/([^/]+)/([^#?]*)")
PICTURE = re.compile(r"!\[([^\]]*)\]\((https?://[^)\s]+)[^)]*\)")

# name: its address. source: the file at the tag. gone: the anchors that the site leaves out
Page = collections.namedtuple("Page", "name source text gone", defaults=(frozenset(),))
Release = collections.namedtuple("Release", "tag pages done dead sidebar")


def _developers_too(lists, name):
    return lists.get("developerSections", {}).get(name, ())


def pages_of(tag, lists):
    """{name: Page} of the pages that the tag has for users, as they are there."""
    found = {}
    if any(path.startswith(USER) for path in tag.paths):
        for path in sorted(tag.paths):
            if path.startswith(USER) and path.endswith(".md") and path != USER + "README.md":
                name = path[len(USER):-len(".md")]
                found[name] = Page(name, path, tag.read(path))
        return found
    users = [one["page"] for group in lists["users"] for one in group["pages"]]
    for path in sorted(path for path in tag.paths if path.startswith(OLD)):
        folder, _, rest = path[len(OLD):].partition("/")
        if rest and folder not in FOLDERS:
            raise Problem("%s has the folder docs/%s, and docs-site/pages.yaml does not say whom "
                          "it is for" % (tag.tag, folder))
        name = folder.removesuffix(".md")
        if rest or name == folder:
            continue
        if name in users:
            text, gone = markdown.without(tag.read(path), _developers_too(lists, name), name)
            found[name] = Page(name, path, text, frozenset(gone))
        elif name not in lists["developers"]:
            raise Problem("%s has the page docs/%s.md, and docs-site/pages.yaml does not say "
                          "whether it is for users or for developers" % (tag.tag, name))
    return found


def notes_of(tag):
    """{name: Page} of the release notes, of this release and of those before it."""
    found = {}
    for path in tag.paths:
        version = path.startswith(NOTES) and number(posixpath.basename(path)[:-len(".md")])
        if version and version <= number(tag.tag):
            name = "release-notes/v%d.%d.%d" % version
            found[name] = Page(name, path, "# Release notes of v%d.%d.%d\n\n%s" % (
                *version, tag.read(path)))
    return found


def install_of(tag, lists):
    """The page "Install": the parts of README.md that say it."""
    text = tag.read("README.md")
    lines = text.split("\n")
    parts = ["\n".join(lines[one.start:one.end]) for one in markdown.sections(text, "README.md")
             if one.level == 2 and one.name in lists["install"]]
    if not parts:
        parts = ["[README.md](README.md) says how to install %s." % tag.tag]
    return Page(INSTALL, "README.md", "# Install k4all\n\n" + "\n".join(parts))


# --- links ---------------------------------------------------------------------------------------
class Links:
    """Where the links of a release lead: to a page of the same release, or to GitHub at its
    tag. dead: [(page, target, why)] of those that lead nowhere."""

    def __init__(self, tag, pages, exceptions=()):
        self.tag, self.pages, self.dead = tag, pages, []
        self.exceptions = {(one["page"], one["target"]) for one in exceptions
                           if one["release"] == tag.tag}
        self.anchors = {name: {one.anchor for one in markdown.sections(page.text, name)}
                        for name, page in pages.items()}
        self.names = {page.source: name for name, page in pages.items()}
        self.folders = {path[:at] for path in tag.paths
                        for at, letter in enumerate(path) if letter == "/"}

    def _path(self, path):
        """The file that is meant, also when the tag has the other form of docs/."""
        rest = re.sub(r"^docs/(user/|development/)?", "", path)
        if path in self.tag.paths or path in self.folders or not path.startswith(OLD):
            return path
        return next((OLD + folder + rest for folder in ("", "user/", "development/")
                     if OLD + folder + rest in self.tag.paths), path)

    @staticmethod
    def between(page, name, anchor=""):
        """The relative address of a page, seen from another one."""
        up = "../" * (page.count("/") + 1 if page else 0)
        return (up + (name + "/" if name else "") or "./") + ("#" + anchor if anchor else "")

    def github(self, path, anchor=""):
        kind = "tree" if path in self.folders else "blob"
        return "%s/%s/%s/%s%s" % (REPOSITORY, kind, self.tag.tag, urllib.parse.quote(path),
                                  "#" + anchor if anchor else "")

    def _is_dead(self, page, target, why, instead):
        if (page, target) not in self.exceptions:
            self.dead.append((page, target, why))
        return instead

    def change(self, target, page, source):
        """The target of a link of the file `source`, for a reader of `page`."""
        ours = OURS.match(target)
        if ours and ours.group(1) in ("main", self.tag.tag):
            path = urllib.parse.unquote(ours.group(2)).rstrip("/")
        elif re.match(r"[a-z][a-z0-9+.-]*:|//", target, re.I):
            return target
        else:
            path = urllib.parse.unquote(target.partition("#")[0])
            path = posixpath.normpath(posixpath.join(posixpath.dirname(source), path)) \
                if path else source
        anchor = target.partition("#")[2]
        path = self._path(path)
        if path == USER + "README.md":
            return self.between(page, START)
        if path not in self.tag.paths and path not in self.folders:
            return self._is_dead(page, target, "%s has no %s" % (self.tag.tag, path),
                                 "%s/tree/main/docs" % REPOSITORY)
        name = self.names.get(path)
        if name == INSTALL and anchor not in self.anchors[INSTALL]:
            name = None         # the rest of README.md is on GitHub
        if name is not None and anchor not in self.pages[name].gone:
            if not anchor or anchor in self.anchors[name]:
                return self.between(page, name, anchor)
            return self._is_dead(page, target, "the page %s has no #%s" % (name, anchor),
                                 self.between(page, name))
        if anchor and path.endswith(".md") and not re.fullmatch(r"L\d+(-L\d+)?", anchor):
            if anchor not in {one.anchor for one in markdown.sections(self.tag.read(path), path)}:
                return self._is_dead(page, target, "%s has no #%s" % (path, anchor),
                                     self.github(path))
        return self.github(path, anchor)

    def of(self, text, page, source):
        """A text of the file `source` with its links as a reader of `page` needs them. A
        picture of another host becomes a link: the site loads nothing from elsewhere."""
        # a picture that is a link already keeps the link
        text = re.sub(r"\[%s\]" % PICTURE.pattern, r"[\1]", text)
        text = PICTURE.sub(r"[\1](\2)", text)
        return markdown.with_links(text, lambda target: self.change(target, page, source))


# --- the pages that are made here --------------------------------------------------------------------
def _known_problems(links, done, labels, notes):
    """"Known problems": the notices, what the notes call a known issue, and what was corrected."""
    text = ["# Known problems", ""]
    problems = known(links, done, notes)
    for one in done:
        if one.action == "notice":
            text += ["## %s" % one.title, "",
                     links.of(one.text, KNOWN, links.pages[one.page].source), "",
                     '<p class="where">On the page <a href="%s">%s</a></p>' % (
                         links.between(KNOWN, one.page, one.anchor),
                         html.escape(labels[one.page])), ""]
    issues = [one for one in problems if one[2]]
    if issues:
        text += ["## In the release notes", ""]
        text += ["- [%s](%s)" % (title, links.between(KNOWN, *place))
                 for title, place, _ in issues] + [""]
    if not problems:
        text += ["No problem of this release is known that its pages do not name.", ""]
    changed = [one for one in done if one.action != "notice"]
    if changed:
        text += ["## Corrected after the release", ""]
        text += ["- [%s](%s), on the page %s" % (
            one.title, links.between(KNOWN, one.page, one.anchor), labels[one.page])
            for one in changed] + [""]
    return Page(KNOWN, None, "\n".join(text))


def known(links, done, notes):
    """[(title, (page, anchor), whether it is from the notes)] of the known problems."""
    found = [(one.title, (one.page, one.anchor), False) for one in done if one.action == "notice"]
    if notes in links.pages:
        for section in markdown.sections(links.pages[notes].text, notes):
            issue = re.fullmatch(r"known issue:\s*(.+)", section.name, re.I)
            if issue:
                title = issue.group(1)
                found.append((title[0].upper() + title[1:], (notes, section.anchor), True))
    return found


def _start(links, done, lists, notes):
    """The start page: what is new, what is known to go wrong, and the ways to the answers."""
    text = ["# k4all %s" % links.tag.tag, "", '<div class="two">', "<section>", "",
            "## What is new", ""]
    if notes in links.pages:
        page = links.pages[notes]
        first = markdown.title(page.text, notes)[1]
        heads = markdown.sections(first, notes)
        lines = first.split("\n")[:heads[0].start if heads else None]
        text += [links.of("\n".join(lines).strip(), START, page.source), "",
                 "[All of the release notes](%s)" % links.between(START, notes)]
    else:
        text += ["[The release on GitHub](%s/releases/tag/%s) says what is new."
                 % (REPOSITORY, links.tag.tag)]
    text += ["", "</section>", "<section>", "", "## Known problems", ""]
    problems = known(links, done, notes)
    text += ["- [%s](%s)" % (title, links.between(START, *place)) for title, place, _ in problems]
    text += ["", "[All about them](%s)" % links.between(START, KNOWN) if problems else
             "No problem of this release is known that its pages do not name.", "",
             "</section>", "</div>", "", "## Find an answer", "", '<dl class="ways">']
    for group in _groups(links.pages, lists):
        text += ["<div>", "<dt>%s</dt>" % html.escape(group["group"])]
        text += ['<dd><a href="%s">%s</a></dd>' % (
            links.between(START, one["page"]), html.escape(one["question"]))
            for one in group["pages"]] + ["</div>"]
    return Page(START, None, "\n".join([*text, "</dl>", ""]))


def _groups(pages, lists):
    """The groups of docs-site/pages.yaml with the pages that this release has, and one more
    for a page of docs/user/ that no group names."""
    groups = [{"group": group["group"], "pages": [one for one in group["pages"]
                                                  if one["page"] in pages]}
              for group in lists["users"]]
    named = {one["page"] for group in groups for one in group["pages"]}
    named |= {INSTALL, KNOWN, START}
    others = [{"page": name, "label": title, "question": title}
              for name, title in ((name, markdown.title(page.text, name)[0])
                                  for name, page in sorted(pages.items())
                                  if name not in named and not name.startswith("release-notes/"))]
    return [group for group in groups + [{"group": "More", "pages": others}] if group["pages"]]


def _sidebar(pages, lists, tag):
    """The sidebar as Starlight takes it."""
    notes = sorted((name for name in pages if name.startswith("release-notes/")),
                   key=lambda name: number(posixpath.basename(name)), reverse=True)
    rows = [{"label": "Start", "slug": "index"}, {"label": "Known problems", "slug": KNOWN}]
    rows += [{"label": group["group"], "items": [
        {"label": one["label"], "slug": one["page"]} for one in group["pages"]]}
        for group in _groups(pages, lists)]
    if notes:
        newest = [{"label": posixpath.basename(name), "slug": name} for name in notes]
        rows.append({"label": "Release notes", "items": newest[:1] + ([
            {"label": "Earlier releases", "collapsed": True, "items": newest[1:]}]
            if notes[1:] else [])})
    return rows + [{"label": "Develop k4all", "link": "%s/blob/main/docs/README.md" % REPOSITORY,
                    "attrs": {"class": "leaves"}}]


# --- all of it --------------------------------------------------------------------------------------------
def make(tag, lists, corrections):
    """The Release: {name: (title, description, Markdown)} and what was done and found."""
    version = number(tag.tag)
    found = {**pages_of(tag, lists), **notes_of(tag), INSTALL: install_of(tag, lists)}
    texts, done = errata.apply(corrections, {name: page.text for name, page in found.items()},
                               version)
    pages = {name: found[name]._replace(text=text) if name in found else
             Page(name, OLD + name + ".md", text) for name, text in texts.items()}
    links = Links(tag, pages, lists.get("deadLinks", ()))
    rows = [one for group in _groups(pages, lists) for one in group["pages"]]
    labels = {name: next((one["label"] for one in rows if one["page"] == name),
                         markdown.title(page.text, name)[0]) for name, page in pages.items()}
    order = {one["page"]: at for at, one in enumerate(rows)}
    done.sort(key=lambda one: (order.get(one.page, len(order)), one.page))
    asked = {one["page"]: one["question"] for one in rows}
    notes = "release-notes/" + tag.tag
    made = {name: (*_titled(page, links.of(page.text, name, page.source)), asked.get(name))
            for name, page in pages.items()}
    for page in (_known_problems(links, done, labels, notes), _start(links, done, lists, notes)):
        made[page.name] = (*_titled(page, page.text), None)
    # a link of a notice is on its page and in "Known problems"
    return Release(tag.tag, made, done, sorted(set(links.dead)), _sidebar(pages, lists, tag.tag))


def _titled(page, text):
    return markdown.title(text, page.name or "the start page")


def colours():
    """The colours of the status page, which is the same product, as CSS."""
    sets = {mode: "".join("  --k4-%s: %s;\n" % pair for pair in site.PALETTE[mode].items())
            for mode in ("light", "dark")}
    return "/* made of release_planner/site.py */\n:root {\n%s}\n:root[data-theme='dark'] {\n%s}\n" % (
        sets["light"], sets["dark"])


def write(release, folder):
    """Puts the text of a release into the Astro project."""
    docs = os.path.join(folder, "src", "content", "docs")
    for name, (title, text, question) in release.pages.items():
        path = os.path.join(docs, *(name or "index").split("/")) + ".md"
        os.makedirs(os.path.dirname(path), exist_ok=True)
        head = {"title": title, "slug": name or "index"}
        if question:
            head["description"] = question
        if name == START:
            head.update(tableOfContents=False, description="How to run k4all %s" % release.tag)
        with open(path, "w", encoding="utf-8") as fh:
            # JSON is YAML too
            fh.write("---\n%s\n---\n\n%s" % ("\n".join(
                "%s: %s" % (key, json.dumps(value, ensure_ascii=False))
                for key, value in head.items()), text))
    made = os.path.join(folder, "src", "made")
    os.makedirs(made, exist_ok=True)
    with open(os.path.join(made, "release.json"), "w", encoding="utf-8") as fh:
        json.dump({"tag": release.tag, "host": HOST, "base": BASE, "status": STATUS,
                   "repository": REPOSITORY,
                   "colours": site.PALETTE,
                   "sidebar": release.sidebar}, fh, indent=1)
    with open(os.path.join(made, "colours.css"), "w", encoding="utf-8") as fh:
        fh.write(colours())
