# SPDX-License-Identifier: GPL-3.0-or-later
"""The answers "later" and "no" to the updates that need the maintainer: from the issues of
the two forms into bootc/upgrade/holds.yaml, through a pull request (k4all#396).

  plan          --facts DIR --output DIR [--dry-run] [--attempt N] [--verdict FILE]
                what the open answers become. Writes decision.json, {write, close, reply,
                answers, title, body}, and with something to write files/holds.yaml.
                write, close: whether the pull request is written, or closed because no
                answer is left. reply: whether an issue gets its comment.
                All of them are false in a dry run, and while the switch `updateAnswers`
                in bootc/upgrade/bump-policy.yaml is not `merge`.
  pull-request  --plan DIR --github DIR [--verdict FILE]
                prints {action, number, head, branch, title, body, stopAutoMerge, say, red}:
                create, update, close, none, or leave, when the work of a person is in it
                (exit 1 when an answer waits for it). head: what the branch has to be at still, "" for a branch that is
                not there. say: lines for the summary. red: reasons that stop nothing, and
                make the run red after it.
                --github: all-pulls.json and branches.json of bot_branches (bot-lib.sh).
  judge         --facts DIR --written SHA --answers N,N --now TIME --decision FILE
                may the bot merge it? In a job without the bot's key, once the checks ended.
  confirm       --facts DIR --told FILE --now TIME --attempt N --run-url URL --decision FILE
                the same again, right before the merge, in the job with the key.
  refused       GitHub did not merge it: as `bot-owned refused`.
  replies       --facts DIR [--attempt N]
                prints [{number, body, reason}]: the comments on the issues that are done,
                because main has their holds now, and on those that cannot be written.

It is merged when all of this is true, on the main of that moment: the switch is on; the pull
request is the bot's, from its branch, with only commits that GitHub signed for it; it changes
holds.yaml and nothing else; that file is byte for byte the one that the bot makes again from
the issues, which are open, never edited, and of people who can write here now; main's required
checks are green; nobody stopped it; and the bot has no release pull request open.

--verdict: the red reasons, for report-run.sh and the issue of this workflow.

The facts are of bootc/upgrade/answer-facts.sh. release_planner/answers.py has the rules.
"""

import json
import os
import re

from release_planner import answers, bot_branches, bot_owned, error, verdict
from release_planner.bot_owned import cell
from release_planner.commands import bot_owned as merge
from release_planner.entries import EntryError
from release_planner.facts import FactError, Facts
from release_planner.holds import HOLDS, load_holds
from release_planner.policy import (POLICY, PinError, PolicyError, load_pinned, load_policy,
                                    load_update_answers, read_pins)

HELP = "write the maintainer's answers to updates into holds.yaml"
TRACK = "update-answers"
TITLE, MERGE = "Answers to updates", "Merge of the answers"
OFF = "`updateAnswers` in `%s` is not `merge` on main now" % POLICY
AGAIN = ("start the workflow \"Update answers\" again with "
         "`gh workflow run update-answers.yaml --ref main -f dry_run=false`")
ISSUE = {"number": int, "author": str, "type": str, "created": str, "edited": bool, "body": str}
ERRORS = (FactError, PolicyError, PinError, EntryError)


def add_arguments(parser):
    modes = parser.add_subparsers(dest="mode", required=True)
    for name, text in (("plan", "what the open answers become"),
                       ("pull-request", "what to do with the pull request"),
                       ("judge", "may the bot merge it"),
                       ("confirm", "the same again, right before the merge"),
                       ("refused", "GitHub did not merge it"),
                       ("replies", "the comments on the issues")):
        mode = modes.add_parser(name, help=text)
        if name != "pull-request":
            mode.add_argument("--facts", required=True, metavar="DIR")
        if name == "plan":
            mode.add_argument("--output", required=True, metavar="DIR")
            mode.add_argument("--dry-run", action="store_true")
        if name == "pull-request":
            mode.add_argument("--plan", required=True, metavar="DIR")
            mode.add_argument("--github", required=True, metavar="DIR")
        if name in ("plan", "replies"):
            mode.add_argument("--attempt", type=int, default=1, metavar="N")
        if name == "judge":
            mode.add_argument("--written", required=True, metavar="SHA")
            mode.add_argument("--answers", required=True, metavar="N,N")
        if name in ("confirm", "refused"):
            mode.add_argument("--told", required=True, metavar="FILE")
        if name in ("judge", "confirm"):
            mode.add_argument("--now", required=True, type=merge.time_of,
                              metavar="YYYY-MM-DDTHH:MM:SSZ")
        if name == "confirm":
            mode.add_argument("--attempt", required=True, type=int, metavar="N")
            mode.add_argument("--run-url", required=True)
        if name == "refused":
            mode.add_argument("--answer", required=True, metavar="FILE")
        if name in ("judge", "confirm", "refused"):
            mode.add_argument("--decision", required=True, metavar="FILE")
        if name != "replies":
            mode.add_argument("--verdict", metavar="FILE", help="also write the verdict there")


def _write(path, text):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


# --- the facts ----------------------------------------------------------------------------
def _main(facts, path):
    """A file of main as it is now."""
    return os.path.join(facts.directory, "main", path)


def _issues(facts):
    issues = facts.json("issues.json")
    if not isinstance(issues, list) or not all(
            isinstance(issue, dict) and all(isinstance(issue.get(key), kind)
                                            for key, kind in ISSUE.items()) for issue in issues):
        raise FactError("issues.json is no list of issues")
    return issues


def _text(path):
    with open(path, encoding="utf-8", newline="") as fh:
        return fh.read()


def _plan(facts, only=None):
    """(answers.Plan, the text of holds.yaml with what is to write, or None). only: the
    numbers that are written; the others stay out."""
    policy = load_policy(_main(facts, POLICY))
    components = load_pinned(lambda path: _main(facts, path))
    pinned = {entry.name: (entry, read_pins(components, entry)[0][1]) for entry in policy}
    holds = load_holds(_main(facts, HOLDS), set(pinned))
    found = answers.plan(_issues(facts), facts.json("permissions.json"), pinned, holds)
    if only is not None:
        found = found._replace(to_write={number: mine for number, mine in found.to_write.items()
                                         if number in only})
    if not found.to_write:
        return found, None
    text = answers.with_answers(_text(_main(facts, HOLDS)), found.to_write)
    # read as everywhere else: nothing but these holds may have come in with a text
    again = os.path.join(facts.directory, "read-back", os.path.basename(HOLDS))
    _write(again, text)
    new = [hold for _, mine in sorted(found.to_write.items()) for hold in mine]
    if load_holds(again, set(pinned)) != holds + new:
        raise FactError("holds.yaml with the answers does not say what the answers say")
    return found, text


def _on(facts):
    return load_update_answers(_main(facts, POLICY))


# --- plan and replies ------------------------------------------------------------------------
def plan(facts, output, dry, attempt):
    """(red reasons, lines), with the files written."""
    found, text = _plan(facts)
    pulls = facts.json("answers-pulls.json")
    acts, red = _on(facts) and not dry, []
    if acts and attempt != 1:
        acts, red = False, ["this is a new attempt of an older run, and those write nothing: "
                            + AGAIN]
    decision = {
        "write": acts and bool(found.to_write),
        "close": acts and not found.to_write and any(map(bot_branches.is_the_bots, pulls)),
        "reply": acts and bool(found.done or found.refused),
        "answers": list(found.to_write),
        "title": answers.title(found.to_write) if text else None,
        "body": answers.body(found.to_write) if text else None}
    if acts and not (decision["write"] or decision["close"]):
        # else the job that writes the pull request says it, after its work
        red += bot_branches.strangers(pulls)
    _write(os.path.join(output, "decision.json"),
           json.dumps(decision, indent=1, ensure_ascii=False) + "\n")
    if text:
        _write(os.path.join(output, "files", HOLDS), text)
    lines = ["#%d: %s %s, on hold until %s: %s" % (number, hold.component, hold.version,
                                                   hold.expires, cell(hold.reason))
             for number, mine in found.to_write.items() for hold in mine]
    lines += ["#%d is in holds.yaml already" % number for number in found.done]
    lines += ["#%d is not written: %s" % each for each in found.refused.items()]
    if not acts and not red:
        lines.append("Nothing is written: " + ("this is a dry run" if dry else OFF))
    return red, lines


def replies(facts, attempt):
    """[{number, body, reason}] of the issues that can close now."""
    if attempt != 1 or not _on(facts):
        return []
    found, _ = _plan(facts)
    return [{"number": number, "body": answers.reply(mine), "reason": "completed"}
            for number, mine in found.done.items()] + [
                {"number": number, "body": answers.reply(refused=why), "reason": "not_planned"}
                for number, why in found.refused.items()]


# --- the pull request ----------------------------------------------------------------------------
def pull_request(doc, pulls, branches):
    """(the decision, the red reasons that stop it). doc: the decision of `plan`. pulls,
    branches: as bot_branches.free() has them."""
    decision = {"action": "none", "number": None, "head": None, "branch": None,
                "title": doc["title"], "body": doc["body"], "stopAutoMerge": False,
                "say": [], "red": bot_branches.strangers(pulls)}
    mine = [pull for pull in pulls if bot_branches.is_the_bots(pull)]
    if not mine:
        if doc["write"]:
            branch, head, left = bot_branches.free(answers.BRANCH, pulls, branches)
            decision.update(action="create", branch=branch, head=head, say=left)
        return decision, []
    # there are two only when a person opened a closed one again
    pull = max(mine, key=lambda pull: len(bot_branches.theirs(pull["commits"])))
    decision.update(number=pull["number"], head=pull["head"], branch=pull["branch"])
    theirs = bot_branches.theirs(pull["commits"])
    if theirs:
        decision["action"] = "leave"
        work = "#%d has work of a person (%s)" % (pull["number"], ", ".join(theirs))
        if not doc["write"]:
            decision["say"] = [work + ", and no answer waits: the bot leaves it as it is"]
            return decision, []
        return decision, [work + ", so the answers wait: merge it or close it, and the next run opens "
                                 "a new one. Close the issue of each answer that you took out of it"]
    if doc["write"]:
        decision.update(action="update", stopAutoMerge=pull["autoMerge"])
    elif doc["close"] and not bot_owned.stops(pull["draft"], pull["labels"], pull["reviews"]):
        decision["action"] = "close"
    return decision, []


# --- judge and confirm ----------------------------------------------------------------------------
def _pull_facts(facts):
    return Facts(os.path.join(facts.directory, "pull"), None, None)


def _wrong_file(facts, numbers):
    """Why the pull request is not what the bot makes from the answers ``numbers`` now."""
    theirs = _pull_facts(facts)
    entries = bot_owned.read_diff(merge.read_text(theirs, "diff"))
    if entries != [(bot_owned.FILE, bot_owned.FILE, "M", HOLDS)]:
        return ["it changes something else than the text of %s: %s" % (
            cell(HOLDS), ", ".join(cell(path) for *_, path in entries))]
    found, text = _plan(facts, numbers)
    gone = [number for number in numbers if number not in found.to_write]
    if gone:
        return ["the answer #%d does not count now: %s" % (number, found.refused.get(
            number, "it is closed, it is in the file already, or who sent it cannot write here"))
            for number in gone]
    if merge.read_text(theirs, "head/holds.yaml") != text:
        return ["its %s is not the one that the bot makes now, from the answers and from main"
                % cell(HOLDS)]
    return []


def _release_open(facts):
    number = facts.json("release-pull.json")
    return [] if number is None else [
        "the release pull request #%d is open, and nothing else goes into main before it" % number]


def _checks(facts, numbers, now):
    """[(whether it is red, which required check is not green, and why)]. Checks that did not end
    are red only when one of the answers waits for longer than answers.PATIENCE."""
    runs = _pull_facts(facts).json("checks.json")
    waits = not bot_owned.red_checks(runs) and all(
        now - merge.time_of(issue["created"]) <= answers.PATIENCE
        for issue in _issues(facts) if issue["number"] in numbers)
    return [(not waits, reason) for reason in bot_owned.wrong_checks(runs)]


def _look(facts, pull, written, numbers, now):
    unknown = []

    def ask(check, *args):
        try:
            found, unread = merge.checked(check, *args)
        except ERRORS as exc:
            found, unread = [], [str(exc)]
        unknown.extend(unread)
        return found

    theirs = _pull_facts(facts)
    others = ask(bot_owned.wrong_pull, pull, answers.branch_of(pull)) \
        + bot_owned.wrong_head(pull, written)
    others += ask(merge.read_commits, theirs, pull)
    others += ask(_wrong_file, facts, numbers)
    others += ask(lambda: bot_owned.wrong_rules(theirs.json("rules.json")))
    on, unread = merge.checked(_on, facts)
    unknown += unread
    checks = ask(_checks, facts, numbers, now)
    return merge.Look(
        bot_owned.short(others),
        ask(_release_open, facts) + [reason for red, reason in checks if not red],
        [reason for red, reason in checks if red],
        ([] if on is True or unread else [OFF]) + ask(merge.read_stops, theirs, pull), unknown, [])


def _weigh(pull, look):
    """What merge.weigh() gives, with the words of this pull request."""
    yes, text, red, lines = merge.weigh(pull, look, True)
    if not yes:
        text = answers.waits(look.others + look.checks + look.releases + [
            "could not check: " + each for each in look.unknown], look.stopped)
    return yes, text, red, lines


def _numbers(value):
    """The issues that the pull request answers. FactError."""
    if isinstance(value, str) and re.fullmatch(r"\d+(,\d+)*", value):
        value = [int(part) for part in value.split(",")]
    if not isinstance(value, list) or not value or not all(type(each) is int for each in value):
        raise FactError("no list of answers")
    return value


def judge(facts, written, numbers, now):
    """(the decision, red reasons, lines)."""
    decision = {"number": None, "head": None, "judged": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "merge": False, "text": None, "answers": []}
    try:
        numbers, pull = _numbers(numbers), merge.read_pull(_pull_facts(facts))
    except FactError as exc:
        return decision, ["could not check the pull request with the answers: %s" % exc], []
    if pull is None:
        return decision, [], ["The bot has no open pull request with answers."]
    yes, text, red, lines = _weigh(pull, _look(facts, pull, written, numbers, now))
    decision.update(number=pull["number"], head=pull["head"], merge=yes, text=text, answers=numbers)
    return decision, red, lines


def confirm(facts, told, now, attempt, run_url):
    """(the decision, red reasons, lines)."""
    try:
        pull = merge.read_pull(_pull_facts(facts))
    except FactError:
        pull = None     # look_again() says why
    return merge.look_again(
        _pull_facts(facts), told, now, attempt, answers.branch_of(pull) if pull else answers.BRANCH,
        lambda pull, told: _look(facts, pull, told["head"], _numbers(told["answers"]), now), _weigh,
        lambda pull, told: answers.merge_message(pull, _numbers(told["answers"]), run_url),
        again=AGAIN)


# --- the command --------------------------------------------------------------------------------------
def _tell(args, sections):
    """The red reasons, in the log and in the verdict."""
    for _, red, _ in sections:
        for reason in red:
            error(reason)
    if getattr(args, "verdict", None):
        verdict.write(args.verdict, TRACK, sections)


def _on_pull_request(args):
    try:
        with open(os.path.join(args.plan, "decision.json"), encoding="utf-8") as fh:
            github = Facts(args.github, None, None)
            decision, red = pull_request(json.load(fh), github.json("all-pulls.json"),
                                         github.json("branches.json"))
    except (FactError, OSError, ValueError, KeyError, TypeError) as exc:
        _tell(args, [(TITLE, ["cannot read the plan or the open pull requests: %r" % exc], [])])
        return 1
    print(json.dumps(decision, indent=1, ensure_ascii=False))
    _tell(args, [(TITLE, red + decision["red"], [])])
    return 1 if red else 0


def run(args):
    if args.mode == "pull-request":
        return _on_pull_request(args)
    facts, title, decision = Facts(args.facts, None, None), MERGE, None
    try:
        if args.mode == "replies":
            print(json.dumps(replies(facts, args.attempt), indent=1))
            return 0
        if args.mode == "plan":
            title = TITLE
            red, lines = plan(facts, args.output, args.dry_run, args.attempt)
        elif args.mode == "judge":
            decision, red, lines = judge(facts, args.written, args.answers, args.now)
        elif args.mode == "confirm":
            decision, red, lines = confirm(facts, args.told, args.now, args.attempt, args.run_url)
        else:
            decision, red, lines = merge.refused(_pull_facts(facts), args.told, args.answer,
                                                lambda why: answers.waits([why], []))
    except ERRORS + (KeyError, TypeError) as exc:
        red, lines = ["could not check the answers: %s" % (exc if str(exc) else repr(exc))], []
    if decision is not None:
        _write(args.decision, json.dumps(decision, indent=1, ensure_ascii=False) + "\n")
    sections = [(title, red, lines)]
    if args.mode != "replies":      # its output is JSON
        print(verdict.markdown(sections))
    _tell(args, sections)
    return 1 if red else 0
