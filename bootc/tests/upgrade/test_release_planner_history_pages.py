"""The pages of the history on the status site (k4all#399): history.html and the page of
each release."""

import json
import re
import shutil

import pytest

from history_facts import World
from release_planner import history, history_doc, history_html, site, status_html, status_texts
from status_facts import WEB, Status
from test_release_planner_status_page import (ADDRESS, HOSTILE, INTERNAL, SCENARIOS, Parsed,
                                              policy_of, sentences)

EN = status_texts.EN
SAID = EN["history"]
COMMITS = {"v2.7.7": "7" * 40, "v2.7.8": "8" * 40, "v2.8.0": "a" * 40}


def an_event(kind, identity, time="2026-12-25T10:00:00Z", proof=WEB + "/pull/1", by=None, release=None,
             recorded=None, later=None, **data):
    """{path: text} of an event. from_ in data is from."""
    recorded = recorded or time
    if later is None:
        later = history.is_later(history.read_time(time), history.read_time(recorded))
    event = {"format": 1, "id": identity, "kind": kind, "time": time, "release": release, "by": by,
             "proof": proof, "recorded": recorded, "later": later,
             "data": {key.rstrip("_"): value for key, value in data.items()}, "ai": None}
    return {history.path_of(identity): json.dumps(event)}


def published(tag, time, as_="current", type_="node", **more):
    return an_event("release-published", "releases/%s/published" % tag, time, "%s/releases/tag/%s" % (
        WEB, tag), "maintainer", tag, as_=as_, type=type_, commit=COMMITS.get(tag), **more)


def held(name="ceph", reason="a new major", **more):
    return an_event("update-held", "updates/%s/held-1" % name, by="maintainer", name=name,
                    version="v21.2.2", package=False, also=["v21.2.3"], until="2027-03-31",
                    reason=reason, **more)


class Page(Status):
    """The site with a history. By default it says what GitHub says."""

    def __init__(self, path):
        super().__init__(path)
        self.branch, self.commits = True, dict(COMMITS)
        self.add(published("v2.7.7", "2026-12-23T06:00:00Z", recorded="2026-12-25T12:00:00Z"),
                 published("v2.7.8", "2026-12-24T06:00:00Z"),
                 published("v2.8.0", "2026-12-24T06:00:00Z", type_="minor"))

    def add(self, *files):
        for each in files:
            self.events.update(each)

    def make(self, output=None):
        shutil.rmtree(self.path / "page", ignore_errors=True)
        super().make(output)
        self.record = json.loads((self.path / "page/history.json").read_text())
        self.all = {**self.files, **self.more}
        self.history = " ".join(Parsed(self.files["history.html"]).text.split())
        return self

    def release(self, tag):
        return " ".join(Parsed(self.more["release-%s.html" % tag]).text.split())


@pytest.fixture
def page(tmp_path):
    return Page(tmp_path)


def one_of_each(page, tmp_path):
    """All kinds, from the facts that the tests of the events have."""
    from test_release_planner_history import everything
    world = World(tmp_path / "world")
    everything(world)
    page.events = world.make().add().known
    world.releases[0].update(latest=False, prerelease=True)
    world.releases[1]["latest"] = True
    world.now = "2026-12-27T12:00:00Z"
    page.events.update(world.make().files)
    assert {json.loads(text)["kind"] for text in page.events.values()} == set(history.KINDS)


# --- what a page has ------------------------------------------------------------------------------------
def test_each_kind_has_a_title_a_sign_and_facts():
    assert set(SAID["events"]) == set(history.KINDS)
    signs = set(history_html.SIGNS) | {"release-tested", "lab-tested"}      # these by their result
    assert signs == set(history.KINDS)
    assert set(history_html.RESULTS) == set(SAID["result"]) == set(history.RESULTS)
    assert set(SAID["scenario"]) == set(history.SCENARIOS)
    assert set(SAID["at"]) == {None, *history.STAGES}
    # what happened is no state of today: none of the four colours
    assert not {*history_html.SIGNS.values(), *history_html.RESULTS.values()} & {
        "red", "orange", "yellow", "green"}


def test_the_pages_of_the_history_are_whole_and_need_nothing_from_elsewhere(page, tmp_path):
    one_of_each(page, tmp_path)
    page.make()
    assert {"release-v2.8.0.html", "release-v2.7.7.html"} <= set(page.more)
    for name, text in page.all.items():
        parsed = Parsed(text)
        assert text.startswith("<!doctype html>\n<html lang=\"en\"") and len(text) < 150_000
        assert parsed.tags.count("h1") == 1 and parsed.tags.count("main") == 1
        assert not {each for _, each, _ in parsed.attributes} & {"src", "srcset", "style", "action"}
        assert re.findall(r"url\([^)]{0,22}", text) == ["url(data:font/woff2;base64"]
        assert not INTERNAL.search(parsed.text), name
        assert not ADDRESS.search(parsed.text.split("v2.7.0")[0]), name
        assert not re.search(r"\b[0-9a-f]{12,}\b|\{\w*\}|\bTrue\b|\bNone\b(?! in progress)", parsed.text), name
        levels = [int(tag[1]) for tag in parsed.tags if re.fullmatch(r"h[1-6]", tag)]
        assert levels[0] == 1
        assert all(below - above <= 1 for above, below in zip(levels, levels[1:])), name
        assert policy_of(text) == policy_of(page.files["index.html"])
        # all links stay on the site, or on the pages of k4all
        for link in parsed.links:
            assert site.is_ours(link) or link.startswith("#") or link.split("#")[0] in {
                *page.all, "data:,", "status.json"}, link


def test_its_sentences_speak_to_nobody():
    found = list(sentences(SAID))
    assert len(found) > 80
    for path, text in found:
        words = re.sub(r"\{\w*\}", "", text)
        assert not ADDRESS.search(words) and not INTERNAL.search(words), (path, text)
        assert "?" not in words and "!" not in words, (path, text)


def test_the_newest_event_is_the_first_and_each_has_its_time_and_its_proof(page):
    page.add(held(), an_event("lab-tested", "releases/v2.8.0/lab-7-1", "2026-12-25T11:30:00Z",
                              WEB + "/actions/runs/7", None, "v2.8.0", result="failed", scenario="hop",
                              network="cilium"))
    page.make()
    places = [page.history.index(text) for text in (
        "11:30 v2.8.0: lab test failed", "10:00 Ceph 21.2.2 on hold until 31 March 2027",
        "06:00 v2.8.0 published", "06:00 v2.7.7 published")]
    assert places == sorted(places)
    assert "Upgrade of a cluster" in page.history and "Network: Cilium" in page.history
    links = Parsed(page.files["history.html"]).links
    assert WEB + "/actions/runs/7" in links and WEB + "/releases/tag/v2.7.7" in links
    assert "release-v2.8.0.html" in links


def test_a_decision_is_a_fact_without_a_name(page):
    page.add(held())
    page.make()
    text = page.history[page.history.index("Ceph 21.2.2"):]
    assert text.startswith("Ceph 21.2.2 on hold until 31 March 2027 Also on hold: 21.2.3 "
                           "Reason: a new major Process: Manual Pull request")
    # the format has no place for one
    assert not {"author", "actor", "user", "login"} & set(history.KEYS)
    event = json.loads(*held().values())
    assert history.problems(dict(event, by="somebody"))


@pytest.mark.parametrize("recorded, said", [
    ("2026-12-25T12:00:00Z", False), ("2026-12-28T12:00:00Z", True)])
def test_an_event_that_was_put_together_later_says_so(page, recorded, said):
    page.events = held(recorded=recorded)
    page.now = "2026-12-29T17:00:00Z"
    page.make()
    assert ("Recorded later, on 28 December" in page.history) is said


def test_each_attempt_says_where_it_ended(page):
    test = {"name": "upgrade", "from": "v2.7.8", "result": "passed"}
    for number, (at, result) in enumerate((
            ("publication", "failed"), ("build", "no-result"), (None, "passed"))):
        page.add(an_event("release-tested", "releases/v2.8.0/tested-9-%d" % number, release="v2.8.0",
                          proof=WEB + "/actions/runs/9", result=result, at=at, tests=[test]))
    page.make()
    for title in ("v2.8.0: publication failed", "v2.8.0: build ended without a result",
                  "v2.8.0: build and tests passed"):
        assert title + " Passed: Upgrade from v2.7.8" in page.history


def test_a_red_that_ended_has_its_begin(page):
    page.add(an_event("problem-opened", "problems/289/opened", proof=WEB + "/issues/289", job="watch",
                      about={"decision": 2, "release-hangs": 1, "asked": 1}),
             an_event("problem-closed", "problems/289/closed-1", "2026-12-25T12:00:00Z",
                      WEB + "/issues/289", "automation", job="watch", since="2026-12-25T10:00:00Z"),
             an_event("problem-opened", "problems/run-4/opened", proof=WEB + "/actions/runs/4",
                      job="vm-weekly", about={}))
    page.make()
    assert "Weekly check: ticket opened 2 decisions on updates and 2 further reasons Ticket" in page.history
    assert "Weekly check: resolved Open since 25 December, 10:00 Process: Automatic" in page.history
    assert "Weekly test: failed Run details" in page.history


# --- what is unknown, and what is hostile ------------------------------------------------------------------
def test_an_unknown_event_is_shown_as_unknown(page):
    [(path, text)] = held().items()
    event = dict(json.loads(text), kind="party", ai="a text that no program wrote yet")
    page.events[path] = json.dumps(event)
    page.events["events/x/y.json"] = "{"
    page.make()
    assert "10:00 Unknown event Type: party Record: updates/ceph/held-1 Process: Manual Pull request" in page.history
    assert "Without a date" in page.history and "Unknown event Record: x/y" in page.history
    assert "no program wrote" not in json.dumps(page.record) + "".join(page.all.values())


def test_the_place_for_the_ai_text_is_empty(page):
    page.make()
    assert [event["ai"] for event in page.record["events"]] == [None] * 3
    assert "ai" in history.KEYS and EN["ai"] not in page.history


def test_hostile_texts_add_no_html_and_no_link(page, tmp_path):
    one_of_each(page, tmp_path)
    page.make()
    tags = {tag for text in page.all.values() for tag in Parsed(text).tags}
    for at, kind in enumerate((HOSTILE, "update-held", "release-published")):
        event = json.loads(*held(reason=HOSTILE).values())
        event.update(id="x/%d" % at, kind=kind, proof="https://evil.example/" + HOSTILE,
                     release=HOSTILE, by=HOSTILE, time=HOSTILE)
        page.events["events/x/%d.json" % at] = json.dumps(event)
    page.events["events/x/%s.json" % HOSTILE.replace("/", "")] = HOSTILE
    page.add(held(reason=HOSTILE), held("topolvm", "javascript:alert(1) https://evil.example/ [a](b)"),
             an_event("updates-declined", "updates/declined-5", by="maintainer", what=HOSTILE),
             an_event("advisory-accepted", "advisories/x/accepted-1", advisory=HOSTILE[:60], reason=HOSTILE),
             an_event("release-tested", "releases/v2.8.0/tested-5-1", release="v2.8.0", at=None,
                      result="passed", tests=[{"name": HOSTILE, "from": None, "result": "passed"}]),
             an_event("updates-merged", "updates/merged-5", prepared=None, changes=[
                 {"name": "ceph", "from": HOSTILE, "to": HOSTILE, "package": False}] * 5))
    page.make()
    whole = "".join(page.all.values())
    assert "alert(1)" in page.history       # shown, as text
    for text in page.all.values():
        parsed = Parsed(text)
        assert set(parsed.tags) <= tags and parsed.tags.count("script") == 1
        assert not [name for _, name, _ in parsed.attributes if name.startswith("on")]
        for link in parsed.links:
            assert site.is_ours(link) or link.startswith("#") or link.split("#")[0] in {
                *page.all, "data:,", "status.json"}, link
    assert "<img" not in whole and 'href="javascript' not in whole and 'href="https://evil' not in whole


def test_a_private_name_does_not_reach_the_page(page):
    page.events.update(held(reason="the disk of node1.lab.lan at 10.0.12.7"))
    page.events.update(an_event("the-host-10.0.12.7", "x/y"))
    page.make()
    whole = json.dumps(page.record) + "".join(page.all.values())
    # the first one is not in the format, so nothing of it is shown but that it is there
    assert "lab.lan" not in whole and "10.0.12.7" not in whole
    assert page.history.count("Unknown event") == 2


# --- the history and GitHub ------------------------------------------------------------------------------------
def test_nothing_is_said_while_both_say_the_same(page):
    page.make()
    assert page.record["differences"] == [] and SAID["differs"] not in page.history


@pytest.mark.parametrize("change, said, release", [
    (lambda page: page.events.pop("events/releases/v2.7.7/published.json"),
     "v2.7.7: published on GitHub, not in the record", "v2.7.7"),
    (lambda page: page.releases.pop(), "v2.7.7: in the record, no published release on GitHub", "v2.7.7"),
    (lambda page: page.add(published("v2.7.8", "2026-12-24T07:30:00Z")),
     "v2.7.8: published 24 December, 07:30 in the record, 24 December, 06:00 on GitHub", "v2.7.8"),
    (lambda page: page.commits.update({"v2.8.0": "f" * 40}),
     "v2.8.0: tag on another commit than recorded", "v2.8.0"),
    (lambda page: page.commits.pop("v2.8.0"), "v2.8.0: tag in the record, not on GitHub", "v2.8.0"),
    (lambda page: page.graph["releases"][0].update(blocked=True),
     "v2.7.7: withdrawn, not in the record", "v2.7.7"),
    (lambda page: page.add(an_event("release-blocked", "releases/v2.7.7/blocked-1", release="v2.7.7",
                                    replacedBy=None)),
     "v2.7.7: withdrawn in the record only", "v2.7.7"),
    (lambda page: page.add(an_event("release-taken-back", "releases/v2.8.0/taken-back-1",
                                    release="v2.8.0", current="v2.7.8")),
     "v2.8.0: current release on GitHub, v2.7.8 in the record", "v2.8.0")])
def test_a_difference_is_said_and_github_counts(page, change, said, release):
    page.make()
    state = page.state
    change(page)
    page.make()
    assert SAID["differs"] in page.history and said in page.history
    assert SAID["differsAbout"] in page.history
    assert said in page.release(release)
    # the current release is the one of GitHub
    assert page.state["latest"] == state["latest"]
    assert "Current release" in page.release("v2.8.0")


def test_a_new_release_is_not_missing_before_the_next_run(page):
    page.releases.insert(0, page.a_release("v2.8.1", "2026-12-25T10:00:00Z", prerelease=True))
    page.make()
    assert page.record["differences"] == []
    page.now = "2026-12-26T12:00:00Z"
    page.make()
    assert [each["about"] for each in page.record["differences"]] == ["missing"]


def test_the_history_changes_no_other_page(page):
    page.make()
    before = {name: page.files[name] for name in status_html.PAGES}
    state = page.state
    page.add(held(reason="x"), an_event("problem-opened", "problems/1/opened", job="watch", about={}),
             published("v2.7.7", "2026-12-23T07:00:00Z"))
    page.make()
    assert page.record["differences"]
    assert {name: page.files[name] for name in status_html.PAGES} == before and page.state == state


@pytest.mark.parametrize("branch, events, record, said", [
    (None, False, "not-read", "The record of events is not available."),
    (False, False, "absent", "The record of events is not available yet."),
    (True, False, "available", "No events recorded.")])
def test_a_history_that_is_not_there_is_no_error(page, branch, events, record, said):
    page.branch, page.events = branch, {}
    page.make()
    assert page.record["record"] == record and page.record["differences"] == []
    assert said in page.history and SAID["differs"] not in page.history
    assert "Passed : Unit tests" in page.release("v2.8.0")


# --- many events -----------------------------------------------------------------------------------------------------
def test_many_events_are_on_more_than_one_page(page):
    page.events = {}
    count = 2 * history_html.PER_PAGE + 1
    for number in range(count):
        page.add(an_event("updates-declined", "updates/declined-%d" % number,
                          "2026-12-%02dT10:%02d:00Z" % (1 + number // 60, number % 60),
                          WEB + "/pull/%d" % number, "maintainer", what="n%d." % number + "b " * 140 + "b"))
    page.make()
    names = ["history.html", "history-2.html", "history-3.html"]
    assert names[1:] == [name for name in page.more if name.startswith("history")]
    texts = [Parsed(page.all[name]).text for name in names]
    assert all(len(page.all[name]) < 150_000 for name in names)
    seen = re.findall(r"\bn(\d+)\.", "".join(texts))
    assert seen == [str(number) for number in reversed(range(count))]
    links = [set(Parsed(page.all[name]).links) & set(names) for name in names]
    assert "history-2.html" in links[0] and links[1] >= {"history.html", "history-3.html"}
    assert "history-2.html" in links[2] and "Page 3 of 3" in texts[2]


def test_the_longest_events_still_fit(page):
    page.events = {}
    long = "y" * 300
    for number in range(history_html.PER_PAGE):
        page.add(an_event("change-accepted", "updates/x/accepted-%d" % number, release="v2.8.0",
                          by="maintainer", recorded="2027-01-25T10:00:00Z", name="ceph", version=long,
                          package=False, reason=long))
    page.now = "2027-01-25T17:00:00Z"
    page.make()
    assert len(page.files["history.html"]) < 150_000


# --- the page of a release -----------------------------------------------------------------------------------------------
def test_each_release_has_a_page_and_the_list_leads_there(page):
    page.a_published_patch()
    page.make()
    assert {name for name in page.more if name.startswith("release-")} == {
        "release-%s.html" % tag for tag in ("v2.7.7", "v2.7.8", "v2.8.0", "v2.8.1")}
    links = Parsed(page.files["releases.html"]).links
    for tag in ("v2.7.7", "v2.7.8", "v2.8.0", "v2.8.1"):
        assert "release-%s.html" % tag in links
    text = page.release("v2.8.0")
    assert "v2.8.0 Current release." in text and "Minor release, restart required" in text
    assert "24 December, 06:00 v2.8.0 published" in text and "v2.7.8 published" not in text
    assert "Previous release." in page.release("v2.7.7")
    assert "Upcoming release." in page.release("v2.8.1") and "No events recorded for" in page.release("v2.8.1")


def test_its_events_are_in_the_order_of_time(page):
    page.add(an_event("release-blocked", "releases/v2.7.7/blocked-1", release="v2.7.7",
                      by="maintainer", replacedBy="v2.7.8"))
    page.graph["releases"][0]["blocked"] = True
    page.make()
    text = page.release("v2.7.7")
    assert text.index("v2.7.7 published") < text.index("v2.7.7 withdrawn Replaced by v2.7.8 Process: Manual")
    assert "State Withdrawn" in text


def test_a_release_that_only_the_record_knows_has_a_page(page):
    page.add(published("v2.7.6", "2026-12-18T17:44:28Z"))
    page.make()
    text = page.release("v2.7.6")
    assert SAID["release"]["about"]["unknown"] in text and "v2.7.6 published" in text


def test_only_a_version_makes_the_name_of_a_file(page):
    for name in ("../x", "v2.8.0/../../x", "<b>", "", "v2.8.0\n", "v2.8.0-rc.1"):
        assert status_html.release_file(name) is None
    page.releases.append(page.a_release(HOSTILE, "2026-12-01"))
    page.candidate = {"version": "../../x", "step": "lab", "lab": True, "stopped": None}
    page.make()
    assert all(re.fullmatch(r"release-v\d+\.\d+\.\d+\.html", name) for name in page.more)


@pytest.mark.parametrize("scenario", SCENARIOS, ids=[each.__name__ for each in SCENARIOS])
def test_every_state_of_the_page_has_its_releases(tmp_path, scenario):
    page = Status(tmp_path)
    scenario(page)
    page.make()
    for text in page.more.values():
        parsed = Parsed(text)
        assert not INTERNAL.search(parsed.text) and not re.search(r"\{\w*\}|\bNone\b", parsed.text)
    assert "release-%s.html" % page.state["latest"]["version"] in page.more


def test_the_document_is_for_programs_too(page):
    page.add(held())
    page.make()
    assert page.record["format"] == history_doc.FORMAT and page.record["made"] == page.now
    assert [event["id"] for event in page.record["events"]] == [
        "updates/ceph/held-1", "releases/v2.8.0/published", "releases/v2.7.8/published",
        "releases/v2.7.7/published"]
