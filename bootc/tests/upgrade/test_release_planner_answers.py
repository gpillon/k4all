"""The answers "later" and "no" to the updates that need the maintainer (k4all#396): from an
issue of one of the forms into holds.yaml. release-planner.py answers, answer-facts.sh,
answer-pull-request.sh, bot-merge.sh and answer-replies.sh."""

import json
import os
import shutil
import subprocess

import pytest
import yaml

from conftest import REPO
from planner import UPGRADE, run
from test_release_planner_bump import MANIFEST, POLICY
from test_release_planner_cluster_track import (BOT_EMAIL, GH, LOOK_ALIKES, MOMENTS, GitHub,
                                                look_alike, race, refused)
from test_release_planner_holds import HOLDS
from release_planner import answers, bot_owned
from release_planner.holds import load_holds

FORMS = os.path.join(REPO, ".github", "ISSUE_TEMPLATE")
SENT = "2026-12-22T21:00:00Z"
NOW = "2026-12-23T08:00:00Z"
RUN_URL = "https://github.com/o/k4all/actions/runs/1"
BOT = "k4all-release-bot[bot]"
MAIN, HEAD = "a" * 40, "b" * 40
ON = ("autoMerge: report-only\nautoCut: report-only\nreadyUpdates: pull-requests\n"
      "updateAnswers: merge\n")
REPOS = "bootc/overlay/etc/yum.repos.d"


def later(update="topolvm 17.4.0", day="2027-03-01", why="_No response_"):
    return ("### Update to postpone\n\n%s\n\n### Ask again on\n\n%s\n\n### Why (optional)\n\n%s"
            % (update, day, why))


def no(update="topolvm 17.4.0", why="_No response_"):
    return "### Update to decline\n\n%s\n\n### Why (optional)\n\n%s" % (update, why)


def issue(body, number=512, author="maintainer", **changes):
    return dict({"number": number, "author": author, "type": "User", "created": SENT,
                 "edited": False, "body": body}, **changes)


def main_tree(tree, switches=ON):
    """The files of main: the real ones without TopoLVM's hold, with TopoLVM at 17.3.1."""
    for name in (MANIFEST, POLICY, HOLDS, "bootc/Containerfile"):
        (tree / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(os.path.join(REPO, name), tree / name)
    shutil.copytree(os.path.join(REPO, REPOS), tree / REPOS, dirs_exist_ok=True)
    policy = yaml.safe_load((tree / POLICY).read_text())
    for name in ("autoMerge", "autoCut", "readyUpdates", "updateAnswers"):
        policy.pop(name, None)
    (tree / POLICY).write_text(switches + yaml.safe_dump(policy))
    (tree / HOLDS).write_text("# the head stays\nholds:\n  - component: ceph\n"
                              "    version: v21.2.2\n    reason: >-\n      a new major\n"
                              "    expires: 2027-03-31\n")
    text = (tree / MANIFEST).read_text()
    now = yaml.safe_load(text)["spec"]["components"]["topolvm"]["version"]
    (tree / MANIFEST).write_text(text.replace('version: "%s"' % now, 'version: "17.3.1"').replace(
        "version: %s\n" % now, "version: 17.3.1\n"))


class Answers:
    """The facts of answer-facts.sh for a main and its open issues."""

    def __init__(self, path):
        self.path, self.facts = path, path / "facts"
        self.tree = self.facts / "main"
        main_tree(self.tree)
        self.issues, self.permissions = [], {"maintainer": "admin", "helper": "write"}
        self.pulls, self.release = [], None

    def write(self):
        for name, value in (("issues", self.issues), ("permissions", self.permissions),
                            ("answers-pulls", self.pulls), ("release-pull", self.release)):
            (self.facts / (name + ".json")).write_text(json.dumps(value))

    def plan(self, *args, code=0):
        """(decision.json, the new holds.yaml or None, the report)."""
        self.write()
        output = self.path / "plan"
        shutil.rmtree(output, ignore_errors=True)
        proc = run("answers", "plan", "--facts", self.facts, "--output", output, *args)
        assert proc.returncode == code, proc.stdout + proc.stderr
        file, decision = output / "files" / HOLDS, output / "decision.json"
        return (json.loads(decision.read_text()) if decision.exists() else None,
                file.read_text() if file.exists() else None, proc.stdout)

    def holds(self, *issues):
        """The new holds that main gets from ``issues``."""
        self.issues = list(issues)
        decision, text, _ = self.plan()
        if text is None:
            return []
        old = (self.tree / HOLDS).read_text()
        assert text.startswith(old)     # nothing that is there changes
        assert decision["write"] is True
        file = self.path / "holds.yaml"
        file.write_text(text)
        return [tuple(map(str, hold[:4])) for hold in load_holds(file, NAMES)][1:]

    def refused(self, *issues):
        """{number: the comment} of those that are not written."""
        self.issues = list(issues)
        self.write()
        proc = run("answers", "replies", "--facts", self.facts)
        assert proc.returncode == 0, proc.stderr
        return {each["number"]: each["body"] for each in json.loads(proc.stdout)}


with open(os.path.join(REPO, POLICY), encoding="utf-8") as _fh:
    NAMES = set(yaml.safe_load(_fh)["components"])


@pytest.fixture
def it(tmp_path):
    return Answers(tmp_path)


# --- the forms -------------------------------------------------------------------------
def test_the_forms_ask_what_the_bot_reads():
    for name, kind in (("update-later.yml", answers.LATER), ("update-no.yml", answers.NO)):
        with open(os.path.join(FORMS, name), encoding="utf-8") as fh:
            form = yaml.safe_load(fh)
        fields = [each for each in form["body"] if each["type"] != "markdown"]
        assert tuple(each["attributes"]["label"] for each in fields) == answers.FORMS[kind]
        # only a text field takes a value from a link
        assert {each["type"] for each in fields} == {"input"}
        assert [each["id"] for each in fields] == (
            ["update", "date", "reason"] if kind == answers.LATER else ["update", "reason"])
        # what the link of the bot fills in is enough
        assert [each["validations"]["required"] for each in fields][-1] is False
        assert "labels" not in form and "assignees" not in form
    with open(os.path.join(FORMS, "config.yml"), encoding="utf-8") as fh:
        assert yaml.safe_load(fh) == {"blank_issues_enabled": True}


def test_the_form_says_what_no_means_before_it_is_sent():
    with open(os.path.join(FORMS, "update-no.yml"), encoding="utf-8") as fh:
        text = " ".join(fh.read().split())
    for said in ("not asked again for one year", "after 90 days", "hides its later versions",
                 "also one with a security repair", "nothing here tells you about those"):
        assert said in text, said
    assert (answers.YEAR.days, answers.QUARTER.days) == (365, 90)


# --- what an answer becomes ---------------------------------------------------------------
def test_later_is_a_hold_until_the_day(it):
    assert it.holds(issue(later(why="after the holidays"))) == [
        ("topolvm", "17.4.0", "Later (#512): after the holidays", "2027-03-01")]


def test_no_is_a_hold_of_one_year_for_the_line(it):
    assert it.holds(issue(no())) == [("topolvm", "17.4.0", "No (#512)", "2027-12-22")]


def test_no_is_shorter_for_a_line_that_clusters_run(it):
    # `line: none`: its later versions are the repairs of what is there
    policy = yaml.safe_load((it.tree / POLICY).read_text())["components"]
    assert policy["kube-vip"]["line"] == "none"
    assert it.holds(issue(no("kube-vip v9.0.0, topolvm 17.4.0"))) == [
        ("kube-vip", "v9.0.0", "No (#512)", "2027-03-22"),
        ("topolvm", "17.4.0", "No (#512)", "2027-12-22")]


def test_an_answer_about_two_that_move_together(it):
    names = {"cilium": "99.0.0", "cilium-cli": "v99.1.0"}
    assert it.holds(issue(no("cilium 99.0.0, cilium-cli 99.1.0"))) == [
        (name, version, "No (#512)", "2027-12-22") for name, version in names.items()]


def test_the_lines_that_github_sends_can_end_in_two_ways(it):
    assert it.holds(issue(later().replace("\n", "\r\n") + "\r\n"))


def test_all_answers_are_in_one_file_and_the_order_is_theirs(it):
    found = it.holds(issue(no("gateway-api v9.0.0"), 514), issue(later(), 512))
    assert [hold[2] for hold in found] == ["Later (#512)", "No (#514)"]
    decision, _, _ = it.plan()
    assert decision["answers"] == [512, 514]
    assert decision["title"] == "chore(holds): the answers to #512, #514"


def test_the_same_issue_gives_the_same_hold_on_every_day(it):
    # the bot makes the file again before it merges it: no day of today may be in it
    source = open(os.path.join(UPGRADE, "release_planner", "answers.py"), encoding="utf-8").read()
    assert ".today(" not in source and ".now(" not in source and "utcnow" not in source


# --- who may --------------------------------------------------------------------------------
@pytest.mark.parametrize("changes, permission", [
    ({}, "read"), ({}, "none"), ({}, None), ({"type": "Bot"}, "write"),
    ({"type": "Mannequin"}, "admin")])
def test_a_form_of_anybody_else_changes_nothing_and_gets_no_answer(it, changes, permission):
    it.permissions = {"stranger": permission} if permission else {}
    # neither a good one nor one that would be refused
    issues = [issue(body, number, "stranger", **changes) for number, body in enumerate(
        (later(), later(day="never"), no("x" * 5000)), 512)]
    assert it.holds(*issues) == [] and it.refused(*issues) == {}
    decision, text, report = it.plan()
    assert (decision["write"], decision["reply"], text) == (False, False, None)
    assert "#51" not in report


def test_who_can_write_here_may_answer(it):
    assert len(it.holds(issue(later(), author="helper"))) == 1


def test_nobodys_name_is_in_the_rule():
    for name in ("release_planner/answers.py", "release_planner/commands/answers.py",
                 "release_planner/bot_branches.py", "bot-lib.sh",
                 "release_planner/ready.py", "release_planner/commands/ready_updates.py",
                 "answer-facts.sh", "answer-pull-request.sh", "answer-replies.sh",
                 "ready-facts.sh", "ready-pull-requests.sh"):
        with open(os.path.join(UPGRADE, name), encoding="utf-8") as fh:
            text = fh.read()
        assert "gpillon" not in text and "kalik1" not in text, name


def test_an_answer_that_was_changed_does_not_count(it):
    sent = issue(later(), edited=True)
    assert it.holds(sent) == []
    assert "its text was changed after it was sent" in it.refused(sent)[512]


# --- wrong and hostile texts -------------------------------------------------------------------
@pytest.mark.parametrize("body, why", [
    (later("nothing 17.4.0"), "`nothing` is not a component"),
    (later("topolvm"), "is not a component and its version"),
    (later("topolvm 17.4"), "is not a component and its version"),
    (later("topolvm 17.4.0-rc.1"), "is not a component and its version"),
    (later("topolvm 17.4." + "9" * 5000), "is not a component and its version"),
    (later("topolvm 17.3.1"), "topolvm has `17.3.1` already"),
    (later("topolvm 16.0.0"), "topolvm has `17.3.1` already"),
    (later("topolvm 17.4.0, topolvm 17.5.0"), "it names topolvm two times"),
    (later(", ".join(["topolvm 17.4.0"] * 6)), "it names more than 5 updates"),
    (later("_No response_"), "is not a component and its version"),
    (later(day="soon"), "`soon` is not a day"),
    (later(day="2027-02-30"), "`2027-02-30` is not a day"),
    (later(day="20270301"), "`20270301` is not a day"),
    (later(day="2026-12-22"), "is not between the day of the answer and one year later"),
    (later(day="2027-12-23"), "is not between the day of the answer and one year later"),
    (later("ceph v21.2.1", "2027-03-31"), "ceph v21.2.2 is on hold until 2027-03-31 already"),
])
def test_a_wrong_answer_is_not_written_and_says_why(it, body, why):
    sent = issue(body)
    assert it.holds(sent) == []
    comment = it.refused(sent)[512]
    assert why in comment and comment.startswith("This answer was not written, because ")


def test_an_update_that_ships_by_itself_cannot_be_put_off(it):
    policy = yaml.safe_load((it.tree / POLICY).read_text())["components"]["metallb"]
    assert policy.get("line", "major.minor") == "major.minor"
    pinned = yaml.safe_load((it.tree / MANIFEST).read_text())["spec"]["components"]["metallb"]
    major, minor, patch = pinned["version"][1:].split(".")
    sent = issue(later("metallb v%s.%s.%d" % (major, minor, int(patch) + 1)))
    assert it.holds(sent) == [] and "ships by itself" in it.refused(sent)[512]


HOSTILE = [
    'x"\\n  - component: helm',
    "x\", expires: 2099-01-01, y: \"",
    "$(touch /tmp/x) `id` ${{ secrets.K4ALL_BOT_PRIVATE_KEY }}",
    "::set-output name=go::true ##[error]x",
    "@everyone #1 <!-- k4all: bot-owned --> [x](https://evil.example) | x",
    "\u2028  - component: helm\u0085 \x00\x1b[31m \ud83d\ude00".encode(
        "utf-16", "surrogatepass").decode("utf-16"),
    "'''\"\"\" # not a comment: *anchor &x !!python/object",
    "r" * 5000,
]


@pytest.mark.parametrize("why", HOSTILE)
def test_a_hostile_reason_is_one_line_of_text_and_nothing_else(it, why):
    [(name, version, reason, expires)] = it.holds(issue(later(why=why)))
    assert (name, version, expires) == ("topolvm", "17.4.0", "2027-03-01")
    assert reason.startswith("Later (#512): ") and reason.isprintable()
    assert len(reason) <= len("Later (#512): ") + answers.REASON
    decision, text, report = it.plan()
    # one hold more, of the four lines that every hold has
    assert text.count("\n") == (it.tree / HOLDS).read_text().count("\n") + 4
    # what a text of somebody shows on GitHub is code: no link, no name, no command
    for shown in (decision["body"], report):
        row = [line for line in shown.splitlines() if "#512" in line][0]
        assert row.count("`") == 2 and row.endswith("`")
        assert not [line for line in shown.splitlines() if line.startswith("::")]


@pytest.mark.parametrize("body", [
    "", "a bug", later() + "\n\n### More\n\nx", later(why="one\ntwo"),
    later().replace("Ask again on", "Ask again"), "x\n\n" + later(), no().replace("###", "##"),
    later("topolvm 17.4.0\n\n### Ask again on\n\n2027-01-01"),
])
def test_an_issue_that_is_not_the_form_is_left_alone(it, body):
    sent = issue(body)
    assert it.holds(sent) == [] and it.refused(sent) == {}


def test_facts_that_cannot_be_read_write_nothing(it):
    it.issues = [issue(later())]
    it.write()
    for name in ("issues", "permissions", "answers-pulls"):
        text = (it.facts / (name + ".json")).read_text()
        (it.facts / (name + ".json")).unlink()
        proc = run("answers", "plan", "--facts", it.facts, "--output", it.path / "none")
        assert proc.returncode == 1 and not (it.path / "none" / "decision.json").exists(), name
        (it.facts / (name + ".json")).write_text(text)


# --- more than one answer ---------------------------------------------------------------------------
def test_the_newest_answer_about_a_line_counts(it):
    sent = [issue(no(), 512), issue(later("topolvm 17.4.1"), 513)]
    assert [hold[2] for hold in it.holds(*sent)] == ["Later (#513)"]
    assert "there is a newer answer, #513" in it.refused(*sent)[512]


def test_what_main_has_is_done_and_its_issue_closes(it):
    sent = issue(later())
    it.holds(sent)
    (it.tree / HOLDS).write_text(it.plan()[1])
    assert it.holds(sent) == []
    comments = it.refused(sent)
    assert comments[512].startswith("Done") and \
        "topolvm 17.4.0: on hold until 2027-03-01" in comments[512]
    assert "hides the later versions of the same line too, also one with a security repair" in \
        comments[512]


def on_main(it, reason="No (#512)", version="17.4.0", day="2027-02-01"):
    """main has a hold for TopoLVM."""
    path = it.tree / HOLDS
    path.write_text(path.read_text() + "  - component: topolvm\n    version: %s\n    reason: %s\n"
                                       "    expires: %s\n" % (version, json.dumps(reason), day))


@pytest.mark.parametrize("changes", [
    {}, {"reason": "No (#512): and my own words"}, {"version": "17.4.1"}, {"day": "2029-01-01"}])
@pytest.mark.parametrize("edited", [False, True])
def test_what_the_maintainer_changed_by_hand_counts_and_not_the_form(it, changes, edited):
    # the same number: its own day, words or version is what main has now
    on_main(it, **changes)
    sent = issue(no(), edited=edited)       # also when the edit came after the merge
    assert it.holds(sent) == []
    comment = it.refused(sent)[512]
    assert comment.startswith("Done") and "Nothing changed" not in comment
    assert "topolvm %s: on hold until %s" % (changes.get("version", "17.4.0"),
                                             changes.get("day", "2027-02-01")) in comment


@pytest.mark.parametrize("reason", ["No (#51)", "No (#5120)", "see No (#512)", "No #512", "No (#512)x"])
def test_a_hold_of_another_reason_is_not_this_answer(it, reason):
    on_main(it, reason, day="2026-12-30")
    assert [hold[2] for hold in it.holds(issue(no()))][-1] == "No (#512)"


def test_an_older_answer_does_not_come_after_a_newer_one_that_is_done(it):
    on_main(it, "Later (#513)")
    sent = [issue(no(), 512), issue(later(), 513)]
    assert it.holds(*sent) == []
    assert "there is a newer answer, #513" in it.refused(*sent)[512]


def test_a_hold_that_ended_does_not_stop_a_new_answer(it):
    path = it.tree / HOLDS
    path.write_text(path.read_text() + "  - component: topolvm\n    version: 17.4.0\n"
                                       "    reason: before\n    expires: 2026-12-20\n")
    assert it.holds(issue(later()))[-1] == ("topolvm", "17.4.0", "Later (#512)", "2027-03-01")


# --- the switch and the attempts -----------------------------------------------------------------------
@pytest.mark.parametrize("args, switch, says", [
    ((), "report-only", "`updateAnswers` in"), (("--dry-run",), "merge", "this is a dry run")])
def test_without_the_switch_and_in_a_dry_run_it_only_says_it(it, args, switch, says):
    main_tree(it.tree, ON.replace("updateAnswers: merge", "updateAnswers: " + switch))
    it.pulls = [{"number": 700, "branch": "bot/answers", "author": BOT}]
    it.issues = [issue(later()), issue(no("nothing 1.0.0"), 513)]
    decision, text, report = it.plan(*args)
    assert not decision["write"] and not decision["close"] and not decision["reply"]
    assert text and "topolvm 17.4.0, on hold until 2027-03-01" in report
    assert "Nothing is written: " + says in report
    if switch == "report-only":
        assert it.refused(*it.issues) == {}


def test_a_new_attempt_of_an_old_run_writes_nothing(it):
    it.issues = [issue(later()), issue(later(day="soon"), 513)]
    assert set(it.refused(*it.issues)) == {513}
    decision, _, report = it.plan("--attempt", "2", code=1)
    assert not decision["write"] and "a new attempt" in report
    proc = run("answers", "replies", "--facts", it.facts, "--attempt", "2")
    assert json.loads(proc.stdout) == []


# --- may the bot merge it -------------------------------------------------------------------------------
class Merging(Answers):
    """The pull request with the answer #512, as bot-owned-facts.sh gives it."""

    def __init__(self, path):
        super().__init__(path)
        self.issues = [issue(later())]
        self.files = {
            "pull.json": {"number": 700, "author": BOT, "draft": False, "base": "main",
                          "head": HEAD, "headRef": "bot/answers", "headRepo": "o/k4all",
                          "baseRepo": "o/k4all"},
            "checks.json": [{"id": i, "name": name, "app": "github-actions", "status": "completed",
                             "conclusion": "success"} for i, name in enumerate(bot_owned.REQUIRED)],
            "comments.json": [],
            "commits.json": {"base": MAIN, "commits": [{
                "sha": HEAD, "author": BOT, "email": BOT_EMAIL, "verified": True,
                "committer": "noreply@github.com", "parents": [MAIN]}]},
            "rules.json": [{"type": "required_status_checks", "parameters": {
                "required_status_checks": [{"context": name} for name in bot_owned.REQUIRED]}}],
            "reviews.json": [], "labels.json": []}
        self.diff = ":100644 100644 %s %s M\0%s\0" % ("1" * 40, "2" * 40, HOLDS)
        self.head = self.plan()[1]

    def put(self):
        self.write()
        pull = self.facts / "pull"
        (pull / "head").mkdir(parents=True, exist_ok=True)
        for name, value in self.files.items():
            (pull / name).write_text(json.dumps(value))
        (pull / "diff").write_text(self.diff)
        (pull / "head" / "holds.yaml").write_text(self.head)

    def judge(self, written=HEAD, numbers="512", now=NOW):
        self.put()
        self.told, verdict = self.path / "told.json", self.path / "verdict.json"
        proc = run("answers", "judge", "--facts", self.facts, "--written", written, "--answers",
                   numbers, "--now", now, "--decision", self.told, "--verdict", verdict)
        said = json.loads(verdict.read_text())
        assert said["track"] == "update-answers" and bool(said["red"]) is (proc.returncode != 0)
        return json.loads(self.told.read_text()), proc

    def confirm(self, now=NOW, attempt=1):
        self.put()
        file = self.path / "confirmed.json"
        proc = run("answers", "confirm", "--facts", self.facts, "--told", self.told, "--now", now,
                   "--attempt", attempt, "--run-url", RUN_URL, "--decision", file)
        return json.loads(file.read_text()), proc


@pytest.fixture
def merging(tmp_path):
    return Merging(tmp_path)


def test_the_bot_merges_what_it_would_write_again(merging):
    decision, proc = merging.judge()
    assert proc.returncode == 0 and decision["merge"] is True and decision["answers"] == [512]
    decision, proc = merging.confirm()
    assert proc.returncode == 0 and decision["merge"] is True and decision["head"] == HEAD
    assert decision["subject"] == "Merge pull request #700 from o/bot/answers"
    assert "the answers of #512" in decision["message"]


def _edit(it):
    it.issues[0]["edited"] = True


def _another_line(it):
    it.head = it.head.replace("2027-03-01", "2027-03-02")


def _one_more_hold(it):
    it.head += "  - component: helm\n    version: v9.0.0\n    reason: x\n    expires: 2027-01-01\n"


def _another_file(it):
    it.diff += ":100644 100644 %s %s M\0%s\0" % ("1" * 40, "2" * 40, POLICY)


def _mode(it):
    it.diff = it.diff.replace("100644 100644", "100644 100755")


def _main_changed(it):
    path = it.tree / HOLDS
    path.write_text(path.read_text().replace("a new major", "a new major of Ceph"))


def _commit(**changes):
    return lambda it: it.files["commits.json"]["commits"][0].update(changes)


def _pull(**changes):
    return lambda it: it.files["pull.json"].update(changes)


WRONG = [
    (_edit, "its text was changed after it was sent"),
    (lambda it: it.permissions.update(maintainer="read"), "who sent it cannot write here"),
    (lambda it: it.issues.clear(), "it is closed"),
    (_another_line, "is not the one that the bot makes now"),
    (_one_more_hold, "is not the one that the bot makes now"),
    (_main_changed, "is not the one that the bot makes now"),
    (_another_file, "it changes something else than the text of"),
    (_mode, "it changes something else than the text of"),
    (_commit(author="somebody", email="me@example.org"), "is not the release bot's"),
    (_commit(verified=False), "is not signed by GitHub"),
    (_pull(author="somebody"), "it was opened by `somebody`"),
    (_pull(headRef="bot/update/metallb"), "its branch is `bot/update/metallb`"),
    (_pull(headRepo="stranger/k4all"), "it comes from the repository"),
    (lambda it: it.files["checks.json"][0].update(conclusion="failure"), "is red (failure)"),
    (lambda it: it.files["rules.json"].clear(), "main does not require the check"),
    (lambda it: it.files.update({"rules.json": None}), "could not check"),
]


@pytest.mark.parametrize("change, why", WRONG)
def test_what_the_bot_did_not_write_like_that_is_not_merged(merging, change, why):
    # neither in the first look, nor when it only happens after the yes of that one
    merging.judge()
    change(merging)
    for decision, proc in (merging.confirm(), merging.judge()):
        assert decision["merge"] is False and proc.returncode == 1
        assert why in proc.stdout or why in proc.stderr


STOPS = [
    (lambda it: main_tree(it.tree, ON.replace("Answers: merge", "Answers: report-only")),
     "`updateAnswers` in"),
    (lambda it: it.files["labels.json"].append("hold"), "it has the label `hold`"),
    (_pull(draft=True), "it is a draft"),
    (lambda it: it.files["reviews.json"].append({
        "author": "helper", "association": "COLLABORATOR", "state": "CHANGES_REQUESTED"}),
     "`helper` asked for changes"),
]


@pytest.mark.parametrize("change, why", STOPS)
def test_a_person_stops_it_at_the_last_moment(merging, change, why):
    merging.judge()
    change(merging)
    decision, proc = merging.confirm()
    assert decision["merge"] is False and proc.returncode == 0 and why in proc.stdout
    assert why in decision["comment"]["body"]


def test_it_waits_while_a_release_is_made(merging):
    merging.judge()
    merging.release = 701
    decision, proc = merging.confirm()
    assert decision["merge"] is False and proc.returncode == 0
    assert "the release pull request #701 is open" in decision["comment"]["body"]


RUNS = {"status": "in_progress", "conclusion": None}


@pytest.mark.parametrize("change, waits", [
    (lambda checks: checks[0].update(RUNS), True),
    (lambda checks: checks.pop(), True),
    (lambda checks: checks[0].update(conclusion="failure"), False),
    (lambda checks: checks[0].update(conclusion="cancelled"), False),
    # one is red for sure, whatever the other one will say
    (lambda checks: (checks[0].update(conclusion="failure"), checks[1].update(RUNS)), False)])
def test_an_answer_that_only_waits_for_its_tests_is_not_red(merging, change, waits):
    change(merging.files["checks.json"])
    decision, proc = merging.judge()
    assert decision["merge"] is False
    assert proc.returncode == (0 if waits else 1), proc.stdout
    assert "the required check" in proc.stdout and "the required check" in decision["text"]
    # the job with the key takes that no as it is: it only writes the comment
    decision, proc = merging.confirm()
    assert decision["merge"] is False and proc.returncode == 0
    assert "the required check" in decision["comment"]["body"]
    # nor when it happens after the yes of the first look: nothing is merged, and red the same way
    merging.files["checks.json"] = Merging(merging.path).files["checks.json"]
    assert merging.judge()[0]["merge"] is True
    change(merging.files["checks.json"])
    decision, proc = merging.confirm()
    assert decision["merge"] is False and proc.returncode == (0 if waits else 1), proc.stdout


def test_an_answer_does_not_wait_for_its_tests_for_ever(merging):
    merging.files["checks.json"][0].update(RUNS)
    # SENT, and the run of the day after it
    assert merging.judge(now="2026-12-23T21:00:00Z")[1].returncode == 0
    decision, proc = merging.judge(now="2026-12-23T21:00:01Z")
    assert decision["merge"] is False and proc.returncode == 1
    assert "did not end in time" in proc.stdout
    # a newer answer in the same pull request does not start the time again
    merging.issues.append(issue(no("gateway-api v9.0.0"), 513, created="2026-12-23T20:00:00Z"))
    merging.head = merging.plan()[1]
    assert merging.judge(numbers="512,513", now="2026-12-23T21:00:01Z")[1].returncode == 1
    # and the time is that of the answers in it, not of another one
    merging.issues[0]["body"] = "a bug"
    merging.head = merging.plan()[1]
    decision, proc = merging.judge(numbers="513", now="2026-12-23T21:00:01Z")
    assert decision["merge"] is False and proc.returncode == 0


def test_what_is_wrong_besides_the_tests_is_red_at_once(merging):
    merging.files["checks.json"][0].update(RUNS)
    merging.issues[0]["edited"] = True
    assert merging.judge()[1].returncode == 1
    merging.issues[0]["edited"] = False
    assert merging.judge()[1].returncode == 0
    merging.files["checks.json"] = "?"
    assert merging.judge()[1].returncode == 1


def test_another_commit_than_the_judged_one_is_never_merged(merging):
    assert merging.judge(written="c" * 40)[0]["merge"] is False
    merging.judge()
    merging.files["pull.json"]["head"] = "c" * 40
    decision, proc = merging.confirm()
    assert decision["merge"] is False and "the last commit is ccccccc" in proc.stdout


@pytest.mark.parametrize("args", [{"attempt": 2}, {"now": "2026-12-23T08:31:00Z"}])
def test_an_old_yes_does_not_count(merging, args):
    merging.judge()
    decision, proc = merging.confirm(**args)
    assert decision["merge"] is False and "Update answers" in proc.stdout


def test_what_github_refused_waits_for_the_next_run_of_this_workflow(merging):
    merging.judge()
    merging.confirm()
    answer = merging.path / "answer"
    answer.write_text("the base branch policy prohibits the merge `x`")
    proc = run("answers", "refused", "--facts", merging.facts, "--told",
               merging.path / "confirmed.json", "--answer", answer, "--decision", merging.told)
    decision = json.loads(merging.told.read_text())
    assert proc.returncode == 1 and decision["merge"] is False
    for text in (decision["comment"]["body"], merging.confirm(attempt=2)[1].stdout):
        assert "cluster track" not in text and "cluster-track" not in text
    assert "GitHub did not merge it: `the base branch policy" in decision["comment"]["body"]


def test_a_second_answer_in_the_meantime_waits_for_the_next_run(merging):
    merging.judge()
    merging.issues.append(issue(no("gateway-api v9.0.0"), 513))
    assert merging.confirm()[0]["merge"] is True


@pytest.mark.parametrize("numbers", ["", "512;x", "0x1", "513"])
def test_the_numbers_of_the_answers_are_checked(merging, numbers):
    decision, proc = merging.judge(numbers=numbers)
    assert decision["merge"] is False and proc.returncode == 1


# --- the scripts -------------------------------------------------------------------------------------------
# More of GitHub: the issues with their authors, who may write, and the comments of the
# workflow's own token.
MORE = '''
if args[:2] == ["api", "graphql"]:
    assert TOKEN == "default-token"
    # as GitHub: only what the query asks for, and the next pages only for who asks for them
    [query] = [arg for arg in args if arg.startswith("query=")]
    rows = [{key: value for key, value in each.items() if key in query} for each in state["sent"]
            if each["state"] == "OPEN" or "states: OPEN" not in query]
    size = state.get("page", 100)
    pages = [rows[at:at + size] for at in range(0, len(rows), size)] or [[]]
    if not ("--paginate" in args and "after: $endCursor" in query and "hasNextPage endCursor" in query):
        pages = pages[:1]
    for page in pages:
        print(json.dumps({"data": {"repository": {"issues": {"nodes": page}}}}))
    sys.exit()
if args[0] == "api" and "/collaborators/" in args[1]:
    login = args[1].split("/")[4]
    state["asked"].append(login)
    save()
    if login not in state["writers"]:
        print("read")
    else:
        print("write")
    sys.exit()
if args[0] == "api" and args[1] == "-X" and args[3].split("/")[3] == "issues" and TOKEN == "default-token":
    number, fields = int(args[3].split("/")[4]), json.load(sys.stdin)
    state["said"].append([number, fields])
    if fields.get("state") == "closed":
        [mine] = [each for each in state["sent"] if each["number"] == number]
        mine["state"] = "CLOSED"
    save()
    sys.exit()
assert args.pop(0) == "api"
'''


class Hub(GitHub):
    def seed(self, tree):
        main_tree(tree)
        self.env.update(GITHUB_RUN_ATTEMPT="1", RUN_URL=RUN_URL, GH_TOKEN="default-token",
                        BOT_TOKEN="app-token", GITHUB_OUTPUT=str(self.path / "output"))
        (self.path / "bin" / "gh").write_text(GH.replace('\nassert args.pop(0) == "api"\n', MORE))
        self.save(sent=[], writers=["maintainer"], asked=[], said=[])

    def send(self, body, number=512, author="maintainer", association="OWNER", **changes):
        self.save(sent=self.saved("sent") + [dict({
            "number": number, "state": "OPEN", "createdAt": SENT, "lastEditedAt": None, "includesCreatedEdit": False,
            "body": body, "authorAssociation": association,
            "author": {"login": author, "__typename": "User"}}, **changes)])

    def change(self, **changes):
        """Something happens to the last issue."""
        *others, last = self.saved("sent")
        self.save(sent=others + [dict(last, **changes)])

    def script(self, name, *args):
        checkout = self.path / "checkout"
        shutil.rmtree(checkout, ignore_errors=True)
        (self.path / "output").write_text("")
        self.git(self.path, "clone", "--quiet", "--branch", "main", self.origin, checkout)
        proc = subprocess.run(["bash", os.path.join(UPGRADE, name)] + [str(arg) for arg in args],
                              cwd=checkout, env=self.env, capture_output=True, text=True, check=False)
        self.output = dict(line.split("=", 1) for line in
                           (self.path / "output").read_text().splitlines())
        # what the job says to report-run.sh, or None
        self.red = json.loads(self.output.pop("verdict", '{"red": null}'))["red"]
        return proc

    def read(self, *args):
        """The job `read`: (the process of the planner, its decision)."""
        facts, output = self.path / "read", self.path / "read-output"
        shutil.rmtree(facts, ignore_errors=True)
        self.script("answer-facts.sh", facts)
        proc = run("answers", "plan", "--facts", facts, "--output", output, *args)
        return proc, json.loads((output / "decision.json").read_text())

    def merge(self):
        """The jobs `wait` and `merge`: what the bot said, and whether it merged."""
        told = self.path / "told.json"
        facts = self.path / "judge"
        shutil.rmtree(facts, ignore_errors=True)
        head, numbers = self.output["head"], self.output["answers"]
        self.script("answer-facts.sh", facts, "pull")
        now = subprocess.run(["date", "-u", "+%FT%TZ"], capture_output=True, text=True,
                             check=True).stdout.strip()
        self.judged = run("answers", "judge", "--facts", facts, "--written", head, "--answers",
                          numbers, "--now", now, "--decision", told)
        return self.script("bot-merge.sh", told, self.path / "verdict.json", "answers")

    def show(self, ref, path):
        return self.git(self.origin, "show", "%s:%s" % (ref, path))


@pytest.fixture
def hub(tmp_path):
    return Hub(tmp_path)


def test_from_the_issue_to_main_and_back(hub):
    hub.send(later(why="after the holidays"))
    proc = hub.script("answer-pull-request.sh")
    assert proc.returncode == 0, proc.stderr
    [pull] = hub.pulls()
    assert pull["ref"] == "bot/answers" and "- #512: topolvm 17.4.0" in pull["body"]
    assert hub.output["answers"] == "512"
    assert hub.git(hub.origin, "diff", "--name-only", "main", "bot/answers").split() == [HOLDS]
    assert hub.output["head"] in hub.saved("signed")
    # nothing is said before it is on main
    assert hub.script("answer-replies.sh").returncode == 0 and hub.saved("said") == []

    hub.script("answer-pull-request.sh")        # a run after one that stopped
    assert [pull["state"] for pull in hub.pulls()] == ["open"]
    assert hub.output["branch"] == answers.BRANCH
    hub.env["BOT_BRANCH"] = hub.output["branch"]    # the wait is for this pull request
    wrote = hub.output
    waited = hub.script("wait-for-checks.sh", 0, wrote["head"])
    assert waited.returncode == 0 and "did not end" not in waited.stdout, waited.stdout
    del hub.env["BOT_BRANCH"]
    hub.output = wrote
    proc = hub.merge()
    assert proc.returncode == 0 and "Merged #300." in proc.stdout, proc.stdout + proc.stderr
    assert 'reason: "Later (#512): after the holidays"' in hub.show("main", HOLDS)

    assert hub.script("answer-replies.sh").returncode == 0
    [[number, comment], [closed, state]] = hub.saved("said")
    assert (number, closed) == (512, 512) and comment["body"].startswith("Done")
    assert state == {"state": "closed", "state_reason": "completed"}
    # and nothing is left to do
    calls = len([call for call in hub.saved("calls") if call[0] != "GET"])
    hub.script("answer-pull-request.sh"), hub.script("answer-replies.sh")
    assert hub.output == {} and len(hub.saved("said")) == 2
    assert len([call for call in hub.saved("calls") if call[0] != "GET"]) == calls


@pytest.mark.parametrize("association, asked", [
    ("NONE", []), ("FIRST_TIME_CONTRIBUTOR", []), ("CONTRIBUTOR", ["stranger"])])
def test_a_strangers_form_does_nothing_at_all(hub, association, asked):
    hub.send(no(), author="stranger", association=association)
    for name in ("answer-pull-request.sh", "answer-replies.sh"):
        proc = hub.script(name)
        assert proc.returncode == 0, proc.stderr
    assert hub.pulls() == [] and hub.saved("said") == [] and hub.output == {}
    assert sorted(set(hub.saved("asked"))) == asked
    assert not [call for call in hub.saved("calls") if call[0] != "GET"]


def test_an_answer_that_is_taken_back_closes_the_pull_request(hub):
    hub.send(later())
    hub.script("answer-pull-request.sh")
    hub.change(state="CLOSED")
    proc = hub.script("answer-pull-request.sh")
    assert proc.returncode == 0 and [pull["state"] for pull in hub.pulls()] == ["closed"]
    assert "bot/answers" not in hub.git(hub.origin, "branch")


def test_an_edit_during_the_wait_stops_the_merge(hub):
    hub.send(later())
    hub.script("answer-pull-request.sh")
    before = hub.show("main", HOLDS)
    hub.change(lastEditedAt="2026-12-22T22:00:00Z")
    hub.merge()
    assert hub.judged.returncode == 1 and "its text was changed" in hub.judged.stdout
    assert hub.show("main", HOLDS) == before
    assert "did not merge this" in hub.saved("comments")[0]


def test_a_commit_that_somebody_added_is_never_merged_and_never_dropped(hub):
    hub.send(later())
    hub.script("answer-pull-request.sh")
    tree = hub.path / "theirs"
    hub.git(hub.path, "clone", "--quiet", "--branch", "bot/answers", hub.origin, tree)
    (tree / HOLDS).write_text((tree / HOLDS).read_text().replace("2027-03-01", "2029-03-01"))
    hub.commit(tree, "bot/answers")
    theirs, before = hub.git(hub.origin, "rev-parse", "bot/answers"), hub.show("main", HOLDS)
    hub.merge()
    assert hub.judged.returncode == 1 and hub.show("main", HOLDS) == before
    proc = hub.script("answer-pull-request.sh")
    assert proc.returncode == 1 and "#300 has work of a person (%s)" % theirs[:7] in proc.stderr
    assert hub.red[0].startswith("#300 has work of a person (%s), so the answers wait" % theirs[:7])
    assert hub.git(hub.origin, "rev-parse", "bot/answers") == theirs
    # without an answer nothing waits, and no run is red for it
    hub.change(state="CLOSED")
    proc = hub.script("answer-pull-request.sh")
    assert proc.returncode == 0 and "#300 has work of a person" in proc.stdout, proc.stderr
    assert (hub.red, hub.output) == ([], {})
    assert hub.git(hub.origin, "rev-parse", "bot/answers") == theirs
    assert [pull["state"] for pull in hub.pulls()] == ["open"]


def test_of_two_that_are_open_the_one_with_a_persons_work_counts(hub):
    """A person opened a closed one again."""
    hub.send(later())
    hub.script("answer-pull-request.sh")
    persons_commit(hub, "bot/answers")
    first = dict(hub.pulls()[0])
    hub.save(pulls=[dict(first, state="closed")])
    hub.script("answer-pull-request.sh")
    [_, second] = hub.pulls()
    heads = [hub.git(hub.origin, "rev-parse", pull["ref"]) for pull in (first, second)]
    for pulls in ([first, second], [second, first]):
        hub.save(pulls=pulls)
        proc = hub.script("answer-pull-request.sh")
        assert proc.returncode == 1 and "#300 has work of a person" in proc.stderr
        assert hub.output == {} and hub.pulls() == pulls
    assert heads == [hub.git(hub.origin, "rev-parse", pull["ref"]) for pull in (first, second)]


def test_the_switch_that_goes_off_during_the_wait_stops_the_merge(hub):
    hub.send(later())
    hub.script("answer-pull-request.sh")
    policy = hub.path / "seed" / POLICY
    policy.write_text(policy.read_text().replace("updateAnswers: merge", "updateAnswers: report-only"))
    hub.commit(hub.path / "seed", "main")
    before = hub.show("main", HOLDS)
    hub.merge()
    assert hub.show("main", HOLDS) == before


def test_with_no_list_of_pull_requests_the_right_branch_is_looked_at(hub):
    # bot-owned-facts.sh takes the one of the cluster track when nobody names one
    gh = hub.path / "bin" / "gh"
    gh.write_text(gh.read_text().replace("import ", "import sys\nif any('/pulls?' in arg for arg in "
                                         "sys.argv):\n    sys.exit('HTTP 502')\nimport ", 1))
    facts, seen = hub.path / "facts", hub.path / "seen"
    upgrade = hub.path / "upgrade"
    shutil.copytree(UPGRADE, upgrade)
    (upgrade / "bot-owned-facts.sh").write_text('echo "$BOT_BRANCH" > "%s"\n' % seen)
    subprocess.run(["bash", upgrade / "answer-facts.sh", facts, "pull"], env=hub.env, check=False,
                   cwd=hub.path / "seed", capture_output=True)
    assert not (facts / "answers-pulls.json").exists()
    assert seen.read_text() == "bot/answers\n"


# --- what the facts leave out -----------------------------------------------------------------------------
def test_a_closed_answer_does_not_count_again(hub):
    # its hold may be gone: a person deleted it to be asked earlier
    hub.send(no(), 511, state="CLOSED")
    for name in ("answer-pull-request.sh", "answer-replies.sh"):
        assert hub.script(name).returncode == 0
    assert hub.pulls() == [] and hub.saved("said") == []
    hub.send(later())
    hub.script("answer-pull-request.sh")
    assert hub.output["answers"] == "512"


def test_an_answer_behind_many_open_issues_is_read(hub):
    for number in range(500, 505):
        hub.send("a bug", number)
    hub.send(later())
    hub.save(page=2)
    assert hub.script("answer-pull-request.sh").returncode == 0
    assert hub.output["answers"] == "512"


@pytest.mark.parametrize("sign", [{"lastEditedAt": "2026-12-22T22:00:00Z"}, {"includesCreatedEdit": True}])
def test_each_sign_of_an_edit_counts(hub, sign):
    hub.send(later(), **sign)
    hub.script("answer-pull-request.sh")
    assert hub.pulls() == []
    hub.script("answer-replies.sh")
    assert "its text was changed after it was sent" in hub.saved("said")[0][1]["body"]


def test_an_author_that_github_does_not_know_stops_nobody_else(hub):
    gh = hub.path / "bin" / "gh"
    gh.write_text(gh.read_text().replace('    if login not in state["writers"]:', """
    if login == "gone":
        sys.exit("gh: Not Found (HTTP 404)")
    if login == "later":
        sys.exit("gh: Server Error (HTTP 502)")
    if login not in state["writers"]:""".lstrip("\n")))
    hub.send(no(), 511, author="gone", association="CONTRIBUTOR")
    hub.send(later())
    assert hub.script("answer-pull-request.sh").returncode == 0 and hub.output["answers"] == "512"
    # any other answer than that is no answer
    hub.send(no(), 513, author="later", association="CONTRIBUTOR")
    assert hub.script("answer-pull-request.sh").returncode != 0


# --- the work of a person, and of a stranger ----------------------------------------------------------------
def persons_commit(hub, branch, edit=lambda text: text + "# mine\n"):
    """A person pushes a commit to the branch: its name."""
    tree = hub.path / "person"
    shutil.rmtree(tree, ignore_errors=True)
    hub.git(hub.path, "clone", "--quiet", "--branch", branch, hub.origin, tree)
    (tree / HOLDS).write_text(edit((tree / HOLDS).read_text()))
    hub.commit(tree, branch)
    return hub.git(hub.origin, "rev-parse", "refs/heads/" + branch).strip()


def test_the_maintainers_own_day_that_was_merged_by_hand_stays(hub):
    hub.send(no())
    hub.script("answer-pull-request.sh")
    persons_commit(hub, "bot/answers", lambda text: text.replace("2027-12-22", "2027-02-01"))
    hub.git(hub.origin, "update-ref", "refs/heads/main", "refs/heads/bot/answers")
    hub.git(hub.origin, "update-ref", "-d", "refs/heads/bot/answers")
    hub.save(pulls=[dict(hub.pulls()[0], state="closed", merged=True)])
    before = hub.show("main", HOLDS)
    assert "2027-02-01" in before
    assert hub.script("answer-pull-request.sh").returncode == 0
    assert len(hub.pulls()) == 1 and hub.output == {} and hub.show("main", HOLDS) == before
    hub.script("answer-replies.sh")
    [[_, comment], [_, state]] = hub.saved("said")
    assert "on hold until 2027-02-01" in comment["body"] and state["state"] == "closed"


def test_a_branch_with_a_persons_commit_stays_when_its_pull_request_is_closed(hub):
    hub.send(later())
    hub.script("answer-pull-request.sh")
    theirs = persons_commit(hub, "bot/answers")
    hub.save(pulls=[dict(hub.pulls()[0], state="closed")])
    proc = hub.script("answer-pull-request.sh")
    assert proc.returncode == 0, proc.stderr
    assert "`bot/answers` has work of a person (%s)" % theirs[:7] in proc.stdout
    assert hub.git(hub.origin, "rev-parse", "bot/answers").strip() == theirs
    assert hub.pulls()[-1]["ref"] == hub.output["branch"] == "bot/answers.2"
    # and the rest goes its way: the wait, the judge and the merge look at that one
    wrote, hub.env["BOT_BRANCH"] = hub.output, hub.output["branch"]
    waited = hub.script("wait-for-checks.sh", 0, wrote["head"])
    assert "did not end" not in waited.stdout and "did not write" not in waited.stdout, waited.stdout
    del hub.env["BOT_BRANCH"]
    hub.output = wrote
    proc = hub.merge()
    assert "Merged #301." in proc.stdout, proc.stdout + proc.stderr
    assert 'reason: "Later (#512)"' in hub.show("main", HOLDS)
    assert "o/bot/answers.2" in hub.git(hub.origin, "log", "-1", "--format=%s", "main").replace(
        "gpillon", "o")


@pytest.mark.parametrize("closed", [False, True])
@pytest.mark.parametrize("name", LOOK_ALIKES)
def test_what_only_looks_like_the_bots_is_never_lost(hub, name, closed):
    hub.send(later())
    hub.script("answer-pull-request.sh")
    theirs = look_alike(hub, name, "bot/answers")
    if closed:
        hub.save(pulls=[dict(hub.pulls()[0], state="closed")])
    hub.send(no("gateway-api v9.0.0"), 513)     # so that the bot writes it again
    proc = hub.script("answer-pull-request.sh")
    assert hub.git(hub.origin, "rev-parse", "bot/answers").strip() == theirs
    assert [pull["ref"] for pull in hub.pulls()] == ["bot/answers"] + ["bot/answers.2"] * closed
    assert proc.returncode == (not closed), proc.stderr
    assert "does not list" in proc.stderr or theirs[:7] in proc.stdout + proc.stderr


def test_a_push_of_a_person_while_the_bot_closes_keeps_the_pull_request_open(hub):
    hub.send(later())
    hub.script("answer-pull-request.sh")
    theirs = race(hub, "bot/answers", "bot/answers")
    hub.save(sent=[])
    proc = hub.script("answer-pull-request.sh")
    assert proc.returncode == 1 and refused("bot/answers") in proc.stdout, proc.stdout + proc.stderr
    assert hub.git(hub.origin, "rev-parse", "bot/answers").strip() == theirs
    assert [pull["state"] for pull in hub.pulls()] == ["open"]


@pytest.mark.parametrize("moment", MOMENTS)
@pytest.mark.parametrize("there", [True, False])
def test_a_push_of_a_person_a_moment_before_the_bots_is_not_lost(hub, there, moment):
    hub.send(later())
    if there:
        hub.script("answer-pull-request.sh")
        hub.send(no("gateway-api v9.0.0"), 513)     # so that the bot writes it again
    theirs = race(hub, "bot/answers", "bot/answers" if there else "main", moment)
    proc = hub.script("answer-pull-request.sh")
    assert proc.returncode == 1 and hub.output == {} and refused("bot/answers") in proc.stdout
    assert hub.red == [refused("bot/answers")]      # for the issue
    assert hub.git(hub.origin, "rev-parse", "bot/answers").strip() == theirs


def test_a_stranger_on_the_branch_that_was_left_stops_no_answer(hub):
    hub.send(later())
    hub.script("answer-pull-request.sh")
    stranger = {"number": 666, "state": "open", "ref": "bot/answers", "title": "x", "body": "y",
                "user": {"login": "stranger"}}
    hub.save(pulls=[dict(hub.pulls()[0], state="closed"), stranger])
    left = hub.git(hub.origin, "rev-parse", "bot/answers")
    proc = hub.script("answer-pull-request.sh")
    # red, with the work done
    assert proc.returncode == 1 and "close #666 and delete its branch `bot/answers`" in proc.stderr
    assert [reason[:11] for reason in hub.red] == ["close #666 "]
    assert hub.output["branch"] == "bot/answers.2" and hub.output["answers"] == "512"
    assert "Merged #302." in hub.merge().stdout
    assert hub.git(hub.origin, "rev-parse", "bot/answers") == left
    # red as long as it is open, also when nothing is left to write; and the answer gets its reply
    for replies in (True, False):
        proc, decision = hub.read()
        # without the commits, so not a word about the branch
        assert proc.returncode == 1 and "delete" not in proc.stdout
        assert "close #666: `bot/answers` is a branch of the release bot" in proc.stdout
        assert (decision["write"], decision["close"], decision["reply"]) == (False, False, replies)
        hub.script("answer-replies.sh")
    assert hub.saved("said")[-1] == [512, {"state": "closed", "state_reason": "completed"}]
    assert hub.read("--dry-run")[0].returncode == 0
    hub.save(pulls=[dict(pull, state="closed") for pull in hub.pulls()])
    assert hub.read()[0].returncode == 0


@pytest.mark.parametrize("branch", ["bot/release", "bot/release.2"])
def test_a_stranger_on_the_branch_of_a_release_holds_no_answer(hub, branch):
    hub.send(later())
    hub.script("answer-pull-request.sh")
    wrote = hub.output
    hub.git(hub.origin, "update-ref", "refs/heads/" + branch, "main")
    release = {"number": 667, "state": "open", "ref": branch, "title": "x", "body": "y"}
    hub.save(pulls=hub.pulls() + [release])         # the bot's own holds it
    assert "Merged" not in hub.merge().stdout
    hub.save(pulls=hub.pulls()[:-1] + [dict(release, user={"login": "stranger"})])
    hub.output = wrote
    assert "Merged #300." in hub.merge().stdout
