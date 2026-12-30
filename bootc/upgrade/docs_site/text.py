# SPDX-License-Identifier: GPL-3.0-or-later
"""The text of the documentation of one release, as Markdown that Astro makes a site of.

It is what the tag has in docs/, with the errata of main, and with links that work on the site.
A tag has one of two forms:

    docs/<page>.md        docs-site/pages.yaml says which pages are for users. A page in none of
                          its lists stops everything, so a new one is never on the wrong side
                          without a word
    docs/user/<page>.md   everything in that folder is for users, and nothing else is

A page can be in a folder of docs/, and then its address has that folder too. The address of a page is
the same in both forms. Pages of another release or of main come with an errata file (`take`).
These are made here: the start page, "Known problems" from the notices, "What is in this release"
(contents.py), and "Install" from README.md when docs/ has none.
"""

import collections
import html
import json
import os
import posixpath
import re
import urllib.parse

from docs_site import BASE, HOME, HOST, REPOSITORY, STATUS, Problem, contents, errata, markdown, number
from release_planner import site

USER, OLD, NOTES = "docs/user/", "docs/", "docs/release-notes/"
# The folders of docs/ that have no page of the site, but for the notes.
FOLDERS = {"adr", "agents", "development", "errata", "release-notes", "user"}
INSTALL, KNOWN, START = "install", "known-problems", ""
MANY = 8        # so many pages of a part have their questions on the start page
OURS = re.compile(re.escape(REPOSITORY) + r"/(?:blob|tree)/([^/]+)/([^#?]*)")
PICTURE = re.compile(r"!\[([^\]]*)\]\((https?://[^)\s]+)[^)]*\)")

# name: its address. source: the file at the tag. gone: the anchors that the site leaves out.
# tree: where the page was taken from, when that is not the tag
Page = collections.namedtuple("Page", "name source text gone tree", defaults=(frozenset(), None))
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
    users = [one["page"] for group in lists["users"] for one in rows_of(group)]
    for path in sorted(path for path in tag.paths if path.startswith(OLD)):
        name = path[len(OLD):].removesuffix(".md")
        if not path.endswith(".md") or name.partition("/")[0] in FOLDERS and "/" in name:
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


def rows_of(group):
    """The pages of a group of docs-site/pages.yaml, also of one that has parts."""
    return [one for part in group.get("parts", (group,)) for one in part.get("pages") or ()]


def own_pages(tree, lists):
    """{name: Page} of what a tag, or main, has for users, without the notes."""
    found = pages_of(tree, lists)
    return found if INSTALL in found else {**found, INSTALL: install_of(tree, lists)}


def taken(corrections, version, lists, tree):
    """{name: Page} of the pages that a release takes from elsewhere. tree(origin): the files of
    main or of a tag."""
    found = {}
    for name, take in sorted(errata.takes(corrections, version).items()):
        origin = tree(take.origin)
        page = own_pages(origin, lists).get(name)
        if page is None:
            raise Problem("%s: %s has no page %s for users" % (take.name, take.origin, name))
        found[name] = page._replace(tree=origin)
    return found


# --- links ---------------------------------------------------------------------------------------
class Links:
    """Where the links of a release lead: to a page of the same release, or to GitHub at its
    tag. dead: [(page, target, why)] of those that lead nowhere."""

    def __init__(self, tag, pages, exceptions=(), is_for_users=lambda path: False):
        self.tag, self.pages, self.dead = tag, pages, []
        self.is_for_users = is_for_users
        self.exceptions = {(one["page"], one["target"]) for one in exceptions
                           if one["release"] == tag.tag}
        self.anchors = {name: {one.anchor for one in markdown.sections(page.text, name)}
                        for name, page in pages.items()}
        self.names = {page.source: name for name, page in pages.items()}
        self.trees = {page.source: page.tree for page in pages.values() if page.tree}
        self.folders = {path[:at] for path in tag.paths
                        for at, letter in enumerate(path) if letter == "/"}

    def _path(self, path):
        """The file that is meant, also when the tag has the other form of docs/."""
        rest = re.sub(r"^docs/(user/|development/)?", "", path)
        if path in self.tag.paths or path in self.folders or not path.startswith(OLD):
            return path
        return next((OLD + folder + rest for folder in ("", "user/", "development/")
                     if OLD + folder + rest in self.tag.paths), path)

    def _is_folder(self, path, tree=None):
        """At the tag, or in the place that a page was taken from."""
        return any(one.startswith(path + "/") for one in tree.paths) if tree else path in self.folders

    @staticmethod
    def between(page, name, anchor=""):
        """The relative address of a page, seen from another one."""
        up = "../" * (page.count("/") + 1 if page else 0)
        return (up + (name + "/" if name else "") or "./") + ("#" + anchor if anchor else "")

    def github(self, path, anchor="", tree=None):
        kind = "tree" if self._is_folder(path, tree) else "blob"
        return "%s/%s/%s/%s%s" % (REPOSITORY, kind, (tree or self.tag).tag,
                                  urllib.parse.quote(path), "#" + anchor if anchor else "")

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
        tree = self.trees.get(source)
        if path not in self.tag.paths and path not in self.folders and path not in self.names:
            if tree and (path in tree.paths or self._is_folder(path, tree)) and not (
                    path.startswith(OLD) and self.is_for_users(path)):
                return self.github(path, anchor, tree)      # of the place that has the page
            return self._is_dead(page, target, "%s has no %s" % (self.tag.tag, path),
                                 "%s/tree/main/docs" % REPOSITORY)
        name = self.names.get(path)
        if path == "README.md" and name and anchor not in self.anchors[INSTALL]:
            name = None         # the rest of README.md is on GitHub
        if name is not None and anchor not in self.pages[name].gone:
            if not anchor or anchor in self.anchors[name]:
                return self.between(page, name, anchor)
            return self._is_dead(page, target, "the page %s has no #%s" % (name, anchor),
                                 self.between(page, name))
        # a part for developers of a page that was taken: at the tag, or where the page is from
        trees = [one for one in (self.tag, self.trees.get(path)) if one and (
            path in one.paths or path in self.folders)]
        if anchor and path.endswith(".md") and not re.fullmatch(r"L\d+(-L\d+)?", anchor):
            trees = [one for one in trees if anchor in {
                each.anchor for each in markdown.sections(one.read(path), path)}]
            if not trees:
                return self._is_dead(page, target, "%s has no #%s" % (path, anchor),
                                     self.github(path))
        return self.github(path, anchor, trees[0])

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
        for part in group["parts"]:
            ways = ['<a href="%s">%s</a>' % (links.between(START, one["page"]), html.escape(
                one.get("question") or one["label"])) for one in part["pages"]]
            if len(ways) > MANY:        # their names say enough
                ways = ['<span class="many">%s</span>' % " ".join(
                    '<a href="%s">%s</a>' % (links.between(START, one["page"]),
                                             html.escape(one["label"])) for one in part["pages"])]
            text += ["<dd>%s</dd>" % way for way in ways]
        text += ["</div>"]
    return Page(START, None, "\n".join([*text, "</dl>", ""]))


def _groups(pages, lists):
    """The groups of docs-site/pages.yaml with the pages that this release has, and one more
    for a page of docs/user/ that no group names."""
    groups = []
    for group in lists["users"]:
        parts = [{"part": part.get("part"), "pages": [one for one in part.get("pages") or ()
                                                      if one["page"] in pages]}
                 for part in group.get("parts", (group,))]
        groups.append({"group": group["group"], "parts": [one for one in parts if one["pages"]]})
    named = {one["page"] for group in groups for one in rows_of(group)}
    named |= {INSTALL, KNOWN, START}
    others = [{"page": name, "label": title, "question": title}
              for name, title in ((name, markdown.title(page.text, name)[0])
                                  for name, page in sorted(pages.items())
                                  if name not in named and not name.startswith("release-notes/"))]
    if others:
        groups.append({"group": "More", "parts": [{"part": None, "pages": others}]})
    return [group for group in groups if group["parts"]]


def _sidebar(pages, lists, table):
    """The sidebar as Starlight takes it. table: whether there is one of the components."""
    notes = sorted((name for name in pages if name.startswith("release-notes/")),
                   key=lambda name: number(posixpath.basename(name)), reverse=True)
    rows = [{"label": "Start", "slug": "index"}]
    if table:
        rows.append({"label": contents.TITLE, "slug": contents.NAME})
    rows.append({"label": "Known problems", "slug": KNOWN})
    for group in _groups(pages, lists):
        items = []
        for part in group["parts"]:
            own = [{"label": one["label"], "slug": one["page"]} for one in part["pages"]]
            items += [{"label": part["part"], "items": own, "collapsed": len(own) > MANY}] \
                if part["part"] else own
        rows.append({"label": group["group"], "items": items})
    if notes:
        newest = [{"label": posixpath.basename(name), "slug": name} for name in notes]
        rows.append({"label": "Release notes", "items": newest[:1] + ([
            {"label": "Earlier releases", "collapsed": True, "items": newest[1:]}]
            if notes[1:] else [])})
    return rows + [{"label": "Develop k4all", "link": "%s/blob/main/docs/README.md" % REPOSITORY,
                    "attrs": {"class": "leaves"}}]


# --- all of it --------------------------------------------------------------------------------------------
def make(tag, lists, corrections, tree=None, words=None):
    """The Release: {name: (title, description, Markdown)} and what was done and found. tree: as
    for `taken`. words: docs-site/components.yaml."""
    version = number(tag.tag)
    own = {**own_pages(tag, lists), **notes_of(tag)}
    found = {**own, **taken(corrections, version, lists, tree)}
    # a part for developers stays one, also when the page is another one now
    found = {name: page._replace(gone=page.gone | own[name].gone) if page.tree and name in own
             else page for name, page in found.items()}
    texts, done = errata.apply(corrections, {name: page.text for name, page in found.items()},
                               version)
    pages = {name: found[name]._replace(text=text) if name in found else
             Page(name, OLD + name + ".md", text) for name, text in texts.items()}
    users = {one["page"] for group in lists["users"] for one in rows_of(group)}
    links = Links(tag, pages, lists.get("deadLinks", ()),
                  lambda path: path.startswith(USER) or path[len(OLD):-len(".md")] in users)
    # the file of the tag, when the page is from another file now
    links.names = {**{page.source: name for name, page in own.items()}, **links.names}
    rows = [one for group in _groups(pages, lists) for one in rows_of(group)]
    labels = {name: next((one["label"] for one in rows if one["page"] == name),
                         markdown.title(page.text, name)[0]) for name, page in pages.items()}
    order = {one["page"]: at for at, one in enumerate(rows)}
    done.sort(key=lambda one: (order.get(one.page, len(order)), one.page))
    asked = {one["page"]: one.get("question") for one in rows}
    notes = "release-notes/" + tag.tag
    made = {name: (*_titled(page, links.of(page.text, name, page.source)), asked.get(name))
            for name, page in pages.items()}
    table = contents.page(tag, words, lambda name: links.between(
        contents.NAME, name) if name in pages else None) if words else None
    for page in (_known_problems(links, done, labels, notes), _start(links, done, lists, notes),
                 *([Page(contents.NAME, None, table)] if table else ())):
        made[page.name] = (*_titled(page, page.text), None)
    # a link of a notice is on its page and in "Known problems"
    return Release(tag.tag, made, done, sorted(set(links.dead)), _sidebar(pages, lists, bool(table)))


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
        json.dump({"tag": release.tag, "host": HOST, "base": BASE, "home": HOME, "status": STATUS,
                   "repository": REPOSITORY,
                   "colours": site.PALETTE,
                   "sidebar": release.sidebar}, fh, indent=1)
    with open(os.path.join(made, "colours.css"), "w", encoding="utf-8") as fh:
        fh.write(colours())
