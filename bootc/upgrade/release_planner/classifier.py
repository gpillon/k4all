# SPDX-License-Identifier: GPL-3.0-or-later
"""What main would ship, per track (k4all#245). Used by `classify` and by the
watch.

A change is one that came to main since the track's last release: the commits
of one merged pull request, or a commit that came without one. Its class is
what its change fragment says. Only one kind of change needs no fragment: a
bump of the release bot that touches the release manifest and not the host is
of class cluster. Not when it had a fragment and that was deleted: the
fragment may have said another class.

GitHub names only the pull request that was merged into main. Those merged into
its branch before that show up as their fragments in its diff: the latest class
among them and its own is the class of the whole. One of a later class makes
`class: cluster` wrong.

A cluster patch ships main's whole release manifest: there is no filtered one
(k4all#300, R-11). So a manifest change of class node or minor that no node
patch or minor has shipped yet stops the cluster track. A change of the host
alone does not: a cluster patch has no image to ship it with (k4all#230, story
44). The line between the two is the area `manifest` of change-areas.yaml.

The release commit of a node patch or a minor deletes the fragments of what it ships. Until
that release is the Latest one, its changes are still among those since the Latest one. They
ask for nothing, and are under `onItsWay`, by their release: releases.yaml lists it, and does
not block it or give it up. A release that was Latest and was taken back is none of them: the
next one ships its changes again, so their fragments have to come back. While such a release
waits, no cluster patch is cut: main's manifest has what is in it.

A minor that was given up leaves its content on main (k4all#413). Until the next minor
is Latest, main ships in no patch, whatever the fragments say.

Facts, written by watch-facts/classify.sh: classify-<track>.json (the output
of fetch-changes.py) and classify-pre-reboot.json (the output of
`release-planner.py pre-reboot`, since the last node patch or minor).
"""

import collections
import os

from release_planner import candidates, cluster_patches, fragments, given_up, promotion
from release_planner.commands.fragment import described
from release_planner.facts import FactError
from release_planner.versions import release_key

TRACKS = ("cluster", "node")
# The login GitHub gives the App of the release automation. It is read from
# the pull request: the author of a commit can be made up.
RELEASE_BOT = "k4all-release-bot[bot]"
# What ships a change of a class that a cluster patch cannot ship.
SHIPS_WITH = {"node": "the next node patch", "minor": "the next minor"}

# One change of main. number, author, merged: of its pull request, or None. releases: those
# that are tagged on it, as fetch-changes.py has them.
Change = collections.namedtuple("Change", "name number author merged paths releases")


def last_releases(latest, releases):
    """{track: tag}: where the changes of each track start.

    ``latest`` is GitHub's Latest release: a candidate that was never promoted
    shipped nothing. The node track starts at the last node patch or minor,
    which is one of ``releases`` of releases.yaml: a cluster patch is not in
    that list. ValueError when there is no answer.
    """
    top = release_key(latest)
    if top is None:
        raise ValueError("the latest release %r is not a final k4all release" % latest)
    nodes = [entry["version"] for entry in releases
             if not entry.get("blocked") and release_key(entry["version"])
             and release_key(entry["version"]) <= top]
    if not nodes:
        raise ValueError("releases.yaml has no release up to %s" % latest)
    return {"cluster": latest, "node": max(nodes, key=release_key)}


def _changes(doc):
    """(since, [Change], the versions that have a tag) of a fetch-changes.py file."""
    try:
        since, found = doc["since"], {}
        for row in doc["changes"]:
            number, commit = row["pullRequest"], row["commit"]
            name = "#%d" % number if number else "commit %s" % commit[:7]
            # a rebased pull request has several commits
            change = found.setdefault(number or commit, Change(
                name, number, row["author"], row.get("merged"), [], []))
            change.paths.extend(row["paths"])
            change.releases.extend(row.get("releases", []))
    except (KeyError, TypeError):
        raise FactError("the changes since the last release are not in the format "
                        "of fetch-changes.py") from None
    return since, list(found.values()), doc.get("tags")


def _gave_up(facts, since):
    """The newest minor after ``since`` that releases.yaml gives up, or None. FactError."""
    path = facts.repo_path(cluster_patches.RELEASES)
    if not os.path.exists(path):
        return None             # as cluster_patches.of_repo()
    try:
        gone = given_up.read(cluster_patches.load(path))
    except ValueError as exc:
        raise FactError("releases.yaml: %s" % exc) from None
    return max((version for version in gone if given_up.is_minor(version)
                and release_key(version) > release_key(since)), key=release_key, default=None)


def _on_their_way(facts, every, since, tags):
    """[(where in ``every``, version)] of the node patches and minors that wait to become the
    Latest release: they ship what is there and before it. One without a tag gets it on the
    last change at the earliest. FactError."""
    try:
        listed, _ = candidates.entries(cluster_patches.load(facts.repo_path(cluster_patches.RELEASES)))
        nodes = {version for version, entry in listed.items() if entry.kind == "node" and not entry.why}
        # taken back: it is out, or has the record of its promotion
        found = [(at, release["tag"]) for at, change in enumerate(every) for release in change.releases
                 if release["tag"] in nodes and release["prerelease"] is not False
                 and not any(map(promotion.RECORD.fullmatch, release["assets"]))]
        return found + [(len(every) - 1, version) for version in candidates.on_its_way(since, nodes, listed)
                        if version not in tags]
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise FactError("which release is on its way: %s" % exc) from None


def _shipped_by(facts, every, since, tags):
    """{the name of a change: the release of _on_their_way() that ships it}: those whose
    fragment a release commit took away, before the release has its tag. FactError."""
    gone = {}
    for at, change in enumerate(every):
        path = change.number and fragments.path_of(change.number)
        if not path or os.path.lexists(facts.repo_path(path)):
            continue
        # the last one that touched it deleted it
        deleted = max((n for n in range(at + 1, len(every)) if path in every[n].paths), default=None)
        if deleted is not None and cluster_patches.RELEASES in every[deleted].paths:
            gone[change.name] = deleted
    waiting = _on_their_way(facts, every, since, tags) if gone else []
    found = {name: next((version for n, version in waiting if n >= deleted), None)
             for name, deleted in gone.items()}
    return {name: version for name, version in found.items() if version}


def waits_for_the_promotion(result):
    """[why no cluster patch is cut from main], one for each release of `onItsWay`."""
    return ["%s is not the Latest release yet, and it ships %s: a cluster patch would take them "
            "along without its image" % (version, _numbers(numbers))
            for version, numbers in result["onItsWay"].items()]


def _numbers(numbers):
    return ", ".join("#%d" % number for number in numbers)


def waits_for_a_minor(result):
    """Why main ships in no patch, or None."""
    return result["gaveUp"] and (
        "%s was given up, and main has its content: that ships with the next minor. An urgent patch "
        "comes from a branch (docs/releasing.md, \"Giving up a minor\")" % result["gaveUp"])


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


def _inside(repo, change, every):
    """What came inside ``change``, from the fragments in its diff of pull
    requests that are not in ``every`` themselves: ({number: Fragment}, why
    others are wrong, the paths of those that a later change deleted). One
    that ``change`` deleted says nothing. The tree is read, so a later pull
    request can correct a fragment."""
    listed = {other.number for other in every}
    after = {path for other in every[every.index(change) + 1:] for path in other.paths}
    found, problems, deleted = {}, [], []
    for path in sorted(set(change.paths)):
        inner = fragments.number_of(path)
        if inner is None or inner == change.number or inner in listed:
            continue
        try:
            fragment = fragments.load(repo, inner)
        except fragments.FragmentError as exc:
            problems.append(str(exc))
            continue
        if fragment is None:
            deleted += [path] if path in after else []
        elif fragment.release_class == "cluster" and fragment.pre_reboot:
            problems.append("`%s` contradicts itself: a `class: cluster` change cannot be "
                            "`preReboot: true`" % path)
        else:
            found[inner] = fragment
    return found, problems, deleted


def _with_inside(repo, change, every, fragment, areas):
    """(Fragment, the number inside that its class is from or None, red
    reasons) of ``change``, whose own is ``fragment``: the latest class among
    it and what came inside wins. ``class: cluster`` is then wrong for a change
    of the release manifest. Any class but the latest may be wrong too when a
    fragment was deleted later, which may have said a later one."""
    name, release_class, source = change.name, fragment.release_class, None
    found, problems, deleted = _inside(repo, change, every)
    for inner, other in found.items():
        if fragments.CLASSES.index(other.release_class) > fragments.CLASSES.index(release_class):
            release_class, source = other.release_class, inner
    if areas and release_class != fragments.CLASSES[-1]:
        problems += ["it is of class %s, but the fragment `%s` in its diff was deleted "
                     "later: put it back in a new pull request" % (release_class, path)
                     for path in deleted]
    if fragment.release_class == "cluster" and "manifest" in areas:
        problems += [
            "it is of class cluster, but its diff has the fragment of #%d, which says "
            "`class: %s`: in a new pull request, give %s that class, or correct the "
            "fragment of #%d if it is wrong" % (inner, other.release_class, name, inner)
            for inner, other in found.items() if other.release_class != "cluster"]
    return fragment._replace(release_class=release_class), source, problems


def _class_of(repo, change, areas, every):
    """(Fragment or None, the number inside that its class is from or None, red
    reason or None) of one change of ``every``."""
    name, number, author = change[:3]
    if number is None:
        return None, None, ("%s touches %s and came without a pull request, so nobody "
                            "classified it" % (name, described(areas))) if areas else None
    try:
        fragment = fragments.load(repo, number)
    except fragments.FragmentError as exc:
        return None, None, "%s: %s" % (name, exc)
    if fragment:
        problems = fragments.contradictions(fragment, areas)
    elif author == RELEASE_BOT and set(areas) == {"manifest"}:
        path = fragments.path_of(number)
        if any(path in other.paths for other in every):
            return None, None, (
                "%s touches %s, and its change fragment `%s` was deleted: put it back in a new "
                "pull request"
                % (name, described(areas), path))
        fragment, problems = fragments.Fragment("cluster", False), []
    elif areas:
        return None, None, ("%s has no change fragment, and touches %s: add `%s` in a new pull "
                            "request (see CONTRIBUTING.md)"
                            % (name, described(areas), fragments.path_of(number)))
    else:
        return None, None, None
    fragment, source, more = _with_inside(repo, change, every, fragment, areas)
    problems += more
    return fragment, source, "%s: %s" % (name, "; ".join(problems)) if problems else None


def _held_by(change, release_class, source):
    """Why no cluster patch is cut while the pull request of ``change`` waits.
    ``source``: the one inside it that its class is from, or None."""
    number = change.number
    because = ", because #%d inside it is," % source if source else ""
    return {"pullRequest": number, "class": release_class, "since": change.merged,
            "reason": "#%d is `class: %s`%s and changes the release manifest, which a cluster "
                      "patch ships whole: it ships with %s"
                      % (number, release_class, because, SHIPS_WITH[release_class])}


def classify(track, facts):
    """The verdict for ``track``; `classify --help` documents its fields."""
    result = {"track": track, "since": None, "class": None, "preReboot": None,
              "preRebootWhy": [], "included": [], "later": [], "onItsWay": {}, "gaveUp": None,
              "red": []}
    if track == "cluster":
        result.update(waitsFor=[], mayCut=False)
    # Older than the Latest release, newer than the last OS image: a cluster
    # patch shipped those of class cluster. One of a later class still waits.
    before = []
    try:
        since, changes, tags = _changes(facts.json("classify-%s.json" % track))
        if track == "cluster":
            names = {change.name for change in changes}
            before = [change for change in _changes(facts.json("classify-node.json"))[1]
                      if change.name not in names]
        result["gaveUp"] = _gave_up(facts, since)
        every = before + changes
        shipped = _shipped_by(facts, every, since, tags)
    except FactError as exc:
        result["red"].append("could not check what the %s track would ship: %s" % (track, exc))
        return result
    result["since"] = since

    classes = set()
    for change in every:
        name, number = change[:2]
        areas = fragments.touched(facts.repo, change.paths)
        if track == "cluster" and "manifest" not in areas:
            if "host" in areas and number:
                result["later"].append(number)
            continue
        if name in shipped:
            result["onItsWay"].setdefault(shipped[name], []).append(number)
            continue
        fragment, source, problem = _class_of(facts.repo, change, areas, every)
        later = track == "cluster" and fragment and fragment.release_class != "cluster"
        if later:
            result["later"].append(number)
            result["waitsFor"].append(_held_by(change, fragment.release_class, source))
        if problem:
            result["red"].append(problem)
        elif not later and fragment and change not in before:
            result["included"].append(number)
            classes.add(fragment.release_class)
        if track == "node" and fragment and fragment.pre_reboot:
            result["preRebootWhy"].append("the fragment of %s" % name)
    for numbers in [result["included"], result["later"], *result["onItsWay"].values()]:
        numbers.sort()

    if track == "cluster":
        result["class"] = "cluster" if classes else None
        result["preReboot"] = False         # it ships no upgrade tool
        result["waitsFor"].sort(key=lambda held: held["pullRequest"])
        result["mayCut"] = not (result["waitsFor"] or result["onItsWay"] or result["gaveUp"]
                                or result["red"])
        return result
    # with no change at all, a node patch still brings Fedora's updates
    result["class"] = "minor" if "minor" in classes or result["gaveUp"] else "node"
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
                           ("for a later class of release", result["later"])):
        if numbers:
            out.append("%s, %s: %s" % (name, title, _numbers(numbers)))
    out += ["%s, in %s, which is not the Latest release yet: %s"
            % (name, version, _numbers(numbers)) for version, numbers in result["onItsWay"].items()]
    out += ["%s waits, nothing is cut: %s" % (name, held["reason"])
            for held in result.get("waitsFor", [])]
    if waits_for_a_minor(result):
        out.append("%s waits, no patch is cut from main: %s" % (name, waits_for_a_minor(result)))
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
