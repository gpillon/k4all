# SPDX-License-Identifier: GPL-3.0-or-later
"""What the branch docs-site has: the built site of each release in a folder of its name, the
list of them, and the small pages around. The status page publishes all of it as docs/.

    v2.8.1/...       built, and never changed afterwards by anything but a new build
    versions.json    the list, for programs: Headlamp, this program
    versions.js      the same for the pages, which read it before they are drawn
    index.html, latest/, next/, 404.html
"""

import json
import os
import shutil

from docs_site import Problem, built, html_pages, number

LIST = "versions.json"
FILES, TOTAL = 40_000, 400_000_000     # GitHub Pages takes 1 GB, and a slow upload is a risk


def state(folder):
    """The list of a branch that lies in `folder`: {} without one."""
    try:
        with open(os.path.join(folder, LIST), encoding="utf-8") as fh:
            found = json.load(fh)
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) and isinstance(found.get("releases"), list) else {}


def folders(folder):
    """The releases that a branch has."""
    names = os.listdir(folder) if os.path.isdir(folder) else []
    return {name for name in names if name.startswith("v") and number(name)
            and os.path.isfile(os.path.join(folder, name, "index.html"))}


def _pages(folder):
    """The pages of a built release, by their addresses, without the start page."""
    found = []
    for where, _, names in os.walk(folder):
        if "index.html" in names and where != folder:
            found.append(os.path.relpath(where, folder).replace(os.sep, "/"))
    return sorted(found)


def _write(folder, name, text):
    path = os.path.join(folder, *name.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def assemble(plan, before, new, output):
    """Makes the content of the branch in the empty folder `output`. before: the branch as it
    is. new: the releases that were built. Only what the plan names is taken from there."""
    old = {one["version"]: one for one in state(before).get("releases", ())}
    extra = set(os.listdir(new)) - set(plan["build"]) if os.path.isdir(new) else set()
    if extra:
        raise Problem("nobody asked for %s" % ", ".join(sorted(extra)))
    rows = []
    for one in plan["releases"]:
        tag = one["version"]
        fresh = tag in plan["build"]
        folder = os.path.join(new if fresh else before, tag)
        if not os.path.isfile(os.path.join(folder, "index.html")):
            raise Problem("%s was not built" % tag if fresh else
                          "%s is not on the branch, and no build of it was planned" % tag)
        if fresh:
            wrong = built.look(folder, tag)
            if wrong:
                raise Problem("%s: %s" % (tag, "; ".join(wrong[:20])))
        shutil.copytree(folder, os.path.join(output, tag), symlinks=True)
        rows.append({**one, "source": one["source"] if fresh else old[tag]["source"],
                     "pages": _pages(folder)})
    listed = {kind: next((row["version"] for row in rows if row["kind"] == kind), None)
              for kind in ("latest", "next")}
    listed["releases"] = rows
    _write(output, LIST, json.dumps(listed, indent=1) + "\n")
    short = [{key: row[key] for key in ("version", "kind", "date", "pages")} for row in rows]
    _write(output, "versions.js", "window.k4allDocs = %s;\n" % json.dumps(
        {"releases": short}, separators=(",", ":")))
    _write(output, "index.html", html_pages.releases(rows))
    _write(output, "404.html", html_pages.not_found())
    for row in rows:
        if row["kind"] in listed:
            for page in ["", *row["pages"]]:
                _write(output, "/".join(part for part in (row["kind"], page, "index.html") if part),
                       html_pages.leads_on(page, row["version"]))


def look(folder):
    """The sentences on why the content of the branch cannot be published. []: it can."""
    found, wrong, total = [], [], 0
    for where, inside, names in os.walk(folder):
        for name in inside + names:
            path = os.path.join(where, name)
            if os.path.islink(path):
                wrong.append("%s is a link" % os.path.relpath(path, folder))
        found += names
        total += sum(os.lstat(os.path.join(where, name)).st_size for name in names)
    if len(found) > FILES or total > TOTAL:
        wrong.append("it has %d files and %d bytes" % (len(found), total))
    rows = state(folder).get("releases")
    if not rows:
        return wrong + ["it has no list of releases"]
    there = folders(folder)
    wrong += ["%s is in the list, and has no pages" % one.get("version") for one in rows
              if one.get("version") not in there]
    return wrong + ["%s is missing" % name for name in ("index.html", "404.html", "versions.js")
                    if not os.path.isfile(os.path.join(folder, name))]
