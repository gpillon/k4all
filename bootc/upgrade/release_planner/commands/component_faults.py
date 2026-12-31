# SPDX-License-Identifier: GPL-3.0-or-later
"""The known faults inside the images of the components, and the updates that take them
away (release_planner/component_faults.py). For bootc/upgrade/component-faults.sh, with one
directory for everything:

  prepare --today YYYY-MM-DD --dir DIR [--repo DIR]
          reads DIR/upstream.json (fetch-upstream.py) and writes, for the release manifest
          as it is (`current`) and for the one with the updates of today (`in-line`,
          `out-of-line`, `not-yet`: the lists of `bump`), DIR/SET/manifest.yaml and
          DIR/SET/plan.json: the plan is what chart-facts.sh takes. And DIR/updates.json.
  images  --dir DIR [--repo DIR]
          writes DIR/images.json, and prints every image of all of them, one a line.
  report  --dir DIR
          reads DIR/scans.jsonl, {"image", "faults": [{id, aliases, package, severity,
          exploited}]} a line, and prints the report in Markdown. An image without a line
          could not be looked at.

A report is never red: exit 1 only when there is none.
"""

import datetime
import json
import os

from release_planner import REPO, component_faults, error
from release_planner.chart_pins_plan import PlanError, component_pins, plan, yaml_documents
from release_planner.commands import bump
from release_planner.commands.chart_pins import objects_of
from release_planner.component_faults import CURRENT, SETS
from release_planner.entries import EntryError
from release_planner.facts import FactError, Facts, read_file
from release_planner.holds import HOLDS, decision, load_holds
from release_planner.policy import POLICY, PinError, PolicyError, load_policy

HELP = "print which updates of components take known faults out of their images"
MANIFEST = "bootc/overlay/usr/local/share/k4all-release.yaml"


def add_arguments(parser):
    modes = parser.add_subparsers(dest="mode", required=True)
    for name, text in (("prepare", "the release manifests with the updates of today"),
                       ("images", "the images of each"), ("report", "the report")):
        mode = modes.add_parser(name, help=text)
        mode.add_argument("--dir", required=True, metavar="DIR")
        mode.add_argument("--repo", default=REPO, metavar="DIR",
                          help="the repository with the release manifest and the policy")
        if name == "prepare":
            mode.add_argument("--today", required=True, type=datetime.date.fromisoformat,
                              metavar="YYYY-MM-DD")


def _write(directory, name, doc):
    path = os.path.join(directory, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(doc if isinstance(doc, str) else json.dumps(doc, indent=1) + "\n")


def _ours(manifest):
    """The components without those that k4all removes from the cluster."""
    return [name for name, component in manifest["spec"]["components"].items()
            if component.get("management") != "Removed"]


def _plan(text, names=None):
    """The plan to read each component of the manifest ``text`` at its own version, or only
    those in ``names``."""
    names = _ours(yaml_documents(text)[0]) if names is None else names
    return plan({}, {name: pins[:1] for name, pins in component_pins(text).items()
                     if name in names}, {}, values=True)


def prepare(args):
    facts = Facts(args.dir, args.today, args.repo)
    doc = bump.decide(facts, "upstream.json")
    policy = load_policy(facts.repo_path(POLICY))
    holds = load_holds(facts.repo_path(HOLDS), {entry.name for entry in policy})

    def held(update):
        found = decision(update, holds, args.today)
        return found.hold.expires if found.held else None

    with open(facts.repo_path(MANIFEST), encoding="utf-8") as fh:
        text = fh.read()
    updates = {"moved": {}, "unknown": ["%(name)s: whether it has an update (%(error)s)" % each
                                        for each in doc["errors"]]}
    _write(args.dir, CURRENT + "/manifest.yaml", text)
    _write(args.dir, CURRENT + "/plan.json", _plan(text))
    for name, some in component_faults.updates_of(doc, held).items():
        after, moved, failed = component_faults.move(text, some)
        _write(args.dir, name + "/manifest.yaml", after)
        _write(args.dir, name + "/plan.json", _plan(after, moved))
        updates["moved"][name] = moved
        updates["unknown"] += failed
    _write(args.dir, "updates.json", updates)


def images(args):
    entries = load_policy(os.path.join(args.repo, POLICY))
    moved = read_file(os.path.join(args.dir, "updates.json"), dict)["moved"]
    found = {"images": {}, "unread": {}}
    for each in (CURRENT, *SETS):
        directory = os.path.join(args.dir, each)
        manifest = read_file(os.path.join(directory, "manifest.yaml"), dict, yaml=True)
        found["images"][each], found["unread"][each], partly = component_faults.images_of(
            manifest, _ours(manifest) if each == CURRENT else moved[each],
            read_file(os.path.join(directory, "plan.json"), dict),
            lambda render, where=directory: objects_of(where, render), entries)
        found["partly"] = sorted({*found.get("partly", ()), *partly})
    _write(args.dir, "images.json", found)
    print("\n".join(sorted({image for some in found["images"].values()
                            for of_one in some.values() for image in of_one})))


def _scans(path):
    """{image: scan}. A line that is not readable is no scan."""
    scans = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            try:
                scan = json.loads(line)
                scans[scan["image"]] = scan
            except (ValueError, KeyError, TypeError):
                continue
    return scans


def report(args):
    found = read_file(os.path.join(args.dir, "images.json"), dict)
    updates = read_file(os.path.join(args.dir, "updates.json"), dict)
    scans = _scans(os.path.join(args.dir, "scans.jsonl"))
    rows, left, unknown = component_faults.compare(found["images"], updates["moved"], scans)
    unread = ["%s: its images (%s)" % (name, why) for name, why in found["unread"][CURRENT].items()]
    print(component_faults.report(rows, left, updates["unknown"] + unread + unknown, len(scans),
                                  found["partly"]), end="")


def run(args):
    try:
        {"prepare": prepare, "images": images, "report": report}[args.mode](args)
    except (OSError, ValueError, KeyError, EntryError, FactError, PlanError, PinError,
            PolicyError) as exc:
        error(str(exc) or type(exc).__name__)
        return 1
    return 0
