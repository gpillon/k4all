#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""What came to main since a release, for `release-planner.py classify`.

    fetch-changes.py TAG > changes.json

The network side of the classifier: it applies no rule. For every commit on
the first-parent line from TAG to HEAD, oldest first, it writes

    commit       its full SHA
    pullRequest  the number of the merged pull request it came with, or null
    author       the login of who opened that pull request, or null
    paths        the files it changes against its first parent, a moved file
                 with both names

into {"since": TAG, "changes": [...]}. GitHub is asked for the pull request,
not the commit message: "(#273)" in a message is often an issue. Needs the
tags and the history, and `gh` with GH_TOKEN. Exit 1, and no file, when a
part of it cannot be read: a list with a gap would hide a change.
"""

import json
import os
import subprocess
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ATTEMPTS = 3
MAIN = "main"


def git(repo, *args):
    return subprocess.run(("git", "-C", repo) + args, stdout=subprocess.PIPE,
                          encoding="utf-8", errors="surrogateescape", check=True).stdout


def pulls_of(commit):
    """The pull requests that GitHub knows for ``commit``, open ones too."""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            return json.loads(subprocess.run(
                ("gh", "api", "repos/{owner}/{repo}/commits/%s/pulls" % commit),
                cwd=REPO, stdout=subprocess.PIPE, encoding="utf-8", check=True).stdout)
        except subprocess.CalledProcessError:
            if attempt == ATTEMPTS:
                raise
            time.sleep(5 * attempt)


def merged_with(commit, pulls):
    """The one of ``pulls`` that brought ``commit`` to main, or None."""
    merged = [pull for pull in pulls if pull["merged_at"] and pull["base"]["ref"] == MAIN]
    exact = [pull for pull in merged if pull["merge_commit_sha"] == commit]
    # a rebased pull request names only its last commit
    return (exact or merged or [None])[0]


def fetch(repo, tag, pulls_of):
    ref = "refs/tags/%s" % tag
    git(repo, "merge-base", "--is-ancestor", ref, "HEAD")
    changes = []
    for commit in git(repo, "rev-list", "--first-parent", "--reverse",
                      ref + "..HEAD").split():
        pull = merged_with(commit, pulls_of(commit))
        paths = git(repo, "diff", "--name-only", "--no-renames", "-z", commit + "^1", commit)
        changes.append({"commit": commit,
                        "pullRequest": pull["number"] if pull else None,
                        "author": pull["user"]["login"] if pull else None,
                        "paths": [path for path in paths.split("\0") if path]})
    return {"since": tag, "changes": changes}


def main():
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        doc = fetch(REPO, sys.argv[1], pulls_of)
    except (subprocess.CalledProcessError, ValueError) as exc:
        print("cannot read the changes since %s: %s" % (sys.argv[1], exc), file=sys.stderr)
        return 1
    json.dump(doc, sys.stdout, indent=1)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
