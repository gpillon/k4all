"""fetch-changes.py: what came to main since a release, from git and from
GitHub's answers, whose rows here have the fields of real ones."""

import importlib.machinery
import importlib.util
import os
import subprocess
import time

import pytest

from planner import UPGRADE

SCRIPT = os.path.join(UPGRADE, "fetch-changes.py")


def load():
    loader = importlib.machinery.SourceFileLoader("fetch_changes", SCRIPT)
    spec = importlib.util.spec_from_loader("fetch_changes", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A repository with v1.0.0 and then a merge, a squash and a direct commit."""
    for name in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv("GIT_%s_NAME" % name, "t")
        monkeypatch.setenv("GIT_%s_EMAIL" % name, "t@example.com")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)

    def git(*args):
        return subprocess.run(("git", "-C", str(tmp_path)) + args, check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(name):
        (tmp_path / name).write_text(name)
        git("add", "--", name)
        git("commit", "-q", "-m", "change " + name)
        return git("rev-parse", "HEAD")

    git("init", "-q", "-b", "main")
    commit("old")
    git("tag", "v1.0.0")
    git("checkout", "-q", "-b", "topic")
    commit("a\nb")
    git("mv", "old", "new")
    git("commit", "-q", "-m", "move")
    git("checkout", "-q", "main")
    git("merge", "-q", "--no-ff", "-m", "Merge pull request #7", "topic")
    commits = {"merge": git("rev-parse", "HEAD"), "squash": commit("squashed"),
               "direct": commit("direct")}
    git("checkout", "-q", "--orphan", "other")
    git("commit", "-q", "-m", "elsewhere")
    git("tag", "v9.0.0")
    git("checkout", "-q", "main")
    return str(tmp_path), commits


def pull(number, merge_commit, login="gpillon", merged="2026-12-19T01:59:20Z", base="main"):
    return {"number": number, "user": {"login": login}, "merged_at": merged,
            "base": {"ref": base}, "merge_commit_sha": merge_commit}


def test_every_change_with_its_pull_request_and_paths(repo):
    path, commits = repo
    answers = {
        commits["merge"]: [pull(7, commits["merge"])],
        # it also is on the branch of an open pull request, and of another one
        commits["squash"]: [pull(9, None, merged=None), pull(6, "f" * 40),
                            pull(8, commits["squash"], login="k4all-release-bot[bot]")],
        # an open pull request to main has it: that is not how it came to main
        commits["direct"]: [pull(9, None, merged=None),
                            pull(5, commits["direct"], base="feat/x")],
    }
    doc = load().fetch(path, "v1.0.0", answers.__getitem__)
    assert doc["since"] == "v1.0.0"
    assert doc["changes"] == [
        # both sides of a move, and a name with a newline
        {"commit": commits["merge"], "pullRequest": 7, "author": "gpillon",
         "merged": "2026-12-19T01:59:20Z",
         "paths": ["a\nb", "new", "old"], "releases": []},
        {"commit": commits["squash"], "pullRequest": 8, "author": "k4all-release-bot[bot]",
         "merged": "2026-12-19T01:59:20Z",
         "paths": ["squashed"], "releases": []},
        {"commit": commits["direct"], "pullRequest": None, "author": None, "merged": None,
         "paths": ["direct"], "releases": []},
    ]


def test_the_releases_that_are_tagged_on_a_change(repo):
    # an annotated tag, as a release has, and one without; v1.0.0 is where the changes start
    path, commits = repo
    in_git(path, "tag", "-a", "-m", "K4All", "v1.1.0", commits["merge"])
    in_git(path, "tag", "v1.1.1-rc.1", commits["squash"])
    in_git(path, "tag", "v1.1.1", commits["squash"])
    in_git(path, "tag", "v1.2.0", "topic")      # not on main's own line
    asked = [{"tag_name": "v1.1.1", "draft": True, "prerelease": True, "assets": []},
             {"tag_name": "v1.1.0", "draft": False, "prerelease": True, "assets": [
                 {"name": "upgrade-graph.json", "state": "uploaded"}, {"name": "promotion.json"}]},
             {"tag_name": "v1.0.0", "draft": False, "prerelease": False, "assets": []}]
    doc = load().fetch(path, "v1.0.0", lambda commit: [], lambda: asked)
    assert [change["releases"] for change in doc["changes"]] == [
        [{"tag": "v1.1.0", "prerelease": True, "assets": ["upgrade-graph.json", "promotion.json"]}],
        # a draft and a tag alone have published nothing
        [{"tag": tag, "prerelease": None, "assets": []} for tag in ("v1.1.1", "v1.1.1-rc.1")], []]
    assert doc["tags"] == ["v1.0.0", "v1.1.0", "v1.1.1", "v1.1.1-rc.1", "v1.2.0", "v9.0.0"]


def test_a_release_that_github_does_not_tell_is_an_error_and_no_gap(repo):
    path, commits = repo
    in_git(path, "tag", "v1.1.0", commits["merge"])

    def nothing():
        raise ValueError("no answer")
    with pytest.raises(ValueError):
        load().fetch(path, "v1.0.0", lambda commit: [], nothing)
    # and nobody asks when nothing is tagged
    assert load().fetch(path, "v1.1.0", lambda commit: [], nothing)["changes"]


def test_a_commit_of_a_rebased_pull_request_finds_it(repo):
    # GitHub names only the last commit as merge_commit_sha
    path, _ = repo
    doc = load().fetch(path, "v1.0.0", lambda commit: [pull(8, "f" * 40)])
    assert {change["pullRequest"] for change in doc["changes"]} == {8}


@pytest.mark.parametrize("tag", ["v3.0.0", "v9.0.0"])
def test_a_release_that_is_not_in_the_history_is_an_error(repo, tag):
    with pytest.raises(subprocess.CalledProcessError):
        load().fetch(repo[0], tag, lambda commit: [])


def in_git(path, *args):
    return subprocess.run(("git", "-C", path) + args, check=True, capture_output=True,
                          text=True).stdout.strip()


def test_after_a_release_from_a_branch_the_changes_start_where_it_left_main(repo):
    # v1.0.1: v1.0.0 with the squashed change picked from main (k4all#413)
    path, commits = repo
    in_git(path, "update-ref", "refs/remotes/origin/main", "main")
    in_git(path, "checkout", "-q", "-b", "release/v1.0.1", "v1.0.0")
    in_git(path, "cherry-pick", "-x", commits["squash"])
    in_git(path, "tag", "v1.0.1")
    in_git(path, "checkout", "-q", "main")
    doc = load().fetch(path, "v1.0.1", lambda commit: [])
    assert doc["since"] == "v1.0.1"
    assert [change["commit"] for change in doc["changes"]] == list(commits.values())


@pytest.mark.parametrize("main_is_there", [False, True])
def test_a_checkout_that_is_older_than_the_release_is_an_error(repo, main_is_there):
    path, commits = repo
    in_git(path, "tag", "v1.0.1", "main")
    if main_is_there:
        in_git(path, "update-ref", "refs/remotes/origin/main", "main")
    in_git(path, "checkout", "-q", commits["merge"])
    with pytest.raises((subprocess.CalledProcessError, ValueError)):
        load().fetch(path, "v1.0.1", lambda commit: [])


def test_nothing_since_the_release_is_an_empty_list(repo):
    path, _ = repo
    subprocess.run(["git", "-C", path, "tag", "v1.0.1"], check=True)
    assert load().fetch(path, "v1.0.1", None) == {
        "since": "v1.0.1", "tags": ["v1.0.0", "v1.0.1", "v9.0.0"], "changes": []}


# --- a merge of a moment ago -------------------------------------------------------------
@pytest.fixture
def sleeps(monkeypatch):
    found = []
    monkeypatch.setattr("time.sleep", found.append)
    return found


def merged_by_github(path, minutes=0):
    """A commit that GitHub made on main, so many minutes ago; its SHA."""
    when = str(int(time.time()) - minutes * 60)
    env = dict(os.environ, GIT_COMMITTER_EMAIL="noreply@github.com",
               GIT_COMMITTER_DATE=when + " +0000")
    subprocess.run(["git", "-C", path, "commit", "-q", "--allow-empty", "-m", "x"], check=True, env=env)
    return subprocess.run(["git", "-C", path, "rev-parse", "HEAD"], check=True, capture_output=True,
                          text=True).stdout.strip()


def test_a_fresh_merge_is_asked_for_again(repo, sleeps, capsys):
    # GitHub knows the pull request of a merge only some seconds later
    path, commits = repo
    fresh = merged_by_github(path)
    answers = {fresh: [[], [pull(9, None, merged=None)], [pull(9, fresh)]]}
    doc = load().fetch(path, "v1.0.0", lambda commit: answers[commit].pop(0) if commit == fresh
                       else [pull(7, commit)])
    assert doc["changes"][-1]["pullRequest"] == 9 and sleeps == [5, 10]
    assert "does not know the pull request of %s yet" % fresh[:7] in capsys.readouterr().err


def test_what_has_no_pull_request_is_not_waited_for_for_ever(repo, sleeps):
    path, _ = repo
    first, second = merged_by_github(path), merged_by_github(path)
    asked = []
    doc = load().fetch(path, "v1.0.0", lambda commit: asked.append(commit) or [])
    # for all of them together a minute, and a commit that a person pushed gets none
    assert sum(sleeps) == 65 and asked.count(first) == 5 and asked.count(second) == 1
    assert len(asked) == 5 + 4 and {change["pullRequest"] for change in doc["changes"]} == {None}


def test_an_old_merge_without_one_is_not_waited_for(repo, sleeps):
    path, _ = repo
    merged_by_github(path, minutes=16)
    load().fetch(path, "v1.0.0", lambda commit: [])
    assert sleeps == []
