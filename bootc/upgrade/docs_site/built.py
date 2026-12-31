# SPDX-License-Identifier: GPL-3.0-or-later
"""Looks at the site of a release that Astro built, before anything of it is published.

The job that builds runs packages of others. So the job that writes trusts nothing of it: it
takes only files of the kinds that a site has, of a size that a site has, and pages that load
nothing from elsewhere. The links and the anchors are looked at too, all of them: a dead one
stops the publication.
"""

import html.parser
import os
import re
import urllib.parse

from docs_site import BASE, HOST, STATUS

KINDS = {".css", ".html", ".js", ".json", ".svg", ".txt", ".woff2", ".xml",
         # the search
         ".pagefind", ".pf_fragment", ".pf_index", ".pf_meta"}
NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*")
FILES, SIZE, TOTAL = 4000, 5_000_000, 60_000_000       # of one release; it has 200 files, 5 MB
LOADS = {("script", "src"), ("img", "src"), ("img", "srcset"), ("source", "src"),
         ("source", "srcset"), ("iframe", "src"), ("embed", "src"), ("object", "data"),
         ("video", "src"), ("video", "poster"), ("audio", "src"), ("track", "src")}
LINKS = {"stylesheet", "icon", "preload", "modulepreload", "prefetch", "manifest"}


class _Page(html.parser.HTMLParser):
    """The anchors, the links and the loaded files of a page."""

    def __init__(self, text):
        super().__init__()
        self.anchors, self.links, self.loads = {""}, [], []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        given = {name: value or "" for name, value in attrs}
        if "id" in given:
            self.anchors.add(given["id"])
        if tag == "a" and "href" in given:
            self.links.append(given["href"])
        self.loads += [given[name] for one, name in LOADS if one == tag and name in given]
        if tag == "link" and LINKS & set(given.get("rel", "").split()):
            self.loads.append(given.get("href", ""))


def files(folder):
    """(the files of a folder, what is wrong with them)."""
    found, wrong, total = [], [], 0
    for where, folders, names in os.walk(folder):
        for name in folders + names:
            path = os.path.join(where, name)
            short = os.path.relpath(path, folder)
            if os.path.islink(path) or not NAME.fullmatch(name):
                wrong.append("%s does not belong into a site" % short)
            elif name in names:
                size = os.path.getsize(path)
                total += size
                found.append(short)
                if not os.path.isfile(path) or os.path.splitext(name)[1] not in KINDS:
                    wrong.append("%s is no kind of file that a site has" % short)
                elif size > SIZE:
                    wrong.append("%s has %d bytes" % (short, size))
    if len(found) > FILES or total > TOTAL:
        wrong.append("it has %d files and %d bytes" % (len(found), total))
    return found, wrong


def _outside(address):
    return address.startswith("//") or re.match(r"(?!data:)[a-z][a-z0-9+.-]*:", address, re.I)


def look(folder, tag):
    """The sentences on what is wrong with the site of a release in `folder`. []: nothing."""
    found, wrong = files(folder)
    if wrong:
        return wrong
    if "index.html" not in found:
        return ["it has no start page"]
    pages = {}
    for name in found:
        with open(os.path.join(folder, name), "rb") as fh:
            text = fh.read().decode("utf-8", "replace") \
                if name.endswith((".html", ".css")) else ""
        if name.endswith(".html"):
            pages[name] = _Page(text)
        elif re.search(r"(?:url\(\s*['\"]?|@import\s+['\"]?)(?:https?:)?//", text):
            wrong.append("%s loads something from another host" % name)
    root = "%s%s/%s/" % (HOST, BASE, tag)
    known = {HOST + BASE + "/", STATUS}
    for name, page in sorted(pages.items()):
        for address in page.loads:
            if _outside(address.split(",")[0].strip()):
                wrong.append("%s loads %s" % (name, address))
        own = urllib.parse.urljoin(root, name.removesuffix("index.html"))
        for link in page.links:
            address, _, anchor = urllib.parse.urljoin(own, link).partition("#")
            if not address.startswith(HOST + BASE + "/") or address in known:
                continue
            path = urllib.parse.unquote(address[len(root):]) if address.startswith(root) else None
            target = None if path is None else \
                pages.get(path + "index.html" if path == "" or path.endswith("/") else path)
            if target is None and path not in found:
                wrong.append("%s has a dead link: %s" % (name, link))
            elif target and urllib.parse.unquote(anchor) not in target.anchors:
                wrong.append("%s has a link to an anchor that is not there: %s" % (name, link))
    return wrong
