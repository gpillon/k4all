# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether a release is being made, so that `main` must not move by itself.
Nothing here reads a file or the network."""

from release_planner import cluster_patches, versions


def given_up(graph):
    """The versions that no cluster may take, from releases.yaml (``graph``, of
    cluster_patches.load): they are blocked, or the release they need is."""
    patches, _ = cluster_patches.read(graph)
    return ({versions.tool().normalize_version(entry["version"])
             for entry in graph["releases"] if entry.get("blocked")}
            | {patch.version for patch in patches if patch.withdrawn()})


def releases(latest, tags, graph):
    """Why a release is on its way, as texts: each final tag that is newer than
    the Latest release and is not given up. It is a candidate that waits for its
    promotion, or its release job did not publish it yet, or somebody took it
    back from Latest. The text is the same in all of them, so that the issue of
    a track says it once. ValueError when ``latest`` is not one of ``tags``."""
    if versions.release_key(latest) is None or latest not in tags:
        raise ValueError("the Latest release %r is not one of the tags" % latest)
    newer = {tag for tag in tags if versions.release_key(tag)
             and versions.release_key(tag) > versions.release_key(latest)}
    return ["the release %s is on its way: it is tagged, and Latest is still %s" % (tag, latest)
            for tag in sorted(newer - given_up(graph), key=versions.release_key)]
