# SPDX-License-Identifier: GPL-3.0-or-later
"""The files of the repository at a tag, which git reads, and those of this checkout."""

import functools
import os
import subprocess

from docs_site import Problem


class TagFiles:
    """paths: every file at the tag. A test has a class of its own with the same names."""

    def __init__(self, tag, repo):
        self.tag, self.repo = tag, repo
        self.commit = self._git("rev-parse", "--verify", "--quiet", "refs/tags/%s^{commit}" % tag,
                                missing="the tag %s is not in this checkout" % tag).strip()
        self.paths = frozenset(self._git("ls-tree", "-r", "-z", "--name-only", self.commit)
                               .split("\0")) - {""}

    def _git(self, *args, missing=None):
        done = subprocess.run(["git", "-C", self.repo, *args], capture_output=True, text=True,
                              encoding="utf-8", check=False)
        if done.returncode:
            raise Problem(missing or "git %s: %s" % (args[0], done.stderr.strip()))
        return done.stdout

    @functools.lru_cache(maxsize=None)     # noqa: B019 - one release, one process
    def read(self, path):
        return self._git("show", "%s:%s" % (self.commit, path))


class MainFiles(TagFiles):
    """The files of this checkout, which is main when it counts. Also those that git does not
    know yet, so that a new page can be looked at before its commit."""

    def __init__(self, repo):      # pylint: disable=super-init-not-called
        self.tag, self.repo = "main", repo
        self.paths = frozenset(self._git("ls-files", "-z", "--cached", "--others",
                                         "--exclude-standard").split("\0")) - {""}

    @functools.lru_cache(maxsize=None)     # noqa: B019 - as above
    def read(self, path):
        with open(os.path.join(self.repo, path), encoding="utf-8") as fh:
            return fh.read()
