# SPDX-License-Identifier: GPL-3.0-or-later
"""The branches of the release bot's pull requests: bot/cluster-track, bot/release,
bot/update/COMPONENT and bot/answers.

A pull request that somebody closed leaves its branch. When a person has pushed a commit to it,
the bot never writes there again (k4all#396): the next one comes from NAME.2, and so on. A dot,
because no name of the bot has one, and git allows no branch NAME/2 beside a branch NAME.
"""

import itertools
import re

from release_planner import classifier
from release_planner.cluster_track import cell
from release_planner.facts import FactError

# GitHub links a commit to an account by this address; the number is the id
# of the App's user (api.github.com/users/k4all-release-bot[bot]).
EMAIL = "369203270+%s@users.noreply.github.com" % classifier.RELEASE_BOT
# The committer of the commits that GitHub makes itself, which it signs.
WEB_FLOW = "noreply@github.com"


def base(branch):
    """The first name of a kind of branch, for any of its names."""
    return branch.partition(".")[0]


def is_one_of(name, branch):
    """Whether ``branch`` is a name of the kind whose first one is ``name``."""
    return re.fullmatch(re.escape(name) + r"(\.[0-9]+)?", branch) is not None


def named(name, branch):
    """``branch``, when it is a name of that kind, else ``name``: for a text that must have
    nothing in it that somebody wrote."""
    return branch if is_one_of(name, branch) else name


def read(github):
    """(pulls, branches) of the Facts that bot_branches of bootc/upgrade/bot-lib.sh wrote, as
    free() has them. FactError."""
    found = tuple(github.json(name) for name in ("all-pulls.json", "branches.json"))
    if not all(isinstance(each, list) for each in found):
        raise FactError("there is no list of the bot's branches")
    return found


def is_the_bots(pull):
    return pull["author"] == classifier.RELEASE_BOT


def is_somebodys(commit):
    """Whether a push over ``commit`` would drop a person's work. GitHub signs each commit that
    the bot makes. A merge is never the bot's: one that GitHub made and signed can have the lines
    with which a person solved a conflict on its page, and nobody can tell it from one of the
    button "Update branch"."""
    return (commit["parents"] != 1 or commit["email"] != EMAIL
            or commit["committer"] != WEB_FLOW or commit["verified"] is not True)


def _names(commits):
    return [commit["sha"][:7] + (' from the button "Update branch" or another merge'
                                 if commit["parents"] > 1 else "")
            for commit in commits if is_somebodys(commit)]


def _has_its_head(branch):
    return branch["head"] in [commit["sha"] for commit in branch["commits"]]


def theirs(branch):
    """The commits of a person that a push over ``branch`` would drop, as short names. branch:
    {branch, head, commits}, and number when it is a pull request. FactError when its commits
    do not end with the one that the push replaces: nobody knows whose that is."""
    if branch["commits"] is None:
        raise FactError("the branch `%s` has no commit in common with main, so the release bot did "
                        "not make it: delete it, or give it another name" % branch["branch"])
    # of a branch without a pull request main can have them all
    if not _has_its_head(branch) and (branch["commits"] or "number" in branch):
        raise FactError("GitHub does not list the last commit of `%s`, so nobody knows whose work "
                        "is there, and the release bot writes nothing: start the workflow again. "
                        "When it stays like that, the branch has too many commits: merge its pull "
                        "request, or close it and delete the branch" % branch["branch"])
    return _names(branch["commits"])


def own(pulls):
    """The bot's own one of ``pulls``, the open ones of one kind, or None. There are two only when
    a person opened a closed one again: then the one with that person's commits. FactError."""
    return max(filter(is_the_bots, pulls), key=lambda pull: len(theirs(pull)), default=None)


def free(name, pulls, branches):
    """(the branch for a new pull request, the commit that it has now or "", what to say of the
    ones that were left out). name: its first name. pulls: the open pull requests from such
    branches, of anybody. branches: [{branch, head, commits}] without one; commits are those
    that main does not have, or None when it has none in common with main. FactError."""
    taken = {pull["branch"] for pull in pulls}
    there = {each["branch"]: each for each in branches}
    left = []
    for branch in itertools.chain([name], ("%s.%d" % (name, n) for n in itertools.count(2))):
        if branch in taken:
            continue
        if branch not in there:
            return branch, "", left
        persons = theirs(there[branch])
        if not persons:
            return branch, there[branch]["head"], left
        left.append("the branch `%s` has work of a person (%s) and no open pull request: the bot "
                    "leaves it as it is. Delete it when nobody needs it" % (branch, ", ".join(persons)))


def strangers(pulls):
    """Red reasons: the pull requests from the bot's branches that are not the bot's. Anybody
    may open one from a branch that was left, also from one with the work of a person. Without
    their commits, as pulls_from of bot-lib.sh has them, nobody is told to delete the branch."""
    red = []
    for pull in pulls:
        if is_the_bots(pull):
            continue
        number, branch, who = pull["number"], pull["branch"], cell(pull["author"])
        commits = pull.get("commits")
        persons = _names(commits or [])
        if commits and _has_its_head(pull) and not persons:
            red.append("close #%d and delete its branch `%s`: that is a branch of the release bot, "
                       "and %s opened the pull request" % (number, branch, who))
        else:
            red.append("close #%d: `%s` is a branch of the release bot, and %s opened the pull "
                       "request%s" % (number, branch, who, ". Keep the branch as long as somebody "
                                      "needs it: it has work of a person (%s)" % ", ".join(persons)
                                      if persons else ""))
    return red
