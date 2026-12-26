# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether the changed Helm charts and manifests of the release manifest may
ship by themselves (k4all#239, k4all#284).

  plan   --old MANIFEST --new MANIFEST [--repo DIR]
         prints, as JSON, the pins that changed (component version or
         upgrade path step, repository, chart, sources, an image of `appPins`)
         and the charts to pull and render and the sources to fetch:
         bootc/upgrade/chart-facts.sh does it.
  check  --plan PLAN --facts DIR
         prints the verdict as Markdown. DIR/<render id>/ has chart/, the
         unpacked chart, and manifests.yaml, what Helm renders with k4all's
         values, CRDs included. For a component of type manifest it has
         source-<n>.yaml, its sources in their order.
         [--repo DIR --base DIR --pull-request N]
         counts the acceptances: the tree of pull request N (default: this
         repository), and a directory with bootc/upgrade/ of its base branch.
         Without --base and --pull-request no acceptance counts.

Red, for each changed pin:
- a CRD changes in a way that is not additive: the CRD, a version, a field or
  an enum value removed; a version no longer served; another storage version;
  a new required field; an enum on a field that had none; another type or
  scope. The update is then a minor and goes to a human. In a minor,
  bootc/upgrade/acceptances.yaml can accept exactly these changes: the red
  check prints the entry to add, and CONTRIBUTING.md says how it works;
- the new chart's values schema, or a subchart's, refuses k4all's values;
- k4all's values name an image of the chart itself (`appPins` in the bump
  policy: TopoLVM's), and its tag or digest is not the one that the chart
  renders; or the chart does not use that image at all: "could not check";
- a chart or a source was not fetched, or cannot be read; a source has no
  {{ version }}, so the old file cannot be told from the new one; a patch of
  the release manifest changes a CRD: "could not check".

A component with no CRD, or a chart with no schema, passes with a note, and so
does a release manifest with no changed pin. The CRDs of inlineManifests are
compared like those of the sources.

Red too, with --base and --pull-request (release_planner/acceptances.py):
- an acceptance in a pull request that is not of a minor: its change fragment
  does not say `class: minor`, or, when it adds a release to releases.yaml,
  that is not the next minor after the base's newest release, with
  `kind: minor`; one that lists a change the move does not make; one that is
  new or changed here without its move;
- one whose release is out, is listed by this pull request, or is not the one
  that this pull request lists; one removed before its release.
Only CRD changes can be accepted, never another red reason. The cluster track
accepts nothing.

Not checked:
- the values the operator's hooks add on a cluster: not in the manifest;
- CRDs, values and patches that change without a changed pin;
- binaries and static pods: they bring no CRDs;
- CRDs that a component creates at runtime. Green says nothing about them:
  KubeVirt   all but kubevirts.kubevirt.io (VirtualMachine and the others)
  CDI        all but cdis.cdi.kubevirt.io (DataVolume and the others)
  nmstate    all but nmstates.nmstate.io (NodeNetworkConfigurationPolicy, ...)
  Cilium     all of them, its operator makes them
  Velero     its upgrade job applies the ones in its image
  Calico     they are in its sources and are compared, but its operator also
             updates them itself, from its own image.
"""

import collections
import json
import os

from release_planner import REPO, acceptances
from release_planner import chart_pins_crds as crds
from release_planner import chart_pins_values as chart_values
from release_planner import chart_pins_plan as pins
from release_planner import error, policy, verdict
from release_planner.entries import EntryError

HELP = "check the CRDs and the values schema of changed charts and manifests"


def add_arguments(parser):
    modes = parser.add_subparsers(dest="mode", required=True)
    plan = modes.add_parser("plan", help="which charts and sources to fetch")
    plan.add_argument("--old", required=True, metavar="MANIFEST")
    plan.add_argument("--new", required=True, metavar="MANIFEST")
    plan.add_argument("--repo", default=REPO, metavar="DIR",
                      help="the repository with the bump policy (default: this one)")
    check = modes.add_parser("check", help="the verdict on what was fetched")
    check.add_argument("--plan", required=True)
    check.add_argument("--facts", required=True, metavar="DIR")
    check.add_argument("--repo", default=REPO, metavar="DIR",
                       help="the tree of the pull request (default: this one)")
    check.add_argument("--base", metavar="DIR", help="bootc/upgrade/ of its base branch")
    check.add_argument("--pull-request", type=int, metavar="N")


def _pins(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return pins.component_pins(fh.read())
    except (OSError, ValueError, pins.PlanError) as exc:
        raise pins.PlanError("%s: %s" % (path, exc)) from None


def _chart_objects(facts, render):
    try:
        with open(os.path.join(facts, render["id"], "manifests.yaml"), encoding="utf-8") as fh:
            docs = [doc for doc in pins.yaml_documents(fh.read()) if doc]
    except FileNotFoundError:
        raise ValueError("the chart was not pulled or did not render, "
                         "see the log of the step before") from None
    if not docs:
        raise ValueError("Helm rendered nothing")
    return docs


def _objects(text):
    """The objects of a manifest. ValueError when it is something else: an
    error page is YAML too."""
    docs = [doc for doc in pins.yaml_documents(text) if doc is not None]
    if not docs or not all(isinstance(doc, dict) and doc.get("kind") for doc in docs):
        raise ValueError("not a manifest of Kubernetes objects")
    return docs


def _manifest_objects(facts, render):
    docs = []
    for i, url in enumerate(render["urls"]):
        try:
            with open(os.path.join(facts, render["id"], "source-%d.yaml" % i),
                      encoding="utf-8") as fh:
                docs += _objects(fh.read())
        except FileNotFoundError:
            raise ValueError("%s was not fetched, see the log of the step before" % url) from None
        except ValueError as exc:
            raise ValueError("%s: %s" % (url, exc)) from None
    for i, text in enumerate(render["inlineManifests"]):
        try:
            docs += _objects(text)
        except ValueError as exc:
            raise ValueError("inline manifest %d: %s" % (i, exc)) from None
    return docs


def objects_of(facts, render):
    """The objects of a render of the plan, in the directory ``facts``.
    ValueError when it is missing or unreadable."""
    read = _manifest_objects if "urls" in render else _chart_objects
    return read(facts, render)


def _crds(facts, render):
    """The CRDs of a render. ValueError as objects_of."""
    return crds.crds_of(objects_of(facts, render))


def _refuse_blind(render):
    """ValueError when the CRDs of a manifest say nothing about what a cluster
    gets at this version."""
    for source in render.get("sources", []):
        if "{{ version }}" not in source:
            raise ValueError("%s has no {{ version }}, so it is not the file of one version"
                             % source)
    for name in render.get("patchedCrds", []):
        raise ValueError("a patch changes the CRD %s, and patches are not applied here" % name)


def _accept_nothing(component, version, changes):
    return changes, [], []


def _check_crds(facts, old, new, accept):
    """(red, lines) of the CRDs between two renders; ``old`` may be None.
    ``accept``: Acceptances.accept, or _accept_nothing."""
    sides = []
    for render in [new] if old is None else [old, new]:
        try:
            if old is not None:
                _refuse_blind(render)
            sides.append(_crds(facts, render))
        except ValueError as exc:
            return ["could not check the CRDs of %s %s: %s"
                    % (render["component"], render["version"], exc)], []
    # with nothing to compare, an acceptance lists changes that are not there
    before, after = sides if old else ({}, sides[0])
    title = "%s %s" % (new["component"],
                       "%s -> %s" % (old["version"], new["version"]) if old else new["version"])
    try:
        changes = crds.compare(before, after)
    except ValueError as exc:
        return ["could not check the CRDs of %s: %s" % (title, exc)], []
    left, red, accepted = accept(new["component"], new["version"], changes)
    red = ["%s: %s" % (title, what) for what in left] + red
    if old is None:
        lines = ["new to the release manifest, with %d CRDs: nothing to compare" % len(after)]
    elif not before and not after:
        lines = ["no CRD in %s" % ("its manifests" if "urls" in new
                                   else "what the chart renders")]
    else:
        lines = ["%d CRDs compared" % len(before)]
        lines += ["new CRD %s" % name for name in sorted(set(after) - set(before))]
    return red, lines + accepted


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


def _image(repository, use):
    tag, digest = use
    return "%s:%s%s" % (repository, tag, "@" + digest if digest else "")


def _check_app_images(facts, new):
    """(red, lines): whether the images that k4all's values take from the
    chart are the ones of this chart, by tag and digest."""
    name = "%s %s" % (new["component"], new["version"])
    red, lines = [], []
    for repository in new.get("appImages", []):
        ours = collections.Counter(policy.image_uses(new["values"], repository))
        try:
            rendered = _chart_objects(facts, new)
        except ValueError as exc:
            red.append("could not check the image %s of %s: %s" % (repository, name, exc))
            continue
        # the render has the chart's own uses and those of k4all's values
        charts = set(collections.Counter(policy.image_uses(rendered, repository)) - ours)
        if ours and not charts:
            red.append("could not check the image %s of %s: the chart does not use it"
                       % (repository, name))
        elif ours and set(ours) != charts:
            red.append("%s uses %s, and k4all's values have %s" % (name, *(
                ", ".join(_image(repository, use) for use in sorted(uses, key=str))
                for uses in (charts, ours))))
        elif ours:
            lines.append("k4all's values have the chart's own image %s"
                         % _image(repository, *charts))
    return red, lines


def sections_of(plan, facts, accept=_accept_nothing):
    """[(title, red reasons, lines)], one for each change of ``plan``. The
    cluster track gives no ``accept``: it ships no accepted change by itself."""
    renders = {render["id"]: render for render in plan["renders"]}
    sections = []
    for change in plan["changes"]:
        old, new = renders.get(change["old"]), renders[change["new"]]
        title = "%s %s%s" % (new["component"], old["version"] + " -> " if old else "",
                             new["version"])
        checks = [_check_crds(facts, old, new, accept)]
        if "chart" in new:
            checks += [_check_values(facts, new), _check_app_images(facts, new)]
        sections.append((title, [each for red, _ in checks for each in red],
                         [each for _, lines in checks for each in lines]))
    return sections or [("Chart pins", [], ["No chart or manifest version changed."])]


def _with_acceptances(plan, args):
    """(sections, the text with the entries to add) of a pull request."""
    title = "Acceptances"
    renders = {render["id"]: render for render in plan["renders"]}
    moved = [(renders[change["new"]]["component"], renders[change["new"]]["version"])
             for change in plan["changes"]]
    try:
        pinned = {name: [pin.version for pin in each] for name, each in
                  _pins(os.path.join(args.repo, policy.MANIFEST)).items()}
        accepted = acceptances.Acceptances(args.repo, args.base, args.pull_request, moved, pinned)
    except (EntryError, pins.PlanError) as exc:
        return sections_of(plan, args.facts) + [
            (title, ["could not check the acceptances: %s" % exc], [])], ""
    sections = sections_of(plan, args.facts, accepted.accept)
    red, lines = accepted.others()
    if red or lines:
        sections.append((title, red, lines))
    return sections, accepted.to_add()


def run(args):
    if args.mode == "plan":
        try:
            app_images = {pin.removesuffix(".version"): entry.app_pins
                          for entry in policy.load_policy(os.path.join(args.repo, policy.POLICY))
                          for pin in entry.pins if entry.app_pins}
            print(json.dumps(pins.plan(_pins(args.old), _pins(args.new), app_images), indent=2))
        except (pins.PlanError, policy.PolicyError) as exc:
            error(str(exc))
            return 1
        return 0
    if (args.base is None) != (args.pull_request is None):
        error("--base and --pull-request go together")
        return 2
    with open(args.plan, encoding="utf-8") as fh:
        plan = json.load(fh)
    to_add = ""
    if args.base is None:
        sections = sections_of(plan, args.facts)
    else:
        sections, to_add = _with_acceptances(plan, args)
    print(verdict.markdown(sections) + to_add)
    red = [reason for _, reasons, _ in sections for reason in reasons]
    for reason in red:
        error(reason)
    return 1 if red else 0
