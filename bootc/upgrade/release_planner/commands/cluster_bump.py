# SPDX-License-Identifier: GPL-3.0-or-later
"""The bump of the cluster track: the release manifest with its in-line
updates applied, and the text of the pull request.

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

Facts, in one directory: upstream.json (watch-facts/upstream.sh),
last-runs-watch.json (watch-facts/last-runs.sh), and charts/, with the
plan.json of `chart-pins plan` for the candidate and the charts of
chart-facts.sh.

What moves: the in-line groups of `bump`, whole. Never a pin of the node
image, and only the version text of the release manifest changes. Left to a
human, so red: an update that the policy marks `byHand`, and a group with a
chart that `chart-pins check` refuses. Red too: what could not be checked, and
a watch that has not run for 8 days. Red does not stop the other updates.
The new manifest must pass the `coupled-pins`
check, or there is no decision. Exit 1 when red. Without bump.json there is no decision, and nobody may open,
update or close a pull request.
"""

import datetime
import json
import os

from release_planner import REPO, cluster_track, coupled, last_runs, verdict
from release_planner.commands import bump, chart_pins
from release_planner.facts import FactError, Facts
from release_planner.manifest_edit import EditError, apply
from release_planner.policy import MANIFEST, POLICY, PolicyError, load_pinned, load_policy

HELP = "apply the in-line updates and write the pull request of the cluster track"
TITLE = "Cluster track"


def add_arguments(parser):
    modes = parser.add_subparsers(dest="mode", required=True)
    for name, text in (("candidate", "the manifest to check the charts of"),
                       ("decide", "the manifest and the pull request")):
        mode = modes.add_parser(name, help=text)
        mode.add_argument("--today", required=True, type=datetime.date.fromisoformat,
                          metavar="YYYY-MM-DD")
        mode.add_argument("--facts", required=True, metavar="DIR")
        mode.add_argument("--repo", default=REPO, metavar="DIR",
                          help="the repository with the pins and the policy (default: this one)")
        if name == "candidate":
            mode.add_argument("--manifest", required=True, metavar="FILE")
        else:
            mode.add_argument("--output", required=True, metavar="DIR")
            mode.add_argument("--run-url", required=True)
            mode.add_argument("--verdict", metavar="FILE",
                              help="also write the verdict there, for the issue command")


def _manifest(facts, groups):
    with open(facts.repo_path(MANIFEST), encoding="utf-8", newline="") as fh:
        return apply(fh.read(), cluster_track.moves(groups))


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


def _chart_checks(facts):
    """[(component, version, red reasons)] of the changed charts."""
    plan, checks = facts.json("charts/plan.json"), []
    renders = {render["id"]: render for render in plan["renders"]}
    for change in plan["changes"]:
        [(_, red, _)] = chart_pins.sections_of(
            dict(plan, changes=[change]), os.path.join(facts.directory, "charts"))
        new = renders[change["new"]]
        checks.append((new["component"], new["version"], red))
    return checks


def _decide(facts, output, run_url):
    """(red reasons, lines), with the files written."""
    updates = bump.decide(facts, "upstream.json")
    red = ["could not check the updates of %(name)s: %(error)s" % error
           for error in updates["errors"]]
    groups, left = cluster_track.choose(updates)
    if groups:
        groups, refused = cluster_track.without_red_charts(groups, _chart_checks(facts))
        left += refused
    red += left
    try:
        late, lines = last_runs.check("watch", facts)
    except FactError as exc:
        late, lines = ["could not check the last run of the watch: %s" % exc], []
    red += late

    doc = {"title": None, "body": None, "moves": cluster_track.moves(groups), "red": bool(red)}
    if groups:
        manifest = _manifest(facts, groups)
        _check_coupled(facts, manifest)
        _write(os.path.join(output, os.path.basename(MANIFEST)), manifest)
        doc.update(title=cluster_track.title(groups), body=cluster_track.body(
            groups, left, [error["name"] for error in updates["errors"]], run_url))
        lines.insert(0, "Moves: %s" % doc["title"].partition(": ")[2])
        lines += ["%(pin)s: %(from)s → %(to)s" % move for move in doc["moves"]]
    else:
        lines.insert(0, "No pin moves.")
    _write(os.path.join(output, "bump.json"), json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    return red, lines


def run(args):
    facts = Facts(args.facts, args.today, args.repo)
    if args.mode == "candidate":
        groups, _ = cluster_track.choose(bump.decide(facts, "upstream.json"))
        _write(args.manifest, _manifest(facts, groups))
        return 0
    try:
        red, lines = _decide(facts, args.output, args.run_url)
    except (PolicyError, FactError, EditError) as exc:
        red, lines = ["could not make the bump: %s" % exc], []
    sections = [(TITLE, red, lines)]
    print(verdict.markdown(sections))
    if args.verdict:
        verdict.write(args.verdict, "cluster", sections)
    return 1 if red else 0
