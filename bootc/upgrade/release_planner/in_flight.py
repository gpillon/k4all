# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether a release is being made, so that `main` must not move by itself.
Nothing here reads a file or the network."""

import collections
import datetime

from release_planner import cluster_patches, versions

# The promotion runs every Thursday and wants a release that is 24 hours old
# (k4all#254): when nothing is wrong, a release waits for 8 days at most.
NORMAL = datetime.timedelta(days=8)

# A final version that is tagged and not the Latest release yet. hangs: it
# waits for longer than it should.
Release = collections.namedtuple("Release", "tag hangs")


def given_up(graph):
    """The versions that no cluster may take, from releases.yaml (``graph``, of
    cluster_patches.load): they are blocked, or the release they need is."""
    patches, _ = cluster_patches.read(graph)
    return ({versions.tool().normalize_version(entry["version"])
             for entry in graph["releases"] if entry.get("blocked")}
            | {patch.version for patch in patches if patch.withdrawn()})


def releases(latest, tags, graph, now):
    """The Releases on their way: each final tag that is newer than the Latest
    release and is not given up. It is a candidate that waits for its promotion,
    or its release job did not publish it yet, or somebody took it back from
    Latest. tags: {tag: when it was made}. now: a datetime, in UTC. ValueError
    when ``latest`` is not one of ``tags``, or a date cannot be read."""
    if versions.release_key(latest) is None or latest not in tags:
        raise ValueError("the Latest release %r is not one of the tags" % latest)
    newer = {tag for tag in tags if versions.release_key(tag)
             and versions.release_key(tag) > versions.release_key(latest)}
    return [Release(tag, now - datetime.datetime.strptime(tags[tag], "%Y-%m-%dT%H:%M:%SZ") > NORMAL)
            for tag in sorted(newer - given_up(graph), key=versions.release_key)]
