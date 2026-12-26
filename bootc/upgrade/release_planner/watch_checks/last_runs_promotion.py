# SPDX-License-Identifier: GPL-3.0-or-later
"""Red when the promotion stopped running (release_planner/last_runs.py). It
runs every Thursday, also when no candidate waits. Facts:
last-runs-promotion.json, written by watch-facts/last-runs.sh."""

from release_planner import last_runs

TITLE = "Last run of the promotion"


def check(facts):
    return last_runs.check("promotion", facts)
