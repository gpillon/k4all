# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether a lab run has to start now for the candidate (k4all#259).

Reads the facts of promote-facts.sh, as `promote` does. Prints a report in
Markdown, and writes one JSON object to --output:

  start   whether to start one
  version the candidate, or null
  title   the title that GitHub gives that run, or null
  inputs  the inputs of lab.yaml for it, or null
  runs    [id] of the lab runs that are known already
  why     why, or why not

One starts for the candidate that the promotion would take, once its files have
no green lab test. A release that changes something about Cilium gets two, one after
the other: when the one with Calico is green, the one with Cilium starts. A class in
CONTROLS_FOR of lab_gate.py gets one more, the last: on three control planes. None starts:

  - while a lab run did not end yet that is for this release, or that does not
    say what it is for: also one that somebody started by hand, on any branch
  - when the test failed: the same files give the same answer, and a human reads
    it first
  - after two runs that a lab could have answered and that gave no answer: the
    lab broke off, somebody cancelled it, or it was green without a check that a
    release needs

A run that no lab took in 24 hours is none of these: the next one starts, as
long as the candidate waits.

Exit 0 to start one, 3 when there is nothing to start, and 1 when a fact is
missing: then nothing starts. 2 is a wrong command line.
"""

import json

from release_planner import REPO, error, lab_gate, promotion, verdict
from release_planner.facts import FactError, Facts

HELP = "tell whether a lab run has to start for the candidate"


def add_arguments(parser):
    parser.add_argument("--facts", required=True, metavar="DIR",
                        help="the directory that promote-facts.sh wrote")
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the tree with releases.yaml (default: this one)")
    parser.add_argument("--output", required=True, metavar="FILE", help="write the decision there")


def decide(facts):
    """The decision, as written to --output. FactError."""
    version, latest, kind, why = promotion.for_the_lab(facts)
    cni = None
    if not why:
        cni, why = lab_gate.due(facts, version, latest, kind)
    decision = {"start": bool(cni), "version": version, "title": None, "inputs": None, "runs": [],
                "why": why}
    if cni:
        inputs = lab_gate.inputs_of(kind, version, cni)
        decision.update(inputs=inputs, title=lab_gate.title_of(inputs), runs=[
            run["id"] for run in facts.json("%s/lab/runs.json" % version)])
    return decision


def run(args):
    red, decision = [], {"start": False}
    try:
        decision = decide(Facts(args.facts, None, args.repo))
    except FactError as exc:
        red = ["could not check: %s" % exc]
    lines = [] if red else [decision["why"]]
    if decision["start"]:
        lines.append("It runs: %s (%s)" % (decision["title"], ", ".join(
            "%s %s" % item for item in decision["inputs"].items() if item[0] in lab_gate.UNNAMED)))
    print(verdict.markdown([("Lab test of the candidate: %s" % (
        "nothing starts, a fact is missing" if red else
        "start one" if decision["start"] else "nothing to start"), red, lines)]))
    with open(args.output, "w", encoding="utf-8") as fh:
        json.dump(decision, fh, indent=2)
        fh.write("\n")
    for reason in red:
        error(reason)
    return 1 if red else 0 if decision["start"] else 3
