# SPDX-License-Identifier: GPL-3.0-or-later
"""The updates that need the maintainer, each as a pull request that is ready (k4all#396).

  candidate  --today DAY --facts DIR --manifest FILE
             writes the release manifest with all of these updates: what `chart-pins plan
             --new` and chart-facts.sh start from.
  plan       --today DAY --facts DIR --output FILE
             writes which updates get a pull request and what is known about them, as JSON:
             data and no text, because this job rendered other people's charts.
  decide     --plan FILE --facts DIR --web URL --today DAY --attempt N --output DIR
             [--dry-run]
             prints what the bot does with the pull requests, and writes decision.json:
               {actions: [{action, key, number, head, branch, title, body, fragment, comment,
                           stopAutoMerge}]}
             action: create, update (its commits and its text), text (only that), close.
             Without --dry-run red, and no action, when one of the switches `readyUpdates` and
             `updateAnswers` in bootc/upgrade/bump-policy.yaml is off, or in a new attempt
             of an old run. With it the whole texts are printed.
  apply      --plan FILE --key GROUP
             moves the pins of the repository's own manifest for one of them.
  choices    --today DAY --facts DIR --web URL
             prints the choices.json of the status page: the links of the three answers.

Which updates: the ones of `bump` that are out of line and on no hold, of the cluster track.
The rules and the texts are in release_planner/ready.py. Facts, in one directory:
upstream.json (watch-facts/upstream.sh), charts/ (chart-facts.sh, for the plan.json of the
candidate), and pulls.json, the open pull requests of the bot's branches (ready-facts.sh).

Nothing here merges, and no answer of a person is needed to keep it like that.
"""

import datetime
import importlib.util
import json
import os
import re

from release_planner import REPO, bot_owned, coupled, error, ready, status_texts, verdict
from release_planner.commands import bump, cluster_bump
from release_planner.entries import EntryError
from release_planner.facts import FactError, Facts
from release_planner.holds import HOLDS, Hold, load_holds
from release_planner.manifest_edit import EditError, add_step, apply
from release_planner.policy import (MANIFEST, POLICY, PolicyError, load_pinned, load_policy,
                                    load_ready_updates, load_update_answers)

HELP = "prepare the pull requests of the updates that need the maintainer"
TITLE = "Updates that need the maintainer"
KIND = "bootc/tests/kind/kind-e2e.py"
OFF = "`readyUpdates` in `%s` is not `pull-requests` on main" % POLICY
NO_ANSWERS = ("`updateAnswers` in `%s` is not `merge` on main: the links Later and No in the pull "
              "requests would do nothing" % POLICY)
KEY = re.compile(r"[a-z0-9-]+")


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
        if name != "apply":
            mode.add_argument("--today", required=True, type=datetime.date.fromisoformat,
                              metavar="YYYY-MM-DD")
            mode.add_argument("--facts", required=True, metavar="DIR")
        if name in ("decide", "choices"):
            mode.add_argument("--web", required=True, metavar="URL",
                              help="the repository on GitHub")
        if name in ("decide", "apply"):
            mode.add_argument("--plan", required=True, metavar="FILE")
        if name == "candidate":
            mode.add_argument("--manifest", required=True, metavar="FILE")
        if name in ("plan", "decide"):
            mode.add_argument("--output", required=True)
        if name == "decide":
            mode.add_argument("--attempt", type=int, default=1, metavar="N",
                              help="which attempt of the workflow run this is")
            mode.add_argument("--dry-run", action="store_true")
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
    """The repository, and what `bump` says of it."""

    def __init__(self, facts):
        self.facts = facts
        self.policy = load_policy(facts.repo_path(POLICY))
        self.components = _components(facts.repo_path)
        self.manifest = _read(facts.repo_path(MANIFEST))
        self.holds = load_holds(facts.repo_path(HOLDS), {entry.name for entry in self.policy})

    def offers(self):
        """(the output of `bump`, [Offer], what is told, {group} that is not known)."""
        updates = bump.decide(self.facts, "upstream.json")
        return (updates,) + ready.choose(updates, self.policy, self.components, self.holds,
                                         self.facts.today)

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
        return {"left_out": left_out, "pods": dict(program.PODS_NOT_IN_KIND)}
    except (OSError, ImportError, AttributeError, SyntaxError) as exc:
        raise FactError("cannot read what %s leaves out: %s" % (KIND, exc)) from None


def _names():
    return {name: list(text) for name, text in status_texts.EN["components"].items()}


# --- plan ---------------------------------------------------------------------------------
def candidate(world):
    """The manifest with every offer that can be written."""
    text = world.manifest
    for offer in world.offers()[1]:
        try:
            text = _moved(text, offer, world.components)
        except EditError as exc:
            error("%s: %s" % (offer.key, exc))      # `plan` tells it too
    return text


def plan(world):
    """{on, offers, told, unread, gone}: data for `decide`, which writes the texts. on:
    whether the switch says that the bot writes."""
    updates, offers, told, unread = world.offers()
    red = {}
    if offers:
        for name, _, reasons in cluster_bump.chart_checks(world.facts):
            red.setdefault(name, []).extend(reasons)
    rows, kind = [], _kind(world.facts, world.components)
    for offer in offers:
        try:
            text = world.moved(offer)
        except EditError as exc:
            told.append((offer.key, "%s: %s" % (ready.title(offer), exc)))
            continue
        reasons = [reason for name in ready.touched(offer.updates, world.components)
                   for reason in red.get(name, ())]
        klass, why = ready.release_class(offer, world.components, reasons)
        rows.append({
            "key": offer.key, "updates": offer.updates,
            "ended": [[update["name"], dict(hold._asdict(), expires=str(hold.expires))]
                      for update, hold in offer.ended],
            "class": klass, "why": why, "kind": kind, "names": _names(),
            "needs": ready.needs(offer, world.policy, reasons, _coupled(world, text))})
    groups = {entry.group for entry in world.policy}
    return {
        "on": load_ready_updates(world.facts.repo_path(POLICY)),
        "offers": rows, "told": told, "unread": sorted(unread),
        "gone": {group: ready.why_gone(group, updates, world.policy, world.holds,
                                       world.facts.today, told) for group in sorted(groups)}}


# --- decide -------------------------------------------------------------------------------
def _offer(row):
    """The Offer that a row of the plan has."""
    by_name = {update["name"]: update for update in row["updates"]}
    return ready.Offer(row["key"], row["updates"], [
        (by_name[name], Hold(**dict(hold, expires=datetime.date.fromisoformat(hold["expires"]))))
        for name, hold in row["ended"]])


def _read_plan(path):
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        for row in doc["offers"]:
            if not KEY.fullmatch(row["key"]) or row["class"] not in ready.CLASSES:
                raise ValueError("no update has this name or class")
        return doc, [(_offer(row), row) for row in doc["offers"]]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise FactError("cannot read the plan: %r" % exc) from None


def _pulls(facts):
    pulls = facts.json("pulls.json")
    if not isinstance(pulls, list):
        raise FactError("pulls.json is no list")
    return pulls


def decide(world, path, web):
    """([the actions, with their texts], lines)."""
    doc, offers = _read_plan(path)
    rows = {offer.key: (offer, row) for offer, row in offers}
    for offer, _ in offers:
        wrong = ready.wrong_moves(offer, world.policy, world.components)
        if wrong:
            raise FactError("did not take the plan: %s" % "; ".join(wrong))

    def written(offer):
        return {"manifest": world.moved(offer),
                "fragment": ready.fragment(rows[offer.key][1]["class"])}

    pulls = {pull["number"]: pull for pull in _pulls(world.facts)}
    found, waiting = ready.decide(
        [(offer, bool(row["needs"])) for offer, row in offers], list(pulls.values()),
        set(doc["unread"]),
        lambda key: doc["gone"].get(key, "no update has this name any more"), written)
    actions, lines = [], [action.line for action in found]
    for action in found:
        doing = {"action": action.action, "key": action.key, "number": action.number,
                 "head": action.head, "branch": ready.PREFIX + action.key,
                 "comment": action.comment, "stopAutoMerge": action.stop_auto_merge}
        if action.action in ("create", "update", "text"):
            offer, row = rows[action.key]
            pull = pulls.get(action.number)
            checks = bot_owned.states(pull["checks"]) if action.action == "text" else None
            doing.update(title=ready.title(offer), fragment=written(offer)["fragment"],
                         body=ready.body(offer, world.components, dict(
                             row, kind=ready.Kind(**row["kind"])), checks, action.head, web,
                             world.facts.today, waiting))
            if action.action == "text" and ready.same_text(pull, doing["title"], doing["body"]):
                continue
        if action.action != "leave":
            actions.append(doing)
    lines += ["waits for a place: %s. At most %d are open at a time" % (name, ready.OPEN_AT_MOST)
              for name in waiting]
    lines += ["no pull request for %s" % line for _, line in doc["told"]]
    return actions, lines


def _shown(actions):
    """The complete texts, for a dry run."""
    return "".join("\n## The pull request: %s\n\n%s" % (each["title"], "".join(
        "> %s\n" % line if line else ">\n" for line in each["body"].splitlines()))
        for each in actions if "body" in each)


def apply_one(repo, path, key):
    """Writes the manifest of ``repo`` with the updates of ``key``."""
    facts = Facts(None, None, repo)
    policy, components = load_policy(facts.repo_path(POLICY)), _components(facts.repo_path)
    [offer] = [offer for offer, _ in _read_plan(path)[1] if offer.key == key]
    wrong = ready.wrong_moves(offer, policy, components)
    if wrong:
        raise FactError("did not take the plan: %s" % "; ".join(wrong))
    manifest = facts.repo_path(MANIFEST)
    _write(manifest, _moved(_read(manifest), offer, components))


# --- the status page -------------------------------------------------------------------------
def choices(world, web):
    """{item of the status page: {accept, later, no, tests}} for each undecided update. No
    link that does nothing: Later and No only with their switch on."""
    updates = world.offers()[0]
    answers = load_update_answers(world.facts.repo_path(POLICY))
    pulls = {pull["branch"]: pull for pull in _pulls(world.facts)
             if pull["author"] == ready.classifier.RELEASE_BOT}
    groups = {entry.name: entry.group for entry in world.policy}
    found = {}
    for update in updates["outOfLine"]:
        if ready.decision(update, world.holds, world.facts.today).held:
            continue
        name, given = update["name"], {}
        if answers:
            given.update(ready.answer_links(web, [(name, update["to"])], world.facts.today))
        pull = pulls.get(ready.PREFIX + groups[name])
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
    """(red reasons, lines, the actions)."""
    red = []
    if not args.dry_run:
        if args.attempt != 1:
            red.append("this is a new attempt of an old run, and those write nothing: start the "
                       "workflow itself again")
        if not load_ready_updates(world.facts.repo_path(POLICY)):
            red.append(OFF)
        elif not load_update_answers(world.facts.repo_path(POLICY)):
            red.append(NO_ANSWERS)
    actions, lines = decide(world, args.plan, args.web) if not red else ([], [])
    return red, lines, actions


def run(args):
    if args.mode == "apply":
        try:
            apply_one(args.repo, args.plan, args.key)
        except (PolicyError, FactError, EditError, OSError, ValueError) as exc:
            error("cannot move the pins of %s: %s" % (args.key, exc))
            return 1
        return 0
    red, lines, actions = [], [], []
    try:
        world = World(Facts(args.facts, args.today, args.repo))
        if args.mode == "candidate":
            _write(args.manifest, candidate(world))
            return 0
        if args.mode == "choices":
            print(json.dumps(choices(world, args.web), indent=1))
            return 0
        if args.mode == "plan":
            doc = plan(world)
            _write(args.output, json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
            print("%d updates get a pull request, %d do not" % (len(doc["offers"]),
                                                                len(doc["told"])))
            return 0
        red, lines, actions = _decided(args, world)
    except (PolicyError, FactError, EditError, EntryError, KeyError, TypeError, ValueError) as exc:
        red = ["could not check the updates: %s" % (exc if str(exc) else repr(exc))]
    if args.mode != "decide":
        for reason in red:
            error(reason)
        return 1
    if args.dry_run:
        lines.insert(0, "Nothing is changed: this only says what the bot would do.")
    _write(os.path.join(args.output, "decision.json"),
           json.dumps({"actions": actions}, indent=1, ensure_ascii=False) + "\n")
    print(verdict.markdown([(TITLE, red, lines)]) + (_shown(actions) if args.dry_run else ""))
    for reason in red:
        error(reason)
    return 1 if red else 0
