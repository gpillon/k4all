# SPDX-License-Identifier: GPL-3.0-or-later
"""Writes the check result of the restore test (k4all#572).

--needs is the file with toJSON(needs) of the job `result` of restore-test.yaml, or `-`
for stdin. Writes DIR/restore.json, as release_planner/promotion.py says, and prints
a table for the summary of the run. A test that failed or was cancelled has a
result too, with that word: only `passed` is green.

Exit 1, and nothing written, when --needs is not the list of that workflow's jobs.
"""

import json
import os
import sys

from release_planner import error, results
from release_planner.commands import check_results

HELP = "write what the restore test found out about the published files"
add_arguments = check_results.add_arguments


def run(args):
    try:
        if args.needs == "-":
            text = sys.stdin.read()
        else:
            with open(args.needs, encoding="utf-8") as fh:
                text = fh.read()
        found = results.of_restore(json.loads(text), args.run_url)
    except (OSError, ValueError) as exc:
        error("cannot read %s: %s" % (args.needs, exc))
        return 1
    check_results.write(args.dir, [found])
    print("### The restore test of %s\n\n%s" % (found["version"], results.table([found])))
    return 0
