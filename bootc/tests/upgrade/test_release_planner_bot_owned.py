"""release-planner.py bot-owned: which pull request the release bot merges by
itself. At the end the jobs of cluster-track.yaml run, on a fake GitHub."""

import json
import os
import re
import shutil
import subprocess
import time

import pytest
import yaml

from conftest import REPO
from planner import UPGRADE, run
from test_lab_workflow import WORKFLOWS, triggers
from test_release_planner_bump import MANIFEST, OLD, POLICY, TODAY, YOUNG, Upstream
from test_release_planner_cluster_track import GitHub

BOT = "k4all-release-bot[bot]"
BOT_EMAIL = "369203270+k4all-release-bot[bot]@users.noreply.github.com"
WEB_FLOW = "noreply@github.com"
BASE, HEAD, OTHER = "b" * 40, "a" * 40, "c" * 40
FRAGMENT = "bootc/upgrade/changes/300.yaml"
RELEASES = "bootc/upgrade/releases.yaml"
CHECKS = ["lint-and-test", "chart-pins", "coupled-pins", "kind-e2e"]
AGAIN = "gh workflow run cluster-track.yaml --ref main -f dry_run=false"
RUN_URL = "https://github.com/gpillon/k4all/actions/runs/7"
NOW = TODAY + "T10:00:00Z"
MARKER = "<!-- k4all: bot-owned -->\n"


def raw(status, path, old="100644", new="100644"):
    """One entry of `git diff --raw -z`."""
    return ":%s %s %s %s %s\0%s\0" % (old, new, "1" * 40, "2" * 40, status, path)


MANIFEST_MOVES = raw("M", MANIFEST)
FRAGMENT_IS_NEW = raw("A", FRAGMENT, old="000000")


class Pull(Upstream):
    """The pull request of the bot as bot-owned-facts.sh writes it, with an
    update of Hangar (three places) and one of Argo CD in line upstream."""

    def __init__(self, path):
        super().__init__(path)
        self.release("kalik1/hangar", "v0.3.1", OLD)
        self.argocd("10.20.12", "v3.6.6", OLD)
        self.switch = "bot-owned"
        self.graph = {"releases": [{"version": "2.8.0"}, {"version": "2.7.8"}]}
        self.latest = "v2.8.0"
        self.tags = dict.fromkeys(["v2.7.8", "v2.8.0", "v2.9.0-rc.1", "v3"], "2026-11-01T00:00:00Z")
        self.pull = {"number": 300, "author": BOT, "draft": False, "base": "main", "head": HEAD,
                     "headRef": "bot/cluster-track", "headRepo": "gpillon/k4all",
                     "baseRepo": "gpillon/k4all", "created": "2026-12-21T04:00:00Z"}
        self.labels = ["cluster"]
        self.checks = [self.check(i, name) for i, name in enumerate(CHECKS)]
        self.reviews = []
        self.above = self.below = ""        # of the switch, in the policy of main
        self.commits = [self.commit(HEAD, BASE)]
        self.diff = MANIFEST_MOVES + FRAGMENT_IS_NEW
        self.main_changed = []
        self.rules = [{"type": "deletion"}, {"type": "required_status_checks", "parameters": {
            "required_status_checks": [{"context": check} for check in CHECKS]}}]
        self.comments, self.stops = [], []
        self.head = self.bumped()
        self.fragment = "class: cluster\npreReboot: false\n"

    @staticmethod
    def commit(sha, *parents, **changes):
        return dict({"sha": sha, "author": BOT, "email": BOT_EMAIL, "committer": WEB_FLOW,
                     "parents": list(parents), "verified": True}, **changes)

    @staticmethod
    def check(number, name, conclusion="success", app="github-actions"):
        return {"id": number, "name": name, "app": app, "conclusion": conclusion,
                "status": "completed" if conclusion else "in_progress"}

    def bumped(self, hangar=True, argocd=True):
        """The manifest with the two updates, written by hand."""
        text = (self.repo / MANIFEST).read_text()
        if hangar:
            text = text.replace('"v0.3.0"', '"v0.3.1"').replace("plugin:0.3.0", "plugin:0.3.1")
        return text.replace("10.19.1", "10.20.12") if argocd else text

    def facts(self):
        facts = self.path / "facts"
        shutil.rmtree(facts, ignore_errors=True)
        shutil.copytree(self.repo, facts / "base")
        (facts / "head").mkdir()
        for name, doc in (("pull", self.pull), ("commits", {"base": BASE, "commits": self.commits}),
                          ("rules", self.rules), ("comments", self.comments),
                          ("checks", self.checks), ("reviews", self.reviews),
                          ("labels", self.labels), ("stops", self.stops),
                          ("tags", self.tags), ("latest", self.latest),
                          ("upstream", {"sources": self.sources})):
            (facts / (name + ".json")).write_text(json.dumps(doc))
        (facts / "main" / "bootc" / "upgrade").mkdir(parents=True)
        (facts / "main" / POLICY).write_text(self.above + yaml.safe_dump(
            {} if self.switch is None else {"autoMerge": self.switch}) + self.below)
        (facts / "main" / RELEASES).write_text(yaml.safe_dump(self.graph))
        (facts / "diff").write_text(self.diff)
        (facts / "main-changed").write_text("".join(path + "\0" for path in self.main_changed))
        head = self.head if isinstance(self.head, bytes) else self.head.encode()
        (facts / "head" / "manifest.yaml").write_bytes(head)
        if self.fragment is not None:
            (facts / "head" / "fragment.yaml").write_text(self.fragment)
        return facts

    def command(self, mode, *args, facts=None):
        """(decision, red reasons, the summary)."""
        decision, verdict = self.path / "decision.json", self.path / "verdict.json"
        for old in (decision, verdict):
            old.unlink(missing_ok=True)
        proc = run("bot-owned", mode, "--facts", facts or self.facts(), "--decision", decision,
                   "--verdict", verdict, *args)
        assert decision.exists(), proc.stderr
        red = json.loads(verdict.read_text())
        assert red["track"] == "cluster" and proc.returncode == (1 if red["red"] else 0)
        return json.loads(decision.read_text()), red["red"], proc.stdout

    def judge(self, facts=None, written=HEAD):
        return self.command("judge", "--now", NOW, "--written", written, facts=facts)

    def confirm(self, facts=None, now=NOW, attempt=1, **told):
        """The job with the key, told what ``judge`` said, with ``told`` changed."""
        path = self.path / "told.json"
        path.write_text(json.dumps(dict({
            "number": 300, "head": HEAD, "judged": NOW, "owned": True, "merge": True,
            "text": None}, **told)))
        return self.command("confirm", "--told", path, "--now", now, "--attempt", attempt,
                            "--run-url", RUN_URL, facts=facts)

    def refused(self, owned=False):
        """The reasons why it is not merged, of which each is red."""
        decision, red, text = self.judge()
        assert decision["owned"] is owned and decision["merge"] is False
        assert red and all(reason.startswith("#300 waits for a human: ") for reason in red)
        for reason in red:
            assert "- **RED** " + reason in text
            assert reason.partition("human: ")[2] in decision["text"]
        return [reason.partition("human: ")[2] for reason in red]


@pytest.fixture
def pull(tmp_path):
    return Pull(tmp_path)


# --- the three of the ticket -------------------------------------------------------
def test_only_pins_is_bot_owned(pull):
    decision, red, text = pull.judge()
    assert red == []
    assert (decision["owned"], decision["merge"], decision["text"]) == (True, True, None)
    assert (decision["number"], decision["head"]) == (300, HEAD)
    assert "#300 is bot-owned" in text


def test_one_other_line_is_not(pull):
    lines = pull.head.split("\n")
    line = next(i for i, text in enumerate(lines) if "chart: argo-cd" in text)
    lines[line] += "-fork"
    pull.head = "\n".join(lines)
    [reason] = pull.refused()
    assert "line %d of the release manifest" % (line + 1) in reason


def test_a_persons_commit_on_the_branch_is_not(pull):
    # the content is right: whoever pushed it, the bot did not
    pull.commits = [pull.commit(OTHER, BASE),
                    pull.commit(HEAD, OTHER, author="gpillon", email="me@example.org")]
    [reason] = pull.refused()
    assert "commit aaaaaaa is not the release bot's" in reason


# --- the commits ---------------------------------------------------------------------
@pytest.mark.parametrize("changes, why", [
    ({"verified": False, "committer": BOT_EMAIL}, "not signed by GitHub"),
    ({"verified": False}, "not signed by GitHub"),
    ({"verified": None}, "not signed by GitHub"),
    ({"verified": "true"}, "not signed by GitHub"),
    # `git commit --amend` keeps the author, and a person can sign too
    ({"committer": "me@example.org"}, "not signed by GitHub"),
    # GitHub links no account to an address that nobody owns
    ({"author": None}, "not the release bot's"),
    ({"author": "gpillon"}, "not the release bot's"),
    ({"email": "me@example.org"}, "not the release bot's"),
    ({"parents": [BASE, OTHER]}, "is a merge"),
])
def test_a_commit_that_github_did_not_sign_for_the_bot(pull, changes, why):
    pull.commits = [dict(pull.commit(HEAD, BASE), **changes)]
    assert any("commit aaaaaaa" in reason and why in reason for reason in pull.refused())


def test_the_commits_of_a_new_pull_request_are_two(pull):
    pull.commits = [pull.commit(OTHER, BASE), pull.commit(HEAD, OTHER)]
    assert pull.judge()[0]["owned"] is True


@pytest.mark.parametrize("commits", [
    [],
    [Pull.commit(OTHER, BASE)],             # not the head that was judged
    [Pull.commit(HEAD, OTHER)],             # one is missing from the list
    [Pull.commit(HEAD, HEAD)],
    [Pull.commit(OTHER, BASE), Pull.commit(HEAD, BASE)],    # one is not in the line
])
def test_a_history_that_does_not_lead_from_main_to_the_head(pull, commits):
    pull.commits = commits
    assert any("history" in reason for reason in pull.refused())


# --- the pull request ----------------------------------------------------------------
@pytest.mark.parametrize("changes, why", [
    ({"headRepo": "somebody/k4all"}, "from the repository `somebody/k4all`"),
    ({"headRepo": None}, "from the repository"),    # a fork that was deleted
    ({"headRef": "main"}, "branch is `main`"),
    ({"headRef": "x`@octocat"}, "branch is `x @octocat`"),
    ({"headRef": "bot/release"}, "branch is `bot/release`"),
    ({"headRef": "bot/cluster-track.x"}, "branch is `bot/cluster-track.x`"),
    ({"headRef": "bot/cluster-track.2.2"}, "branch is `bot/cluster-track.2.2`"),
    ({"headRef": "bot/cluster-track2"}, "branch is `bot/cluster-track2`"),
    ({"base": "dev/bootc"}, "into `dev/bootc`"),
    ({"author": "gpillon"}, "opened by `gpillon`"),
])
def test_a_pull_request_that_is_not_the_bots(pull, changes, why):
    pull.pull.update(changes)
    [reason] = pull.refused()
    assert why in reason


@pytest.mark.parametrize("written", ["", OTHER, HEAD[:7]])
def test_a_commit_that_this_run_did_not_push(pull, written):
    # its checks can be weeks old
    decision, [reason], _ = pull.judge(written=written)
    assert decision["merge"] is False and "is not one that this run" in reason


# --- the files -------------------------------------------------------------------------
@pytest.mark.parametrize("entry, why", [
    (raw("A", "bootc/upgrade/new.py", old="000000"), "`bootc/upgrade/new.py` is a new file"),
    (raw("D", "docs/rook.md", new="000000"), "`docs/rook.md` is deleted"),
    (raw("M", "bootc/upgrade/bump-policy.yaml"), "`bootc/upgrade/bump-policy.yaml` changes"),
    (raw("M", ".github/workflows/checks.yaml"), "`.github/workflows/checks.yaml` changes"),
    (raw("M", "bootc/upgrade/release-planner.py", new="100755"), "changes its mode"),
    (raw("T", "AGENTS.md", new="120000"), "becomes another kind of file"),
    # the fragment of somebody else, and a binary
    (raw("M", "bootc/upgrade/changes/299.yaml"), "changes/299.yaml` changes"),
    (raw("A", "bootc/logo.png", old="000000"), "`bootc/logo.png` is a new file"),
    # a name can have anything in it
    (raw("A", "x`\n::error::@octocat", old="000000"), "`x ::error::@octocat` is a new file"),
])
def test_another_file(pull, entry, why):
    pull.diff += entry
    [reason] = pull.refused()
    assert why in reason


def test_a_renamed_file_is_a_deleted_one_and_a_new_one(pull):
    # the facts are made with --no-renames
    pull.diff = raw("D", MANIFEST, new="000000") + raw("A", "x.yaml", old="000000") \
        + FRAGMENT_IS_NEW
    reasons = pull.refused()
    assert "`%s` is deleted" % MANIFEST in reasons and "`x.yaml` is a new file" in reasons


@pytest.mark.parametrize("diff, why", [
    (raw("M", MANIFEST, new="100755") + FRAGMENT_IS_NEW, "k4all-release.yaml` changes its mode"),
    (raw("T", MANIFEST, new="120000") + FRAGMENT_IS_NEW, "becomes another kind of file"),
    (FRAGMENT_IS_NEW, "`%s` does not change" % MANIFEST),
    (MANIFEST_MOVES, "its change fragment `%s` is missing" % FRAGMENT),
    # main has that file already: it is not the bot's
    (MANIFEST_MOVES + raw("M", FRAGMENT), "`%s` changes" % FRAGMENT),
    (MANIFEST_MOVES + raw("A", FRAGMENT, old="000000", new="100755"), "is a new file"),
    (MANIFEST_MOVES + raw("A", FRAGMENT, old="000000", new="120000"), "is a new file"),
])
def test_the_two_files_of_the_bot_in_another_way(pull, diff, why):
    pull.diff = diff
    assert any(why in reason for reason in pull.refused())


@pytest.mark.parametrize("diff", ["", "x", MANIFEST_MOVES + ":100644", MANIFEST_MOVES[:-1] + "x"])
def test_a_diff_that_cannot_be_read_is_never_a_yes(pull, diff):
    pull.diff = diff
    decision, red, _ = pull.judge()
    assert decision["owned"] is False and red


@pytest.mark.parametrize("fragment", [
    None, "", "class: cluster\npreReboot: false", "class: node\npreReboot: false\n",
    "preReboot: false\nclass: cluster\n", "class: cluster\npreReboot: false\n# x\n",
    # valid ones, that somebody added a line to
    "class: cluster\npreReboot: false\nsummary: A line.\n",
    "class: cluster\npreReboot: false\nhideUntilRelease: true\n",
])
def test_a_fragment_that_the_bot_does_not_write(pull, fragment):
    pull.fragment = fragment
    [reason] = pull.refused()
    assert "change fragment" in reason


# --- the lines ------------------------------------------------------------------------
def test_a_group_that_the_bump_left_out_is_no_reason(pull):
    # the chart of the other one is red: what is there is whole and right
    pull.head = pull.bumped(argocd=False)
    assert pull.judge()[0]["owned"] is True


def test_an_upgrade_path_step_is_a_place_too(pull):
    pull.cilium("1.19.11", OLD)
    assert pull.judge()[0]["owned"] is True         # not in the pull request
    pull.head = pull.head.replace("1.19.10", "1.19.11")
    assert pull.judge()[0]["owned"] is True
    pull.head = pull.head.replace("1.19.11", "1.19.12")
    assert len(pull.refused()) == 1


@pytest.mark.parametrize("change", [
    lambda text: text + "# x\n",
    lambda text: text + "\n",
    lambda text: text + "\n# x\n",
    lambda text: text.replace("# The shape", "# A shape"),
    lambda text: text.replace("\n", "\r\n"),
    lambda text: text.rstrip("\n"),
    lambda text: text.replace("https://argoproj.github.io/", "https://argoproj.example.org/"),
    lambda text: text.replace("ghcr.io/kalik1/", "quay.io/kalik1/"),
    lambda text: text.replace("plugin:0.3.1", "plugin:0.3.1@sha256:" + "e" * 64),
    # a part of a group: its other places stayed
    lambda text: text.replace("plugin:0.3.1", "plugin:0.3.0"),
    lambda text: text.replace('"v0.3.1"   # same', '"v0.3.0"   # same'),
    # versions that are no update of today: out of line, unknown, older, a hand-made pin
    lambda text: text.replace('"1.20.5"', '"1.20.6"'),
    lambda text: text.replace("v0.3.1", "v0.4.0"),
    lambda text: text.replace("10.20.12", "10.20.13"),
    lambda text: text.replace("10.20.12", "10.18.0"),
    lambda text: text.replace('"v1.3.1"', '"v1.3.2"'),
    lambda text: text.replace('"10.20.12"', "10.20.12"),
])
def test_a_line_that_the_bot_does_not_write(pull, change):
    changed = change(pull.head)
    assert changed != pull.head
    pull.head = changed
    [reason] = pull.refused()
    assert "of the release manifest is not what the bot writes" in reason


@pytest.mark.parametrize("head", ["", "{", "x: 1\n", "spec: {components: []}\n", b"\xff\xfe\0\0"])
def test_a_manifest_that_cannot_be_read(pull, head):
    pull.head = head
    assert pull.refused()


def test_a_manifest_that_contains_itself(pull):
    pull.head = pull.head.replace("  components:\n", "  components:\n    x: &x [*x]\n")
    decision, red, _ = pull.judge()
    assert decision["merge"] is False and red and decision["text"]


def test_a_manifest_with_nothing_of_a_bump(pull):
    pull.head = pull.bumped(hangar=False, argocd=False)
    assert pull.refused() == ["none of its lines is an update that the bot makes today"]


def test_a_version_younger_than_the_rule_is_not_the_bots(pull):
    # what a job that ran other people's code could have asked for
    pull.sources["github:kalik1/hangar"]["versions"].pop()
    pull.release("kalik1/hangar", "v0.3.1", YOUNG)
    [reason] = pull.refused()
    assert "is not what the bot writes" in reason


PLUGIN = "ghcr.io/kalik1/hangar-headlamp-plugin"


@pytest.mark.parametrize("digest, owned", [("e", True), ("f", False), ("d", False)])
def test_a_digest_is_the_one_that_the_registry_has_for_the_tag(pull, digest, owned):
    def pinned(version, letter):
        return "%s:%s@sha256:%s" % (PLUGIN, version, letter * 64)
    pull.edit(MANIFEST, PLUGIN + ":0.3.0", pinned("0.3.0", "d"))
    for version, letter in (("0.3.0", "d"), ("0.3.1", "e")):
        pull.add("oci:" + PLUGIN, version, OLD, digest="sha256:" + letter * 64)
    pull.head = pull.bumped().replace(pinned("0.3.1", "d"), pinned("0.3.1", digest))
    assert pull.judge()[0]["owned"] is owned


def test_an_update_that_the_policy_leaves_to_a_human(pull):
    path = pull.repo / POLICY
    doc = yaml.safe_load(path.read_text())
    doc["components"]["hangar"]["byHand"] = "a line in a test"
    path.write_text(yaml.safe_dump(doc))
    assert len(pull.refused()) == 1


# --- main -----------------------------------------------------------------------------
@pytest.mark.parametrize("path", [MANIFEST, POLICY, RELEASES])
def test_main_changed_what_the_bump_starts_from(pull, path):
    pull.main_changed = ["docs/rook.md", path]
    [reason] = pull.refused()
    assert "main changed `%s` after" % path in reason
    assert pull.confirm()[0]["merge"] is False


def test_other_changes_of_main_are_no_reason(pull):
    pull.main_changed = ["docs/rook.md", "bootc/Containerfile"]
    assert pull.judge()[0]["merge"] is True


@pytest.mark.parametrize("missing", CHECKS)
def test_without_a_required_check_github_would_not_hold_the_merge(pull, missing):
    checks = pull.rules[1]["parameters"]["required_status_checks"]
    checks.remove({"context": missing})
    [reason] = pull.refused()
    assert "main does not require the check `%s`" % missing in reason
    pull.rules = []
    assert len(pull.refused()) == 4


def test_the_required_checks_are_jobs_that_run_on_pull_requests():
    jobs = {job.get("name", name) for text in WORKFLOWS.values()
            if "pull_request" in triggers(yaml.safe_load(text))
            for name, job in yaml.safe_load(text)["jobs"].items()}
    assert set(CHECKS) <= jobs


# --- the required checks ----------------------------------------------------------------
@pytest.mark.parametrize("name", CHECKS)
@pytest.mark.parametrize("conclusion, why", [
    ("failure", "is red (failure)"), ("cancelled", "is red (cancelled)"),
    ("timed_out", "is red (timed_out)"), ("neutral", "is red (neutral)"),
    # GitHub would take this one
    ("skipped", "is red (skipped)"),
    (None, "did not end in time"),
    ("", "did not start"),
])
def test_a_required_check_that_is_not_green(pull, name, conclusion, why):
    pull.checks = [each for each in pull.checks if each["name"] != name]
    if conclusion != "":
        pull.checks.append(pull.check(9, name, conclusion))
    for switch in ("bot-owned", "report-only"):     # nobody would learn of it
        pull.switch = switch
        assert pull.refused(owned=True) == ["the required check %s %s" % (name, why)]
    pull.switch = "bot-owned"
    assert pull.confirm()[0]["merge"] is False


def test_a_check_that_ended_without_a_word_is_not_green(pull):
    pull.checks[-1] = dict(pull.check(3, "kind-e2e", None), status="completed")
    assert pull.refused(owned=True) == ["the required check kind-e2e is red (unknown)"]


def test_the_newest_run_of_a_check_counts_as_for_github(pull):
    pull.checks.append(pull.check(7, "kind-e2e", "failure"))
    pull.checks.insert(0, pull.check(8, "kind-e2e"))
    assert pull.judge()[0]["merge"] is True
    pull.checks.append(pull.check(9, "kind-e2e", None))
    assert pull.refused(owned=True) == ["the required check kind-e2e did not end in time"]


def test_a_check_of_another_app_is_not_it(pull):
    pull.checks[3] = pull.check(3, "kind-e2e", app="somebodys-app")
    assert pull.refused(owned=True) == ["the required check kind-e2e did not start"]


def test_other_checks_do_not_matter(pull):
    pull.checks.append(pull.check(9, "change-fragment", "failure"))
    assert pull.judge()[0]["merge"] is True


@pytest.mark.parametrize("change, written, code", [
    (lambda pull: None, HEAD, 0),
    (lambda pull: pull.checks.pop(), HEAD, 1),
    (lambda pull: pull.checks.append(pull.check(9, "kind-e2e", None)), HEAD, 1),
    # a red one is an end too, once the others have ended
    (lambda pull: pull.checks.append(pull.check(9, "kind-e2e", "failure")), HEAD, 0),
    (lambda pull: pull.checks.__setitem__(slice(2, 4), [pull.check(8, "kind-e2e", "failure")]),
     HEAD, 1),
    # this run pushed nothing: nothing to wait for
    (lambda pull: pull.checks.clear(), "", 0),
    # GitHub shows something else than what it pushed: true, or not yet up to date
    (lambda pull: pull.checks.clear(), OTHER, 3),
    (lambda pull: setattr(pull, "pull", None), HEAD, 3),
])
def test_when_the_wait_is_over(pull, change, written, code):
    change(pull)
    proc = run("bot-owned", "ended", "--facts", pull.facts(), "--written", written)
    assert proc.returncode == code and proc.stdout and not proc.stderr


@pytest.mark.parametrize("name", ["pull.json", "checks.json"])
def test_an_answer_that_does_not_come_is_no_end_of_the_wait(pull, name):
    facts = pull.facts()
    for text in (None, "{", "[1]"):
        (facts / name).unlink(missing_ok=True)
        if text:
            (facts / name).write_text(text)
        proc = run("bot-owned", "ended", "--facts", facts, "--written", HEAD)
        assert proc.returncode == 1


# --- how a person stops it -----------------------------------------------------------------
def review(state, author="gpillon", association="OWNER", at=TODAY + "T09:00:00Z"):
    return {"author": author, "association": association, "state": state, "at": at}


@pytest.mark.parametrize("change, how", [
    (["cluster", "hold"], "it has the label `hold`"),
    (["Hold"], "it has the label `hold`"),
    ({"draft": True}, "it is a draft"),
    ({"draft": None}, "it is a draft"),
    ([review("CHANGES_REQUESTED")], "`gpillon` asked for changes"),
    ([review("CHANGES_REQUESTED", "x", "COLLABORATOR")], "`x` asked for changes"),
    ([review("APPROVED"), review("CHANGES_REQUESTED")], "`gpillon` asked for changes"),
    # what he says later, or somebody else, does not take it back
    ([review("CHANGES_REQUESTED"), review("COMMENTED")], "`gpillon` asked for changes"),
    ([review("CHANGES_REQUESTED"), review("APPROVED", "x")], "`gpillon` asked for changes"),
    # a word for somebody that this code does not know
    ([review("CHANGES_REQUESTED", "x", "TRIAGER")], "`x` asked for changes"),
])
def test_a_person_stops_it(pull, change, how):
    if isinstance(change, dict):
        pull.pull.update(change)
    elif isinstance(change[0], str):
        pull.labels = change
    else:
        pull.reviews = change
    decision, red, text = pull.judge()
    # bot-owned all the same, and no news: a person knows
    assert (decision["owned"], decision["merge"], red) == (True, False, [])
    assert "Somebody stopped #300: %s." % how in text
    assert "Somebody stopped this:\n\n- %s\n" % how in decision["text"]
    # also when it comes after the verdict
    decision, red, _ = pull.confirm()
    assert (decision["merge"], red) == (False, []) and how in decision["comment"]["body"]


@pytest.mark.parametrize("reviews", [
    [review("CHANGES_REQUESTED"), review("APPROVED")],
    [review("CHANGES_REQUESTED"), review("DISMISSED")],
    [review("DISMISSED")], [review("COMMENTED")], [review("APPROVED")],
    # anybody can write one in a public repository
    [review("CHANGES_REQUESTED", "x", "NONE"), review("CHANGES_REQUESTED", "y", "CONTRIBUTOR")],
])
def test_what_does_not_stop_it(pull, reviews):
    pull.reviews = reviews
    pull.labels = ["on hold", "do-not-merge", "hold it"]    # only the exact name counts
    pull.comments = [{"id": 1, "author": "gpillon", "body": "hold on, do not merge"}]
    assert pull.judge()[0]["merge"] is True


def test_a_red_check_is_red_also_when_a_person_stopped_it(pull):
    pull.labels = ["hold"]
    pull.checks.pop()
    pull.main_changed = [POLICY]
    decision, red, _ = pull.judge()
    assert red == ["#300 waits for a human: the required check kind-e2e did not start"]
    assert "main changed" in decision["text"] and "label `hold`" in decision["text"]


def stop(at, event="labeled", label="hold"):
    return {"event": event, "label": label if event == "labeled" else None, "at": at}


LONG_AGO, JUST = "2026-12-08T09:59:59Z", "2026-12-08T10:00:00Z"     # 14 days before NOW
DRAFT = "convert_to_draft"      # as GitHub calls it in the events of real pull requests
FORGOTTEN = {
    "the label": ({}, [stop(LONG_AGO)]),
    "in another spelling": ({}, [stop(LONG_AGO, label="Hold")]),
    "two of them": ({}, [stop("2026-10-01T00:00:00Z"), stop(LONG_AGO)]),
    "another label since": ({}, [stop(LONG_AGO), stop(JUST, label="cluster")]),
    "a draft since": ({}, [stop(LONG_AGO), stop(JUST, DRAFT)]),
    "a draft": ({"draft": True}, [stop(LONG_AGO, DRAFT)]),
    # GitHub does not say since when: since the opening at most
    "no date": ({"created": LONG_AGO}, []),
    "a draft from the start": ({"draft": True, "created": LONG_AGO}, []),
}


@pytest.mark.parametrize("name", FORGOTTEN)
def test_a_stop_of_more_than_two_weeks_is_red(pull, name):
    change, pull.stops = FORGOTTEN[name]
    pull.pull.update(change)
    draft = "draft" in change
    pull.labels = [] if draft else ["cluster", "hold"]
    decision, [why], text = pull.judge()
    # nothing else changes: it is the bot's, and the comment says who stopped it
    assert (decision["owned"], decision["merge"]) == (True, False) and "Somebody stopped #300" in text
    assert "Somebody stopped this" in decision["text"]
    # what waits, since when, and what to do
    assert why.startswith("#300 %s since 2026-12-08. " % (
        "is a draft" if draft else "has the label `hold`"))
    assert ("Mark it as ready for review, or close it" if draft else
            "Take the label away, or close it") in why
    # with the switch off the bot merges nothing, so nobody waits for it
    pull.switch = "report-only"
    assert pull.judge()[1] == []


@pytest.mark.parametrize("change, labels, stops", [
    ({}, ["hold"], [stop(JUST)]),
    # it was taken off in between
    ({}, ["hold"], [stop(LONG_AGO), stop(JUST)]), ({}, ["hold"], [stop(JUST), stop(LONG_AGO)]),
    ({"draft": True}, [], [stop(LONG_AGO), stop(JUST, DRAFT)]),
    ({}, ["hold"], []),         # opened yesterday
])
def test_a_stop_of_two_weeks_is_no_news(pull, change, labels, stops):
    pull.pull.update(change)
    pull.labels, pull.stops = labels, stops
    decision, red, _ = pull.judge()
    assert decision["merge"] is False and red == []


def test_a_stop_that_is_over_is_over(pull):
    pull.stops = [stop(LONG_AGO), stop(LONG_AGO, DRAFT)]
    pull.reviews = [review("CHANGES_REQUESTED", at=LONG_AGO), review("APPROVED"),
                    review("DISMISSED", "x", at=LONG_AGO)]
    assert pull.judge()[0]["merge"] is True


@pytest.mark.parametrize("later", [[], [review("COMMENTED")], [review("APPROVED", "y")]])
def test_a_review_of_more_than_two_weeks_that_asks_for_changes_is_red(pull, later):
    pull.reviews = [review("CHANGES_REQUESTED", "x", "COLLABORATOR", LONG_AGO)] + later
    decision, [why], text = pull.judge()
    assert (decision["owned"], decision["merge"]) == (True, False) and "Somebody stopped #300" in text
    # what waits, since when, and who can end it
    assert why.startswith("#300 has a review of `x` that asks for changes since 2026-12-08. ")
    assert "`x` has to approve it, or somebody who can write here dismisses that review" in why
    pull.switch = "report-only"
    assert pull.judge()[1] == []


@pytest.mark.parametrize("reviews, red", [
    ([review("CHANGES_REQUESTED", at=JUST)], 0),
    # asked again since: that person looked at it
    ([review("CHANGES_REQUESTED", at=LONG_AGO), review("CHANGES_REQUESTED", at=JUST)], 0),
    # a stranger's stops nothing
    ([review("CHANGES_REQUESTED", "x", "NONE", LONG_AGO)], 0),
    ([review("CHANGES_REQUESTED", at=LONG_AGO), review("CHANGES_REQUESTED", "x", at=JUST)], 1),
    ([review("CHANGES_REQUESTED", at=LONG_AGO), review("CHANGES_REQUESTED", "x", at=LONG_AGO)], 2),
    # no date is no reason to wait in green
    ([review("CHANGES_REQUESTED", at=None)], 1),
])
def test_each_review_has_its_own_two_weeks(pull, reviews, red):
    pull.reviews = reviews
    assert len(pull.judge()[1]) == red


# --- a release on its way ---------------------------------------------------------------------
# TODAY is 2026-12-22, and NOW 10 o'clock.
@pytest.mark.parametrize("tags", [["v2.8.1"], ["v2.9.0", "v2.9.0-rc.1"], ["v2.8.10"]])
@pytest.mark.parametrize("tagged", ["2026-12-14T10:00:00Z", "2026-12-22T09:59:00Z"])
def test_no_merge_while_a_release_is_on_its_way(pull, tags, tagged):
    # a candidate that waits for its promotion, or a tag without a release yet:
    # nothing is wrong, so it is not red
    pull.tags.update(dict.fromkeys(tags, tagged))
    decision, red, text = pull.judge()
    assert (decision["owned"], decision["merge"], red) == (True, False, [])
    why = "the release %s is on its way" % tags[0]
    assert "#300 waits: " + why in text
    # and nothing starts the track after the promotion
    for said in (text, decision["text"]):
        assert why in said and "v2.8.0" in said and AGAIN in said
    assert "waits for a release" in decision["text"] and "by hand" not in decision["text"]
    decision, red, _ = pull.confirm()
    assert (decision["merge"], red) == (False, []) and why in decision["comment"]["body"]


def test_a_release_that_hangs_is_red(pull):
    # the promotion is every Thursday and wants 24 hours: 8 days are the longest
    # that a release waits when nothing is wrong
    pull.tags["v2.8.1"] = "2026-12-14T09:59:59Z"
    [reason] = pull.refused(owned=True)
    assert "the release v2.8.1 was tagged more than 8 days ago" in reason
    assert AGAIN in reason
    decision, red, _ = pull.confirm()
    assert decision["merge"] is False and len(red) == 1
    # one more that is only on its way changes nothing in that
    pull.tags["v2.8.2"] = TODAY + "T00:00:00Z"
    decision, red, text = pull.judge()
    assert red == ["#300 waits for a human: " + reason] and "v2.8.2 is on its way" in text


@pytest.mark.parametrize("change, how", [
    (lambda pull: setattr(pull, "switch", "report-only"), "merges nothing by itself yet"),
    (lambda pull: setattr(pull, "labels", ["hold"]), "Somebody stopped this"),
])
def test_a_release_that_hangs_is_no_news_when_nothing_would_merge(pull, change, how):
    pull.tags["v2.8.1"] = "2026-12-01T00:00:00Z"
    change(pull)
    decision, red, _ = pull.judge()
    assert (decision["merge"], red) == (False, [])
    assert how in decision["text"] and "v2.8.1" in decision["text"]


@pytest.mark.parametrize("date", [None, "", "now"])
def test_a_tag_without_a_date_could_not_be_checked(pull, date):
    pull.tags["v2.8.1"] = date
    decision, [reason], _ = pull.judge()
    assert decision["merge"] is False and "could not check #300: " in reason


@pytest.mark.parametrize("graph", [
    {"releases": [{"version": "2.8.0"}, {"version": "2.8.1", "blocked": True}]},
    {"releases": [{"version": "2.8.0"}],
     "clusterPatches": [{"version": "2.8.1", "imageRelease": "2.8.0", "blocked": True}]},
])
def test_a_release_that_was_given_up_is_not_on_its_way(pull, graph):
    pull.tags["v2.8.1"] = "2026-12-01T00:00:00Z"
    pull.graph = graph
    assert pull.judge()[0]["merge"] is True


@pytest.mark.parametrize("latest, tags", [
    (None, {"v2.8.0": OLD}), ("v2.8.0", {}), ("release", {"release": OLD}), ("v2.8.0", None),
    ("headlamp-plugin-v0.2.0", {"v2.8.0": OLD})])
def test_releases_that_cannot_be_read_are_never_a_yes(pull, latest, tags):
    pull.latest, pull.tags = latest, tags
    decision, [reason], _ = pull.judge()
    assert decision["merge"] is False and "could not check #300: " in reason


# --- facts that are not there ------------------------------------------------------------
# The last one is an error that no reader of a fact knows about (RecursionError).
@pytest.mark.parametrize("text", [None, "[1]", "{", "[" * 100000], ids=["none", "other", "cut", "deep"])
@pytest.mark.parametrize("name", ["commits.json", "diff", "main-changed", "rules.json",
                                  "checks.json", "reviews.json", "labels.json", "stops.json", "tags.json",
                                  "latest.json",
                                  "upstream.json", "head/manifest.yaml", "base/" + MANIFEST,
                                  "base/" + POLICY, "main/" + POLICY, "main/" + RELEASES])
def test_a_fact_that_is_not_there_is_never_a_yes(pull, name, text):
    facts = pull.facts()
    (facts / name).unlink()
    if text is not None:
        (facts / name).write_text(text)
    decision, red, _ = pull.judge(facts)
    assert decision["merge"] is False and red and decision["text"]
    if text is None:
        assert any("could not check #300: " in reason for reason in red)
    if name.split("/")[0] in ("upstream.json", "head", "base"):
        return      # the job with the key does not make the bump again
    decision, red, _ = pull.confirm(facts)
    assert decision["merge"] is False and red
    if text is None:
        # also when nothing merges yet, or a person stopped it: nobody would look
        pull.switch, pull.labels = "report-only", ["hold"]
        assert any("could not check #300: " in reason for reason in pull.judge(facts)[1])


def test_the_open_pull_request_must_be_known(pull):
    facts = pull.facts()
    for text in (None, "[]", "{}", "{"):
        (facts / "pull.json").unlink()
        if text:
            (facts / "pull.json").write_text(text)
        decision, red, _ = pull.judge(facts)
        assert (decision["number"], decision["merge"], decision["text"]) == (None, False, None)
        assert len(red) == 1 and "could not check the open pull request" in red[0]
        (facts / "pull.json").touch()


def test_no_open_pull_request_is_nothing_to_do(pull):
    pull.pull = None
    decision, red, text = pull.judge()
    assert (decision["number"], decision["merge"], decision["text"]) == (None, False, None)
    assert red == [] and "no open pull request" in text
    decision, red, _ = pull.confirm(number=None, head=None, merge=False)
    assert (decision["merge"], decision["comment"], red) == (False, None, [])


def test_a_source_that_does_not_answer_matters_only_to_its_own_update(pull):
    pull.sources["github:kube-vip/kube-vip"] = {"error": "HTTP 403"}
    decision, red, text = pull.judge()
    assert decision["merge"] is True and red == []
    pull.sources["github:kalik1/hangar"] = {"error": "HTTP 403"}
    pull.refused()
    assert "could not check the updates of hangar: github:kalik1/hangar: HTTP 403" in \
        pull.judge()[2]


# --- the switch ----------------------------------------------------------------------------
def test_report_only_prints_the_verdict_and_merges_nothing(pull):
    pull.switch = "report-only"
    decision, red, text = pull.judge()
    assert (decision["owned"], decision["merge"], red) == (True, False, [])
    assert "#300 is bot-owned" in text and "report-only" in text
    assert "autoMerge: report-only" in decision["text"] and "would have merged" in decision["text"]
    # a no is no news either while nothing merges
    pull.head += "# x\n"
    decision, red, text = pull.judge()
    assert (decision["owned"], decision["merge"], red) == (False, False, [])
    assert "is not what the bot writes" in text
    assert "is not what the bot writes" in decision["text"]


@pytest.mark.parametrize("value", [None, True, "on", "yes", "bot_owned", ["bot-owned"]])
def test_a_switch_that_is_not_understood_is_off_and_red(pull, value):
    pull.switch = value
    for decision, red, _ in (pull.judge(), pull.confirm()):
        assert decision["merge"] is False
        assert len(red) == 1 and "autoMerge is not report-only or bot-owned" in red[0]


@pytest.mark.parametrize("more", ["autoMerge: bot-owned", "autoMerge: report-only",
                                  '"autoMerge": bot-owned', "autoMerge : bot-owned"])
@pytest.mark.parametrize("where", ["above", "below"])
def test_a_switch_that_is_there_twice_is_off_and_red(pull, more, where):
    # YAML takes the last one, and a person who stops the bot may have written the first
    setattr(pull, where, more + "\n")
    for decision, red, _ in (pull.judge(), pull.confirm()):
        assert decision["merge"] is False
        assert len(red) == 1 and "exactly one line has to begin with `autoMerge:`" in red[0]


def test_the_switch_is_the_one_of_main_now(pull):
    # not the one of the commit that the branch was made on, nor of the checkout
    for value, merges in (("bot-owned", True), ("report-only", False)):
        pull.switch = value
        path = pull.repo / POLICY
        doc = yaml.safe_load(path.read_text())
        path.write_text(yaml.safe_dump(dict(doc, autoMerge="report-only" if merges
                                            else "bot-owned")))
        assert pull.judge()[0]["merge"] is merges and pull.confirm()[0]["merge"] is merges


def test_the_repository_has_a_switch_that_is_understood(monkeypatch):
    monkeypatch.syspath_prepend(UPGRADE)
    from release_planner.policy import load_auto_merge
    assert load_auto_merge(os.path.join(REPO, POLICY)) in (True, False)


# --- the job with the key --------------------------------------------------------------------
@pytest.mark.parametrize("branch", ["bot/cluster-track", "bot/cluster-track.2", "bot/cluster-track.10"])
def test_the_merge_that_the_script_makes(pull, branch):
    pull.pull["headRef"] = branch
    assert pull.judge()[0]["merge"] is True
    decision, red, text = pull.confirm()
    assert (decision["merge"], decision["number"], decision["head"]) == (True, 300, HEAD)
    assert red == [] and "The bot merges #300 at aaaaaaa." in text
    assert decision["comment"] is None
    # nothing that a person can edit is in the message: [skip ci] builds nothing
    assert decision["subject"] == "Merge pull request #300 from gpillon/" + branch
    assert RUN_URL in decision["message"] and "Nobody has read" in decision["message"]


@pytest.mark.parametrize("told, why", [
    ({"number": 400}, "the bot's open pull request is #300"),
    ({"head": OTHER}, "the last commit is aaaaaaa, and the verdict is about ccccccc"),
])
@pytest.mark.parametrize("merge", [True, False])
def test_a_verdict_about_something_else_does_nothing(pull, told, why, merge):
    decision, red, _ = pull.confirm(merge=merge, text=None if merge else MARKER + "x", **told)
    assert (decision["merge"], decision["number"], decision["comment"]) == (False, None, None)
    assert red == ["the job with the bot's key did nothing, because " + why]


@pytest.mark.parametrize("changes", [
    {"headRepo": "somebody/k4all"}, {"headRef": "main"}, {"author": "gpillon"},
    {"base": "dev/bootc"}])
def test_a_pull_request_that_is_not_the_bots_any_more(pull, changes):
    pull.pull.update(changes)
    decision, red, _ = pull.confirm()
    assert (decision["merge"], decision["number"], decision["comment"]) == (False, None, None)
    assert len(red) == 1 and "did nothing, because" in red[0]


@pytest.mark.parametrize("merge", [True, False])
def test_a_person_who_was_faster_is_no_fault(pull, merge):
    # merged or closed by hand after the verdict
    pull.pull = None
    decision, red, text = pull.confirm(merge=merge, text=None if merge else MARKER + "x")
    assert (decision["merge"], decision["number"], decision["comment"], red) == \
        (False, None, None, [])
    assert "#300 is no longer open: somebody merged or closed it" in text


@pytest.mark.parametrize("told", [
    {"head": ""}, {"head": None}, {"head": HEAD[:7]}, {"head": HEAD + "\n"}, {"number": "300"},
    {"number": True}, {"number": "300/../../x"}, {"merge": "true"}, {"merge": 1}, {"merge": None},
    {"judged": None}, {"judged": "now"}, {"text": 1},
    # only the comment that the planner writes
    {"merge": False, "text": "@octocat"},
])
def test_a_verdict_in_another_form_does_nothing(pull, told):
    decision, red, _ = pull.confirm(**told)
    assert (decision["merge"], decision["number"], decision["comment"]) == (False, None, None)
    assert len(red) == 1 and "not in the format of `bot-owned judge`" in red[0]


@pytest.mark.parametrize("text", ["", "{}", "[]", "null"])
def test_no_verdict_at_all_does_nothing(pull, text):
    path = pull.path / "told"
    path.write_text(text)
    decision, red, _ = pull.command("confirm", "--told", path, "--now", NOW, "--attempt", 1,
                                    "--run-url", RUN_URL)
    assert decision["merge"] is False and len(red) == 1


@pytest.mark.parametrize("attempt", [2, 10, 0])
def test_a_new_attempt_of_an_old_run_never_merges(pull, attempt):
    decision, [reason], _ = pull.confirm(attempt=attempt)
    assert decision["merge"] is False and "a new attempt of an older run" in reason
    # and is no news when there was nothing to merge
    assert pull.confirm(attempt=attempt, merge=False, text=MARKER + "x")[1] == []


@pytest.mark.parametrize("now, merges", [
    (TODAY + "T10:30:00Z", True), (TODAY + "T10:30:01Z", False), (TODAY + "T09:59:59Z", False)])
def test_a_yes_has_an_end(pull, now, merges):
    # the job can wait for a runner, or for somebody's approval
    decision, red, _ = pull.confirm(now=now)
    assert decision["merge"] is merges and len(red) == (0 if merges else 1)


@pytest.mark.parametrize("change", [
    lambda pull: pull.commits.append(pull.commit(OTHER, HEAD, author="gpillon")),
    lambda pull: setattr(pull, "diff", pull.diff + raw("M", "AGENTS.md")),
    lambda pull: setattr(pull, "fragment", "class: node\n"),
    lambda pull: setattr(pull, "rules", []),
])
def test_what_github_shows_is_looked_up_again(pull, change):
    change(pull)
    decision, red, _ = pull.confirm()
    assert decision["merge"] is False and red and "waits for a human" in decision["comment"]["body"]


def test_a_no_is_never_turned_into_a_yes(pull):
    decision, red, _ = pull.confirm(merge=False, text=MARKER + "This waits")
    assert (decision["merge"], red) == (False, [])
    assert decision["comment"] == {"id": None, "body": MARKER + "This waits"}


def test_what_github_answers_when_it_does_not_merge(pull):
    path = pull.path / "confirmed.json"
    path.write_text(json.dumps(pull.confirm()[0]))
    answer = pull.path / "answer"
    answer.write_text("X Pull request #300 is not mergeable:\nthe base branch policy says no @x\n")
    decision, [reason], _ = pull.command("refused", "--told", path, "--answer", answer)
    assert decision["merge"] is False
    assert reason == ("#300 waits for a human: GitHub did not merge it: `X Pull request #300 is "
                      "not mergeable: the base branch policy says no @x`")
    assert "GitHub did not merge it" in decision["comment"]["body"]


# --- the comment -----------------------------------------------------------------------------
def test_the_comment_says_it_once(pull):
    def comment():
        text = pull.judge()[0]["text"]
        return pull.confirm(merge=False, text=text)[0]["comment"]
    pull.head += "# x\n"
    first = comment()
    assert first["id"] is None and first["body"].startswith(MARKER)
    assert "waits for a human" in first["body"] and "CONTRIBUTING.md" in first["body"]
    # other people's comments are not it, whatever they say
    pull.comments = [{"id": 1, "author": "gpillon", "body": first["body"]},
                     {"id": 2, "author": BOT, "body": "Nothing is left to move"}]
    assert comment() == first
    pull.comments.append({"id": 3, "author": BOT, "body": first["body"].replace("\n", "\r\n")})
    assert comment() is None
    # another reason: the same comment, with the new text
    pull.fragment = "x"
    second = comment()
    assert second["id"] == 3 and "change fragment" in second["body"]


def test_the_comment_does_not_stay_wrong_after_the_merge(pull):
    pull.comments = [{"id": 3, "author": BOT, "body": MARKER + "This waits"}]
    again = pull.confirm()[0]["comment"]
    assert again["id"] == 3 and "merged this by itself" in again["body"]


def test_without_the_list_of_comments_it_says_nothing_twice(pull):
    facts = pull.facts()
    (facts / "comments.json").unlink()
    decision, _, text = pull.confirm(facts, merge=False, text=MARKER + "x")
    assert decision["comment"] is None and "none was written" in text


def test_the_comments_link_to_a_part_of_the_docs_that_is_there(pull):
    pull.head += "# x\n"
    [anchor] = re.findall(r"CONTRIBUTING\.md#([\w-]+)", pull.judge()[0]["text"])
    with open(os.path.join(REPO, "CONTRIBUTING.md"), encoding="utf-8") as fh:
        titles = re.findall(r"^#+ (.+)$", fh.read(), re.M)
    assert anchor in [re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-") for title in titles]


def test_the_texts_say_how_to_stop_it_and_what_the_yes_does_not_say(monkeypatch):
    monkeypatch.syspath_prepend(UPGRADE)
    from release_planner import bot_owned, cluster_track
    with open(os.path.join(REPO, "CONTRIBUTING.md"), encoding="utf-8") as fh:
        docs = " ".join(fh.read().split())
    body = cluster_track.body([], [], [], [], RUN_URL)
    for text in (docs, body):
        assert "label `%s`" % bot_owned.HOLD in text and "draft" in text and "review" in text
        assert "only a label with exactly this name counts" in text
        assert cluster_track.NO_PROOF in text


# --- the jobs of cluster-track.yaml, on the fake GitHub ------------------------------------------
TRACK = yaml.safe_load(WORKFLOWS["cluster-track.yaml"])
SLEEP = """#!/usr/bin/env python3
# A minute of the wait: the next of state["later"] happens; "main" is its new commit.
import json, os, subprocess
path = os.environ["STATE"]
state = json.load(open(path))
state["slept"] = state.get("slept", 0) + 1
state.update((state.get("later") or [{}]).pop(0))
assert state["slept"] < 20, "it waits for ever"
if state.get("main"):
    subprocess.run(["git", "-C", os.environ["ORIGIN"], "update-ref", "refs/heads/main",
                    state.pop("main")], check=True)
json.dump(state, open(path, "w"))
"""


class Run:
    """One run of the cluster track: its jobs do what the workflow file says, step
    by step. Only the actions are played, which are few, and of the job `bump` all but
    the step of a dry run (says())."""

    def __init__(self, github, patch=1, attempt=1, wait=None, bump=True, event="schedule",
                 dry_run=None, ref="refs/heads/main", take_now=None):
        self.github, self.attempt, self.wait = github, attempt, wait
        self.given = {"github.event_name": event, "inputs.dry_run": dry_run, "github.ref": ref,
                      "inputs.take_now": take_now}
        self.sha = github.git(github.origin, "rev-parse", "main").strip()
        self.artifacts = github.path / "artifacts"
        shutil.rmtree(self.artifacts, ignore_errors=True)
        github.offer(patch)
        shutil.copytree(github.bump(patch), self.artifacts / "bump")
        (self.artifacts / "bump" / "verdict-bump.json").write_text(
            json.dumps({"track": "cluster", "red": [] if bump else ["bump is red"]}))
        self.jobs = {"bump": {"result": "success" if bump else "failure", "log": "",
                              "outputs": {"due": "true", "decided": "true"}}}

    def value(self, expression, steps):
        kind, _, rest = expression.partition(".")
        if kind in ("needs", "steps"):
            name, outputs, key = rest.split(".")
            assert outputs == "outputs"
            known = (self.jobs.get(name, {"outputs": {}})["outputs"] if kind == "needs"
                     else steps.get(name, {}))
            return known.get(key, "")
        return {"github.token": "default-token", "github.server_url": "https://github.com",
                "github.repository": "gpillon/k4all", "github.run_id": "7",
                "runner.temp": str(self.github.path / "temp"), **self.given,
                "vars.K4ALL_BOT_CLIENT_ID": "id", "secrets.K4ALL_BOT_PRIVATE_KEY": "key",
                }[expression]

    def expression(self, text, steps, needs=()):
        """What GitHub makes of ``text``, for the few forms that the file has."""
        if text == "toJSON(needs)":
            return json.dumps({name: self.jobs[name] for name in needs if name in self.jobs})
        text = re.sub(r"!(?=inputs\.)", "not ", text)
        text = re.sub(r"\b(needs|github|steps|vars|secrets|runner|inputs)\.[\w.-]+",
                      lambda found: repr(self.value(found[0], steps)), text)
        for old, new in (("!cancelled()", "True"), ("!(", "not ("), ("&&", " and "), ("||", " or "),
                         ("success()", "True"), ("== false", "is False")):
            text = text.replace(old, new)
        return eval(text.strip(), {"__builtins__": {}})

    def expand(self, text, steps, needs=()):
        def made(found):
            value = self.expression(found[1], steps, needs)
            return "" if value is None else str(value)      # an input that the clock does not give
        return re.sub(r"\$\{\{ (.+?) \}\}", made, str(text))

    def starts(self, job):
        condition = job.get("if", "success()").replace("${{", "").replace("}}", "")
        needs = job["needs"] if isinstance(job["needs"], list) else [job["needs"]]
        if "cancelled()" not in condition and "always()" not in condition:
            if any(self.jobs[name]["result"] != "success" for name in needs):
                return False
        return self.expression(condition, {})

    def shell(self, job, step, steps, needs, work, temp):
        """Runs one step; (what it prints, its outputs, its exit code)."""
        output = temp / "output"
        output.write_text("")
        env = dict(self.github.env, GITHUB_OUTPUT=str(output), RUNNER_TEMP=str(temp),
                   GITHUB_RUN_ATTEMPT=str(self.attempt), GITHUB_REPOSITORY="gpillon/k4all",
                   GITHUB_STEP_SUMMARY=str(temp / "summary"))
        env.pop("GH_TOKEN")
        for holder in (TRACK, job, step):
            env.update({key: self.expand(value, steps, needs)
                        for key, value in holder.get("env", {}).items()})
        if self.wait is not None:
            env["WAIT_MINUTES"] = str(self.wait)
        proc = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=work, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                              check=False, timeout=120)
        return proc.stdout, dict(line.split("=", 1) for line in output.read_text().splitlines()), \
            proc.returncode

    def places(self):
        """An empty work tree and an empty folder for a job."""
        work, temp = self.github.path / "checkout", self.github.path / "temp"
        for old in (work, temp):
            shutil.rmtree(old, ignore_errors=True)
            old.mkdir()
        return work, temp

    def says(self):
        """The step of the job `bump` that says what the bot would do; its text, or None
        when it does not run."""
        job, steps = TRACK["jobs"]["bump"], {"bump": {"decided": "true"}}
        [step] = [each for each in job["steps"] if "bot-pull-request.sh" in each.get("run", "")]
        if not self.expression(step["if"].replace("${{", "").replace("}}", ""), steps):
            return None
        work, temp = self.places()
        self.github.git(self.github.path, "clone", "--quiet", self.github.origin, work)
        shutil.copytree(self.artifacts / "bump", work / "bump")
        text, _, code = self.shell(job, step, steps, (), work, temp)
        self.jobs["bump"]["log"] += text
        if code:
            self.jobs["bump"]["result"] = "failure"
        return text

    def job(self, name):
        """Runs one job; its result, or "skipped"."""
        job = TRACK["jobs"][name]
        mine = self.jobs[name] = {"result": "skipped", "outputs": {}, "log": ""}
        if not self.starts(job):
            return mine["result"]
        mine["result"] = "success"
        work, temp = self.places()
        steps, needs = {}, job["needs"] if isinstance(job["needs"], list) else [job["needs"]]
        for step in job["steps"]:
            condition = step.get("if", "")
            if condition != "${{ !cancelled() }}" and (
                    mine["result"] == "failure"
                    or condition and not self.expression(condition, steps)):
                continue
            options = {key: self.expand(value, steps) for key, value in step.get("with", {}).items()}
            if "run" in step:
                text, steps[step.get("id")], code = self.shell(job, step, steps, needs, work, temp)
                mine["log"] += text
                if code and not step.get("continue-on-error"):
                    mine["result"] = "failure"
                    # a script can end without a word: -13 or 141 is a pipe that broke
                    mine.setdefault("failed", []).append(
                        '"%s" ended with %d' % (step.get("name", step.get("id")), code))
                continue
            action = step["uses"].partition("@")[0]
            if action == "actions/create-github-app-token":
                steps[step["id"]] = {"token": "app-token"}
                mine["token"] = True
            elif action == "actions/checkout":
                if (work / ".git").exists():        # a second one, over the first
                    self.github.git(work, "fetch", "--quiet", "--prune", "origin")
                    self.github.git(work, "clean", "--quiet", "-ffdx")
                else:
                    self.github.git(self.github.path, "clone", "--quiet", self.github.origin, work)
                self.github.git(work, "checkout", "--quiet", "--force", "-B", "main",
                                self.commit_of(options["ref"]) if "ref" in options else self.sha)
            elif action == "azure/setup-helm":
                assert options["version"].startswith("v")
            elif action == "actions/upload-artifact":
                source = work / options["path"]
                target = self.artifacts / options["name"]
                shutil.rmtree(target, ignore_errors=True)
                if source.is_dir():
                    shutil.copytree(source, target)
                elif source.exists():
                    target.mkdir()
                    shutil.copy(source, target)
            else:
                assert action == "actions/download-artifact"
                for each in self.artifacts.iterdir():
                    if options.get("name", each.name) == each.name:
                        shutil.copytree(each, work / options["path"], symlinks=True,
                                        dirs_exist_ok=True)
        mine["outputs"] = {key: self.expand(value, steps)
                           for key, value in job.get("outputs", {}).items()}
        return mine["result"]

    @staticmethod
    def commit_of(ref):
        return ref if re.fullmatch("[0-9a-f]{40}", ref) else "origin/" + ref.removeprefix("refs/heads/")

    def decision(self):
        return json.loads(self.jobs["bot-owned"]["outputs"]["decision"])


class Merging(GitHub):
    """The fake GitHub with this repository's scripts on its main, and the switch
    on."""

    def __init__(self, path):
        super().__init__(path)
        (path / "bin" / "sleep").write_text(SLEEP)
        (path / "bin" / "sleep").chmod(0o755)
        self.env["UPSTREAM"] = str(path / "upstream.json")

    def seed(self, tree):
        shutil.copytree(UPGRADE, tree / "bootc" / "upgrade", dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__"))
        tool = "bootc/overlay/usr/local/bin/k4all-upgrade"
        (tree / tool).parent.mkdir(parents=True)
        shutil.copy(os.path.join(REPO, tool), tree / tool)
        # the one thing that asks somebody else than GitHub
        (tree / "bootc/upgrade/watch-facts/upstream.sh").write_text(
            'cp "$UPSTREAM" "$1/upstream.json"\n')
        self.switch("bot-owned", tree)

    @staticmethod
    def switch(value, tree):
        path = tree / POLICY
        path.write_text(re.sub("(?m)^autoMerge: .*$", "autoMerge: " + value, path.read_text()))

    def switch_on_main(self, value):
        self.switch(value, self.path / "seed")
        self.commit_on_main()

    def commit_on_main(self, **files):
        seed = self.path / "seed"
        for name, text in files.items():
            (seed / name).write_text(text)
        self.git(seed, "add", "-A")
        self.git(seed, "-c", "user.name=x", "-c", "user.email=me@example.org",
                 "commit", "--quiet", "--allow-empty", "-m", "x")
        self.git(seed, "pull", "--quiet", "--no-rebase", "--no-edit", self.origin, "main")
        self.git(seed, "push", "--quiet", self.origin, "HEAD:refs/heads/main")

    def offer(self, patch):
        """Upstream has MetalLB in the version of ``patch``."""
        rows = [{"version": version, "date": "2026-10-01T00:00:00Z", "url": "https://x"}
                for [move] in [self.bumped(each)[0] for each in (1, max(patch, 1))]
                for version in (move["from"], move["to"])]
        (self.path / "upstream.json").write_text(json.dumps(
            {"sources": {"github:metallb/metallb": {"versions": rows}}}))

    def push_to_the_branch(self, **files):
        """A person who can write pushes to the bot's branch."""
        tree = self.path / "person"
        shutil.rmtree(tree, ignore_errors=True)
        self.git(self.path, "clone", "--quiet", "--branch", "bot/cluster-track", self.origin, tree)
        for name, text in (files or {"mine": "x"}).items():
            (tree / name).write_text(text)
        self.commit(tree, "bot/cluster-track")

    def tag(self, name, when=None):
        """An annotated tag on main, as the releases have, made at ``when``."""
        subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=me@example.org", "tag",
                        "--force", "-m", "x", name, "main"], cwd=self.origin, check=True,
                       capture_output=True, env=dict(
                           self.env, GIT_COMMITTER_DATE="%d +0100" % (when or time.time())))

    def track(self, patch=1, **options):
        """One whole run."""
        track = Run(self, patch, **options)
        for name in ("pull-request", "bot-owned", "merge", "report"):
            track.job(name)
        return track

    def pull(self, **changes):
        [mine] = self.pulls()[-1:]
        if changes:
            self.save(pulls=self.pulls()[:-1] + [dict(mine, **changes)])
        return dict(mine, **changes)

    def merges(self):
        return [call for call in self.saved("calls")
                if call[:2] == ["pr", "merge"] and "--disable-auto" not in call]

    def issue(self):
        """The text of the track's open issue, or None."""
        [body] = [each["body"] for each in self.saved("issues")] or [None]
        return body


@pytest.fixture
def merging(tmp_path):
    github = Merging(tmp_path)
    github.tag("v2.8.0")
    return github


def results(track):
    return [track.jobs[name]["result"] for name in ("pull-request", "bot-owned", "merge", "report")]


def test_the_track_merges_what_it_wrote(merging):
    track = merging.track()
    assert results(track) == ["success"] * 4, "\n".join(
        job["log"] for job in track.jobs.values())
    assert merging.pull()["merged"] is True and merging.issue() is None
    [call] = merging.merges()
    assert "--auto" not in call and "--admin" not in call
    # main has the bump, in a merge commit that names no text of the pull request
    assert merging.git(merging.origin, "show", "main:" + MANIFEST) == merging.bumped(1)[1]
    message = merging.git(merging.origin, "log", "-1", "--format=%B", "main")
    assert message.startswith("Merge pull request #300 from gpillon/bot/cluster-track\n")
    assert RUN_URL in message and merging.pull()["title"] not in message
    assert merging.saved("comments") == []
    # and the next bump is a pull request of its own
    merging.git(merging.path / "seed", "pull", "--quiet", merging.origin, "main")
    merging.track()
    assert [each["merged"] for each in merging.pulls()] == [True, True]


def test_in_report_only_it_waits_and_says_so_once(merging):
    merging.switch_on_main("report-only")
    for patch in (1, 2):
        track = merging.track(patch)
        assert results(track) == ["success"] * 4 and track.decision()["owned"] is True
    assert merging.merges() == [] and merging.pull()["state"] == "open"
    [said] = merging.saved("comments")
    assert "would have merged this" in said and merging.issue() is None


@pytest.mark.parametrize("switch", ["bot-owned", "report-only"])
def test_a_red_required_check_reaches_the_issue(merging, switch):
    merging.switch_on_main(switch)
    checks = merging.saved("checks")
    merging.save(checks=dict(checks, **{"kind-e2e": "failure"}))
    track = merging.track()
    assert results(track) == ["success", "failure", "success", "success"]
    assert "- #300 waits for a human: the required check kind-e2e is red (failure)\n" in \
        merging.issue()
    assert merging.merges() == [] and "kind-e2e is red" in merging.saved("comments")[0]
    # the next run, on a new commit, is green: the issue closes
    merging.save(checks=checks)
    merging.track(2)
    assert merging.issue() is None and bool(merging.merges()) is (switch == "bot-owned")


@pytest.mark.parametrize("word", ["", None])
def test_a_wait_that_ran_out_reaches_the_issue(merging, word):
    checks = dict(merging.saved("checks"), **{"kind-e2e": word})
    merging.save(checks={name: word for name, word in checks.items() if word is not None})
    track = merging.track(wait=0)
    assert "did not end in 0 minutes" in track.jobs["bot-owned"]["log"]
    assert ("the required check kind-e2e did not %s" % ("start" if word is None else "end in time")
            in merging.issue())
    assert merging.merges() == []


def test_it_waits_for_the_checks_of_the_commit_that_it_pushed(merging):
    green = merging.saved("checks")
    running = dict.fromkeys(green, "")
    merging.save(checks={}, later=[{"checks": running}, {}, {"checks": green}])
    merging.track()
    assert merging.saved("slept") == 3 and merging.pull()["merged"] is True


def test_all_pages_of_what_github_lists_are_read(merging):
    # GitHub's pages have 30 or 100, and these have two
    merging.save(page=2)
    merging.track()
    assert merging.pull()["merged"] is True
    merging.git(merging.path / "seed", "pull", "--quiet", merging.origin, "main")
    merging.run(1)
    said = [{"user": {"login": name}, "author_association": "OWNER", "state": state,
             "submitted_at": ago(1)}
            for name, state in (("a", "COMMENTED"), ("b", "APPROVED"), ("c", "CHANGES_REQUESTED"))]
    labels = [{"name": name} for name in ("cluster", "x", "hold")]
    for stop in ({"reviews": said}, {"reviews": [], "labels": labels}):
        merging.pull(**stop)
        merging.track()
        assert len(merging.merges()) == 1 and "Somebody stopped" in merging.saved("comments")[0]


@pytest.mark.parametrize("old", ["no pull request", "its old head"])
def test_the_first_answer_after_the_push_can_be_an_old_one(merging, old):
    track = Run(merging)
    track.job("pull-request")
    opened = merging.pulls()
    main = merging.git(merging.origin, "rev-parse", "main").strip()
    before = [] if old == "no pull request" else [dict(opened[0], sha=main)]
    # two such answers count only one after the other
    merging.save(checks={}, pulls=before, later=[
        {"pulls": opened, "checks": dict.fromkeys(CHECKS, "")}, {"pulls": before},
        {"pulls": opened, "checks": dict.fromkeys(CHECKS, "success")}])
    for name in ("bot-owned", "merge", "report"):
        track.job(name)
    assert merging.pull().get("merged") is True and merging.issue() is None


def test_the_wait_ends_when_somebody_pushes(merging):
    merging.save(checks={})
    track = Run(merging)
    track.job("pull-request")
    merging.push_to_the_branch()
    track.job("bot-owned")
    # once it said so twice, a minute apart
    assert merging.saved("slept") == 1 and track.decision()["merge"] is False


def test_a_merge_that_github_refuses_reaches_the_issue(merging):
    answer = "GraphQL: Resource not accessible by integration (mergePullRequest)"
    merging.save(refuses=answer)
    track = merging.track()
    assert results(track) == ["success", "success", "failure", "success"]
    assert "GitHub did not merge it: `%s`" % answer in merging.issue()
    [said] = merging.saved("comments")
    assert "GitHub did not merge it" in said
    merging.save(refuses=None)
    merging.track(2)
    assert merging.pull()["merged"] is True and merging.issue() is None
    [said] = merging.saved("comments")
    assert "merged this by itself" in said


def test_an_answer_that_got_lost_is_no_refusal(merging):
    # GitHub merged it, and then its answer did not come
    merging.save(lost="non-200 OK status code: 502 Bad Gateway")
    track = merging.track()
    assert results(track) == ["success"] * 4 and "Merged #300" in track.jobs["merge"]["log"]
    assert merging.pull()["merged"] is True
    assert merging.issue() is None and merging.saved("comments") == []


def test_a_merge_of_another_commit_is_not_the_bots(merging):
    # somebody pushed and merged that in the second before
    merging.save(refuses="Head branch was modified. Review and try the merge again.",
                 meanwhile={"state": "closed", "merged": True, "sha": OTHER})
    track = merging.track()
    assert track.jobs["merge"]["result"] == "failure" and "Merged #" not in track.jobs["merge"]["log"]
    assert "GitHub did not merge it: `Head branch was modified" in merging.issue()


def test_a_person_who_merges_it_first(merging):
    track = Run(merging)
    track.job("pull-request")
    track.job("bot-owned")
    merging.pull(state="closed", merged=True)
    for name in ("merge", "report"):
        assert track.job(name) == "success"
    assert merging.merges() == [] and merging.issue() is None


def test_what_could_not_be_checked_reaches_the_issue(merging):
    track = Run(merging)
    track.job("pull-request")
    (merging.path / "upstream.json").unlink()
    for name in ("bot-owned", "merge", "report"):
        track.job(name)
    assert "could not check #300: no upstream.json" in merging.issue()
    assert merging.merges() == []


@pytest.mark.parametrize("dead", ["bot-owned", "merge"])
def test_a_job_that_died_reaches_the_issue(merging, dead):
    # no decision, or no verdict
    track = Run(merging)
    track.job("pull-request")
    if dead == "merge":
        track.job("bot-owned")
        (merging.path / "bin" / "date").write_text("#!/bin/sh\nexit 1\n")
        (merging.path / "bin" / "date").chmod(0o755)
    else:
        track.jobs["bot-owned"] = {"result": "failure", "outputs": {}, "log": ""}
    assert track.job("merge") == ("failure" if dead == "merge" else "skipped")
    track.job("report")
    assert "no verdict in verdict-%s.json" % dead in merging.issue() and merging.merges() == []


# --- report-only on main counts at once --------------------------------------------------------
def test_the_switch_goes_off_while_the_checks_run(merging):
    track = Run(merging)
    track.job("pull-request")
    track.job("bot-owned")
    assert track.decision()["merge"] is True
    merging.switch_on_main("report-only")
    assert track.job("merge") == "success" and merging.merges() == []


def test_a_new_attempt_of_a_run_from_before_the_switch_went_off(merging):
    # upstream did not answer the judge of the old run
    old = Run(merging)
    old.job("pull-request")
    (merging.path / "upstream.json").rename(merging.path / "kept")
    assert old.job("bot-owned") == "failure"
    (merging.path / "kept").rename(merging.path / "upstream.json")
    merging.switch_on_main("report-only")
    merging.track()
    # "Re-run failed jobs": the old commit, whose own switch is on, and the
    # outputs of the first attempt
    old.jobs["pull-request"]["outputs"]["head"] = merging.git(
        merging.origin, "rev-parse", "bot/cluster-track").strip()
    old.attempt = 2
    for name in ("bot-owned", "merge", "report"):
        old.job(name)
    assert old.decision()["merge"] is False and merging.merges() == []


def test_a_new_attempt_never_merges_what_the_first_one_judged(merging):
    track = Run(merging)
    track.job("pull-request")
    track.job("bot-owned")
    track.attempt = 2
    assert track.job("merge") == "failure" and merging.merges() == []
    track.job("report")
    assert "a new attempt of an older run" in merging.issue()


# --- the job with the key is told something wrong --------------------------------------------------
@pytest.mark.parametrize("wrong", ["number", "head", "comment"])
def test_a_verdict_about_somebody_elses_pull_request(merging, wrong):
    merging.run(1)
    merging.git(merging.origin, "branch", "somebody/feature", "bot/cluster-track")
    mine = merging.pull()
    merging.save(pulls=[mine, dict(mine, number=400, ref="somebody/feature",
                                   user={"login": "evil"})])
    head = merging.git(merging.origin, "rev-parse", "bot/cluster-track").strip()
    told = {"number": 300, "head": head, "judged": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                                                 time.gmtime()),
            "owned": True, "merge": True, "text": None}
    told.update({"number": {"number": 400}, "head": {"head": "a" * 40},
                 "comment": {"merge": False, "text": "x", "comment": {"id": "../x", "body": "x"}},
                 }[wrong])
    track = Run(merging)
    track.jobs["bot-owned"] = {"result": "success", "outputs": {"decision": json.dumps(told)}}
    before = len(merging.saved("calls"))
    assert track.job("merge") == "failure"
    calls = merging.saved("calls")[before:]
    assert calls and all(call[0] == "GET" for call in calls)
    assert [each["state"] for each in merging.pulls()] == ["open", "open"]


# --- a person ------------------------------------------------------------------------------------
def test_a_stop_lasts_until_a_person_takes_it_back(merging):
    asks = {"user": {"login": "gpillon"}, "author_association": "OWNER",
            "state": "CHANGES_REQUESTED", "submitted_at": ago(1)}
    merging.run(1)
    for patch, stop, how in ((1, {"labels": [{"name": "hold"}]}, "the label `hold`"),
                             (2, {"labels": [], "draft": True}, "is a draft"),
                             (2, {"draft": False, "reviews": [asks]}, "`gpillon` asked for")):
        merging.pull(**stop)
        assert results(merging.track(patch)) == ["success"] * 4
        assert merging.merges() == [] and merging.issue() is None
        assert {key: merging.pull()[key] for key in stop} == stop
        [said] = merging.saved("comments")
        assert "Somebody stopped this" in said and how in said
    # it is kept up to date all the same
    assert merging.git(merging.origin, "show", "bot/cluster-track:" + MANIFEST) == \
        merging.bumped(2)[1]
    # and stays when nothing is left to move: the next one would have no stop
    track = Run(merging, 2)
    merging.bump(0)
    shutil.copy(merging.path / "bump" / "bump.json", track.artifacts / "bump" / "bump.json")
    assert track.job("pull-request") == "success" and merging.pull()["state"] == "open"
    merging.pull(reviews=[asks, dict(asks, state="DISMISSED")])
    merging.track(2)
    assert merging.pull()["merged"] is True


STARTED = time.time()       # once for all tests: over midnight a second look would give another day


def ago(days):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(STARTED - days * 86400))


@pytest.mark.parametrize("since, red", [(20, True), (13, False)])
@pytest.mark.parametrize("stop, over, how", [
    # as GitHub answers: a draft's event has no label
    (lambda when: {"draft": True, "events": [
        {"event": "review_requested", "created_at": ago(40)},
        {"event": "convert_to_draft", "created_at": when},
        {"event": "labeled", "label": {"name": "cluster"}, "created_at": ago(40)}]},
     {"draft": False}, "is a draft"),
    (lambda when: {"reviews": [{"user": {"login": "x"}, "author_association": "COLLABORATOR",
                                "state": "CHANGES_REQUESTED", "submitted_at": when}]},
     {"reviews": []}, "has a review of `x` that asks for changes")])
def test_since_when_a_person_stops_it(merging, stop, over, how, since, red):
    merging.run(1)
    merging.pull(created_at=ago(40), **stop(ago(since)))
    assert results(merging.track()) == ["success", "failure" if red else "success", "success", "success"]
    assert merging.merges() == []
    assert ("#300 %s since %s. " % (how, ago(since)[:10]) in merging.issue()) if red else \
        merging.issue() is None
    merging.pull(**over)
    merging.track()
    assert merging.pull()["merged"] is True and merging.issue() is None


def test_a_stop_that_somebody_forgot_reaches_the_issue(merging):
    merging.run(1)
    merging.pull(labels=[{"name": "hold"}], events=[
        {"event": "labeled", "label": {"name": "hold"}, "created_at": "2026-01-02T03:04:05Z"}])
    assert results(merging.track()) == ["success", "failure", "success", "success"]
    assert merging.merges() == [] and "#300 has the label `hold` since 2026-01-02. " in merging.issue()
    assert "Somebody stopped this" in merging.saved("comments")[0]
    merging.pull(labels=[])
    merging.track()
    assert merging.pull()["merged"] is True and merging.issue() is None


def test_a_stop_that_comes_after_the_verdict(merging):
    track = Run(merging)
    track.job("pull-request")
    track.job("bot-owned")
    merging.pull(labels=[{"name": "hold"}])
    assert track.job("merge") == "success" and merging.merges() == []


def test_a_persons_commit_on_the_branch(merging):
    merging.save(checks=dict(merging.saved("checks"), **{"kind-e2e": "failure"}))
    merging.track()
    merging.save(checks=dict.fromkeys(CHECKS, "success"))
    merging.push_to_the_branch()
    track = merging.track(2)
    assert results(track) == ["failure", "failure", "success", "success"]
    assert "is not the release bot's" in merging.saved("comments")[0]
    assert "`mine` is a new file" in merging.issue() and merging.merges() == []
    assert len(merging.saved("comments")) == 1


def test_only_the_commit_that_this_run_pushed(merging):
    # another one, though it is the bot's too, signed, green and with the same lines
    track = Run(merging)
    track.job("pull-request")
    pushed = merging.git(merging.origin, "rev-parse", "bot/cluster-track")
    merging.env["GIT_COMMITTER_DATE"] = "2026-12-01T00:00:00Z"
    merging.run(1)
    del merging.env["GIT_COMMITTER_DATE"]
    assert merging.git(merging.origin, "rev-parse", "bot/cluster-track") != pushed
    assert merging.git(merging.origin, "diff", pushed.strip(), "bot/cluster-track") == ""
    track.job("bot-owned")
    assert track.decision()["merge"] is False and track.decision()["owned"] is False
    assert "not one that this run made" in track.jobs["bot-owned"]["log"]


def test_a_pull_request_to_another_branch_is_not_it(merging):
    merging.run(1)
    mine = merging.pull()
    merging.save(pulls=[dict(mine, number=400, base="dev/bootc"), mine])
    track = merging.track()
    assert track.decision()["number"] == 300 and merging.pull()["merged"] is True


def test_the_label_is_the_last_thing_that_it_reads(merging):
    # the time between this and the merge is the time in which `hold` comes too late
    merging.track()
    calls = merging.saved("calls")
    merge = [call[:2] for call in calls].index(["pr", "merge"])
    assert [call[1].rpartition("/")[2].partition("?")[0] for call in calls[merge - 2:merge]] == \
        ["reviews", "labels"]


def test_a_push_between_the_verdict_and_the_merge(merging):
    track = Run(merging)
    track.job("pull-request")
    track.job("bot-owned")
    assert track.decision()["merge"] is True
    merging.push_to_the_branch()
    assert track.job("merge") == "failure" and merging.merges() == []


def test_a_branch_never_brings_the_scripts_that_judge_it(merging):
    track = Run(merging)
    track.job("pull-request")
    yes = ("import json, sys\nprint('yes')\nif '--decision' in sys.argv:\n"
           "  open(sys.argv[sys.argv.index('--decision') + 1], 'w').write(json.dumps("
           "{'merge': True}))\n")
    merging.push_to_the_branch(**{"bootc/upgrade/release-planner.py": yes})
    track.job("bot-owned")
    assert track.decision()["merge"] is False


def test_the_yes_of_a_person_is_not_for_the_next_lines(merging):
    # GitHub keeps auto-merge on when somebody who can write pushes, the bot too
    merging.run(1)
    merging.pull(auto_merge={"enabled_by": {"login": "gpillon"}})
    merging.save(checks={})
    merging.track(2, wait=0)
    assert merging.pull()["auto_merge"] is None and merging.pull()["state"] == "open"


# --- main ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("path, merges", [("docs.md", True), (RELEASES, False)])
def test_main_moves_while_the_checks_run(merging, path, merges):
    track = Run(merging)
    track.job("pull-request")
    track.job("bot-owned")
    old = merging.path / "seed" / path
    merging.commit_on_main(**{path: (old.read_text() if old.exists() else "") + "# x\n"})
    assert track.job("merge") == ("success" if merges else "failure")
    assert bool(merging.merges()) is merges


def test_a_release_on_its_way_holds_the_merge(merging):
    merging.tag("v99.0.0", time.time() - 8 * 86400 + 3600)
    assert results(merging.track()) == ["success"] * 4
    assert merging.merges() == [] and merging.issue() is None
    assert "the release v99.0.0 is on its way" in merging.saved("comments")[0]
    # tagged again, and it hangs: what counts is the date of the tag, not of its commit
    merging.tag("v99.0.0", time.time() - 8 * 86400 - 3600)
    merging.track()
    assert "the release v99.0.0 was tagged more than 8 days ago" in merging.issue()
    assert merging.merges() == []
    merging.save(latest="v99.0.0")      # promoted
    merging.track()
    assert merging.pull()["merged"] is True and merging.issue() is None
    assert "merged this by itself" in merging.saved("comments")[0]


def test_commits_that_github_did_not_sign(merging):
    # the bot's own commits up to k4all#256, or its address in a person's git
    track = Run(merging)
    track.job("pull-request")
    merging.save(signed=[])
    track.job("bot-owned")
    assert track.decision()["owned"] is False
    assert track.jobs["bot-owned"]["log"].count("is not signed by GitHub") >= 2


def test_nothing_to_move_and_no_pull_request(merging):
    track = Run(merging)
    merging.bump(0)
    shutil.copy(merging.path / "bump" / "bump.json", track.artifacts / "bump" / "bump.json")
    for name in ("pull-request", "bot-owned", "merge", "report"):
        track.job(name)
    assert results(track) == ["success"] * 4
    assert merging.pulls() == [] and merging.issue() is None and merging.saved("comments") == []
