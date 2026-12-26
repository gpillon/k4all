"""A patch of the stream before a minor that was given up (k4all#413, ADR-0019): with
real git, what branch-facts.py finds, and what release_planner/older_stream.py says of
it. That the build and the promotion ask it is in test_release_planner_candidates.py and
test_release_planner_promote.py."""

import json
import os
import subprocess
import sys

import pytest

from older_stream_repo import FIX, Repository
from planner import UPGRADE
from release_planner import candidates, given_up, older_stream
from release_planner.facts import FactError

GONE = given_up.GivenUp("v2.9.0", "2027-01-08", "It loses routes.", False, None)


def entry(kind="node", gone=None):
    return candidates.Entry(kind, False, True, None, None, None, None, gone)


LISTED = {"v2.8.3": entry(), "v2.8.4": entry(), "v2.9.0": entry(gone=GONE)}


@pytest.fixture
def repo(tmp_path):
    return Repository(tmp_path)


def facts_of(tree, commit="HEAD", latest="v2.8.3"):
    proc = subprocess.run([sys.executable, os.path.join(UPGRADE, "branch-facts.py"), latest, commit],
                          env=dict(os.environ, BRANCH_FACTS_REPO=str(tree)),
                          capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    return older_stream.check(json.loads(proc.stdout), latest)


def reasons(tree, commit="HEAD"):
    return [problem.what for problem in older_stream.problems(
        "v2.8.4", "v2.8.3", LISTED, facts_of(tree, commit))]


def one(tree):
    (reason,) = reasons(tree)
    return reason


# --- what may go out -----------------------------------------------------------------------------
def test_a_branch_at_the_latest_release_with_a_picked_fix_may_go_out(repo):
    repo.start().pick(repo.fix).release()
    branch = facts_of(repo.path)
    assert older_stream.problems("v2.8.4", "v2.8.3", LISTED, branch) == []
    assert older_stream.compare_by_hand("v2.8.4", LISTED, branch) == []
    assert older_stream.brings("v2.8.4", "v2.8.3", branch).startswith(
        "v2.8.4 comes from a branch that starts at v2.8.3, with 1 change of main: `fix: the bug` (")


def test_a_fix_can_be_a_pull_request_and_the_branch_can_have_one_too(repo):
    repo.git("checkout", "-q", "main")
    merge = repo.pull("fix2", "fix: another", {"other": "2\n"})
    repo.push("main")
    repo.start()
    repo.git("checkout", "-q", "-b", "to-the-branch")
    repo.pick("-m", "1", merge)
    repo.git("checkout", "-q", "release/v2.8.4")
    repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request #2", "to-the-branch")
    repo.release()
    assert reasons(repo.path) == []


def test_a_squashed_pull_request_keeps_the_line(repo):
    repo.start()
    repo.commit("fix: two things (#3)\n\n* fix: the bug\n\n(cherry picked from commit %s)" % repo.fix,
                {FIX: "repaired\n"})
    assert reasons(repo.path) == []


def test_a_component_that_main_has_too_may_move(repo):
    repo.git("checkout", "-q", "main")
    move = repo.commit("fix(traefik): 43.3.2", {}, traefik="43.3.2")
    repo.push("main")
    repo.start()
    repo.commit("fix(traefik): 43.3.2\n\n(cherry picked from commit %s)" % move, {}, traefik="43.3.2")
    branch = facts_of(repo.path)
    assert older_stream.problems("v2.8.4", "v2.8.3", LISTED, branch) == []
    assert older_stream.compare_by_hand("v2.8.4", LISTED, branch) == [
        "v2.8.4 moves traefik from 43.3.1 to 43.3.2: check by hand that none of this is why v2.9.0 was "
        "given up"]


# --- the content of the given-up minor ------------------------------------------------------------
def test_a_release_from_main_has_the_content_of_the_given_up_minor(repo):
    repo.start(at="main").release()
    said = one(repo.path)
    assert "has 5 commits of main that v2.8.3 does not have" in said
    assert "main has the content of v2.9.0, which was given up" in said
    assert "`fix: the bug`" in said and "`feat(cilium)!: Cilium 1.21`" in said


def test_nor_from_a_commit_between_the_content_and_the_tag_of_the_minor(repo):
    # v2.9.0 is not in it, and Cilium 1.21 is
    repo.start(at=repo.minor + "^^").release()
    assert "`feat(cilium)!: Cilium 1.21`" in one(repo.path)


def test_nor_when_somebody_merges_main_into_the_branch(repo):
    repo.start()
    repo.commit("release: v2.8.4", {"docs/x": "x"})
    repo.git("merge", "-q", "--no-ff", "-X", "ours", "-m", "Merge branch 'main'", "main")
    assert "has 5 commits of main" in reasons(repo.path)[0]


def test_nor_when_the_branch_has_the_same_content_under_another_commit(repo):
    # a rebase, a patch or a copy: the commit is not one of main, and says nothing
    repo.start()
    repo.commit("feat: some changes", {}, cilium="1.21.0")
    said = one(repo.path)
    assert "without the line that names the source on main: `feat: some changes`" in said


def test_a_merge_with_a_change_of_its_own_is_a_change(repo):
    repo.start()
    repo.git("checkout", "-q", "-b", "side")
    repo.commit("docs: x", {"docs/x": "x"})
    repo.git("checkout", "-q", "release/v2.8.4")
    repo.commit("docs: y", {"docs/y": "y"})
    repo.git("merge", "-q", "--no-ff", "--no-commit", "side")
    (repo.path / FIX).write_text("something\n")
    repo.git("commit", "-q", "-a", "-m", "Merge branch 'side'")
    assert "`Merge branch 'side'`" in one(repo.path)


# --- what the next minor would lose ----------------------------------------------------------------
def test_a_fix_is_on_main_first(repo):
    repo.start()
    repo.git("checkout", "-q", "-b", "not-merged")
    fix = repo.commit("fix: only here", {FIX: "other\n"})
    repo.start().pick(fix)
    assert "whose source is not on main: `fix: only here`" in one(repo.path)


def test_no_component_is_newer_than_on_main(repo):
    repo.start()
    repo.commit("fix(traefik): 43.4.0\n\n(cherry picked from commit %s)" % repo.fix, {},
                traefik="43.4.0")
    assert "pins a newer version than main: traefik 43.4.0 (main has 43.3.1)" in one(repo.path)


def test_a_component_that_the_minor_moved_by_a_pick_is_said_to_a_person(repo):
    # Git cannot know that this change is the reason why the minor was given up.
    repo.start().pick("-m", "1", repo.git("rev-parse", "main~3"))
    branch = facts_of(repo.path)
    assert older_stream.problems("v2.8.4", "v2.8.3", LISTED, branch) == []
    (said,) = older_stream.compare_by_hand("v2.8.4", LISTED, branch)
    assert "moves cilium from 1.20.6 to 1.21.0" in said and "why v2.9.0 was given up" in said


def test_a_pick_that_changes_more_than_its_source_is_said_to_a_person(repo):
    repo.start()
    repo.commit("fix: the bug\n\n(cherry picked from commit %s)" % repo.fix,
                {FIX: "repaired\n", "other": "3\n", "docs/x": "x"})
    branch = facts_of(repo.path)
    assert older_stream.problems("v2.8.4", "v2.8.3", LISTED, branch) == []
    (said,) = older_stream.compare_by_hand("v2.8.4", LISTED, branch)
    assert "`fix: the bug`" in said and "(`other`)" in said


# --- the start of the branch -------------------------------------------------------------------------
def test_it_starts_at_the_latest_release(repo):
    repo.git("checkout", "-q", "-B", "older", "v2.8.3")
    repo.git("checkout", "-q", "--orphan", "elsewhere")
    repo.commit("docs: x", {"docs/x": "x"})
    assert any("does not contain v2.8.3, the Latest release" in said for said in reasons(repo.path))


def test_a_cluster_patch_cannot_come_from_a_branch():
    (problem,) = older_stream.problems("v2.8.4", "v2.8.3", dict(LISTED, **{"v2.8.4": entry("cluster")}),
                                       None)
    assert "is a cluster patch, which only main can build" in problem.what and problem.branch


# --- which release has to come from a branch ----------------------------------------------------------
def test_only_a_minor_that_was_given_up_asks_for_a_branch():
    assert older_stream.above("v2.8.4", LISTED) == "v2.9.0"
    assert older_stream.above("v2.10.0", LISTED) is None
    patch = GONE._replace(version="v2.8.5")
    assert older_stream.above("v2.8.4", {"v2.8.4": entry(), "v2.8.5": entry(gone=patch)}) is None
    both = dict(LISTED, **{"v2.9.1": entry(gone=GONE._replace(version="v2.9.1"))})
    assert older_stream.above("v2.8.4", both) == "v2.9.1"
    assert older_stream.above("v2.8.4", {"v2.8.4": entry(), "v2.9.0": entry()}) is None


# --- the facts ----------------------------------------------------------------------------------------
@pytest.mark.parametrize("ref, commit", [("refs/tags/v2.8.4", "HEAD"), ("main", "refs/tags/v2.8.4")])
def test_a_checkout_with_one_commit_is_enough(repo, tmp_path, ref, commit):
    """That is what the build and the promotion have."""
    repo.start().pick(repo.fix).release()
    tree = repo.as_the_runner_has_it(tmp_path / "runner", ref)
    if ref == "main":
        repo.git("fetch", "-q", "--no-tags", "origin", "+refs/tags/v2.8.4:refs/tags/v2.8.4", cwd=tree)
    assert facts_of(tree, commit) == facts_of(repo.path)


def test_facts_that_are_not_whole_are_no_facts(repo, tmp_path):
    right = facts_of(repo.start().pick(repo.fix).path)
    for wrong in ({}, None, dict(right, latest="v2.8.2"), dict(right, hasLatest="yes"),
                  dict(right, fromMain=None), dict(right, own=[{"commit": "abc"}]),
                  dict(right, pins={"own": {}})):
        with pytest.raises(FactError):
            older_stream.check(wrong, "v2.8.3")
    proc = subprocess.run([sys.executable, os.path.join(UPGRADE, "branch-facts.py"), "v7.0.0", "HEAD"],
                          env=dict(os.environ, BRANCH_FACTS_REPO=str(repo.path)),
                          capture_output=True, text=True, check=False)
    assert proc.returncode == 1 and not proc.stdout and "cannot read where HEAD comes from" in proc.stderr
