# SPDX-License-Identifier: GPL-3.0-or-later
"""The updates that need the maintainer, each as a pull request that is ready (k4all#396).

  candidate  --today DAY --facts DIR --manifest FILE
             writes the release manifest with all of these updates: what `chart-pins plan
             --new` and chart-facts.sh start from.
  plan       --today DAY --facts DIR --output FILE
             writes {on, checked, red, ships}. on: whether the switch says that the bot
             writes. checked: {group: [the moves that this job looked at]}. red: {component:
             [the reasons of `chart-pins` against its new version]}. ships: {cluster, node:
             the class of the release that brings a change of that class now, or null when
             that is not known}. No more: this job rendered other people's charts, and must
             not write a sentence of a pull request. The job with the bot's key makes those,
             from main.
  decide     --plan FILE --facts DIR --web URL --today DAY --attempt N --output DIR
             [--dry-run] [--verdict FILE]
             prints what the bot does with the pull requests, and writes decision.json:
               {actions: [{action, key, number, head, branch, title, body, fragment, comment,
                           stopAutoMerge}], red}
             action: create, update (its commits and its text), text (only that), close.
             head: what the branch has to be at still, "" for a branch that is not there. red:
             reasons that stop no action, and make the run red after them.
             Without --dry-run red, and no action, when one of the switches `readyUpdates` and
             `updateAnswers` in bootc/upgrade/bump-policy.yaml is off, or in a new attempt
             of an old run. With it the whole texts are printed. --verdict: the red reasons,
             for report-run.sh and the issue of this workflow.
  apply      --today DAY --facts DIR --key GROUP
             moves the pins of the repository's own manifest for one of them.
  choices    --today DAY --facts DIR --web URL
             prints the choices.json of the status page: the links of the three answers.

Which updates: the ones of `bump` that are out of line and on no hold, of the cluster track.
The rules and the texts are in release_planner/ready.py. Facts, in one directory:
upstream.json (watch-facts/upstream.sh), charts/ (chart-facts.sh, for the plan.json of the
candidate), classify-*.json (watch-facts/classify.sh), and pulls.json and branches.json, what
GitHub has of the bot's branches (ready-facts.sh).

Nothing here merges, and no answer of a person is needed to keep it like that.
"""

import datetime
import importlib.util
import json
import os

from release_planner import (REPO, answers, bot_branches, bot_owned, classifier, coupled, error,
                             ready, status_texts, verdict)
from release_planner.commands import bump, cluster_bump
from release_planner.entries import EntryError
from release_planner.facts import FactError, Facts
from release_planner.fragments import CLASSES
from release_planner.holds import HOLDS, load_holds
from release_planner.manifest_edit import EditError, add_step, apply
from release_planner.policy import (MANIFEST, POLICY, PolicyError, load_pinned, load_policy,
                                    load_ready_updates, load_update_answers)

HELP = "prepare the pull requests of the updates that need the maintainer"
TRACK = "ready-updates"
TITLE = "Updates that need the maintainer"
KIND = "bootc/tests/kind/kind-e2e.py"
OFF = "`readyUpdates` in `%s` is not `pull-requests` on main" % POLICY
NO_ANSWERS = ("`updateAnswers` in `%s` is not `merge` on main: the links Later and No in the pull "
              "requests would do nothing" % POLICY)


def add_arguments(parser):
    modes = parser.add_subparsers(dest="mode", required=True)
    for name, text in (("candidate", "the manifest to check the charts of"),
                       ("plan", "which updates, and what is known about them"),
                       ("decide", "what to do with the pull requests"),
                       ("apply", "move the pins of this repository's manifest"),
                       ("choices", "the links of the answers, for the status page")):
        mode = modes.add_parser(name, help=text)
        mode.add_argument("--repo", default=REPO, metavar="DIR",
                          help="the repository with the pins and the policy (default: this one)")
        mode.add_argument("--today", required=True, type=datetime.date.fromisoformat,
                          metavar="YYYY-MM-DD")
        mode.add_argument("--facts", required=True, metavar="DIR")
        if name in ("decide", "choices"):
            mode.add_argument("--web", required=True, metavar="URL",
                              help="the repository on GitHub")
        if name == "candidate":
            mode.add_argument("--manifest", required=True, metavar="FILE")
        if name in ("plan", "decide"):
            mode.add_argument("--output", required=True)
        if name == "decide":
            mode.add_argument("--plan", required=True, metavar="FILE")
            mode.add_argument("--attempt", type=int, default=1, metavar="N",
                              help="which attempt of the workflow run this is")
            mode.add_argument("--dry-run", action="store_true")
            mode.add_argument("--verdict", metavar="FILE", help="also write the verdict there")
        if name == "apply":
            mode.add_argument("--key", required=True, metavar="GROUP")


def _read(path):
    with open(path, encoding="utf-8", newline="") as fh:
        return fh.read()


def _write(path, text):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


# --- the facts -------------------------------------------------------------------------
def _components(repo_path):
    """The components of the release manifest. The build arguments of the image are texts."""
    return {name: spec for name, spec in load_pinned(repo_path).items() if isinstance(spec, dict)}


class World:
    """The repository, and what `bump` says of it: updates, its output; offers, [Offer]; told,
    what gets no pull request; unread, {group} that is not known."""

    def __init__(self, facts):
        self.facts = facts
        self.policy = load_policy(facts.repo_path(POLICY))
        self.components = _components(facts.repo_path)
        self.manifest = _read(facts.repo_path(MANIFEST))
        self.holds = load_holds(facts.repo_path(HOLDS), {entry.name for entry in self.policy})
        self.updates = bump.decide(facts, "upstream.json")
        self.offers, self.told, self.unread = ready.choose(
            self.updates, self.policy, self.components, self.holds, facts.today)

    def moved(self, offer):
        """The text of the manifest with ``offer``. EditError."""
        return _moved(self.manifest, offer, self.components)


def _moved(text, offer, components):
    for name, version in ready.steps(offer, components):
        text = add_step(text, name, version)
    return apply(text, ready.moves(offer))


def _coupled(world, text):
    """The red reasons of `coupled-pins` for the manifest ``text``."""
    import yaml
    old = load_pinned(world.facts.repo_path)
    new = dict(old, **yaml.safe_load(text)["spec"]["components"])
    return coupled.check(world.policy, old, new)[0]


def _kind(facts, components):
    """What the test in kind leaves out: its own program says it. FactError."""
    path = facts.repo_path(KIND)
    try:
        spec = importlib.util.spec_from_file_location("kind_e2e", path)
        program = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(program)
        _, left_out = program.split_components(components)
        return ready.Kind(left_out, dict(program.PODS_NOT_IN_KIND))
    except (OSError, ImportError, AttributeError, SyntaxError) as exc:
        raise FactError("cannot read what %s leaves out: %s" % (KIND, exc)) from None


def _names():
    return {name: list(text) for name, text in status_texts.EN["components"].items()}


# --- plan ---------------------------------------------------------------------------------
def candidate(world):
    """(the manifest with every offer that can be written, {group: what moves})."""
    text, moved = world.manifest, {}
    for offer in world.offers:
        try:
            text = _moved(text, offer, world.components)
            moved[offer.key] = ready.moved(offer)
        except EditError as exc:
            error("%s: %s" % (offer.key, exc))      # `decide` tells it too
    return text, moved


def ships(facts):
    """{class: the class of the release that brings such a change now, or None: not known}. What
    waits on main for a later release takes it along (classifier.py)."""
    node, cluster = (classifier.classify(track, facts) for track in ("node", "cluster"))
    after = "minor" if node["class"] == "minor" else None if node["red"] else "node"
    return {"node": after, "minor": "minor",
            "cluster": after if cluster["waitsFor"] else None if cluster["red"] else "cluster"}


def plan(world):
    """{on, checked, red, ships}, as above."""
    red, checked = {}, candidate(world)[1]
    if checked:
        for name, _, reasons in cluster_bump.chart_checks(world.facts):
            red.setdefault(name, []).extend(reasons)
    return {"on": load_ready_updates(world.facts.repo_path(POLICY)), "checked": checked, "red": red,
            "ships": ships(world.facts)}


# --- decide -------------------------------------------------------------------------------
def _texts(value):
    return isinstance(value, list) and all(isinstance(each, str) for each in value)


def _read_plan(path):
    """What the plan says. FactError."""
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        if not all(map(_texts, [*doc["red"].values(), *doc["checked"].values()])):
            raise ValueError("no lists of texts")
        if set(doc["ships"]) != set(CLASSES) or not set(doc["ships"].values()) <= {None, *CLASSES}:
            raise ValueError("no classes of the next releases")
        return doc
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise FactError("cannot read the plan: %r" % exc) from None


def prepared(world, told_by):
    """([(Offer, what ready.body() needs to know of it)], what is told). told_by: the plan. An
    offer that it did not check is none in this run: main and upstream can change between the two
    jobs."""
    found, told, kind = [], list(world.told), _kind(world.facts, world.components)
    entries = {entry.name: entry for entry in world.policy}
    for offer in world.offers:
        try:
            text = world.moved(offer)
        except EditError as exc:
            told.append((offer.key, "%s: %s" % (ready.title(offer), exc)))
            continue
        if told_by["checked"].get(offer.key) != ready.moved(offer):
            world.unread.add(offer.key)
            told.append((offer.key, "%s: could not check it, because `main` or upstream changed during "
                                    "this run. The next run does" % ready.title(offer)))
            continue
        reasons = [reason for name in ready.touched(offer.updates, world.components)
                   for reason in told_by["red"].get(name, ())]
        klass, why = ready.release_class(offer, world.components, reasons)
        found.append((offer, {
            "class": klass, "why": why, "kind": kind, "names": _names(),
            "ships": told_by["ships"][klass],
            "lasts": {update["name"]: answers.lasts(entries[update["name"]])
                      for update in ready.asking(offer)},
            "needs": ready.needs(offer, world.policy, reasons, _coupled(world, text))}))
    return found, told


def _list(facts, name):
    found = facts.json(name)
    if not isinstance(found, list):
        raise FactError("%s is no list" % name)
    return found


def decide(world, path, web):
    """([the actions, with their texts], lines, the red reasons that stop none of them)."""
    offers, told = prepared(world, _read_plan(path))
    rows = {offer.key: (offer, row) for offer, row in offers}

    def written(offer):
        return {"manifest": world.moved(offer),
                "fragment": ready.fragment(rows[offer.key][1]["class"])}

    pulls = {pull["number"]: pull for pull in _list(world.facts, "pulls.json")}
    found, waiting = ready.decide(
        [(offer, bool(row["needs"])) for offer, row in offers], list(pulls.values()),
        _list(world.facts, "branches.json"), world.unread,
        lambda key: ready.why_gone(key, world.updates, world.policy, world.holds,
                                   world.facts.today, told), written)
    actions, lines = [], [action.line for action in found]
    for action in found:
        doing = {"action": action.action, "key": action.key, "number": action.number,
                 "head": action.head, "branch": action.branch,
                 "comment": action.comment, "stopAutoMerge": action.stop_auto_merge}
        if action.action in ("create", "update", "text"):
            offer, row = rows[action.key]
            pull = pulls.get(action.number)
            checks = bot_owned.states(pull["checks"]) if action.action == "text" else None
            doing.update(title=ready.title(offer), fragment=written(offer)["fragment"],
                         body=ready.body(offer, world.components, row, checks, action.head, web,
                                         world.facts.today, waiting))
            if action.action == "text" and ready.same_text(pull, doing["title"], doing["body"]):
                continue
        if action.action != "leave":
            actions.append(doing)
    lines += ["waits for a place: %s. At most %d are open at a time" % (name, ready.OPEN_AT_MOST)
              for name in waiting]
    lines += ["no pull request for %s" % line for _, line in told]
    return actions, lines, bot_branches.strangers(pulls.values())


def _shown(actions):
    """The complete texts, for a dry run."""
    return "".join("\n## The pull request: %s\n\n%s" % (each["title"], "".join(
        "> %s\n" % line if line else ">\n" for line in each["body"].splitlines()))
        for each in actions if "body" in each)


def apply_one(world, key):
    """Writes the manifest of the repository with the updates of ``key``. EditError."""
    offers = [offer for offer in world.offers if offer.key == key]
    if not offers:
        raise EditError("there is no update of it")
    _write(world.facts.repo_path(MANIFEST), world.moved(offers[0]))


# --- the status page -------------------------------------------------------------------------
def choices(world, web):
    """{item of the status page: {accept, later, no, tests}} for each undecided update. No
    link that does nothing: Later and No only with their switch on."""
    on = load_update_answers(world.facts.repo_path(POLICY))
    pulls = {ready.key_of(pull["branch"]): pull for pull in _list(world.facts, "pulls.json")
             if bot_branches.is_the_bots(pull)}
    groups = {entry.name: entry.group for entry in world.policy}
    found = {}
    for update in world.updates["outOfLine"]:
        if ready.decision(update, world.holds, world.facts.today).held:
            continue
        name, given = update["name"], {}
        if on:
            given.update(ready.answer_links(web, [(name, update["to"])], world.facts.today))
        pull = pulls.get(groups[name])
        if pull and pull["title"].startswith("chore(pins): ") and \
                "%s %s" % (name, update["to"]) in pull["title"][len("chore(pins): "):].split(", "):
            given["accept"] = "%s/pull/%d" % (web, pull["number"])
            given["tests"] = [{"name": check, "conclusion": state} for check, state in
                              bot_owned.states(pull["checks"]).items() if state]
        if given:
            found["update:%s:%s" % (name, update["to"])] = given
    return found


# --- the command ---------------------------------------------------------------------------------
def _decided(args, world):
    """(red reasons, lines, the actions, the red reasons that stop none of them)."""
    red = []
    if not args.dry_run:
        if args.attempt != 1:
            red.append("this is a new attempt of an old run, and those write nothing: start the "
                       "workflow itself again")
        if not load_ready_updates(world.facts.repo_path(POLICY)):
            red.append(OFF)
        elif not load_update_answers(world.facts.repo_path(POLICY)):
            red.append(NO_ANSWERS)
    actions, lines, alarms = decide(world, args.plan, args.web) if not red else ([], [], [])
    return red, lines, actions, alarms


def run(args):
    red, lines, actions, alarms = [], [], [], []
    try:
        world = World(Facts(args.facts, args.today, args.repo))
        if args.mode == "candidate":
            _write(args.manifest, candidate(world)[0])
            return 0
        if args.mode == "apply":
            apply_one(world, args.key)
            return 0
        if args.mode == "choices":
            print(json.dumps(choices(world, args.web), indent=1))
            return 0
        if args.mode == "plan":
            _write(args.output, json.dumps(plan(world), indent=1, ensure_ascii=False) + "\n")
            print("%d updates can get a pull request, %d cannot" % (len(world.offers),
                                                                    len(world.told)))
            return 0
        red, lines, actions, alarms = _decided(args, world)
    except (PolicyError, FactError, EditError, EntryError, KeyError, TypeError, ValueError) as exc:
        red = ["could not check the updates: %s" % (exc if str(exc) else repr(exc))]
    if args.mode != "decide":
        for reason in red:
            error(reason)
        return 1
    if args.dry_run:
        lines.insert(0, "Nothing is changed: this only says what the bot would do.")
    _write(os.path.join(args.output, "decision.json"),
           json.dumps({"actions": actions, "red": alarms}, indent=1, ensure_ascii=False) + "\n")
    sections = [(TITLE, red + alarms, lines)]
    print(verdict.markdown(sections) + (_shown(actions) if args.dry_run else ""))
    if args.verdict:
        verdict.write(args.verdict, TRACK, sections)
    for reason in red + alarms:
        error(reason)
    return 1 if red else 0
