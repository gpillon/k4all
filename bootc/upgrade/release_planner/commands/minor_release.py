# SPDX-License-Identifier: GPL-3.0-or-later
"""Prepares the pull request of a minor release (k4all#265). A person merges it, tags the merge,
and promotes the release: no mode here does one of the three.

  due           --event NAME --facts DIR
                whether this run has something to look at: `true` for a start by hand, and for one
                of the clock when Kubernetes or Fedora is near its end of life, as the watch warns.
                Facts: eol-kubernetes.json, eol-fedora.json
  plan          --facts DIR --now TIME --event NAME --dry-run BOOL --run-url URL --output DIR
                what the bot does now, on the main that is checked out. Writes into the directory
                  decision.json   {action, go, version, commit, moves, gone, left, body}. commit: main as
                                  this saw it. moves: the build arguments. gone: the change fragments that the
                                  release takes out. left: what the bot did not make, with the reasons
                  files/PATH      the files of the pull request
                and prints the version, the entry and the notes. action: nothing, wait, stop (red) or
                write. go: write, or close when the bot's pull request is open and there is no minor to
                prepare. Empty in a dry run, when it is red, and while the switch `minorRelease` in
                bootc/upgrade/bump-policy.yaml is `report-only`.
  pull-request  as `cut pull-request`. One that a person stopped stays as it is.
  paths         --plan DIR --repo DIR
                as `node-track paths`: makes the files again from the checkout, all but the notes, and
                compares. Prints the paths that change, one a line.
  tests         --build FILE --version VERSION --output FILE
                after the build of the branch: is it green, with a fresh install and a hop in VMs? Then
                it writes the list of the lab runs for its image, each the inputs of lab.yaml. FILE of
                --build is of bootc/upgrade/build-facts.sh.

All but `due` and `paths` take --verdict FILE, for the issue command. release_planner/minor_release.py
has the rules, and the facts of `bootc/upgrade/cut-facts.sh DIR notes node minor`. TIME is of this
moment, in UTC. Exit 1 when red.
"""

import json
import os

from release_planner import REPO, acceptances, cluster_patches, cut, entry, error, fragments, in_flight
from release_planner import minor_release, node_track, verdict, versions
from release_planner.commands import bot_owned as merge
from release_planner.commands import cut as command
from release_planner.entries import EntryError
from release_planner.facts import FactError, Facts
from release_planner.manifest_edit import EditError
from release_planner.policy import POLICY, PinError, PolicyError, load_minor_release
from release_planner.watch_checks import eol

HELP = "prepare the pull request of a minor, which a person merges, tags and promotes"
TITLE, PULL, TESTS = "Minor release", "Pull request of the minor", "Tests of the minor"
TRACK = "minor-release"         # of the issue
OFF = "`minorRelease` in `%s` is `report-only` on main now" % POLICY


def add_arguments(parser):
    modes = parser.add_subparsers(dest="mode", required=True)
    for name, text in (("due", "whether this run has something to look at"),
                       ("plan", "what the bot does now"),
                       ("pull-request", "what to do with its pull request"),
                       ("paths", "check the files of the pull request, and print their paths"),
                       ("tests", "which lab runs its image gets")):
        mode = modes.add_parser(name, help=text)
        mode.add_argument("--repo", default=REPO, metavar="DIR", help="the checkout of main (default: this one)")
        if name in ("due", "plan"):
            mode.add_argument("--facts", required=True, metavar="DIR")
            mode.add_argument("--event", required=True, help="github.event_name of the run")
            mode.add_argument("--now", required=True, type=merge.time_of, metavar="YYYY-MM-DDTHH:MM:SSZ")
        if name == "plan":
            mode.add_argument("--dry-run", required=True, choices=("true", "false"))
        if name in ("plan", "tests"):
            mode.add_argument("--output", required=True, metavar="PATH")
        if name in ("pull-request", "paths"):
            mode.add_argument("--plan", required=True, metavar="DIR")
        if name == "pull-request":
            mode.add_argument("--github", required=True, metavar="DIR")
            mode.add_argument("--attempt", required=True, type=int, metavar="N")
        if name == "tests":
            mode.add_argument("--build", required=True, metavar="FILE")
            mode.add_argument("--version", required=True)
        if name in ("plan", "pull-request"):
            mode.add_argument("--run-url", required=True)
        if name in ("plan", "pull-request", "tests"):
            mode.add_argument("--verdict", metavar="FILE", help="also write the verdict there, for the issue command")


def _is_on(facts):
    return load_minor_release(facts.repo_path(POLICY))


def _texts(plan, facts, run_url):
    return {"title": minor_release.title(plan["version"]), "body": plan["body"], "fragment": minor_release.FRAGMENT}


# What `cut pull-request` has to know. The rest of a Kind is about the merge and the tag, which a minor
# never gets from the bot: `cuts` says no, and nothing else is there.
KIND = command.Kind(**dict(
    dict.fromkeys(command.Kind._fields), branch=in_flight.BRANCHES["minor"], is_on=_is_on, off=OFF, texts=_texts,
    closing=minor_release.closing, stops=True, track="minor", cuts=lambda facts: False,
    by_hand="and it is not written new: when it is good, merge it and tag %s on main"))


# --- plan ---------------------------------------------------------------------------------
def _next_step(plan, go, dry):
    """The line that says what happens now."""
    if plan.action != cut.WRITE:
        return "No minor is prepared%s.%s" % (
            " now" if plan.action == cut.WAIT else "",
            " The release bot closes its pull request #%d." % plan.pull if go == command.CLOSE else "")
    step = "%s the pull request of %s, starts the build of its image, and then the lab. A person merges it and tags it" % (
        "writes #%d new," % plan.pull if plan.pull else "opens", plan.version)
    return "The release bot %s." % step if go else "Nothing is changed. Without this the release bot %s: %s" % (
        step, "this is a dry run" if dry else OFF)


def _plan(args):
    facts, dry = Facts(args.facts, args.now.date(), args.repo), args.dry_run == "true"
    plan, patch, left = minor_release.decide(facts, args.now, args.event,
                                             lambda world: command.sections_of(facts, world))
    red = list(plan.red)
    try:
        on, head = _is_on(facts), command.head_of(facts) if plan.action != cut.NOTHING or plan.pull else None
    except (PolicyError, FactError, AttributeError) as exc:
        on, head = False, None
        red.append("could not check: %s" % exc)
    go = ""
    if on and not dry and not red:
        go = plan.action if plan.action == cut.WRITE else \
            command.CLOSE if plan.action == cut.NOTHING and plan.pull and args.event != "schedule" else ""
    body = None
    if patch and not red:
        doc = cluster_patches.load(facts.repo_path(cluster_patches.RELEASES))
        body = minor_release.body(patch, node_track._row(doc, patch.previous), left, plan.lines, args.run_url)
        for path, text in plan.files.items():
            command.write(os.path.join(args.output, "files", path), text)
    command.write(os.path.join(args.output, "decision.json"), json.dumps({
        "action": cut.STOP if red else plan.action, "go": go, "version": plan.version, "commit": head,
        "moves": patch.moves if patch else [], "gone": patch.gone if patch else [], "left": left, "body": body},
        indent=1, ensure_ascii=False) + "\n")
    lines = [] if red else [_next_step(plan, go, dry)]
    lines += ["Waits: %s%s" % (why, cut.since(plan.since.get(why))) for why in plan.waits]
    lines += ["Not made: %s" % why for why in left] + plan.lines
    more = ""
    if body:
        releases, notes = plan.files[cluster_patches.RELEASES], plan.files[entry.NOTES % plan.version]
        more = "\n## The next minor: %s\n\nIts entry in `%s`:\n\n```yaml\n%s```\n\nIts notes, `%s`:\n\n%s\n" % (
            plan.version, cluster_patches.RELEASES, releases[releases.index("  - version: %s\n" % plan.version):],
            entry.NOTES % plan.version, "\n".join("> " + line for line in notes.splitlines()))
    print(verdict.markdown([(TITLE, red, lines)]) + more)
    # A run of the clock does not look at the tests of an open one: they can be red, and its issue stays.
    unseen = ["the tests of #%d" % plan.pull] if plan.pull and args.event == "schedule" else []
    return red, [(TITLE, red, lines)], unseen


# --- the pull request ------------------------------------------------------------------------
def _read_plan(directory):
    """decision.json of `plan`. ValueError."""
    with open(os.path.join(directory, "decision.json"), encoding="utf-8") as fh:
        plan = json.load(fh)
    if plan["go"] != command.CLOSE and versions.release_key(plan["version"]) is None:
        raise ValueError("no version")
    return plan


def _pull_request(args):
    decision, red, lines = command.pull_request(
        _read_plan(args.plan), Facts(args.github, None, None), Facts(None, None, args.repo), args.attempt,
        args.run_url, KIND)
    print(json.dumps(decision, indent=1, ensure_ascii=False))
    return red, [(PULL, red, lines)], []


def _paths(args):
    """The red reasons; with none, the paths are printed."""
    plan, root = _read_plan(args.plan), os.path.join(args.plan, "files")
    here = lambda path: os.path.join(args.repo, path)       # noqa: E731
    written = {os.path.relpath(os.path.join(folder, name), root): cut.read_text(os.path.join(folder, name))
               for folder, _, names in os.walk(root) for name in names}
    red = minor_release.wrong_plan({path: cut.read_text(here(path)) for path in minor_release.SOURCES}, written,
                                   plan["version"], plan["moves"], plan["gone"],
                                   acceptances.load_acceptances(here(minor_release.ACCEPTANCES)))
    gone = [fragments.path_of(number) for number in plan["gone"]] if not red else []
    red += ["%s is not on main" % path for path in gone if not os.path.isfile(here(path))]
    if not red:
        print("\n".join(sorted(written) + gone))
    return red, None, []


# --- its tests -------------------------------------------------------------------------------
def _tests(args):
    if versions.release_key(args.version) is None:
        raise ValueError("no version")
    with open(args.build, encoding="utf-8") as fh:
        red = node_track.wrong_build(json.load(fh))
    runs, cannot = minor_release.lab_tests(lambda path: os.path.join(args.repo, path), args.version, "this image")
    command.write(args.output, json.dumps([] if red else runs) + "\n")
    lines = [] if red else ["The lab runs %s" % minor_release.lab_gate.title_of(each) for each in runs] + cannot
    print(verdict.markdown([(TESTS, red, lines)]))
    return red, [(TESTS, red, lines)], []


def run(args):
    if args.mode == "due":
        try:
            due = args.event != "schedule" or bool(eol.warned(Facts(args.facts, args.now.date(), args.repo)))
        except FactError as exc:
            error("could not check the end of life: %s" % exc)
            return 1
        print(str(due).lower())
        return 0
    try:
        red, sections, unseen = {"plan": _plan, "pull-request": _pull_request, "paths": _paths, "tests": _tests}[args.mode](args)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, FactError, PolicyError, PinError,
            EditError, EntryError) as exc:
        why = str(exc) if isinstance(exc, (FactError, EditError, EntryError)) else \
            "cannot read the plan, the build or the open pull requests: %r" % exc
        red, sections, unseen = [why], [(TESTS if args.mode == "tests" else PULL, [why], [])], []
    for reason in red:
        error(reason)
    if getattr(args, "verdict", None) and sections:
        verdict.write(args.verdict, TRACK, sections, unseen=unseen)
    return 1 if red else 0
