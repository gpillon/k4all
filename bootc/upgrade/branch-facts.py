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
                     [{commit, subject, paths, sources}]. paths: what it changes, and of a
                     merge only what it has from no side. sources: the commits that its
                     message names, in the line of `git cherry-pick -x`:
                     [{commit, onMain, paths}]. reverts: the commits that its message
                     names, in the line of `git revert`. same: whether its patch is the one
                     of its sources, or, when it has none, the opposite of what it reverts,
                     by `git patch-id`; null when it names none. The lines around a change count, and
                     whitespace too. What each release writes for itself does not
    image            the image release of LATEST when that is a cluster patch, or null
    unshipped        what a cluster patch has in its tree and no image has, the oldest
                     first: the commits on the first-parent line of main from `image` to
                     LATEST, [{commit, subject, paths, commits, fragments}]. commits: it
                     and those that it merged. fragments: [{path, text}] of the change
                     fragments that it brought, as main has them, or else LATEST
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

from release_planner.older_stream import OWN_FILES, OWN_FOLDERS

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MANIFEST = "bootc/overlay/usr/local/share/k4all-release.yaml"
MAIN = "refs/remotes/origin/main"
RELEASES = "bootc/upgrade/releases.yaml"
FRAGMENT = re.compile(r"bootc/upgrade/changes/[1-9][0-9]*\.yaml")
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


def unshipped(repo, image, old):
    if image is None:
        return []
    fetch_tag(repo, image)
    found = []
    for one in git(repo, "rev-list", "--first-parent", "--reverse", old,
                   "^refs/tags/%s^{commit}" % image).split():
        paths = names(git(repo, "diff", "--name-only", "--no-renames", "-z", one + "^1", one))
        found.append({
            "commit": one, "subject": git(repo, "log", "-1", "--format=%s", one).strip(), "paths": paths,
            "commits": git(repo, "rev-list", one, "^" + one + "^1").split(),
            "fragments": [{"path": path, "text": text_at(repo, path, MAIN, old, one)}
                          for path in paths if FRAGMENT.fullmatch(path)]})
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


def is_same(repo, row, there):
    """`same` of an own commit. there: the commits that it can name."""
    # the pick of a revert names both, and is compared with its source
    named = [each["commit"] for each in row["sources"]] or row["reverts"]
    if not named:
        return None
    if not set(named) <= there:
        return False
    return patch_id(repo, [(row["commit"] + "^1", row["commit"])]) == patch_id(
        repo, [(each["commit"] + "^1", each["commit"]) for each in row["sources"]]
        or [(one, one + "^1") for one in row["reverts"]])


def source(repo, commit, on_main):
    if commit not in on_main:
        return {"commit": commit, "onMain": False, "paths": []}
    # what a merge brings is what somebody picks of it
    return {"commit": commit, "onMain": True, "paths": names(git(
        repo, "diff", "--name-only", "--no-renames", "-z", commit + "^1", commit))}


def facts(repo, latest, commit):
    old = "refs/tags/%s^{commit}" % latest
    new = git(repo, "rev-parse", "--verify", commit + "^{commit}").strip()
    # everything that main has, by any way: also the commits of a merged branch
    on_main = set(git(repo, "rev-list", MAIN).split())
    from_main, own = [], []
    for one in git(repo, "rev-list", "--topo-order", new, "^" + old).split():
        message = git(repo, "log", "-1", "--format=%B", one)
        row = {"commit": one, "subject": message.partition("\n")[0]}
        if one in on_main:
            from_main.append(row)
        else:
            own.insert(0, dict(row, paths=own_paths(repo, one), sources=[
                source(repo, name, on_main) for name in SOURCE.findall(message)],
                               reverts=REVERT.findall(message)))
    image = image_of(repo, latest, old)
    for row in own:
        row["same"] = is_same(repo, row, on_main)
    return {"latest": latest, "hasLatest": is_ancestor(repo, old, new), "fromMain": from_main,
            "own": own, "image": image, "unshipped": unshipped(repo, image, old),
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
