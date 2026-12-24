# SPDX-License-Identifier: GPL-3.0-or-later
"""The facts a workflow fetched for the planner, and the files that a command
takes by name."""

import json
import os


class FactError(Exception):
    """A fact is missing or cannot be read. For a verdict this is a red
    reason ("could not check"), never "nothing to report"."""


# What a JSON or YAML document is, in a message.
KINDS = {dict: "a mapping", list: "a list", str: "a text", bool: "a true or false",
         int: "a number", float: "a number"}


def unreadable(path, why):
    """The ValueError for a file that a command cannot use."""
    return ValueError("cannot read %s: %s" % (path, why))


def read_file(path, kind, yaml=False):
    """The JSON, or with ``yaml`` YAML, document in the file at ``path``, which
    is a ``kind``: dict or list. ValueError, which names the file."""
    errors = (OSError, ValueError)
    if yaml:
        from yaml import YAMLError, safe_load
        errors += (YAMLError,)
    try:
        with open(path, encoding="utf-8") as fh:
            doc = safe_load(fh) if yaml else json.load(fh)
    except errors as exc:
        raise unreadable(path, getattr(exc, "strerror", None) or exc) from None
    if doc is None:
        raise unreadable(path, "it is empty")
    if not isinstance(doc, kind):
        raise unreadable(path, "it is %s, not %s"
                         % (KINDS.get(type(doc), "something else"), KINDS[kind]))
    return doc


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
