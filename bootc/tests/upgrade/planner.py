"""Runs bootc/upgrade/release-planner.py for the test_release_planner_*.py files."""

import os
import subprocess
import sys

from conftest import REPO

UPGRADE = os.path.join(REPO, "bootc", "upgrade")
SCRIPT = os.path.join(UPGRADE, "release-planner.py")
DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "release-planner")


def run(*args, stdin=""):
    return subprocess.run([sys.executable, SCRIPT] + [str(arg) for arg in args],
                          input=stdin, capture_output=True, text=True, check=False)
