# SPDX-License-Identifier: GPL-3.0-or-later
"""When the node track prepares a node patch, and what is in its pull request (k4all#262).

A node patch is a new OS image: Fedora's updates and the newest CRI-O patch, which each
build takes by itself; the newest patches of the pins of the node image (Kubernetes, helm);
and everything on main since the last release with an image. So the pull request has the
moved build arguments, the entry in `releases` of releases.yaml, the notes, the shared row of
docs/upgrades.md, and it takes out the change fragments of what it ships. Never a new minor
of Kubernetes or a new major of Fedora: the policy has no such update in line, and
wrong_plan() looks again.

What stands in the way of a release is in cut.py and in_flight.py, for both tracks. The
facts are the ones of cut.py, and with `node` and `packages` of bootc/upgrade/cut-facts.sh:

  node-upstream.json         upstream's versions of the pins of the node image
  main-runs.json             the last builds of main: [{id, event, conclusion, created_at}]
  pre-reboot-releases.json   of `release-planner.py pre-reboot --releases`
  manifests/VERSION.yaml     the release manifest of each release of the newest stream
  packages.json              {old, new: {image, created, packages: ["name<TAB>version"]}}: the
                             packages of the last release's image, and of main's newest one
"""

import collections
import datetime
import os
import re

from release_planner import bumps, classifier, cluster_patches, cluster_track, code, cut, entry
from release_planner import fragments, in_flight, ladder, last_runs, versions
from release_planner.entries import EntryError
from release_planner.facts import FactError, read_file
from release_planner.holds import HOLDS, load_holds
from release_planner.manifest_edit import EditError
from release_planner.policy import (MANIFEST, POLICY, PinError, PolicyError, build_args, load_pinned,
                                    load_policy)
from release_planner.release_notes import REPOSITORY
from release_planner.releases_edit import put_node_patch

CONTAINERFILE = "bootc/Containerfile"
# A build of main runs each day, and each push starts one.
FRESH = datetime.timedelta(days=3)
BUILDS = ("push", "schedule", "workflow_dispatch")
# Their versions are in the entry: main's image has the ones before the move.
PINNED = ("kubeadm", "kubelet", "kubectl")
FRAGMENT = "class: node\npreReboot: false\n"
FIELDS = ("version", "kind", "minFrom", "kubernetes", "crio", "fedora", "syncManifest", "automatic")
DOCS = "https://github.com/gpillon/k4all/blob/main/docs/releasing.md" \
    "#the-node-track-prepares-a-node-patch"
START = "`gh workflow run node-track.yaml --ref main -f dry_run=false`"

# The node patch that main would be. previous: the last release with an image. fields: of its
# entry. moves: the build arguments. included: {pull request: its class}. early: whether main
# changed the work before the reboot. gone, stays: the numbers of the change fragments.
Patch = collections.namedtuple(
    "Patch", "version previous fields moves included early gone stays")
# old, new: {name: versions}. rows: [(name, old, new)] of what differs.
Packages = collections.namedtuple("Packages", "old new rows built")


# --- may it be made now ----------------------------------------------------------------
def quarter(day):
    return day.year, (day.month - 1) // 3 + 1


def _row(doc, version):
    [row] = [row for row in doc["releases"]
             if versions.tool().normalize_version(row["version"]) == version]
    return row


def _images(doc):
    """[version] of the releases with an image that are not blocked, the oldest first."""
    normalize = versions.tool().normalize_version
    return sorted((normalize(row["version"]) for row in doc["releases"] if not row.get("blocked")),
                  key=versions.tool().parse_version)


def of_the_quarter(doc, dates, today):
    """(version, day) of the newest release with an image that was tagged in the quarter of
    ``today``, or None. FactError."""
    for version in reversed(_images(doc)):
        if version in dates:
            day = datetime.date.fromisoformat(dates[version][:10])
            if quarter(day) == quarter(today):
                return version, day
    return None


def red_main(runs, now):
    """The Hold of a main whose newest build failed, or None. FactError when nobody knows."""
    ended = [run for run in runs if run["event"] in BUILDS
             and run["conclusion"] in ("success", "failure")]
    last = max(ended, key=lambda run: run["created_at"], default=None)
    if last is None or in_flight.too_old(last["created_at"], now, FRESH):
        raise FactError("whether main is green: no build of it passed or failed for %d days"
                        % FRESH.days)
    if last["conclusion"] == "success":
        return None
    return in_flight.Hold(
        "main is red: [its newest build](%s/actions/runs/%d) failed" % (REPOSITORY, int(last["id"])),
        in_flight.too_old(last["created_at"], now), last["created_at"])


def _held(moves, facts, names):
    """[Hold] for the updates of ``moves`` that a person holds. Its reason is a note among
    people, so only the sentence for everybody is told. FactError."""
    try:
        holds = load_holds(facts.repo_path(HOLDS), names)
    except EntryError as exc:
        raise FactError(str(exc)) from None
    return [in_flight.Hold("%s %s is held until %s in holds.yaml%s" % (
        hold.component, hold.version, hold.expires, hold.public and ": " + hold.public.rstrip(".") or ""),
        False, None) for move in moves for hold in holds
        if hold.component == move["name"] and facts.today < hold.expires
        and bumps.parse(hold.version) == bumps.parse(move["to"])]


def _a_minor(ships, facts):
    """The Hold of a main that is a minor, or None."""
    if ships["class"] != "minor":
        return None
    if ships["gaveUp"]:
        return in_flight.Hold(classifier.waits_for_a_minor(ships), False, None)
    found = [number for number, name in _classes(ships, facts).items() if name == "minor"]
    return in_flight.Hold("what main ships is a minor release and no node patch%s: a person makes it"
                          % (found and " (%s)" % _links(found) or ""), False, None)


# --- what is in it ------------------------------------------------------------------------
def _classes(ships, facts):
    """{pull request: the class that its fragment says}. FactError."""
    try:
        return {number: getattr(fragments.load(facts.repo, number), "release_class", "cluster")
                for number in ships["included"]}
    except fragments.FragmentError as exc:
        raise FactError(str(exc)) from None


def entries(facts):
    """The entries of the policy that the node track may move."""
    return [each for each in load_policy(facts.repo_path(POLICY)) if each.track == "node"]


def _updates(facts):
    """(moves, red reasons, lines) of the pins of the node image. A move: {pin, from, to,
    name}. FactError."""
    found = bumps.decide(entries(facts), load_pinned(facts.repo_path),
                         facts.json("node-upstream.json")["sources"], facts.today)
    groups, left = cluster_track.choose(found, "node")
    red = ["could not check the updates of %(name)s: %(error)s" % each for each in found["errors"]]
    lines = left + ["%s %s → %s does not move, %s" % (each["name"], each["from"], each["to"], why)
                    for each, why in [(each, "it is out of line: " + ", ".join(each["why"]))
                                      for each in found["outOfLine"]]
                    + [(each, "not yet: " + each["why"]) for each in found["notYet"] if each["group"]]]
    return [dict(pin, name=update["name"]) for group in groups for update in group["updates"]
            for pin in update["pins"]], red, lines


def with_moves(text, moves):
    """The Containerfile ``text`` with other values of its build arguments. EditError."""
    for move in moves:
        line = "ARG %s=%%s" % move["pin"].removeprefix("ARG ")
        text, times = re.subn("(?m)^%s$" % re.escape(line % move["from"]),
                              lambda _, new=line % move["to"]: new, text)
        if times != 1:
            raise EditError("bootc/Containerfile has not one line `%s`" % (line % move["from"]))
    return text


def min_from(doc, version, previous, early):
    """The oldest release that may skip to ``version``: as for the ``previous`` one, or a
    newer one when that would skip a release that changed the work before the reboot
    (ADR-0012). early: pre-reboot-releases.json. FactError."""
    key, row = versions.release_key, _row(doc, previous)
    oldest = previous if row["kind"] == "minor" else versions.tool().normalize_version(row["minFrom"])
    for release in _images(doc):
        if key(oldest) < key(release) < key(version):
            if release not in early:
                raise FactError("whether %s changed the work before the reboot" % release)
            if early[release]:
                oldest = release
    return oldest


def sync(doc, version, oldest, tags, facts):
    """Whether the cluster needs the release manifest of ``version``: not when each release
    that a cluster can come from has the same. FactError."""
    key, normalize = versions.release_key, versions.tool().normalize_version

    def manifest(path):
        try:
            return read_file(path, dict, yaml=True)
        except ValueError as exc:
            raise FactError(str(exc)) from None
    new = manifest(facts.repo_path(MANIFEST))
    before = [normalize(row["version"]) for name in ("releases", "clusterPatches")
              for row in doc.get(name) or []]
    # a blocked one too: it may have been out before
    return any(manifest(os.path.join(facts.directory, "manifests", each + ".yaml")) != new
               for each in before if each in tags and key(oldest) <= key(each) < key(version))


def _fragments(facts, included):
    """(the numbers of the change fragments that go, and that stay). One goes when its change
    is on main since the last image, alone or inside another one. One of a pull request that
    is still open stays: somebody put it on main for that one. FactError."""
    folder = facts.repo_path(fragments.CHANGES)
    there = {fragments.number_of("%s/%s" % (fragments.CHANGES, name))
             for name in (os.listdir(folder) if os.path.isdir(folder) else ())} - {None}
    changes = facts.json("classify-node.json")["changes"]
    shipped = {row["pullRequest"] for row in changes} | set(included) | {
        fragments.number_of(path) for row in changes for path in row["paths"]}
    gone = (there & shipped) - {pull["number"] for pull in facts.json("pulls.json")}
    return sorted(gone), sorted(there - gone)


def make(facts, world, ships, moves):
    """The Patch, for a main with nothing in the way. FactError."""
    version = cut.version_of(world)
    previous = entry.image_release(world.doc, version)
    if ships["since"] != previous:
        raise FactError("the changes are the ones since %s, and the last image is the one of %s"
                        % (ships["since"], previous))
    with open(facts.repo_path(CONTAINERFILE), encoding="utf-8", newline="") as fh:
        text = with_moves(fh.read(), moves)
    args = dict(re.findall(r"(?m)^ARG (\w+)=(\S+)$", text))
    oldest = min_from(world.doc, version, previous, facts.json("pre-reboot-releases.json"))
    fields = dict(zip(FIELDS, (
        version, "patch", oldest, args["KUBERNETES_VERSION"], args["CRIO_MINOR"],
        int(args["FEDORA_MAJOR"]), sync(world.doc, version, oldest, world.tags, facts), True)))
    row = _row(world.doc, previous)
    for name in ("crio", "fedora"):
        if fields[name] != row[name]:
            raise FactError("main has %s %s and %s has %s: that is a minor release, and a person "
                            "makes it" % (name, fields[name], previous, row[name]))
    if bumps.parse(fields["kubernetes"])[:2] != bumps.parse(row["kubernetes"])[:2]:
        raise FactError("main has Kubernetes %s and %s has %s: that is a minor release, and a person "
                        "makes it" % (fields["kubernetes"], previous, row["kubernetes"]))
    return Patch(version, previous, fields, moves, _classes(ships, facts), ships["preRebootWhy"],
                 *_fragments(facts, ships["included"]))


# --- Fedora's packages ---------------------------------------------------------------------
def packages(doc, now):
    """The Packages of packages.json. FactError."""
    sides = []
    for side in ("old", "new"):
        found = {}
        for line in doc[side]["packages"]:
            match = re.fullmatch(r"([\w.+-]+)\t([\w.+:~^-]+)", line, re.ASCII)
            if not match:
                raise FactError("the packages of %s are not a list of names and versions" % side)
            found.setdefault(match[1], []).append(match[2])
        if len(found) < 2:
            raise FactError("the image %s has no list of packages" % code(doc[side]["image"]))
        sides.append({name: ", ".join(sorted(each)) for name, each in found.items()})
    built = doc["new"]["created"][:19] + "Z"
    if in_flight.too_old(built, now, FRESH):
        raise FactError("the newest image of main is of %s, so its packages are not Fedora's of today"
                        % built[:10])
    old, new = sides
    rows = [(name, old.get(name), new.get(name)) for name in sorted({**old, **new})
            if old.get(name) != new.get(name) and name not in PINNED]
    return Packages(old, new, rows, built[:10])


# --- the texts -------------------------------------------------------------------------------
def _links(numbers):
    return ", ".join("[#%d](%s/pull/%d)" % (number, REPOSITORY, number) for number in numbers)


def _listed(names):
    return " and ".join(filter(None, [", ".join(names[:-1]), names[-1]]))


def _between(doc, patch, name):
    """[version] in the list ``name`` that a node or a cluster can come from."""
    key, normalize = versions.release_key, versions.tool().normalize_version
    found = [normalize(row["version"]) for row in doc.get(name) or [] if not row.get("blocked")]
    return [each for each in found
            if key(patch.fields["minFrom"]) <= key(each) < key(patch.version)]


def graph_notes(patch, doc, moves, operator):
    """The short notes of the entry, which the Upgrades page shows."""
    old, new = _row(doc, patch.previous), patch.fields
    said = entry.said_of([move for move in moves if move.entry.name != entry.OPERATOR])
    return ("A new OS image with Fedora's updates: each node reboots into it. Kubernetes %s%s, CRI-O %s, "
            "Fedora %s. It comes with %s %s.%s The release notes have what changes, and the new "
            "images for a mirror." % (
                new["kubernetes"], "" if old["kubernetes"] == new["kubernetes"] else
                " (from %s)" % old["kubernetes"], new["crio"], new["fedora"], entry.OPERATOR, operator,
                " Updates of the cluster's components: %s." % said if said else ""))


def _versions(patch, doc, found):
    old, new = _row(doc, patch.previous), patch.fields
    rows = [("Kubernetes", old["kubernetes"], new["kubernetes"]),
            ("Fedora", old["fedora"], "%s, with its updates" % new["fedora"])]
    for title, names in (("CRI-O", ("cri-o" + new["crio"], "cri-o")), ("Kernel", ("kernel-core", "kernel"))):
        name = next((name for name in names if name in found.new), None)
        if name is None:
            raise FactError("the image of main has no package %s" % names[0])
        rows.append((title, found.old.get(name, "none"), found.new[name]))
    rows += [(move["name"], move["from"], move["to"]) for move in patch.moves
             if move["name"] != "kubernetes"]
    return "\n".join("| %s | %s | %s |" % row for row in rows)


def _upgrading(patch, doc):
    new, before = patch.fields, _between(doc, patch, "releases")
    kubeadm = [each for each in before if _row(doc, each)["kubernetes"] != new["kubernetes"]]
    patches = _between(doc, patch, "clusterPatches")
    lines = ["Nodes on %s go straight here. A node on an older release goes through %s first."
             % (_listed(before), new["minFrom"]),
             "From %s the hop runs kubeadm for Kubernetes %s before the reboot, and each control plane "
             "restarts its static pods once." % (_listed(kubeadm), new["kubernetes"]) if kubeadm else
             "The hop runs no kubeadm.",
             "The cluster gets the release manifest of this release after the first hop."
             if new["syncManifest"] else
             "The release manifest is the one that the cluster has: its components do not change."]
    if patches and new["syncManifest"]:
        lines.append("A cluster that did not take %s gets what they bring too: read their release "
                     "notes first." % _listed(patches))
    if patch.early:
        lines.append("The upgrade tool's work before the reboot changes in this release. It counts "
                     "for the hops that start from here.")
    return "\n".join("- " + line for line in lines)


CLASSES = {"node": "On the nodes", "cluster": "In the cluster"}


def notes(patch, doc, sections, found):
    """docs/release-notes/VERSION.md. sections: what `release-notes changes` prints."""
    changes = ["- %s: %s." % (title, _links(numbers)) for name, title in CLASSES.items()
               for numbers in [sorted(n for n, each in patch.included.items() if each == name)] if numbers]
    rows = "\n".join("| %s | %s | %s |" % (name, old or "new", new or "removed")
                     for name, old, new in found.rows)
    return (
        "%s is a node patch: it has a new OS image, and each node reboots into it.\n\n"
        "The release automation of k4all made this release and these notes. Read upstream's notes of a "
        "component that is important for you before you update.\n\n"
        "### The nodes\n\n| Part | From (%s) | To |\n|---|---|---|\n%s\n\n"
        "### Upgrading\n\n%s\n\n%s\n"
        "### Fedora packages\n\n%s\n\n"
        "### Changes in k4all\n\n%s\n" % (
            patch.version, patch.previous, _versions(patch, doc, found), _upgrading(patch, doc), sections,
            "These packages changed since %s, on x86-64, in the image that was built from `main` on %s. The "
            "image of the release is built later, and can have newer ones.\n\n<details><summary>%d "
            "packages</summary>\n\n| Package | From | To |\n|---|---|---|\n%s\n\n</details>"
            % (patch.previous, found.built, len(found.rows), rows) if rows else
            "No package changed in the image that was built from `main` on %s. The image of the release is "
            "built later, and can have newer ones." % found.built,
            "\n".join(changes) or "None since %s." % patch.previous))


def title(version):
    return "chore(release): %s" % version


def body(patch, lines, run_url):
    """The text of the pull request. lines: what does not move, and why."""
    new = patch.fields
    said = ["`%s` %s → %s" % (move["pin"], move["from"], move["to"]) for move in patch.moves] or [
        "no pin of the node image moves: the build takes Fedora's and CRI-O's updates by itself"]
    said.append("`minFrom: %s`, `syncManifest: %s`"
                % (new["minFrom"], str(new["syncManifest"]).lower()))
    if patch.early:
        said.append("`main` changed the work before the reboot (%s): the release after this one gets a "
                    "`minFrom` that names it" % ", ".join(code(why) for why in patch.early))
    if patch.gone:
        said.append("the change fragments of what it ships go: %s"
                    % ", ".join("#%d" % number for number in patch.gone))
    if patch.stays:
        said.append("these fragments stay, because their pull request is open, or is no change since "
                    "%s: %s" % (patch.previous, ", ".join("#%d" % number for number in patch.stays)))
    said += lines
    return (
        "The node track prepares %s, a node patch: `main` as it is now, with a new OS image.\n\n%s\n\n"
        "The bot started a build of this branch: it makes the image and the ISOs, and tests a fresh "
        "install and the hops in VMs. It publishes no release. Look at it among the checks.\n\n"
        "**A person merges this**, when the checks and that build are green, and then tags `%s` on the "
        "merge. The tag ships all that `main` has then. When a change of the nodes or of the release "
        "manifest came to `main` after this was written, the notes do not have it, and `syncManifest` can "
        "be wrong: start the track again first, with %s.\n\n"
        "The next run of the track writes this pull request new, from `main` as it is then. To "
        "keep it as it is, add the label `hold`, make it a draft, or ask for changes in a review.\n\n"
        "[How the node track prepares a node patch](%s) · [The run](%s)\n"
        % (patch.version, "\n".join("- " + line for line in said), patch.version, START, DOCS, run_url))


def closing(run_url):
    return ("The release bot closes this: this quarter has a node patch already, so its files are not "
            "the ones of the next release any more. [The run](%s) says which one.\n\n"
            "[How the node track prepares a node patch](%s)\n" % (run_url, DOCS))


# --- the files --------------------------------------------------------------------------------
def files(patch, texts, graph, text):
    """{path: text}. texts: {path: text} of main. graph: the short notes. text: the notes.
    EditError, ValueError."""
    written = put_node_patch(texts[cluster_patches.RELEASES], patch.fields, graph)
    out = {cluster_patches.RELEASES: written, entry.NOTES % patch.version: text,
           ladder.DOCS: ladder.write(texts[ladder.DOCS], cluster_patches.load_text(written))}
    if patch.moves:
        out[CONTAINERFILE] = with_moves(texts[CONTAINERFILE], patch.moves)
    return out


SOURCES = (cluster_patches.RELEASES, ladder.DOCS, CONTAINERFILE)


def wrong_version(world, version, doc):
    """Why ``version`` cannot be tagged, as texts. doc: releases.yaml with its entry."""
    tool = versions.tool()
    return entry.taken(version, world.tags, {release.tag for release in world.releases}) + [
        "%s cannot be the next release: %s" % (version, why) for why in entry.follows(
            version, world.latest, world.tags, doc, world.was_latest, world.published)] \
        + tool.validate_graph(tool.load_graph(doc)) + cluster_patches.read(doc)[1]


def wrong_plan(texts, written, version, moves, gone, policy, pinned):
    """Why ``written``, {path: text} of a job that ran other people's programs, is not what
    the node track makes of main's ``texts``, as texts. Taken as they are, because a person
    reads and merges them: the notes, the short ones of the entry, `minFrom` and `syncManifest`."""
    import yaml
    notes_path, wrong = entry.NOTES % version, []
    expected = {cluster_patches.RELEASES, ladder.DOCS, notes_path} | ({CONTAINERFILE} if moves else set())
    if set(written) != expected or not all(isinstance(number, int) for number in gone):
        return ["it has other files than the ones of a node patch"]
    wrong += cluster_track.wrong_moves(moves, policy, pinned, "node")
    row = yaml.safe_load(written[cluster_patches.RELEASES])["releases"][-1]
    if tuple(row) != FIELDS + ("notes",) or (row["version"], row["kind"], row["automatic"]) != (
            version, "patch", True):
        return wrong + ["the last entry of releases.yaml is not the one of %s" % version]
    patch = Patch(version, None, {name: row[name] for name in FIELDS}, moves, {}, [], gone, [])
    made = files(patch, texts, row["notes"], written[notes_path])
    wrong += ["%s is not main's with the node patch and nothing else" % path
              for path in made if made[path] != written[path]]
    args = build_args(made.get(CONTAINERFILE, texts[CONTAINERFILE]))
    if [args.get("ARG " + name) for name in ("KUBERNETES_VERSION", "CRIO_MINOR", "FEDORA_MAJOR")] != [
            row["kubernetes"], row["crio"], str(row["fedora"])]:
        wrong.append("the entry of %s does not have the versions of the image" % version)
    return wrong


# --- the decision ------------------------------------------------------------------------------
def last_chance(event, today):
    """Whether no later run of the clock comes in this quarter."""
    return event == "schedule" and not last_runs.node_track_is_due(
        event, today + datetime.timedelta(days=7))


def decide(facts, now, event, sections):
    """(cut.Plan, the Patch or None). action: nothing, wait, stop or write. sections(world):
    as for cut.decide()."""
    plan, patch = cut.Plan(cut.STOP, None, None, {}, [], [], [], {}, None, None), None
    try:
        world = cut.read_world(facts, now, "node")
        plan = plan._replace(pull=world.pull, lines=list(world.left_out))
        failed = red_main(facts.json("main-runs.json"), now)
        ships = classifier.classify("node", facts)
        moves, unread, lines = _updates(facts)
        holds = world.holds + [hold for hold in (failed, _a_minor(ships, facts)) if hold] \
            + _held(moves, facts, {each.name for each in load_policy(facts.repo_path(POLICY))})
        done = of_the_quarter(world.doc, facts.json("tag-dates.json"), now.date())
        plan = plan._replace(waits=[hold.why for hold in holds],
                             since={hold.why: hold.since for hold in holds},
                             lines=plan.lines + lines + classifier.lines(ships))
        red = ships["red"] + unread
        key = versions.release_key
        if done or world.holds and key(_images(world.doc)[-1]) > key(world.latest):
            # The pull request of a release takes the fragments out: until it is the Latest one,
            # its changes look like ones that nobody classified.
            red = [why for why in red if why.startswith("could not check")]
        if done:
            said = "This quarter has a new OS image already: %s, of %s" % done
            return plan._replace(action=cut.NOTHING, lines=[said] + plan.lines, red=red), None
        hanging = [hold for hold in holds if hold.hangs or last_chance(event, now.date())]
        plan = plan._replace(
            red=red + [hold.why + cut.since(hold.since) + (
                "" if hold.hangs else ". No later run of this quarter comes by itself: when that is "
                "over, start %s" % START) for hold in hanging],
            waits=[hold.why for hold in holds if hold not in hanging])
        if plan.red or plan.waits:
            return plan._replace(action=cut.STOP if plan.red else cut.WAIT), None
        patch = make(facts, world, ships, moves)
        text, problems = sections(world)
        found = packages(facts.json("packages.json"), now)
        components, operator, _ = cut.moves_of(facts)
        texts = {path: cut.read_text(facts.repo_path(path)) for path in SOURCES}
        made = files(patch, texts, graph_notes(patch, world.doc, components, operator),
                     notes(patch, world.doc, text, found))
        wrong = wrong_version(world, patch.version,
                              cluster_patches.load_text(made[cluster_patches.RELEASES]))
        plan = plan._replace(version=patch.version, image=patch.previous, files=made,
                             red=problems + wrong)
        return plan._replace(action=cut.STOP if plan.red else cut.WRITE), patch
    except (FactError, EditError, PolicyError, PinError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        why = str(exc) if isinstance(exc, (FactError, EditError, PolicyError, PinError)) else \
            "the facts are not in the format of cut-facts.sh: %r" % exc
        return plan._replace(action=cut.STOP, red=plan.red + ["could not check: %s" % why]), None
