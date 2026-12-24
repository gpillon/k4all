# SPDX-License-Identifier: GPL-3.0-or-later
"""The release manifests that a published upgrade graph names, one URL a line,
for watch-facts/manifests.sh to fetch.

A cluster patch that is blocked, or whose image release is, is left out, because
nothing reads its manifest, and so is an entry no node can use, which the watch reports
(release_planner/watch_checks/manifests.py). Exit 1, and nothing printed, when
the file is not a graph.
"""

from release_planner import cluster_patches, error

HELP = "print the URLs of the release manifests in an upgrade graph"


def add_arguments(parser):
    parser.add_argument("--graph", required=True, metavar="FILE", help="upgrade-graph.json")


def run(args):
    try:
        graph = cluster_patches.load(args.graph, published=True)
    except ValueError as exc:
        error(str(exc))
        return 1
    patches, _ = cluster_patches.read(graph, published=True)
    for patch in patches:
        if not patch.withdrawn():
            print(patch.manifest)
    return 0
