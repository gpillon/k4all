# SPDX-License-Identifier: GPL-3.0-or-later
"""Cuts a cluster patch: the steps of the cluster track after its bump (k4all#257).

  plan          --facts DIR --now TIME --dry-run BOOL --run-url URL --output DIR
                what the track does now, on the main that is checked out. Writes into
                the output directory
                  decision.json     {action, go, version, image, commit, tree, judged,
                                    waits, title, body}. waits: [{why, since}], what a
                                    cut waits for and since when (null: not known), for
                                    whoever shows it: it can be there for long, and is
                                    never red
                  files/PATH        the files of the release pull request
                and prints the version, the entry and the notes. action:
                  nothing  main has nothing that a cluster patch ships
                  wait     something is in the way, and nobody has to repair it
                  stop     red: a person is needed
                  write    main does not have the files yet
                  tag      it has them, byte for byte: only the tag is missing
                go: the action when the jobs that write have to go on with it, else
                empty: in a dry run, and while the switch `autoCut` in
                bootc/upgrade/bump-policy.yaml is not `cluster-patch`.
  pull-request  --plan DIR < the open pull requests of the bot's branch
                prints {action, number, head, branch, stopAutoMerge, title, body}:
                create, update, or leave, when the work of somebody else is in it
                (then exit 1). The format on stdin is the one of open_pulls in
                bootc/upgrade/bot-lib.sh.
  paths         --plan DIR
                prints the files of the release pull request, one a line.
  judge         --facts DIR --now TIME --written SHA --decision FILE
                may the bot merge the release pull request? In a job without the bot's
                key, once the checks ended: it makes the files again from main as it
                is now, and compares what the merge would give.
  confirm       --facts DIR --now TIME --told FILE --attempt N --run-url URL
                --decision FILE
                the same again, right before the merge, in the job with the key. It
                has no charts there: main must be the one that `judge` saw, and of the
                notes it only knows that they are the ones of that verdict.
  refused       GitHub did not merge it: as `bot-owned refused`.
  tag           --facts DIR --now TIME --told FILE --commit SHA --attempt N
                --decision FILE
                may the commit be tagged? The same questions once more, on main after
                the merge. told: the decision of `plan` or `judge`. The files of the
                commit must be the ones that were judged. Decision: {tag, version,
                commit, message}
  untagged      --told FILE --answer FILE
                GitHub did not make the tag that `tag` (told) said: its answer.

All but `paths` take --verdict FILE, for the issue command. release_planner/
cut.py has the facts, of bootc/upgrade/cut-facts.sh. TIME is of this moment, in UTC.

Exit 1 when red. A release that is on its way is not red in the days that it
normally takes. Everything that cannot be read is red, and nothing is cut.
"""

import json
import os
import sys

from release_planner import REPO, bot_owned, classifier, cluster_patches, cut, entry, error
from release_planner import in_flight, ladder, release_notes, verdict, versions
from release_planner.commands import bot_owned as merge
from release_planner.commands import bot_pull_request
from release_planner.commands import release_notes as notes_command
from release_planner.facts import FactError, Facts
from release_planner.policy import MANIFEST, POLICY, PolicyError, load_auto_cut

HELP = "cut a cluster patch: the release pull request and the tag of the cluster track"
TITLE = "Release of the cluster track"
PULL, MERGE, TAG = ("Release pull request", "Merge of the release pull request",
                    "Tag of the release")
OFF = ("`autoCut` in `%s` is not `cluster-patch` on main now" % POLICY)


def add_arguments(parser):
    modes = parser.add_subparsers(dest="mode", required=True)
    for name, text in (("plan", "what the track does now"),
                       ("pull-request", "what to do with the release pull request"),
                       ("paths", "the files of the release pull request"),
                       ("judge", "may the bot merge it"),
                       ("confirm", "the same again, right before the merge"),
                       ("refused", "GitHub did not merge it"),
                       ("tag", "may the commit be tagged"),
                       ("untagged", "GitHub did not make the tag")):
        mode = modes.add_parser(name, help=text)
        if name != "paths":
            mode.add_argument("--verdict", metavar="FILE",
                              help="also write the verdict there, for the issue command")
        if name not in ("pull-request", "paths", "untagged"):
            mode.add_argument("--facts", required=True, metavar="DIR")
        if name in ("plan", "judge", "confirm", "tag"):
            mode.add_argument("--now", required=True, type=merge.time_of,
                              metavar="YYYY-MM-DDTHH:MM:SSZ")
            mode.add_argument("--repo", default=REPO, metavar="DIR",
                              help="the checkout of main (default: this one)")
        if name == "plan":
            mode.add_argument("--dry-run", required=True, choices=("true", "false"))
            mode.add_argument("--output", required=True, metavar="DIR")
        if name in ("pull-request", "paths"):
            mode.add_argument("--plan", required=True, metavar="DIR")
        if name == "judge":
            mode.add_argument("--written", required=True, metavar="SHA")
        if name in ("confirm", "refused", "tag", "untagged"):
            mode.add_argument("--told", required=True, metavar="FILE")
        if name in ("confirm", "tag"):
            mode.add_argument("--attempt", required=True, type=int, metavar="N")
        if name in ("plan", "confirm"):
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


def _head(facts):
    """{commit, tree} of the checkout. FactError."""
    head = facts.json("head.json")
    if not all(bot_owned.SHA.fullmatch(str(head.get(key))) for key in ("commit", "tree")):
        raise FactError("head.json names no commit")
    return head


# --- plan ---------------------------------------------------------------------------------
def shown(version, files):
    """The version, its entry and its notes, for people."""
    releases, notes, _ = (files[path] for path in entry.paths(version))
    start = releases.index("  - version: %s\n" % version)
    text = releases[start:].partition("\n\n")[0]
    return ("## The next release: %s\n\nIts entry in `%s`:\n\n```yaml\n%s\n```\n\nIts notes, "
            "`%s`:\n\n%s\n" % (version, cluster_patches.RELEASES, text, entry.NOTES % version,
                               "\n".join("> " + line for line in notes.splitlines())))


def _next_step(plan, cuts, dry):
    """The line that says what happens now."""
    step = {cut.WRITE: "opens the release pull request of %s, merges it, and tags the merge",
            cut.TAG: "tags main, which has the entry and the notes of %s already"}.get(plan.action)
    if step is None:
        return {cut.NOTHING: "Nothing is cut: main has nothing that a cluster patch ships.",
                cut.WAIT: "Nothing is cut now.", cut.STOP: "Nothing is cut."}[plan.action]
    step %= plan.version
    if cuts:
        return "The release bot %s." % step
    return "Nothing is changed. Without this the release bot %s: %s" % (
        step, "this is a dry run" if dry else OFF)


def plan_now(facts, now, dry):
    """(the decision, the Plan, red reasons, lines)."""
    plan, unread = _plan(facts, now), []
    try:
        on = load_auto_cut(facts.repo_path(POLICY))
        head = _head(facts)
    except (PolicyError, FactError, AttributeError) as exc:
        on, head, unread = False, {}, ["could not check: %s" % exc]
    red = plan.red + [why for why in unread if why not in plan.red]
    cuts = on and not dry and not red and plan.action in (cut.WRITE, cut.TAG)
    decision = {"action": cut.STOP if red else plan.action, "go": plan.action if cuts else "",
                "version": plan.version,
                "image": plan.image, "commit": head.get("commit"),
                "tree": head.get("tree"), "judged": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "waits": [{"why": why, "since": plan.since.get(why)} for why in plan.waits]}
    lines = [] if red else [_next_step(plan, cuts, dry)]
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
def pull_request(plan, pulls):
    """(the decision, red reasons). pulls: the open ones of the bot's branch."""
    decision = {"action": "create", "number": None, "head": None, "branch": in_flight.BRANCH,
                "stopAutoMerge": False, "title": plan["title"], "body": plan["body"]}
    if not pulls:
        return decision, []
    pull = pulls[0]
    decision.update(number=pull["number"], head=pull["head"])
    who = pull["author"]
    others = [commit["sha"][:7] for commit in pull["commits"]
              if bot_pull_request.is_somebodys(commit)]
    if who != classifier.RELEASE_BOT:
        why = "was opened by %s" % bot_owned.cell(who)
    elif others:
        why = "has work that is not the bot's (%s)" % ", ".join(others)
    else:
        decision.update(action="update", stopAutoMerge=pull["autoMerge"])
        return decision, []
    decision["action"] = "leave"
    return decision, ["#%d %s, so it is not the release bot's any more, and nothing is cut: merge "
                      "it and tag %s on main, or close it, and the next run opens a new one"
                      % (pull["number"], why, plan["version"])]


# --- judge and confirm --------------------------------------------------------------------------
def _pull_facts(facts):
    """The facts about the pull request, of bot-owned-facts.sh."""
    return Facts(os.path.join(facts.directory, "pull"), facts.today, None)


def _merged(facts, files, only=None):
    """bot_owned reasons: the merge of the pull request into main gives not these files."""
    theirs, texts = _pull_facts(facts), {}
    entries = bot_owned.read_diff(merge.read_text(theirs, "merged-diff"))
    changed = {path for *_, path in entries}
    for path in only or files:
        if path not in changed:
            # as main has it: files that are made again do not change all three
            texts[path] = cut.read_text(facts.repo_path(path))
            continue
        try:
            texts[path] = merge.read_text(theirs, "merged/" + path)
        except FactError:
            pass        # it is not there: then it is not what the bot writes
    return cut.wrong_merge(entries, texts, files, only)


def _main_moved(facts, tree):
    """Why the merge into main would give something else than what was looked at. tree:
    what it has to give, or None."""
    merged = _pull_facts(facts).json("merged.json")
    if merged["main"] == _head(facts)["commit"] and tree in (None, merged["tree"]):
        return []
    return ["main changed while the run looked: start the cluster track again"]


def _look(facts, pull, written, plan, only=None, tree=None):
    """merge.Look on the release pull request. only: the files that are compared. tree: what
    its merge into main has to give."""
    theirs, unknown = _pull_facts(facts), []

    def ask(check, *args):
        found, unread = merge.checked(check, *args)
        unknown.extend(unread)
        return found

    others = ask(bot_owned.wrong_pull, pull, in_flight.BRANCH) + bot_owned.wrong_head(pull, written)
    others += ask(merge.read_commits, theirs, pull)
    others += ask(lambda: bot_owned.wrong_rules(theirs.json("rules.json")))
    others += plan.red
    if plan.action == cut.WRITE:
        others += ask(_merged, facts, plan.files, only)
        others += ask(_main_moved, facts, tree)
    elif not plan.red and plan.action != cut.WAIT:
        others.append("main needs no release pull request now")
    on, unread = merge.checked(load_auto_cut, facts.repo_path(POLICY))
    unknown += unread
    off = [] if on is True or unread else [OFF]
    return merge.Look(
        bot_owned.short(others), plan.waits,
        ask(lambda: bot_owned.wrong_checks(theirs.json("checks.json"))),
        off + ask(merge.read_stops, theirs, pull), unknown, [])


def judge(facts, written, now):
    """(the decision, red reasons, lines)."""
    decision = {"number": None, "head": None, "judged": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "merge": False, "text": None, "version": None, "tree": None}
    theirs = _pull_facts(facts)
    try:
        pull = merge.read_pull(theirs)
    except FactError as exc:
        return decision, ["could not check the release pull request: %s" % exc], []
    if pull is None:
        return decision, [], ["The bot has no open release pull request."]
    plan = _plan(facts, now)
    yes, text, red, lines = merge.weigh(pull, _look(facts, pull, written, plan), True)
    merged, unread = merge.checked(lambda: theirs.json("merged.json")["tree"])
    decision.update(number=pull["number"], head=pull["head"], merge=yes and not unread, text=text,
                    version=plan.version, tree=merged or None)
    if yes:
        lines.append("#%d is the release bot's: it wrote every changed line of %s, and would write "
                     "the same today." % (pull["number"], plan.version))
    return decision, red, lines


def confirm(facts, told, now, attempt, run_url):
    """(the decision, red reasons, lines)."""
    def look(pull, told):
        plan = cut.decide(facts, now, lambda world: ("", []))   # no charts here
        others = [cluster_patches.RELEASES, ladder.DOCS]
        found = _look(facts, pull, told["head"], plan, others, told["tree"])
        if plan.version not in (None, told["version"]):
            found.others.append("the next release is %s now, and not %s"
                                % (plan.version, bot_owned.cell(str(told["version"]))))
        return found

    return merge.look_again(
        _pull_facts(facts), told, now, attempt, in_flight.BRANCH, look,
        lambda pull, found: merge.weigh(pull, found, True),
        lambda pull, told: cut.merge_message(pull, told["version"], run_url))


# --- the tag ----------------------------------------------------------------------------------------
def _read_told(path):
    """What `plan` or `judge` decided on. FactError."""
    try:
        with open(path, encoding="utf-8") as fh:
            told = json.load(fh)
        right = isinstance(told["version"], str) and bot_owned.SHA.fullmatch(told["tree"])
        told["judged"] = merge.time_of(told["judged"])
    except (OSError, ValueError, KeyError, TypeError):
        right = False
    if not right:
        raise FactError("the verdict is not in the format of `cut judge`")
    return told


def _not_the_one(facts, told, commit):
    """Why ``commit`` is not what was judged. commit.json: {commit, tree, onMain}."""
    found, wrong = facts.json("commit.json"), []
    if found["commit"] != commit or found["onMain"] is not True:
        wrong.append("%s is not a commit of main" % commit[:7])
    if found["tree"] != told["tree"]:
        wrong.append("main changed between the verdict and the merge, so the notes of %s may miss a "
                     "change: start the cluster track again, which makes them again when they do"
                     % told["version"])
    return wrong


def tag(facts, told, commit, now, attempt):
    """(the decision, red reasons, lines)."""
    decision = {"tag": False, "version": None, "commit": commit, "message": ""}
    red, lines = [], []
    try:
        told = _read_told(told)
        version = decision["version"] = told["version"]
        world = cut.read_world(facts, now)
        red, waits, _ = cut.stands_in_the_way(facts, world)
        red += merge.late(told, now, attempt) + _not_the_one(facts, told, commit)
        if not load_auto_cut(facts.repo_path(POLICY)):
            waits.append(OFF)
        if world.mine != version and not waits:
            red.append("main does not have the entry of %s as the bot wrote it" % version)
        if world.mine == version:
            red += cut.wrong_version(world, version, entry.image_release(world.doc, version),
                                     world.doc)
        lines = ["%s is not tagged: %s" % (version, why) for why in waits]
        decision["tag"] = not red and not waits
    except (FactError, PolicyError, KeyError, TypeError, ValueError) as exc:
        red.append("could not check: %s" % exc)
    if decision["tag"]:
        decision["message"] = cut.tag_message(version)
        lines.append("The bot tags %s at %s. The build of the tag makes the release."
                     % (version, commit[:7]))
    return decision, ["%s is not tagged: %s" % (decision["version"] or "The release", why)
                      for why in red], lines


def _untagged(told, answer):
    with open(told, encoding="utf-8") as fh:
        version = json.load(fh)["version"]
    with open(answer, encoding="utf-8", errors="replace") as fh:
        return ["%s is not tagged: GitHub answered %s. main has its entry and its notes: start the "
                "cluster track again" % (version, bot_owned.cell(fh.read()[:500]))]


def _of_the_plan(args):
    """The exit code of `pull-request` and `paths`."""
    try:
        with open(os.path.join(args.plan, "decision.json"), encoding="utf-8") as fh:
            plan = json.load(fh)
        if versions.release_key(plan["version"]) is None:
            raise ValueError("no version")
        if args.mode == "paths":
            print("\n".join(entry.paths(plan["version"])))
            return 0
        decision, red = pull_request(plan, json.load(sys.stdin))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        error("cannot read the plan or the open pull requests: %r" % exc)
        return 1
    print(json.dumps(decision, indent=1, ensure_ascii=False))
    for reason in red:
        error(reason)
    if args.verdict:
        verdict.write(args.verdict, "cluster", [(PULL, red, [])])
    return 1 if red else 0


def run(args):
    if args.mode in ("pull-request", "paths"):
        return _of_the_plan(args)
    title, decision, more = TITLE, None, ""
    now = getattr(args, "now", None)
    facts = Facts(getattr(args, "facts", None), now and now.date(), getattr(args, "repo", None))
    if args.mode == "plan":
        decision, plan, red, lines = plan_now(facts, now, args.dry_run == "true")
        if decision["action"] in (cut.WRITE, cut.TAG):
            decision.update(title=cut.title(plan.version),
                            body=cut.body(plan.version, plan.image, args.run_url))
            more = "\n" + shown(plan.version, plan.files)
            for path, text in plan.files.items():
                write(os.path.join(args.output, "files", path), text)
        args.decision = os.path.join(args.output, "decision.json")
    elif args.mode == "judge":
        title, (decision, red, lines) = MERGE, judge(facts, args.written, now)
    elif args.mode == "confirm":
        title, (decision, red, lines) = MERGE, confirm(facts, args.told, now, args.attempt,
                                                       args.run_url)
    elif args.mode == "refused":
        title, (decision, red, lines) = MERGE, merge.refused(_pull_facts(facts), args.told,
                                                             args.answer)
    elif args.mode == "tag":
        title, (decision, red, lines) = TAG, tag(facts, args.told, args.commit, now, args.attempt)
    else:
        title, red, lines = TAG, _untagged(args.told, args.answer), []
    if decision is not None:
        write(args.decision, json.dumps(decision, indent=1, ensure_ascii=False) + "\n")
    sections = [(title, red, lines)]
    print(verdict.markdown(sections) + more)
    for reason in red:
        error(reason)
    if args.verdict:
        verdict.write(args.verdict, "cluster", sections)
    return 1 if red else 0
