"""The release pipeline of a cluster patch (k4all#300, section 7):
bootc/upgrade/release-path.py, release-graph.sh and clear-stale-assets.sh,
and the jobs of .github/workflows/build.yaml that use them.

A version that releases.yaml lists in `clusterPatches` builds no image and
no ISO. Every other build takes the path it took before."""

import copy
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys

import pytest
import yaml

from conftest import REPO, ku
from planner import UPGRADE     # puts release_planner on the path
from release_planner import lab_gate
from test_build_graph_cluster_patches import manifest_text, source_patch
from test_cluster_patches import RELEASES, patch

SCRIPT = os.path.join(UPGRADE, "release-path.py")
RELEASE_GRAPH = os.path.join(UPGRADE, "release-graph.sh")
CLEAR_STALE = os.path.join(UPGRADE, "clear-stale-assets.sh")
BRIDGE_SCRIPT = os.path.join(UPGRADE, "bridge-script.sh")
GRAPH_BEFORE = os.path.join(UPGRADE, "graph-before.sh")
BUILD_GRAPH = os.path.join(UPGRADE, "build-graph.py")
RELEASES_YAML = os.path.join(UPGRADE, "releases.yaml")
MANIFEST = os.path.join(REPO, "bootc", "overlay", "usr", "local", "share",
                        "k4all-release.yaml")


def _load():
    loader = importlib.machinery.SourceFileLoader("release_path", SCRIPT)
    spec = importlib.util.spec_from_loader("release_path", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


rp = _load()
needs_jq = pytest.mark.skipif(shutil.which("jq") is None, reason="needs jq")


def run(*args, stdin=""):
    # Not as under GitHub Actions, where a message is an annotation.
    env = {key: value for key, value in os.environ.items() if key != "GITHUB_ACTIONS"}
    return subprocess.run([sys.executable, SCRIPT] + list(args), input=stdin,
                          capture_output=True, text=True, check=False, env=env)


def source(patches=(), releases=RELEASES):
    """A parsed releases.yaml."""
    return {"clusterPatches": list(patches), "releases": copy.deepcopy(releases)}


def write(tmp_path, name, data):
    path = tmp_path / name
    path.write_text(data if isinstance(data, str) else json.dumps(data))
    return str(path)


def workflow(name="build.yaml"):
    with open(os.path.join(REPO, ".github", "workflows", name), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def needs(job):
    value = job.get("needs", [])
    return [value] if isinstance(value, str) else value


def step(job, name):
    found = [s for s in job["steps"] if s.get("name") == name]
    assert len(found) == 1, (name, [s.get("name") for s in job["steps"]])
    return found[0]


# --- decide: the list decides, never the tag's shape ---------------------------
def test_every_release_of_the_graph_takes_the_image_path():
    with open(RELEASES_YAML, encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    versions = [entry["version"] for entry in data["releases"]]
    assert len(versions) > 20
    for version in versions:
        assert rp.decide(ku, data, version) == ("image", ""), version


@pytest.mark.parametrize("version", [
    "main", "dev-bootc-x", "test-v2.8.0", "v2.9.0", "v2.8.2", "v2.8.1-rc.2", ""])
def test_a_build_that_is_no_cluster_patch_takes_the_image_path(version):
    # A branch build, the nightly, a release with an image, a version the
    # graph does not list yet: the path of every build before v2.8.0.
    data = source([source_patch("v2.8.1"), source_patch("v2.8.1-rc.1")])
    assert rp.decide(ku, data, version) == ("image", "")


@pytest.mark.parametrize("version, listed", [
    ("v2.8.1", "v2.8.1"), ("v2.8.1-rc.1", "v2.8.1-rc.1"), ("2.8.1", "v2.8.1"),
    ("v2.8.4", "v2.8.4")])
def test_a_version_of_cluster_patches_takes_the_cluster_patch_path(version, listed):
    data = source([source_patch("v2.8.1"), source_patch("v2.8.1-rc.1"),
                   source_patch("v2.8.4", "v2.8.3")])
    image_release = "v2.8.3" if listed == "v2.8.4" else "v2.8.0"
    assert rp.decide(ku, data, version) == ("cluster-patch", image_release)


@pytest.mark.parametrize("entry", [
    {"version": "v2.8.1"},                                   # no image release
    {"version": "v2.8.1", "imageRelease": "v2.6.0"},         # not in releases
    {"version": "v2.8.1", "imageRelease": "v2.8.0", "blocked": True},
    {"version": "v2.8.1", "imageRelease": "nonsense"},
])
def test_a_broken_entry_never_falls_back_to_the_image_path(entry):
    # The tool drops such an entry with a warning. Here that would build an
    # image and eight ISOs for a number meant as a cluster patch.
    path, _ = rp.decide(ku, source([entry]), "v2.8.1")
    assert path == "cluster-patch"


def test_a_version_in_both_lists_has_no_path():
    data = source([source_patch("v2.8.3")])
    with pytest.raises(ValueError, match="in releases and in clusterPatches"):
        rp.decide(ku, data, "v2.8.3")


def test_a_list_that_is_not_a_list_has_no_path():
    data = source()
    data["clusterPatches"] = {"version": "v2.8.1"}
    with pytest.raises(ValueError, match="clusterPatches of releases.yaml is not a list"):
        rp.decide(ku, data, "v2.8.1")


@pytest.mark.parametrize("entries", [
    ["v2.8.1"], [source_patch("v2.8.1"), "v2.8.2"], [None], [["v2.8.1"]]])
def test_a_list_with_an_entry_that_is_not_a_mapping_has_no_path(entries, tmp_path):
    # `- v2.8.1` read as "no cluster patch" would build an image for its tag.
    data = source()
    data["clusterPatches"] = entries
    for version in ("v2.8.1", "v2.8.2", "v2.8.3", "main"):
        with pytest.raises(ValueError, match="an entry that is not a mapping"):
            rp.decide(ku, data, version)
    result = run("decide", "v2.8.1", "--releases",
                 write(tmp_path, "releases.yaml", yaml.safe_dump(data)))
    assert result.returncode == 1 and result.stdout == ""
    assert rp.cut_problems(ku, data, "v2.8.1", PUBLISHED)[0].startswith(
        "clusterPatches of releases.yaml has an entry that is not a mapping")


def test_decide_prints_the_outputs_of_the_version_job(tmp_path):
    path = write(tmp_path, "releases.yaml", yaml.safe_dump(source([source_patch("v2.8.1")])))
    result = run("decide", "v2.8.1", "--releases", path)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "path=cluster-patch\nimage_release=v2.8.0\n"
    result = run("decide", "v2.8.3", "--releases", path)
    assert result.stdout == "path=image\nimage_release=\n"
    both = write(tmp_path, "both.yaml", yaml.safe_dump(source([source_patch("v2.8.3")])))
    result = run("decide", "v2.8.3", "--releases", both)
    assert result.returncode == 1 and "never both" in result.stderr
    assert result.stdout == ""


def repo_releases(patches=()):
    """The repository's releases with a list of cluster patches of the
    test's own. The repository's own list is not asked for: these tests run
    also on the commit that adds a cluster patch, and on a rehearsal branch,
    where the release job needs them green."""
    with open(RELEASES_YAML, encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return dict(data, clusterPatches=list(patches))


def test_a_graph_without_cluster_patches_builds_an_image_for_every_tag(tmp_path):
    path = write(tmp_path, "releases.yaml", yaml.safe_dump(repo_releases()))
    for version in ("v2.8.0", "v2.8.1", "v2.9.0", "v2.8.1-rc.1"):
        result = run("decide", version, "--releases", path)
        assert result.stdout == "path=image\nimage_release=\n", version


def test_the_cluster_patches_of_the_repository_take_the_cluster_patch_path():
    # Whatever the repository lists today: none on main until the first one.
    with open(RELEASES_YAML, encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    assert isinstance(data["clusterPatches"], list)
    for entry in data["clusterPatches"]:
        result = run("decide", entry["version"])
        assert result.returncode == 0, result.stderr
        assert result.stdout == "path=cluster-patch\nimage_release=%s\n" % entry["imageRelease"]


# --- cut-from -----------------------------------------------------------------
BRANCHES = "  origin/HEAD -> origin/main\n  origin/main\n  origin/test/v2.8.1\n"


@pytest.mark.parametrize("version, on_main, branches, rehearsal", [
    ("v2.8.1", True, "  origin/main\n", False),
    ("v2.8.1-rc.1", True, BRANCHES, False),         # a candidate cut from main
    ("v2.8.1-rc.1", False, "  origin/test/v2.8.1\n", True),
    ("v2.8.1-rc.1", False, "* origin/test/v2.8.1\n  origin/ra/x\n", True),
])
def test_a_cluster_patch_is_cut_from_main_or_rehearsed_on_a_test_branch(
        version, on_main, branches, rehearsal):
    assert rp.cut_from(version, on_main, rp.remote_branches(branches),
                       prerelease="-" in version) is rehearsal


@pytest.mark.parametrize("version, prerelease, branches, message", [
    ("v2.8.1", False, "  origin/test/v2.8.1\n", "is cut from main"),
    ("v2.8.1", False, "", "is cut from main"),
    ("v2.8.1-rc.1", True, "  origin/feat/x\n", "lives on a test/ branch"),
    ("v2.8.1-rc.1", True, "", "lives on a test/ branch"),
    # a suffix that the version job does not call a prerelease: its release
    # would be a normal one, so it is no rehearsal
    ("v2.8.1-hotfix", False, "  origin/test/v2.8.1\n", "is cut from main"),
    ("v2.8.1-test.1", False, "  origin/test/v2.8.1\n", "is cut from main"),
])
def test_a_cut_from_anywhere_else_is_refused(version, prerelease, branches, message):
    with pytest.raises(ValueError, match=message):
        rp.cut_from(version, False, rp.remote_branches(branches), prerelease)


def version_job_says_prerelease(version):
    """The answer of the "Extract version" step of build.yaml for a tag."""
    script = step(workflow()["jobs"]["version"], "Extract version")["run"]
    env = dict(os.environ, INPUT_VERSION=version, GITHUB_REF_TYPE="tag",
               GITHUB_REF_NAME=version, GITHUB_OUTPUT="/dev/stdout")
    result = subprocess.run(["bash", "-c", script], env=env, capture_output=True,
                            text=True, check=True)
    return "prerelease=true" in result.stdout.splitlines()


@pytest.mark.parametrize("version, rehearsal", [
    ("v2.8.1-rc.1", True), ("v2.8.1-beta", True), ("v2.8.1-alpha.2", True),
    ("v2.8.1-hotfix", False), ("v2.8.1-test.1", False), ("v2.8.1", False)])
def test_one_rule_says_what_a_prerelease_is(version, rehearsal):
    # The version job's. On a test/ branch: a rehearsal exactly when the
    # GitHub release will be a prerelease; anything else is refused, so a
    # version with a suffix is never published from there as a normal release.
    prerelease = version_job_says_prerelease(version)
    assert prerelease is rehearsal
    branches = rp.remote_branches("  origin/test/v2.8.1\n")
    if rehearsal:
        assert rp.cut_from(version, False, branches, prerelease) is True
    else:
        with pytest.raises(ValueError, match="is cut from main"):
            rp.cut_from(version, False, branches, prerelease)
    cut = step(workflow()["jobs"]["cluster-patch"], "Where the cluster patch is cut from")
    assert cut["env"]["PRERELEASE"] == "${{ needs.version.outputs.prerelease }}"
    assert 'if [ "$PRERELEASE" = true ]; then ARGS+=(--prerelease); fi' in cut["run"]


def test_cut_from_prints_whether_it_is_a_rehearsal():
    result = run("cut-from", "v2.8.1-rc.1", "--prerelease", stdin="  origin/test/v2.8.1\n")
    assert (result.returncode, result.stdout) == (0, "rehearsal=true\n")
    result = run("cut-from", "v2.8.1", "--on-main", stdin=BRANCHES)
    assert (result.returncode, result.stdout) == (0, "rehearsal=false\n")
    result = run("cut-from", "v2.8.1", stdin="  origin/test/v2.8.1\n")
    assert result.returncode == 1 and "ADR-0010" in result.stderr
    # without the version job's word a suffix makes no rehearsal
    result = run("cut-from", "v2.8.1-rc.1", stdin="  origin/test/v2.8.1\n")
    assert result.returncode == 1 and result.stdout == ""


# --- cut-checks ---------------------------------------------------------------
def gh_releases(*published, drafts=(), prereleases=()):
    """What `gh release list --json tagName,isDraft,isPrerelease` prints."""
    return ([{"tagName": tag, "isDraft": False, "isPrerelease": False} for tag in published]
            + [{"tagName": tag, "isDraft": True, "isPrerelease": False} for tag in drafts]
            + [{"tagName": tag, "isDraft": False, "isPrerelease": True} for tag in prereleases])


PUBLISHED = gh_releases("v2.7.8", "v2.8.0", "v2.8.3")


def test_a_cluster_patch_on_a_published_release_can_be_cut():
    assert rp.cut_problems(ku, source([source_patch("v2.8.1")]), "v2.8.1", PUBLISHED) == []


def blocked_release(version):
    return [dict(rel, blocked=True) if rel["version"] == version else rel
            for rel in copy.deepcopy(RELEASES)]


@pytest.mark.parametrize("data, version, github, message", [
    # a version in both lists
    (source([source_patch("v2.8.3")]), "v2.8.3", PUBLISHED,
     "v2.8.3 is in releases and in clusterPatches"),
    # a blocked entry
    (source([source_patch("v2.8.1", blocked=True)]), "v2.8.1", PUBLISHED,
     "v2.8.1 is blocked in releases.yaml: nothing is released"),
    # the image release does not exist
    (source([source_patch("v2.8.1", "v2.8.9")]), "v2.8.1", gh_releases("v2.8.9"),
     "the image release v2.8.9 of v2.8.1 is not in releases"),
    (source([{"version": "v2.8.1", "notes": "x"}]), "v2.8.1", PUBLISHED,
     "v2.8.1 names no imageRelease"),
    # the image release is blocked
    (source([source_patch("v2.8.1")], blocked_release("v2.8.0")), "v2.8.1", PUBLISHED,
     "the image release v2.8.0 of v2.8.1 is blocked"),
    # the image release is not published
    (source([source_patch("v2.8.1")]), "v2.8.1", gh_releases("v2.7.8"),
     "the image release v2.8.0 of v2.8.1 has no GitHub release"),
    (source([source_patch("v2.8.1")]), "v2.8.1", gh_releases("v2.7.8", drafts=["v2.8.0"]),
     "the image release v2.8.0 of v2.8.1 is a draft"),
    # published, and not promoted: a candidate
    (source([source_patch("v2.8.1")]), "v2.8.1", gh_releases(prereleases=["v2.8.0"]),
     "the image release v2.8.0 of v2.8.1 is a prerelease"),
    # not a cluster patch at all
    (source([source_patch("v2.8.1")]), "v2.8.2", PUBLISHED,
     "v2.8.2 is not in clusterPatches"),
    (source([source_patch("v2.8.1"), source_patch("v2.8.1")]), "v2.8.1", PUBLISHED,
     "v2.8.1 is in clusterPatches 2 times"),
])
def test_what_stops_a_cut(data, version, github, message):
    problems = rp.cut_problems(ku, data, version, github)
    assert [p for p in problems if p.startswith(message)], problems


def test_a_cluster_patch_waits_for_the_promotion_of_its_image_release():
    data = source([source_patch("v2.8.1")])
    [problem] = rp.cut_problems(ku, data, "v2.8.1", gh_releases(prereleases=["v2.8.0"]))
    assert problem.endswith("Promote v2.8.0 first")
    [problem] = rp.cut_problems(ku, data, "v2.8.1", gh_releases(drafts=["v2.8.0"]))
    assert problem.endswith("Publish v2.8.0 first")


def test_a_rehearsal_needs_no_published_image_release():
    # v2.8.0 is rehearsed before its tag: no GitHub release yet.
    data = source([source_patch("v2.8.1-rc.1")])
    assert rp.cut_problems(ku, data, "v2.8.1-rc.1", gh_releases("v2.7.8"), rehearsal=True) == []
    problems = rp.cut_problems(ku, data, "v2.8.1-rc.1", gh_releases("v2.7.8"))
    assert len(problems) == 1 and "has no GitHub release" in problems[0]
    # and a rehearsal keeps every other check
    data = source([source_patch("v2.8.1-rc.1", blocked=True)])
    assert rp.cut_problems(ku, data, "v2.8.1-rc.1", [], rehearsal=True)


def test_cut_checks_prints_every_problem(tmp_path):
    releases = write(tmp_path, "releases.yaml", yaml.safe_dump(
        source([source_patch("v2.8.3", blocked=True)])))
    github = write(tmp_path, "github.json", gh_releases("v2.7.8"))
    result = run("cut-checks", "v2.8.3", "--releases", releases, "--github-releases", github)
    assert result.returncode == 1
    for message in ("in releases and in clusterPatches", "is blocked in releases.yaml",
                    "has no GitHub release"):
        assert message in result.stderr
    good = write(tmp_path, "good.yaml", yaml.safe_dump(source([source_patch("v2.8.1")])))
    result = run("cut-checks", "v2.8.1", "--releases", good, "--github-releases",
                 write(tmp_path, "published.json", PUBLISHED))
    assert result.returncode == 0, result.stderr
    assert "v2.8.1 can be cut as a cluster patch" in result.stdout


# --- stamp --------------------------------------------------------------------
def test_the_stamp_changes_one_line_of_the_shipped_manifest():
    with open(MANIFEST, encoding="utf-8", newline="") as fh:
        text = fh.read()
    stamped = rp.stamp(text, "v2.8.1")
    before, after = text.splitlines(keepends=True), stamped.splitlines(keepends=True)
    assert len(before) == len(after)
    changed = [(a, b) for a, b in zip(before, after) if a != b]
    assert changed == [("    imageTag: latest\n", "    imageTag: v2.8.1\n")]
    assert yaml.safe_load(stamped)["spec"]["osImage"]["imageTag"] == "v2.8.1"


def test_two_stamps_of_a_tag_are_the_same_bytes(tmp_path):
    # The sha256 of the file is in the graph: a rerun must not change it.
    digests = set()
    for name in ("one.yaml", "two.yaml"):
        out = tmp_path / name
        result = run("stamp", "v2.8.1", "-o", str(out))
        assert result.returncode == 0, result.stderr
        digests.add(hashlib.sha256(out.read_bytes()).hexdigest())
    assert len(digests) == 1
    # and a stamped file stamped again does not move
    again = tmp_path / "again.yaml"
    assert run("stamp", "v2.8.1", str(tmp_path / "one.yaml"), "-o", str(again)).returncode == 0
    assert again.read_bytes() == (tmp_path / "one.yaml").read_bytes()


STAMP_TEXT = """\
apiVersion: k4all.magesgate.com/v1alpha1
kind: ReleaseManifest
spec:
  # the image CI stamps
  osImage:
    name: k4all-bootc
    imageTag: latest   # stamped by CI
  components:
    demo:
      version: "1.0"
      inlineManifests:
        - |
          spec:
            osImage:
              imageTag: not-this-one
"""


def test_the_stamp_keeps_comments_and_other_image_tags():
    stamped = rp.stamp(STAMP_TEXT, "v2.8.1-rc.1")
    assert "    imageTag: v2.8.1-rc.1\n" in stamped
    assert "# the image CI stamps" in stamped and "imageTag: not-this-one" in stamped
    assert stamped.count("\n") == STAMP_TEXT.count("\n")


@pytest.mark.parametrize("text, message", [
    ("spec:\n  osImage:\n    name: x\n", "on 0 lines"),
    ("spec:\n  osImage:\n    imageTag: a\n    imageTag: b\n", "on 2 lines"),
    ("kind: ReleaseManifest\n", "on 0 lines"),
    ("spec:\n  osImage:\n    imageTag: a\n---\nspec: {}\n", "not one YAML document"),
])
def test_a_manifest_that_cannot_be_stamped_is_refused(text, message):
    with pytest.raises(ValueError, match=message):
        rp.stamp(text, "v2.8.1")


# --- image-manifest -----------------------------------------------------------
def shows(**refs):
    """A git show over ``refs`` ({ref: text})."""
    seen = []

    def show(ref, path):
        seen.append((ref, path))
        return refs.get(ref)
    show.seen = seen
    return show


def test_the_image_release_manifest_comes_from_its_tag():
    show = shows(**{"refs/tags/v2.8.0": "tagged", "refs/remotes/origin/test/v2.8.0": "branch"})
    assert rp.image_manifest("v2.8.0", False, show) == ("tagged", "refs/tags/v2.8.0")
    assert rp.image_manifest("v2.8.0", True, show) == ("tagged", "refs/tags/v2.8.0")
    assert show.seen[0] == ("refs/tags/v2.8.0",
                            "bootc/overlay/usr/local/share/k4all-release.yaml")


def test_a_rehearsal_reads_it_from_the_test_branch_of_the_image_release():
    show = shows(**{"refs/remotes/origin/test/v2.8.0": "branch"})
    assert rp.image_manifest("v2.8.0", True, show) == (
        "branch", "refs/remotes/origin/test/v2.8.0")
    # a real cluster patch never: its image release is tagged
    with pytest.raises(ValueError, match="the tag v2.8.0 is not in this checkout"):
        rp.image_manifest("v2.8.0", False, show)
    with pytest.raises(ValueError, match="neither the tag v2.8.0 nor the branch test/v2.8.0"):
        rp.image_manifest("v2.8.0", True, shows())


def test_the_image_manifest_command_reads_a_tag_of_this_repository(tmp_path):
    out = tmp_path / "image-release.yaml"
    result = run("image-manifest", "v2.7.7", "-o", str(out))
    assert result.returncode == 0, result.stderr
    assert "kube-vip" in yaml.safe_load(out.read_text())["spec"]["components"]
    result = run("image-manifest", "v9.9.9", "-o", str(out))
    assert result.returncode == 1 and "v9.9.9 is not in this checkout" in result.stderr


# --- carried: what clusters were offered does not change ------------------------
def graph(*patches, releases=RELEASES):
    return {"schema": 1, "image": "ghcr.io/gpillon/k4all-bootc",
            "releases": copy.deepcopy(releases), "clusterPatches": list(patches)}


def test_a_graph_that_carries_the_older_cluster_patches_passes():
    before = graph(patch("v2.8.1"), patch("v2.8.2"))
    after = graph(patch("v2.8.1"), patch("v2.8.2", blocked=True),
                  patch("v2.8.4", "v2.8.3", manifestSha256="cd" * 32))
    assert rp.carried_problems(ku, after, before) == []


@pytest.mark.parametrize("previous", [
    {"schema": 1, "image": "x", "releases": []},      # v2.7.8's: no such key
    graph(), {"clusterPatches": None}, {}, []])
def test_a_graph_before_without_cluster_patches_asks_nothing(previous):
    assert rp.carried_problems(ku, graph(patch("v2.8.1")), previous) == []
    assert rp.carried_problems(ku, graph(), previous) == []


@pytest.mark.parametrize("change, message", [
    (lambda entries: entries.pop(0),
     "cluster patch v2.8.1 is in the graph before and not in this one"),
    (lambda entries: entries[0].update(manifestSha256="cd" * 32),
     "cluster patch v2.8.1: manifestSha256 was " + "ab" * 32),
    (lambda entries: entries[0].pop("manifestSha256"),
     "cluster patch v2.8.1: manifestSha256 was " + "ab" * 32),
    (lambda entries: entries[0].update(manifest="https://example.invalid/other.yaml"),
     "cluster patch v2.8.1: manifest was https://example.invalid/v2.8.1/"),
    (lambda entries: entries[0].update(imageRelease="v2.7.8"),
     "cluster patch v2.8.1: imageRelease was v2.8.0"),
])
def test_an_older_cluster_patch_that_is_gone_or_changed_fails(change, message):
    before = graph(patch("v2.8.1"), patch("v2.8.2"))
    after = copy.deepcopy(before)
    change(after["clusterPatches"])
    problems = rp.carried_problems(ku, after, before)
    assert len(problems) == 1 and problems[0].startswith(message), problems


def test_the_graph_before_an_exit_patch_has_no_cluster_patch_after_it():
    # v2.8.9 is cut from the 2.8 stream's branch after v2.9.1 went out: its
    # branch cannot list v2.9.1 (v2.9.0 is not in its graph), and its graph
    # is never the Latest release's.
    latest = graph(patch("v2.8.1"), patch("v2.9.1", "v2.9.0"), patch("v2.8.2"))
    before = rp.graph_before(ku, latest, "v2.8.9")
    assert [entry["version"] for entry in before["clusterPatches"]] == ["v2.8.1", "v2.8.2"]
    assert before["releases"] == latest["releases"] and len(latest["clusterPatches"]) == 3
    # for the highest release, which is every release cut from main, the
    # graph before is the Latest release's, all of it
    assert rp.graph_before(ku, latest, "v2.9.2") == latest
    assert rp.graph_before(ku, latest, "v2.9.1") == latest      # a rerun of Latest
    # a candidate of v2.9.1 comes before it
    assert len(rp.graph_before(ku, latest, "v2.9.1-rc.1")["clusterPatches"]) == 2


@pytest.mark.parametrize("previous", [
    {"schema": 1, "releases": []}, {"clusterPatches": None}, {"clusterPatches": "x"}, []])
def test_a_graph_before_without_a_list_stays_as_it_is(previous):
    assert rp.graph_before(ku, previous, "v2.8.9") == previous


def test_the_graph_before_keeps_what_it_cannot_read():
    # build-graph.py is the one that judges an entry of the graph before.
    entries = [{"version": "nonsense"}, {"imageRelease": "v2.8.0"}, "text", patch("v2.9.1")]
    before = rp.graph_before(ku, {"clusterPatches": entries}, "v2.8.9")
    assert before["clusterPatches"] == entries[:3]
    # and a build that is no release keeps everything
    assert rp.graph_before(ku, {"clusterPatches": entries}, "main")["clusterPatches"] == entries


def test_the_before_command(tmp_path):
    latest = write(tmp_path, "latest.json", graph(patch("v2.8.1"), patch("v2.9.1", "v2.9.0")))
    out = tmp_path / "before.json"
    result = run("before", latest, "--version", "v2.8.9", "-o", str(out))
    assert result.returncode == 0, result.stderr
    assert "without 1 cluster patches newer than it" in result.stdout
    assert json.loads(out.read_text())["clusterPatches"] == [patch("v2.8.1")]
    result = run("before", latest, "--version", "v2.9.2", "-o", str(out))
    assert result.returncode == 0 and result.stdout == ""
    assert json.loads(out.read_text()) == graph(patch("v2.8.1"), patch("v2.9.1", "v2.9.0"))


def test_a_blocked_entry_that_never_had_a_manifest_asks_for_none():
    before = graph(patch("v2.8.1", blocked=True, manifest=None, manifestSha256=None))
    assert rp.carried_problems(ku, copy.deepcopy(before), before) == []


def test_the_carried_command(tmp_path):
    before = write(tmp_path, "before.json", graph(patch("v2.8.1")))
    same = write(tmp_path, "same.json", graph(patch("v2.8.1"), patch("v2.8.2")))
    gone = write(tmp_path, "gone.json", graph(patch("v2.8.2")))
    result = run("carried", same, before)
    assert result.returncode == 0, result.stderr
    assert "each of the 1 cluster patches of the graph before is there" in result.stdout
    result = run("carried", gone, before)
    assert result.returncode == 1
    assert "is blocked (blocked: true in releases.yaml), never deleted" in result.stderr


# --- release-graph.sh: one way to build the graph of a release ------------------
def asset_patch(version, image_release="v2.8.0", **extra):
    """An entry of a published graph, as build-graph.py takes it from the
    graph before: its manifest is the asset of its own release."""
    return patch(version, image_release, manifest=(
        "https://github.com/gpillon/k4all/releases/download/%s/k4all-release.yaml"
        % version), **extra)


def release_graph(tmp_path, previous, *args, releases=None, name="out.json", version=None):
    out = tmp_path / name
    env = dict(os.environ, PREVIOUS_GRAPH=write(tmp_path, "previous-%s" % name, previous),
               GITHUB_REPOSITORY="gpillon/k4all",
               IMAGE_NAME="ghcr.io/gpillon/k4all-bootc")
    env.pop("GITHUB_ACTIONS", None)
    env.pop("VERSION", None)
    if version:
        env["VERSION"] = version
    if releases is not None:
        env["RELEASES_YAML"] = write(tmp_path, "releases-%s.yaml" % name,
                                     yaml.safe_dump(releases))
    result = subprocess.run(["bash", RELEASE_GRAPH, str(out)] + list(args),
                            capture_output=True, text=True, check=False, env=env)
    return result, out


@pytest.mark.parametrize("releases, code, message", [
    ([source_patch("v2.8.1")], 0, ""),
    ([], 1, "releases.yaml does not list it"),
])
def test_the_graph_script_leaves_no_temporary_directory(tmp_path, releases, code, message):
    # Neither when it fails (k4all#369). As on a developer's machine: the graph
    # before is a download, so graph-before.sh makes a directory of its own too.
    fakes, temp = tmp_path / "bin", tmp_path / "temp"
    fakes.mkdir()
    temp.mkdir()
    latest = write(tmp_path, "latest.json", graph(asset_patch("v2.8.1")))
    curl = fakes / "curl"
    curl.write_text("#!/bin/bash\n"
                    'while [ "$1" != -o ]; do shift; done\n'
                    'cp "%s" "$2" && dirname "$2" >> "%s/made"\n' % (latest, tmp_path))
    curl.chmod(0o755)
    env = {key: value for key, value in os.environ.items()
           if key not in ("GITHUB_ACTIONS", "PREVIOUS_GRAPH", "GRAPH_BEFORE")}
    env.update(PATH="%s:%s" % (fakes, os.environ["PATH"]), TMPDIR=str(temp),
               GITHUB_REPOSITORY="gpillon/k4all", VERSION="v2.8.2",
               IMAGE_NAME="ghcr.io/gpillon/k4all-bootc",
               RELEASES_YAML=write(tmp_path, "releases.yaml",
                                   yaml.safe_dump(source(releases))))

    def run_it(name):
        return subprocess.run(["bash", RELEASE_GRAPH, str(tmp_path / name)], env=env,
                              capture_output=True, text=True, check=False)
    result = run_it("out.json")
    assert result.returncode == code and message in result.stderr, result.stderr
    made = (tmp_path / "made").read_text().split()
    assert len(made) == 1 and made[0].startswith(str(temp)), made
    assert list(temp.iterdir()) == []
    # a file that the caller names is the caller's: the cluster-patch job keeps it
    env["GRAPH_BEFORE"] = str(tmp_path / "kept.json")
    assert run_it("again.json").returncode == code
    assert json.loads((tmp_path / "kept.json").read_text()) == graph(asset_patch("v2.8.1"))
    assert list(temp.iterdir()) == []


def digests():
    """--digest for every release of the repo graph: what --resolve-digests
    reads from the registry in the release job."""
    with open(RELEASES_YAML, encoding="utf-8") as fh:
        versions = [entry["version"] for entry in yaml.safe_load(fh)["releases"]]
    args = []
    for number, version in enumerate(versions):
        args += ["--digest", "%s=sha256:%064x" % (version, number)]
    return args


@pytest.mark.parametrize("previous", [
    # v2.7.8's graph, the one v2.8.0's own cut reads: no clusterPatches key
    {"schema": 1, "image": "ghcr.io/gpillon/k4all-bootc", "releases": []},
    # the graph of a release from v2.8.0 on, with no cluster patch yet
    {"schema": 1, "image": "ghcr.io/gpillon/k4all-bootc", "releases": [],
     "clusterPatches": []},
])
def test_without_cluster_patches_the_graph_is_the_one_built_before(tmp_path, previous):
    # The release job built its graph with build-graph.py, --image and the
    # digests. With clusterPatches: [] the script must write those bytes.
    # The source is the repository's releases with an empty list of its own
    # (repo_releases): the repository may list a cluster patch.
    source_graph = repo_releases()
    source_file = write(tmp_path, "source.yaml", yaml.safe_dump(source_graph))
    old = subprocess.run(
        [sys.executable, BUILD_GRAPH, source_file, "--image",
         "ghcr.io/gpillon/k4all-bootc", "--require-digests"] + digests(),
        capture_output=True, check=False)
    assert old.returncode == 0, old.stderr
    result, out = release_graph(tmp_path, previous, "--require-digests", *digests(),
                                releases=source_graph, version="v2.8.0")
    assert result.returncode == 0, result.stderr
    assert out.read_bytes() == old.stdout
    doc = json.loads(old.stdout)
    assert doc["clusterPatches"] == [] and len(doc["releases"]) > 20
    # and the check before the ISOs builds the same graph, without digests
    old = subprocess.run([sys.executable, BUILD_GRAPH, source_file, "--image",
                          "ghcr.io/gpillon/k4all-bootc"], capture_output=True, check=False)
    result, out = release_graph(tmp_path, previous, name="early.json",
                                releases=source_graph, version="v2.8.0")
    assert result.returncode == 0, result.stderr
    assert out.read_bytes() == old.stdout


def test_the_graph_script_carries_an_older_cluster_patch(tmp_path):
    releases = source([source_patch("v2.8.1")])
    result, out = release_graph(tmp_path, graph(asset_patch("v2.8.1")), releases=releases,
                                version="v2.8.2")
    assert result.returncode == 0, result.stderr
    assert json.loads(out.read_text())["clusterPatches"] == [asset_patch("v2.8.1")]


def test_the_graph_script_refuses_a_manifest_that_is_not_the_release_s_asset(tmp_path):
    # build-graph.py takes from the graph before only the URL of the asset
    # of the cluster patch's own release, in this repository.
    releases = source([source_patch("v2.8.1")])
    result, _ = release_graph(tmp_path, graph(patch("v2.8.1")), releases=releases)
    assert result.returncode == 1
    assert "not its release's own asset" in result.stderr


def test_the_graph_script_fails_without_the_manifest_of_an_older_one(tmp_path):
    # The graph before does not give it: the release job would publish a
    # cluster patch that no node can sync.
    releases = source([source_patch("v2.8.1")])
    result, _ = release_graph(tmp_path, graph(), releases=releases)
    assert result.returncode == 1
    assert "no manifest for cluster patch v2.8.1" in result.stderr


def test_the_graph_script_fails_when_an_older_one_is_gone(tmp_path):
    for version in (None, "v2.8.3"):
        result, _ = release_graph(tmp_path, graph(asset_patch("v2.8.1")), releases=source(),
                                  version=version)
        assert result.returncode == 1
        assert ("cluster patch v2.8.1: the graph of the release before published it and "
                "releases.yaml does not list it") in result.stderr


def test_the_graph_script_builds_an_exit_patch_after_a_later_cluster_patch(tmp_path):
    # The 2.8 stream is frozen, v2.9.1 is out, and v2.8.9 fixes the hop to
    # v2.9.0. Its branch lists the cluster patches of its own stream only.
    branch = source([source_patch("v2.8.1")], RELEASES + [
        dict(RELEASES[2], version="v2.8.9", minFrom="v2.8.3")])
    latest = graph(asset_patch("v2.8.1"), asset_patch("v2.9.1", "v2.9.0"))
    result, out = release_graph(tmp_path, latest, releases=branch, version="v2.8.9")
    assert result.returncode == 0, result.stderr
    assert json.loads(out.read_text())["clusterPatches"] == [asset_patch("v2.8.1")]
    # Without the version the graph before is Latest's as it is, and the
    # build stops on the cluster patch the branch cannot list.
    result, _ = release_graph(tmp_path, latest, releases=branch, name="all.json")
    assert result.returncode == 1
    assert "cluster patch v2.9.1: the graph of the release before published it" in result.stderr


def test_a_second_rehearsal_blocks_or_replaces_the_first(tmp_path):
    # The graph before is the Latest release's: it never lists a rehearsal,
    # so it has no manifest for v2.8.1-rc.1 when v2.8.1-rc.2 is built.
    text = manifest_text("v2.8.1-rc.2")
    args = ["--manifest", "v2.8.1-rc.2=" + write(tmp_path, "k4all-release.yaml", text),
            "--manifest", "v2.8.0=" + write(tmp_path, "image.yaml", manifest_text("v2.8.0"))]
    both = source([source_patch("v2.8.1-rc.1"), source_patch("v2.8.1-rc.2")])
    result, _ = release_graph(tmp_path, graph(), *args, releases=both, version="v2.8.1-rc.2")
    assert result.returncode == 1
    assert "no manifest for cluster patch v2.8.1-rc.1" in result.stderr
    blocked = source([source_patch("v2.8.1-rc.1", blocked=True), source_patch("v2.8.1-rc.2")])
    result, out = release_graph(tmp_path, graph(), *args, releases=blocked,
                                version="v2.8.1-rc.2")
    assert result.returncode == 0, result.stderr
    first, second = json.loads(out.read_text())["clusterPatches"]
    assert first["blocked"] is True and "manifest" not in first
    assert second["manifestSha256"] == hashlib.sha256(text.encode()).hexdigest()


def test_the_graph_script_pins_the_manifest_being_released(tmp_path):
    text = manifest_text("v2.8.2")
    manifest = write(tmp_path, "k4all-release.yaml", text)
    image = write(tmp_path, "image-release.yaml", manifest_text("v2.8.0"))
    releases = source([source_patch("v2.8.1"), source_patch("v2.8.2")])
    result, out = release_graph(
        tmp_path, graph(asset_patch("v2.8.1")), "--manifest", "v2.8.2=" + manifest,
        "--manifest", "v2.8.0=" + image, releases=releases, version="v2.8.2")
    assert result.returncode == 0, result.stderr
    first, second = json.loads(out.read_text())["clusterPatches"]
    assert first == asset_patch("v2.8.1")
    assert second["manifestSha256"] == hashlib.sha256(text.encode()).hexdigest()
    assert second["manifest"] == ("https://github.com/gpillon/k4all/releases/download/"
                                  "v2.8.2/k4all-release.yaml")


# --- bridge-script.sh: the third asset ------------------------------------------
def bridge_script(tmp_path, bridge):
    out = tmp_path / "k4all-bridge.sh"
    doc = {"releases": [{"version": "v2.2.3", "indexDigest": "sha256:" + "1" * 64},
                        dict({"version": "v2.2.4"}, **bridge)]}
    result = subprocess.run(
        ["bash", BRIDGE_SCRIPT, write(tmp_path, "graph.json", doc), str(out)],
        capture_output=True, text=True, check=False)
    return result, out


@needs_jq
def test_the_bridge_script_of_a_cluster_patch_has_the_index_digest(tmp_path):
    digest = "sha256:" + "a" * 64
    result, out = bridge_script(tmp_path, {"indexDigest": digest})
    assert result.returncode == 0, result.stderr
    with open(os.path.join(REPO, "bootc", "scripts", "k4all-bridge.sh"),
              encoding="utf-8") as fh:
        source_text = fh.read()
    assert "@@BRIDGE_DIGEST@@" in source_text
    assert out.read_text() == source_text.replace("@@BRIDGE_DIGEST@@", digest)
    assert os.stat(out).st_mode & stat.S_IXUSR


@needs_jq
@pytest.mark.parametrize("bridge", [
    {}, {"digest": "sha256:" + "a" * 64}, {"indexDigest": ""}, {"indexDigest": "latest"}])
def test_a_graph_without_the_bridge_s_index_digest_gives_no_bridge_script(tmp_path, bridge):
    # From "digest" jq would print null, and the bridge would follow the tag.
    result, _ = bridge_script(tmp_path, bridge)
    assert result.returncode == 1
    assert "no index digest for the v2.2.4 bridge" in result.stderr


@needs_jq
def test_the_script_and_the_release_job_stamp_the_bridge_the_same_way():
    # The release job of a release with an image has these lines inline.
    with open(BRIDGE_SCRIPT, encoding="utf-8") as fh:
        script = fh.read()
    inline = step(workflow()["jobs"]["release"], "Build upgrade graph and bridge script")["run"]
    query = """jq -r '.releases[] | select(.version == "v2.2.4") | .indexDigest'"""
    assert query in script and query in inline
    assert "sha256:*) ;;" in script and "sha256:*) ;;" in inline
    assert 's|@@BRIDGE_DIGEST@@|' in script and 's|@@BRIDGE_DIGEST@@|' in inline
    build = step(workflow()["jobs"]["cluster-patch"], "Build upgrade graph and bridge script")
    assert ("bootc/upgrade/bridge-script.sh out/upgrade-graph.json out/k4all-bridge.sh"
            in build["run"])


# --- sync-iso: the ISO of the image release, for the VM test --------------------
def artifact(run_id, branch, created, expired=False, name="isos-bootstrap-amd64"):
    return {"id": run_id * 10, "name": name, "expired": expired, "created_at": created,
            "workflow_run": {"id": run_id, "head_branch": branch, "head_sha": "0" * 40}}


def build_run(run_id, branch="test/v2.8.0", conclusion="success",
              event="workflow_dispatch"):
    """A run of build.yaml, as GitHub's API lists it."""
    return {"id": run_id, "head_branch": branch, "event": event, "status": "completed",
            "conclusion": conclusion}


def test_a_published_image_release_gives_its_own_iso():
    assert rp.sync_iso("v2.8.0", PUBLISHED) == {
        "iso_source": "release", "iso_release": "v2.8.0", "iso_run_id": ""}
    # also in a rehearsal, once the image release is out
    assert rp.sync_iso("v2.8.0", PUBLISHED, rehearsal=True,
                       artifacts=[artifact(7, "test/v2.8.0", "2026-12-24T10:00:00Z")],
                       runs=[build_run(7)])["iso_source"] == "release"


def test_a_rehearsal_takes_the_newest_iso_of_a_green_build_on_the_test_branch():
    artifacts = [
        artifact(5, "test/v2.8.0", "2026-12-22T10:00:00Z", expired=True),
        artifact(7, "test/v2.8.0", "2026-12-23T10:00:00Z"),
        artifact(8, "test/v2.8.0", "2026-12-24T10:00:00Z"),
        artifact(9, "test/v2.7.8", "2026-12-24T11:00:00Z"),     # another release
        artifact(10, "test/v2.8.0", "2026-12-24T12:00:00Z", name="isos-worker-amd64"),
        artifact(11, "test/v2.8.0", "2026-12-24T13:00:00Z"),    # its VM test was red
        artifact(12, "test/v2.8.0", "2026-12-24T14:00:00Z"),    # cancelled
        artifact(13, "test/v2.8.0", "2026-12-24T15:00:00Z"),    # a push, not a dispatch
        artifact(14, "test/v2.8.0", "2026-12-24T16:00:00Z"),    # a run the list does not have
    ]
    runs = [build_run(5), build_run(7), build_run(8), build_run(9, "test/v2.7.8"),
            build_run(10), build_run(11, conclusion="failure"),
            build_run(12, conclusion="cancelled"), build_run(13, event="push")]
    assert rp.sync_iso("v2.8.0", gh_releases("v2.7.8"), rehearsal=True,
                       artifacts=artifacts, runs=runs) == {
        "iso_source": "artifact", "iso_release": "", "iso_run_id": "8"}


DISPATCH = "gh workflow run build.yaml --ref test/v2.8.0 -f version=v2.8.0 -f build_iso=true"


def test_an_iso_of_a_build_that_was_not_green_is_not_installed():
    artifacts = [artifact(11, "test/v2.8.0", "2026-12-24T13:00:00Z"),
                 artifact(12, "test/v2.8.0", "2026-12-24T14:00:00Z")]
    with pytest.raises(ValueError) as error:
        rp.sync_iso("v2.8.0", [], rehearsal=True, artifacts=artifacts,
                    runs=[build_run(11, conclusion="failure")])
    message = str(error.value)
    assert "no rehearsal build of v2.8.0 that still has its ISOs ended green" in message
    assert "run 11: failure" in message
    assert "run 12: not a dispatch on test/v2.8.0" in message and DISPATCH in message
    # and without the list of runs nothing is known to be green
    with pytest.raises(ValueError, match="ended green"):
        rp.sync_iso("v2.8.0", [], rehearsal=True, artifacts=artifacts)


def test_an_expired_iso_says_which_dispatch_to_run_again():
    artifacts = [artifact(5, "test/v2.8.0", "2026-12-20T10:00:00Z", expired=True)]
    with pytest.raises(ValueError) as error:
        rp.sync_iso("v2.8.0", [], rehearsal=True, artifacts=artifacts, runs=[build_run(5)])
    message = str(error.value)
    assert "run 5, 2026-12-20T10:00:00Z) has expired" in message
    assert "keeps its ISOs for 3 days" in message and DISPATCH in message


def test_no_rehearsal_build_says_which_dispatch_to_run():
    with pytest.raises(ValueError) as error:
        rp.sync_iso("v2.8.0", [], rehearsal=True, artifacts=[])
    assert "no rehearsal build of the image release v2.8.0" in str(error.value)
    assert DISPATCH in str(error.value)


def test_a_real_cluster_patch_never_installs_a_rehearsal_iso():
    artifacts = [artifact(8, "test/v2.8.0", "2026-12-24T10:00:00Z")]
    with pytest.raises(ValueError, match="is not a published GitHub release"):
        rp.sync_iso("v2.8.0", gh_releases(drafts=["v2.8.0"]), artifacts=artifacts,
                    runs=[build_run(8)])


def test_the_vm_job_checks_that_the_iso_is_the_image_release_s():
    # GitHub's API does not give the `version` input of the run that built
    # an artifact. The name of the ISO does.
    install = [s for s in workflow("vm-test.yaml")["jobs"]["vm"]["steps"]
               if s.get("name") == "The ISO to install"][0]
    script = install["run"]
    assert '"k4all-bootstrap-${SYNC_RELEASE}-x86_64.iso") ;;' in script
    check = script[script.index('if [ "$JOB" = sync ]; then\n  #'):script.index('echo "iso=')]
    for name, code in (("k4all-bootstrap-v2.8.0-x86_64.iso", 0),
                       ("k4all-bootstrap-v2.8.0-rc.1-x86_64.iso", 1),
                       ("k4all-bootstrap-v2.7.8-x86_64.iso", 1),
                       ("k4all-worker-v2.8.0-x86_64.iso", 1)):
        env = dict(os.environ, JOB="sync", SYNC_RELEASE="v2.8.0", ISO="/x/iso/" + name)
        result = subprocess.run(["bash", "-c", "set -euo pipefail\n" + check], env=env,
                                capture_output=True, text=True, check=False)
        assert result.returncode == code, (name, result.stdout)
    step_ = step(workflow()["jobs"]["cluster-patch"],
                 "Where the VM test takes the ISO of the image release from")
    assert "workflows/build.yaml/runs?branch=test/${IMAGE_RELEASE}&event=workflow_dispatch" \
        in step_["run"]
    assert '--runs "$RUNNER_TEMP/runs.json"' in step_["run"]


def test_the_retention_in_the_message_is_the_workflow_s():
    upload = step(workflow()["jobs"]["build-iso"], "Upload ISO artifacts")
    assert upload["with"]["retention-days"] == rp.ISO_ARTIFACT_DAYS
    assert rp.ISO_ARTIFACT == "isos-bootstrap-amd64"
    assert upload["with"]["name"] == "isos-${{ matrix.suffix }}-${{ matrix.arch }}"


def test_sync_iso_prints_the_inputs_of_the_vm_test(tmp_path):
    github = write(tmp_path, "github.json", gh_releases("v2.7.8"))
    artifacts = write(tmp_path, "artifacts.json",
                      [artifact(8, "test/v2.8.0", "2026-12-24T10:00:00Z")])
    runs = write(tmp_path, "runs.json", [build_run(8)])
    result = run("sync-iso", "v2.8.0", "--github-releases", github, "--rehearsal",
                 "--artifacts", artifacts, "--runs", runs)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "iso_source=artifact\niso_release=\niso_run_id=8\n"
    result = run("sync-iso", "v2.8.0", "--github-releases", github)
    assert result.returncode == 1 and result.stdout == ""


# --- body ---------------------------------------------------------------------
def test_the_body_of_a_cluster_patch_names_the_release_with_the_isos(tmp_path):
    (tmp_path / "v2.8.1.md").write_text("### What changes\n\nTopoLVM chart 17.4.0.")
    text, problem = rp.release_body(ku, "v2.8.1", "v2.8.0", "gpillon/k4all", str(tmp_path))
    assert problem is None
    assert text.startswith("## K4All v2.8.1\n")
    assert "https://github.com/gpillon/k4all/releases/tag/v2.8.0" in text
    assert "This release has no ISO and no OS image" in text
    assert text.endswith("\n\n### What changes\n\nTopoLVM chart 17.4.0.\n")
    assert "@@" not in text
    # no ISO table and no image line (the body of a release with an image)
    assert "k4all-bootc:" not in text and ".iso" not in text
    assert "releases/download/v2.8.1/k4all-bridge.sh" in text


def test_a_cluster_patch_without_notes_warns(tmp_path):
    text, problem = rp.release_body(ku, "v2.8.1", "v2.8.0", "gpillon/k4all", str(tmp_path))
    assert "v2.8.1 has no release notes" in problem and text.startswith("## K4All v2.8.1")
    result = run("body", "v2.8.1", "--image-release", "v2.8.0", "--repository",
                 "gpillon/k4all", "--notes-dir", str(tmp_path))
    assert result.returncode == 0 and "warning: v2.8.1 has no release notes" in result.stderr
    assert result.stdout == text


@pytest.mark.parametrize("version", ["v2.8.1-rc.1", "v2.9.3-beta.2"])
def test_the_body_of_a_rehearsal_says_how_to_ask_for_it_by_name(tmp_path, version):
    # No cluster takes a prerelease cluster patch by itself: the body of the
    # cluster patch ("by itself in the Saturday 02:30 window", plain `run`)
    # would send a tester to commands that sync nothing.
    text, problem = rp.release_body(ku, version, "v2.8.0", "gpillon/k4all", str(tmp_path))
    assert "%s has no release notes" % version in problem
    assert text.startswith("## K4All %s\n" % version)
    assert "No cluster takes a prerelease by itself" in text
    assert ("https://github.com/gpillon/k4all/releases/download/%s/upgrade-graph.json"
            % version) in text
    assert "graphUrl" in text and "spec.graphUrl" in text
    assert "sudo k4all-upgrade plan --to %s\n" % version in text
    assert "sudo k4all-upgrade run --to %s\n" % version in text
    # every command names the release, and nothing says it comes by itself
    for line in text.splitlines():
        if line.strip().startswith("sudo k4all-upgrade "):
            assert line.rstrip().endswith("--to " + version), line
    assert "Saturday" not in text and "the Upgrades page" not in text
    assert "This release has no ISO and no OS image" in text
    assert "@@" not in text and "k4all-bootc:" not in text and ".iso" not in text
    # the notes follow it, as for any cluster patch
    (tmp_path / (version + ".md")).write_text("### What changes\n\nmetrics-server v0.9.2.")
    with_notes, problem = rp.release_body(ku, version, "v2.8.0", "gpillon/k4all", str(tmp_path))
    assert problem is None and with_notes == text + "\n### What changes\n\nmetrics-server v0.9.2.\n"


def test_the_body_of_a_cluster_patch_names_no_release(tmp_path):
    # The release itself: a cluster takes it by itself, and the commands are
    # the plain ones.
    text, _ = rp.release_body(ku, "v2.8.1", "v2.8.0", "gpillon/k4all", str(tmp_path))
    assert "by itself in the Saturday 02:30 window" in text
    assert "sudo k4all-upgrade run\n" in text and "--to" not in text
    assert "prerelease" not in text and "upgrade-graph.json" not in text


def test_the_body_command_takes_the_rehearsal_template(tmp_path):
    result = run("body", "v2.8.1-rc.1", "--image-release", "v2.8.0", "--repository",
                 "gpillon/k4all", "--notes-dir", str(tmp_path))
    assert result.returncode == 0, result.stderr
    assert "sudo k4all-upgrade run --to v2.8.1-rc.1\n" in result.stdout


@pytest.mark.parametrize("version, repository", [
    ("../v2.8.1", "gpillon/k4all"), ("main", "gpillon/k4all"), ("v2.8.1", "k4all"),
    ("v2.8.1", "a/b/c")])
def test_a_body_is_made_only_for_a_version_and_a_repository(tmp_path, version, repository):
    with pytest.raises(ValueError):
        rp.release_body(ku, version, "v2.8.0", repository, str(tmp_path))


# --- draft, stale-assets: what a stalled upload leaves ---------------------------
# The draft of v2.7.8 on 2026-12-23 (run 51459140537): 18 assets asked for,
# 11 uploaded, seven 2 GB parts left in state "starter".
API_RELEASES = [
    {"id": 495394146, "tag_name": "v2.7.8", "draft": True},
    {"id": 495195115, "tag_name": "v2.7.7", "draft": False},
    {"id": 154785608, "tag_name": "release", "draft": True},
]
API_ASSETS = [
    {"id": 931187027, "name": "k4all-attended-v2.7.8-aarch64.iso.zst.part-aa", "state": "starter"},
    {"id": 931187016, "name": "k4all-attended-v2.7.8-aarch64.iso.zst.part-ab", "state": "uploaded"},
    {"id": 931187014, "name": "k4all-bootstrap-v2.7.8-aarch64.iso.zst.part-aa", "state": "starter"},
    {"id": 931187015, "name": "upgrade-graph.json", "state": "uploaded"},
    {"id": 931187034, "name": "k4all-bridge.sh", "state": "uploaded"},
]


def test_only_a_draft_of_the_version_is_cleared():
    assert rp.draft_ids(API_RELEASES, "v2.7.8") == [495394146]
    assert rp.draft_ids(API_RELEASES, "v2.7.7") == []       # published: never touched
    assert rp.draft_ids(API_RELEASES, "v2.8.0") == []
    assert rp.draft_ids([], "v2.7.8") == []


def test_the_assets_that_did_not_finish_are_the_stale_ones():
    assert [asset["id"] for asset in rp.stale_assets(API_ASSETS)] == [931187027, 931187014]
    assert rp.stale_assets([a for a in API_ASSETS if a["state"] == "uploaded"]) == []
    result = run("stale-assets", stdin=json.dumps(API_ASSETS))
    assert result.stdout == (
        "931187027\tk4all-attended-v2.7.8-aarch64.iso.zst.part-aa\tstarter\n"
        "931187014\tk4all-bootstrap-v2.7.8-aarch64.iso.zst.part-aa\tstarter\n")
    assert run("stale-assets", stdin='{"message": "Not Found"}').returncode == 1


def test_a_finished_asset_goes_only_when_it_is_another_file(tmp_path):
    # what is there with the right sha256 is not uploaded again: 21 GB, and a
    # sha256 that GitHub has to make once more
    right, wrong = "sha256:" + "a" * 64, "sha256:" + "b" * 64
    assets = [{"id": number, "name": name, "state": state, "digest": digest}
              for number, (name, state, digest) in enumerate([
                  ("same", "uploaded", right), ("other", "uploaded", wrong),
                  ("late", "uploaded", None), ("half", "starter", None),
                  ("not-of-this-build", "uploaded", wrong)])]
    files = {"same": right, "other": right, "late": right, "half": right}
    assert [asset["name"] for asset in rp.stale_assets(assets, files)] == ["other", "half"]
    assert [asset["name"] for asset in rp.stale_assets(assets)] == ["half"]
    listed = write(tmp_path, "files", "".join(
        "%s  %s\n" % (digest[len("sha256:"):], name) for name, digest in files.items()))
    result = run("stale-assets", "--files", listed, stdin=json.dumps(assets))
    assert result.stdout == "1\tother\tanother sha256\n3\thalf\tstarter\n"


def test_the_drafts_of_a_version_are_printed():
    assert run("draft", "v2.7.8", stdin=json.dumps(API_RELEASES)).stdout == "495394146\n"


FAKE_GH = """#!/bin/bash
# gh, for clear-stale-assets.sh: answers from files, records every call.
echo "$*" >> "$GH_LOG"
[ "$1" = api ] || exit 2
shift
method=GET
path=""
jq_filter=""
while [ $# -gt 0 ]; do
    case "$1" in
        --paginate) ;;
        -X) method=$2; shift ;;
        --jq) jq_filter=$2; shift ;;
        *) path=$1 ;;
    esac
    shift
done
[ "$method" = DELETE ] && exit 0
case "$path" in
    repos/o/r/releases\\?*) file="$GH_DIR/releases.json" ;;
    repos/o/r/releases/*/assets\\?*) id=${path#repos/o/r/releases/}; file="$GH_DIR/assets-${id%%/*}.json" ;;
    *) echo "unexpected: $path" >&2; exit 1 ;;
esac
jq "$jq_filter" "$file"
"""


@pytest.fixture
def fake_gh(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(FAKE_GH)
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    (tmp_path / "releases.json").write_text(json.dumps(API_RELEASES))
    (tmp_path / "assets-495394146.json").write_text(json.dumps(API_ASSETS))
    (tmp_path / "assets-154785608.json").write_text(json.dumps(API_ASSETS))
    log = tmp_path / "gh.log"
    log.write_text("")
    env = dict(os.environ, PATH="%s%s%s" % (bin_dir, os.pathsep, os.environ["PATH"]),
               GH_DIR=str(tmp_path), GH_LOG=str(log), GITHUB_REPOSITORY="o/r")

    def clear(version, *files):
        result = subprocess.run(["bash", CLEAR_STALE, version, *files], capture_output=True,
                                text=True, check=False, env=env)
        return result, [line for line in log.read_text().splitlines() if "DELETE" in line]
    return clear


@needs_jq
def test_a_rerun_deletes_the_unfinished_assets_of_the_draft(fake_gh):
    result, deleted = fake_gh("v2.7.8")
    assert result.returncode == 0, result.stderr
    assert deleted == ["api -X DELETE repos/o/r/releases/assets/931187027",
                       "api -X DELETE repos/o/r/releases/assets/931187014"]
    assert "deleting k4all-attended-v2.7.8-aarch64.iso.zst.part-aa (starter" in result.stdout


@needs_jq
def test_a_published_release_and_a_release_without_draft_are_left_alone(fake_gh):
    for version in ("v2.7.7", "v2.8.0"):
        result, deleted = fake_gh(version)
        assert result.returncode == 0, result.stderr
        assert deleted == []
        assert "%s has no draft release: nothing to clear" % version in result.stdout


@needs_jq
def test_a_draft_with_every_asset_uploaded_loses_none(fake_gh, tmp_path):
    (tmp_path / "assets-495394146.json").write_text(json.dumps(
        [asset for asset in API_ASSETS if asset["state"] == "uploaded"]))
    result, deleted = fake_gh("v2.7.8")
    assert result.returncode == 0 and deleted == []
    assert "has no unfinished asset" in result.stdout


@needs_jq
def test_a_rerun_uploads_only_what_the_draft_does_not_have(fake_gh, tmp_path):
    built = tmp_path / "isos"
    built.mkdir()
    for name in ("k4all-attended-v2.7.8-aarch64.iso.zst.part-ab", "upgrade-graph.json"):
        (built / name).write_text(name)
    (tmp_path / "assets-495394146.json").write_text(json.dumps([
        dict(asset, digest="sha256:" + hashlib.sha256(
            ("" if asset["name"] == "upgrade-graph.json" else asset["name"]).encode()).hexdigest())
        for asset in API_ASSETS]))
    result, deleted = fake_gh("v2.7.8", str(built))
    assert result.returncode == 0, result.stderr
    # the two that did not finish, and the graph of the build before
    assert [line.rsplit("/", 1)[1] for line in deleted] == ["931187027", "931187014", "931187015"]
    assert "deleting upgrade-graph.json (another sha256" in result.stdout
    # a folder that is not there is no reason to delete everything, or nothing
    result, deleted = fake_gh("v2.7.8", str(tmp_path / "gone"))
    assert result.returncode != 0


# --- leftovers: a rehearsal is removed before the real tag -----------------------
def gh_runs(*runs):
    """What `gh run list --json databaseId,headBranch,event` prints."""
    return [{"databaseId": number, "headBranch": branch, "event": event}
            for number, branch, event in runs]


def test_a_removed_rehearsal_leaves_nothing(tmp_path):
    refs = ("1111\trefs/tags/v2.7.8\n2222\trefs/tags/v2.8.0\n3333\trefs/heads/main\n"
            "4444\trefs/heads/test/v2.8.0\n5555\tHEAD\n")
    assert rp.read_refs(refs) == ({"v2.7.8", "v2.8.0"}, {"main", "test/v2.8.0"})
    runs = gh_runs((7, "main", "push"), (8, "test/v2.8.0", "workflow_dispatch"),
                   (9, "v2.8.0", "push"))
    assert rp.leftovers("v2.8.1-rc", {"v2.7.8", "v2.8.0"}, PUBLISHED, runs=runs,
                        branch="test/v2.8.1", branches={"main", "test/v2.8.0"}) == []
    github = write(tmp_path, "github.json", PUBLISHED)
    result = run("leftovers", "v2.8.1-rc", "--github-releases", github, stdin=refs)
    assert result.returncode == 0, result.stderr
    assert "nothing is left of v2.8.1-rc*: no tag, no GitHub release" in result.stdout
    result = run("leftovers", "v2.8.1-rc", "--github-releases", github, "--branch",
                 "test/v2.8.1", "--runs", write(tmp_path, "runs.json", runs), stdin=refs)
    assert result.returncode == 0, result.stderr
    assert ("no tag, no GitHub release, no branch test/v2.8.1, no run of build.yaml"
            in result.stdout)


def test_what_a_rehearsal_left_is_named(tmp_path):
    tags = "1111\trefs/tags/v2.8.0\n2222\trefs/tags/v2.8.1-rc.1\n3333\trefs/tags/v2.8.1-rc.1^{}\n"
    github = PUBLISHED + gh_releases(prereleases=["v2.8.1-rc.2"])
    found = rp.leftovers("v2.8.1-rc", rp.read_tags(tags), github,
                         ["v2.8.0", "v2.8.1-rc.1-amd64"])
    assert found == ["the tag v2.8.1-rc.1",
                     "the GitHub release v2.8.1-rc.2 (a prerelease)",
                     "the image tag v2.8.1-rc.1-amd64"]
    result = run("leftovers", "v2.8.1-rc", "--github-releases",
                 write(tmp_path, "github.json", github), "--image-tags",
                 write(tmp_path, "tags.json", {"Tags": ["v2.8.1-rc.1"]}), stdin=tags)
    assert result.returncode == 1
    assert result.stderr.count("the rehearsal v2.8.1-rc* left") == 3


def test_the_runs_and_the_branch_of_a_rehearsal_are_left_too(tmp_path):
    # A run keeps its artifact cluster-patch for 14 days, and its logs. A
    # run that made no release leaves its tag: `gh release delete` has
    # nothing to delete, and the tag is found here.
    refs = "1111\trefs/tags/v2.8.1-rc.2\n2222\trefs/heads/test/v2.8.1\n3333\trefs/heads/main\n"
    runs = gh_runs((31, "v2.8.1-rc.1", "push"), (32, "test/v2.8.1", "workflow_dispatch"),
                   (33, "main", "push"), (34, "v2.8.1", "push"))
    tags, branches = rp.read_refs(refs)
    found = rp.leftovers("v2.8.1-rc", tags, PUBLISHED, runs=runs, branch="test/v2.8.1",
                         branches=branches)
    assert found == [
        "the tag v2.8.1-rc.2",
        "the branch test/v2.8.1",
        "the run 31 of build.yaml on v2.8.1-rc.1 (gh run delete 31)",
        "the run 32 of build.yaml on test/v2.8.1 (gh run delete 32)"]
    # without the branch only the runs of the tags are the rehearsal's
    assert rp.leftovers("v2.8.1-rc", set(), PUBLISHED, runs=runs, branches=branches) == [
        "the run 31 of build.yaml on v2.8.1-rc.1 (gh run delete 31)"]
    result = run("leftovers", "v2.8.1-rc", "--github-releases",
                 write(tmp_path, "github.json", PUBLISHED), "--branch", "test/v2.8.1",
                 "--runs", write(tmp_path, "runs.json", runs), stdin=refs)
    assert result.returncode == 1
    assert result.stderr.count("the rehearsal v2.8.1-rc* left") == 4


# --- build.yaml: the two paths --------------------------------------------------
# The jobs of a build with an image, as they were before cluster patches.
IMAGE_JOBS = ("test", "version", "release-pins", "build-image", "push-manifest",
              "build-iso", "vm-test", "vm-summary", "release")
PATCH_JOBS = ("cluster-patch", "vm-sync", "release-cluster-patch")
# Of both: the tests of the published files (test_published_checks.py).
CHECK_JOBS = ("published", "published-kind-e2e", "published-vm-sync", "published-vm-test",
              "check-results")
NOT_A_PATCH = "needs.version.outputs.path != 'cluster-patch'"
A_PATCH = "needs.version.outputs.path == 'cluster-patch'"


def test_the_workflow_has_the_jobs_of_the_two_paths_and_no_other():
    assert tuple(workflow()["jobs"]) == IMAGE_JOBS + PATCH_JOBS + CHECK_JOBS


def test_the_version_job_decides_the_path_from_the_graph():
    job = workflow()["jobs"]["version"]
    decide = step(job, "Which path this build takes")
    assert decide["id"] == "path"
    assert 'release-path.py decide "$VERSION" | tee -a "$GITHUB_OUTPUT"' in decide["run"]
    assert "pipefail" in decide["run"]      # a failed decision stops the build
    assert job["outputs"]["path"] == "${{ steps.path.outputs.path }}"
    assert job["outputs"]["image_release"] == "${{ steps.path.outputs.image_release }}"
    # the job itself runs for every build
    assert "if" not in job and "if" not in decide


def test_one_job_of_the_image_path_knows_the_cluster_patch_path():
    # build-image is skipped for a cluster patch, and for a tag whose release is
    # published: push-manifest, build-iso, vm-test and release need it, and none
    # has a status function, so they are skipped with it.
    jobs = workflow()["jobs"]
    assert jobs["build-image"]["if"] == NOT_A_PATCH + " && needs.version.outputs.released != 'true'"
    for name in IMAGE_JOBS:
        if name != "build-image":
            assert "outputs.path" not in str(jobs[name].get("if", "")), name
    for name in ("test", "version", "release-pins"):
        assert "if" not in jobs[name], name

    def reaches_build_image(name, seen=()):
        return name == "build-image" or any(
            reaches_build_image(need, seen + (name,))
            for need in needs(jobs[name]) if need not in seen)
    for name in ("push-manifest", "build-iso", "vm-test", "release"):
        assert reaches_build_image(name), name
        assert not any(word in str(jobs[name].get("if", ""))
                       for word in ("always(", "cancelled(", "failure(", "success(")), name


def test_the_jobs_of_a_cluster_patch_run_for_nothing_else():
    jobs = workflow()["jobs"]
    assert jobs["cluster-patch"]["if"] == A_PATCH
    assert jobs["vm-sync"]["if"] == A_PATCH
    assert jobs["release-cluster-patch"]["if"] == (
        A_PATCH + " && needs.version.outputs.is_tag == 'true'")
    assert needs(jobs["cluster-patch"]) == ["version"]
    assert needs(jobs["vm-sync"]) == ["version", "cluster-patch"]
    # the tests, the pins, the cut checks and the VM test, all green
    assert needs(jobs["release-cluster-patch"]) == [
        "version", "test", "release-pins", "cluster-patch", "vm-sync"]
    # none of them needs a job that a cluster patch skips
    for name in PATCH_JOBS:
        assert not set(needs(jobs[name])) & {"build-image", "push-manifest", "build-iso",
                                             "vm-test", "release"}, name


def test_a_cluster_patch_builds_no_image_and_no_iso():
    jobs = workflow()["jobs"]
    for name in ("cluster-patch", "release-cluster-patch"):
        for part in jobs[name]["steps"]:
            text = "%s %s" % (part.get("uses", ""), part.get("run", ""))
            for word in ("build-push-action", "docker manifest", "podman", "BIB_IMAGE",
                         "build-iso", "isos/"):
                assert word not in text, (name, part.get("name"), word)
        assert "packages" not in jobs[name]["permissions"], name


def test_the_cut_checks_come_before_anything_is_built():
    steps = [s.get("name") for s in workflow()["jobs"]["cluster-patch"]["steps"]]
    order = ["Where the cluster patch is cut from",
             "The checks of a cluster patch at cut time",
             "Is the cluster patch already published?",
             "R-11: no node or minor change of the release manifest waits on main",
             "Stamp the release manifest",
             "The release manifest of the image release",
             "Build upgrade graph and bridge script",
             "Check the upgrade graph against the registry and the manifests",
             "Where the VM test takes the ISO of the image release from",
             "Upload the assets of the cluster patch"]
    assert [name for name in steps if name in order] == order
    job = workflow()["jobs"]["cluster-patch"]
    assert step(job, "Check out the repository")["with"]["fetch-depth"] == 0
    cut = step(job, order[0])
    assert "git merge-base --is-ancestor HEAD refs/remotes/origin/main" in cut["run"]
    assert "git branch -r --contains HEAD" in cut["run"] and "cut-from" in cut["run"]
    checks = step(job, order[1])
    assert "release-path.py cut-checks" in checks["run"]
    assert "tagName,isDraft,isPrerelease" in checks["run"]


R11 = "R-11: no node or minor change of the release manifest waits on main"


def test_r11_runs_for_a_cut_and_not_for_a_rehearsal_or_a_published_release():
    job = workflow()["jobs"]["cluster-patch"]
    r11 = step(job, R11)
    assert r11["if"] == ("steps.cut.outputs.rehearsal != 'true' && "
                         "steps.published.outputs.published != 'true'")
    published = step(job, "Is the cluster patch already published?")
    assert published["id"] == "published"
    assert 'release-checks.py published "$VERSION"' in published["run"]
    # the planner's command, as its session gave it
    assert 'bash bootc/upgrade/watch-facts/classify.sh "$FACTS" || true' in r11["run"]
    assert ("python3 bootc/upgrade/release-planner.py classify --track cluster \\\n"
            '  --today "$(date -u +%F)" --facts "$FACTS" || rc=$?') in r11["run"]
    # what the command reads: the history and the tags, a token, PyYAML
    assert step(job, "Check out the repository")["with"]["fetch-depth"] == 0
    assert "GH_TOKEN" in r11["env"] and job["permissions"]["contents"] == "read"
    assert "pip install --user pyyaml" in step(job, "Where the cluster patch is cut from")["run"]


def r11_run(tmp_path, classify_exit, facts_exit=0):
    """Run the script of the R-11 step in a checkout whose planner command
    ends with ``classify_exit``."""
    upgrade = tmp_path / "bootc" / "upgrade"
    (upgrade / "watch-facts").mkdir(parents=True)
    (upgrade / "watch-facts" / "classify.sh").write_text(
        'echo "facts in $1"; touch "$1/fact"; exit %d\n' % facts_exit)
    (upgrade / "release-planner.py").write_text(
        "import os, sys\n"
        "assert sys.argv[1:4] == ['classify', '--track', 'cluster'], sys.argv\n"
        "assert sys.argv[4] == '--today' and len(sys.argv[5]) == 10, sys.argv\n"
        "assert sys.argv[6] == '--facts' and os.path.isdir(sys.argv[7]), sys.argv\n"
        "assert len(sys.argv) == 8, sys.argv\n"
        "sys.exit(%d)\n" % classify_exit)
    env = dict(os.environ, RUNNER_TEMP=str(tmp_path))
    script = step(workflow()["jobs"]["cluster-patch"], R11)["run"]
    return subprocess.run(["bash", "-c", script], cwd=str(tmp_path), env=env,
                          capture_output=True, text=True, check=False)


def test_r11_passes_only_when_the_planner_says_a_cluster_patch_may_be_cut(tmp_path):
    result = r11_run(tmp_path, classify_exit=0)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "::error::" not in result.stdout


@pytest.mark.parametrize("classify_exit, message, never", [
    # it waits: the one answer that names the next release
    (3, "::error::R-11: no cluster patch is cut now. A change of the release manifest",
     "Repair"),
    # red, or a fact is missing: something to repair, not a release to cut
    (1, "::error::R-11 could not be answered: release-planner.py classify --track cluster "
        "is red or a fact is missing", "node patch"),
    (2, "::error::R-11 could not be asked: release-planner.py classify refused its arguments",
     "node patch"),
    (70, "::error::R-11 could not be answered: release-planner.py classify --track cluster "
         "ended with 70", "node patch"),
])
def test_r11_stops_the_cut_on_every_other_answer_and_says_which(
        tmp_path, classify_exit, message, never):
    result = r11_run(tmp_path, classify_exit=classify_exit)
    assert result.returncode == 1
    assert message in result.stdout
    assert never not in result.stdout
    assert result.stdout.count("::error::") == 1


def test_only_the_answer_that_waits_names_the_next_release(tmp_path):
    waits = r11_run(tmp_path, classify_exit=3).stdout
    assert "the next release must be a node patch or the minor" in waits


def test_r11_does_not_trust_facts_that_failed_but_asks_the_planner(tmp_path):
    # classify.sh may fail on one fact: the planner is the one that says
    # a fact is missing (exit 1). The step never passes on its own.
    assert r11_run(tmp_path, classify_exit=1, facts_exit=1).returncode == 1
    assert r11_run(tmp_path / "ok", classify_exit=0, facts_exit=1).returncode == 0


def test_r11_goes_by_the_exit_code_and_the_command_is_in_the_repository():
    # The --verdict file of classify carries only "red": on exit 3 it reads
    # as green. The step never asks for it.
    script = step(workflow()["jobs"]["cluster-patch"], R11)["run"]
    assert "--verdict" not in script and "|| rc=$?" in script
    assert 'case "$rc" in' in script
    assert os.path.isfile(os.path.join(UPGRADE, "watch-facts", "classify.sh"))
    planner = subprocess.run(
        [sys.executable, os.path.join(UPGRADE, "release-planner.py"), "classify", "--help"],
        capture_output=True, text=True, check=False)
    assert planner.returncode == 0
    for word in ("--track", "--today", "--facts", "waitsFor"):
        assert word in planner.stdout, word


def test_the_manifest_is_stamped_without_yq_and_pinned_in_the_graph():
    job = workflow()["jobs"]["cluster-patch"]
    stamp = step(job, "Stamp the release manifest")
    assert 'release-path.py stamp "$VERSION" -o out/k4all-release.yaml' in stamp["run"]
    assert all("yq" not in (s.get("run") or "") for s in job["steps"])
    build = step(job, "Build upgrade graph and bridge script")
    assert "release-graph.sh out/upgrade-graph.json" in build["run"]
    for argument in ("--resolve-digests --require-digests",
                     '--manifest "${VERSION}=out/k4all-release.yaml"',
                     '--manifest "${IMAGE_RELEASE}=${RUNNER_TEMP}/image-release.yaml"'):
        assert argument in build["run"], argument
    check = step(job, "Check the upgrade graph against the registry and the manifests")
    assert "release-checks.py graph out/upgrade-graph.json" in check["run"]
    assert '--manifest "${VERSION}=out/k4all-release.yaml"' in check["run"]


def test_the_three_assets_that_the_vm_synced_are_the_ones_released():
    jobs = workflow()["jobs"]
    upload = step(jobs["cluster-patch"], "Upload the assets of the cluster patch")
    assert upload["with"]["name"] == "cluster-patch"
    # the fourth file is not an asset: the graph before, for the check below
    assert upload["with"]["path"].split() == [
        "out/k4all-release.yaml", "out/upgrade-graph.json", "out/k4all-bridge.sh",
        "out/graph-before.json"]
    release = jobs["release-cluster-patch"]
    download = step(release, "Download the assets the VM test synced")
    assert download["with"] == {"name": "cluster-patch", "path": "assets"}
    create = step(release, "Create the release as a draft")
    assert create["with"]["files"].split() == [
        "assets/k4all-release.yaml", "assets/upgrade-graph.json", "assets/k4all-bridge.sh"]
    assert create["with"]["fail_on_unmatched_files"] is True
    # nothing is built again in the job that publishes
    for part in release["steps"]:
        for word in ("build-graph.py", "release-graph.sh", "release-path.py stamp"):
            assert word not in (part.get("run") or ""), part.get("name")


def test_a_late_rerun_does_not_publish_a_graph_built_on_another_latest():
    # "Re-run failed jobs" runs only the release job, with the artifact of
    # the first attempt (14 days). The graph in it follows the Latest
    # release of that day.
    jobs = workflow()["jobs"]
    build = step(jobs["cluster-patch"], "Build upgrade graph and bridge script")
    assert build["env"]["GRAPH_BEFORE"] == "out/graph-before.json"
    release = jobs["release-cluster-patch"]
    names = [part.get("name") for part in release["steps"]]
    check = step(release, "The graph is still the one to publish")
    assert check["if"] == UNPUBLISHED
    assert (names.index("Download the assets the VM test synced")
            < names.index("The graph is still the one to publish")
            < names.index("Clear what a stalled upload left in the draft")
            < names.index("Create the release as a draft"))
    script = check["run"]
    assert script.startswith("set -euo pipefail\n")
    assert 'bootc/upgrade/graph-before.sh "$RUNNER_TEMP/graph-before-now.json"' in script
    assert ("release-path.py unchanged \\\n  assets/graph-before.json "
            '"$RUNNER_TEMP/graph-before-now.json"') in script
    # and the digests and the sha256 are read again, as in the job that built it
    built = step(jobs["cluster-patch"],
                 "Check the upgrade graph against the registry and the manifests")
    assert built["run"].strip().replace("out/", "assets/") in script
    assert "VERSION" in release["env"]


def test_the_graph_before_that_changed_stops_the_release(tmp_path):
    then = {"schema": 1, "releases": [{"version": "v2.8.0"}], "clusterPatches": []}
    assert rp.unchanged_problem(then, json.loads(json.dumps(then))) is None
    now = dict(then, clusterPatches=[{"version": "v2.8.1", "imageRelease": "v2.8.0"}])
    problem = rp.unchanged_problem(then, now)
    assert "it lists v2.8.1 now" in problem
    assert "Run all the jobs of this run again, not only the failed ones" in problem
    # a blocked entry, a new digest: the same versions, another graph
    now = dict(then, releases=[{"version": "v2.8.0", "blocked": True}])
    assert "the same versions, with other fields" in rp.unchanged_problem(then, now)
    assert rp.unchanged_problem(then, []) is not None
    result = run("unchanged", write(tmp_path, "then.json", then),
                 write(tmp_path, "now.json", then))
    assert result.returncode == 0, result.stderr
    result = run("unchanged", write(tmp_path, "then.json", then),
                 write(tmp_path, "now2.json", now))
    assert result.returncode == 1 and "the graph before changed" in result.stderr
    result = run("unchanged", write(tmp_path, "then.json", then),
                 str(tmp_path / "missing.json"))
    assert result.returncode == 1


def graph_before(tmp_path, previous, version=None, name="before.json"):
    out = tmp_path / name
    env = {key: value for key, value in os.environ.items()
           if key not in ("GITHUB_ACTIONS", "VERSION")}
    env["PREVIOUS_GRAPH"] = write(tmp_path, "latest-%s" % name, previous)
    if version:
        env["VERSION"] = version
    result = subprocess.run(["bash", GRAPH_BEFORE, str(out)], env=env,
                            capture_output=True, text=True, check=False)
    return result, out


def test_the_graph_before_is_the_same_file_in_both_jobs(tmp_path):
    # graph-before.sh is what release-graph.sh builds on, and what the
    # release job reads again: the same Latest graph gives the same bytes.
    previous = graph(patch("v2.8.1"), patch("v2.9.1", "v2.9.0"))
    first, one = graph_before(tmp_path, previous, "v2.8.2", "one.json")
    second, two = graph_before(tmp_path, previous, "v2.8.2", "two.json")
    assert first.returncode == 0 and second.returncode == 0, first.stderr + second.stderr
    assert one.read_bytes() == two.read_bytes()
    assert [entry["version"] for entry in json.loads(one.read_text())["clusterPatches"]] \
        == ["v2.8.1"]
    assert first.stdout == ""                   # what it says goes to stderr
    assert rp.unchanged_problem(json.loads(one.read_text()), json.loads(two.read_text())) is None
    # a cluster patch published in between is seen
    later = graph(patch("v2.8.1"), patch("v2.8.2"))
    third, three = graph_before(tmp_path, later, "v2.8.2", "three.json")
    assert third.returncode == 0, third.stderr
    assert "it lists v2.8.2 now" in rp.unchanged_problem(
        json.loads(one.read_text()), json.loads(three.read_text()))
    # without VERSION: the Latest graph as it is
    fourth, four = graph_before(tmp_path, previous, None, "four.json")
    assert fourth.returncode == 0 and json.loads(four.read_text()) == previous
    with open(RELEASE_GRAPH, encoding="utf-8") as fh:
        assert '"$HERE/graph-before.sh" "$PREVIOUS"' in fh.read()


def test_the_vm_sync_test_gets_the_cluster_patch_and_its_image_release():
    job = workflow()["jobs"]["vm-sync"]
    assert job["uses"] == "./.github/workflows/vm-test.yaml"
    assert job["with"] == {
        "candidate_version": "${{ needs.version.outputs.version }}",
        "sync_from": "${{ needs.version.outputs.image_release }}",
        "sync_assets": "artifact",
        "iso_source": "${{ needs.cluster-patch.outputs.iso_source }}",
        "iso_release": "${{ needs.cluster-patch.outputs.iso_release }}",
        "iso_run_id": "${{ needs.cluster-patch.outputs.iso_run_id }}"}
    outputs = workflow()["jobs"]["cluster-patch"]["outputs"]
    for name in ("iso_source", "iso_release", "iso_run_id"):
        assert outputs[name] == "${{ steps.iso.outputs.%s }}" % name


# --- a final cluster patch is published, and a person makes it Latest ------------
UNPUBLISHED = "steps.published.outputs.published == 'false'"
FINAL = "needs.version.outputs.prerelease == 'false'"
PUBLISH = "Publish the release, not as Latest"
BY_HAND = "How to make it Latest by hand"
SAME_FILES = {"release-cluster-patch": "The draft has the files the VM test synced",
              "release": "The draft has the files of this build"}
both_jobs = pytest.mark.parametrize("name", sorted(SAME_FILES))


@both_jobs
def test_a_release_job_ends_with_a_release_that_is_not_latest(name):
    job = workflow()["jobs"][name]
    assert [part["name"] for part in job["steps"][-4:]] == [
        "Create the release as a draft", SAME_FILES[name], PUBLISH, BY_HAND]
    assert job["env"]["VERSION"] == "${{ needs.version.outputs.version }}"
    create = step(job, "Create the release as a draft")["with"]
    assert create["draft"] is True and create["prerelease"] is True
    assert create["make_latest"] is False
    assert create["fail_on_unmatched_files"] is True
    # the step before took away what is not right: the rest stays as it is
    assert create["overwrite_files"] is False
    publish = step(job, PUBLISH)
    assert publish["if"] == UNPUBLISHED
    # gh checks the tag only when --tag is given with --verify-tag
    command = " ".join(line.strip().rstrip("\\").strip() for line in publish["run"].splitlines()
                       if not line.strip().startswith("#"))
    assert command == (
        'gh release edit "$VERSION" --repo "$GITHUB_REPOSITORY" --tag "$VERSION" '
        "--verify-tag --draft=false --prerelease=true --latest=false")
    # and no step makes the release Latest, or takes the prerelease mark off
    for part in job["steps"]:
        text = (part.get("run") or "").replace("--latest=false", "")
        assert "--latest" not in text, part.get("name")
        assert "--prerelease=false" not in text, part.get("name")
        assert (part.get("with") or {}).get("make_latest") in (None, False), part.get("name")
    # gh writes in one step. `gh api` can write too: only this one read is there
    calls = [(part["name"], call) for part in job["steps"]
             for call in re.findall(r"\bgh (api .*|[a-z]+ [a-z]+)", part.get("run") or "")]
    assert calls == [
        ("Is the release already published?", "release list"),
        (PUBLISH, "release edit"), (BY_HAND, "release view"),
        (BY_HAND, 'api "repos/${GITHUB_REPOSITORY}/releases/latest" --jq .tag_name)'),
        (BY_HAND, "release view")]


def test_a_release_with_an_image_uploads_every_file_of_its_build():
    # the ISOs, and what the job itself makes: the bridge script and the graph
    job = workflow()["jobs"]["release"]
    assert step(job, "Create the release as a draft")["with"]["files"].split() == [
        "isos/k4all-*", "isos/upgrade-graph.json"]
    build = step(job, "Build upgrade graph and bridge script")["run"]
    assert set(re.findall(r"\bisos/[\w.-]+", build)) == {
        "isos/upgrade-graph.json", "isos/k4all-bridge.sh"}


def test_the_two_release_jobs_publish_with_the_same_steps():
    # one that differs would be a difference between the classes by accident
    release, patch = (workflow()["jobs"][name] for name in ("release", "release-cluster-patch"))
    for name in (PUBLISH, BY_HAND):
        assert step(release, name) == step(patch, name)
    # these two differ in the files only
    for name, files in (("Clear what a stalled upload left in the draft", ("isos", "assets")),
                        (None, ("isos/*", "assets/k4all-bridge.sh assets/k4all-release.yaml "
                                          "assets/upgrade-graph.json"))):
        ours, theirs = (step(job, name or SAME_FILES[of])
                        for job, of in ((release, "release"), (patch, "release-cluster-patch")))
        assert ours["run"].endswith(" %s" % files[0]) and theirs["run"].endswith(" %s" % files[1])
        assert ours["run"][:-len(files[0])] == theirs["run"][:-len(files[1])]
        assert {key: ours.get(key) for key in ("if", "env", "timeout-minutes")} \
            == {key: theirs.get(key) for key in ("if", "env", "timeout-minutes")}


@both_jobs
def test_what_only_says_how_to_go_on_does_not_stop_the_tests(name):
    # the release is published by then: red here, nothing would test its files
    job = workflow()["jobs"][name]
    assert [part["name"] for part in job["steps"] if "continue-on-error" in part] == [BY_HAND]
    assert step(job, BY_HAND)["continue-on-error"] is True


# gh as the job calls it: it answers from GH_DRAFT, GH_PRERELEASE, GH_ASSETS
# and GH_LATEST, and records every call.
RELEASE_GH = """#!/bin/bash
echo "$*" >> "$GH_LOG"
case "$1 $2" in
    "release list") echo "[{\\"tagName\\": \\"$VERSION\\", \\"isDraft\\": $GH_DRAFT}]" ;;
    "release view") case "$*" in *isPrerelease*) echo "$GH_PRERELEASE" ;;
        *) asked="$(grep -c "^release view" "$GH_LOG")"
           if [ "$asked" -le "${GH_DOWN:-0}" ]; then echo "HTTP 502" >&2; exit 1
           elif [ "$asked" -le "${GH_LATE:-0}" ]; then
               echo "$GH_ASSETS" | sed "1s/^[^ ]*/${GH_NONE-null}/"
           else echo "$GH_ASSETS"; fi ;; esac ;;
    "release edit") ;;
    "api repos/o/r/releases/latest") echo "$GH_LATEST" ;;
    *) exit 2 ;;
esac
"""


FILES = ("k4all-bridge.sh", "k4all-release.yaml", "upgrade-graph.json")


# What the release job of a release with an image uploads: more parts in reality.
ISO_FILES = ("k4all-attended-v2.8.0-x86_64.iso.zst.part-aa", "k4all-bridge.sh",
             "upgrade-graph.json")
OF_JOB = {"release-cluster-patch": ("v2.8.1", "assets", FILES),
          "release": ("v2.8.0", "isos", ISO_FILES)}


def digest_lines(files=FILES, **other):
    """What `gh release view` prints of the assets: the name of each file is
    also what is in it, but for ``other`` (a None: it is not there)."""
    content = dict(zip(files, files), **other)
    return "\n".join("sha256:%s  %s" % (hashlib.sha256(text.encode()).hexdigest(), name)
                     for name, text in sorted(content.items()) if text is not None)


def release_run(tmp_path, *names, draft="false", prerelease="true", assets=None,
                latest="v2.8.1", code=0, job="release-cluster-patch", **env):
    """Run the scripts of the steps ``names`` of ``job`` for its version in
    OF_JOB; the last one ends with ``code``. Returns (stdout, the calls of
    gh, the summary of the run, the outputs)."""
    version, folder, uploaded = OF_JOB[job]
    checkout = tmp_path / "checkout"            # the repository, and the files
    (checkout / folder).mkdir(parents=True)
    for name in ("bootc", "docs"):
        (checkout / name).symlink_to(os.path.join(REPO, name))
    for name in uploaded + (("graph-before.json",) if folder == "assets" else ()):
        (checkout / folder / name).write_text(name)
    gh = tmp_path / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_text(RELEASE_GH)
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    sleep = gh.parent / "sleep"                 # it only writes down how long
    sleep.write_text('#!/bin/bash\necho "$1" >> "$0.log"\n')
    sleep.chmod(sleep.stat().st_mode | stat.S_IXUSR)
    files = {name: tmp_path / name for name in ("GH_LOG", "GITHUB_STEP_SUMMARY", "GITHUB_OUTPUT")}
    for path in files.values():
        path.write_text("")
    env = dict(os.environ, PATH="%s%s%s" % (gh.parent, os.pathsep, os.environ["PATH"]),
               VERSION=version, GITHUB_REPOSITORY="o/r", GITHUB_REF_TYPE="tag",
               GITHUB_REF_NAME=version, GH_DRAFT=draft, GH_PRERELEASE=prerelease,
               GH_ASSETS=assets or digest_lines(uploaded), GH_LATEST=latest,
               IMAGE_RELEASE="v2.8.0", RUNNER_TEMP=str(tmp_path),
               **{name: str(path) for name, path in files.items()}, **env)
    out = ""
    for name in names:
        script = step(workflow()["jobs"][job], name)["run"]
        result = subprocess.run(["bash", "-e", "-c", script], cwd=checkout, env=env,
                                capture_output=True, text=True, check=False)
        assert result.returncode == (code if name == names[-1] else 0), (
            name, result.stdout + result.stderr)
        out += result.stdout
    return (out, *(files[name].read_text() for name in files))


@both_jobs
def test_a_final_release_is_published_and_the_run_says_what_comes_next(tmp_path, name):
    version, _, files = OF_JOB[name]
    out, calls, summary, outputs = release_run(
        tmp_path, "The tag of this run is the version", "Is the release already published?",
        SAME_FILES[name], PUBLISH, BY_HAND, draft="true", job=name)
    assert outputs == "published=false\n"
    assert [call for call in calls.splitlines() if "edit" in call] == [
        "release edit %s --repo o/r --tag %s --verify-tag "
        "--draft=false --prerelease=true --latest=false" % (version, version)]
    assert "::notice::%s is published, but no cluster takes it by itself" % version in out
    assert summary.startswith(rp.make_latest_steps(
        ku, version, "o/r", rp.IMAGE if name == "release" else rp.CLUSTER_PATCH))
    assert summary.endswith("The sha256 of its files:\n\n%s\n" % digest_lines(files))
    assert summary in out


@pytest.mark.parametrize("name, other", [
    ("release-cluster-patch", {"k4all-bridge.sh": None}),
    ("release-cluster-patch", {"upgrade-graph.json": "of another run"}),
    ("release-cluster-patch", {"k4all-image.iso": "too much"}),
    ("release", {ISO_FILES[0]: None}), ("release", {ISO_FILES[0]: "half of it"}),
    ("release", {"k4all-attended-v2.8.0-x86_64.iso.zst.part-ab": "of a build before"})])
def test_a_draft_with_other_files_than_the_built_ones_is_not_published(tmp_path, name, other):
    # A rerun never repairs a published release: its number would be lost.
    part = step(workflow()["jobs"][name], SAME_FILES[name])
    assert part["if"] == UNPUBLISHED and "continue-on-error" not in part
    out, calls, _, _ = release_run(tmp_path, SAME_FILES[name], code=1, job=name,
                                   assets=digest_lines(OF_JOB[name][2], **other))
    assert "::error::the draft of %s does not have the files of this build" % OF_JOB[name][0] in out
    assert "Delete every draft of" in out
    assert next(iter(other)) in out and "release edit" not in calls


LOOKS = 48      # one every 15 seconds: 12 minutes


@both_jobs
@pytest.mark.parametrize("late, code", [(0, 0), (3, 0), (LOOKS - 1, 0), (99, 1)])
def test_a_sha256_that_github_does_not_have_yet_is_asked_again(tmp_path, name, late, code):
    files = OF_JOB[name][2]
    out, calls, _, _ = release_run(tmp_path, SAME_FILES[name], job=name,
                                   GH_LATE=str(late), code=code)
    assert calls.count("release view") == min(late + 1, LOOKS)
    slept = tmp_path / "bin" / "sleep.log"
    assert (slept.read_text().split() if late else []) == ["15"] * min(late, LOOKS - 1)
    if code:    # the files are there, so nobody deletes them
        assert "::error::GitHub has no sha256 yet of %s" % files[0] in out
        assert "Nothing was published" in out and "do not delete the draft" in out
        assert "Delete every draft" not in out
    # the job and the step have the time for it
    job = workflow()["jobs"][name]
    assert LOOKS * 15 / 60 + 5 <= step(job, SAME_FILES[name])["timeout-minutes"]
    assert sum(part.get("timeout-minutes", 0) for part in job["steps"]) \
        < job.get("timeout-minutes", 360)


@both_jobs
def test_an_empty_sha256_is_one_that_is_missing(tmp_path, name):
    out, calls, _, _ = release_run(tmp_path, SAME_FILES[name], job=name, GH_LATE="2", GH_NONE="")
    assert calls.count("release view") == 3 and "::error::" not in out


@both_jobs
def test_a_file_that_is_wrong_is_said_at_once(tmp_path, name):
    # also while GitHub still makes the sha256 of another one
    files = OF_JOB[name][2]
    out, calls, _, _ = release_run(
        tmp_path, SAME_FILES[name], job=name, code=1, GH_LATE="99",
        assets=digest_lines(files, **{files[-1]: "of another run"}))
    assert calls.count("release view") == 1
    assert "does not have the files of this build" in out and "no sha256 yet" not in out


@both_jobs
def test_a_file_that_nobody_built_is_not_waited_for(tmp_path, name):
    out, calls, _, _ = release_run(tmp_path, SAME_FILES[name], job=name, code=1,
                                   assets=digest_lines(OF_JOB[name][2]) + "\nnull  a-new-file")
    assert calls.count("release view") == 1
    assert "does not have the files of this build" in out and "a-new-file" in out


@both_jobs
@pytest.mark.parametrize("down, code", [(2, 0), (99, 1)])
def test_a_github_that_does_not_answer_is_asked_again(tmp_path, name, down, code):
    out, calls, _, _ = release_run(tmp_path, SAME_FILES[name], job=name, GH_DOWN=str(down),
                                   code=code)
    assert calls.count("release view") == min(down + 1, LOOKS)
    if code:
        assert "GitHub does not list the files of the draft" in out
        assert "Nothing was published" in out and "Delete every draft" not in out


@both_jobs
@pytest.mark.parametrize("prerelease, latest", [
    ("true", "v2.7.8"),         # published, not yet made Latest
    ("false", "same"),          # it was promoted
    ("false", "v2.7.8")])       # a person only took the mark off
def test_a_rerun_for_a_published_release_changes_nothing_on_it(tmp_path, name, prerelease, latest):
    # The steps that run are the ones whose `if` is not about a new release.
    version = OF_JOB[name][0]
    latest = version if latest == "same" else latest
    steps = workflow()["jobs"][name]["steps"]
    again = [part for part in steps if part.get("if") != UNPUBLISHED]
    assert {part.get("if") for part in again} == {None, FINAL}
    # and none needs an artifact, which is gone after 14 days, or 3
    assert [part["uses"].split("@")[0] for part in again if "uses" in part] == [
        "actions/checkout"]
    out, calls, summary, outputs = release_run(
        tmp_path, *[part["name"] for part in again if "run" in part], prerelease=prerelease,
        latest=latest, job=name)
    assert outputs == "published=true\n"
    assert {" ".join(call.split()[:2]) for call in calls.splitlines()} <= {
        "release list", "release view", "api repos/o/r/releases/latest"}
    if prerelease == "true":
        assert summary.startswith("### %s is published, and no cluster takes it" % version)
    else:       # it says what GitHub says, not that somebody made it Latest
        assert summary == ""
        assert ("%s is no longer marked as a prerelease, and the Latest release is %s."
                % (version, latest)) in out


@both_jobs
@pytest.mark.parametrize("prerelease", ["false", "true"])
def test_only_a_final_release_says_that_it_is_in_test(tmp_path, name, prerelease):
    release_run(tmp_path, "Release body", job=name, PRERELEASE=prerelease)
    part = step(workflow()["jobs"][name], "Release body")
    assert part["env"]["PRERELEASE"] == "${{ needs.version.outputs.prerelease }}"
    body = (tmp_path / "checkout" / "release-body.md").read_text()
    assert body.startswith("## K4All %s\n" % OF_JOB[name][0])
    assert ("clusters do not take it yet" in body) is (prerelease == "false")
    assert ("<!-- k4all:tested -->" in body) is (prerelease == "false")
    # with the notes of the release, whole
    with open(os.path.join(REPO, "docs", "release-notes", OF_JOB[name][0] + ".md"),
              encoding="utf-8") as fh:
        assert fh.read().strip() in body


def test_the_steps_that_make_it_latest_are_in_order_and_the_same_in_the_docs():
    text = " ".join(rp.make_latest_steps(ku, "v2.8.1", "gpillon/k4all").replace(
        "\\\n", " ").split())
    with open(os.path.join(REPO, "docs", "upgrades.md"), encoding="utf-8") as fh:
        docs = " ".join(fh.read().replace("\\\n", " ").split())
    # the lab run, the highest tag, the file that the lab used, Latest, the proof
    commands = [
        "gh workflow run lab.yaml --repo gpillon/k4all --ref main -f scenario=sync -f size=lab-3node "
        "-f workloads=ceph-vm -f via=operator -f version=v2.8.1",
        # finds what the steps do not look for; a dispatch is a dry run by itself
        "gh workflow run promotion.yaml --repo gpillon/k4all -f version=v2.8.1",
        # not `origin`: it can be a fork, without the new tags
        "git ls-remote --tags --refs https://github.com/gpillon/k4all "
        "| python3 bootc/upgrade/release-checks.py latest v2.8.1",
        "gh run download LAB_RUN_ID --repo gpillon/k4all --name lab-graph --dir lab-graph "
        "&& sha256sum lab-graph/upgrade-graph.json",
        "gh release view v2.8.1 --repo gpillon/k4all --json assets "
        "--jq '.assets[] | select(.name == \"upgrade-graph.json\").digest'",
        # the record of the promotion (release_planner/promotion.py), before the change
        """echo '{"version": "v2.8.1", "run": "by hand"}' > promotion.json """
        "&& gh release upload v2.8.1 promotion.json --repo gpillon/k4all",
        "gh release view v2.8.1 --repo gpillon/k4all --json body --jq .body "
        "| python3 bootc/upgrade/release-planner.py release-text promoted > notes.md "
        "&& gh release edit v2.8.1 --repo gpillon/k4all --prerelease=false --latest "
        "--notes-file notes.md",
        "gh api repos/gpillon/k4all/releases/latest --jq .tag_name",
        "curl -fsSL https://github.com/gpillon/k4all/releases/latest/download/"
        "upgrade-graph.json | sha256sum"]
    for where in (text, docs):
        assert [where.count(command) for command in commands] == [1] * len(commands)
        assert sorted(commands, key=where.index) == commands
        assert "must print `true`: ```bash git ls-remote" in where
        assert "input `graph` empty" in where
        assert "must print the same sha256" in where
        assert "must print `v2.8.1` and the sha256 of" in where
        # a higher tag whose build waits for this release is no reason to stop
        assert "no manifest for cluster patch v2.8.1" in where
        assert "re-run the failed jobs of" in where
        # the default window, at both ends of the world
        assert ku.DEFAULT_CONFIG["window"] == {
            "days": ["Sat"], "start": "02:30", "durationMinutes": 120}
        assert "02:30 to 04:30 in the local time of each node" in where
        assert "Friday 12:30 UTC" in where and "Saturday 16:30 UTC" in where
        # Before the first step: a record without a promotion stops the schedule.
        assert where.index("Saturday 16:30 UTC") < where.index(commands[2])
        assert "after any other error stop" in where.lower()
        assert "https://github.com/gpillon/k4all/actions/workflows/promotion.yaml" in where
        assert "the lines of its summary, not its colour" in where
        assert "Every red line comes first" in where
        assert '"is waiting for a lab" means that the lab run did not end, or does not count' in where
        # the workflow does it by itself, and the steps are for when it cannot
        assert "on Thursday, at 07:37 UTC" in where and "-f dry_run=false" in where
        assert where.index("only when that workflow cannot do it") < where.index(commands[2])
        assert "To take it back" in where[where.index(commands[-1]):]
    # a red lab run: before the steps, and with the way out in the docs
    assert text.index("wait until all of it is green") < text.index(commands[0])
    assert text.index("If one of the two is red, stop: never do step 4") < text.index(commands[1])
    assert 'docs/upgrades.md, "To take a promotion back"' in text
    assert "**To take a promotion back**" in docs
    assert "3. Leave the record" in text and "4. Make it Latest" in text
    assert "If not, do step 4 again" in text and "after step 5" in text
    assert "docs/upgrades.md says what to do then" in text
    assert "**When the lab run is red**, never make v2.8.1 Latest" in docs
    assert "**Push no higher tag between steps 5 and 7.**" in docs


def test_the_steps_of_a_release_with_an_image_differ_only_where_the_class_does():
    image = rp.make_latest_steps(ku, "v2.8.2", "gpillon/k4all", rp.IMAGE)
    patch = rp.make_latest_steps(ku, "v2.8.2", "gpillon/k4all", rp.CLUSTER_PATCH)
    # the promotion counts only the tests with these inputs (k4all#259)
    lab = "gh workflow run lab.yaml --repo gpillon/k4all --ref main %s"
    asked = {}
    for kind, text in (("node", image), ("cluster", patch)):
        [line] = [line for line in text.splitlines() if "run lab.yaml" in line]
        asked[kind] = line.partition(" --ref main ")[2]
        assert line == lab % asked[kind]
        assert dict(word.split("=") for word in asked[kind].split() if word != "-f") == \
            lab_gate.inputs_of(kind, "v2.8.2")
    assert "scenario=sync" not in image and "cluster patch" not in image
    assert "%" not in image.replace("%s", "") and "%s" not in image + patch
    # every other command is the same
    commands = [[line for line in text.splitlines() if re.match(r" *(&& )?(gh|git|curl|echo) ", line)
                 and "lab.yaml" not in line] for text in (image, patch)]
    assert commands[0] == commands[1] and len(commands[0]) == 9
    with open(os.path.join(REPO, "docs", "upgrades.md"), encoding="utf-8") as fh:
        assert lab % asked["node"] in " ".join(fh.read().replace("\\\n", " ").split())


@pytest.mark.parametrize("version, lab", [
    ("v2.8.0", "scenario=hop"), ("v2.8.1", "scenario=sync"),
    ("v9.9.9", "scenario=hop")])        # as `decide`: what is not listed has an image
def test_the_command_takes_the_class_from_the_graph(tmp_path, version, lab):
    listed = write(tmp_path, "releases.yaml", yaml.safe_dump(source([source_patch("v2.8.1")])))
    result = run("make-latest", version, "--repository", "o/r", "--releases", listed)
    assert result.returncode == 0, result.stderr
    assert lab in result.stdout


def test_the_lab_keeps_the_graph_that_the_steps_compare():
    # The artifact and the file of the commands above, and the input that
    # makes the lab take the graph of the release itself.
    doc = workflow("lab.yaml")
    keep = step(doc["jobs"]["release"], "Upload the graph")
    assert keep["with"]["name"] == "lab-graph"
    assert keep["with"]["path"] == "graph/upgrade-graph.json"
    inputs = doc.get("on", doc.get(True))["workflow_dispatch"]["inputs"]
    assert inputs["graph"]["default"] == ""
    assert "sync" in inputs["scenario"]["options"] and "lab-3node" in inputs["size"]["options"]


@pytest.mark.parametrize("version", ["v2.8.1-rc.1", "v2.8.1-hotfix", "2.8.1", "main", ""])
def test_nobody_is_told_to_make_a_rehearsal_latest(version):
    for name in SAME_FILES:
        assert step(workflow()["jobs"][name], BY_HAND)["if"] == FINAL
    result = run("make-latest", version, "--repository", "gpillon/k4all")
    assert result.returncode == 1 and result.stdout == ""
    assert "is not a final release" in result.stderr


@pytest.mark.parametrize("ref_type, ref_name, version, code", [
    ("tag", "v2.8.1", "v2.8.1", 0),
    ("tag", "v2.8.1-rc.1", "v2.8.1-rc.1", 0),
    ("tag", "v2.8.0", "v2.8.1", 1),         # a dispatch on a tag, another version
    ("branch", "main", "v2.8.1", 1),
    ("branch", "v2.8.1", "v2.8.1", 1),      # a branch named as the version
])
@both_jobs
def test_only_the_run_of_its_own_tag_publishes_a_release(
        name, ref_type, ref_name, version, code):
    # A dispatch on a tag ref with the version of a cluster patch that has
    # no tag: the release action would make the draft, and GitHub the tag on
    # the default branch when it is published.
    first = workflow()["jobs"][name]["steps"][0]
    assert first["name"] == "The tag of this run is the version" and "if" not in first
    env = dict(os.environ, GITHUB_REF_TYPE=ref_type, GITHUB_REF_NAME=ref_name,
               VERSION=version)
    result = subprocess.run(["bash", "-c", first["run"]], env=env, capture_output=True,
                            text=True, check=False)
    assert result.returncode == code, result.stdout
    if code:
        assert "is published only by the run of its own tag" in result.stdout


@both_jobs
def test_a_published_file_is_never_uploaded_again(name):
    # The sha256 of a manifest is in the graphs that list it, and the results of
    # the tests are about the files that were there. A rerun of the job for a
    # published release uploads and edits nothing.
    release = workflow()["jobs"][name]
    published = step(release, "Is the release already published?")
    assert published["id"] == "published"
    assert "release-checks.py published" in published["run"]
    for part in ("Release body", "Clear what a stalled upload left in the draft",
                 "Create the release as a draft", SAME_FILES[name], PUBLISH):
        assert step(release, part)["if"] == UNPUBLISHED, part
    for part in release["steps"]:
        assert "gh release upload" not in (part.get("run") or ""), part.get("name")
        assert "--clobber" not in (part.get("run") or ""), part.get("name")


def test_the_body_of_a_cluster_patch_comes_from_a_file():
    release = workflow()["jobs"]["release-cluster-patch"]
    body = step(release, "Release body")
    assert "release-path.py body" in body["run"] and "> release-body.md" in body["run"]
    assert '--image-release "$IMAGE_RELEASE"' in body["run"]
    create = step(release, "Create the release as a draft")
    assert create["with"]["body_path"] == "release-body.md" and "body" not in create["with"]


def test_a_rehearsal_is_a_prerelease_and_never_latest():
    # The job publishes every cluster patch as a prerelease. What a rehearsal
    # is, the version's suffix says: the version job, and cut-from after it.
    # release-checks.py latest answers false for it.
    jobs = workflow()["jobs"]
    extract = step(jobs["version"], "Extract version")["run"]
    assert "-(alpha|beta|rc)" in extract
    cut = step(jobs["cluster-patch"], "Where the cluster patch is cut from")
    assert cut["env"]["PRERELEASE"] == "${{ needs.version.outputs.prerelease }}"
    checks = subprocess.run(
        [sys.executable, os.path.join(UPGRADE, "release-checks.py"), "latest", "v2.8.1-rc.1"],
        input="refs/tags/v2.7.8\nrefs/tags/v2.8.1-rc.1\n", capture_output=True, text=True,
        check=False)
    assert checks.stdout == "false\n"


# --- the uploads: a timeout, and a rerun that is safe ---------------------------
def uploads(job):
    """The steps that write to a GitHub release."""
    return [part for part in job["steps"]
            if "softprops/action-gh-release" in part.get("uses", "")
            or "gh release upload" in (part.get("run") or "")
            or "gh release edit" in (part.get("run") or "")]


@both_jobs
def test_every_step_that_writes_a_release_has_a_timeout(name):
    # softprops/action-gh-release has none: v2.7.8's upload stalled and held
    # the job (no timeout: six hours). v2.7.7's 18 assets took 9 minutes.
    steps = uploads(workflow()["jobs"][name])
    assert [part["name"] for part in steps] == ["Create the release as a draft", PUBLISH]
    for part in steps:
        assert 0 < part.get("timeout-minutes", 0) <= 30, part.get("name")


@both_jobs
def test_a_rerun_clears_the_draft_before_it_uploads(name):
    job = workflow()["jobs"][name]
    clear = step(job, "Clear what a stalled upload left in the draft")
    assert clear["run"] == \
        'bootc/upgrade/clear-stale-assets.sh "$VERSION" %s' % OF_JOB[name][1]
    assert clear["if"] == UNPUBLISHED       # never on a published release
    names = [part.get("name") for part in job["steps"]]
    assert names.index(clear["name"]) == names.index("Create the release as a draft") - 1
    assert "GH_TOKEN" in clear["env"]


# --- one candidate after the other --------------------------------------------------
def waiting(latest, version, *entries, patches=()):
    """What `in-order` says with these (version, blocked) in `releases`."""
    releases = [dict({"version": name}, **({"blocked": True} if blocked else {}))
                for name, blocked in entries]
    return rp.not_promoted(ku, source(patches, releases), version, latest)


def test_a_release_that_is_neither_promoted_nor_blocked_stops_the_next_one():
    listed = [("v2.7.8", False), ("v2.8.0", False), ("v2.8.2", False), ("v2.8.3", False),
              ("v2.9.0", False)]
    assert waiting("v2.8.0", "v2.8.3", *listed) == ["v2.8.2"]
    assert waiting("v2.8.0", "v2.9.0", *listed) == ["v2.8.2", "v2.8.3"]
    # it was promoted, or it is blocked
    assert waiting("v2.8.2", "v2.8.3", *listed) == []
    assert waiting("v2.8.0", "v2.8.3", ("v2.8.2", True), *listed[:2], listed[3]) == []
    # the first of them, an exit patch below Latest, and what is Latest already
    assert waiting("v2.8.0", "v2.8.2", *listed) == []
    assert waiting("v2.8.0", "v2.7.9", *listed, ("v2.7.9", False)) == []
    assert waiting("v2.9.0", "v2.8.3", *listed) == []
    # as numbers, not as text
    assert waiting("v2.8.9", "v2.8.11", ("v2.8.10", False), ("v2.8.9", False)) == ["v2.8.10"]
    assert waiting("v2.8.8", "v2.8.11", ("v2.8.10", False), ("v2.8.9", False)) \
        == ["v2.8.9", "v2.8.10"]


def test_a_cluster_patch_that_waits_is_not_its_business():
    # there the graph has no manifest for it, and says so (build-graph.py)
    assert waiting("v2.8.0", "v2.8.2", ("v2.8.0", False),
                   patches=[source_patch("v2.8.1")]) == []


def test_the_command_says_what_to_do(tmp_path):
    listed = write(tmp_path, "releases.yaml", yaml.safe_dump(source(
        releases=[{"version": name} for name in ("v2.8.0", "v2.8.2", "v2.8.3")])))
    result = run("in-order", "v2.8.3", "v2.8.0", "--releases", listed)
    assert result.returncode == 1
    said = result.stderr
    assert "v2.8.2 is neither promoted nor blocked" in said
    assert "Nothing is published" in said
    for part in ("Delete the tag v2.8.3", "promote", "blocked: true", "tag v2.8.3 again"):
        assert part in said, part
    assert run("in-order", "v2.8.2", "v2.8.0", "--releases", listed).returncode == 0
    # an answer of GitHub that is no release never counts as "nothing waits"
    for latest in ("", "null", "main"):
        assert run("in-order", "v2.8.3", latest, "--releases", listed).returncode == 1, latest


def test_the_order_is_checked_before_the_isos_for_both_classes(tmp_path):
    job = workflow()["jobs"]["release-pins"]
    first = job["steps"][1]
    assert first["name"] == "No release before this one waits"
    # not for a rehearsal, and not again for a release that is published
    assert first["if"] == ("needs.version.outputs.is_tag == 'true' && "
                           "needs.version.outputs.prerelease == 'false' && "
                           "needs.version.outputs.released != 'true'")
    for name in ("build-iso", "release", "release-cluster-patch"):
        assert "release-pins" in needs(workflow()["jobs"][name]), name
    # the step itself, on the real releases.yaml: the newest three without a block
    with open(RELEASES_YAML, encoding="utf-8") as fh:
        older, waits, newest = sorted((entry["version"] for entry in yaml.safe_load(fh)["releases"]
                                       if not entry.get("blocked")), key=ku.parse_version)[-3:]
    gh = tmp_path / "gh"
    env = dict(os.environ, PATH="%s%s%s" % (tmp_path, os.pathsep, os.environ["PATH"]),
               VERSION=newest, GITHUB_REPOSITORY="o/r")
    for answer, code in (("echo " + waits, 0), ("echo " + older, 1), ("exit 1", 1)):
        gh.write_text('#!/bin/bash\n[ "$*" = "api repos/o/r/releases/latest --jq .tag_name" ] '
                      "|| exit 2\n%s\n" % answer)
        gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
        result = subprocess.run(["bash", "-e", "-c", first["run"]], cwd=REPO, env=env,
                                capture_output=True, text=True, check=False)
        assert result.returncode == code, (answer, result.stderr)
        assert ("%s is neither promoted" % waits in result.stderr) is (older in answer)
    assert first["env"]["GH_TOKEN"] == "${{ github.token }}"


def test_nobody_waits_for_a_second_candidate():
    # with two of them neither can be promoted
    text = " ".join(rp.make_latest_steps(ku, "v2.8.2", "gpillon/k4all", rp.IMAGE).split())
    with open(os.path.join(REPO, "docs", "upgrades.md"), encoding="utf-8") as fh:
        docs = " ".join(fh.read().split())
    assert "stop too: wait for" not in text
    for where in (text, docs):
        assert "do not wait for its build" in where
        assert "ancel its run and delete its tag" in where
    assert "v2.8.2 is neither promoted nor blocked" in docs
    # a build that failed before the publishing leaves an entry that is not blocked
    cutting = docs[docs.index("### Cutting a node patch or a minor"):
                   docs.index("### Cutting a cluster patch")]
    third = cutting[cutting.index(" 3. "):cutting.index(" 4. ")]
    assert "`blocked: true` on v2.8.2" in third and "v2.8.3" in third


def test_a_push_cancels_only_the_build_before_it_on_the_same_branch():
    # Every push to main starts a build. The one before it is superseded;
    # a tag's build, a dispatch (the rehearsal build with the ISOs) and the
    # nightly build are never cancelled and never wait: their group is
    # their own run.
    concurrency = workflow()["concurrency"]
    assert concurrency["cancel-in-progress"] is True
    assert concurrency["group"] == (
        "build-${{ github.event_name == 'push' && github.ref_type == 'branch' "
        "&& github.ref || github.run_id }}")
    # no job and no called workflow has a group that could meet this one
    called = {job["uses"].split("/")[-1] for job in workflow()["jobs"].values() if "uses" in job}
    assert called == {"checks.yaml", "vm-test.yaml", "kind-e2e.yaml"}
    for name in sorted(called) + ["build.yaml"]:
        doc = workflow(name)
        if name == "kind-e2e.yaml":     # test_published_checks.py has the rest
            assert doc["concurrency"]["group"].startswith("kind-e2e-")
        else:
            assert name == "build.yaml" or "concurrency" not in doc, name
        for job_name, job in doc["jobs"].items():
            assert "concurrency" not in job, (name, job_name)


def test_no_new_run_script_expands_an_expression():
    # ${{ }} in a run script is expanded before the shell parses it.
    jobs = workflow()["jobs"]
    for name in PATCH_JOBS + CHECK_JOBS:
        for part in jobs[name].get("steps", []):
            assert "${{" not in (part.get("run") or ""), (name, part.get("name"))
    for name in ("Which path this build takes",):
        assert "${{" not in step(jobs["version"], name)["run"]


# --- the graph: one script, and a check before the ISOs --------------------------
def test_the_graph_of_a_tag_is_checked_before_the_isos():
    jobs = workflow()["jobs"]
    early = step(jobs["release-pins"], "Check the upgrade graph before the ISOs")
    assert early["if"] == "needs.version.outputs.is_tag == 'true' && " + NOT_A_PATCH
    assert 'bootc/upgrade/release-graph.sh "$RUNNER_TEMP/upgrade-graph.json"' in early["run"]
    assert early["env"]["VERSION"] == "${{ needs.version.outputs.version }}"
    # no digest: the image of the tag is not built yet
    assert "digests" not in early["run"]
    assert "release-pins" in needs(jobs["build-iso"])
    assert "release-pins" in needs(jobs["release"])


def test_the_release_job_builds_the_graph_with_the_same_script():
    build = step(workflow()["jobs"]["release"], "Build upgrade graph and bridge script")
    assert "bootc/upgrade/release-graph.sh isos/upgrade-graph.json" in build["run"]
    assert "--resolve-digests --require-digests" in build["run"]
    assert "python3 bootc/upgrade/build-graph.py" not in build["run"]
    assert build["if"] == UNPUBLISHED
    with open(RELEASE_GRAPH, encoding="utf-8") as fh:
        script = fh.read()
    for argument in ('--image "$IMAGE"', '--repository "$REPOSITORY"',
                     '--previous-graph "$PREVIOUS"', "--require-manifests",
                     '"$HERE/graph-before.sh" "$PREVIOUS"',
                     'release-path.py" carried "$OUT" "$PREVIOUS"'):
        assert argument in script, argument
    with open(GRAPH_BEFORE, encoding="utf-8") as fh:
        script = fh.read()
    for argument in ('release-path.py" before "$LATEST" --version "$VERSION" -o "$OUT"',
                     "releases/latest/download/upgrade-graph.json"):
        assert argument in script, argument


def test_the_scripts_of_the_workflow_are_executable():
    for path in (SCRIPT, RELEASE_GRAPH, CLEAR_STALE, BRIDGE_SCRIPT, GRAPH_BEFORE):
        assert os.stat(path).st_mode & stat.S_IXUSR, path
