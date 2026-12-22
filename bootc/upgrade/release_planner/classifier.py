# SPDX-License-Identifier: GPL-3.0-or-later
"""What main would ship, per track (k4all#245). Used by `classify` and by the
weekly watch.

A change is one that came to main since the track's last release: the commits
of one merged pull request, or a commit that came without one. Its class is
what its change fragment says. Only one kind of change needs no fragment: a
bump of the release bot that touches the release manifest and not the host is
of class cluster.

Facts, written by watch-facts/classify.sh: classify-<track>.json (the output
of fetch-changes.py) and classify-pre-reboot.json (the output of
`release-planner.py pre-reboot`, since the last node release).
"""

import re

from release_planner import fragments
from release_planner.commands.fragment import described
from release_planner.facts import FactError

TRACKS = ("cluster", "node")
# The login GitHub gives the App of the release automation. It is read from
# the pull request: the author of a commit can be made up.
RELEASE_BOT = "k4all-release-bot[bot]"
VERSION = re.compile(r"v(\d+)\.(\d+)\.(\d+)")


def version(tag):
    """The numbers of a final release's tag, or None."""
    found = VERSION.fullmatch(tag)
    return tuple(int(part) for part in found.groups()) if found else None


def last_releases(latest, releases):
    """{track: tag}: where the changes of each track start.

    ``latest`` is GitHub's Latest release: a candidate that was never promoted
    shipped nothing. The node track starts at the newest release with an image
    of its own, which is one of ``releases`` of releases.yaml: a cluster patch
    is not in that list. ValueError when there is no answer.
    """
    top = version(latest)
    if top is None:
        raise ValueError("the latest release %r is not a final k4all release" % latest)
    nodes = [entry["version"] for entry in releases
             if not entry.get("blocked") and version(entry["version"])
             and version(entry["version"]) <= top]
    if not nodes:
        raise ValueError("releases.yaml has no release up to %s" % latest)
    return {"cluster": latest, "node": max(nodes, key=version)}


def _changes(doc):
    """(since, [(name, number, author, paths)]) of a fetch-changes.py file."""
    try:
        since, found = doc["since"], {}
        for row in doc["changes"]:
            number, commit = row["pullRequest"], row["commit"]
            name = "#%d" % number if number else "commit %s" % commit[:7]
            # a rebased pull request has several commits
            _, _, _, paths = found.setdefault(number or commit,
                                              (name, number, row["author"], []))
            paths.extend(row["paths"])
    except (KeyError, TypeError):
        raise FactError("the changes since the last release are not in the format "
                        "of fetch-changes.py") from None
    return since, list(found.values())


def _pre_reboot(facts, since):
    """What the detector found changed before the reboot since ``since``."""
    doc = facts.json("classify-pre-reboot.json")
    if not isinstance(doc, dict) or not isinstance(doc.get("changed"), bool) \
            or not isinstance(doc.get("changes"), list):
        raise FactError("no answer of the pre-reboot detector")
    if doc.get("since") != since:
        raise FactError("the pre-reboot detector compared with %s, not with %s"
                        % (doc.get("since"), since))
    return doc["changes"]


def _class_of(repo, name, number, author, areas):
    """(Fragment or None, red reason or None) of one change."""
    if number is None:
        return None, ("%s touches %s and came without a pull request, so nobody "
                      "classified it" % (name, described(areas))) if areas else None
    try:
        fragment = fragments.load(repo, number)
    except fragments.FragmentError as exc:
        return None, "%s: %s" % (name, exc)
    if fragment:
        problems = fragments.contradictions(fragment, areas)
        return fragment, "%s: %s" % (name, "; ".join(problems)) if problems else None
    if author == RELEASE_BOT and set(areas) == {"manifest"}:
        return fragments.Fragment("cluster", False), None
    if areas:
        return None, ("%s has no change fragment, and touches %s: add `%s` in a new pull "
                      "request (see CONTRIBUTING.md)"
                      % (name, described(areas), fragments.path_of(number)))
    return None, None


def classify(track, facts):
    """The verdict for ``track``; `classify --help` documents its fields."""
    result = {"track": track, "since": None, "class": None, "preReboot": None,
              "preRebootWhy": [], "included": [], "waiting": [], "red": []}
    # Older than the Latest release, newer than the last OS image: a cluster
    # patch shipped those of class cluster and left out the others, which main's
    # manifest still has.
    before = []
    try:
        since, changes = _changes(facts.json("classify-%s.json" % track))
        if track == "cluster":
            names = {name for name, *_ in changes}
            before = [change for change in _changes(facts.json("classify-node.json"))[1]
                      if change[0] not in names]
    except FactError as exc:
        result["red"].append("could not check what the %s track would ship: %s" % (track, exc))
        return result
    result["since"] = since

    classes = set()
    for change in before + changes:
        name, number, author, paths = change
        areas = fragments.touched(facts.repo, paths)
        if track == "cluster" and "manifest" not in areas:
            if "host" in areas and number:
                result["waiting"].append(number)
            continue
        fragment, problem = _class_of(facts.repo, name, number, author, areas)
        waits = track == "cluster" and fragment and fragment.release_class != "cluster"
        if waits:
            result["waiting"].append(number)
        elif problem:
            result["red"].append(" ".join(problem.split()))     # one line, whatever the path
        elif fragment and change not in before:
            result["included"].append(number)
            classes.add(fragment.release_class)
        if track == "node" and fragment and fragment.pre_reboot:
            result["preRebootWhy"].append("the fragment of %s" % name)
    result["included"].sort()
    result["waiting"].sort()

    if track == "cluster":
        result["class"] = "cluster" if classes else None
        result["preReboot"] = False         # it ships no upgrade tool
        return result
    # with no change at all, a node patch still brings Fedora's updates
    result["class"] = "minor" if "minor" in classes else "node"
    checked = True
    try:
        result["preRebootWhy"] = _pre_reboot(facts, since) + result["preRebootWhy"]
    except FactError as exc:
        checked = False
        result["red"].append("could not check the work before the reboot: %s" % exc)
    result["preReboot"] = True if result["preRebootWhy"] else False if checked else None
    return result


def lines(result):
    """``result`` without its red reasons, as lines of a report."""
    if result["since"] is None:
        return []
    name = "%s track" % result["track"].capitalize()
    pre_reboot = {True: "true", False: "false", None: "unknown"}[result["preReboot"]]
    out = ["**%s**, since %s: %s, `preReboot: %s`%s" % (
        name, result["since"],
        "class `%s`" % result["class"] if result["class"] else "nothing to ship",
        pre_reboot, ", without what is red" if result["red"] else "")]
    for title, numbers in (("included", result["included"]),
                           ("waiting for a later class of release", result["waiting"])):
        if numbers:
            out.append("%s, %s: %s" % (name, title,
                                       ", ".join("#%d" % number for number in numbers)))
    if result["class"] == "minor":
        out.append("%s: this is a minor release and no node patch, so a human publishes it"
                   % name)
    if result["preReboot"]:
        out.append("%s: the work before the reboot changed (%s). %s" % (
            name, ", ".join(result["preRebootWhy"]),
            "No release can skip a minor, so no `minFrom` moves for it"
            if result["class"] == "minor" else
            "So this node patch keeps its `minFrom`, and every release after it needs a "
            "`minFrom` that names it or a newer one (ADR-0012)"))
    return out
