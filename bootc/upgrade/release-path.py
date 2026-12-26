#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Which path the release workflow (.github/workflows/build.yaml) takes for a
version, and what it checks when a cluster patch is cut (k4all#300, section 7).

    release-path.py decide VERSION [--releases releases.yaml]
    release-path.py cut-from VERSION [--on-main] [--prerelease] < remote branches
    release-path.py cut-checks VERSION --github-releases FILE [--rehearsal]
                    [--releases releases.yaml]
    release-path.py stamp VERSION [MANIFEST] -o OUT
    release-path.py image-manifest IMAGE_RELEASE -o OUT [--rehearsal]
    release-path.py before PREVIOUS.json --version VERSION -o OUT
    release-path.py carried NEW.json PREVIOUS.json
    release-path.py unchanged THEN.json NOW.json
    release-path.py sync-iso IMAGE_RELEASE --github-releases FILE
                    [--rehearsal --artifacts FILE --runs FILE]
    release-path.py body VERSION --image-release V --repository OWNER/REPO
                    [--notes-dir DIR]
    release-path.py make-latest VERSION --repository OWNER/REPO
                    [--releases releases.yaml]
    release-path.py draft VERSION < releases (API)
    release-path.py stale-assets [--files SHA256SUMS] < assets (API)
    release-path.py in-order VERSION LATEST [--releases releases.yaml]
    release-path.py leftovers PREFIX --github-releases FILE [--runs FILE]
                    [--branch NAME] [--image-tags FILE] < refs

decide       Prints `path=cluster-patch` and `image_release=vX.Y.Z` when
             releases.yaml, as it is in this checkout, lists VERSION in
             `clusterPatches`; `path=image` and an empty `image_release`
             otherwise (a node patch, a minor, a branch build, the nightly:
             the path of every build before v2.8.0). The tag's shape decides
             nothing. An entry that is broken in any other way still takes
             the cluster patch path, where the checks refuse it: a number
             meant as a cluster patch never builds an image. Fails when
             VERSION is in both lists, and when `clusterPatches` is not a
             list of mappings: a list this cannot read answers for no
             version.
cut-from     Where a cluster patch is cut from. `--on-main`: the commit is
             on main. Stdin: the remote branches that hold the commit, as
             `git branch -r --contains` prints them. `--prerelease`: the
             version job of the workflow says VERSION is a prerelease (a
             suffix -alpha, -beta or -rc); that job is the one rule for it,
             and the GitHub release is a prerelease by the same answer.
             Prints `rehearsal=true` for a prerelease whose commit is on a
             `test/` branch and not on main, `rehearsal=false` for a commit
             on main. Fails for anything else: a cluster patch comes from
             main (ADR-0010), a rehearsal from a `test/` branch, and a
             version with any other suffix is no rehearsal.
cut-checks   Fails, with every reason, when VERSION cannot be cut as a
             cluster patch: it is in both lists; its entry is blocked or
             names no image release; its image release is not in `releases`
             or is blocked; or, without --rehearsal, its image release is
             not a published GitHub release (FILE: `gh release list --json
             tagName,isDraft,isPrerelease`). The rules of an entry (the
             newest release before it, v2.8.0 or later, the kube-vip pin)
             are build-graph.py's.
stamp        Writes MANIFEST (default: the release manifest of the image)
             to OUT with spec.osImage.imageTag set to VERSION. It changes
             that one line and nothing else, so two runs for the same tag
             write the same bytes: the sha256 of a cluster patch's manifest
             is in the published graph.
image-manifest
             Writes the release manifest of IMAGE_RELEASE to OUT: from its
             tag, or, with --rehearsal and no such tag, from the branch
             origin/test/IMAGE_RELEASE, where the rehearsal build of that
             release is dispatched. build-graph.py compares the kube-vip pin
             with it.
before       Writes to OUT the graph before the release VERSION: the graph
             PREVIOUS.json, the Latest release's, without the cluster
             patches newer than VERSION. For the highest release, which is
             every release cut from main, that is all of PREVIOUS.json. An
             exit patch of a frozen stream is cut from a branch that cannot
             list the cluster patches of the streams after it (their image
             releases are not in its graph), and its graph never becomes
             the Latest release's: nothing of it follows those entries.
carried      Fails when a cluster patch of the graph before (PREVIOUS.json)
             is not in NEW.json, or is there with another `imageRelease`,
             `manifest` or `manifestSha256`: clusters were offered those
             bytes. A bad cluster patch is blocked, never deleted.
             build-graph.py refuses most of this itself; this is the check
             of what it wrote.
unchanged    Fails when the two graphs differ. The release job of a cluster
             patch asks it of the graph before that its graph was built on
             (THEN.json) and the graph before as it is now (NOW.json): a job
             run again days later must not publish a graph that follows a
             Latest release that is no longer the Latest one.
sync-iso     Where the VM sync test takes the bootstrap ISO of IMAGE_RELEASE
             from. Prints `iso_source=release` when it is a published GitHub
             release. With --rehearsal and no such release: `iso_source=
             artifact` and `iso_run_id=N`, the run of the newest artifact
             isos-bootstrap-amd64 that has not expired among those built by
             a dispatch on the branch test/IMAGE_RELEASE that ended green
             (--artifacts: the `artifacts` list of GitHub's API for that
             name; --runs: the `workflow_runs` list of build.yaml on that
             branch). GitHub's API does not give the `version` input of a
             run: the VM job checks the name of the ISO it finds.
body         Prints the GitHub release body of the cluster patch VERSION:
             release-body-cluster-patch.md (next to this script), which has
             no ISO table and no image and names the image release as the
             one that has the ISOs, then docs/release-notes/VERSION.md (or
             DIR/VERSION.md). Without notes it warns. A prerelease gets
             release-body-cluster-patch-rehearsal.md: no cluster takes it by
             itself, so the body gives the URL of its graph and the commands
             that name it (`--to VERSION`).
make-latest  Prints, as Markdown, how a person makes the published release
             VERSION the Latest one, after the tests and the lab run on its
             files: a cluster patch or a release with an image, as `decide`
             says. It changes nothing. Fails for a prerelease version: a
             rehearsal is never Latest.
draft        Prints the id of each draft GitHub release of VERSION (stdin:
             the release list of GitHub's API, which shows drafts to a token
             that may write). Nothing for a published release.
stale-assets Prints `ID<TAB>NAME<TAB>STATE` for each asset that is not
             `uploaded` (stdin: the asset list of one release, from GitHub's
             API). An upload that stalls leaves the asset in state `starter`:
             the release object does not show it, and its name is taken.
             With --files, what `sha256sum` prints for the files of the
             build, also each finished asset that has another sha256 than
             its file. One whose sha256 GitHub did not make yet stays.
in-order     Fails when a release with an image is newer than LATEST (the tag of
             the Latest release), older than VERSION, and not blocked: it
             waits for its promotion, or its build failed. The graph of
             VERSION would offer it to nodes, and with two candidates neither
             can be promoted. A cluster patch that waits is found by
             build-graph.py: the graph has no manifest for it.
leftovers    Fails when a rehearsal left something whose name starts with
             PREFIX, for example v2.8.1-rc: a tag (stdin, as `git ls-remote`
             prints the refs), a GitHub release, a run of build.yaml for
             such a tag, which holds the artifact cluster-patch (--runs: `gh
             run list --json databaseId,headBranch,event`), or an image tag
             (--image-tags: a JSON list of tags). With --branch NAME also
             that branch, and the runs on it.

Versions compare as k4all-upgrade compares them.
"""

import argparse
import importlib.machinery
import importlib.util
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))
TOOL = os.path.join(HERE, "..", "overlay", "usr", "local", "bin", "k4all-upgrade")
RELEASES_YAML = os.path.join(HERE, "releases.yaml")
RELEASE_MANIFEST_PATH = "bootc/overlay/usr/local/share/k4all-release.yaml"
RELEASE_MANIFEST = os.path.join(REPO, *RELEASE_MANIFEST_PATH.split("/"))

IMAGE = "image"
CLUSTER_PATCH = "cluster-patch"
# The artifact of build.yaml's build-iso job that the VM tests install.
ISO_ARTIFACT = "isos-bootstrap-amd64"
# The branch a release is rehearsed on: a dispatch of build.yaml there, with
# the version of the release (docs/upgrades.md).
REHEARSAL_BRANCH = "test/%s"
# How long build.yaml keeps its ISO artifacts (retention-days of build-iso).
ISO_ARTIFACT_DAYS = 3


def load_tool():
    """k4all-upgrade, for its version rules (as build-graph.py loads it)."""
    loader = importlib.machinery.SourceFileLoader("k4all_upgrade", TOOL)
    spec = importlib.util.spec_from_loader("k4all_upgrade", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def load_yaml(path):
    import yaml  # pylint: disable=import-outside-toplevel
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def same(tool, version):
    """How ``version`` is written in a comparison: a release version in the
    tool's form, anything else (a branch name) as it is."""
    text = str(version if version is not None else "").strip()
    return tool.normalize_version(text) if tool.is_version(text) else text


def entries_of(data, key):
    """The entries of the list ``key`` of releases.yaml that are objects.
    ValueError when ``key`` is there and is not a list."""
    entries = data.get(key) if isinstance(data, dict) else None
    if entries is None:
        return []
    if not isinstance(entries, list):
        raise ValueError("%s of releases.yaml is not a list" % key)
    if key == "clusterPatches":
        bad = [entry for entry in entries if not isinstance(entry, dict)]
        if bad:
            # `- v2.8.1` would be read as "no cluster patch", and its tag
            # would build an image and eight ISOs.
            raise ValueError(
                "clusterPatches of releases.yaml has an entry that is not a "
                "mapping (%r): write it as `- version: ...`" % (bad[0],))
    return [entry for entry in entries if isinstance(entry, dict)]


def find(tool, entries, version):
    """The entries whose version is ``version``."""
    return [entry for entry in entries
            if same(tool, entry.get("version")) == same(tool, version)]


# --- decide -------------------------------------------------------------------
def decide(tool, data, version):
    """(path, image release) of the build of ``version`` from the source
    graph ``data`` (a parsed releases.yaml). ValueError when the graph
    cannot answer."""
    patches = find(tool, entries_of(data, "clusterPatches"), version)
    releases = find(tool, entries_of(data, "releases"), version)
    if patches and releases:
        raise ValueError(
            "%s is in releases and in clusterPatches: a version is a release "
            "with an image or a cluster patch, never both" % version)
    if not patches:
        return IMAGE, ""
    image_release = patches[0].get("imageRelease")
    return CLUSTER_PATCH, same(tool, image_release) if image_release else ""


# --- cut-from -----------------------------------------------------------------
def remote_branches(text):
    """Branch names from `git branch -r --contains`, without the remote."""
    names = []
    for line in text.splitlines():
        name = line.strip().lstrip("*").strip()
        if not name or " -> " in name:       # origin/HEAD -> origin/main
            continue
        names.append(name.split("/", 1)[1] if "/" in name else name)
    return names


def cut_from(version, on_main, branches, prerelease=False):
    """True for a rehearsal, False for a cut from main. ValueError for a
    commit a cluster patch is not cut from. ``prerelease`` is the answer of
    the workflow's version job, the one rule for it: only such a version is
    a rehearsal, and its GitHub release is a prerelease."""
    if on_main:
        return False
    test_branches = [name for name in branches if name.startswith("test/")]
    if not prerelease:
        raise ValueError(
            "%s is not on main: a cluster patch is cut from main, in version "
            "order (ADR-0010). Only a rehearsal (a prerelease version, with "
            "the suffix -alpha, -beta or -rc, such as %s-rc.1, on a test/ "
            "branch) is cut elsewhere"
            % (version, version.split("-")[0]))
    if not test_branches:
        raise ValueError(
            "%s is neither on main nor on a test/ branch: a rehearsal of a "
            "cluster patch lives on a test/ branch" % version)
    return True


# --- cut-checks ---------------------------------------------------------------
def github_release(releases, version):
    """The GitHub release of ``version`` in `gh release list --json
    tagName,isDraft,isPrerelease`, or None."""
    for rel in releases if isinstance(releases, list) else []:
        if isinstance(rel, dict) and rel.get("tagName") == version:
            return rel
    return None


def is_published(releases, version):
    """True when ``version`` is a published GitHub release: not a draft, and
    not a prerelease, which has no place as an image release."""
    rel = github_release(releases, version)
    return bool(rel) and rel.get("isDraft") is False and not rel.get("isPrerelease")


def cut_problems(tool, data, version, github_releases, rehearsal=False):
    """Why ``version`` cannot be cut as a cluster patch from the source
    graph ``data``: [] when it can."""
    try:
        patches = find(tool, entries_of(data, "clusterPatches"), version)
        releases = entries_of(data, "releases")
    except ValueError as exc:
        return [str(exc)]
    problems = []
    if not patches:
        return ["%s is not in clusterPatches of releases.yaml: it is not a "
                "cluster patch" % version]
    if len(patches) > 1:
        problems.append("%s is in clusterPatches %d times" % (version, len(patches)))
    if find(tool, releases, version):
        problems.append(
            "%s is in releases and in clusterPatches: a version is a release "
            "with an image or a cluster patch, never both. Cluster patches and "
            "node patches share the patch numbers of their stream" % version)
    patch = patches[0]
    if patch.get("blocked"):
        problems.append(
            "%s is blocked in releases.yaml: nothing is released for a "
            "blocked cluster patch. Ship the fix as the next cluster patch"
            % version)
    image_release = patch.get("imageRelease")
    if not image_release:
        problems.append("%s names no imageRelease" % version)
        return problems
    image_release = same(tool, image_release)
    found = find(tool, releases, image_release)
    if not found:
        problems.append(
            "the image release %s of %s is not in releases: a cluster patch "
            "keeps the OS image of a release that has one" % (image_release, version))
    elif found[0].get("blocked"):
        problems.append(
            "the image release %s of %s is blocked: a cluster patch is built "
            "on the newest release before it that is not blocked. The next "
            "release is a node patch" % (image_release, version))
    if not rehearsal and not is_published(github_releases, image_release):
        rel = github_release(github_releases, image_release)
        state = ("has no GitHub release" if rel is None else
                 "is a draft" if rel.get("isDraft") else "is a prerelease")
        problems.append(
            "the image release %s of %s %s: its ISOs are the ones the notes "
            "of %s send people to, and the VM test installs one. %s %s first"
            % (image_release, version, state, version,
               "Promote" if state == "is a prerelease" else "Publish", image_release))
    return problems


# --- stamp --------------------------------------------------------------------
KEY = re.compile(r"^(?P<indent> *)(?P<key>[A-Za-z0-9_.-]+):(?P<rest>.*)$")


def stamp(text, version):
    """``text`` (a release manifest) with spec.osImage.imageTag set to
    ``version``: that line changes, every other byte stays. ValueError when
    the line is not found once, or when the result is not the same manifest
    with that one value changed."""
    import yaml  # pylint: disable=import-outside-toplevel
    lines = text.splitlines(keepends=True)
    path = []           # [(indent, key)] of the mappings the line is in
    hits = []
    for number, line in enumerate(lines):
        match = KEY.match(line.rstrip("\r\n"))
        if not match or line.lstrip().startswith("#"):
            continue
        indent = len(match.group("indent"))
        while path and path[-1][0] >= indent:
            path.pop()
        path.append((indent, match.group("key")))
        if [key for _, key in path] == ["spec", "osImage", "imageTag"]:
            hits.append((number, match))
    if len(hits) != 1:
        raise ValueError("spec.osImage.imageTag is on %d lines of the "
                         "manifest, not on one" % len(hits))
    number, match = hits[0]
    line = lines[number]
    ending = line[len(line.rstrip("\r\n")):]
    lines[number] = "%simageTag: %s%s" % (match.group("indent"), version, ending)
    out = "".join(lines)
    try:
        before, after = yaml.safe_load(text), yaml.safe_load(out)
    except yaml.YAMLError as exc:
        raise ValueError("the manifest is not one YAML document: %s" % exc) from exc
    if ((after.get("spec") or {}).get("osImage") or {}).get("imageTag") != version:
        raise ValueError("the stamped manifest does not read %s as its "
                         "spec.osImage.imageTag" % version)
    before["spec"]["osImage"]["imageTag"] = version
    if before != after:
        raise ValueError("the stamp changed more than spec.osImage.imageTag")
    return out


# --- image-manifest -----------------------------------------------------------
def git_show(ref, path, repo=REPO):
    """The file ``path`` at ``ref``, or None when this checkout has no such
    ref or file."""
    proc = subprocess.run(["git", "-C", repo, "show", "%s:%s" % (ref, path)],
                          capture_output=True, text=True, check=False)
    return proc.stdout if proc.returncode == 0 else None


def image_manifest(image_release, rehearsal, show=git_show):
    """(text, ref) of the release manifest of ``image_release``. ValueError
    when no ref has it."""
    refs = ["refs/tags/%s" % image_release]
    if rehearsal:
        refs.append("refs/remotes/origin/" + REHEARSAL_BRANCH % image_release)
    for ref in refs:
        text = show(ref, RELEASE_MANIFEST_PATH)
        if text is not None:
            return text, ref
    if rehearsal:
        raise ValueError(
            "no release manifest of the image release %s: neither the tag %s "
            "nor the branch %s is in this checkout. The rehearsal build of a "
            "release is dispatched on the branch test/<version>"
            % (image_release, image_release, REHEARSAL_BRANCH % image_release))
    raise ValueError(
        "no release manifest of the image release %s: the tag %s is not in "
        "this checkout" % (image_release, image_release))


# --- carried ------------------------------------------------------------------
CARRIED_FIELDS = ("imageRelease", "manifest", "manifestSha256")


def patches_by_version(tool, doc):
    entries = doc.get("clusterPatches") if isinstance(doc, dict) else None
    return {same(tool, entry.get("version")): entry
            for entry in (entries if isinstance(entries, list) else [])
            if isinstance(entry, dict) and entry.get("version")}


def graph_before(tool, previous, release):
    """``previous`` (a published graph) as the graph before ``release``:
    without the cluster patches newer than it. Entries this cannot read stay:
    build-graph.py is the one that judges them."""
    entries = previous.get("clusterPatches") if isinstance(previous, dict) else None
    if not isinstance(entries, list) or not tool.is_version(release):
        return previous
    limit = tool.parse_version(release)

    def newer(entry):
        version = entry.get("version") if isinstance(entry, dict) else None
        return tool.is_version(version) and tool.parse_version(version) > limit
    return dict(previous, clusterPatches=[e for e in entries if not newer(e)])


def carried_problems(tool, new, previous):
    """Why the graph ``new`` cannot follow the graph ``previous``: a cluster
    patch that clusters were offered is gone or names other bytes."""
    problems = []
    now = patches_by_version(tool, new)
    for version, before in sorted(patches_by_version(tool, previous).items(),
                                  key=lambda item: tool.parse_version(item[0])):
        entry = now.get(version)
        if entry is None:
            problems.append(
                "cluster patch %s is in the graph before and not in this "
                "one: a cluster patch that was published is blocked "
                "(blocked: true in releases.yaml), never deleted" % version)
            continue
        for field in CARRIED_FIELDS:
            if before.get(field) and entry.get(field) != before[field]:
                problems.append(
                    "cluster patch %s: %s was %s in the graph before and is "
                    "%s now: what clusters were offered does not change"
                    % (version, field, before[field], entry.get(field)))
    return problems


def unchanged_problem(then, now):
    """Why a graph built on the graph before ``then`` cannot be published
    when the graph before is ``now``; None when they are the same."""
    if then == now:
        return None
    def versions(doc):
        return sorted(str(entry.get("version")) for key in ("releases", "clusterPatches")
                      for entry in ((doc.get(key) if isinstance(doc, dict) else None) or [])
                      if isinstance(entry, dict))
    was, is_now = versions(then), versions(now)
    what = ("it lists %s now" % ", ".join(sorted(set(is_now) - set(was)))
            if set(is_now) - set(was) else "it lists the same versions, with other fields")
    return ("the graph before changed since the graph of this release was "
            "built and tested (%s): the Latest release is another one, or its "
            "graph was replaced. Run all the jobs of this run again, not only "
            "the failed ones, so that the graph is built on it and the VM test "
            "syncs what is published" % what)


# --- sync-iso -----------------------------------------------------------------
def sync_iso(image_release, github_releases, rehearsal=False, artifacts=None,
             runs=None):
    """{"iso_source": ..., ...}: where the VM sync test takes the bootstrap
    ISO of ``image_release`` from. ValueError when there is none."""
    if is_published(github_releases, image_release):
        return {"iso_source": "release", "iso_release": image_release, "iso_run_id": ""}
    branch = REHEARSAL_BRANCH % image_release
    dispatch = ("gh workflow run build.yaml --ref %s -f version=%s -f build_iso=true"
                % (branch, image_release))
    if not rehearsal:
        raise ValueError(
            "the image release %s is not a published GitHub release: the VM "
            "sync test installs its bootstrap ISO" % image_release)
    # The rehearsal build: a dispatch on the branch, and green. A build
    # whose own VM test was red made an ISO that nothing should be built on.
    conclusions = {run.get("id"): run.get("conclusion") for run in runs or []
                   if isinstance(run, dict) and run.get("event") == "workflow_dispatch"
                   and run.get("head_branch") == branch}
    built = sorted(
        (item for item in artifacts or []
         if isinstance(item, dict) and item.get("name") == ISO_ARTIFACT
         and (item.get("workflow_run") or {}).get("head_branch") == branch),
        key=lambda item: str(item.get("created_at")), reverse=True)
    kept = [item for item in built if not item.get("expired")]
    for item in kept:
        if conclusions.get(item["workflow_run"].get("id")) == "success":
            return {"iso_source": "artifact", "iso_release": "",
                    "iso_run_id": str(item["workflow_run"]["id"])}
    if kept:
        raise ValueError(
            "no rehearsal build of %s that still has its ISOs ended green "
            "(%s): the VM sync test installs only the ISO of a build whose "
            "own checks passed. Build it again, then run this job again: %s"
            % (image_release,
               ", ".join("run %s: %s" % (item["workflow_run"].get("id"),
                                         conclusions.get(item["workflow_run"].get("id"))
                                         or "not a dispatch on %s" % branch)
                         for item in kept), dispatch))
    if built:
        newest = built[0]
        raise ValueError(
            "the ISO artifact of the rehearsal build of %s (run %s, %s) has "
            "expired: build.yaml keeps its ISOs for %d days. Build them "
            "again, then run this job again: %s"
            % (image_release, newest["workflow_run"].get("id"),
               newest.get("created_at"), ISO_ARTIFACT_DAYS, dispatch))
    raise ValueError(
        "no rehearsal build of the image release %s: no artifact %s was "
        "built on the branch %s. Build it, then run this job again: %s"
        % (image_release, ISO_ARTIFACT, branch, dispatch))


# --- body ---------------------------------------------------------------------
NOTES_DIR = os.path.join(REPO, "docs", "release-notes")
BODY_TEMPLATE = os.path.join(HERE, "release-body-cluster-patch.md")
# A prerelease (v2.8.1-rc.1) is the rehearsal of a cluster patch: the upgrade
# tool takes it only by name, so its body says how to ask for it.
REHEARSAL_BODY_TEMPLATE = os.path.join(HERE, "release-body-cluster-patch-rehearsal.md")


def release_body(tool, version, image_release, repository, notes_dir=NOTES_DIR,
                 template=None):
    """(body, warning) of the GitHub release of the cluster patch
    ``version``: the template, then a blank line and the notes, if any. A
    version with a suffix, which the upgrade tool reads as a prerelease, gets
    the template of a rehearsal. ValueError for what is not a version or not
    OWNER/REPO (the name of the notes file is the version, never a path)."""
    for name in (version, image_release):
        if (not str(name).startswith("v") or not tool.is_version(name)
                or os.path.basename(name) != name):
            raise ValueError("not a release version: %r" % (name,))
    owner, sep, name = repository.partition("/")
    if not (owner and sep and name) or "/" in name:
        raise ValueError("not OWNER/REPO: %r" % (repository,))
    if template is None:
        template = REHEARSAL_BODY_TEMPLATE if "-" in version else BODY_TEMPLATE
    with open(template, encoding="utf-8") as fh:
        text = fh.read()
    text = (text.replace("@@VERSION@@", version)
            .replace("@@IMAGE_RELEASE@@", image_release)
            .replace("@@REPOSITORY@@", repository))
    if not text.endswith("\n"):
        text += "\n"
    path = os.path.join(notes_dir, version + ".md")
    try:
        with open(path, encoding="utf-8") as fh:
            notes = fh.read()
    except FileNotFoundError:
        return text, ("%s has no release notes (%s): its release body ends "
                      "without them" % (version, os.path.relpath(path, REPO)))
    if notes and not notes.endswith("\n"):
        notes += "\n"
    return (text + "\n" + notes if notes else text), None


# --- make-latest ----------------------------------------------------------------
MAKE_LATEST = """\
### %(version)s is published, and no cluster takes it by itself

It is a prerelease and not Latest. Clusters read the upgrade graph of the
Latest release, and that graph does not list %(version)s.

**First the tests of the published files.** This run does them now: wait until
all of it is green.

**Then the lab run.** lab-candidate.yaml starts it by itself when this run has ended.
To start it now, use these inputs and no other ones: the promotion counts no
other run. Leave its input `graph` empty: the lab then takes the graph of this
release%(lab_takes)s.

```bash
gh workflow run lab.yaml --repo %(repository)s --ref main %(lab)s
```

A release that changes something about Cilium needs a second one, with
`-f cni=cilium` added. It starts by itself when the first one is green.

**If one of the two is red, stop: never do step 4.** docs/upgrades.md says what to
do then.

**Then nothing: promotion.yaml makes it Latest on Thursday, at 07:37 UTC,** when
both are green. A minor waits for a click: docs/upgrades.md, "Approving a minor".
This says what it would do, and changes nothing. With `-f dry_run=false` it promotes the release now, with the same
checks: for a minor, or for a release that cannot wait.

```bash
gh workflow run promotion.yaml --repo %(repository)s -f version=%(version)s
```

Open the run at https://github.com/%(repository)s/actions/workflows/promotion.yaml
and read the lines of its summary, not its colour. Every red line comes first: do
what it says. "is waiting for a lab" means that the lab run did not end, or does
not count, and says why.

**First look at the clock.** Do not promote a release now, that way or by hand,
while clusters sync by themselves, or in the hours before. By default that is on
Saturday, 02:30 to 04:30 in the local time of each node, and nodes installed from
our ISOs have UTC. Around the world that is from Friday 12:30 UTC to Saturday 16:30
UTC.

**By hand, only when that workflow cannot do it.** Look at the dry run all the
same: it finds what the steps below do not look for, a bad release that was blocked
after %(version)s was built.

If both are green, do this, in this order, in a checkout of main:

1. Is it still the highest tag? This must print `true`:

   ```bash
   git ls-remote --tags --refs https://github.com/%(repository)s | python3 bootc/upgrade/release-checks.py latest %(version)s
   ```

   `false` means that a higher tag exists. If its release is published, stop:
   %(version)s is never made Latest. %(higher)s

2. Did the lab use the graph of this release? Both commands must print the same
   sha256. The graph has the %(pinned)s, and the lab checks it.

   ```bash
   gh run download LAB_RUN_ID --repo %(repository)s --name lab-graph --dir lab-graph && sha256sum lab-graph/upgrade-graph.json
   gh release view %(version)s --repo %(repository)s --json assets --jq '.assets[] | select(.name == "upgrade-graph.json").digest'
   ```

3. Leave the record of the promotion on the release. With it, a release that
   somebody takes back later is never promoted again by the schedule. If GitHub
   says that the file exists, go on. After any other error stop: without the
   record, do not go on.

   ```bash
   echo '{"version": "%(version)s", "run": "by hand"}' > promotion.json && gh release upload %(version)s promotion.json --repo %(repository)s
   ```

4. Make it Latest. Not in the hours above. The first line takes the notice
   "In test" out of its text.

   ```bash
   gh release view %(version)s --repo %(repository)s --json body --jq .body | python3 bootc/upgrade/release-planner.py release-text promoted > notes.md \\
     && gh release edit %(version)s --repo %(repository)s --prerelease=false --latest --notes-file notes.md
   ```

5. Did it work? After a minute this must print `%(version)s` and the sha256 of
   step 2. If not, do step 4 again.

   ```bash
   gh api repos/%(repository)s/releases/latest --jq .tag_name
   curl -fsSL https://github.com/%(repository)s/releases/latest/download/upgrade-graph.json | sha256sum
   ```

To take it back: docs/upgrades.md, "To take a promotion back".
"""


# What differs between the two classes.
MAKE_LATEST_OF = {
    CLUSTER_PATCH: {
        "lab": "-f scenario=sync -f size=lab-3node -f workloads=ceph-vm -f via=operator -f version=%s",
        "lab_takes": ", and the manifest that the graph names",
        "pinned": "sha256 of the manifest",
        "higher": """If its build stopped with "no manifest for
   cluster patch %s", go on, and re-run the failed jobs of that build
   after step 5.""",
    },
    IMAGE: {
        "lab": "-f scenario=hop -f size=lab-3node -f workloads=ceph-vm -f start=both -f version=%s",
        "lab_takes": "",
        "pinned": "digest of the image",
        "higher": """If it has none yet, do not wait for its
   build: with two candidates neither can be promoted. Cancel its run and delete
   its tag, go on, and tag it again after step 5.""",
    },
}


def make_latest_steps(tool, version, repository, path=CLUSTER_PATCH):
    """The steps that make the published release ``version`` the Latest one.
    ``path``: its class, as decide() says. ValueError for a version that is never
    Latest."""
    if not version.startswith("v") or "-" in version or not tool.is_version(version):
        raise ValueError("%r is not a final release (vX.Y.Z): it is never "
                         "the Latest release" % (version,))
    parts = {name: text % version if "%s" in text else text
             for name, text in MAKE_LATEST_OF[path].items()}
    return MAKE_LATEST % dict(parts, version=version, repository=repository)


# --- draft, stale-assets --------------------------------------------------------
def draft_ids(releases, version):
    """The ids of the draft GitHub releases of ``version`` (the API's
    release list)."""
    return [rel["id"] for rel in releases if isinstance(rel, dict)
            and rel.get("tag_name") == version and rel.get("draft") is True
            and rel.get("id") is not None]


def stale_assets(assets, files=None):
    """The assets (the API's asset list of a release) whose upload did not
    finish: any state but `uploaded`. With ``files``, {name: sha256}, also those
    that are not the file of that name. A sha256 that GitHub did not make yet
    says nothing."""
    return [asset for asset in assets if isinstance(asset, dict)
            and asset.get("id") is not None
            and (asset.get("state") != "uploaded" or _another_file(asset, files or {}))]


def _another_file(asset, files):
    return bool(asset.get("digest")) and asset["digest"] != files.get(
        asset.get("name"), asset["digest"])


def read_sums(path):
    """{name: "sha256:..."} of what sha256sum printed."""
    with open(path, encoding="utf-8") as fh:
        return {name: "sha256:" + digest
                for digest, name in (line.rstrip("\n").split("  ", 1) for line in fh)}


# --- in-order -------------------------------------------------------------------
def not_promoted(tool, data, version, latest):
    """The releases with an image between ``latest``, the Latest release, and
    ``version`` that are not blocked, oldest first."""
    if not latest.startswith("v") or not tool.is_version(latest):
        raise ValueError("%r is not the Latest release" % (latest,))
    low, high = tool.parse_version(latest), tool.parse_version(version)
    found = [entry["version"] for entry in entries_of(data, "releases")
             if not entry.get("blocked")
             and low < tool.parse_version(entry["version"]) < high]
    return sorted(found, key=tool.parse_version)


# --- leftovers ----------------------------------------------------------------
def read_refs(text):
    """(tags, branches) from `git ls-remote` output; a bare name (`git tag
    -l`) is a tag."""
    tags, branches = set(), set()
    for line in text.splitlines():
        fields = line.split()
        if not fields:
            continue
        name = fields[-1]
        if name.endswith("^{}"):
            name = name[:-len("^{}")]
        if name.startswith("refs/heads/"):
            branches.add(name[len("refs/heads/"):])
        elif name.startswith("refs/tags/"):
            tags.add(name[len("refs/tags/"):])
        elif not name.startswith("refs/") and name != "HEAD":
            tags.add(name)
    return tags, branches


def read_tags(text):
    """Tag names from `git tag -l` or `git ls-remote --tags` output."""
    return read_refs(text)[0]


def leftovers(prefix, tags, github_releases, image_tags=(), runs=(), branch="",
              branches=()):
    """What a rehearsal named ``prefix``... left behind. ``branch``: its
    test/ branch, which goes with it."""
    found = ["the tag %s" % name for name in sorted(tags) if name.startswith(prefix)]
    for rel in github_releases if isinstance(github_releases, list) else []:
        name = rel.get("tagName", "") if isinstance(rel, dict) else ""
        if name.startswith(prefix):
            found.append("the GitHub release %s (%s)" % (name, "a draft" if rel.get("isDraft")
                         else "a prerelease" if rel.get("isPrerelease") else "published"))
    if branch and branch in branches:
        found.append("the branch %s" % branch)
    for run in runs if isinstance(runs, list) else []:
        head = str(run.get("headBranch") or "") if isinstance(run, dict) else ""
        if head.startswith(prefix) or (branch and head == branch):
            # A run keeps its artifacts (cluster-patch: 14 days) and its
            # logs, which name the rehearsal.
            found.append("the run %s of build.yaml on %s (gh run delete %s)"
                         % (run.get("databaseId"), head, run.get("databaseId")))
    found += ["the image tag %s" % name for name in sorted(image_tags)
              if isinstance(name, str) and name.startswith(prefix)]
    return found


# --- the command line -----------------------------------------------------------
def error(message):
    """An error line; a GitHub Actions annotation under Actions."""
    prefix = "::error::" if os.environ.get("GITHUB_ACTIONS") == "true" else "error: "
    print(prefix + message, file=sys.stderr)


def warning(message):
    """A warning line; a GitHub Actions annotation under Actions."""
    prefix = "::warning::" if os.environ.get("GITHUB_ACTIONS") == "true" else "warning: "
    print(prefix + message, file=sys.stderr)


def outputs(values):
    """NAME=VALUE lines, as $GITHUB_OUTPUT takes them."""
    for name, value in values.items():
        print("%s=%s" % (name, value))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("decide", help="print the path of the build of VERSION")
    p.add_argument("version")
    p.add_argument("--releases", default=RELEASES_YAML)
    p = sub.add_parser("cut-from", help="print whether the cut is a rehearsal")
    p.add_argument("version")
    p.add_argument("--on-main", action="store_true")
    p.add_argument("--prerelease", action="store_true")
    p = sub.add_parser("cut-checks", help="fail when VERSION cannot be cut")
    p.add_argument("version")
    p.add_argument("--releases", default=RELEASES_YAML)
    p.add_argument("--github-releases", required=True, metavar="FILE")
    p.add_argument("--rehearsal", action="store_true")
    p = sub.add_parser("stamp", help="write the manifest of VERSION")
    p.add_argument("version")
    p.add_argument("manifest", nargs="?", default=RELEASE_MANIFEST)
    p.add_argument("-o", "--output", required=True)
    p = sub.add_parser("image-manifest",
                       help="write the release manifest of the image release")
    p.add_argument("image_release")
    p.add_argument("-o", "--output", required=True)
    p.add_argument("--rehearsal", action="store_true")
    p = sub.add_parser("carried",
                       help="fail when an older cluster patch changed or is gone")
    p.add_argument("new")
    p.add_argument("previous")
    p = sub.add_parser("before",
                       help="write the graph before a release")
    p.add_argument("previous")
    p.add_argument("--version", required=True)
    p.add_argument("-o", "--output", required=True)
    p = sub.add_parser("unchanged", help="fail when the graph before changed")
    p.add_argument("then")
    p.add_argument("now")
    p = sub.add_parser("sync-iso", help="print where the image release's ISO is")
    p.add_argument("image_release")
    p.add_argument("--github-releases", required=True, metavar="FILE")
    p.add_argument("--rehearsal", action="store_true")
    p.add_argument("--artifacts", metavar="FILE")
    p.add_argument("--runs", metavar="FILE")
    p = sub.add_parser("body", help="print the release body of a cluster patch")
    p.add_argument("version")
    p.add_argument("--image-release", required=True)
    p.add_argument("--repository", required=True, help="OWNER/REPO")
    p.add_argument("--notes-dir", default=NOTES_DIR)
    p = sub.add_parser("make-latest",
                       help="print how to make a release the Latest one")
    p.add_argument("version")
    p.add_argument("--repository", required=True, help="OWNER/REPO")
    p.add_argument("--releases", default=RELEASES_YAML)
    p = sub.add_parser("draft", help="print the ids of the drafts of VERSION")
    p.add_argument("version")
    p = sub.add_parser("stale-assets", help="print the assets that are not uploaded")
    p.add_argument("--files", metavar="SHA256SUMS")
    p = sub.add_parser("in-order", help="fail when a release before VERSION waits")
    p.add_argument("version")
    p.add_argument("latest")
    p.add_argument("--releases", default=RELEASES_YAML)
    p = sub.add_parser("leftovers", help="fail when a rehearsal left something")
    p.add_argument("prefix")
    p.add_argument("--github-releases", required=True, metavar="FILE")
    p.add_argument("--image-tags", metavar="FILE")
    p.add_argument("--runs", metavar="FILE")
    p.add_argument("--branch", default="")
    args = parser.parse_args(argv)

    try:
        return run(args)
    except (OSError, ValueError) as exc:
        error(str(exc))
        return 1


def run(args):
    if args.command == "decide":
        tool = load_tool()
        path, image_release = decide(tool, load_yaml(args.releases), args.version)
        outputs({"path": path, "image_release": image_release})
    elif args.command == "cut-from":
        rehearsal = cut_from(args.version, args.on_main,
                             remote_branches(sys.stdin.read()), args.prerelease)
        outputs({"rehearsal": "true" if rehearsal else "false"})
    elif args.command == "cut-checks":
        tool = load_tool()
        problems = cut_problems(tool, load_yaml(args.releases), args.version,
                                load_json(args.github_releases), args.rehearsal)
        for problem in problems:
            error(problem)
        if problems:
            return 1
        print("%s can be cut as a cluster patch%s"
              % (args.version, " (a rehearsal)" if args.rehearsal else ""))
    elif args.command == "stamp":
        with open(args.manifest, encoding="utf-8", newline="") as fh:
            text = fh.read()
        with open(args.output, "w", encoding="utf-8", newline="") as fh:
            fh.write(stamp(text, args.version))
        print("%s: spec.osImage.imageTag is %s" % (args.output, args.version))
    elif args.command == "image-manifest":
        text, ref = image_manifest(args.image_release, args.rehearsal)
        with open(args.output, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        print("%s: the release manifest of %s, from %s"
              % (args.output, args.image_release, ref))
    elif args.command == "before":
        tool = load_tool()
        previous = load_json(args.previous)
        doc = graph_before(tool, previous, args.version)
        with open(args.output, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, indent=2)
            fh.write("\n")
        dropped = (len(patches_by_version(tool, previous))
                   - len(patches_by_version(tool, doc)))
        if dropped:
            print("%s: the graph before %s, without %d cluster patches newer "
                  "than it" % (args.output, args.version, dropped))
    elif args.command == "carried":
        tool = load_tool()
        previous = load_json(args.previous)
        problems = carried_problems(tool, load_json(args.new), previous)
        for problem in problems:
            error("%s: %s" % (args.new, problem))
        if problems:
            return 1
        print("%s: each of the %d cluster patches of the graph before is "
              "there, with the same manifest and sha256"
              % (args.new, len(patches_by_version(tool, previous))))
    elif args.command == "unchanged":
        problem = unchanged_problem(load_json(args.then), load_json(args.now))
        if problem:
            error(problem)
            return 1
        print("the graph before is the one the graph of this release was built on")
    elif args.command == "sync-iso":
        artifacts = load_json(args.artifacts) if args.artifacts else []
        if isinstance(artifacts, dict):
            artifacts = artifacts.get("artifacts") or []
        runs = load_json(args.runs) if args.runs else []
        if isinstance(runs, dict):
            runs = runs.get("workflow_runs") or []
        outputs(sync_iso(args.image_release, load_json(args.github_releases),
                         args.rehearsal, artifacts, runs))
    elif args.command == "body":
        text, problem = release_body(load_tool(), args.version, args.image_release,
                                     args.repository, args.notes_dir)
        if problem:
            warning(problem)
        sys.stdout.write(text)
    elif args.command == "make-latest":
        tool = load_tool()
        path, _ = decide(tool, load_yaml(args.releases), args.version)
        sys.stdout.write(make_latest_steps(tool, args.version, args.repository, path))
    elif args.command == "draft":
        releases = json.loads(sys.stdin.read())
        if not isinstance(releases, list):
            raise ValueError("the release list is not a JSON array")
        for release_id in draft_ids(releases, args.version):
            print(release_id)
    elif args.command == "stale-assets":
        assets = json.loads(sys.stdin.read())
        if not isinstance(assets, list):
            raise ValueError("the asset list is not a JSON array")
        for asset in stale_assets(assets, read_sums(args.files) if args.files else None):
            state = asset.get("state")
            print("%s\t%s\t%s" % (asset["id"], asset.get("name"),
                                  "another sha256" if state == "uploaded" else state))
    elif args.command == "in-order":
        found = not_promoted(load_tool(), load_yaml(args.releases), args.version, args.latest)
        for waits in found:
            error("%s is neither promoted nor blocked, and the graph of %s would offer it to "
                  "nodes. Nothing is published yet. Delete the tag %s. If %s waits for its "
                  "promotion, promote it. If its build failed, set `blocked: true` on it in "
                  "releases.yaml, on main. Then tag %s again (docs/upgrades.md, \"Cutting a node "
                  "patch or a minor\")" % (waits, args.version, args.version, waits, args.version))
        if found:
            return 1
        print("no release between %s, the Latest one, and %s waits" % (args.latest, args.version))
    elif args.command == "leftovers":
        image_tags = load_json(args.image_tags) if args.image_tags else []
        if isinstance(image_tags, dict):        # skopeo list-tags
            image_tags = image_tags.get("Tags") or []
        tags, branches = read_refs(sys.stdin.read())
        runs = load_json(args.runs) if args.runs else []
        found = leftovers(args.prefix, tags, load_json(args.github_releases),
                          image_tags, runs, args.branch, branches)
        for item in found:
            error("the rehearsal %s* left %s" % (args.prefix, item))
        if found:
            return 1
        print("nothing is left of %s*: no tag, no GitHub release%s%s%s"
              % (args.prefix,
                 ", no branch %s" % args.branch if args.branch else "",
                 ", no run of build.yaml" if args.runs else "",
                 ", no image tag" if args.image_tags else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
