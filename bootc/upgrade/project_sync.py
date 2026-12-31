#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Keeps the public GitHub Project of k4all up to date, as far as that needs no decision.

    project_sync.py --dry-run     says what it would do
    project_sync.py               does it (.github/workflows/project.yaml)

It keeps no state: GitHub alone says what is missing, so a second run changes nothing.

1. An open issue or pull request of REPOS that is not in the Project comes in, with the
   values NEW. One that is there gets those of them that it does not have.
2. A closed one that was completed or merged for a release above the Latest one is "Ready to
   ship". Every other closed one is "Done".
3. The card "Release: k4all vX.Y.Z" is "Done" when that release, or a higher one, is Latest.

It writes nothing else, and it takes nothing out. An archived item stays as it is, so to archive
one is the way to keep it out: one that somebody deletes comes back while it is open.

It runs `gh`, with the key in GH_TOKEN, or with the login of whoever starts it.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time

OWNER, NUMBER = "gpillon", 7        # github.com/users/OWNER/projects/NUMBER
# the repositories, and their option in the field Component. The first one has the releases
REPOS = {"gpillon/k4all": "k4all", "gpillon/k4all-operator": "k4all-operator", "kalik1/cloister": "Cloister",
         "kalik1/hangar": "Hangar", "kalik1/cellar": "Cellar", "kalik1/cairn": "Cairn", "kalik1/galleria": "Galleria"}
SHIP, DONE = "Ready to ship", "Done"
NEW = {"Status": "Inbox", "Component": None, "Followed by": "Nobody"}       # None: the one of the repository
# every name that has to be in the Project
NAMES = {"Status": ["Inbox", SHIP, DONE], "Component": list(REPOS.values()), "Followed by": ["Nobody"], "Release": []}
CARD = re.compile(r"Release: k4all (v\d+\.\d+\.\d+)(?![\w-]|\.\d)")

TRIES, WAIT, PAUSE = 4, 60, 1       # requests, seconds after a refusal, seconds between two writes
BUSY = re.compile(r"secondary rate limit|HTTP 50[0234]|timed out", re.I)
NO_KEY = ("The secret K4ALL_PROJECT_TOKEN is not set, so the Project stays as it is. "
          "docs/release-automation.md says what it has to be.")
BAD_KEY = ("GitHub refuses the key. It has expired, or it may not write the Project. Make a new classic token of %s with the scope "
           "`project`, and put it into the secret K4ALL_PROJECT_TOKEN. On your own machine: gh auth refresh -s project" % OWNER)


class Stop(Exception):
    """A sentence for the person who reads the run."""


def call_gh(args, data=None):
    try:
        done = subprocess.run(["gh", *args], input=data, capture_output=True, text=True, timeout=90, check=False)
    except subprocess.TimeoutExpired:
        return 1, "", "timed out"
    return done.returncode, done.stdout, done.stderr


def one_line(text):
    return " ".join(text.split())[:300]


class Api:
    def __init__(self, gh):
        self.gh, self.failed = gh, []

    def ask(self, args, data=None):
        for _ in range(TRIES):
            code, out, err = self.gh(args, data)
            if code and re.search(r"HTTP 401|Bad credentials", out + err):
                raise Stop(BAD_KEY)
            if not (code and BUSY.search(err)):
                return code, out, err
            time.sleep(WAIT)        # each write here can be done twice
        raise Stop("GitHub is busy, or asks for a longer pause: %s. The next run goes on." % one_line(err))

    def graphql(self, query, partly=False, **variables):
        """The data of the answer. partly: an error of one part of it is kept in `failed`."""
        _, out, err = self.ask(["api", "graphql", "--input", "-"], json.dumps({"query": query, "variables": variables}))
        try:
            answer = json.loads(out)
        except ValueError:
            raise Stop("GitHub gave no answer that can be read: %s" % one_line(err or out)) from None
        errors = answer.get("errors") or []
        if any(error.get("type") in ("INSUFFICIENT_SCOPES", "FORBIDDEN") for error in errors):
            raise Stop(BAD_KEY)
        said = [one_line(error.get("message", "?")) for error in errors]
        if not answer.get("data") or said and not partly:
            raise Stop("GitHub refused: %s" % ("; ".join(said) or one_line(out)))
        self.failed += said
        return answer["data"]

    def pages(self, query, **variables):
        """All nodes of the list that the query names `list`."""
        after = None
        while True:
            [parent] = self.graphql(query, after=after, **variables).values()
            yield from parent["list"]["nodes"]
            if not parent["list"]["pageInfo"]["hasNextPage"]:
                return
            after = parent["list"]["pageInfo"]["endCursor"]

    def mutate(self, name, inputs, result):
        """The same mutation for each input, some of them in one request: their answers, None for one that failed."""
        kind = name[0].upper() + name[1:] + "Input!"
        for start in range(0, len(inputs), 20):
            part = {"i%d" % number: one for number, one in enumerate(inputs[start:start + 20])}
            time.sleep(PAUSE)
            data = self.graphql("mutation(%s) { %s }" % (
                ", ".join("$%s: %s" % (key, kind) for key in part),
                " ".join("m%s: %s(input: $%s) { %s }" % (key[1:], name, key, result) for key in part)), partly=True, **part)
            yield from (data.get("m" + key[1:]) for key in part)

    # --- what is there
    def latest(self):
        code, out, err = self.ask(["api", "repos/%s/releases/latest" % next(iter(REPOS)), "--jq", ".tag_name"])
        if code or not number(out.strip()):
            raise Stop("The Latest release cannot be read: %s" % one_line(err or out))
        return out.strip()

    def project(self):
        """The id of the Project, {field: its id}, and {(field, option): its id}."""
        project = self.graphql(
            "query($owner: String!, $number: Int!) { user(login: $owner) { projectV2(number: $number) { id fields(first: 100) { nodes { "
            "... on ProjectV2SingleSelectField { id name options { id name } } } } } } }", owner=OWNER, number=NUMBER)["user"]["projectV2"]
        fields = {field["name"]: field for field in project["fields"]["nodes"] if "options" in field}
        options = {(name, option["name"]): option["id"] for name, field in fields.items() for option in field["options"]}
        missing = ['field "%s"' % name for name in NAMES if name not in fields]
        missing += ['option "%s" in the field "%s"' % (option, name) for name, wanted in NAMES.items() if name in fields
                    for option in wanted if (name, option) not in options]
        if missing:
            raise Stop("The Project has no %s. Nothing was written. Give it the old name again, or change bootc/upgrade/project_sync.py."
                       % ", no ".join(missing))
        return project["id"], {name: field["id"] for name, field in fields.items()}, options

    def open_ones(self):
        for repo in REPOS:
            owner, name = repo.split("/")
            for kind in ("issues", "pullRequests"):
                yield from self.pages(
                    "query($owner: String!, $name: String!, $after: String) { repository(owner: $owner, name: $name) { list: %s(states: OPEN, "
                    "first: 100, after: $after) { pageInfo { hasNextPage endCursor } nodes { id number repository { nameWithOwner } } } } }"
                    % kind, owner=owner, name=name)

    def items(self, project):
        """Each item of the Project, with its values as {field: text or None}."""
        keys = {"f%d" % place: name for place, name in enumerate(NAMES)}
        values = " ".join('%s: fieldValueByName(name: "%s") { ... on ProjectV2ItemFieldSingleSelectValue { name } }' % pair for pair in keys.items())
        for item in self.pages(
                "query($project: ID!, $after: String) { node(id: $project) { ... on ProjectV2 { list: items(first: 100, after: $after, "
                "archivedStates: [ARCHIVED, NOT_ARCHIVED]) { pageInfo { hasNextPage endCursor } nodes { id isArchived content { __typename "
                "... on Issue { id number closed stateReason repository { nameWithOwner } } "
                "... on PullRequest { id number closed merged repository { nameWithOwner } } ... on DraftIssue { title } } %s } } } } }" % values,
                project=project):
            yield {"id": item["id"], "archived": item["isArchived"], "content": item["content"] or {},
                   "values": {name: (item[key] or {}).get("name") for key, name in keys.items()}}


# --- the rules
def number(version):
    found = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", version or "")
    return found and tuple(map(int, found.groups()))


def name_of(content):
    return "%s#%d" % (content["repository"]["nameWithOwner"], content["number"])


def missing_values(content, values):
    wanted = dict(NEW, Component=REPOS[content["repository"]["nameWithOwner"]])
    return {field: text for field, text in wanted.items() if not values.get(field)}


def closed_status(content, release, latest):
    finished = content.get("merged") or content.get("stateReason") == "COMPLETED"
    return SHIP if finished and number(release) and number(release) > number(latest) else DONE


def wanted_values(item, latest):
    """(the name of the item, {field: what it has to be}) of one that is in the Project."""
    content, values = item["content"], item["values"]
    card = CARD.match(content.get("title", ""))
    if item["archived"]:
        return "", {}
    if card:
        return card[0], {"Status": DONE} if number(card[1]) <= number(latest) else {}
    if content.get("repository", {}).get("nameWithOwner") not in REPOS:
        return "", {}
    wanted = missing_values(content, values)
    if content["closed"]:
        wanted["Status"] = closed_status(content, values["Release"], latest)
    return name_of(content), wanted


def sync(api, dry_run):
    latest = api.latest()
    print("Latest is %s." % latest)
    project, fields, options = api.project()
    open_ones = list(api.open_ones())       # before the items: one that comes in meanwhile is not taken for a new one
    items = list(api.items(project))
    there = {item["content"].get("id") for item in items}
    new = [content for content in open_ones if content["id"] not in there]
    done = 0

    changes = []        # (the item, its name, the field, the old text, the new text)
    for item in items:
        name, wanted = wanted_values(item, latest)
        changes += [(item["id"], name, field, item["values"][field], text) for field, text in wanted.items() if item["values"][field] != text]
    added = [{"item": {"id": None}}] * len(new) if dry_run else api.mutate(
        "addProjectV2ItemById", [{"projectId": project, "contentId": content["id"]} for content in new], "item { id }")
    for content, answer in zip(new, added):
        if answer:
            done += 1
            print("- %s: added" % name_of(content))
            changes += [(answer["item"]["id"], name_of(content), field, None, text) for field, text in missing_values(content, {}).items()]

    written = [True] * len(changes) if dry_run else api.mutate("updateProjectV2ItemFieldValue", [
        {"projectId": project, "itemId": item, "fieldId": fields[field], "value": {"singleSelectOptionId": options[field, text]}}
        for item, _, field, _, text in changes], "projectV2Item { id }")
    for (_, name, field, old, text), answer in zip(changes, written):
        if answer:
            done += 1
            print("- %s: %s: %s%s" % (name, field, "%s -> " % old if old else "", text))
    if api.failed:
        raise Stop("GitHub did not do %d of the changes: %s. The next run tries it again." % (len(api.failed), "; ".join(sorted(set(api.failed)))))
    print("Nothing to do." if not done else "Dry run: %d changes, and nothing was written." % done if dry_run else "%d changes." % done)


def main(argv=None, gh=call_gh, env=os.environ):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="say what it would do, and write nothing")
    args = parser.parse_args(argv)
    if env.get("GH_TOKEN") == "":       # GitHub gives a step an empty text for a secret that is not there
        print(NO_KEY)
        return int(env.get("GITHUB_EVENT_NAME") == "workflow_dispatch")     # somebody waits for this one
    try:
        sync(Api(gh), args.dry_run)
    except Stop as stop:
        print("STOP. %s" % stop)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
