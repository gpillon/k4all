# SPDX-License-Identifier: GPL-3.0-or-later
"""docs/release-automation.md says which workflow does what, when, and what it needs on
GitHub. Where a program can read the same thing, the page has to agree."""

import calendar
import os
import re

import pytest
import yaml

from conftest import REPO
from planner import UPGRADE
from test_lab_workflow import WORKFLOWS
from test_workflow_rights import RIGHTS

from release_planner import bot_owned

DOCS = {name: yaml.safe_load(text) for name, text in WORKFLOWS.items()}
with open(os.path.join(REPO, "docs", "release-automation.md"), encoding="utf-8") as fh:
    PAGE = fh.read()
ROWS = [line for line in PAGE.splitlines() if line.startswith("|")]
CRONS = sorted((name, entry["cron"]) for name, doc in DOCS.items()
               for entry in (doc.get("on", doc.get(True)) or {}).get("schedule") or [])
DAYS = {"0": "Sunday", "1": "Monday", "4": "Thursday"}


def row(name):
    """The one line of a table that is about this workflow, or "" without one."""
    return next((line for line in ROWS if line.startswith("| `%s` |" % name)), "")


def in_words(cron):
    """How the page says a schedule."""
    minute, hour, day, month, weekday = cron.split()
    if day != "*":
        assert (day, month, weekday) == ("2", "*", "*")
        return ["the 2nd of each month", "%02d:%02d" % (int(hour), int(minute))]
    if hour.startswith("*/"):
        return ["every %s hours at :%02d" % (hour[2:], int(minute))]
    months = [] if month == "*" else [calendar.month_name[int(each)] for each in month.split(",")]
    return ["every day" if weekday == "*" else DAYS[weekday], "%02d:%02d" % (int(hour), int(minute))] + months


def test_the_page_has_each_workflow():
    assert [name for name in DOCS if not row(name) and "`%s`" % name not in PAGE] == []


@pytest.mark.parametrize("name, cron", CRONS)
def test_the_page_has_the_time_of_each_schedule(name, cron):
    assert [words for words in in_words(cron) if words not in row(name)] == []


def test_the_page_names_the_checks_that_main_requires():
    [ruleset] = [line for line in ROWS if line.startswith("| Ruleset for `main` |")]
    assert set(re.findall(r"`([\w-]+)`", ruleset)) == {"main"} | set(bot_owned.REQUIRED)
    jobs = {job for name, doc in DOCS.items() if row(name).endswith("| yes |") for job in doc["jobs"]}
    assert set(bot_owned.REQUIRED) <= jobs


def test_the_page_names_each_environment_and_what_the_bot_needs():
    needs = set()
    for name, text in WORKFLOWS.items():
        needs |= set(re.findall(r"(?:secrets|vars)\.(K4ALL_\w+)", text))
        for job in DOCS[name]["jobs"].values():
            environment = job.get("environment")
            needs.add(environment["name"] if isinstance(environment, dict) else environment)
    assert len(needs) == 7 and [name for name in needs - {None} if "`%s`" % name not in PAGE] == []


def test_the_page_has_each_switch():
    with open(os.path.join(UPGRADE, "bump-policy.yaml"), encoding="utf-8") as fh:
        switches = {key for key, value in yaml.safe_load(fh).items() if isinstance(value, str)}
    table = PAGE.split("| Switch in `bump-policy.yaml` |")[1].split("\n\n")[0]
    assert switches and {name for line in table.splitlines() if line.startswith("| `")
                         for name in re.findall(r"`(\w+)`", line.rsplit("|", 2)[1])} == switches


def test_the_page_for_people_has_each_switch_too():
    with open(os.path.join(UPGRADE, "bump-policy.yaml"), encoding="utf-8") as fh:
        switches = [key for key, value in yaml.safe_load(fh).items() if isinstance(value, str)]
    with open(os.path.join(REPO, "docs/releasing.md"), encoding="utf-8") as fh:
        table = fh.read().split("| Switch | On | What it turns on |")[1].split("\n\n")[0]
    assert switches and [name for name in switches if "| `%s` |" % name not in table] == []


def test_the_page_has_each_job_that_may_write():
    table = PAGE.split("## Who may write")[1].split("\n## ")[0].splitlines()
    assert [where for where, rights in RIGHTS.items() if "write" in rights
            and not any(all("`%s`" % name in line for name in where) for line in table)] == []
