# SPDX-License-Identifier: GPL-3.0-or-later
"""Cuts a cluster patch: the steps of the cluster track after its bump (k4all#257).

  plan          --facts DIR --now TIME --dry-run BOOL --output DIR
                what the track does now, on the main that is checked out. Writes into
                the output directory
                  decision.json     {action, go, version, image, commit, notes, judged,
                                    waits}. commit: main as this saw it. notes: the
                                    sha256 of the notes. waits: [{why, since}], what a
                                    cut waits for and since when (null for a draft
                                    release, which has no date). When it is there for
                                    too long it is red, and not in waits any more
                  files/PATH        the files of the release pull request
                and prints the version, the entry and the notes. action:
                  nothing  main has nothing that a cluster patch ships
                  wait     something is in the way, and nobody has to repair it
                  stop     red: a person is needed
                  write    main does not have the files yet
                  tag      it has them, byte for byte: only the tag is missing
                go: what the jobs that write have to do: write, tag, or close, when the
                bot's release pull request is open and nothing is cut now. Empty in a
                dry run, when it is red, and while the switch `autoCut` in
                bootc/upgrade/bump-policy.yaml is not `cluster-patch`.
  pull-request  --plan DIR --github DIR --attempt N --run-url URL
                prints {action, number, head, branch, stopAutoMerge, title, body,
                comment}: create, update, close, or none, and why: the switch is off on
                main now, or the work of somebody else is in it. The branch of one that
                is closed stays too when it has such work, and the new one comes from
                the next name (release_planner/bot_branches.py). github: what
                bot_branches of bootc/upgrade/bot-lib.sh wrote. Of the plan it takes
                what to do and the version, and no text.
  paths         --plan DIR
                prints the files of the release pull request, one a line.
  judge         --facts DIR --now TIME --written SHA --decision FILE
                may the bot merge the release pull request? In a job without the bot's
                key, once the checks ended: it makes the files again from main as it
                is now, and compares what the merge would give.
  confirm       --facts DIR --now TIME --told FILE --attempt N --run-url URL
                --decision FILE
                the same again, right before the merge, in the job with the key. It
                has no charts there. So it makes all but the notes' two sections on the
                versions and the images itself, and knows those only by the sha256 of
                the notes in the verdict. main may have moved since: when it ships
                something new, the entry or the notes are not the right ones any more.
  refused       GitHub did not merge it: as `bot-owned refused`.
  gone          --facts DIR --now TIME
                a person merged it while the run looked: does main, as it is now, have
                the entry and no tag? Then that is red.
  tag           --facts DIR --now TIME --told FILE --commit SHA --attempt N
                --decision FILE
                may the commit be tagged? The same questions once more, on main after
                the merge. told: the decision of `plan` or `judge`. main must have the
                files of today, and the commit the same ones. When main has the entry
                and there is no tag, that is red at once: nobody else would see it.
                Decision: {tag, version, commit, message}
  untagged      --told FILE --answer FILE
                GitHub did not make the tag that `tag` (told) said: its answer.

All but `paths` take --verdict FILE, for the issue command. release_planner/
cut.py has the facts, of bootc/upgrade/cut-facts.sh. TIME is of this moment, in UTC.

Exit 1 when red. A release that is on its way is not red in the days that it
normally takes. Everything that cannot be read is red, and nothing is cut.
"""

import collections
import hashlib
import json
import os

from release_planner import REPO, bot_branches, bot_owned, cluster_patches, cut, entry, error
from release_planner import in_flight, release_notes, verdict, versions
from release_planner.commands import bot_owned as merge
from release_planner.commands import release_notes as notes_command
from release_planner.facts import FactError, Facts
from release_planner.policy import MANIFEST, POLICY, PolicyError, load_auto_cut

HELP = "cut a cluster patch: the release pull request and the tag of the cluster track"
TITLE = "Release of the cluster track"
PULL, MERGE, TAG = ("Release pull request", "Merge of the release pull request",
                    "Tag of the release")
OFF = ("`autoCut` in `%s` is not `cluster-patch` on main now" % POLICY)
CLOSE = "close"
# What `pull-request` has to know of a track. branch: the first name of its branches. is_on:
# whether its switch is on (PolicyError), and off: the words for that. texts(plan, facts,
# run_url): {title, body}, and fragment, the text of the change fragment, when it has one.
# closing(run_url): the last comment. stops: whether one that a person stopped stays as it is.
# by_hand: what a person does with one that has his work.
# What the steps after it have to know. track: its name. cuts: whether the bot merges and tags
# (PolicyError), and cuts_off: the words when not. decide(facts, now, charts): the cut.Plan.
# charts: whether this job has them. to_tag(facts, now): the same for the merge that is to be
# tagged. files(plan, number): what the merge of that pull request gives main.
# wrong_notes(text, made): what is wrong in the parts of the notes that nobody makes again.
# build(facts, pull): why the build of its branch is not green. main(facts): the Facts with
# main as it is now, for the switch. mine(facts, plan, version): the version whose entry waits
# for the tag, or None. wrong_commit(facts, plan, told, commit): why that is not the one to tag.
# message, tag_message: the texts of the merge and of the tag. again: how a person starts the
# track, and undo: how he takes such an entry out.
Kind = collections.namedtuple(
    "Kind", "branch is_on off texts closing stops by_hand track cuts cuts_off decide to_tag files "
    "wrong_notes build main mine wrong_commit message tag_message again undo")


# After the pull request, for each track that cuts.
STEPS = (("judge", "may the bot merge it"),
         ("confirm", "the same again, right before the merge"),
         ("refused", "GitHub did not merge it"),
         ("gone", "a person merged it while the run looked"),
         ("tag", "may the commit be tagged"),
         ("untagged", "GitHub did not make the tag"))


def add_arguments(parser):
    modes = parser.add_subparsers(dest="mode", required=True)
    for name, text in (("plan", "what the track does now"),
                       ("pull-request", "what to do with the release pull request"),
                       ("paths", "the files of the release pull request")) + STEPS:
        add_mode(modes, name, text)


def add_mode(modes, name, text):
    """The parser of the mode ``name``."""
    mode = modes.add_parser(name, help=text)
    if name != "paths":
        mode.add_argument("--verdict", metavar="FILE",
                          help="also write the verdict there, for the issue command")
    if name not in ("pull-request", "paths", "untagged"):
        mode.add_argument("--facts", required=True, metavar="DIR")
    if name in ("plan", "judge", "confirm", "gone", "tag"):
        mode.add_argument("--now", required=True, type=merge.time_of,
                          metavar="YYYY-MM-DDTHH:MM:SSZ")
    if name in ("plan", "pull-request", "paths", "judge", "confirm", "gone", "tag"):
        mode.add_argument("--repo", default=REPO, metavar="DIR",
                          help="the checkout of main (default: this one)")
    if name == "plan":
        mode.add_argument("--dry-run", required=True, choices=("true", "false"))
        mode.add_argument("--output", required=True, metavar="DIR")
    if name in ("pull-request", "paths"):
        mode.add_argument("--plan", required=True, metavar="DIR")
    if name == "pull-request":
        mode.add_argument("--github", required=True, metavar="DIR")
    if name == "judge":
        mode.add_argument("--written", required=True, metavar="SHA")
    if name in ("confirm", "refused", "tag", "untagged"):
        mode.add_argument("--told", required=True, metavar="FILE")
    if name in ("pull-request", "confirm", "tag"):
        mode.add_argument("--attempt", required=True, type=int, metavar="N")
    if name in ("pull-request", "confirm"):
        mode.add_argument("--run-url", required=True)
    if name == "tag":
        mode.add_argument("--commit", required=True, metavar="SHA")
    if name in ("refused", "untagged"):
        mode.add_argument("--answer", required=True, metavar="FILE")
    if name in ("judge", "confirm", "refused", "tag"):
        mode.add_argument("--decision", required=True, metavar="FILE")


# --- the notes ------------------------------------------------------------------------
def sections_of(facts, world):
    """(the text of the notes on the versions and the images, why it is not complete).
    FactError."""
    path = lambda name: os.path.join(facts.directory, name)     # noqa: E731
    try:
        changes = notes_command.compare(path("latest.yaml"), facts.repo_path(MANIFEST),
                                        path("charts"), facts.repo)
        sources = notes_command.read_sources(path("upstream.json"))
        platforms = release_notes.read_platforms(path("platforms.json"))
    except (OSError, ValueError, PolicyError) as exc:
        raise FactError("what the notes say about the versions and the images: %s" % exc) from None
    # Without these the notes would say less, and another run would write other ones.
    problems = ["could not check upstream's versions for the notes: %s" % why
                for why in release_notes.unread_sources(changes.moves, sources)]
    problems += ["could not check the architectures of the image %s" % image
                 for image in changes.images if platforms.get(image) is None]
    return notes_command.sections(changes, world.latest, sources, platforms), \
        changes.problems + problems


def _plan(facts, now):
    return cut.decide(facts, now, lambda world: sections_of(facts, world))


def _decide(facts, now, charts):
    return _plan(facts, now) if charts else cut.decide(facts, now)


def _is_on(facts):
    """Whether the switch is on, on the main of the checkout. PolicyError."""
    return load_auto_cut(facts.repo_path(POLICY))


def head_of(facts):
    """The commit of the checkout. FactError."""
    commit = facts.json("head.json").get("commit")
    if not bot_owned.SHA.fullmatch(str(commit)):
        raise FactError("head.json names no commit")
    return commit


def digest(text):
    """The sha256 of ``text``, a file as cut.read_text() gives it, or None."""
    return None if text is None else hashlib.sha256(
        text.encode("utf-8", "surrogateescape")).hexdigest()


def no_tag(version, reasons, kind=None):
    """Why it is red that main has the entry of ``version``, and that nothing tags it."""
    kind = kind or CLUSTER
    return ("main has the entry and the notes of %s, and no tag: %s. When that is over, %s: it makes "
            "only the tag. If %s is not to come out, %s"
            % (version, "; ".join(bot_owned.short(reasons)), kind.again, version, kind.undo))


# --- plan ---------------------------------------------------------------------------------
def shown(version, files):
    """The version, its entry and its notes, for people."""
    releases, notes, _ = (files[path] for path in entry.paths(version))
    start = releases.index("  - version: %s\n" % version)
    text = releases[start:].partition("\n\n")[0]
    return ("## The next release: %s\n\nIts entry in `%s`:\n\n```yaml\n%s\n```\n\nIts notes, "
            "`%s`:\n\n%s\n" % (version, cluster_patches.RELEASES, text, entry.NOTES % version,
                               "\n".join("> " + line for line in notes.splitlines())))


def _next_step(plan, go, dry):
    """The line that says what happens now."""
    step = {cut.WRITE: "opens the release pull request of %s, merges it, and tags the merge",
            cut.TAG: "tags main, which has the entry and the notes of %s already"}.get(plan.action)
    if step is None:
        return {cut.NOTHING: "Nothing is cut: main has nothing that a cluster patch ships.",
                cut.WAIT: "Nothing is cut now.", cut.STOP: "Nothing is cut."}[plan.action] + (
                    " The release bot closes its old release pull request #%d." % plan.pull
                    if go == CLOSE else "")
    step %= plan.version
    if go:
        return "The release bot %s." % step
    return "Nothing is changed. Without this the release bot %s: %s" % (
        step, "this is a dry run" if dry else OFF)


def plan_now(facts, now, dry):
    """(the decision, the Plan, red reasons, lines)."""
    plan, unread = _plan(facts, now), []
    try:
        on, head = _is_on(facts), head_of(facts)
    except (PolicyError, FactError, AttributeError) as exc:
        on, head, unread = False, None, ["could not check: %s" % exc]
    red = plan.red + [why for why in unread if why not in plan.red]
    if plan.mine and not red and (plan.waits or not on):
        red = [no_tag(plan.mine, plan.waits + ([] if on else [OFF]))]
    go = ""
    if on and not dry and not red:
        go = plan.action if plan.action in (cut.WRITE, cut.TAG) else CLOSE if plan.pull else ""
    decision = {"action": cut.STOP if red else plan.action, "go": go, "version": plan.version,
                "image": plan.image, "commit": head,
                "notes": digest(plan.files.get(entry.NOTES % plan.version)),
                "judged": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "waits": [{"why": why, "since": plan.since.get(why)} for why in plan.waits]}
    lines = [] if red else [_next_step(plan, go, dry)]
    if dry:
        lines.append("This is about main as it is now, without the pins that this run would move.")
    lines += ["Waits: %s%s" % (why, cut.since(plan.since.get(why))) for why in plan.waits]
    lines += plan.lines
    return decision, plan, red, lines


def write(path, text):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


# --- the release pull request ----------------------------------------------------------------
def _texts(plan, facts, run_url):
    doc = cluster_patches.load(facts.repo_path(cluster_patches.RELEASES))
    return {"title": cut.title(plan["version"]), "body": cut.body(
        plan["version"], entry.image_release(doc, plan["version"]), run_url)}


def pull_request(plan, github, facts, attempt, run_url, kind=None):
    """(the decision, red reasons, lines). plan: of the job without the key, which ran
    upstream's charts: only what to do and the version count, and the version is one.
    github: the Facts about the bot's branches. FactError, PolicyError, ValueError."""
    kind = kind or CLUSTER
    decision = {"action": "none", "number": None, "head": None, "branch": None,
                "stopAutoMerge": False, "title": None, "body": None, "comment": None,
                "fragment": None}
    if attempt != 1:
        return decision, ["the release bot did not write its release pull request: "
                          + merge.NEW_ATTEMPT], []
    if not kind.is_on(facts):
        return decision, [], ["The release bot writes nothing: %s." % kind.off]
    pulls, branches = bot_branches.read(github)
    if plan["go"] not in (cut.WRITE, CLOSE):
        raise ValueError("the plan asks for no pull request")
    closes, pull, red = plan["go"] == CLOSE, bot_branches.own(pulls), bot_branches.strangers(pulls)
    if not closes:
        if not bot_owned.SHA.fullmatch(str(plan["commit"])):
            raise ValueError("the plan names no commit")
        decision.update(kind.texts(plan, facts, run_url))
    if pull is None:
        if closes:
            return decision, red, ["The bot has no open release pull request."]
        branch, head, left = bot_branches.free(kind.branch, pulls, branches)
        return dict(decision, action="create", branch=branch, head=head), red, left
    decision.update(number=pull["number"], head=pull["head"], branch=pull["branch"])
    others = bot_branches.theirs(pull)
    why = "has work that is not the bot's (%s)" % ", ".join(others) if others else None
    stopped = bot_owned.stops(pull["draft"], pull["labels"], pull["reviews"])
    if closes:
        # with it a person's stop would go, and the next one would have none
        if why or stopped:
            return decision, red, ["#%d stays open: it %s." % (pull["number"], why or
                                                               "was stopped by somebody")]
        return dict(decision, action="close", comment=kind.closing(run_url)), red, []
    if why:
        return decision, red + [
            "#%d %s, so it is not the release bot's any more, %s, or close it, and the next run "
            "opens a new one" % (pull["number"], why, kind.by_hand % plan["version"])], []
    if kind.stops and stopped:
        return decision, red, ["#%d stays as it is: somebody stopped it (%s)"
                               % (pull["number"], ", ".join(stopped))]
    return dict(decision, action="update", stopAutoMerge=pull["autoMerge"]), red, []


# --- judge and confirm --------------------------------------------------------------------------
def pull_facts(facts):
    """The facts about the pull request, of bot-owned-facts.sh."""
    return Facts(os.path.join(facts.directory, "pull"), facts.today, None)


def merged(facts, files):
    """{path: text} of ``files`` in what the merge of the pull request into main gives,
    and the diff to that. FactError, ValueError."""
    theirs, texts = pull_facts(facts), {}
    entries = bot_owned.read_diff(merge.read_text(theirs, "merged-diff"))
    changed = {path for *_, path in entries}
    for path in files:
        if path not in changed:
            # as main has it: files that are made again do not change all three
            texts[path] = cut.read_text(facts.repo_path(path))
            continue
        try:
            texts[path] = merge.read_text(theirs, "merged/" + path)
        except FactError:
            pass        # it is not there: then it is not what the bot writes
    return texts, entries


def _look(facts, pull, written, plan, now, kind, notes=None):
    """merge.Look on the release pull request. notes: the sha256 that its notes have, for a
    ``plan`` that does not know all of them."""
    theirs, unknown = pull_facts(facts), []

    def ask(check, *args):
        found, unread = merge.checked(check, *args)
        unknown.extend(unread)
        return found

    def wrong_files():
        files, path = kind.files(plan, pull["number"]), entry.NOTES % plan.version
        texts, entries = merged(facts, files)
        wrong = cut.wrong_merge(entries, texts, files)
        if notes is not None and digest(texts.get(path)) != notes:
            wrong.append("%s is not the one that was made again before this" % bot_owned.cell(path))
        return wrong + kind.wrong_notes(texts.get(path), files[path])

    others = ask(bot_owned.wrong_pull, pull, kind.branch) + bot_owned.wrong_head(pull, written)
    others += ask(merge.read_commits, theirs, pull)
    others += ask(lambda: bot_owned.wrong_rules(theirs.json("rules.json")))
    others += plan.red
    if plan.action == cut.WRITE:
        others += ask(wrong_files)
    elif not plan.red and plan.action != cut.WAIT:
        others.append("main needs no release pull request now")
    on, unread = merge.checked(kind.cuts, kind.main(facts))
    unknown += unread
    return merge.Look(
        bot_owned.short(others), plan.waits,
        ask(lambda: bot_owned.wrong_checks(theirs.json("checks.json"))) + ask(kind.build, facts, pull),
        ([] if on is True or unread else [kind.cuts_off]) + ask(merge.read_stops, theirs, pull), unknown, [],
        # with the switch off nothing waits for it
        ask(merge.read_forgotten, theirs, pull, now) if on is True else [])


def _gone(plan, said, kind):
    """(red reasons, lines) when the release pull request is not open any more. When a
    person merged it, main has the entry, and no job of this run makes the tag."""
    red = plan.red + ([no_tag(plan.mine, [
        "the release pull request is not open any more, and this run did not merge it"]
        + plan.waits, kind)] if plan.mine else [])
    return red, [said] + ["Waits: " + why for why in plan.waits if not red]


def judge(facts, written, now, kind):
    """(the decision, red reasons, lines)."""
    decision = {"number": None, "head": None, "judged": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "merge": False, "text": None, "version": None, "notes": None}
    try:
        pull = merge.read_pull(pull_facts(facts))
    except FactError as exc:
        return decision, ["could not check the release pull request: %s" % exc], []
    if pull is None:
        red, lines = _gone(kind.decide(facts, now, False), "The bot has no open release pull request.",
                           kind)
        return decision, red, lines
    plan = kind.decide(facts, now, True)
    notes = plan.files.get(entry.NOTES % plan.version)
    if notes and cut.NOT_KNOWN in notes:
        # a part of them is what nobody makes again: the ones that the merge gives count
        texts, _ = merge.checked(merged, facts, [entry.NOTES % plan.version])
        notes = texts[0].get(entry.NOTES % plan.version) if texts else None
    yes, text, red, lines = merge.weigh(pull, _look(facts, pull, written, plan, now, kind), True, kind.again)
    decision.update(number=pull["number"], head=pull["head"], merge=yes, text=text,
                    version=plan.version,
                    notes=digest(notes))
    if yes:
        lines.append("#%d is the release bot's: it wrote every changed line of %s, and would write "
                     "the same today." % (pull["number"], plan.version))
    return decision, red, lines


def confirm(facts, told, now, attempt, run_url, kind):
    """(the decision, red reasons, lines)."""
    plan = kind.decide(facts, now, False)       # no charts here

    def look(pull, told):
        found = _look(facts, pull, told["head"], plan, now, kind, str(told.get("notes")))
        if plan.version not in (None, told.get("version")):
            found.others.append("the next release is %s now, and not %s"
                                % (plan.version, bot_owned.cell(str(told.get("version")))))
        return found

    decision, red, lines = merge.look_again(
        pull_facts(facts), told, now, attempt, kind.branch, look,
        lambda pull, found: merge.weigh(pull, found, True, kind.again),
        lambda pull, told: kind.message(facts, pull, told.get("version"), run_url), believes=False,
        again=kind.again)
    if decision["number"] is None and not red:
        red, lines = _gone(plan, lines[0], kind)
    if merge.checked(kind.cuts, kind.main(facts))[0] is not True or attempt != 1:
        decision["comment"] = None      # then the bot writes nothing at all
    return decision, red, lines


# --- the tag ----------------------------------------------------------------------------------------
def _read_told(path):
    """What `plan` or `judge` decided on. FactError."""
    try:
        with open(path, encoding="utf-8") as fh:
            told = json.load(fh)
        right = isinstance(told["version"], str) and isinstance(told["notes"], str)
        told["judged"] = merge.time_of(told["judged"])
    except (OSError, ValueError, KeyError, TypeError):
        right = False
    if not right:
        raise FactError("the verdict is not in the format of `cut judge`")
    return told


def _not_the_one(facts, plan, told, commit):
    """Why ``commit`` is not one to tag as the release that was judged. commit.json:
    {commit, onMain}; commit/: its files. plan: of main now. FactError."""
    if plan.mine != told["version"]:
        return ["main does not have the entry of %s as the bot wrote it"
                % bot_owned.cell(told["version"])]
    found, wrong = facts.json("commit.json"), []
    if found["commit"] != commit or found["onMain"] is not True:
        wrong.append("%s is not a commit of main" % bot_owned.cell(commit[:7]))
    if plan.action != cut.TAG:
        wrong.append("main changed after the notes were made, so they may miss a change: %s, which "
                     "makes them again" % bot_owned.AGAIN)
    releases, notes, _ = entry.paths(plan.version)
    if digest(cut.read_text(facts.repo_path(notes))) != told["notes"]:
        wrong.append("the notes on main are not the ones that were made again before this")
    for path in (releases, notes):
        text = cut.read_text(os.path.join(facts.directory, "commit", path))
        if text is None or text != cut.read_text(facts.repo_path(path)):
            wrong.append("%s does not have %s as main has it" % (bot_owned.cell(commit[:7]),
                                                                 bot_owned.cell(path)))
    return wrong


def tag(facts, told, commit, now, attempt, kind):
    """(the decision, red reasons, lines)."""
    decision = {"tag": False, "version": None, "commit": commit, "message": ""}
    red, untagged, lines = [], [], []
    try:
        told = _read_told(told)
        version = decision["version"] = told["version"]
        plan = kind.to_tag(facts, now)      # no charts here
        red += plan.red + merge.late(told, now, attempt, kind.again)
        waits = plan.waits + ([] if kind.cuts(kind.main(facts)) else [kind.cuts_off])
        if not plan.red and not plan.waits:
            red += kind.wrong_commit(facts, plan, told, commit)
        mine = kind.mine(facts, plan, version)
        if waits and mine:
            untagged = [no_tag(mine, waits, kind)]
        else:
            lines = ["%s is not tagged: %s" % (version, why) for why in waits]
        decision["tag"] = not red and not waits
    except (FactError, PolicyError, KeyError, TypeError, AttributeError, ValueError) as exc:
        red.append("could not check: %s" % exc)
    if decision["tag"]:
        decision["message"] = kind.tag_message(version)
        lines.append("The bot tags %s at %s. The build of the tag makes the release."
                     % (version, commit[:7]))
    return decision, ["%s is not tagged: %s" % (decision["version"] or "The release", why)
                      for why in red] + untagged, lines


def _untagged(told, answer, kind):
    with open(told, encoding="utf-8") as fh:
        version = json.load(fh)["version"]
    with open(answer, encoding="utf-8", errors="replace") as fh:
        return [no_tag(version, ["GitHub answered %s" % bot_owned.cell(fh.read()[:500])], kind)]


CLUSTER = Kind(
    in_flight.BRANCH, _is_on, OFF, _texts, cut.closing, False,
    "and nothing is cut: merge it and tag %s on main", "cluster", _is_on, OFF, _decide,
    to_tag=cut.decide, files=lambda plan, number: plan.files, wrong_notes=lambda text, made: [],
    build=lambda facts, pull: [], main=lambda facts: facts,
    mine=lambda facts, plan, version: plan.mine, wrong_commit=_not_the_one,
    message=lambda facts, pull, version, run_url: cut.merge_message(pull, version, run_url),
    tag_message=cut.tag_message, again=bot_owned.AGAIN, undo="take its entry and its notes out of main")


def _of_the_plan(args):
    """The exit code of `pull-request` and `paths`."""
    try:
        with open(os.path.join(args.plan, "decision.json"), encoding="utf-8") as fh:
            plan = json.load(fh)
        if args.mode == "paths" or plan["go"] != CLOSE:
            if versions.release_key(plan["version"]) is None:
                raise ValueError("no version")
        if args.mode == "paths":
            print("\n".join(entry.paths(plan["version"])))
            return 0
        decision, red, lines = pull_request(
            plan, Facts(args.github, None, None), Facts(None, None, args.repo), args.attempt,
            args.run_url)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, FactError,
            PolicyError) as exc:
        why = str(exc) if isinstance(exc, FactError) else (
            "cannot read the plan or the open pull requests: %r" % exc)
        error(why)
        if getattr(args, "verdict", None):
            verdict.write(args.verdict, "cluster", [(PULL, [why], [])])
        return 1
    print(json.dumps(decision, indent=1, ensure_ascii=False))
    for reason in red:
        error(reason)
    if args.verdict:
        verdict.write(args.verdict, "cluster", [(PULL, red, lines)])
    return 1 if red else 0


def run(args):
    if args.mode in ("pull-request", "paths"):
        return _of_the_plan(args)
    if args.mode == "plan":
        decision, plan, red, lines = plan_now(Facts(args.facts, args.now.date(), args.repo), args.now,
                                              args.dry_run == "true")
        more = ""
        if decision["action"] in (cut.WRITE, cut.TAG):
            more = "\n" + shown(plan.version, plan.files)
            for path, text in plan.files.items():
                write(os.path.join(args.output, "files", path), text)
        args.decision = os.path.join(args.output, "decision.json")
        return _say(args, TITLE, decision, red, lines, "cluster", more)
    return step(args, CLUSTER)


def _say(args, title, decision, red, lines, track, more=""):
    """Prints and writes what a step decided; its exit code."""
    if decision is not None:
        write(args.decision, json.dumps(decision, indent=1, ensure_ascii=False) + "\n")
    sections = [(title, red, lines)]
    print(verdict.markdown(sections) + more)
    for reason in red:
        error(reason)
    if args.verdict:
        verdict.write(args.verdict, track, sections)
    return 1 if red else 0


def step(args, kind):
    """One of STEPS, for a track; its exit code."""
    title, decision, now = MERGE, None, getattr(args, "now", None)
    facts = Facts(getattr(args, "facts", None), now and now.date(), getattr(args, "repo", None))
    if args.mode == "judge":
        decision, red, lines = judge(facts, args.written, now, kind)
    elif args.mode == "confirm":
        decision, red, lines = confirm(facts, args.told, now, args.attempt, args.run_url, kind)
    elif args.mode == "refused":
        decision, red, lines = merge.refused(
            pull_facts(facts), args.told, args.answer,
            lambda why: bot_owned.waits([why], [], [], True, kind.again))
    elif args.mode == "gone":
        red, lines = _gone(kind.decide(facts, now, False), "Somebody merged the release pull request.", kind)
    elif args.mode == "tag":
        title, (decision, red, lines) = TAG, tag(facts, args.told, args.commit, now, args.attempt, kind)
    else:
        title, red, lines = TAG, _untagged(args.told, args.answer, kind), []
    return _say(args, title, decision, red, lines, kind.track)
