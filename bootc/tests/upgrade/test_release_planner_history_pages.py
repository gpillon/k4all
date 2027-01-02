"""The pages of the history on the status site (k4all#399): history.html and the page of
each release."""

import json
import re
import shutil
from html.parser import HTMLParser

import pytest

from history_facts import World
from release_planner import (entries, history, history_doc, history_html, site, status_html,
                             status_texts)
from status_facts import AROUND, WEB, Status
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


def a_merge(by, *changes, number=5, **more):
    """changes: (name, from, to), and True for a step of the upgrade path."""
    return an_event("updates-merged", "updates/merged-%d" % number, by=by, prepared=None, changes=[
        {"name": name, "from": old, "to": new, "package": False, "step": bool(step)}
        for name, old, new, *step in changes], **more)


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
        assert not re.search(r"<details[^>]*\bopen\b", text)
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
                *page.all, "data:,", *AROUND}, link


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
                           "Reason: a new major Pull request")
    # it is no process either. Who merged an update is one
    page.add(an_event("change-accepted", "updates/cdi/accepted-1", "2026-12-25T12:00:00Z", by="maintainer",
                      release="v2.8.0", name="cdi", version="v1.67.0", package=False, reason=None),
             a_merge("maintainer", ("traefik", "1", "2")))
    page.make()
    assert "CDI 1.67.0: incompatible interface change approved for v2.8.0 Pull request" in page.history
    assert "Traefik 1 → 2 Process: Manual Pull request" in page.history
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


FIRST = "2026-12-25T12:00:00Z"       # when the history began
TOLD = "Earlier events were recorded on 25 December 2026."


def a_history(page):
    """One that began on 25 December, with the releases before it, and went on."""
    page.events = {}
    page.add(published("v2.7.7", "2026-12-22T06:00:00Z", recorded=FIRST),
             published("v2.7.8", "2026-12-23T06:00:00Z", recorded=FIRST),
             published("v2.8.0", "2026-12-25T06:00:00Z", type_="minor", recorded=FIRST),
             held(time="2026-12-24T08:00:00Z", recorded=FIRST),
             an_event("updates-declined", "updates/declined-5", "2026-12-27T10:00:00Z", what="traefik 43"))
    page.now = "2026-12-31T12:00:00Z"


def test_what_the_history_began_with_is_said_once(page):
    a_history(page)
    page.make()
    assert "Recorded later" not in page.history and page.history.count(TOLD) == 1
    # under the last event that was recorded when it happened, and above the first other one
    places = [page.history.index(text) for text in (
        "traefik 43", "v2.8.0 published", TOLD, "Ceph 21.2.2 on hold", "v2.7.8 published")]
    assert places == sorted(places)
    assert [event["later"] for event in page.record["events"]] == [False, False, True, True, True]


def test_one_later_event_among_the_others_says_so_itself(page):
    a_history(page)
    # newer than the first part, and one in the middle of it: a run found them on another day
    page.add(held("topolvm", time="2026-12-28T08:00:00Z", recorded="2026-12-30T10:00:00Z"),
             held("traefik", time="2026-12-23T08:00:00Z", recorded="2026-12-31T10:00:00Z"))
    page.make()
    assert page.history.count(TOLD) == 1 and page.history.count("Recorded later") == 2
    parts = page.history.split("on hold until")
    assert "Recorded later, on 30 December" in parts[1] and "Recorded later, on 31 December" in parts[3]
    assert TOLD in parts[1]


def test_the_line_is_in_the_middle_of_a_day_when_the_part_begins_there(page):
    a_history(page)
    page.add(held("topolvm", time="2026-12-24T20:00:00Z", recorded=FIRST))
    page.make()
    text = page.history[page.history.index("24 December "):]
    places = [text.index(part) for part in ("TopoLVM", TOLD, "Ceph")]
    assert places == sorted(places)
    assert page.history.count("24 December ") == 1


def test_a_release_says_once_that_its_events_were_recorded_later(page):
    a_history(page)
    page.add(an_event("change-accepted", "updates/cdi/accepted-1", "2026-12-24T09:00:00Z", recorded=FIRST,
                      release="v2.8.0", name="cdi", version="v1.67.0", package=False, reason=None),
             an_event("release-blocked", "releases/v2.7.8/blocked-1", "2026-12-23T07:00:00Z", recorded=FIRST,
                      release="v2.7.8", replacedBy=None))
    page.make()
    assert "Events This event was recorded later, on 25 December 2026. 22 December, 06:00 v2.7.7" in (
        page.release("v2.7.7"))
    assert "Events These events were recorded later, on 25 December 2026. 23 December, 06:00 v2.7.8" in (
        page.release("v2.7.8"))
    assert ("Events The events up to 24 December, 09:00 were recorded later, on 25 December 2026. "
            "24 December, 09:00 CDI 1.67.0") in page.release("v2.8.0")
    for tag in ("v2.7.7", "v2.7.8", "v2.8.0"):
        assert page.release(tag).count("recorded later") == 1 and "Recorded later" not in page.release(tag)


def a_test(tag, time, number=1, result="passed", at=None, **more):
    return an_event("release-tested", "releases/%s/tested-9-%d" % (tag, number), time, release=tag,
                    proof=WEB + "/actions/runs/9%s" % ("/attempts/%d" % number if number > 1 else ""),
                    result=result, at=at,
                    tests=[{"name": "upgrade", "from": "v2.7.8", "result": "passed"}], **more)


def test_a_release_and_the_tests_that_it_passed_are_one_entry(page):
    page.add(a_test("v2.8.0", "2026-12-24T06:00:40Z", 2),
             a_test("v2.8.0", "2026-12-24T05:00:00Z", 1, "failed", "publication"))
    page.make()
    title = "v2.8.0 published Minor release Published as the current release "
    assert "06:00 " + title + ("Build and tests passed: Upgrade from v2.7.8 Process: Manual Release notes "
                               ": v2.8.0 Run details : v2.8.0") in page.history
    # what failed is news of its own
    assert "05:00 v2.8.0: publication failed" in page.history
    assert page.history.count("Upgrade from v2.7.8") == 2
    links = Parsed(page.files["history.html"]).links
    assert {WEB + "/actions/runs/9", WEB + "/actions/runs/9/attempts/2", WEB + "/releases/tag/v2.8.0"} <= set(links)
    text = page.release("v2.8.0")
    assert text.index("publication failed") < text.index("24 December, 06:00 v2.8.0 published")
    assert "Build and tests passed: Upgrade from v2.7.8" in text


def test_the_events_of_one_moment_have_an_order(page):
    # one merge: what it moved, then what was decided with it
    page.add(held("topolvm"), held("ceph"), a_merge(None, ("traefik", "1", "2")),
             an_event("change-accepted", "updates/cdi/accepted-1", release="v2.8.0", name="cdi",
                      version="v1.67.0", package=False, reason=None))
    page.make()
    places = [page.history.index(text) for text in (
        "Component updates ready for the next release", "Ceph 21.2.2", "TopoLVM 21.2.2", "CDI 1.67.0")]
    assert places == sorted(places)


@pytest.mark.parametrize("time, said", [
    ("2026-12-24T06:07:00Z", "Build and tests passed at 06:07: Upgrade"),
    ("2026-12-25T01:07:00Z", "Build and tests passed on 25 December, 01:07: Upgrade"),
    ("2026-12-26T06:07:00Z", "06:07 v2.8.0: build and tests passed Passed: Upgrade")])
def test_the_time_of_the_tests_is_not_lost(page, time, said):
    page.add(a_test("v2.8.0", time))
    page.now = "2026-12-27T12:00:00Z"
    page.make()
    assert said in page.history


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
    assert "Weekly check: ticket closed Open since 25 December, 10:00 Process: Automatic" in page.history
    assert "Weekly test: failed Run details" in page.history
    page.add(an_event("problem-closed", "problems/run-4/closed", "2026-12-25T12:00:00Z", WEB + "/actions/runs/5",
                      "automation", job="vm-weekly", since="2026-12-25T10:00:00Z"))
    page.make()
    assert "Weekly test: passed again Open since 25 December, 10:00" in page.history


@pytest.mark.parametrize("changes, said", [
    ([("cilium", "1.20.5", "1.20.6"), ("cilium", "1.19.10", "1.19.11", True)],
     "Cilium 1.20.5 → 1.20.6, Cilium, intermediate upgrade version 1.19.10 → 1.19.11 Pull"),
    # a component and its chart are one line
    ([("velero", "1", "2"), ("velero-server", "3", "4")] + [(name, "1", "2") for name in ("cdi", "ceph", "cilium")],
     "4 components Velero"),
    ([("cdi", None, "v1.66.1", True)], "CDI, intermediate upgrade version 1.66.1 Pull"),
    ([("cdi", "v1.66.1", None, True)], "CDI, intermediate upgrade version 1.66.1 removed Pull"),
    ([("cilium", "1", "2")] + [("cilium", None, str(at), True) for at in range(3, 6)], "1 component Cilium 1 → 2"),
    ([("cilium", "1", "2")] + [("cdi", None, str(at), True) for at in range(3, 6)], "2 components Cilium 1 → 2")])
def test_a_step_of_an_upgrade_path_is_no_version_of_its_component(page, changes, said):
    page.add(a_merge(None, *changes))
    page.make()
    assert "Component updates ready for the next release " + said in page.history


def test_a_change_that_nobody_wrote_down_says_that_its_time_is_not_known(page):
    said = "Time of the change not known, detected at this time"
    page.add(an_event("release-taken-back", "releases/v2.8.0/taken-back-1", release="v2.8.0", current="v2.7.8"),
             an_event("release-current", "releases/v2.8.0/current-1", "2026-12-25T11:00:00Z", release="v2.8.0", seen=True))
    page.make()
    assert "v2.8.0 became the current release " + said in page.history
    assert "no longer the current release Current release again: v2.7.8 " + said in page.history
    page.add(an_event("release-current", "releases/v2.8.0/current-1", "2026-12-25T11:00:00Z", release="v2.8.0", seen=False))
    page.make()
    assert page.history.count(said) == 1


def test_a_sentence_of_a_decision_speaks_to_nobody_like_the_page():
    words = re.search(r"\((.*)\)", ADDRESS.pattern).group(1).replace("users?", "user|users").split("|")
    assert len(words) > 15
    for word in words:
        assert entries.public_problems("The new version waits for %s." % word), word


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
    assert "ai" in history.KEYS
    assert not [label for label, _ in EN["ai"].values() if label in page.history]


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
             a_merge(None, *[("ceph", HOSTILE, HOSTILE, at % 2) for at in range(6)]))
    page.make()
    whole = "".join(page.all.values())
    assert "alert(1)" in page.history       # shown, as text
    for text in page.all.values():
        parsed = Parsed(text)
        assert set(parsed.tags) <= tags and parsed.tags.count("script") == 1
        assert not [name for _, name, _ in parsed.attributes if name.startswith("on")]
        for link in parsed.links:
            assert site.is_ours(link) or link.startswith("#") or link.split("#")[0] in {
                *page.all, "data:,", *AROUND}, link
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


@pytest.mark.parametrize("minutes, said", [(5, False), (59, False), (61, True), (None, True)])
def test_a_promotion_is_no_difference_before_the_next_run(page, minutes, said):
    """The page and the history start at the same moment after it."""
    page.a_published_patch("2026-12-25T10:00:00Z")
    page.commits["v2.8.1"] = "b" * 40
    page.add(published("v2.8.1", "2026-12-25T10:00:00Z", "candidate", "cluster"))
    page.make()
    assert page.record["differences"] == []
    page.the_patch_is_the_newest()
    page.releases = [row for row in page.releases if row["publishedAt"] != "2026-12-25T10:00:00Z"]
    page.add(published("v2.8.1", "2026-12-24T12:00:00Z", "candidate", "cluster"))
    if minutes:     # only the release that is the current one now was changed
        page.releases[-1]["updatedAt"] = "2026-12-25T%02d:%02d:00Z" % divmod(17 * 60 - minutes, 60)
    page.make()
    assert [each["about"] for each in page.record["differences"]] == ["current"] * said
    # and the same when it is taken back: GitHub changes the one that was the current one
    for row in page.releases:
        row["isLatest"] = row["tagName"] == "v2.8.0"
    page.add(an_event("release-current", "releases/v2.8.1/current-1", "2026-12-25T12:00:00Z", release="v2.8.1",
                      seen=False))
    page.make()
    assert [each["about"] for each in page.record["differences"]] == ["current"] * said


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


@pytest.mark.parametrize("breaks", [("history_html", "entries_of"), ("history_doc", "history.differences")])
def test_a_history_that_makes_the_page_fail_does_not_take_the_others_with_it(page, monkeypatch, capsys,
                                                                              breaks):
    page.add(held())
    page.make()
    before = {name: page.files[name] for name in status_html.PAGES}

    def fails(*_):
        if _[0]:        # there are events
            raise ValueError("Exceeds the limit (4300 digits) for integer string conversion")
        return []
    monkeypatch.setattr("release_planner." + ".".join(breaks), fails)
    page.make()
    assert {name: page.files[name] for name in status_html.PAGES} == before
    assert page.record["record"] == "not-read" and page.record["events"] == page.record["differences"] == []
    assert SAID["record"]["not-read"] in page.history
    assert "no page can be made of the history: ValueError: Exceeds" in capsys.readouterr().err


def test_a_number_without_an_end_makes_an_unknown_event(page):
    for number in range(2):
        [(path, text)] = an_event("problem-opened", "problems/%d/opened" % number, proof=WEB + "/issues/1",
                                  job="watch", about={"asked": 7}).items()
        page.events[path] = text.replace("7}", "9" * 4300 + "}")
    page.make()
    assert page.history.count("Unknown event") == 2 and page.record["record"] == "available"


# --- many events -----------------------------------------------------------------------------------------------------
class Folds(HTMLParser):
    """The texts of a page that are in a closed part, by its summary."""

    def __init__(self, text):
        super().__init__()
        self.inside, self.summary, self.found, self.rest = 0, False, [], ""
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        if tag == "details":
            assert "open" not in dict(attrs)
            self.inside += 1
            if self.inside == 1:
                self.found.append(["", ""])
        self.summary = tag == "summary" or (self.summary and tag not in ("details", "ol"))

    def handle_endtag(self, tag):
        self.inside -= tag == "details"
        self.summary = self.summary and tag != "summary"

    def handle_data(self, text):
        if not self.inside:
            self.rest += text + " "
        else:
            self.found[-1][0 if self.summary and self.inside == 1 else 1] += text + " "


def folded(text):
    folds = Folds(text)
    return [[" ".join(part.split()) for part in found] for found in folds.found], " ".join(folds.rest.split())


def test_the_days_before_the_last_three_releases_are_folded(page):
    for number, (tag, day) in enumerate((("v2.7.6", "2026-12-18"), ("v2.7.5", "2026-12-15"),
                                         ("v2.7.4", "2026-12-13"), ("v2.7.3", "2026-12-08"),
                                         ("v2.7.2", "2026-11-30"))):
        page.add(published(tag, day + "T06:00:00Z"),
                 an_event("updates-declined", "updates/declined-%d" % number, day + "T05:00:00Z", what=tag[1:]))
    page.add(a_test("v2.7.6", "2026-12-18T06:01:00Z"))
    page.make()
    folds, rest = folded(page.files["history.html"])
    assert [summary for summary, _ in folds] == [
        "8 to 18 December v2.7.3 to v2.7.6, 8 events", "30 November v2.7.2, 2 events"]
    for tag in ("v2.8.0", "v2.7.8", "v2.7.7"):
        assert tag + " published" in rest
    for tag in ("v2.7.6", "v2.7.5", "v2.7.4", "v2.7.3"):
        assert tag + " published" in folds[0][1] and tag + " published" not in rest
    assert "Build and tests passed at 06:01" in folds[0][1] and "v2.7.2 published" in folds[1][1]
    assert "18 December" in folds[0][1] and "15 December" in folds[0][1]
    # it opens without a script
    assert Parsed(page.files["history.html"]).tags.count("script") == 1


def test_nothing_is_folded_while_there_are_few_releases(page):
    page.events = {}
    page.add(published("v2.8.0", "2026-12-24T06:00:00Z", type_="minor"),
             an_event("updates-declined", "updates/declined-1", "2026-11-01T10:00:00Z", what="traefik 43"))
    page.make()
    assert folded(page.files["history.html"])[0] == []


def test_the_line_about_the_first_part_is_never_folded(page):
    a_history(page)
    for number, tag in enumerate(("v2.8.1", "v2.8.2", "v2.8.3")):
        page.add(published(tag, "2026-12-%dT06:00:00Z" % (28 + number)))
    page.make()
    folds, rest = folded(page.files["history.html"])
    # the month is in two parts, with the line between them
    assert [summary for summary, _ in folds] == [
        "25 to 27 December v2.8.0, 2 events", "22 to 24 December v2.7.7, v2.7.8, 3 events"]
    assert TOLD in rest and "Ceph" in folds[1][1]


def test_an_event_without_a_day_is_not_lost_in_a_fold(page):
    page.events["events/x/y.json"] = "{"
    page.make()
    folds, _ = folded(page.files["history.html"])
    assert folds == [["Without a date 1 event", "Without a date Unknown event Record: x/y"]]


@pytest.mark.parametrize("count", [1, 7, 40])
def test_every_event_is_on_the_page(page, tmp_path, count):
    one_of_each(page, tmp_path)
    for number in range(count):
        tag = "v2.6.%d" % number
        page.add(published(tag, "2026-%02d-%02dT06:00:00Z" % (1 + number % 11, 1 + number % 28), recorded=FIRST),
                 a_test(tag, "2026-%02d-%02dT06:09:00Z" % (1 + number % 11, 1 + number % 28), recorded=FIRST))
    page.now = "2026-12-28T12:00:00Z"
    page.make()
    links = Parsed(page.files["history.html"]).links
    for event in page.record["events"]:
        assert event["proof"] in links, event["id"]
    shown = sum(page.history.count(text) for text in ("Release notes", "Run details", "Pull request", "Ticket"))
    assert shown >= len(page.record["events"])


def test_many_events_are_on_more_than_one_page(page):
    page.events = {}
    count = 2 * history_html.PER_PAGE + 1
    for number in range(count):
        page.add(an_event("updates-declined", "updates/declined-%d" % number,
                          "2026-12-%02dT%02d:%02d:00Z" % (1 + number // 600, number // 60 % 10, number % 60),
                          WEB + "/pull/%d" % number, "maintainer", what="n%d." % number + "b " * 140 + "b"))
    page.make()
    names = ["history.html", "history-2.html", "history-3.html"]
    assert names[1:] == [name for name in page.more if name.startswith("history")]
    texts = [Parsed(page.all[name]).text for name in names]
    assert all(len(page.all[name]) < 1_000_000 for name in names)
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
    assert len(page.files["history.html"]) < 1_000_000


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


def test_the_page_of_a_given_up_release_says_why(page):
    page.graph["releases"] = [row for row in page.graph["releases"] if row["version"] != "v2.7.7"]
    page.graph["givenUp"] = [{"version": "v2.7.7", "date": "2026-12-24", "reason": "It loses routes.",
                              "wasLatest": True}]
    page.add(an_event("release-given-up", "releases/v2.7.7/given-up-1", release="v2.7.7",
                      by="maintainer", reason="It loses routes.", replacedBy="v2.7.8"))
    page.make()
    text = page.release("v2.7.7")
    assert "v2.7.7 withdrawn for good Reason: It loses routes. Replaced by v2.7.8 Process: Manual" in text
    assert "State Withdrawn" in text and page.state["history"] and "in the record only" not in text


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
