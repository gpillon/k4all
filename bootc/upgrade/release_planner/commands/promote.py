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
  results  [{check, result, run}] of the checks, only with `promote`
  lab      the lab test of the candidate, for a program that shows it, or null
           when there is no candidate or it is not known: {state, since, run,
           needsPerson, why, tests}. state is one of
             waiting     a test that it needs has no answer. That is no fault of
                         the release
             running     a lab tests it now
             red         a test failed
             green       every test that it needs passed
             not-needed  a release that changes only this needs no lab
           since is the day of its publication, run the page of the lab run that
           says so, or null. needsPerson: nothing goes on by itself. why is the
           reason for state, as it is in red or in lines, or null: every other one
           in red is not about the lab.
           tests: each test by itself, in the order in which they run, [{cni, state,
           run}]. cni is calico, or cilium for the second one of a release that
           changes something about Cilium
  approval the request for the maintainer's yes, or null when the schedule would not
           wait for one: {state, run, since, why, request}. state is one of
             not-yet     a check is red or missing, or it is not a day old. Or this run
                         was approved and promoted nothing: that is red
             due         the next run of approval.yaml asks
             waiting     run is the page where somebody can approve it, since a day
             rejected    on the day since, and nobody asks again for the same files.
                         That is a decision, and is not red. It is told in person
             not-set-up  nobody can be asked. It is red
           why is the reason in red, or null. request is what a click stands for
           (release_planner/approval.py), null while a check is red or missing
  look     {command, takenBack}: this release always waits for a person, or null. command: the
           yes, which promotes it. Either it does not come from main, as a patch of the stream
           before a given-up minor (release_planner/older_stream.py). Or it is the first one
           after releases that were taken back from Latest: takenBack has these, the oldest
           first, and is there only when that is the whole reason
  red      why it stays a prerelease
  person   why it waits for a person although nothing is broken: a rejected minor, or a
           patch with `look`, and each point to look at. It opens the issue of the promotion,
           as a red reason does
  lines    what else there is to say
  unseen   what nobody could see now, and is no fault of a release: which upgrade graph nodes
           download. Only there when it is so. The issue stays as it is then

It is promoted when all of this holds: it is the only candidate and no newer final
release is published, releases.yaml on main lists it, does not block it, and says
what became of the ones before it (release_planner/candidates.py), its own upgrade
graph has every block of main, and every check of its class is green on the assets
that are published now (release_planner/promotion.py has the checks and the format
of a result). With nothing to promote, the Latest release is compared with the
record of its promotion, and the graph that nodes download with the one of the
Latest release.
--candidate asks for one release by its tag. What is no candidate is then
refused, and is not passed over in silence.

What else holds depends on --kind, what started the run:

  schedule  no minor: it waits for the maintainer, and `approval` says for what.
            Nothing before 24 hours after its publication. Neither is red, also
            when a result is missing.
            No release that was promoted before and taken back, no patch with
            `look`, and nothing on another day than Thursday (UTC). With
            --candidate too
  dispatch  the maintainer asks for --candidate: none of these five rules
            holds, and every other one does
  approved  the job of approval.yaml, after the click: --candidate is promoted on
            any day when all of the above holds and it is what the request
            showed. Not one that was promoted before and taken back
  dry-run   nothing will change: as a dispatch, but the 24 hours count. Without
            --candidate, what the schedule would do on Thursday

Exit 0 to promote. Exit 1 when a release stays, or when a fact or a result is
missing: a human is needed. Exit 3 when there is nothing to promote and nothing is
broken, as when a minor, a new candidate or a patch with `look` waits; 2 is a
wrong command line.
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
        verdict.write(args.verdict, "promotion", sections, decision["person"],
                      decision.get("unseen", ()))
    for reason in decision["red"]:
        error(reason)
    return EXIT[decision["action"]]
