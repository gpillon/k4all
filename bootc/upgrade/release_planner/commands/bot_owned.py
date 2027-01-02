# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether the release bot merges its own pull request (k4all#230, story 34).

The four steps of a run of the cluster track, after it wrote the pull request:

  ended    --facts DIR --written SHA
           is there nothing more to wait for? Exit 0 when every required check
           has ended, or without SHA; 1 when not, or when it could not check; 3
           when SHA is not the last commit of the bot's open pull request, which
           GitHub may also say for a moment after the push.
  judge    --facts DIR --written SHA --now TIME --decision FILE [--verdict FILE]
           [--take-now NAMES]
           may the bot merge it? Without the bot's key, once the checks ended. With
           NAMES, the components that a person asked for, the facts are about the pull
           request of take_now.py, and the answer is always no: a person merges it.
  confirm  --facts DIR --told FILE --now TIME --attempt N --run-url URL
           --decision FILE [--verdict FILE]
           the same again, right before the merge, by the job that has the
           key. FILE is the decision of `judge`: of it only the number, the
           commit and the comment are used, and only when GitHub shows the same
           pull request, open and the bot's. All the rest is looked up again.
           When none is open any more, a person was faster, and that is no fault.
  refused  --facts DIR --told FILE --answer FILE --decision FILE [--verdict FILE]
           GitHub did not merge what `confirm` (FILE) said: its answer.

TIME is of this moment, in UTC. SHA is the commit that this run pushed, or
empty. Each but `ended` prints a report in Markdown. The decision of `judge`:

  number  the pull request, or null when none is open
  head    the commit that was judged; no other one is ever merged
  judged  when. A yes counts for 30 minutes
  owned   whether it is bot-owned
  merge   the verdict: whether to merge it
  text    the comment that says why it waits for a human, or null

The decision of `confirm` and `refused`, for bootc/upgrade/bot-merge.sh:

  number, head, merge
  subject, message  of the merge commit
  comment           {id, body} to write on the pull request (id null: a new
                    one), or null: a comment that is right is not written again

It is merged when all of this is true:
  - it is **bot-owned**: the bot opened it from its own branch of this
    repository into main, and this run wrote its last commit; each commit is
    the bot's and signed by GitHub, and none is a merge; its files are the
    release manifest and its own new change fragment, with the bot's text; the
    planner makes the bump again, from main's manifest and policy and upstream's
    versions of today, and gets the same manifest, byte for byte; main did not
    change the manifest, the policy or the releases since;
  - the required checks of its last commit are green, and main requires them;
  - nobody stopped it: no label `hold`, no draft, no review of somebody who can
    write that asks for changes;
  - no release is on its way: each final tag is Latest, older, or blocked
    (in_flight.py);
  - the switch `autoMerge` in bootc/upgrade/bump-policy.yaml is `bot-owned` on
    main now.
Everything else, and everything that cannot be read, is a no.

Red (exit 1, with the decision complete all the same): a required check that is
not green and whatever could not be checked, always; with the switch on also
every other reason, unless a person stopped the merge: that person knows. A stop
that is there for more than two weeks is red all the same: it may be forgotten.
A release on its way is not red in the days that it normally takes.

The facts, in one directory, are of bot-owned-facts.sh, and `judge`
needs upstream.json too (watch-facts/upstream.sh).
"""

import collections
import datetime
import json
import os

from release_planner import bot_owned, cluster_patches, cluster_track, error, in_flight, take_now
from release_planner import verdict
from release_planner.commands import bump
from release_planner.facts import FactError, Facts
from release_planner.manifest_edit import EditError
from release_planner.policy import MANIFEST, POLICY, PolicyError, load_auto_merge, load_policy

HELP = "decide whether the release bot merges its own pull request"
TITLE = "Merge of the bot's pull request"
PULL = {"number": int, "head": str, "headRef": str, "base": str}
# A yes is for now: a job that waited longer for its runner, or for somebody's
# approval, asks again.
YES = datetime.timedelta(minutes=30)
OLD_RUN = "this is a new attempt of an older run, and those merge and tag nothing: "
NEW_ATTEMPT = OLD_RUN + bot_owned.AGAIN
SAID_NO = "the job that makes the files again said no: the summary of the run has its reasons"
OVER, NOT_YET, NOT_IT = 0, 1, 3     # exit codes of `ended`; argparse has 2

# Why the bot does not merge. others: what is no news while a human merges
# anyway. releases: the ones that it waits for, when nothing is wrong. unknown:
# what could not be checked. lines: of the report. forgotten: why a person has to look
# at what is in stopped.
Look = collections.namedtuple("Look", "others releases checks stopped unknown lines forgotten",
                              defaults=[()])


def time_of(text):
    return datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ")


def add_arguments(parser):
    modes = parser.add_subparsers(dest="mode", required=True)
    for name, text in (("ended", "is there nothing more to wait for"),
                       ("judge", "may the bot merge the open pull request"),
                       ("confirm", "the same again, right before the merge"),
                       ("refused", "GitHub did not merge it")):
        mode = modes.add_parser(name, help=text)
        mode.add_argument("--facts", required=True, metavar="DIR")
        if name in ("ended", "judge"):
            mode.add_argument("--written", required=True, metavar="SHA")
        if name == "judge":
            mode.add_argument("--take-now", default="", metavar="NAMES")
        if name in ("confirm", "refused"):
            mode.add_argument("--told", required=True, metavar="FILE")
        if name in ("judge", "confirm"):
            mode.add_argument("--now", required=True, type=time_of, metavar="YYYY-MM-DDTHH:MM:SSZ")
        if name == "confirm":
            mode.add_argument("--attempt", required=True, type=int, metavar="N",
                              help="which attempt of the workflow run this is")
            mode.add_argument("--run-url", required=True)
        if name == "refused":
            mode.add_argument("--answer", required=True, metavar="FILE")
        if name != "ended":
            mode.add_argument("--decision", required=True, metavar="FILE")
            mode.add_argument("--verdict", metavar="FILE",
                              help="also write the verdict there, for the issue command")


# --- the facts ----------------------------------------------------------------------
def read_text(facts, name):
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


def read_pull(facts):
    """The open pull request of the bot's branch, or None. FactError."""
    pull = facts.json("pull.json")
    if pull is None:
        return None
    if not isinstance(pull, dict) or not all(isinstance(pull.get(key), kind)
                                             for key, kind in PULL.items()):
        raise FactError("pull.json is no pull request")
    return pull


def checked(check, *args):
    """(what ``check`` gives, what could not be checked). Whatever goes wrong in
    it is no yes: some of what it reads is of the pull request."""
    try:
        return check(*args), []
    except (FactError, PolicyError, EditError) as exc:
        return [], [str(exc)]
    except Exception as exc:
        return [], ["its facts are not in the format of bot-owned-facts.sh: %s"
                    % cluster_track.cell(repr(exc)[:300])]


def _tree(facts, name):
    """The files of main in the facts: ``base``, where the branch left it, or
    ``main``, as it is now."""
    return Facts(facts.directory, facts.today, os.path.join(facts.directory, name))


def _merges(facts):
    """Whether the switch is on, on main now."""
    return load_auto_merge(_tree(facts, "main").repo_path(POLICY))


def read_commits(facts, pull):
    doc = facts.json("commits.json")
    return bot_owned.wrong_commits(doc["base"], pull["head"], doc["commits"])


def _files(facts, pull):
    return bot_owned.wrong_files(bot_owned.read_diff(read_text(facts, "diff")), pull["number"])


def _fragment(facts):
    path = os.path.join(facts.directory, "head", "fragment.yaml")
    if os.path.exists(path) and read_text(facts, "head/fragment.yaml") == bot_owned.FRAGMENT:
        return []
    return ["its change fragment is not the one that the bot writes"]


def _lines(facts, updates, asked):
    """updates: the output of `bump` for the tree that the branch was made on. asked: the only
    components that may be in it, or () for all."""
    groups, _ = cluster_track.choose(updates)
    if asked:
        groups = [group for group in groups
                  if all(update["name"] in asked for update in group["updates"])]
    return bot_owned.wrong_lines(read_text(facts, "base/" + MANIFEST),
                                 read_text(facts, "head/manifest.yaml"), groups)


def _main(facts):
    return bot_owned.wrong_main(bot_owned.read_names(read_text(facts, "main-changed")))


def _releases(facts, now):
    """[(why nothing merges, whether it hangs)], one for each release on its way."""
    graph = cluster_patches.load(_tree(facts, "main").repo_path(cluster_patches.RELEASES))
    latest = facts.json("latest.json")
    return [(bot_owned.held(release, latest), release.hangs)
            for release in in_flight.releases(latest, facts.json("tags.json"), graph, now)]


def read_stops(facts, pull):
    return bot_owned.stops(pull["draft"], facts.json("labels.json"), facts.json("reviews.json"))


def read_forgotten(facts, pull, now):
    return bot_owned.forgotten(pull, facts.json("labels.json"), facts.json("reviews.json"),
                               facts.json("stops.json"), now)


# --- the verdict --------------------------------------------------------------------
def _look(facts, pull, written, now, remake, asked=()):
    """The Look. remake: make the bump again too, from upstream's versions. asked: the components
    that a person asked for, when it is that pull request."""
    unknown, lines = [], []

    def ask(check, *args):
        found, unread = checked(check, *args)
        unknown.extend(unread)
        return found

    others = ask(bot_owned.wrong_pull, pull, take_now.BRANCH if asked else bot_owned.BRANCH)
    others += bot_owned.wrong_head(pull, written)
    others += ask(read_commits, facts, pull)
    before = len(unknown)
    files = ask(_files, facts, pull)
    others += files
    if not files and len(unknown) == before:    # else a text is blamed for what its file is
        others += ask(_fragment, facts)
    if remake:
        updates, unread = checked(bump.decide, _tree(facts, "base"), "upstream.json", asked)
        unknown += unread
        if updates:
            others += ask(_lines, facts, updates, asked)
            lines = ["could not check the updates of %(name)s: %(error)s" % each
                     for each in updates["errors"] if not asked or each["name"] in asked]
    others += ask(_main, facts)
    others += ask(lambda: bot_owned.wrong_rules(facts.json("rules.json")))
    owned = not others and not unknown
    if owned:
        lines.insert(0, "#%d is bot-owned: the bot wrote every changed line%s."
                     % (pull["number"], ", and would write the same today" if remake else ""))
    # who merges what somebody asked for decides that too
    releases = [] if asked else ask(_releases, facts, now)
    return owned, Look(
        bot_owned.short(others) + [why for why, hangs in releases if hangs],
        [why for why, hangs in releases if not hangs],
        ask(lambda: bot_owned.wrong_checks(facts.json("checks.json"))),
        ask(read_stops, facts, pull), unknown, lines, ask(read_forgotten, facts, pull, now))


def _weigh(facts, pull, look):
    """(whether to merge, the text of the comment, red reasons, lines)."""
    merges, unread = checked(_merges, facts)
    return weigh(pull, look._replace(unknown=unread + look.unknown), merges is True)


def weigh(pull, look, merges, again=bot_owned.AGAIN):
    """What _weigh() gives, for a Look. merges: whether the switch is on. again: for the comment."""
    name, unknown = "#%d" % pull["number"], look.unknown
    said = ["%s waits for a human: %s" % (name, reason) for reason in look.others]
    red = (["could not check %s: %s" % (name, text) for text in unknown]
           + ["%s waits for a human: %s" % (name, reason) for reason in look.checks])
    lines = ["Somebody stopped %s: %s." % (name, how) for how in look.stopped]
    if merges and not look.stopped:
        red += said
    else:
        lines += said
    if merges:
        red += look.forgotten
    lines += ["%s waits: %s" % (name, reason) for reason in look.releases]
    lines += look.lines
    if not merges:
        lines.append("The bot merges nothing by itself: `autoMerge` in `%s` is not `bot-owned` "
                     "(report-only)." % POLICY)
    merge = merges and not (red or look.others or look.releases or look.stopped)
    text = None if merge else bot_owned.waits(
        look.others + look.checks + ["could not check: " + each for each in unknown],
        look.releases, look.stopped, merges, again)
    return merge, text, red, lines


def _asked_for(pull, look, asked):
    """(red reasons, lines) about the pull request with what a person asked for. Nothing here can
    be a yes. Red is what has to be repaired before that person merges it."""
    name = "#%d" % pull["number"]
    return (["could not check %s: %s" % (name, text) for text in look.unknown]
            + ["%s: %s" % (name, reason) for reason in look.checks],
            ["%s waits for a person: %s." % (name, take_now.never(", ".join(asked)))]
            + ["%s: %s" % (name, reason) for reason in look.others]
            + ["Somebody stopped %s: %s." % (name, how) for how in look.stopped]
            + look.lines)


def judge(facts, written, now, text_of_names=""):
    """(the decision, red reasons, lines). text_of_names: the input `take_now`."""
    decision = {"number": None, "head": None, "judged": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "owned": False, "merge": False, "text": None}
    try:
        pull = read_pull(facts)
        asked = take_now.names(text_of_names, load_policy(_tree(facts, "base").repo_path(POLICY))) \
            if text_of_names and pull else ()
    except (FactError, PolicyError, take_now.AskedError) as exc:
        return decision, ["could not check the open pull request of the bot: %s" % exc], []
    if pull is None:
        return decision, [], ["The bot has no open pull request."]
    if asked:
        owned, look = _look(facts, pull, written, now, True, asked)
        decision.update(number=pull["number"], head=pull["head"], owned=owned)
        return (decision, *_asked_for(pull, look, asked))
    owned, look = _look(facts, pull, written, now, True)
    merge, text, red, lines = _weigh(facts, pull, look)
    decision.update(number=pull["number"], head=pull["head"], owned=owned, merge=merge, text=text)
    return decision, red, lines


# --- right before the merge -----------------------------------------------------------
def read_told(path):
    """The decision of `judge`. FactError: it is taken as a whole or not at all."""
    try:
        with open(path, encoding="utf-8") as fh:
            told = json.load(fh)
        right = isinstance(told["merge"], bool) and (
            told["text"] is None or told["text"].startswith(bot_owned.MARKER))
        if told["number"] is not None:
            right = right and type(told["number"]) is int and bot_owned.SHA.fullmatch(told["head"])
        told["judged"] = time_of(told["judged"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        right = False
    if not right:
        raise FactError("the verdict is not in the format of `bot-owned judge`")
    return told


def comment_of(facts, text):
    """(the comment to write, lines); none when the ones that are there are not
    known."""
    found, unread = checked(lambda: bot_owned.comment(facts.json("comments.json"), text))
    return found or None, ["The comments could not be read, so none was written: " + each
                           for each in unread]


def confirm(facts, told, now, attempt, run_url):
    """(the decision, red reasons, lines)."""
    return look_again(
        facts, told, now, attempt, bot_owned.BRANCH,
        lambda pull, told: _look(facts, pull, told["head"], now, False)[1],
        lambda pull, look: _weigh(facts, pull, look),
        lambda pull, told: bot_owned.merge_message(pull, run_url))


def late(told, now, attempt, again=bot_owned.AGAIN):
    """Why the verdict ``told`` does not count any more. again: what to do then."""
    reasons = []
    if attempt != 1:
        reasons.append(OLD_RUN + again)
    if not datetime.timedelta() <= now - told["judged"] <= YES:
        reasons.append("the verdict was older than %d minutes: %s"
                       % (YES.total_seconds() / 60, again))
    return reasons


def look_again(facts, told, now, attempt, branch, look_now, weigh_now, message, believes=True,
               again=bot_owned.AGAIN):
    """(the decision, red reasons, lines) of the job with the bot's key. told: the path
    of the decision of the job before. look_now(pull, told): the Look. weigh_now(pull,
    look): what weigh() gives. message(pull, told): of the merge commit. believes: whether
    a no of that job is taken as it is, with its comment. Else only what is found here
    gets into the comment: a job that ran upstream's charts must not write one."""
    decision = {"number": None, "head": None, "merge": False, "subject": "", "message": "",
                "comment": None}
    try:
        told = read_told(told)
        if told["number"] is None:
            return decision, [], ["There is no pull request to merge."]
        pull = read_pull(facts)
        if pull is None:
            return decision, [], ["#%d is no longer open: somebody merged or closed it."
                                  % told["number"]]
        wrong = bot_owned.wrong_told(told, pull, branch)
    except (FactError, KeyError) as exc:
        wrong = ["it could not check: %s" % exc]
    if wrong:
        return decision, ["the job with the bot's key did nothing, because %s" % reason
                          for reason in wrong], []
    name = "#%d" % pull["number"]
    merge, text, red, lines = False, told["text"], [], ["%s is not merged." % name]
    if told["merge"] or not believes:
        look = look_now(pull, told)
        look.others.extend(late(told, now, attempt, again))
        if not told["merge"] and not any(look[:5]):
            look.others.append(SAID_NO)
        merge, text, red, lines = weigh_now(pull, look)
    comment, unread = comment_of(facts, text)
    subject, message = message(pull, told)
    if merge:
        lines.append("The bot merges %s at %s." % (name, pull["head"][:7]))
    decision.update(number=pull["number"], head=pull["head"], merge=merge, subject=subject,
                    message=message, comment=comment)
    return decision, red, lines + unread


def refused(facts, told, answer, words=lambda why: bot_owned.waits([why], [], [], True)):
    """(the decision, red reasons, lines). told: the path of the decision of
    `confirm`. words(reason): the text of the comment."""
    with open(told, encoding="utf-8") as fh:
        decision = json.load(fh)
    with open(answer, encoding="utf-8", errors="replace") as fh:
        reason = "GitHub did not merge it: %s" % cluster_track.cell(fh.read()[:500])
    comment, unread = comment_of(facts, words(reason))
    return (dict(decision, merge=False, comment=comment),
            ["#%d waits for a human: %s" % (decision["number"], reason)], unread)


def ended(facts, written):
    """(the exit code, why in words): OVER, NOT_YET or NOT_IT."""
    if not written:
        return OVER, "This run pushed nothing."
    pull = read_pull(facts)
    if pull is None:
        return NOT_IT, "The bot has no open pull request."
    if pull["head"] != written:
        return NOT_IT, "This run did not write the last commit of #%d." % pull["number"]
    runs = facts.json("checks.json")
    return OVER if bot_owned.ended(runs) else NOT_YET, "The required checks of %s: %s." % (
        written[:7], ", ".join(
            "%s %s" % (check, "not there" if state is None else state or "running")
            for check, state in bot_owned.states(runs).items()))


def run(args):
    now = getattr(args, "now", None)
    facts = Facts(args.facts, now and now.date(), None)
    if args.mode == "ended":
        try:
            code, text = ended(facts, args.written)
        except (FactError, KeyError, TypeError) as exc:
            code, text = NOT_YET, "Could not check: %s" % exc
        print(text)
        return code
    if args.mode == "judge":
        decision, red, lines = judge(facts, args.written, args.now, args.take_now)
    elif args.mode == "confirm":
        decision, red, lines = confirm(facts, args.told, args.now, args.attempt, args.run_url)
    else:
        decision, red, lines = refused(facts, args.told, args.answer)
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
