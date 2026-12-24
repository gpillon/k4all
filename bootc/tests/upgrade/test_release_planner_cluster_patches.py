"""The planner and the cluster patches of the upgrade graph (k4all#300): the
reader, and the commands whose answer depends on them. The kind e2e and the
watch's check of the manifests have their tests in test_release_planner_kind.py
and test_release_planner_manifests.py."""

import json
import subprocess

import pytest
import yaml

from planner import run
from release_planner import cluster_patches

SHA = "ab" * 32


def url(version):
    return "https://github.com/gpillon/k4all/releases/download/%s/k4all-release.yaml" % version


def patch(version, image_release="v2.8.0", published=True, **fields):
    entry = {"version": version, "imageRelease": image_release, "blocked": False, "notes": "n"}
    if published:
        entry.update(manifest=url(version), manifestSha256=SHA)
    entry.update(fields)
    return {key: value for key, value in entry.items() if value is not None}


# v2.8.1 and v2.8.2 are cluster patches of v2.8.0; the node patch v2.8.3 is
# blocked, so v2.8.4 is one of v2.8.0 too; v2.8.6 is the newest of all.
def graph(published=True):
    return {
        "releases": [{"version": "v2.8.0", "kind": "minor"},
                     {"version": "v2.8.3", "kind": "patch", "blocked": True},
                     {"version": "v2.8.5", "kind": "patch"}],
        "clusterPatches": [
            patch("v2.8.6", "v2.8.5", published),
            patch("v2.8.1", published=published, gates={"lab": "passed"}, minFrom="v2.0.0"),
            patch("v2.8.2", published=published, blocked=True, manifest=None,
                  manifestSha256=None),
            patch("v2.8.4", published=published),
        ]}


# --- the reader ---------------------------------------------------------------
@pytest.mark.parametrize("published", [True, False])
def test_the_list_is_read_oldest_first_and_unknown_fields_do_not_matter(published):
    patches, problems = cluster_patches.read(graph(published), published)
    assert problems == []
    assert [(p.version, p.image_release, p.blocked) for p in patches] == [
        ("v2.8.1", "v2.8.0", False), ("v2.8.2", "v2.8.0", True),
        ("v2.8.4", "v2.8.0", False), ("v2.8.6", "v2.8.5", False)]
    assert patches[0].manifest == (url("v2.8.1") if published else "")
    assert patches[0].manifest_sha256 == (SHA if published else "")


@pytest.mark.parametrize("doc", [
    {"releases": []}, {"releases": [], "clusterPatches": []},
    {"releases": [], "clusterPatches": None}])
def test_a_graph_without_the_list_has_none(doc):
    assert cluster_patches.read(doc, published=True) == ([], [])


@pytest.mark.parametrize("entry, why", [
    ("v2.8.7", "not a mapping"),
    (patch(None), "no version"),
    (patch("next"), "no version"),
    (patch("v2.8.7", None), "no imageRelease"),
    (patch("v2.8.7", "v2.8.9"), "v2.8.9 is not in releases"),
    (patch("v2.8.3-rc.1", "v2.8.5"), "v2.8.5 is not older"),
    (patch("v2.8.5"), "also in releases"),
    (patch("v2.8.1"), "twice"),
    (patch("v2.8.7", manifest=None), "no manifest"),
    (patch("v2.8.7", manifestSha256=None), "no manifestSha256"),
    (patch("v2.8.7", manifestSha256="sha256:" + SHA), "no manifestSha256"),
])
def test_an_entry_that_cannot_be_used_is_left_out_with_a_reason(entry, why):
    doc = graph()
    doc["clusterPatches"].append(entry)
    patches, [problem] = cluster_patches.read(doc, published=True)
    assert why in problem
    assert len(patches) == 4


def test_a_list_of_another_kind_is_a_reason_too():
    patches, [problem] = cluster_patches.read({"releases": [], "clusterPatches": {"a": 1}})
    assert patches == [] and "not a list" in problem


# --- since which release --------------------------------------------------------
@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "bootc" / "upgrade" / "releases.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(yaml.safe_dump(graph(published=False)))
    return tmp_path


@pytest.mark.parametrize("latest", ["v2.8.1", "v2.8.4", "v2.8.6"])
def test_the_node_track_starts_at_the_image_release_of_a_cluster_patch(repo, latest):
    proc = run("classify-since", "--latest", latest, "--repo", repo)
    [image] = [p.image_release for p in cluster_patches.of_repo(repo) if p.version == latest]
    assert json.loads(proc.stdout) == {"cluster": latest, "node": image}


@pytest.mark.parametrize("since", ["v2.8.2", "v2.8.4"])
def test_the_work_before_the_reboot_is_not_compared_with_a_cluster_patch(repo, since):
    # its tag has the host changes of main that no image has shipped yet
    for args in (["init", "-q"], ["add", "."],
                 ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
                  "commit", "-qm", "x"],
                 ["-c", "tag.gpgsign=false", "tag", since]):
        subprocess.run(["git", "-C", str(repo)] + args, check=True, capture_output=True)
    proc = run("pre-reboot", "--since", since, "--repo", repo)
    assert proc.returncode == 1 and proc.stdout == ""
    assert "%s is a cluster patch" % since in proc.stderr and "v2.8.0" in proc.stderr


# --- install-and-sync -----------------------------------------------------------
def github(tag, *assets, draft=False):
    return {"tag_name": tag, "draft": draft, "assets": [{"name": name} for name in assets]}


def isos(tag):
    return ["upgrade-graph.json", "k4all-bridge.sh",
            "k4all-bootstrap-%s-x86_64.iso.zst.part-aa" % tag,
            "k4all-bootstrap-%s-x86_64.iso.zst.part-ab" % tag]


NO_ISOS = ["upgrade-graph.json", "k4all-bridge.sh", "k4all-release.yaml"]
PUBLISHED = [github("v2.8.6", *NO_ISOS), github("v2.8.5", *isos("v2.8.5")),
             github("v2.8.4", *NO_ISOS), github("v2.8.3", *isos("v2.8.3")),
             github("v2.8.0", *isos("v2.8.0"))]


def install(tmp_path, release, doc=None, releases=None):
    (tmp_path / "graph.json").write_text(json.dumps(doc or graph()))
    (tmp_path / "releases.json").write_text(json.dumps(PUBLISHED if releases is None else releases))
    return run("install-and-sync", "--release", release, "--graph", tmp_path / "graph.json",
               "--releases", tmp_path / "releases.json")


@pytest.mark.parametrize("release, expected", [
    ("v2.8.5", "install=v2.8.5\nsync=\n"),          # it has an image of its own
    ("v2.8.6", "install=v2.8.5\nsync=v2.8.6\n"),
    # not v2.8.3, which has ISOs, is newer, and is blocked
    ("v2.8.4", "install=v2.8.0\nsync=v2.8.4\n"),
])
def test_a_release_without_isos_is_its_image_release_and_a_sync(tmp_path, release, expected):
    proc = install(tmp_path, release)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == expected


def test_a_graph_from_before_the_cluster_patches_works(tmp_path):
    proc = install(tmp_path, "v2.8.5", {"releases": [{"version": "v2.8.5"}]})
    assert proc.stdout == "install=v2.8.5\nsync=\n"


@pytest.mark.parametrize("release, change, why", [
    ("v2.8.9", {}, "v2.8.9 is not in the graph"),
    ("v2.8.2", {}, "v2.8.2 is blocked"),
    ("v2.8.3", {}, "v2.8.3 is blocked"),
    ("v2.8.7", {"doc": {"releases": [{"version": "v2.8.5"}],
                        "clusterPatches": [patch("v2.8.7", "v2.8.6")]}},
     "v2.8.6 is not in releases"),
    ("v2.8.6", {"releases": [github("v2.8.6", *NO_ISOS)]}, "v2.8.5 is not published"),
    ("v2.8.6", {"releases": [github("v2.8.5", *isos("v2.8.5"), draft=True)]},
     "v2.8.5 is not published"),
    ("v2.8.6", {"releases": [github("v2.8.5", *NO_ISOS)]}, "v2.8.5 has no ISO"),
    ("latest", {}, "is not in the graph"),
])
def test_what_cannot_be_installed_is_refused(tmp_path, release, change, why):
    proc = install(tmp_path, release, **change)
    assert proc.returncode == 1 and proc.stdout == ""
    assert why in proc.stderr and "Traceback" not in proc.stderr
