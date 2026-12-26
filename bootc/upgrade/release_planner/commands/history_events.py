# SPDX-License-Identifier: GPL-3.0-or-later
"""What happened to the releases, the updates and the decisions (k4all#399), as new
files for the branch that keeps the history: one for each event that it does not
have yet, in --output. release_planner/history.py has the format,
release_planner/history_events.py how an event is made. It changes nothing:
history-write.sh adds the files.

Facts (history-facts.sh fetches them; no fact stops the others):

    known.json      {"branch": whether the branch is there}. Without it nobody knows
                    what the history has, and nothing is written
    known/          the files of the branch
    releases.json   [{tag, published, draft, prerelease, latest, records: [{name,
                    created, run}]}]; records: the assets that a promotion left
                    (k4all#254), and the number of its run or null
    tags.json       {tag: its commit}
    builds/TAG.json [{id, attempt, ended, status, conclusion, by, jobs: [{name,
                    conclusion}]}]: each attempt of the build that the push of the
                    tag started; by: bot or person. []: GitHub has none any more
    lab.json        [{id, attempt, created, ended, status, conclusion, reached,
                    test}] of the runs of the lab on main; test: what its name says,
                    {scenario, version (latest: the newest one, not known
                    which), network, graph, fault} or null; reached: false when no lab took it
    runs-JOB.json   {complete: whether these are all of them, runs: [{id, created,
                    ended, event, conclusion}]} on main; JOB as in MACHINES of
                    status.py, or `approval`: the runs in which somebody approved
                    a release
    tickets.json    [{number, opened, closed, closedBy, body, first, main}]: the
                    tickets that the bot wrote for its tracks. closedBy: bot, person or
                    null; first: the text that it was opened with, or null: not known;
                    main: whether a run of main opened it, null: too old to ask
    declined.json   [{number, closed, by, title}]: the pull requests of the bot that
                    were closed and not merged
    changes.json    [{commit, time, pull: {number, by, author} or null}]: the merges
                    into main that touched one of the files with the pins and the
                    decisions; by: who merged it, author: who opened it. The files
                    before and after it are in changes/N/before and changes/N/after,
                    with bump-policy.yaml, which says where the pins were

A fact that is missing is a warning: its events are found by the next run. Exit 1
only when it is not known what the history has.
"""

from release_planner import REPO, error, history, history_events, history_files, status, warning
from release_planner.facts import FactError, Facts

HELP = "find the events that the history does not have yet"


def add_arguments(parser):
    parser.add_argument("--now", required=True, type=status.read_time,
                        metavar="YYYY-MM-DDTHH:MM:SSZ", help="when the facts were fetched")
    parser.add_argument("--facts", required=True, metavar="DIR",
                        help="the directory with the fetched facts")
    parser.add_argument("--output", required=True, metavar="DIR", help="where the new files go")
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the repository with the policy and the graph (default: this one)")


def run(args):
    facts = Facts(args.facts, args.now.date(), args.repo)
    try:
        there = facts.json("known.json")["branch"]
    except (FactError, KeyError, TypeError) as exc:
        error("nobody knows what the history has: %s" % exc)
        return 1
    known = history_files.events("%s/known" % args.facts) if there else []
    found = history_events.Events(facts, args.now, known)
    events = found.new()
    history_files.write(args.output, {history.path_of(event["id"]): history.write(event)
                                      for event in events})
    print("The history has %d events, and %d are new.\n" % (len(known), len(events)))
    for event in events:
        print("- %s  %s" % (event["time"], event["id"]))
    for name, why in found.missing:
        warning("History", "not known now: %s: %s" % (name, why))
    return 0
