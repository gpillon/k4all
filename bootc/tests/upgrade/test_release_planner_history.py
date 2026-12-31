"""The format of the history (k4all#399), how an event is made from the facts, what
may be added, and where the history and GitHub are not the same."""

import copy
import datetime
import json

import pytest
import yaml

import history_facts as facts
from history_facts import (ACCEPTANCES, ACKNOWLEDGEMENTS, SHA, World, a_build, a_lab_run, a_release,
                           a_run, a_ticket)
from planner import run
from release_planner import entries, history, history_events, status
from release_planner.policy import POLICY
from status_facts import HOLDS, MANIFEST, RELEASES, WEB
from test_lab_workflow import WORKFLOWS

UTC = datetime.timezone.utc
THEN = datetime.datetime(2026, 12, 25, 17, 20, 52, tzinfo=UTC)
NOW = datetime.datetime(2026, 12, 26, 12, 0, 0, tzinfo=UTC)
HOSTILE = "<script>alert(1)</script>\"'><a href=\"javascript:alert(3)\">"


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def an_event(**changes):
    event = history.make("release-taken-back", "releases/v2.8.1/taken-back-1", THEN,
                         WEB + "/releases/tag/v2.8.1", NOW, release="v2.8.1", current="v2.8.0")
    return dict(event, **changes)


# --- the format ----------------------------------------------------------------------------
def test_an_event_has_its_time_its_proof_and_a_place_for_the_ai_text():
    event = an_event()
    assert history.problems(event) == []
    assert list(event) == list(history.KEYS)
    assert (event["time"], event["recorded"]) == ("2026-12-25T17:20:52Z", "2026-12-26T12:00:00Z")
    assert event["ai"] is None and event["by"] is None


@pytest.mark.parametrize("hours, later", [(0, False), (24, False), (24.1, True), (900, True)])
def test_an_event_that_was_put_together_later_says_so(hours, later):
    now = THEN + datetime.timedelta(hours=hours)
    event = history.make("release-unblocked", "releases/v2.8.1/unblocked-1", THEN,
                         WEB + "/pull/1", now, release="v2.8.1")
    assert event["later"] is later and history.problems(event) == []
    # and it cannot say the other thing
    assert history.problems(dict(event, later=not later)) == ["later is not what the two times say"]


@pytest.mark.parametrize("changes, word", [
    ({"format": 2}, "format"), ({"format": True}, "format"), ({"id": "../x/y"}, "id"),
    ({"id": None}, "id"), ({"time": "yesterday"}, "time"), ({"recorded": None}, "time"),
    ({"time": "2026-12-27T00:00:00Z"}, "before it happened"), ({"by": "gpillon"}, "nobody"),
    ({"proof": "https://evil.example/x"}, "proof"), ({"proof": WEB + "/pull/1?x=<b>"}, "proof"),
    ({"proof": WEB + "/pull/1/../../../../x"}, "proof"), ({"proof": None}, "proof"),
    ({"ai": "a text"}, "ai"), ({"ai": {}}, "ai"), ({"kind": "party"}, "kind"),
    ({"kind": ["x"]}, "kind"), ({"release": None}, "release"), ({"release": "v2.8.1-rc.1"}, "release"),
    ({"data": {}}, "data"), ({"data": {"current": "v2.8.0", "more": 1}}, "data"),
    ({"data": {"current": "<b>"}}, "data"), ({"data": None}, "data")])
def test_what_is_not_in_the_format_is_no_event(changes, word):
    [problem] = history.problems(an_event(**changes))
    assert word in problem


def test_an_event_has_no_other_field():
    assert history.problems(dict(an_event(), author="somebody"))
    assert history.problems({}) and history.problems([]) and history.problems(None)
    missing = an_event()
    del missing["proof"]
    assert history.problems(missing)


@pytest.mark.parametrize("text", [
    "", "a\nb", "a" * 301, "the disk of node.example.lan", "10.0.12.7 is full", "a\u202eb", 7, None])
def test_a_text_is_short_on_one_line_and_has_no_private_name(text):
    event = history.make("updates-declined", "updates/declined-1", THEN, WEB + "/pull/1", NOW,
                         by="maintainer", what=text)
    assert history.problems(event) == ["data does not fit the kind"]
    if isinstance(text, str) and text:
        clean = dict(event, data={"what": history.cleaned(text)})
        assert history.problems(clean) == []


@pytest.mark.parametrize("count, good", [(1, True), (9999, True), (10_000, False), (10 ** 4299, False),
                                         (0, False), (True, False), ("1", False)])
def test_a_count_has_a_limit(count, good):
    event = history.make("problem-opened", "problems/1/opened", THEN, WEB + "/issues/1", NOW, job="watch",
                         about={"asked": count})
    assert (history.problems(event) == []) is good


def test_every_kind_can_be_written_and_read(world):
    """Each kind comes from the facts of one world, so none is only on paper."""
    everything(world)
    seen = {event["kind"] for event in world.make().events.values()}
    world.add()
    world.releases[0].update(latest=False, prerelease=True)     # v2.8.1, the current one
    world.releases[1]["latest"] = True
    world.now = "2026-12-27T12:00:00Z"
    seen |= {event["kind"] for event in world.make().events.values()}
    assert seen == set(history.KINDS)
    for path, text in {**world.known, **world.files}.items():
        event = json.loads(text)
        assert history.problems(event) == [] and history.path_of(event["id"]) == path
        assert history.shown(path, text) == dict(event, known=True)
        assert history.write(event) == text


def everything(world):
    world.releases[0].update(latest=True, prerelease=False, records=[
        {"name": "promotion-2026-12-26T073712Z.json", "created": "2026-12-26T07:37:12Z", "run": 811}])
    world.releases[1]["latest"] = False
    world.runs["promotion"] = [a_run(811, "2026-12-26")]
    world.lab = [a_lab_run()]
    world.tickets = [a_ticket(289, "2026-12-23T03:54:39Z", "2026-12-25T22:53:26Z", "bot")]
    world.declined = [{"number": 400, "closed": "2026-12-20T10:00:00Z", "by": "person",
                       "title": "chore(pins): traefik 43"}]
    held = {"component": "traefik", "version": "43.3.0", "expires": "2027-02-28", "reason": "x"}
    world.change(before={"pins": {"traefik": "42.0.0"}, RELEASES: world.graph}, after={
        HOLDS: {"holds": [held]}, ACCEPTANCES: {"acceptances": [
            {"component": "cdi", "version": "v1.67.0", "release": "v2.8.0", "reason": "x"}]},
        ACKNOWLEDGEMENTS: {"acknowledgements": [{"advisory": "CVE-2026-7", "reason": "x"}]},
        RELEASES: {"releases": [{"version": "v2.7.0", "blocked": True}]}})
    world.change("e" * 40, "2026-12-24T15:00:00Z", 290, before={
        HOLDS: {"holds": [held]}, RELEASES: {"releases": [{"version": "v2.7.0", "blocked": True}]}},
                 after={RELEASES: {"releases": [{"version": "v2.7.0"}]}})
    world.change("f" * 40, "2026-12-24T16:00:00Z", 291, before={
        RELEASES: {"releases": [{"version": "v2.7.0"}]}}, after={RELEASES: {"releases": [], "givenUp": [
            {"version": "v2.7.0", "date": "2026-12-24", "reason": "x", "wasLatest": True}]}})


# --- the releases --------------------------------------------------------------------------------
def test_a_release_is_published_once_with_its_time_and_its_commit(world):
    world.make()
    published = {event["release"]: event for event in world.of("release-published")}
    # v2.6.8 is before the first release of the history
    assert set(published) == {"v2.7.0", "v2.8.0", "v2.8.1"}
    event = published["v2.8.0"]
    assert event["time"] == "2026-12-24T17:49:47Z" and event["by"] == "maintainer"
    assert event["proof"] == WEB + "/releases/tag/v2.8.0"
    assert event["data"] == {"as": "current", "type": "minor", "commit": SHA["v2.8.0"]}
    assert published["v2.8.1"]["data"] == {
        "as": "candidate", "type": "cluster", "commit": SHA["v2.8.1"]}
    # nobody knows any more who started a build that GitHub does not have
    assert published["v2.7.0"]["by"] is None and published["v2.7.0"]["later"] is True


@pytest.mark.parametrize("row, kind, as_", [
    # the job that publishes an image release makes it Latest at once, or it does not
    ({"latest": True}, "minor", "current"), ({"prerelease": True}, "minor", "candidate"),
    ({"latest": True, "records": [("promotion-2026-12-26T073712Z.json", "2026-12-26T07:37:12Z", 811)]},
     "minor", "candidate"),
    # a cluster patch never was the Latest one at its publication
    ({"latest": True}, "cluster", "candidate"), ({"prerelease": True}, "cluster", "candidate")])
def test_a_release_was_a_candidate_when_its_publication_did_not_make_it_the_latest(world, row, kind, as_):
    world.make().add()
    world.releases.insert(0, a_release("v2.9.0", "2026-12-26T06:00:00Z", **row))
    if row.get("latest"):
        world.releases[2]["latest"] = False
    world.runs["promotion"] = [a_run(811, "2026-12-26")]
    world.tags["v2.9.0"], world.builds["v2.9.0"] = "9" * 40, []
    world.graph["clusterPatches" if kind == "cluster" else "releases"].append({
        "version": "v2.9.0", "kind": "minor", "imageRelease": "v2.8.0", "notes": "x"})
    world.make()
    assert world.one("release-published")["data"]["as"] == as_
    # the publication is one event, and what comes after it another one
    assert len(world.of("release-current")) == (as_ == "candidate" and row.get("latest", False))


@pytest.mark.parametrize("name", ["builds/v2.8.0", "tags", "graph"])
def test_a_release_waits_until_all_that_its_event_says_is_known(world, name):
    whole = world.make().events["releases/v2.8.0/published"]
    if name == "graph":
        minor = world.graph["releases"].pop()
    world.missing = [name]
    world.make()
    # and it did not become the current one in the meantime
    assert "releases/v2.8.0/published" not in world.events and not world.of("release-current")
    assert "releases/v2.8.0/published" in world.said
    world.add()
    world.missing = []
    if name == "graph":
        world.graph["releases"].append(minor)
    assert world.make().events["releases/v2.8.0/published"] == whole


def test_the_facts_of_a_release_that_is_recorded_are_not_missed(world):
    world.make().add()
    world.missing = ["builds/v2.8.0", "builds/v2.7.0"]      # too old to ask for them again
    assert world.make().files == {} and "not known now" not in world.said


def test_the_time_of_another_clock_is_never_after_now(world):
    world.releases[0]["published"] = "2026-12-26T12:03:00Z"
    event = world.make().events["releases/v2.8.1/published"]
    assert event["time"] == event["recorded"] == facts.NOW


def test_the_same_facts_give_nothing_new(world):
    everything(world)
    first = world.make().add().files
    assert first
    world.now = "2026-12-29T12:00:00Z"
    assert world.make().files == {}
    # and with an empty history they give the same files, whenever that is
    world.known = {}
    again = world.make().files
    assert set(again) == set(first)


def test_a_draft_and_a_rehearsal_are_no_release(world):
    world.releases += [a_release("v2.9.0", None, draft=True),
                       a_release("v2.8.2-rc.1", "2026-12-26T00:00:00Z", prerelease=True)]
    assert {event["release"] for event in world.make().events.values()} == {
        "v2.7.0", "v2.8.0", "v2.8.1"}


@pytest.mark.parametrize("event, by", [("schedule", "automation"), ("workflow_dispatch", "maintainer")])
def test_a_promotion_with_a_record_has_its_time_its_run_and_who_decided(world, event, by):
    world.make().add()
    world.releases[0].update(latest=True, prerelease=False, records=[
        {"name": "promotion-2026-12-26T073712Z.json", "created": "2026-12-26T07:37:12Z", "run": 811}])
    world.releases[1]["latest"] = False
    world.runs["promotion"] = [a_run(811, "2026-12-26", event=event)]
    [found] = world.make().events.values()
    assert found["id"] == "releases/v2.8.1/current-1" and found["time"] == "2026-12-26T07:37:12Z"
    assert found["by"] == by and found["proof"] == WEB + "/actions/runs/811"
    assert found["data"] == {"seen": False}


def became_current(world, run=811):
    """The history has everything until then, and a run made v2.8.1 the Latest release."""
    world.make().add()
    world.releases[0].update(latest=True, prerelease=False, records=[
        {"name": "promotion-2026-12-26T073712Z.json", "created": "2026-12-26T07:37:12Z", "run": run}])
    world.releases[1]["latest"] = False


@pytest.mark.parametrize("event", ["schedule", "workflow_dispatch"])
def test_what_somebody_approved_with_a_click_is_a_decision_of_the_maintainer(world, event):
    """Also when a schedule started the run that asked."""
    became_current(world)
    world.runs["promotion"] = [a_run(810, "2026-12-26")]
    world.runs["approval"] = [a_run(811, "2026-12-26", event=event)]
    [found] = world.make().events.values()
    assert found["by"] == "maintainer" and found["proof"] == WEB + "/actions/runs/811"
    assert found["data"] == {"seen": False}


def test_who_decided_is_never_guessed(world):
    """An event is never changed: it waits until the runs can be read."""
    became_current(world)
    world.runs["promotion"] = [a_run(810, "2026-12-26")]
    assert world.make().files == {} and "runs-approval.json" in world.said
    # GitHub does not have that run in either list
    world.runs["approval"] = [a_run(812, "2026-12-26")]
    assert world.make().one("release-current")["by"] is None


def test_a_record_that_could_not_be_read_waits_for_the_next_run(world):
    """history-facts.sh leaves no run then, and the event would have nobody for ever."""
    became_current(world, run=None)
    world.runs["promotion"] = [a_run(811, "2026-12-26")]
    assert world.make().files == {}
    assert "the run that left promotion-2026-12-26T073712Z.json cannot be read" in world.said
    world.releases[0]["records"][0]["run"] = 811
    found = world.make().one("release-current")
    assert found["by"] == "automation" and found["proof"] == WEB + "/actions/runs/811"


def test_a_red_request_for_approval_is_no_problem_of_the_history(world):
    """The issue of the promotion says it, and only what a track keeps has a ticket."""
    world.make().add()
    world.runs["approval"] = [a_run(811, "2026-12-26", conclusion="failure")]
    assert world.make().files == {}


def test_a_release_that_became_current_without_a_record_was_seen(world):
    world.make().add()
    world.releases[0].update(latest=True, prerelease=False)
    world.releases[1]["latest"] = False
    found = world.make().one("release-current")
    assert found["time"] == facts.NOW and found["data"] == {"seen": True} and found["by"] is None
    # the record that somebody adds afterwards makes no second event of it
    world.add()
    world.releases[0]["records"] = [{"name": "promotion.json", "created": "2026-12-26T13:00:00Z",
                                     "run": None}]
    world.now = "2026-12-26T14:00:00Z"
    assert world.make().files == {}


def test_a_record_that_a_person_left_is_a_decision_of_the_maintainer(world):
    world.releases[0].update(latest=True, prerelease=False, records=[
        {"name": "promotion.json", "created": "2026-12-26T08:00:00Z", "run": None}])
    world.releases[1]["latest"] = False
    assert world.make().one("release-current")["by"] == "maintainer"


def test_a_release_is_taken_back_and_comes_again(world):
    world.releases[0].update(latest=True, prerelease=False)
    world.releases[1]["latest"] = False
    world.make().add()
    world.releases[0].update(latest=False, prerelease=True)
    world.releases[1]["latest"] = True
    # every address of GitHub needs some time after a promotion: not yet
    world.now = "2026-12-26T12:30:00Z"
    assert world.make().files == {}
    world.now = "2026-12-26T18:00:00Z"
    [back] = world.make().add().events.values()
    assert back["id"] == "releases/v2.8.1/taken-back-1" and back["kind"] == "release-taken-back"
    assert back["data"] == {"current": "v2.8.0"} and back["time"] == "2026-12-26T18:00:00Z"
    world.now = "2026-12-27T18:00:00Z"
    assert world.make().files == {}
    # a record of the first time does not count for the second one
    world.releases[0].update(latest=True, prerelease=False, records=[
        {"name": "promotion-x.json", "created": "2026-12-26T01:00:00Z", "run": 5},
        {"name": "promotion-2026-12-26T010000Z.json", "created": "2026-12-26T01:00:00Z", "run": 5}])
    world.releases[1]["latest"] = False
    world.now = "2026-12-28T12:00:00Z"
    [again] = world.make().events.values()
    assert again["id"] == "releases/v2.8.1/current-2" and again["data"] == {"seen": True}


def test_a_newer_current_release_takes_nothing_back(world):
    world.make().add()
    world.releases[0].update(latest=True, prerelease=False)
    world.releases[1]["latest"] = False
    assert not world.make().of("release-taken-back")


def test_a_release_that_was_blocked_says_what_came_in_its_place(world):
    world.change(before={RELEASES: {"releases": [{"version": "v2.8.0"}]}}, after={RELEASES: {
        "releases": [{"version": "v2.8.0", "blocked": True, "takenOverBy": "v2.8.1"},
                     {"version": "v2.6.1", "blocked": True}]}})
    event = world.make().one("release-blocked")
    assert event["release"] == "v2.8.0" and event["data"] == {"replacedBy": "v2.8.1"}
    assert event["by"] == "maintainer" and event["proof"] == WEB + "/pull/288"


GONE = {"version": "v2.8.0", "date": "2026-12-24", "reason": "It loses\n  the routes.", "wasLatest": True}


@pytest.mark.parametrize("blocked", [False, True])
def test_a_release_that_was_given_up_says_why(world, blocked):
    # one that was Latest is blocked first: it is no less withdrawn than before
    world.change(before={RELEASES: {"releases": [{"version": "v2.8.0", "blocked": blocked}]}}, after={
        RELEASES: {"releases": [{"version": "v2.9.0"}], "givenUp": [
            dict(GONE, replacedBy="v2.9.0"), dict(GONE, version="v2.6.1")]}})
    made = world.make()
    event = made.one("release-given-up")
    assert event["release"] == "v2.8.0" and event["id"].startswith("releases/v2.8.0/given-up-")
    assert event["data"] == {"reason": "It loses the routes.", "replacedBy": "v2.9.0"}
    assert event["by"] == "maintainer" and event["proof"] == WEB + "/pull/288"
    assert not made.of("release-unblocked") and not made.of("release-blocked")


def test_its_replacement_later_is_no_second_event(world):
    world.change(before={RELEASES: {"releases": [], "givenUp": [GONE]}}, after={
        RELEASES: {"releases": [{"version": "v2.9.0"}], "givenUp": [dict(GONE, replacedBy="v2.9.0")]}})
    assert not world.make().of("release-given-up")


def test_the_publication_of_a_given_up_release_is_still_told(world):
    world.graph["releases"] = [row for row in world.graph["releases"] if row["version"] != "v2.8.0"]
    world.graph["givenUp"] = [GONE]
    published = {event["release"]: event for event in world.make().of("release-published")}
    assert published["v2.8.0"]["data"]["type"] == "minor"


def test_a_given_up_release_is_not_missing_among_the_withdrawn_ones():
    def event(kind, day, **data):
        return dict(history.make(kind, "releases/v2.8.0/%s-1" % kind, THEN.replace(day=day), WEB + "/pull/1",
                                 THEN.replace(day=26), release="v2.8.0", by="maintainer", **data), known=True)
    blocked = event("release-blocked", 24, replacedBy=None)
    assert history.blocked([blocked]) == {"v2.8.0"}
    assert history.blocked([blocked, event("release-given-up", 25, reason="x", replacedBy=None)]) == set()


# --- the tests ---------------------------------------------------------------------------------------
def test_each_attempt_of_a_build_is_an_event(world):
    world.builds["v2.8.0"] = [a_build(attempt=2, by="bot"), a_build(attempt=1, conclusion="failure", fresh="failure",
                                                          ended="2026-12-24T12:00:00Z")]
    first, second = sorted(world.make().of("release-tested"), key=lambda event: event["time"])
    assert first["data"]["result"] == "failed" and second["data"]["result"] == "passed"
    assert first["proof"] == WEB + "/actions/runs/900"
    assert second["proof"] == WEB + "/actions/runs/900/attempts/2"
    assert first["data"]["tests"] == [
        {"name": "code", "from": None, "result": "passed"},
        {"name": "install", "from": None, "result": "failed"},
        {"name": "upgrade", "from": "v2.7.8", "result": "passed"}]
    assert (first["data"]["at"], second["data"]["at"]) == ("tests", None)
    published = [event for event in world.of("release-published") if event["release"] == "v2.8.0"]
    assert published[0]["by"] == "automation"


@pytest.mark.parametrize("jobs, at", [
    ({"release": "failure"}, "publication"), ({"release": "cancelled"}, "publication"),
    ({"fresh": "failure", "release": "skipped"}, "tests"), ({}, None),
    ({"build-image": "failure", "release": "failure"}, "build")])
def test_a_build_that_did_not_pass_says_where_it_ended(world, jobs, at):
    build = a_build(conclusion="failure", **jobs)
    if "build-image" in jobs:
        build["jobs"].append({"name": "build-image (amd64)", "conclusion": "failure"})
    world.builds["v2.8.0"] = [build]
    assert world.make().one("release-tested")["data"]["at"] == at


@pytest.mark.parametrize("conclusion", ["cancelled", "startup_failure", "action_required"])
def test_a_test_that_somebody_stopped_did_not_fail(world, conclusion):
    world.builds["v2.8.0"] = [a_build(conclusion="cancelled", hop=conclusion, release="skipped")]
    data = world.make().one("release-tested")["data"]
    assert (data["result"], data["at"]) == ("no-result", "tests")
    assert [row["result"] for row in data["tests"]] == ["passed", "passed", "not-known"]
    # next to one that failed: GitHub stops the others then
    world.builds["v2.8.0"] = [a_build(conclusion="failure", hop=conclusion, fresh="failure", release="skipped")]
    data = world.make().one("release-tested")["data"]
    assert (data["result"], data["at"]) == ("failed", "tests")
    assert [row["result"] for row in data["tests"]] == ["passed", "failed", "not-known"]


def test_the_jobs_that_publish_are_in_the_build():
    jobs = yaml.safe_load(WORKFLOWS["build.yaml"])["jobs"]
    assert history_events.PUBLISHERS <= set(jobs)
    assert not any("name" in jobs[name] for name in history_events.PUBLISHERS)


def test_a_build_that_runs_or_was_stopped_did_not_fail(world):
    world.builds["v2.8.0"] = [a_build(status="in_progress", conclusion=None)]
    assert not world.make().of("release-tested")
    world.builds["v2.8.0"] = [a_build(conclusion="cancelled")]
    assert world.make().one("release-tested")["data"]["result"] == "no-result"


def test_a_test_in_the_lab_belongs_to_its_release(world):
    world.lab = [a_lab_run(network="cilium")]
    event = world.make().one("lab-tested")
    assert event["id"] == "releases/v2.8.1/lab-700-1" and event["release"] == "v2.8.1"
    assert event["data"] == {"result": "passed", "scenario": "sync", "network": "cilium"}


def test_a_test_with_three_control_planes_has_a_name_of_its_own(world):
    run = a_lab_run()
    world.lab = [dict(run, test=dict(run["test"], controls=True))]
    assert world.make().one("lab-tested")["data"]["scenario"] == "sync-three-control"


@pytest.mark.parametrize("run", [
    a_lab_run(fault="hold"), a_lab_run(graph=True), a_lab_run(named=False),
    a_lab_run(status="in_progress", conclusion=None), a_lab_run(version="v2.8.1-rc.1"),
    a_lab_run(created="2026-12-25T10:00:00Z", ended="2026-12-25T11:00:00Z"),
    a_lab_run(version="v2.6.8"), a_lab_run(version="v9.9.9"),
    # "the newest release": which one that was is in nothing that stays
    a_lab_run(version="latest", scenario="hop"), a_lab_run(version="latest")],
    ids=["on-purpose", "graph", "no-name", "runs", "rehearsal", "before-it-was-out", "old", "unknown",
         "newest", "newest-sync"])
def test_a_run_of_the_lab_that_says_nothing_about_a_release_is_no_event(world, run):
    world.lab = [run]
    assert not world.make().of("lab-tested")


@pytest.mark.parametrize("conclusion, reached, result", [
    ("failure", True, "failed"), ("failure", None, "failed"), ("failure", False, "no-result"),
    ("cancelled", None, "no-result")])
def test_a_run_that_no_lab_took_tested_nothing(world, conclusion, reached, result):
    world.lab = [a_lab_run(conclusion=conclusion, reached=reached)]
    assert world.make().one("lab-tested")["data"]["result"] == result


# --- the updates and the decisions ----------------------------------------------------------------------
def test_a_merge_that_moves_pins_says_what_moved_and_who_decided(world):
    world.change(before={"pins": {"traefik": "42.0.0"}}, after={"pins": {"traefik": "42.4.3"}})
    event = world.make().one("updates-merged")
    assert event["id"] == "updates/merged-" + "d" * 10 and event["by"] == "maintainer"
    assert event["data"] == {"prepared": "automation", "changes": [
        {"name": "traefik", "from": "42.0.0", "to": "42.4.3", "package": True, "step": False}]}


@pytest.mark.parametrize("before, after, rows", [
    # in the place of an older one, one more, one less, and a move in the list
    (["1.19.10"], ["1.19.11"], [("1.19.10", "1.19.11")]), ([], ["1.19.11"], [(None, "1.19.11")]),
    (["1.18.4", "1.19.11"], ["1.18.4"], [("1.19.11", None)]), (["1.18.4"], ["1.18.4"], []),
    (["1.18.4"], ["1.18.5", "1.19.11"], [("1.18.4", "1.18.5"), (None, "1.19.11")]),
    # the oldest ones go, and another one moves: each with its own minor
    (["v1.15.5", "v1.16.5", "v1.19.4"], ["v1.19.5"],
     [("v1.15.5", None), ("v1.16.5", None), ("v1.19.4", "v1.19.5")]),
    (["1.18.4"], ["1.19.11"], [("1.18.4", None), (None, "1.19.11")]),
    # two of one minor: nothing says which of them the new one replaces
    (["1.19.1", "1.19.4"], ["1.19.5"], [("1.19.1", None), ("1.19.4", None), (None, "1.19.5")]),
    (["v1.19.4"], ["1.19.4"], []), (["edge"], ["main"], [("edge", None), (None, "main")])])
def test_a_step_of_an_upgrade_path_is_a_change_too(world, before, after, rows):
    trees = [{MANIFEST: {"spec": {"components": {"cilium": {
        "version": version, "upgradePath": [{"version": step} for step in steps]}}}}}
             for version, steps in (("1.20.5", before), ("1.20.6", after))]
    world.change(before=trees[0], after=trees[1])
    changes = [row for row in world.make().one("updates-merged")["data"]["changes"] if row["name"] == "cilium"]
    assert [(row["from"], row["to"], row["step"]) for row in changes] == [("1.20.5", "1.20.6", False)] + [
        (*row, True) for row in rows]


TRAEFIK = {"name": "traefik", "package": True, "step": False}


def moved_from_an_argument(version, policy="ARG TRAEFIK_VERSION"):
    """The tree of a day on which traefik was a build argument, and its policy said so."""
    return {MANIFEST: {"spec": {"components": {"cilium": {"version": "1.20.5"}}}},
            "bootc/Containerfile": "ARG KUBERNETES_VERSION=1.36.8\nARG TRAEFIK_VERSION=%s\n" % version,
            POLICY: {"components": {"traefik": {"pins": [policy]}}}}


@pytest.mark.parametrize("version, changes", [
    ("42.4.3", []), ("v42.4.3", []), ("42.0.0", [dict(TRAEFIK, **{"from": "42.0.0", "to": "42.4.3"})])])
def test_a_pin_that_moves_to_another_place_is_no_update(world, version, changes):
    after = {MANIFEST: {"spec": {"components": {"cilium": {"version": "1.20.5"},
                                                "traefik": {"version": "42.4.3"}}}}}
    world.change(before=moved_from_an_argument(version), after=after)
    # and back to where it was, which the policy of today does not say either
    world.change("e" * 40, before=after, after=moved_from_an_argument(version))
    found = {event["id"][-1]: event["data"]["changes"] for event in world.make().of("updates-merged")}
    assert found == ({"d": changes, "e": [dict(TRAEFIK, **{"from": "42.4.3", "to": "42.0.0"})]}
                     if changes else {})
    assert "commit" not in world.said


def test_a_component_that_was_not_there_is_new_whatever_the_old_policy_says(world):
    world.change(before=moved_from_an_argument("42.0.0", "ARG SOMETHING_ELSE"),
                 after={MANIFEST: {"spec": {"components": {"traefik": {"version": "42.4.3"},
                                                           "cilium": {"version": "1.20.5"}}}}})
    assert world.make().one("updates-merged")["data"]["changes"] == [
        dict(TRAEFIK, **{"from": None, "to": "42.4.3"})]


def test_the_steps_of_an_upgrade_path_move_with_their_component(world):
    row = {"version": "1.20.5", "upgradePath": [{"version": "1.19.11"}]}
    world.change(before={MANIFEST: {"spec": {"components": {"cni": row}}},
                         POLICY: {"components": {"cilium": {"pins": ["cni.version"]}}}},
                 after={MANIFEST: {"spec": {"components": {"cilium": row}}}})
    assert not world.make().of("updates-merged") and "commit" not in world.said


def test_a_commit_without_a_pull_request_has_no_decider(world):
    world.change(number=None, before={"pins": {"traefik": "42.0.0"}})
    event = world.make().one("updates-merged")
    assert event["by"] is None and event["proof"] == WEB + "/commit/" + "d" * 40


def test_a_hold_is_one_event_for_the_versions_with_the_same_reason(world):
    rows = [{"component": "helm", "version": version, "expires": "2027-06-30", "reason": "Helm 4",
             "public": "k4all works with Helm 3."} for version in ("v4.0.5", "v4.1.4")]
    other = {"component": "ceph", "version": "v21.2.2", "expires": "2027-03-31", "reason": "new"}
    world.change(before={HOLDS: {"holds": []}}, after={HOLDS: {"holds": rows + [other]}})
    world.make()
    held = {event["data"]["name"]: event for event in world.of("update-held")}
    assert held["helm"]["data"] == {"name": "helm", "version": "v4.0.5", "package": False,
                                    "also": ["v4.1.4"], "until": "2027-06-30",
                                    "reason": "k4all works with Helm 3."}
    assert held["ceph"]["data"]["also"] == [] and held["ceph"]["release"] is None


# --- the reason that everybody can read ---
HELD = {"component": "ceph", "version": "v21.2.2", "expires": "2027-03-31", "reason": "look at #7"}
ACCEPTED = {"component": "cdi", "version": "v1.67.0", "release": "v2.8.0", "reason": "look at #7"}
KNOWN = {"advisory": "CVE-2026-7", "reason": "look at #7"}
SENTENCE = "This version has not been tested yet."


@pytest.mark.parametrize("path, row, kind", [
    (HOLDS, HELD, "update-held"), (ACCEPTANCES, ACCEPTED, "change-accepted"),
    (ACKNOWLEDGEMENTS, KNOWN, "advisory-accepted")])
def test_an_event_has_the_public_sentence_and_never_the_reason(world, path, row, kind):
    key = path.split("/")[-1].removesuffix(".yaml")
    world.change(before={path: {key: []}}, after={path: {key: [dict(row, public=SENTENCE)]}})
    world.make()
    assert world.one(kind)["data"]["reason"] == SENTENCE
    world.changes.clear()
    world.change(before={path: {key: []}}, after={path: {key: [row]}})
    assert world.make().one(kind)["data"]["reason"] is None
    # main can say it as long as the event is not in the history
    world.decisions = {path: {key: [dict(row, public=SENTENCE)]}}
    assert world.make().one(kind)["data"]["reason"] == SENTENCE
    # but not one that is about something else
    other = {"version": "v9.9.9"} if "version" in row else {"advisory": "CVE-2026-8"}
    world.decisions = {path: {key: [dict(row, public=SENTENCE, **other)]}}
    assert world.make().one(kind)["data"]["reason"] is None
    assert "look at" not in "".join(world.files.values())


@pytest.mark.parametrize("fields", [{"reason": "another one"}, {"public": "Version 22 waits."}])
def test_two_versions_with_two_reasons_are_two_events(world, fields):
    rows = [dict(HELD, public=SENTENCE), dict(HELD, public=SENTENCE, version="v22.1.0")]
    rows[1].update(fields)
    world.change(before={HOLDS: {"holds": []}}, after={HOLDS: {"holds": rows}})
    world.make()
    assert {event["data"]["version"]: event["data"]["reason"] for event in world.of("update-held")} == {
        "v21.2.2": SENTENCE, "v22.1.0": rows[1]["public"]}


def test_a_sentence_that_comes_later_is_no_new_event(world):
    # two versions with a sentence each, that were held with one reason
    rows = [dict(HELD, version=version) for version in ("v21.2.2", "v22.1.0")]
    world.change(before={HOLDS: {"holds": []}}, after={HOLDS: {"holds": rows}})
    world.make().add()
    said = [dict(row, public="Version %s waits." % row["version"]) for row in rows]
    world.decisions = {HOLDS: {"holds": said}}
    world.change("e" * 40, "2026-12-24T15:00:00Z", 290, before={HOLDS: {"holds": rows}},
                 after={HOLDS: {"holds": said}})
    assert world.make().events == {}


def test_the_decisions_before_the_field_have_their_sentence(world):
    # the release commit of v2.8.0 took them out of the file
    [(cdi, sentence)] = [each for each in history_events.EARLIER.items() if "/cdi/" in each[0]]
    world.change("eaf138ad8c" + "0" * 30, before={ACCEPTANCES: {"acceptances": []}},
                 after={ACCEPTANCES: {"acceptances": [ACCEPTED]}})
    event = world.make().one("change-accepted")
    assert event["id"] == cdi and event["data"]["reason"] == sentence
    # what the hold of Calico said on that day, and not what its entry says since
    held = {"component": "calico", "version": "v3.33.2", "expires": "2027-02-28", "reason": "x"}
    world.changes.clear()
    world.change("db3fe3b1eb" + "0" * 30, before={HOLDS: {"holds": []}}, after={HOLDS: {"holds": [held]}})
    world.decisions = {HOLDS: {"holds": [dict(held, public="It waits for two repairs.")]}}
    assert world.make().one("update-held")["data"]["reason"] == (
        history_events.EARLIER["updates/calico/held-v3.33.2-db3fe3b1eb"])
    for identity, text in history_events.EARLIER.items():
        assert history.ID.fullmatch(identity) and entries.public_problems(text) == []
        assert history.cleaned(text) == text


def test_a_hold_with_another_day_is_a_new_decision_and_no_end(world):
    row = {"component": "ceph", "version": "v21.2.2", "expires": "2027-03-31", "reason": "new"}
    world.change(before={HOLDS: {"holds": [row]}},
                 after={HOLDS: {"holds": [dict(row, expires="2027-06-30")]}})
    world.make()
    assert world.one("update-held")["data"]["until"] == "2027-06-30"
    assert not world.of("hold-ended")


def test_a_pull_request_that_the_bot_closed_was_not_refused(world):
    row = {"number": 400, "closed": "2026-12-20T10:00:00Z", "title": "chore(pins): traefik 43"}
    world.declined = [dict(row, by="bot"), dict(row, number=401, by="person")]
    event = world.make().one("updates-declined")
    assert event["id"] == "updates/declined-401" and event["data"] == {"what": "traefik 43"}


# --- what was red ------------------------------------------------------------------------------------------
def test_a_ticket_says_what_its_reasons_are_about_and_not_what_they_say(world):
    world.tickets = [a_ticket(289, "2026-12-23T03:54:39Z", "2026-12-25T22:53:26Z", "bot", reasons=(
        "traefik 42.4.3 → 43.3.0 (chart major) needs a decision: x", HOSTILE,
        "helm v3 → v4 (component major) needs a decision: x"))]
    world.make()
    opened, closed = world.one("problem-opened"), world.one("problem-closed")
    assert opened["data"] == {"job": "watch", "about": {"decision": 2, "asked": 1}}
    assert closed["by"] == "automation" and closed["data"] == {
        "job": "watch", "since": "2026-12-23T03:54:39Z"}
    assert "alert" not in json.dumps(world.events) and "traefik" not in json.dumps(world.events)


def test_a_ticket_says_what_it_was_about_when_it_was_opened(world):
    world.tickets = [a_ticket(289, "2026-12-23T03:54:39Z", now=("helm v3 → v4 (component major) needs a decision: x",),
                              reasons=("crun 1.31 (v2.7.6) is affected by CVE-2026-1 (high): x. Ship the fix, "
                                       "or, if it does not matter for k4all, acknowledge it",))]
    assert world.make().one("problem-opened")["data"]["about"] == {"security": 1}
    # its text was changed, and GitHub does not have the first one
    world.tickets[0]["first"] = None
    assert world.make().one("problem-opened")["data"]["about"] == {}


def test_a_ticket_that_an_experiment_opened_is_none(world):
    world.tickets = [a_ticket(280, "2026-12-13T06:12:00Z", "2026-12-22T03:40:10Z", "bot", main=False),
                     # too old to ask which run opened it
                     a_ticket(12, "2026-10-13T06:12:00Z", main=None)]
    world.make()
    assert not world.of("problem-opened") and not world.of("problem-closed")
    # and it says nothing of a run of main, which the other one may do
    world.runs["watch"] = [a_run(1, "2026-12-13", "failure")]
    world.tickets.pop()
    assert world.make().one("problem-opened")["id"] == "problems/run-1/opened"
    world.tickets = [a_ticket(12, "2026-12-13T06:12:00Z", main=None)]
    assert not world.make().of("problem-opened")


def test_a_ticket_without_the_mark_is_none_of_a_job(world):
    world.tickets = [dict(a_ticket(5, "2026-12-23T03:54:39Z"), body="- x")]
    assert not world.make().of("problem-opened")


def test_a_red_run_without_a_ticket_is_an_event_with_an_end(world):
    world.runs["vm-weekly"] = [a_run(4, "2026-12-20"), a_run(3, "2026-12-14", event="workflow_dispatch"),
                               a_run(2, "2026-12-13", "failure"), a_run(1, "2026-12-06", "failure"),
                               a_run(9, "2026-11-29")]
    world.make()
    assert world.one("problem-opened")["id"] == "problems/run-1/opened"
    closed = world.one("problem-closed")
    assert closed["id"] == "problems/run-1/closed" and closed["proof"] == WEB + "/actions/runs/3"
    assert closed["data"] == {"job": "vm-weekly", "since": "2026-12-06T06:10:00Z"}


@pytest.mark.parametrize("complete", [True, False])
def test_a_red_run_that_is_started_again_and_passes_has_an_end(world, complete):
    world.runs["vm-weekly"] = [a_run(1, "2026-12-13"), a_run(2, "2026-12-20", "failure")]
    world.make().add()
    # GitHub's list has the last attempt only
    world.complete = complete
    world.runs["vm-weekly"][1].update(conclusion="success", ended="2026-12-26T11:00:00Z")
    [closed] = world.make().events.values()
    assert closed["id"] == "problems/run-2/closed" and closed["time"] == "2026-12-26T11:00:00Z"
    assert closed["proof"] == WEB + "/actions/runs/2" and closed["data"]["since"] == "2026-12-20T06:10:00Z"
    world.add()
    world.runs["vm-weekly"].append(a_run(3, "2026-12-26"))
    assert world.make().files == {}


def test_a_red_ends_with_no_older_run_and_no_other_job(world):
    world.runs["vm-weekly"] = [a_run(1, "2026-12-13"), a_run(2, "2026-12-20", "failure")]
    world.make().add()
    # an older run that somebody started again
    world.runs["vm-weekly"][0]["ended"] = "2026-12-26T11:00:00Z"
    world.runs["watch"] = [a_run(3, "2026-12-26")]
    assert world.make().files == {}


def test_a_red_that_the_history_has_ends_with_the_first_run_that_passes(world):
    world.runs["vm-weekly"] = [a_run(1, "2026-12-13"), a_run(2, "2026-12-20", "failure")]
    world.make().add()
    # one that was already on its way does not count, and the run itself is out of the list
    world.runs["vm-weekly"] = [dict(a_run(3, "2026-12-20"), ended="2026-12-20T06:05:00Z"),
                               a_run(5, "2026-12-26"), a_run(4, "2026-12-25")]
    world.complete = False
    [closed] = world.make().events.values()
    assert closed["id"] == "problems/run-2/closed" and closed["proof"] == WEB + "/actions/runs/4"


def test_a_red_run_has_no_ticket_when_a_later_one_opened_it(world):
    world.runs["watch"] = [a_run(1, "2026-12-13", "failure"), a_run(2, "2026-12-20", "failure")]
    world.tickets = [a_ticket(289, "2026-12-20T06:12:00Z")]
    assert {event["id"] for event in world.make().of("problem-opened")} == {
        "problems/run-1/opened", "problems/289/opened"}


def test_a_run_in_a_week_without_the_cluster_track_is_no_event(world):
    # its schedule starts it every Monday, and it works in the even weeks: 51 and 52
    world.runs["cluster"] = [a_run(1, "2026-12-14", "failure")]
    assert not world.make().of("problem-opened")
    world.runs["cluster"] = [a_run(1, "2026-12-21", "failure")]
    assert world.make().one("problem-opened")["data"]["job"] == "cluster"


def test_a_red_run_with_a_ticket_is_told_once(world):
    world.runs["watch"] = [a_run(1, "2026-12-13"), a_run(2, "2026-12-20", "failure")]
    world.tickets = [a_ticket(289, "2026-12-20T06:12:00Z")]
    assert world.make().one("problem-opened")["id"] == "problems/289/opened"


def test_the_first_red_run_is_not_known_when_older_runs_are_missing(world):
    world.runs["vm-weekly"], world.complete = [a_run(1, "2026-12-06", "failure")], False
    assert not world.make().of("problem-opened")


@pytest.mark.parametrize("event", ["pull_request", "push", "pull_request_target"])
def test_a_run_that_main_did_not_start_is_no_event(world, event):
    world.runs["vm-weekly"] = [a_run(1, "2026-12-06"), a_run(2, "2026-12-13", "failure", event)]
    assert not world.make().of("problem-opened")


# --- what is not known -----------------------------------------------------------------------------------------
def test_nothing_is_written_when_nobody_knows_what_the_history_has(world):
    world.missing = ["known"]
    assert world.make(code=1).files == {}


@pytest.mark.parametrize("name", ["releases", "tags", "lab", "tickets", "declined", "changes",
                                  "builds/v2.8.0"])
def test_a_missing_fact_stops_no_other(world, name):
    everything(world)
    whole = set(world.make().events)
    world.missing = [name]
    found = set(world.make().events)
    assert found and found <= whole
    if name not in ("builds/v2.8.0",):
        assert "not known now" in world.said


def test_an_old_file_that_cannot_be_read_stops_no_other_change(world):
    world.change(before={HOLDS: "holds: ["}, after={"pins": {"traefik": "43"}})
    world.change("e" * 40, before={"pins": {"traefik": "42.0.0"}})
    assert world.make().one("updates-merged")["id"].endswith("e" * 10)
    assert "commit dddddddddd" in world.said


def test_all_the_events_of_a_merge_wait_for_the_one_that_is_not_in_the_format(world):
    row = {"component": "ceph", "version": "v21.2.2", "expires": "soon", "reason": "x"}
    world.change(before={"pins": {"traefik": "42.0.0"}}, after={HOLDS: {"holds": [row]}})
    world.change("e" * 40, before={"pins": {"traefik": "42.0.0"}})
    world.make()
    assert [event["id"] for event in world.of("updates-merged")] == ["updates/merged-" + "e" * 10]
    assert not world.of("update-held") and "commit dddddddddd: updates/ceph/held" in world.said
    # with a repair the next run finds all of it
    world.add()
    row["expires"] = "2027-03-31"
    assert set(world.make().events) == {"updates/merged-" + "d" * 10, "updates/ceph/held-v21.2.2-" + "d" * 10}


def test_a_file_of_the_history_that_nobody_can_read_hides_nothing(world):
    world.known = {"events/releases/v2.8.0/published.json": "{", "events/x/y.json": "[]"}
    # its place is taken: a file is never written again
    assert "releases/v2.8.0/published" not in world.make().events
    assert "releases/v2.8.1/published" in world.events


def test_hostile_texts_do_not_leave_their_field(world):
    row = {"component": HOSTILE, "version": HOSTILE, "expires": "2027-03-31", "reason": "x",
           "public": HOSTILE}
    world.change(after={HOLDS: {"holds": [row]}})
    world.change("e" * 40, after={HOLDS: {"holds": [dict(row, component="ceph", version="../../x")]}})
    world.declined = [{"number": 401, "closed": "2026-12-20T10:00:00Z", "by": "person",
                       "title": HOSTILE + "\n" + "x" * 900}]
    world.make()
    for path, text in world.files.items():
        assert history.id_of(path) and ".." not in path
        assert history.problems(json.loads(text)) == []
    # a component with such a name is none, and its event is told as missing
    assert [event["data"]["name"] for event in world.of("update-held")] == ["ceph"]
    assert "data does not fit" in world.said


# --- what may be added -------------------------------------------------------------------------------------------
def files_of(*events):
    return {history.path_of(event["id"]): history.write(event) for event in events}


def test_only_a_new_file_may_be_added():
    event = an_event()
    [path] = files_of(event)
    assert history.to_add(files_of(event), []) == (files_of(event), [])
    # it is there: with the same text, or with another one, it is left alone
    assert history.to_add(files_of(event), [path]) == ({}, [])
    other = dict(event, data={"current": "v2.7.0"})
    assert history.to_add(files_of(other), [path]) == ({}, [])


@pytest.mark.parametrize("path", [
    "README.md", "events/x.json", "events/../x/y.json", "/events/x/y.json", "events//x/y.json",
    "events/x/y.txt", "events/x/.y.json", "events/X/y.json", ".github/workflows/x.yaml",
    "events/x/y\n.json", "events/a/b/c/d/e.json", "events/x/y.json/z.json/", "events/x/..json"])
def test_a_file_can_only_be_where_an_event_is(path):
    adding, [(refused, why)] = history.to_add({path: history.write(an_event())}, [])
    assert adding == {} and refused == path and why == "no event can be there"


def test_a_file_says_its_own_path():
    text = history.write(an_event())
    adding, refused = history.to_add({"events/releases/v2.8.1/taken-back-2.json": text}, [])
    assert adding == {} and refused[0][1] == "its id is another one"


def test_a_file_never_takes_the_place_of_a_folder():
    [path] = files_of(an_event())
    for tree in ([path + "/x.json"], ["events/releases/v2.8.1"]):
        adding, [(_, why)] = history.to_add(files_of(an_event()), tree)
        assert adding == {} and "one name" in why


def test_one_that_is_refused_stops_no_other():
    good = files_of(an_event())
    adding, refused = history.to_add(dict(good, **{"events/x/y.json": "{", "events/x/z.json": "[" * 99999}), [])
    assert adding == good and len(refused) == 2


# --- what a page may show ---------------------------------------------------------------------------------------------
def test_an_event_of_another_kind_is_shown_as_unknown():
    event = an_event(kind="party", data={"what": HOSTILE}, ai="a text of a later version", more=1)
    shown = history.shown(history.path_of(event["id"]), json.dumps(event))
    assert shown["known"] is False and shown["kind"] == "party"
    assert shown["time"] == event["time"] and shown["proof"] == event["proof"]
    assert shown["release"] == "v2.8.1" and shown["data"] == {} and shown["ai"] is None


@pytest.mark.parametrize("text", ["", "{", "[]", "null", "7", '"x"', "{}", "[" * 99999, "\x00",
                                  json.dumps({"kind": 7, "time": 8, "proof": [], "by": {}, "id": 9})])
def test_a_file_that_cannot_be_read_is_shown_as_unknown(text):
    shown = history.shown("events/x/y.json", text)
    assert shown["known"] is False and shown["id"] == "x/y"
    assert (shown["kind"], shown["time"], shown["proof"], shown["by"]) == (None,) * 4


def test_only_a_proof_on_our_pages_is_left():
    for proof in ("https://evil.example/", "javascript:alert(1)", WEB + "/../../evil/x",
                  WEB + "/wiki", "https://github.com/evil/k4all/pull/1"):
        event = an_event(proof=proof)
        assert history.shown(history.path_of(event["id"]), json.dumps(event))["proof"] is None


def test_a_file_with_the_name_of_another_event_is_unknown():
    event = an_event()
    assert history.shown("events/releases/v2.8.1/taken-back-2.json", history.write(event))["known"] is False


# --- the history and GitHub -----------------------------------------------------------------------------------------------
def truth_of(world):
    return {"published": {row["tag"]: row["published"] for row in world.releases if not row["draft"]},
            "tags": dict(world.tags), "blocked": [],
            "latest": next(row["tag"] for row in world.releases if row["latest"])}


def told(world):
    return [history.shown(path, text) for path, text in world.known.items()]


def test_the_history_and_github_say_the_same(world):
    world.make().add()
    assert history.differences(told(world), truth_of(world), "v2.7.0") == []


@pytest.mark.parametrize("change, about, release", [
    (lambda truth: truth["published"].update({"v2.8.2": "2026-12-26T00:00:00Z"}), "missing", "v2.8.2"),
    (lambda truth: truth["published"].pop("v2.7.0"), "gone", "v2.7.0"),
    (lambda truth: truth["published"].update({"v2.8.0": "2026-12-24T18:00:00Z"}), "published", "v2.8.0"),
    (lambda truth: truth["tags"].update({"v2.8.0": "f" * 40}), "tag", "v2.8.0"),
    (lambda truth: truth["tags"].pop("v2.8.0"), "tag", "v2.8.0"),
    (lambda truth: truth.update(blocked=["v2.7.0"]), "blocked", "v2.7.0"),
    (lambda truth: truth.update(latest="v2.8.1"), "current", "v2.8.1")])
def test_each_difference_is_told(world, change, about, release):
    world.make().add()
    truth = truth_of(world)
    change(truth)
    [found] = history.differences(told(world), truth, "v2.7.0")
    assert (found["about"], found["release"]) == (about, release)
    assert found["history"] != found["github"]


def test_what_is_not_known_is_no_difference(world):
    world.make().add()
    nothing = {"published": None, "tags": None, "blocked": None, "latest": None}
    assert history.differences(told(world), nothing, "v2.7.0") == []


# --- the commands ----------------------------------------------------------------------------------------------------------
def test_the_command_tells_what_may_be_added(tmp_path, world):
    world.make()
    new = tmp_path / "new"
    tree, output = tmp_path / "tree", tmp_path / "adding"
    paths = sorted(world.files)
    tree.write_text("README.md\0" + paths[0] + "\0")
    (new / "events/x").mkdir()
    (new / "events/x/y.json").write_text("{}")
    proc = run("history-add", "--events", new, "--tree", tree, "--output", output)
    assert proc.returncode == 1 and "refused: 'events/x/y.json'" in proc.stderr + proc.stdout
    assert [line for line in proc.stdout.splitlines() if line.startswith("events/")] == paths[1:]
    assert not (output / paths[0]).exists() and (output / paths[1]).exists()


def test_a_link_in_the_folder_is_not_followed(tmp_path):
    secret = tmp_path / "secret"
    secret.write_text(history.write(an_event()))
    place = tmp_path / "new" / history.path_of(an_event()["id"])
    place.parent.mkdir(parents=True)
    place.symlink_to(secret)
    (tmp_path / "tree").write_text("")
    proc = run("history-add", "--events", tmp_path / "new", "--tree", tmp_path / "tree",
               "--output", tmp_path / "adding")
    assert proc.returncode == 1 and not (tmp_path / "adding").exists()


def test_the_history_begins_where_the_page_does():
    assert history_events.FIRST == status.HISTORY_FROM


def test_the_event_is_not_changed_by_who_reads_it():
    event = an_event()
    before = copy.deepcopy(event)
    history.shown(history.path_of(event["id"]), history.write(event))
    history.problems(event)
    assert event == before
