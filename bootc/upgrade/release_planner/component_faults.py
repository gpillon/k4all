# SPDX-License-Identifier: GPL-3.0-or-later
"""The known faults inside the images of the components, and which update of a component
takes them away (k4all#443).

A scanner finds hundreds in any image, and most of them only wait for the project of that
image. So a person is told of a fault only when there is something to do: a newer version of
the component is out, and does not have it. Of the critical ones that no
version repairs there is only a number: nobody could do anything with their names but use
them, and a run is public (docs/security-advisories.md).

The images are the ones that the charts and manifests name with k4all's settings, read the
way the release notes read them. commands/component_faults.py is the command.
"""

import collections
import re

from release_planner import bumps, manifest_edit, one_line, release_notes

CURRENT = "current"
# The sets of updates, each with a release manifest of its own, and what brings them.
SETS = {"in-line": "a small update", "out-of-line": "a person decides", "not-yet": "waits"}
CVE = re.compile(r"CVE-\d{4}-\d{4,}")
LEVELS = ("Critical", "High")
# What moreImages of the bump policy says of most images that an operator starts by itself:
# "`node` and `typha` from `quay.io/calico/`, all with the tag `v1.2.3`".
STARTED = re.compile(r"((?:`[\w-]+`(?:, | and )?)+) from `([\w.-]+/[\w./-]*/)`, all with the tag `([\w.-]+)`")
NAMED = 3      # faults of a row that have their name in it


def updates_of(doc, held):
    """{set: [(update, what to say beside it, or "")]} of what `bump` printed, for the pins of
    the release manifest. Of the newer lines of a component only the newest. held(update): the
    day until which a hold keeps it back, or None."""
    in_line = [(update, "") for group in doc["inLine"] for update in group["updates"]]
    not_yet = [(update, update["why"]) for update in doc["notYet"]]
    newest = {}
    for update in doc["outOfLine"]:
        best = newest.get(update["name"])
        if not best or bumps.parse(update["to"]) > bumps.parse(best["to"]):
            newest[update["name"]] = update
    out = [(update, "on hold until %s" % held(update) if held(update) else "")
           for update in newest.values()]
    return {name: [each for each in some if each[0]["track"] == "cluster"]
            for name, some in zip(SETS, (in_line, out, not_yet))}


def move(text, updates):
    """(the release manifest ``text`` with ``updates`` of updates_of(), {component: [what
    moves in it]}, [what could not be moved])."""
    import yaml

    def components(manifest):
        return yaml.safe_load(manifest)["spec"]["components"]

    moved, failed = collections.OrderedDict(), []
    for update, note in updates:
        try:
            after = manifest_edit.apply(text, update["pins"])
        except manifest_edit.EditError as exc:
            failed.append("%s %s (%s)" % (update["name"], update["to"], exc))
            continue
        before, now = components(text), components(after)
        for name in now:
            if now[name] != before[name]:
                moved.setdefault(name, []).append(
                    "%s %s → %s%s" % (update["name"], update["from"], update["to"],
                                      " (%s)" % note if note else ""))
        text = after
    return text, moved, failed


def started_images(entries, name, version):
    """(the images that the component ``name`` starts by itself at ``version``, whether
    there may be more), from moreImages of the bump policy: no manifest names them."""
    images, more = set(), False
    for entry in entries:
        if not entry.more_images or name not in release_notes.components_of(entry):
            continue
        text = release_notes.more_images(release_notes.Move(entry, None, version)) or ""
        found = STARTED.findall(text)
        images.update("%s%s:%s" % (where, image, tag) for names, where, tag in found
                      for image in re.findall(r"`([\w-]+)`", names))
        # with imageArgs its own manifest names them
        more = more or not entry.image_args and (not found or "`" in STARTED.sub("", text))
    return images, more


def images_of(manifest, names, plan, objects_of, entries):
    """({component: its images}, {component: why they are not known}, [component that may
    start more]) of the components ``names``, as new_images() of the release notes reads
    them, and started_images(). entries: the bump policy. plan: chart_pins_plan.plan()
    with one version of each that has a chart or a manifest. A component without any image,
    such as a program for the nodes, is in neither."""
    renders = {render["component"]: render for render in plan["renders"]}
    arguments = {name: entry.image_args for entry in entries if entry.image_args
                 for name in release_notes.components_of(entry)}
    images, unread, partly = {}, {}, []
    for name in names:
        component = manifest["spec"]["components"][name]
        alone = dict(manifest, spec=dict(manifest["spec"], components={name: component}))
        try:
            found = release_notes.manifest_images(alone)
            if name in renders:
                objects = release_notes.patched(
                    list(release_notes.flat(objects_of(renders[name]))), component)
                found |= release_notes.object_images(objects)
                found |= set(release_notes.argument_images(
                    objects, arguments.get(name, ())).values())
        except ValueError as exc:
            unread[name] = one_line(str(exc))
            continue
        # A program for the nodes that has the version of an operator (virtctl) starts none.
        started, more = (started_images(entries, name, component.get("version"))
                         if name in renders else (set(), False))
        if more:
            partly.append(name)
        if found | started:
            images[name] = sorted(found | started)
    return images, unread, partly


class Fault:
    """A known fault of an image. id: its CVE, or the identifier of the list that has it.
    package: where it is. exploited: attacks with it are known."""

    def __init__(self, id, package, level, exploited):
        self.id, self.package, self.level, self.exploited = id, package, level, exploited

    @property
    def order(self):
        return not self.exploited, LEVELS.index(self.level), self.id


def faults_of(scan):
    """{id: Fault} of the critical and high ones, and of those that are exploited, in what
    component-faults.sh keeps of a scan. ValueError when it is not one."""
    found = {}
    try:
        for row in scan["faults"]:
            exploited = row["exploited"] is True
            level = row["severity"]
            if level not in LEVELS:
                if not exploited:
                    continue
                level = "High"
            name = next((alias for alias in [row["id"], *row["aliases"]]
                         if CVE.fullmatch(alias)), row["id"])
            fault = Fault(name, row["package"], level, exploited)
            if name not in found or fault.order < found[name].order:
                found[name] = fault
    except (KeyError, TypeError) as exc:
        raise ValueError("its scan is not readable (%s)" % type(exc).__name__) from None
    return found


def of_images(images, scans):
    """{id: Fault} of all ``images``. ValueError when one of them has no scan: what it has
    is not known, so nothing can be said of the whole."""
    found = {}
    for image in images:
        if image not in scans:
            raise ValueError("%s could not be looked at" % image)
        for name, fault in faults_of(scans[image]).items():
            if name not in found or fault.order < found[name].order:
                found[name] = fault
    return found


# component. moves: what moves in it. how: what brings it. gone: [Fault] that the update
# takes away. left: how many critical ones it leaves.
Row = collections.namedtuple("Row", "component moves how gone left")


def compare(images, moved, scans):
    """([Row], {component: its critical faults that no update takes away}, [what could not
    be looked at]). images: {set: {component: [image]}}, the pinned ones under CURRENT.
    moved: {set: {component: [what moves in it]}}. scans: {image: scan}."""
    rows, left, unknown = [], {}, []
    for name, pinned in images[CURRENT].items():
        try:
            now = of_images(pinned, scans)
        except ValueError as exc:
            unknown.append("%s (%s)" % (name, exc))
            continue
        repaired = set()
        for each, how in SETS.items():
            if name not in moved.get(each, {}):
                continue
            moves = moved[each][name]
            try:
                if name not in images.get(each, {}):
                    raise ValueError("its images are not known")
                after = of_images(images[each][name], scans)
            except ValueError as exc:
                unknown.append("%s (%s)" % (", ".join(moves), exc))
                continue
            gone = sorted((fault for key, fault in now.items() if key not in after),
                          key=lambda fault: fault.order)
            repaired |= {fault.id for fault in gone}
            if gone:
                rows.append(Row(name, moves, how, gone,
                                sum(fault.level == LEVELS[0] for fault in after.values())))
        still = sum(fault.level == LEVELS[0] for key, fault in now.items() if key not in repaired)
        if still:
            left[name] = still
    rows.sort(key=lambda row: (row.gone[0].order[:2],
                               -sum(fault.level == LEVELS[0] for fault in row.gone),
                               -len(row.gone), row.component))
    return rows, left, unknown


def _cell(text):
    return one_line(str(text)).replace("|", "\\|")


def _named(fault):
    return "%s in `%s`%s" % (_cell(fault.id), _cell(fault.package).replace("`", "'"),
                             ", **exploited**" if fault.exploited else "")


def report(rows, left, unknown, looked, partly=()):
    """The Markdown for the run. looked: how many images were scanned. partly: the
    components that may start images that nobody names."""
    parts = ["## Known faults inside the images of the components"]
    if rows:
        parts.append(
            "These updates take away faults that are rated critical or high, or that are used in "
            "attacks. Whether one can be used in a k4all cluster is not known: a scanner looks at "
            "versions, not at how a program is started.")
        table = ["| Component | Update | Kind | Critical | High | The worst |",
                 "|---|---|---|---|---|---|"]
        for row in rows:
            critical = sum(fault.level == LEVELS[0] for fault in row.gone)
            table.append("| %s | %s | %s | %d | %d | %s |" % (
                _cell(row.component), _cell(", ".join(row.moves)), row.how, critical,
                len(row.gone) - critical, "; ".join(map(_named, row.gone[:NAMED]))))
        parts.append("\n".join(table))
    else:
        parts.append("No update of a component that is out today takes away a critical or high one.")
    if left:
        parts.append("Critical ones that no update takes away yet, so there is nothing to do: %s."
                     % ", ".join("%s %d" % each for each in sorted(left.items())))
    if unknown:
        parts.append("**Not looked at**, so nothing is known of them:\n\n"
                     + "\n".join("- " + one_line(each) for each in unknown))
    parts.append("%d images were looked at, in their amd64 build. Not among them: %spackages that "
                 "an image does not list, such as the QEMU of KubeVirt. That one has its own check "
                 "in the watch." % (looked, "some images that no manifest names (of %s), and "
                                         % ", ".join(partly) if partly else ""))
    return "\n\n".join(parts) + "\n"
