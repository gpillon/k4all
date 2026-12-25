# SPDX-License-Identifier: GPL-3.0-or-later
"""The parts of a release's notes that nobody has to write by hand, as
Markdown for the people who run k4all.

  plan     --old MANIFEST --new MANIFEST [--repo DIR]
           prints, as JSON, the charts and manifests that differ, a change of
           k4all's values included: bootc/upgrade/chart-facts.sh fetches and
           renders them into a directory, the DIR of --facts.
  images   --old MANIFEST --new MANIFEST --facts DIR [--repo DIR]
           prints the new component images, complete references, one a line:
           what bootc/upgrade/image-facts.sh takes on stdin.
  changes  --old MANIFEST --new MANIFEST --facts DIR --since RELEASE
           [--upstream FILE] [--platforms FILE] [--repo DIR]
           prints two sections: the component versions from -> to, with links to
           upstream's notes, and the new component images, for a mirror.
  tests    --results FILE
           prints the section on what was tested, and that arm64 had no VM test.

MANIFEST is a k4all-release.yaml. The old one is of the release before that
clusters could take: not of a blocked one. A component that is `management:
Removed` counts as not there. DIR of --repo has the bump policy (default: this
repository).

Files:
  --upstream   upstream.json of watch-facts/upstream.sh. Without it, or for a
               version that is not in it, the link goes to the project's list of
               releases, and a chart has no application version. Without it, or
               when a source in it could not be read: a warning.
  --platforms  what image-facts.sh printed. Without it `changes` says nothing
               about architectures.
  --results    [{"level": "vm", "name": "update from v2.8.0",
                 "result": "passed", "link": "https://..."}]
               level is checks, kind, vm or lab, and may be there more than once,
               each time with another name. result: `passed` (or GitHub's
               `success`); null, empty or `skipped` is "not tested", and so is a
               level that is not in the list; any other word is "not passed".
               name and link may be missing or null.

The images that a component starts by itself are named in no chart or manifest.
The policy's `moreImages` tells which ones they are, for each minor that somebody
looked up, and the notes always say that the list may be incomplete. A component
whose own manifest names them in arguments (the policy's `imageArgs`) needs no
such text: they are in the list like any other image.

Exit 1, with the notes printed, when a chart or a manifest was not fetched or
cannot be read, or when `moreImages` has no text for the version that a component
moves to and its manifest does not name the images: the notes then say which
component's images are missing, and the release must not go out like this. Exit 1,
and nothing printed, when a file cannot be read.
"""

import json
import os
import sys

from release_planner import REPO, error, release_notes, warning
from release_planner.chart_pins_plan import PlanError, component_pins, plan, yaml_documents
from release_planner.commands.chart_pins import objects_of
from release_planner.facts import read_file
from release_planner.policy import POLICY, PolicyError, load_policy

HELP = "print the component versions, the new images and the tests for a release's notes"


def add_arguments(parser):
    modes = parser.add_subparsers(dest="mode", required=True)
    for name, text in (("plan", "which charts and manifests to fetch"),
                       ("images", "the new component images"),
                       ("changes", "the sections on the versions and the images")):
        mode = modes.add_parser(name, help=text)
        mode.add_argument("--old", required=True, metavar="MANIFEST")
        mode.add_argument("--new", required=True, metavar="MANIFEST")
        mode.add_argument("--repo", default=REPO, metavar="DIR",
                          help="the repository with the bump policy (default: this one)")
        if name != "plan":
            mode.add_argument("--facts", required=True, metavar="DIR",
                              help="what chart-facts.sh wrote for the plan")
        if name == "changes":
            mode.add_argument("--since", required=True, metavar="RELEASE",
                              help="the release of the old manifest")
            mode.add_argument("--upstream", metavar="FILE", help="upstream.json")
            mode.add_argument("--platforms", metavar="FILE", help="what image-facts.sh printed")
    mode = modes.add_parser("tests", help="the section on what was tested")
    mode.add_argument("--results", required=True, metavar="FILE")


def _manifest(path):
    """(the document, its component_pins) of a release manifest, both without
    the components that k4all removes from the cluster. ValueError."""
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        pins = component_pins(text)
    except (OSError, ValueError, PlanError) as exc:
        raise ValueError("cannot read %s: %s" % (path, exc)) from None
    manifest = yaml_documents(text)[0]
    components = manifest["spec"]["components"]
    for name in [name for name, component in components.items()
                 if component.get("management") == "Removed"]:
        del components[name]
        pins.pop(name, None)
    return manifest, pins


def _sources(path):
    """The `sources` of upstream.json. ValueError."""
    sources = read_file(path, dict).get("sources")
    if not isinstance(sources, dict):
        raise ValueError("%s has no `sources`: it is not an upstream.json" % path)
    return sources


def _changes(args, manifests, difference):
    """(the text, the exit code) of `images` and `changes`."""
    old, new = manifests
    entries = load_policy(os.path.join(args.repo, POLICY))
    images, unread, named = release_notes.new_images(
        old, new, difference, lambda render: objects_of(args.facts, render),
        {name: entry.image_args for entry in entries if entry.image_args
         for name in release_notes.components_of(entry)})
    for side in unread:
        for (name, version), why in side.items():
            error("cannot read the images of %s %s: %s" % (name, version, why))
    moves = release_notes.moved(
        entries, *(manifest["spec"]["components"] for manifest in manifests))
    unknown = release_notes.not_looked_up(moves, unread[1], named)
    for what_to_do in unknown.values():
        error(what_to_do)
    code = 1 if any(unread) or unknown else 0
    if args.mode == "images":
        return "".join(image + "\n" for image in images), code
    sources = _sources(args.upstream) if args.upstream else None
    for why in (release_notes.unread_sources(moves, sources) if args.upstream else
                ["no --upstream: the links go to each project's list of releases"]):
        warning("Release notes", why)
    platforms = release_notes.read_platforms(args.platforms) if args.platforms else None
    return "\n".join([
        release_notes.components_section(moves, args.since, sources),
        release_notes.images_section(
            images, args.since, moves, unread[1], unknown, platforms)]), code


def run(args):
    try:
        if args.mode == "tests":
            text, code = release_notes.tests_section(read_file(args.results, list)), 0
        else:
            manifests, pins = zip(*(_manifest(path) for path in (args.old, args.new)))
            difference = plan(*pins, {}, values=True)
            if args.mode == "plan":
                text, code = json.dumps(difference, indent=2) + "\n", 0
            else:
                text, code = _changes(args, manifests, difference)
    except (OSError, ValueError, PolicyError) as exc:
        error(str(exc))
        return 1
    sys.stdout.write(text)
    return code
