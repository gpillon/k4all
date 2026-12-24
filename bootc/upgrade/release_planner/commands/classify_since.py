# SPDX-License-Identifier: GPL-3.0-or-later
"""The release each track starts from, for fetch-changes.py and pre-reboot.

Prints {"cluster": TAG, "node": TAG}: GitHub's Latest release, and the newest
release up to it that has an OS image of its own (a node patch or a minor)
and is not blocked. Exit 1 when --latest is not a final k4all release, or when
releases.yaml cannot be read.
"""

import json
import os

from release_planner import REPO, classifier, cluster_patches, error

HELP = "print the release that the changes of each track start from"


def add_arguments(parser):
    parser.add_argument("--latest", required=True, metavar="TAG",
                        help="the release that GitHub marks as Latest")
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the repository with releases.yaml (default: this one)")


def run(args):
    try:
        releases = cluster_patches.load(
            os.path.join(args.repo, cluster_patches.RELEASES))["releases"]
        print(json.dumps(classifier.last_releases(args.latest, releases)))
    except ValueError as exc:
        error(str(exc))
        return 1
    return 0
