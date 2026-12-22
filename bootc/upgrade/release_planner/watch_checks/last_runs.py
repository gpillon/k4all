# SPDX-License-Identifier: GPL-3.0-or-later
"""Red when the cluster track stopped running (release_planner/last_runs.py;
the cluster track checks the watch). Facts: last-runs-cluster.json, written
by watch-facts/last-runs.sh."""

from release_planner import last_runs

TITLE = "Last run of the cluster track"


def check(facts):
    return last_runs.check("cluster", facts)
