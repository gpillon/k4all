# SPDX-License-Identifier: GPL-3.0-or-later
"""The cluster patches of the upgrade graph: the list `clusterPatches`, next
to `releases` (k4all#300, ADR-0016), as k4all-upgrade reads them on a node.

An entry of releases.yaml has no manifest yet: build-graph.py adds it to the
published upgrade-graph.json. The rules between the entries are in
validate_cluster_patches of the tool; build-graph.py applies them.

Whether a cluster may take one is patch.withdrawn(), the tool's answer: why not
(it is blocked, or its image release is), or None. patch.blocked is only what
its own entry says.
"""

import os
import types

from release_planner import versions
from release_planner.facts import read_file, unreadable

RELEASES = "bootc/upgrade/releases.yaml"


def read(doc, published=False):
    """(the tool's ClusterPatch objects, oldest first; why each other entry is
    left out). ``doc``: releases.yaml or, with ``published``,
    upgrade-graph.json."""
    tool, problems = versions.tool(), []
    # all that the tool looks at in a release
    releases = [types.SimpleNamespace(key=tool.parse_version(entry["version"]),
                                      blocked=bool(entry.get("blocked", False)))
                for entry in doc["releases"]]
    patches = tool.load_cluster_patches(doc, releases, warn=problems.append,
                                        need_manifest=published)
    return patches, problems


def load(path, published=False):
    """The document for read() in the file at ``path``, every entry of its
    `releases` with a version. ValueError, which names the file."""
    return _checked(read_file(path, dict, yaml=not published), path)


def load_text(text):
    """load(), of releases.yaml as a text."""
    import yaml
    return _checked(yaml.safe_load(text), RELEASES)


def _checked(doc, path):
    if not isinstance(doc.get("releases"), list):
        raise unreadable(path, "`releases` is not a list")
    for number, entry in enumerate(doc["releases"], 1):
        if not isinstance(entry, dict) or "version" not in entry:
            raise unreadable(path, "entry %d of `releases` has no version" % number)
        try:
            versions.tool().parse_version(entry["version"])
        except ValueError as exc:
            raise unreadable(path, "entry %d of `releases`: %s" % (number, exc)) from None
    return doc


def of_repo(repo):
    """The cluster patches in releases.yaml of the tree ``repo``. ValueError."""
    path = os.path.join(repo, RELEASES)
    return read(load(path))[0] if os.path.exists(path) else []
