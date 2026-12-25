# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether the candidate becomes the Latest release (k4all#254).

A candidate is a published release with a final name, newer than Latest, that
GitHub shows as a prerelease. Prints a report in Markdown, and with --output
writes one JSON object:

  action   promote | stay | nothing
  version  the candidate, or null
  latest   the Latest release now, or null when that could not be read
  latestGraph  the sha256 of the upgrade graph that nodes read now
  assets   {asset: sha256} of what was tested, only with `promote`
  results  [{check, result, run}] of the checks, only with `promote`; `of` is the
           release that was tested, when this one took it over
  red      why it stays a prerelease
  lines    what else there is to say

It is promoted when all of this holds: it is the only candidate and no newer final
release is published, releases.yaml on main lists it, does not block it, and says
what became of the ones before it (release_planner/candidates.py), its own upgrade
graph has every block of main, and every check of its class is green on the assets
that are published now (release_planner/promotion.py has the checks and the format
of a result). A release that took one of another class over needs the checks of
both. With nothing to promote, the Latest release is compared with the record of
its promotion.
--candidate asks for one release by its tag. What is no candidate is then
refused, and is not passed over in silence.

What else holds depends on --kind, what started the run:

  schedule  no minor: it waits for the maintainer. Nothing before 24 hours after
            its publication. Neither is red, also when a result is missing. No
            release that was promoted before and taken back, and nothing on
            another day than Thursday (UTC). With --candidate too
  dispatch  the maintainer asks for --candidate: none of these four rules
            holds, and every other one does
  dry-run   nothing will change: as a dispatch, but the 24 hours count. Without
            --candidate, what the schedule would do on Thursday

Exit 0 to promote. Exit 1 when a release stays, or when a fact or a result is
missing: a human is needed. Exit 3 when there is nothing to promote and nobody
has to act now, as when a minor or a new candidate waits; 2 is a wrong command
line.
A caller must use the exit code: the verdict of `--verdict FILE` is green for 0
and for 3.
"""

import json

from release_planner import REPO, error, promotion, verdict
from release_planner.facts import Facts

EXIT = {"promote": 0, "stay": 1, "nothing": 3}      # 2 is a wrong command line
HELP = "tell whether the candidate becomes the Latest release"


def add_arguments(parser):
    parser.add_argument("--facts", required=True, metavar="DIR",
                        help="the directory that promote-facts.sh wrote")
    parser.add_argument("--candidate", metavar="TAG", default="",
                        help="the release to promote; empty: the candidate that waits")
    parser.add_argument("--kind", required=True, choices=promotion.KINDS,
                        help="what started the run")
    parser.add_argument("--now", required=True, type=promotion.time_of, metavar="TIME",
                        help="the time, as 2026-12-31T07:37:00Z")
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the tree with releases.yaml (default: this one)")
    parser.add_argument("--output", metavar="FILE", help="also write the decision there")
    parser.add_argument("--verdict", metavar="FILE",
                        help="also write the verdict there, for the issue command")


def run(args):
    decision = promotion.decide(Facts(args.facts, args.now.date(), args.repo), args.candidate,
                                args.kind, args.now)
    sections = [promotion.section(decision)]
    print(verdict.markdown(sections))
    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            json.dump(decision, fh, indent=2)
            fh.write("\n")
    if args.verdict:
        verdict.write(args.verdict, "promotion", sections)
    for reason in decision["red"]:
        error(reason)
    return EXIT[decision["action"]]
