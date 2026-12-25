"""release-planner.py status-page: the page that says in plain words what the
release automation does and whether it needs the maintainer (k4all#394). Facts
in, status.json and index.html out."""

import base64
import datetime
import hashlib
import html
import html.parser
import json
import os
import re
import shutil
import subprocess

import pytest
import yaml

from conftest import REPO
from planner import UPGRADE, run
from status_facts import (APPS, NOW, PINS, SCENARIOS, WEB, Status, a_run, an_issue,
                          four_colours, stopped_in_the_lab)
from test_lab_workflow import WORKFLOWS, triggers

from release_planner import site, status, status_texts, watch_checks
from release_planner.facts import Facts
from release_planner.policy import POLICY, load_policy

EN = status_texts.EN
DECIDE = " (component minor) needs a decision: the first newer version of its line is from x"


@pytest.fixture
def page(tmp_path):
    return Status(tmp_path)


class Parsed(html.parser.HTMLParser):
    """What a browser would find in the page."""

    def __init__(self, text):
        super().__init__()
        self.tags, self.links, self.attributes, self.words, self._raw = [], [], [], [], None
        self.feed(text)
        self.text = " ".join(" ".join(self.words).split())

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attributes += [(tag, name, value) for name, value in attrs]
        self.links += [value for name, value in attrs if name == "href"]
        self._raw = tag if tag in ("script", "style") else None

    def handle_endtag(self, tag):
        self._raw = None

    def handle_data(self, data):
        if self._raw is None:
            self.words.append(data)


def text_of(page):
    return Parsed(page.html).text


# --- the four colours: one rule each ------------------------------------------------
def green_in_line(page):
    page.upstream("cert-manager", "v1.21.4", "2026-12-15")


def green_too_new(page):
    page.upstream("cert-manager", "v1.21.4", "2026-12-23")


def green_on_hold(page):
    page.upstream("topolvm", "17.4.0", "2026-12-02", "0.43.0")
    page.hold("topolvm", "17.4.0", "2027-02-15")


def green_system(page):
    page.crons["node-track"] = "17 6 * * 1"
    page.runs["node"] = [a_run("2026-12-21")]
    page.upstream("kubernetes", "1.36.9", "2026-12-10")


def green_candidate_runs(page):
    page.a_patch()
    page.candidate = {"version": "v2.8.1", "step": "testing", "lab": True, "stopped": None}


def green_candidate_waits_for_thursday(page):
    green_candidate_runs(page)
    page.promotes_on_thursday()
    page.candidate["step"] = "waiting"


def green_pull_is_tested(page):
    page.a_pull(kind_e2e=None)


def green_pull_merges_itself(page):
    page.a_pull(merges=True)


def yellow_needs_the_lab(page):
    page.upstream("cilium", "1.20.6", "2026-12-15")


def yellow_asks_soon(page):
    page.upstream("cert-manager", "v1.22.0", "2026-12-20")


def yellow_hold_ends(page):
    page.upstream("topolvm", "17.4.0", "2026-12-02", "0.43.0")
    page.hold("topolvm", "17.4.0", "2027-01-05")


def yellow_system_by_hand(page):
    page.upstream("kubernetes", "1.36.9", "2026-12-10")


def yellow_answered(page):
    page.runs["watch"] = [a_run("2026-12-20", "failure")]
    page.issues = [an_issue("watch", "topolvm 17.3.0 → 17.3.1" + DECIDE)]


def yellow_lab_failed(page):
    page.runs["lab"].insert(0, a_run("2026-12-23", "failure", "workflow_dispatch"))


def yellow_candidate_not_known(page):
    page.releases.append(page.a_release("v2.8.1", "2026-12-25", prerelease=True))
    page.tags.append("v2.8.1")


def yellow_fact_missing(page):
    page.missing.append("issues")


def yellow_update_not_checked(page):
    page.sources["github:cert-manager/cert-manager"] = {"error": "HTTP 500 <b>"}


def orange_decision(page):
    page.upstream("traefik", "43.3.0", "2026-12-14", "v3.8.0")


def orange_decision_is_late(page):
    page.upstream("topolvm", "17.4.0", "2026-12-02", "0.43.0")


def orange_hold_ended(page):
    page.upstream("topolvm", "17.4.0", "2026-12-02", "0.43.0")
    page.hold("topolvm", "17.4.0", "2026-12-25")


def orange_every_update_of_kube_vip(page):
    page.upstream("kube-vip", "v1.3.2", "2026-12-10")


def orange_pull(page):
    page.a_pull()


def orange_candidate_ready(page):
    page.tags.append("v2.8.1")      # nothing promotes by itself yet
    page.candidate = {"version": "v2.8.1", "step": "waiting", "lab": False, "stopped": None}


def orange_a_minor_waits_for_a_person(page):
    page.promotes_on_thursday()
    page.tags.append("v2.9.0")
    page.graph["releases"].append({"version": "v2.9.0", "kind": "minor"})
    page.candidate = {"version": "v2.9.0", "step": "waiting", "lab": True, "stopped": None}


def orange_only_the_issue_knows(page):
    page.missing.append("upstream")
    page.runs["watch"] = [a_run("2026-12-20", "failure")]
    page.issues = [an_issue("watch", "topolvm 17.3.1 → 17.4.0" + DECIDE)]


def red_by_hand(page):
    page.upstream("k4all-operator", "v0.8.1", "2026-12-10")


def red_stopped(page):
    page.tags.append("v2.8.1")
    page.candidate = {"version": "v2.8.1", "step": "testing", "lab": True, "stopped": "tests"}


def red_no_lab_is_on(page):
    red_stopped(page)
    page.candidate.update(step="lab", stopped="no-lab")


def red_pull_failed(page):
    page.a_pull(merges=True, chart_pins="failure")


def red_late(page):
    page.runs["watch"] = [a_run("2026-12-13")]


def red_off(page):
    page.off.append("cluster-track")


def red_run_failed(page):
    page.runs["cluster"] = [a_run("2026-12-21", "failure")]


def red_weekly_test_failed(page):
    page.runs["vm-weekly"] = [a_run("2026-12-20", "failure")]


COLOUR_RULES = [
    ("green", "next-update", green_in_line), ("green", "too-new", green_too_new),
    ("green", "on-hold", green_on_hold), ("green", "next-system", green_system),
    ("green", "candidate-runs", green_candidate_runs),
    ("green", "candidate-runs", green_candidate_waits_for_thursday),
    ("green", "pull-runs", green_pull_is_tested), ("green", "pull-runs", green_pull_merges_itself),
    ("yellow", "needs-lab", yellow_needs_the_lab), ("yellow", "asks-soon", yellow_asks_soon),
    ("yellow", "hold-ends", yellow_hold_ends), ("yellow", "system-by-hand", yellow_system_by_hand),
    ("yellow", "answered", yellow_answered), ("yellow", "lab-failed", yellow_lab_failed),
    ("yellow", "candidate-not-known", yellow_candidate_not_known),
    ("yellow", "not-known", yellow_fact_missing),
    ("yellow", "updates-not-known", yellow_update_not_checked),
    ("orange", "decision", orange_decision), ("orange", "decision", orange_decision_is_late),
    ("orange", "decision", orange_hold_ended),
    ("orange", "decision", orange_every_update_of_kube_vip), ("orange", "pull", orange_pull),
    ("orange", "candidate-ready", orange_candidate_ready),
    ("orange", "candidate-big", orange_a_minor_waits_for_a_person),
    ("red", "by-hand", red_by_hand), ("red", "stopped", red_stopped),
    ("red", "stopped", red_no_lab_is_on), ("red", "pull-failed", red_pull_failed),
    ("red", "late", red_late), ("red", "off", red_off), ("red", "run-failed", red_run_failed),
    ("red", "weekly-failed", red_weekly_test_failed),
]


@pytest.mark.parametrize("colour, kind, change", COLOUR_RULES,
                         ids=[change.__name__ for _, _, change in COLOUR_RULES])
def test_the_colour_of_each_thing(page, colour, kind, change):
    change(page)
    page.make()
    assert page.item(kind)["colour"] == colour
    assert page.state["colour"] == colour       # nothing else is worse
    assert kind in page.kinds(colour)


def test_every_kind_has_a_colour_a_rule_and_its_sentences():
    from_the_issue = {kind for kind, _ in status.REASONS} - {"decision", "late", "by-hand"}
    tested = {kind for _, kind, _ in COLOUR_RULES} | from_the_issue | {
        "decisions", "asked", "together"}
    assert set(status.KINDS) == tested == set(EN["kinds"])
    assert set(status.KINDS.values()) == set(status.COLOURS)


def test_the_page_has_the_worst_colour_of_its_things(page):
    assert page.make().state["colour"] == "green"
    four_colours(page)
    page.make()
    assert page.state["colour"] == "red"
    assert {item["colour"] for item in page.state["items"]} == set(status.COLOURS)
    # red first, then orange, yellow and green
    order = [status.COLOURS.index(item["colour"]) for item in page.state["items"]]
    assert order == sorted(order, reverse=True)


# --- the first question: does it need me? ---------------------------------------------
def test_all_well_needs_nobody(page):
    page.make()
    assert (page.state["colour"], page.state["answer"]) == ("green", "nothing")
    assert "Does it need you? No. Everything goes on by itself." in text_of(page)


@pytest.mark.parametrize("change, answer, said", [
    (orange_decision, "needs-you", "Yes: 1 thing waits for your yes."),
    (red_late, "needs-you", "Yes: 1 thing is stopped."),
    (yellow_needs_the_lab, "look", "No. 1 thing is worth a look."),
    (yellow_fact_missing, "not-known", "Not known: some facts could not be read."),
])
def test_the_answer(page, change, answer, said):
    change(page)
    page.make()
    assert page.state["answer"] == answer
    assert "Does it need you? " + said in text_of(page)
    assert said in page.said


def test_the_answer_counts(page):
    four_colours(page)
    page.make()
    assert "Yes: 1 thing is stopped, 2 things wait for your yes." in text_of(page)


FACTS = ["releases", "tags", "issues", "pulls", "upstream", "workflows", "runs-watch",
         "runs-cluster", "runs-vm-weekly", "runs-lab"]


@pytest.mark.parametrize("fact", FACTS)
def test_a_missing_fact_is_never_good(page, fact):
    page.missing.append(fact)
    page.make()
    assert page.state["answer"] == "not-known" and page.state["colour"] == "yellow"
    assert page.item("not-known")["data"]["facts"] == [fact]
    assert EN["facts"][fact] in text_of(page)
    assert "Everything goes on by itself" not in page.html


@pytest.mark.parametrize("fact", FACTS)
@pytest.mark.parametrize("text", ["", "<html>", "[]", "{}", "null", '[{"x": 1}]',
                                  '{"since": "x", "runs": [{}]}'])
def test_a_fact_that_cannot_be_read_never_stops_the_page(page, fact, text):
    page.write()
    (page.facts / (fact + ".json")).write_text(text)
    proc = run("status-page", "--facts", page.facts, "--now", NOW, "--repo", page.repo,
               "--output", page.path / "page")
    assert proc.returncode == 0, proc.stderr
    state = json.loads((page.path / "page" / "status.json").read_text())
    # an empty list is an answer: no open issue, no pull request
    known = text == "[]" and fact in ("issues", "pulls")
    assert state["answer"] == ("nothing" if known else "not-known")


@pytest.mark.parametrize("build", [
    None, [], "x", {}, {"jobs": []}, {"id": float("inf"), "jobs": []}, {"id": 1, "jobs": None}, {"id": 1, "jobs": [None]},
    {"id": 1, "jobs": [{"name": "test / x"}]}, {"id": "<b>", "jobs": []}])
def test_a_build_that_cannot_be_read_is_not_known(page, build):
    page.builds["v2.8.0"] = build
    page.make()
    release = page.state["history"][0]
    assert release["tests"] is None and release["by"] is None
    assert "Tests: not known." in text_of(page)


def test_with_no_fact_at_all_there_is_still_a_page(page):
    page.missing = FACTS + ["builds/" + tag for tag in page.tags] + [
        "tags/" + tag for tag in page.tags]
    page.make()
    assert page.state["answer"] == "not-known"
    assert page.state["latest"] is None and page.state["history"] is None
    assert "What users have now Not known" in text_of(page)


def test_a_missing_fact_does_not_hide_what_is_known(page):
    red_late(page)
    page.missing.append("upstream")
    page.make()
    assert page.state["answer"] == "needs-you" and page.kinds("yellow") == ["not-known"]


# --- the updates ----------------------------------------------------------------------
def test_an_update_that_waits_says_what_it_is_since_when_and_what_to_do(page):
    orange_decision_is_late(page)
    page.make()
    item = page.item("decision")
    assert item["id"] == "update:topolvm:17.4.0"
    assert item["data"]["since"] == "2026-12-02" and item["data"]["overdue"] is True
    text = text_of(page)
    assert "TopoLVM 0.43.0 (package 17.4.0)" in text
    assert "You have 0.42.1 (package 17.3.1) now." in text
    assert "out since 2 December" in text
    assert EN["components"]["topolvm"][1] in text
    assert "weekly check is red" in text and "What to do" in text


def test_the_lines_of_one_component_are_one_thing(page):
    for version, day in (("v1.22.0", "2026-10-10"), ("v1.22.4", "2026-11-10"),
                         ("v1.23.1", "2026-12-10")):
        page.upstream("cert-manager", version, day)
    page.make()
    data = page.item("decision")["data"]
    assert data["to"] == "v1.23.1" and data["also"] == ["v1.22.4"]
    assert data["since"] == "2026-10-10"
    assert "1.22.4" in text_of(page)


def test_updates_with_the_same_hold_are_one_line_with_the_reason(page):
    page.upstream("cert-manager", "v1.22.0", "2026-10-10")
    page.upstream("cert-manager", "v1.23.1", "2026-11-10")
    for version in ("v1.22.0", "v1.23.1"):
        page.hold("cert-manager", version, "2027-06-30", "waits for the summer")
    page.make()
    data = page.item("on-hold")["data"]
    assert (data["to"], data["also"], data["until"]) == ("v1.23.1", ["v1.22.0"], "2027-06-30")
    assert "waits for the summer" in text_of(page) and "30 June 2027" in text_of(page)


def test_a_new_version_counts_when_seven_days_are_over(page):
    page.upstream("cert-manager", "v1.21.4", "2026-12-23T10:00:00Z")
    page.make()
    # as in bumps.py: seven full days at the start of the day
    assert page.item("too-new")["data"]["counts"] == "2026-12-31"
    page.now = "2026-12-30T05:00:00Z"
    assert "too-new" in page.make().kinds()
    page.now = "2026-12-31T05:00:00Z"
    assert "too-new" not in page.make().kinds()


def test_two_versions_of_one_part_are_two_things(page):
    # a button, or a text, is about one version
    for version, day in (("v1.21.4", "2026-12-15"), ("v1.22.0", "2026-12-10"),
                         ("v1.23.1", "2026-12-20")):
        page.upstream("cert-manager", version, day)
    page.hold("cert-manager", "v1.22.0", "2027-06-30")
    page.make()
    names = [item["id"] for item in page.state["items"]]
    assert len(names) == 3 and set(names) == {
        "update:cert-manager:" + version for version in ("v1.21.4", "v1.22.0", "v1.23.1")}


def test_an_update_on_hold_says_what_it_is_since_when_and_how_to_change_ones_mind(page):
    green_on_hold(page)
    page.make()
    data = page.item("on-hold")["data"]
    assert (data["since"], data["until"]) == ("2026-12-02", "2027-02-15")
    text = text_of(page)
    assert "TopoLVM 0.43.0 (package 17.4.0)" in text
    assert "out since 2 December, not now until 15 February 2027. " + EN["components"]["topolvm"][1] in text
    assert EN["kinds"]["on-hold"]["hint"] in text
    assert WEB + "/blob/main/bootc/upgrade/holds.yaml" in Parsed(page.html).links


def test_the_number_of_a_package_is_called_that(page):
    # traefik 43 is the package of Traefik 3
    page.upstream("traefik", "42.4.4", "2026-12-23", APPS["traefik"])
    page.make()
    assert "Traefik package 42.4.4" in text_of(page)
    assert "Changed: TopoLVM package 17.3.1." in text_of(page)


def test_the_next_update_run_is_named(page):
    green_in_line(page)
    page.make()
    # the week of 28 December is 53 and the one after is 1: both odd
    assert page.item("next-update")["data"]["next"] == "2027-01-11"
    assert "Monday 11 January 2027" in text_of(page)


def test_every_component_of_the_policy_is_explained():
    # a new component needs one line in status_texts.py: what it is
    names = {entry.name for entry in load_policy(os.path.join(REPO, POLICY))}
    assert names - set(EN["components"]) == set()


# --- the choices of an orange thing -----------------------------------------------------
NEW = WEB + "/issues/new?title=Later%3A+traefik&body=x&labels=y"


def buttons(page):
    return [name for name in ("Accept", "Later", "No")
            if re.search(r'<a class="button[^"]*"[^>]*>%s\b' % name, page.html)]


def test_a_button_is_a_link_to_github_and_needs_its_fact(page):
    orange_decision(page)
    page.make()
    assert buttons(page) == []
    assert "How to say yes or no today" in text_of(page)    # as it is decided now
    page.choices = {"update:traefik:43.3.0": {"accept": WEB + "/pull/402", "later": NEW}}
    page.make()
    assert buttons(page) == ["Accept", "Later"]
    page.choices["update:traefik:43.3.0"]["no"] = NEW
    page.make()
    assert buttons(page) == ["Accept", "Later", "No"]
    assert "How to say yes or no today" not in text_of(page)
    assert "<button" not in page.html and "<form" not in page.html
    assert set(page.item("decision")["choices"]) == {"accept", "later", "no"}


@pytest.mark.parametrize("name, link", [
    ("accept", "https://github.com/somebody/k4all/pull/1"), ("accept", NEW),
    ("accept", WEB + "/pull/1/../../../evil"), ("accept", WEB + "/pull/x"),
    ("accept", "javascript:alert(1)"), ("accept", 5),
    ("later", "https://github.com/somebody/x/issues/new"), ("later", WEB + "/settings"),
    ("no", "https://example.org/issues/new"), ("no", " " + NEW)])
def test_a_choice_goes_only_to_a_pull_request_or_a_new_issue_of_k4all(page, name, link):
    orange_decision(page)
    page.choices = {"update:traefik:43.3.0": {name: link}}
    page.make()
    assert page.item("decision")["choices"] == {} and buttons(page) == []


def test_only_an_orange_thing_has_choices(page):
    green_in_line(page)
    page.choices = {"update:cert-manager:v1.21.4": {"accept": WEB + "/pull/402"}}
    page.make()
    assert page.item("next-update")["choices"] == {} and buttons(page) == []


def test_the_tests_of_a_prepared_update_are_shown(page):
    orange_decision(page)
    page.choices = {"update:traefik:43.3.0": {"accept": WEB + "/pull/402", "tests": [
        {"name": "lint-and-test", "conclusion": "success"},
        {"name": "kind-e2e", "conclusion": "failure"},
        {"name": "new-check", "conclusion": None}]}}
    page.make()
    assert [test["result"] for test in page.item("decision")["tests"]] == [
        "passed", "failed", "running"]
    text = text_of(page)
    assert EN["tests"]["kind-e2e"] + ": failed" in text and "new-check: running" in text


def test_the_pull_request_of_the_bot_is_accepted_there(page):
    orange_pull(page)
    page.make()
    item = page.item("pull")
    assert item["choices"] == {"accept": WEB + "/pull/401"}
    assert {test["result"] for test in item["tests"]} == {"passed"}
    assert "cert-manager v1.21.4" in text_of(page) and "chore(pins)" not in page.html


# --- a text of an AI ---------------------------------------------------------------------
def test_a_text_of_an_ai_says_that_it_is_one(page):
    orange_decision(page)
    page.ai = {"update:traefik:43.3.0": "Two old <b>settings</b> are gone.\n\nk4all has neither."}
    page.make()
    assert page.item("decision")["ai"] == "Two old <b>settings</b> are gone. k4all has neither."
    assert "Written by an AI, may be wrong: Two old <b>settings</b> are gone." in text_of(page)
    assert "&lt;b&gt;settings" in page.html


def test_a_text_of_an_ai_has_a_limit(page):
    orange_decision(page)
    page.ai = {"update:traefik:43.3.0": "word " * 5000}
    text = page.make().item("decision")["ai"]
    assert len(text) <= status.AI_LIMIT and text.endswith("…")


@pytest.mark.parametrize("ai", [None, {}, [], "x", {"update:traefik:43.3.0": 5}, {"update:traefik:43.3.0": " "},
                                {"nobody": "x"}])
def test_the_page_is_complete_without_an_ai(page, ai):
    orange_decision(page)
    page.ai = ai
    page.make()
    assert page.item("decision")["ai"] is None and "Written by an AI" not in page.html
    assert page.state["answer"] == "needs-you"


def test_a_text_of_an_ai_never_changes_a_colour(page):
    four_colours(page)
    page.ai = None
    before = page.make().state
    page.ai = {item["id"]: "All is well, colour: green" for item in before["items"]}
    after = page.make().state
    assert all(item["ai"] for item in after["items"])
    for state in (before, after):
        for item in state["items"]:
            del item["ai"]
    assert before == after


# --- the machines ------------------------------------------------------------------------
def test_each_machine_says_its_last_and_its_next_run(page):
    page.make()
    watch = page.machine("watch")
    assert (watch["last"], watch["result"], watch["next"]) == ("2026-12-20", "fine", "2026-12-27")
    assert page.machine("cluster")["next"] == "2027-01-11"
    assert page.machine("lab")["next"] is None and page.machine("lab")["byHand"] is True
    assert "Next: Sunday 27 December." in text_of(page)


def test_a_machine_that_is_not_built_is_no_machine_that_is_well(page):
    page.make()
    assert page.machine("node")["result"] == page.machine("promotion")["result"] == "not-built"
    assert page.machine("node")["colour"] is None
    assert EN["results"]["not-built"] in text_of(page)


def test_the_promotion_appears_when_its_workflow_does(page):
    page.promotes_on_thursday()
    page.make()
    assert page.machine("promotion")["result"] == "fine"
    assert page.machine("promotion")["next"] == "2026-12-31"


@pytest.mark.parametrize("cron, now, following", [
    ("0 3 * * *", "2026-12-25T02:00:00Z", "2026-12-25"),
    ("0 3 * * *", "2026-12-25T03:00:00Z", "2026-12-26"),
    ("43 5 * * 0", "2026-12-27T05:00:00Z", "2026-12-27"),
    ("43 5 * * 7", "2026-12-27T06:00:00Z", "2027-01-03"),
    ("0 3 1 * *", "2026-12-25T02:00:00Z", None), ("x", "2026-12-25T02:00:00Z", None),
    ("0 3 * * 1-5", "2026-12-25T02:00:00Z", None), ("99 3 * * 1", "2026-12-25T02:00:00Z", None)])
def test_the_next_time_of_a_schedule(cron, now, following):
    found = status.next_run(cron, status.read_time(now))
    assert (found and found.isoformat()) == following


def test_a_machine_that_never_ran_has_the_time_of_one_run(page):
    page.runs["watch"], page.since["watch"] = [], "2026-12-22T10:00:00+01:00"
    page.make()
    assert page.machine("watch")["result"] == "never" and page.state["colour"] == "green"
    page.since["watch"] = "2026-12-02T10:00:00+01:00"
    page.make()
    assert page.item("late")["data"]["last"] is None


def test_a_run_that_nobody_scheduled_or_that_was_cancelled_is_no_run(page):
    page.runs["watch"] = [a_run("2026-12-24", event="pull_request"),
                          a_run("2026-12-23", "cancelled"), a_run("2026-12-20")]
    page.make()
    assert page.machine("watch")["last"] == "2026-12-20"


def test_a_job_that_broke_left_no_question_only_when_that_is_known(page):
    page.runs["watch"] = [a_run("2026-12-20", "failure")]
    page.make()
    assert page.kinds("red") == ["run-failed"] and EN["noQuestion"] in text_of(page)
    page.missing.append("issues")
    page.make()
    assert page.kinds("red") == ["run-failed"] and EN["noQuestion"] not in text_of(page)


def test_a_run_of_now_is_told(page):
    page.runs["watch"].insert(0, a_run("2026-12-25T16:58:00Z", None, "workflow_dispatch"))
    page.make()
    assert page.machine("watch")["running"] is True
    assert page.machine("watch")["last"] == "2026-12-20"
    assert EN["results"]["running"] in text_of(page)


def test_a_red_machine_with_its_issue_asks_and_is_not_broken(page):
    page.runs["watch"] = [a_run("2026-12-20", "failure")]
    page.upstream("topolvm", "17.4.0", "2026-12-02", "0.43.0")
    page.issues = [an_issue("watch", "topolvm 17.3.1 → 17.4.0" + DECIDE)]
    page.make()
    assert page.machine("watch")["result"] == "asked"
    assert page.machine("watch")["colour"] == "orange"
    assert page.kinds() == ["decision"]
    assert page.item("decision")["link"] == WEB + "/issues/289"


# --- the issues of the tracks ----------------------------------------------------------------
def the_watch_says(tmp_path):
    """Real red reasons of each check of the watch, as {kind: reason}."""
    from release_planner.watch_checks import bump, eol, last_runs, manifests
    facts = tmp_path / "watch"
    facts.mkdir()
    dates = {"result": {"releases": [{"name": name, "eolFrom": "2026-12-31"}
                                     for name in ("1.36", "45")]}}
    graph = {"releases": [{"version": "v2.8.0"}], "clusterPatches": [
        {"version": "v2.8.1", "imageRelease": "v2.8.0", "manifestSha256": "0" * 64,
         "manifest": WEB + "/releases/download/v2.8.1/k4all-release.yaml", "notes": "x"}]}
    for name, doc in {"eol-kubernetes": dates, "eol-fedora": dates,
                      "last-runs-cluster": {"since": "2026-06-01T00:00:00Z", "runs": []},
                      "manifests": {"release": "v2.8.1", "graph": graph, "assets": {
                          graph["clusterPatches"][0]["manifest"]: None}}}.items():
        (facts / (name + ".json")).write_text(json.dumps(doc))
    given = Facts(str(facts), datetime.date(2026, 12, 25), REPO)
    update = {"name": "topolvm", "from": "17.3.1", "to": "17.4.0", "why": ["component minor"],
              "line": "chart 17", "since": "2026-12-02T00:00:00Z", "notes": None}
    return {"decision": [bump._undecided(update, None)], "end-of-life": eol.check(given)[0],
            "late": last_runs.check(given)[0], "published-files": manifests.check(given)[0]}


def test_what_the_watch_really_writes_is_understood(tmp_path):
    said = the_watch_says(tmp_path)
    assert all(said.values())
    for kind, reasons in said.items():
        assert {status.reason_kind(reason)[0] for reason in reasons} == {kind}, reasons
    # each check of the watch is above, or cannot be red, or is in the next test
    assert {name for name in os.listdir(os.path.dirname(watch_checks.__file__))
            if name.endswith(".py")} == {
        "__init__.py", "bump.py", "eol.py", "last_runs.py", "manifests.py", "classify.py",
        "advisories.py"}


@pytest.mark.parametrize("kind, reason", [
    ("security", "runc 1.3.1 (v2.8.0) is affected by CVE-2026-1 (high), fixed in 1.3.2: "
                 "https://x. Ship the fix, or, if it does not matter for k4all, acknowledge it "
                 "in `bootc/upgrade/acknowledgements.yaml`: `{advisory: CVE-2026-1}`"),
    ("unchecked", "could not check the updates of ceph: quay.io: HTTP 500"),
    ("unchecked", "could not check: no verdict in verdict-bump.json (No such file)"),
    ("unchecked", "could not make the bump: x"),
    ("by-hand", "k4all-operator v0.8.0 → v0.8.1 is left to a human: a release that names it"),
    ("refused", "traefik 1 → 2 is left to a human, it does not pass the chart pin check: x"),
    ("own-work", "#288 has work that is not the bot's (abc1234), so it was not updated: merge it"),
    ("asked", "something that nobody wrote yet"),
])
def test_what_a_red_reason_is_about(kind, reason):
    assert status.reason_kind(reason)[0] == kind


def test_the_texts_of_these_reasons_are_the_ones_of_the_checks():
    # the words that reason_kind looks for are still in the modules that write them
    words = {"watch_checks/advisories.py": "Ship the fix, or, if it does not matter",
             "cluster_track.py": "is left to a human, it does not pass the chart pin check: ",
             "commands/bot_pull_request.py": "has work that is not the bot's",
             "commands/cluster_bump.py": "could not make the bump"}
    for path, text in words.items():
        with open(os.path.join(UPGRADE, "release_planner", path), encoding="utf-8") as fh:
            assert text in fh.read(), path


@pytest.mark.parametrize("reason, kind, colour, said", [
    ("runc 1 (v2.8.0) is affected by CVE-1 (high): x. Ship the fix, or, if it does not matter",
     "security", "red", "1 security problem in the release that users have"),
    ("Fedora 45 reaches end of life on 2027-01-20, within 4 months or past: plan the next minor",
     "end-of-life", "red", "Fedora 45 gets no more fixes after 20 January 2027"),
    ("could not check the holds: x", "unchecked", "red", "could not check 1 thing"),
    ("v2.8.1, in the graph of v2.8.1: its manifest is missing: x", "published-files", "red",
     "A published file is not right"),
    ("a new kind of trouble <script>", "asked", "red", "The weekly check asks for you"),
])
def test_an_issue_of_the_watch_becomes_plain_words(page, reason, kind, colour, said):
    page.runs["watch"] = [a_run("2026-12-20", "failure")]
    page.issues = [an_issue("watch", reason)]
    page.make()
    item = page.item(kind)
    assert (item["colour"], item["link"]) == (colour, WEB + "/issues/289")
    text = text_of(page)
    assert said in text and "What to do" in text
    assert "trouble" not in text        # never the planner's own words


def test_a_decision_made_since_the_watch_ran_is_not_asked_again(page):
    # #289 lists 13 updates, and their holds came a day later
    page.runs["watch"] = [a_run("2026-12-20", "failure")]
    page.issues = [an_issue("watch", *["%s 1 → 2%s" % (name, DECIDE)
                                       for name in ("topolvm", "traefik", "cert-manager")])]
    page.upstream("topolvm", "17.4.0", "2026-12-02", "0.43.0")
    page.hold("topolvm", "17.4.0", "2027-02-15")
    page.make()
    assert page.kinds("orange") == page.kinds("red") == []
    data = page.item("answered")["data"]
    assert data["count"] == 3 and data["next"] == "2026-12-27"
    # the list of the machines says the same
    assert page.machine("watch")["result"] == "answered"
    assert page.machine("watch")["colour"] == "yellow"
    # one of them is still open: that one asks, and nothing is said of the others
    page.holds = []
    page.make()
    assert page.kinds("orange") == ["decision"] and "answered" not in page.kinds()


def test_a_question_about_an_update_that_cannot_be_looked_up_is_still_open(page):
    page.runs["watch"] = [a_run("2026-12-20", "failure")]
    yellow_update_not_checked(page)
    [gone] = page.make().item("updates-not-known")["data"]["names"]
    page.issues = [an_issue("watch", gone + " 1 → 2" + DECIDE, "topolvm 1 → 2" + DECIDE)]
    page.make()
    assert "answered" not in page.kinds()
    assert page.item("decisions")["data"]["count"] == 1
    assert page.machine("watch")["result"] == "asked"


def test_a_date_that_is_none_breaks_no_page(page):
    page.runs["watch"] = [a_run("2026-12-20", "failure")]
    page.issues = [an_issue("watch", "Fedora 45 reaches end of life on 2027-13-45, plan it")]
    page.a_pull(title="2026-13-45")
    page.make()
    assert page.kinds() == ["asked", "pull"] and "2026-13-45" in text_of(page)


def test_a_release_that_the_lab_stopped_is_told_once(page):
    stopped_in_the_lab(page)
    page.make()
    assert page.kinds() == ["stopped"]
    assert (page.machine("lab")["result"], page.machine("lab")["colour"]) == ("failed", "red")


def test_other_issues_for_a_person_are_only_counted(page):
    page.issues = [{"number": 260, "title": "Go for P2 <b>", "body": "do this"}]
    page.make()
    assert page.state["answer"] == "nothing" and page.state["otherIssues"] == 1
    assert "P2" not in page.html and WEB + "/labels/ready-for-human" in Parsed(page.html).links


# --- the release that is on its way -------------------------------------------------------------
@pytest.mark.parametrize("step, lab, marks", [
    ("building", True, ["now", "next", "next", "next", "next"]),
    ("testing", True, ["done", "now", "next", "next", "next"]),
    ("lab", True, ["done", "done", "now", "next", "next"]),
    ("waiting", True, ["done", "done", "done", "now", "next"]),
    ("waiting", False, ["done", "done", "not-needed", "now", "next"]),
    ("waiting", None, ["done", "done", "not-known", "now", "next"]),
])
def test_a_candidate_at_each_step(page, step, lab, marks):
    page.promotes_on_thursday()
    page.a_patch()
    page.candidate = {"version": "v2.8.1", "step": step, "lab": lab, "stopped": None}
    page.make()
    steps = page.state["candidate"]["steps"]
    assert [each["step"] for each in steps] == ["built", "tested", "lab", "thursday", "out"]
    assert [each["mark"] for each in steps] == marks
    assert page.state["colour"] == "green" and "v2.8.1" in text_of(page)


@pytest.mark.parametrize("stopped, step, at", [
    ("build", "building", "built"), ("tests", "testing", "tested"), ("lab", "lab", "lab"),
    ("no-lab", "lab", "lab"), ("publish", "waiting", "thursday"), ("new-code", "testing", "tested")])
def test_a_stopped_candidate_says_why_and_what_to_do(page, stopped, step, at):
    page.promotes_on_thursday()
    page.a_patch()
    page.candidate = {"version": "v2.8.1", "step": step, "lab": True, "stopped": stopped,
                      "run": WEB + "/actions/runs/1777"}
    page.make()
    item = page.item("stopped")
    assert item["colour"] == "red" and item["link"] == WEB + "/actions/runs/1777"
    assert [each["step"] for each in page.state["candidate"]["steps"]
            if each["mark"] == "stopped"] == [at]
    why, do = EN["stopped"].get(stopped, EN["stopped"]["unknown"])
    assert why in text_of(page) and do in text_of(page)


def test_without_its_fact_the_candidate_is_read_from_its_build(page):
    page.tags.append("v2.8.1")
    page.builds["v2.8.1"] = page.a_build(None, vm=None)
    assert page.make().state["candidate"]["step"] == "testing"
    page.builds["v2.8.1"] = page.a_build(None, jobs=("test / lint-and-test",))
    assert page.make().state["candidate"]["step"] == "building"
    page.builds["v2.8.1"] = page.a_build("failure", fresh="failure")
    assert page.make().item("stopped")["data"]["why"] == "tests"
    page.builds["v2.8.1"] = page.a_build("failure", release="failure")
    assert page.make().item("stopped")["data"]["why"] == "publish"
    page.builds["v2.8.1"] = page.a_build()
    page.releases.append(page.a_release("v2.8.1", "2026-12-25", prerelease=True))
    item = page.make().item("candidate-ready")
    assert item["link"].endswith("/docs/upgrades.md#cutting-a-cluster-patch")
    # nothing says whether the lab is needed, or was asked
    assert {"name": "lab", "from": None, "result": "not-known"} in item["tests"]


def test_what_is_no_candidate(page):
    page.tags += ["v2.8.1-rc.1", "v2.7.9", "v2.8.2"]
    page.graph["releases"].append({"version": "v2.8.2", "kind": "patch", "blocked": True})
    page.make()
    assert page.state["candidate"] == {"version": None}
    assert "No new release is on its way" in text_of(page)


def test_whether_a_release_is_on_its_way_can_be_not_known(page):
    page.missing.append("tags")
    page.make()
    assert page.state["candidate"] is None
    assert "No new release is on its way" not in page.html


@pytest.mark.parametrize("candidate", ["", "[]", "{}", '{"version": "<b>"}',
                                       '{"version": "v2.8.1", "step": "x"}'])
def test_a_candidate_that_cannot_be_read_is_not_known(page, candidate):
    page.candidate = candidate
    page.make()
    assert page.state["answer"] == "not-known" and page.state["candidate"] is None


# --- the last releases -------------------------------------------------------------------------
def test_the_last_releases(page):
    page.builds["v2.7.8"] = page.a_build(bot=True)
    page.make()
    assert page.state["latest"] == {"version": "v2.8.0", "date": "2026-12-24"}
    minor, patch, first = page.state["history"]
    assert (minor["version"], minor["kind"], minor["by"]) == ("v2.8.0", "minor", "hand")
    assert minor["changes"] == [{"name": "topolvm", "from": "17.3.0", "to": "17.3.1",
                                 "package": True}]
    assert [(test["name"], test["from"], test["result"]) for test in minor["tests"]] == [
        ("code", None, "passed"), ("install", None, "passed"), ("upgrade", "v2.7.8", "passed")]
    assert (patch["kind"], patch["by"]) == ("node", "bot")
    assert patch["changes"] == [{"name": "kubernetes", "from": "1.36.7", "to": "1.36.8",
                                 "package": False}]
    assert first["changes"] is None         # nothing to compare it with
    text = text_of(page)
    assert "Made by the bot." in text and "Made by hand." in text
    assert "Changed: Kubernetes 1.36.8." in text


def test_a_release_that_is_made_the_newest_by_hand_goes_through_the_lab_first(page):
    orange_candidate_ready(page)
    page.make()
    link = page.item("candidate-ready")["link"]
    path, heading = link.removeprefix(WEB + "/blob/main/").split("#")
    with open(os.path.join(REPO, path), encoding="utf-8") as fh:
        headings = re.findall(r"^#+ (.*)$", fh.read(), re.M)
    assert heading in {each.lower().replace(" ", "-") for each in headings}
    assert "first the test in the lab" in text_of(page)


def test_a_candidate_that_the_graph_does_not_have_is_not_promised(page):
    page.promotes_on_thursday()
    page.candidate = {"version": "v2.8.1", "step": "waiting", "lab": False, "stopped": None}
    page.make()
    assert page.kinds() == ["candidate-not-known"] and page.state["answer"] == "not-known"


def test_a_candidate_that_never_became_a_release_is_not_among_them(page):
    # k4all#254: a candidate is a published prerelease until users get it
    for version in ("v2.7.9", "v2.8.1"):
        page.releases.append(dict(page.a_release(version, "2026-12-24"), isPrerelease=True))
    page.make()
    assert [release["version"] for release in page.state["history"]] == [
        "v2.8.0", "v2.7.8", "v2.7.7"]
    assert page.state["latest"]["version"] == "v2.8.0"
    assert page.state["candidate"]["version"] == "v2.8.1"


def test_a_cluster_patch_restarts_nothing(page):
    page.a_patch()
    page.releases[0]["isLatest"] = False
    page.releases.append(page.a_release("v2.8.1", "2026-12-25", latest=True))
    page.tag_pins["v2.8.1"] = dict(PINS)
    page.builds["v2.8.1"] = page.a_build(jobs=("test / lint-and-test", "vm-sync / sync from v2.8.0"))
    page.make()
    newest = page.state["history"][0]
    assert newest["kind"] == "cluster" and newest["changes"] == []
    assert [test["name"] for test in newest["tests"]] == ["code", "sync"]
    assert EN["releaseKinds"]["cluster"] in text_of(page)


def test_a_test_that_was_not_done_or_is_not_known_is_never_passed(page):
    page.builds["v2.8.0"] = page.a_build(jobs=("test / lint-and-test", "vm-test / fresh", "release"),
                                         fresh="failure")
    page.missing += ["builds/v2.7.8", "tags/v2.8.0"]
    page.make()
    minor, patch, _ = page.state["history"]
    assert [test["result"] for test in minor["tests"]] == ["passed", "failed", "not-run"]
    assert minor["changes"] is None and patch["tests"] is None and patch["by"] is None
    text = text_of(page)
    assert "What changed: not known." in text and "Tests: not known." in text


def test_no_more_than_five_releases(page):
    for number in range(1, 9):
        page.releases.append(page.a_release("v2.6.%d" % number, "2026-11-01"))
    page.make()
    assert [each["version"] for each in page.state["history"]] == [
        "v2.8.0", "v2.7.8", "v2.7.7", "v2.6.8", "v2.6.7"]


# --- the page in a browser ----------------------------------------------------------------------
@pytest.mark.parametrize("scenario", SCENARIOS, ids=[each.__name__ for each in SCENARIOS])
def test_the_page_is_whole_and_needs_nothing_from_elsewhere(page, scenario):
    scenario(page)
    page.make()
    parsed = Parsed(page.html)
    assert page.html.startswith("<!doctype html>\n<html lang=\"en\"")
    assert parsed.tags.count("h1") == 1 and parsed.tags.count("main") == 1
    assert "viewport" in page.html and len(page.html) < 100_000
    # nothing is loaded: no source, no import, no font, no picture
    assert not {name for _, name, _ in parsed.attributes} & {"src", "srcset", "style", "action"}
    assert not re.search(r"@import|url\(|@font-face", page.html)
    assert not {"img", "iframe", "object", "embed", "form", "button", "base"} & set(parsed.tags)
    # no word of our own that nobody else knows
    assert not re.search(r"\b(track|planner|candidate|in[- ]line|out[- ]of[- ]line|dark|fragment"
                         r"|L[1-4]|hop|minor|soak\w*|prerelease|verdict)\b", parsed.text, re.I)
    assert not re.search(r"\b[0-9a-f]{12,}\b", parsed.text)
    assert not re.search(r"\{\w*\}|\bNone\b|\bTrue\b", parsed.text)     # a template not filled in


def test_headings_go_down_one_at_a_time(page):
    four_colours(page)
    levels = [int(tag[1]) for tag in Parsed(page.make().html).tags if re.fullmatch(r"h[1-6]", tag)]
    assert levels[0] == 1
    assert all(below - above <= 1 for above, below in zip(levels, levels[1:]))


def test_a_colour_is_never_the_only_sign(page):
    four_colours(page)
    page.make()
    text = text_of(page)
    for colour in status.COLOURS:
        symbol, word = EN["colours"][colour]
        assert "%s %s" % (symbol, word) in text
    assert len({EN["colours"][colour][0] for colour in status.COLOURS}) == 4


def test_the_green_ones_are_folded_when_they_are_many(page):
    green_in_line(page)
    assert '<details class="more">' not in page.make().html
    for name, version in (("metrics-server", "v0.9.2"), ("traefik", "42.4.4"),
                          ("topolvm", "17.3.2")):
        page.upstream(name, version, "2026-12-15", {"traefik": "v3.7.1", "topolvm": "0.42.1"}.get(name))
    page.make()
    assert '<details class="more">' in page.html and "4 things" in text_of(page)


def policy_of(text):
    [content] = [value for tag, name, value in Parsed(text).attributes
                 if tag == "meta" and name == "content" and "default-src" in value]
    return dict(rule.strip().split(" ", 1) for rule in content.split(";"))


def test_only_the_pages_own_script_and_style_may_run(page):
    page.make()
    rules = policy_of(page.html)
    assert rules["default-src"] == "'none'"
    assert rules["base-uri"] == rules["form-action"] == "'none'"
    for name, tag in (("script-src", "script"), ("style-src", "style")):
        [inside] = re.findall(r"<%s>(.*?)</%s>" % (tag, tag), page.html, re.S)
        digest = base64.b64encode(hashlib.sha256(inside.encode()).digest()).decode()
        assert rules[name] == "'sha256-%s'" % digest
    # the policy is there before anything it is about
    assert page.html.index("Content-Security-Policy") < page.html.index("<style>")
    assert not [name for _, name, _ in Parsed(page.html).attributes if name.startswith("on")]


# --- texts from outside ---------------------------------------------------------------------------
HOSTILE = "<script>alert(1)</script><img src=x onerror=alert(2)>\"'><a href=\"javascript:alert(3)\">"


def test_text_from_outside_adds_no_html_and_no_script(page):
    clean = four_colours
    clean(page)
    page.make()
    tags = set(Parsed(page.html).tags)
    page.hold("topolvm", "17.4.0", "2027-02-15", HOSTILE)
    page.a_pull(title=HOSTILE)
    page.upstream("cert-manager", "v1.22.0", "2026-12-10", url="javascript:alert(4)")
    page.upstream("kube-vip", "v1.3.2", "2026-12-10", url="https://evil.example/" + HOSTILE)
    page.ai = {"update:traefik:43.3.0": HOSTILE, "pull:401": HOSTILE}
    page.choices = {"update:traefik:43.3.0": {
        "accept": "javascript:alert(5)", "later": WEB + "/issues/new?title=\"><script>x</script>",
        "tests": [{"name": HOSTILE, "conclusion": HOSTILE}]}}
    page.issues = [an_issue("watch", HOSTILE), {"number": 5, "title": HOSTILE, "body": HOSTILE}]
    page.tags += [HOSTILE, "v2.8.1"]
    page.releases.append(page.a_release(HOSTILE, "2026-12-01"))
    page.builds["v2.8.0"]["jobs"].append({"name": HOSTILE, "status": "completed",
                                          "conclusion": HOSTILE})
    page.candidate = {"version": "v2.8.1", "step": "lab", "lab": True, "stopped": HOSTILE,
                      "run": "https://github.com/gpillon/k4all/actions/runs/1\" onclick=\"x"}
    page.make()
    parsed = Parsed(page.html)
    assert HOSTILE in parsed.text or "alert(1)" in parsed.text      # shown, as text
    assert set(parsed.tags) <= tags | {"blockquote", "ol"}      # an AI's text, the steps
    assert parsed.tags.count("script") == 1
    assert not [name for _, name, _ in parsed.attributes if name.startswith("on")]
    assert all(site.is_ours(link) or link in ("data:,",) or link.startswith("https://docs.ceph.com/")
               or re.match(r"https://github\.com/(traefik|topolvm|cert-manager|kube-vip)/", link)
               for link in parsed.links), parsed.links
    assert "evil.example" not in " ".join(parsed.links)
    json.loads(json.dumps(page.state))


ALLOWED = site.Links({("github.com", "/cilium/cilium/"), ("docs.ceph.com", "/")})


@pytest.mark.parametrize("link", [
    "https://github.com/gpillon/k4all/issues/289", "https://github.com/gpillon/cloister/releases",
    "https://github.com/cilium/cilium/releases/tag/v1.20.6",
    "https://docs.ceph.com/en/latest/releases/", WEB + "/issues/new?title=a%20b&labels=x"])
def test_a_link_to_a_known_place(link):
    assert ALLOWED.safe(link) == link


@pytest.mark.parametrize("link", [
    None, 5, "", "javascript:alert(1)", "JaVaScRiPt:alert(1)", "data:text/html,x",
    "http://github.com/gpillon/k4all", "//github.com/gpillon/k4all", "/gpillon/k4all", "history.html",
    "https://github.com/", "https://github.com/gpillon", "https://github.com/gpillon-evil/x",
    "https://github.com/evil/cilium", "https://github.com/cilium/cilium-evil/x",
    "https://github.com.evil.example/gpillon/x", "https://evil.example/https://github.com/gpillon/",
    "https://github.com@evil.example/gpillon/x", "https://gpillon:x@github.com/gpillon/x",
    "https://github.com:444/gpillon/x", "https://github.com:x/gpillon/x",
    "https://github.com/gpillon/../evil/x", "https://github.com/gpillon/%2e%2E/evil/x",
    "https://github.com/gpillon/.%2e/evil", "https://github.com/gpillon/k4all\\..\\x",
    "https://github.com/gpillon/a b", "https://github.com/gpillon/a\nb",
    "https://github.com/gpillon/\"onclick=x", "https://github.com/gpillon/<b>",
    "https://github.com/gpillon/k4all/\u202egnp.exe", " https://github.com/gpillon/x",
    "https://[::1/gpillon/", "https://github.com/gpillon/192.168.1.4",
    "https://GITHUB.com.\t/gpillon/x"])
def test_a_link_to_anywhere_else_is_no_link(link):
    assert ALLOWED.safe(link) is None


def test_the_places_are_the_ones_of_the_policy():
    links = status.places(load_policy(os.path.join(REPO, POLICY)))
    assert links.safe("https://github.com/kubevirt/kubevirt/releases/tag/v1.10.0")
    assert links.safe("https://docs.ceph.com/en/latest/releases/")
    assert not links.safe("https://raw.githubusercontent.com/evil/x/main/y")
    assert not links.safe("https://quay.io/repository/x")


# --- nothing about a lab ------------------------------------------------------------------------------
SECRETS = ["10.0.12.7", "172.16.4.1", "172.31.255.9", "192.168.1.40/24", "169.254.3.3", "100.64.0.9",
           "fd12:3456:789a::1", "fe80::1ff:fe23:4567:890a", "pve1.lan", "nas.home.lan", "proxmox.local",
           "gw.internal", "box.home.arpa", "srv-3.corp", "host.localdomain", "pve.intranet"]


def test_nothing_about_a_lab_gets_on_the_page(page):
    text = " and ".join(SECRETS)
    four_colours(page)
    page.hold("topolvm", "17.4.0", "2027-02-15", text)
    page.a_pull(title=text)
    page.ai = {"update:traefik:43.3.0": text}
    page.choices["update:traefik:43.3.0"]["tests"] = [{"name": name, "conclusion": "success"}
                                              for name in SECRETS]
    page.choices["update:traefik:43.3.0"]["later"] = WEB + "/issues/new?title=pve1.lan"
    page.make()
    for secret in SECRETS:
        for made in (page.html, json.dumps(page.state, ensure_ascii=False)):
            assert secret not in made
            assert secret.split("/")[0] not in made
    assert site.REMOVED in page.html


@pytest.mark.parametrize("text", ["argo-cd 10.20.12", "v10.0.1", "172.16.4", "local storage",
                                  "a lan party", "the internal registry", "1.36.8", "10.20.12 → 10.21.0",
                                  "topolvm.github.io", "docs.ceph.com", "2026-12-25", "home"])
def test_a_version_or_a_word_is_not_a_secret(text):
    assert site.without_secrets(text) == text


@pytest.mark.parametrize("scenario", SCENARIOS, ids=[each.__name__ for each in SCENARIOS])
def test_nothing_is_taken_out_of_an_ordinary_page(page, scenario):
    scenario(page)
    assert site.REMOVED not in page.make().html


# --- its age ----------------------------------------------------------------------------------------------
DOM = """
const vm = require("vm"), input = JSON.parse(require("fs").readFileSync(0, "utf8"));
const node = (extra) => Object.assign({hidden: true, textContent: "", className: "",
  getAttribute(name) { return this.attributes[name]; }, attributes: {}}, extra);
const nodes = {};
for (const [id, attributes] of Object.entries(input.nodes)) nodes[id] = node({attributes});
const root = node({attributes: {"data-made": input.made}});
class FakeDate extends Date { static now() { return Date.parse(input.now); } }
vm.runInNewContext(input.script, {Date: FakeDate, setInterval() {}, document: {
  documentElement: root, getElementById: (id) => nodes[id]}});
console.log(JSON.stringify({root: root.className, nodes}));
"""


def after(page, hours, made=None):
    """What the script did to the page when it is ``hours`` old."""
    parsed = Parsed(page.html)
    [script] = re.findall(r"<script>(.*?)</script>", page.html, re.S)
    nodes = {}
    for found in re.finditer(r'<(\w+)([^>]*) id="([\w-]+)"([^>]*)>', page.html):
        attributes = dict(re.findall(r'([\w-]+)="([^"]*)"', found.group(2) + found.group(4)))
        nodes[found.group(3)] = {name: html.unescape(value) for name, value in attributes.items()}
    now = status.read_time(page.state["made"]) + datetime.timedelta(hours=hours)
    [given] = [value for tag, name, value in parsed.attributes if name == "data-made"]
    proc = subprocess.run(["node", "-e", DOM], capture_output=True, text=True, check=False,
                          input=json.dumps({"script": script, "nodes": nodes, "made": made or given,
                                            "now": now.isoformat()}))
    assert proc.returncode == 0, proc.stderr
    done = json.loads(proc.stdout)
    return done["root"], done["nodes"]


def test_a_page_of_today_is_not_old(page):
    page.make()
    for hours in (0, 13, 26):
        root, nodes = after(page, hours)
        assert root == "" and nodes["old"]["hidden"] is True and nodes["answer"]["textContent"] == ""
    assert nodes["age"]["textContent"] == "26 hours ago"
    assert after(page, 0.5)[1]["age"]["textContent"] == "less than 2 hours ago"


@pytest.mark.parametrize("hours", [26.1, 80, 24 * 400])
def test_a_page_that_is_too_old_says_so_and_no_longer_that_all_is_well(page, hours):
    page.make()
    root, nodes = after(page, hours)
    assert root == "old" and nodes["old"]["hidden"] is False
    assert nodes["answer"]["textContent"] == EN["oldAnswer"]
    assert after(page, 80)[1]["age"]["textContent"] == "3 days ago"


def test_a_page_whose_age_cannot_be_read_is_old(page):
    assert after(page.make(), 0, made="x")[0] == "old"


def test_without_a_script_the_time_is_still_there(page):
    page.make()
    text = text_of(page)
    assert "Made on Friday 25 December 2026 at 17:00 UTC" in text
    assert EN["madeNote"] in text
    assert page.state["made"] == NOW and page.state["oldAfterHours"] == 26
    assert re.search(r'<div [^>]*id="old"[^>]* hidden', page.html)     # until the script looks


# --- the colours --------------------------------------------------------------------------------------------
def rgb(colour):
    return [int(colour[at:at + 2], 16) / 255 for at in (1, 3, 5)]


def linear(channels):
    return [each / 12.92 if each <= 0.04045 else ((each + 0.055) / 1.055) ** 2.4
            for each in channels]


def luminance(channels):
    return sum(weight * each for weight, each in zip((0.2126, 0.7152, 0.0722), linear(channels)))


def contrast(one, other):
    light, dark = sorted((luminance(rgb(one)), luminance(rgb(other))), reverse=True)
    return (light + 0.05) / (dark + 0.05)


# How people without the red or the green cones see it: Machado, Oliveira and
# Fernandes 2009, severity 1.
BLIND = {"none": ((1, 0, 0), (0, 1, 0), (0, 0, 1)),
         "protan": ((0.152286, 1.052583, -0.204868), (0.114503, 0.786281, 0.099216),
                    (-0.003882, -0.048116, 1.051998)),
         "deutan": ((0.367322, 0.860646, -0.227968), (0.280085, 0.672501, 0.047413),
                    (-0.011820, 0.042940, 0.968881))}


def lab(colour, eyes):
    seen = [min(1, max(0, sum(weight * each for weight, each in zip(row, linear(rgb(colour))))))
            for row in BLIND[eyes]]
    x, y, z = (sum(weight * each for weight, each in zip(row, seen)) / white for row, white in (
        ((0.4124, 0.3576, 0.1805), 0.9505), ((0.2126, 0.7152, 0.0722), 1),
        ((0.0193, 0.1192, 0.9505), 1.089)))
    f = [each ** (1 / 3) if each > 0.008856 else 7.787 * each + 16 / 116 for each in (x, y, z)]
    return 116 * f[1] - 16, 500 * (f[0] - f[1]), 200 * (f[1] - f[2])


@pytest.mark.parametrize("mode", ["light", "dark"])
def test_the_four_colours_can_be_told_apart_and_read(mode):
    colours = site.PALETTE[mode]
    for colour in status.COLOURS:
        # the words on the colour, and the colour next to the page
        assert contrast(colours[colour], colours["on-" + colour]) >= 4.5
        assert contrast(colours[colour], colours["card"]) >= (3 if colour != "yellow" else 1.2)
    for text in ("text", "quiet", "link"):
        for ground in ("page", "card"):
            assert contrast(colours[text], colours[ground]) >= 4.5, (text, ground)
    assert contrast(colours["edge"], colours["card"]) >= 3      # around each mark and button
    for eyes in BLIND:
        for one in status.COLOURS:
            for other in status.COLOURS:
                if one < other:
                    far = sum((a - b) ** 2 for a, b in zip(lab(colours[one], eyes),
                                                          lab(colours[other], eyes))) ** 0.5
                    assert far >= 20, (one, other, eyes, round(far))


def test_the_page_uses_only_the_colours_of_the_palette():
    used = set(re.findall(r"#[0-9a-fA-F]{3,8}\b", site.STYLE))
    assert used == {value for colours in site.PALETTE.values() for value in colours.values()}


# --- more pages later (k4all#399) --------------------------------------------------------------------------------
def test_another_page_gets_the_same_shell(page):
    made = status.read_time(NOW)
    pages = (("index.html", "Today"), ("history.html", "History"))
    text = site.page(EN, made, "History", [site.tag("h1", "<b>")], pages, "history.html")
    parsed = Parsed(text)
    assert [link for link in parsed.links if link.endswith(".html")] == ["index.html", "history.html"]
    assert ("a", "aria-current", "page") in parsed.attributes
    assert "&lt;b&gt;" in text and policy_of(text)["default-src"] == "'none'"
    assert 'id="old"' in text and "Made on Friday 25 December 2026" in parsed.text
    # with one page there is nothing to choose
    assert "<nav" not in page.make().html


# --- the facts ----------------------------------------------------------------------------------------------------------
FAKE_API = r"""#!/usr/bin/env python3
import json, os, sys
path = sys.argv[-1]
with open(os.environ["GH_LOG"], "a") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\n")
for word, answer in json.loads(os.environ["GH_ANSWERS"]).items():
    if word in path:
        if answer is None:
            print("HTTP/2.0 404 Not Found\n\n{}")
            sys.exit(1)
        print("HTTP/2.0 200 OK\n\n" + json.dumps(answer))
        sys.exit(0)
print("HTTP/2.0 404 Not Found\n\n{}")
sys.exit(1)
"""


def a_row(number, day, conclusion="success", event="schedule", branch="main"):
    return dict(a_run(day, conclusion, event, number), head_branch=branch, secret="x",
                display_title="a title", actor={"login": "k4all-release-bot[bot]", "type": "Bot"})


ANSWERS = {
    "/releases/latest": {"tag_name": "v2.8.0"},
    "/releases?": [{"tag_name": "v2.8.0", "draft": False, "prerelease": False, "body": "long",
                    "published_at": "2026-12-24T17:49:47Z"},
                   {"tag_name": "v2.7.8", "draft": False, "prerelease": False,
                    "published_at": "2026-12-24T00:41:50Z"}],
    "/git/matching-refs/tags/v": [{"ref": "refs/tags/v2.7.8"}, {"ref": "refs/tags/v2.8.0"}],
    "build.yaml/runs": {"workflow_runs": [a_row(9, "2026-12-24", branch="v2.8.0")]},
    "/actions/runs/9/jobs": {"jobs": [{"name": "vm-test / fresh", "status": "completed",
                                       "conclusion": "success", "runner_name": "pve1.lan"}]},
    "/runs?": {"workflow_runs": [a_row(1, "2026-12-20")]},
    "/actions/workflows?": {"workflows": [{"path": ".github/workflows/lab.yaml", "state": "active",
                                           "name": "Lab"}]},
    "/issues?": [{"number": 289, "title": "t", "body": "b", "user": {"login": "x"}},
                 {"number": 300, "title": "t", "body": "b", "pull_request": {}}],
    "/check-runs": {"check_runs": [{"name": "lint-and-test", "conclusion": "success",
                                    "output": {"text": "log"}}]},
    "/pulls?": [{"number": 401, "title": "t", "auto_merge": None, "head": {"sha": "a" * 40}}],
}


def fetch(tmp_path, answers, **env):
    """(process, {file: its JSON}, the calls)."""
    work, out, log = tmp_path / "bin", tmp_path / "facts", tmp_path / "gh.log"
    shutil.rmtree(out, ignore_errors=True)
    work.mkdir(exist_ok=True)
    (work / "gh").write_text(FAKE_API)
    (work / "gh").chmod(0o755)
    log.write_text("")
    env = dict(os.environ, PATH="%s:%s" % (work, os.environ["PATH"]), GH_LOG=str(log),
               GH_ANSWERS=json.dumps(answers), STATUS_UPSTREAM="false",
               GITHUB_REPOSITORY="gpillon/k4all", **env)
    proc = subprocess.run(["bash", os.path.join(UPGRADE, "status-facts.sh"), str(out)],
                          capture_output=True, text=True, check=False, env=env)
    files = {str(path.relative_to(out)): json.loads(path.read_text())
             for path in out.rglob("*.json")}
    return proc, files, [json.loads(line) for line in log.read_text().splitlines()]


def test_the_facts_are_the_ones_the_page_reads(tmp_path):
    proc, files, _ = fetch(tmp_path, ANSWERS)
    assert files["releases.json"][0] == {
        "tagName": "v2.8.0", "isDraft": False, "isPrerelease": False, "isLatest": True,
        "publishedAt": "2026-12-24T17:49:47Z"}
    assert files["tags.json"] == ["v2.7.8", "v2.8.0"]
    assert files["runs-watch.json"]["runs"] == [
        {"id": 1, "created_at": "2026-12-20T06:00:00Z", "event": "schedule",
         "status": "completed", "conclusion": "success"}]
    assert files["issues.json"] == [{"number": 289, "title": "t", "body": "b"}]
    assert files["pulls.json"] == [{"number": 401, "title": "t", "autoMerge": False, "checks": [
        {"name": "lint-and-test", "conclusion": "success"}]}]
    assert files["builds/v2.8.0.json"] == {
        "id": 9, "status": "completed", "conclusion": "success", "bot": True,
        "jobs": [{"name": "vm-test / fresh", "status": "completed", "conclusion": "success"}]}
    assert files["workflows.json"] == [{"path": ".github/workflows/lab.yaml", "state": "active"}]
    # no log, no name of a machine or of a person
    assert not re.search(r"pve1|login|release-bot|log\b", json.dumps(files))
    assert proc.returncode == 1 and "upstream" in proc.stderr       # told to fail here
    # the planner can use them as they are
    out = tmp_path / "page"
    proc = run("status-page", "--facts", tmp_path / "facts", "--now", NOW, "--output", out)
    assert proc.returncode == 0, proc.stderr
    state = json.loads((out / "status.json").read_text())
    assert state["latest"] == {"version": "v2.8.0", "date": "2026-12-24"}


def test_the_facts_are_only_read(tmp_path):
    _, _, calls = fetch(tmp_path, ANSWERS)
    assert calls
    for call in calls:
        assert call[:2] == ["api", "--include"] and len(call) == 3, call
        # an experiment on another branch, in the lab for example, is not shown
        assert "/runs?" not in call[2] or "branch=main&" in call[2] or "build.yaml" in call[2]
    with open(os.path.join(UPGRADE, "status-facts.sh"), encoding="utf-8") as fh:
        assert not re.search(r"--method|--input|\bgh (api|issue|pr|release|run|workflow) ", fh.read())


@pytest.mark.parametrize("word, gone", [
    ("/releases/latest", "releases.json"), ("/releases?", "releases.json"),
    ("/git/matching-refs/tags/v", "tags.json"), ("/runs?", "runs-watch.json"),
    ("/issues?", "issues.json"), ("/pulls?", "pulls.json"), ("/check-runs", "pulls.json"),
    ("/actions/workflows?", "workflows.json"), ("/actions/runs/9/jobs", "builds/v2.8.0.json")])
def test_what_cannot_be_fetched_is_missing_and_stops_nothing(tmp_path, word, gone):
    proc, files, _ = fetch(tmp_path, dict(ANSWERS, **{word: None}))
    assert gone not in files and proc.returncode == 1
    assert gone.removesuffix(".json") in proc.stderr
    whole = fetch(tmp_path, ANSWERS)[1]
    # an answer that several files are made of, and the builds of releases that are not known
    left = {"releases.json": ("releases", "builds/"), "runs-watch.json": ("runs-",),
            "builds/v2.8.0.json": ("builds/",)}.get(gone, (gone,))
    assert all(name.startswith(left) for name in set(whole) - set(files))


# --- the workflow --------------------------------------------------------------------------------------------------------------
WORKFLOW = yaml.safe_load(WORKFLOWS["status-page.yaml"])


def test_the_page_is_made_after_each_machine_and_every_day():
    on = WORKFLOW[True]
    names = {yaml.safe_load(text)["name"] for text in WORKFLOWS.values()}
    listed = set(on["workflow_run"]["workflows"])
    for _, file in status.MACHINES:
        if file in WORKFLOWS:
            assert yaml.safe_load(WORKFLOWS[file])["name"] in listed, file
    # a workflow that was renamed is not waited for in vain
    assert listed - names <= {"Promotion"}      # k4all#254 brings it
    crons = [each["cron"].split() for each in on["schedule"]]
    assert all(cron[2:] == ["*", "*", "*"] for cron in crons)
    # GitHub starts a run hours late: two a day, so that a late one is no alarm
    hours = sorted(int(cron[1]) for cron in crons)
    assert len(hours) == 2 and hours[1] - hours[0] == 12 and site.OLD_AFTER_HOURS >= 12 + 8


def test_only_main_publishes_and_only_the_last_job_may():
    assert WORKFLOW["permissions"] == {"contents": "read"}
    assert triggers(WORKFLOW) == {"workflow_run", "schedule", "workflow_dispatch"}
    writes = {(name, scope) for name, job in WORKFLOW["jobs"].items()
              for scope, access in (job.get("permissions") or {}).items() if access == "write"}
    assert writes == {("publish", "pages"), ("publish", "id-token")}
    publish = WORKFLOW["jobs"]["publish"]
    assert "github.ref == 'refs/heads/main'" in publish["if"]
    assert "needs.page.outputs.pages == 'true'" in publish["if"]
    text = WORKFLOWS["status-page.yaml"]
    assert "secrets." not in text and "gh-pages" not in text and "enablement" not in text
    # nothing of the run that started it is checked out, or gets into a shell
    assert "github.event.workflow_run" not in text
    assert not [step["run"] for job in WORKFLOW["jobs"].values() for step in job["steps"]
                if "${{" in step.get("run", "")]


def test_its_actions_are_pinned():
    uses = [step["uses"] for job in WORKFLOW["jobs"].values() for step in job["steps"]
            if "uses" in step]
    assert {action.split("@")[0] for action in uses} >= {
        "actions/upload-pages-artifact", "actions/deploy-pages"}
    for action in uses:
        assert re.search(re.escape(action) + r"  # v\d+\.\d+\.\d+\n", WORKFLOWS["status-page.yaml"])
        assert re.search(r"@[0-9a-f]{40}$", action), action
