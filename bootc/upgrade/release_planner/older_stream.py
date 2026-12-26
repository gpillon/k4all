# SPDX-License-Identifier: GPL-3.0-or-later
"""A patch of the stream before a minor that was given up (k4all#413, ADR-0019).

While v2.9.0 is given up and v2.10.0 is not there yet, v2.8.4 can still go out. main has
the content of v2.9.0, so v2.8.4 must not come from main: a node would get what was
given up under another number. It comes from a branch that starts at the tag of the
Latest release, with the fixes picked from main. Nothing here asks git or the network.

When Latest is a cluster patch, its tag is on main, and its tree can have changes of the
host that no image has shipped. The new patch has an image of its own and would ship them.

problems() refuses only what is certain. Git does not know why the minor was given up, or
whether a revert took back all of it, so look_at() says what a person has to look at. The
schedule promotes no such patch, whatever these two say: needs_a_person().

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


def needs_a_person(facts, version, listed):
    """Why the schedule does not promote ``version``, or None for a release that surely comes
    from main. ``listed`` can lack the given-up minor, so GitHub is asked too: on-main.json of
    promote-facts.sh. What nobody could read is no yes."""
    gone = above(version, listed)
    if gone:
        return ("%s comes from a branch, and a person looks at it before it is Latest: it is a patch of the "
                "stream before %s, which was given up, and no check can tell whether it has what was wrong "
                "there. Read each point \"%s, to look at\"" % (version, gone, version))
    try:
        on_main = facts.json("%s/on-main.json" % version)["onMain"]
    except (FactError, KeyError, TypeError):
        on_main = None
    if on_main is True:
        return None
    if on_main is not False:
        return ("%s may come from a branch, and a person looks at it before it is Latest: nobody could read "
                "whether main has the commit of its tag. The next run asks again" % version)
    return ("%s comes from a branch, and a person looks at it before it is Latest: main does not have the commit "
            "of its tag. When nobody merged its release branch yet, merge it with a merge commit, and the "
            "promotion of the next Thursday takes %s. When it is a patch of an older stream, put the given-up "
            "minor into `givenUp` on main, and the next run says what to look at (docs/releasing.md, \"Giving up "
            "a minor\")" % (version, version))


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

    def commits(rows):
        return all(SHA.fullmatch(row["commit"]) and isinstance(row["subject"], str) for row in rows)
    try:
        right = (branch["latest"] == latest and isinstance(branch["hasLatest"], bool)
                 and commits(branch["fromMain"]) and commits(branch["own"])
                 and all(SHA.fullmatch(source["commit"]) and isinstance(source["onMain"], bool)
                         and brought(source["fragments"]) and brought(source["pull"])
                         for row in branch["own"] for source in row["sources"])
                 and all(shas(row["reverts"]) and row["same"] in (
                     (True, False) if row["sources"] or row["reverts"] else (None,)) for row in branch["own"])
                 and shas(branch["takenBack"])
                 and (isinstance(branch["image"], str) if branch["unshipped"]
                      else branch["image"] is None or isinstance(branch["image"], str))
                 and commits(branch["unshipped"])
                 and all(shas(row["commits"]) and brought(row["fragments"]) and set(row["left"]) <= set(row["paths"])
                         for row in branch["unshipped"])
                 and all(isinstance(path, str) for row in branch["own"] + branch["unshipped"] for path in row["paths"])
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
    """[(change, its class or None, [its files of the host that are not as in the last image])]
    of the changes of the host that no image has shipped, and that the new patch has."""
    found = []
    for change in branch["unshipped"]:
        host = fragments.touched(REPO, change["paths"]).get("host")
        if host:
            found.append((change, _class_of(change["fragments"]), [path for path in host if path in change["left"]]))
    return found


def _is_taken_back(change, branch):
    """Whether somebody says that ``change`` was taken back: its merge, or all that it merged."""
    inner = set(change["commits"]) - {change["commit"]}
    return change["commit"] in branch["takenBack"] or bool(inner) and inner <= set(branch["takenBack"])


def _class_of_pick(row, name="fragments"):
    """The class of what an own commit picks, or, with "pull", of the pull requests that this is
    only a part of."""
    return _class_of([each for source in row["sources"] for each in source[name]])


def _says_why(row, branch):
    """Whether an own commit says where its change comes from: a commit that it picked, or
    one that it takes back."""
    return row["sources"] or row["reverts"] and \
        set(row["reverts"]) <= {commit for change in branch["unshipped"] for commit in change["commits"]}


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
    minor = [change for change, its_class, left in _first_shipped(branch)
             if its_class == "minor" and left and not _is_taken_back(change, branch)]
    if minor:
        found.append(Problem(
            "%s would ship %s of `class: minor`: %s is a cluster patch, its tag is on main, and no image "
            "has %s yet: %s" % (version, _many(minor, "change", "changes"), latest,
                                "it" if len(minor) == 1 else "them", _commits(minor)),
            "take each of them back on the branch: use git revert (a merge needs -m 1), or pick the commit of "
            "main that reverted it, if that one is not of `class: minor` itself, and keep the line \"This "
            "reverts commit SHA\"", branch=True))
    picked = [row for row in branch["own"]
              if _class_of_pick(row) == "minor" and fragments.touched(REPO, row["paths"])]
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


def look_at(version, listed, branch):
    """[a sentence]: what a person looks at before the yes, because git cannot judge it. A
    component that the given-up minor moved too can be the reason why it was given up. What a
    message calls a revert can leave a part. A commit that is not what its source on main is
    has a conflict that somebody solved, or something that somebody added. A release that this
    one takes over came from main, and the branch has only what somebody picked."""
    found, latest, others = [], branch["latest"], []
    for name, old, new in _moved(branch["pins"]):
        gone = _moved_in(name, version, listed, branch)
        found.append("it %s%s" % (
            "moves %s from %s to %s" % (name, old, new) if old else "brings the new %s %s" % (name, new),
            ", and %s moved it too: this can be why %s was given up" % (gone, gone) if gone else ""))
    for row in branch["own"]:
        if row["sources"]:
            its_class, whole = _class_of_pick(row), _class_of_pick(row, "pull")
            said = ["`class: %s`" % its_class] if its_class else []
            if whole and whole != its_class:
                said.append("a part of a pull request of `class: %s`" % whole)
            text = "is picked from main, " + (", ".join(said) or "no class known")
        elif row["reverts"]:
            text = "takes back a change of %s" % latest
        else:
            continue
        if not fragments.touched(REPO, row["paths"]):
            text += ". It changes neither the host nor the release manifest"
        if row["same"] is False:
            text += ". It is not %s" % ("the same change as on main, or the lines around it are others"
                                        if row["sources"] else "the exact opposite of that change")
        found.append("%s %s" % (_commits([row]), text))
    for change, its_class, left in _first_shipped(branch):
        if its_class == "minor":
            found.append("%s, `class: minor`, is in %s, a cluster patch, and no image has it. %s" % (
                _commits([change]), latest,
                "Not as in %s, the last image: %s%s" % (
                    branch["image"], ", ".join(map(code, left)),
                    ". A commit says that it was taken back" if _is_taken_back(change, branch) else "")
                if left else "Each of its files of the host is as in %s, the last image" % branch["image"]))
        elif left:
            others.append("%s, %s" % (_commits([change]), "`class: %s`" % its_class if its_class else "no class known"))
    if others:
        found.append("it is the first image with %s of the host that %s, a cluster patch, has: %s" % (
            _many(others, "other change", "other changes"), latest, "; ".join(others)))
    found += ["it takes %s over, so its branch needs each change of %s" % (old, old)
              for old in sorted(listed, key=versions.release_key)
              if (listed[old].field, listed[old].next) == (candidates.TAKEN_OVER, version)]
    return ["%s, to look at: %s" % (version, text) for text in found]


def look(facts, name, version, latest, listed):
    """([Problem], [what a person looks at]) of ``version``. Nothing for a release that no
    given-up minor is newer than. name: the file of branch-facts.py. FactError."""
    if not above(version, listed):
        return [], []
    if listed[version].kind == "cluster":
        return problems(version, latest, listed, None), []
    branch = check(facts.json(name), latest)
    return problems(version, latest, listed, branch), look_at(version, listed, branch)
