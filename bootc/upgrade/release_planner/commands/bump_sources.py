# SPDX-License-Identifier: GPL-3.0-or-later
"""The upstream sources that `bump` needs, for bootc/upgrade/fetch-upstream.py.

Prints {"sources": {SOURCE: [version, ...]}}: every source the bump policy
names, and the versions (without their v) that it must list, which are the
pinned one and the upgrade path steps. A fetcher that reads newest first may
stop once it has seen them all.
"""

import json
import os
import sys

from release_planner import REPO, bumps, error
from release_planner.policy import (MANIFEST, POLICY, PinError, PolicyError, load_components,
                                    load_policy)

HELP = "list the upstream sources that bump needs"


def add_arguments(parser):
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the repository with the pins and the policy (default: this one)")


def run(args):
    try:
        sources = bumps.sources_to_fetch(load_policy(os.path.join(args.repo, POLICY)),
                                         load_components(os.path.join(args.repo, MANIFEST)))
    except (PolicyError, PinError) as exc:
        error(str(exc))
        return 1
    json.dump({"sources": sources}, sys.stdout, indent=1)
    print()
    return 0
