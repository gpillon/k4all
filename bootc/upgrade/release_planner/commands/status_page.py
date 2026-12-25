# SPDX-License-Identifier: GPL-3.0-or-later
"""The status page of the release automation (k4all#394): what it is doing, in
plain words, and whether it needs the maintainer.

Writes two files to --output, from the facts alone:

    status.json   the state, for programs: codes and dates, no sentence
    index.html    the page, made from status.json. It loads nothing

It prints the answer to "does it need you?", and always exits 0 when the two
files are there: a fact that is missing is on the page as "not known".

Facts (status-facts.sh fetches them; no fact stops the others):

    releases.json    [{tagName, publishedAt, isDraft, isPrerelease, isLatest}]
    tags.json        the tags that begin with v
    workflows.json   [{path, state}]
    issues.json      the open ready-for-human issues, [{number, title, body}]
    pulls.json       the open pull request of the cluster track,
                     [{number, title, autoMerge, checks: [{name, conclusion}]}]
    upstream.json    of fetch-upstream.py
    runs-KEY.json    {since, runs: [{id, created_at, event, status, conclusion}]};
                     KEY as in MACHINES of release_planner/status.py
    builds/TAG.json  the build of a release: {id, status, conclusion, bot,
                     jobs: [{name, status, conclusion}]}
    tags/TAG/...     the files with the pins of a release, at their own paths

and three that nothing fetches yet. Without them the page is complete:

    candidate.json   the release on its way: {"version": "v2.8.1" or null,
                     "step": building | testing | lab | waiting,
                     "lab": whether it needs the lab (null: not known),
                     "stopped": null | build | tests | lab | no-lab | publish,
                     "run": the run to look at}.
                     Without it the page looks at the tags and their builds
    choices.json     {item id: {accept, later, no, tests}} for orange items: the
                     link to a pull request, two links to a prefilled new
                     issue, and the checks [{name, conclusion}]. A button is
                     there only when its link is
    ai.json          {item id: text} written by an AI. It is shown as that, it is
                     cut to a length, and it never changes a colour

The state has the items with their colours (release_planner/status.py has the
rules), the release that users have, the one on its way, the machines, and the
last releases. "format" grows when a program that reads it would break.
"""

import json
import os

from release_planner import REPO, site, status, status_html, status_texts
from release_planner.facts import Facts

HELP = "write the status page of the release automation"


def add_arguments(parser):
    parser.add_argument("--now", required=True, type=status.read_time,
                        metavar="YYYY-MM-DDTHH:MM:SSZ", help="when the facts were fetched")
    parser.add_argument("--facts", required=True, metavar="DIR",
                        help="the directory with the fetched facts")
    parser.add_argument("--output", required=True, metavar="DIR", help="where the site goes")
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the repository with the pins (default: this one)")


def run(args):
    state = status.State(Facts(args.facts, args.now.date(), args.repo), args.now).doc
    text = json.dumps(state, indent=1, ensure_ascii=False) + "\n"
    os.makedirs(args.output, exist_ok=True)
    # the page is made from what others can read, and from nothing else
    state = json.loads(text)
    texts = status_texts.EN
    for name, content in (("status.json", text), ("index.html", status_html.today(state, texts))):
        with open(os.path.join(args.output, name), "w", encoding="utf-8") as fh:
            fh.write(content)
    print("%s. %s %s" % (site.made_at(texts, args.now), texts["question"],
                         status_html.answer(state, texts)))
    return 0
