"""release-planner.py bot-owned: which pull request the release bot may merge by
itself, and when its yes is taken back."""

import json
import os
import re
import shutil
import subprocess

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
CHECKS = ["lint-and-test", "chart-pins", "coupled-pins", "kind-e2e"]
RUN_URL = "https://github.com/gpillon/k4all/actions/runs/7"


def raw(status, path, old="100644", new="100644"):
    """One entry of `git diff --raw -z`."""
    return ":%s %s %s %s %s\0%s\0" % (old, new, "1" * 40, "2" * 40, status, path)


MANIFEST_MOVES = raw("M", MANIFEST)
FRAGMENT_IS_NEW = raw("A", FRAGMENT, old="000000")


class Pull(Upstream):
    """The pull request of the bot as watch-facts/bot-owned.sh writes it, with
    an update of Hangar (three places) and one of Argo CD in line upstream."""

    def __init__(self, path):
        super().__init__(path)
        self.release("kalik1/hangar", "v0.3.1", OLD)
        self.argocd("10.20.12", "v3.6.6", OLD)
        self.switch("bot-owned")
        self.pull = {"number": 300, "title": "chore(pins): argocd 10.20.12 and hangar v0.3.1",
                     "author": BOT, "draft": False, "base": "main", "head": HEAD,
                     "headRef": "bot/cluster-track", "headRepo": "gpillon/k4all",
                     "baseRepo": "gpillon/k4all", "autoMerge": None}
        self.commits = [self.commit(HEAD, BASE)]
        self.diff = MANIFEST_MOVES + FRAGMENT_IS_NEW
        self.main_changed = []
        self.rules = [{"type": "deletion"}, {"type": "required_status_checks", "parameters": {
            "required_status_checks": [{"context": check} for check in CHECKS]}}]
        self.comments = []
        self.head = self.bumped()
        self.fragment = "class: cluster\npreReboot: false\n"

    @staticmethod
    def commit(sha, *parents, **changes):
        return dict({"sha": sha, "author": BOT, "email": BOT_EMAIL, "committer": WEB_FLOW,
                     "parents": list(parents), "verified": True}, **changes)

    def switch(self, value):
        path = self.repo / POLICY
        doc = yaml.safe_load(path.read_text())
        doc.pop("autoMerge", None)
        path.write_text(yaml.safe_dump(doc if value is None else dict(doc, autoMerge=value)))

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
                          ("upstream", {"sources": self.sources})):
            (facts / (name + ".json")).write_text(json.dumps(doc))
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

    def judge(self, facts=None):
        return self.command("judge", "--today", TODAY, "--repo", self.repo, "--run-url", RUN_URL,
                            facts=facts)

    def refused(self):
        """The reasons, of a pull request that is not bot-owned."""
        decision, red, text = self.judge()
        assert decision["owned"] is False and decision["action"] == "none"
        assert red and all(reason.startswith("#300 waits for a human: ") for reason in red)
        for reason in red:
            assert "- **RED** " + reason in text
            assert reason.partition("human: ")[2] in decision["comment"]["body"]
        return [reason.partition("human: ")[2] for reason in red]


@pytest.fixture
def pull(tmp_path):
    return Pull(tmp_path)


# --- the three of the ticket -------------------------------------------------------
def test_only_pins_is_bot_owned(pull):
    decision, red, text = pull.judge()
    assert red == []
    assert (decision["owned"], decision["action"]) == (True, "on")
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
    ({"base": "dev/bootc"}, "into `dev/bootc`"),
    ({"author": "gpillon"}, "opened by `gpillon`"),
    ({"draft": True}, "a draft"),
])
def test_a_pull_request_that_is_not_the_bots(pull, changes, why):
    pull.pull.update(changes)
    [reason] = pull.refused()
    assert why in reason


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
@pytest.mark.parametrize("path", [MANIFEST, POLICY, "bootc/upgrade/releases.yaml"])
def test_main_changed_what_the_bump_starts_from(pull, path):
    pull.main_changed = ["docs/rook.md", path]
    [reason] = pull.refused()
    assert "main changed `%s` after" % path in reason


def test_other_changes_of_main_are_no_reason(pull):
    pull.main_changed = ["docs/rook.md", "bootc/Containerfile"]
    assert pull.judge()[0]["owned"] is True


@pytest.mark.parametrize("missing", CHECKS)
def test_without_a_required_check_nothing_would_hold_the_merge(pull, missing):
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


# --- facts that are not there ------------------------------------------------------------
@pytest.mark.parametrize("text", [None, "[]", "{"])
@pytest.mark.parametrize("name", ["commits.json", "diff", "main-changed", "rules.json",
                                  "upstream.json", "head/manifest.yaml", "base/" + MANIFEST,
                                  "base/" + POLICY])
def test_a_fact_that_is_not_there_is_never_a_yes(pull, name, text):
    pull.pull["autoMerge"] = {"by": BOT, "message": "x"}
    facts = pull.facts()
    (facts / name).unlink()
    if text is not None:
        (facts / name).write_text(text)
    decision, red, _ = pull.judge(facts)
    assert (decision["owned"], decision["action"]) == (False, "off") and red
    if text is None:
        assert any("could not check #300: " in reason for reason in red)
        # also when nothing merges yet: nobody would look
        pull.switch("report-only")
        decision, red, _ = pull.judge(facts)
        assert decision["action"] == "off" and "could not check #300: " in red[0]


def test_the_open_pull_request_must_be_known(pull):
    facts = pull.facts()
    for text in (None, "[]", "{}", "{"):
        (facts / "pull.json").unlink()
        if text:
            (facts / "pull.json").write_text(text)
        decision, red, _ = pull.judge(facts)
        assert (decision["number"], decision["action"], decision["comment"]) == (None, "none", None)
        assert len(red) == 1 and "could not check the open pull request" in red[0]
        (facts / "pull.json").touch()


def test_no_open_pull_request_is_nothing_to_do(pull):
    pull.pull = None
    decision, red, text = pull.judge()
    assert (decision["number"], decision["action"], decision["comment"]) == (None, "none", None)
    assert red == [] and "no open pull request" in text


def test_a_source_that_does_not_answer_matters_only_to_its_own_update(pull):
    pull.sources["github:kube-vip/kube-vip"] = {"error": "HTTP 403"}
    decision, red, text = pull.judge()
    assert decision["owned"] is True and red == []
    pull.sources["github:kalik1/hangar"] = {"error": "HTTP 403"}
    pull.refused()
    assert "could not check the updates of hangar: github:kalik1/hangar: HTTP 403" in \
        pull.judge()[2]


# --- the switch ----------------------------------------------------------------------------
def test_report_only_prints_the_verdict_and_turns_nothing_on(pull):
    pull.switch("report-only")
    decision, red, text = pull.judge()
    assert (decision["owned"], decision["action"], red) == (True, "none", [])
    assert "#300 is bot-owned" in text and "report-only" in text
    assert "autoMerge: report-only" in decision["comment"]["body"]
    # a no is no news either while nothing merges
    pull.head += "# x\n"
    decision, red, text = pull.judge()
    assert (decision["owned"], decision["action"], red) == (False, "none", [])
    assert "is not what the bot writes" in text
    assert "is not what the bot writes" in decision["comment"]["body"]


def test_back_to_report_only_takes_auto_merge_off(pull):
    pull.switch("report-only")
    pull.pull["autoMerge"] = {"by": BOT, "message": "Bot-owned-at: " + HEAD}
    assert pull.judge()[0]["action"] == "off"


@pytest.mark.parametrize("value", [None, True, "on", "yes", "bot_owned", ["bot-owned"]])
def test_a_switch_that_is_not_understood_is_off_and_red(pull, value):
    pull.switch(value)
    decision, red, _ = pull.judge()
    assert decision["action"] == "none"
    assert len(red) == 1 and "autoMerge is not report-only or bot-owned" in red[0]


def test_the_repository_has_a_switch_that_is_understood(monkeypatch):
    monkeypatch.syspath_prepend(UPGRADE)
    from release_planner.policy import load_auto_merge
    assert load_auto_merge(os.path.join(REPO, POLICY)) in (True, False)


# --- on, off -----------------------------------------------------------------------------
def test_the_merge_commit_names_the_commit_that_was_judged(pull):
    decision, _, _ = pull.judge()
    assert decision["mergeBody"].splitlines()[0] == pull.pull["title"]
    assert decision["mergeBody"].splitlines()[-1] == "Bot-owned-at: " + HEAD
    assert RUN_URL in decision["mergeBody"]


def on(head=HEAD, by=BOT):
    return {"by": by, "message": "chore(pins): x\n\ntext\n\nBot-owned-at: %s\n" % head}


@pytest.mark.parametrize("auto_merge, owned, action", [
    (None, True, "on"),
    (on(), True, "none"),
    (on(OTHER), True, "on"),                # the yes was for another commit
    ({"by": BOT, "message": None}, True, "on"),
    (on(), False, "off"),
    (on(OTHER), False, "off"),
    ({"by": BOT, "message": None}, False, "off"),
    # a person turned it on: a person decided
    (on(by="gpillon"), True, "none"),
    (on(by="gpillon"), False, "none"),
])
def test_when_auto_merge_goes_on_and_off(pull, auto_merge, owned, action):
    pull.pull["autoMerge"] = auto_merge
    if not owned:
        pull.head += "# x\n"
    decision, _, text = pull.judge()
    assert (decision["owned"], decision["action"]) == (owned, action)
    assert ("turned on by `gpillon`" in text) is (auto_merge is not None
                                                  and auto_merge["by"] == "gpillon")


# --- the comment -----------------------------------------------------------------------------
def test_the_comment_says_it_once(pull):
    pull.head += "# x\n"
    first = pull.judge()[0]["comment"]
    assert first["id"] is None and first["body"].startswith("<!-- k4all: bot-owned -->\n")
    assert "waits for a human" in first["body"] and "CONTRIBUTING.md" in first["body"]
    # other people's comments are not it, whatever they say
    pull.comments = [{"id": 1, "author": "gpillon", "body": first["body"]},
                     {"id": 2, "author": BOT, "body": "Nothing is left to move"}]
    assert pull.judge()[0]["comment"] == first
    pull.comments.append({"id": 3, "author": BOT, "body": first["body"].replace("\n", "\r\n")})
    assert pull.judge()[0]["comment"] is None
    # another reason: the same comment, with the new text
    pull.fragment = "x"
    second = pull.judge()[0]["comment"]
    assert second["id"] == 3 and "change fragment" in second["body"]


def test_the_comment_does_not_stay_wrong_when_the_pull_request_is_bot_owned_again(pull):
    assert pull.judge()[0]["comment"] is None
    pull.comments = [{"id": 3, "author": BOT, "body": "<!-- k4all: bot-owned -->\nThis waits"}]
    again = pull.judge()[0]["comment"]
    assert again["id"] == 3 and "merges by itself" in again["body"]
    pull.comments[0]["body"] = again["body"]
    assert pull.judge()[0]["comment"] is None


def test_without_the_list_of_comments_it_says_nothing_twice(pull):
    pull.head += "# x\n"
    facts = pull.facts()
    (facts / "comments.json").unlink()
    decision, _, _ = pull.judge(facts)
    assert decision["owned"] is False and decision["comment"] is None


# --- after the yes --------------------------------------------------------------------------
def keep(pull, *missing):
    facts = pull.facts()
    for name in missing:
        (facts / name).unlink()
    return pull.command("keep", facts=facts)


def test_a_yes_stays_while_nothing_changes(pull):
    pull.pull["autoMerge"] = on()
    decision, red, _ = keep(pull, "upstream.json", "commits.json", "comments.json")
    assert (decision["action"], decision["comment"], red) == ("none", None, [])


def test_a_push_after_the_yes_takes_it_back(pull):
    # GitHub keeps auto-merge on when somebody who can write pushes
    pull.pull["autoMerge"] = on(OTHER)
    decision, red, _ = keep(pull)
    assert (decision["action"], decision["number"], decision["head"]) == ("off", 300, HEAD)
    assert decision["comment"]["id"] is None
    assert "ccccccc" in decision["comment"]["body"] and "aaaaaaa" in decision["comment"]["body"]
    assert len(red) == 1 and "#300 waits for a human" in red[0]


@pytest.mark.parametrize("message", [None, "", "Bot-owned-at: aaaaaaa", "x Bot-owned-at: " + HEAD,
                                     "Bot-owned-at: %s\nBot-owned-at: %s" % (HEAD, OTHER)])
def test_a_yes_for_no_known_commit_is_taken_back(pull, message):
    pull.pull["autoMerge"] = {"by": BOT, "message": message}
    assert keep(pull)[0]["action"] == "off"


@pytest.mark.parametrize("path", [MANIFEST, POLICY, "bootc/upgrade/releases.yaml"])
def test_a_change_of_main_after_the_yes_takes_it_back(pull, path):
    pull.pull["autoMerge"] = on()
    pull.main_changed = [path]
    decision, _, _ = keep(pull)
    assert decision["action"] == "off" and path in decision["comment"]["body"]
    pull.main_changed = ["docs/rook.md"]
    assert keep(pull)[0]["action"] == "none"


def test_another_base_after_the_yes_takes_it_back(pull):
    pull.pull.update(autoMerge=on(), base="dev/bootc")
    assert keep(pull)[0]["action"] == "off"


def test_what_cannot_be_checked_after_the_yes_takes_it_back(pull):
    pull.pull["autoMerge"] = on()
    assert keep(pull, "main-changed")[0]["action"] == "off"


@pytest.mark.parametrize("auto_merge", [None, on(OTHER, by="gpillon")])
def test_what_the_bot_did_not_turn_on_stays(pull, auto_merge):
    pull.pull.update(autoMerge=auto_merge, base="dev/bootc")
    decision, red, _ = keep(pull)
    assert (decision["action"], decision["comment"], red) == ("none", None, [])


def test_the_comments_link_to_a_part_of_the_docs_that_is_there(pull):
    pull.head += "# x\n"
    [anchor] = re.findall(r"CONTRIBUTING\.md#([\w-]+)", pull.judge()[0]["comment"]["body"])
    with open(os.path.join(REPO, "CONTRIBUTING.md"), encoding="utf-8") as fh:
        titles = re.findall(r"^#+ (.+)$", fh.read(), re.M)
    assert anchor in [re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-") for title in titles]


# --- the scripts, from the run of the track to auto-merge ---------------------------------------
class Merging(GitHub):
    """The fake GitHub, with the switch on and the jobs `bot-owned` and `merge`
    of the cluster track, and the guard."""

    def __init__(self, path):
        super().__init__(path)
        self.on_main(POLICY, lambda text: text.replace("autoMerge: report-only",
                                                       "autoMerge: bot-owned"))

    def on_main(self, path, change):
        file = self.path / "seed" / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(change(file.read_text() if file.exists() else ""))
        self.commit(self.path / "seed", "main")

    def on_the_branch(self, path="mine"):
        """A person who can write pushes to the bot's branch."""
        tree = self.path / "person"
        shutil.rmtree(tree, ignore_errors=True)
        self.git(self.path, "clone", "--quiet", "--branch", "bot/cluster-track", self.origin, tree)
        (tree / path).write_text("x")
        self.commit(tree, "bot/cluster-track")

    def script(self, name, *args):
        return subprocess.run(["bash", os.path.join(UPGRADE, name)] + [str(arg) for arg in args],
                              cwd=self.path / "checkout", env=self.env, capture_output=True,
                              text=True, check=False)

    def judge(self, patch=1):
        """The job `bot-owned`: (decision, red reasons). Upstream has the version
        of ``patch``."""
        facts = self.path / "facts"
        shutil.rmtree(facts, ignore_errors=True)
        facts.mkdir()
        proc = self.script("watch-facts/bot-owned.sh", facts)
        assert proc.returncode == 0, proc.stderr
        [move] = self.bumped(patch)[0]
        (facts / "upstream.json").write_text(json.dumps({"sources": {
            "github:metallb/metallb": {"versions": [
                {"version": version, "date": "2026-10-01T00:00:00Z", "url": "https://x"}
                for version in (move["from"], move["to"])]}}}))
        self.decision, verdict = self.path / "decision.json", self.path / "judged.json"
        proc = run("bot-owned", "judge", "--today", TODAY, "--facts", facts, "--run-url", RUN_URL,
                   "--repo", self.path / "checkout", "--decision", self.decision,
                   "--verdict", verdict)
        assert self.decision.exists(), proc.stderr
        return json.loads(self.decision.read_text()), json.loads(verdict.read_text())["red"]

    def merge(self):
        """The job `merge`."""
        return self.script("bot-merge.sh", "apply", self.decision)

    def guard(self):
        """(exit code, its red reasons)."""
        verdict = self.path / "guard.json"
        verdict.unlink(missing_ok=True)
        proc = self.script("bot-merge.sh", "guard", verdict)
        assert verdict.exists(), proc.stderr
        return proc.returncode, json.loads(verdict.read_text())["red"]

    def track(self, patch=1):
        """One whole run of the track."""
        self.run(patch)
        decision, red = self.judge(patch)
        proc = self.merge()
        assert proc.returncode == 0, proc.stderr
        assert self.guard() == (0, [])
        return decision, red

    def saved(self, key):
        return json.loads(self.state.read_text())[key]

    def save(self, **values):
        self.state.write_text(json.dumps(dict(json.loads(self.state.read_text()), **values)))

    def auto_merge(self):
        [pull] = self.pulls()
        return pull.get("auto_merge")


@pytest.fixture
def merging(tmp_path):
    return Merging(tmp_path)


def test_the_track_turns_auto_merge_on_for_what_it_wrote(merging):
    decision, red = merging.track()
    assert (decision["owned"], decision["action"], red) == (True, "on", [])
    head = merging.git(merging.origin, "rev-parse", "bot/cluster-track").strip()
    assert merging.auto_merge()["enabled_by"] == {"login": BOT}
    assert merging.auto_merge()["commit_message"].endswith("\nBot-owned-at: %s\n" % head)
    assert merging.saved("comments") == []
    # an update judges its own lines, not the ones before
    decision, red = merging.track(2)
    assert (decision["owned"], decision["action"], red) == (True, "on", [])
    head = merging.git(merging.origin, "rev-parse", "bot/cluster-track").strip()
    assert head in merging.auto_merge()["commit_message"]


def test_in_report_only_no_run_turns_anything_on(merging):
    merging.on_main(POLICY, lambda text: text.replace("autoMerge: bot-owned",
                                                      "autoMerge: report-only"))
    decision, red = merging.track()
    assert (decision["owned"], decision["action"], red) == (True, "none", [])
    assert merging.auto_merge() is None
    assert not [call for call in merging.saved("calls") if call[:2] == ["pr", "merge"]]
    assert merging.track(2)[0]["comment"] is None and len(merging.saved("comments")) == 1


def test_a_push_after_auto_merge_went_on(merging):
    merging.track()
    merging.on_the_branch()
    assert merging.auto_merge() is not None         # as GitHub does it
    status, [reason] = merging.guard()
    assert status == 1 and "the bot said yes to" in reason
    assert merging.auto_merge() is None
    [said] = merging.saved("comments")
    assert "Auto-merge is off again" in said
    assert merging.guard() == (0, []) and len(merging.saved("comments")) == 1
    # the next run leaves the commit alone, and says why the pull request waits
    proc, [reason] = merging.run(2)
    assert proc.returncode == 1 and "not the bot's" in reason
    decision, red = merging.judge(2)
    assert merging.merge().returncode == 0
    assert decision["owned"] is False and merging.auto_merge() is None
    assert any("is not the release bot's" in reason for reason in red)
    assert any("`mine` is a new file" in reason for reason in red)
    merging.judge(2)
    assert merging.merge().returncode == 0
    assert len(merging.saved("comments")) == 2      # the guard's and the one of the verdict


def test_the_next_run_takes_it_off_when_the_guard_did_not_run(merging):
    merging.track()
    merging.on_the_branch(POLICY)
    merging.run(2)
    assert merging.auto_merge() is not None
    assert merging.judge(2)[0]["action"] == "off"
    assert merging.merge().returncode == 0
    assert merging.auto_merge() is None


def test_the_branch_set_back_to_an_older_commit_of_the_bot(merging):
    # signed by GitHub for the bot, and not what the yes was for
    merging.track()
    old = merging.git(merging.origin, "rev-parse", "bot/cluster-track").strip()
    merging.track(2)
    merging.git(merging.origin, "update-ref", "refs/heads/bot/cluster-track", old)
    assert merging.guard()[0] == 1 and merging.auto_merge() is None


def test_a_push_between_the_verdict_and_the_merge(merging):
    merging.run(1)
    assert merging.judge()[0]["action"] == "on"
    merging.on_the_branch()
    proc = merging.merge()
    assert proc.returncode != 0 and "Head branch was modified" in proc.stderr
    assert merging.auto_merge() is None


@pytest.mark.parametrize("path, off", [("docs/x.md", False), (POLICY, True),
                                       ("bootc/upgrade/releases.yaml", True)])
def test_main_moves_after_auto_merge_went_on(merging, path, off):
    merging.track()
    merging.on_main(path, lambda text: text + "# x\n")
    status, red = merging.guard()
    assert (status, bool(red), merging.auto_merge() is None) == (int(off), off, off)


def test_back_to_report_only_on_main_is_an_emergency_stop(merging):
    merging.track()
    merging.on_main(POLICY, lambda text: text.replace("autoMerge: bot-owned",
                                                      "autoMerge: report-only"))
    assert merging.guard()[0] == 1 and merging.auto_merge() is None


def test_an_update_that_fails_halfway_leaves_auto_merge_off(merging):
    merging.track()
    hook = merging.origin / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    assert merging.run(2)[0].returncode != 0
    assert merging.auto_merge() is None


def test_auto_merge_that_does_not_go_off_is_loud(merging):
    merging.track()
    merging.on_the_branch()
    merging.save(stuck=True)
    proc = merging.script("bot-merge.sh", "guard")
    assert proc.returncode == 1 and "is still on: turn it off by hand" in proc.stdout


def test_what_a_person_turned_on_stays(merging):
    merging.track()
    merging.on_the_branch()
    merging.save(pulls=[dict(merging.pulls()[0], auto_merge={
        "enabled_by": {"login": "gpillon"}, "commit_message": None})])
    assert merging.guard() == (0, [])
    assert merging.auto_merge()["enabled_by"] == {"login": "gpillon"}


def test_the_branch_has_a_pull_request_into_another_base_too(merging):
    merging.run(1)
    [mine] = merging.pulls()
    other = dict(mine, number=299, base="dev/bootc")
    merging.save(pulls=[other, mine])
    assert merging.judge()[0]["number"] == 300
    # GitHub keeps auto-merge on when the base changes: that one comes first
    merging.save(pulls=[mine, dict(other, auto_merge={"enabled_by": {"login": BOT},
                                                      "commit_message": "x"})])
    assert merging.guard()[0] == 1
    assert [each.get("auto_merge") for each in merging.pulls()] == [None, None]
    assert ["pr", "merge", "299", "--disable-auto"] in merging.saved("calls")


def test_commits_that_github_did_not_sign(merging):
    # the bot's own commits up to k4all#256, or its address in a person's git
    merging.run(1)
    merging.save(signed=[])
    decision, red = merging.judge()
    assert decision["owned"] is False and len(red) == 2
    assert all("is not signed by GitHub" in reason for reason in red)


def test_the_guard_without_an_answer_of_github_is_red(merging):
    merging.track()
    merging.env["GITHUB_REPOSITORY_OWNER"] = ""
    status, [reason] = merging.guard()
    assert status == 1 and "could not check the open pull request" in reason
