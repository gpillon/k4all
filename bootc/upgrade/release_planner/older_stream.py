# SPDX-License-Identifier: GPL-3.0-or-later
"""A patch of the stream before a minor that was given up (k4all#413, ADR-0019).

While v2.9.0 is given up and v2.10.0 is not there yet, v2.8.4 can still go out. main has
the content of v2.9.0, so v2.8.4 must not come from main: a node would get what was
given up under another number. It comes from a branch that starts at the tag of the
Latest release, with the fixes picked from main. Nothing here asks git or the network.

When Latest is a cluster patch, its tag is on main, and its tree can have changes of the
host that no image has shipped. The new patch has an image of its own and would ship them.

The facts are of branch-facts.py: which commits the release has that Latest does not have,
where each comes from, and the versions that it pins.
"""

import re

from release_planner import REPO, candidates, code, fragments, versions
from release_planner.candidates import Problem
from release_planner.facts import FactError

# What the release commit of a patch changes, and no other commit brings from main.
OWN_FILES = ("bootc/upgrade/releases.yaml", "bootc/upgrade/acceptances.yaml")
OWN_FOLDERS = ("bootc/upgrade/changes/", "docs/")
SHA = re.compile(r"[0-9a-f]{40}")
SHOWN = 5       # commits and files that a message names


def above(version, listed):
    """The newest release of a given-up minor that is newer than ``version``, or None.
    listed: {version: candidates.Entry}."""
    key = versions.release_key
    return max((other for other in listed if key(other) > key(version)
                and candidates.of_given_up_minor(other, listed)), key=key, default=None)


def too_early(minor, latest, has_rules):
    """The Problem of a minor whose stream before it could not get a patch, or None. Such a
    patch is built with the code of its branch, so the Latest release has to have these rules
    before a minor is tagged. has_rules: what promote-facts.sh found in its tree."""
    if has_rules:
        return None
    stream = "v%d.%d" % versions.release_key(latest)[:2]
    return Problem("%s is a minor, and when it is given up no urgent patch of %s could go out: %s, the "
                   "Latest release, does not have the rules for one (k4all#413)" % (minor, stream, latest),
                   wait="a patch of %s that is cut from main now is Latest" % stream)


def read_rules(facts, latest):
    """What older-stream.json of promote-facts.sh says. FactError."""
    found = facts.json("older-stream.json")
    if not isinstance(found, dict) or found.get("latest") != latest \
            or not isinstance(found.get("olderStream"), bool):
        raise FactError("older-stream.json is not about %s" % latest)
    return found["olderStream"]


def _is_own(path):
    return path in OWN_FILES or path.startswith(OWN_FOLDERS)


def _some(texts):
    texts = list(texts)
    more = len(texts) - SHOWN
    return ", ".join(texts[:SHOWN]) + (", and %d more" % more if more > 0 else "")


def _commits(rows):
    return _some("%s (%s)" % (code(row["subject"]), row["commit"][:12]) for row in rows)


def _many(rows, one, many):
    return "%d %s" % (len(rows), one if len(rows) == 1 else many)


def check(branch, latest):
    """``branch``, when it has the form of branch-facts.py. FactError."""
    def shas(found):
        return all(SHA.fullmatch(sha) for sha in found)

    def brought(found):
        return all(isinstance(each["path"], str) and isinstance(each["text"], str) for each in found)

    def compared(row, names):
        return shas(row["reverts"]) and row["same"] in ((True, False) if names else (None,))

    def commits(rows):
        return all(SHA.fullmatch(row["commit"]) and isinstance(row["subject"], str) for row in rows)
    try:
        right = (branch["latest"] == latest and isinstance(branch["hasLatest"], bool)
                 and commits(branch["fromMain"]) and commits(branch["own"])
                 and all(isinstance(path, str) for row in branch["own"] for path in row["paths"])
                 and all(SHA.fullmatch(source["commit"]) and isinstance(source["onMain"], bool)
                         and all(map(shas, source["undoes"]))
                         and source["same"] in ((True, False) if source["undoes"] else (None,))
                         and isinstance(source["paths"], list)
                         and brought(source["fragments"]) and brought(source["pull"])
                         for row in branch["own"] for source in row["sources"])
                 and all(compared(row, row["sources"] or row["reverts"]) for row in branch["own"])
                 and (isinstance(branch["image"], str) if branch["unshipped"]
                      else branch["image"] is None or isinstance(branch["image"], str))
                 and commits(branch["unshipped"])
                 and all(shas(row["commits"]) and brought(row["fragments"])
                         and compared(row, row["reverts"]) for row in branch["unshipped"])
                 and all(isinstance(path, str) for row in branch["unshipped"] for path in row["paths"])
                 and all(isinstance(version, str) for name in ("own", "main", "latest")
                         for version in branch["pins"][name].values())
                 and all(isinstance(version, str) for gone in branch["gaveUp"].values()
                         for name in ("before", "own") for version in gone[name].values()))
    except (KeyError, TypeError, AttributeError):
        right = False
    if not right:
        raise FactError("not the facts of branch-facts.py after %s" % latest)
    return branch


def _pin(version):
    """A key for the version of a component, or None when it is none."""
    tool, text = versions.tool(), version.split("+", 1)[0]
    return tool.parse_version(text) if tool.is_version(text) else None


def _moved(pins):
    """[(component, its version in Latest or None, its version now)]."""
    return [(name, pins["latest"].get(name), version) for name, version in sorted(pins["own"].items())
            if pins["latest"].get(name) != version]


def _moved_in(name, version, listed, branch):
    """The newest given-up release above ``version`` that moved the component ``name``, or
    None. One that nobody could compare counts: it can have moved it."""
    gone = [other for other in listed if versions.release_key(other) > versions.release_key(version)
            and candidates.of_given_up_minor(other, listed)]
    for other in sorted(gone, key=versions.release_key, reverse=True):
        pins = branch["gaveUp"].get(other)
        if pins is None or pins["before"].get(name) != pins["own"].get(name):
            return other
    return None


def _newer_than_main(pins):
    found = []
    for name, _, version in _moved(pins):
        on_main = pins["main"].get(name)
        if on_main is not None and _pin(version) and _pin(on_main) and _pin(version) > _pin(on_main):
            found.append("%s %s (main has %s)" % (name, version, on_main))
    return found


def _taken_back(branch):
    """The commits of `unshipped` that bring nothing: main or the branch took them back, or
    they are the exact revert of others of them. Who takes a revert back brings again what
    that one took."""
    gone, exact, took = set(), set(), {}

    def undo(commit):
        gone.add(commit)
        for other in took[commit]:
            redo(other)

    def redo(commit):
        if commit not in exact:
            gone.discard(commit)
        for other in took[commit]:
            undo(other)

    def named(changes, reverts):
        """Those of ``changes`` that ``reverts`` name: on main, or all that they merged."""
        return [old for old in changes if old["commit"] in reverts
                or set(old["commits"]) - {old["commit"]} and set(old["commits"]) - {old["commit"]} <= reverts]

    before = []
    for change in branch["unshipped"]:
        reverts = set(change["reverts"])
        found = named(before, reverts)
        took[change["commit"]] = [old["commit"] for old in found]
        for old in found:
            undo(old["commit"])
        if found and change["same"] and reverts <= {name for old in found for name in old["commits"]}:
            exact.add(change["commit"])
            gone.add(change["commit"])
        before.append(change)
    for row in branch["own"]:
        picked = {source["commit"] for source in row["sources"]}
        # a pick has the message of its source, so the first level is there twice
        for levels in [[row["reverts"]]] + [source["undoes"] for source in row["sources"]]:
            for level, reverts in enumerate(levels):
                for change in named(branch["unshipped"], set(reverts)):
                    # what a revert took back comes again when somebody takes the revert back
                    (redo if level % 2 else undo)(change["commit"])
        for change in branch["unshipped"]:
            if picked & set(change["commits"]):
                redo(change["commit"])
    return gone


def _class_of(brought):
    """The latest class of the change fragments ``brought``, or None when nobody can tell: a
    pull request that collects others has theirs too. One that cannot be read can say any
    class, but no later one than `minor`."""
    found, latest = [], fragments.CLASSES[-1]
    for each in brought:
        try:
            found.append(fragments.parse(each["text"], each["path"]).release_class)
        except fragments.FragmentError:
            found.append(None)
    if None in found and latest not in found:
        return None
    return max(filter(None, found), key=fragments.CLASSES.index, default=None)


def _first_shipped(branch):
    """([the changes of `class: minor`], [the other ones]) of the host that no image has
    shipped, and that the image of the new patch has."""
    gone, minor, other = _taken_back(branch), [], []
    for change in branch["unshipped"]:
        if change["commit"] not in gone and "host" in fragments.touched(REPO, change["paths"]):
            (minor if _class_of(change["fragments"]) == "minor" else other).append(change)
    return minor, other


def _picked_of_a_minor(branch):
    """([the own commits that pick a change of `class: minor`], [those that pick one commit
    of such a pull request], [those with a fragment that nobody can read]), of those that
    change something for a cluster. What a cluster patch has in its tree is in
    _first_shipped()."""
    there = {commit for change in branch["unshipped"] for commit in change["commits"]}
    whole, part, unread = [], [], []
    for row in branch["own"]:
        sources = [source for source in row["sources"] if source["commit"] not in there]
        if not fragments.touched(REPO, row["paths"]):
            continue
        if any(_class_of(source["fragments"]) == "minor" for source in sources):
            whole.append(row)
        elif any(_class_of(source["pull"]) == "minor" for source in sources):
            part.append(row)
        elif any(brought and _class_of(brought) is None
                 for source in sources for brought in (source["fragments"], source["pull"])):
            unread.append(row)
    return whole, part, unread


def _says_why(row, branch):
    """Whether an own commit says where its change comes from: a commit that it picked, or
    one that it takes back."""
    return row["sources"] or row["reverts"] and \
        set(row["reverts"]) <= {change["commit"] for change in branch["unshipped"]}


def problems(version, latest, listed, branch):
    """[Problem]: why ``version``, older than a minor that was given up, may not be built or
    promoted. listed: as in candidates.problems(). branch: check()ed facts, or None when they
    are of no use because it is a cluster patch."""
    gone = above(version, listed)
    start = ("start its branch at the tag %s again, and pick only its fixes from main "
             "(git cherry-pick -x)" % latest)
    if listed[version].kind == "cluster":
        return [Problem("%s is a cluster patch, which only main can build, and main has the content of "
                        "%s, which was given up" % (version, gone),
                        "list it in `releases`, as a patch with an image of its own, on a branch that "
                        "starts at the tag %s" % latest, branch=True)]
    found = []
    if not branch["hasLatest"]:
        found.append(Problem("%s does not contain %s, the Latest release" % (version, latest), start,
                             branch=True))
    if branch["fromMain"]:
        found.append(Problem(
            "%s has %s of main that %s does not have, and main has the content of %s, which was given "
            "up: %s" % (version, _many(branch["fromMain"], "commit", "commits"), latest, gone,
                        _commits(branch["fromMain"])), start, branch=True))
    minor, _ = _first_shipped(branch)
    if minor:
        found.append(Problem(
            "%s would ship %s of `class: minor`: %s is a cluster patch, its tag is on main, and no image "
            "has %s yet: %s" % (version, _many(minor, "change", "changes"), latest,
                                "it" if len(minor) == 1 else "them", _commits(minor)),
            "take each of them back on the branch: use git revert (a merge needs -m 1), or pick the commit of "
            "main that reverted it, if that one is not of `class: minor` itself, and keep the line \"This "
            "reverts commit SHA\"", branch=True))
    picked, _, _ = _picked_of_a_minor(branch)
    if picked:
        found.append(Problem(
            "%s picks %s of `class: minor` from main, which only a minor can bring: %s" % (
                version, _many(picked, "change", "changes"), _commits(picked)),
            start + ". When a change needs no minor, correct the `class` of its change fragment on main: the "
            "file in bootc/upgrade/changes/ with the number of its pull request", branch=True))
    unnamed = [row for row in branch["own"]
               if not _says_why(row, branch) and not all(map(_is_own, row["paths"]))]
    if unnamed:
        found.append(Problem(
            "%s has %s without the line that names the source on main: %s" % (
                version, _many(unnamed, "commit", "commits"), _commits(unnamed)),
            "pick them from main with git cherry-pick -x, or, after a conflict, write the line "
            "\"(cherry picked from commit SHA)\" in the message", branch=True))
    early = [row for row in branch["own"]
             if not all(source["onMain"] for source in row["sources"])]
    if early:
        found.append(Problem(
            "%s has %s whose source is not on main: %s" % (
                version, _many(early, "commit", "commits"), _commits(early)),
            "merge the fix into main first: the next minor comes from there, and would lose it",
            branch=True))
    newer = _newer_than_main(branch["pins"])
    if newer:
        found.append(Problem(
            "%s pins a newer version than main: %s. The next minor comes from main, and would take it "
            "back" % (version, _some(newer)), "move it on main first, or not here", branch=True))
    return found


def compare_by_hand(version, listed, branch):
    """[a sentence]: what git cannot tell. The schedule promotes no release that has one. A
    component that the given-up minor moved too can be the reason why it was given up, and
    so can a change of the host that went out in it for the first time. A commit that is not
    what its source on main is has a conflict that somebody solved, or something that
    somebody added. A release that this one takes over came from main, and the branch has
    only what somebody picked."""
    found = []
    for row in _moved(branch["pins"]):
        gone = _moved_in(row[0], version, listed, branch)
        if gone:
            found.append("%s moves %s, and %s moved it too: check by hand that this is not why %s was "
                         "given up" % (version, _moves([row]), gone, gone))
    _, first = _first_shipped(branch)
    if first:
        gone = above(version, listed)
        found.append(
            "%s is the first image of its stream with %s of the host, which %s, a cluster patch, has in its "
            "tree, and which went out in %s: %s. Check by hand that none of this is why %s was given up"
            % (version, _many(first, "change", "changes"), branch["latest"], gone, _commits(first), gone))
    _, part, unread = _picked_of_a_minor(branch)
    found += ["%s: its commit %s is a part of a pull request of `class: minor`: check by hand that this "
              "part does not need a minor" % (version, _commits([row])) for row in part]
    found += ["%s: its commit %s has a change fragment on main that has no readable class: check by hand "
              "that it does not need a minor" % (version, _commits([row])) for row in unread]
    there = {commit for change in branch["unshipped"] for commit in change["commits"]}
    found += ["%s: its commit %s picks a revert of main that is not the exact opposite of the change that it "
              "takes back: check by hand what is left of that change" % (version, _commits([row]))
              for row in branch["own"] if any(
                  source["same"] is False and there & set().union(*source["undoes"][::2])
                  for source in row["sources"])]
    for row in branch["own"]:
        if row["same"] is not False:
            continue
        known = {path for source in row["sources"] for path in source["paths"]} | {
            path for change in branch["unshipped"] if change["commit"] in row["reverts"]
            for path in change["paths"]}
        other = [path for path in row["paths"] if path not in known and not _is_own(path)]
        found.append("%s: its commit %s is not %s%s: check by hand that this is only %s" % (
            version, _commits([row]),
            "the same change as its source on main, or the lines around it are others" if row["sources"]
            else "the exact opposite of the change that it takes back",
            ", and it changes other files too (%s)" % _some(map(code, other)) if other else "",
            "the fix" if row["sources"] else "that change"))
    taken = [old for old in listed if (listed[old].field, listed[old].next) == (
        candidates.TAKEN_OVER, version)]
    return found + ["%s takes %s over: check by hand that its branch has each change of %s" % (
        version, old, old) for old in sorted(taken, key=versions.release_key)]


def _moves(moved):
    return ", ".join("%s from %s to %s" % (name, old, new) if old else "the new %s to %s" % (name, new)
                     for name, old, new in moved)


def brings(version, latest, branch):
    """What a person reads before the tag, or before the promotion."""
    picked, moved = [row for row in branch["own"] if row["sources"]], _moved(branch["pins"])
    return "%s comes from a branch that starts at %s, with %s%s" % (
        version, latest, "%s: %s" % (_many(picked, "change of main", "changes of main"),
                                     _commits(picked)) if picked else "no change of main",
        ". It moves %s" % _moves(moved) if moved else "")


def look(facts, name, version, latest, listed):
    """([Problem], [what to compare by hand], [what it brings]) of ``version``. Nothing for a
    release that no given-up minor is newer than. name: the file of branch-facts.py.
    FactError."""
    if not above(version, listed):
        return [], [], []
    if listed[version].kind == "cluster":
        return problems(version, latest, listed, None), [], []
    branch = check(facts.json(name), latest)
    return (problems(version, latest, listed, branch), compare_by_hand(version, listed, branch),
            [brings(version, latest, branch)])
