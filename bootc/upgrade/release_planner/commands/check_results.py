# SPDX-License-Identifier: GPL-3.0-or-later
"""Writes the check results of a build of a tag (k4all#254).

--needs is the file with toJSON(needs) of the job of build.yaml that ends the
build, or `-` for stdin. For each check of the release's class, and for lint and
unit tests, it writes DIR/CHECK.json, as release_planner/promotion.py says, and
prints a table for the summary of the run. A check that failed, was cancelled or
did not run has a result too, with that word, and with a reason when its workflow
has the output `reason`: only `passed` is green.

Exit 0 when the results are written, also the red ones. Exit 1, and nothing
written, when --needs is not the list of the build's jobs.
"""

import json
import os
import sys

from release_planner import error, results

HELP = "write what the build of a tag found out about the published files"


def add_arguments(parser):
    parser.add_argument("--needs", required=True, metavar="FILE")
    parser.add_argument("--run", dest="run_url", required=True, metavar="URL",
                        help="the run to look at")
    parser.add_argument("--dir", required=True, metavar="DIR")


def write(directory, found):
    """DIRECTORY/CHECK.json of each result."""
    os.makedirs(directory, exist_ok=True)
    for result in found:
        with open(os.path.join(directory, result["check"] + ".json"), "w",
                  encoding="utf-8") as fh:
            json.dump(result, fh, indent=2)
            fh.write("\n")


def run(args):
    try:
        if args.needs == "-":
            text = sys.stdin.read()
        else:
            with open(args.needs, encoding="utf-8") as fh:
                text = fh.read()
        found = results.of_build(json.loads(text), args.run_url)
    except (OSError, ValueError) as exc:
        error("cannot read %s: %s" % (args.needs, exc))
        return 1
    write(args.dir, found)
    print("### The checks of %s\n\n%s" % (found[0]["version"], results.table(found)))
    return 0
