# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether a release is being made, so that `main` must not move by itself.
Nothing here reads a file or the network."""

import collections
import datetime

from release_planner import candidates, versions

# The promotion runs every Thursday and wants a release that is 24 hours old
# (k4all#254): when nothing is wrong, a release waits for 8 days at most.
NORMAL = datetime.timedelta(days=8)

# A final version that is tagged and not the Latest release yet. hangs: it
# waits for longer than it should.
Release = collections.namedtuple("Release", "tag hangs")


def releases(latest, tags, graph, now):
    """The Releases on their way, as candidates.on_its_way says. Each is a candidate
    that waits for its promotion, or its release job did not publish it yet, or
    somebody took it back from Latest. tags: {tag: when it was made}. graph:
    releases.yaml, of cluster_patches.load. now: a datetime, in UTC. ValueError
    when ``latest`` is not one of ``tags``, or a date cannot be read."""
    if versions.release_key(latest) is None or latest not in tags:
        raise ValueError("the Latest release %r is not one of the tags" % latest)
    listed, _ = candidates.entries(graph)
    return [Release(tag, now - datetime.datetime.strptime(tags[tag], "%Y-%m-%dT%H:%M:%SZ") > NORMAL)
            for tag in candidates.on_its_way(latest, tags, listed)]
