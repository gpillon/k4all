# SPDX-License-Identifier: GPL-3.0-or-later
"""The branch of a new pull request of the release bot, for the kinds that can have more than
one (k4all#396): bot/update/COMPONENT and bot/answers. Used by `ready-updates` and `answers`.

A pull request that somebody closed leaves its branch. When a person has pushed a commit to it,
the bot never writes there again: the next one comes from NAME.2, and so on. A dot, because no
name of the bot has one, and git allows no branch NAME/2 beside a branch NAME.
"""

import itertools

from release_planner import classifier
from release_planner.cluster_track import cell
from release_planner.commands.bot_pull_request import is_somebodys


def base(branch):
    """The first name of a kind of branch, for any of its names."""
    return branch.partition(".")[0]


def is_the_bots(pull):
    return pull["author"] == classifier.RELEASE_BOT


def theirs(commits):
    """The commits of a person, as short names."""
    return [commit["sha"][:7] for commit in commits if is_somebodys(commit)]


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
