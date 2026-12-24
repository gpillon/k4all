# SPDX-License-Identifier: GPL-3.0-or-later
"""The cluster patches of the upgrade graph: the list `clusterPatches`, next
to `releases` (k4all#300, ADR-0016), as k4all-upgrade reads them on a node.

An entry of releases.yaml has no manifest yet: build-graph.py adds it to the
published upgrade-graph.json. The rules between the entries are in
validate_cluster_patches of the tool; build-graph.py applies them.
"""

import os
import types

from release_planner import versions

RELEASES = "bootc/upgrade/releases.yaml"


def read(doc, published=False):
    """(the tool's ClusterPatch objects, oldest first; why each other entry is
    left out). ``doc``: releases.yaml or, with ``published``,
    upgrade-graph.json."""
    tool, problems = versions.tool(), []
    # the tool only looks at the key of a release
    releases = [types.SimpleNamespace(key=tool.parse_version(entry["version"]))
                for entry in doc["releases"]]
    patches = tool.load_cluster_patches(doc, releases, warn=problems.append,
                                        need_manifest=published)
    return patches, problems


def of_repo(repo):
    """The cluster patches in releases.yaml of the tree ``repo``."""
    import yaml
    try:
        with open(os.path.join(repo, RELEASES), encoding="utf-8") as fh:
            return read(yaml.safe_load(fh))[0]
    except FileNotFoundError:
        return []
