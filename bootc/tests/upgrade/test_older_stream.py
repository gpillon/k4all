"""A patch of the stream before a minor that was given up (k4all#413, ADR-0019): with
real git, what branch-facts.py finds, and what release_planner/older_stream.py says of
it; and what the build and the pull request say. The promotion is in
test_release_planner_promote.py."""

import json
import os
import re
import subprocess
import sys
import time

import pytest

from older_stream_repo import FIX, HOST, Repository, fragment
from planner import UPGRADE, run
from release_planner import candidates, given_up, older_stream
from release_planner.facts import FactError
from test_release_planner_candidates import Main
from test_release_planner_promote import NOTHING, STAY, World, from_a_branch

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


def said_of(repo):
    """([why it may not go out], [what a person looks at]) of the branch."""
    branch = facts_of(repo.path)
    found = older_stream.look_at("v2.8.4", LISTED, branch)
    assert all(text.startswith("v2.8.4, to look at: ") for text in found)
    return ([problem.what for problem in older_stream.problems("v2.8.4", "v2.8.3", LISTED, branch)],
            [text.removeprefix("v2.8.4, to look at: ") for text in found])


def own(repo, ref="HEAD~1"):
    """How a message names a commit of the branch: by default the one before the release."""
    return "`%s` (%s)" % (repo.git("log", "-1", "--format=%s", ref), repo.git("rev-parse", ref)[:12])


NO_CLASS = "is picked from main, no class known"


# --- what may go out -----------------------------------------------------------------------------
def test_a_branch_at_the_latest_release_with_a_picked_fix_may_go_out(repo):
    repo.start().pick(repo.fix).release()
    assert said_of(repo) == ([], ["%s %s" % (own(repo), NO_CLASS)])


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
    # v2.9.0 did not have it, so it is not why that was given up
    assert said_of(repo) == ([], ["it moves traefik from 43.3.1 to 43.3.2", "%s %s" % (own(repo, "HEAD"), NO_CLASS)])
    # somebody deleted the tag, and nobody knows
    assert "and v2.9.0 moved it too" in older_stream.look_at(
        "v2.8.4", LISTED, dict(branch, gaveUp={}))[0]


# --- the content of the given-up minor ------------------------------------------------------------
def test_a_release_from_main_has_the_content_of_the_given_up_minor(repo):
    repo.start(at="main").release()
    said = one(repo.path)
    assert "has 6 commits of main that v2.8.3 does not have" in said
    assert "main has the content of v2.9.0, which was given up" in said
    assert "`fix: the bug`" in said and "`feat(operator)!: k4all-operator v0.9.0`" in said


def test_nor_from_a_commit_between_the_content_and_the_tag_of_the_minor(repo):
    # v2.9.0 is not in it, and Cilium 1.21 is
    repo.start(at=repo.minor + "^^").release()
    assert "`feat(cilium)!: Cilium 1.21`" in one(repo.path)


def test_nor_when_somebody_merges_main_into_the_branch(repo):
    repo.start()
    repo.commit("release: v2.8.4", {"docs/x": "x"})
    repo.git("merge", "-q", "--no-ff", "-X", "ours", "-m", "Merge branch 'main'", "main")
    assert "has 6 commits of main" in reasons(repo.path)[0]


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


# --- a cluster patch is Latest, and has changes of the host that no image has -------------------------
@pytest.fixture
def after_a_cluster_patch(tmp_path):
    """v2.8.3 is a cluster patch for the image of v2.8.2. Its tree has #440, `class: minor`,
    and #441, `class: node`, and neither held it."""
    return Repository(tmp_path, image="v2.8.2")


def test_a_change_of_a_minor_that_no_image_has_does_not_go_out(after_a_cluster_patch):
    repo = after_a_cluster_patch
    repo.start().pick(repo.fix).release()
    (problem,) = older_stream.problems("v2.8.4", "v2.8.3", LISTED, facts_of(repo.path))
    assert ("v2.8.4 would ship 1 change of `class: minor`: v2.8.3 is a cluster patch, its tag is on main, and "
            "no image has it yet: `Merge pull request #1 from big` (%s)" % repo.big[:12]) == problem.what
    assert "take each of them back on the branch" in problem.edit and problem.branch


def is_in_the_tree(repo, commit, *left, said=True):
    """The line of a change of `class: minor` in the tree of the cluster patch. left: its files
    that are not as in the image. said: whether a commit says that it was taken back."""
    return "%s, `class: minor`, is in %s, a cluster patch, and no image has it. %s" % (
        own(repo, commit), repo.latest, "Not as in %s, the last image: %s%s" % (
            repo.image, ", ".join("`%s`" % path for path in left),
            ". A commit says that it was taken back" if said else "")
        if left else "Each of its files of the host is as in %s, the last image" % repo.image)


def others(repo, *commits, said="`class: node`"):
    return "it is the first image with %d other change%s of the host that v2.8.3, a cluster patch, has: %s" % (
        len(commits), "s" if len(commits) > 1 else "", "; ".join("%s, %s" % (own(repo, one), said) for one in commits))


def takes_back(repo, ref="HEAD~1", more=""):
    return "%s takes back a change of v2.8.3%s" % (own(repo, ref), more)


def test_the_branch_can_take_it_back_and_the_other_ones_are_named(after_a_cluster_patch):
    repo = after_a_cluster_patch
    repo.start().revert(repo.big).pick(repo.fix).release()
    # #441 changed the same file, so git cannot tell that nothing of #440 is left
    assert said_of(repo) == ([], [takes_back(repo, "HEAD~2"), "%s %s" % (own(repo), NO_CLASS),
                                  is_in_the_tree(repo, repo.big, HOST), others(repo, repo.small)])
    repo.start().revert(repo.small).revert(repo.big).release()
    assert said_of(repo) == ([], [takes_back(repo, "HEAD~2"), takes_back(repo), is_in_the_tree(repo, repo.big)])


@pytest.mark.parametrize("merge", [True, False])
def test_a_change_of_a_minor_that_the_branch_picks_again_is_refused(after_a_cluster_patch, merge):
    repo = after_a_cluster_patch
    pick_a_pull(repo.start().revert(repo.big), repo.big, merge)
    assert "picks 1 change of `class: minor` from main" in one(repo.path)


def test_only_what_a_cluster_patch_has_can_be_taken_back(after_a_cluster_patch):
    repo = after_a_cluster_patch
    repo.start().revert(repo.big).pick(repo.fix)
    repo.git("revert", "--no-edit", "HEAD")
    assert "without the line that names the source on main: `Revert \"fix: the bug\"`" in one(repo.path)


def test_the_class_is_the_one_that_main_says_now(after_a_cluster_patch):
    repo = after_a_cluster_patch
    repo.git("checkout", "-q", "main")
    repo.commit("chore: correct the class of #440 and #441", dict(fragment(440, "node"), **fragment(441, "minor")))
    repo.push("main")
    repo.start().pick(repo.fix).release()
    assert "1 change of `class: minor`" in one(repo.path) and repo.small[:12] in one(repo.path)
    # the build of v2.9.0 took them out of main: the last text counts
    repo.git("checkout", "-q", "main")
    repo.git("rm", "-q", "-r", "bootc/upgrade/changes")
    repo.commit("release: x", {})
    repo.push("main")
    (reason,) = reasons(repo.path, "refs/tags/v2.8.4")
    assert "1 change of `class: minor`" in reason and repo.small[:12] in reason


def test_or_the_last_one_that_main_had(tmp_path):
    def then(repo):
        repo.commit("chore: correct the class of #440", fragment(440, "node"))
    repo = Repository(tmp_path, image="v2.8.2", then=then)
    repo.git("checkout", "-q", "main")
    repo.git("rm", "-q", "-r", "bootc/upgrade/changes")
    repo.commit("release: x", {})
    repo.push("main")
    repo.start().pick(repo.fix).release()
    assert said_of(repo) == ([], ["%s %s" % (own(repo), NO_CLASS), others(repo, repo.big, repo.small)])


def test_a_pull_request_that_collects_others_has_the_latest_class_of_them(after_a_cluster_patch):
    repo = after_a_cluster_patch
    branch = facts_of(repo.start().pick(repo.fix).release().path)
    change, other = branch["unshipped"][:2]
    for order in (1, -1):
        collects = dict(change, fragments=(change["fragments"] + other["fragments"])[::order])
        found = older_stream.problems("v2.8.4", "v2.8.3", LISTED, dict(branch, unshipped=[collects, other]))
        assert ["1 change of `class: minor`" in problem.what for problem in found] == [True]


@pytest.mark.parametrize("text", ["class: big\npreReboot: true\n", "{", None])
def test_a_change_with_no_class_is_named(after_a_cluster_patch, text):
    repo = after_a_cluster_patch
    repo.start().pick(repo.fix).release()
    branch = facts_of(repo.path)
    branch["unshipped"][0]["fragments"] = [] if text is None else [
        {"path": "bootc/upgrade/changes/440.yaml", "text": text}]
    assert older_stream.problems("v2.8.4", "v2.8.3", LISTED, branch) == []
    assert "with 2 other changes of the host that v2.8.3, a cluster patch, has: %s, no class known; %s, `class: " \
        "node`" % (own(repo, repo.big), own(repo, repo.small)) in older_stream.look_at("v2.8.4", LISTED, branch)[-1]


def with_a_try(repo):
    """The revert is one of three commits, and the other two are a try and its end."""
    repo.git("checkout", "-q", "-b", "try")
    repo.revert(repo.big).commit("fix: a try", {HOST + "-try": "x\n"})
    repo.revert("HEAD")
    repo.git("checkout", "-q", "main")
    repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request #1 from try", "try")


@pytest.mark.parametrize("then", [
    with_a_try,
    lambda repo: repo.pull_a_revert(repo.big),          # GitHub's button
    lambda repo: repo.pull_a_revert(repo.big + "^2"),   # somebody named the commit, not its merge
    lambda repo: repo.revert(repo.big)])                # with no pull request
def test_what_main_took_back_itself_is_not_asked_of_the_branch(tmp_path, then):
    # the revert deletes the change fragment too
    repo = Repository(tmp_path, image="v2.8.2", then=then)
    repo.start().pick(repo.fix).release()
    red, look = said_of(repo)
    assert red == [] and look[1] == is_in_the_tree(repo, repo.big, HOST)
    assert own(repo, repo.small) in look[2]


@pytest.mark.parametrize("before_the_tag", [True, False])
def test_a_revert_of_a_part_takes_nothing_back(tmp_path, before_the_tag):
    # one of the two commits of a pull request: nobody says that all of it is gone
    def two(repo):
        repo.git("checkout", "-q", "-b", "two")
        repo.commit("feat(host): one", dict(fragment(442, "minor"), **{HOST + "-1": "x\n"}))
        repo.commit("feat(host): two", {HOST + "-2": "x\n"})
        repo.git("checkout", "-q", "main")
        repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request #442 from two", "two")
        repo.two = repo.head()
        if before_the_tag:
            repo.pull_a_revert(repo.two + "^2")
    repo = Repository(tmp_path, image="v2.8.2", then=two)
    repo.start().revert(repo.big)
    if not before_the_tag:
        repo.revert(repo.two + "^2")
    assert "would ship 1 change of `class: minor`" in one(repo.path) and repo.two[:12] in one(repo.path)
    assert reasons(repo.revert(repo.two + "^2^").path) == []


def test_a_minor_of_which_nothing_is_left_is_not_refused(tmp_path):
    # somebody wrote the old file again before the tag, and no message names what that takes back
    repo = Repository(tmp_path, image="v2.8.2", then=lambda repo: repo.commit(
        "fix(host): as it was", {HOST: repo.git("show", "v2.8.2:" + HOST) + "\n"}))
    assert said_of(repo.start().pick(repo.fix).release()) == (
        [], ["%s %s" % (own(repo), NO_CLASS), is_in_the_tree(repo, repo.big)])


def test_the_tree_can_be_shallow_too(tmp_path):
    repo = Repository(tmp_path, image="v2.8.2", then=lambda repo: repo.pull_a_revert(repo.big))
    repo.start().pick(repo.fix).release()
    tree = repo.as_the_runner_has_it(tmp_path / "runner", "refs/tags/v2.8.4")
    assert facts_of(tree) == facts_of(repo.path) and facts_of(tree)["image"] == "v2.8.2"


def test_a_release_with_an_image_of_its_own_has_nothing_unshipped(repo):
    branch = facts_of(repo.start().pick(repo.fix).release().path)
    assert (branch["image"], branch["unshipped"]) == (None, [])


# --- what the branch picks ------------------------------------------------------------------------------
def a_change_of_the_host(repo, release_class, apart=False, squash=False, files=None, **pins):
    """Pull request #450 on main, which changes the host, or ``files`` and ``pins``. apart:
    its fragment is a commit of its own. release_class: None for no fragment."""
    repo.git("checkout", "-q", "main")
    repo.git("checkout", "-q", "-b", "host")
    said = fragment(450, release_class) if release_class else {}
    if apart:
        repo.commit("chore(release): the change fragment", said)
    repo.host = repo.commit("feat(host): a new tool", dict(
        {} if apart else said, **({HOST: "new\n"} if files is None else files)), **pins)
    repo.git("checkout", "-q", "main")
    if squash:
        repo.git("merge", "-q", "--squash", "host")
        repo.git("commit", "-q", "-m", "feat(host): a new tool, see #440 (#450)")
    else:
        repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request #450 from host", "host")
    repo.push("main")
    return repo.head()


def picks(repo, pulled, merge=True):
    """The branch with a pull request of main, or with the one commit ``repo.host`` of it."""
    return repo.start().pick(*(("-m", "1", pulled) if merge else (repo.host,))).release()


@pytest.mark.parametrize("merge", [True, False])
def test_a_change_of_a_minor_cannot_be_picked(repo, merge):
    pulled = a_change_of_the_host(repo, "minor")
    repo.start().pick(*(("-m", "1", pulled) if merge else (repo.host,))).pick(repo.fix).release()
    (problem,) = older_stream.problems("v2.8.4", "v2.8.3", LISTED, facts_of(repo.path))
    title = "Merge pull request #450 from host" if merge else "feat(host): a new tool"
    assert problem.what.startswith("v2.8.4 picks 1 change of `class: minor` from main, which only a minor "
                                   "can bring: `%s` (" % title)
    assert "start its branch at the tag v2.8.3 again" in problem.edit and problem.branch


@pytest.mark.parametrize("merge", [True, False])
def test_a_change_of_a_patch_can(repo, merge):
    pulled = a_change_of_the_host(repo, "node", apart=True)
    repo.start().pick(*(("-m", "1", pulled) if merge else (repo.host,))).release()
    assert said_of(repo) == ([], ["%s is picked from main, %s" % (
        own(repo), "`class: node`" if merge else "a part of a pull request of `class: node`")])


@pytest.mark.parametrize("merge", [True, False])
def test_the_class_of_a_pick_is_the_one_that_main_says_now(repo, merge):
    pulled = a_change_of_the_host(repo, "minor", apart=not merge)
    repo.commit("chore: correct the class of #450", fragment(450, "node"))
    repo.push("main")
    red, (look,) = said_of(picks(repo, pulled, merge))
    assert red == [] and "`class: node`" in look


def test_a_part_of_a_change_of_a_minor_is_said_to_a_person(repo):
    # the fragment is another commit of that pull request, and this part can be harmless
    pulled = a_change_of_the_host(repo, "minor", apart=True)
    assert said_of(picks(repo, pulled, merge=False)) == (
        [], [own(repo) + " is picked from main, a part of a pull request of `class: minor`"])


@pytest.mark.parametrize("merge", [True, False])
def test_a_component_of_a_minor_cannot_be_picked_either(repo, merge):
    # a new major version: only the release manifest changes
    pulled = a_change_of_the_host(repo, "minor", files={}, traefik="44.0.0")
    assert "picks 1 change of `class: minor` from main" in one(picks(repo, pulled, merge).path)


def test_a_component_of_a_cluster_patch_can(repo):
    pulled = a_change_of_the_host(repo, "cluster", files={}, traefik="43.3.2")
    assert said_of(picks(repo, pulled)) == ([], [
        "it moves traefik from 43.3.1 to 43.3.2", own(repo) + " is picked from main, `class: cluster`"])


@pytest.mark.parametrize("squash", [False, True])
@pytest.mark.parametrize("deleted", [False, True])
def test_a_fragment_that_came_to_main_later_counts(repo, squash, deleted):
    pulled = a_change_of_the_host(repo, None, squash=squash)
    repo.commit("chore(release): the fragment that #450 had not", fragment(450, "minor"))
    if deleted:         # by the release commit of the next minor
        repo.git("rm", "-q", "-r", "bootc/upgrade/changes")
        repo.commit("release: x", {})
    repo.push("main")
    repo.start().pick(*(() if squash else ("-m", "1")), pulled).release()
    assert "picks 1 change of `class: minor` from main" in one(repo.path)
    if not squash:      # one commit of it
        red, look = said_of(picks(repo, pulled, merge=False))
        assert red == [] and "picked from main, a part of a pull request of `class: minor`" in look[0]


def test_a_number_that_a_commit_only_names_does_not_count(repo):
    # "(#450)" at the end of a commit inside a pull request is often an issue
    repo.git("checkout", "-q", "main")
    repo.commit("chore: x", fragment(450, "minor"))
    merge = repo.pull("other", "fix(host): what somebody saw (#450)", {HOST: "new\n"})
    repo.push("main")
    repo.start().pick(merge + "^2").release()
    assert said_of(repo) == ([], ["%s %s" % (own(repo), NO_CLASS)])


def test_a_later_fragment_counts_in_the_tree_of_a_cluster_patch_too(tmp_path):
    def then(repo):
        repo.git("checkout", "-q", "main")
        a_change_of_the_host(repo, None, files={HOST + "-new": "x\n"})
    repo = Repository(tmp_path, image="v2.8.2", then=then)
    red, look = said_of(repo.start().revert(repo.big).release())
    assert red == [] and "`Merge pull request #450 from host` (" in look[-1] and "), no class known" in look[-1]
    repo.git("checkout", "-q", "main")
    repo.commit("chore(release): the fragment that #450 had not", fragment(450, "minor"))
    repo.push("main")
    red, _ = said_of(repo.start().revert(repo.big).release())
    assert len(red) == 1 and "would ship 1 change of `class: minor`" in red[0]


@pytest.mark.parametrize("merge", [True, False])
def test_a_pick_whose_class_nobody_can_read_has_none(repo, merge):
    pulled = a_change_of_the_host(repo, "big", apart=not merge)
    assert said_of(picks(repo, pulled, merge)) == ([], ["%s %s" % (own(repo), NO_CLASS)])


def test_a_class_that_nobody_can_read_does_not_hide_a_minor(repo, tmp_path):
    collects = {**fragment(449, "big"), **fragment(451, "node"), HOST: "new\n"}
    pulled = a_change_of_the_host(repo, "minor", files=collects)
    assert "picks 1 change of `class: minor` from main" in one(picks(repo, pulled).path)
    # and in the tree of a cluster patch
    os.makedirs(tmp_path / "other")
    repo = Repository(tmp_path / "other", image="v2.8.2", then=lambda repo: a_change_of_the_host(
        repo, "minor", files={**fragment(449, "big"), HOST + "-new": "x\n"}))
    red, _ = said_of(repo.start().revert(repo.big).pick(repo.fix).release())
    assert len(red) == 1 and "would ship 1 change of `class: minor`" in red[0]


def after_the_tag(repo, commit, **more):
    """main takes ``commit`` back when v2.8.3 has its tag already. The merge of that."""
    repo.git("checkout", "-q", "main")
    merge = repo.pull_a_revert(commit, **more)
    repo.push("main")
    return merge


def pick_a_pull(repo, commit, merge, start=False):
    repo = repo.start() if start else repo
    return repo.pick(*(("-m", "1", commit) if merge else (commit + "^2",)))


@pytest.mark.parametrize("merge", [True, False])
def test_the_branch_can_pick_the_revert_of_main(after_a_cluster_patch, merge):
    # the title of the merge does not say what it reverts, the commit in it does
    repo = after_a_cluster_patch
    revert = after_the_tag(repo, repo.big)
    assert said_of(pick_a_pull(repo.start().revert(repo.small), revert, merge).release()) == (
        [], [takes_back(repo, "HEAD~2"), "%s %s" % (own(repo), NO_CLASS), is_in_the_tree(repo, repo.big)])


def test_the_message_names_both_ways_to_take_a_change_back(after_a_cluster_patch):
    repo = after_a_cluster_patch
    (problem,) = older_stream.problems("v2.8.4", "v2.8.3", LISTED, facts_of(
        repo.start().pick(repo.fix).release().path))
    assert problem.edit == (
        "take each of them back on the branch: use git revert (a merge needs -m 1), or pick the commit of main "
        "that reverted it, if that one is not of `class: minor` itself, and keep the line \"This reverts commit "
        "SHA\"")


def test_the_message_names_the_file_with_the_class(repo):
    pulled = a_change_of_the_host(repo, "minor")
    (problem,) = older_stream.problems("v2.8.4", "v2.8.3", LISTED, facts_of(picks(repo, pulled).path))
    assert problem.edit.endswith(
        "When a change needs no minor, correct the `class` of its change fragment on main: the file in "
        "bootc/upgrade/changes/ with the number of its pull request")


def test_only_what_the_pick_brings_to_a_node_counts(repo):
    # somebody left the change of the host out, and kept what is written about it
    pulled = a_change_of_the_host(repo, "minor")
    repo.start().commit("docs: x\n\n(cherry picked from commit %s)" % pulled, {"docs/notes": "x\n"})
    assert said_of(repo) == ([], [
        own(repo, "HEAD") + " is picked from main, `class: minor`. It changes neither the host nor the release "
        "manifest. It is not the same change as on main, or the lines around it are others"])


def test_a_fix_can_be_a_revert(repo):
    repo.git("checkout", "-q", "main")
    repo.revert(repo.shipped)
    fix = repo.head()
    repo.push("main")
    repo.start().pick(fix).release()
    # its message names what it reverts, and the commit of main that it comes from
    message = repo.git("log", "-1", "--format=%B", "HEAD~1")
    assert "This reverts commit" in message and "(cherry picked from commit" in message
    assert said_of(repo) == ([], ["%s %s" % (own(repo), NO_CLASS)])


# --- what no program sees: a person looks, and the promotion waits ---------------------------------------
def the_rest_of_a_minor_by_rebase(new):
    repo = new()
    a_change_of_the_host(repo, "minor")
    rest = repo.commit("feat(host)!: the rest of it (#450)", {HOST + "-rest": "x\n"})
    return repo.start().pick(rest), STAY, "picks 1 change of `class: minor` from main"


def a_minor_by_rebase_with_the_fragment_in_the_next_commit(new):
    repo = new()
    repo.git("checkout", "-q", "main")
    host = repo.commit("feat(host): a new tool", {HOST: "new\n"})
    repo.commit("chore(release): the change fragment", fragment(450, "minor"))
    repo.start().pick(host)
    return repo, NOTHING, "%s %s" % (own(repo, "HEAD"), NO_CLASS)


def the_revert_of_a_revert(new):
    repo = new()
    gone = after_the_tag(repo, a_change_of_the_host(repo, "minor"), keep_fragments=True)
    pick_a_pull(repo, after_the_tag(repo, gone, keep_fragments=True), True, start=True)
    return repo, NOTHING, "%s %s" % (own(repo, "HEAD"), NO_CLASS)


def a_minor_that_main_picked_again(new):
    repo = new()
    pulled = a_change_of_the_host(repo, "minor")
    after_the_tag(repo, pulled, keep_fragments=True)
    repo.git("checkout", "-q", "-b", "again")
    repo.pick("-m", "1", pulled)
    repo.git("checkout", "-q", "main")
    repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request #451 from again", "again")
    pick_a_pull(repo, repo.head(), True, start=True)
    return repo, NOTHING, "%s %s" % (own(repo, "HEAD"), NO_CLASS)


def reverted_and_brought_back_before_the_tag(new):
    def then(repo):
        repo.git("checkout", "-q", "-b", "back")
        repo.revert(repo.big).revert("HEAD").commit("docs: why", {"docs/why": "x\n"})
        repo.git("checkout", "-q", "main")
        repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request #451 from back", "back")
    repo = new("v2.7.8", then)
    return repo.start().pick(repo.fix), NOTHING, is_in_the_tree(repo, repo.big, HOST)


def a_text_that_quotes_the_line(new):
    repo = new("v2.7.8", lambda repo: repo.commit(
        "docs: how to revert\n\nThis reverts commit %s." % repo.big, {"docs/how": "x\n"}))
    return repo.start().pick(repo.fix), NOTHING, is_in_the_tree(repo, repo.big, HOST)


def the_line_in_the_pick_of_another_fix(new):
    repo = new("v2.7.8")
    repo.start().commit("fix: the bug\n\nThis reverts commit %s.\n\n(cherry picked from commit %s)" % (
        repo.big, repo.fix), {FIX: "repaired\n"})
    return repo, NOTHING, is_in_the_tree(repo, repo.big, HOST)


def a_merge_that_keeps_the_old_file(new):
    repo = new("v2.7.8")
    revert = after_the_tag(repo, repo.big)
    repo.start().git("checkout", "-q", "-b", "topic")
    pick_a_pull(repo, revert, True).git("checkout", "-q", repo.branch)
    repo.git("merge", "-q", "--no-ff", "-s", "ours", "-m", "Merge pull request #452 from topic", "topic")
    return repo, NOTHING, is_in_the_tree(repo, repo.big, HOST)


def reverted_and_written_again(new):
    repo = new("v2.7.8")
    text = (repo.path / HOST).read_text()
    gone = after_the_tag(repo, repo.big)
    again = repo.pull("again", "feat(host): once more", {HOST: text})
    pick_a_pull(pick_a_pull(repo, gone, True, start=True), again, True)
    return repo, NOTHING, is_in_the_tree(repo, repo.big, HOST)


def a_class_that_was_corrected_and_deleted(new):
    repo = new()
    pulled = a_change_of_the_host(repo, "node")
    repo.commit("chore: correct the class of #450", fragment(450, "minor"))
    repo.git("rm", "-q", "-r", "bootc/upgrade/changes")
    repo.commit("release: x", {})
    pick_a_pull(repo, pulled, True, start=True)
    return repo, STAY, "picks 1 change of `class: minor` from main"


def a_component_that_was_reverted_before_the_tag(new):
    def then(repo):
        repo.traefik = a_change_of_the_host(repo, "minor", files={}, traefik="44.0.0")
        repo.pull_a_revert(repo.traefik)
        repo.read_pins()
    repo = new("v2.7.8", then)
    repo.git("checkout", "-q", "main")
    repo.pull("again", "feat(traefik)!: 44", {}, traefik="44.0.0")
    pick_a_pull(repo, repo.traefik, True, start=True)
    return repo, STAY, "picks 1 change of `class: minor` from main"


@pytest.mark.parametrize("history", [
    the_rest_of_a_minor_by_rebase, a_minor_by_rebase_with_the_fragment_in_the_next_commit, the_revert_of_a_revert,
    a_minor_that_main_picked_again, reverted_and_brought_back_before_the_tag, a_text_that_quotes_the_line,
    the_line_in_the_pick_of_another_fix, a_merge_that_keeps_the_old_file, reverted_and_written_again,
    a_class_that_was_corrected_and_deleted, a_component_that_was_reverted_before_the_tag])
def test_no_history_brings_a_minor_out_without_a_person(tmp_path, history):
    """The promotion on Thursday, with the facts of real git and every check green."""
    (tmp_path / "git").mkdir()
    repo, code, line = history(lambda image=None, then=None: Repository(
        tmp_path / "git", "v2.8.0", "v2.8.1", image, then))
    repo.push("main")
    world = World(tmp_path)
    from_a_branch(world)
    world.branches["v2.8.1"] = facts_of(repo.path, latest="v2.8.0")
    found, decision, report = world.ask()
    assert found == code, report
    assert any(line in reason for reason in decision["red"] + decision["person"]), report


# --- what the given-up minor moved -------------------------------------------------------------------
def test_a_minor_moved_what_it_has_since_its_line_left_the_one_of_latest(repo):
    # v2.8.4 has a newer Traefik than v2.9.0, which never touched it
    repo.git("checkout", "-q", "main")
    move = repo.commit("fix(traefik): 43.3.2", {}, traefik="43.3.2")
    repo.push("main")
    repo.start()
    repo.commit("fix(traefik): 43.3.2\n\n(cherry picked from commit %s)" % move, {}, traefik="43.3.2")
    repo.release()
    pins = facts_of(repo.path, "refs/tags/v2.8.4", latest="v2.8.4")["gaveUp"]["v2.9.0"]
    assert pins["before"]["traefik"] == pins["own"]["traefik"] == "43.3.1"
    assert (pins["before"]["cilium"], pins["own"]["cilium"]) == ("1.20.6", "1.21.0")


def test_a_given_up_release_without_a_tag_can_have_moved_everything(repo):
    repo.git("push", "-q", "origin", ":refs/tags/v2.9.0")
    repo.start().pick("-m", "1", repo.git("rev-parse", "main~4"))
    branch = facts_of(repo.path)
    assert branch["gaveUp"] == {}
    assert "v2.9.0 moved it too" in older_stream.look_at("v2.8.4", LISTED, branch)[0]


# --- what the next minor would lose ----------------------------------------------------------------
def test_a_fix_is_on_main_first(repo):
    repo.start()
    repo.git("checkout", "-q", "-b", "not-merged")
    fix = repo.commit("fix: only here", {FIX: "other\n"})
    repo.start().pick(fix)
    assert "whose source is not on main: `fix: only here`" in one(repo.path)


def test_a_source_that_nobody_has_is_not_on_main(repo):
    repo.start().commit("fix: x\n\n(cherry picked from commit %s)" % ("0" * 39 + "1"), {FIX: "other\n"})
    assert "whose source is not on main: `fix: x`" in one(repo.path)


def test_no_component_is_newer_than_on_main(repo):
    repo.start()
    repo.commit("fix(traefik): 43.4.0\n\n(cherry picked from commit %s)" % repo.fix, {},
                traefik="43.4.0")
    assert "pins a newer version than main: traefik 43.4.0 (main has 43.3.1)" in one(repo.path)


def test_a_component_that_the_minor_moved_by_a_pick_is_said_to_a_person(repo):
    # Git cannot know that this change is the reason why the minor was given up.
    repo.start().pick("-m", "1", repo.git("rev-parse", "main~4"))
    assert said_of(repo) == ([], [
        "it moves cilium from 1.20.6 to 1.21.0, and v2.9.0 moved it too: this can be why v2.9.0 was given up",
        "%s %s" % (own(repo, "HEAD"), NO_CLASS)])


@pytest.mark.parametrize("files, pins", [
    ({FIX: "repaired\n", "other": "3\n"}, {}),
    ({FIX: "something else\n"}, {}),
    ({FIX: " repaired\n"}, {}),                     # in YAML and in Python that is content
    ({FIX: "repaired\n"}, {"traefik": "43.3.0"}),
    ({}, {})])                                      # the fix is not in it
def test_a_pick_with_other_content_is_said_to_a_person(repo, files, pins):
    repo.start()
    repo.commit("fix: the bug\n\n(cherry picked from commit %s)" % repo.fix, files, **pins)
    red, look = said_of(repo)
    assert red == [] and look[-1].startswith("%s %s. It " % (own(repo, "HEAD"), NO_CLASS))
    assert look[-1].endswith(". It is not the same change as on main, or the lines around it are others")


def test_two_picks_in_one_commit_are_the_same_change(repo):
    repo.git("checkout", "-q", "main")
    second = repo.commit("fix: another", {"other": "2\n"})
    repo.push("main")
    repo.start()
    repo.commit("fix: both\n\n(cherry picked from commit %s)\n(cherry picked from commit %s)" % (
        repo.fix, second), {FIX: "repaired\n", "other": "2\n", "docs/x": "for this release\n"})
    assert said_of(repo) == ([], ["%s %s" % (own(repo, "HEAD"), NO_CLASS)])


def test_a_revert_that_is_not_the_opposite_is_said_to_a_person(after_a_cluster_patch):
    repo = after_a_cluster_patch
    repo.start().commit("Revert the big one\n\nThis reverts commit %s." % repo.big, {HOST + "-more": "x\n"})
    red, look = said_of(repo)
    assert red == [] and look[0] == takes_back(repo, "HEAD", ". It is not the exact opposite of that change")
    assert look[1] == is_in_the_tree(repo, repo.big, HOST)


def test_a_release_that_it_takes_over_is_said_to_a_person(repo):
    branch = facts_of(repo.start().pick(repo.fix).path)
    listed = dict(LISTED, **{"v2.8.3": entry()._replace(why="blocked", next="v2.8.4",
                                                        field="takenOverBy")})
    assert older_stream.look_at("v2.8.4", listed, branch)[-1] == \
        "v2.8.4, to look at: it takes v2.8.3 over, so its branch needs each change of v2.8.3"


# --- the start of the branch -------------------------------------------------------------------------
def test_the_next_patch_starts_at_the_one_before_when_a_second_minor_is_given_up(repo):
    repo.start().pick(repo.fix).release()       # v2.8.4, which is Latest then
    repo.git("checkout", "-q", "main")
    repo.commit("feat(cilium)!: Cilium 1.22", {}, cilium="1.22.0")
    repo.git("tag", "v2.10.0")
    second = repo.commit("fix: another bug", {FIX: "repaired twice\n"})
    repo.push("main", "v2.10.0")
    repo.latest, repo.patch, repo.branch = "v2.8.4", "v2.8.5", "release/v2.8.5"
    both = dict(LISTED, **{"v2.8.5": entry(), "v2.10.0": entry(gone=GONE._replace(version="v2.10.0"))})

    def said():
        return [problem.what for problem in older_stream.problems(
            "v2.8.5", "v2.8.4", both, facts_of(repo.path, latest="v2.8.4"))]
    repo.start().pick(second).release()
    assert said() == []
    repo.start(at="main").release()
    assert any("main has the content of v2.10.0, which was given up" in reason for reason in said())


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


# --- the build of the tag, and the pull request that prepares it --------------------------------------
@pytest.fixture
def main(tmp_path):
    """v2.8.1 is Latest, v2.9.0 is published and given up, and v2.8.2 is the patch."""
    return Main(tmp_path).minor("v2.9.0").tag("v2.9.0").give_up("v2.9.0")


def with_facts(main, tmp_path, prepare, image=None):
    """branch.json, as promote-facts.sh fetches it in the checkout of the release."""
    repo = Repository(tmp_path / "git", "v2.8.1", "v2.8.2", image)
    prepare(repo.start())
    os.makedirs(tmp_path / "facts", exist_ok=True)
    (tmp_path / "facts" / "branch.json").write_text(json.dumps(facts_of(repo.path, latest="v2.8.1")))
    return main


@pytest.mark.parametrize("ask", ["build", "pull"])
def test_a_patch_from_a_branch_passes_the_minor_that_was_given_up(main, tmp_path, ask):
    os.makedirs(tmp_path / "git")
    with_facts(main.node("v2.8.2"), tmp_path, lambda repo: repo.pick(repo.fix).release())
    if ask == "build":
        assert main.tag("v2.8.2", published=False).build("v2.8.2")[0]
        said = run("next-release", "--tag", "v2.8.2", "--facts", tmp_path / "facts", "--repo",
                   tmp_path / "repo").stdout
    else:
        green, said = main.pull()
        assert green
    assert "v2.8.2 may be built" in said
    assert "v2.8.2, to look at: `fix: the bug` (" in said


@pytest.mark.parametrize("ask", ["build", "pull"])
def test_the_content_of_the_given_up_minor_stops_it(main, tmp_path, ask):
    os.makedirs(tmp_path / "git")
    with_facts(main.node("v2.8.2"), tmp_path, lambda repo: repo.start(at="main").release())
    good, said = main.tag("v2.8.2", published=False).build("v2.8.2") if ask == "build" else main.pull()
    assert not good and "main has the content of v2.9.0, which was given up" in said
    way = "start its branch at the tag v2.8.1 again"
    assert ("Nothing is built. On its branch: %s" % way if ask == "build" else ": %s" % way) in said


@pytest.mark.parametrize("ask", ["build", "pull"])
@pytest.mark.parametrize("taken_back", [False, True])
def test_a_change_of_a_minor_in_the_tree_of_a_cluster_patch_stops_it(main, tmp_path, ask, taken_back):
    # v2.8.1 is a cluster patch for the image of v2.8.0
    os.makedirs(tmp_path / "git")
    with_facts(main.node("v2.8.2"), tmp_path, lambda repo: (
        repo.revert(repo.big) if taken_back else repo).pick(repo.fix).release(), image="v2.8.0")
    good, said = main.tag("v2.8.2", published=False).build("v2.8.2") if ask == "build" else main.pull()
    assert good is taken_back
    if not taken_back:
        assert "v2.8.2 would ship 1 change of `class: minor`: v2.8.1 is a cluster patch" in said


@pytest.mark.parametrize("ask", ["build", "pull"])
@pytest.mark.parametrize("change", [{}, {"files": {}, "traefik": "44.0.0"}])
def test_a_picked_change_of_a_minor_stops_it(main, tmp_path, ask, change):
    os.makedirs(tmp_path / "git")
    with_facts(main.node("v2.8.2"), tmp_path,
               lambda repo: picks(repo, a_change_of_the_host(repo, "minor", **change)))
    good, said = main.tag("v2.8.2", published=False).build("v2.8.2") if ask == "build" else main.pull()
    assert not good and "v2.8.2 picks 1 change of `class: minor` from main, which only a minor can bring" in said


def test_what_nobody_could_read_stops_it(main):
    good, said = main.node("v2.8.2").tag("v2.8.2", published=False).build("v2.8.2")
    assert not good and "could not check" in said and "no branch.json" in said


def test_a_cluster_patch_of_the_older_stream_is_not_built(main):
    good, said = main.cluster("v2.8.2").tag("v2.8.2", published=False).build("v2.8.2")
    assert not good and "v2.8.2 is a cluster patch, which only main can build" in said


def test_a_minor_that_is_not_given_up_still_stops_an_older_patch(tmp_path):
    main = Main(tmp_path).node("v2.8.2").tag("v2.8.2", published=False)
    main.minor("v2.9.0").tag("v2.9.0")
    good, said = main.build("v2.8.2")
    assert not good and "v2.9.0 is published already and is higher than v2.8.2" in said


def test_so_does_a_patch_that_was_given_up(tmp_path):
    main = Main(tmp_path).node("v2.8.2").tag("v2.8.2", published=False)
    main.node("v2.8.3").tag("v2.8.3").give_up("v2.8.3")
    good, said = main.build("v2.8.2")
    assert not good and "v2.8.3 is published already and is higher than v2.8.2" in said


def test_the_replacement_closes_the_older_stream(main):
    main.minor("v2.10.0").tag("v2.10.0").node("v2.8.2").tag("v2.8.2", published=False)
    good, said = main.build("v2.8.2")
    assert not good and "v2.10.0 is published already and is higher than v2.8.2" in said


@pytest.mark.parametrize("published", [True, False])
def test_it_opens_again_when_the_replacement_is_given_up_too(main, tmp_path, published):
    os.makedirs(tmp_path / "git")
    with_facts(main.node("v2.8.2"), tmp_path, lambda repo: repo.pick(repo.fix).release())
    main.minor("v2.10.0").tag("v2.10.0", published=published)
    assert not main.pull()[0]
    assert not main.tag("v2.8.2", published=False).build("v2.8.2")[0]
    main.give_up("v2.10.0")
    assert main.build("v2.8.2")[0]
    main.tags.remove("v2.8.2")
    green, said = main.pull()
    assert green and "v2.8.2 may be built" in said


# --- before the first minor ------------------------------------------------------------------------------
EARLY = ("v2.9.0 is a minor, and when it is given up no urgent patch of v2.8 could go out: v2.8.1, the "
         "Latest release, does not have the rules for one (k4all#413)")
CUT = "a patch of v2.8 that is cut from main now is Latest"


def test_no_minor_is_prepared_before_the_stream_can_get_a_patch(tmp_path):
    main = Main(tmp_path).minor("v2.9.0")
    main.older_stream = False
    assert main.pull() == (False, "error: %s: merge this after %s\n" % (EARLY, CUT))
    for tag in ("v2.9.0-rc.1", "v2.9.0"):
        good, said = main.tag(tag, published=False).build(tag)
        assert not good and "%s. Nothing is built. When %s, re-run the failed jobs" % (EARLY, CUT) in said
    main.older_stream = True
    assert main.pull()[0] and main.build("v2.9.0-rc.1") == (True, "") and main.build("v2.9.0") == (True, "")


@pytest.mark.parametrize("tag", ["v2.8.2-rc.1", "v2.8.0-rc.9"])
def test_other_rehearsals_do_not_ask(tmp_path, tag):
    main = Main(tmp_path)
    main.older_stream = False
    assert main.build(tag) == (True, "")


def test_a_patch_does_not_ask(tmp_path):
    main = Main(tmp_path).node("v2.8.2")
    main.older_stream = False
    assert main.pull()[0]


@pytest.mark.parametrize("found", [None, {"latest": "v2.8.0", "olderStream": True}, {"latest": "v2.8.1"}, []])
def test_what_is_not_known_stops_the_minor(tmp_path, found):
    main = Main(tmp_path).minor("v2.9.0")
    facts, repo = main.write()
    (facts / "older-stream.json").unlink()
    if found is not None:
        (facts / "older-stream.json").write_text(json.dumps(found))
    for more in ([], ["--tag", "v2.9.0-rc.1"]):
        proc = run("next-release", "--facts", facts, "--repo", repo, *more)
        assert proc.returncode == 1 and "could not check" in proc.stderr and "Traceback" not in proc.stderr


# --- what the list says and GitHub knows better ---------------------------------------------------------
@pytest.mark.parametrize("prepares", [None, "v2.10.0"])
def test_a_minor_that_was_latest_is_not_given_up_as_one_that_never_was(main, prepares):
    main.records = ["v2.9.0"]
    if prepares:
        main.minor(prepares)
    good, said = main.pull()
    assert not good and "in this pull request put its entry back into `releases`, with `blocked: true`" in said
    if prepares:
        good, said = main.tag(prepares, published=False).build(prepares)
        assert not good and "v2.9.0 was given up with `wasLatest: false`, and it was Latest before" in said


def test_a_minor_that_was_never_latest_can_be_given_up_alone(main):
    assert main.pull() == (True, "releases.yaml prepares no release\n")


def test_the_latest_release_cannot_be_given_up(main):
    main.latest = "v2.9.0"
    good, said = main.pull()
    assert not good and "it is the Latest release: clusters take it now" in said


# --- the classes of what a patch from main ships ------------------------------------------------------
def shipped(tree, commit="HEAD", latest="v2.8.3"):
    """{the number of the fragment: its class}"""
    proc = subprocess.run([sys.executable, os.path.join(UPGRADE, "branch-facts.py"), "--fragments", latest, commit],
                          env=dict(os.environ, BRANCH_FACTS_REPO=str(tree)),
                          capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    found = json.loads(proc.stdout)
    assert found["latest"] == latest
    return {int(re.search(r"(\d+)\.yaml$", each["path"])[1]): re.match(r"class: (\w+)\n", each["text"])[1]
            for each in found["fragments"]}


def without(repo, *numbers):
    """The commit of a release: it deletes the fragments of what it ships."""
    repo.git("rm", "-q", *("bootc/upgrade/changes/%d.yaml" % number for number in numbers))
    return repo.commit("release: a number that failed", {})


def test_a_fragment_that_a_release_deleted_still_says_what_is_in_the_next_one(repo):
    repo.git("checkout", "-q", "main")
    assert shipped(repo.path) == {}
    repo.pull("big", "feat(host)!: big", dict(fragment(460, "minor"), **{HOST: "x\n"}))
    repo.pull("small", "feat(host): small", dict(fragment(461, "node"), other="2\n"))
    assert shipped(repo.path) == {460: "minor", 461: "node"}
    without(repo, 460, 461)
    assert shipped(repo.path) == {460: "minor", 461: "node"}
    # the last class counts, also when that one is deleted too
    repo.commit("chore: the right class of #460", fragment(460, "node"))
    assert shipped(repo.path) == {460: "node", 461: "node"}
    without(repo, 460)
    assert shipped(repo.path) == {460: "node", 461: "node"}


def a_minor_that_failed(repo):
    """The release pull request collects #460, and its release commit deletes the fragment: no
    commit on main's own line ever had it."""
    repo.git("checkout", "-q", "-b", "release/v2.9.0", "main")
    repo.pull("big", "feat(host)!: big", dict(fragment(460, "minor"), **{HOST: "x\n"}), into="release/v2.9.0")
    without(repo, 460)
    repo.git("checkout", "-q", "main")
    repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request #462 from release/v2.9.0", "release/v2.9.0")
    repo.push("main")


@pytest.mark.parametrize("depth", [1, 2])       # of the build of a tag, and of a pull request
def test_a_release_that_collects_others_hides_none(repo, tmp_path, depth):
    a_minor_that_failed(repo)
    assert shipped(repo.path) == {460: "minor"}
    assert shipped(repo.as_the_runner_has_it(tmp_path / "runner", "main", depth)) == {460: "minor"}
    assert shipped(repo.path, "v2.8.3") == {}


def test_after_a_cluster_patch_it_is_all_that_no_image_has(tmp_path):
    repo = Repository(tmp_path, image="v2.8.2")
    assert shipped(repo.path, "main") == {440: "minor", 441: "node"}


def the_image_has(repo, *fragments_of_it):
    """The Latest release, with an image of its own, did not delete these fragments."""
    repo.git("checkout", "-q", "main")
    repo.commit("release: v2.9.0", {name: text for each in fragments_of_it for name, text in each.items()})
    repo.git("tag", "-f", "v2.9.0")
    repo.push("main", "v2.9.0")


def test_what_the_last_image_has_is_not_shipped_again(repo):
    the_image_has(repo, fragment(460, "minor"), fragment(461, "node"))
    assert shipped(repo.path, latest="v2.9.0") == {}
    # the next release deletes them, as CONTRIBUTING.md asks
    without(repo, 460, 461)
    assert shipped(repo.path, latest="v2.9.0") == {}


@pytest.mark.parametrize("deleted", [False, True])
def test_but_a_class_that_somebody_corrects_after_it_counts(repo, deleted):
    the_image_has(repo, fragment(460, "node"), fragment(461, "minor"))
    repo.commit("chore: the right classes", dict(fragment(460, "minor"), **fragment(461, "node")))
    if deleted:
        without(repo, 460, 461)
    assert shipped(repo.path, latest="v2.9.0") == {460: "minor", 461: "node"}


@pytest.mark.parametrize("before", [None, "node"])
def test_a_class_that_a_merge_writes_by_hand_counts(repo, before):
    repo.git("checkout", "-q", "-b", "side", "main")
    repo.commit("feat(host): a part", {HOST + "-part": "x\n"})
    repo.git("checkout", "-q", "main")
    if before:
        repo.commit("feat(host): the other part", fragment(460, before))
    repo.git("merge", "-q", "--no-ff", "--no-commit", "side")
    repo.commit("Merge branch 'side'", fragment(460, "minor"))
    assert shipped(repo.path, latest="v2.9.0") == {460: "minor"}
    without(repo, 460)
    assert shipped(repo.path, latest="v2.9.0") == {460: "minor"}


@pytest.mark.parametrize("by_hand", [False, True])
def test_a_merge_after_the_release_does_not_hide_a_class(repo, by_hand):
    """The merge does not have the fragment, and its second parent does. A number that failed
    had deleted it before, with another class."""
    repo.git("checkout", "-q", "main")
    repo.commit("feat(host)!: a contract", fragment(460, "node"))
    without(repo, 460)
    repo.commit("chore: the right class", fragment(460, "minor"))
    repo.git("checkout", "-q", "-b", "side")
    repo.commit("feat(host): a part", {HOST + "-part": "x\n"})
    repo.git("checkout", "-q", "main")
    if by_hand:
        repo.commit("docs: a page", {"docs/page": "x\n"})
    else:
        without(repo, 460)
    repo.git("merge", "-q", "--no-ff", "--no-commit", "side")
    if by_hand:
        repo.git("rm", "-q", "bootc/upgrade/changes/460.yaml")
    repo.commit("Merge branch 'side'", {})
    assert shipped(repo.path, latest="v2.9.0") == {460: "minor"}


def test_a_fragment_that_a_merge_never_takes_in_counts(repo):
    """The merge has the change, and no commit deletes the fragment."""
    repo.git("checkout", "-q", "-b", "side", "main")
    repo.commit("feat(host)!: a contract", dict(fragment(460, "minor"), **{HOST + "-part": "x\n"}))
    repo.git("checkout", "-q", "main")
    repo.git("merge", "-q", "--no-ff", "--no-commit", "side")
    repo.git("rm", "-q", "-f", "bootc/upgrade/changes/460.yaml")
    repo.commit("Merge branch 'side'", {})
    assert shipped(repo.path, latest="v2.9.0") == {460: "minor"}


@pytest.fixture
def at(monkeypatch):
    """at(MINUTE): the time of the commits that follow."""
    now = int(time.time())
    return lambda minute: monkeypatch.setenv("GIT_COMMITTER_DATE", "%d +0000" % (now + 60 * minute))


@pytest.mark.parametrize("before", [None, "cluster"])
def test_a_merge_that_takes_one_side_says_the_class(repo, at, before):
    """The commit of the other side is the newer one."""
    repo.git("checkout", "-q", "main")
    at(1)
    if before:
        repo.commit("feat(host)!: a contract", fragment(460, before))
    repo.git("checkout", "-q", "-b", "side")
    at(2)
    repo.commit("chore: this class", fragment(460, "minor"))
    repo.git("checkout", "-q", "main")
    at(3)
    repo.commit("chore: that class", fragment(460, "node"))
    at(4)
    repo.git("merge", "-q", "--no-ff", "-X", "theirs", "-m", "Merge branch 'side'", "side")
    assert shipped(repo.path, latest="v2.9.0") == {460: "minor"}
    at(5)
    without(repo, 460)
    assert shipped(repo.path, latest="v2.9.0") == {460: "minor"}


@pytest.mark.parametrize("late", [0, 5])
@pytest.mark.parametrize("before, then", [("minor", "node"), ("node", "minor")])
def test_a_class_that_a_release_puts_back_and_deletes_counts(repo, at, before, then, late):
    """The number before that failed had deleted the fragment. late: how many minutes the clock is
    behind on the computer where somebody works on the release branch."""
    repo.git("checkout", "-q", "main")
    at(1)
    repo.commit("feat(host)!: a contract", fragment(460, before))
    at(2)
    without(repo, 460)
    repo.git("checkout", "-q", "-b", "release")
    at(3 - late)
    repo.commit("chore: the right class", fragment(460, then))
    at(4 - late)
    without(repo, 460)
    repo.git("checkout", "-q", "main")
    at(5)
    repo.git("merge", "-q", "--no-ff", "-m", "Merge branch 'release'", "release")
    assert shipped(repo.path, latest="v2.9.0") == {460: then}


def test_a_revert_on_the_branch_needs_its_fragment_back(tmp_path):
    """The tag of a cluster patch has a change of the host that no image has."""
    repo = Repository(tmp_path, image="v2.8.2")
    repo.start().revert(repo.big)
    assert shipped(repo.path) == {440: "minor", 441: "node"}
    repo.commit("chore: #440 is taken back", fragment(440, "node"))
    assert shipped(repo.path) == {440: "node", 441: "node"}


def test_a_history_with_an_end_says_nothing(repo, tmp_path):
    a_minor_that_failed(repo)
    whole = repo.origin.with_name("whole.git")
    repo.origin.rename(whole)
    subprocess.run(["git", "clone", "-q", "--bare", "--depth=1", "--no-single-branch", "file://%s" % whole,
                    str(repo.origin)], check=True)
    tree = repo.as_the_runner_has_it(tmp_path / "runner", "main")
    proc = subprocess.run([sys.executable, os.path.join(UPGRADE, "branch-facts.py"), "--fragments", "v2.8.3", "HEAD"],
                          env=dict(os.environ, BRANCH_FACTS_REPO=str(tree)), capture_output=True, text=True, check=False)
    assert (proc.returncode, proc.stdout) == (1, "") and "shallow" in proc.stderr


@pytest.mark.parametrize("prepares, fetched", [("v2.8.2", True), ("v2.10.0", False), (None, False)])
def test_git_is_asked_only_for_a_release_that_needs_it(main, tmp_path, prepares, fetched):
    if prepares:
        (main.minor if prepares == "v2.10.0" else main.node)(prepares)
    os.makedirs(tmp_path / "git")
    repo = Repository(tmp_path / "git", "v2.8.1", "v2.8.2")
    repo.start().pick(repo.fix).release()
    out = fetched_next(main, tmp_path, repo, "refs/tags/v2.8.2")
    assert (out / "branch.json").exists() is fetched
    assert json.loads((out / "older-stream.json").read_text()) == {"latest": "v2.8.1", "olderStream": False}
    if fetched:
        assert json.loads((out / "branch.json").read_text()) == facts_of(repo.path, latest="v2.8.1")


def test_a_patch_from_main_after_a_minor_that_failed_is_not_built(tmp_path):
    """The tag of v2.9.0 and its entry are gone. The real promote-facts.sh, git and next-release."""
    main = Main(tmp_path / "main").node("v2.8.2").tag("v2.8.2", published=False)
    os.makedirs(tmp_path / "git")
    repo = Repository(tmp_path / "git", "v2.8.1", "v2.8.2")
    a_minor_that_failed(repo)
    repo.git("push", "-q", "origin", ":refs/tags/v2.9.0")
    out = fetched_next(main, tmp_path, repo, "main")
    proc = run("next-release", "--facts", out, "--repo", main.path / "repo", "--tag", "v2.8.2")
    assert proc.returncode == 1 and "v2.8.2 is no patch: it ships changes of `class: minor` (#460)" in proc.stderr


def fetched_next(main, tmp_path, repo, ref):
    """What promote-facts.sh finds in the mode `next` in a checkout of ``ref``."""
    tree = repo.as_the_runner_has_it(tmp_path / "runner", ref)
    facts, listed = main.write()
    gh = tmp_path / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_text("#!/bin/bash\ncase \"$*\" in\n  'release list '*) cat %s/releases.json ;;\n"
                  "  *older_stream.py*) echo 'gh: Not Found (HTTP 404)' >&2; exit 1 ;;\n"
                  "  *) echo '{\"assets\": []}' ;;\nesac\n" % facts)
    gh.chmod(0o755)
    out = tmp_path / "fetched"
    proc = subprocess.run(
        ["bash", os.path.join(UPGRADE, "promote-facts.sh"), str(out), "next"], cwd=tree,
        env=dict(os.environ, PATH="%s:%s" % (gh.parent, os.environ["PATH"]), K4ALL_REPO=str(listed),
                 BRANCH_FACTS_REPO=str(tree)), capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    return out
