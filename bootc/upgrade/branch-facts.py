#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Where a release of an older stream comes from, for release_planner/older_stream.py.

    branch-facts.py LATEST COMMIT > branch.json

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
                     `git cherry-pick -x`: [{commit, onMain, paths, fragments, pull, undoes,
                     same}]. fragments: [{path, text}] of the change fragments that a commit
                     brings, as main has them, and of the one with the number of its pull
                     request, which can have come to main later. pull: those of the pull
                     request that the source is one commit of, or [] when main got it alone.
                     undoes: [[the commits that it reverts, or that what it merged does],
                     [the ones that these revert], ...]. same: whether each of these reverts
                     is the opposite of what it names; null when it reverts nothing
    image            the image release of LATEST when that is a cluster patch, or null
    unshipped        what a cluster patch has in its tree and no image has, the oldest
                     first: the commits on the first-parent line of main from `image` to
                     LATEST, [{commit, subject, paths, commits, fragments, reverts, same}].
                     commits: it and those that it merged. fragments: as main has them, or
                     else LATEST. reverts: what the messages of `commits` name, and is not
                     one of them
    pins             {own, main, latest}: {component: version} of the three release
                     manifests
    gaveUp           {version: {before, own}}: the same of each release newer than LATEST
                     that main gives up and that has a tag, and of the commit where its
                     line and the one of LATEST part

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
# Elsewhere a number at the end is often the one of an issue, and so it is on main when that
# pull request has a merge there. A rebase leaves none.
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


def fetch_tag(repo, tag):
    git(repo, "fetch", "--quiet", "--no-tags", "origin", "+refs/tags/%s:refs/tags/%s" % (tag, tag))


def text_at(repo, path, *refs):
    """The file ``path`` at the first of ``refs`` that has it."""
    for ref in refs:
        if git(repo, "ls-tree", "--name-only", ref, "--", path):
            return git(repo, "show", "%s:%s" % (ref, path))
    raise KeyError(path)


def image_of(repo, latest, old):
    """The image release of the cluster patch ``latest``, or None for a release that has
    an image of its own."""
    doc = yaml.safe_load(git(repo, "show", "%s:%s" % (old, RELEASES)))
    return next((str(row["imageRelease"]) for row in doc.get("clusterPatches") or []
                 if row["version"] == latest), None)


def title(repo, commit):
    return git(repo, "log", "-1", "--format=%s", commit).strip()


def number_of(repo, commit, line):
    """The number of the pull request that ``commit`` is, or None. line: as in source()."""
    named = title(repo, commit)
    merge, squash = MERGED.search(named), commit in line and SQUASHED.search(named)
    if merge or not squash:
        return merge and merge.group(1)
    merges = map(MERGED.search, git(repo, "log", "--first-parent", "--format=%s", MAIN).splitlines())
    return squash.group(1) if squash.group(1) not in {one.group(1) for one in merges if one} else None


def brought(repo, commit, paths, line, *refs):
    """The change fragments among ``paths``, what ``commit`` changes, and the one of its own
    pull request. One that it deletes is none. The text is the one of the first of ``refs``
    that has it, or of ``commit``, or the last one that main had. line: as in source()."""
    found = {path: commit for path in paths if FRAGMENT.fullmatch(path)
             and git(repo, "ls-tree", "--name-only", commit, "--", path)}
    number = number_of(repo, commit, line)
    if number:
        path = fragments.path_of(int(number))
        last = git(repo, "log", "-1", "--format=%H", "--diff-filter=AM", MAIN, "--", path).strip()
        if last:
            found.setdefault(path, last)
    return [{"path": path, "text": text_at(repo, path, *refs, had)} for path, had in sorted(found.items())]


def changed(repo, commit):
    """What ``commit`` changes on its line: of a merge, all that it brings."""
    return names(git(repo, "diff", "--name-only", "--no-renames", "-z", commit + "^1", commit))


def merged(repo, commit):
    """([``commit`` and those that it merged], [what their messages revert, and is not one of
    them])."""
    only = (commit, "^" + commit + "^1")
    commits = git(repo, "rev-list", *only).split()
    return commits, [name for name in REVERT.findall(git(repo, "log", "--format=%B", *only))
                     if name not in commits]


def unshipped(repo, image, old, on_main, line):
    if image is None:
        return []
    fetch_tag(repo, image)
    found = []
    for one in git(repo, "rev-list", "--first-parent", "--reverse", old,
                   "^refs/tags/%s^{commit}" % image).split():
        paths, (commits, reverts) = changed(repo, one), merged(repo, one)
        found.append({
            "commit": one, "subject": title(repo, one), "paths": paths, "commits": commits,
            "fragments": brought(repo, one, paths, line, MAIN, old), "reverts": reverts,
            "same": is_same(repo, one, [], reverts, on_main)})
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


def undone(repo, commit, on_main):
    """(`undoes`, `same`) of a source. A message only names commits that are older, so there
    is an end."""
    levels, exact, now = [], [], [commit]
    while now:
        named = {one: merged(repo, one)[1] for one in now if one in on_main}
        exact += [is_same(repo, one, [], reverts, on_main) for one, reverts in named.items() if reverts]
        now = sorted(set().union(*named.values()))
        levels += [now] if now else []
    return levels, all(exact) if exact else None


def source(repo, commit, on_main, line):
    """line: the first-parent line of main, the newest first."""
    if commit not in on_main:
        return {"commit": commit, "onMain": False, "paths": [], "fragments": [], "pull": [],
                "undoes": [], "same": None}
    # what a merge brings is what somebody picks of it
    paths, pull = changed(repo, commit), []
    if commit not in line:
        after = set(git(repo, "rev-list", "--ancestry-path", "%s..%s" % (commit, MAIN)).split())
        merge = [one for one in line if one in after][-1]
        pull = brought(repo, merge, changed(repo, merge), line, MAIN)
    undoes, same = undone(repo, commit, on_main)
    return {"commit": commit, "onMain": True, "paths": paths,
            "fragments": brought(repo, commit, paths, line, MAIN), "pull": pull, "undoes": undoes,
            "same": same}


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
    image = image_of(repo, latest, old)
    return {"latest": latest, "hasLatest": is_ancestor(repo, old, new), "fromMain": from_main,
            "own": own, "image": image, "unshipped": unshipped(repo, image, old, on_main, line),
            "gaveUp": given_up(repo, latest, old), "pins": {"own": pins(repo, new), "main": pins(repo, MAIN),
                                 "latest": pins(repo, old)}}


def main():
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    latest, commit = sys.argv[1:]
    repo = os.environ.get("BRANCH_FACTS_REPO", REPO)
    try:
        fetch(repo, latest)
        doc = facts(repo, latest, commit)
    except (subprocess.CalledProcessError, yaml.YAMLError, KeyError, TypeError, ValueError,
            AttributeError) as exc:
        print("cannot read where %s comes from: %r" % (commit, exc), file=sys.stderr)
        return 1
    json.dump(doc, sys.stdout, indent=1)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
