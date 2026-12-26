# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether a switch of bootc/upgrade/bump-policy.yaml is on: prints true or false.

Exit 1, and nothing on stdout, when the policy cannot be read or does not say it.
"""

from release_planner import REPO, error
from release_planner.facts import Facts
from release_planner.policy import (POLICY, PolicyError, load_ready_updates, load_update_answers)

HELP = "whether a switch of the bump policy is on"
SWITCHES = {"readyUpdates": load_ready_updates, "updateAnswers": load_update_answers}


def add_arguments(parser):
    parser.add_argument("name", choices=sorted(SWITCHES))
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the repository with the policy (default: this one)")


def run(args):
    try:
        on = SWITCHES[args.name](Facts(None, None, args.repo).repo_path(POLICY))
    except PolicyError as exc:
        error(str(exc))
        return 1
    print("true" if on else "false")
    return 0
