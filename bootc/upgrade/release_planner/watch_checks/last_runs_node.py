# SPDX-License-Identifier: GPL-3.0-or-later
"""Red when the node track did not run in its quarter (release_planner/last_runs.py):
from the day after the first Monday of January, April, July and October. Facts:
last-runs-node.json, written by watch-facts/last-runs.sh."""

from release_planner import last_runs

TITLE = "Last run of the node track"


def check(facts):
    return last_runs.check("node", facts)
