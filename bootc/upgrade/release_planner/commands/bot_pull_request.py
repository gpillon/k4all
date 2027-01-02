# SPDX-License-Identifier: GPL-3.0-or-later
"""What to do with the one pull request of the cluster track.

Reads the bump.json of `cluster-bump decide` and, in the directory of --github,
what bot_branches of bootc/upgrade/bot-lib.sh fetched about the branches
bot/cluster-track, bot/cluster-track.2 and so on: all-pulls.json, the open pull
requests from them, [{number, branch, author, head, autoMerge, draft, labels,
reviews: [{author, association, state}], commits: [{sha, email, committer,
parents, verified}]}], and branches.json, [{branch, head, commits}] of those
without one. In a commit, email is the author's address, committer the
committer's, parents a number, and verified GitHub's word on the signature.
autoMerge says whether GitHub's auto-merge is on.
Prints one JSON object, which
bootc/upgrade/bot-pull-request.sh applies:

  action    create | update | close | none | leave
  number    the pull request to update or close, or null
  head      the commit its branch must still be at, or "" when there must be no
            such branch
  branch    its branch
  stopAutoMerge  whether to turn auto-merge off before the update: the bot
            never turns it on, and the yes of the person who did was for the
            old lines
  fragment  the text of its change fragment
  comment   what to say on the pull request when it closes, else empty

An open pull request is updated, never joined by a second one. It is closed
when nothing moves any more, unless the bump is red: then an update may be
missing because it could not be checked. One that a person stopped (bot_owned.
stops) is updated and never closed: the next one would not be stopped any more.
One with the work of somebody else
is left as it is, and that is red (exit 1): the update would drop it. A commit
is the bot's when the bot is its author and GitHub its committer, with its
signature: `git commit --amend` keeps the author. A merge is always somebody's,
also the one of the button "Update branch": GitHub signs the one with which a
person solved a conflict on its page in the same way.

The same goes for the branch of one that is closed: with the work of somebody
else it stays as it is, a line says so, and the new pull request comes from the
next free name (release_planner/bot_branches.py). A pull request that somebody
else opened from such a branch is red, and changes nothing else.

With --take-now NAMES, the components that a person asked for, it is about another pull
request, from the branches bot/take-now, bot/take-now.2 and so on
(release_planner/take_now.py). That one is never closed here: a person asked for it.

With --dry-run it prints no decision, but says in words what the release bot would do.
"""

import json
import os

from release_planner import REPO, bot_branches, error, take_now, verdict
from release_planner.bot_owned import BRANCH, FRAGMENT, stops
from release_planner.facts import FactError, Facts
from release_planner.policy import POLICY, PolicyError, load_auto_merge, load_policy

HELP = "decide what to do with the pull request of the cluster track"
TITLE = "Pull request of the cluster track"
CLOSED = ("Nothing is left to move: main has these pins, or their updates are no longer in "
          "line.")
WOULD = {"create": "opens a pull request with this bump", "update": "updates #%s with this bump",
         "close": "closes #%s, because nothing is left to move", "leave": "leaves #%s as it is",
         "none": "changes no pull request"}


def add_arguments(parser):
    parser.add_argument("--bump", required=True, metavar="FILE")
    parser.add_argument("--github", required=True, metavar="DIR",
                        help="what GitHub has of the bot's branches")
    parser.add_argument("--take-now", default="", metavar="NAMES",
                        help="the components that a person asked for")
    parser.add_argument("--verdict", metavar="FILE",
                        help="also write the verdict there, for the issue command")
    parser.add_argument("--dry-run", action="store_true",
                        help="only say what the release bot would do")
    parser.add_argument("--repo", default=REPO, metavar="DIR",
                        help="the repository with the switch of the merge (default: this one)")


def decide(bump, pulls, branches, asked=()):
    """(the decision, red reasons, lines). pulls, branches: of bot_branches.read(). asked: the
    components of `take_now`."""
    decision = {"action": "none", "number": None, "head": None, "branch": None,
                "stopAutoMerge": False, "fragment": FRAGMENT, "comment": ""}
    red, lines, pull = bot_branches.strangers(pulls), [], bot_branches.own(pulls)
    if pull is None:
        if bump["title"]:
            branch, head, lines = bot_branches.free(take_now.BRANCH if asked else BRANCH, pulls,
                                                    branches)
            decision.update(action="create", branch=branch, head=head)
        return decision, red, lines
    decision.update(number=pull["number"], head=pull["head"], branch=pull["branch"])
    others = bot_branches.theirs(pull)
    if others:
        decision["action"] = "leave"
        return decision, red + ["#%d has work that is not the bot's (%s), so it was not "
                                "updated: merge it, or close it and the next run opens a new one"
                                % (pull["number"], ", ".join(others))], []
    if bump["title"]:
        decision.update(action="update", stopAutoMerge=pull["autoMerge"])
    elif asked:
        return decision, red, ["Nothing of what this run was asked for moves now, and #%d stays as "
                               "it is. Close it when nobody wants it any more" % pull["number"]]
    elif not bump["red"]:
        stopped = stops(pull["draft"], pull["labels"], pull["reviews"])
        if stopped:
            return decision, red, ["Nothing is left to move, but somebody stopped #%d (%s): it "
                                   "stays open until a person closes it"
                                   % (pull["number"], ", ".join(stopped))]
        decision.update(action="close", comment=bump.get("closing") or CLOSED)
    return decision, red, []


def would(decision, merges, asked=()):
    """What a run that is no dry run would do, in one line. merges: the switch autoMerge. asked:
    the components of `take_now`."""
    text = WOULD[decision["action"]]
    if "%s" in text:
        text %= decision["number"]
    if decision["action"] in ("create", "update"):
        text += ", waits for its checks, and " + (
            "leaves the merge to a person, whatever `autoMerge` says: a person asked for these "
            "versions" if asked else "merges it when it is bot-owned and nobody stopped it" if merges else
            "leaves the merge to a person: `autoMerge` in `%s` is not `bot-owned`" % POLICY)
    return ("This is a dry run, and nothing is changed. Without it the release bot %s. To do that: %s"
            % (text, take_now.again(asked) if asked else
               "`gh workflow run cluster-track.yaml --ref main -f dry_run=false`"))


def run(args):
    try:
        policy = os.path.join(args.repo, POLICY)
        asked = take_now.names(args.take_now, load_policy(policy)) if args.take_now else ()
        with open(args.bump, encoding="utf-8") as fh:
            decision, red, lines = decide(json.load(fh), *bot_branches.read(
                Facts(args.github, None, None)), asked)
        if args.dry_run:
            lines = [would(decision, load_auto_merge(policy), asked)] + lines
    except (OSError, ValueError, KeyError, TypeError, AttributeError, FactError,
            PolicyError, take_now.AskedError) as exc:
        why = str(exc) if isinstance(exc, (FactError, take_now.AskedError)) else (
            "cannot read the bump, the open pull requests or the policy: %r" % exc)
        error(why)
        if args.verdict:
            verdict.write(args.verdict, "cluster", [(TITLE, [why], [])])
        return 1
    print(verdict.markdown([(TITLE, red, lines)]) if args.dry_run else
          json.dumps(decision, indent=1))
    for reason in red:
        error(reason)
    if args.verdict:
        verdict.write(args.verdict, "cluster", [(TITLE, red, lines)])
    return 1 if red else 0
