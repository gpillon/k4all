# SPDX-License-Identifier: GPL-3.0-or-later
"""The modules of release-planner.py, and what they share."""

import importlib
import os
import pkgutil
import sys

UPGRADE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(os.path.dirname(UPGRADE_DIR))

# The tracks of the release automation (GLOSSARY.md), and their names. The
# promotion is not a track, but it keeps its own issue as each of them does, and
# so do the two workflows for the updates that need the maintainer.
TRACKS = {
    "watch": "watch",
    "cluster": "cluster track",
    "node": "node track",
    "promotion": "promotion",
    "minor-release": "workflow \"Minor release\"",
    "ready-updates": "workflow \"Ready updates\"",
    "update-answers": "workflow \"Update answers\"",
}


def modules_of(package):
    """[(name, module)] of a package's modules, by name: adding a file to
    the package registers it."""
    return [(info.name, importlib.import_module("%s.%s" % (package.__name__, info.name)))
            for info in pkgutil.iter_modules(package.__path__)]


def one_line(text):
    """``text`` without line breaks: a reason, or an annotation, is one line,
    whatever an upstream text or a file name in it contains. And without a command:
    GitHub's runner takes `##[` for one anywhere in a line of the log, and `::` only
    where the line begins."""
    return " ".join(text.split()).replace("##[", "## [")


def code(text):
    """``text`` from outside as code in Markdown: it makes no link and names nobody."""
    return "`%s`" % one_line(text).replace("`", "'")


def error(message):
    """An error line; a GitHub Actions annotation under Actions."""
    prefix = "::error::" if os.environ.get("GITHUB_ACTIONS") == "true" else "error: "
    print(prefix + one_line(message), file=sys.stderr)


def warning(title, message):
    """A warning line; a GitHub Actions annotation under Actions."""
    prefix = ("::warning title=%s::" % title if os.environ.get("GITHUB_ACTIONS") == "true"
              else "warning: ")
    print(prefix + one_line(message), file=sys.stderr)
