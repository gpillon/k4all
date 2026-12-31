"""release-planner.py issue: the one ready-for-human issue of a track, and
track-issue.sh, which applies what it decides."""

import json
import os
import stat
import subprocess

import pytest

from planner import DATA, UPGRADE, run

RUN_URL = "https://github.com/gpillon/k4all/actions/runs/1"
with open(os.path.join(DATA, "issue", "open-issues.json"), encoding="utf-8") as fh:
    OTHERS = json.load(fh)      # ready-for-human issues people opened


def decide(tmp_path, issues, *verdicts, track="watch"):
    """The decision on ``issues`` (what gh issue list prints) for verdicts,
    each the text of a file, or None for a file that is not there."""
    paths = []
    for number, text in enumerate(verdicts):
        path = tmp_path / ("verdict-%d.json" % number)
        path.unlink(missing_ok=True)
        if text is not None:
            path.write_text(text)
        paths.append(path)
    proc = run("issue", track, *paths, "--run-url", RUN_URL, stdin=json.dumps(issues))
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def verdict(*red, track="watch", person=()):
    return json.dumps({"track": track, "red": list(red), "person": list(person), "sections": []})


def opened(tmp_path, *red, number=300, track="watch"):
    """The open issue a red run left."""
    decision = decide(tmp_path, [], verdict(*red, track=track), track=track)
    return {"number": number, "title": decision["title"], "body": decision["body"]}


def test_a_red_verdict_opens_one_issue_with_the_reasons(tmp_path):
    decision = decide(tmp_path, OTHERS, verdict("Kubernetes 1.36 ends", "Fedora 45 ends"))
    assert decision["action"] == "open"
    assert "watch" in decision["title"].lower()
    assert "- Kubernetes 1.36 ends\n- Fedora 45 ends\n" in decision["body"]
    assert RUN_URL in decision["body"]


def test_a_green_track_that_waits_for_a_person_opens_one_too(tmp_path):
    decision = decide(tmp_path, OTHERS, verdict(person=["test v2.8.1 on Cilium"]))
    assert decision["action"] == "open"
    assert decision["title"] == "Release automation: the watch waits for a person"
    assert "is green, and waits for a person:\n\n- test v2.8.1 on Cilium\n" in decision["body"]
    assert "is red" not in decision["body"] and RUN_URL in decision["body"]


def test_red_comes_first_and_the_title_says_what_it_is_now(tmp_path):
    waits = verdict(person=["test it"])
    issue = dict(opened(tmp_path, "x"), number=300)
    assert decide(tmp_path, [issue], verdict("y"))["title"] == ""      # it is right
    decision = decide(tmp_path, [issue], waits)
    assert (decision["action"], decision["numbers"]) == ("update", [300])
    assert decision["title"].endswith("waits for a person") and "- test it\n" in decision["comment"]
    issue.update(title=decision["title"], body=decision["body"])
    assert decide(tmp_path, [issue], waits)["title"] == decide(tmp_path, [issue], waits)["comment"] == ""
    both = decide(tmp_path, [issue], verdict("broken", person=["test it"]))
    assert both["title"].endswith("is red") and "is red" in both["body"]
    assert "- broken\n- test it\n" in both["body"]
    # a title that a person gave it stays
    assert decide(tmp_path, [dict(issue, title="My own")], verdict("x"))["title"] == ""
    assert decide(tmp_path, [issue], verdict())["action"] == "close"


@pytest.mark.parametrize("person", ['"x"', "{}", "[1]", "null"])
def test_a_list_for_a_person_that_cannot_be_read_is_red(tmp_path, person):
    text = '{"track": "watch", "red": [], "person": %s}' % person
    assert "could not check: no verdict in" in decide(tmp_path, [], text)["body"]


def test_a_verdict_from_before_the_list_for_a_person_is_one(tmp_path):
    assert decide(tmp_path, [], '{"track": "watch", "red": []}')["action"] == "none"


def test_the_next_red_run_updates_that_issue(tmp_path):
    issue = opened(tmp_path, "Kubernetes 1.36 ends")
    decision = decide(tmp_path, OTHERS + [issue], verdict("Fedora 45 ends"))
    assert (decision["action"], decision["numbers"]) == ("update", [300])
    assert "- Fedora 45 ends\n" in decision["body"]
    assert "Kubernetes 1.36 ends" not in decision["body"]
    # an edit notifies nobody, so new reasons come as a comment too
    assert "- Fedora 45 ends" in decision["comment"]


def test_the_same_reasons_again_update_without_a_comment(tmp_path):
    issue = opened(tmp_path, "Kubernetes 1.36 ends")
    issue["body"] = issue["body"].replace("\n", "\r\n")     # edited in the browser
    decision = decide(tmp_path, [issue], verdict("Kubernetes 1.36 ends"))
    assert decision["action"] == "update" and decision["comment"] == ""


def test_a_green_run_closes_it_with_a_comment(tmp_path):
    issue = opened(tmp_path, "Kubernetes 1.36 ends")
    decision = decide(tmp_path, OTHERS + [issue], verdict())
    assert (decision["action"], decision["numbers"]) == ("close", [300])
    assert RUN_URL in decision["comment"]


def test_a_green_run_that_could_not_see_all_leaves_the_issue_as_it_is(tmp_path):
    issue = opened(tmp_path, "x")
    blind = json.dumps(dict(json.loads(verdict()), unseen=["nobody could see y"]))
    for issues in ([issue], []):
        assert decide(tmp_path, issues, blind) == {
            "action": "none", "numbers": [], "title": "", "body": "", "comment": ""}
    # also when only one of two could not
    assert decide(tmp_path, [issue], verdict(), blind)["action"] == "none"
    # what is red is told as always
    red = json.dumps(dict(json.loads(verdict("z")), unseen=["nobody could see y"]))
    assert decide(tmp_path, [issue], red) == decide(tmp_path, [issue], verdict("z"))
    assert decide(tmp_path, [], red)["action"] == "open"


@pytest.mark.parametrize("unseen", ['"x"', "{}", "[1]", "null"])
def test_a_list_of_what_nobody_saw_that_cannot_be_read_is_red(tmp_path, unseen):
    text = '{"track": "watch", "red": [], "unseen": %s}' % unseen
    assert "could not check: no verdict in" in decide(tmp_path, [], text)["body"]


def test_a_green_run_with_no_open_issue_does_nothing(tmp_path):
    assert decide(tmp_path, OTHERS, verdict())["action"] == "none"


def test_each_track_has_its_own_issue(tmp_path):
    issue = opened(tmp_path, "Kubernetes 1.36 ends")
    assert decide(tmp_path, [issue], verdict(track="cluster"), track="cluster")["action"] == "none"
    decision = decide(tmp_path, [issue], verdict("a gate failed", track="cluster"), track="cluster")
    assert decision["action"] == "open"
    assert decision["title"] != issue["title"]


def test_duplicates_the_oldest_is_updated_and_green_closes_all(tmp_path):
    issues = [opened(tmp_path, "x", number=310), opened(tmp_path, "x", number=300)]
    assert decide(tmp_path, issues, verdict("x"))["numbers"] == [300]
    assert decide(tmp_path, issues, verdict())["numbers"] == [300, 310]


@pytest.mark.parametrize("text", [
    None, "", "[]", "{}", '{"track": "watch"}', '{"track": "watch", "red": "x"}',
    '{"track": "node", "red": []}',
])
def test_a_missing_or_unreadable_verdict_is_red_never_green(tmp_path, text):
    issue = opened(tmp_path, "Kubernetes 1.36 ends")
    decision = decide(tmp_path, [issue], text)
    assert decision["action"] == "update"
    assert "could not check: no verdict in verdict-0.json" in decision["body"]


def test_several_verdicts_add_up(tmp_path):
    decision = decide(tmp_path, [], verdict("a"), verdict(), verdict("b"), None)
    assert "- a\n- b\n- could not check: no verdict in verdict-3.json" in decision["body"]


@pytest.mark.parametrize("listing", ["", "HTTP 502", "{}", '[{"number": 1}]'])
def test_an_unreadable_issue_list_fails(tmp_path, listing):
    # never "no issue": the run would then open a duplicate
    path = tmp_path / "verdict.json"
    path.write_text(verdict("x"))
    proc = run("issue", "watch", path, "--run-url", RUN_URL, stdin=listing)
    assert proc.returncode == 1 and proc.stdout == ""


# --- track-issue.sh -----------------------------------------------------------
FAKE_GH = """#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
if args[:2] == ["issue", "list"]:
    if os.environ.get("GH_LIST_FAILS"):
        sys.exit("HTTP 502")
    assert args[args.index("--label") + 1] == "ready-for-human"
    assert args[args.index("--state") + 1] == "open"
    print(os.environ["GH_ISSUES"])
else:
    if "--body-file" in args:
        at = args.index("--body-file") + 1
        args[at] = open(args[at]).read()
    with open(os.environ["GH_LOG"], "a") as fh:
        fh.write(json.dumps(args) + "\\n")
"""


def track_issue(tmp_path, issues, text, **env):
    """The process, and the gh calls that write."""
    gh = tmp_path / "bin" / "gh"
    gh.parent.mkdir(exist_ok=True)
    gh.write_text(FAKE_GH)
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    path, log = tmp_path / "verdict.json", tmp_path / "gh.log"
    path.write_text(text)
    log.write_text("")
    proc = subprocess.run(
        ["bash", os.path.join(UPGRADE, "track-issue.sh"), "watch", str(path)],
        capture_output=True, text=True, check=False,
        env=dict(os.environ, PATH="%s:%s" % (gh.parent, os.environ["PATH"]),
                 GH_ISSUES=json.dumps(issues), GH_LOG=str(log), RUN_URL=RUN_URL, **env))
    return proc, [json.loads(line) for line in log.read_text().splitlines()]


def test_the_script_opens_updates_and_closes(tmp_path):
    proc, [create] = track_issue(tmp_path, OTHERS, verdict("$(touch x) `ends`"))
    assert proc.returncode == 0, proc.stderr
    assert create[:2] == ["issue", "create"]
    assert create[create.index("--label") + 1] == "ready-for-human"
    body = create[create.index("--body-file") + 1]
    assert "- $(touch x) `ends`\n" in body
    issue = {"number": 300, "title": "t", "body": body}

    _, calls = track_issue(tmp_path, [issue], verdict("other"))
    assert [call[:3] for call in calls] == [["issue", "edit", "300"], ["issue", "comment", "300"]]

    assert "--title" not in calls[0]
    issue["title"] = create[create.index("--title") + 1]
    _, calls = track_issue(tmp_path, [issue], verdict(person=["test it"]))
    assert calls[0][calls[0].index("--title") + 1] == "Release automation: the watch waits for a person"

    _, calls = track_issue(tmp_path, [issue], verdict())
    assert [call[:3] for call in calls] == [["issue", "comment", "300"], ["issue", "close", "300"]]

    _, calls = track_issue(tmp_path, OTHERS, verdict())
    assert calls == []


def test_the_script_fails_when_it_cannot_list_the_issues(tmp_path):
    proc, calls = track_issue(tmp_path, [], verdict("x"), GH_LIST_FAILS="1")
    assert proc.returncode != 0 and calls == []


def test_a_reason_of_two_jobs_is_there_once(tmp_path):
    decision = decide(tmp_path, OTHERS, verdict("a", "b"), verdict("b", "a"))
    assert ":\n\n- a\n- b\n\n" in decision["body"]
