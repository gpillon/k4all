# SPDX-License-Identifier: GPL-3.0-or-later
"""The bump of the cluster track: the release manifest with its in-line
updates applied, and the text of the pull request.

  names      --take-now NAMES
             are these components that the track can take? Exit 1 when not.
  candidate  --today DAY --facts DIR --manifest FILE
             writes the manifest with every update that the track may move:
             what `chart-pins plan --new` and chart-facts.sh start from.
  decide     --today DAY --facts DIR --output DIR --run-url URL [--verdict FILE]
             writes into the output directory
               bump.json          {title, body, moves, red}: title and body
                                  are null when nothing moves, red says that
                                  the verdict is red
               k4all-release.yaml the manifest, when something moves
             and prints the report in Markdown.
  apply      --bump DIR [--verdict FILE]
             moves the pins of the repository's own manifest as the bump.json
             in DIR says. DIR comes from a job that ran other people's code:
             the moves must be ones that a bump can make, and the result the
             k4all-release.yaml in DIR, byte for byte. Otherwise the manifest
             stays as it is, and red.

All of them take --take-now NAMES, the input `take_now` of the workflow: "hangar,
cellar". Then only these components move, and for them alone a version may be younger
than 7 days (release_planner/take_now.py). Empty is the run of every second Monday.

Facts of `candidate` and `decide`, in one directory: upstream.json
(watch-facts/upstream.sh), last-runs-watch.json (watch-facts/last-runs.sh),
take-now.json with take-now/ (take-now-facts.sh), and charts/, with the plan.json of
`chart-pins plan` for the candidate and the charts and manifests of chart-facts.sh.

What moves: the in-line groups of `bump`, whole. Never a pin of the node
image, and only the version text of the release manifest changes. Left to a
human, so red: an update that the policy marks `byHand`, and a group with a
chart or manifest that `chart-pins check` refuses. Red too: what could not be
checked, and a watch that has not run for 8 days. Red does not stop the other
updates. What is out of line, held or too young does not move either, and is
not red: the report and the pull request list it with the same lines. So is a
component that an open pull request has because a person asked for it.
The new manifest must pass the `coupled-pins` check, or there is no decision.
Exit 1 when red. Without bump.json there is no decision, and nobody may open,
update or close a pull request.
"""

import datetime
import json
import os

from release_planner import REPO, cluster_track, coupled, error, last_runs, take_now, verdict
from release_planner.commands import bump, chart_pins
from release_planner.entries import EntryError
from release_planner.facts import FactError, Facts
from release_planner.holds import HOLDS, load_holds
from release_planner.manifest_edit import EditError, apply
from release_planner.policy import (MANIFEST, POLICY, PolicyError, load_components, load_pinned,
                                    load_policy)

HELP = "apply the in-line updates and write the pull request of the cluster track"
TITLE = "Cluster track"


def add_arguments(parser):
    modes = parser.add_subparsers(dest="mode", required=True)
    mode = modes.add_parser("names", help="can the track take these components")
    mode.add_argument("--repo", default=REPO, metavar="DIR",
                      help="the repository with the policy (default: this one)")
    _add_take_now(mode)
    for name, text in (("candidate", "the manifest to check the charts of"),
                       ("decide", "the manifest and the pull request")):
        mode = modes.add_parser(name, help=text)
        mode.add_argument("--today", required=True, type=datetime.date.fromisoformat,
                          metavar="YYYY-MM-DD")
        mode.add_argument("--facts", required=True, metavar="DIR")
        mode.add_argument("--repo", default=REPO, metavar="DIR",
                          help="the repository with the pins and the policy (default: this one)")
        _add_take_now(mode)
        if name == "candidate":
            mode.add_argument("--manifest", required=True, metavar="FILE")
        else:
            mode.add_argument("--output", required=True, metavar="DIR")
            mode.add_argument("--run-url", required=True)
            _add_verdict(mode)
    mode = modes.add_parser("apply", help="move the pins of this repository's manifest")
    mode.add_argument("--bump", required=True, metavar="DIR", help="what `decide` wrote")
    mode.add_argument("--repo", default=REPO, metavar="DIR",
                      help="the repository whose manifest changes (default: this one)")
    _add_take_now(mode)
    _add_verdict(mode)


def _add_take_now(mode):
    mode.add_argument("--take-now", default="", metavar="NAMES",
                      help="only these components, also when their version is younger than 7 days")


def _add_verdict(mode):
    mode.add_argument("--verdict", metavar="FILE",
                      help="also write the verdict there, for the issue command")


def _read(path):
    with open(path, encoding="utf-8", newline="") as fh:
        return fh.read()


def _manifest(facts, groups):
    return apply(_read(facts.repo_path(MANIFEST)), cluster_track.moves(groups))


def _check_coupled(facts, text):
    """The `coupled-pins` check on the new manifest. Whole groups moved, so
    red means that the editor or the policy is wrong: EditError."""
    import yaml
    old = load_pinned(facts.repo_path)
    new = dict(old, **yaml.safe_load(text)["spec"]["components"])
    red, _, _ = coupled.check(load_policy(facts.repo_path(POLICY)), old, new)
    if red:
        raise EditError("; ".join(red))


def _write(path, text):
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def chart_checks(facts):
    """[(component, version, red reasons)] of the changed charts and
    manifests."""
    plan, checks = facts.json("charts/plan.json"), []
    renders = {render["id"]: render for render in plan["renders"]}
    for change in plan["changes"]:
        [(_, red, _)] = chart_pins.sections_of(
            dict(plan, changes=[change]), os.path.join(facts.directory, "charts"))
        new = renders[change["new"]]
        checks.append((new["component"], new["version"], red))
    return checks


def _asked(facts, text):
    """The components that the input `take_now` names. AskedError, PolicyError."""
    return take_now.names(text, load_policy(facts.repo_path(POLICY)))


def _choose_asked(facts, updates, asked):
    """(groups, red reasons, lines) of take_now.choose(). Without the holds nobody knows what
    may move: EntryError."""
    names = {entry.name for entry in load_policy(facts.repo_path(POLICY))}
    return take_now.choose(updates, asked, load_holds(facts.repo_path(HOLDS), names), facts.today)


def _held_back(facts, updates):
    """(what does not move, a line when the holds cannot be read). The latter
    is the watch's red reason, and changes nothing here."""
    names = {entry.name for entry in load_policy(facts.repo_path(POLICY))}
    holds, lines = [], []
    try:
        holds = load_holds(facts.repo_path(HOLDS), names)
    except EntryError as exc:
        lines = ["could not check the holds: %s" % exc]
    return cluster_track.held_back(updates, holds, facts.today), lines


def _decide(facts, output, run_url, asked):
    """(red reasons, lines), with the files written. asked: the components of `take_now`."""
    policy = load_policy(facts.repo_path(POLICY))
    updates = bump.decide(facts, "upstream.json", asked)
    there = take_now.open_ones(facts, policy, load_components(facts.repo_path(MANIFEST)))
    unchecked = take_now.errors(updates, asked, policy) if asked else updates["errors"]
    red = ["could not check the updates of %(name)s: %(error)s" % each for each in unchecked]
    if asked:
        take_now.forgets(asked, there)
        groups, left, held = _choose_asked(facts, updates, asked)
        elsewhere, unread = [], []
    else:
        groups, left = cluster_track.choose(updates)
        groups, elsewhere = take_now.without(groups, there)
        held, unread = _held_back(facts, updates)
        held = elsewhere + held
    if groups:
        groups, refused = cluster_track.without_red_charts(groups, chart_checks(facts))
        left += refused
    red += left
    try:
        late, lines = last_runs.check("watch", facts)
    except FactError as exc:
        late, lines = ["could not check the last run of the watch: %s" % exc], []
    red += late

    doc = {"title": None, "body": None, "moves": cluster_track.moves(groups), "red": bool(red)}
    if elsewhere and not groups:
        doc["closing"] = take_now.CLOSED % ", #".join(map(str, sorted(set(there.values()))))
    if groups:
        manifest = _manifest(facts, groups)
        _check_coupled(facts, manifest)
        _write(os.path.join(output, os.path.basename(MANIFEST)), manifest)
        names = [each["name"] for each in unchecked]
        if asked:
            doc.update(title=take_now.title(groups),
                       body=take_now.body(groups, left + held, names, run_url))
        else:
            doc.update(title=cluster_track.title(groups),
                       body=cluster_track.body(groups, left, held, names, run_url))
        lines.insert(0, "Moves: %s" % doc["title"].partition(": ")[2])
        lines[1:1] = take_now.ages(groups) if asked else []
        lines += ["%(pin)s: %(from)s → %(to)s" % move for move in doc["moves"]]
    else:
        lines.insert(0, "No pin moves.")
    lines += [("Asked for, and not taken: " if asked else "Does not move: ") + line
              for line in held] + unread
    _write(os.path.join(output, "bump.json"), json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    return red, lines


def _apply(repo, directory, text_of_names):
    """The red reasons; with none, the manifest of ``repo`` is the new one. text_of_names: the
    input `take_now`: then no pin of another component may move."""
    manifest = os.path.join(repo, MANIFEST)
    try:
        moves = json.loads(_read(os.path.join(directory, "bump.json")))["moves"]
        policy = load_policy(os.path.join(repo, POLICY))
        asked = take_now.names(text_of_names, policy)
        red = cluster_track.wrong_moves(
            moves, [entry for entry in policy if not asked or entry.name in asked],
            load_pinned(lambda path: os.path.join(repo, path)))
        text = None if red else apply(_read(manifest), moves)
        if not red and text != _read(os.path.join(directory, os.path.basename(MANIFEST))):
            red = ["the new manifest is not main's with the moves of bump.json and nothing else"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError,
            PolicyError, EditError, take_now.AskedError) as exc:
        red = ["%s: %s" % (type(exc).__name__, exc)]
    if not red:
        _write(manifest, text)
    return ["did not take the bump: " + reason for reason in red]


def run(args):
    if args.mode == "apply":
        red = _apply(args.repo, args.bump, args.take_now)
        for reason in red:
            error(reason)
        if args.verdict:
            verdict.write(args.verdict, "cluster", [(TITLE, red, [])])
        return 1 if red else 0
    if args.mode == "names":
        try:
            asked = _asked(Facts(None, None, args.repo), args.take_now)
        except (take_now.AskedError, PolicyError) as exc:
            print(verdict.markdown([(TITLE, [str(exc)], [])]))
            error(str(exc))
            return 1
        print("A person asked for %s." % ", ".join(asked) if asked else
              "Nobody asked for a component.")
        return 0
    facts = Facts(args.facts, args.today, args.repo)
    if args.mode == "candidate":
        asked = _asked(facts, args.take_now)
        updates = bump.decide(facts, "upstream.json", asked)
        groups = (_choose_asked(facts, updates, asked) if asked else
                  cluster_track.choose(updates))[0]
        _write(args.manifest, _manifest(facts, groups))
        return 0
    try:
        red, lines = _decide(facts, args.output, args.run_url, _asked(facts, args.take_now))
    except (PolicyError, FactError, EditError, EntryError) as exc:
        red, lines = ["could not make the bump: %s" % exc], []
    except take_now.AskedError as exc:
        red, lines = [str(exc)], []
    sections = [(TITLE, red, lines)]
    print(verdict.markdown(sections))
    if args.verdict:
        verdict.write(args.verdict, "cluster", sections)
    return 1 if red else 0
