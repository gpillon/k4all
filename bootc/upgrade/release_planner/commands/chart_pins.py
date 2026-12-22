# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether the changed Helm chart pins of the release manifest may ship by
themselves (k4all#239).

  plan   --old MANIFEST --new MANIFEST
         prints, as JSON, the chart pins that changed (component version or
         upgrade path step, repository, chart) and the charts to pull and
         render: bootc/upgrade/chart-facts.sh does it.
  check  --plan PLAN --facts DIR
         prints the verdict as Markdown. DIR/<render id>/ has chart/, the
         unpacked chart, and manifests.yaml, what Helm renders with k4all's
         values, CRDs included.

Red, for each changed pin:
- a CRD changes in a way that is not additive: the CRD, a version, a field or
  an enum value removed; a version no longer served; another storage version;
  a new required field; an enum on a field that had none; another type or
  scope. The update is then a minor and goes to a human;
- the new chart's values schema, or a subchart's, refuses k4all's values;
- a chart was not fetched, or cannot be read: "could not check".

A chart with no CRD or no schema passes with a note, and so does a manifest
with no changed chart pin. The values the operator's hooks add on a cluster
are not in the manifest, so they are not checked.
"""

import json
import os

from release_planner import chart_pins_crds as crds
from release_planner import chart_pins_values as chart_values
from release_planner import chart_pins_plan as pins
from release_planner import error, verdict

HELP = "check the CRDs and the values schema of changed chart pins"


def add_arguments(parser):
    modes = parser.add_subparsers(dest="mode", required=True)
    plan = modes.add_parser("plan", help="which charts to pull and render")
    plan.add_argument("--old", required=True, metavar="MANIFEST")
    plan.add_argument("--new", required=True, metavar="MANIFEST")
    check = modes.add_parser("check", help="the verdict on the rendered charts")
    check.add_argument("--plan", required=True)
    check.add_argument("--facts", required=True, metavar="DIR")


def _pins(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return pins.chart_pins(fh.read())
    except (OSError, ValueError, pins.PlanError) as exc:
        raise pins.PlanError("%s: %s" % (path, exc)) from None


def _crds(facts, render):
    """The CRDs of a render. ValueError when it is missing or unreadable."""
    try:
        with open(os.path.join(facts, render["id"], "manifests.yaml"), encoding="utf-8") as fh:
            docs = [doc for doc in pins.yaml_documents(fh.read()) if doc]
    except FileNotFoundError:
        raise ValueError("the chart was not pulled or did not render, "
                         "see the log of the step before") from None
    if not docs:
        raise ValueError("Helm rendered nothing")
    return crds.crds_of(docs)


def _check_crds(facts, old, new):
    """(red, lines) of the CRDs between two renders; ``old`` may be None."""
    sides = []
    for render in [new] if old is None else [old, new]:
        try:
            sides.append(_crds(facts, render))
        except ValueError as exc:
            return ["could not check the CRDs of %s %s: %s"
                    % (render["component"], render["version"], exc)], []
    if old is None:
        return [], ["a chart new to the manifest, with %d CRDs: nothing to compare"
                    % len(sides[0])]
    before, after = sides
    if not before and not after:
        return [], ["no CRD in what the chart renders"]
    title = "%s %s -> %s" % (new["component"], old["version"], new["version"])
    try:
        red = ["%s: %s" % (title, what) for what in crds.compare(before, after)]
    except ValueError as exc:
        return ["could not check the CRDs of %s: %s" % (title, exc)], []
    lines = ["%d CRDs compared" % len(before)]
    lines += ["new CRD %s" % name for name in sorted(set(after) - set(before))]
    return red, lines


def _check_values(facts, new):
    """(red, lines) of k4all's values against the new chart's schema."""
    name = "%s %s" % (new["component"], new["version"])
    try:
        errors = chart_values.check(os.path.join(facts, new["id"], "chart"), new["values"])
    except (OSError, ValueError) as exc:
        return ["could not check the values of %s: %s" % (name, exc)], []
    if errors is None:
        return [], ["no values schema in the chart"]
    if errors:
        return ["%s refuses k4all's value %s" % (name, each) for each in errors], []
    return [], ["the values schema takes k4all's values"]


def sections_of(plan, facts):
    """[(title, red reasons, lines)], one for each change of ``plan``."""
    renders = {render["id"]: render for render in plan["renders"]}
    sections = []
    for change in plan["changes"]:
        old, new = renders.get(change["old"]), renders[change["new"]]
        title = "%s %s%s" % (new["component"], old["version"] + " -> " if old else "",
                             new["version"])
        checks = [_check_crds(facts, old, new), _check_values(facts, new)]
        sections.append((title, [each for red, _ in checks for each in red],
                         [each for _, lines in checks for each in lines]))
    return sections or [("Chart pins", [], ["No chart pin changed."])]


def run(args):
    if args.mode == "plan":
        try:
            print(json.dumps(pins.plan(_pins(args.old), _pins(args.new)), indent=2))
        except pins.PlanError as exc:
            error(str(exc))
            return 1
        return 0
    with open(args.plan, encoding="utf-8") as fh:
        sections = sections_of(json.load(fh), args.facts)
    print(verdict.markdown(sections))
    red = [reason for _, reasons, _ in sections for reason in reasons]
    for reason in red:
        error(reason)
    return 1 if red else 0
