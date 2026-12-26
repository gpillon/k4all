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
    """Whether a push over ``commit`` would drop a person's work."""
    by_github = commit["committer"] == WEB_FLOW and commit["verified"]
    if commit["parents"] > 1:
        return not by_github
    return commit["email"] != EMAIL or not (by_github or commit["committer"] == EMAIL)


def theirs(commits):
    """The commits of a person, as short names."""
    return [commit["sha"][:7] for commit in commits if is_somebodys(commit)]


def own(pulls):
    """The bot's own one of ``pulls``, the open ones of one kind, or None. There are two only when
    a person opened a closed one again: then the one with that person's commits."""
    return max(filter(is_the_bots, pulls), key=lambda pull: len(theirs(pull["commits"])),
               default=None)


def free(name, pulls, branches):
    """(the branch for a new pull request, the commit that it has now or "", what to say of the
    ones that were left out). name: its first name. pulls: the open pull requests from such
    branches, of anybody. branches: [{branch, head, commits}] without one; commits are those
    that main does not have."""
    taken = {pull["branch"] for pull in pulls}
    there = {each["branch"]: each for each in branches}
    left = []
    for branch in itertools.chain([name], ("%s.%d" % (name, n) for n in itertools.count(2))):
        if branch in taken:
            continue
        if branch not in there:
            return branch, "", left
        persons = theirs(there[branch]["commits"])
        if not persons:
            return branch, there[branch]["head"], left
        left.append("the branch `%s` has work of a person (%s) and no open pull request: the bot "
                    "leaves it as it is. Delete it when nobody needs it" % (branch, ", ".join(persons)))


def strangers(pulls):
    """Red reasons: the pull requests from the bot's branches that are not the bot's. Anybody
    may open one from a branch that was left."""
    return ["close #%d and delete its branch `%s`: that is a branch of the release bot, and %s "
            "opened the pull request" % (pull["number"], pull["branch"], cell(pull["author"]))
            for pull in pulls if not is_the_bots(pull)]
