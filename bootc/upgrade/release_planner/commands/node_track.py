# SPDX-License-Identifier: GPL-3.0-or-later
"""Prepares a node patch: the steps of the node track (k4all#262).

  sources       prints which versions of upstream to fetch, for fetch-upstream.py: of the
                pins of the node image
  plan          --facts DIR --now TIME --event NAME --dry-run BOOL --run-url URL
                --output DIR
                what the track does now, on the main that is checked out. Writes into
                the output directory
                  decision.json     {action, go, version, commit, moves, gone, body, waits}.
                                    commit: main as this saw it. moves: the build arguments.
                                    gone: the change fragments that the release takes out
                  files/PATH        the files of the pull request
                and prints the version, the entry and the notes. action:
                  nothing  this quarter has a new OS image already
                  wait     something is in the way, and nobody has to repair it
                  stop     red: a person is needed
                  write    the pull request is opened, or made again
                go: write, or close when the bot's pull request is open and there is
                nothing to do. Empty in a dry run, when it is red, and while the switch
                `nodeTrack` in bootc/upgrade/bump-policy.yaml is not `pull-request`.
  pull-request  as `cut pull-request`. One that a person stopped stays as it is.
  paths         --plan DIR --repo DIR
                makes the files again from the checkout, all but the notes, and compares:
                the plan is of a job that ran upstream's charts and images. Prints the paths
                that change, one a line. Exit 1 and no path when one is not right.

`pull-request` and `plan` take --verdict FILE, for the issue command. What stops the track:
a release on its way, a rehearsal, a draft, a release branch or a release pull request of
somebody; a red main; a change of class `minor`; a hold on the version that would move. The
last scheduled run of a quarter is red when something still waits. release_planner/
node_track.py has the facts, of `bootc/upgrade/cut-facts.sh DIR notes node packages`. TIME is
of this moment, in UTC. Exit 1 when red.
"""

import json
import os

from release_planner import REPO, bumps, cluster_patches, cut, entry, error, fragments
from release_planner import in_flight, node_track, verdict, versions
from release_planner.commands import bot_owned as merge
from release_planner.commands import cut as command
from release_planner.facts import FactError, Facts
from release_planner.manifest_edit import EditError
from release_planner.policy import (POLICY, PinError, PolicyError, load_node_track, load_pinned,
                                    load_policy)

HELP = "prepare a node patch: the pull request of the node track"
TITLE, PULL = "Node track", "Pull request of the node track"
OFF = "`nodeTrack` in `%s` is not `pull-request` on main now" % POLICY


def add_arguments(parser):
    modes = parser.add_subparsers(dest="mode", required=True)
    for name, text in (("sources", "which versions of upstream to fetch"),
                       ("plan", "what the track does now"),
                       ("pull-request", "what to do with its pull request"),
                       ("paths", "check the files of the pull request, and print their paths")):
        mode = modes.add_parser(name, help=text)
        mode.add_argument("--repo", default=REPO, metavar="DIR",
                          help="the checkout of main (default: this one)")
        if name == "plan":
            mode.add_argument("--facts", required=True, metavar="DIR")
            mode.add_argument("--now", required=True, type=merge.time_of,
                              metavar="YYYY-MM-DDTHH:MM:SSZ")
            mode.add_argument("--event", required=True, help="github.event_name of the run")
            mode.add_argument("--dry-run", required=True, choices=("true", "false"))
            mode.add_argument("--output", required=True, metavar="DIR")
        if name in ("pull-request", "paths"):
            mode.add_argument("--plan", required=True, metavar="DIR")
        if name == "pull-request":
            mode.add_argument("--github", required=True, metavar="DIR")
            mode.add_argument("--attempt", required=True, type=int, metavar="N")
        if name in ("plan", "pull-request"):
            mode.add_argument("--run-url", required=True)
            mode.add_argument("--verdict", metavar="FILE",
                              help="also write the verdict there, for the issue command")


def _is_on(facts):
    return load_node_track(facts.repo_path(POLICY))


def _texts(plan, facts, run_url):
    return {"title": node_track.title(plan["version"]), "body": plan["body"],
            "fragment": node_track.FRAGMENT}


KIND = command.Kind(in_flight.BRANCHES["node"], _is_on, OFF, _texts, node_track.closing, True,
                    "and it is not written new: when it is good, merge it and tag %s on main")


# --- plan ---------------------------------------------------------------------------------
def shown(version, files):
    """The version, its entry and its notes, for people."""
    releases, notes = files[cluster_patches.RELEASES], files[entry.NOTES % version]
    return ("## The next node patch: %s\n\nIts entry in `%s`:\n\n```yaml\n%s```\n\nIts notes, `%s`:\n\n%s\n"
            % (version, cluster_patches.RELEASES, releases[releases.index("  - version: %s\n" % version):],
               entry.NOTES % version, "\n".join("> " + line for line in notes.splitlines())))


def _next_step(plan, go, dry):
    """The line that says what happens now."""
    if plan.action != cut.WRITE:
        return {cut.NOTHING: "No node patch is prepared.", cut.WAIT: "No node patch is prepared now.",
                cut.STOP: "No node patch is prepared."}[plan.action] + (
                    " The release bot closes its pull request #%d." % plan.pull if go == command.CLOSE else
                    " Its pull request #%d stays as it is." % plan.pull if plan.pull else "")
    step = "%s the pull request of %s, and starts the build of its image" % (
        "writes #%d new," % plan.pull if plan.pull else "opens", plan.version)
    return "The release bot %s." % step if go else (
        "Nothing is changed. Without this the release bot %s: %s"
        % (step, "this is a dry run" if dry else OFF))


def plan_now(facts, now, event, dry, run_url):
    """(the decision, the Plan, red reasons, lines)."""
    plan, patch = node_track.decide(facts, now, event, lambda world: command.sections_of(facts, world))
    red = list(plan.red)
    try:
        on, head = _is_on(facts), facts.json("head.json")["commit"]
        if len(head) != 40:
            raise FactError("head.json names no commit")
    except (PolicyError, FactError, KeyError, TypeError) as exc:
        on, head = False, None
        red += ["could not check: %s" % exc]
    go = ""
    if on and not dry and not red:
        go = cut.WRITE if plan.action == cut.WRITE else \
            command.CLOSE if plan.action == cut.NOTHING and plan.pull else ""
    lines = [] if red else [_next_step(plan, go, dry)]
    lines += ["Waits: %s%s" % (why, cut.since(plan.since.get(why))) for why in plan.waits] + plan.lines
    return {"action": cut.STOP if red else plan.action, "go": go, "version": plan.version, "commit": head,
            "moves": patch.moves if patch else [], "gone": patch.gone if patch else [],
            "body": node_track.body(patch, plan.lines, run_url) if patch and not red else None,
            "waits": [{"why": why, "since": plan.since.get(why)} for why in plan.waits]}, plan, red, lines


def _plan(args):
    facts = Facts(args.facts, args.now.date(), args.repo)
    decision, plan, red, lines = plan_now(facts, args.now, args.event, args.dry_run == "true", args.run_url)
    more = ""
    if decision["action"] == cut.WRITE:
        more = "\n" + shown(plan.version, plan.files)
        for path, text in plan.files.items():
            command.write(os.path.join(args.output, "files", path), text)
    command.write(os.path.join(args.output, "decision.json"),
                  json.dumps(decision, indent=1, ensure_ascii=False) + "\n")
    print(verdict.markdown([(TITLE, red, lines)]) + more)
    return red, [(TITLE, red, lines)]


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
    return red, [(PULL, red, lines)]


def _paths(args):
    """The red reasons; with none, the paths are printed."""
    plan, root = _read_plan(args.plan), os.path.join(args.plan, "files")
    here = lambda path: os.path.join(args.repo, path)       # noqa: E731
    written = {os.path.relpath(os.path.join(folder, name), root):
               cut.read_text(os.path.join(folder, name))
               for folder, _, names in os.walk(root) for name in names}
    red = node_track.wrong_plan(
        {path: cut.read_text(here(path)) for path in node_track.SOURCES}, written, plan["version"],
        plan["moves"], plan["gone"], load_policy(here(POLICY)), load_pinned(here))
    gone = [fragments.path_of(number) for number in plan["gone"]] if not red else []
    red += ["%s is not on main" % path for path in gone if not os.path.isfile(here(path))]
    if not red:
        print("\n".join(sorted(written) + gone))
    return red, None


def run(args):
    if args.mode == "sources":
        try:
            facts = Facts(None, None, args.repo)
            found = bumps.sources_to_fetch(node_track.entries(facts), load_pinned(facts.repo_path))
        except (PolicyError, PinError) as exc:
            error(str(exc))
            return 1
        print(json.dumps({"sources": found}, indent=1))
        return 0
    try:
        red, sections = {"plan": _plan, "pull-request": _pull_request, "paths": _paths}[args.mode](args)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, FactError, PolicyError, PinError,
            EditError) as exc:
        why = str(exc) if isinstance(exc, (FactError, EditError)) else \
            "cannot read the plan or the open pull requests: %r" % exc
        red, sections = [why], [(PULL, [why], [])]
    for reason in red:
        error(reason)
    if getattr(args, "verdict", None) and sections:
        verdict.write(args.verdict, "node", sections)
    return 1 if red else 0
