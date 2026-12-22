"""Runs bootc/upgrade/release-planner.py for the test_release_planner_*.py files."""

import os
import subprocess
import sys

from conftest import REPO

UPGRADE = os.path.join(REPO, "bootc", "upgrade")
SCRIPT = os.path.join(UPGRADE, "release-planner.py")
# the fetchers import github_api.py from their own directory
sys.path.append(UPGRADE)
DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "release-planner")


def run(*args, stdin="", actions=False):
    """Runs the planner as on a terminal, or with ``actions`` as in a GitHub
    Actions job: never as the tests themselves happen to run."""
    env = {name: value for name, value in os.environ.items()
           if not name.startswith("GITHUB_")}
    if actions:
        env["GITHUB_ACTIONS"] = "true"
    return subprocess.run([sys.executable, SCRIPT] + [str(arg) for arg in args],
                          input=stdin, capture_output=True, text=True, check=False, env=env)
