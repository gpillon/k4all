"""release-planner.py status-page: the public pages that say what the
state of k4all's releases is (k4all#394). Facts in, status.json and the pages
out."""

import base64
import datetime
import hashlib
import html
import html.parser
import importlib
import importlib.util
import json
import os
import re
import shutil
import signal
import subprocess
import time

import pytest
import yaml

from conftest import REPO
from planner import UPGRADE, run
import github_api       # planner.py has put it on the path
from status_facts import (AROUND, APPS, CHECKS, HOLDS, MANIFEST, NOW, OLD, PINS, RELEASES, SCENARIOS, WEB, Status,
                          a_lab_run, a_run, a_red_build, an_issue, four_colours, stopped_in_the_lab, write,
                          write_pins)
import test_release_planner_advisories as advisories_tests
import test_release_planner_feed_text as feed_tests
import test_release_planner_guest_escapes as escape_tests
from test_lab_workflow import WORKFLOWS, triggers

from release_planner import (classifier, cut, in_flight, modules_of, promotion, site,
                             status, status_html, status_texts, take_now, watch_checks)
from release_planner.commands import watch
from release_planner.facts import Facts
from release_planner.policy import POLICY, load_policy

EN = status_texts.EN
PROMISE = "becomes the current release on"
DECIDE = " (component minor) needs a decision: the first newer version of its line is from x"
BY_HAND = "k4all-operator v0.8.0 → v0.8.1 is left to a human: a release that names it"
END_OF_LIFE = "Kubernetes 1.36 reaches end of life on %s, within 4 months or past: plan the next minor"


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
    """The words of all pages."""
    return Parsed(page.html).text


def overview(page):
    """The words of the first page: what is open, and the notices."""
    return Parsed(page.files["index.html"]).text


# what the promotion says of a release that waits for the lab, since k4all#259
SINCE = ("v2.8.1 is waiting for a lab since 2026-12-25: no lab run of it began yet. "
         "lab-candidate.yaml starts one")
STUCK = ("v2.8.1 is waiting for a lab since 2026-12-25: the last lab run gave no result: it left no "
         "clear answer (%s/actions/runs/1). It was try 2, and no other one starts by itself. Look at "
         "the run, then: x" % WEB)
BY_COMMAND = "gh workflow run promotion.yaml -f version=v2.8.1 -f dry_run=false"
# what `promote --kind schedule` of k4all#259 writes for a cluster patch that moves
# Cilium, when all its tests are green (the keys that status-facts.sh keeps)
AGAIN = ("v2.8.1 is waiting for a lab since 2026-12-22: it has a green test (%s/actions/runs/501), "
         "and a newer one did not end yet (%s/actions/runs/502)" % (WEB, WEB))
MOVES_CILIUM = {
    "action": "nothing", "version": "v2.8.1", "red": [], "lab": {
        "state": "green", "since": "2026-12-25", "run": WEB + "/actions/runs/501",
        "needsPerson": True, "untested": ["cilium"],
        "why": "v2.8.1 moves Cilium, and no automatic test runs Cilium: test it on a cluster with "
               "Cilium, then promote it by hand: " + BY_COMMAND}}
UNSURE = ("Kubernetes 1.36.8 (v2.8.0) may be affected by CVE-2025-14269 (high), no CVE record says "
          "which versions, its title is `Credential caching in Headlamp with Helm enabled`: "
          "https://github.com/kubernetes/kubernetes/issues/135798")
HIGH = ("Kubernetes 1.36.8 (v2.8.0) is affected by CVE-2026-7 (high), fixed in 1.36.9: "
        "https://www.cve.org/CVERecord?id=CVE-2026-7")
# of a component in the release manifest (feed_text.py)
PART = ("metrics-server 0.9.1 (v2.8.0) is affected by CVE-2026-9 (high), fixed in 0.9.2: "
        "https://github.com/kubernetes/kubernetes/issues/9")


# --- the four colours: one rule each ------------------------------------------------
def green_in_line(page):
    page.upstream("cert-manager", "v1.21.4", "2026-12-15")


def green_too_new(page):
    page.upstream("cert-manager", "v1.21.4", "2026-12-23")


def green_on_hold(page):
    page.upstream("topolvm", "17.4.0", "2026-12-02", "0.43.0")
    page.hold("topolvm", "17.4.0", "2027-02-15")


def green_system(page):
    page.upstream("kubernetes", "1.36.9", "2026-12-10")


def green_security_is_looked_up_on_sunday(page):
    page.advisories["lines"] = [line.replace("v2.8.0", "v2.7.8") for line in
                                page.advisories["lines"] + [HIGH]]


def green_the_system_release_runs_by_itself(page):
    page.crons["node-track"] = "47 4 * 1,4,7,10 1"
    page.node_track = "pull-request"
    page.runs["node"] = [a_run("2026-10-26")]
    page.upstream("kubernetes", "1.36.9", "2026-08-10")


def green_waits_less_than_a_day_for_the_lab(page):
    page.the_lab_starts_by_itself()
    page.a_published_patch()
    page.thursday_will("stay", SINCE, lab="waiting")


def green_candidate_runs(page):
    page.a_patch()
    page.candidate = {"version": "v2.8.1", "step": "testing", "lab": True, "stopped": None}


def green_candidate_waits_for_thursday(page):
    page.promotes_on_thursday()
    page.a_published_patch()
    page.thursday_will("promote")


def green_the_lab_tests_the_candidate(page):
    page.a_published_patch()
    page.runs["lab"].insert(0, a_lab_run("2026-12-25T15:00:00Z", None))


def green_pull_is_tested(page):
    page.a_pull(kind_e2e=None)


def green_pull_has_just_been_made(page):
    page.a_pull(committed="2026-12-25T16:30:00Z", **{
        name.replace("-", "_"): "" for name in CHECKS})


def green_pull_merges_itself(page):
    page.a_pull(merges=True)
    page.runs["cluster"].insert(0, a_run("2026-12-25T15:00:00Z", None))


def yellow_needs_the_lab(page):
    page.upstream("cilium", "1.20.6", "2026-12-15")


def yellow_asks_soon(page):
    page.upstream("cert-manager", "v1.22.0", "2026-12-20")


def yellow_hold_ends(page):
    page.upstream("topolvm", "17.4.0", "2026-12-02", "0.43.0")
    page.hold("topolvm", "17.4.0", "2027-01-05")


def yellow_system_soon(page):
    page.upstream("kubernetes", "1.36.9", "2026-10-10")      # 90 days: 8 January


def yellow_high_security_problem_in_the_system(page):
    page.advisories["lines"].append(HIGH)


def yellow_nobody_can_tell_whether_a_problem_is_ours(page):
    page.advisories["lines"].append(UNSURE)


def yellow_high_security_problem_in_a_part_of_the_cluster(page):
    page.advisories["lines"].append(PART)


def yellow_merged_and_in_no_release(page):
    page.merge("2026-12-15", traefik="42.4.4")


def yellow_a_system_update_is_merged(page):
    page.upstream("kubernetes", "1.36.9", "2026-12-10")
    page.merge("2026-12-20", kubernetes="1.36.9")


def yellow_waits_more_than_a_day_for_the_lab(page):
    green_waits_less_than_a_day_for_the_lab(page)
    page.releases[-1]["publishedAt"] = "2026-12-24T16:00:00Z"


def yellow_misses_the_next_thursday(page):
    page.now = "2026-12-30T17:00:00Z"
    page.promotes_on_thursday()
    page.a_published_patch("2026-12-30T10:00:00Z")
    page.runs["cluster"].insert(0, a_run("2026-12-30", event="workflow_dispatch"))
    page.runs["watch"].insert(0, a_run("2026-12-27"))
    page.runs["vm-weekly"].insert(0, a_run("2026-12-27"))
    page.runs["build"].insert(0, a_run("2026-12-30"))
    page.runs["lab"].insert(0, a_lab_run("2026-12-30T12:00:00Z"))
    page.thursday_will("nothing")


def yellow_a_person_started_a_second_test(page):
    orange_waits_three_days_for_the_lab(page)
    page.thursday_will("stay", AGAIN, lab="waiting", run=WEB + "/actions/runs/502", why=AGAIN)


def yellow_an_older_release_waits_too(page):
    page.a_published_patch()
    a_second_patch(page, conclusion="success", jobs=("test / lint-and-test", "vm-sync / sync from "
                                                     "v2.8.0", "release"))
    page.releases.append(page.a_release("v2.8.2", "2026-12-25", prerelease=True))
    page.the_lab_starts_by_itself()
    page.thursday_will("promote", version="v2.8.2", lab="green")


def a_second_patch(page, **build):
    """v2.8.2 is tagged. By default its build stopped in the first job, because
    v2.8.1 waits for its promotion (k4all#255)."""
    page.graph["clusterPatches"].append({"version": "v2.8.2", "imageRelease": "v2.8.0",
                                         "notes": "x"})
    page.tags.append("v2.8.2")
    page.builds["v2.8.2"] = page.a_build(**build or {
        "conclusion": "failure", "jobs": ("version", "test / lint-and-test"), "version": "failure"})


def yellow_a_newer_tag_waits_for_the_release_before_it(page):
    page.the_lab_starts_by_itself()
    page.a_published_patch()
    page.thursday_will("promote", lab="green")
    a_second_patch(page)


def yellow_a_release_holds_the_pull_request(page):
    page.a_pull(merges=True)
    green_candidate_runs(page)


def yellow_a_test_that_does_not_count_failed(page):
    page.the_lab_starts_by_itself()
    page.a_published_patch()
    page.runs["lab"].insert(0, a_lab_run("2026-12-25T10:00:00Z", "failure"))
    page.thursday_will("promote", lab="green")


def orange_system_is_due(page):
    page.upstream("kubernetes", "1.36.9", "2026-09-26")      # 90 days: today


def orange_merged_for_two_weeks(page):
    page.merge("2026-12-11", traefik="42.4.4")


def orange_a_system_update_is_merged_for_two_weeks(page):
    page.upstream("kubernetes", "1.36.9", "2026-12-01")
    page.merge("2026-12-11", kubernetes="1.36.9")


def orange_waits_three_days_for_the_lab(page):
    green_waits_less_than_a_day_for_the_lab(page)
    page.releases[-1]["publishedAt"] = "2026-12-22T16:00:00Z"


def orange_no_automatic_test_runs_a_part_of_it(page):
    green_waits_less_than_a_day_for_the_lab(page)
    page.promotion = MOVES_CILIUM


def orange_no_other_test_starts_by_itself(page):
    green_waits_less_than_a_day_for_the_lab(page)
    page.thursday_will("stay", STUCK, lab="waiting", run=WEB + "/actions/runs/1", person=True)


def yellow_answered(page):
    page.runs["watch"] = [a_run("2026-12-20", "failure")]
    page.issues = [an_issue("watch", "topolvm 17.3.0 → 17.3.1" + DECIDE)]


def yellow_lab_failed(page):
    page.runs["lab"].insert(0, a_run("2026-12-23", "failure", "workflow_dispatch"))


def yellow_a_run_without_a_result(page):
    page.runs["vm-weekly"].insert(0, a_run("2026-12-25", "timed_out"))


def yellow_candidate_not_known(page):
    page.a_patch()
    page.releases.append(page.a_release("v2.8.1", "2026-12-25", prerelease=True))


def yellow_nobody_knows_what_thursday_does(page):
    # the lab passed, and the promotion's own decision is not there
    page.promotes_on_thursday()
    page.a_published_patch()
    page.runs["lab"].insert(0, a_lab_run("2026-12-25T15:00:00Z"))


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


def orange_nobody_knows_of_a_lab(page):
    page.a_published_patch()


def orange_the_promotion_waits_for_the_lab(page):
    page.promotes_on_thursday()
    page.a_published_patch()
    page.thursday_will("stay", "v2.8.1 is waiting for a lab: it has no result of the check lab (x)")


def orange_candidate_ready(page):
    page.a_published_patch()        # nothing promotes by itself yet
    page.runs["lab"].insert(0, a_lab_run("2026-12-25T15:00:00Z"))


def orange_pull_was_stopped_by_a_person(page):
    page.a_pull(merges=True, labels=["Hold"])


def orange_pull_does_not_move(page):
    page.a_pull(merges=True, done="2026-12-25T10:00:00Z")


def orange_the_release_of_the_users_is_withdrawn(page):
    page.graph["releases"][-1]["blocked"] = True


def orange_end_of_life_comes(page):
    page.runs["watch"] = [a_run("2026-12-20", "failure")]
    page.issues = [an_issue("watch", END_OF_LIFE % "2026-12-25")]


def orange_another_release_failed_in_the_lab(page):
    page.runs["lab"].insert(0, a_lab_run("2026-12-25", "failure", "v2.7.8", "hop"))


def orange_by_hand(page):
    page.upstream("k4all-operator", "v0.8.1", "2026-12-10")


def orange_only_the_issue_knows_what_is_by_hand(page):
    page.missing.append("upstream")
    page.runs["cluster"] = [a_run("2026-12-21", "failure")]
    page.issues = [an_issue("cluster", BY_HAND)]


def orange_a_minor_waits_for_a_person(page):
    page.promotes_on_thursday()
    page.tags.append("v2.9.0")
    page.graph["releases"].append({"version": "v2.9.0", "kind": "minor"})
    page.candidate = {"version": "v2.9.0", "step": "waiting", "lab": True, "stopped": None}


def a_minor(page, state, red=(), **fields):
    """v2.9.0 is green, and the promotion says what its request is."""
    orange_a_minor_waits_for_a_person(page)
    page.promotion = {"action": "stay" if red else "nothing", "version": "v2.9.0", "red": list(red),
                      "approval": dict({"state": state, "run": None, "since": None}, **fields)}


def orange_a_request_waits(page):
    a_minor(page, "waiting", run=WEB + "/actions/runs/901", since="2026-12-24")


LOOK = ("v2.8.1 comes from a branch, and a person looks at it before it is Latest: it is a patch of the "
        "stream before v2.9.0, which was given up: gh workflow run promotion.yaml -f version=v2.8.1 -f "
        "dry_run=false")
AFTER_ONE = ("v2.8.1 follows v2.8.0, which was promoted before and is blocked, and a person looks at it before it is "
             "Latest: no check can tell whether it has the repair")
LOOK_AT = "v2.8.1, to look at: it moves cilium from 1.20.6 to 1.20.7, and v2.9.0 moved it too"


def orange_a_person_looks_at_an_urgent_patch(page):
    page.promotes_on_thursday()
    page.a_published_patch()
    page.thursday_will("nothing", lab="green")
    page.promotion["look"] = {"command": "x"}


REJECTED = ("v2.9.0 was rejected on 2026-12-24 (https://github.com/gpillon/k4all/actions/runs/901), "
            "and stays a prerelease")
NO_REVIEWER = "v2.9.0 is green, and nobody can be asked to approve it: the environment"


def orange_the_maintainer_said_no(page):
    a_minor(page, "rejected", run=WEB + "/actions/runs/901", since="2026-12-24")


def orange_nobody_can_say_yes(page):
    a_minor(page, "not-set-up", [NO_REVIEWER])


def orange_only_the_issue_knows(page):
    page.missing.append("upstream")
    page.runs["watch"] = [a_run("2026-12-20", "failure")]
    page.issues = [an_issue("watch", "topolvm 17.3.1 → 17.4.0" + DECIDE)]


def red_stopped(page):
    page.a_patch()
    page.candidate = {"version": "v2.8.1", "step": "testing", "lab": True, "stopped": "tests"}


def red_no_lab_is_on(page):
    red_stopped(page)
    page.candidate.update(step="lab", stopped="no-lab")


def red_the_lab_failed(page):
    page.a_published_patch()
    page.runs["lab"].insert(0, a_lab_run("2026-12-25T10:00:00Z", "failure"))


def red_the_promotion_refuses(page):
    page.promotes_on_thursday()
    page.a_published_patch()
    page.thursday_will("stay", "the check code is not green: failed (x)")


def red_build_does_not_end(page):
    page.a_patch()
    page.builds["v2.8.1"] = page.a_build(None, vm=None, started="2026-12-25T04:00:00Z")


def red_end_of_life_is_over(page):
    orange_end_of_life_comes(page)
    page.issues = [an_issue("watch", END_OF_LIFE % "2026-12-24")]


def red_the_users_release_failed_in_the_lab(page):
    page.runs["lab"].insert(0, a_lab_run("2026-12-25", "failure", "v2.8.0", "hop"))


def red_facts_missing_for_long(page):
    page.missing.append("upstream")
    page.unread = {"upstream": "2026-12-24T04:23:00Z"}


def red_update_not_checked_for_long(page):
    yellow_update_not_checked(page)
    page.unread = {"update:cert-manager": "2026-12-24T04:23:00Z"}


def red_pull_failed(page):
    page.a_pull(merges=True, chart_pins="failure")


def red_late(page):
    page.runs["watch"] = [a_run("2026-12-13")]


def red_off(page):
    page.off.append("cluster-track")


def red_run_failed(page):
    page.runs["cluster"] = [a_run("2026-12-21", "failure")]


def red_main_failed(page):
    page.runs["build"] = [a_red_build()]


def red_weekly_test_failed(page):
    page.runs["vm-weekly"] = [a_run("2026-12-20", "failure")]


COLOUR_RULES = [
    ("green", "next-update", green_in_line), ("green", "too-new", green_too_new),
    ("green", "on-hold", green_on_hold), ("green", "system", green_system),
    ("green", "system", green_the_system_release_runs_by_itself),
    ("green", "security-later", green_security_is_looked_up_on_sunday),
    ("green", "candidate-runs", green_waits_less_than_a_day_for_the_lab),
    ("green", "candidate-runs", green_candidate_runs),
    ("green", "candidate-runs", green_candidate_waits_for_thursday),
    ("green", "candidate-runs", green_the_lab_tests_the_candidate),
    ("green", "pull-runs", green_pull_is_tested),
    ("green", "pull-runs", green_pull_has_just_been_made),
    ("green", "pull-runs", green_pull_merges_itself),
    ("yellow", "needs-lab", yellow_needs_the_lab), ("yellow", "asks-soon", yellow_asks_soon),
    ("yellow", "hold-ends", yellow_hold_ends),
    ("yellow", "answered", yellow_answered), ("yellow", "lab-failed", yellow_lab_failed),
    ("yellow", "no-result", yellow_a_run_without_a_result),
    ("yellow", "system-soon", yellow_system_soon),
    ("yellow", "system-soon", yellow_high_security_problem_in_the_system),
    ("yellow", "system-soon", yellow_a_system_update_is_merged),
    ("yellow", "security-unsure", yellow_nobody_can_tell_whether_a_problem_is_ours),
    ("yellow", "security-part", yellow_high_security_problem_in_a_part_of_the_cluster),
    ("yellow", "merged", yellow_merged_and_in_no_release),
    ("yellow", "candidate-lab-waits", yellow_waits_more_than_a_day_for_the_lab),
    ("yellow", "candidate-lab-again", yellow_a_person_started_a_second_test),
    ("yellow", "candidate-early", yellow_misses_the_next_thursday),
    ("yellow", "candidate-overtaken", yellow_an_older_release_waits_too),
    ("yellow", "candidate-next", yellow_a_newer_tag_waits_for_the_release_before_it),
    ("yellow", "pull-waits", yellow_a_release_holds_the_pull_request),
    ("yellow", "lab-extra", yellow_a_test_that_does_not_count_failed),
    ("yellow", "candidate-not-known", yellow_candidate_not_known),
    ("yellow", "candidate-not-known", yellow_nobody_knows_what_thursday_does),
    ("yellow", "not-known", yellow_fact_missing),
    ("yellow", "updates-not-known", yellow_update_not_checked),
    ("orange", "decision", orange_decision), ("orange", "decision", orange_decision_is_late),
    ("orange", "decision", orange_hold_ended),
    ("orange", "decision", orange_every_update_of_kube_vip), ("orange", "pull", orange_pull),
    ("orange", "pull-held", orange_pull_was_stopped_by_a_person),
    ("orange", "pull-stuck", orange_pull_does_not_move),
    ("orange", "candidate-lab", orange_nobody_knows_of_a_lab),
    ("orange", "candidate-lab", orange_the_promotion_waits_for_the_lab),
    ("orange", "candidate-ready", orange_candidate_ready),
    ("orange", "candidate-big", orange_a_minor_waits_for_a_person),
    ("orange", "candidate-big", orange_a_request_waits),
    ("orange", "candidate-rejected", orange_the_maintainer_said_no),
    ("orange", "candidate-no-review", orange_nobody_can_say_yes),
    ("orange", "by-hand", orange_by_hand), ("orange", "system-due", orange_system_is_due),
    ("orange", "system-due", orange_a_system_update_is_merged_for_two_weeks),
    ("orange", "merged-long", orange_merged_for_two_weeks),
    ("orange", "candidate-person", orange_no_automatic_test_runs_a_part_of_it),
    ("orange", "candidate-look", orange_a_person_looks_at_an_urgent_patch),
    ("orange", "candidate-no-lab", orange_waits_three_days_for_the_lab),
    ("orange", "candidate-no-lab", orange_no_other_test_starts_by_itself),
    ("orange", "by-hands", orange_only_the_issue_knows_what_is_by_hand),
    ("orange", "end-of-life", orange_end_of_life_comes),
    ("orange", "withdrawn", orange_the_release_of_the_users_is_withdrawn),
    ("orange", "lab-other", orange_another_release_failed_in_the_lab),
    ("red", "stopped", red_stopped), ("red", "stopped", red_no_lab_is_on),
    ("red", "stopped", red_the_lab_failed), ("red", "stopped", red_the_promotion_refuses),
    ("red", "stopped", red_build_does_not_end), ("red", "pull-failed", red_pull_failed),
    ("red", "late", red_late), ("red", "off", red_off), ("red", "run-failed", red_run_failed),
    ("red", "weekly-failed", red_weekly_test_failed), ("red", "main-failed", red_main_failed),
    ("red", "end-of-life-over", red_end_of_life_is_over),
    ("red", "lab-release", red_the_users_release_failed_in_the_lab),
    ("red", "not-known-long", red_facts_missing_for_long),
    ("red", "updates-not-known-long", red_update_not_checked_for_long),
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
    from_the_issue = {kind for kind, _ in status.REASONS} - {
        "decision", "late", "by-hand", "end-of-life", "waits-for-lab", "for-a-person",
        "required-check", "release-hangs", "approval", "look"}
    tested = {kind for _, kind, _ in COLOUR_RULES} | from_the_issue | {
        "decisions", "asked", "together"}
    # these have other sentences in a special case
    assert set(status.KINDS) == tested == set(EN["kinds"]) - {
        "weekly-before", "lab-release-image", "no-result-lab", "late-build"}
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


# --- the condition of k4all ---------------------------------------------------------------
def test_all_well_has_nothing_open(page):
    page.make()
    assert (page.state["colour"], page.state["answer"]) == ("green", "nothing")
    assert "Normal: No open problems or actions" in text_of(page)
    assert page.said.endswith("Status: Normal. No open problems or actions.\n")


@pytest.mark.parametrize("change, answer, said", [
    (orange_decision, "needs-you", "Action pending: Traefik 3.8.0: decision open"),
    (red_late, "needs-you", "Problem: Weekly check overdue"),
    (yellow_needs_the_lab, "look", "Notice: No open problems or actions"),
    (yellow_fact_missing, "not-known", "Notice: Status incomplete: some data is not available"),
])
def test_the_answer(page, change, answer, said):
    change(page)
    page.make()
    assert page.state["answer"] == answer
    assert said in overview(page)
    assert "Status: %s. %s." % tuple(said.split(": ", 1)) in page.said


def test_the_overview_counts_what_is_open(page):
    four_colours(page)
    page.make()
    text = overview(page)
    assert "Problem: 1 security advisory affects the current release 1 problem 2 pending actions " \
        "2 notices 7 component updates: 2 decisions open, 2 ready, 2 scheduled and 1 on hold" in text
    # what is counted is there: the seven are on their own page
    links = Parsed(page.files["index.html"]).links
    assert {"#red", "#orange", "#yellow", "components.html"} <= set(links)
    assert Parsed(page.files["components.html"]).tags.count("tr") == 8


def test_the_number_of_updates_says_what_it_adds_up(page):
    green_on_hold(page)
    page.make()
    assert "1 component update: 1 on hold" in overview(page)
    page.merge("2026-12-20", traefik="42.4.4")
    page.upstream("cert-manager", "v1.21.4", "2026-12-23T10:00:00Z")
    page.make()
    assert "3 component updates: 1 ready, 1 too new and 1 on hold" in overview(page)


def test_the_condition_is_the_one_of_the_upcoming_release_when_nothing_is_open(page):
    green_candidate_waits_for_thursday(page)
    page.make()
    assert "Normal: v2.8.1 becomes the current release on 31 December" in overview(page)


FACTS = ["releases", "tags", "issues", "pulls", "upstream", "workflows", "runs-watch",
         "runs-cluster", "runs-vm-weekly", "runs-lab", "runs-build"]


@pytest.mark.parametrize("fact", FACTS)
def test_a_missing_fact_is_never_good(page, fact):
    page.missing.append(fact)
    page.make()
    assert page.state["answer"] == "not-known" and page.state["colour"] == "yellow"
    # without the tags nobody knows which release has an update of main either
    assert page.item("not-known")["data"]["facts"] == ["merged"] * (fact == "tags") + [fact]
    assert EN["facts"][fact] in text_of(page)
    assert EN["conditions"]["nothing"] not in page.html


@pytest.mark.parametrize("key", [key for key, _ in status.MACHINES])
def test_the_runs_of_each_machine_can_be_missing(page, key):
    file = dict(status.MACHINES)[key]
    page.crons[file.removesuffix(".yaml")] = "23 5 * * *"
    page.missing.append("runs-" + key)
    page.make()
    # there is a workflow for the promotion then, and nobody says what it would do
    assert page.item("not-known")["data"]["facts"] == ["runs-" + key] + ["promotion"] * (key == "promotion")
    assert EN["facts"]["runs-" + key] in text_of(page) and EN["facts"]["other"] not in text_of(page)


def test_a_fact_without_a_name_does_not_stop_the_page(page):
    page.missing.append("runs-lab")
    page.make()
    for facts, said in ((["new"], "other data"), (["new", "newer"], "other data"),
                        (["runs-lab", "new"], "runs of the lab test and other data")):
        page.item("not-known")["data"]["facts"] = facts
        pages = status_html.pages(page.state, EN)
        assert set(pages) == {"index.html", "releases.html", "components.html", "automation.html"}
        text = Parsed(pages["index.html"]).text
        assert "Not available %s" % said in text and text.count("other data") == 1


def test_each_fact_that_the_script_can_leave_out_has_a_name():
    script = facts_script()
    kept = set(re.findall(r'\bkeep "?([a-z-]+)\.json"? ', script))
    machines = script.partition("<< 'MACHINES'\n")[2].partition("\nMACHINES\n")[0]
    kept |= {"runs-" + line.split()[0] for line in machines.splitlines()} | {"upstream"}
    assert len(kept) == 22 and "previous" in kept and "runs-update-answers" in kept
    # and what the page itself calls missing
    with open(os.path.join(UPGRADE, "release_planner", "status.py"), encoding="utf-8") as fh:
        code = fh.read()
    kept |= set(re.findall(r'(?:self\._read\(|self\.missing\.append\()"([a-z-]+)"[,)]', code))
    kept |= {"runs-" + key for key, _ in status.MACHINES}
    # without the choices an update has no button, and without the two others what is in
    # preparation says so itself: the page is complete
    assert kept - set(EN["facts"]) == {"choices", "titles", "cluster-waits"}
    assert "other" not in kept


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
    assert "Validation Not available" in text_of(page)


def test_with_no_fact_at_all_there_is_still_a_page(page):
    page.missing = FACTS + ["builds/" + tag for tag in page.tags] + [
        "tags/" + tag for tag in page.tags]
    page.make()
    assert page.state["answer"] == "not-known"
    assert page.state["latest"] is None and page.state["history"] is None
    assert "Current release Not available" in text_of(page)


def test_a_missing_fact_does_not_hide_what_is_known(page):
    red_late(page)
    page.missing.append("upstream")
    page.make()
    assert page.state["answer"] == "needs-you" and page.kinds("yellow") == ["not-known"]


def test_what_cannot_be_read_says_since_when_and_what_to_do(page):
    page.missing.append("upstream")
    page.make()
    assert page.state["unread"] == {"upstream": NOW}        # the next page reads it
    assert page.state["answer"] == "not-known"
    page.unread = {"upstream": "2026-12-24T17:00:01Z", "pulls": "2026-10-01T00:00:00Z"}
    page.make()
    assert page.kinds("red") == [] and page.state["unread"] == {"upstream": "2026-12-24T17:00:01Z"}
    page.unread = {"upstream": "2026-12-24T17:00:00Z"}
    page.make()
    assert page.kinds("red") == ["not-known-long"] and "not-known" not in page.kinds()
    text = text_of(page)
    assert "not available since 24 December" in text and EN["facts"]["upstream"] in text and "Next step" in text


def test_a_source_that_cannot_be_read_says_since_when(page):
    yellow_update_not_checked(page)
    page.make()
    assert page.state["unread"] == {"update:cert-manager": NOW}
    red_update_not_checked_for_long(page)
    page.make()
    assert "since 24 December" in text_of(page) and "cert-manager" in text_of(page)
    assert page.kinds("yellow") == []


@pytest.mark.parametrize("since", ["x", None, 5, "2027-01-01T00:00:00Z", "2026-12-20"])
def test_a_time_that_the_last_page_cannot_have_written_is_not_believed(page, since):
    page.missing.append("upstream")
    page.unread = {"upstream": since}
    page.make()
    assert page.state["unread"] == {"upstream": NOW} and page.kinds("yellow") == ["not-known"]


def test_without_the_last_page_nobody_knows_since_when(page):
    page.missing.append("previous")
    page.make()
    assert page.state["answer"] == "nothing"        # nothing is unread, so nothing is lost
    page.missing.append("upstream")
    page.make()
    assert page.item("not-known")["data"]["facts"] == ["upstream", "previous"]


def test_the_weekly_check_could_not_read_it_either(page):
    yellow_update_not_checked(page)
    page.runs["watch"] = [a_run("2026-12-20", "failure")]
    page.issues = [an_issue("watch", "could not check the updates of cert-manager: HTTP 500")]
    page.make()
    assert page.kinds() == ["updates-not-known-long"]       # one thing, and not two
    item = page.item("updates-not-known-long")
    assert (item["data"]["since"], item["link"]) == ("2026-12-20", WEB + "/issues/289")
    # it can be read again: nothing to ask
    page.sources["github:cert-manager/cert-manager"] = {"versions": [
        {"version": PINS["cert-manager"], "date": "2026-10-01T00:00:00Z"}]}
    page.make()
    assert page.kinds() == ["answered"]


# --- the updates ----------------------------------------------------------------------
def test_an_update_that_waits_says_what_it_is_since_when_and_what_to_do(page):
    orange_decision_is_late(page)
    page.make()
    item = page.item("decision")
    assert item["id"] == "update:topolvm:17.4.0"
    assert item["data"]["since"] == "2026-12-02" and item["data"]["overdue"] is True
    text = overview(page)
    assert "TopoLVM 0.43.0: decision open" in text and "Next step Approval" in text
    assert "Current version 0.42.1 (chart 17.3.1) New version 0.43.0 (chart 17.4.0)" in text
    assert "Released 2 December" in text and "Decision overdue since 17 December" in text
    assert "TopoLVM %s" % EN["components"]["topolvm"][1] in text_of(page)


def test_the_lines_of_one_component_are_one_thing(page):
    for version, day in (("v1.22.0", "2026-10-10"), ("v1.22.4", "2026-11-10"),
                         ("v1.23.1", "2026-12-10")):
        page.upstream("cert-manager", version, day)
    page.make()
    data = page.item("decision")["data"]
    assert data["to"] == "v1.23.1" and data["also"] == ["v1.22.4"]
    assert data["since"] == "2026-10-10"        # the oldest question decides when it is late
    text = text_of(page)
    assert "Also available 1.22.4" in text
    assert "Released 10 December" in text and "10 October" not in text


@pytest.mark.parametrize("held", [None, "2027-06-30", "2027-01-05"])
def test_a_date_next_to_a_version_is_the_one_of_that_version(page, held):
    page.upstream("cert-manager", "v1.22.0", "2026-08-10")
    page.upstream("cert-manager", "v1.22.4", "2026-12-10")
    if held:
        page.hold("cert-manager", "v1.22.4", held)
    page.make()
    [item] = page.state["items"]
    assert (item["data"]["released"], item["data"]["first"]) == ("2026-12-10", "2026-08-10")
    text = text_of(page)
    assert "10 December" in text and "First version of this line 10 August" in text


def test_the_first_version_of_a_line_is_not_told_twice(page):
    orange_decision(page)
    page.make()
    assert page.item("decision")["data"]["first"] is None
    assert "First version of this line" not in text_of(page)


def test_updates_with_the_same_hold_are_one_line_with_the_reason(page):
    page.upstream("cert-manager", "v1.22.0", "2026-10-10")
    page.upstream("cert-manager", "v1.23.1", "2026-11-10")
    for version in ("v1.22.0", "v1.23.1"):
        page.hold("cert-manager", version, "2027-06-30", "waits for the summer")
    page.make()
    data = page.item("on-hold")["data"]
    assert (data["to"], data["also"], data["until"]) == ("v1.23.1", ["v1.22.0"], "2027-06-30")
    assert "waits for the summer" in text_of(page) and "30 June 2027" in text_of(page)


@pytest.mark.parametrize("public", ["The new version is not tested yet.", None])
def test_only_the_public_sentence_of_a_hold_is_on_the_page(page, public):
    green_on_hold(page)
    page.holds.clear()
    page.hold("topolvm", "17.4.0", "2027-02-15", public)
    page.make()
    assert page.item("on-hold")["data"]["reason"] == public
    assert ("Reason The new version is not tested yet." in text_of(page)) is bool(public)
    assert "On hold until 15 February 2027" in text_of(page)
    assert WEB + "/blob/main/bootc/upgrade/holds.yaml" in Parsed(page.html).links
    assert "colleagues" not in page.html + json.dumps(page.state)


def test_a_new_version_counts_when_seven_days_are_over(page):
    page.upstream("cert-manager", "v1.21.4", "2026-12-23T10:00:00Z")
    page.make()
    # as in bumps.py: seven full days at the start of the day
    assert page.item("too-new")["data"]["counts"] == "2026-12-31"
    assert "Too new until 31 December" in text_of(page)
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


def test_an_update_on_hold_says_what_it_is_until_when_and_where_that_is_written(page):
    green_on_hold(page)
    page.make()
    data = page.item("on-hold")["data"]
    assert (data["since"], data["until"]) == ("2026-12-02", "2027-02-15")
    text = text_of(page)
    assert "TopoLVM %s From" % EN["components"]["topolvm"][1] in text
    assert "0.43.0 (chart 17.4.0) Released 2 December State On hold until 15 February 2027" in text
    assert EN["holdNote"] in text
    assert WEB + "/blob/main/bootc/upgrade/holds.yaml" in Parsed(page.html).links


def test_the_number_of_a_package_is_called_that(page):
    # traefik 43 is the package of Traefik 3
    page.upstream("traefik", "42.4.4", "2026-12-23", APPS["traefik"])
    page.make()
    assert "To chart 42.4.4" in text_of(page)
    assert "TopoLVM From chart 17.3.0 To chart 17.3.1" in text_of(page)


def test_what_only_a_person_can_bring_says_what_to_do(page):
    orange_system_is_due(page)
    orange_by_hand(page)
    page.make()
    assert page.kinds("orange") == ["by-hand", "system-due"]
    text = overview(page)
    assert "manual update required" in text and "A pull request with the new version." in text
    assert "Next system image overdue" in text and "A system image release with all of these" in text
    assert is_a_heading(page.item("system-due")["link"])


def is_a_heading(link):
    """Whether ``link`` goes to a heading of a file of this repository."""
    path, heading = link.removeprefix(WEB + "/blob/main/").split("#")
    with open(os.path.join(REPO, path), encoding="utf-8") as fh:
        return heading in {each.lower().replace(" ", "-")
                           for each in re.findall(r"^#+ (.*)$", fh.read(), re.M)}


def test_the_next_update_run_is_named(page):
    green_in_line(page)
    page.make()
    # the week of 28 December is 53 and the one after is 1: both odd
    assert page.item("next-update")["data"]["next"] == "2027-01-11"
    assert "Monday 11 January 2027" in text_of(page)


def test_every_component_of_the_policy_is_explained():
    # a new component needs one line in status_texts.py: what it is
    names = {entry.name for entry in load_policy(os.path.join(REPO, POLICY))}
    missing = sorted(names - set(EN["components"]))
    assert not missing, "add a line for %s to `components` in %s" % (
        ", ".join(missing), "bootc/upgrade/release_planner/status_texts.py")


# --- the choices of an orange thing -----------------------------------------------------
NEW = WEB + "/issues/new?title=Later%3A+traefik&body=x&labels=y"


def buttons(page):
    return [name for name, text in EN["choices"].items()
            if re.search(r'<a [^>]*class="button[^"]*"[^>]*>%s<' % text, page.html)]


def test_a_button_is_a_link_to_github_and_needs_its_fact(page):
    orange_decision(page)
    page.make()
    assert buttons(page) == []
    assert "or an entry in the list of updates on hold" in text_of(page)    # as it is decided now
    page.choices = {"update:traefik:43.3.0": {"accept": WEB + "/pull/402", "later": NEW}}
    page.make()
    assert buttons(page) == ["accept", "later"]
    page.choices["update:traefik:43.3.0"]["no"] = NEW
    page.make()
    assert buttons(page) == ["accept", "later", "no"]
    assert "or an entry in the list of updates on hold" not in text_of(page)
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
    assert "Failed : " + EN["tests"]["kind-e2e"] in text and "Running : new-check" in text


def test_the_pull_request_of_the_bot_is_accepted_there(page):
    orange_pull(page)
    page.make()
    item = page.item("pull")
    assert item["choices"] == {"accept": WEB + "/pull/401"}
    assert {test["result"] for test in item["tests"]} == {"passed"}
    assert "cert-manager v1.21.4" in overview(page) and "chore(pins)" not in page.html


@pytest.mark.parametrize("change, colour, kind", [
    # GitHub starts no test for a pull request with a conflict
    (dict(state="dirty", lint_and_test="", chart_pins="", coupled_pins="", kind_e2e=""),
     "orange", "pull-stuck"),
    (dict(state="dirty"), "orange", "pull-stuck"),
    (dict(lint_and_test="", chart_pins="", coupled_pins="", kind_e2e=""), "orange", "pull-stuck"),
    (dict(kind_e2e=""), "orange", "pull-stuck"), (dict(kind_e2e="stale"), "orange", "pull-stuck"),
    (dict(kind_e2e="skipped"), "orange", "pull-stuck"),
    (dict(kind_e2e="neutral"), "orange", "pull-stuck"),
    (dict(kind_e2e="", committed="2026-12-25T16:01:00Z"), "green", "pull-runs"),
    (dict(kind_e2e="", committed="2026-12-25T15:59:00Z"), "orange", "pull-stuck"),
    (dict(kind_e2e=None, committed="2026-12-25T14:01:00Z"), "green", "pull-runs"),
    (dict(kind_e2e=None, committed="2026-12-25T13:59:00Z"), "orange", "pull-stuck"),
    (dict(kind_e2e=None, committed=None), "orange", "pull-stuck"),
    (dict(kind_e2e=None, committed="x"), "orange", "pull-stuck"),
    (dict(merges=True, done=None), "orange", "pull-stuck"),
    (dict(merges=True, draft=True), "orange", "pull-held"),
    (dict(merges=True, changes=True), "orange", "pull-held"),
    (dict(labels=["hold"], kind_e2e=None), "orange", "pull-held"),
    (dict(labels=["hold"], kind_e2e="failure"), "red", "pull-failed"),
    (dict(state="unknown"), "orange", "pull"), (dict(state=None), "orange", "pull"),
])
def test_the_pull_request_is_green_only_while_something_happens(page, change, colour, kind):
    page.a_pull(**change)
    page.make()
    assert [(item["colour"], item["kind"]) for item in page.state["items"]] == [(colour, kind)]
    if change.get("kind_e2e") == "":
        assert "Passed : " + EN["tests"]["kind-e2e"] not in overview(page)
        assert "tests passed" not in overview(page)


def test_a_test_that_did_not_start_is_not_passed(page):
    page.a_pull(kind_e2e="")
    page.make()
    tests = {test["name"]: test["result"] for test in page.item("pull-stuck")["tests"]}
    assert tests == {"lint-and-test": "passed", "chart-pins": "passed", "coupled-pins": "passed",
                     "kind-e2e": "not-run"}
    assert "Not run : " + EN["tests"]["kind-e2e"] in text_of(page)


@pytest.mark.parametrize("parts, app, colour, kind, result", [
    # after an hour a check that never started is stuck, and one that runs is not
    (dict(tests_1="success", tests_2=None), "github-actions", "green", "pull-runs", "running"),
    (dict(tests_1="success", tests_2="success"), "github-actions", "green", "pull-runs", "running"),
    (dict(tests_1=None, tests_2="failure"), "github-actions", "red", "pull-failed", "running"),
    (dict(tests_1=None, tests_2=None), "somebody", "orange", "pull-stuck", "not-run"),
    ({}, "github-actions", "orange", "pull-stuck", "not-run"),
])
def test_the_unit_tests_run_while_their_parts_are_there(page, parts, app, colour, kind, result):
    # GitHub lists the last job of checks.yaml only when the ones before it have ended
    page.a_pull(lint_and_test="", committed="2026-12-25T15:00:00Z")
    page.pulls[0]["checks"] += [
        {"id": 10 + n, "name": name.replace("_", " "), "app": app, "conclusion": said,
         "status": "completed" if said else "in_progress", "completed": None}
        for n, (name, said) in enumerate(parts.items())]
    page.make()
    assert [(item["colour"], item["kind"]) for item in page.state["items"]] == [(colour, kind)]
    assert {test["name"]: test["result"] for test in page.item(kind)["tests"]}["lint-and-test"] == result


def test_only_a_check_of_github_actions_counts_and_only_the_newest(page):
    page.a_pull()
    checks = page.pulls[0]["checks"]
    checks[3]["app"] = "somebody"
    page.make()
    assert page.kinds() == ["pull-stuck"]
    checks[3]["app"] = "github-actions"
    checks.insert(0, dict(checks[3], id=50, status="in_progress", conclusion=None))
    page.make()
    assert page.kinds() == ["pull-runs"]
    checks.append(dict(checks[0], id=51, status="completed", conclusion="failure"))
    page.make()
    assert page.kinds() == ["pull-failed"]


@pytest.mark.parametrize("change, said", [
    (dict(labels=["hold"]), "Label"), (dict(draft=True), "Draft"), (dict(changes=True), "review")])
def test_who_stopped_the_pull_request_can_read_how(page, change, said):
    page.a_pull(**change)
    page.make()
    item = page.item("pull-held")
    assert item["link"] == WEB + "/pull/401" and item["choices"] == {}
    assert said in overview(page)


def test_the_four_tests_have_one_list():
    # the names that GitHub holds a merge for are jobs of this repository, ...
    jobs = {job.get("name", key) for text in WORKFLOWS.values()
            for key, job in yaml.safe_load(text)["jobs"].items()}
    assert set(status.REQUIRED) == set(CHECKS) <= jobs
    assert all(name in EN["tests"] for name in status.REQUIRED)
    # ... and the ones that the bot waits for (k4all#256)
    if importlib.util.find_spec("release_planner.bot_owned"):
        bot_owned = importlib.import_module("release_planner.bot_owned")
        assert status.REQUIRED == bot_owned.REQUIRED
        assert status.HOLD == bot_owned.HOLD


def test_each_check_of_a_pull_request_has_words():
    for text in WORKFLOWS.values():
        workflow = yaml.safe_load(text)
        if "pull_request" in triggers(workflow):
            for key, job in workflow["jobs"].items():
                # one that is skipped for a pull request is in its list too, as "Not required"
                for part in job.get("strategy", {}).get("matrix", {}).get("part", [""]):
                    name = job.get("name", key).replace("${{ matrix.part }}", str(part))
                    assert name in EN["tests"]


# --- a text of an AI ---------------------------------------------------------------------
def test_a_text_of_an_ai_says_that_it_is_one(page):
    orange_decision(page)
    page.ai = {"update:traefik:43.3.0": "Two old settings are gone. k4all's values have neither."}
    page.make()
    assert page.item("decision")["ai"] == page.ai["update:traefik:43.3.0"]
    for label, _ in EN["ai"].values():
        assert "AI model" in label and "Not checked" in label
    # once, and next to the text, with a link to what the AI had read
    label, what = EN["ai"]["notes"]
    assert text_of(page).count("%s %s : Two old settings are gone." % (label, what)) == 1
    assert text_of(page).count(" AI") == 1 and EN["ai"]["log"][0] not in page.html
    news = page.item("decision")["data"]["news"]
    assert '<blockquote><b>%s <a href="%s">%s</a>:</b> Two old' % (
        label, news, what.replace("'", "&#x27;")) in page.html


def test_a_text_of_an_ai_stands_apart_from_state_and_verdict(page):
    orange_decision(page)
    page.ai = {"update:traefik:43.3.0": "Two old settings are gone in this version."}
    page.make()
    [article] = [part for part in re.findall(r"<article.*?</article>", page.html, re.S)
                 if "Two old settings" in part]
    text = article.index("<blockquote>")
    # after the title with the colour, the next step and the buttons, in a box of its own
    for before in ("</h3>", EN["next"], 'class="links"'):
        assert article.index(before) < text
    assert re.search(r"</blockquote></div>", article)
    # and in no title, table or list of the four pages
    for name, content in status_html.pages(page.state, EN).items():
        assert content.count("Two old settings are gone") == (name == "index.html"), name


def test_a_guess_at_a_red_run_is_called_one(page):
    red_weekly_test_failed(page)
    page.ai = {"failed:vm-weekly": "The download of an image probably failed at the start."}
    assert "%s %s : The download of an image" % EN["ai"]["log"] in text_of(page.make())


@pytest.mark.parametrize("ai", [None, {}, {"update:traefik:43.3.0": 5}, {"update:traefik:43.3.0": " "},
                                {"update:traefik:43.3.0": "word " * 5000}, {"nobody": "x"}])
def test_the_page_is_complete_without_an_ai(page, ai):
    orange_decision(page)
    page.ai = ai
    page.make()
    assert page.item("decision")["ai"] is None and EN["ai"]["notes"][0] not in page.html
    assert page.state["answer"] == "needs-you"


def test_a_text_of_an_ai_never_changes_a_colour(page):
    four_colours(page)
    page.ai = None
    before = page.make().state
    # words that the check takes: with others no text would be there, and nothing proved
    words = "All is well here, and it works the same as the one before it."
    page.ai = {item["id"]: words for item in before["items"]}
    after = page.make().state
    assert before["items"] and all(item["ai"] == words for item in after["items"])
    plain, made = status_html.pages(before, EN), status_html.pages(after, EN)
    assert words in made["index.html"] and words not in plain["index.html"]
    for name, content in plain.items():
        rest = re.sub(r"<blockquote>.*?</blockquote>", "", made[name])
        # an item with a title alone has no such part without a text
        assert rest.replace('<div class="said"></div>', "") == content, name
    for state in (before, after):
        for item in state["items"]:
            del item["ai"]
    assert before == after


# --- the machines ------------------------------------------------------------------------
def test_who_starts_the_lab(page):
    page.make()
    assert "Next run Started by hand" in text_of(page)
    page.the_lab_starts_by_itself()
    page.make()
    text = text_of(page)
    assert "Next run Started by hand" not in text
    assert "Next run With the next release, or by hand" in text


def test_each_machine_says_its_last_and_its_next_run(page):
    page.make()
    watch = page.machine("watch")
    assert (watch["last"], watch["result"], watch["next"]) == ("2026-12-20", "fine", "2026-12-27")
    assert page.machine("cluster")["next"] == "2027-01-11"
    assert page.machine("lab")["next"] is None and page.machine("lab")["byHand"] is True
    assert "Next run Sunday 27 December" in text_of(page)


def test_a_machine_that_is_not_built_is_no_machine_that_is_well(page):
    page.make()
    assert page.machine("node")["result"] == page.machine("promotion")["result"] == "not-built"
    assert page.machine("node")["colour"] is None
    assert "%s %s" % EN["results"]["not-built"] in text_of(page)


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
    assert (found and found.date().isoformat()) == following


def test_a_machine_that_never_ran_has_the_time_of_one_run(page):
    page.runs["watch"], page.since["watch"] = [], "2026-12-22T10:00:00+01:00"
    page.make()
    assert page.machine("watch")["result"] == "never" and page.state["colour"] == "green"
    page.since["watch"] = "2026-12-02T10:00:00+01:00"
    page.make()
    assert page.item("late")["data"]["last"] is None


def last_run(page, key):
    """The cell "Last run" of a job."""
    text = page.files["automation.html"]
    row = text[text.index("<b>%s</b>" % EN["machines"][key][0]):].partition("</tr>")[0]
    return re.search(r'class="c-last".*?<div>(.*?)</div>', row)[1]


def test_a_job_says_never_only_when_it_never_ran(page):
    page.runs["watch"], page.since["watch"] = [], "2026-12-02T10:00:00+01:00"
    page.make()
    assert last_run(page, "watch") == "Never" and "Last run Never" in overview(page)
    # it ran, and had no result
    page.runs["watch"] = [a_run("2026-12-22", "cancelled")]
    page.make()
    assert last_run(page, "watch") == "22 December" and "Never" not in text_of(page)
    # nobody looked
    page.missing.append("runs-watch")
    page.make()
    assert last_run(page, "watch") == "Not available" and "Never" not in text_of(page)


def test_the_last_run_of_a_job_that_is_off_is_not_known(page):
    red_off(page)
    page.make()
    assert last_run(page, "cluster") == "Not available"


def test_a_repeat_of_the_lab_test_needs_a_first_one(page):
    orange_waits_three_days_for_the_lab(page)
    page.make()
    text = overview(page)
    assert page.kinds() == ["candidate-no-lab"] and EN["labDo"]["waits"] in text
    assert "repeat" not in text.lower() and "The last run" not in text
    orange_no_other_test_starts_by_itself(page)
    page.make()
    assert page.kinds() == ["candidate-no-lab"] and EN["labDo"]["stuck"] in overview(page)


def test_a_run_that_nobody_scheduled_or_that_was_cancelled_is_no_run(page):
    page.runs["watch"] = [a_run("2026-12-24", event="pull_request"),
                          a_run("2026-12-23", "cancelled"), a_run("2026-12-20")]
    page.make()
    assert page.machine("watch")["last"] == "2026-12-20"
    assert page.machine("watch")["unfinished"] == "2026-12-23"


@pytest.mark.parametrize("conclusion", ["cancelled", "timed_out", "startup_failure",
                                        "action_required", "stale", "something new"])
@pytest.mark.parametrize("key", ["watch", "vm-weekly", "lab"])
def test_a_run_that_ended_without_a_result_is_told(page, key, conclusion):
    event = "workflow_dispatch" if key == "lab" else "schedule"
    page.runs[key].insert(0, a_run("2026-12-24", conclusion, event, 1234))
    page.make()
    item = page.item("no-result")
    assert item["link"] == WEB + "/actions/runs/1234"
    assert page.machine(key)["colour"] == "yellow"
    text = text_of(page)
    assert EN["machines"][key][0] + " of 24 December without a result" in text
    # a newer one has a result: no news
    page.runs[key].insert(0, a_run("2026-12-25", event=event))
    page.make()
    assert page.state["answer"] == "nothing" and page.machine(key)["unfinished"] is None


def test_a_run_that_was_not_needed_is_no_news(page):
    page.runs["watch"].insert(0, a_run("2026-12-24", "skipped"))
    page.make()
    assert page.state["answer"] == "nothing"


def test_a_release_that_is_asked_for_by_hand_is_no_thursday_run(page):
    # most often it is a dry run, and it is about one release
    page.promotes_on_thursday()
    page.runs["promotion"] = [a_run("2026-12-24", event="workflow_dispatch"), a_run("2026-12-17")]
    page.make()
    assert page.kinds() == ["late"] and page.machine("promotion")["last"] == "2026-12-17"


@pytest.mark.parametrize("key", ["vm-weekly", "promotion"])
@pytest.mark.parametrize("day, late", [("2026-12-18", False), ("2026-12-17", True)])
def test_a_weekly_job_is_late_after_eight_days(page, key, day, late):
    page.promotes_on_thursday()
    page.runs[key] = [a_run(day)]
    page.make()
    assert (page.machine(key)["result"] == "late") is late
    assert page.kinds() == (["late"] if late else [])


DECISIONS = pytest.mark.parametrize("key, name", [
    ("ready-updates", "Decision preparation"), ("update-answers", "Decision processing")])


def decides(page, *days):
    """The two workflows for the updates that need a decision run each morning."""
    page.crons.update({"ready-updates": ["41 4 * * *", "41 7 * * *"], "update-answers": "23 5 * * *"})
    for key in ("ready-updates", "update-answers"):
        page.runs[key] = [a_run(day) for day in days or ("2026-12-25T08:00:00Z",)]


def test_the_jobs_for_the_decisions_are_there_and_green(page):
    decides(page)
    page.make()
    assert page.state["answer"] == "nothing"
    for key in ("ready-updates", "update-answers"):
        machine = page.machine(key)
        assert (machine["result"], machine["colour"], machine["next"]) == ("fine", "green", "2026-12-26")
    # of two times a day the next one counts, in any order
    page.now = "2026-12-26T06:00:00Z"
    page.runs["update-answers"].insert(0, a_run("2026-12-26T05:30:00Z"))
    for _ in range(2):
        page.make()
        assert page.machine("ready-updates")["next"] == "2026-12-26"
        assert page.machine("update-answers")["next"] == "2026-12-27"
        page.crons["ready-updates"].reverse()


@DECISIONS
def test_a_red_job_for_the_decisions_is_told_with_its_ticket(page, key, name):
    decides(page)
    page.runs[key].insert(0, a_run("2026-12-25T08:00:00Z", "failure"))
    page.make()
    assert page.kinds("red") == ["run-failed"] and name + " failed" in text_of(page)
    page.issues = [an_issue(key, "close #7 and delete its branch")]
    page.make()
    [item] = [item for item in page.state["items"] if item["colour"] == "red"]
    assert item["link"].endswith("/issues/289")
    text = text_of(page)
    assert name in text and EN["again"][key] in text
    # the page speaks to nobody
    said = " ".join([*EN["machines"][key], EN["again"][key]])
    assert not re.search(r"\b(you|your|we|our|maintainer)\b", said, re.I)


@DECISIONS
@pytest.mark.parametrize("day, late", [("2026-12-23", False), ("2026-12-22", True)])
def test_a_job_for_the_decisions_is_late_after_three_days(page, key, name, day, late):
    decides(page)
    page.runs[key] = [a_run(day)]
    page.make()
    assert (page.machine(key)["result"] == "late") is late


def test_the_weekly_test_of_an_older_release_says_that(page):
    red_weekly_test_failed(page)        # on 20 December, and v2.8.0 is of the 24th
    page.make()
    assert page.item("weekly-failed")["data"]["before"] is True
    text = text_of(page)
    assert "Weekly test of 20 December failed" in text
    assert "The run tested the release before v2.8.0." in text and "test with v2.8.0" in text
    assert "itself is unchanged" not in text and "probably affected" not in text
    page.runs["vm-weekly"] = [a_run("2026-12-25", "failure")]
    page.make()
    text = text_of(page)
    assert "Weekly test of the current release failed" in text and "probably affected" in text


def test_a_job_that_broke_is_red_in_the_list_too(page):
    red_run_failed(page)
    page.make()
    assert (page.machine("cluster")["result"], page.machine("cluster")["colour"]) == (
        "failed", "red")


def test_a_job_that_broke_left_no_question_only_when_that_is_known(page):
    page.runs["watch"] = [a_run("2026-12-20", "failure")]
    page.make()
    assert page.kinds("red") == ["run-failed"] and EN["noTicket"] in text_of(page)
    page.missing.append("issues")
    page.make()
    assert page.kinds("red") == ["run-failed"] and EN["noTicket"] not in text_of(page)


# --- the build of main ---
def test_a_red_build_of_main_is_told_with_its_job_and_its_run(page):
    red_main_failed(page)
    page.make()
    item, machine = page.item("main-failed"), page.machine("build")
    assert item["link"] == WEB + "/actions/runs/1555"
    assert item["tests"] == [{"name": "tests 1", "from": None, "result": "failed"}]
    assert (machine["result"], machine["colour"], machine["last"]) == ("failed", "red", "2026-12-25")
    text = overview(page)
    assert "Problem: Development build failed" in text
    assert "Build date 25 December" in text and "Failed : Unit tests, part 1" in text
    # what tests the parts together says nothing more, and no name of GitHub's is shown
    assert "test / " not in text and "lint-and-test" not in text
    # the page speaks to nobody, and says no more than what is so
    said = " ".join([*EN["machines"]["build"], text_of(page)])
    assert not re.search(r"\b(you|your|we|our|maintainer)\b", said, re.I)


def test_a_newer_green_build_of_main_takes_it_away(page):
    page.runs["build"] = [a_run("2026-12-25T12:00:00Z", event="push"), a_red_build()]
    page.make()
    assert page.kinds("red") == [] and page.machine("build")["result"] == "fine"
    # and an older one does not, in any order of the list
    page.runs["build"] = [a_run("2026-12-25T08:00:00Z", event="push"), a_red_build()]
    for _ in range(2):
        page.make()
        assert page.kinds("red") == ["main-failed"]
        page.runs["build"].reverse()


@pytest.mark.parametrize("before, kinds", [("success", []), ("failure", ["main-failed"])])
@pytest.mark.parametrize("newer", [None, "cancelled", "skipped"])
def test_a_build_of_main_that_runs_or_was_cancelled_changes_nothing(page, before, kinds, newer):
    # each push cancels the build of the one before, so that is no notice either
    build = a_run("2026-12-25T08:00:00Z", event="push") if before == "success" else a_red_build()
    page.runs["build"] = [a_run("2026-12-25T12:00:00Z", newer, "push"), build]
    page.make()
    assert page.kinds("red") == kinds and page.kinds("yellow") == []
    assert page.machine("build")["running"] is (newer is None)
    assert page.machine("build")["unfinished"] is None


@pytest.mark.parametrize("event, kinds", [
    ("push", ["main-failed"]), ("schedule", ["main-failed"]), ("workflow_dispatch", ["main-failed"]),
    # a fork's branch can be named main, and its copy of the workflow can have another trigger
    ("pull_request", []), ("pull_request_target", [])])
def test_only_a_build_of_our_main_counts(page, event, kinds):
    page.runs["build"].insert(0, a_red_build("2026-12-25T12:00:00Z", event=event))
    page.make()
    assert page.kinds("red") == kinds


def test_a_push_starts_no_other_job_of_the_page(page):
    page.runs["watch"].insert(0, a_run("2026-12-25", "failure", "push"))
    page.make()
    assert page.kinds("red") == []


def test_a_build_of_main_that_ran_out_of_time_has_no_result(page):
    page.runs["build"].insert(0, a_run("2026-12-25T12:00:00Z", "timed_out", "push"))
    page.make()
    assert page.kinds("yellow") == ["no-result"] and page.kinds("red") == []


@pytest.mark.parametrize("day, late", [("2026-12-23", False), ("2026-12-22", True)])
@pytest.mark.parametrize("build", [a_run, a_red_build])
def test_the_build_of_main_is_late_after_three_days(page, build, day, late):
    page.runs["build"] = [build(day)]
    page.make()
    assert (page.machine("build")["result"] == "late") is late
    assert page.kinds("red") == (["late"] if late else ["main-failed"] if build is a_red_build else [])
    if late:
        text = overview(page)
        assert "Problem: Development build overdue" in text and "Last result 22 December" in text
        assert "No build has passed or failed for several days." in text


@pytest.mark.parametrize("jobs, said", [
    (["build-image (arm64)", "test / lint-and-test"], "Failed : System image for arm64, Unit tests"),
    (["test / lint-and-test"], "Failed : Unit tests"), (["new (<b>)"], "Failed : new (<b>)"),
    (["a" * 99], "Failed : %s…" % ("a" * 79)),
    (["test / lint", "test / tests 3", "test / lint-and-test"],
     "Failed : Linters, and the unit tests of the installer, Unit tests, part 3")])
def test_each_job_that_failed_is_named(page, jobs, said):
    page.runs["build"] = [a_red_build("2026-12-25", *jobs)]
    page.make()
    assert "Validation %s " % said in overview(page)
    assert "<b>)" not in page.html


@pytest.mark.parametrize("jobs", [None, [], 5, [None], {}])
def test_a_red_build_of_main_is_told_also_when_nobody_knows_the_job(page, jobs):
    page.runs["build"] = [dict(a_red_build(), jobs=jobs)]
    page.make()
    assert page.kinds("red") == ["main-failed"] and (
        "Build date 25 December Validation Not available" in overview(page))


def test_every_job_of_a_build_of_main_has_a_name():
    with open(os.path.join(REPO, ".github/workflows/build.yaml"), encoding="utf-8") as fh:
        build = yaml.safe_load(fh)["jobs"]
    names = ["version", "release-pins", "push-manifest"] + [
        "build-image (%s)" % arch for arch in build["build-image"]["strategy"]["matrix"]["arch"]]
    assert set(names) <= set(EN["tests"])
    of_main = {name.split(" ")[0] for name in names}
    assert not any("name" in build[job] for job in of_main)
    # the parts of "test" are in test_each_check_that_github_has_gets_a_name. The others are for a
    # tag, or for a build with the installation images, which a person starts
    assert set(build) - of_main - {"test"} == {
        "build-iso", "vm-test", "vm-summary", "release", "cluster-patch", "vm-sync", "release-cluster-patch", "published",
        "published-kind-e2e", "published-vm-sync", "published-vm-test", "check-results"}


def test_the_page_is_made_after_each_build(page):
    with open(os.path.join(REPO, ".github/workflows/status-page.yaml"), encoding="utf-8") as fh:
        names = yaml.safe_load(fh)[True]["workflow_run"]["workflows"]
    with open(os.path.join(REPO, ".github/workflows/build.yaml"), encoding="utf-8") as fh:
        build = yaml.safe_load(fh)
    assert build["name"] in names and "main" in build[True]["push"]["branches"]


def test_a_run_of_now_is_told(page):
    page.runs["watch"].insert(0, a_run("2026-12-25T16:58:00Z", None, "workflow_dispatch"))
    page.make()
    assert page.machine("watch")["running"] is True
    assert page.machine("watch")["last"] == "2026-12-20"
    assert "Passed %s" % EN["runningNow"] in text_of(page)


def test_a_red_machine_with_its_issue_asks_and_is_not_broken(page):
    page.runs["watch"] = [a_run("2026-12-20", "failure")]
    page.upstream("topolvm", "17.4.0", "2026-12-02", "0.43.0")
    page.issues = [an_issue("watch", "topolvm 17.3.1 → 17.4.0" + DECIDE)]
    page.make()
    assert page.machine("watch")["result"] == "asked"
    assert page.machine("watch")["colour"] == "orange"
    assert page.kinds() == ["decision"]
    assert page.item("decision")["link"] == WEB + "/issues/289"


# --- the lab --------------------------------------------------------------------------------
def test_a_test_that_was_broken_on_purpose_and_went_red_is_no_news(page):
    page.runs["lab"].insert(0, a_lab_run("2026-12-25", "failure", "v2.8.0", fault="wrong-sha256"))
    page.make()
    assert page.state["answer"] == "nothing" and page.state["items"] == []
    lab = page.machine("lab")
    assert (lab["last"], lab["result"], lab["colour"]) == ("2026-12-25", "on-purpose", "green")
    assert "%s %s" % EN["results"]["on-purpose"] in text_of(page)
    # and it hides no other
    page.runs["lab"].insert(1, a_lab_run("2026-12-24T20:00:00Z", "failure", "v2.8.0"))
    page.make()
    assert page.kinds() == ["lab-release"] and page.machine("lab")["colour"] == "red"


def test_a_failed_test_in_the_lab_counts_until_the_same_test_is_good(page):
    page.runs["lab"] = [a_lab_run("2026-12-25T09:00:00Z", "success", "v2.8.0", "install"),
                        a_lab_run("2026-12-25T08:00:00Z", "failure", "v2.8.0", "hop")]
    page.make()
    item = page.item("lab-release")
    assert item["data"]["version"] == "v2.8.0" and item["data"]["last"] == "2026-12-25"
    page.runs["lab"].insert(0, a_lab_run("2026-12-25T10:00:00Z", "success", "v2.8.0", "hop"))
    page.make()
    assert page.state["answer"] == "nothing"


def test_the_newest_release_is_the_one_of_that_day(page):
    page.runs["lab"] = [a_lab_run("2026-12-25", "failure", "latest", "install")]
    page.make()
    assert page.item("lab-release")["data"]["version"] == "v2.8.0"
    page.runs["lab"] = [a_lab_run("2026-12-23", "failure", "latest", "install")]
    page.make()
    assert page.kinds() == ["lab-failed"]       # which one that was is not known here


@pytest.mark.parametrize("change", [
    dict(version="v2.9.0-rc.1"), dict(graph=True), dict(version="v2.8.0", graph=True)])
def test_a_failed_test_of_something_that_is_no_release_is_worth_a_look(page, change):
    page.runs["lab"].insert(0, a_lab_run("2026-12-25", "failure", **change))
    page.make()
    assert page.kinds() == ["lab-failed"] and page.machine("lab")["colour"] == "yellow"


@pytest.mark.parametrize("test", [None, 5, {}, {"version": "v2.8.0"}, {
    "scenario": "hop", "version": None, "fault": None, "graph": False}, {
    "scenario": "hop", "version": "v2.8.0", "fault": None, "graph": False, "cni": "<b>"}, {
    "scenario": "hop", "version": "<b>", "fault": 5, "graph": "x"}])
def test_a_lab_run_whose_name_says_nothing_is_not_on_purpose(page, test):
    page.runs["lab"].insert(0, dict(a_lab_run("2026-12-25", "failure"), test=test))
    page.make()
    assert page.kinds() == ["lab-failed"]


def test_the_name_of_a_lab_run_says_what_it_tests():
    """The run-name of lab.yaml, as status-facts.sh reads it."""
    name = yaml.safe_load(WORKFLOWS["lab.yaml"])["run-name"]
    pieces = {     # each expression of it, and what GitHub makes of it
        "inputs.scenario": lambda given: given["scenario"],
        "inputs.version || 'the newest release'":
            lambda given: given["version"] or "the newest release",
        "inputs.size == 'lab-3control' && inputs.scenario != 'smoke' && ', on three control planes' || ''":
            lambda given: ", on three control planes"
            if (given["size"], given["scenario"] != "smoke") == ("lab-3control", True) else "",
        "inputs.cni == 'cilium' && ', with Cilium' || ''":
            lambda given: ", with Cilium" if given["cni"] == "cilium" else "",
        "inputs.graph && ', with another graph' || ''":
            lambda given: ", with another graph" if given["graph"] else "",
        "inputs.fault != 'none' && format(', broken on purpose: {0}', inputs.fault) || ''":
            lambda given: ", broken on purpose: " + given["fault"]
            if given["fault"] != "none" else ""}
    found = re.search(r"^lab_test='(.*?)'$", facts_script(), re.M | re.S).group(1)

    def read(**given):
        given = {"scenario": "sync", "version": "", "graph": "", "fault": "none", "cni": "calico", "size": "lab-3node", **given}
        title = re.sub(r"\$\{\{ (.*?) \}\}", lambda each: pieces[each.group(1)](given), name)
        proc = subprocess.run(["jq", "-cn", "--arg", "title", title, "$title | " + found],
                              capture_output=True, text=True, check=True)
        return json.loads(proc.stdout)

    assert read(version="v2.8.1") == {
        "scenario": "sync", "version": "v2.8.1", "graph": False, "fault": None, "cni": "calico"}
    # a test with Cilium is another one
    assert read(version="v2.8.1", cni="cilium") == dict(read(version="v2.8.1"), cni="cilium")
    assert read(version="v2.8.1", cni="cilium", graph="https://x/y", fault="hold") == {
        "scenario": "sync", "version": "v2.8.1", "graph": True, "fault": "hold", "cni": "cilium"}
    # and one with three control planes. For every other one the page reads what it always read
    assert read(version="v2.8.1", size="lab-3control") == dict(read(version="v2.8.1"), controls=True)
    assert read(version="v2.8.1", size="lab-3control", cni="cilium", graph="https://x/y", fault="hold") == {
        "scenario": "sync", "version": "v2.8.1", "graph": True, "fault": "hold", "cni": "cilium", "controls": True}
    assert read(scenario="smoke", size="lab-3control") == read(scenario="smoke")
    assert read(scenario="smoke") == {
        "scenario": "smoke", "version": "latest", "graph": False, "fault": None, "cni": "calico"}
    assert read(version="v2.9.0-rc.1", graph="https://x/y", fault="wrong-sha256") == {
        "scenario": "sync", "version": "v2.9.0-rc.1", "graph": True, "fault": "wrong-sha256", "cni": "calico"}
    inputs = yaml.safe_load(WORKFLOWS["lab.yaml"])[True]["workflow_dispatch"]["inputs"]
    for scenario in inputs["scenario"]["options"]:
        for fault in inputs["fault"]["options"]:
            assert read(scenario=scenario, version="v2.8.1", fault=fault) == {
                "scenario": scenario, "version": "v2.8.1", "graph": False,
                "fault": None if fault == "none" else fault, "cni": "calico"}
    # somebody's words are no version
    assert read(version="v2.8.1, or pve1.lan") is None


# --- the issues of the tracks ----------------------------------------------------------------
def the_watch_says(tmp_path):
    """Real red reasons of the watch's checks, as [(the check, kind, reasons)]."""
    facts = tmp_path / "watch"
    facts.mkdir()
    dates = {"result": {"releases": [{"name": name, "eolFrom": "2026-12-31"}
                                     for name in ("1.36", "45")]}}
    graph = {"releases": [{"version": "v2.8.0"}], "clusterPatches": [
        {"version": "v2.8.1", "imageRelease": "v2.8.0", "manifestSha256": "0" * 64,
         "manifest": WEB + "/releases/download/v2.8.1/k4all-release.yaml", "notes": "x"}]}
    for name, doc in {"eol-kubernetes": dates, "eol-fedora": dates,
                      "manifests": {"release": "v2.8.1", "graph": graph, "assets": {
                          graph["clusterPatches"][0]["manifest"]: None}}}.items():
        (facts / (name + ".json")).write_text(json.dumps(doc))
    # the runs of each track that a check may look at: none since June
    for track in ("watch", "cluster", "node", "promotion"):
        (facts / ("last-runs-%s.json" % track)).write_text(
            json.dumps({"since": "2026-06-01T00:00:00Z", "runs": []}))
    given = Facts(str(facts), datetime.date(2026, 12, 25), REPO)
    checks = dict(modules_of(watch_checks))
    update = {"name": "topolvm", "from": "17.3.1", "to": "17.4.0", "why": ["component minor"],
              "line": "chart 17", "since": "2026-12-02T00:00:00Z", "notes": None}
    said = [("bump", "decision", [checks["bump"]._undecided(update, None)]),
            ("eol", "end-of-life", checks["eol"].check(given)[0]),
            ("manifests", "published-files", checks["manifests"].check(given)[0])]
    return said + [(name, "late", check.check(given)[0]) for name, check in checks.items()
                   if name.startswith("last_runs")]


def test_what_the_watch_really_writes_is_understood(tmp_path):
    said = the_watch_says(tmp_path)
    assert "last_runs" in [name for name, _, _ in said]
    for name, kind, reasons in said:
        assert reasons, name
        assert {status.reason_kind(reason)[0] for reason in reasons} == {kind}, reasons


def test_what_each_check_of_the_watch_says_without_its_facts_is_understood(tmp_path):
    # the watch has the list, so a new check is in it: nothing here has to know it
    checks = [module for _, module in modules_of(watch_checks)]
    sections = watch.run_checks(checks, Facts(str(tmp_path), datetime.date(2026, 12, 25), REPO))
    reasons = [reason for _, red, _ in sections for reason in red]
    assert reasons
    assert {status.reason_kind(reason)[0] for reason in reasons} == {"unchecked"}, reasons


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
    ("waits-for-lab", "v2.8.1 is waiting for a lab: it has no result of the check lab (the release "
                      "on several nodes, in a lab)"),
    ("waits-for-lab", "v2.8.1 is waiting for a lab since 2026-12-25: no lab run of it began yet"),
    ("for-a-person", MOVES_CILIUM["lab"]["why"]),
    ("for-a-person", "v2.8.1 has an operator that may change something about Cilium (k4all-operator "
                     "v0.8.0 -> v0.8.1: GitHub's comparison of the two cannot be used), and no "
                     "automatic test runs Cilium: test it on a cluster with Cilium, then promote it "
                     "by hand: " + BY_COMMAND),
    ("look", LOOK),
    ("look", LOOK_AT),
    ("look", AFTER_ONE),
    ("look", "v2.8.1 may come from a branch, and a person looks at it before it is Latest: nobody could read"),
    ("asked", "v2.8.1 has no result of the check kind-e2e (the operator's end-to-end test)"),
    ("required-check", "the required check kind-e2e is red (failure)"),
    ("required-check", "the required check kind-e2e did not end in time"),
    ("release-hangs", "the release v2.8.1 was tagged more than 8 days ago, and Latest is still "
                      "v2.8.0: promote it or block it in `x`"),
    ("late", "The promotion did not run for 8 days or more: it never ran"),
    ("changed-files", "the Latest release v2.8.0 does not have the assets that were tested before "
                      "its promotion (promotion-x.json): a. Nodes read it now."),
    ("other-graph", "nodes do not download the upgrade graph of the Latest release v2.8.0: x"),
    ("other-graph", "the Latest release v2.8.0 has no upgrade-graph.json: x"),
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


@pytest.mark.parametrize("module, words", [
    # of the promotion (k4all#254), and of the test in the lab that starts by itself (k4all#259)
    ("commands/promoted.py", ("the upgrade graph that nodes download is not the one",
                              "the upgrade graph that nodes download could not be read",
                              "nodes still get the upgrade graph of ")),
    ("promotion.py", ("the Latest release %s does not have the assets that were tested before ",
                      "nodes do not download the upgrade graph of the Latest release ",
                      "the Latest release %s has no %s: ",
                      "could not check: ", ("is waiting for a lab: it has", "lab_gate"))),
    ("lab_gate.py", ('"state": ', '"needsPerson": ', '"run": '))])
def test_the_words_of_what_comes_later_are_known(module, words):
    path = os.path.join(UPGRADE, "release_planner", module)
    if not os.path.exists(path):
        return      # its ticket is not merged yet
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    for each in words:
        each = (each,) if isinstance(each, str) else each
        assert any(word in text for word in each), (
            "%s does not write %r any more: the status page looks for it (REASONS and LAB_STATES "
            "in release_planner/status.py)" % (module, each))


def test_a_request_that_waits_is_where_the_page_leads_to(page):
    orange_a_request_waits(page)
    page.make()
    item = page.item("candidate-big")
    assert item["link"] == WEB + "/actions/runs/901" and page.state["answer"] == "needs-you"
    text = overview(page)
    assert "Approval request open since 24 December" in text
    assert "Approval or rejection of the request on GitHub." in text


def test_a_release_of_a_newer_stream_waits_for_its_approval_whatever_its_entry_says(page):
    a_minor(page, "due")
    page.tags[-1] = page.candidate["version"] = page.promotion["version"] = "v2.9.1"
    page.graph["releases"][-1] = {"version": "v2.9.1", "kind": "patch"}
    page.make()
    assert page.kinds() == ["candidate-big"]


def test_without_a_request_it_leads_to_the_workflow_that_makes_one(page):
    a_minor(page, "due")
    page.make()
    assert page.item("candidate-big")["link"] == WEB + "/actions/workflows/approval.yaml"
    assert "open since" not in overview(page)


@pytest.mark.parametrize("change, reason, run, colour, kind, title, link", [
    # a rejection is no fault of the run
    (orange_the_maintainer_said_no, REJECTED, "success", "green", "candidate-rejected",
     "v2.9.0 rejected", "/actions/workflows/approval.yaml"),
    (orange_nobody_can_say_yes, NO_REVIEWER, "failure", "orange", "candidate-no-review",
     "v2.9.0: approval not possible", "/blob/main/docs/releasing.md#approving-a-minor")])
def test_the_issue_of_a_minor_without_a_yes_is_no_second_thing(page, change, reason, run, colour, kind,
                                                               title, link):
    change(page)
    page.issues = [an_issue("promotion", reason)]
    page.runs["promotion"] = [a_run("2026-12-24", run)]
    page.make()
    assert page.kinds() == [kind] and page.item(kind)["link"] == WEB + link
    assert ("v2.8.0 remains the current release" in overview(page)) is (kind == "candidate-rejected")
    assert title in overview(page) and page.machine("promotion")["colour"] == colour
    # somebody was asked again since
    a_minor(page, "waiting", run=WEB + "/actions/runs/902", since="2026-12-25")
    page.make()
    assert page.kinds() == ["candidate-big"]


def test_an_urgent_patch_that_a_person_looks_at_is_no_fault(page):
    orange_a_person_looks_at_an_urgent_patch(page)
    page.issues = [an_issue("promotion", LOOK, LOOK_AT)]
    page.runs["promotion"] = [a_run("2026-12-24", "success")]
    page.make()
    assert page.kinds() == ["candidate-look"] and page.machine("promotion")["colour"] == "green"
    assert "v2.8.1 awaits a manual check" in overview(page)
    assert "cilium" not in overview(page)       # what to look at is in the issue
    # a check that turned red since comes first
    page.promotion.update(action="stay", red=["the check vm-test is not green: failed"], look=None)
    page.make()
    assert "candidate-look" not in page.kinds() and page.kinds("red") != []


def the_first_after_one_that_was_withdrawn(page, *before, command=BY_COMMAND):
    orange_a_person_looks_at_an_urgent_patch(page)
    page.promotion["look"] = {"command": command, "takenBack": list(before) or ["v2.8.0"]}
    page.make()


def test_the_first_release_after_one_that_was_withdrawn_has_its_command_on_the_page(page):
    page.issues = [an_issue("promotion", AFTER_ONE)]
    page.runs["promotion"] = [a_run("2026-12-24", "success")]
    the_first_after_one_that_was_withdrawn(page)
    assert page.kinds() == ["candidate-look"] and page.machine("promotion")["colour"] == "green"
    text = overview(page)
    assert "v2.8.1 awaits a manual check" in text
    assert "The first release since the withdrawal of v2.8.0. No automatic test confirms that the cause is gone." in text
    assert "Manual check that v2.8.1 has the correction. Then approval with the command:" in text
    assert "<code>%s</code>" % BY_COMMAND in page.html and "release line before" not in text
    assert not page.state["candidate"]["byItself"]
    the_first_after_one_that_was_withdrawn(page, "v2.7.9", "v2.8.0")
    assert "since the withdrawal of v2.7.9 and v2.8.0." in overview(page)


@pytest.mark.parametrize("command", [None, "x", BY_COMMAND + "; rm -rf /", BY_COMMAND.replace("v2.8.1", "v2.8.2")])
def test_no_other_command_is_shown_for_it(page, command):
    the_first_after_one_that_was_withdrawn(page, command=command)
    assert "gh workflow" not in page.html and "<code>" not in page.html
    assert "Then approval in the promotion workflow, with version v2.8.1 and without dry run." in overview(page)


def test_a_rejection_waits_for_a_person_and_a_red_check_is_a_fault(page):
    orange_the_maintainer_said_no(page)
    page.issues = [an_issue("promotion", REJECTED)]
    page.runs["promotion"] = [a_run("2026-12-24", "success")]
    page.make()
    assert page.item("candidate-rejected")["colour"] == "orange" and page.kinds("red") == []
    assert "Rejected 24 December" in overview(page)
    assert "no component release and no system image becomes the current release" in overview(page)
    # also when the lab's result is not there any more
    page.promotion["lab"] = {"state": "waiting", "needsPerson": False, "run": None, "why": "x"}
    page.make()
    assert page.kinds() == ["candidate-rejected"]
    # a check that turned red since
    page.promotion.update(action="stay", red=["the check vm-test is not green: failed"], lab=None)
    page.issues = [an_issue("promotion", *page.promotion["red"], REJECTED)]
    page.runs["promotion"] = [a_run("2026-12-24", "failure")]
    page.make()
    assert page.kinds() == ["stopped"] and page.item("stopped")["colour"] == "red"
    assert page.machine("promotion")["colour"] == "red"


def test_the_states_of_the_lab_are_the_ones_of_the_promotion():
    if not os.path.exists(os.path.join(UPGRADE, "release_planner", "lab_gate.py")):
        return      # k4all#259 is not merged yet
    gate = importlib.import_module("release_planner.lab_gate")
    assert {gate.WAITING, gate.RUNNING, gate.RED, gate.GREEN, gate.NOT_NEEDED} == \
        set(status.LAB_STATES)
    # and what the promotion says of each of its tests is known here
    began = datetime.datetime(2026, 12, 25, tzinfo=datetime.timezone.utc)
    old, new = ({"html_url": "%s/actions/runs/%d" % (WEB, number), "began": began + datetime.timedelta(hours=number)}
                for number in (1, 2))
    for cni in gate.WITH:
        for word, again in ((None, None), (gate.FAILED, None), (gate.PASSED, new)):
            found = gate.Look(word, old, None, word or gate.ERROR, None, again, None, 1)
            why = gate._say(found, "cluster", "v2.8.1", cni, "2026-12-25", True).why
            assert status.reason_kind(why)[0] == "waits-for-lab", why
            assert bool(status.AGAIN.match(why)) is bool(again), why


NEW_OPERATOR = ("v2.8.1 has an operator that changes something about Cilium (k4all-operator v0.8.0 -> "
                "v0.8.1: internal/cilium.go), and no automatic test runs Cilium: test it on a "
                "cluster with Cilium, then promote it by hand: " + BY_COMMAND)
NEW_IMAGE = NEW_OPERATOR.replace("an operator", "an image").replace("k4all-operator v0.8.0 -> v0.8.1: internal/", (
    "k4all v2.8.0 -> v2.8.1: bootc/overlay/"))


@pytest.mark.parametrize("untested, why", [
    (["cilium"], MOVES_CILIUM["lab"]["why"]), (["k4all-operator"], NEW_OPERATOR), (["image"], NEW_IMAGE),
    (["cilium", "k4all-operator"], NEW_OPERATOR.replace("v2.8.1 has", "v2.8.1 moves Cilium and has"))])
def test_the_ticket_of_a_release_that_waits_for_a_person_is_the_same_thing(page, untested, why):
    # the run of the promotion is green, and it opens its issue all the same (k4all#259)
    green_waits_less_than_a_day_for_the_lab(page)
    page.promotion = dict(MOVES_CILIUM, lab=dict(MOVES_CILIUM["lab"], untested=untested, why=why))
    page.issues = [an_issue("promotion", why)]
    page.make()
    assert page.kinds() == ["candidate-person"]
    text = overview(page)
    assert "It may change something in Cilium, which the automatic tests do not cover." in text
    assert "<code>%s</code>" % BY_COMMAND in page.html and "operator" not in text
    # nobody can read the decision now: the ticket still asks
    page.promotion = None
    page.make()
    assert page.state["answer"] == "needs-you"
    # and users have it now
    for release in page.releases:
        release.update(isLatest=release["tagName"] == "v2.8.1", isPrerelease=False)
    page.make()
    assert "answered" in page.kinds() and "asked" not in page.kinds()


@pytest.mark.parametrize("reason, kind, colour, said", [
    ("runc 1 (v2.8.0) is affected by CVE-1 (high): x. Ship the fix, or, if it does not matter",
     "security", "red", "1 security advisory affects the current release"),
    ("Fedora 45 reaches end of life on 2027-01-20, within 4 months or past: plan the next minor",
     "end-of-life", "orange", "Fedora 45: end of support on 20 January 2027"),
    ("Fedora 45 reaches end of life on 2026-12-24, within 4 months or past: plan the next minor",
     "end-of-life-over", "red", "Fedora 45 without support since 24 December"),
    ("could not check the holds: x", "unchecked", "red", "Weekly check incomplete: 1 check without a result"),
    ("v2.8.1, in the graph of v2.8.1: its manifest is missing: x", "published-files", "red",
     "Published file missing or incorrect"),
    ("a new kind of trouble <script>", "asked", "red", "Weekly check opened a ticket"),
])
def test_an_issue_of_the_watch_becomes_a_thing_with_a_next_step(page, reason, kind, colour, said):
    page.runs["watch"] = [a_run("2026-12-20", "failure")]
    page.issues = [an_issue("watch", reason)]
    page.make()
    item = page.item(kind)
    assert (item["colour"], item["link"]) == (colour, WEB + "/issues/289")
    text = text_of(page)
    assert said in text and "Next step" in text
    assert "trouble" not in text        # never the planner's own words
    # what one repairs is only seen by the next run, unless the page looks itself
    assert ("A new run of the weekly check then closes the ticket." in text) is (
        kind not in ("end-of-life", "end-of-life-over"))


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


def test_what_a_person_did_about_a_question_is_seen_at_once(page):
    """The issue is as old as the last run, so the page looks at the thing itself."""
    page.runs["cluster"] = [a_run("2026-12-21", "failure")]
    page.issues = [an_issue("cluster", "#401 has work that is not the bot's (abc1234), so it was "
                                       "not updated: merge it, or close it")]
    page.a_pull()
    page.make()
    assert "own-work" in page.kinds("red") and page.machine("cluster")["colour"] == "red"
    page.pulls = []         # closed
    page.make()
    assert page.kinds() == ["answered"] and page.machine("cluster")["result"] == "answered"
    page.missing.append("pulls")
    page.make()
    assert "own-work" in page.kinds("red")      # not known, so still a question


def test_an_update_that_did_not_fit_is_gone_when_its_version_moved(page):
    page.runs["cluster"] = [a_run("2026-12-21", "failure")]
    page.issues = [an_issue("cluster", "cert-manager v1.21.3 → v1.21.4 is left to a human, it does "
                                       "not pass the chart pin check: x")]
    green_in_line(page)
    page.make()
    # and it is not said to come by itself at the same time
    assert page.kinds() == ["refused"] and "cert-manager" in text_of(page)
    page.merge("2026-12-24", cert_manager="v1.21.4")
    page.make()
    assert page.kinds() == ["answered", "merged"]


def test_only_the_bots_issue_counts_and_every_one_of_them(page):
    page.runs["watch"] = [a_run("2026-12-20", "failure")]
    problem = "runc 1 (v2.8.0) is affected by CVE-1 (high): x. Ship the fix, or, if it does not matter"
    done = "topolvm 1 → 2" + DECIDE
    # anybody can write the hidden line of a track into an issue
    page.issues = [an_issue("watch", done, number=400, bot=False), an_issue("watch", problem)]
    page.make()
    assert page.kinds() == ["security"] and page.state["otherIssues"] == 1
    page.issues[0]["bot"] = True
    page.make()
    assert page.kinds("red") == ["security"] and page.machine("watch")["result"] == "asked"
    page.issues = [an_issue("watch", problem, bot=False)]
    page.make()
    assert page.kinds() == ["run-failed"]


def test_the_question_of_the_thursday_release_is_told_once(page):
    orange_the_promotion_waits_for_the_lab(page)
    page.runs["promotion"] = [a_run("2026-12-24", "failure")]
    page.issues = [an_issue("promotion", *page.promotion["red"])]
    page.make()
    assert page.kinds() == ["candidate-lab"]
    assert (page.machine("promotion")["result"], page.machine("promotion")["colour"]) == (
        "asked", "orange")
    page.thursday_will("stay", "the check code is not green: failed (x)")
    page.issues = []
    page.make()
    # no ticket, and perhaps no run yet: the link says no more than that
    assert page.item("stopped")["link"] == WEB + "/actions/workflows/promotion.yaml"
    assert "Promotion runs : v2.8.1" in overview(page)
    page.issues = [an_issue("promotion", *page.promotion["red"])]
    page.make()
    assert page.kinds() == ["stopped"]
    assert page.item("stopped")["link"] == WEB + "/issues/289"
    assert "Ticket : v2.8.1" in overview(page)


def test_other_issues_for_a_person_are_only_counted(page):
    page.issues = [{"number": 260, "title": "Go for P2 <b>", "body": "do this", "bot": False}]
    page.make()
    assert page.state["answer"] == "nothing" and page.state["otherIssues"] == 1
    assert "Go for" not in page.html and WEB + "/labels/ready-for-human" in Parsed(page.html).links


# --- the release that is on its way -------------------------------------------------------------
@pytest.mark.parametrize("step, lab, marks", [
    ("building", True, ["now", "next", "next", "next", "next"]),
    ("testing", True, ["done", "now", "next", "next", "next"]),
    ("lab", True, ["done", "done", "now", "next", "next"]),
    ("waiting", True, ["done", "done", "done", "now", "next"]),
    ("waiting", False, ["done", "done", "not-needed", "now", "next"]),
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
    for text in EN["stopped"].get(stopped, EN["stopped"]["unknown"]):
        assert text.format(version="v2.8.1") in overview(page)


@pytest.mark.parametrize("fact", [False, True])
def test_a_release_that_no_lab_tested_is_never_promised(page, fact):
    """Whatever else is green: a result of the lab that is not known is no yes."""
    page.promotes_on_thursday()
    page.a_published_patch()
    if fact:
        page.candidate = {"version": "v2.8.1", "step": "waiting", "lab": None, "stopped": None}
    page.make()
    item = page.item("candidate-lab")
    assert item["colour"] == "orange" and page.state["answer"] == "needs-you"
    assert [each["mark"] for each in page.state["candidate"]["steps"]] == [
        "done", "done", "not-known", "next", "next"]
    assert {"name": "lab", "from": None, "result": "not-known"} in item["tests"]
    text = overview(page)
    assert "v2.8.1: lab result not available" in text and "Lab test Not available" in text
    assert PROMISE not in text and "all tests passed" not in text.lower()
    # first whether there is a result, then the steps
    assert "A passed lab run of the published files is sufficient." in text
    assert "Lab runs" in text
    assert item["link"] == WEB + "/actions/workflows/lab.yaml"
    assert is_a_heading(item["data"]["steps"]) and item["data"]["steps"] in Parsed(page.html).links


@pytest.mark.parametrize("run, known", [
    (a_lab_run("2026-12-25T10:00:00Z"), True),
    (a_lab_run("2026-12-25T10:00:00Z", fault="hold"), False),       # it cannot pass
    (a_lab_run("2026-12-25T10:00:00Z", cni="cilium"), False),       # each release needs the one with Calico
    (a_lab_run("2026-12-25T10:00:00Z", graph=True), False),     # not the published files
    (a_lab_run("2026-12-25T10:00:00Z", scenario="smoke"), False),       # one computer
    (a_lab_run("2026-12-25T10:00:00Z", scenario="install"), False),     # not the update of a cluster
    (a_lab_run("2026-12-25T10:00:00Z", version="v2.8.0"), False),
    (a_lab_run("2026-12-25T10:00:00Z", version="latest"), False),
    (a_lab_run("2026-12-25T05:59:00Z"), False),     # before it was published, at 06:00
    (a_run("2026-12-25T10:00:00Z", event="workflow_dispatch"), False)])
def test_what_counts_as_the_test_in_the_lab(page, run, known):
    page.a_published_patch()
    page.runs["lab"].insert(0, run)
    page.make()
    assert page.kinds() == (["candidate-ready"] if known else ["candidate-lab"])


@pytest.mark.parametrize("status, day, running", [
    ("in_progress", "2026-12-25T15:00:00Z", True), ("in_progress", "2026-12-25T06:59:00Z", False),
    ("queued", "2026-12-25T15:00:00Z", False)])     # no lab took it yet
def test_the_lab_tests_it_now(page, status, day, running):
    page.a_published_patch()
    page.runs["lab"].insert(0, dict(a_lab_run(day, None), status=status))
    page.make()
    assert page.kinds() == (["candidate-runs"] if running else ["candidate-lab"])
    if running:
        assert [each["mark"] for each in page.state["candidate"]["steps"]] == [
            "done", "done", "now", "next", "next"]


def test_a_test_in_the_lab_that_failed_stops_the_release(page):
    red_the_lab_failed(page)
    page.promotes_on_thursday()
    page.thursday_will("promote")       # the worse one counts
    page.make()
    item = page.item("stopped")
    assert (item["data"]["why"], item["link"]) == ("lab", WEB + "/actions/runs/1777")
    assert page.kinds() == ["stopped"] and page.machine("lab")["colour"] == "red"
    page.runs["lab"].insert(0, a_lab_run("2026-12-25T11:00:00Z"))
    page.make()
    assert page.state["answer"] == "nothing"


NO_LAB = "v2.8.1 is waiting for a lab: it has no result of the check lab (x)"


@pytest.mark.parametrize("red, kind", [
    ([NO_LAB], "candidate-lab"),
    # the lab is not all that is missing: a test in the lab would not be enough
    ([NO_LAB, "the check kind-e2e is not green: failed (x)"], "stopped"),
    (["v2.8.1 has no result of the check vm-sync (x)", NO_LAB], "stopped"),
    # not read is no refusal, and it hides none; the page itself sees no test in the lab
    (["could not check: HTTP 500"], "candidate-lab"),
    ([NO_LAB, "could not check: HTTP 500"], "candidate-lab"),
    (["could not check: HTTP 500", "the check code is not green: failed (x)"], "stopped"),
    ([], "stopped")])
def test_a_release_waits_for_the_lab_only_when_nothing_else_is_wrong(page, red, kind):
    page.promotes_on_thursday()
    page.a_published_patch()
    page.thursday_will("stay", *red)
    page.make()
    assert page.kinds() == [kind]


@pytest.mark.parametrize("red, kind", [
    (["could not check: HTTP 500"], "candidate-not-known"),
    ([NO_LAB, "could not check: HTTP 500"], "candidate-not-known"),
    # it did not see the result of a test that a person started
    ([NO_LAB], "candidate-ready")])
def test_the_lab_passed_and_the_thursday_release_does_not_say_yes(page, red, kind):
    page.promotes_on_thursday()
    page.a_published_patch()
    page.runs["lab"].insert(0, a_lab_run("2026-12-25T10:00:00Z"))
    page.thursday_will("stay", *red)
    page.make()
    assert page.kinds() == [kind]


CHANGED = ("the Latest release v2.8.0 does not have the assets that were tested before its "
           "promotion (promotion-20261224T073700Z.json): k4all-release.yaml. Nodes read it now. Take "
           "the promotion back or, if the change is right, leave a new record")


def test_a_changed_file_of_the_release_that_users_have_is_red_at_once(page):
    page.promotes_on_thursday()
    page.thursday_will("stay", CHANGED, version=None)
    page.make()
    assert page.kinds("red") == page.kinds() == ["changed-files"]
    assert "Files of the current release differ from the tested files" in text_of(page)
    # the ticket says the same: told once, with the link to it
    page.issues = [an_issue("promotion", CHANGED)]
    page.runs["promotion"] = [a_run("2026-12-24", "failure")]
    page.make()
    assert page.kinds() == ["changed-files"]
    assert page.item("changed-files")["link"] == WEB + "/issues/289"
    # repaired since then
    page.thursday_will("nothing", version=None)
    page.make()
    assert page.kinds() == ["answered"]
    # only the ticket knows it
    page.promotion = None
    page.make()
    assert page.kinds() == ["changed-files", "not-known"]


OTHER_GRAPH = ("nodes do not download the upgrade graph of the Latest release v2.8.0: they get an older "
               "one, or one that nobody tested. Look again: x")
# of the last look of a promotion (promoted.py)
LAST_LOOK = ("the upgrade graph that nodes download is not the one that was tested",
             "the upgrade graph that nodes download could not be read. Look again: x",
             "nodes still get the upgrade graph of v2.7.8: they do not know v2.8.0 yet. Look again: x")


@pytest.mark.parametrize("reason", [
    OTHER_GRAPH, "the Latest release v2.8.0 has no upgrade-graph.json: no node can see an upgrade. x"])
def test_another_graph_than_the_one_of_the_current_release_is_red_at_once(page, reason):
    page.promotes_on_thursday()
    page.thursday_will("stay", reason, version=None)
    page.make()
    assert page.kinds("red") == page.kinds() == ["other-graph"]
    assert "Clusters do not receive the upgrade data of the current release" in text_of(page)
    # the ticket says it with the words of the promotion that ended, or of a later run
    for said in (reason,) + LAST_LOOK:
        page.issues = [an_issue("promotion", said, "to go back: x")]
        page.runs["promotion"] = [a_run("2026-12-24", "failure")]
        page.make()
        assert page.item("other-graph")["link"] == WEB + "/issues/289", said


def test_the_ticket_of_another_graph_is_answered_only_when_somebody_could_look(page):
    page.promotes_on_thursday()
    page.issues = [an_issue("promotion", OTHER_GRAPH)]
    page.runs["promotion"] = [a_run("2026-12-24", "failure")]
    page.thursday_will("nothing", version=None)
    page.make()
    assert page.kinds() == ["answered"]
    page.promotion["unseen"] = ["nobody could see it"]
    page.make()
    assert page.kinds() == ["other-graph"]
    # the look at the files does not need it
    page.issues = [an_issue("promotion", CHANGED)]
    page.make()
    assert page.kinds() == ["answered"]


def test_a_changed_file_does_not_hide_the_next_release(page):
    page.promotes_on_thursday()
    page.a_published_patch()
    page.thursday_will("stay", NO_LAB, CHANGED)
    page.make()
    assert page.kinds() == ["candidate-lab", "changed-files"]


@pytest.mark.parametrize("promotion", [
    None, {"action": "stay", "version": None, "red": ["could not check: HTTP 500"]},
    {"action": "nothing", "version": None}, {"action": "nothing", "version": None, "red": "x"}])
def test_what_the_thursday_release_could_not_check_is_not_known(page, promotion):
    page.promotes_on_thursday()
    page.promotion = promotion
    page.make()
    assert page.kinds() == ["not-known"]
    assert page.item("not-known")["data"]["facts"] == ["promotion"]


def test_a_refusal_without_a_name_is_a_refusal(page):
    # two releases wait, and the promotion takes neither
    page.promotes_on_thursday()
    page.a_published_patch()
    page.thursday_will("stay", "v2.8.1 and v2.8.2 are both candidates", version=None)
    page.make()
    assert page.kinds() == ["stopped"]


@pytest.mark.parametrize("decision, kinds", [
    (dict(action="promote"), ["candidate-runs"]),
    (dict(action="promote", version="v2.8.2"), ["candidate-not-known"]),    # of another one
    # published less than 24 hours before that Thursday: neither a yes nor a no
    (dict(action="nothing"), ["candidate-not-known"]),
    (dict(action="x"), ["candidate-not-known"])])
def test_only_the_decision_of_the_thursday_release_makes_a_promise(page, decision, kinds):
    page.promotes_on_thursday()
    page.a_published_patch()
    page.runs["lab"].insert(0, a_lab_run("2026-12-25T10:00:00Z"))
    page.thursday_will(**decision)
    page.make()
    assert page.kinds() == kinds
    assert (PROMISE + " 31 December" in text_of(page)) is (
        kinds == ["candidate-runs"])


@pytest.mark.parametrize("change, said", [
    (yellow_candidate_not_known, "The results of its tests could not be read."),
    (yellow_nobody_knows_what_thursday_does, "The decision of the next promotion could not be read.")])
def test_what_is_not_known_of_the_next_release(page, change, said):
    change(page)
    page.make()
    text = text_of(page)
    assert said in text and page.state["colour"] == "yellow"


def test_the_lab_passed_and_the_thursday_release_cannot_see_it(page):
    # a person started that test, so its result is not where the promotion looks
    orange_the_promotion_waits_for_the_lab(page)
    page.runs["lab"].insert(0, a_lab_run("2026-12-25T10:00:00Z"))
    page.make()
    assert page.kinds() == ["candidate-ready"]


def test_no_promise_while_the_thursday_release_has_a_question(page):
    page.promotes_on_thursday()
    page.a_published_patch()
    page.candidate = {"version": "v2.8.1", "step": "waiting", "lab": True, "stopped": None}
    assert page.make().kinds() == ["candidate-runs"]
    page.runs["promotion"] = [a_run("2026-12-24", "failure")]
    page.issues = [an_issue("promotion", "releases.yaml on main has no entry for v2.8.1")]
    page.make()
    assert page.kinds() == ["stopped"] and PROMISE not in text_of(page)


@pytest.mark.parametrize("action, kind", [
    ("promote", "candidate-runs"), ("nothing", "candidate-not-known"), ("stay", "stopped")])
def test_the_promotion_knows_better_than_who_says_that_it_is_ready(page, action, kind):
    page.promotes_on_thursday()
    page.a_published_patch()
    page.candidate = {"version": "v2.8.1", "step": "waiting", "lab": True, "stopped": None}
    page.thursday_will(action)
    page.make()
    assert page.kinds() == [kind]


@pytest.mark.parametrize("started, step", [
    ("2026-12-25T11:01:00Z", "candidate-runs"), ("2026-12-25T10:59:00Z", "stopped"),
    (None, "candidate-not-known"), ("x", "candidate-not-known")])
def test_a_build_that_does_not_end_is_not_green(page, started, step):
    page.a_patch()
    page.builds["v2.8.1"] = page.a_build(None, vm=None, started=started)
    page.make()
    assert page.kinds() == [step]


def test_without_its_fact_the_candidate_is_read_from_its_build(page):
    page.a_patch()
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
    item = page.make().item("candidate-lab")
    assert item["data"]["steps"].endswith("/docs/releasing.md#cutting-a-cluster-patch")
    # nothing says whether the lab is needed, or was asked
    assert {"name": "lab", "from": None, "result": "not-known"} in item["tests"]


def test_what_is_no_candidate(page):
    page.tags += ["v2.8.1-rc.1", "v2.7.9", "v2.8.2"]
    page.graph["releases"].append({"version": "v2.8.2", "kind": "patch", "blocked": True})
    page.make()
    assert page.state["candidate"] == {"version": None}
    assert "Upcoming release None in progress" in text_of(page)


def test_whether_a_release_is_on_its_way_can_be_not_known(page):
    page.missing.append("tags")
    page.make()
    assert page.state["candidate"] is None
    assert EN["noCandidate"] not in page.html
    assert "Upcoming release Not available" in overview(page)


@pytest.mark.parametrize("candidate", ["", "[]", "{}", '{"version": "<b>"}',
                                       '{"version": "v2.8.1", "step": "x"}'])
def test_a_candidate_that_cannot_be_read_is_not_known(page, candidate):
    page.candidate = candidate
    page.make()
    assert page.state["answer"] == "not-known" and page.state["candidate"] is None


# --- a run of the lab that says nothing of a release --------------------------------------
@pytest.mark.parametrize("reached, kinds", [
    (False, ["no-result"]), (True, ["lab-release"]), (None, ["lab-release"])])
def test_a_run_that_no_lab_took_is_no_result_of_the_release(page, reached, kinds):
    # refused, or no lab was on; when nobody can tell, it counts
    page.runs["lab"].insert(0, a_lab_run("2026-12-25", "failure", "latest", "hop", reached=reached))
    page.make()
    assert page.kinds() == kinds
    text = text_of(page)
    assert ("found no lab" in text) is (reached is False)
    assert ("Lab test of 25 December without a result" in text) is (reached is False)
    assert ("a fix in the next release" in text) is (reached is not False)


def test_a_release_still_waits_after_a_run_that_no_lab_took(page):
    page.a_published_patch()
    page.runs["lab"].insert(0, a_lab_run("2026-12-25T10:00:00Z", "failure", reached=False))
    page.make()
    assert page.kinds() == ["candidate-lab", "no-result"]
    # an older one that did test it still counts
    page.runs["lab"].insert(1, a_lab_run("2026-12-25T09:00:00Z"))
    page.make()
    assert page.kinds() == ["candidate-ready", "no-result"]


@pytest.mark.parametrize("scenario, tested", [
    ("smoke", "v2.8.0"), ("install", "v2.8.0"), ("hop", "v2.8.0"), ("sync", None)])
def test_a_run_without_a_version_tests_the_image_release_of_the_newest(page, scenario, tested):
    page.the_patch_is_the_newest()
    page.runs["lab"].insert(0, a_lab_run("2026-12-25", "failure", "latest", scenario))
    page.make()
    text = text_of(page)
    assert "v2.8.1 failed" not in text and "v2.8.1, the current release, failed" not in text
    if tested:
        item = page.item("lab-release")
        assert (item["data"]["version"], item["data"]["newest"]) == (tested, "v2.8.1")
        assert "v2.8.0 failed a lab test" in text
        assert "v2.8.1, the current release, has the system image of v2.8.0." in text
    else:
        assert page.kinds() == ["lab-failed"]


# --- the system release ----------------------------------------------------------------------
def test_all_updates_of_the_system_are_one_thing(page):
    page.policy["yq"] = {"source": "github:mikefarah/yq", "pins": ["ARG YQ_VERSION"]}
    page.dockerfile = ["ARG YQ_VERSION=v4.55.1"]
    page.sources["github:mikefarah/yq"] = {"versions": [
        {"version": "v4.55.1", "date": "2026-09-01T00:00:00Z"},
        {"version": "v4.55.2", "date": "2026-12-01T00:00:00Z"}]}
    green_system(page)
    page.make()
    item = page.item("system")
    assert [each["name"] for each in item["data"]["updates"]] == ["kubernetes", "yq"]
    assert page.state["answer"] == "nothing" and len(page.state["items"]) == 1
    text = text_of(page)
    assert "Kubernetes 1.36.9 and yq 4.55.2" in text
    assert "Expected in a release by 1 March 2027" in text     # 90 days after the first of them


@pytest.mark.parametrize("oldest, kind, asks", [
    ("2026-12-10", "system", "2027-03-10"), ("2026-10-11", "system", "2027-01-09"),
    ("2026-10-10", "system-soon", "2027-01-08"), ("2026-09-27", "system-soon", "2026-12-26"),
    ("2026-09-26", "system-due", "2026-12-25"), ("2026-08-01", "system-due", "2026-10-30")])
def test_the_days_count_from_the_oldest_version_that_was_skipped(page, oldest, kind, asks):
    # Kubernetes has a new one each month: from the newest, the time would never be over
    page.upstream("kubernetes", "1.36.9", oldest)
    page.upstream("kubernetes", "1.36.10", "2026-12-12")
    page.upstream("kubernetes", "1.36.11", "2026-12-24")      # too new
    page.make()
    item = page.item(kind)
    assert (item["data"]["since"], item["data"]["asks"]) == (oldest, asks)
    assert [each["to"] for each in item["data"]["updates"]] == ["1.36.10"]
    text = text_of(page)
    assert "Kubernetes 1.36.10" in text
    assert ("A system image release with all of these updates." in text) is (kind == "system-due")


def test_what_the_next_system_image_brings_is_with_the_components(page):
    green_system(page)
    page.make()
    text = Parsed(page.files["components.html"]).text
    assert "Next system image" in text and EN["starts"]["person"] in text and "Expected in a release by " in text


def test_a_system_release_that_starts_by_itself_asks_nobody(page):
    green_the_system_release_runs_by_itself(page)
    page.make()
    text = text_of(page)
    assert page.item("system")["data"]["asks"] is None and "Expected in a release by" not in text
    assert EN["starts"]["itself"] in text and "Next step" not in text


KERNEL = ("the kernel 7.0.4 (v2.8.0) is older than Fedora's security update "
          "FEDORA-2026-0123456789 (high), fixed in 7.0.9-200.fc44: https://bodhi")


@pytest.mark.parametrize("lines, count, said", [
    ([HIGH], 1, "found 1 security advisory rated \"high\" in Kubernetes."),
    ([KERNEL], 1, "found 1 security advisory rated \"high\" in the Linux kernel."),
    ([HIGH, HIGH.replace("-7", "-8"), KERNEL], 3, "3 security advisories rated \"high\": "
                                                  "2 in Kubernetes and 1 in the Linux kernel"),
    ([HIGH.replace("(high)", "(medium)")], 0, None),
    ([HIGH + ". Acknowledged by a person: not used"], 0, None),
    ([KERNEL.replace("the kernel", "crun")], 0, None)])       # those are red in the ticket
def test_high_security_problems_of_the_system(page, lines, count, said):
    page.advisories["lines"] += lines
    page.make()
    if not count:
        assert page.state["answer"] == "nothing"
        return
    item = page.item("system-soon")
    assert sum(item["data"]["high"].values()) == count
    assert item["link"] == WEB + "/actions/runs/900"
    assert "rated \"high\"" in text_of(page) and said in text_of(page)
    assert "CVE-" not in page.html and "bodhi" not in page.html
    # it makes nothing better than it is
    orange_system_is_due(page)
    page.make()
    assert said in overview(page) and page.kinds() == ["system-due"]
    assert item["link"] in Parsed(page.html).links and is_a_heading(page.item("system-due")["link"])


def test_a_security_problem_that_nobody_is_sure_of_asks_for_a_look(page):
    page.advisories["lines"] += [UNSURE, UNSURE.replace("Credential", "More <b>credential")]
    page.make()
    # the next system release does not end it, so it is not on that card
    assert page.kinds() == ["security-unsure"]
    item, text = page.item("security-unsure"), text_of(page)
    assert "2 security advisories: affected versions not stated" in text
    assert "Credential caching in Headlamp with Helm enabled" in text
    assert "More <b>credential caching" in text and "<b>cred" not in page.html
    assert EN["kinds"]["security-unsure"]["next"] in text
    assert "system image" not in overview(page)
    assert "Advisories Credential caching" in text
    links = Parsed(page.html).links
    assert "https://github.com/kubernetes/kubernetes/issues/135798" in links
    assert is_a_heading(item["data"]["steps"]) and item["data"]["steps"] in links
    # with one that is ours for sure, that one is on the card of the system release
    page.advisories["lines"].append(HIGH)
    page.make()
    assert page.kinds() == ["security-unsure", "system-soon"]
    assert page.item("system-soon")["data"]["high"] == {"Kubernetes": 1}


@pytest.mark.parametrize("line, title, link", [
    (UNSURE.replace(", its title is `Credential caching in Headlamp with Helm enabled`", ""),
     "CVE-2025-14269", "https://github.com/kubernetes/kubernetes/issues/135798"),
    (UNSURE.replace("Credential", "Credential " * 40), "Credential " * 5, None),
    (UNSURE.replace("github.com/kubernetes", "example.com/x"), "Credential caching", WEB +
     "/actions/runs/900"),
    (UNSURE.replace("caching", "10.1.2.3 on pve1.lan"), "Credential", None),
    # what somebody else wrote is no word of ours
    (UNSURE.replace("caching", "x. Acknowledged by y"), "Credential", None)])
def test_the_title_of_a_security_problem_is_a_text_from_outside(page, line, title, link):
    page.advisories["lines"].append(line)
    page.make()
    text = text_of(page)
    assert title in text and "pve1" not in page.html and "10.1.2.3" not in page.html
    [shown] = re.findall(r"<dd><ul><li><a href=[^>]*>([^<]*)</a></li></ul>", page.html)
    assert len(html.unescape(shown)) <= 120
    if link:
        assert link in Parsed(page.html).links and "example.com" not in page.html


def test_a_security_problem_in_a_part_of_the_cluster_is_a_notice_of_its_own(page):
    page.advisories["lines"].append(PART)
    page.make()
    # no system release brings its fix
    assert page.kinds() == ["security-part"]
    item, text = page.item("security-part"), overview(page)
    assert item["data"]["parts"] == [{"name": "metrics-server", "from": "0.9.1", "to": "0.9.2",
                                      "link": "https://github.com/kubernetes/kubernetes/issues/9"}]
    assert "1 security advisory for metrics-server" in text and "1 notice" in text
    assert "Advisory metrics-server 0.9.1, fixed in 0.9.2" in text
    assert "Next step A component release with the fixed version" in text
    assert "system image" not in text
    links = Parsed(page.files["index.html"]).links
    assert "https://github.com/kubernetes/kubernetes/issues/9" in links
    assert item["link"] == WEB + "/actions/runs/900" and item["link"] in links
    assert is_a_heading(item["data"]["steps"]) and item["data"]["steps"] in links
    # next to the ones of the system, and two of one component are two
    page.advisories["lines"] += [HIGH, PART.replace("-9 ", "-10 ").replace("0.9.2", "0.9.3")]
    page.make()
    assert page.kinds() == ["security-part", "system-soon"]
    assert page.item("system-soon")["data"]["high"] == {"Kubernetes": 1}
    text = overview(page)
    assert "2 security advisories for metrics-server" in text
    assert "Advisories metrics-server 0.9.1, fixed in 0.9.2 metrics-server 0.9.1, fixed in 0.9.3" in text


@pytest.mark.parametrize("line", [
    PART.replace("(high)", "(medium)"), PART + ". Acknowledged by a person: not used",
    PART.replace("metrics-server", "crun"),         # those are red in the ticket
    PART.replace("metrics-server", "kubernetes"),   # a policy entry, but of the system
    PART.replace("is affected", "is not affected"),
    PART.replace("is affected by CVE-2026-9 (high), fixed in 0.9.2", "is not affected by CVE-2026-9 "
                 "(high), fixed in 0.9.0 by the text of the Kubernetes CVE feed"),
    "without versions in a CVE record in the Kubernetes CVE feed, but about projects that are not in "
    "the image: CVE-2026-3865 (CSI Driver for SMB, high)"])
def test_what_is_no_security_problem_of_a_part(page, line):
    page.advisories["lines"].append(line)
    page.make()
    assert page.state["answer"] == "nothing"


@pytest.mark.parametrize("line, pin, there", [
    (PART, "v0.9.1", True), (PART, "v0.9.2", False), (PART, "v0.10.0", False),
    # it moved, and not as far as the fix
    (PART.replace("0.9.2", "0.9.3"), "v0.9.2", True), (PART, "v0.9.0", True),
    (PART.replace(", fixed in 0.9.2", ""), "v0.9.2", True),
    # nobody can compare them: the line has the number of the application, the pin that of its chart
    (PART.replace("0.9.1", "0.7.1").replace("0.9.2", "0.7.2"), "v0.9.2", True),
    (PART, "v0.9.2-rc.1", True), (PART, None, True)])
def test_a_problem_of_a_part_goes_when_a_newer_release_has_its_fix(page, line, pin, there):
    # the weekly check saw v2.8.0, and users have the cluster patch v2.8.1 since then
    page.the_patch_is_the_newest()
    for pins in (page.tag_pins["v2.8.1"], page.pins):
        pins["metrics-server"] = pin
        if pin is None:
            del pins["metrics-server"]
    page.advisories["lines"].append(line)
    page.make()
    assert bool([kind for kind in page.kinds() if kind == "security-part"]) is there
    # what nobody can compare stays
    page.missing.append("tags/v2.8.0")
    page.make()
    assert "security-part" in page.kinds()


def test_a_problem_of_a_part_without_a_fix_is_shown_too(page):
    page.advisories["lines"].append(PART.replace(", fixed in 0.9.2", ""))
    page.make()
    assert page.item("security-part")["data"]["parts"][0]["to"] is None
    assert "Advisory metrics-server 0.9.1" in overview(page) and "fixed in" not in text_of(page)


def test_a_part_of_the_newest_cluster_patch(page):
    page.the_patch_is_the_newest()
    page.advisories["lines"].append(PART.replace("(v2.8.0)", "(v2.8.1)"))
    page.make()
    assert "security-part" in page.kinds()


def test_one_that_a_person_wrote_down_is_gone(page):
    page.advisories["lines"].append(UNSURE + ". Acknowledged by a person: about Headlamp up to 0.38.0")
    page.make()
    assert page.state["answer"] == "nothing"


def test_a_verdict_about_another_system_says_that_nobody_looked_yet(page):
    # Latest since yesterday, and the weekly check of last Sunday saw the one before
    green_security_is_looked_up_on_sunday(page)
    page.make()
    assert page.kinds() == ["security-later"] and page.state["answer"] == "nothing"
    text = text_of(page)
    assert "Security check of the current system image pending" in text
    assert "Next check 27 December" in text and "has the system image of" not in text
    # one line about the right release is enough
    page.advisories["lines"].append("Kubernetes 1.36.8 (v2.8.0): nothing in the Kubernetes CVE feed")
    page.make()
    assert page.kinds() == []


def test_the_missing_check_of_a_system_image_names_the_current_release_too(page):
    # v2.8.1 is current, on the system image of v2.8.0: that number alone looks like a mistake
    page.the_patch_is_the_newest()
    green_security_is_looked_up_on_sunday(page)
    page.make()
    assert page.item("security-later")["data"]["version"] == "v2.8.0"
    assert "v2.8.1, the current release, has the system image of v2.8.0." in overview(page)


def test_high_security_problems_belong_to_the_system_image_of_a_cluster_patch(page):
    page.the_patch_is_the_newest()
    yellow_high_security_problem_in_the_system(page)
    page.make()
    assert page.kinds() == ["system-soon"]


@pytest.mark.parametrize("advisories", [None, "", "[]", {"run": 900}, {"run": "x", "lines": []},
                                        # it looked at nothing, or could not look
                                        {"run": 900, "day": "2026-12-20", "lines": []},
                                        {"run": 900, "day": "2026-12-20", "lines": [
                                            "critical or not rated in the Kubernetes CVE feed, but "
                                            "about projects that are not in the image: CVE-2026-1"]},
                                        {"run": 900, "day": "2026-12-20", "lines": [1]}])
def test_security_problems_that_were_not_read_are_not_known(page, advisories):
    page.advisories = advisories
    page.make()
    assert page.item("not-known")["data"]["facts"] == ["advisories"]
    assert EN["facts"]["advisories"] in text_of(page)


def test_the_title_of_an_entry_without_a_version_is_read(tmp_path):
    shutil.copytree(advisories_tests.FIXTURES, tmp_path / "facts")
    world = advisories_tests.World(tmp_path / "facts", tmp_path / "repo")

    def high(doc):
        [item] = [item for item in doc["items"] if item["id"] == "CVE-2026-3865"]
        item.update(summary="A `title`", url=advisories_tests.ISSUE,
                    content_text=item["content_text"].replace("Medium (6.5)", "High (8.8)"))
    world.edit("kubernetes", high)
    [found] = [match for match in map(status.ADVISORY.match, world.check()[1])
               if match and match["maybe"]]
    assert (found["id"], found["title"], found["link"]) == (
        "CVE-2026-3865", "A 'title'", advisories_tests.ISSUE)


@pytest.fixture
def escapes(tmp_path):
    """(red reasons, lines) of the weekly check: a kernel with holes that a release can
    repair, and a QEMU with one that nobody can."""
    shutil.copytree(advisories_tests.FIXTURES, tmp_path / "watch-facts")
    world = advisories_tests.World(tmp_path / "watch-facts", tmp_path / "watch-repo")
    escape_tests.ship_kernel(world, "7.2.10")
    escape_tests.red_hat_lists(world, escape_tests.VHOST)
    red, lines = world.check()
    return [reason for reason in red if "a security border" in reason], lines


def test_a_hole_that_crosses_a_security_border_is_a_security_problem_with_its_repair(page, escapes):
    red, _ = escapes
    assert {status.reason_kind(reason)[0] for reason in red} == {"security"}
    page.runs["watch"] = [a_run("2026-12-20", "failure")]
    page.issues = [an_issue("watch", *red)]
    page.make()
    assert page.kinds("red") == ["security"]
    assert "%d security advisories affect the current release" % len(red) in overview(page)


def test_a_hole_that_nobody_can_repair_yet_is_not_on_the_page(page, escapes):
    # the page is about what comes next, and nothing comes next for it
    _, lines = escapes
    [open_one] = [line for line in lines if "there is no repair yet" in line]
    page.advisories["lines"].append(open_one)
    page.make()
    assert page.state["answer"] == "nothing" and "no repair yet" not in page.html


@pytest.mark.parametrize("on_its_way", [
    green_candidate_runs, green_candidate_waits_for_thursday, green_the_lab_tests_the_candidate])
def test_a_red_weekly_check_does_not_hold_the_release_that_is_on_its_way(page, escapes, on_its_way):
    on_its_way(page)
    page.make()
    before = [item for item in page.state["items"] if item["kind"] in status.CANDIDATE]
    page.runs["watch"] = [a_run("2026-12-20", "failure")]
    page.issues = [an_issue("watch", *escapes[0])]
    page.make()
    assert "security" in page.kinds("red") and before
    assert [item for item in page.state["items"] if item["kind"] in status.CANDIDATE] == before


def test_a_component_of_the_manifest_is_read(tmp_path):
    shutil.copytree(advisories_tests.FIXTURES, tmp_path / "facts")
    world = feed_tests.Feed(tmp_path / "facts", tmp_path / "repo")
    world.feed(feed_tests.entry(), feed_tests.entry(feed_tests.SMB))
    assert not [line for line in world.check()[1] if status.ADVISORY.match(line)]
    world.headlamp("0.38.0")
    [found] = filter(None, map(status.ADVISORY.match, world.check()[1]))
    assert (found["name"], found["version"], found["release"], found["fixed"], found["maybe"]) == (
        "headlamp", "0.38.0", "v2.7.6", "0.39.0", None)
    assert found["link"] == advisories_tests.ISSUE


def test_the_weekly_check_writes_its_lines_as_the_page_reads_them(tmp_path):
    shutil.copytree(advisories_tests.FIXTURES, tmp_path / "facts")
    world = advisories_tests.World(tmp_path / "facts", tmp_path / "repo")

    def high(doc):
        for update in doc["updates"]:
            update["severity"] = "high"
    world.edit("bodhi-kernel", high)
    found = [status.ADVISORY.match(line) for line in world.check()[1]]
    assert {(each["name"], each["release"]) for each in found if each} == {
        ("Kubernetes", "v2.7.6"), ("the kernel", "v2.7.6")}
    # a person looked at one of them
    [line] = [line for line in world.check()[1] if "CVE-2026-124275" in line]
    world.acknowledge(advisories_tests.as_yaml(advisory="CVE-2026-124275", reason="not used here",
                                               decidedBy="gpillon"))
    assert line + ". Acknowledged by gpillon: not used here" in world.check()[1]
    assert status.ADVISORY.match(line + ". Acknowledged by gpillon: not used here")["acknowledged"]


# --- on main, and in no release ----------------------------------------------------------------------
def test_updates_that_no_release_has_wait_for_a_person(page):
    page.merge("2026-12-15", traefik="42.4.4")
    page.merge("2026-12-20", cert_manager="v1.21.4", traefik="42.4.5")
    page.make()
    item, text = page.item("merged"), text_of(page)
    assert page.state["answer"] == "look" and len(page.state["items"]) == 1
    assert "2 component updates ready for the next release" in text
    assert "cert-manager 1.21.4 and Traefik chart 42.4.5" in text
    # since the first of them, also when that part moved again
    assert (item["data"]["since"], item["data"]["asks"]) == ("2026-12-15", "2026-12-29")
    assert "Expected in a release by 29 December" in text
    assert is_a_heading(item["link"])


@pytest.mark.parametrize("day, kind", [("2026-12-12", "merged"), ("2026-12-11", "merged-long")])
def test_after_two_weeks_it_is_a_question(page, day, kind):
    page.merge(day, traefik="42.4.4")
    page.make()
    assert page.kinds() == [kind]
    assert ("A component release with all of these updates." in text_of(page)) is (kind == "merged-long")


def test_a_part_with_two_numbers_waits_once(page):
    page.policy["velero"] = {"source": "helm:https://x.github.io/charts#velero", "line": "chart",
                             "releases": "github:x/charts", "pins": ["velero.version"]}
    page.policy["velero-server"] = {"source": "github:velero-io/velero",
                                    "pins": ["velero-server.version"]}
    page.tag_pins["v2.8.0"].update({"velero": "12.2.4", "velero-server": "v1.18.0"})
    page.pins.update({"velero": "12.2.5", "velero-server": "v1.19.0"})
    page.merge("2026-12-20", topolvm=PINS["topolvm"])
    page.missing.append("upstream")
    page.make()
    assert len(page.item("merged")["data"]["changes"]) == 2
    text = text_of(page)
    assert "1 component update ready for the next release" in text
    assert "Content Velero 1.19.0 (chart 12.2.5)" in text


def test_updates_that_the_release_on_its_way_has_do_not_wait(page):
    page.merge("2026-12-01", traefik="42.4.4")
    page.a_published_patch()        # tagged after that
    page.make()
    assert page.kinds() == ["candidate-lab"]
    page.merge("2026-12-25T15:00:00Z", cert_manager="v1.21.4")
    page.make()
    assert page.kinds() == ["candidate-lab", "merged"]
    assert [each["name"] for each in page.item("merged")["data"]["changes"]] == ["cert-manager"]
    # given up: nobody gets what it had, and it has waited since then
    page.graph["clusterPatches"][0]["blocked"] = True
    page.make()
    item = page.item("merged-long")
    assert [each["name"] for each in item["data"]["changes"]] == ["cert-manager", "traefik"]
    assert item["data"]["since"] == "2026-12-01"


def test_a_change_that_was_taken_back_does_not_wait(page):
    page.merge("2026-12-01", traefik="42.4.4")
    page.merge("2026-12-05", traefik=PINS["traefik"])
    page.make()
    assert page.state["answer"] == "nothing" and page.kinds() == ["next-update"]
    # and again: since the second time
    page.merge("2026-12-20", traefik="42.4.4")
    page.make()
    assert page.item("merged")["data"]["since"] == "2026-12-20"


def test_no_component_release_is_announced_while_a_given_up_minor_has_no_successor(page):
    orange_merged_for_two_weeks(page)
    a_given_up_minor(page)
    page.make()
    text = text_of(page)
    assert page.kinds() == ["merged-long"] and page.item("merged-long")["data"]["minor"] == "v2.10.0"
    assert "The next minor release, v2.10.0. It includes all of these updates." in text
    assert "Ready for the next minor release" in text
    assert not any("component release" in Parsed(page.files[name]).text for name in ("index.html", "components.html"))
    # a patch of the older stream changes nothing: it comes from a branch
    page.graph["releases"].append({"version": "v2.8.4", "kind": "patch"})
    page.make()
    assert page.item("merged-long")["data"]["minor"] == "v2.10.0"


@pytest.mark.parametrize("version", ["v2.7.9", "v2.8.4"])
def test_a_given_up_patch_or_an_old_one_keeps_no_component_release_back(page, version):
    orange_merged_for_two_weeks(page)
    page.graph["givenUp"] = [given_up_entry(version)]
    page.make()
    assert page.item("merged-long")["data"]["minor"] is None


def given_up_entry(version, **more):
    return {"version": version, "date": "2026-12-25", "reason": "It loses routes.", "wasLatest": False, **more}


def a_given_up_minor(page):
    """v2.9.0 is published and was given up."""
    page.tags.append("v2.9.0")
    page.releases.append(page.a_release("v2.9.0", "2026-12-25", prerelease=True))
    page.graph["givenUp"] = [given_up_entry("v2.9.0")]


def test_the_system_release_is_still_due_when_the_change_is_merged(page):
    orange_system_is_due(page)
    page.merge("2026-12-24", kubernetes="1.36.9")
    page.make()
    # a merge gives it to nobody: only a release does
    item, text = page.item("system-due"), text_of(page)
    assert page.kinds() == ["system-due"] and item["data"]["since"] == "2026-09-26"
    assert "Ready since 24 December Content Kubernetes 1.36.9" in text
    page.graph["releases"].append({"version": "v2.8.1", "kind": "patch"})
    page.tags.append("v2.8.1")
    page.tag_pins["v2.8.1"] = dict(page.pins)
    page.builds["v2.8.1"] = page.a_build(None, vm=None)
    page.make()
    assert page.kinds() == ["candidate-runs"]


def test_a_cluster_patch_does_not_bring_a_new_system(page):
    # its tag has the new pin, and the computers of the users do not
    page.upstream("kubernetes", "1.36.9", "2026-12-10")
    page.merge("2026-12-20", kubernetes="1.36.9", traefik="42.4.4")
    page.the_patch_is_the_newest()
    page.make()
    assert page.kinds() == ["system-soon"]
    assert page.item("system-soon")["data"]["ready"] == [{"name": "kubernetes", "to": "1.36.9"}]


def test_a_cluster_patch_on_its_way_does_not_bring_a_new_system_either(page):
    page.upstream("kubernetes", "1.36.9", "2026-12-10")
    page.merge("2026-12-20", kubernetes="1.36.9", traefik="42.4.4")
    page.a_published_patch()
    page.make()
    assert page.kinds() == ["candidate-lab", "system-soon"]


def test_a_merged_update_that_is_due_is_not_said_to_be_90_days_old(page):
    orange_a_system_update_is_merged_for_two_weeks(page)
    page.make()
    assert "Ready since 11 December" in text_of(page) and "Updates available since" not in text_of(page)
    page.sources["github:kubernetes/kubernetes"]["versions"][-1]["date"] = "2026-09-26T06:00:00Z"
    page.make()
    assert "Updates available since 26 September" in text_of(page)


def test_a_newer_version_than_the_merged_one_is_the_one_that_is_named(page):
    page.upstream("kubernetes", "1.36.9", "2026-11-10")
    page.upstream("kubernetes", "1.36.10", "2026-12-10")
    page.merge("2026-12-20", kubernetes="1.36.9")
    page.make()
    item = page.item("system-soon")
    assert item["data"]["updates"] == [{"name": "kubernetes", "from": "1.36.8", "to": "1.36.10"}]
    assert (item["data"]["since"], item["data"]["asks"]) == ("2026-11-10", "2027-01-03")
    assert "Content Kubernetes 1.36.9" in text_of(page)


def test_a_big_step_that_is_merged_waits_too(page):
    # no update of its line is newer: a person merged a new line
    page.upstream("kubernetes", "1.37.4", "2026-12-09")
    page.merge("2026-12-20", kubernetes="1.37.4")
    page.make()
    item = page.item("system-soon")
    assert item["data"]["since"] is None and item["data"]["asks"] == "2027-01-03"


def test_a_merged_update_of_the_system_does_not_hide_another_one(page):
    page.policy["yq"] = {"source": "github:mikefarah/yq", "pins": ["ARG YQ_VERSION"]}
    page.dockerfile = ["ARG YQ_VERSION=v4.55.1"]
    page.sources["github:mikefarah/yq"] = {"versions": [
        {"version": "v4.55.1", "date": "2026-09-01T00:00:00Z"},
        {"version": "v4.55.2", "date": "2026-12-01T00:00:00Z"}]}
    page.upstream("kubernetes", "1.36.9", "2026-12-10")
    page.merge("2026-12-20", kubernetes="1.36.9")
    page.make()
    item, text = page.item("system-soon"), text_of(page)
    assert [each["name"] for each in item["data"]["updates"]] == ["kubernetes", "yq"]
    # the one that is ready is said once
    assert "Content Kubernetes 1.36.9 and yq 4.55.2" in text
    assert "Ready for the next system image" in text and "Pending until the next system image" in text
    assert "Updates available since" not in text


def test_a_release_that_is_ahead_of_main_waits_for_nothing(page):
    # it was made elsewhere, and main does not have its new version yet
    page.tag_pins["v2.8.0"]["traefik"] = "42.4.4"
    page.make()
    assert page.kinds() == []


def test_an_update_of_main_that_no_merge_brought_is_not_known(page):
    page.pins["traefik"] = "42.4.4"
    page.upstream("traefik", "42.4.4", OLD, "v3.7.1")
    page.make()
    assert page.kinds() == ["not-known"]
    assert page.item("not-known")["data"]["facts"] == ["merged"]


def test_a_new_part_waits_for_a_release_too(page):
    del page.tag_pins["v2.8.0"]["traefik"]
    page.merge("2026-12-20", topolvm=PINS["topolvm"])
    page.make()
    assert [each["name"] for each in page.item("merged")["data"]["changes"]] == ["traefik"]


def test_which_system_users_have_is_needed_for_what_waits(page):
    page.graph["releases"] = [each for each in page.graph["releases"]
                              if each["version"] != "v2.8.0"]
    page.make()
    assert {"merged", "advisories"} <= set(page.item("not-known")["data"]["facts"])


@pytest.mark.parametrize("gone", ["merged", "tags/v2.8.0"])
def test_what_waits_for_a_release_is_not_known_without_its_facts(page, gone):
    page.merge("2026-12-15", traefik="42.4.4")
    page.missing.append(gone)
    page.make()
    assert "merged" in page.item("not-known")["data"]["facts"]
    assert EN["facts"]["merged"] in text_of(page)
    # nobody knows since when: it is said, and not green
    assert page.state["answer"] != "nothing"


def test_with_the_switch_of_the_node_track_off_a_person_starts_the_system_release(page):
    green_the_system_release_runs_by_itself(page)
    page.node_track = "report-only"
    page.make()
    assert page.item("system-due")["data"]["byItself"] is False


def test_a_system_release_that_starts_by_itself_takes_the_merged_ones(page):
    green_the_system_release_runs_by_itself(page)
    page.merge("2026-12-01", kubernetes="1.36.9")
    page.make()
    assert page.kinds() == ["system"]
    assert "Content Kubernetes 1.36.9" in text_of(page)


def test_without_the_graph_one_thing_is_not_known_and_not_three(page):
    page.graph = "nothing"
    page.make()
    assert page.item("not-known")["data"]["facts"] == ["graph"]


# --- the bot merges by itself (k4all#256) --------------------------------------------------------
@pytest.mark.parametrize("run, release, kind", [
    ("2026-12-25T15:00:00Z", False, "pull-runs"), ("2026-12-25T15:00:00Z", True, "pull-runs"),
    # its run has ended: it said no, or it waits for the release
    (None, False, "pull-stuck"), (None, True, "pull-waits")])
def test_the_bot_merges_only_while_its_run_lasts(page, run, release, kind):
    page.a_pull(merges=True)
    if run:
        page.runs["cluster"].insert(0, a_run(run, None))
    if release:
        green_candidate_runs(page)
    page.make()
    found = [item for item in page.state["items"] if item["kind"].startswith("pull")]
    assert [item["kind"] for item in found] == [kind]
    text = text_of(page)
    assert ("added to the next release" in text) is (kind == "pull-runs")
    if kind == "pull-waits":
        assert "Prepared component updates wait for v2.8.1" in text
        assert "closing" not in overview(page)


@pytest.mark.parametrize("done, kind", [("2026-12-25T15:01:00Z", "pull-runs"),
                                        ("2026-12-25T14:59:00Z", "pull-stuck")])
def test_a_merge_that_does_not_come_is_not_green(page, done, kind):
    page.a_pull(merges=True, done=done)
    page.runs["cluster"].insert(0, a_run("2026-12-25T14:00:00Z", None))
    page.make()
    assert page.kinds() == [kind]


def test_a_red_required_check_is_one_thing(page):
    red_pull_failed(page)
    page.runs["cluster"].insert(0, a_run("2026-12-25", "failure"))
    page.issues = [an_issue("cluster", "the required check chart-pins is red (failure)")]
    page.make()
    assert page.kinds() == ["pull-failed"]
    assert page.machine("cluster")["colour"] == "red"
    page.pulls = []         # a person closed it since
    page.make()
    assert page.kinds() == ["answered"]
    page.missing.append("pulls")
    page.make()
    assert "asked" in page.kinds("red")


def test_a_release_that_hangs_is_one_thing(page):
    orange_nobody_knows_of_a_lab(page)
    page.runs["cluster"].insert(0, a_run("2026-12-25", "failure"))
    page.issues = [an_issue("cluster", "the release v2.8.1 was tagged more than 8 days ago, and "
                                       "Latest is still v2.8.0: promote it or block it in `x`")]
    page.make()
    assert page.kinds() == ["candidate-lab"]
    # that its test runs is no answer after 8 days
    page.runs["lab"].insert(0, a_lab_run("2026-12-25T15:00:00Z", None))
    page.make()
    assert page.kinds() == ["asked", "candidate-runs"]


# --- the tests of the published files (k4all#254) ---------------------------------------------------
@pytest.mark.parametrize("job", ["published-kind-e2e / kind-e2e", "published-vm-sync / sync from "
                                 "v2.8.0", "published-vm-test / fresh"])
def test_published_files_that_fail_a_test_are_not_a_build_that_failed(page, job):
    page.a_published_patch()
    build = page.builds["v2.8.1"]
    build["conclusion"] = "failure"
    build["jobs"] += [{"name": name, "status": "completed", "conclusion": result}
                      for name, result in ((job, "failure"), ("check-results", "failure"),
                                           ("published-kind-e2e / other", "success"))]
    page.make()
    item = page.item("stopped")
    assert item["data"]["why"] == "published-tests"
    text = text_of(page)
    assert "v2.8.1: published files failed a test" in text and "build failed" not in text
    rows = {test["name"]: test["result"] for test in item["tests"]}
    assert rows[job.partition(" ")[0]] == "failed"


REDIS = "refused download: ecr-public.aws.com/docker/library/redis:8.6.4-alpine (HTTP 429)"


def published_tests_fail(page, *jobs, more=(), reasons=None):
    """The build of v2.8.1 is red for ``jobs``, and the promotion gives ``reasons``
    {check: why}."""
    page.promotes_on_thursday()
    page.a_published_patch()
    build = page.builds["v2.8.1"]
    build["conclusion"] = "failure"
    build["jobs"] += [{"name": name, "status": "completed", "conclusion": "failure"}
                      for name in (*("published-%s / x" % check for check in jobs), *more)]
    page.thursday_will("stay", *(promotion.why_not_green(check, "v2.8.1", {
        "check": check, "version": "v2.8.1", "result": "failure", "assets": {},
        "run": WEB + "/actions/runs/9", **({"reason": why} if why else {})}, {})
        for check, why in (reasons or {}).items()))
    page.make()
    return page.item("stopped")


def test_a_test_that_is_red_only_for_a_refused_download_says_so(page):
    item = published_tests_fail(page, "kind-e2e", reasons={"kind-e2e": REDIS})
    assert (item["colour"], item["data"]["why"]) == ("red", "refused-download")
    text = text_of(page)
    assert "v2.8.1: download refused during a test" in text
    assert ("The only cause of the failure is a refused download: ecr-public.aws.com/docker/"
            "library/redis:8.6.4-alpine (HTTP 429).") in text
    assert "A repeat of the failed jobs." in text
    # nothing is wrong with the release, so no other release has to follow
    assert "a fix in the next release" not in text and "files failed a test" not in text


def test_a_refused_download_is_named_while_a_newer_tag_waits(page):
    published_tests_fail(page, "kind-e2e", reasons={"kind-e2e": REDIS})
    a_second_patch(page)
    page.make()
    assert page.kinds() == ["candidate-next", "stopped"]
    data = page.item("stopped")["data"]
    assert (data["version"], data["why"]) == ("v2.8.1", "refused-download")


def test_two_tests_that_are_red_for_refused_downloads(page):
    item = published_tests_fail(page, "kind-e2e", "vm-sync", more=["check-results"], reasons={
        "kind-e2e": REDIS, "vm-sync": "refused download: github.com (timeout)"})
    assert item["data"]["refused"] == REDIS.partition(": ")[2] + ", github.com (timeout)"


@pytest.mark.parametrize("jobs, more, reasons", [
    (["kind-e2e"], [], {"kind-e2e": None}),
    (["kind-e2e"], [], {"kind-e2e": "something else"}),
    (["kind-e2e"], [], {"kind-e2e": "refused download: <b>x</b> (HTTP 429)"}),
    (["kind-e2e"], [], {"vm-sync": REDIS}),
    (["kind-e2e", "vm-sync"], [], {"kind-e2e": REDIS, "vm-sync": None}),
    (["kind-e2e", "vm-sync"], [], {"kind-e2e": REDIS}),
    (["kind-e2e"], ["another job"], {"kind-e2e": REDIS}),
    # the test from before the publishing has no reason of its own
    (["vm-sync"], ["vm-sync / sync from v2.8.0"], {"vm-sync": REDIS}),
])
def test_one_test_that_is_red_for_another_reason_needs_a_look(page, jobs, more, reasons):
    item = published_tests_fail(page, *jobs, more=more, reasons=reasons)
    assert item["data"]["why"] == "published-tests" and "refused" not in item["data"]
    assert "refused" not in text_of(page)


@pytest.mark.parametrize("change", [{"version": "v2.8.2"}, None])
def test_the_reason_of_another_release_does_not_count(page, change):
    published_tests_fail(page, "kind-e2e", reasons={"kind-e2e": REDIS})
    page.promotion = change and dict(page.promotion, **change)
    page.make()
    assert page.item("stopped")["data"]["why"] == "published-tests"


NO_RESTORE = ("v2.8.1 has no result of the check restore (a backup, restored on a new installation from the "
              "published ISO). restore-test.yaml starts it when the build of the tag has ended. By hand: x")
RED_RESTORE = "the check restore is not green: failure (%s/actions/runs/9)" % WEB


@pytest.mark.parametrize("red, why, said", [
    ([NO_RESTORE], "restore-missing", "No result of the test that restores a backup on a new installation."),
    ([RED_RESTORE], "restore-failed", "The test that restores a backup on a new installation failed."),
    (["the check restore did not test the assets that are published now: x"], "restore-failed", "backup test failed"),
    # what else is wrong may be worse
    ([RED_RESTORE, "the check vm-test is not green: failure (x)"], "held", "a required check is missing or failed"),
    # the lab has its own sentence
    ([NO_RESTORE, "the check lab is not green: failed (x)"], "restore-missing", "backup test missing")])
def test_the_page_names_the_restore_test_that_holds_a_release_back(page, red, why, said):
    # k4all#572
    page.promotes_on_thursday()
    page.a_published_patch()
    page.thursday_will("stay", *red, lab="green")
    page.runs["promotion"] = [a_run("2026-12-24", "failure")]
    page.issues = [an_issue("promotion", *red)]
    page.make()
    item = page.item("stopped")
    assert (item["colour"], item["data"]["why"]) == ("red", why) and said in text_of(page)
    # the ticket is about the same thing
    assert page.kinds("red") == ["stopped"] and "/issues/" in item["link"]


def test_the_published_files_are_in_the_list_of_tests_once(page):
    page.builds["v2.8.0"]["jobs"] += [
        {"name": name, "status": "completed", "conclusion": "success"} for name in (
            "published-kind-e2e / kind-e2e", "published-vm-test / fresh",
            "published-vm-test / hop from v2.7.8")]
    page.make()
    names = [test["name"] for test in page.state["history"][0]["tests"]]
    assert names == ["code", "install", "upgrade", "published-kind-e2e", "published-vm-test"]
    assert "End-to-end test of the published files" in text_of(page)


# --- the test in the lab that starts by itself (k4all#259) ------------------------------------------
@pytest.mark.parametrize("published, kind", [
    ("2026-12-24T17:01:00Z", "candidate-runs"), ("2026-12-24T17:00:00Z", "candidate-lab-waits"),
    ("2026-12-22T17:01:00Z", "candidate-lab-waits"), ("2026-12-22T17:00:00Z", "candidate-no-lab")])
@pytest.mark.parametrize("state", [None, "queued", "in_progress"])
def test_how_long_a_release_may_wait_for_the_lab(page, published, kind, state):
    green_waits_less_than_a_day_for_the_lab(page)
    page.releases[-1]["publishedAt"] = published
    if state:
        page.runs["lab"].insert(0, dict(a_lab_run("2026-12-25T15:00:00Z", None), status=state))
    page.make()
    assert page.kinds() == [kind]
    text = text_of(page)
    assert PROMISE not in text and "Problem" not in overview(page)
    assert (EN["runsNow"] in text) is (state == "in_progress" and kind != "candidate-runs")
    lab = page.state["candidate"]["steps"][2]
    assert lab == {"step": "lab", "mark": "now" if state == "in_progress" else "waits" if
                   kind == "candidate-no-lab" else "waits-by-itself"}
    # nobody starts a second one while one runs
    assert ("Activation of a lab. The test then starts automatically." in text) is (
        kind == "candidate-no-lab" and state != "in_progress")


def test_the_day_before_thursday_it_waits_for_the_lab_too(page):
    # less than 24 hours old: the promotion says nothing, and why only in its lines
    green_waits_less_than_a_day_for_the_lab(page)
    page.thursday_will("nothing", lab="waiting")
    page.make()
    assert page.kinds() == ["candidate-runs"]
    assert PROMISE not in text_of(page)


@pytest.mark.parametrize("kind", ["cluster", "minor"])
def test_a_release_with_a_part_that_no_test_runs_waits_for_a_person(page, kind):
    green_waits_less_than_a_day_for_the_lab(page)
    page.promotion = MOVES_CILIUM
    if kind == "minor":
        page.graph["clusterPatches"] = []
        page.graph["releases"].append({"version": "v2.8.1", "minor": True})
    page.make()
    assert page.kinds() == ["candidate-person"] and page.state["answer"] == "needs-you"
    item, text = page.item("candidate-person"), text_of(page)
    assert "It may change something in Cilium, which the automatic tests do not cover." in text
    assert "Manual test on a cluster with Cilium." in text and "Published 25 December" in text
    assert "Component updates are paused" in text \
        and "Not available" not in overview(page).partition("Upcoming release")[2]
    assert "<code>%s</code>" % BY_COMMAND in page.html
    assert item["link"] == WEB + "/actions/workflows/promotion.yaml"
    assert {"name": "lab", "from": None, "result": "passed"} in item["tests"]
    assert PROMISE not in text and not page.state["candidate"]["byItself"]
    assert page.state["candidate"]["steps"][2]["mark"] == "done"


@pytest.mark.parametrize("untested, said", [
    (["cilium-cli"], "Manual test on a cluster with Cilium."),
    (["cilium", "cilium-cli"], "Manual test on a cluster with Cilium."),
    (["cilium", "multus-cni"], "Manual test on a cluster with Cilium and Multus."),
    # somebody has to do something, and nobody knows what
    ([], EN["untested"]["doNot"]), (None, EN["untested"]["doNot"])])
def test_what_a_person_has_to_test_has_a_name(page, untested, said):
    green_waits_less_than_a_day_for_the_lab(page)
    page.thursday_will("nothing", lab="green", person=True, untested=untested or ())
    page.promotion["lab"]["untested"] = untested
    page.make()
    assert page.kinds() == ["candidate-person"] and said in text_of(page)


@pytest.mark.parametrize("why", [
    None, "do it by hand", BY_COMMAND.replace("v2.8.1", "v2.8.2"), BY_COMMAND + "; rm -rf /",
    BY_COMMAND.replace("v2.8.1", "$(x)")])
def test_only_the_command_for_this_release_is_shown(page, why):
    green_waits_less_than_a_day_for_the_lab(page)
    page.thursday_will("nothing", lab="green", person=True, untested=["cilium"], why=why)
    page.make()
    assert "gh workflow" not in page.html and "<code>" not in page.html
    assert "with version v2.8.1 and without dry run" in text_of(page)


def test_a_decision_that_does_not_say_whether_it_needs_a_person_does(page):
    green_waits_less_than_a_day_for_the_lab(page)
    page.thursday_will("promote", lab="green")
    del page.promotion["lab"]["needsPerson"]
    page.make()
    assert page.kinds() == ["candidate-person"]


def test_another_red_check_comes_before_the_test_by_a_person(page):
    green_waits_less_than_a_day_for_the_lab(page)
    page.promotion = dict(MOVES_CILIUM, action="stay", red=["the check vm-sync is not green: x"])
    page.make()
    assert page.kinds() == ["stopped"]


@pytest.mark.parametrize("state", ["waiting", "running"])
def test_a_person_can_begin_before_the_lab_has_a_result(page, state):
    green_waits_less_than_a_day_for_the_lab(page)
    page.thursday_will("stay", SINCE, lab=state, untested=["cilium"])
    page.make()
    # it does not go on by itself to the end, so it is not green
    assert page.kinds() == ["candidate-lab-waits"]
    assert "A manual test on a cluster with Cilium is required too, and can take place now." in text_of(page)


@pytest.mark.parametrize("state", ["waiting", "running"])
@pytest.mark.parametrize("day", ["2026-12-22", "2026-12-25"])
@pytest.mark.parametrize("untested", [[], ["cilium"]])
def test_a_second_test_after_a_green_one_is_no_missing_result(page, state, day, untested):
    yellow_a_person_started_a_second_test(page)
    page.releases[-1]["publishedAt"] = day + "T06:00:00Z"
    page.promotion["lab"].update(state=state, untested=untested)
    page.issues = [an_issue("promotion", AGAIN)]    # told once
    page.make()
    # it ends by itself: GitHub drops a test that no lab takes
    assert page.kinds() == ["candidate-lab-again"] and page.state["answer"] == "look"
    item, text = page.item("candidate-lab-again"), text_of(page)
    assert "v2.8.1: second lab test pending" in text
    assert "The first lab test passed." in text and "without a lab result" not in text
    assert ("can take place now" in text) is bool(untested)
    assert {"name": "lab", "from": None, "result": "passed"} in item["tests"]
    assert item["link"] == WEB + "/actions/runs/502"


@pytest.mark.parametrize("other", ["waiting", "running"])
def test_a_second_test_does_not_hide_the_missing_one_with_cilium(page, other):
    yellow_a_person_started_a_second_test(page)
    mine = {"cni": "calico", "state": "waiting", "run": WEB + "/actions/runs/502"}
    for state, kinds in (("green", ["candidate-lab-again"]), (other, ["candidate-no-lab"])):
        page.promotion["lab"]["tests"] = [mine, {"cni": "cilium", "state": state, "run": None}]
        page.make()
        assert page.kinds() == kinds
        assert ("the first result counts" in text_of(page)) is (state == "green")


@pytest.mark.parametrize("red, green", [("cilium", "calico"), ("calico", "cilium")])
def test_a_red_test_is_not_hidden_by_a_later_green_one_with_the_other_network(page, red, green):
    page.runs["lab"].insert(0, a_lab_run("2026-12-25T10:00:00Z", "failure", "v2.8.0", "hop", number=1801, cni=red))
    page.make()
    assert "lab-release" in page.kinds()
    page.runs["lab"].insert(0, a_lab_run("2026-12-25T12:00:00Z", "success", "v2.8.0", "hop", number=1802, cni=green))
    page.make()
    assert "lab-release" in page.kinds() and page.item("lab-release")["link"].endswith("/1801")
    page.runs["lab"].insert(0, a_lab_run("2026-12-25T14:00:00Z", "success", "v2.8.0", "hop", number=1803, cni=red))
    page.make()
    assert "lab-release" not in page.kinds()


def test_a_red_test_with_cilium_stops_the_next_release_too(page):
    # without the word of the promotion
    page.a_published_patch()
    page.runs["lab"][:0] = [a_lab_run("2026-12-25T12:00:00Z", number=1802),
                            a_lab_run("2026-12-25T10:00:00Z", "failure", number=1801, cni="cilium")]
    page.make()
    assert page.kinds() == ["stopped"]


def test_a_second_test_does_not_hide_another_red_check(page):
    yellow_a_person_started_a_second_test(page)
    page.promotion["red"].append("the check vm-sync is not green: x")
    page.make()
    assert page.kinds() == ["stopped"]


@pytest.mark.parametrize("own", [None, "queued", "in_progress"])
def test_a_lab_that_works_on_it_is_told_by_the_promotion_too(page, own):
    green_waits_less_than_a_day_for_the_lab(page)
    page.thursday_will("stay", SINCE, lab="running", run=WEB + "/actions/runs/5")
    if own:
        page.runs["lab"].insert(0, dict(a_lab_run("2026-12-25T15:00:00Z", None), status=own))
    page.make()
    assert page.state["candidate"]["steps"][2] == {"step": "lab", "mark": "now"}
    assert "v2.8.1: lab test running" in text_of(page)


def test_a_release_that_needs_no_lab_is_not_kept_by_it(page):
    green_waits_less_than_a_day_for_the_lab(page)
    page.thursday_will("promote", lab="not-needed")
    page.make()
    assert page.kinds() == ["candidate-runs"]
    assert page.state["candidate"]["steps"][2]["mark"] == "not-needed"
    assert PROMISE + " 31 December" in text_of(page)


@pytest.mark.parametrize("lab", ["maybe", 1, {"state": "waiting"}])
def test_a_state_of_the_lab_that_nobody_knows_is_not_read(page, lab):
    green_waits_less_than_a_day_for_the_lab(page)
    page.thursday_will("promote", lab=lab)
    page.runs["lab"].insert(0, a_lab_run("2026-12-25T10:00:00Z", "failure"))
    page.make()
    assert page.kinds() == ["stopped"]


def test_what_the_promotion_says_of_another_release_does_not_count(page):
    green_waits_less_than_a_day_for_the_lab(page)
    page.thursday_will("stay", version="v2.8.2", lab="green")
    page.make()
    assert page.state["candidate"]["steps"][2]["mark"] == "waits-by-itself"


def test_a_decision_that_is_missing_is_said_while_it_waits_for_the_lab(page):
    green_waits_less_than_a_day_for_the_lab(page)
    page.missing.append("promotion")
    page.make()
    assert page.kinds() == ["candidate-runs", "not-known"]
    assert page.item("not-known")["data"]["facts"] == ["promotion"]


def test_a_job_that_only_a_branch_has_starts_no_test(page):
    # GitHub lists it as active: the branch of k4all#259 ran it before it was on main
    page.a_published_patch()
    page.only_on_a_branch.append("lab-candidate.yaml")
    page.make()
    assert page.kinds() == ["candidate-lab"]


def test_a_test_in_the_lab_that_nobody_starts_waits_for_a_person(page):
    green_waits_less_than_a_day_for_the_lab(page)
    page.off.append("lab-candidate")
    page.make()
    assert page.kinds() == ["candidate-lab"]


FAILED = ("the check lab is not green: the test failed (%s/actions/runs/1888). A test that failed "
          "never starts again by itself" % WEB)


@pytest.mark.parametrize("action, red, lab, own, kinds", [
    # a test with fewer computers has the same name: the promotion knows which one counts
    ("promote", [], "green", "failure", ["candidate-runs", "lab-extra"]),
    ("stay", [SINCE], "waiting", "failure", ["candidate-runs", "lab-extra"]),
    ("stay", [SINCE], "waiting", "success", ["candidate-runs"]),
    ("stay", [FAILED], "red", "success", ["stopped"]),
    ("stay", [FAILED], "red", "failure", ["stopped"]),
    ("nothing", [], "red", "success", ["stopped"]),
    # it could not look: what the page sees itself counts
    ("stay", ["could not check: x"], None, "failure", ["stopped"])])
def test_the_promotion_knows_which_test_in_the_lab_counts(page, action, red, lab, own, kinds):
    page.the_lab_starts_by_itself()
    page.a_published_patch()
    page.runs["lab"].insert(0, a_lab_run("2026-12-25T10:00:00Z", own))
    page.thursday_will(action, *red, lab=lab, run=WEB + "/actions/runs/1888")
    page.make()
    assert page.kinds() == kinds
    text = text_of(page)
    if action == "promote":
        assert PROMISE + " 31 December" in text
        assert "does not depend on this test" in text
    if lab == "red":
        assert page.item("stopped")["data"]["why"] == "lab"
        assert page.item("stopped")["link"] == WEB + "/actions/runs/1888"


def test_the_ticket_of_a_failed_test_in_the_lab_is_the_same_thing(page):
    green_waits_less_than_a_day_for_the_lab(page)
    page.runs["promotion"] = [a_run("2026-12-24", "failure")]
    page.issues = [an_issue("promotion", FAILED)]
    page.thursday_will("stay", FAILED, lab="red", run=WEB + "/actions/runs/1888")
    page.make()
    assert page.kinds() == ["stopped"]


def test_the_ticket_of_a_release_that_users_have_since_is_done(page):
    # somebody made it the newest by hand, and the next Thursday closes the ticket
    page.the_lab_starts_by_itself()
    page.the_patch_is_the_newest()
    page.runs["promotion"] = [a_run("2026-12-24", "failure")]
    page.issues = [an_issue("promotion", SINCE)]
    page.thursday_will("nothing", version=None)
    page.make()
    assert page.kinds() == ["answered"]
    page.missing.append("tags")
    page.make()
    assert "asked" in page.kinds("red")


def test_the_ticket_of_a_release_that_was_given_up_is_not_about_the_next_one(page):
    yellow_an_older_release_waits_too(page)
    page.the_lab_starts_by_itself()
    page.graph["clusterPatches"][0]["blocked"] = True
    page.runs["promotion"] = [a_run("2026-12-24", "failure")]
    page.issues = [an_issue("promotion", SINCE)]        # of v2.8.1, and v2.8.2 is built now
    page.thursday_will("nothing", version=None)
    page.make()
    assert page.kinds() == ["answered", "candidate-runs"]


def test_the_ticket_of_the_promotion_says_the_same_as_the_page(page):
    for change, kind in ((green_waits_less_than_a_day_for_the_lab, "candidate-runs"),
                         (yellow_waits_more_than_a_day_for_the_lab, "candidate-lab-waits"),
                         (orange_waits_three_days_for_the_lab, "candidate-no-lab")):
        status_page = Status(page.path / kind)
        change(status_page)
        status_page.runs["promotion"] = [a_run("2026-12-24", "failure")]
        status_page.issues = [an_issue("promotion", SINCE)]
        status_page.make()
        assert status_page.kinds() == [kind]


# --- the small ones -----------------------------------------------------------------------------------
def test_a_release_that_misses_the_next_thursday_is_no_missing_fact(page):
    yellow_misses_the_next_thursday(page)
    page.make()
    assert page.state["answer"] == "look"
    text = text_of(page)
    assert "less than a day old at the next promotion" in text
    assert "7 January 2027" in text and "could not be read" not in text
    # older than a day by then: nobody knows why
    page.releases[-1]["publishedAt"] = "2026-12-30T07:00:00Z"
    page.make()
    assert page.kinds() == ["candidate-not-known"]


def test_two_releases_on_their_way_are_both_on_the_page(page):
    yellow_an_older_release_waits_too(page)
    page.make()
    assert page.kinds() == ["candidate-overtaken", "candidate-runs"]
    assert page.state["candidate"]["version"] == "v2.8.2"
    data = page.item("candidate-overtaken")["data"]
    assert (data["version"], data["newer"]) == ("v2.8.1", "v2.8.2")
    page.graph["clusterPatches"][0]["blocked"] = True       # given up
    page.make()
    assert page.kinds() == ["candidate-runs"]
    del page.graph["clusterPatches"][0]["blocked"]
    page.releases = [each for each in page.releases if each["tagName"] != "v2.8.1"]
    page.make()         # its build never published it, so nobody waits for it
    assert page.kinds() == ["candidate-runs"]


def test_a_tag_that_waits_for_the_release_before_it_did_not_fail(page):
    yellow_a_newer_tag_waits_for_the_release_before_it(page)
    page.make()
    assert page.kinds() == ["candidate-next", "candidate-runs"]
    assert page.state["candidate"]["version"] == "v2.8.1"
    text = text_of(page)
    assert "v2.8.2 waits for v2.8.1" in text and PROMISE + " 31 December" in text
    assert "build failed" not in text and "superseded" not in text
    # and when v2.8.1 is Latest, a repeat of the failed jobs is what v2.8.2 needs
    for each in page.releases:
        each.update(isLatest=each["tagName"] == "v2.8.1", isPrerelease=False)
    page.make()
    assert page.kinds() == ["stopped"] and page.item("stopped")["data"]["version"] == "v2.8.2"
    assert "One repeat of the failed jobs" in text_of(page)


def test_of_two_tags_that_are_not_published_the_older_one_is_the_next_release(page):
    # only that one can be built: the build of v2.8.2 stopped for it
    page.a_patch()
    page.builds["v2.8.1"] = page.a_build(None, vm=None)
    a_second_patch(page)
    page.make()
    assert page.kinds() == ["candidate-next", "candidate-runs"]
    assert page.state["candidate"]["version"] == "v2.8.1"
    text = text_of(page)
    assert "v2.8.2 waits for v2.8.1" in text and "failed" not in text
    assert "After the promotion of v2.8.1, a repeat of the stopped build." in text
    # and when its build really failed, that is what the page says
    page.builds["v2.8.1"] = page.a_build("failure", fresh="failure")
    page.make()
    assert page.kinds() == ["candidate-next", "stopped"]
    data = page.item("stopped")["data"]
    assert (data["version"], data["why"]) == ("v2.8.1", "tests")
    text = text_of(page)
    assert "v2.8.1: tests failed" in text and "v2.8.2: build failed" not in text


@pytest.mark.parametrize("fail", [
    lambda page: published_tests_fail(page, "kind-e2e"), lambda page: red_the_lab_failed(page),
    lambda page: red_the_promotion_refuses(page)])
def test_a_tag_behind_a_release_that_failed_waits_for_no_promotion(page, fail):
    fail(page)
    a_second_patch(page)
    page.make()
    assert page.kinds() == ["candidate-next", "stopped"]
    text = text_of(page)
    assert "v2.8.2 waits for v2.8.1" in text and "After the promotion of v2.8.1" not in text
    assert ("The next step of v2.8.1 first. If v2.8.1 stays unused, v2.8.2 replaces it and needs a "
            "new tag.") in text


@pytest.mark.parametrize("later, said", [
    ("v2.9.1", "If v2.9.0 is withdrawn, the next release is v2.10.0, not v2.9.1."),
    ("v2.10.0", "If v2.9.0 stays unused, v2.10.0 replaces it and needs a new tag.")])
def test_only_the_next_minor_replaces_a_minor_that_failed(page, later, said):
    # what the build of the later one says (candidates.py)
    page.tags += ["v2.9.0", later]
    page.graph["releases"] += [{"version": "v2.9.0", "kind": "minor"},
                               {"version": later, "kind": "patch" if later == "v2.9.1" else "minor"}]
    page.builds["v2.9.0"] = page.a_build("failure", fresh="failure")
    page.make()
    assert page.kinds() == ["candidate-next", "stopped"]
    assert page.item("stopped")["data"]["version"] == "v2.9.0"
    text = text_of(page)
    assert "The next step of v2.9.0 first. " + said in text
    # while it goes on, both wait for its promotion
    page.builds["v2.9.0"] = page.a_build(None, vm=None)
    page.make()
    assert "After the promotion of v2.9.0, a repeat of the stopped build." in text_of(page)


def test_a_release_that_takes_the_one_before_it_over_is_the_next_one(page):
    page.a_published_patch()
    page.graph["clusterPatches"][0].update(blocked=True, takenOverBy="v2.8.2")
    a_second_patch(page, conclusion=None, vm=None)
    page.make()
    assert page.kinds() == ["candidate-runs"]
    assert page.state["candidate"]["version"] == "v2.8.2"


def test_a_minor_that_was_given_up_is_no_release_on_its_way(page):
    a_given_up_minor(page)
    page.make()
    assert page.kinds() == [] and page.state["candidate"]["version"] is None
    # it is in the list as a withdrawn one, and never the current one
    row = page.state["history"][0]
    assert (row["version"], row["kind"], row["withdrawn"]) == ("v2.9.0", "minor", True)
    assert "v2.9.0 25 December State Withdrawn Type Minor release" in text_of(page)
    assert page.state["latest"]["version"] == "v2.8.0"


def test_a_patch_of_the_stream_before_a_given_up_minor_is_the_next_release(page):
    a_given_up_minor(page)
    page.tags.append("v2.8.1")
    page.graph["releases"].append({"version": "v2.8.1", "kind": "patch"})
    page.builds["v2.8.1"] = page.a_build(None, vm=None)
    page.make()
    assert page.kinds() == ["candidate-runs"] and page.state["candidate"]["version"] == "v2.8.1"


def test_a_minor_that_was_given_up_is_not_the_next_release(page):
    a_given_up_minor(page)
    page.tags.append("v2.10.0")
    page.graph["releases"].append({"version": "v2.10.0", "kind": "minor"})
    page.builds["v2.10.0"] = page.a_build(None, vm=None)
    page.make()
    assert page.kinds() == ["candidate-runs"]
    assert page.state["candidate"]["version"] == "v2.10.0"


# --- the releases -------------------------------------------------------------------------
def test_the_last_releases(page):
    page.builds["v2.7.8"] = page.a_build(bot=True)
    page.make()
    assert page.state["latest"] == {"version": "v2.8.0", "date": "2026-12-24"}
    assert "v2.8.0 24 December Current release" in text_of(page)
    assert "Current release v2.8.0 Published 24 December" in overview(page)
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
    assert "Process Automatic" in text and "Process Manual" in text
    assert "1 component change Component From To Component Kubernetes From 1.36.7 To 1.36.8" in text


@pytest.mark.parametrize("kind, heading", [
    ("cluster", "cutting-a-cluster-patch"), ("patch", "how-releases-are-cut"),
    ("minor", "how-releases-are-cut")])
def test_the_steps_are_the_ones_of_this_kind_of_release(page, kind, heading):
    if kind == "cluster":
        orange_candidate_ready(page)
    else:
        page.graph["releases"].append({"version": "v2.8.1", "kind": kind})
        page.candidate = {"version": "v2.8.1", "step": "waiting", "lab": True, "stopped": None}
    page.make()
    link = page.item("candidate-ready")["link"]
    assert link.endswith("#" + heading) and is_a_heading(link)
    # it passed, so nobody is sent to the lab again
    text = text_of(page)
    assert "The lab test passed." in text and "Approval, which makes v2.8.1 the current" in text
    assert "Lab runs" not in text


def test_a_candidate_that_the_graph_does_not_have_is_not_promised(page):
    page.promotes_on_thursday()
    page.candidate = {"version": "v2.8.1", "step": "waiting", "lab": False, "stopped": None}
    page.make()
    assert page.kinds() == ["candidate-not-known"] and page.state["answer"] == "not-known"


def test_a_release_that_was_taken_back_is_told(page):
    orange_the_release_of_the_users_is_withdrawn(page)
    page.make()
    item = page.item("withdrawn")
    assert item["data"]["version"] == "v2.8.0" and is_a_heading(item["link"])
    assert page.state["history"][0]["withdrawn"] is True
    text = text_of(page)
    assert "Current release v2.8.0 withdrawn" in text and "A new release." in text


def test_a_release_that_was_taken_back_before_all_users_got_it_is_told(page):
    page.a_published_patch()
    page.graph["clusterPatches"][0]["blocked"] = True
    page.make()
    assert page.state["candidate"] == {"version": None}
    newest = page.state["history"][0]
    assert (newest["version"], newest["withdrawn"]) == ("v2.8.1", True)
    assert not page.state["history"][1]["withdrawn"]
    assert "State Withdrawn" in text_of(page)


def test_the_test_in_the_lab_is_with_the_release_when_a_run_names_it(page):
    page.runs["lab"].insert(0, a_lab_run("2026-12-25", version="v2.8.0", scenario="hop"))
    page.make()
    assert {"name": "lab", "from": None, "result": "passed"} in page.state["history"][0]["tests"]
    assert "lab" not in [test["name"] for test in page.state["history"][1]["tests"]]


def test_a_part_with_two_numbers_is_named_once(page):
    page.policy["velero"] = {"source": "helm:https://x.github.io/charts#velero", "line": "chart",
                             "releases": "github:x/charts", "pins": ["velero.version"]}
    page.policy["velero-server"] = {"source": "github:velero-io/velero",
                                    "pins": ["velero-server.version"]}
    for tag, chart, app in (("v2.8.0", "12.2.5", "v1.19.0"), ("v2.7.8", "12.2.4", "v1.18.0")):
        page.tag_pins[tag].update({"velero": chart, "velero-server": app})
    page.missing.append("upstream")
    page.make()
    text = text_of(page)
    assert "Velero From 1.18.0 (chart 12.2.4) To 1.19.0 (chart 12.2.5)" in text
    assert text.count("Velero") == 2        # once in each of the two releases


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
    assert "Type Component release, no restart" in text_of(page)


def test_the_unit_tests_of_a_release_are_one_test(page):
    # checks.yaml runs them in parts, and its last job has the word for all
    page.a_patch()
    page.releases[0]["isLatest"] = False
    page.releases.append(page.a_release("v2.8.1", "2026-12-25", latest=True))
    page.builds["v2.8.1"] = page.a_build(jobs=(
        "test / tests 1", "test / tests 2", "test / lint", "test / lint-and-test",
        "vm-sync / sync from v2.8.0"))
    page.make()
    assert [test["name"] for test in page.state["history"][0]["tests"]] == ["code", "sync"]


@pytest.mark.parametrize("conclusion, result", [(None, "running"), ("cancelled", "not-run")])
def test_the_unit_tests_of_a_build_run_until_its_end(page, conclusion, result):
    page.a_patch()
    page.releases[0]["isLatest"] = False
    page.releases.append(page.a_release("v2.8.1", "2026-12-25", latest=True))
    page.builds["v2.8.1"] = page.a_build(conclusion, jobs=("test / tests 1", "test / tests 2"), **{
        "tests 2": None})
    page.make()
    assert {"name": "code", "from": None, "result": result} in page.state["history"][0]["tests"]


def test_a_cluster_patch_without_its_own_test_says_so(page):
    page.a_patch()
    page.releases[0]["isLatest"] = False
    page.releases.append(page.a_release("v2.8.1", "2026-12-25", latest=True))
    page.builds["v2.8.1"] = page.a_build(jobs=("test / lint-and-test", "release"))
    page.make()
    assert [(test["name"], test["result"]) for test in page.state["history"][0]["tests"]] == [
        ("code", "passed"), ("sync", "not-run")]


@pytest.mark.parametrize("result", ["cancelled", "timed_out", "startup_failure"])
def test_a_job_that_was_stopped_did_not_pass(page, result):
    page.builds["v2.8.0"] = page.a_build("failure", fresh=result)
    page.make()
    assert {"name": "install", "from": None, "result": "failed"} in page.state["history"][0]["tests"]


def test_a_test_that_was_not_done_or_is_not_known_is_never_passed(page):
    page.builds["v2.8.0"] = page.a_build(jobs=("test / lint-and-test", "vm-test / fresh", "release"),
                                         fresh="failure")
    page.missing += ["builds/v2.7.8", "tags/v2.8.0"]
    page.make()
    minor, patch, _ = page.state["history"]
    assert [test["result"] for test in minor["tests"]] == ["passed", "failed", "not-run"]
    assert minor["changes"] is None and patch["tests"] is None and patch["by"] is None
    text = text_of(page)
    assert EN["changesNotKnown"] in text and "Validation Not available" in text


# --- the page of the releases -------------------------------------------------------------------
def releases_page(state):
    return status_html.pages(state, EN)["releases.html"]


def article(text, version):
    [found] = re.findall(r'<li [^>]*id="%s".*?(?=<li [^>]*id="v|</main>)' % re.escape(version),
                         text, re.S)
    return found


def test_a_release_shows_four_points_of_a_group_and_folds_the_others(page):
    page.make()
    release = page.state["history"][0]
    release["summary"] = "v2.8.0 is a minor release."
    release["highlights"] = [{"group": "new", "text": "Thing %d" % n} for n in range(6)] + [
        {"group": "fixed", "text": "Fault"}]
    found = article(releases_page(page.state), "v2.8.0")
    in_sight, _, folded = found.rpartition("<details")
    assert re.findall("Thing [0-9]", in_sight) == ["Thing %d" % n for n in range(4)]
    assert re.findall("Thing [0-9]", folded) == ["Thing 4", "Thing 5"]
    assert "Fault" in in_sight and "v2.8.0 is a minor release." in in_sight
    assert "1 component change and further points" in folded and EN["selection"] in in_sight
    assert "TopoLVM" in folded and "17.3.0" in folded and "17.3.1" in folded


def test_a_release_without_a_word_in_its_notes_is_there_too(page):
    page.make()
    for release in page.state["history"]:
        release.update(summary=None, highlights=[])
    text = releases_page(page.state)
    assert [article(text, each["version"]) for each in page.state["history"]]
    assert "None" not in text and 'class="highlights"' not in text
    assert EN["selection"] not in text


def test_all_changes_of_the_upcoming_release_are_on_its_page(page):
    page.a_published_patch()
    page.make()
    candidate = page.state["candidate"]
    candidate.update(summary="v2.8.1 is a patch.", highlights=[
        {"group": "fixed", "text": "A fault"}], changes=[
        {"name": "part-%d" % n, "from": "1.%d" % n, "to": "2.%d" % n, "package": False}
        for n in range(30)])
    found = article(releases_page(page.state), "v2.8.1")
    assert "v2.8.1 is a patch." in found and "A fault" in found and "30 component changes" in found
    for n in range(30):
        assert ">1.%d<" % n in found and ">2.%d<" % n in found


def test_what_the_notes_say_is_a_text_and_nothing_else(page):
    page.make()
    bad = '<img src=x onerror=alert(1)> [x](https://example.com) <a href="javascript:x">y</a>'
    page.state["history"][0].update(summary=bad, highlights=[{"group": "new", "text": bad}],
                                    changes=[{"name": bad, "from": bad, "to": bad, "package": False}])
    text = releases_page(page.state)
    parsed = Parsed(text)
    assert "img" not in parsed.tags and text.count("&lt;img src=x") == 5
    assert all(site.is_ours(link) or not re.match(r"\w+:", link) or link == "data:,"
               for link in parsed.links)


# --- what is in preparation (k4all#536) ----------------------------------------------------------
def preparation(page):
    """The words of the section."""
    [found] = re.findall(r'<section [^>]*id="preparation".*?</section>', page.files["releases.html"], re.S)
    return Parsed(found).text


def numbers(page, track):
    changes = page.state["inPreparation"][track]["changes"]
    return changes if changes is None else [each["number"] for each in changes]


def without_the_section(page):
    """All that the page says elsewhere."""
    state = {key: value for key, value in page.state.items() if key != "inPreparation"}
    return state, {name: re.sub(r'<section [^>]*id="preparation".*?</section>', "", text, flags=re.S)
                   for name, text in page.files.items()}


def test_a_cluster_change_waits_until_the_newest_release_has_it(page):
    page.a_published_patch()
    page.change(334, "cluster", "chore(pins): the first ones", tags=("v2.8.0", "v2.8.1"))
    page.change(435, "cluster", "fix(headlamp): the page of the candidate", tags=("v2.8.1",))
    page.change(510, "cluster", "fix(headlamp): the page that waits")
    page.make()
    assert numbers(page, "cluster") == [510] and numbers(page, "node") == []
    text = preparation(page)
    assert "The page that waits #510" in text and "the page of the candidate" not in text.lower()
    assert "Next component release Type Component release, no restart" in text
    assert "Next minor release" not in text


def test_the_highest_version_is_the_newest_release_whatever_its_day(page):
    page.change(435, "cluster", tags=("v2.8.0",))
    page.releases.append(page.a_release("v2.7.9", "2026-12-25"))
    page.tags.append("v2.7.9")
    page.make()
    assert numbers(page, "cluster") == []


def test_a_tag_that_is_not_published_has_nothing_yet(page):
    page.a_patch()
    page.change(435, "cluster", tags=("v2.8.1",))
    page.make()
    assert numbers(page, "cluster") == [435]


def test_node_changes_wait_until_the_commit_of_their_release_deletes_them(page):
    page.change(466, title="fix(installer): vg_data takes only an empty partition")
    page.change(495, title="fix(restore): a backup brings back the network")
    page.make()
    assert numbers(page, "node") == [495, 466] and numbers(page, "cluster") == []
    assert "Next system image Type System image, restart required" in preparation(page)
    # v2.8.1 is a node release: its commit is on main, and it is not published yet
    page.changes.clear()
    page.tags.append("v2.8.1")
    page.graph["releases"].append({"version": "v2.8.1", "kind": "patch"})
    page.change(520, title="fix(join): a later one")
    page.make()
    assert numbers(page, "node") == [520]
    page.changes.clear()        # git keeps no empty folder
    page.make()
    assert not (page.repo / "bootc/upgrade/changes").exists()
    assert numbers(page, "node") == [] and preparation(page).count(EN["preparation"]["none"]) == 2


def test_the_changes_of_a_release_that_was_stopped_wait_again(page):
    page.a_published_patch()
    page.change(435, "cluster", tags=("v2.8.1",))
    page.tag_pins["v2.8.0"]["traefik"] = "42.4.2"
    page.make()
    assert numbers(page, "cluster") == [] and page.state["inPreparation"]["cluster"]["merged"] == []
    page.graph["clusterPatches"][0]["blocked"] = True
    page.make()
    assert numbers(page, "cluster") == [435]
    assert [each["name"] for each in page.state["inPreparation"]["cluster"]["merged"]] == ["traefik"]


def test_a_minor_change_has_a_block_of_its_own(page):
    page.change(480, "minor", "feat(network)!: another contract")
    page.make()
    assert numbers(page, "minor") == [480] and numbers(page, "node") == []
    assert "Next minor release Type Minor release, restart required, mandatory step " \
        "Changes Another contract #480" in preparation(page)


@pytest.mark.parametrize("gone, unknown, known", [
    ("titles", ("cluster", "node", "minor"), ()), ("tags/v2.8.0", ("cluster",), ("node", "minor")),
    ("releases", ("cluster",), ("node", "minor"))])
def test_changes_that_could_not_be_read_are_not_none(page, gone, unknown, known):
    page.change(510, "cluster")
    page.change(466, "node")
    page.change(480, "minor")
    page.missing.append(gone)
    page.make()
    for track in unknown:
        assert numbers(page, track) is None
    for track in known:
        assert len(numbers(page, track)) == 1
    text = preparation(page)
    assert text.count("Changes Not available") == len(unknown)
    assert EN["preparation"]["none"] not in text


def test_without_the_release_that_is_the_newest_nobody_knows_what_waits(page):
    # the script finds the tag of a candidate in the list of the tags
    page.a_published_patch()
    page.change(510, "cluster")
    page.missing += ["tags", "tags/v2.8.1"]
    page.make()
    assert numbers(page, "cluster") is None
    assert "Changes Not available Components Not available" in preparation(page)


def test_without_the_list_of_releases_that_were_stopped_nobody_knows_the_newest(page):
    page.change(510, "cluster")
    page.write()
    write(page.repo / RELEASES, "[")
    page.write = lambda: None
    page.make()
    assert numbers(page, "cluster") is None


def test_without_that_release_the_new_versions_are_still_known(page):
    page.upstream("cert-manager", "v1.21.4", "2026-12-15")
    page.missing.append("tags/v2.8.0")
    page.make()
    text = preparation(page)
    assert "cert-manager" in text and EN["preparation"]["mergedNotKnown"] in text


def test_when_every_release_was_stopped_there_is_still_a_page(page):
    page.change(510, "cluster")
    for release in page.graph["releases"]:
        release["blocked"] = True
    page.make()
    assert numbers(page, "cluster") is None


def test_a_title_that_could_not_be_read_is_not_available(page):
    page.change(466, title=None)
    page.change(495, title="fix(restore): the network")
    page.make()
    assert "Changes The network #495 Not available #466" in " ".join(
        preparation(page).replace(": The network", "").split())


def test_a_fragment_that_cannot_be_read_may_be_in_any_release(page):
    page.change(466)
    page.write()
    write(page.repo / "bootc/upgrade/changes/470.yaml", "class: big\n")
    page.write = lambda: None
    page.make()
    assert numbers(page, "node") is numbers(page, "cluster") is None
    assert preparation(page).count("Changes Not available") == 3     # a minor too


@pytest.mark.parametrize("fact", ["titles", "tags/v2.8.0/fragments"])
@pytest.mark.parametrize("text", ["", "<html>", "{}", "null", "5", '"x"', '[{"x": 1}]', "[null]", '["x"]'])
def test_facts_of_what_is_in_preparation_that_cannot_be_read(page, fact, text):
    page.change(510, "cluster")
    page.make()
    before = without_the_section(page)
    (page.facts / (fact + ".json")).write_text(text)
    page.write = lambda: None
    page.make()
    assert numbers(page, "cluster") is None
    assert without_the_section(page) == before


def test_the_section_colours_nothing_and_changes_no_other_part(page):
    four_colours(page)
    page.make()
    before = without_the_section(page)
    page.change(510, "cluster")
    page.change(466, "node")
    page.make()
    assert without_the_section(page) == before
    page.missing.append("titles")
    page.make()
    assert without_the_section(page) == before


@pytest.mark.parametrize("count, listed, more", [(4, 4, None), (5, 5, None), (40, 40, None),
                                                 (41, 40, "1 more change is not listed."),
                                                 (55, 40, "15 more changes are not listed.")])
def test_many_changes(page, count, listed, more):
    for number in range(400, 400 + count):
        page.change(number, title="fix(x): thing %d" % number)
    page.make()
    node = page.state["inPreparation"]["node"]
    assert len(node["changes"]) == listed and node["more"] == count - listed
    assert numbers(page, "node")[0] == 399 + count      # the newest first
    text = preparation(page)
    assert (more or "listed") in text if more else "listed" not in text
    assert ("further change" in text) is (count > 4)
    if count > 4:
        assert ("1 further change" if count == 5 else "%d further changes" % (count - 4)) in text


@pytest.mark.parametrize("title, shown", [
    ("fix(installer): the chosen backup is copied", "The chosen backup is copied"),
    ("feat!: a thing", "A thing"), ("Fix(a, b)!:  two  spaces", "Two spaces"),
    ("no beginning: at all", "No beginning: at all"), ("feat(release): v2.8.2, a patch", "v2.8.2, a patch"),
    ("fix: k4all-upgrade says it", "k4all-upgrade says it"), ("fix: `x` is gone", "`x` is gone"),
    ('Revert "fix(x): y"', 'Revert "fix(x): y"'), ("fix(x): ", None), ("  ", None),
    ("docs: feat: twice", "Feat: twice"),
    ("fix: the node 192.168.1.4 and pve1.lan", "The node [removed] and [removed]"),
    ("fix: see https://evil.example/x", "See https://evil.example/x"),
    ("fix: a" + "b" * 900, "A" + "b" * 118 + "…"),
    ("fix: a " + "word " * 100, "A " + "word " * 22 + "word…")])
def test_the_title_of_a_change_is_a_short_text(page, title, shown):
    page.change(466, title=title)
    page.make()
    assert page.state["inPreparation"]["node"]["changes"] == [{"number": 466, "title": shown}]
    assert Parsed("<p>%s" % html.escape(shown or EN["notKnown"])).text in preparation(page)


def test_the_line_for_people_stands_in_place_of_the_title(page):
    line = "The installer no longer takes a data partition that is not empty: feat: 192.168.1.4 <b>."
    page.change(466, title="fix(installer): vg_data", lines='summary: "%s"\n' % line)
    page.change(467, title=None, lines='summary: "k: %s"\n' % ("word " * 30 + "end"))
    page.change(468, title="fix(x): the title")
    page.make()
    assert [each["title"] for each in page.state["inPreparation"]["node"]["changes"]] == [
        "The title", "k: " + "word " * 30 + "end", line.replace("192.168.1.4", "[removed]")]
    assert "that is not empty: feat: [removed] <b>. #466" in preparation(page)
    assert "b" not in Parsed(re.search(r'<section [^>]*id="preparation".*?</section>',
                                       page.files["releases.html"], re.S).group()).tags


def test_a_line_for_people_needs_no_title(page):
    page.missing.append("titles")
    page.change(466, lines="summary: The first.\n")
    page.make()
    assert page.state["inPreparation"]["node"] == {
        "changes": [{"number": 466, "title": "The first."}], "more": 0}
    page.change(467)            # nobody knows whether its title was asked for
    page.make()
    assert numbers(page, "node") is None


def test_a_line_for_people_is_there_when_its_title_was_not_asked_for(page):
    page.change(301, lines="summary: An old one.\n")
    page.change(302)
    for number in range(501, 541):
        page.change(number)
    page.make()
    assert numbers(page, "node") == [*range(540, 500, -1), 301]
    assert page.state["inPreparation"]["node"]["more"] == 1


def test_a_hidden_change_is_counted_and_not_named(page):
    page.change(466, title="fix(x): a hole", lines="summary: The hole.\nhideUntilRelease: true\n")
    page.make()
    assert page.state["inPreparation"]["node"] == {"changes": [], "more": 1}
    text = preparation(page)
    assert "Next system image Type System image, restart required Changes 1 more change is not listed." in text
    page.change(467, title="fix(x): another")
    page.change(468, "minor", lines="hideUntilRelease: true\n")
    page.change(469, "cluster", tags=("v2.8.0",), lines="hideUntilRelease: true\n")    # it is out
    page.make()
    preparing = page.state["inPreparation"]
    assert (numbers(page, "node"), preparing["node"]["more"]) == ([467], 1)
    assert preparing["minor"] == {"changes": [], "more": 1} and preparing["cluster"]["more"] == 0
    assert "Next minor release" in preparation(page)
    made = json.dumps(page.state) + page.html
    assert "466" not in made and "hole" not in made.lower()


def test_the_title_of_a_change_is_no_html(page):
    page.make()
    tags = set(Parsed(page.html).tags)
    page.change(466, title="fix: " + HOSTILE)
    page.make()
    parsed = Parsed(page.files["releases.html"])
    assert "alert(1)" in parsed.text and not {"img", "iframe"} & set(parsed.tags)
    assert parsed.tags.count("script") == 1 and set(parsed.tags) <= tags | {"ul", "li", "a", "span"}
    assert not [link for link in parsed.links if "javascript" in link]
    assert WEB + "/pull/466" in parsed.links


def test_the_versions_that_the_next_cluster_update_takes(page):
    page.upstream("cert-manager", "v1.21.4", "2026-12-15")          # the next run takes it
    page.upstream("traefik", "42.4.4", "2026-12-23", "v3.7.2")      # waits for its day
    page.upstream("cilium", "1.20.6", "2026-12-15")                 # and for a lab
    page.upstream("topolvm", "17.4.0", "2026-12-02", "0.43.0")
    page.hold("topolvm", "17.4.0", "2027-02-15")                    # on hold
    page.upstream("ceph", "v21.2.0", "2026-10-28")                  # a decision
    page.upstream("metrics-server", "v0.10.0", "2026-12-22")        # a decision, later
    page.upstream("kube-vip", "v1.3.2", "2026-12-10")               # always one
    page.upstream("kubernetes", "1.36.9", "2026-12-23")             # not of the cluster update
    page.upstream("k4all-operator", "v0.8.1", "2026-12-23")         # its day comes, and then a person
    page.make()
    found = page.state["inPreparation"]["cluster"]
    assert sorted((each["name"], each["kind"], each["counts"]) for each in found["updates"]) == [
        ("cert-manager", "next-update", None), ("cilium", "needs-lab", None),
        ("traefik", "too-new", "2026-12-31")]
    text = preparation(page)
    assert "Traefik" in text and "Too new until 31 December" in text and "cert-manager" in text
    for name in ("TopoLVM", "Ceph", "metrics-server", "kube-vip", "Kubernetes", "k4all operator"):
        assert name not in text


def test_the_versions_that_are_on_main_and_in_no_release(page):
    page.merge("2026-12-16", metrics_server="v0.9.2", kubernetes="1.36.9")
    page.make()
    assert page.state["inPreparation"]["cluster"]["merged"] == [
        {"name": "metrics-server", "from": "v0.9.1", "to": "v0.9.2", "package": False}]
    assert re.search(r"metrics-server From 0\.9\.1 To 0\.9\.2 State Ready", preparation(page))
    # the release that is on its way has it
    page.a_published_patch()
    page.make()
    assert page.state["inPreparation"]["cluster"]["merged"] == []
    assert EN["noUpdates"] in preparation(page)


def test_a_version_that_main_never_had_does_not_go_back(page):
    page.tag_pins["v2.8.0"] = dict(PINS, traefik="42.5.0")      # a release that was made elsewhere
    page.make()
    assert page.state["inPreparation"]["cluster"]["merged"] == []
    # main had it, and took it back
    page.merged = [("2026-12-20", dict(PINS)), ("2026-12-18", dict(PINS, traefik="42.5.0"))]
    page.make()
    assert [each["to"] for each in page.state["inPreparation"]["cluster"]["merged"]] == [PINS["traefik"]]


def test_versions_that_could_not_be_read_are_not_none(page):
    page.missing.append("upstream")
    page.make()
    assert page.state["inPreparation"]["cluster"]["updates"] is None
    assert EN["updatesNotKnown"] in preparation(page) and EN["noUpdates"] not in preparation(page)
    # what is merged is known all the same
    page.merge("2026-12-16", metrics_server="v0.9.2")
    page.make()
    assert "metrics-server" in preparation(page) and EN["updatesNotKnown"] in preparation(page)


def test_a_source_that_could_not_be_read_is_named_there_too(page):
    yellow_update_not_checked(page)
    page.make()
    assert page.state["inPreparation"]["cluster"]["unread"] == ["cert-manager"]
    assert "Versions of cert-manager not available" in preparation(page)
    assert EN["noUpdates"] not in preparation(page)


def test_the_day_is_the_one_of_the_job_that_prepares_it(page):
    page.make()
    following = page.machine("cluster")["next"]
    assert page.state["inPreparation"]["cluster"]["nextRun"] == following == "2027-01-11"
    text = preparation(page)
    assert "Next preparation Monday 11 January 2027" in text and text.count("Next preparation") == 1
    page.off.append("cluster-track")
    page.make()
    assert "Next preparation –" in preparation(page)


def what_the_track_says():
    """{kind: the reason in the words of the programs that write the plan of the cluster track}."""
    now, day = datetime.datetime(2027, 1, 4, 10), "2027-01-04T09:00:00Z"
    pull = {"number": 523, "author": "x", "headRef": "release/v2.8.3", "sameRepo": True, "created": day,
            "permission": "admin"}
    node = classifier._held_by(classifier.Change("#466", 466, "x", day, [], []), "node", None)
    doc = {"givenUp": [{"version": "v2.9.0", "date": "2027-01-03", "wasLatest": False, "reason": "x"}]}
    return {
        "release": cut.held(in_flight.Release("v2.8.3", False, day), "v2.8.2", []),
        "taken-back": cut.held(in_flight.Release("v2.8.3", False, day), "v2.8.2", ["v2.8.3"]),
        "rehearsal": in_flight.rehearsals({"v2.8.2": day, "v2.9.0-rc.1": day}, now)[0].why,
        "draft": in_flight.drafts("v2.8.2", ["v2.8.3"], {"v2.8.3": day}, now)[0].why,
        "tag": in_flight.entry("v2.8.3", False, day, now).why,
        "pull-request": in_flight.pulls("v2.8.2", [], [(pull, ["v2.8.3"])], now)[0][0].why,
        "asked-for": take_now.holding([(dict(pull, author=classifier.RELEASE_BOT, headRef=take_now.BRANCH),
                                        None)], now)[0].why,
        "branch": in_flight.branches("v2.8.2", ["release/v2.8.3"], [], {"release/v2.8.3": day}, now)[0].why,
        "node-change": cut._for_another_class(node, now).why,
        "next-minor": cut._after_a_given_up_minor(
            doc, "v2.9.0", classifier.waits_for_a_minor({"gaveUp": "v2.9.0"}), now).why}


def test_the_page_says_what_the_cluster_track_waits_for(page):
    said = what_the_track_says()
    assert list(said) == [kind for kind, _ in status.WAITS]
    for kinds in [[kind] for kind in said] + [["branch", "pull-request"], []]:
        page.cluster_waits = {"day": "2027-01-04", "action": "wait" if kinds else "tag",
                              "waits": [said[kind] for kind in kinds]}
        page.make()
        assert page.state["inPreparation"]["cluster"]["waits"] == {"day": "2027-01-04", "for": kinds}
        sentences = " ".join(EN["preparation"]["waitsFor"][kind] for kind in kinds or ["nothing"])
        assert "Waits for %s As of 4 January 2027." % sentences in preparation(page)
    assert EN["preparation"]["waitsFor"]["pull-request"] == "A prepared release that is not approved yet."


def test_a_red_run_of_the_track_waits_for_its_finding(page):
    page.cluster_waits.update(action="stop", waits=["something else"])
    page.make()
    assert "Waits for The problem that the last update preparation found. As of 14 December" in preparation(page)


@pytest.mark.parametrize("doc", [
    None, "null", {}, {"day": "2027-01-04", "action": "wait", "waits": ["a reason that nobody knows"]},
    {"day": "<b>", "action": "nothing", "waits": []}])
def test_what_the_track_waits_for_is_not_available(page, doc):
    page.make()
    before = page.state
    page.cluster_waits = doc
    page.make()
    assert "Waits for Not available" in preparation(page)
    # a preview: nothing else on the page changes for it
    assert page.state["inPreparation"]["cluster"].pop("waits") is None
    before["inPreparation"]["cluster"].pop("waits")
    assert page.state == before


def test_the_section_is_above_the_upcoming_release_and_as_deep_as_it(page):
    page.a_published_patch()
    page.make()
    text = page.files["releases.html"]
    assert text.index('id="preparation"') < text.index('id="v2.8.1"') < text.index('id="v2.8.0"')
    assert re.search(r'id="preparation"[^>]*><h3>In preparation</h3>', text)
    assert page.state["format"] == 1


def test_the_state_of_what_is_in_preparation_has_no_sentence(page):
    page.change(510, "cluster", "fix: a title")
    page.upstream("cert-manager", "v1.21.4", "2026-12-23")
    page.make()
    text = json.dumps(page.state["inPreparation"]).replace("A title", "")
    assert not re.search(r"[a-zA-Z]+ [a-zA-Z]+", text)


# --- what is not known is not said ----------------------------------------------------------------
@pytest.mark.parametrize("scenario, kind", [
    (yellow_update_not_checked, "updates-not-known"),
    (red_update_not_checked_for_long, "updates-not-known-long")])
@pytest.mark.parametrize("others", [False, True])
def test_the_components_name_the_ones_that_nobody_could_look_up(page, scenario, kind, others):
    scenario(page)
    if others:
        orange_decision(page)
    page.make()
    assert kind in page.kinds()
    text = Parsed(page.files["components.html"]).text
    assert "Versions of cert-manager not available" in text and EN["noUpdates"] not in text
    assert ("Traefik" in text) is others


def test_a_lab_result_that_nobody_can_assign_is_not_denied(page):
    # a run that passed, with a name that says nothing of its release
    orange_nobody_knows_of_a_lab(page)
    page.runs["lab"].insert(0, dict(a_lab_run("2026-12-25T15:00:00Z"), test=None))
    page.make()
    text = overview(page)
    assert page.kinds() == ["candidate-lab"]
    assert "v2.8.1: lab result not available" in text
    assert "A lab run that names no release cannot be assigned to this version." in text
    assert "No lab test" not in page.html and "on record" not in page.html


@pytest.mark.parametrize("why, word", [
    ("build", "Failed"), ("tests", "Failed"), ("lab", "Failed"), ("slow", "Overdue"),
    ("no-lab", "Blocked"), ("held", "Blocked"), ("publish", "Blocked"),
    ("published-tests", "Blocked"), ("refused-download", "Blocked"), ("unknown", "Blocked"),
    ("restore-missing", "Blocked"), ("restore-failed", "Blocked")])
def test_a_step_failed_only_when_it_was_done(page, why, word):
    page.a_patch()
    page.candidate = {"version": "v2.8.1", "step": "building", "lab": True, "stopped": "build"}
    page.make()
    page.state["candidate"]["stopped"] = why
    text = status_html.pages(page.state, EN)["index.html"]
    [here] = re.findall(r'<li class="stop here">.*?<span>([^<]*)</span>', text)
    assert here == word


def test_a_withdrawn_current_release_says_so_in_its_place(page):
    orange_the_release_of_the_users_is_withdrawn(page)
    red_late(page)      # and something else comes first
    page.make()
    [now] = re.findall(r'<section class="now">.*?</section>', page.files["index.html"], re.S)
    assert "<b>Withdrawn</b>" in now


@pytest.mark.parametrize("result, colour, word", [
    ("fine", "green", "Passed"), ("fine", "red", "Problem , last run passed"),
    ("fine", "yellow", "Notice , last run passed"), ("failed", "red", "Failed")])
def test_the_sign_and_the_word_of_a_job_agree(page, result, colour, word):
    page.make()
    machine = page.state["machines"][-1]
    machine.update(result=result, colour=colour, running=False, unfinished=None)
    text = status_html.pages(page.state, EN)["automation.html"]
    row = text[text.index("<b>%s</b>" % EN["machines"][machine["key"]][0]):].partition("</tr>")[0]
    assert 'class="sign %s"' % colour in row and word in Parsed(row).text
    assert colour == "green" or "<b>Passed</b>" not in row


def test_the_current_release_names_the_lab_when_its_result_is_not_known(page):
    page.make()
    assert "Not available : Lab test" in overview(page)
    page.runs["lab"].insert(0, a_lab_run("2026-12-25", version="v2.8.0", scenario="hop"))
    page.make()
    assert "Not available : Lab test" not in overview(page)


@pytest.mark.parametrize("scenario", [yellow_needs_the_lab, yellow_asks_soon, yellow_hold_ends])
def test_a_notice_about_an_update_is_on_the_first_page_too(page, scenario):
    scenario(page)
    page.make()
    text = overview(page)
    assert "1 notice " in text and "Notices" in text


def test_a_lab_that_works_does_not_wait_for_one(page):
    green_waits_less_than_a_day_for_the_lab(page)
    page.releases[-1]["publishedAt"] = "2026-12-23T06:00:00Z"
    page.runs["lab"].insert(0, dict(a_lab_run("2026-12-25T15:00:00Z", None), status="in_progress"))
    page.make()
    text = overview(page)
    assert page.kinds() == ["candidate-lab-waits"] and "v2.8.1: lab test running" in text
    assert EN["noResult"]["waits"] not in text and "waits for a lab" not in text


def test_the_releases_say_that_the_next_one_is_not_known(page):
    page.missing += ["tags"]
    page.make()
    assert page.state["candidate"] is None
    assert EN["upcomingNotKnown"] in Parsed(page.files["releases.html"]).text


def test_a_phone_shows_the_label_of_each_fact():
    assert "dt{position:absolute" not in site.STYLE.replace("\n", "")


# --- the page in a browser ----------------------------------------------------------------------
def test_each_example_shows_what_its_name_says(page):
    colours = {}
    for scenario in SCENARIOS:
        example = type(page)(page.repo.parent / scenario.__name__)
        scenario(example)
        example.make()
        colours[scenario.__name__] = example.state["colour"]
    # the last one was all well when it was made
    assert colours == {"all_green": "green", "four_colours": "red", "stopped_in_the_lab": "red",
                       "too_old": "green"}


# Words that only who works on the release automation knows.
INTERNAL = re.compile(r"\b(track|planner|candidate|in[- ]line|out[- ]of[- ]line|dark|fragment"
                      r"|L[1-4]|hop|soak\w*|prerelease|verdict)\b", re.I)
# Who runs a cluster does not know how the repository works.
REPOSITORY = re.compile(r"\b(merge[sd]?|pin(s|ned)?|main( branch)?|branch(es)?|tagged|commits?)\b", re.I)
# The pages speak to nobody, and nobody speaks in them.
ADDRESS = re.compile(r"\b(you|your|yours|yourself|we|our|ours|us|me|my|I|somebody|nobody|person|"
                     r"people|users?)\b", re.I)


@pytest.mark.parametrize("scenario", SCENARIOS, ids=[each.__name__ for each in SCENARIOS])
def test_each_page_is_whole_and_needs_nothing_from_elsewhere(page, scenario):
    scenario(page)
    page.make()
    assert list(page.files) == list(status_html.PAGES) + ["history.html"] == list(EN["pages"])
    for text in page.files.values():
        parsed = Parsed(text)
        assert text.startswith("<!doctype html>\n<html lang=\"en\"")
        assert parsed.tags.count("h1") == 1 and parsed.tags.count("main") == 1
        assert "viewport" in text and len(text) < 150_000
        # nothing is loaded: no source, no import, no picture, and the font is in the page
        assert not {name for _, name, _ in parsed.attributes} & {"src", "srcset", "style", "action"}
        assert "@import" not in text
        assert re.findall(r"url\([^)]{0,22}", text) == ["url(data:font/woff2;base64"]
        assert not {"img", "iframe", "object", "embed", "form", "button", "base", "use"} & set(
            parsed.tags)
        assert not INTERNAL.search(parsed.text) and not re.search(r"\b[0-9a-f]{12,}\b", parsed.text)
        # a template that is not filled in. "None" is a word of the page, too
        assert not re.search(r"\{\w*\}|\bTrue\b|\bNone\b(?! in progress)", parsed.text)


def test_each_page_leads_to_the_others(page):
    page.make()
    for name, text in page.files.items():
        parsed = Parsed(text)
        assert [link for link in parsed.links if link in page.files][:5] == list(page.files)
        [current] = re.findall(r'<a href="([^"]*)" aria-current="page">', text)
        assert current == name


def test_the_licence_of_the_font_is_next_to_it():
    folder = os.path.dirname(site.FONT)
    with open(os.path.join(folder, "SofiaSans-OFL.txt"), encoding="utf-8") as fh:
        text = fh.read()
    assert "SIL OPEN FONT LICENSE Version 1.1" in text and "Sofia Sans" in text
    # without the file the pages still have a typeface
    assert "system-ui" in site.STYLE


def test_headings_go_down_one_at_a_time(page):
    four_colours(page)
    page.make()
    for text in page.files.values():
        levels = [int(tag[1]) for tag in Parsed(text).tags if re.fullmatch(r"h[1-6]", tag)]
        assert levels[0] == 1
        assert all(below - above <= 1 for above, below in zip(levels, levels[1:]))


# --- the words -----------------------------------------------------------------------------------
def sentences(value, path=()):
    """(where it is, a text) of everything in the dictionary that a page can show."""
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for key, each in value.items():
            yield from sentences(each, path + (key,))
    elif isinstance(value, (tuple, list)):
        for each in value:
            yield from sentences(each, path)


def test_the_texts_speak_to_nobody_and_ask_nothing():
    found = list(sentences(EN))
    assert len(found) > 400
    for path, text in found:
        words = re.sub(r"\{\w*\}", "", text)
        assert not ADDRESS.search(words), (path, text)
        assert "?" not in words and "!" not in words, (path, text)
        # the address of a link is no text of the page
        assert path[0] == "links" or not INTERNAL.search(words), (path, text)


def test_a_title_a_state_and_a_label_have_no_word_of_the_repository():
    kinds = EN["kinds"]
    found = [text for each in (
        [kind["title"] for kind in kinds.values()], [kind.get("state", ()) for kind in kinds.values()],
        [label for kind in kinds.values() for label, _ in kind.get("facts", ())],
        EN["parts"], EN["systemTitle"], [title for title, _, _ in EN["stopped"].values()], EN["stepNow"],
        EN["counts"], EN["headings"], EN["columns"], EN["preparation"], EN["releaseKinds"], EN["facts"],
        [name for name, _ in EN["machines"].values()], [title for title, _ in EN["history"]["events"].values()])
             for _, text in sentences(each)]
    assert len(found) > 200
    for text in found:
        assert not REPOSITORY.search(re.sub(r"\{\w*\}", "", text)), text


def test_a_state_is_one_of_the_fixed_words():
    words = {"colours": list(EN["colours"].values()),
             "results": [word for word, _ in EN["results"].values()],
             "marks": [word for _, word in EN["marks"].values()],
             "testResults": [word for _, word in EN["testResults"].values()],
             "kinds": [kind["state"][0] for kind in EN["kinds"].values() if "state" in kind],
             "parts": [word for word, _ in EN["parts"].values()],
             "others": [EN["notKnown"], EN["withdrawn"]]}
    for where, given in words.items():
        assert set(given) <= set(status_texts.STATES), where
    # the overview counts the updates by their state
    assert set(EN["countsByState"]) == set(words["kinds"] + words["parts"])
    # and each of them is in use
    assert set(status_texts.STATES) == {word for given in words.values() for word in given}


# --- the signs -----------------------------------------------------------------------------------
def test_a_colour_is_never_the_only_sign(page):
    four_colours(page)
    page.make()
    for colour in ("red", "orange", "yellow"):
        # each thing has its sign and, for who hears the page, its word
        for found in re.findall(r'<h3><svg [^>]*class="sign %s".*?</h3>' % colour, page.html):
            assert EN["colours"][colour] + ": " in found
        assert 'class="sign %s"' % colour in page.html
    outlines = [site.SIGNS[colour][0] for colour in status.COLOURS]
    assert len(set(outlines)) == len({site.SIGNS[colour][1] for colour in status.COLOURS}) == 4
    # in a table the word is next to it
    for sign, words in re.findall(r'class="state"><svg [^>]*class="sign (\w+)".*?</svg><span>(.*?)</span>',
                                  page.html):
        assert re.match(r"<b>[A-Z][a-z ]+</b>", words), sign


def test_a_sign_is_not_read_aloud(page):
    four_colours(page)
    page.make()
    signs = re.findall(r"<svg [^>]*>", page.html)
    assert signs and all('aria-hidden="true"' in each for each in signs)


@pytest.mark.parametrize("step, mark, sign", [
    ("building", "now", "running live"), ("lab", "now", "running live")])
def test_the_line_shows_where_the_release_is(page, step, mark, sign):
    page.a_patch()
    page.candidate = {"version": "v2.8.1", "step": step, "lab": True, "stopped": None}
    page.make()
    here = re.findall(r'<li class="stop here"><svg [^>]*class="sign ([^"]*)".*?<b>([^<]*)</b> '
                      r"<span>([^<]*)</span>", page.files["index.html"])
    name = {"building": "Build", "lab": "Lab test"}[step]
    assert here == [(sign, name, EN["marks"][mark][1])]


# --- a page that a program cannot change --------------------------------------------------------
def policy_of(text):
    [content] = [value for tag, name, value in Parsed(text).attributes
                 if tag == "meta" and name == "content" and "default-src" in value]
    return dict(rule.strip().split(" ", 1) for rule in content.split(";"))


def test_only_the_pages_own_script_and_style_may_run(page):
    page.make()
    for text in page.files.values():
        rules = policy_of(text)
        assert rules["default-src"] == "'none'"
        assert rules["base-uri"] == rules["form-action"] == "'none'"
        assert rules["font-src"] == rules["img-src"] == "data:"
        assert set(rules) == {"default-src", "script-src", "style-src", "img-src", "font-src",
                              "base-uri", "form-action"}
        for name, tag in (("script-src", "script"), ("style-src", "style")):
            [inside] = re.findall(r"<%s>(.*?)</%s>" % (tag, tag), text, re.S)
            digest = base64.b64encode(hashlib.sha256(inside.encode()).digest()).decode()
            assert rules[name] == "'sha256-%s'" % digest
        # the policy is there before anything it is about
        assert text.index("Content-Security-Policy") < text.index("<style>")
        assert not [name for _, name, _ in Parsed(text).attributes if name.startswith("on")]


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
    assert parsed.tags.count("script") == len(page.files)
    assert not [name for _, name, _ in parsed.attributes if name.startswith("on")]
    own = {*page.files, *page.more, "data:,", *AROUND, "index.html#upcoming"}
    assert all(site.is_ours(link) or link in own or link.startswith("#") or link.startswith("https://docs.ceph.com/")
               or re.match(r"https://github\.com/(traefik|topolvm|cert-manager|kube-vip)/", link)
               for link in parsed.links), parsed.links
    assert "evil.example" not in " ".join(parsed.links)
    json.loads(json.dumps(page.state))


def test_a_text_from_outside_is_short_and_goes_in_one_direction(page):
    page.hold("topolvm", "17.4.0", "2027-02-15", "a\u202e\u2066\x07\x9b" + "b" * 20_000)
    page.upstream("topolvm", "17.4.0", "2026-12-02", "0.43.0" + "9" * 20_000)
    page.a_pull(title="c" * 20_000)
    page.make()
    # without the style, which has the font in it
    assert len(re.sub(r"<style>.*?</style>", "", page.html, flags=re.S)) < 4 * 30_000
    for made in (page.html, json.dumps(page.state, ensure_ascii=False)):
        assert not re.search("[\u202a-\u202e\u2066-\u2069\x07\x9b]", made)
        for letter in "bc9":
            assert letter * (status.TEXT_LIMIT + 1) not in made
    # a letter that nobody sees hides no name
    assert site.without_secrets("pve1\u200b.lan") == site.REMOVED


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
const root = node({attributes: {"data-made": input.made, "data-old": input.old}});
class FakeDate extends Date { static now() { return Date.parse(input.now); } }
const page = {title: "before", documentElement: root, getElementById: (id) => nodes[id]};
vm.runInNewContext(input.script, {Date: FakeDate, setInterval() {}, document: page});
nodes.title = {textContent: page.title};
console.log(JSON.stringify({root: root.className, nodes}));
"""


def after(page, hours, made=None, file="index.html"):
    """What the script did to a page when it is ``hours`` old."""
    text = page.files[file]
    parsed = Parsed(text)
    [script] = re.findall(r"<script>(.*?)</script>", text, re.S)
    nodes = {}
    for found in re.finditer(r'<(\w+)([^>]*) id="([\w-]+)"([^>]*)>', text):
        attributes = dict(re.findall(r'([\w-]+)="([^"]*)"', found.group(2) + found.group(4)))
        nodes[found.group(3)] = {name: html.unescape(value) for name, value in attributes.items()}
    now = status.read_time(page.state["made"]) + datetime.timedelta(hours=hours)
    [given] = [value for tag, name, value in parsed.attributes if name == "data-made"]
    [old] = [value for tag, name, value in parsed.attributes
             if (tag, name) == ("html", "data-old")]
    proc = subprocess.run(["node", "-e", DOM], capture_output=True, text=True, check=False,
                          input=json.dumps({"script": script, "nodes": nodes, "made": made or given,
                                            "old": old,
                                            "now": now.isoformat()}))
    assert proc.returncode == 0, proc.stderr
    done = json.loads(proc.stdout)
    return done["root"], done["nodes"]


def test_a_page_of_today_is_not_old(page):
    page.make()
    for hours in (0, 13, 26):
        root, nodes = after(page, hours)
        assert root == "" and nodes["old"]["hidden"] is True and nodes["answer"]["textContent"] == ""
    assert nodes["age"]["textContent"] == "(26 h ago)"
    assert after(page, 0.5)[1]["age"]["textContent"] == EN["ageNew"]


@pytest.mark.parametrize("hours", [26.1, 80, 24 * 400])
def test_a_page_that_is_too_old_says_so_and_no_longer_that_all_is_well(page, hours):
    page.make()
    root, nodes = after(page, hours)
    assert root == "old" and nodes["old"]["hidden"] is False
    assert nodes["answer"]["textContent"] == EN["oldAnswer"]
    # the tab must not go on saying that all is well
    assert nodes["title"]["textContent"] == EN["site"] + ": " + EN["oldAnswer"]
    assert after(page, 80)[1]["age"]["textContent"] == "(3 days ago)"


def test_each_page_says_that_it_is_too_old(page):
    page.make()
    for file in page.files:
        root, nodes = after(page, 80, file=file)
        assert root == "old" and nodes["old"]["hidden"] is False
        assert nodes["title"]["textContent"] == EN["site"] + ": " + EN["oldAnswer"]


@pytest.mark.parametrize("hours, wrong", [(-0.5, False), (-1.5, True), (-24 * 365, True)])
def test_a_clock_that_is_behind_hides_no_old_page(page, hours, wrong):
    root, nodes = after(page.make(), hours)
    assert root == "" and nodes["title"]["textContent"] == "before"
    assert nodes["age"]["textContent"] == (EN["wrongClock"] if wrong else EN["ageNew"])


def test_a_page_whose_age_cannot_be_read_is_old(page):
    assert after(page.make(), 0, made="x")[0] == "old"


def test_without_a_script_the_time_is_still_there(page):
    page.make()
    assert page.state["made"] == NOW and page.state["oldAfterHours"] == 26
    for text in page.files.values():
        assert "Updated 25 December 2026, 17:00 UTC" in Parsed(text).text
        # near the top, what a page without a script cannot say by itself
        [note] = re.findall(r"<noscript>(.*?)</noscript>", text)
        assert EN["madeNote"] in html.unescape(note)
        assert text.index("<noscript>") < text.index("<main>")
        assert re.search(r'<div [^>]*id="old"[^>]* hidden', text)     # until the script looks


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


# --- the shell ------------------------------------------------------------------------------------
def test_another_page_gets_the_same_shell():
    made = status.read_time(NOW)
    pages = (("index.html", "Today"), ("history.html", "History"))
    text = site.page(EN, made, "History", [site.tag("h2", "<b>")], pages, "history.html")
    parsed = Parsed(text)
    assert [link for link in parsed.links if link.endswith(".html")] == ["index.html", "history.html"]
    assert ("a", "aria-current", "page") in parsed.attributes
    assert "&lt;b&gt;" in text and policy_of(text)["default-src"] == "'none'"
    assert 'id="old"' in text and "Updated 25 December 2026" in parsed.text
    # with one page there is nothing to choose
    assert 'aria-label="Pages"' in text and 'aria-label="Pages"' not in site.page(EN, made, "History", [], pages[:1], "index.html")


# --- the facts ----------------------------------------------------------------------------------------------------------
def open_from(branch, login="k4all-release-bot[bot]", fork="gpillon/k4all"):
    """An open pull request in GitHub's list. fork: where its branch is, None when that is gone."""
    return {"number": 401, "title": "t", "user": {"login": login},
            "base": {"ref": "main", "repo": {"full_name": "gpillon/k4all"}},
            "head": {"sha": "a" * 40, "ref": branch, "repo": fork and {"full_name": fork}}}


FAKE_API = r"""#!/usr/bin/env python3
import json, os, sys
path = sys.argv[-1]
with open(os.environ["GH_LOG"], "a") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\n")
if os.environ.get("GH_HANGS") and os.environ["GH_HANGS"] in path:
    import time
    time.sleep(600)
for word, answer in json.loads(os.environ["GH_ANSWERS"]).items():
    if word in path:
        if answer is None:
            print("HTTP/2.0 404 Not Found\n\n{}")
            sys.exit(1)
        if path.endswith("/zip"):
            import io, zipfile
            packed = io.BytesIO()
            with zipfile.ZipFile(packed, "w") as fh:
                fh.writestr("index.html", "<b>")
                for name, content in answer["zip"].items():
                    fh.writestr(name, json.dumps(content))
            sys.stdout.buffer.write(packed.getvalue())
            sys.exit(0)
        print(("HTTP/2.0 200 OK\n\n" if "--include" in sys.argv else "") + json.dumps(answer))
        sys.exit(0)
print("HTTP/2.0 404 Not Found\n\n{}")
sys.exit(1)
"""


def a_row(number, day, conclusion="success", event="schedule", branch="main"):
    return dict(a_run(day, conclusion, event, number), head_branch=branch, secret="x",
                display_title="Lab: sync of v2.8.1, broken on purpose: wrong-sha256", actor={"login": "k4all-release-bot[bot]", "type": "Bot"})


ANSWERS = {
    "/releases/latest": {"tag_name": "v2.8.0"},
    "/releases?": [{"tag_name": "v2.8.0", "draft": False, "prerelease": False, "body": "long",
                    "published_at": "2026-12-24T17:49:47Z", "updated_at": "2026-12-24T23:16:09Z"},
                   {"tag_name": "v2.7.8", "draft": False, "prerelease": False,
                    "published_at": "2026-12-24T00:41:50Z"}],
    "/git/matching-refs/tags/v": [{"ref": "refs/tags/v2.7.8"}, {"ref": "refs/tags/v2.8.0"}],
    "build.yaml/runs": {"workflow_runs": [dict(a_row(9, "2026-12-24", branch="v2.8.0"),
                                               run_started_at="2026-12-24T07:00:00Z")]},
    "status-page.yaml/runs": {"workflow_runs": [
        a_row(5, "2026-12-25", event="pull_request"), a_row(6, "2026-12-25", "failure"),
        a_row(8, "2026-12-24", event="workflow_run")]},
    "release-watch.yaml/runs?branch=main&status=completed": {"workflow_runs": [
        a_row(5, "2026-12-25", event="pull_request"), a_row(6, "2026-12-25", "cancelled"),
        a_row(7, "2026-12-20", "failure")]},
    "/actions/runs/7/artifacts?name=watch-verdict": {"artifacts": [
        {"id": 69, "expired": True}, {"id": 70, "expired": False}]},
    "/actions/artifacts/70/zip": {"zip": {"verdict.json": {"track": "watch", "red": True, "sections": [
        {"title": "Other", "red": ["pve1"], "lines": ["pve1"]},
        {"title": "Security advisories", "red": ["x"], "lines": ["a line"]}]}}},
    "lab.yaml/runs": {"workflow_runs": [
        dict(a_row(1, "2026-12-20")), dict(a_row(2, "2026-12-20", "failure"), display_title=(
            "Lab: sync of v2.8.1")),
        dict(a_row(3, "2026-12-20", "failure"), display_title="Lab: hop of the newest release"),
        dict(a_row(4, "2026-12-20", "failure"), display_title="Lab: hop of the newest release"),
        a_row(13, "2026-12-20", "failure")]},
    "/actions/runs/2/jobs": {"jobs": [
        {"name": "Release", "labels": ["ubuntu-24.04"], "runner_name": "GitHub Actions 1"},
        {"name": "sync", "labels": ["self-hosted", "k4all-lab"], "runner_name": "pve1"}]},
    "/actions/runs/3/jobs": {"jobs": [
        {"name": "Release", "labels": ["ubuntu-24.04"], "runner_name": "GitHub Actions 1"},
        {"name": "matrix.hop.name", "labels": ["self-hosted", "k4all-lab"], "runner_name": None}]},
    "/actions/runs/8/artifacts": {"artifacts": [{"id": 80, "expired": False, "name": "status-page"}]},
    "/actions/artifacts/80/zip": {"zip": {"index.html": "<b>", "status.json": {
        "format": 1, "answer": "nothing", "unread": {"update:ceph": "2026-12-24T04:23:00Z"}}}},
    "/actions/runs/9/jobs": {"jobs": [{"name": "vm-test / fresh", "status": "completed",
                                       "conclusion": "success", "runner_name": "pve1.lan"}]},
    "/runs?": {"workflow_runs": [a_row(1, "2026-12-20")]},
    "/actions/workflows?": {"workflows": [{"path": ".github/workflows/lab.yaml", "state": "active",
                                           "name": "Lab"}]},
    "/issues?": [{"number": 289, "title": "t", "body": "b", "user": {"login": "github-actions[bot]"}},
                 {"number": 299, "title": "t", "body": "b", "user": {"login": "x"}},
                 {"number": 300, "title": "t", "body": "b", "pull_request": {}}],
    "/check-runs": {"check_runs": [{"id": 5, "name": "lint-and-test", "conclusion": "success",
                                    "status": "completed", "app": {"slug": "github-actions"},
                                    "completed_at": "2026-12-25T16:00:00Z",
                                    "output": {"text": "log"}}]},
    "/pulls?": [open_from("bot/cluster-track.2")],
    "/pulls/401/reviews": [
        {"user": {"login": "x"}, "author_association": "OWNER", "state": "CHANGES_REQUESTED"}],
    "/pulls/401": {"number": 401, "title": "t", "draft": False, "labels": [{"name": "hold"}],
                   "mergeable_state": "clean", "head": {"sha": "a" * 40}},
    "/commits/": {"commit": {"committer": {"date": "2026-12-25T15:20:00Z", "email": "x@x.lan"}}},
}


def advisories_module():
    return importlib.import_module("release_planner.watch_checks.advisories")


def facts_script():
    with open(os.path.join(UPGRADE, "status-facts.sh"), encoding="utf-8") as fh:
        return fh.read()


def fetch(tmp_path, answers, script=os.path.join(UPGRADE, "status-facts.sh"), **env):
    """(process, {file: its JSON}, the calls)."""
    work, out, log = tmp_path / "bin", tmp_path / "facts", tmp_path / "gh.log"
    shutil.rmtree(out, ignore_errors=True)
    work.mkdir(exist_ok=True)
    (work / "gh").write_text(FAKE_API)
    (work / "gh").chmod(0o755)
    log.write_text("")
    env = dict(os.environ, PATH="%s:%s" % (work, os.environ["PATH"]), GH_LOG=str(log),
               GH_ANSWERS=json.dumps(answers),
               **{"GITHUB_REPOSITORY": "gpillon/k4all", "STATUS_PROMOTION": "false",
                  "STATUS_UPSTREAM": "false", **env})
    proc = subprocess.run(["bash", str(script), str(out)],
                          capture_output=True, text=True, check=False, env=env)
    files = {str(path.relative_to(out)): json.loads(path.read_text())
             for path in out.rglob("*.json")}
    return proc, files, [json.loads(line) for line in log.read_text().splitlines()]


def test_the_facts_are_the_ones_the_page_reads(tmp_path):
    proc, files, _ = fetch(tmp_path, ANSWERS)
    assert files["releases.json"][0] == {
        "tagName": "v2.8.0", "isDraft": False, "isPrerelease": False, "isLatest": True,
        "publishedAt": "2026-12-24T17:49:47Z", "updatedAt": "2026-12-24T23:16:09Z"}
    assert files["tags.json"] == ["v2.7.8", "v2.8.0"]
    assert files["runs-watch.json"]["runs"] == [
        {"id": 1, "created_at": "2026-12-20T06:00:00Z", "event": "schedule",
         "status": "completed", "conclusion": "success"}]
    assert "test" not in files["runs-watch.json"]["runs"][0]
    assert files["runs-lab.json"]["runs"][0]["test"] == {
        "scenario": "sync", "version": "v2.8.1", "graph": False, "fault": "wrong-sha256", "cni": "calico"}
    # whether a lab took the ones that failed: yes, no, and not known; nobody asks about the others
    assert [run.get("reached", "-") for run in files["runs-lab.json"]["runs"]] == [
        "-", True, False, None, "-"]
    assert files["advisories.json"] == {"run": 7, "day": "2026-12-20", "lines": ["a line"]}
    assert files["issues.json"] == [{"number": 289, "title": "t", "body": "b", "bot": True},
                                    {"number": 299, "title": "t", "body": "b", "bot": False}]
    assert files["pulls.json"] == [{
        "number": 401, "title": "t", "draft": False, "labels": ["hold"], "changesAsked": True,
        "committed": "2026-12-25T15:20:00Z", "state": "clean", "checks": [
            {"id": 5, "name": "lint-and-test", "app": "github-actions", "status": "completed",
             "conclusion": "success", "completed": "2026-12-25T16:00:00Z"}]}]
    assert files["previous.json"] == {"unread": {"update:ceph": "2026-12-24T04:23:00Z"}}
    assert files["builds/v2.8.0.json"] == {
        "id": 9, "started": "2026-12-24T07:00:00Z", "status": "completed",
        "conclusion": "success", "bot": True,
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


def test_the_answers_to_each_update_are_a_fact(tmp_path):
    # what is in it: test_release_planner_ready_updates.py. Here, that the script asks for it
    upstream = tmp_path / "upstream.sh"
    upstream.write_text("echo '{\"sources\": {}}' > \"$1/upstream.json\"\n")
    answers = dict({"/pulls?state=open&base=main": [], "/git/matching-refs/heads/bot/": []}, **ANSWERS)
    proc, files, _ = fetch(tmp_path, answers, STATUS_UPSTREAM="bash %s %s" % (
        upstream, tmp_path / "facts"))
    assert files.get("choices.json") == {}, proc.stderr
    # and without the open pull requests there is none, which the page can live with
    answers["/pulls?state=open&base=main"] = None
    proc, files, _ = fetch(tmp_path, answers, STATUS_UPSTREAM="bash %s %s" % (
        upstream, tmp_path / "facts"))
    assert "choices.json" not in files and "no choices.json" in proc.stderr


def test_a_dry_run_of_the_cluster_track_is_no_run_of_it(tmp_path):
    # it would say that the track is on time, and it did nothing
    rows = [dict(a_row(number, "2026-12-20", event="workflow_dispatch"), display_title=title)
            for number, title in ((21, "Cluster track, dry run"), (22, "Cluster track"))]
    _, files, _ = fetch(tmp_path, dict({"cluster-track.yaml/runs": {"workflow_runs": rows}}, **ANSWERS))
    assert [run["id"] for run in files["runs-cluster.json"]["runs"]] == [22]


def builds_of_main(tmp_path, *rows, jobs=None):
    """(what the fact has of these builds, the runs whose jobs were asked for)."""
    answers = {"build.yaml/runs?branch=main": {"workflow_runs": [
        dict(row, display_title="docs: how a build fails, dry run") for row in rows]}}
    answers.update({"/actions/runs/%d/jobs" % number: found and {"jobs": found}
                    for number, found in (jobs or {}).items()})
    _, files, calls = fetch(tmp_path, dict(answers, **ANSWERS))
    return files["runs-build.json"]["runs"], [
        number for number in range(60, 70) if any("/runs/%d/jobs" % number in call[-1] for call in calls)]


FAILED_JOBS = [{"name": "version", "conclusion": "success", "runner_name": "x"},
               {"name": "test / tests 1", "conclusion": "failure", "runner_name": "x", "steps": [{"name": "s"}]},
               {"name": "build-image (arm64)", "conclusion": "timed_out"},
               {"name": "build-image (amd64)", "conclusion": "cancelled"},
               {"name": "release", "conclusion": "skipped"}]


def test_the_jobs_of_the_last_red_build_of_main_are_a_fact(tmp_path):
    rows = [a_row(66, "2026-12-25T12:00:00Z", None, "push"), a_row(65, "2026-12-25T11:00:00Z", "cancelled", "push"),
            a_row(64, "2026-12-25T10:30:00Z", "failure", "pull_request"),
            a_row(62, "2026-12-25T09:00:00Z", "failure", "push"),   # GitHub's list is not quite in order
            a_row(63, "2026-12-25T10:00:00Z", "failure", "push"), a_row(61, "2026-12-25T08:00:00Z", event="push")]
    found, asked = builds_of_main(tmp_path, *rows, jobs={63: FAILED_JOBS})
    # the title of a commit is no word about the run
    assert [run["id"] for run in found] == [66, 65, 64, 62, 63, 61] and asked == [63]
    assert [run["jobs"] for run in found if "jobs" in run] == [
        ["test / tests 1", "build-image (arm64)"]]
    # not known, and the run is red all the same
    found, _ = builds_of_main(tmp_path, *rows, jobs={63: None})
    assert [run["jobs"] for run in found if "jobs" in run] == [None]


def test_nobody_asks_for_the_jobs_of_a_green_main(tmp_path):
    found, asked = builds_of_main(tmp_path, a_row(62, "2026-12-25T09:00:00Z", event="push"),
                                  a_row(61, "2026-12-25T08:00:00Z", "failure", "push"))
    assert asked == [] and not any("jobs" in run for run in found)


@pytest.mark.parametrize("rows, colour, result, kinds, said", [
    # main has builds, so an answer without one is no answer
    ([], "yellow", "not-known", ["not-known"], "development builds"),
    ([a_row(number, "2026-12-25", "cancelled", "push") for number in range(1, 101)],
     "red", "late", ["late", "no-result"], "Development build of 25 December without a result"),
    ([a_row(1, "2026-12-05", event="push")], "red", "late", ["late"], "Last result 5 December")])
def test_a_main_without_a_new_build_is_never_green_without_a_word(tmp_path, page, rows, colour, result, kinds, said):
    proc, files, _ = fetch(tmp_path, dict({"build.yaml/runs?branch=main": {"workflow_runs": rows}}, **ANSWERS))
    fact = files.get("runs-build.json")
    assert (fact is None) is ("no runs-build.json" in proc.stderr) is (not rows)
    if fact:
        page.runs["build"], page.since["build"] = fact["runs"], fact["since"]
    else:
        page.missing.append("runs-build")
    page.make()
    machine = page.machine("build")
    assert (machine["result"], machine["colour"]) == (result, colour)
    assert [item["kind"] for item in page.state["items"] if item["colour"] in ("red", "yellow")] == kinds
    # and nowhere that there never was one
    text = overview(page) + text_of(page)
    assert said in text and EN["never"] not in text


def test_when_the_pins_of_main_changed_is_a_fact(tmp_path):
    repo = tmp_path / "small"
    script = repo / "bootc/upgrade/status-facts.sh"
    script.parent.mkdir(parents=True)
    for name in ("status-facts.sh", "github_api.py", "bot-lib.sh"):
        shutil.copy(os.path.join(UPGRADE, name), script.parent / name)

    def git(*args, day="2026-12-01"):
        return subprocess.run(
            ["git", "-c", "user.name=x", "-c", "user.email=x@example.invalid", *args], cwd=repo,
            check=True, capture_output=True, text=True, env=dict(
                os.environ, GIT_COMMITTER_DATE=day + "T10:00:00+0100", GIT_CONFIG_GLOBAL=os.devnull,
                GIT_CONFIG_SYSTEM=os.devnull)).stdout.strip()

    def commit(day, **pins):
        write_pins(repo, dict(PINS, **pins))
        git("add", ".")
        git("commit", "-q", "--allow-empty", "-m", "x", day=day)
    git("init", "-q", "-b", "main")
    commit("2026-12-01")
    git("tag", "v2.7.8")        # the oldest of ANSWERS, and the first commit of all
    git("checkout", "-q", "-b", "bot")
    commit("2026-12-02", traefik="42.4.4")
    git("checkout", "-q", "main")
    commit("2026-12-03")        # nothing in the pins
    # it is on main since the merge, not since it was written
    git("merge", "-q", "--no-ff", "-m", "x", "bot", day="2026-12-04")
    commit("2026-12-05", traefik="42.4.4", topolvm="17.4.0")
    _, files, _ = fetch(tmp_path, ANSWERS, script)
    assert files["merged.json"] == ["2026-12-05T10:00:00+01:00", "2026-12-04T10:00:00+01:00"]
    for at, topolvm in enumerate(("17.4.0", PINS["topolvm"])):
        root = tmp_path / "facts/merged" / str(at)
        pins = yaml.safe_load((root / MANIFEST).read_text())["spec"]["components"]
        assert (pins["traefik"]["version"], pins["topolvm"]["version"]) == ("42.4.4", topolvm)
        assert "KUBERNETES_VERSION" in (root / "bootc/Containerfile").read_text()
    # without the tag nobody knows it, and an empty list would say that nothing changed
    git("tag", "-d", "v2.7.8")
    proc, files, _ = fetch(tmp_path, ANSWERS, script)
    assert "merged.json" not in files and "no merged.json" in proc.stderr


def a_small_repository(tmp_path):
    """(the script in a repository of its own, git in it)."""
    repo = tmp_path / "small"
    script = repo / "bootc/upgrade/status-facts.sh"
    script.parent.mkdir(parents=True)
    for name in ("status-facts.sh", "github_api.py", "bot-lib.sh"):
        shutil.copy(os.path.join(UPGRADE, name), script.parent / name)
    env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)

    def git(*args):
        subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=x@example.invalid", *args], cwd=repo,
                       check=True, capture_output=True, env=env)
    git("init", "-q", "-b", "main")
    write_pins(repo, PINS)
    git("add", ".")
    git("commit", "-q", "-m", "x")
    git("tag", "v2.7.8")
    return script, git


@pytest.mark.parametrize("count", [0, 40, 43])
def test_the_changes_on_main_and_in_a_release_are_facts(tmp_path, count):
    script, git = a_small_repository(tmp_path)
    changes = script.parent / "changes"
    write(changes / "7.yaml", "class: cluster\npreReboot: false\n")
    write(changes / "README.md", "x")
    git("add", ".")
    git("commit", "-q", "-m", "x")
    git("tag", "v2.8.0")
    shutil.rmtree(changes)
    for number in range(90, 90 + count):
        write(changes / ("%d.yaml" % number), "class: node\npreReboot: false\n")
    git("add", ".")
    git("commit", "-q", "-m", "x")
    asked = list(range(90 + count - 1, 89, -1))[:40]
    answers = {"/pulls/%d" % number: {"number": number, "title": "fix: <%d>" % number, "body": "b",
                                      "user": {"login": "somebody"}} for number in asked if number != 95}
    proc, files, calls = fetch(tmp_path, dict(answers, **ANSWERS), script)
    # one request for each, and one that failed costs only its own title
    assert files["titles.json"] == [{"number": number, "title": None if number == 95 else "fix: <%d>" % number}
                                    for number in asked]
    assert [int(call[-1].rpartition("/")[2]) for call in calls
            if re.search(r"/pulls/\d+$", call[-1]) and "/pulls/401" not in call[-1]] == asked
    assert ("no title of #95" in proc.stderr) is (95 in asked)
    # the first has no such folder, and that is an answer
    assert files["tags/v2.7.8/fragments.json"] == [] and files["tags/v2.8.0/fragments.json"] == [7]
    git("tag", "-d", "v2.8.0")
    proc, files, _ = fetch(tmp_path, dict(answers, **ANSWERS), script)
    assert "tags/v2.8.0/fragments.json" not in files and "no tags/v2.8.0/fragments.json" in proc.stderr


@pytest.mark.parametrize("row", [
    open_from("bot/release"), open_from("bot/cluster-track.x"), open_from("bot/cluster-track", fork="x/k4all"),
    open_from("bot/cluster-track", fork=None), open_from("bot/cluster-track", login="somebody")])
def test_a_pull_request_that_is_not_the_bots_bump_is_not_on_the_page(tmp_path, row):
    _, files, _ = fetch(tmp_path, dict(ANSWERS, **{"/pulls?": [row]}))
    assert files["pulls.json"] == []
    _, files, _ = fetch(tmp_path, dict(ANSWERS, **{"/pulls?": [row, open_from("bot/cluster-track")]}))
    assert [pull["number"] for pull in files["pulls.json"]] == [401]


def test_the_facts_are_only_read(tmp_path):
    _, _, calls = fetch(tmp_path, ANSWERS)
    assert calls
    for call in calls:
        # one that is a file, and not a text, has no headers
        assert call[:-1] == ["api", "--include"] or (
            call[:-1] == ["api"] and call[-1].endswith("/zip")), call
        # an experiment on another branch, in the lab for example, is not shown
        assert "/runs?" not in call[-1] or "branch=main&" in call[-1] or "build.yaml" in call[-1]
    with open(os.path.join(UPGRADE, "status-facts.sh"), encoding="utf-8") as fh:
        text = fh.read()
    assert not re.search(r"--method|--input|\bgh (issue|pr|release|run|workflow) ", text)
    assert re.findall(r"\bgh api (.*)", text) == [
        '"${repository}/actions/artifacts/${id}/zip" > "${work}/$2.zip" || return 1']


def test_the_last_plan_of_the_cluster_track_is_a_fact(tmp_path):
    def a_run_of(number, title="Cluster track", conclusion="success"):
        return {"id": number, "created_at": "2027-01-04T06:00:00Z", "event": "schedule", "status": "completed",
                "conclusion": conclusion, "display_title": title}
    plan = {"action": "wait", "judged": "2027-01-04T06:20:00Z", "go": "", "waits": [
        {"why": "#523 is an open release pull request", "since": "2026-12-28T00:00:00Z"}]}
    # a dry run, a cancelled one, one of a week without work, and then the one with a plan
    answers = dict({"cluster-track.yaml/runs": {"workflow_runs": [
        a_run_of(26, "Cluster track, dry run"), a_run_of(25, conclusion="cancelled"), a_run_of(24), a_run_of(23)]},
        "/actions/runs/24/artifacts?name=release": {"artifacts": []},
        "/actions/runs/23/artifacts?name=release": {"artifacts": [{"id": 90, "expired": False}]},
        "/actions/artifacts/90/zip": {"zip": {"decision.json": plan}}}, **ANSWERS)
    _, files, _ = fetch(tmp_path, answers)
    assert files["cluster-waits.json"] == {
        "day": "2027-01-04", "action": "wait", "waits": ["#523 is an open release pull request"]}
    # none has a plan: that is an answer. And without one of GitHub nobody knows
    proc, files, _ = fetch(tmp_path, dict(answers, **{
        "/actions/runs/23/artifacts?name=release": {"artifacts": [{"id": 90, "expired": True}]}}))
    assert files["cluster-waits.json"] is None and "no cluster-waits.json" not in proc.stderr
    for word in ("/actions/artifacts/90/zip", "/actions/runs/24/artifacts?name=release", "cluster-track.yaml/runs"):
        proc, files, _ = fetch(tmp_path, dict(answers, **{word: None}))
        assert "cluster-waits.json" not in files and "no cluster-waits.json" in proc.stderr
    # the names that the workflow and the plan have
    with open(os.path.join(REPO, ".github/workflows/cluster-track.yaml"), encoding="utf-8") as fh:
        [step] = [step for step in yaml.safe_load(fh)["jobs"]["release"]["steps"]
                  if "upload-artifact" in step.get("uses", "")]
    assert step["with"]["name"] == "release" and step["with"]["path"] == "release/"


def test_the_decision_about_the_waiting_release_is_a_fact(tmp_path):
    said = tmp_path / "decision"
    said.write_text('{"action": "promote", "version": "v2.8.1", "red": []}')
    _, files, _ = fetch(tmp_path, ANSWERS, STATUS_PROMOTION="cat %s" % said)
    assert files["promotion.json"] == {"action": "promote", "version": "v2.8.1", "red": []}
    _, files, _ = fetch(tmp_path, ANSWERS)
    assert "promotion.json" not in files
    # the options that the script gives to the planner are there (k4all#254)
    assert "{action, version, red, lab}" in facts_script()
    assert "with_entries(select(.key == \"unseen\"))" in facts_script()      # only when it is there
    assert "{state, run, since}" in facts_script()      # of the request for a minor (k4all#434)
    if os.path.exists(os.path.join(UPGRADE, "promote-facts.sh")):
        offered = run("promote", "--help").stdout
        for option in ("--facts", "--kind", "--now", "--output"):
            assert option in offered and option in facts_script()


def test_the_first_page_of_all_has_none_before_it(tmp_path):
    for answers in ({"status-page.yaml/runs": {"workflow_runs": []}},
                    {"/actions/runs/8/artifacts": {"artifacts": [{"id": 80, "expired": True}]}},
                    {"/actions/artifacts/80/zip": {"zip": {"status.json": {"format": 1}}}}):
        _, files, _ = fetch(tmp_path, dict(ANSWERS, **answers))
        assert files["previous.json"] == {"unread": {}}


def test_a_weekly_check_that_kept_nothing_is_a_missing_fact(tmp_path):
    for answers in ({"release-watch.yaml/runs?branch=main&status=completed": {"workflow_runs": []}},
                    {"/actions/runs/7/artifacts?name=watch-verdict": {"artifacts": []}},
                    {"/actions/artifacts/70/zip": {"zip": {"verdict.json": {"sections": []}}}}):
        proc, files, _ = fetch(tmp_path, dict(ANSWERS, **answers))
        assert "advisories.json" not in files and "no advisories.json" in proc.stderr


def test_the_weekly_check_keeps_what_the_page_reads():
    [step] = [step for step in yaml.safe_load(WORKFLOWS["release-watch.yaml"])["jobs"]["watch"][
        "steps"] if step["name"] == "Keep the verdict"]
    # a red one is the normal case
    assert step["if"] == "${{ !cancelled() }}"
    assert step["with"] == {"name": "watch-verdict", "path": "verdict.json"}
    text = facts_script()
    assert "release-watch.yaml" in text and "watch-verdict verdict.json" in text
    assert "actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02  # v4.6.2\n" in \
        WORKFLOWS["release-watch.yaml"]
    assert '"%s"' % advisories_module().TITLE in text


def test_the_script_works_without_the_name_of_the_repository(tmp_path):
    _, files, calls = fetch(tmp_path, ANSWERS, GITHUB_REPOSITORY="")
    assert "pulls.json" in files
    assert all("repos/gpillon/k4all/" in call[-1] for call in calls)


@pytest.mark.parametrize("reviews, asked", [
    ([], False), ([("OWNER", "a", "CHANGES_REQUESTED")], True),
    ([("OWNER", "a", "CHANGES_REQUESTED"), ("OWNER", "a", "COMMENTED")], True),
    ([("OWNER", "a", "CHANGES_REQUESTED"), ("OWNER", "a", "APPROVED")], False),
    ([("OWNER", "a", "CHANGES_REQUESTED"), ("COLLABORATOR", "b", "APPROVED")], True),
    ([("OWNER", "a", "CHANGES_REQUESTED"), ("OWNER", "a", "DISMISSED")], False),
    ([("NONE", "x", "CHANGES_REQUESTED"), ("CONTRIBUTOR", "y", "CHANGES_REQUESTED")], False)])
def test_whose_review_stops_the_pull_request(tmp_path, reviews, asked):
    rows = [{"user": {"login": who}, "author_association": what, "state": state}
            for what, who, state in reviews]
    _, files, _ = fetch(tmp_path, dict(ANSWERS, **{"/pulls/401/reviews": rows}))
    assert files["pulls.json"][0]["changesAsked"] is asked


@pytest.mark.parametrize("word", ["/releases/latest", "/issues?", "watch.yaml/runs"])
def test_a_call_that_gets_no_answer_costs_only_what_comes_after_it(tmp_path, word):
    """The step has a time limit. Then GitHub kills all that it started."""
    whole = fetch(tmp_path, ANSWERS)[1]
    shutil.rmtree(tmp_path / "facts")
    env = dict(os.environ, PATH="%s:%s" % (tmp_path / "bin", os.environ["PATH"]), GH_LOG=str(tmp_path / "log"),
               GH_ANSWERS=json.dumps(ANSWERS), GH_HANGS=word, GITHUB_REPOSITORY="gpillon/k4all",
               STATUS_PROMOTION="false", STATUS_UPSTREAM="false")
    (tmp_path / "log").write_text("")
    script = subprocess.Popen(["bash", os.path.join(UPGRADE, "status-facts.sh"), str(tmp_path / "facts")],
                              env=env, start_new_session=True, stderr=subprocess.DEVNULL)
    try:
        for _ in range(600):
            if word in (tmp_path / "log").read_text():
                break
            time.sleep(0.05)
        assert script.poll() is None and word in (tmp_path / "log").read_text()
    finally:
        os.killpg(script.pid, signal.SIGKILL)
        script.wait()
    left = {path.name for path in (tmp_path / "facts").rglob("*.json")}
    assert left < {os.path.basename(name) for name in whole}
    assert ("releases.json" in left) is (word != "/releases/latest")
    proc = run("status-page", "--facts", tmp_path / "facts", "--now", NOW, "--output", tmp_path / "page")
    assert proc.returncode == 0, proc.stderr
    # and what nobody could see is on it
    [gap] = [item for item in json.loads((tmp_path / "page" / "status.json").read_text())["items"]
             if item["kind"] == "not-known"]
    assert set(gap["data"]["facts"]) >= {"runs-watch", "runs-lab"} and "runs-lab.json" not in left


def test_a_step_that_hangs_leaves_time_for_the_page():
    job = WORKFLOW["jobs"]["page"]
    names = [step["name"] for step in job["steps"]]
    before = job["steps"][names.index("Check out the repository") + 1:names.index("Make the page")]
    # whatever they need, and whatever they leave, the page is made after them
    assert before and all(step["continue-on-error"] is True and step["timeout-minutes"] for step in before)
    # a rate limit is waited out for 5 minutes (github_api.py), and the facts take less than 2
    assert before[0]["timeout-minutes"] * 60 >= github_api.MAX_WAIT + 200
    # GitHub ends a job at its limit, and no step after that starts
    assert sum(step.get("timeout-minutes", 0) for step in job["steps"]) + 5 <= job["timeout-minutes"]


def test_the_page_is_made_whatever_file_is_missing(tmp_path):
    fetch(tmp_path, ANSWERS, STATUS_PROMOTION="""echo {"action":"nothing","version":null,"red":[]}""")
    facts, out = tmp_path / "facts", tmp_path / "page"
    (facts / "upstream.json").write_text("{}")
    (facts / "choices.json").write_text("{}")
    files = sorted(path for path in facts.rglob("*") if path.is_file())
    assert {"runs-ready-updates.json", "runs-update-answers.json", "promotion.json"} <= {
        path.name for path in files}
    # of the many files of releases and merges one each is enough
    seen, one_each = set(), []
    for path in files:
        kind = str(path.relative_to(facts)).split("/")[0]
        one_each += [path] if kind not in seen else []
        seen.add(kind)
    for gone in [*one_each, facts]:     # the last one: the script did not even start
        aside = tmp_path / "aside"
        gone.rename(aside)
        proc = run("status-page", "--facts", facts, "--now", NOW, "--output", out)
        assert proc.returncode == 0, (gone.name, proc.stderr)
        assert EN["facts"]["other"] not in (out / "index.html").read_text(), gone.name
        aside.rename(gone)


@pytest.mark.parametrize("word, gone", [
    ("/releases/latest", "releases.json"), ("/releases?", "releases.json"),
    ("/git/matching-refs/tags/v", "tags.json"), ("/runs?", "runs-watch.json"),
    ("/issues?", "issues.json"), ("/pulls?", "pulls.json"), ("/check-runs", "pulls.json"),
    ("/pulls/401/reviews", "pulls.json"), ("/commits/", "pulls.json"),
    ("status-page.yaml/runs", "previous.json"), ("/actions/runs/8/artifacts", "previous.json"),
    ("/actions/artifacts/80/zip", "previous.json"),
    ("release-watch.yaml/runs?branch=main&status=completed", "advisories.json"),
    ("/actions/runs/7/artifacts?name=watch-verdict", "advisories.json"),
    ("/actions/artifacts/70/zip", "advisories.json"),
    ("/actions/workflows?", "workflows.json"), ("/actions/runs/9/jobs", "builds/v2.8.0.json")])
def test_what_cannot_be_fetched_is_missing_and_stops_nothing(tmp_path, word, gone):
    proc, files, _ = fetch(tmp_path, dict(ANSWERS, **{word: None}))
    assert gone not in files and proc.returncode == 1
    assert gone.removesuffix(".json") in proc.stderr
    whole = fetch(tmp_path, ANSWERS)[1]
    # an answer that several files are made of, and the builds of releases that are not known
    left = {"releases.json": ("releases", "builds/", "merged", "tags/"), "runs-watch.json": ("runs-",),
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
            # an issue of anybody must not start a page: a job that any issue starts is not listed
            workflow = yaml.safe_load(WORKFLOWS[file])
            assert (workflow["name"] in listed) is ("issues" not in triggers(workflow)), file
    # GitHub starts nothing after a lab test that this one started. It ends when that test does
    assert yaml.safe_load(WORKFLOWS[status.LAB_STARTER])["name"] in listed
    # what that one merges starts another one that is listed
    ready = yaml.safe_load(WORKFLOWS["ready-updates.yaml"])
    assert HOLDS in ready[True]["push"]["paths"] and ready["name"] in listed
    # and after a release was built: a failed one has to be told
    assert yaml.safe_load(WORKFLOWS["build.yaml"])["name"] in listed
    # a workflow that was renamed is not waited for in vain
    assert listed - names <= {"Promotion"}      # k4all#254 brings it
    crons = [each["cron"].split() for each in on["schedule"]]
    assert all(cron[2:] == ["*", "*", "*"] for cron in crons)
    # GitHub starts a run hours late: two a day, so that a late one is no alarm
    hours = sorted(int(cron[1]) for cron in crons)
    assert len(hours) == 2 and hours[1] - hours[0] == 12 and site.OLD_AFTER_HOURS >= 12 + 8


def test_only_main_publishes_and_only_the_last_job_may():
    # test_ai_texts.py has more on the two jobs of the AI
    assert WORKFLOW["permissions"] == {"contents": "read"}
    assert triggers(WORKFLOW) == {"workflow_run", "schedule", "workflow_dispatch"}
    writes = {(name, scope) for name, job in WORKFLOW["jobs"].items()
              for scope, access in (job.get("permissions") or {}).items() if access == "write"}
    # the one of the AI can say who it is, and write nothing
    assert writes == {("publish", "pages"), ("publish", "id-token"), ("ai", "id-token")}
    publish = WORKFLOW["jobs"]["publish"]
    assert "github.ref == 'refs/heads/main'" in publish["if"]
    assert "needs.page.outputs.pages == 'true'" in publish["if"]
    # GitHub Pages needs its own environment, and no job has the one with the bot's key
    assert [job["environment"]["name"] for job in WORKFLOW["jobs"].values()
            if "environment" in job] == ["github-pages"]
    text = WORKFLOWS["status-page.yaml"]
    assert "gh-pages" not in text and "enablement" not in text
    # nothing of the run that started it is checked out, or gets into a shell
    assert set(re.findall(r"github\.event[\w.]*", text)) == {"github.event.workflow_run.conclusion"}
    assert not [step["run"] for job in WORKFLOW["jobs"].values() for step in job["steps"]
                if "${{" in step.get("run", "")]


def step_of(name):
    [step] = [step for step in WORKFLOW["jobs"]["page"]["steps"] if step["name"] == name]
    return step


def shell(step, folder, **programs):
    """The exit code of a step as GitHub runs it, with other programs in the place
    of its own."""
    folder.mkdir(exist_ok=True)
    for name, text in programs.items():
        (folder / name).write_text("#!/bin/bash\n" + text)
        (folder / name).chmod(0o755)
    return subprocess.run(["/bin/bash", "-e", "-c", step["run"]], capture_output=True, text=True,
                          check=False, cwd=folder, env=dict(
                              os.environ, PATH="%s:%s" % (folder, os.environ["PATH"]),
                              GITHUB_STEP_SUMMARY=str(folder / "summary")))


def test_it_may_read_what_the_page_needs():
    # without one of these a fact is missing on every page
    assert WORKFLOW["jobs"]["page"]["permissions"] == {
        "contents": "read", "actions": "read", "issues": "read", "pull-requests": "read",
        "checks": "read"}


def test_a_page_that_cannot_be_made_is_a_red_run(tmp_path):
    make = step_of("Make the page")
    assert shell(make, tmp_path, python3="echo made").returncode == 0
    assert shell(make, tmp_path, python3="echo half a page; exit 7").returncode == 7
    assert step_of("Keep the page")["with"]["if-no-files-found"] == "error"


def test_a_fact_that_is_missing_stops_no_page(tmp_path):
    proc = shell(step_of("Fetch the facts"), tmp_path, python3="exit 0", bash="exit 1")
    assert proc.returncode == 0 and "::warning::" in proc.stdout


def test_its_actions_are_pinned():
    uses = [step["uses"] for job in WORKFLOW["jobs"].values() for step in job["steps"]
            if "uses" in step]
    assert {action.split("@")[0] for action in uses} >= {
        "actions/upload-pages-artifact", "actions/deploy-pages"}
    for action in uses:
        assert re.search(re.escape(action) + r"  # v\d+\.\d+\.\d+\n", WORKFLOWS["status-page.yaml"])
        assert re.search(r"@[0-9a-f]{40}$", action), action
