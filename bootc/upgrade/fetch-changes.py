#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""What came to main since a release, for `release-planner.py classify`.

    fetch-changes.py TAG > changes.json

The network side of the classifier: it applies no rule. For every commit on
the first-parent line from TAG to HEAD, oldest first, it writes

    commit       its full SHA
    pullRequest  the number of the merged pull request it came with, or null
    author       the login of who opened that pull request, or null
    merged       when it was merged, in UTC, or null
    paths        the files it changes against its first parent, a moved file
                 with both names
    releases     for each tag on it {tag, prerelease, assets}, as its release on
                 GitHub says: prerelease is null, and assets, the names of its
                 files, is empty, while nothing is published

into {"since": TAG, "tags": [...], "changes": [...]}. tags: all that the
repository has, also on other branches. GitHub is asked for the pull request,
not the commit message: "(#273)" in a message is often an issue. In the first
seconds after a merge GitHub may not know it yet: a commit of the last minutes
that has none is asked for again, a few times.

A patch of the stream before a given-up minor comes from a branch (k4all#413), and main
goes on without it. After such a TAG the changes start where its branch left main: what
it picked from main is among them, because main ships it once more. Needs the
tags and the history, and `gh` with GH_TOKEN; a rate limit is waited out
(github_api.py). Exit 1, and no file, when a
part of it cannot be read: a list with a gap would hide a change.
"""

import json
import os
import subprocess
import sys
import time

import github_api

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MAIN = "main"
# The committer of the commits that GitHub makes itself: a merge or a squash.
WEB_FLOW = "noreply@github.com"
FRESH = 15 * 60                 # seconds
WAITS = (5, 10, 20, 30)         # seconds, for all the commits of a run together


def git(repo, *args):
    return subprocess.run(("git", "-C", repo) + args, stdout=subprocess.PIPE,
                          encoding="utf-8", errors="surrogateescape", check=True).stdout


def pulls_of(commit):
    """The pull requests that GitHub knows for ``commit``, open ones too."""
    return json.loads(github_api.gh_api("repos/{owner}/{repo}/commits/%s/pulls" % commit))


def merged_with(commit, pulls):
    """The one of ``pulls`` that brought ``commit`` to main, or None."""
    merged = [pull for pull in pulls if pull["merged_at"] and pull["base"]["ref"] == MAIN]
    exact = [pull for pull in merged if pull["merge_commit_sha"] == commit]
    # a rebased pull request names only its last commit
    return (exact or merged or [None])[0]


def releases():
    """The releases of GitHub, the newest first."""
    return json.loads(github_api.gh_api("repos/{owner}/{repo}/releases?per_page=100"))


def tags_of(repo):
    """{commit: [the tags on it]}."""
    found = {}
    for row in git(repo, "for-each-ref", "refs/tags",
                   "--format=%(objectname) %(*objectname) %(refname:strip=2)").splitlines():
        tag_or_commit, commit, tag = row.split(" ")
        found.setdefault(commit or tag_or_commit, []).append(tag)
    return found


def published(tag, found):
    """What a change says of the release ``tag``. found: of releases()."""
    for release in found:
        if release["tag_name"] == tag and not release["draft"]:
            return {"tag": tag, "prerelease": release["prerelease"],
                    "assets": [asset["name"] for asset in release["assets"]]}
    return {"tag": tag, "prerelease": None, "assets": []}


def is_fresh(repo, commit, now):
    """Whether GitHub merged ``commit`` in the last minutes."""
    committer, when = git(repo, "log", "-1", "--format=%ce %ct", commit).split()
    return committer == WEB_FLOW and now - int(when) < FRESH


def is_ancestor(repo, old, new):
    proc = subprocess.run(("git", "-C", repo, "merge-base", "--is-ancestor", old, new), check=False)
    if proc.returncode not in (0, 1):
        raise subprocess.CalledProcessError(proc.returncode, proc.args)
    return proc.returncode == 0


def start_of(repo, tag):
    """The commit of main after which the changes since ``tag`` start."""
    ref = "refs/tags/%s" % tag
    if is_ancestor(repo, ref, "HEAD"):
        return ref
    if is_ancestor(repo, ref, "refs/remotes/origin/main"):
        raise ValueError("%s is on main, and this checkout is older" % tag)
    return git(repo, "merge-base", ref, "HEAD").strip()


def fetch(repo, tag, pulls_of, releases=releases):
    ref = start_of(repo, tag)
    changes, waits, tags = [], list(WAITS), tags_of(repo)
    for commit in git(repo, "rev-list", "--first-parent", "--reverse",
                      ref + "..HEAD").split():
        pull = merged_with(commit, pulls_of(commit))
        while not pull and waits and is_fresh(repo, commit, time.time()):
            print("GitHub does not know the pull request of %s yet" % commit[:7], file=sys.stderr)
            time.sleep(waits.pop(0))
            pull = merged_with(commit, pulls_of(commit))
        paths = git(repo, "diff", "--name-only", "--no-renames", "-z", commit + "^1", commit)
        changes.append({"commit": commit,
                        "pullRequest": pull["number"] if pull else None,
                        "author": pull["user"]["login"] if pull else None,
                        "merged": pull["merged_at"] if pull else None,
                        "paths": [path for path in paths.split("\0") if path],
                        "releases": tags.get(commit, [])})
    # most runs have no tag to ask about
    found = releases() if any(change["releases"] for change in changes) else []
    for change in changes:
        change["releases"] = [published(name, found) for name in change["releases"]]
    return {"since": tag, "tags": sorted(set(sum(tags.values(), []))), "changes": changes}


def main():
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        doc = fetch(REPO, sys.argv[1], pulls_of)
    except (subprocess.CalledProcessError, ValueError, github_api.ApiError) as exc:
        github_api.leave_note(exc)
        print("cannot read the changes since %s: %s" % (sys.argv[1], exc), file=sys.stderr)
        return 1
    json.dump(doc, sys.stdout, indent=1)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
