# SPDX-License-Identifier: GPL-3.0-or-later
"""What to do with the one pull request of the cluster track.

Reads the bump.json of `cluster-bump decide` and, on stdin, the open pull
requests of the bot's branch: [{number, head, commits: [{sha, email,
committer, parents, verified}]}], email being the author's address, committer
the committer's, parents a number, verified GitHub's word on the signature.
Prints one JSON object, which
bootc/upgrade/bot-pull-request.sh applies:

  action    create | update | close | none | leave
  number    the pull request to update or close, or null
  head      the commit its branch must still be at
  branch    the bot's branch
  name, email   the author of the bot's commits
  fragment  the text of its change fragment
  comment   what to say on the pull request when it closes, else empty

An open pull request is updated, never joined by a second one. It is closed
when nothing moves any more, unless the bump is red: then an update may be
missing because it could not be checked. One with the work of somebody else
is left as it is, and that is red (exit 1): the update would drop it. A commit
is the bot's when the bot is its author and its committer: `git commit
--amend` keeps the author. A merge is nobody's work when GitHub made it (the
"Update branch" button): one made by hand can have any edit in it.
"""

import json
import sys

from release_planner import classifier, error, verdict

HELP = "decide what to do with the pull request of the cluster track"
TITLE = "Pull request of the cluster track"
BRANCH = "bot/cluster-track"
# GitHub links a commit to an account by this address; the number is the id
# of the App's user (api.github.com/users/k4all-release-bot[bot]).
EMAIL = "369203270+%s@users.noreply.github.com" % classifier.RELEASE_BOT
# The committer of the commits that GitHub makes itself, which it signs.
WEB_FLOW = "noreply@github.com"
# It moves pins of the release manifest only, never the upgrade tool.
FRAGMENT = "class: cluster\npreReboot: false\n"
CLOSED = ("Nothing is left to move: main has these pins, or their updates are no longer in "
          "line.")


def add_arguments(parser):
    parser.add_argument("--bump", required=True, metavar="FILE")
    parser.add_argument("--verdict", metavar="FILE",
                        help="also write the verdict there, for the issue command")


def _is_somebodys(commit):
    """Whether an update of the branch would drop a person's work."""
    if commit["parents"] > 1:
        return not (commit["committer"] == WEB_FLOW and commit["verified"])
    return {commit["email"], commit["committer"]} != {EMAIL}


def decide(bump, pulls):
    """(the decision, red reasons)."""
    decision = {"action": "none", "number": None, "head": None, "branch": BRANCH,
                "name": classifier.RELEASE_BOT, "email": EMAIL, "fragment": FRAGMENT,
                "comment": ""}
    if not pulls:
        decision["action"] = "create" if bump["title"] else "none"
        return decision, []
    pull = pulls[0]     # GitHub allows one for a branch and its base
    decision.update(number=pull["number"], head=pull["head"])
    others = [commit["sha"][:7] for commit in pull["commits"] if _is_somebodys(commit)]
    if others:
        decision["action"] = "leave"
        return decision, ["#%d has work that is not the bot's (%s), so it was not "
                          "updated: merge it, or close it and the next run opens a new one"
                          % (pull["number"], ", ".join(others))]
    if bump["title"]:
        decision["action"] = "update"
    elif not bump["red"]:
        decision.update(action="close", comment=CLOSED)
    return decision, []


def run(args):
    try:
        with open(args.bump, encoding="utf-8") as fh:
            decision, red = decide(json.load(fh), json.load(sys.stdin))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        error("cannot read the bump or the open pull requests: %r" % exc)
        return 1
    print(json.dumps(decision, indent=1))
    for reason in red:
        error(reason)
    if args.verdict:
        verdict.write(args.verdict, "cluster", [(TITLE, red, [])])
    return 1 if red else 0
