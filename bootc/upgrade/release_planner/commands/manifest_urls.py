# SPDX-License-Identifier: GPL-3.0-or-later
"""The release manifests that a published upgrade graph names, one URL a line,
for watch-facts/manifests.sh to fetch.

An entry no node can use is left out: the watch says so
(release_planner/watch_checks/manifests.py).
"""

import json

from release_planner import cluster_patches

HELP = "print the URLs of the release manifests in an upgrade graph"


def add_arguments(parser):
    parser.add_argument("--graph", required=True, metavar="FILE", help="upgrade-graph.json")


def run(args):
    with open(args.graph, encoding="utf-8") as fh:
        patches, _ = cluster_patches.read(json.load(fh), published=True)
    for patch in patches:
        if patch.manifest:
            print(patch.manifest)
    return 0
