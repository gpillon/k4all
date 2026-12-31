# SPDX-License-Identifier: GPL-3.0-or-later
"""The upstream sources of the tools that the workflows run, for
bootc/upgrade/fetch-upstream.py, in the form of `bump-sources`. The watch says which of
them have a newer version (release_planner/workflow_tools.py).

With --actions: the actions, one "OWNER/REPO VERSION" a line.
"""

import json
import sys

from release_planner import REPO, workflow_tools

HELP = "list the upstream sources of the tools that the workflows run"


def add_arguments(parser):
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the repository with the workflows (default: this one)")
    parser.add_argument("--actions", action="store_true", help="print the actions instead")


def run(args):
    if args.actions:
        print("\n".join(workflow_tools.read_actions(args.repo)))
        return 0
    pins, _ = workflow_tools.read_pins(args.repo)
    json.dump({"sources": workflow_tools.sources_to_fetch(pins)}, sys.stdout, indent=1)
    print()
    return 0
