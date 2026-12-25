# SPDX-License-Identifier: GPL-3.0-or-later
"""The parts of a release's notes that the release automation writes, as
Markdown (`release-notes`): which component versions changed, which images are
new, and what was tested. Cluster admins read them: no words of our own here
(L2, candidate, planner).

Nothing here reads the network. What an upstream project wrote gets into the
notes only as a version, an image reference or a link."""

import functools
import importlib.machinery
import importlib.util
import json
import os
import re

from release_planner import UPGRADE_DIR, bumps, one_line, policy
from release_planner.cluster_track import version_cell

REPOSITORY = "https://github.com/gpillon/k4all"
ARCHES = ("amd64", "arm64")
# A complete reference inside another text, such as an argument or the value of
# a variable: a registry with a dot, and a tag or a digest. A URL is none.
REFERENCE = re.compile(
    r"(?<![\w./:@-])(?:[a-z0-9][a-z0-9-]*\.)+[a-z]{2,}(?::\d+)?"
    r"(?:/[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*)+"
    r"(?::\w[\w.-]*(?<![.-])(?:@sha256:[0-9a-f]{64})?|@sha256:[0-9a-f]{64})")


@functools.lru_cache(maxsize=None)
def _checks():
    """release-checks.py as a module: it knows every image that a release
    manifest names by itself."""
    loader = importlib.machinery.SourceFileLoader(
        "release_checks", os.path.join(UPGRADE_DIR, "release-checks.py"))
    module = importlib.util.module_from_spec(
        importlib.util.spec_from_loader("release_checks", loader))
    loader.exec_module(module)
    return module


# --- the images -------------------------------------------------------------------
def complete(reference):
    """``reference`` with everything that a node adds when it pulls it: k4all's
    nodes look for a name without a registry on docker.io only. ValueError."""
    name, tag, digest = _checks().split_image(reference)
    host, slash, _ = name.partition("/")
    if not slash or not ("." in host or ":" in host or host == "localhost"):
        name = "docker.io/" + name
    if name.startswith("docker.io/") and name.count("/") == 1:
        name = name.replace("/", "/library/")
    return "%s%s%s" % (name, ":" + (tag or "latest") if tag or not digest else "",
                       "@" + digest if digest else "")


def manifest_images(manifest):
    """The images that a release manifest names itself. ValueError, with every
    reason, when it cannot be read."""
    pins, problems = _checks().release_pins(manifest)
    if problems:
        raise ValueError("; ".join(problems))
    return {complete(pin.ref) for pin in pins if pin.kind == "image"}


def object_images(objects):
    """The images that Kubernetes objects name: their `image` fields, and the
    complete references in their other texts, which is how an operator is told
    what to start. The fields of a CRD are not images of anything. ValueError."""
    found = set()
    for each in objects:
        if isinstance(each, dict) and each.get("kind") == "CustomResourceDefinition":
            continue
        for where, reference, problem in _checks().images_in(each, "it"):
            if problem:
                raise ValueError("%s: %s" % (where, problem))
            found.add(complete(reference))
        for text in policy.texts(each):
            found.update(complete(reference) for reference in REFERENCE.findall(text))
    return found


def _is_patched(component, image):
    """Whether k4all's patches of a component put another tag in its place."""
    repository = _checks().split_image(image)[0]
    return bool(policy.image_uses((component or {}).get("patches"), repository))


def new_images(old, new, plan, objects_of):
    """(the images that ``new`` has and ``old`` has not, {(component, version):
    why its images are not known} of each side).

    old, new: release manifests. plan: chart_pins_plan.plan() between them, with
    values. objects_of(render): the objects of one of its renders, ValueError."""
    components = [manifest["spec"]["components"] for manifest in (old, new)]
    images = [manifest_images(manifest) for manifest in (old, new)]
    unread = [{}, {}]
    ids = [{change[side] for change in plan["changes"]} for side in ("old", "new")]
    for render in plan["renders"]:
        side = 1 if render["id"] in ids[1] else 0
        name = render["component"]
        try:
            images[side] |= {image for image in object_images(objects_of(render))
                             if not _is_patched(components[side].get(name), image)}
        except ValueError as exc:
            unread[side][name, render["version"]] = str(exc)
    return sorted(images[1] - images[0]), unread


def _not_for_both(images, platforms):
    """The lines about images that do not have both architectures of k4all."""
    lines = []
    for image in images:
        arches = platforms.get(image)
        if arches is None:
            lines.append("- `%s`: not known, its registry could not be read" % image)
        elif not set(ARCHES) <= set(arches):
            only = [arch for arch in ARCHES if arch in arches]
            lines.append("- `%s`: %s" % (image, only[0] + " only" if only else
                                         "neither amd64 nor arm64"))
    return lines


def images_section(images, since, moves, unread, platforms=None):
    """moves: of moved(). unread: of the new side of new_images(). platforms:
    {image: [architecture], or None when it could not be looked up}."""
    parts = ["### New component images"]
    if images:
        parts.append(
            "If your nodes pull images from a mirror, copy these images to it before you update. "
            "They are the ones that are new since %s. If you skipped releases, copy the images "
            "in the notes of those releases too." % since)
        parts.append("```\n%s\n```" % "\n".join(images))
        if platforms is not None:
            lines = _not_for_both(images, platforms)
            parts.append("Each image has an amd64 and an arm64 build%s"
                         % (", except:\n\n" + "\n".join(lines) if lines else "."))
    elif not unread:
        parts.append("This release has no new component image.")
    lines = ["- %s %s: its images could not be read, so they are missing here"
             % (name, one_line(version)) for name, version in unread]
    lines += ["- %s %s: %s" % (move.entry.name, move.new, move.entry.more_images.replace(
        "{version}", move.new.removeprefix("v")))
        for move in moves if move.new and move.entry.more_images]
    if images or lines:
        parts.append(
            "The list may be incomplete. It has the images that the Helm charts and manifests of "
            "the components name with k4all's settings, not the ones that come with a setting of "
            "your own, or that a component starts by itself%s" % (
                ". Known cases:\n\n" + "\n".join(lines) if lines else "."))
        parts.append("The update also downloads the Helm charts and manifests of the components "
                     "that change, from the sites of their projects. The images of Kubernetes "
                     "itself change only in a release with a new OS image, and are not in this "
                     "list.")
    return "\n\n".join(parts) + "\n"


# --- the component versions -----------------------------------------------------------
# For a component without an entry in the bump policy: no source, so no link.
UNKNOWN = policy.Entry(**dict(dict.fromkeys(policy.Entry._fields), source=""))


class Move:
    """One row: an entry of the bump policy whose version changed, or one step
    of its component upgrade path. old, new: None when there is none."""

    def __init__(self, entry, old, new, step=False):
        self.entry, self.old, self.new, self.step = entry, old, new, step


def _version(components, entry):
    """The version of an entry, or None when nothing has it."""
    for pin in entry.pins:
        places = policy.read_places(components, pin)
        if places:
            return ", ".join(sorted({version for _, version, _ in places}))
    return None


def _minor(version):
    return bumps.parse(version)[:2] if bumps.parse(version) else version


def moved(entries, old, new):
    """[Move] between the components of two release manifests, in the order of
    the policy. The node image's versions are not here: a release manifest does
    not have them."""
    moves = []
    for entry in entries:
        if entry.track != "cluster":
            continue
        was, now = _version(old, entry), _version(new, entry)
        if was != now:
            moves.append(Move(entry, was, now))
        before, after = [[text for _, text in policy.read_steps(components, entry)]
                         for components in (old, new)]
        gone = [step for step in before if step not in after]
        for step in after:
            if step not in before and step != was:      # clusters have that one already
                same = [each for each in gone if _minor(each) == _minor(step)]
                gone = [each for each in gone if each not in same]
                moves.append(Move(entry, same[0] if same else None, step, step=True))
        moves += [Move(entry, step, None, step=True) for step in gone]
    known = {pin for entry in entries for pin in entry.pins}
    for name in {**old, **new}:
        was, now = [(components.get(name) or {}).get("version") for components in (old, new)]
        if was != now and name + ".version" not in known:
            moves.append(Move(UNKNOWN._replace(name=name), was, now))
    return moves


def _rows_of(sources, source, prefix=""):
    """{key: row} of a source, {} when it was not fetched or not readable: the
    notes then say less, and nothing wrong."""
    try:
        return bumps.read_rows(sources, source, prefix)
    except bumps.CheckError:
        return {}


def _link(entry, version, sources):
    """The link to upstream's notes of ``version``, or to all its releases."""
    github = entry.releases or entry.source
    row = _rows_of(sources, github, entry.tag_prefix).get(bumps.parse(version))
    if row and str(row.get("url")).startswith("https://"):
        return "[notes](%s)" % row["url"]
    if entry.notes and bumps.parse(version):
        return "[notes](%s)" % entry.notes.replace("{version}",
                                                   bumps.number(bumps.parse(version)))
    if github.startswith("github:"):
        return "[releases](https://github.com/%s/releases)" % github.partition(":")[2]
    return "none"


def _app(version, rows):
    """The version of the application of a chart, when it is not the same."""
    app = rows.get(bumps.parse(version), {}).get("appVersion")
    return app if app and bumps.parse(app) != bumps.parse(version) else None


def _table_row(move, sources):
    rows = _rows_of(sources, move.entry.source) if move.entry.line == "chart" else {}
    old, new = [version and version_cell(version, _app(version, rows))
                for version in (move.old, move.new)]
    return "| %s%s | %s | %s | %s |" % (
        move.entry.name, " (intermediate version)" if move.step else "",
        old or "new", new or "removed", _link(move.entry, move.new or move.old, sources))


def components_section(moves, since, sources=None):
    """sources: the `sources` of upstream.json, for the links and the versions
    of the charts' applications."""
    parts = ["### Component versions"]
    if not moves:
        return parts[0] + "\n\nNo component version changes in this release.\n"
    parts.append("| Component | From (%s) | To | Upstream |\n|---|---|---|---|\n%s" % (
        since, "\n".join(_table_row(move, sources or {}) for move in moves)))
    said = "The other components do not change."
    if any(move.step for move in moves):
        said += (" An intermediate version is one that a cluster with an older version of the "
                 "component passes on its way to the new one.")
    return "\n\n".join(parts + [said]) + "\n"


# --- what was tested --------------------------------------------------------------------
# The levels of the tests, in their order, as the notes name them.
LEVELS = {
    "checks": "Unit tests and static checks",
    "kind": "The components on a small test cluster in containers (kind)",
    "vm": "One node in a virtual machine",
    "lab": "Several nodes in a lab",
}
PASSED = ("passed", "success")      # the word of a check result, and GitHub's
NOT_RUN = (None, "", "skipped")


def _cell(text):
    return one_line(text.replace("|", "/"))


def _result(row):
    """(what was tested, how it ended) of a result, as cells. ValueError."""
    if not isinstance(row, dict):
        raise ValueError("a result is not a mapping: %r" % (row,))
    if row.get("level") not in LEVELS:
        raise ValueError("a result has the level %r, which is not one of %s"
                         % (row.get("level"), ", ".join(LEVELS)))
    for field in ("name", "result", "link"):
        if not isinstance(row.get(field), (str, type(None))):
            raise ValueError("the %s of a result of the level %s is not a text"
                             % (field, row["level"]))
    name, result, link = row.get("name"), row.get("result"), row.get("link")
    if link and not re.fullmatch(r"https://[^\s()|]+", link):
        raise ValueError("the link of a result of the level %s is not one: %r"
                         % (row["level"], link))
    said = ("passed" if result in PASSED else "not tested" if result in NOT_RUN
            else "**not passed** (%s)" % _cell(result))
    return (LEVELS[row["level"]] + (": " + _cell(name) if name else ""),
            "[%s](%s)" % (said, link) if link else said)


def _has_arm64(platforms, assets):
    """Whether the release has something for arm64, by the architectures of its
    images and the names of its files. Yes when nobody knows."""
    if platforms is None and assets is None:
        return True
    isos = filter(None, map(_checks().ISO_FILE.match, assets or []))
    return (any(iso.group(1) == "aarch64" for iso in isos)
            or any(arches is None or "arm64" in arches for arches in (platforms or {}).values()))


def tests_section(results, platforms=None, assets=None):
    """results: [{level, name, result, link}]; a level without one is there as
    "not tested". ValueError."""
    if not isinstance(results, list):
        raise ValueError("the results are not a list")
    rows = [_result(row) for row in results]
    lines = []
    for level, title in LEVELS.items():
        of_level = [cells for row, cells in zip(results, rows) if row["level"] == level]
        lines += ["| %s | %s |" % cells for cells in of_level or [(title, "not tested")]]
    parts = ["### What was tested", "| Test | Result |\n|---|---|\n" + "\n".join(lines)]
    if _has_arm64(platforms, assets):
        parts.append("No virtual machine test ran on arm64 (aarch64). On arm64 this release "
                     "relies on the reports of its users: if something does not work, open an "
                     "[issue](%s/issues)." % REPOSITORY)
    return "\n\n".join(parts) + "\n"


def read_platforms(path):
    """{image: [architecture] or None} of image-facts.sh. ValueError."""
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    if not isinstance(doc, dict) or not all(
            arches is None or isinstance(arches, list) for arches in doc.values()):
        raise ValueError("%s is not the output of image-facts.sh" % path)
    return doc
