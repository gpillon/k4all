# SPDX-License-Identifier: GPL-3.0-or-later
"""The public status pages of k4all's releases (k4all#394): what is released,
what comes next, what is open, and what the release automation does.

Writes the site to --output, from the facts alone:

    status.json   the state, for programs: codes and dates, no sentence
    history.json  the events of the releases, the updates and the decisions
                  (k4all#399), and where they and GitHub do not say the same
    index.html    the home page of k4all (home_html.py), with the release of today
    releases/     the status pages: index.html, the overview, made from status.json,
                  as releases.html, components.html and automation.html are;
                  history.html, made from both, as the page of each release is.
                  They load nothing
    *.html        the addresses that the pages of releases/ had before. They lead there

The home page is no part of the status. Without it, index.html leads to releases/.

It prints the condition of k4all, and always exits 0 when the files are there: a
fact that is missing is on the pages as "Not available".

Facts (status-facts.sh fetches them; no fact stops the others):

    releases.json    [{tagName, publishedAt, updatedAt, isDraft, isPrerelease, isLatest}];
                     updatedAt: when somebody changed it last, as a promotion does
    tags.json        the tags that begin with v
    workflows.json   [{path, state}]
    issues.json      the open ready-for-human issues, [{number, title, body, bot}];
                     bot: github-actions[bot] wrote it. Only those are the
                     questions of a track: anybody can write the marker line
    pulls.json       the open pull request of the cluster track, [{number, title,
                     draft, labels, changesAsked, committed, state, checks}].
                     committed: the time of its last commit; state: GitHub's
                     mergeable_state; checks: [{id, name, app, status,
                     conclusion, completed}]
    upstream.json    of fetch-upstream.py
    runs-KEY.json    {since, runs: [{id, created_at, event, status, conclusion}]};
                     KEY as in MACHINES of release_planner/status.py. A run of the
                     lab has "test" too, what its name says: {scenario, version
                     ("latest": the one of that day), fault (null: none), graph
                     (whether it had another upgrade graph), cni}, or null; and
                     "reached" when it failed: false when no lab took it, so it
                     tested nothing. The newest build of main that has a result
                     has "jobs" when it failed: the names of those that did,
                     or null: not known
    builds/TAG.json  the build of a release: {id, started, status, conclusion,
                     bot, jobs: [{name, status, conclusion}]}
    tags/TAG/...     the files with the pins of a release, at their own paths
    tags/TAG/fragments.json  the numbers of the change fragments in the tree of a
                     release: a cluster change that the newest one does not have waits
    titles.json      [{number, title}] of the pull requests with a change fragment on
                     main, the newest 40; title: null when it could not be read
    merged.json      the times at which these files changed on main, the newest
                     first, from a release that is older than all that users can
                     have; and merged/N/...: the files after the change number N.
                     An update that no release has waits since the oldest one of
                     them that has it
    previous.json    {"unread": ...} of the last status.json: what that page could
                     not read, and since when. A gap of a day is red
    advisories.json  of the last weekly check: {run, day, lines: what it says of
                     the security problems that it does not call red}

    cluster-waits.json  of the last run of the cluster track with a plan: {day, action,
                     waits: [why]}, or null when no run has one. Without it the page
                     does not know what the track waits for

    history/         of history-read.sh. Without it the pages say that the record of
                     the events is not available, and are complete without it

and three that need not be there. Without them the page is complete:

    promotion.json   what `promote` decides about the release that waits, for its
                     next Thursday (k4all#254): {action, version, red, lab: its
                     test in the lab (k4all#259), {state, run, needsPerson,
                     untested, why} or null}. Only
                     "promote" makes the page say when users get that release,
                     and only it knows that somebody changed the files of the
                     Latest one. Not known when the promotion runs without it
    candidate.json   the release on its way, from a program that knows:
                     {"version": "v2.8.1" or null, "step": building | testing |
                     lab (it is tested there now) | waiting,
                     "lab": whether it needs the lab, and at "waiting" that it
                     passed there (null: not known, and the page asks for it),
                     "stopped": null | build | tests | lab | no-lab | publish,
                     "run": the run to look at}.
                     Without it the page looks at the tags, their builds and the
                     runs of the lab
    choices.json     {item id: {accept, later, no, tests}} for orange items: the
                     link to a pull request, two links to a prefilled new
                     issue, and the checks [{name, conclusion}]. A button is
                     there only when its link is

The texts of an AI, "ai" at an item, are no fact: ai-texts.py puts them on the
pages afterwards.

The state has the items with their colours (release_planner/status.py has the
rules), the release that users have, the one on its way, the machines, and all
releases since v2.7.0, each with what its notes say. "inPreparation" has what is on main
and comes after the newest release (k4all#536): {cluster, node, minor}, each {changes:
[{number, title: the line of its fragment for people, else the one of the pull request}]
or null, more: how many are not listed}, and cluster also {merged,
updates: versions of components, or null; unread: the components whose versions are not
known; nextRun: of the job that prepares it; waits: {day, for: [...]}, what its last run
waited for}. null: not known. "unread" is for the next
page. "format" grows when a program that reads it would break.
"""

import json
import os

from release_planner import (REPO, history_doc, history_html, home_html, site, status, status_html,
                             status_texts, warning)
from release_planner.facts import Facts
from release_planner.policy import load_pinned, read_pin

HELP = "write the status page of the release automation"


def add_arguments(parser):
    parser.add_argument("--now", required=True, type=status.read_time,
                        metavar="YYYY-MM-DDTHH:MM:SSZ", help="when the facts were fetched")
    parser.add_argument("--facts", required=True, metavar="DIR",
                        help="the directory with the fetched facts")
    parser.add_argument("--output", required=True, metavar="DIR", help="where the site goes")
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the repository with the pins (default: this one)")


def kubernetes(state, facts):
    """The version of Kubernetes in the release of today, or None."""
    try:
        root = os.path.join(facts, "tags", state["latest"]["version"])
        return read_pin(load_pinned(lambda path: os.path.join(root, path)), "ARG KUBERNETES_VERSION")[0]
    except Exception:       # a file that could not be fetched. The home page goes without it
        return None


def run(args):
    facts = Facts(args.facts, args.now.date(), args.repo)
    state = status.State(facts, args.now).doc
    text = json.dumps(state, indent=1, ensure_ascii=False) + "\n"
    os.makedirs(args.output, exist_ok=True)
    # the pages are made from what others can read, and from nothing else
    state = json.loads(text)
    texts = status_texts.EN
    try:
        record = history_doc.document(facts, args.now)
        events = history_html.pages(state, record, texts)
    except Exception as exc:    # whatever is in the history, the other pages are there
        warning("Status page", "no page can be made of the history: %s: %s" % (type(exc).__name__, exc))
        record = history_doc.not_read(args.now)
        events = history_html.pages(state, record, texts)
    status_pages = {**status_html.pages(state, texts), **events}
    try:
        home = home_html.page(state, texts, kubernetes(state, args.facts))
    except Exception as exc:    # the status is there without it
        warning("Status page", "no home page can be made: %s: %s" % (type(exc).__name__, exc))
        home = site.forward(site.FOLDER + "/", "The releases of k4all")
    os.makedirs(os.path.join(args.output, site.FOLDER), exist_ok=True)
    for name, content in {
            "status.json": text, "history.json": json.dumps(record, indent=1, ensure_ascii=False) + "\n",
            **{name: site.forward(site.place(name), "This page has moved") for name in status_pages},
            "index.html": home,
            **{site.place(name): content for name, content in status_pages.items()}}.items():
        with open(os.path.join(args.output, name), "w", encoding="utf-8") as fh:
            fh.write(content)
    print("%s. %s" % (site.made_at(texts, args.now), status_html.answer(state, texts)))
    return 0
