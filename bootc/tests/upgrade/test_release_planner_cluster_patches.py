"""The planner and the cluster patches of the upgrade graph (k4all#300): the
reader, and the commands whose answer depends on them. The kind e2e and the
watch's check of the manifests have their tests in test_release_planner_kind.py
and test_release_planner_manifests.py."""

import datetime
import json
import subprocess

import pytest
import yaml

from conftest import ku, release
from planner import run
from release_planner import cluster_patches, versions
from release_planner.facts import Facts
from release_planner.watch_checks import manifests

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
        "releases": [
            release("v2.8.0", "minor", "v2.7.8", "1.36.8", "1.36", 45, syncManifest=True),
            release("v2.8.3", "patch", "v2.8.0", "1.36.8", "1.36", 45, syncManifest=True,
                    blocked=True),
            release("v2.8.5", "patch", "v2.8.0", "1.36.8", "1.36", 45, syncManifest=True)],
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


@pytest.mark.parametrize("published", [True, False])
def test_the_fixture_keeps_the_rules_of_a_cluster_patch(published):
    doc = graph(published)
    assert ku.validate_cluster_patches(ku.load_graph(doc), cluster_patches.read(doc)[0]) == []


BROKEN = [
    "v2.8.7", patch(None), patch("next"), patch("v2.8.7", None), patch("v2.8.7", "v2.8.9"),
    patch("v2.8.3-rc.1", "v2.8.5"), patch("v2.8.5"), patch("v2.8.1"),
    patch("v2.8.7", manifest=None), patch("v2.8.7", manifestSha256="sha256:" + SHA)]


@pytest.mark.parametrize("published", [True, False])
@pytest.mark.parametrize("entry", BROKEN)
def test_the_planner_reads_an_entry_as_a_node_does(entry, published):
    # the reader gives the tool no more than the versions of `releases`
    doc = graph()
    doc["clusterPatches"].append(entry)
    warnings = []
    node = ku.load_cluster_patches(doc, ku.load_graph(doc), warn=warnings.append,
                                   need_manifest=published)
    patches, problems = cluster_patches.read(doc, published)
    assert ([p.to_dict() for p in patches], problems) == ([p.to_dict() for p in node], warnings)
    if published:
        assert len(patches) == 4 and len(problems) == 1


def test_the_tool_gets_the_key_and_blocked_of_each_release(monkeypatch):
    # the tool takes a release without `blocked` as not blocked, and says nothing
    given = []
    load = versions.tool().load_cluster_patches
    monkeypatch.setattr(versions.tool(), "load_cluster_patches",
                        lambda doc, releases, **options: (
                            given.extend(releases), load(doc, releases, **options))[1])
    cluster_patches.read(graph())
    assert [(rel.key, rel.blocked) for rel in given] == [
        (rel.key, rel.blocked) for rel in ku.load_graph(graph())]
    assert [rel.blocked for rel in given] == [False, True, False]


def blocked_image_release():
    """v2.8.0 was blocked after its cluster patch v2.8.4, which was not."""
    return {"releases": [release("v2.8.0", "minor", "v2.7.8", "1.36.8", "1.36", 45,
                                 syncManifest=True, blocked=True)],
            "clusterPatches": [patch("v2.8.4")]}


def test_a_blocked_release_withdraws_its_cluster_patches():
    assert [bool(p.withdrawn()) for p in cluster_patches.read(graph())[0]] == [
        False, True, False, False]
    doc = blocked_image_release()
    [one], problems = cluster_patches.read(doc, published=True)
    [node] = ku.load_cluster_patches(doc, ku.load_graph(doc))
    assert one.withdrawn() == node.withdrawn()
    assert problems == [] and not one.blocked
    assert one.withdrawn() == "cluster patch v2.8.4 is blocked with its image release v2.8.0"


def test_every_command_takes_the_answer_of_the_reader(tmp_path):
    # the entry of v2.8.4 does not say blocked: only withdrawn() does
    doc, path = blocked_image_release(), tmp_path / "graph.json"
    why = "v2.8.4 is blocked with its image release v2.8.0"
    proc = install(tmp_path, "v2.8.4", doc)
    assert (proc.returncode, proc.stdout) == (1, "") and why in proc.stderr
    proc = run("manifest-urls", "--graph", path)
    assert (proc.returncode, proc.stdout) == (0, ""), proc.stderr
    (tmp_path / "published.json").write_text(json.dumps(
        [{"tagName": "v2.8.0", "isDraft": False, "isPrerelease": False}]))
    proc = run("kind-manifests", "--releases", tmp_path / "published.json", "--graph", path,
               "--candidate", "v2.8.4", stdin="v2.8.0\n")
    assert (proc.returncode, proc.stdout) == (1, "") and why in proc.stderr
    (tmp_path / "manifests.json").write_text(json.dumps(
        {"release": "v2.8.4", "graph": doc, "assets": {}}))
    red, [line] = manifests.check(Facts(str(tmp_path), datetime.date(2027, 3, 7), str(tmp_path)))
    assert red == [] and why in line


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
    proc = install(tmp_path, "v2.7.8", {"releases": [{"version": "v2.7.8"}]},
                   [github("v2.7.8", *isos("v2.7.8"))])
    assert proc.stdout == "install=v2.7.8\nsync=\n"


@pytest.mark.parametrize("release, change, why", [
    ("v2.8.9", {}, "v2.8.9 is not in the graph"),
    ("v2.8.2", {}, "v2.8.2 is blocked"),
    ("v2.8.3", {}, "v2.8.3 is blocked"),
    ("v2.8.7", {"doc": {"releases": [{"version": "v2.8.5"}],
                        "clusterPatches": [patch("v2.8.7", "v2.8.6")]}},
     "v2.8.6 is not in releases"),
    # the image release was blocked after it, and the cluster patch was not
    ("v2.8.4", {"doc": {"releases": [{"version": "v2.8.0", "blocked": True}],
                        "clusterPatches": [patch("v2.8.4")]}},
     "v2.8.4 is blocked with its image release v2.8.0"),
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


# --- input that is not a graph --------------------------------------------------
GRAPH_ROWS = [
    ('{"releases": [', "line 1"),       # cut short
    ("", ""),
    ("null", "it is empty"),
    ("[]", "it is a list, not a mapping"),
    ('"text"', "it is a text, not a mapping"),
    ("{}", "`releases` is not a list"),
    ('{"releases": {"version": "v2.8.0"}}', "`releases` is not a list"),
    ('{"releases": ["v2.8.0"]}', "entry 1 of `releases` has no version"),
    ('{"releases": [{"version": "v2.8.0"}, {}]}', "entry 2 of `releases` has no version"),
    ('{"releases": [{"version": "next"}]}', "not a release version: 'next'"),
]
ROWS = [("[", "line 1"), ("", ""), ("null", "it is empty"),
        ('{"message": "Not Found"}', "it is a mapping, not a list")]


def refused(proc, path, why):
    """One line that names the file, and no answer."""
    [line] = proc.stderr.splitlines()
    assert line.startswith("error: cannot read %s: " % path) and why in line
    assert (proc.returncode, proc.stdout) == (1, "")


@pytest.fixture
def files(tmp_path):
    """(the graph, the releases) of an `install-and-sync` that works."""
    (tmp_path / "graph").write_text(json.dumps(graph()))
    (tmp_path / "releases").write_text(json.dumps(PUBLISHED))
    return tmp_path / "graph", tmp_path / "releases"


@pytest.mark.parametrize("name, text, why", [("graph", *row) for row in GRAPH_ROWS] + [
    ("releases", *row) for row in ROWS + [
        ("[{}]", "not the releases of GitHub's API"),
        ("[null]", "not the releases of GitHub's API"),
        ('[{"tag_name": "v2.8.0", "draft": false, "assets": null}]',
         "not the releases of GitHub's API")]])
def test_install_and_sync_names_the_file_it_cannot_read(files, name, text, why):
    path = files[0].with_name(name)
    path.write_text(text)
    refused(run("install-and-sync", "--release", "v2.8.0", "--graph", files[0],
                "--releases", files[1]), path, why)


@pytest.mark.parametrize("text, why", GRAPH_ROWS)
def test_manifest_urls_names_the_file_it_cannot_read(files, text, why):
    files[0].write_text(text)
    refused(run("manifest-urls", "--graph", files[0]), files[0], why)


@pytest.mark.parametrize("command", [["pre-reboot", "--since"], ["classify-since", "--latest"]])
@pytest.mark.parametrize("text, why", GRAPH_ROWS + [("releases: [\n", "line 2")])
def test_a_reader_of_the_repo_names_the_releases_it_cannot_read(repo, command, text, why):
    path = repo / cluster_patches.RELEASES
    path.write_text(text)
    refused(run(*command, "v2.8.0", "--repo", repo), path, why)


@pytest.mark.parametrize("name, text, why", [("graph", *row) for row in GRAPH_ROWS] + [
    ("releases", *row) for row in ROWS + [("[{}]", "not the output of `gh release list`"),
                                          ("[null]", "not the output of `gh release list`")]])
def test_kind_manifests_names_the_file_it_cannot_read(files, name, text, why):
    files[1].write_text(json.dumps([{"tagName": "v2.8.0", "isDraft": False,
                                     "isPrerelease": False}]))
    path = files[0].with_name(name)
    path.write_text(text)
    refused(run("kind-manifests", "--graph", files[0], "--releases", files[1]), path, why)


@pytest.mark.parametrize("make, why", [
    (lambda path: path.unlink(), "No such file"),
    (lambda path: path.write_bytes(b"\xff\xfe{"), "decode"),
])
def test_a_graph_that_is_missing_or_no_text_is_named_too(files, make, why):
    make(files[0])
    refused(run("manifest-urls", "--graph", files[0]), files[0], why)
