# SPDX-License-Identifier: GPL-3.0-or-later
"""The facts a workflow fetched for the planner."""

import json
import os


class FactError(Exception):
    """A fact is missing or cannot be read. For a verdict this is a red
    reason ("could not check"), never "nothing to report"."""


class Facts:
    """today: a date. json(name): the JSON file ``name`` of the facts
    directory. repo_path(path): a file of the repository; a check reads the
    pins and other data through it, so that a test can give its own."""

    def __init__(self, directory, today, repo):
        self.directory = directory
        self.today = today
        self.repo = repo

    def repo_path(self, path):
        return os.path.join(self.repo, path)

    def json(self, name):
        try:
            with open(os.path.join(self.directory, name), encoding="utf-8") as fh:
                return json.load(fh)
        except FileNotFoundError:
            # left by github_api.py
            if os.path.exists(os.path.join(self.directory, name + ".rate-limit")):
                raise FactError("no %s: GitHub's rate limit stopped its fetch, and did not reset "
                                "in time. Nothing is wrong with the source: run it again later"
                                % name) from None
            raise FactError("no %s: its fetch failed, see the log of the run" % name) from None
        except (OSError, ValueError) as exc:
            raise FactError("cannot read %s: %s" % (name, exc)) from None
