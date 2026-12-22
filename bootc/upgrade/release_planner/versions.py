# SPDX-License-Identifier: GPL-3.0-or-later
"""The versions of k4all's own releases. They compare as k4all-upgrade
compares them, because it is the one that walks from release to release."""

import functools
import importlib.machinery
import importlib.util
import os

from release_planner import REPO

TOOL = os.path.join(REPO, "bootc", "overlay", "usr", "local", "bin", "k4all-upgrade")


@functools.lru_cache(maxsize=None)
def tool():
    """k4all-upgrade as a module (as release-checks.py loads it)."""
    loader = importlib.machinery.SourceFileLoader("k4all_upgrade", TOOL)
    module = importlib.util.module_from_spec(
        importlib.util.spec_from_loader("k4all_upgrade", loader))
    loader.exec_module(module)
    return module


def release_key(tag):
    """The order of a final release's tag, or None: a prerelease, the tag of
    something else, or a version without its v (as in release-checks.py)."""
    if not tag.startswith("v") or "-" in tag or tag != tag.strip():
        return None
    try:
        return tool().parse_version(tag)
    except ValueError:
        return None
