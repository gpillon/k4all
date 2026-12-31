"""The request for the maintainer's yes to a minor (#434): when
release-planner.py approval-request asks, what the click stands for in
`promote --kind approved`, what the request shows, and what
.github/workflows/approval.yaml may do."""

import json
import os
import re
import shutil
from types import SimpleNamespace

import pytest
import yaml

from conftest import REPO
from planner import UPGRADE, run
from test_lab_workflow import WORKFLOWS, triggers
from test_release_planner_promote import (
    API, ENVIRONMENTS, FRIDAY, GRAPH, MAIN, NODE, NOTHING, PROMOTE, PROTECTED, RECORD, REQUESTS, STAY,
    THURSDAY, Actions, GitHub, World, before, says_where_to_look, sha, tree, verbs, writes_of)

from release_planner import approval, versions      # planner.py has put it on the path
from release_planner.status import reason_kind

ASK, NOBODY, UNREAD = 0, 3, 1       # the exit codes of approval-request
MINOR = "v2.9.0"
OLD, OWN = 901, 990                 # a run that asked, and the run that reads the facts
RUNS = "https://github.com/gpillon/k4all/actions/runs/%d"
APPROVED = [{"state": "approved", "by": "User", "environments": ["release-approval"]}]
REJECTED = [{"state": "rejected", "by": "User", "environments": ["release-approval"]}]
BY_AN_APP = [dict(APPROVED[0], by="Bot")]


@pytest.fixture
def world(tmp_path):
    """v2.8.0 is Latest, and the minor v2.9.0 is green."""
    world = World(tmp_path)
    world.node(MINOR, kind="minor", checks=NODE)
    return world


def ask(world, *args, now=THURSDAY, code=ASK):
    """approval-request: (its decision, the red reasons of the verdict, the report)"""
    world.write()
    output, verdict = world.path / "asked.json", world.path / "verdict.json"
    for path in (output, verdict):
        path.unlink(missing_ok=True)
    proc = run("approval-request", "--facts", world.facts, "--repo", world.repo, "--now", now,
               "--output", output, "--verdict", verdict, *args)
    assert "Traceback" not in proc.stderr, proc.stderr
    assert proc.returncode == code, proc.stdout + proc.stderr
    said = json.loads(verdict.read_text())
    assert said["track"] == "promotion"
    decision = json.loads(output.read_text())
    assert decision["ask"] == (code == ASK) == bool(decision["request"])
    return decision, said["red"], proc.stdout


def for_a_person(world):
    """The reasons for a person in the verdict of the last ask()."""
    return json.loads((world.path / "verdict.json").read_text())["person"]


def asked(world, id=OLD, status="waiting", reviews=(), request=None, **fields):
    """A run of approval.yaml that asked for what is there now, or for ``request``.
    Returns what it asked for."""
    request = request or ask(world, "--again")[0]["request"]
    world.requests.append((dict(
        {"id": id, "path": ".github/workflows/approval.yaml", "event": "schedule",
         "head_branch": "main", "status": status, "created_at": "2026-12-30T15:47:09Z",
         "updated_at": "2026-12-31T06:12:00Z",
         "html_url": RUNS % id, "own": False}, **fields), request, list(reviews)))
    return request


def answered(world, request=None, reviews=APPROVED, **fields):
    """The run that asks is this one, and somebody gave ``reviews``."""
    return asked(world, OWN, "in_progress", reviews, request, own=True, **fields)


# --- when it asks -------------------------------------------------------------------
def test_a_green_minor_is_asked_for_with_everything_that_the_click_stands_for(world):
    decision, red, report = ask(world)
    request = decision["request"]
    assert red == [] and decision["candidate"] == MINOR and decision["close"] == []
    assert (request["version"], request["latest"], request["commit"], request["trial"]) == (
        MINOR, "v2.8.0", "c" * 40, False)
    assert request["assets"] == world.assets[MINOR]
    assert [(one["check"], one["result"]) for one in request["results"]] == [
        ("kind-e2e", "passed"), ("restore", "passed"), ("vm-test", "passed"), ("lab", "passed"),
        ("lab-cilium", "passed"), ("lab-three-control", "passed")]
    assert "The next run of approval.yaml asks for the approval" in report


def test_the_promotion_says_the_same_and_promotes_nothing(world):
    # the issue and the page read it there
    code, decision, _ = world.ask()
    assert code == NOTHING and decision["red"] == []
    assert decision["approval"]["state"] == "due"
    assert decision["approval"]["request"] == ask(world)[0]["request"]


def test_a_minor_gets_its_request_on_any_day(world):
    # by itself a node takes it only with autoAllow: minor, and a person clicks
    for now in (FRIDAY, "2027-01-03T15:47:00Z"):
        ask(world, now=now)


@pytest.mark.parametrize("break_it, state", [
    (lambda world: world.passed(MINOR, "vm-test", result="failed"), "red"),
    (lambda world: world.passed(MINOR, "restore", result="failed"), "red"),
    (lambda world: world.results[MINOR].pop("restore"), "missing"),
    (lambda world: world.lab.clear(), "missing"),
    (lambda world: world.results[MINOR].pop("vm-test"), "missing"),
    (lambda world: world.results[MINOR]["vm-test"]["assets"].update({GRAPH: sha("0")}), "red")])
def test_a_red_or_missing_check_asks_nobody(world, break_it, state):
    break_it(world)
    decision, red, _ = ask(world, code=NOBODY)
    assert decision["candidate"] == MINOR
    assert bool(red) == (state == "red")
    assert world.ask()[1]["approval"] == {
        "state": "not-yet", "run": None, "since": None, "why": None, "request": None}


def test_nobody_is_asked_in_the_first_24_hours(world):
    ask(world, now="2026-12-30T09:59:00Z", code=NOBODY)
    ask(world, now="2026-12-30T10:00:00Z")


@pytest.mark.parametrize("version", ["v2.9.1", "v3.0.2"])
def test_a_release_of_a_newer_stream_is_a_minor_whatever_its_entry_says(tmp_path, version):
    """v2.9.0 never came out, and somebody cut the next number with `kind: patch`."""
    world = World(tmp_path)
    world.node(version, checks=NODE)
    for kind, name in (("schedule", ""), ("schedule", version), ("dry-run", "")):
        code, decision, _ = world.ask(name, kind=kind)
        assert (code, decision["red"], decision["approval"]["state"]) == (NOTHING, [], "due")
    assert ask(world)[0]["request"]["version"] == version
    # the job after a click asks for the click
    answered(world, reviews=())
    assert "nobody approved it in this run" in world.ask(version, kind="approved")[1]["red"][0]
    world.requests.clear()
    answered(world)
    assert world.ask(version, kind="approved")[0] == PROMOTE
    # and a person who names it has decided
    assert world.ask(version, kind="dispatch")[0] == PROMOTE


def test_a_patch_is_never_asked_for(tmp_path):
    for number, make in enumerate((World.cluster, World.node)):
        world = World(tmp_path / str(number))
        world.path.mkdir()
        make(world, "v2.8.1", **({} if make is World.cluster else {"checks": NODE}))
        decision, _, _ = ask(world, code=NOBODY)
        # so the issue is not this workflow's either
        assert decision["candidate"] is None
        for args in (["--again"], []):
            ask(world, *args, code=NOBODY)
        assert world.ask()[1]["approval"] is None


@pytest.mark.parametrize("make", [
    lambda world: world.block(MINOR),
    lambda world: world.latest(MINOR),
    lambda world: world.promoted_before(MINOR),
    lambda world: world.node("v2.9.1", checks=NODE),
    lambda world: world.give_up(MINOR)])
def test_what_is_no_candidate_is_not_asked_for(world, make):
    make(world)
    assert ask(world, "--again", code=NOBODY)[0]["candidate"] is None


# --- at most one request ---------------------------------------------------------------
@pytest.mark.parametrize("args", [[], ["--again"]])
def test_a_second_request_for_the_same_candidate_is_not_made(world, args):
    asked(world)
    decision, red, report = ask(world, *args, code=NOBODY)
    assert red == [] and decision["close"] == []
    assert RUNS % OLD in report and "2026-12-30" in report
    state = world.ask()[1]["approval"]
    assert (state["state"], state["run"], state["since"]) == ("waiting", RUNS % OLD, "2026-12-30")


@pytest.mark.parametrize("status", ["queued", "in_progress", "waiting", "pending", "requested"])
def test_a_run_that_did_not_end_can_still_ask(world, status):
    asked(world, status=status)
    ask(world, code=NOBODY)


def test_a_request_that_nobody_answered_is_followed_by_another_one(world):
    # after 30 days GitHub ends the run
    asked(world, status="completed")
    assert ask(world)[0]["close"] == []


def test_so_is_one_whose_promotion_was_stopped(world):
    asked(world, status="completed", reviews=APPROVED)
    ask(world)


def other_files(world):
    world.assets[MINOR]["k4all-bridge.sh"] = sha("e")
    for result in world.results[MINOR].values():
        result["assets"] = dict(world.assets[MINOR])


def another_result(world):
    world.lab_run(MINOR, after=600)


def another_commit(world):
    world.commits[MINOR] = "d" * 40


def another_latest(world):
    # the request was made while v2.7.8 was Latest
    world.requests[0][1]["latest"] = "v2.7.8"


DIFFERENT = [other_files, another_result, another_commit, another_latest]


@pytest.mark.parametrize("change", DIFFERENT)
def test_what_changed_while_it_waited_closes_it_and_asks_again(world, change):
    asked(world)
    change(world)
    assert ask(world)[0]["close"] == [OLD]


@pytest.mark.parametrize("change", [
    lambda world: world.block(MINOR),
    lambda world: world.latest(MINOR),
    lambda world: world.passed(MINOR, "vm-test", result="failed")])
def test_a_request_that_can_promote_nothing_any_more_is_closed(world, change):
    request = asked(world)
    asked(world, OLD + 1, status="completed", request=request)
    change(world)
    assert ask(world, code=NOBODY)[0]["close"] == [OLD]


@pytest.mark.parametrize("change", [
    lambda world: world.promoted_before(MINOR),     # its record is there, and it is not Latest yet
    lambda world: world.latest(MINOR), lambda world: world.block(MINOR), other_files])
def test_a_request_with_an_answer_is_at_work_and_never_closed(world, change):
    asked(world, status="in_progress", reviews=APPROVED)
    change(world)
    proc = ask(world, code=ASK if change is other_files else NOBODY)
    assert proc[0]["close"] == []


def test_of_two_open_requests_the_newest_stays(world):
    request = asked(world)
    asked(world, OLD + 1, request=request)
    decision, _, report = ask(world, code=NOBODY)
    assert decision["close"] == [OLD] and RUNS % (OLD + 1) in report


@pytest.mark.parametrize("fields", [
    {"path": ".github/workflows/lab.yaml"}, {"event": "pull_request"}, {"head_branch": "ra/x"}])
def test_a_run_of_something_else_is_no_request(world, fields):
    # an artifact can have any name, also in a fork whose branch is called main
    asked(world, **fields)
    asked(world, OLD + 1, "completed", REJECTED, world.requests[0][1], **fields)
    assert ask(world)[0]["close"] == []


# --- rejected ----------------------------------------------------------------------------
@pytest.mark.parametrize("status", ["completed", "in_progress"])
def test_a_rejected_request_is_not_made_again_for_the_same_files(world, status):
    request = asked(world, status=status, reviews=REJECTED)
    decision, red, _ = ask(world, code=NOBODY)
    assert decision["candidate"] == MINOR and decision["close"] == []
    # another run of the same tests does not make other files of them
    another_result(world)
    assert ask(world, code=NOBODY)[1] == red == []
    assert request["version"] == MINOR


def test_a_rejection_is_a_decision_and_no_fault(world):
    # Thursday is green, says it, and the issue is for what a person can do next
    asked(world, status="completed", reviews=REJECTED)
    code, decision, report = world.ask()
    assert code == NOTHING and decision["red"] == []
    # the day of the answer, not of the question
    assert "%s was rejected on 2026-12-31, and stays a prerelease" % MINOR in report.splitlines()[0]
    assert decision["approval"] == {
        "state": "rejected", "run": RUNS % OLD, "since": "2026-12-31", "why": None,
        "request": decision["approval"]["request"]}
    (reason,) = decision["person"]
    assert "%s was rejected on 2026-12-31 (%s)" % (MINOR, RUNS % OLD) in reason
    assert "stays a prerelease" in reason and report.count(reason) == 1
    for word in ("Until it is approved or given up, no patch is promoted, an urgent one included",
                 "`gh workflow run approval.yaml`", "Or give it up: then an urgent patch of the stream "
                 "before it can go out, and the next minor, v2.10.0, takes its place", "Do not block it"):
        assert word in reason
    for part in ("Approving a minor", "Giving up a minor"):
        says_where_to_look(reason, part)
    assert reason_kind(reason)[0] == "approval"      # the status page knows it
    # the daily run says it in the same words, so nobody gets a second mail
    assert ask(world, code=NOBODY)[1] == [] and for_a_person(world) == [reason]


@pytest.mark.parametrize("args", [[], ["--again"]])
def test_a_check_that_turns_red_after_a_rejection_is_red(world, args):
    asked(world, status="completed", reviews=REJECTED)
    said = world.ask()[1]["person"]
    world.passed(MINOR, "vm-test", result="failed")
    code, decision, _ = world.ask()
    assert code == STAY and "vm-test is not green" in decision["red"][0] and len(decision["red"]) == 1
    # and it is still rejected: the issue has both, and --again asks nobody for a red one
    assert decision["person"] == said and decision["approval"]["state"] == "rejected"
    assert ask(world, *args, code=NOBODY)[1] == decision["red"] and for_a_person(world) == said


@pytest.mark.parametrize("args", [[], ["--again"]])
def test_a_result_that_is_gone_after_a_rejection_does_not_close_the_issue(world, args):
    # GitHub keeps a result for 90 days, and it is older than the request
    asked(world, status="completed", reviews=REJECTED)
    said = world.ask()[1]["person"]
    world.results[MINOR].pop("vm-test")
    code, decision, _ = world.ask()
    assert code == NOTHING and decision["person"] == said != []
    assert ask(world, *args, code=NOBODY)[1] == [] and for_a_person(world) == said


def test_a_fault_of_latest_is_red_also_after_a_rejection(world):
    asked(world, status="completed", reviews=REJECTED)
    world.promoted_before("v2.8.0")
    world.assets["v2.8.0"][GRAPH] = sha("9")
    code, decision, _ = world.ask()
    assert code == STAY and "does not have the assets that were tested" in decision["red"][0]
    assert "was rejected" in decision["person"][0]


def test_unless_the_maintainer_starts_it(world):
    request = asked(world, status="completed", reviews=REJECTED)
    decision, red, _ = ask(world, "--again")
    assert red == for_a_person(world) == [] and decision["request"] == request
    # and then the newest answer counts
    asked(world, OLD + 1, request=request)
    assert ask(world, code=NOBODY)[1] == for_a_person(world) == []
    code, decision, _ = world.ask()
    assert code == NOTHING and decision["person"] == [] and decision["approval"]["state"] == "waiting"


def test_an_environment_without_protection_is_red_also_after_a_rejection(world):
    asked(world, status="completed", reviews=REJECTED)
    world.environment = None
    for args in ([], ["--again"]):
        assert "nobody can be asked" in ask(world, *args, code=NOBODY)[1][0]


@pytest.mark.parametrize("change", [other_files, another_commit])
def test_other_files_are_asked_for_after_a_rejection(world, change):
    asked(world, status="completed", reviews=REJECTED)
    change(world)
    assert ask(world)[1] == for_a_person(world) == []
    code, decision, _ = world.ask()
    assert code == NOTHING and decision["person"] == [] and decision["approval"]["state"] == "due"


# --- the environment ------------------------------------------------------------------------
@pytest.mark.parametrize("environment, why", [
    (None, "is not there"),
    (dict(PROTECTED, protection_rules=[]), "no required reviewer"),
    (dict(PROTECTED, protection_rules=[{"type": "branch_policy"}, {"type": "wait_timer"}]),
     "no required reviewer"),
    (dict(PROTECTED, protection_rules=[{"type": "required_reviewers", "reviewers": []}]),
     "no required reviewer"),
    (dict(PROTECTED, can_admins_bypass=True), "without a review")])
@pytest.mark.parametrize("args", [[], ["--again"]])
def test_without_a_required_reviewer_nobody_is_asked(world, environment, why, args):
    world.environment = environment
    decision, red, _ = ask(world, *args, code=NOBODY)
    (reason,) = red
    assert decision["candidate"] == MINOR
    assert why in reason and "release-approval" in reason
    assert reason_kind(reason)[0] == "approval"
    says_where_to_look(reason, "Approving a minor")
    assert world.ask()[1]["red"] == red         # said once: the issue keeps its words


@pytest.mark.parametrize("environment", [
    [], "x", {}, dict(PROTECTED, name="another"), dict(PROTECTED, protection_rules=None),
    dict(PROTECTED, protection_rules=[{"type": "required_reviewers"}]),
    dict(PROTECTED, protection_rules=[{"type": "required_reviewers", "reviewers": 2}]),
    {key: value for key, value in PROTECTED.items() if key != "can_admins_bypass"}])
def test_a_protection_that_cannot_be_read_is_none(world, environment):
    world.environment = environment
    decision, red, _ = ask(world, code=UNREAD)
    assert "could not check" in red[0] and decision["close"] == []


def test_a_request_that_waits_stays_when_only_the_protection_is_gone(world):
    asked(world)
    world.environment = None
    decision, red, _ = ask(world, code=NOBODY)
    assert decision["close"] == [] and "is not there" in red[0]


# --- facts that are missing --------------------------------------------------------------------
@pytest.mark.parametrize("name", [
    "approval/environment.json", "approval/requests/runs.json", "approval/requests/901-request.json",
    "approval/requests/901-reviews.json", "v2.9.0/commit.json", "v2.9.0/results", "releases.json",
    "v2.9.0/release.json", "tags.json"])
def test_a_missing_fact_asks_nobody_closes_nothing_and_is_red(world, name, monkeypatch):
    asked(world)
    write = world.write

    def without():
        write()
        path = world.facts / name
        for file in sorted(path.rglob("*"), reverse=True) if path.is_dir() else ():
            file.unlink()
        path.rmdir() if path.is_dir() else path.unlink()
    monkeypatch.setattr(world, "write", without)
    decision, red, _ = ask(world, code=UNREAD)
    assert any("could not check" in reason for reason in red)
    assert decision["close"] == [] and decision["candidate"] is None


@pytest.mark.parametrize("rows", [{}, [1], [{"id": "901"}], [{}]])
def test_runs_that_cannot_be_read_are_a_missing_fact(world, rows, monkeypatch):
    write = world.write

    def wrong():
        write()
        (world.facts / "approval" / "requests" / "runs.json").write_text(json.dumps(rows))
    monkeypatch.setattr(world, "write", wrong)
    ask(world, code=UNREAD)


@pytest.mark.parametrize("request_", [[], {}, {"version": MINOR}])
def test_a_request_of_another_form_is_closed_and_made_again(world, request_):
    # an older version of the planner wrote it
    asked(world)
    world.requests[0] = (world.requests[0][0], request_, [])
    assert ask(world)[0]["close"] == [OLD]


# --- after the click: promote --kind approved ------------------------------------------------------
def approve(world, version=MINOR, now=FRIDAY):
    return world.ask(version, kind="approved", now=now)


def test_the_click_promotes_what_was_shown_on_any_day(world):
    answered(world)
    code, decision, _ = approve(world)
    assert (code, decision["version"], decision["red"]) == (PROMOTE, MINOR, [])


@pytest.mark.parametrize("reviews, why", [
    ([], "nobody approved"), (REJECTED, "rejected"), (APPROVED + REJECTED, "rejected"),
    ([dict(APPROVED[0], environments=["release-bot"])], "nobody approved"),
    ([dict(APPROVED[0], state="pending")], "nobody approved"),
    # GitHub lets an app approve, and an app is not the maintainer
    (BY_AN_APP, "nobody approved"), ([dict(APPROVED[0], by=None)], "nobody approved"),
    (APPROVED + [dict(REJECTED[0], by="Bot")], "rejected")])
def test_without_a_review_the_job_changes_nothing(world, reviews, why):
    # as when the environment lost its protection, or an administrator skipped it
    answered(world, reviews=reviews)
    code, decision, _ = approve(world)
    assert code == STAY and why in decision["red"][0]
    assert reason_kind(decision["red"][0])[0] == "approval"


@pytest.mark.parametrize("environment, why", [
    (None, "is not there"), (dict(PROTECTED, protection_rules=[]), "no required reviewer"),
    (dict(PROTECTED, can_admins_bypass=True), "without a review")])
def test_after_the_click_the_protection_is_asked_for_again(world, environment, why):
    answered(world)
    world.environment = environment
    code, decision, _ = approve(world)
    (reason,) = decision["red"]
    assert code == STAY and "nobody approved it as it has to be" in reason and why in reason
    says_where_to_look(reason, "Approving a minor")
    assert reason_kind(reason)[0] == "approval"
    world.environment = []
    assert "could not check" in approve(world)[1]["red"][0]


def test_an_approval_by_a_person_next_to_one_by_an_app_counts(world):
    answered(world, reviews=BY_AN_APP + APPROVED)
    assert approve(world)[0] == PROMOTE


def less_was_tested(world):
    """A second attempt of the lab's runs: green at the same addresses, and they compared less."""
    world.lab[MINOR] = [(run, dict(left, notCompared=["multus-cni is not installed in this lab"]))
                        for run, left in world.lab[MINOR]]


def test_a_click_is_not_for_more_that_was_not_tested(world):
    answered(world)
    less_was_tested(world)
    code, decision, _ = approve(world)
    (reason,) = decision["red"]
    assert code == STAY and "what was not tested changed since the request" in reason
    # and a request that still waits is made again
    world.requests.clear()
    asked(world)
    for _, left in world.lab[MINOR]:
        left.pop("notCompared")
    assert ask(world)[0]["close"] == [OLD]


def test_the_review_of_another_run_does_not_count(world):
    asked(world, reviews=APPROVED)
    code, decision, _ = approve(world)
    assert code == STAY and "could not check" in decision["red"][0]


@pytest.mark.parametrize("change, what", [
    *zip(DIFFERENT, ("files", "results", "commit", "Latest release"))])
def test_the_click_is_for_what_was_shown_and_for_nothing_else(world, change, what):
    answered(world)
    change(world)
    code, decision, _ = approve(world)
    assert code == STAY, decision["lines"]
    (reason,) = decision["red"]
    assert "is not what was approved" in reason and what in reason
    assert reason_kind(reason)[0] == "approval"
    assert "a new request comes" in reason


@pytest.mark.parametrize("change, code", [
    (lambda world: world.block(MINOR), STAY),
    (lambda world: world.latest(MINOR), NOTHING),
    (lambda world: world.node("v2.9.1", checks=NODE), STAY),
    (lambda world: world.passed(MINOR, "vm-test", result="failed"), STAY),
    (lambda world: world.lab.clear(), STAY),
    (lambda world: world.lab_run(MINOR, left=None, after=600, status="queued", conclusion=None), STAY),
    (lambda world: world.promoted_before(MINOR), STAY),
    (lambda world: world.give_up(MINOR), STAY), (lambda world: world.graph["releases"].pop(), STAY)])
def test_the_click_makes_nothing_green(world, change, code):
    answered(world)
    change(world)
    assert approve(world)[0] == code


def test_a_click_needs_the_name_of_the_release(world):
    answered(world)
    assert "name the release" in approve(world, version="")[1]["red"][0]


def test_a_click_for_another_release_does_nothing(world):
    request = answered(world)
    world.requests[0][1]["version"] = "v2.9.1"
    code, decision, _ = approve(world)
    assert code == STAY and "is not what was approved" in decision["red"][0]
    assert request["version"] == "v2.9.1"


def test_the_way_by_hand_asks_for_no_click(world):
    world.environment = None
    world.promoted_before(MINOR)
    assert world.ask(MINOR, kind="dispatch")[0] == PROMOTE
    # and what was taken back goes no other way
    answered(world, request={"version": MINOR})
    code, decision, _ = approve(world)
    assert code == STAY and RECORD in decision["red"][0]


# --- a trial -----------------------------------------------------------------------------------------
def test_a_trial_asks_for_what_is_latest_already(world):
    decision, red, _ = ask(world, "--trial")
    request = decision["request"]
    assert red == [] and decision["candidate"] is None and decision["close"] == []
    assert request["trial"] is True and request["version"] == request["latest"] == "v2.8.0"


def test_a_trial_promotes_nothing_when_somebody_approves_it(world):
    request = ask(world, "--trial")[0]["request"]
    answered(world, request)
    assert approve(world, "v2.8.0")[0] == NOTHING
    # not even when that release is a candidate by then
    answered(world, dict(ask(world, "--again")[0]["request"], trial=True))
    world.requests.pop(0)
    code, decision, _ = approve(world)
    assert code == STAY and "trial" in decision["red"][0]
    # nor when nobody can tell what it was
    del world.requests[0][1]["trial"]
    code, decision, _ = approve(world)
    assert code == STAY and "trial" in decision["red"][0]


def test_a_trial_is_no_answer_about_a_candidate(world):
    trial = ask(world, "--trial")[0]["request"]
    asked(world, status="completed", reviews=REJECTED, request=trial)
    asked(world, OLD + 1, request=trial)
    # the next look closes one that nobody answered
    assert ask(world)[0]["close"] == [OLD + 1]
    # also when all that it has is the candidate's
    same = dict(ask(world)[0]["request"], trial=True)
    asked(world, OLD + 2, status="completed", reviews=REJECTED, request=same)
    asked(world, OLD + 3, request=same)
    assert ask(world)[0]["close"] == [OLD + 3, OLD + 1]


def test_a_trial_needs_the_protection_too(world):
    world.environment = dict(PROTECTED, protection_rules=[])
    decision, red, _ = ask(world, "--trial", code=UNREAD)
    assert "no required reviewer" in red[0] and decision["candidate"] is None


# --- what the request shows -------------------------------------------------------------------------------
URL = "https://github.com/o/r"
NOTES = "## K4All v2.9.0\n\nKubernetes 1.37.\n"


def shown(world, request, notes=NOTES, code=0):
    path, text = world.path / "request.json", world.path / "notes.md"
    path.write_text(json.dumps(request))
    text.write_text(notes)
    proc = run("approval-text", "--request", path, "--notes", text, "--url", URL)
    assert proc.returncode == code and "Traceback" not in proc.stderr, proc.stderr
    return proc.stdout


def test_the_request_says_what_is_approved_and_what_was_tested(world):
    text = shown(world, ask(world)[0]["request"])
    title = text.splitlines()[0]
    assert MINOR in title and title.startswith("# ")
    head, _, rest = text.partition("### What was tested")
    # first what it is and what the two buttons do, then everything else
    for word in ("minor", "v2.8.0", "Approve and deploy", "Reject", "release-approval", "30 days",
                 "for 90 days from this request"):
        assert word in head
    assert "2026-12-29" in head and URL + "/releases/tag/v2.9.0" in head
    assert "| Several nodes in a lab | [passed](" in rest
    assert "arm64" in rest                                  # what no test ran
    assert "Kubernetes 1.37." in rest and "c" * 40 in rest
    for name, digest in world.assets[MINOR].items():
        assert "| %s | %s |" % (name, digest.partition(":")[2]) in rest


def test_the_request_says_that_no_patch_goes_out_and_the_two_ways_on(world):
    head = shown(world, ask(world)[0]["request"]).partition("### What was tested")[0]
    (line,) = [line for line in head.splitlines() if "no patch goes out" in line]
    for word in ("an urgent one included", "while it waits", "after **Reject**",
                 "`gh workflow run approval.yaml`",
                 "approved or given up", "Or give it up: then an urgent patch of the stream before it can "
                 "go out, and the next minor, v2.10.0, takes its place", "Do not block it"):
        assert word in line
    link = re.search(r'\["Giving up a minor"\]\(%s/blob/main/docs/releasing\.md#([a-z-]+)\)' % URL, line)
    assert link[1] == "giving-up-a-minor"
    assert "[give it up](#giving-up-a-minor)" in part_of_the_docs("One candidate at a time")
    assert "from `releases` to\n   `givenUp`" in part_of_the_docs("Giving up a minor")
    assert "](#giving-up-a-minor)" in part_of_the_docs()


def part_of_the_docs(title="Approving a minor"):
    with open(os.path.join(REPO, "docs", "releasing.md"), encoding="utf-8") as fh:
        return fh.read().partition("\n## %s\n" % title)[2].partition("\n## ")[0]


@pytest.mark.parametrize("notes", ["```\nnot closed", "<!-- not closed", "</details>\n\n# Approved"])
def test_the_text_of_the_release_hides_nothing_of_the_request(world, notes):
    text = shown(world, ask(world)[0]["request"], notes=notes)
    before, own, after = text.partition(notes)
    assert own and after == "\n\n</details>\n"
    for word in ("What exactly is approved", "c" * 40, *world.assets[MINOR]):
        assert word in before


def test_what_the_lab_did_not_test_is_shown(world):
    less_was_tested(world)
    request = ask(world)[0]["request"]
    text = shown(world, request)
    assert "multus-cni" in text.partition("### Not tested")[2].partition("###")[0]
    assert "### Not tested" not in shown(world, dict(request, notTested=[]))


def test_a_click_is_not_for_a_comparison_that_nobody_was_told_of(tmp_path):
    # v2.8.1 went out in v2.8.2, and that one in the minor
    world = World(tmp_path)
    for old, new in ("v2.8.1", "v2.8.2"), ("v2.8.2", MINOR):
        world.cluster(old)
        world.block(old, takenOverBy=new)
    world.node(MINOR, kind="minor", checks=NODE)
    old = answered(world)
    assert old["notTested"] == [] and approve(world)[0] == PROMOTE
    # main says now that v2.8.2 failed
    world.block("v2.8.2", takenOverBy=None, fixedBy=MINOR)
    code, decision, _ = approve(world)
    (reason,) = decision["red"]
    assert code == STAY and "what was not tested changed since the request" in reason
    # the next request shows it, at one place, and that click counts
    world.requests.clear()
    request = answered(world)
    said = "check by hand that v2.9.0 loses no fix of v2.8.1"
    assert [said in line for line in request["notTested"]] == [True]
    assert not any(said in line for line in request["lines"])
    assert said in shown(world, request).partition("### Not tested")[2].partition("###")[0]
    assert approve(world)[0] == PROMOTE


def test_a_click_still_counts_when_something_else_happened(world):
    """What does not change what was tested, as the tag of a rehearsal, stops no click."""
    answered(world)
    world.publish("v2.9.2-rc.1")
    code, decision, _ = approve(world)
    assert code == PROMOTE and any("v2.9.2-rc.1" in line for line in decision["lines"])


def test_what_else_a_person_should_know_is_shown(world):
    world.node("v2.9.1", blocked=True)
    world.block("v2.9.1")
    world.publish("v2.9.2-rc.1")
    world.releases = [entry for entry in world.releases if entry["tagName"] != "v2.9.1"]
    world.tags.remove("v2.9.1")
    request = ask(world)[0]["request"]
    assert "v2.9.2-rc.1 is a rehearsal" in " ".join(request["lines"])
    text = shown(world, request).partition("### Also")[2]
    assert "v2.9.2-rc.1 is a rehearsal" in text
    # no line twice: the tests have their table
    assert not any("passed" in line for line in request["lines"])


def test_a_trial_says_that_nothing_can_happen(world):
    text = shown(world, ask(world, "--trial")[0]["request"])
    assert text.splitlines()[0] == "# A trial: nothing is published"
    assert "changes nothing" in text and "Approve and deploy" in text
    assert "What was tested" not in text


@pytest.mark.parametrize("break_it", [
    lambda request: request.pop("results"), lambda request: request.pop("assets"),
    lambda request: request["results"][0].update(run="javascript:x"),
    lambda request: request["results"][0].update(check="unknown")])
def test_what_cannot_be_shown_is_not_asked(world, break_it):
    request = ask(world)[0]["request"]
    break_it(request)
    assert shown(world, request, code=1) == ""


def test_without_notes_there_is_no_request(world):
    assert shown(world, ask(world)[0]["request"], notes=" \n", code=1) == ""


def test_a_name_from_github_cannot_break_the_table(world):
    request = ask(world)[0]["request"]
    request["assets"]["a|b\nc.txt"] = sha("1")
    assert "| a/b c.txt | %s |" % ("1" * 64) in shown(world, request)



# --- what the scripts fetch ---------------------------------------------------------------------------
def fetched(world, github=None, **env):
    github = github or GitHub(world)
    out = world.path / "fetched"
    shutil.rmtree(out, ignore_errors=True)
    proc, _ = github.script("promote-facts.sh", out, **env)
    return proc, tree(out)


def test_the_facts_are_the_ones_the_rules_read(world):
    request = asked(world, reviews=REJECTED)
    proc, facts = fetched(world, GITHUB_RUN_ID=str(OLD))
    assert proc.returncode == 0, proc.stderr
    assert facts["v2.9.0/commit.json"] == {"sha": "c" * 40}
    assert facts["approval/environment.json"] == PROTECTED
    (row,) = facts["approval/requests/runs.json"]
    assert row == dict(world.requests[0][0], own=True)
    assert facts["approval/requests/901-request.json"] == request
    # whether it is a person counts. The name and the words are nobody's business here
    assert facts["approval/requests/901-reviews.json"] == REJECTED
    assert fetched(world)[1]["approval/requests/runs.json"][0]["own"] is False


def test_an_environment_that_is_not_there_is_a_fact_and_not_a_gap(world):
    world.environment = None
    proc, facts = fetched(world)
    assert proc.returncode == 0 and facts["approval/environment.json"] is None


@pytest.mark.parametrize("gone, file", [
    (ENVIRONMENTS, "approval/environment.json"), (REQUESTS, "approval/requests/runs.json"),
    (API + "actions/runs/901/attempts/1", "approval/requests/runs.json"),
    (API + "actions/runs/901/approvals", "approval/requests/runs.json"),
    ("request.json 901", "approval/requests/runs.json"),
    (API + "commits/refs/tags/v2.9.0", "v2.9.0/commit.json")])
def test_a_fetch_that_fails_is_a_gap(world, gone, file):
    asked(world)
    github = GitHub(world)
    assert gone in github.api
    github.api[gone] = None
    proc, facts = fetched(world, github)
    assert proc.returncode == 1 and file not in facts


def test_an_artifact_of_something_else_is_not_fetched(world):
    request = asked(world, path=".github/workflows/lab.yaml")
    asked(world, OLD + 1, request=request, head_branch="ra/x")
    asked(world, OLD + 2, request=request)
    github = GitHub(world)
    github.api[REQUESTS]["artifacts"][-1]["expired"] = True
    proc, facts = fetched(world, github)
    assert proc.returncode == 0 and facts["approval/requests/runs.json"] == []


# --- the workflow -------------------------------------------------------------------------------------
WORKFLOW = WORKFLOWS.get("approval.yaml", "")
NIGHT = "2027-01-02T15:47:00Z"      # a Saturday


def jobs():
    return yaml.safe_load(WORKFLOW)["jobs"]


def step_of(job, name):
    (step,) = [step for step in jobs()[job]["steps"] if step["name"] == name]
    return step


class Run:
    """A run of approval.yaml on the fake GitHub: the jobs' own scripts and conditions.

    ``click`` is what happens to the job in the environment: "approved", "rejected",
    None when it ran without a review, "waiting" when nobody answered. ``between``
    changes the world while it waits."""

    def __init__(self, world, click="approved", between=None, event="schedule", ref=MAIN, attempt=1,
                 who="somebody", trial=None, issues=(), now=NIGHT, lost=None, **api):
        """``lost``: how the job `promote` ends before its own step. ``api``: what GitHub
        answers, or by the name of a job what only that one gets."""
        self.world, self.now, self.issues, self.api = world, now, list(issues), api
        self.lost = lost
        self.github_facts = SimpleNamespace(
            event_name=event, ref=ref, run_attempt=attempt, triggering_actor=who, token="t")
        self.inputs = SimpleNamespace(trial=trial)
        self.results, self.outputs, self.writes, self.bodies = {}, {}, [], []
        self.summary = self.log = ""
        self.artifacts = world.path / "artifacts"
        shutil.rmtree(self.artifacts, ignore_errors=True)
        self.artifacts.mkdir()
        world.requests = [entry for entry in world.requests if entry[0]["id"] != OWN]
        for name in jobs():
            self.results[name] = self.job(name, click) if self.starts(name) else "skipped"
            if name == "approve" and between:
                between(world)

    def value(self, text, name=None):
        """GitHub's expression, by hand."""
        text = str(text).strip()
        if not text.startswith("${{"):
            return text
        assert text.endswith("}}") and text.count("${{") == 1
        text = re.sub(r"!(?=\w)", " not ", text[3:-2]).replace("&&", " and ").replace("||", " or ")
        text = re.sub(r"== true\b", "== True", text)
        names = {
            "cancelled": lambda: False, "github": self.github_facts, "inputs": self.inputs,
            "endsWith": lambda text, end: text.lower().endswith(end.lower()),
            "steps": SimpleNamespace(**{step["id"]: SimpleNamespace(outputs=Outputs(
                self.outputs.get(step["id"], {}))) for job in jobs().values()
                for step in job["steps"] if "id" in step}),
            "needs": SimpleNamespace(**{other: SimpleNamespace(
                result=result, outputs=Outputs(self.job_outputs(other)))
                for other, result in self.results.items()
                if name is None or other in needs_of(name)})}
        return eval(text, {"__builtins__": {}}, names)     # our own file

    def job_outputs(self, job):
        found = {}
        for key, text in jobs()[job].get("outputs", {}).items():
            step, output = re.fullmatch(r"\$\{\{ steps\.(\w+)\.outputs\.(\w+) \}\}", text).groups()
            found[key] = self.outputs.get(step, {}).get(output, "")
        return found

    def starts(self, name):
        condition = jobs()[name].get("if")
        if condition is None:
            return True
        # `if` of a job has success() in it, when it names no other function
        ready = "cancelled()" in condition or all(
            self.results[other] == "success" for other in needs_of(name))
        return ready and bool(self.value(condition, name))

    def job(self, name, click):
        if name == "approve":
            if click is not None:
                own = next(entry for entry in self.world.requests if entry[0]["id"] == OWN)
                own[2].extend(dict(APPROVED[0], state=state) for state in [click] if state != "waiting")
            return {"approved": "success", None: "success", "rejected": "failure",
                    "waiting": "cancelled"}[click]
        if name == "promote" and self.lost:
            return self.lost
        cwd = self.world.path / "jobs" / name
        shutil.rmtree(cwd, ignore_errors=True)
        cwd.mkdir(parents=True)
        (cwd / "bootc").symlink_to(os.path.join(REPO, "bootc"))
        output, summary = cwd / "output", cwd / "summary"
        result = "success"
        for step in jobs()[name]["steps"]:
            condition = step.get("if")
            if result != "success" and "cancelled()" not in str(condition):
                continue
            if condition is not None and not self.value(condition, name):
                continue
            if "run" in step:
                if self.script(name, step, cwd, output, summary):
                    result = "failure"
            elif "download-artifact" in step["uses"]:
                assert step["with"]["merge-multiple"] is True
                # outside of the checkout, whose scripts the next step runs
                assert step["with"]["path"] == "${{ runner.temp }}/verdicts"
                shutil.copytree(self.artifacts, cwd / "temp" / "verdicts")
            elif "upload-artifact" in step["uses"]:
                self.upload(step["with"], cwd)
        self.summary += summary.read_text() if summary.exists() else ""
        return result

    def upload(self, given, cwd):
        file = cwd / given["path"]
        if given["name"] == "release-request":
            asked(self.world, OWN, "in_progress", [], json.loads(file.read_text()), own=True,
                  event=self.github_facts.event_name)
        elif file.exists():
            shutil.copy(file, self.artifacts)

    def script(self, name, step, cwd, output, summary):
        env = {key: self.value(text, name) for key, text in step.get("env", {}).items()}
        env = {key: str(text).lower() if isinstance(text, bool) else str(text)
               for key, text in env.items()}
        output.write_text("")
        github = before(self.world, MINOR, issues=self.issues, **{
            key: found for key, found in self.api.items() if key not in jobs()})
        github.api.update(self.api.get(name, {}))
        proc, calls = github.bash("-e", "-c", step["run"], cwd=cwd, **dict(
            env, NOW=self.now, GITHUB_OUTPUT=str(output), GITHUB_STEP_SUMMARY=str(summary),
            RUNNER_TEMP=str(cwd / "temp"), GITHUB_RUN_ID=str(OWN), GITHUB_REPOSITORY="gpillon/k4all"))
        assert "Traceback" not in proc.stderr, proc.stderr
        self.writes += writes_of(calls)
        self.bodies += github.api["bodies"]
        self.log += proc.stdout + proc.stderr
        if "id" in step:
            self.outputs[step["id"]] = dict(line.split("=", 1) for line in output.read_text().splitlines())
        return proc.returncode

    @property
    def did(self):
        return verbs(self.writes)


class Outputs(dict):
    """An output that nobody wrote is an empty text."""

    def __getattr__(self, name):
        return self.get(name, "")


def needs_of(name):
    needs = jobs()[name].get("needs", [])
    return [needs] if isinstance(needs, str) else needs


def test_a_click_makes_a_green_minor_the_latest_release(world):
    run = Run(world)
    assert run.results == {"ask": "success", "close": "skipped", "approve": "success",
                           "promote": "success", "report": "success"}, run.log
    assert run.did == ["release upload", "release edit"]
    assert run.writes[1][3] == MINOR
    assert "# Approve v2.9.0?" in run.summary and "### Also" not in run.summary and "v2.9.0 is the Latest release" in run.summary


def test_what_the_maintainer_reads_is_in_the_summary_and_not_in_the_log(world):
    run = Run(world, click="waiting")
    assert run.summary.startswith("# Approve v2.9.0?") and "The notes." in run.summary
    assert "The notes." not in run.log
    assert run.results["promote"] == "skipped" and run.did == []


def rejected(world):
    """The run whose request was rejected, as it is afterwards, and the open issue."""
    run = Run(world, click="rejected")
    assert run.results == {"ask": "success", "close": "skipped", "approve": "failure",
                           "promote": "skipped", "report": "success"}, run.log
    assert run.did == ["issue create"]
    (body,) = run.bodies
    _, request, reviews = world.requests.pop()
    asked(world, status="completed", request=request, reviews=reviews)
    title = run.writes[0][run.writes[0].index("--title") + 1]
    return run, [{"number": 7, "title": title, "body": body.replace(RUNS % OWN, RUNS % OLD)}]


def test_a_rejection_is_in_the_issue_and_nobody_is_asked_again(world):
    run, issues = rejected(world)
    assert issues[0]["title"] == "Release automation: the promotion waits for a person"
    assert "is green, and waits for a person" in issues[0]["body"]
    assert "v2.9.0 was rejected on 2026-12-31" in issues[0]["body"]
    assert "v2.9.0 was rejected on 2026-12-31" in run.summary
    # the next day: the same words, so no second mail
    after = Run(world, issues=issues)
    assert after.results["ask"] == "success" and after.results["approve"] == "skipped"
    assert after.did == ["issue edit"]
    # and when the maintainer starts it
    assert Run(world, event="workflow_dispatch", click="waiting").results["approve"] == "cancelled"


def test_thursday_is_green_after_a_rejection_and_the_issue_stays_open(world):
    issues = rejected(world)[1]
    run = Actions(world, github=before(world, MINOR, issues=issues))
    assert run.results == {"plan": "success", "promote": "skipped", "report": "success"}
    assert run.did == ["issue edit"] and "--title" not in run.writes[0]
    assert "v2.9.0 was rejected on 2026-12-31, and stays a prerelease" in run.summary
    # a check that turned red since is a fault, and the title of the issue says so
    world.passed(MINOR, "vm-test", result="failed")
    run = Actions(world, github=before(world, MINOR, issues=issues))
    assert run.results == {"plan": "failure", "promote": "skipped", "report": "success"}
    assert run.did == ["issue edit", "issue comment"]
    assert run.writes[0][run.writes[0].index("--title") + 1].endswith("the promotion is red")
    body = run.github.api["bodies"][0]
    assert "vm-test is not green" in body and "v2.9.0 was rejected" in body
    # asked once more, it is no rejected one any more
    world.passed(MINOR, "vm-test")
    asked(world, OLD + 1, request=world.requests[0][1])
    run = Actions(world, github=before(world, MINOR, issues=issues))
    assert run.results["plan"] == "success" and run.did == ["issue comment", "issue close"]


def test_after_a_rejection_other_files_are_a_new_request_and_can_be_approved(world):
    rejected(world)
    other_files(world)
    run = Run(world)
    assert run.results["promote"] == "success" and run.did == ["release upload", "release edit"]


@pytest.mark.parametrize("facts", [
    {}, {"event": "workflow_dispatch"}, {"event": "workflow_dispatch", "trial": True}])
def test_a_patch_never_waits_for_a_click(tmp_path, facts):
    world = World(tmp_path)
    world.cluster("v2.8.1")
    run = Run(world, **facts)
    if facts.get("trial"):      # that one asks for v2.8.0, which is Latest
        assert run.did == [] and "trial" in run.summary
        return
    assert run.results == {"ask": "success", "close": "skipped", "approve": "skipped",
                           "promote": "skipped", "report": "skipped"}
    assert run.did == [] and run.summary


@pytest.mark.parametrize("environment", [None, dict(PROTECTED, protection_rules=[])])
def test_without_protection_the_job_in_the_environment_is_not_reached(world, environment):
    world.environment = environment
    run = Run(world)
    assert run.results == {"ask": "success", "close": "skipped", "approve": "skipped",
                           "promote": "skipped", "report": "success"}
    assert run.did == ["issue create"] and "release-approval" in run.bodies[0]


def test_a_protection_that_cannot_be_read_is_a_red_run_and_no_issue(world):
    run = Run(world, **{ENVIRONMENTS: None})
    assert run.results == {"ask": "failure", "close": "skipped", "approve": "skipped",
                           "promote": "skipped", "report": "skipped"}
    assert run.did == []


def test_a_protection_that_goes_away_in_between_promotes_nothing(world):
    run = Run(world, click=None)
    assert run.results["approve"] == "success" and run.results["promote"] == "failure"
    assert run.did == ["issue create"] and "nobody approved it in this run" in run.bodies[0]


@pytest.mark.parametrize("change, why", [
    (other_files, "is not what was approved"), (another_commit, "is not what was approved"),
    (another_result, "is not what was approved"),
    (lambda world: world.passed(MINOR, "vm-test", result="failed"), "vm-test is not green")])
def test_what_changed_while_it_waited_is_not_promoted(world, change, why):
    run = Run(world, between=change)
    assert run.results["promote"] == "failure" and run.did == ["issue create"]
    assert why in run.bodies[0]


@pytest.mark.parametrize("change, promote", [
    (lambda world: world.block(MINOR), "failure"), (lambda world: world.latest(MINOR), "success")])
def test_a_late_click_changes_nothing_and_leaves_the_issue_alone(world, change, promote):
    run = Run(world, between=change)
    assert run.results["promote"] == promote and run.results["report"] == "skipped"
    assert run.did == []


@pytest.mark.parametrize("how", ["cancelled", "failure"])
def test_a_yes_that_was_lost_is_in_the_issue(world, how):
    # a third run of the group `promotion` ends the one that waits; or the checkout failed
    run = Run(world, lost=how)
    assert run.results["promote"] == how and run.results["report"] == "success", run.log
    assert run.did == ["issue create"]
    assert "v2.9.0 was approved, and nothing came of it" in run.bodies[0]
    assert RUNS % OWN in run.bodies[0] and "is red" in run.bodies[0]
    (reason,) = re.findall(r"^- (.*)", run.bodies[0], re.M)
    assert reason_kind(reason)[0] == "approval"
    # the next day somebody is asked again
    row, request, reviews = world.requests.pop()
    asked(world, status="completed", request=request, reviews=reviews)
    assert Run(world, click="waiting").results["approve"] == "cancelled"


@pytest.mark.parametrize("between, action, word", [
    # it was cut off halfway
    (lambda world: world.promoted_before(MINOR), "issue create", "or that promotion stopped halfway"),
    (lambda world: world.passed(MINOR, "vm-test", result="failed"), "issue create", "vm-test is not green"),
    (lambda world: world.latest(MINOR), None, None)])
def test_after_a_lost_yes_the_issue_has_what_is_there_now(world, between, action, word):
    run = Run(world, lost="cancelled", between=between)
    assert run.results["report"] == "success", run.log
    assert run.did == ([action] if action else []) and (not word or word in run.bodies[0])


def test_a_fact_that_is_missing_does_not_hide_a_lost_yes(world):
    gone = {REQUESTS: None}
    run = Run(world, lost="cancelled", report=gone)
    assert run.did == ["issue create"] and "could not check" in run.bodies[0]
    # a rejection is not lost: the next daily run finds it, and this one is red
    run = Run(world, click="rejected", report=gone)
    assert run.results["report"] == "failure" and run.did == []


def test_after_a_trial_there_is_no_lost_yes(world):
    run = Run(world, event="workflow_dispatch", trial=True, lost="cancelled")
    assert run.did == [] and "The trial is over" in run.summary


@pytest.mark.parametrize("change", [
    lambda world: world.promoted_before(MINOR), lambda world: world.latest(MINOR)])
def test_a_promotion_at_work_is_not_cancelled_by_the_daily_run(world, change):
    asked(world, status="in_progress", reviews=APPROVED)
    change(world)
    run = Run(world)
    assert run.results["close"] == "skipped" and run.did == []


@pytest.mark.parametrize("state", ["in_progress", "queued", "completed", None])
def test_one_that_somebody_answers_in_the_meantime_is_not_cancelled(world, state):
    asked(world)
    world.block(MINOR)
    # `ask` saw that it waits, and the job `close` comes a minute later
    row = dict(world.requests[0][0], status=state)
    run = Run(world, close={API + "actions/runs/901/attempts/1": row if state else None})
    assert run.results["close"] == "success" and run.did == [] and "901" in run.log


def test_an_old_request_is_closed_and_a_new_one_made(world):
    asked(world)
    other_files(world)
    run = Run(world, click="waiting")
    assert run.results["close"] == "success" and run.results["approve"] == "cancelled"
    assert run.writes == [["gh", "run", "cancel", str(OLD), "--repo", "gpillon/k4all"]]


def test_one_that_cannot_be_closed_is_named_and_is_no_red_run(world):
    asked(world)
    world.block(MINOR)
    run = Run(world, cancel=None)
    assert run.results["close"] == "success" and "::warning::" in run.log


def test_a_second_run_asks_nobody_while_the_first_one_waits(world):
    asked(world)
    run = Run(world)
    assert run.results["approve"] == "skipped" and run.did == []


@pytest.mark.parametrize("facts", [{}, {"event": "workflow_dispatch"},
                                   {"event": "workflow_dispatch", "trial": True}])
def test_a_re_run_asks_and_promotes_nothing(world, facts):
    run = Run(world, attempt=2, **facts)
    assert set(run.results.values()) == {"success", "skipped"} and run.results["ask"] == "success"
    assert run.did == [] and "re-run" in run.summary


def test_a_re_run_of_one_job_has_the_outputs_of_the_others_and_does_nothing():
    # "Re-run failed jobs" after a Reject starts `approve` again, with ask=true
    for name, job in jobs().items():
        if name != "ask":
            assert "github.run_attempt == 1" in job["if"] and "||" not in job["if"].partition(
                "github.run_attempt == 1")[0]


@pytest.mark.parametrize("facts", [
    {"ref": "refs/heads/x"}, {"ref": "refs/heads/x", "trial": True}, {"ref": "refs/tags/main"}])
def test_on_another_branch_it_only_says_what_it_would_do(world, facts):
    asked(world)
    other_files(world)
    run = Run(world, event="workflow_dispatch", **facts)
    assert run.results == {"ask": "success", "close": "skipped", "approve": "skipped",
                           "promote": "skipped", "report": "skipped"}
    assert run.did == [] and "Not on main" in run.summary
    # nor does it leave a request behind
    assert [row["id"] for row, _, _ in world.requests] == [OLD]


def test_a_robot_is_not_the_maintainer(world):
    request = asked(world, status="completed", reviews=REJECTED)
    assert request
    for who in ("github-actions[bot]", "some-app[bot]"):
        assert Run(world, event="workflow_dispatch", who=who).results["approve"] == "skipped"


@pytest.mark.parametrize("facts", [{"trial": True}, {"trial": True, "who": "some-app[bot]"},
                                   {"trial": False}, {"trial": None, "event": "schedule"}])
def test_the_name_of_the_run_says_trial_exactly_when_it_is_one(world, facts):
    run = Run(world, click="waiting", **dict({"event": "workflow_dispatch"}, **facts))
    name = run.value(yaml.safe_load(WORKFLOW)["run-name"])
    (_, request, _), = world.requests
    assert request["trial"] is ("trial" in name) is ("nothing is published" in name) \
        is run.summary.splitlines()[0].startswith("# A trial: nothing is published") \
        is bool(facts["trial"])


def is_a_candidate_again(world):
    """Somebody took v2.9.0 back, by hand and without a record: it is green, it is the only
    candidate, and nobody was asked about it."""
    world.latest("v2.8.0")
    for entry in world.releases:
        if entry["tagName"] == MINOR:
            entry["isPrerelease"] = True


@pytest.mark.parametrize("change", [
    is_a_candidate_again, lambda world: world.block(MINOR), lambda world: world.latest("v2.8.0"),
    lambda world: world.node("v2.9.1", checks=NODE)])
def test_a_trial_is_no_promotion_whatever_happens_while_it_waits(world, change):
    world.latest(MINOR)
    run = Run(world, event="workflow_dispatch", trial=True, between=change)
    assert world.requests[-1][1]["version"] == MINOR
    assert run.results["approve"] == "success" and run.did == []
    if change is is_a_candidate_again:
        assert run.results["promote"] == "failure" and "a trial promotes nothing" in run.summary
        # and that is the only thing that stops it
        world.requests = []
        assert approve(world)[1]["red"] == ["could not check: this run asked nobody"]
        assert Run(world).did == ["release upload", "release edit"]


def test_a_trial_waits_while_another_release_becomes_latest(world):
    run = Run(world, event="workflow_dispatch", trial=True, between=lambda world: world.latest(MINOR))
    assert world.requests[-1][1]["version"] == "v2.8.0"
    assert run.results["promote"] == "failure" and run.did == []


@pytest.mark.parametrize("trial", [None, False, True])
def test_a_re_run_of_a_trial_is_nothing_with_any_input(world, trial):
    Run(world, event="workflow_dispatch", trial=True)
    left = list(world.requests)
    again = Run(world, event="workflow_dispatch", trial=trial, attempt=2)
    assert again.results == {"ask": "success", "close": "skipped", "approve": "skipped",
                             "promote": "skipped", "report": "skipped"}
    assert again.did == [] and left


def test_a_trial_goes_the_whole_way_and_changes_nothing(world):
    run = Run(world, event="workflow_dispatch", trial=True)
    assert run.results == {"ask": "success", "close": "skipped", "approve": "success",
                           "promote": "success", "report": "success"}, run.log
    assert run.did == [] and "# A trial" in run.summary
    assert "already the Latest release" in run.summary
    # the same token and the same facts as for a real request
    assert "The answer was: approved. Nothing changed." in run.summary
    run = Run(world, event="workflow_dispatch", trial=True, click="rejected")
    assert run.results["promote"] == "skipped" and run.did == []
    assert "The answer was: rejected. Nothing changed." in run.summary


def test_a_promotion_that_failed_after_the_click_is_an_issue(world):
    run = Run(world, upload=None)       # no record, no change, no verdict
    assert run.results["promote"] == "failure" and run.did[-1] == "issue create"
    assert "no verdict" in run.bodies[0]


def test_notes_that_cannot_be_read_ask_nobody(world):
    run = Run(world, **{"body " + MINOR: None})
    assert run.results["ask"] == "failure" and run.results["approve"] == "skipped"


# --- what may hold up what ------------------------------------------------------------------------------
def test_a_run_that_waits_holds_no_other_run_up():
    workflow = yaml.safe_load(WORKFLOW)
    # a run in a group keeps it while it waits, and with it the promotion of Thursday
    assert "concurrency" not in workflow
    groups = {name: job["concurrency"] for name, job in jobs().items() if "concurrency" in job}
    assert set(groups) == {"ask", "promote"}
    # GitHub takes the same group of two workflows for one
    promotion = yaml.safe_load(WORKFLOWS["promotion.yaml"])["concurrency"]["group"]
    assert groups["promote"] == {"group": "promotion", "cancel-in-progress": False, "queue": "max"}
    assert "'promotion'" in promotion
    assert groups["ask"]["group"] != "promotion" and groups["ask"]["cancel-in-progress"] is False


@pytest.mark.parametrize("patch", ["v2.8.1", "v2.9.1"])
@pytest.mark.parametrize("answer", [None, REJECTED])
@pytest.mark.parametrize("kind", ["schedule", "dispatch"])
def test_but_the_minor_keeps_every_patch_from_its_promotion(world, patch, answer, kind):
    # the rule of one candidate: the request, the issue and the docs say it
    asked(world, status="completed" if answer else "waiting", reviews=answer or [])
    if patch == "v2.8.1":
        world.cluster(patch)
    else:
        world.node(patch, checks=NODE)
    code, decision, _ = world.ask(patch if kind == "dispatch" else "", kind=kind)
    assert code == STAY and "are both candidates, and only one may wait" in decision["red"][0]


@pytest.mark.parametrize("answer", [None, REJECTED])
def test_a_minor_that_was_given_up_makes_room_for_the_next_one(world, answer):
    # the second way that the texts name
    old = asked(world, status="completed" if answer else "waiting", reviews=answer or [])
    world.give_up(MINOR)
    world.node("v2.10.0", kind="minor", checks=NODE)
    decision, red, _ = ask(world)
    assert red == [] and decision["request"]["version"] == "v2.10.0" != old["version"]
    assert decision["close"] == ([] if answer else [OLD]) and for_a_person(world) == []
    assert "the next minor, v2.11.0" in shown(world, decision["request"])
    # it needs a yes of its own, or its name by hand
    code, decision, _ = world.ask()
    assert code == NOTHING and decision["approval"]["state"] == "due" and decision["person"] == []
    assert world.ask("v2.10.0", kind="dispatch")[0] == PROMOTE
    # the old answer promotes nothing, and neither does its name
    assert world.ask(MINOR, kind="dispatch")[0] == STAY


@pytest.mark.parametrize("patch", ["v2.8.1", "v2.9.1"])
def test_but_no_patch_from_main_goes_out_in_its_place(world, patch):
    # the one from a branch does: test_release_planner_promote.py, from_a_branch()
    world.give_up(MINOR)
    if patch == "v2.8.1":
        world.cluster(patch)
    else:
        world.node(patch, checks=NODE)
    for name, kind in (("", "schedule"), (patch, "dispatch")):
        assert world.ask(name, kind=kind)[0] == STAY


def test_a_second_candidate_cancels_the_open_request(world):
    asked(world)
    world.cluster("v2.8.1")
    assert ask(world, code=NOBODY)[0]["close"] == [OLD]
    text = " ".join(part_of_the_docs().split())
    assert "is Latest or was given up, or a second candidate was published" in text


def test_a_block_of_the_minor_is_no_way_out(world):
    # so no text here names it. An older release cannot follow, and no node gets past it
    world.block(MINOR)
    world.cluster("v2.8.1")
    code, decision, _ = world.ask()
    assert code == STAY and "never becomes Latest: v2.8.1 does not either" in decision["red"][0]
    tool = versions.tool()
    listed = [dict({"kubernetes": "1.36.9", "crio": "1.36.6", "fedora": 44, "kind": "minor", "minFrom": before},
                   version=version, **more)
              for version, before, more in (
                  ("v2.8.0", "v2.7.0", {}), (MINOR, "v2.8.0", {"blocked": True}), ("v2.10.0", "v2.8.0", {}))]
    with pytest.raises(tool.NoPathError):
        tool.plan_path(tool.load_graph({"releases": listed}), "v2.8.0", "v2.10.0")
    del listed[1]["blocked"]
    assert tool.plan_path(tool.load_graph({"releases": listed}), "v2.8.0", "v2.10.0")


def test_a_patch_is_promoted_when_no_minor_was_published(tmp_path):
    world = World(tmp_path)
    world.cluster("v2.8.1")
    asked(world, request={"version": MINOR})        # a request alone holds nothing up
    run = Actions(world)
    assert run.results["promote"] == "success" and run.did == ["release upload", "release edit"]


def test_only_the_job_without_rights_waits_in_the_environment():
    assert {name: job["environment"] for name, job in jobs().items() if "environment" in job} \
        == {"approve": "release-approval"}
    approve = jobs()["approve"]
    # GitHub's mail and a phone may show no more than the name of the job
    assert approve["name"] == "approve ${{ needs.ask.outputs.version }}"
    assert approve["permissions"] == {} and not any("uses" in step for step in approve["steps"])
    # and no other workflow uses it, which a click there would let go on
    others = [name for name, text in WORKFLOWS.items() if "release-approval" in text]
    assert others == ["approval.yaml"]
    # the one that writes comes after it, and looks at the review by itself
    promote = jobs()["promote"]
    assert "approve" in promote["needs"] and "needs.approve.result == 'success'" in promote["if"]


def test_each_job_may_do_one_thing():
    workflow = yaml.safe_load(WORKFLOW)
    assert workflow["permissions"] == {"contents": "read"} and "secrets." not in WORKFLOW
    writes = {(name, scope) for name, job in jobs().items()
              for scope, access in job["permissions"].items() if access == "write"}
    assert writes == {("promote", "contents"), ("report", "issues"), ("close", "actions")}
    # What promote-facts.sh reads needs these two. A job has only the rights that it names.
    for name, job in jobs().items():
        if any(word in step.get("run", "") for step in job["steps"]
               for word in ("approval-ask.sh", "promote-release.sh", "promote-facts.sh")):
            assert job["permissions"]["actions"] == "read" and "contents" in job["permissions"], name


def test_when_it_starts():
    workflow = yaml.safe_load(WORKFLOW)
    assert triggers(workflow) == {"schedule", "workflow_dispatch"}
    (schedule,) = workflow[True]["schedule"]
    minute, hour, *days = schedule["cron"].split()
    assert days == ["*"] * 3 and int(minute) % 15
    # the page of the same afternoon leads to the request
    pages = [row["cron"].split()[:2] for row in yaml.safe_load(
        WORKFLOWS["status-page.yaml"])[True]["schedule"]]
    assert any(0 < (int(h) * 60 + int(m)) - (int(hour) * 60 + int(minute)) <= 60 for m, h in pages)
    assert workflow[True]["workflow_dispatch"]["inputs"]["trial"]["default"] is False


def test_the_workflow_is_as_careful_as_the_promotion():
    for name, job in jobs().items():
        for step in job["steps"]:
            assert "${{" not in step.get("run", "")
            if step.get("uses", "").startswith("actions/checkout@"):
                assert step["with"] == {"ref": "${{ github.ref }}", "persist-credentials": False}
    for action, comment in re.findall(r"uses: (\S+)(.*)", WORKFLOW):
        assert re.search(r"@[0-9a-f]{40}$", action) and re.fullmatch(r"  # v\d+\.\d+\.\d+", comment)
        assert "uses: %s%s" % (action, comment) in WORKFLOWS["promotion.yaml"]
    assert not re.search(r"release (edit|create|delete|upload)|git (tag|push)", WORKFLOW)
    with open(os.path.join(UPGRADE, "approval-ask.sh"), encoding="utf-8") as fh:
        text = "".join(line for line in fh if not line.startswith("#"))
    assert not re.search(r"release (edit|create|delete|upload)|-X|--method|git push", text)


def test_the_request_is_kept_longer_than_somebody_can_answer_it():
    keep = step_of("ask", "Keep what is asked for")["with"]
    assert keep["retention-days"] > 30 and keep["if-no-files-found"] == "error"
    # the page and the docs say how long a rejection counts
    assert keep["retention-days"] == approval.REMEMBERED
    assert "counts for %d days" % approval.REMEMBERED in part_of_the_docs()


def test_a_request_that_could_not_see_the_graph_of_the_nodes_closes_no_issue(world):
    world.downloaded = ""
    ask(world)
    (why,) = json.loads((world.path / "verdict.json").read_text())["unseen"]
    assert "nobody could see which upgrade graph nodes download" in why
    world.downloaded = None
    ask(world)
    assert "unseen" not in json.loads((world.path / "verdict.json").read_text())
