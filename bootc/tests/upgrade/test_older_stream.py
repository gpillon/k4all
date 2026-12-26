"""A patch of the stream before a minor that was given up (k4all#413, ADR-0019): with
real git, what branch-facts.py finds, and what release_planner/older_stream.py says of
it; and what the build and the pull request say. The promotion is in
test_release_planner_promote.py."""

import json
import os
import subprocess
import sys

import pytest

from older_stream_repo import FIX, HOST, Repository, fragment
from planner import UPGRADE, run
from release_planner import candidates, given_up, older_stream
from release_planner.facts import FactError
from test_release_planner_candidates import Main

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
    # v2.9.0 did not have it, so it is not why that was given up
    assert older_stream.compare_by_hand("v2.8.4", LISTED, branch) == []
    assert older_stream.brings("v2.8.4", "v2.8.3", branch).endswith(". It moves traefik from 43.3.1 to 43.3.2")
    # somebody deleted the tag, and nobody knows
    assert "and v2.9.0 moved it too" in older_stream.compare_by_hand(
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


def test_the_branch_can_take_it_back_and_the_other_ones_are_named(after_a_cluster_patch):
    repo = after_a_cluster_patch
    repo.start().revert(repo.big).pick(repo.fix).release()
    branch = facts_of(repo.path)
    assert older_stream.problems("v2.8.4", "v2.8.3", LISTED, branch) == []
    (said,) = older_stream.compare_by_hand("v2.8.4", LISTED, branch)
    assert said == ("v2.8.4 is the first image of its stream with 1 change of the host, which v2.8.3, a cluster "
                    "patch, has in its tree, and which went out in v2.9.0: `Merge pull request #1 from small` "
                    "(%s). Check by hand that none of this is why v2.9.0 was given up" % repo.small[:12])
    repo.start().revert(repo.small).revert(repo.big).pick(repo.fix).release()
    branch = facts_of(repo.path)
    assert older_stream.problems("v2.8.4", "v2.8.3", LISTED, branch) == []
    assert older_stream.compare_by_hand("v2.8.4", LISTED, branch) == []


@pytest.mark.parametrize("again", ["pick the merge", "pick its commit", "revert the revert"])
def test_a_change_that_comes_back_on_the_branch_is_there(after_a_cluster_patch, again):
    repo = after_a_cluster_patch
    repo.start().revert(repo.big)
    if again == "pick the merge":
        repo.pick("-m", "1", repo.big)
    elif again == "pick its commit":
        repo.pick(repo.big + "^2")
    else:
        repo.git("revert", "--no-edit", "HEAD")
    assert len(reasons(repo.path)) == 1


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
    # the build of v2.9.0 took them out of main: the tree of v2.8.3 has them
    repo.git("checkout", "-q", "main")
    repo.git("rm", "-q", "-r", "bootc/upgrade/changes")
    repo.commit("release: x", {})
    repo.push("main")
    (reason,) = reasons(repo.path, "refs/tags/v2.8.4")
    assert "1 change of `class: minor`" in reason and repo.big[:12] in reason


def test_or_the_one_that_the_cluster_patch_says_when_main_has_none(after_a_cluster_patch):
    repo = after_a_cluster_patch
    # main corrected the class of #440 before it tagged v2.8.3
    repo.start().commit("chore: correct the class of #440", fragment(440, "node"))
    repo.git("tag", "-f", "v2.8.3")
    repo.git("checkout", "-q", "main")
    repo.git("rm", "-q", "-r", "bootc/upgrade/changes")
    repo.commit("release: x", {})
    repo.push("main", "v2.8.3")
    repo.start().pick(repo.fix).release()
    assert reasons(repo.path) == []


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
    assert "with 2 changes of the host" in older_stream.compare_by_hand("v2.8.4", LISTED, branch)[0]


def said_of(repo):
    """([why it may not go out], [what a person looks at]) of the branch."""
    branch = facts_of(repo.path)
    return ([problem.what for problem in older_stream.problems("v2.8.4", "v2.8.3", LISTED, branch)],
            older_stream.compare_by_hand("v2.8.4", LISTED, branch))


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
    assert red == [] and len(look) == 1
    # only #441, and not the revert, which is nothing new for a node
    assert "with 1 change of the host" in look[0] and repo.small[:12] in look[0]


def test_a_revert_on_main_that_is_not_the_opposite_is_said_to_a_person(tmp_path):
    repo = Repository(tmp_path, image="v2.8.2", then=lambda repo: repo.pull_a_revert(
        repo.big, text="one\nTWO\nthree\nfour\nfive\nsix\nseven\neight\nNINE\n"))
    red, look = said_of(repo.start().pick(repo.fix).release())
    assert red == [] and "with 2 changes of the host" in look[0] and "from revert-" in look[0]


def test_a_revert_on_main_of_what_nodes_have_is_a_change(tmp_path):
    def then(repo):
        repo.git("checkout", "-q", "main")
        repo.revert(repo.shipped)
    repo = Repository(tmp_path, image="v2.8.2", then=then)
    red, look = said_of(repo.start().revert(repo.big).pick(repo.fix).release())
    assert red == [] and "with 2 changes of the host" in look[0] and "Revert \"feat: a tool\"" in look[0]


def test_a_revert_on_main_that_also_takes_back_what_nodes_have_is_a_change(tmp_path):
    def then(repo):
        repo.git("checkout", "-q", "-b", "both")
        repo.revert(repo.big).revert(repo.shipped)
        repo.git("checkout", "-q", "main")
        repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request #1 from both", "both")
    red, look = said_of(Repository(tmp_path, image="v2.8.2", then=then).start())
    assert red == [] and "with 2 changes of the host" in look[0] and "from both" in look[0]


def bring_it_back(repo):
    repo.gone = repo.pull_a_revert(repo.big)
    repo.again = repo.pull_a_revert(repo.gone)


def test_what_main_brought_back_does_not_go_out(tmp_path):
    repo = Repository(tmp_path, image="v2.8.2", then=bring_it_back)
    red, _ = said_of(repo.start().pick(repo.fix).release())
    assert len(red) == 1 and "would ship 1 change of `class: minor`" in red[0]
    # the branch takes back the change, or the one that brought it back
    for commit in (repo.big, repo.again):
        red, look = said_of(repo.start().revert(commit).pick(repo.fix).release())
        assert red == [] and "with 1 change of the host" in look[0] and repo.small[:12] in look[0]


def test_nor_what_the_branch_brings_back(tmp_path):
    repo = Repository(tmp_path, image="v2.8.2", then=lambda repo: setattr(
        repo, "gone", repo.pull_a_revert(repo.big)))
    red, _ = said_of(repo.start().revert(repo.gone).pick(repo.fix).release())
    assert len(red) == 1 and "would ship 1 change of `class: minor`" in red[0] and repo.big[:12] in red[0]


def test_a_part_of_a_change_that_main_took_back_leaves_the_rest(tmp_path):
    def then(repo):
        repo.git("checkout", "-q", "-b", "two")
        repo.commit("feat(host)!: one half", dict(fragment(442, "minor"), **{HOST + "-a": "a\n"}))
        half = repo.commit("feat(host)!: the other half", {HOST + "-b": "b\n"})
        repo.git("checkout", "-q", "main")
        repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request #1 from two", "two")
        repo.two = repo.head()
        repo.pull_a_revert(half)
        repo.pull_a_revert(repo.big)
    repo = Repository(tmp_path, image="v2.8.2", then=then)
    red, _ = said_of(repo.start().pick(repo.fix).release())
    assert len(red) == 1 and "1 change of `class: minor`" in red[0] and repo.two[:12] in red[0]


def test_a_checkout_with_one_commit_is_enough_for_that_too(after_a_cluster_patch, tmp_path):
    repo = after_a_cluster_patch
    repo.start().revert(repo.big).pick(repo.fix).release()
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
    repo.start().pick(*(("-m", "1", pulled) if merge else (repo.host,))).pick(repo.fix).release()
    assert said_of(repo) == ([], [])


@pytest.mark.parametrize("merge", [True, False])
def test_the_class_of_a_pick_is_the_one_that_main_says_now(repo, merge):
    pulled = a_change_of_the_host(repo, "minor", apart=not merge)
    repo.commit("chore: correct the class of #450", fragment(450, "node"))
    repo.push("main")
    repo.start().pick(*(("-m", "1", pulled) if merge else (repo.host,))).release()
    assert said_of(repo) == ([], [])


def test_a_part_of_a_change_of_a_minor_is_said_to_a_person(repo):
    # the fragment is another commit of that pull request, and this part can be harmless
    a_change_of_the_host(repo, "minor", apart=True)
    repo.commit("fix: something else, later", {"other": "2\n"})
    repo.push("main")
    repo.start().pick(repo.host).pick(repo.fix).release()
    red, look = said_of(repo)
    assert red == [] and look == [
        "v2.8.4: its commit `feat(host): a new tool` (%s) is a part of a pull request of `class: minor`: check by "
        "hand that this part does not need a minor" % repo.git("rev-parse", "HEAD~2")[:12]]


@pytest.mark.parametrize("merge", [True, False])
def test_a_component_of_a_minor_cannot_be_picked_either(repo, merge):
    # a new major version: only the release manifest changes
    pulled = a_change_of_the_host(repo, "minor", files={}, traefik="44.0.0")
    assert "picks 1 change of `class: minor` from main" in one(picks(repo, pulled, merge).path)


def test_a_component_of_a_cluster_patch_can(repo):
    pulled = a_change_of_the_host(repo, "cluster", files={}, traefik="43.3.2")
    assert said_of(picks(repo, pulled)) == ([], [])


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
        assert red == [] and "is a part of a pull request of `class: minor`" in look[0]


def test_a_number_that_a_commit_only_names_does_not_count(repo):
    # "(#450)" at the end of a commit inside a pull request is often an issue
    repo.git("checkout", "-q", "main")
    repo.commit("chore: x", fragment(450, "minor"))
    merge = repo.pull("other", "fix(host): what somebody saw (#450)", {HOST: "new\n"})
    repo.push("main")
    repo.start().pick(merge + "^2").release()
    assert said_of(repo) == ([], [])


def test_nor_does_the_one_of_a_merge_at_the_end_of_another_title_on_main(repo):
    a_change_of_the_host(repo, "minor")
    fix = repo.commit("fix(host): what #450 forgot (#450)", {FIX: "repaired twice\n"})
    repo.push("main")
    repo.start().pick(repo.fix).pick(fix).release()
    assert said_of(repo) == ([], [])


def test_a_later_fragment_counts_in_the_tree_of_a_cluster_patch_too(tmp_path):
    def then(repo):
        repo.git("checkout", "-q", "main")
        a_change_of_the_host(repo, None, files={HOST + "-new": "x\n"})
    repo = Repository(tmp_path, image="v2.8.2", then=then)
    red, look = said_of(repo.start().revert(repo.big).pick(repo.fix).release())
    assert red == [] and "with 2 changes of the host" in look[0]
    repo.git("checkout", "-q", "main")
    repo.commit("chore(release): the fragment that #450 had not", fragment(450, "minor"))
    repo.push("main")
    red, _ = said_of(repo.start().revert(repo.big).pick(repo.fix).release())
    assert len(red) == 1 and "would ship 1 change of `class: minor`" in red[0]


@pytest.mark.parametrize("merge", [True, False])
def test_a_pick_whose_class_nobody_can_read_is_said_to_a_person(repo, merge):
    pulled = a_change_of_the_host(repo, "big", apart=not merge)
    red, look = said_of(picks(repo, pulled, merge))
    title = "Merge pull request #450 from host" if merge else "feat(host): a new tool"
    assert red == [] and look == [
        "v2.8.4: its commit `%s` (%s) has a change fragment on main that has no readable class: check by hand that "
        "it does not need a minor" % (title, repo.git("rev-parse", "HEAD~1")[:12])]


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


def after_the_tag(repo, *commits, **more):
    """main takes ``commits`` back when v2.8.3 has its tag already. The merge of that."""
    repo.git("checkout", "-q", "main")
    merge = repo.pull_a_revert(*commits, **more)
    repo.push("main")
    return merge


def pick_a_pull(repo, commit, merge):
    return repo.pick(*(("-m", "1", commit) if merge else (commit + "^2",)))


@pytest.mark.parametrize("merge", [True, False])
def test_the_branch_can_pick_the_revert_of_main(after_a_cluster_patch, merge):
    # the title of the merge does not say what it reverts, the commit in it does
    repo = after_a_cluster_patch
    revert = after_the_tag(repo, repo.big)
    pick_a_pull(repo.start(), revert, merge).pick(repo.fix).release()
    red, look = said_of(repo)
    assert red == [] and len(look) == 1
    assert "with 1 change of the host" in look[0] and repo.small[:12] in look[0]


@pytest.mark.parametrize("first", [True, False])
@pytest.mark.parametrize("second", [True, False])
def test_but_not_with_the_one_that_brings_the_change_back(after_a_cluster_patch, first, second):
    # the fragment of #440 stayed, as CONTRIBUTING.md says, so no diff of the two has it
    repo = after_a_cluster_patch
    gone = after_the_tag(repo, repo.big, keep_fragments=True)
    again = after_the_tag(repo, gone)
    assert said_of(pick_a_pull(repo.start(), gone, first).pick(repo.fix).release())[0] == []
    red, _ = said_of(pick_a_pull(pick_a_pull(repo.start(), gone, first), again, second).release())
    assert len(red) == 1 and "would ship 1 change of `class: minor`" in red[0] and repo.big[:12] in red[0]


HALF = "One\ntwo\nthree\nfour\nfive\nsix\nseven\neight\nNINE\n"
LEFT = "picks a revert of main that is not the exact opposite of the change that it takes back: check by hand " \
    "what is left of that change"


@pytest.mark.parametrize("merge", [True, False])
def test_a_revert_of_main_that_leaves_a_half_is_said_to_a_person(after_a_cluster_patch, merge):
    repo = after_a_cluster_patch
    half = after_the_tag(repo, repo.big, text=HALF)
    red, look = said_of(pick_a_pull(repo.start(), half, merge).pick(repo.fix).release())
    assert red == [] and len(look) == 2 and repo.small[:12] in look[0]
    assert LEFT in look[1] and repo.git("rev-parse", "HEAD~2")[:12] in look[1]


def test_so_is_one_that_brings_the_half_back_in_another_commit(after_a_cluster_patch):
    repo = after_a_cluster_patch
    half = after_the_tag(repo, repo.big, then={"feat(host): the half that works": {HOST: HALF}})
    red, look = said_of(pick_a_pull(repo.start(), half, True).pick(repo.fix).release())
    assert red == [] and len(look) == 2 and LEFT in look[1]


def test_an_exact_revert_with_other_work_after_it_on_main_says_nothing_more(after_a_cluster_patch):
    repo = after_a_cluster_patch
    repo.git("checkout", "-q", "main")
    repo.pull("later", "feat(host): a line at the end", {HOST: (repo.path / HOST).read_text() + "ten\n"})
    exact = after_the_tag(repo, repo.big)
    red, look = said_of(pick_a_pull(repo.start(), exact, True).release())
    assert red == [] and len(look) == 1 and repo.small[:12] in look[0]


@pytest.mark.parametrize("one_by_one", [True, False])
def test_the_revert_of_two_changes_and_what_brings_them_back(after_a_cluster_patch, one_by_one):
    repo = after_a_cluster_patch
    gone = after_the_tag(repo, repo.big, repo.small, keep_fragments=True)
    again = after_the_tag(repo, gone, keep_fragments=True)

    def picks():
        repo.start()
        return repo.pick(gone + "^2^").pick(gone + "^2") if one_by_one else pick_a_pull(repo, gone, True)
    red, look = said_of(picks().pick(repo.fix).release())
    # two changes of one file are not the same as one, so a person looks at the merge
    assert red == [] and [LEFT in each for each in look] == ([] if one_by_one else [True])
    red, look = said_of(pick_a_pull(picks(), again, True).release())
    assert len(red) == 1 and "would ship 1 change of `class: minor`" in red[0] and repo.big[:12] in red[0]
    assert "with 1 change of the host" in look[0] and repo.small[:12] in look[0]


@pytest.mark.parametrize("merge", [True, False])
def test_the_branch_took_it_back_itself_and_picks_what_brings_it_back(after_a_cluster_patch, merge):
    repo = after_a_cluster_patch
    again = after_the_tag(repo, after_the_tag(repo, repo.big, keep_fragments=True), keep_fragments=True)
    red, _ = said_of(pick_a_pull(repo.start().revert(repo.big), again, merge).pick(repo.fix).release())
    assert len(red) == 1 and "would ship 1 change of `class: minor`" in red[0] and repo.big[:12] in red[0]


@pytest.mark.parametrize("text", [None, HALF])
def test_only_the_last_one_of_three_reverts_can_be_picked(after_a_cluster_patch, text):
    # main took it back, brought it back and took it back: what is left is what the first one left
    repo = after_a_cluster_patch
    first = after_the_tag(repo, repo.big, text=text, keep_fragments=True)
    third = after_the_tag(repo, after_the_tag(repo, first, keep_fragments=True), keep_fragments=True)
    red, look = said_of(pick_a_pull(repo.start(), third, True).pick(repo.fix).release())
    assert red == [] and [LEFT in each for each in look] == ([False, True] if text else [False])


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
    assert said_of(repo)[0] == []


def test_a_fix_can_be_a_revert(repo):
    repo.git("checkout", "-q", "main")
    repo.revert(repo.shipped)
    fix = repo.head()
    repo.push("main")
    repo.start().pick(fix).release()
    # its message names what it reverts, and the commit of main that it comes from
    message = repo.git("log", "-1", "--format=%B", "HEAD~1")
    assert "This reverts commit" in message and "(cherry picked from commit" in message
    assert said_of(repo) == ([], [])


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
    assert "v2.9.0 moved it too" in older_stream.compare_by_hand("v2.8.4", LISTED, branch)[0]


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
    branch = facts_of(repo.path)
    assert older_stream.problems("v2.8.4", "v2.8.3", LISTED, branch) == []
    (said,) = older_stream.compare_by_hand("v2.8.4", LISTED, branch)
    assert said == ("v2.8.4 moves cilium from 1.20.6 to 1.21.0, and v2.9.0 moved it too: check by hand that "
                    "this is not why v2.9.0 was given up")


def test_a_pick_that_changes_more_than_its_source_is_said_to_a_person(repo):
    repo.start()
    repo.commit("fix: the bug\n\n(cherry picked from commit %s)" % repo.fix,
                {FIX: "repaired\n", "other": "3\n", "docs/x": "x"})
    branch = facts_of(repo.path)
    assert older_stream.problems("v2.8.4", "v2.8.3", LISTED, branch) == []
    (said,) = older_stream.compare_by_hand("v2.8.4", LISTED, branch)
    assert "`fix: the bug`" in said and "is not the same change as its source on main" in said
    assert "and it changes other files too (`other`): check by hand that this is only the fix" in said


@pytest.mark.parametrize("files, pins", [
    ({FIX: "something else\n"}, {}),
    ({FIX: " repaired\n"}, {}),                     # in YAML and in Python that is content
    ({FIX: "repaired\n"}, {"traefik": "43.3.0"}),
    ({}, {})])                                      # the fix is not in it
def test_a_pick_with_other_content_is_said_to_a_person(repo, files, pins):
    repo.start()
    repo.commit("fix: the bug\n\n(cherry picked from commit %s)" % repo.fix, files, **pins)
    branch = facts_of(repo.path)
    assert older_stream.problems("v2.8.4", "v2.8.3", LISTED, branch) == []
    assert any("`fix: the bug`" in said and "is not the same change as its source on main" in said
               for said in older_stream.compare_by_hand("v2.8.4", LISTED, branch))


def test_two_picks_in_one_commit_are_the_same_change(repo):
    repo.git("checkout", "-q", "main")
    second = repo.commit("fix: another", {"other": "2\n"})
    repo.push("main")
    repo.start()
    repo.commit("fix: both\n\n(cherry picked from commit %s)\n(cherry picked from commit %s)" % (
        repo.fix, second), {FIX: "repaired\n", "other": "2\n", "docs/x": "for this release\n"})
    assert older_stream.compare_by_hand("v2.8.4", LISTED, facts_of(repo.path)) == []


def test_a_revert_that_is_not_the_opposite_is_said_to_a_person(after_a_cluster_patch):
    repo = after_a_cluster_patch
    repo.start().revert(repo.small)
    repo.commit("Revert the big one\n\nThis reverts commit %s." % repo.big, {"other": "x\n"})
    branch = facts_of(repo.path)
    assert older_stream.problems("v2.8.4", "v2.8.3", LISTED, branch) == []
    (said,) = older_stream.compare_by_hand("v2.8.4", LISTED, branch)
    assert "`Revert the big one`" in said and "is not the exact opposite of the change that it takes back, and " \
        "it changes other files too (`other`): check by hand that this is only that change" in said


def test_a_release_that_it_takes_over_is_said_to_a_person(repo):
    branch = facts_of(repo.start().pick(repo.fix).path)
    listed = dict(LISTED, **{"v2.8.3": entry()._replace(why="blocked", next="v2.8.4",
                                                        field="takenOverBy")})
    assert older_stream.compare_by_hand("v2.8.4", listed, branch) == [
        "v2.8.4 takes v2.8.3 over: check by hand that its branch has each change of v2.8.3"]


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
        assert main.tag("v2.8.2", published=False).build("v2.8.2") == (True, "")
        said = run("next-release", "--tag", "v2.8.2", "--facts", tmp_path / "facts", "--repo",
                   tmp_path / "repo").stdout
    else:
        green, said = main.pull()
        assert green
    assert "v2.8.2 may be built" in said
    assert "comes from a branch that starts at v2.8.1, with 1 change of main: `fix: the bug`" in said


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
    assert main.build("v2.8.2") == (True, "")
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


# --- when the facts are fetched -------------------------------------------------------------------------
@pytest.mark.parametrize("prepares, fetched", [("v2.8.2", True), ("v2.10.0", False), (None, False)])
def test_git_is_asked_only_for_a_release_that_needs_it(main, tmp_path, prepares, fetched):
    if prepares:
        (main.minor if prepares == "v2.10.0" else main.node)(prepares)
    os.makedirs(tmp_path / "git")
    repo = Repository(tmp_path / "git", "v2.8.1", "v2.8.2")
    repo.start().pick(repo.fix).release()
    tree = repo.as_the_runner_has_it(tmp_path / "runner", "refs/tags/v2.8.2")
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
    assert (out / "branch.json").exists() is fetched
    assert json.loads((out / "older-stream.json").read_text()) == {"latest": "v2.8.1", "olderStream": False}
    if fetched:
        assert json.loads((out / "branch.json").read_text()) == facts_of(repo.path, latest="v2.8.1")
