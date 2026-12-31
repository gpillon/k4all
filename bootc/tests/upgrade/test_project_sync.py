# SPDX-License-Identifier: GPL-3.0-or-later
"""bootc/upgrade/project_sync.py keeps the public GitHub Project up to date, and
.github/workflows/project.yaml starts it. `gh` is a small GitHub in memory here."""

import copy
import json
import re

import pytest
import yaml

from planner import UPGRADE  # noqa: F401 - the directory of project_sync.py is in the path with it
from test_lab_workflow import WORKFLOWS
from test_workflow_rights import Context, value

import project_sync

OPTIONS = {"Status": ["Inbox", "Ready", "Waiting", "Ready to ship", "Done"], "Release": ["v2.8.1", "v2.8.2", "v2.8.10", "Later"],
           "Component": list(project_sync.REPOS.values()), "Followed by": ["Releases", "Nobody"]}
K4ALL, HANGAR = "gpillon/k4all", "kalik1/hangar"
FILLED = {"Component": "k4all", "Followed by": "Releases"}
COMPLETED, NOT_PLANNED = {"closed": True, "stateReason": "COMPLETED"}, {"closed": True, "stateReason": "NOT_PLANNED"}
MERGED, UNMERGED = {"closed": True, "merged": True}, {"closed": True, "merged": False}


class GitHub:
    """Takes the place of `gh`: the answers of the API, a page of 100 at most."""

    def __init__(self, latest="v2.8.1"):
        self.latest, self.contents, self.items, self.writes = latest, {}, [], []
        self.options = copy.deepcopy(OPTIONS)
        self.answers = []       # what the next requests get instead: (exit code, stdout, stderr)
        self.denied = {}        # a content or an item, and the type of the error of each write to it

    def content(self, repo, number, kind="Issue", **state):
        one = {"__typename": kind, "id": "C-%s-%s" % (repo, number), "number": number, "closed": False,
               "repository": {"nameWithOwner": repo}, **state}
        self.contents[one["id"]] = one
        return one

    def item(self, content, archived=False, **values):
        self.items.append({"id": "I%d" % len(self.items), "isArchived": archived, "content": content,
                           "values": {name.replace("_", " "): text for name, text in values.items()}})
        return self.items[-1]

    def card(self, title, **values):
        return self.item({"__typename": "DraftIssue", "title": title}, **values)

    def __call__(self, args, data=None):
        if self.answers:
            return self.answers.pop(0)
        if args == ["api", "repos/gpillon/k4all/releases/latest", "--jq", ".tag_name"]:
            return 0, self.latest + "\n", ""
        assert args == ["api", "graphql", "--input", "-"]
        query, given = (json.loads(data)[key] for key in ("query", "variables"))
        if query.startswith("mutation"):
            return self.write(query, given)
        return 0, json.dumps({"data": self.read(query, given)}), ""

    def read(self, query, given):
        if "projectV2(number: $number)" in query:
            assert given == {"owner": "gpillon", "number": 7}
            return {"user": {"projectV2": {"id": "P", "fields": {"nodes": [{"id": "title", "name": "Title"}] + [
                {"id": name, "name": name, "options": [{"id": "%s=%s" % (name, one), "name": one} for one in options]}
                for name, options in self.options.items()]}}}}
        if "items(" in query:
            assert "archivedStates: [ARCHIVED, NOT_ARCHIVED]" in query
            asked = dict(re.findall(r'(\w+): fieldValueByName\(name: "([^"]+)"\)', query))
            rows = [{**{key: one[key] for key in ("id", "isArchived", "content")}, **{
                key: {"name": one["values"][name]} if one["values"].get(name) else None for key, name in asked.items()}}
                for one in self.items]
            return {"node": {"list": self.page(rows, query, given)}}
        kind = {"issues": "Issue", "pullRequests": "PullRequest"}[re.search(r"list: (\w+)\(states: OPEN", query)[1]]
        return {"repository": {"list": self.page(
            [one for one in self.contents.values() if one["repository"]["nameWithOwner"] == given["owner"] + "/" + given["name"]
             and one["__typename"] == kind and not one["closed"]], query, given)}}

    @staticmethod
    def page(rows, query, given):
        size, start = int(re.search(r"first: (\d+), after: \$after", query)[1]), int(given["after"] or 0)
        assert size <= 100
        return {"nodes": copy.deepcopy(rows[start:start + size]),
                "pageInfo": {"hasNextPage": start + size < len(rows), "endCursor": str(start + size)}}

    def write(self, query, given):
        data, errors = {}, []
        for key, name in re.findall(r"(m\d+): (\w+)\(", query):
            wanted = given["i" + key[1:]]
            assert wanted.pop("projectId") == "P"
            kind = self.denied.get(wanted.get("contentId") or wanted.get("itemId"))
            if kind:
                data[key] = None
                errors.append({"type": kind, "message": "no\n::error::such luck"})
            elif name == "addProjectV2ItemById":
                self.writes.append(wanted["contentId"])
                data[key] = {"item": {"id": self.item(self.contents[wanted["contentId"]])["id"]}}
            else:
                assert name == "updateProjectV2ItemFieldValue"
                field, _, text = wanted["value"]["singleSelectOptionId"].partition("=")
                assert field == wanted["fieldId"] and text in self.options[field]
                [item] = [one for one in self.items if one["id"] == wanted["itemId"]]
                item["values"][field] = text
                self.writes.append((item["id"], field, text))
                data[key] = {"projectV2Item": {"id": item["id"]}}
        return int(bool(errors)), json.dumps({"data": data, **({"errors": errors} if errors else {})}), ""


@pytest.fixture
def github():
    return GitHub()


@pytest.fixture
def sleeps(monkeypatch):
    found = []
    monkeypatch.setattr(project_sync.time, "sleep", found.append)
    return found


@pytest.fixture
def sync(github, sleeps, capsys):
    """Runs the program: (exit code, the lines that it printed)."""
    def run(*args, **env):
        code = project_sync.main(list(args), gh=github, env=env)
        said = capsys.readouterr()
        assert said.err == ""       # all of it goes into the summary of the job
        return code, said.out.splitlines()
    return run


# --- new ones ---------------------------------------------------------------------------
def test_an_open_one_that_is_not_there_comes_in(github, sync):
    github.content(K4ALL, 5)
    github.content(HANGAR, 6, "PullRequest")
    github.content(K4ALL, 7, **COMPLETED)
    code, lines = sync()
    assert code == 0 and [one["values"] for one in github.items] == [
        {"Status": "Inbox", "Component": "k4all", "Followed by": "Nobody"},
        {"Status": "Inbox", "Component": "Hangar", "Followed by": "Nobody"}]
    assert "- gpillon/k4all#5: added" in lines and "- kalik1/hangar#6: Component: Hangar" in lines


def test_one_that_is_there_gets_only_what_is_missing(github, sync):
    item = github.item(github.content(K4ALL, 5), Status="Waiting", Followed_by="Releases", Release="v2.8.2")
    assert sync()[0] == 0
    assert github.writes == [(item["id"], "Component", "k4all")]


def test_what_is_of_another_repository_or_cannot_be_read_stays_as_it_is(github, sync):
    github.item(dict(github.content("somebody/else", 5), closed=True, stateReason="COMPLETED"))
    github.item(None)
    assert sync() == (0, ["Latest is v2.8.1.", "Nothing to do."])
    assert github.writes == []


def test_an_archived_one_stays_out(github, sync):
    github.item(github.content(K4ALL, 5), archived=True)
    github.card("Release: k4all v2.8.1", archived=True, Status="Waiting")
    assert sync()[0] == 0 and github.writes == []


def test_more_than_a_hundred_of_them(github, sync):
    for number in range(1, 131):
        github.content(K4ALL, number)
    for number in range(131, 261):
        github.item(github.content(K4ALL, number), Status="Ready", **FILLED)
    assert sync()[0] == 0
    assert len(github.items) == 260 and len(github.writes) == 130 * 4
    assert all(one["values"].keys() >= {"Status", "Component", "Followed by"} for one in github.items)


# --- closed ones ------------------------------------------------------------------------
@pytest.mark.parametrize("state, release, status", [
    (COMPLETED, "v2.8.2", "Ready to ship"),
    (MERGED, "v2.8.2", "Ready to ship"),
    (MERGED, "v2.8.10", "Ready to ship"),       # a number, not a text
    (MERGED, "v2.8.1", "Done"),
    (MERGED, "Later", "Done"),
    (MERGED, None, "Done"),
    (NOT_PLANNED, "v2.8.2", "Done"),
    (UNMERGED, "v2.8.2", "Done"),
])
@pytest.mark.parametrize("before", ["Done", "Ready to ship", "Waiting", None])
def test_a_closed_one_waits_for_its_release_or_is_done(github, sync, state, release, status, before):
    kind = "PullRequest" if "merged" in state else "Issue"
    item = github.item(github.content(K4ALL, 5, kind, **state), Status=before, Release=release, **FILLED)
    assert sync()[0] == 0
    assert item["values"]["Status"] == status and len(github.writes) == (before != status)


def test_it_is_done_when_its_release_is_latest(github, sync):
    item = github.item(github.content(K4ALL, 5, "PullRequest", **MERGED), Status="Done", Release="v2.8.2", **FILLED)
    assert "- gpillon/k4all#5: Status: Done -> Ready to ship" in sync()[1]
    github.latest = "v2.8.2"
    assert "- gpillon/k4all#5: Status: Ready to ship -> Done" in sync()[1]
    assert item["values"]["Status"] == "Done"


@pytest.mark.parametrize("status", OPTIONS["Status"])
def test_the_status_of_an_open_one_stays(github, sync, status):
    github.item(github.content(K4ALL, 5), Status=status, Release="v2.8.1", **FILLED)
    assert sync()[0] == 0 and github.writes == []


# --- the cards of the releases ------------------------------------------------------------
@pytest.mark.parametrize("title, done", [
    ("Release: k4all v2.8.1", True),
    ("Release: k4all v2.8.0", True),            # given up: a higher one is Latest
    ("Release: k4all v2.8.1 with Kubernetes 1.36", True),
    ("Release: k4all v2.8.2", False),
    ("Release: k4all v2.8.10", False),
    ("Release: k4all v2.8.1-rc.1", False),
    ("Release: k4all-operator v0.8.4", False),
    ("What comes after Release: k4all v2.8.1", False),
])
def test_the_card_of_a_release_is_done_when_it_is_latest(github, sync, title, done):
    card = github.card(title, Status="Waiting")
    assert sync()[0] == 0
    assert card["values"] == {"Status": "Done" if done else "Waiting"}


# --- the whole run --------------------------------------------------------------------------
@pytest.fixture
def work(github):
    """Something to do for each rule."""
    github.content(K4ALL, 5)
    github.item(github.content(K4ALL, 6), Status="Ready")
    github.item(github.content(K4ALL, 7, **COMPLETED), Status="Done", Release="v2.8.2", **FILLED)
    github.card("Release: k4all v2.8.1", Status="Waiting")
    return github


def test_a_second_run_changes_nothing(work, sync):
    assert sync()[1][-1] == "8 changes." and len(work.writes) == 8
    assert sync() == (0, ["Latest is v2.8.1.", "Nothing to do."])
    assert len(work.writes) == 8


def test_a_dry_run_says_the_same_and_writes_nothing(work, sync):
    code, lines = sync("--dry-run")
    assert code == 0 and work.writes == [] and lines.pop() == "Dry run: 8 changes, and nothing was written."
    assert sorted(lines) == sorted(sync()[1][:-1])


@pytest.mark.parametrize("field, option", [
    ("Status", "Inbox"), ("Status", "Ready to ship"), ("Status", "Done"), ("Component", "Hangar"), ("Followed by", "Nobody"),
    *((field, None) for field in OPTIONS)])
def test_a_missing_name_stops_it_before_the_first_write(work, sync, field, option):
    if option:
        work.options[field].remove(option)
    else:
        del work.options[field]
    code, lines = sync()
    assert code == 1 and work.writes == []
    assert lines[-1].startswith("STOP. The Project has no ") and '"%s"' % (option or field) in lines[-1]


def test_a_release_that_cannot_be_read_stops_it(work, sync):
    work.latest = "null"
    assert sync()[0] == 1 and work.writes == []


def test_what_github_does_not_do_makes_it_red_and_the_rest_is_done(work, sync):
    work.denied["C-gpillon/k4all-5"] = "UNPROCESSABLE"
    code, lines = sync()
    assert code == 1 and len(work.writes) == 4
    assert lines[-1] == "STOP. GitHub did not do 1 of the changes: no ::error::such luck. The next run tries it again."
    assert not any(line.startswith("::") or line == "- gpillon/k4all#5: added" for line in lines)


# --- the key ----------------------------------------------------------------------------------
KEY = "K4ALL_PROJECT_TOKEN"


LATEST = (0, "v2.8.1\n", "")


@pytest.mark.parametrize("answers", [
    [(1, '{"message": "Bad credentials", "status": "401"}', "gh: Bad credentials (HTTP 401)")],
    # without the scope the releases can be read, and the Project cannot
    [LATEST, (1, json.dumps({"errors": [{"type": "INSUFFICIENT_SCOPES", "message": "needs read:project"}]}), "gh: no")],
    [LATEST, (1, json.dumps({"data": {"user": None}, "errors": [{"type": "FORBIDDEN", "message": "not accessible"}]}), "gh: no")],
])
def test_a_refused_key_is_red_and_says_what_to_do(work, sync, answers):
    work.answers = answers
    code, [*_, line] = sync(GH_TOKEN="ghp_secret")
    assert code == 1 and line.startswith("STOP. GitHub refuses the key.")
    assert KEY in line and "ghp_secret" not in line and work.writes == []


def test_a_key_that_may_only_read_is_refused_too(work, sync):
    work.denied["C-gpillon/k4all-5"] = "INSUFFICIENT_SCOPES"
    code, lines = sync(GH_TOKEN="ghp_secret")
    assert code == 1 and lines[-1].startswith("STOP. GitHub refuses the key.")


@pytest.mark.parametrize("event, code", [("schedule", 0), ("workflow_run", 0), ("workflow_dispatch", 1)])
def test_without_a_key_only_a_run_by_hand_is_red(work, sync, event, code):
    work.answers = None     # nobody asks GitHub
    assert sync(GH_TOKEN="", GITHUB_EVENT_NAME=event)[0] == code
    assert work.writes == []


# --- a busy GitHub -----------------------------------------------------------------------------
@pytest.mark.parametrize("said", ["gh: You have exceeded a secondary rate limit. Please wait (HTTP 403)",
                                  "gh: HTTP 502", "timed out"])
def test_it_waits_and_asks_again(work, sync, sleeps, said):
    work.answers = [(1, "", said)] * 2
    assert sync()[0] == 0 and len(work.writes) == 8
    assert sleeps.count(60) == 2


def test_it_does_not_wait_for_ever(work, sync, sleeps):
    work.answers = [(1, "", "gh: You have exceeded a secondary rate limit")] * 99
    code, lines = sync()
    assert code == 1 and "next run" in lines[-1] and sum(sleeps) <= 300 and work.writes == []


# --- the workflow --------------------------------------------------------------------------------
WORKFLOW = yaml.safe_load(WORKFLOWS["project.yaml"])
[(NAME, JOB)] = WORKFLOW["jobs"].items()


def test_only_main_of_this_repository_starts_it():
    assert set(WORKFLOW[True]) == {"schedule", "workflow_run", "workflow_dispatch"}
    assert WORKFLOW[True]["workflow_run"]["workflows"] == ["Promotion", "Approval"]     # what makes a release Latest
    for repository, ref, works in ((K4ALL, "refs/heads/main", True), (K4ALL, "refs/heads/x", False),
                                   (K4ALL, "refs/tags/v2.8.1", False), ("somebody/k4all", "refs/heads/main", False)):
        assert value(JOB["if"], {"github": Context(repository=repository, ref=ref)}) is works
    assert WORKFLOW["permissions"] == {"contents": "read"} and "permissions" not in JOB


def test_only_the_step_of_the_program_has_the_key():
    [checkout, program] = JOB["steps"]
    assert checkout["with"] == {"ref": "${{ github.ref }}", "persist-credentials": False}
    assert program["env"]["GH_TOKEN"] == "${{ secrets.%s }}" % KEY
    assert WORKFLOWS["project.yaml"].count("secrets.") == 1 and "env" not in JOB and "env" not in WORKFLOW


def test_a_dry_run_is_one_and_takes_no_place_of_a_real_run():
    assert WORKFLOW[True]["workflow_dispatch"]["inputs"]["dry_run"]["default"] is True
    groups = []
    for inputs in ({"dry_run": True}, {"dry_run": False}, {}):      # {}: the clock, or the end of another run
        contexts = {"github": Context(ref="refs/heads/main"), "inputs": Context(inputs)}
        assert (value(JOB["steps"][1]["env"]["DRY_RUN"], contexts) == "--dry-run") is inputs.get("dry_run", False)
        groups.append(value(WORKFLOW["concurrency"]["group"], contexts))
    assert groups[0] != groups[1] == groups[2]
