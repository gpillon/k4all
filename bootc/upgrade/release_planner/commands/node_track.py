# SPDX-License-Identifier: GPL-3.0-or-later
"""Makes a node patch: the steps of the node track (k4all#262, k4all#263).

  sources       prints which versions of upstream to fetch, for fetch-upstream.py: of the
                pins of the node image
  plan          --facts DIR --now TIME --event NAME --dry-run BOOL [--one-more BOOL]
                --run-url URL --output DIR
                what the track does now, on the main that is checked out. --one-more: a
                person asked for a node patch also when this quarter has a new OS image.
                Writes into the output directory
                  decision.json     {action, go, merges, version, commit, moves, gone, over,
                                    body, waits, notes, judged}. merges: whether the bot merges the
                                    pull request and tags the merge. commit: main as this saw it.
                                    moves: the build arguments. gone: the change fragments that
                                    the release takes out. over: the cluster patches that it
                                    takes over. notes: the sha256 of the notes
                  files/PATH        the files of the pull request
                and prints the version, the entry and the notes. action:
                  nothing  this quarter has a new OS image already, and nobody asked for
                           one more
                  wait     something is in the way, and nobody has to repair it
                  stop     red: a person is needed
                  write    the pull request is opened, or made again
                  tag      its merge is on main as the bot wrote it: only the tag is missing.
                           With `nodeTrack: node-patch` alone; else it waits for a person
                go: write, tag, or close when the bot's pull request is open and there is
                nothing to do. Empty in a dry run, when it is red, and while the switch
                `nodeTrack` in bootc/upgrade/bump-policy.yaml is `report-only`.
  pull-request  as `cut pull-request`. One that a person stopped stays as it is.
  paths         --plan DIR --repo DIR
                makes the files again from the checkout, all but the notes, and compares:
                the plan is of a job that ran upstream's charts and images. Prints the paths
                that change, one a line. Exit 1 and no path when one is not right.
  judge, confirm, refused, gone, tag, untagged
                as those of `cut`, with `nodeTrack: node-patch` as the switch. What is different:
                the newest build of the branch has to be green, with a fresh install and a hop in
                a VM (pull/build.json). The Fedora packages in the notes stay as they are, when
                they are lists of versions. `judge` takes --event as `plan` does. `tag` looks at
                main right before the merge, --repo, because the merge takes the change fragments
                out: is the merge what the bot would make of that? What came to main after it is
                for the next release. The switch, the entry and the notes are of main now.

All but `sources` and `paths` take --verdict FILE, for the issue command. What stops the track:
a release on its way, a rehearsal, a draft, a release branch or a release pull request of
somebody; a red main; a change of class `minor`; a hold on the version that would move. The
last scheduled run of a quarter is red when something still waits. release_planner/
node_track.py has the facts, of `bootc/upgrade/cut-facts.sh DIR notes node packages`, and
which ones the later steps have. TIME is of this moment, in UTC. Exit 1 when red.
"""

import json
import os

from release_planner import REPO, bot_owned, bumps, cluster_patches, cut, entry, error, fragments
from release_planner import in_flight, node_track, verdict, versions
from release_planner.commands import bot_owned as merge
from release_planner.commands import cut as command
from release_planner.facts import FactError, Facts
from release_planner.manifest_edit import EditError
from release_planner.policy import (POLICY, PinError, PolicyError, load_node_patches, load_node_track,
                                    load_pinned, load_policy)

HELP = "make a node patch: the pull request and the tag of the node track"
TITLE, PULL = "Node track", "Pull request of the node track"
OFF = "`nodeTrack` in `%s` is `report-only` on main now" % POLICY
NOT_CUT = "`nodeTrack` in `%s` is not `node-patch` on main now" % POLICY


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
            mode.add_argument("--one-more", default="false", choices=("true", "false"),
                              help="also when this quarter has a new OS image already")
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
    for name, text in command.STEPS:
        command.add_mode(modes, name, text)
    modes.choices["judge"].add_argument("--event", default="", help="github.event_name of the run")


def _is_on(facts):
    return load_node_track(facts.repo_path(POLICY))


def _texts(plan, facts, run_url):
    return {"title": node_track.title(plan["version"]), "body": plan["body"],
            "fragment": node_track.FRAGMENT}


# --- the merge and the tag ----------------------------------------------------------------
def _cuts(facts):
    return load_node_patches(facts.repo_path(POLICY))


def _decide(facts, now, charts, event="", merged=None, over=None):
    """The cut.Plan, with what the merge takes out too. No packages here: their newest list can be
    another one than an hour ago, and that is no reason against the release."""
    plan, patch = node_track.decide(
        facts, now, event, (lambda world: command.sections_of(facts, world)) if charts else None, False, merged, over)
    gone = {fragments.path_of(number): None for number in patch.gone} if patch else {}
    return plan._replace(files=dict(plan.files, **gone))


def _to_tag(facts, now):
    path, version = node_track.CONTAINERFILE, None
    texts, _ = command.merged(facts, [path, cluster_patches.RELEASES])
    if texts.get(cluster_patches.RELEASES):
        doc = cluster_patches.load_text(texts[cluster_patches.RELEASES])
        version = versions.tool().normalize_version(str(doc["releases"][-1]["version"]))
    return _decide(facts, now, False, merged=texts[path],
                   over=node_track.taken_by(doc, version) if version else ())


def _now(facts):
    """The Facts with main as it is now in the place of the checkout: of `merge` of cut-facts.sh
    for the tag, and before the merge of bot-owned-facts.sh."""
    places = [os.path.join(facts.directory, name) for name in ("now", "pull/main")]
    return Facts(facts.directory, facts.today, next(filter(os.path.isdir, places), places[0]))


def _listed(text):
    """{version: its entry} of a releases.yaml."""
    return {str(row["version"]): row for name in ("releases", "clusterPatches")
            for row in cluster_patches.load_text(text).get(name) or []}


def _mine(facts, plan, version):
    path = _now(facts).repo_path(cluster_patches.RELEASES)
    there = version in _listed(cut.read_text(path) or "") and version not in facts.json("tags.json")
    return version if there else None


def _build(facts, pull):
    return node_track.wrong_build(command.pull_facts(facts).json("build.json"))


def _wrong_commit(facts, plan, told, commit):
    """Why ``commit`` is not the merge to tag as the release that was judged. FactError."""
    found, short = facts.json("the-merge.json"), bot_owned.cell(commit[:7])
    if found["commit"] != commit or not (found["onMain"] is found["follows"] is True):
        return ["%s is not the merge into main that was looked at" % short]
    if plan.action != cut.WRITE or plan.version != told["version"]:
        return ["main before that merge does not give %s, but %s: %s" % (
            bot_owned.cell(told["version"]), plan.version or "no release", "; ".join(plan.lines[:1]))]
    entries = bot_owned.read_diff(merge.read_text(command.pull_facts(facts), "merged-diff"))
    number = next((fragments.number_of(path) for _, _, status, path in entries
                   if status == "A" and fragments.number_of(path)), 0)
    files, path = node_track.of_the_merge(plan, number), entry.NOTES % plan.version
    texts, entries = command.merged(facts, files)
    wrong = cut.wrong_merge(entries, texts, files) + node_track.wrong_images(texts.get(path), files[path])
    if wrong:
        wrong = ["the merge is not what the bot makes of main before it (%s): correct the entry and the notes "
                 "in a pull request and tag that merge by hand, or take the merge out of main again and %s"
                 % ("; ".join(bot_owned.short(wrong)), node_track.AGAIN)]
    if command.digest(texts.get(path)) != told["notes"]:
        wrong.append("its notes are not the ones that were made again before this")
    here = _now(facts)
    then, now = [_listed(text) for text in (
        texts[cluster_patches.RELEASES], cut.read_text(here.repo_path(cluster_patches.RELEASES)))]
    if now.get(plan.version) != then[plan.version] or cut.read_text(here.repo_path(path)) != texts.get(path):
        wrong.append("somebody changed the entry or the notes on main after the merge")
    if set(now) - set(then):
        wrong.append("main lists %s too by now" % bot_owned.cell(", ".join(sorted(set(now) - set(then)))))
    return wrong


def _message(facts, pull, version, run_url):
    builds = merge.checked(command.pull_facts(facts).json, "build.json")[0]
    return node_track.merge_message(pull, version, builds[0]["url"] if builds else None, run_url)


KIND = command.Kind(
    in_flight.BRANCHES["node"], _is_on, OFF, _texts, node_track.closing, True,
    "and it is not written new: when it is good, merge it and tag %s on main", "node", _cuts, NOT_CUT,
    _decide, _to_tag, node_track.of_the_merge, node_track.wrong_images, _build, _now, _mine, _wrong_commit,
    _message, node_track.tag_message, node_track.AGAIN, "take the merge of its pull request out of main again")


# --- plan ---------------------------------------------------------------------------------
def shown(version, files):
    """The version, its entry and its notes, for people."""
    releases, notes = files[cluster_patches.RELEASES], files[entry.NOTES % version]
    return ("## The next node patch: %s\n\nIts entry in `%s`:\n\n```yaml\n%s```\n\nIts notes, `%s`:\n\n%s\n"
            % (version, cluster_patches.RELEASES, releases[releases.index("  - version: %s\n" % version):],
               entry.NOTES % version, "\n".join("> " + line for line in notes.splitlines())))


def _next_step(plan, go, dry, merges):
    """The line that says what happens now."""
    if plan.action == cut.TAG:
        step = "tags the merge of the pull request of %s, which is on main" % plan.version
        return "The release bot %s." % step if go else (
            "Nothing is changed. Without this the release bot %s: this is a dry run" % step)
    if plan.action != cut.WRITE:
        return {cut.NOTHING: "No node patch is prepared.", cut.WAIT: "No node patch is prepared now.",
                cut.STOP: "No node patch is prepared."}[plan.action] + (
                    " The release bot closes its pull request #%d." % plan.pull if go == command.CLOSE else
                    " Its pull request #%d stays as it is." % plan.pull if plan.pull else "")
    step = "%s the pull request of %s, and starts the build of its image" % (
        "writes #%d new," % plan.pull if plan.pull else "opens", plan.version)
    if merges:
        step += ". When that and the checks are green, it merges the pull request and tags the merge"
    return "The release bot %s." % step if go else (
        "Nothing is changed. Without this the release bot %s: %s"
        % (step, "this is a dry run" if dry else OFF))


def plan_now(facts, now, event, dry, run_url, one_more=False):
    """(the decision, the Plan, red reasons, lines)."""
    plan, patch = node_track.decide(facts, now, event, lambda world: command.sections_of(facts, world),
                                    one_more=one_more)
    red = list(plan.red)
    try:
        on, merges, head = _is_on(facts), _cuts(facts), command.head_of(facts)
    except (PolicyError, FactError, AttributeError) as exc:
        on, merges, head = False, False, None
        red += ["could not check: %s" % exc]
    if plan.mine and plan.waits and not red:
        red = [command.no_tag(plan.mine, plan.waits, KIND)]
    go = ""
    if on and not dry and not red:
        go = plan.action if plan.action in (cut.WRITE, cut.TAG) else \
            command.CLOSE if plan.action == cut.NOTHING and plan.pull else ""
    lines = [] if red else [_next_step(plan, go, dry, merges)]
    lines += ["Waits: %s%s" % (why, cut.since(plan.since.get(why))) for why in plan.waits] + plan.lines
    return {"action": cut.STOP if red else plan.action, "go": go, "merges": merges, "version": plan.version,
            "commit": head, "notes": command.digest(plan.files.get(entry.NOTES % plan.version)),
            "judged": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "moves": patch.moves if patch else [],
            "gone": patch.gone if patch else [], "over": list(patch.over) if patch else [],
            "body": node_track.body(patch, plan.lines, run_url, merges) if patch and not red else None,
            "waits": [{"why": why, "since": plan.since.get(why)} for why in plan.waits]}, plan, red, lines


def _plan(args):
    facts = Facts(args.facts, args.now.date(), args.repo)
    decision, plan, red, lines = plan_now(facts, args.now, args.event, args.dry_run == "true", args.run_url,
                                          args.one_more == "true")
    more = ""
    if decision["action"] in (cut.WRITE, cut.TAG):
        more = "\n" + shown(plan.version, plan.files)
    if decision["action"] == cut.WRITE:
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
        plan["moves"], plan["gone"], load_policy(here(POLICY)), load_pinned(here), plan["over"])
    gone = [fragments.path_of(number) for number in plan["gone"]] if not red else []
    red += ["%s is not on main" % path for path in gone if not os.path.isfile(here(path))]
    if not red:
        print("\n".join(sorted(written) + gone))
    return red, None


def run(args):
    if args.mode in dict(command.STEPS):
        kind = KIND
        if args.mode == "judge":    # on the last Monday of a quarter what waits is red
            kind = KIND._replace(decide=lambda *asked: _decide(*asked, event=args.event))
        return command.step(args, kind)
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
