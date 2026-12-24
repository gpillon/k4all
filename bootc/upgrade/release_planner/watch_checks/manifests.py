# SPDX-License-Identifier: GPL-3.0-or-later
"""The published release manifest of each cluster patch against the sha256 that
the Latest release's upgrade graph has for it (k4all#300).

A node applies only the file with that sha256. When the asset changed or is
gone, the clusters that did not sync it yet wait, and nothing else says so.
Facts: manifests.json, written by watch-facts/manifests.sh: {release, graph,
assets: {URL: the sha256 of the asset, null when there is none}}; a URL that
could not be fetched is not in it.
"""

from release_planner import cluster_patches
from release_planner.facts import FactError

TITLE = "Release manifests of the cluster patches"


def _problem(patch, assets):
    """The red reason of one that has a sha256, or None."""
    if not patch.manifest:
        return "it has a manifestSha256 and names no asset"
    if patch.manifest not in assets:
        return "could not check its manifest, the fetch failed: %s" % patch.manifest
    found = assets[patch.manifest]
    if found == patch.manifest_sha256:
        return None
    text = ("its manifest is missing: %s" % patch.manifest if found is None else
            "its manifest is not the published one, sha256 %s and not %s: %s"
            % (found, patch.manifest_sha256, patch.manifest))
    return text + (". It is blocked, so no cluster takes it" if patch.blocked else
                   ". A cluster that has to sync it waits: put the file back as it was "
                   "published, or block the cluster patch and ship the next one")


def check(facts):
    doc = facts.json("manifests.json")
    try:
        release, graph, assets = doc["release"], doc["graph"], dict(doc["assets"])
        patches, problems = cluster_patches.read(graph, published=True)
        graph["releases"]
    except (AttributeError, KeyError, TypeError, ValueError):
        raise FactError("manifests.json is not in the format of manifests.sh") from None
    red = ["the graph of %s has an entry that no node can use: %s" % (release, problem)
           for problem in problems]
    lines, compared = [], 0
    for patch in patches:
        if not patch.manifest_sha256:       # only a blocked one may have none
            lines.append("%s is blocked, and has no manifest" % patch.version)
            continue
        problem = _problem(patch, assets)
        if problem:
            red.append("%s, in the graph of %s: %s" % (patch.version, release, problem))
        else:
            compared += 1
    if compared:
        lines.insert(0, "%d in the graph of %s: the asset is the published one"
                     % (compared, release))
    if not patches and not problems:
        lines.append("the graph of %s has no cluster patch" % release)
    return red, lines
