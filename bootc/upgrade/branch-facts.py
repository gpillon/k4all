#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Where a release of an older stream comes from, for release_planner/older_stream.py.

    branch-facts.py LATEST COMMIT > branch.json
    branch-facts.py --fragments LATEST COMMIT > fragments.json

It applies no rule. LATEST is the tag of the Latest release. COMMIT is the one that the
new release is built from: HEAD, or refs/tags/TAG. It writes

    latest           LATEST
    hasLatest        whether COMMIT contains the commit of LATEST
    fromMain         the commits of main in COMMIT that LATEST does not have, the newest
                     first: [{commit, subject}]
    own              its other commits that LATEST does not have, the oldest first:
                     [{commit, subject, paths, sources, reverts, same}]. paths: what it
                     changes, and of a merge only what it has from no side. reverts: the
                     commits that its message names, in the line of `git revert`. same:
                     whether its patch is the one of its sources, or, when it has none, the
                     opposite of what it reverts, by `git patch-id`; null when it names none.
                     The lines around a change count, and whitespace too. What each release
                     writes for itself does not.
                     sources: the commits that its message names, in the line of
                     `git cherry-pick -x`: [{commit, onMain, fragments, pull}]. fragments:
                     [{path, text}] of the change fragments that a commit brings, and of the
                     one with the number of its pull request, which can have come to main
                     later. The text is the last one that main had. pull: those of the pull
                     request that the source is one commit of, or [] when main got it alone
    image            the image release of LATEST when that is a cluster patch, or null
    unshipped        what a cluster patch has in its tree and no image has, the oldest
                     first: the commits on the first-parent line of main from `image` to
                     LATEST, [{commit, subject, paths, commits, fragments, left}]. commits: it
                     and those that it merged. left: those of `paths` that are in COMMIT not
                     as in `image`
    takenBack        the commits that a message after `image` says to revert: of the commits in
                     COMMIT, and of those in the merges that it picked. That is no proof
    pins             {own, main, latest}: {component: version} of the three release
                     manifests
    gaveUp           {version: {before, own}}: the same of each release newer than LATEST
                     that main gives up and that has a tag, and of the commit where its
                     line and the one of LATEST part

With --fragments it writes the changes that COMMIT ships and no image up to LATEST has, for
`next-release`:

    latest           LATEST
    fragments        [{path, text}] of each change fragment that a commit after the image
                     release adds, changes or deletes. The text is the last one that the
                     history of COMMIT has: a release deletes those of what it ships, and
                     its content stays on main when it never comes out. One that the image
                     release has in its tree with the same text is not there: it shipped that

It asks git and nothing else, and fetches from `origin` what a shallow checkout does not
have. Exit 1, and no output, when a part cannot be read: a list with a gap would hide
a commit.
"""

import json
import os
import re
import subprocess
import sys

import yaml

from release_planner import fragments
from release_planner.older_stream import OWN_FILES, OWN_FOLDERS

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MANIFEST = "bootc/overlay/usr/local/share/k4all-release.yaml"
MAIN = "refs/remotes/origin/main"
RELEASES = "bootc/upgrade/releases.yaml"
FRAGMENT = re.compile(r"bootc/upgrade/changes/[1-9][0-9]*\.yaml")
# The number of its own pull request in a title: of a merge, and of a squash on main itself.
# Elsewhere a number at the end is often the one of an issue. A rebase leaves none.
MERGED = re.compile(r"^Merge pull request #([1-9][0-9]*)\b")
SQUASHED = re.compile(r"\(#([1-9][0-9]*)\)$")
REVERT = re.compile(r"^This reverts commit ([0-9a-f]{40})\b", re.M)
SOURCE = re.compile(r"^\(cherry picked from commit ([0-9a-f]{40})\)\s*$", re.M)


def git(repo, *args):
    return subprocess.run(("git", "-C", repo) + args, stdout=subprocess.PIPE,
                          encoding="utf-8", errors="replace", check=True).stdout


def is_ancestor(repo, old, new):
    proc = subprocess.run(("git", "-C", repo, "merge-base", "--is-ancestor", old, new), check=False)
    if proc.returncode not in (0, 1):
        raise subprocess.CalledProcessError(proc.returncode, proc.args)
    return proc.returncode == 0


def fetch(repo, latest):
    shallow = git(repo, "rev-parse", "--is-shallow-repository").strip() == "true"
    git(repo, "fetch", "--quiet", "--no-tags", *(("--unshallow",) if shallow else ()), "origin",
        "+refs/heads/main:" + MAIN, "+refs/tags/%s:refs/tags/%s" % (latest, latest))
    if git(repo, "rev-parse", "--is-shallow-repository").strip() != "false":
        raise ValueError("the checkout is still shallow")


def fetch_tag(repo, tag):
    git(repo, "fetch", "--quiet", "--no-tags", "origin", "+refs/tags/%s:refs/tags/%s" % (tag, tag))


def text_at(repo, path, *refs):
    """The file ``path`` at the first of ``refs`` that has it, or None."""
    for ref in filter(None, refs):
        if git(repo, "ls-tree", "--name-only", ref, "--", path):
            return git(repo, "show", "%s:%s" % (ref, path))
    return None


def image_of(repo, latest, old):
    """The image release of the cluster patch ``latest``, or None for a release that has
    an image of its own."""
    doc = yaml.safe_load(git(repo, "show", "%s:%s" % (old, RELEASES)))
    return next((str(row["imageRelease"]) for row in doc.get("clusterPatches") or []
                 if row["version"] == latest), None)


def title(repo, commit):
    return git(repo, "log", "-1", "--format=%s", commit).strip()


def last_text(repo, path, ref, *others):
    """The file ``path`` at ``ref``, or as its history had it last, or at the first of ``others``."""
    def newest(kind):
        """The newest commit that did this to the file, or None. -c: a merge can do it too, when
        somebody resolves a conflict. git names each merge, and the file only under those that did.
        --date-order: a commit is newer than the ones it comes after, also when its clock was late."""
        log = git(repo, "log", "--date-order", "--full-history", "-c", "--name-only", "--format=%x00%H",
                  "--diff-filter=" + kind, ref, "--", path)
        return next((words[0] for words in map(str.split, log.split("\0")) if len(words) > 1), None)

    # What the newest deletion took away. The newest commit that wrote the file can be the one of
    # a side that a merge did not take. A merge that never takes the file in leaves no deletion.
    gone = newest("D")
    return text_at(repo, path, ref, gone + "^" if gone else newest("AM"), *others)


def brought(repo, commit, paths, line):
    """The change fragments among ``paths``, what ``commit`` changes, and the one of its own
    pull request. One that it deletes is none. The text is the one of main, or the last one that
    main had, or the one of ``commit``. line: as in source()."""
    found = {path: commit for path in paths if FRAGMENT.fullmatch(path)
             and text_at(repo, path, commit) is not None}
    named = title(repo, commit)
    number = MERGED.search(named) or commit in line and SQUASHED.search(named)
    if number:
        found.setdefault(fragments.path_of(int(number.group(1))), None)
    for path, here in found.items():
        found[path] = last_text(repo, path, MAIN, here)
    return [{"path": path, "text": text} for path, text in sorted(found.items()) if text is not None]


def changed(repo, commit):
    """What ``commit`` changes on its line: of a merge, all that it brings."""
    return names(git(repo, "diff", "--name-only", "--no-renames", "-z", commit + "^1", commit))


def merged(commit):
    """The arguments of git for ``commit`` and those that it merged."""
    return commit, "^" + commit + "^1"


def reverts_in(repo, *commits):
    """What the messages of ``commits`` revert."""
    return REVERT.findall(git(repo, "log", "--format=%B", *commits))


def unshipped(repo, image, old, new, line):
    found, differ = [], set(names(git(repo, "diff", "--name-only", "--no-renames", "-z", image, new)))
    for one in git(repo, "rev-list", "--first-parent", "--reverse", old, "^" + image).split():
        paths = changed(repo, one)
        found.append({
            "commit": one, "subject": title(repo, one), "paths": paths,
            "commits": git(repo, "rev-list", *merged(one)).split(),
            "fragments": brought(repo, one, paths, line), "left": [path for path in paths if path in differ]})
    return found


def given_up(repo, latest, old):
    """`gaveUp`. The number of a release that never had a tag can be in the list too."""
    def key(version):
        return tuple(map(int, version[1:].split(".")))
    doc = yaml.safe_load(git(repo, "show", "%s:%s" % (MAIN, RELEASES)))
    newer = [row["version"] for row in doc.get("givenUp") or [] if key(row["version"]) > key(latest)]
    tagged = {line.partition("refs/tags/")[2] for line in git(
        repo, "ls-remote", "origin", *("refs/tags/" + version for version in newer)).splitlines()} if newer else ()
    found = {}
    for version in newer:
        if version in tagged:
            fetch_tag(repo, version)
            tag = "refs/tags/%s^{commit}" % version
            found[version] = {"before": pins(repo, git(repo, "merge-base", old, tag).strip()),
                              "own": pins(repo, tag)}
    return found


def pins(repo, ref):
    components = yaml.safe_load(git(repo, "show", "%s:%s" % (ref, MANIFEST)))["spec"]["components"]
    return {name: str(spec["version"]) for name, spec in components.items()
            if spec.get("version") and spec.get("management") != "Removed"}


def names(out):
    return sorted(filter(None, out.split("\0")))


def own_paths(repo, commit):
    return names(git(repo, "diff-tree", "--root", "-r", "-c", "--no-commit-id", "--name-only",
                     "--no-renames", "-z", commit))


def patch_id(repo, pairs):
    """The id of the changes from the first to the second commit of each of ``pairs``. Two
    of them in one file are not the same as one."""
    text = b"".join(subprocess.run(
        ["git", "-C", repo, "diff-tree", "-p", "--binary", "--full-index", "--no-renames", old, new, "--",
         "."] + [":(exclude)" + path for path in OWN_FILES + OWN_FOLDERS],
        stdout=subprocess.PIPE, check=True).stdout for old, new in pairs)
    return subprocess.run(["git", "-C", repo, "patch-id", "--verbatim"], input=text,
                          stdout=subprocess.PIPE, check=True).stdout.split()[:1]


def is_same(repo, commit, sources, reverts, there):
    """`same` of ``commit``. The pick of a revert names both, and is compared with its source.
    there: the commits that it can name."""
    if not sources and not reverts:
        return None
    if not set(sources or reverts) <= there:
        return False
    return patch_id(repo, [(commit + "^1", commit)]) == patch_id(
        repo, [(one + "^1", one) for one in sources] or [(one, one + "^1") for one in reverts])


def source(repo, commit, on_main, line):
    """line: the first-parent line of main, the newest first."""
    if commit not in on_main:
        return {"commit": commit, "onMain": False, "fragments": [], "pull": []}
    pull = []
    if commit not in line:
        after = set(git(repo, "rev-list", "--ancestry-path", "%s..%s" % (commit, MAIN)).split())
        merge = [one for one in line if one in after][-1]
        pull = brought(repo, merge, changed(repo, merge), line)
    # what a merge brings is what somebody picks of it
    return {"commit": commit, "onMain": True, "fragments": brought(repo, commit, changed(repo, commit), line),
            "pull": pull}


def facts(repo, latest, commit):
    old = "refs/tags/%s^{commit}" % latest
    new = git(repo, "rev-parse", "--verify", commit + "^{commit}").strip()
    # everything that main has, by any way: also the commits of a merged branch
    on_main = set(git(repo, "rev-list", MAIN).split())
    line = git(repo, "rev-list", "--first-parent", MAIN).split()
    from_main, own = [], []
    for one in git(repo, "rev-list", "--topo-order", new, "^" + old).split():
        message = git(repo, "log", "-1", "--format=%B", one)
        row = {"commit": one, "subject": message.partition("\n")[0]}
        if one in on_main:
            from_main.append(row)
        else:
            sources, reverts = SOURCE.findall(message), REVERT.findall(message)
            own.insert(0, dict(
                row, paths=own_paths(repo, one), reverts=reverts,
                sources=[source(repo, name, on_main, line) for name in sources],
                same=is_same(repo, one, sources, reverts, on_main)))
    image, there, back = image_of(repo, latest, old), [], []
    if image:
        fetch_tag(repo, image)
        start = "refs/tags/%s^{commit}" % image
        there, back = unshipped(repo, start, old, new, line), reverts_in(repo, new, "^" + start)
        for row in own:
            for each in row["sources"]:
                back += reverts_in(repo, *merged(each["commit"])) if each["onMain"] else []
    return {"latest": latest, "hasLatest": is_ancestor(repo, old, new), "fromMain": from_main,
            "own": own, "image": image, "unshipped": there, "takenBack": sorted(set(back)),
            "gaveUp": given_up(repo, latest, old), "pins": {"own": pins(repo, new), "main": pins(repo, MAIN),
                                 "latest": pins(repo, old)}}


def shipped(repo, latest, commit):
    """The facts of --fragments."""
    image = image_of(repo, latest, "refs/tags/%s^{commit}" % latest) or latest
    fetch_tag(repo, image)
    # Each commit by itself, and of a merge only what it has from no side (-c): main's own line
    # does not show what a pull request adds and deletes again.
    paths = names(git(repo, "log", "--format=", "--full-history", "-c", "--name-only", "--no-renames", "-z",
                      "refs/tags/%s^{commit}..%s" % (image, commit), "--", fragments.CHANGES))
    texts = {path: last_text(repo, path, commit) for path in sorted(set(paths)) if FRAGMENT.fullmatch(path)}
    # A text that is not found stays: nobody knows its class.
    return {"latest": latest, "fragments": [
        {"path": path, "text": text} for path, text in texts.items()
        if text is None or text != text_at(repo, path, "refs/tags/" + image)]}


def main():
    args = sys.argv[1:]
    look = shipped if args[:1] == ["--fragments"] else facts
    if len(args) != (3 if look is shipped else 2):
        print(__doc__, file=sys.stderr)
        return 2
    latest, commit = args[-2:]
    repo = os.environ.get("BRANCH_FACTS_REPO", REPO)
    try:
        fetch(repo, latest)
        doc = look(repo, latest, commit)
    except (subprocess.CalledProcessError, yaml.YAMLError, KeyError, TypeError, ValueError,
            AttributeError) as exc:
        print("cannot read where %s comes from: %r" % (commit, exc), file=sys.stderr)
        return 1
    json.dump(doc, sys.stdout, indent=1)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
