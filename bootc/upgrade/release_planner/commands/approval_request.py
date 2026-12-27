# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether to ask the maintainer to approve the candidate (k4all#434).

Only a minor waits for a person, and only one whose every check is green, on the day
after its publication or later. That is what `promote --kind schedule` says on any
day, and this command asks it. Then nobody is asked when

  - the environment has no required reviewer, or nobody can tell: a job in it would
    run without a yes
  - a request for the same release, files, commit, results and Latest release waits
  - the last request for the same files was rejected. With --again, a person who
    starts the workflow, that counts no more

--output writes one JSON object:

  ask        true for exit 0
  candidate  the minor that waits, or null. Not null: the verdict is about it, and
             the issue of the promotion may have it
  request    what is asked for and shown (release_planner/approval.py), or null
  close      the ids of the runs that still wait for an answer that would change
             nothing: the candidate is blocked, replaced, red or Latest, or
             something of it changed. Never one that has its answer: it may be at
             work

--trial asks for the Latest release, to see a request that can promote nothing. It is
about no candidate and closes nothing.

Exit 0 to ask, 3 when nobody has to be asked, 1 when a fact is missing: then nothing is
asked and nothing closed. Exit 3 can come with a red verdict, for the issue: an
environment without protection is said there once, and not with a red run on each day.
A rejection is in the verdict too, and is not red (`person` of `promote`).
"""

import json

from release_planner import REPO, approval, error, promotion, verdict, warning
from release_planner.facts import FactError, Facts

HELP = "tell whether the maintainer has to be asked to approve the candidate"
ASK, NOBODY, UNREAD = 0, 3, 1
COULD_NOT = "could not check: "


def add_arguments(parser):
    parser.add_argument("--facts", required=True, metavar="DIR",
                        help="the directory that promote-facts.sh wrote")
    parser.add_argument("--now", required=True, type=promotion.time_of, metavar="TIME",
                        help="the time, as 2026-12-31T15:47:00Z")
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the tree with releases.yaml (default: this one)")
    how = parser.add_mutually_exclusive_group()
    how.add_argument("--again", action="store_true", help="ask also after a rejection")
    how.add_argument("--trial", action="store_true", help="ask for the Latest release")
    parser.add_argument("--output", required=True, metavar="FILE", help="write the decision there")
    parser.add_argument("--verdict", required=True, metavar="FILE",
                        help="write the verdict there, for the issue command")


def _trial(facts):
    """(the decision, the section of the verdict, its reasons for a person, what nobody
    could see)"""
    latest = promotion.the_latest(promotion.read_releases(facts)).tag
    why = approval.not_protected(facts)
    if why:
        raise FactError(why)
    request = approval.trial_of(latest, promotion.read_assets(facts, latest)[0])
    return {"ask": True, "candidate": None, "request": request, "close": []}, (
        "Approval: a trial", [], ["%s is the Latest release: the request can promote nothing" % latest]), [], []


def _candidate(facts, now, again):
    decision = promotion.decide(facts, "", promotion.SCHEDULE, now)
    found = decision["approval"]
    for reason in decision["red"]:
        if reason.startswith(COULD_NOT):
            raise FactError(reason.removeprefix(COULD_NOT))
    word, stays = found and found["state"], found and found["run"]
    if word == approval.REJECTED and again and found["request"]:
        word, stays = approval.DUE, None
        decision["person"].clear()
    ask = word == approval.DUE
    return {"ask": ask, "candidate": found and decision["version"],
            "request": found["request"] if ask else None,
            "close": [one.id for one in approval.requests(facts)
                      if one.state == approval.WAITING and one.answer is None and one.url != stays]}, \
        promotion.section(decision), decision["person"], decision.get("unseen", [])


def run(args):
    facts = Facts(args.facts, args.now.date(), args.repo)
    try:
        decision, section, person, unseen = _trial(facts) if args.trial else _candidate(
            facts, args.now, args.again)
        code = ASK if decision["ask"] else NOBODY
    except FactError as exc:
        decision = {"ask": False, "candidate": None, "request": None, "close": []}
        section, person, unseen = ("Approval: nobody is asked", [COULD_NOT + str(exc)], []), [], []
        code = UNREAD
    print(verdict.markdown([section]))
    with open(args.output, "w", encoding="utf-8") as fh:
        json.dump(decision, fh, indent=2)
        fh.write("\n")
    verdict.write(args.verdict, "promotion", [section], person, unseen)
    for reason in section[1]:
        if code == UNREAD:
            error(reason)
        else:
            warning("Approval", reason)
    return code
