# SPDX-License-Identifier: GPL-3.0-or-later
"""The cluster patches of the upgrade graph: the list `clusterPatches`, next
to `releases` (k4all#300, section 2). Only this module knows its fields.

releases.yaml has version, imageRelease, blocked and notes of each; the
published upgrade-graph.json adds manifest and manifestSha256. Any other field
is ignored.
"""

import collections
import os
import re

from release_planner import versions

RELEASES = "bootc/upgrade/releases.yaml"
SHA256 = re.compile(r"[0-9a-f]{64}")

# image_release: the node patch or minor whose OS image it keeps. manifest: the
# URL of its ReleaseManifest. key: what sorts it among the releases.
ClusterPatch = collections.namedtuple(
    "ClusterPatch", "version image_release blocked manifest manifest_sha256 key")


def _version(entry, field):
    """The field as a release version, or None."""
    tool, value = versions.tool(), entry.get(field)
    return tool.normalize_version(value) if value and tool.is_version(value) else None


def _problem(patch, node_releases, seen, published):
    """Why no reader can use the entry, or None."""
    if patch.version in node_releases:
        return "it is also in releases"
    if patch.version in seen:
        return "it is there twice"
    if patch.image_release is None:
        return "no imageRelease"
    if patch.image_release not in node_releases:
        return "its image release %s is not in releases" % patch.image_release
    if versions.tool().parse_version(patch.image_release) >= patch.key:
        return "its image release %s is not older" % patch.image_release
    # the release job of a blocked one may never have run
    if published and not patch.blocked:
        if not patch.manifest:
            return "no manifest"
        if not SHA256.fullmatch(patch.manifest_sha256):
            return "no manifestSha256 of 64 hex digits"
    return None


def read(doc, published=False):
    """(cluster patches, oldest first; why each other entry is left out).

    ``doc``: a graph, releases.yaml or, with ``published``, upgrade-graph.json.
    """
    entries = doc.get("clusterPatches")
    if entries is None:
        return [], []
    if not isinstance(entries, list):
        return [], ["clusterPatches is not a list"]
    tool = versions.tool()
    node_releases = {tool.normalize_version(entry["version"]) for entry in doc["releases"]}
    patches, problems = {}, []
    for number, entry in enumerate(entries, 1):
        if not isinstance(entry, dict):
            problems.append("cluster patch %d: not a mapping" % number)
            continue
        version = _version(entry, "version")
        if version is None:
            problems.append("cluster patch %d: no version" % number)
            continue
        patch = ClusterPatch(
            version, _version(entry, "imageRelease"), bool(entry.get("blocked")),
            str(entry.get("manifest") or ""), str(entry.get("manifestSha256") or "").lower(),
            tool.parse_version(version))
        problem = _problem(patch, node_releases, patches, published)
        if problem:
            problems.append("cluster patch %s: %s" % (version, problem))
        else:
            patches[version] = patch
    return sorted(patches.values(), key=lambda patch: patch.key), problems


def of_repo(repo):
    """The cluster patches in releases.yaml of the tree ``repo``."""
    import yaml
    try:
        with open(os.path.join(repo, RELEASES), encoding="utf-8") as fh:
            return read(yaml.safe_load(fh))[0]
    except FileNotFoundError:
        return []
