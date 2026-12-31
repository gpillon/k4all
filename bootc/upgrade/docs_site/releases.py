# SPDX-License-Identifier: GPL-3.0-or-later
"""Which releases the site has, what each of them is today, and which ones to build again.

A release is built again when something that its pages are made of is not as it was: its tag,
an errata file that is for it, the look, or this program. Its `source` is a sum of all that,
and the list on the branch keeps the one of the last build. So nobody has to look at what
started a run, and what one run missed the next one finds.
"""

import hashlib
import json
import os
import re
import subprocess

from docs_site import FIRST, Problem, errata, number
from release_planner import site

LATEST, NEXT, BEFORE, BACK = "latest", "next", "before", "back"
# What the pages are made with, from the root of the repository.
MADE_WITH = ("docs-site", "bootc/upgrade/docs-site.py", "bootc/upgrade/docs-site-build.sh",
             "bootc/upgrade/docs_site", "bootc/upgrade/release_planner/fonts/SofiaSans.woff2")


def wanted(rows, latest, manifest):
    """[{version, kind, date}] of the releases of the site, the newest first. rows: GitHub's
    list. latest: the tag of its Latest release. manifest: releases.yaml.

    A candidate that never became Latest and is not the next one is not there: no cluster has
    it. One that was Latest and was taken back is, because clusters run it."""
    if not number(latest or "") or number(latest) < FIRST:
        raise Problem("the Latest release is %s, and the site begins with v%d.%d.%d"
                      % (latest or "not known", *FIRST))
    blocked, back = set(), set()
    for one in (manifest.get("releases") or []) + (manifest.get("clusterPatches") or []):
        if one.get("blocked"):
            blocked.add(one["version"])
            if not one.get("takenOverBy") and not one.get("fixedBy"):
                back.add(one["version"])
    for one in manifest.get("givenUp") or []:
        blocked.add(one["version"])
        if one.get("wasLatest"):
            back.add(one["version"])
    found, candidates = {}, []
    for row in rows:
        tag = row["tag_name"]
        if row["draft"] or not re.fullmatch(r"v\d+\.\d+\.\d+", tag) or number(tag) < FIRST:
            continue
        if tag == latest:
            kind = LATEST
        elif tag in back:
            kind = BACK
        elif row["prerelease"]:
            if tag not in blocked and number(tag) > number(latest):
                candidates.append(tag)
            kind = NEXT
        else:
            kind = BEFORE
        found[tag] = {"version": tag, "kind": kind, "date": row["published_at"][:10]}
    if latest not in found:
        raise Problem("%s is Latest, and not in the list of the releases" % latest)
    following = max(candidates, key=number, default=None)
    return [found[tag] for tag in sorted(found, key=number, reverse=True)
            if found[tag]["kind"] != NEXT or tag == following]


def made_with(repo):
    """The sum of what all releases are made with: the files of git, as they are here."""
    names = subprocess.run(["git", "-C", repo, "ls-files", "-z", "--", *MADE_WITH],
                           capture_output=True, text=True, check=True).stdout.split("\0")
    sums = hashlib.sha256(json.dumps(site.PALETTE, sort_keys=True).encode())
    for name in sorted(name for name in names if name):
        with open(os.path.join(repo, name), "rb") as fh:
            sums.update(("%s\0" % name).encode() + hashlib.sha256(fh.read()).digest())
    return sums.hexdigest()


def source(tag, commit, corrections, made, taken=()):
    """The sum of what the pages of one release are made of. taken: {name: Page} of the pages that
    it takes from elsewhere, so that a change of one of them on main counts."""
    own = [one for one in corrections if errata.holds(one, number(tag))]
    return hashlib.sha256(json.dumps(
        [commit, made, own, [(name, taken[name].text) for name in sorted(taken)]]).encode()).hexdigest()[:16]


def plan(releases, state, folders, only=None):
    """{releases, build, work} from the releases with their sources. state: the list on the
    branch, or {}. folders: the releases that the branch has. only: a version that somebody
    asked for, or "all". work: whether the branch has to change."""
    before = {one["version"]: one for one in state.get("releases", ())}
    known = [one["version"] for one in releases]
    if only and only != "all" and only not in known:
        raise Problem("%s is not a release of the site. It has %s" % (only, ", ".join(known)))
    build = [one["version"] for one in releases
             if only in ("all", one["version"]) or one["version"] not in folders
             or before.get(one["version"], {}).get("source") != one["source"]]
    same = [(one["version"], one["kind"], one["date"]) for one in releases] == \
        [(one["version"], one["kind"], one["date"]) for one in state.get("releases", ())]
    return {"releases": releases, "build": build, "work": bool(build) or not same}


def to_ask(corrections, releases, state):
    """[(file, version)] of the ranges without an end that a release that is new here falls
    into: is it still true for that one?"""
    before = {one["version"] for one in state.get("releases", ())}
    return [(one.name, release["version"]) for release in releases
            if state and release["version"] not in before
            for one in corrections if errata.without_end(one)
            and errata.holds(one, number(release["version"]))]
