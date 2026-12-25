# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether the release bot may merge its own pull request (k4all#230, story
34), and whether its yes still counts.

  judge  --today DAY --facts DIR --run-url URL --decision FILE [--verdict FILE]
         after a run of the cluster track: is the open pull request
         **bot-owned**? Only when the bot wrote all of it and would write the
         same today.
  keep   --facts DIR --decision FILE [--verdict FILE]
         after a push to the branch, or a change of main: does the yes that
         turned auto-merge on still count? GitHub itself keeps auto-merge on
         when somebody who can write pushes.

Both print a report in Markdown and write a decision, which
bootc/upgrade/bot-merge.sh applies:

  number     the pull request, or null when there is nothing to do
  head       the commit that was judged; auto-merge goes on for no other
  owned      the verdict (judge)
  action     on | off | none: what to do with auto-merge
  mergeBody  the message of the merge commit. It names the commit that was
             judged, and GitHub keeps it with auto-merge: `keep` reads it back
  comment    {id, body} to write on the pull request (id null: a new one), or
             null: a comment that is right is not written again

Bot-owned, all of it:
  - the bot opened it, from its own branch of this repository, into main;
  - each commit from main to the head is the bot's and signed by GitHub, which
    signs what the App's key asks for; none is a merge;
  - its files are the release manifest and its own new change fragment, with
    the bot's text;
  - the planner makes the bump again, from main's manifest and policy and
    upstream's versions of today, and gets the same manifest, byte for byte;
  - main did not change the manifest, the policy or the releases since;
  - main requires the checks that hold the merge until they are green.
Everything else, and everything that cannot be read, is a no.

The switch is `autoMerge` in bootc/upgrade/bump-policy.yaml. With report-only
nothing is turned on, and a no is not red. What could not be checked is always
red. Exit 1 when red, with the decision complete all the same.

The facts, in one directory, are of watch-facts/bot-owned.sh, and `judge`
needs upstream.json too (watch-facts/upstream.sh).
"""

import datetime
import json
import os

from release_planner import REPO, bot_owned, cluster_track, error, verdict
from release_planner.commands import bump
from release_planner.facts import FactError, Facts
from release_planner.manifest_edit import EditError
from release_planner.policy import MANIFEST, POLICY, PolicyError, load_auto_merge

HELP = "decide whether the release bot merges its own pull request"
TITLE = "Merge of the bot's pull request"
PULL = {"number": int, "title": str, "head": str, "headRef": str, "base": str}


def add_arguments(parser):
    modes = parser.add_subparsers(dest="mode", required=True)
    for name, text in (("judge", "is the open pull request bot-owned"),
                       ("keep", "does the bot's yes still count")):
        mode = modes.add_parser(name, help=text)
        mode.add_argument("--facts", required=True, metavar="DIR")
        mode.add_argument("--decision", required=True, metavar="FILE")
        mode.add_argument("--verdict", metavar="FILE",
                          help="also write the verdict there, for the issue command")
        if name == "judge":
            mode.add_argument("--today", required=True, type=datetime.date.fromisoformat,
                              metavar="YYYY-MM-DD")
            mode.add_argument("--run-url", required=True)
            mode.add_argument("--repo", default=REPO, metavar="DIR",
                              help="the tree of main, with the switch (default: this one)")


def _text(facts, name):
    """The fact ``name`` as it is, line ends included; a byte that is no UTF-8
    becomes a character that no text has. FactError."""
    try:
        with open(os.path.join(facts.directory, name), encoding="utf-8",
                  errors="surrogateescape", newline="") as fh:
            return fh.read()
    except FileNotFoundError:
        raise FactError("no %s: its fetch failed, see the log of the run" % name) from None
    except OSError as exc:
        raise FactError("cannot read %s: %s" % (name, exc)) from None


def _pull(facts):
    """The open pull request of the bot's branch, or None. FactError."""
    pull = facts.json("pull.json")
    if pull is None:
        return None
    if not isinstance(pull, dict) or not all(isinstance(pull.get(key), kind)
                                             for key, kind in PULL.items()):
        raise FactError("pull.json is no pull request")
    return pull


def _checked(check, *args):
    """(reasons, what could not be checked)."""
    try:
        return check(*args), []
    except (FactError, PolicyError, EditError) as exc:
        return [], [str(exc)]
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        return [], ["its facts are not in the format of bot-owned.sh: %r" % exc]


def _commits(facts, pull):
    doc = facts.json("commits.json")
    return bot_owned.wrong_commits(doc["base"], pull["head"], doc["commits"])


def _files(facts, pull):
    return bot_owned.wrong_files(bot_owned.read_diff(_text(facts, "diff")), pull["number"])


def _fragment(facts):
    path = os.path.join(facts.directory, "head", "fragment.yaml")
    if os.path.exists(path) and _text(facts, "head/fragment.yaml") == bot_owned.FRAGMENT:
        return []
    return ["its change fragment is not the one that the bot writes"]


def _lines(facts, updates):
    """updates: the output of `bump` for the tree that the branch was made on."""
    groups, _ = cluster_track.choose(updates)
    return bot_owned.wrong_lines(_text(facts, "base/" + MANIFEST),
                                 _text(facts, "head/manifest.yaml"), groups)


def _main(facts):
    return bot_owned.wrong_main(bot_owned.read_names(_text(facts, "main-changed")))


def _rules(facts):
    return bot_owned.wrong_rules(facts.json("rules.json"))


def _reasons(facts, pull):
    """(reasons, what could not be checked, lines of the report)."""
    base = Facts(facts.directory, facts.today, os.path.join(facts.directory, "base"))
    checks = [_checked(bot_owned.wrong_pull, pull), _checked(_commits, facts, pull),
              _checked(_files, facts, pull)]
    files = checks[-1]
    if files == ([], []):       # else a text would be blamed for what its file is
        checks.append(_checked(_fragment, facts))
    updates, unread = _checked(bump.decide, base, "upstream.json")
    checks.append(([], unread) if unread else _checked(_lines, facts, updates))
    checks += [_checked(_main, facts), _checked(_rules, facts)]
    lines = ["could not check the updates of %(name)s: %(error)s" % each
             for each in (updates or {"errors": []})["errors"]]
    return ([reason for reasons, _ in checks for reason in reasons],
            [text for _, texts in checks for text in texts], lines)


def _decision(pull=None, **values):
    decision = {"number": pull and pull["number"], "head": pull and pull["head"], "owned": False,
                "action": "none", "mergeBody": "", "comment": None}
    return dict(decision, **values)


def _comment(facts, text):
    """The comment to write; none when the ones that are there are not known."""
    try:
        return bot_owned.comment(facts.json("comments.json"), text), []
    except (FactError, KeyError, TypeError, AttributeError) as exc:
        return None, ["could not read the comments, so none was written: %r" % exc]


def judge(facts, switch, run_url):
    """(the decision, red reasons, lines). switch: the path of the policy on main."""
    try:
        pull = _pull(facts)
    except FactError as exc:
        return _decision(), ["could not check the open pull request of the bot: %s" % exc], []
    if pull is None:
        return _decision(), [], ["The bot has no open pull request."]
    name = "#%d" % pull["number"]
    merges, unread = _checked(load_auto_merge, switch)
    merges = merges is True
    reasons, unknown, lines = _reasons(facts, pull)
    owned = not reasons and not unknown
    reasons = bot_owned.short(reasons)

    red = ["could not check %s: %s" % (name, text) for text in unread + unknown]
    said = ["%s waits for a human: %s" % (name, reason) for reason in reasons]
    if merges:
        red += said
    else:
        lines = said + lines
        lines.append("The bot merges nothing by itself: `autoMerge` in `%s` is not `bot-owned` "
                     "(report-only)." % POLICY)
    if owned:
        lines.insert(0, "%s is bot-owned: the bot wrote every changed line, and would write the "
                        "same today." % name)
    if pull["autoMerge"] and not bot_owned.turned_on_by_the_bot(pull):
        lines.append("Auto-merge was turned on by %s, so it stays as it is."
                     % cluster_track.cell(pull["autoMerge"]["by"]))
    text = None if owned and merges else bot_owned.waits(
        reasons + ["could not check: " + each for each in unknown], merges)
    comment, unwritten = _comment(facts, text)
    action = bot_owned.action(pull, owned and merges)
    lines.append("Auto-merge for %s: %s." % (pull["head"][:7], action))
    return _decision(pull, owned=owned, action=action, comment=comment,
                     mergeBody=bot_owned.merge_body(pull, run_url)), red, lines + unwritten


def keep(facts):
    """(the decision, red reasons, lines)."""
    try:
        pull = _pull(facts)
    except FactError as exc:
        return _decision(), ["could not check the open pull request of the bot: %s" % exc], []
    if pull is None or not bot_owned.turned_on_by_the_bot(pull):
        return _decision(pull), [], ["The bot has turned on no auto-merge."]
    changed, unknown = _checked(
        lambda: bot_owned.read_names(_text(facts, "main-changed")))
    reasons = bot_owned.taken_back(pull, changed) + ["could not check: " + each
                                                     for each in unknown]
    if not reasons:
        return _decision(pull), [], ["Auto-merge of #%d stays on: nothing changed since the bot "
                                     "said yes." % pull["number"]]
    comment = {"id": None, "body": bot_owned.TAKEN_BACK % bot_owned.listed(reasons)}
    return (_decision(pull, action="off", comment=comment),
            ["#%d waits for a human: %s" % (pull["number"], reason) for reason in reasons], [])


def run(args):
    if args.mode == "judge":
        facts = Facts(args.facts, args.today, args.repo)
        decision, red, lines = judge(facts, facts.repo_path(POLICY), args.run_url)
    else:
        decision, red, lines = keep(Facts(args.facts, None, REPO))
    with open(args.decision, "w", encoding="utf-8") as fh:
        json.dump(decision, fh, indent=1)
        fh.write("\n")
    sections = [(TITLE, red, lines)]
    print(verdict.markdown(sections))
    for reason in red:
        error(reason)
    if args.verdict:
        verdict.write(args.verdict, "cluster", sections)
    return 1 if red else 0
