"""Holds and the 14-day rule: when an out-of-line update of a pinned
component turns the watch red (release-planner.py watch), what the
issue then says, and which holds are valid (release-planner.py holds)."""

import json
import os
import shutil

import pytest

from conftest import REPO
from planner import DATA, run
from release_planner import entries
from release_planner.holds import load_holds
from release_planner.policy import POLICY, load_policy

TODAY = "2026-12-22"
OLD = "2026-12-07"          # 15 days before
RECENT = "2026-12-14"       # 8 days before: old enough to be an update
HOLDS = "bootc/upgrade/holds.yaml"
ARGOCD = "helm:https://argoproj.github.io/argo-helm#argo-cd"


class Watch:
    """The facts, with upstream at the pinned versions, and a copy of the
    fixture repository, which has no holds yet."""

    def __init__(self, path):
        self.path = path
        self.repo = path / "repo"
        shutil.copytree(os.path.join(DATA, "holds", "repo"), self.repo)
        self.sources = {}
        self.release("kubevirt", "v1.9.1", "2026-10-01")
        self.release("kube-vip", "v1.3.1", "2026-10-01")
        self.argocd("10.19.1", "v3.6.3", "2026-10-01")

    def add(self, source, day, **row):
        date = day if "T" in day else day + "T12:00:00Z"
        self.sources.setdefault(source, {"versions": []})["versions"].append(dict(row, date=date))

    def release(self, name, tag, day):
        self.add("github:%s/%s" % (name, name), day, version=tag,
                 url="https://github.com/%s/%s/releases/tag/%s" % (name, name, tag))

    def argocd(self, version, app, day):
        self.add(ARGOCD, day, version=version, appVersion=app)

    def hold(self, component, version, expires, reason="after the v2.8.0 release"):
        path = self.repo / HOLDS
        text = path.read_text() if path.exists() else "holds:\n"
        path.write_text(text + "  - component: %s\n    version: %s\n    reason: %s\n"
                               "    expires: %s\n" % (component, version, reason, expires))

    def run(self, today=TODAY):
        """(red reasons, other lines) of the section on updates."""
        facts = self.path / "facts"
        facts.mkdir(exist_ok=True)
        (facts / "upstream.json").write_text(json.dumps({"sources": self.sources}))
        self.verdict = self.path / "verdict.json"
        run("watch", "--today", today, "--facts", facts, "--repo", self.repo,
            "--verdict", self.verdict)
        [section] = [s for s in json.loads(self.verdict.read_text())["sections"]
                     if s["title"] == "Component updates"]
        return section["red"], section["lines"]


@pytest.fixture
def watch(tmp_path):
    return Watch(tmp_path)


def test_no_decision_after_fifteen_days_is_red_and_names_the_version(watch):
    watch.release("kubevirt", "v1.10.0", OLD)
    [reason], _ = watch.run()
    assert "kubevirt v1.9.1 → v1.10.0" in reason and "component minor" in reason
    assert "2026-12-07" in reason
    assert "https://github.com/kubevirt/kubevirt/releases/tag/v1.10.0" in reason


def test_a_younger_update_is_listed_with_the_day_it_turns_red(watch):
    watch.release("kubevirt", "v1.10.0", RECENT)
    red, lines = watch.run()
    assert red == []
    [line] = [line for line in lines if line.startswith("Out of line")]
    assert "kubevirt v1.9.1 → v1.10.0" in line and "red from 2026-12-29" in line
    assert watch.run("2026-12-28")[0] == []
    assert len(watch.run("2026-12-29")[0]) == 1


@pytest.mark.parametrize("published, red_from", [
    ("2026-12-08T00:00:00Z", "2026-12-22"),
    ("2026-12-08T00:00:01Z", "2026-12-23"),
])
def test_fourteen_days_are_full_days_at_the_start_of_today(watch, published, red_from):
    watch.release("kubevirt", "v1.10.0", published)
    red, lines = watch.run()
    assert bool(red) is (red_from == TODAY)
    assert any("red from " + red_from in line for line in lines) is not bool(red)


def test_a_patch_of_the_new_line_does_not_restart_the_clock(watch):
    watch.release("kubevirt", "v1.10.0", OLD)
    watch.release("kubevirt", "v1.10.1", RECENT)
    [reason], _ = watch.run()
    assert "v1.10.1" in reason and "2026-12-07" in reason


def test_a_hold_until_a_future_date_is_green_and_still_listed(watch):
    watch.release("kubevirt", "v1.10.0", OLD)
    watch.hold("kubevirt", "v1.10.0", "2027-02-01")
    red, lines = watch.run()
    assert red == []
    [line] = [line for line in lines if line.startswith("Held until 2027-02-01")]
    assert "kubevirt v1.9.1 → v1.10.0" in line and "after the v2.8.0 release" in line


def test_the_update_counts_again_from_the_day_the_hold_expires(watch):
    watch.release("kubevirt", "v1.10.0", OLD)
    watch.hold("kubevirt", "v1.10.0", "2027-02-01")
    assert watch.run("2027-01-31")[0] == []
    [reason], _ = watch.run("2027-02-01")
    assert "kubevirt v1.9.1 → v1.10.0" in reason and "hold expired on 2027-02-01" in reason
    # the same text the week after: a new one would comment on the issue
    assert watch.run("2027-02-08")[0] == [reason]


def test_the_later_of_two_holds_counts(watch):
    watch.release("kubevirt", "v1.10.0", OLD)
    watch.hold("kubevirt", "v1.10.0", "2027-02-01")
    watch.hold("kubevirt", "v1.10.0", "2026-12-20")
    assert watch.run()[0] == []


def test_a_hold_covers_the_later_patches_of_its_line(watch):
    watch.release("kubevirt", "v1.10.0", OLD)
    watch.release("kubevirt", "v1.10.1", RECENT)
    watch.hold("kubevirt", "1.10.0", "2027-02-01")      # with or without the v
    red, lines = watch.run()
    assert red == [] and any("v1.10.1" in line for line in lines if line.startswith("Held"))


def test_a_hold_covers_no_other_line_and_no_other_component(watch):
    watch.release("kubevirt", "v1.10.0", OLD)
    watch.release("kubevirt", "v1.11.0", OLD)
    watch.release("kube-vip", "v1.3.2", OLD)
    watch.hold("kubevirt", "v1.10.0", "2027-02-01")
    red, _ = watch.run()
    assert len(red) == 2 and "v1.11.0" in "".join(red) and "kube-vip" in "".join(red)


def test_a_chart_line_is_its_major_and_the_application_minor(watch):
    watch.argocd("10.21.0", "v3.7.0", OLD)
    watch.argocd("10.22.0", "v3.7.1", OLD)
    watch.argocd("10.23.0", "v3.8.0", OLD)
    watch.hold("argocd", "10.21.0", "2027-02-01")
    [reason], lines = watch.run()
    assert "10.23.0" in reason
    assert any("10.22.0" in line for line in lines if line.startswith("Held"))


def test_the_issue_lists_each_red_update_with_the_two_ways_to_decide(watch):
    watch.release("kubevirt", "v1.10.0", OLD)
    watch.release("kube-vip", "v1.3.2", OLD)
    watch.run()
    proc = run("issue", "watch", watch.verdict, "--run-url", "https://example.org/1", stdin="[]")
    updates = [line for line in json.loads(proc.stdout)["body"].splitlines()
               if line.startswith("- ") and " → " in line]
    assert len(updates) == 2
    for name, version, line in zip(("kubevirt", "kube-vip"), ("v1.10.0", "v1.3.2"), updates):
        assert name in line and "pull request that moves the pin" in line
        assert "hold" in line and HOLDS in line
        assert "component: %s, version: %s, reason:" % (name, version) in line


# --- which holds are valid --------------------------------------------------------

VALID = {"component": "kubevirt", "version": "v1.10.0", "reason": "later",
         "expires": "2027-02-01"}


def check(watch, text):
    (watch.repo / HOLDS).write_text(text)
    return run("holds", "--repo", watch.repo)


def as_yaml(**fields):
    rows = ["%s: %s" % (key, value) for key, value in dict(VALID, **fields).items()
            if value is not None]
    return "holds:\n  - " + "\n    ".join(rows) + "\n"


@pytest.mark.parametrize("text", [
    "holds: []\n", as_yaml(), as_yaml(expires='"2027-02-01"'), as_yaml(version="1.10.0"),
    as_yaml(expires="2020-01-01"),      # expired: the watch says so, no check fails
    as_yaml(public="The new version is not tested yet."),
])
def test_valid_holds(watch, text):
    proc = check(watch, text)
    assert proc.returncode == 0, proc.stderr
    assert ("kubevirt" in proc.stdout) is ("kubevirt" in text)


@pytest.mark.parametrize("text, message", [
    (as_yaml(reason=None), "reason"),
    (as_yaml(reason='" "'), "reason"),
    (as_yaml(expires=None), "expires"),
    (as_yaml(expires="never"), "expires"),
    (as_yaml(expires="2027-02-30"), "2027-02-30"),
    (as_yaml(expires="2027-02-01T10:00:00Z"), "expires"),
    (as_yaml(version=None), "version"),
    (as_yaml(version="1.10"), "version"),
    (as_yaml(version="v1.10.0-rc.1"), "version"),
    (as_yaml(component=None), "component"),
    (as_yaml(component="kubvirt"), "kubvirt"),
    (as_yaml(expire="2027-02-01"), "expire"),
    (as_yaml(public='" "'), "public"),
    (as_yaml(public="[a, b]"), "public"),
    (as_yaml(public="later"), "public"),
    ("holds:\n  - kubevirt\n", "mapping"),
    ("holds:\n", "holds"),
    ("", "holds"),
    ("holds: [\n", "holds.yaml"),
])
def test_a_hold_that_is_not_complete_fails_and_says_why(watch, text, message):
    proc = check(watch, text)
    assert proc.returncode == 1 and proc.stdout == ""
    assert "holds.yaml" in proc.stderr and message in proc.stderr
    assert "Traceback" not in proc.stderr


def test_the_watch_is_red_on_holds_it_cannot_read_and_still_lists_the_updates(watch):
    watch.release("kubevirt", "v1.10.0", RECENT)
    (watch.repo / HOLDS).write_text(as_yaml(reason=None))
    [reason], lines = watch.run()
    assert reason.startswith("could not check the holds") and "reason" in reason
    assert any("v1.10.0" in line for line in lines)


def test_the_watch_reads_a_hold_with_a_public_sentence(watch):
    watch.release("kubevirt", "v1.10.0", OLD)
    (watch.repo / HOLDS).write_text(as_yaml(public="The new version is not tested yet."))
    red, lines = watch.run()
    assert red == [] and any(line.startswith("Held until 2027-02-01") for line in lines)


@pytest.mark.parametrize("text, problem", [
    ("The new version is not tested yet.", None),
    ("Cilium 1.20, the version in k4all, is made for Gateway API 1.6.", None),
    ("KubeVirt and CDI move together; v2.9.0 has both.", None),
    ("Cilium uses eBPF for this.", None), ("The iSCSI and vSphere drivers of macOS are not used.", None),
    ("Updates wait for a test on real disks, and the use of version 21 is not planned.", None),
    ("We wait for the first patch.", "speaks"), ("It waits until you tell us that it works.", "speaks"),
    ("It works for all users.", "speaks"), ("Is it safe?", "question"), ("Is it safe?.", "question"),
    ("Decided by @somebody.", "@"), ("The lab at 10.0.12.7 is broken.", "private"),
    ("The disk of node1.lab.lan is full.", "private"),
    ("Update to version 21 is planned, and tests keep the old one.", None),
    ("Read-only file systems make the update longer.", None),
    ("Look again with Cilium 1.21.", "order"), ("Do not move it.", "order"),
    ("The two belong together; remove this one later.", "order"), ("Please wait.", "order"),
    ("Remove it with v2.9.0.", "order"), ("Wait for the next patch.", "order"),
    ("The setting ipPools is gone.", "field"),
    ("a new major", "full stop"), ("It waits. Later.", "one sentence"), ("x" * 200 + ".", "200"),
    ("Delete the line in bump-policy.yaml.", "file"), ("Then `line` goes.", "code"),
    ("A cluster with its own podNetwork waits.", "field"), ("It needs .spec.color now.", "field"),
    ("It waits for #213.", "ticket"), ("See https://example.org/a.", "link")])
def test_a_public_sentence_is_plain(text, problem):
    found = entries.public_problems(text)
    assert (found == []) if problem is None else any(problem in each for each in found), found


def test_no_hold_of_the_repository_shows_its_own_reason():
    # one without a sentence is allowed: the page then has the link and no reason
    names = {entry.name for entry in load_policy(os.path.join(REPO, POLICY))}
    for hold in load_holds(os.path.join(REPO, HOLDS), names):
        assert hold.public != hold.reason, hold


def test_the_holds_of_the_repository_are_valid():
    assert os.path.exists(os.path.join(REPO, HOLDS))
    proc = run("holds")
    assert proc.returncode == 0, proc.stderr
