"""bootc/upgrade/release-checks.py: the guards of the release workflow."""

import hashlib
import http.server
import importlib.machinery
import importlib.util
import types
import json
import os
import stat
import subprocess
import sys
import threading

import pytest
import yaml

from conftest import REPO

SCRIPT = os.path.join(REPO, "bootc", "upgrade", "release-checks.py")

TAGS = ["v1.8.2", "v2.0.0-beta1", "v2.2.4", "v2.3.0", "v2.4.0", "v2.5.0",
        "v2.6.0", "v2.6.1", "image-based", "1.5.4"]


def run(*args, stdin="", env=None):
    return subprocess.run([sys.executable, SCRIPT] + list(args), input=stdin,
                          capture_output=True, text=True, check=False, env=env)


def tag_list(tags=TAGS):
    """What `git tag -l` prints."""
    return "".join(tag + "\n" for tag in tags)


def ls_remote(tags=TAGS):
    """What `git ls-remote --tags origin` prints, peeled tags included."""
    lines = []
    for tag in tags:
        lines.append("%s\trefs/tags/%s" % ("1" * 40, tag))
        lines.append("%s\trefs/tags/%s^{}" % ("2" * 40, tag))
    return "\n".join(lines) + "\n"


# --- new-version --------------------------------------------------------------
def test_a_version_that_is_a_tag_is_refused():
    for listing in (tag_list(), ls_remote()):
        proc = run("new-version", "v2.6.0", stdin=listing)
        assert proc.returncode == 1
        assert "v2.6.0 is already a tag" in proc.stderr
        assert "nodes follow by tag" in proc.stderr


def test_a_new_version_or_a_branch_build_is_accepted():
    for version in ("v2.6.2", "v2.7.0-rc1", "main", "dev-bootc-anaconda-addon"):
        proc = run("new-version", version, stdin=ls_remote())
        assert proc.returncode == 0, proc.stderr


def test_only_the_exact_tag_is_refused():
    # image tags are literal: 2.6.1 and v2.6.1-rc1 push other images
    for version in ("2.6.1", "v2.6.1-rc1"):
        assert run("new-version", version, stdin=ls_remote()).returncode == 0


# --- published ----------------------------------------------------------------
RELEASES = json.dumps([
    {"tagName": "v2.6.1", "isDraft": False},
    {"tagName": "v2.6.2", "isDraft": True},
    {"tagName": "v2.3.0", "isDraft": False},
])


def test_a_published_release_is_reported_as_published():
    proc = run("published", "v2.3.0", stdin=RELEASES)
    assert proc.returncode == 0 and proc.stdout.strip() == "true"


def test_a_draft_or_a_missing_release_is_not_published():
    for version in ("v2.6.2", "v2.7.0"):
        proc = run("published", version, stdin=RELEASES)
        assert proc.returncode == 0 and proc.stdout.strip() == "false"


def test_an_unreadable_release_list_fails():
    # never "false": the job would then write a published release's graph
    for listing in ("", "gh: HTTP 502", '{"tagName": "v2.3.0"}'):
        proc = run("published", "v2.3.0", stdin=listing)
        assert proc.returncode == 1 and proc.stdout == ""


# --- graph --------------------------------------------------------------------
IMAGE = "ghcr.io/gpillon/k4all-bootc"
OCI_INDEX = "application/vnd.oci.image.index.v1+json"


def load_checks():
    loader = importlib.machinery.SourceFileLoader("release_checks", SCRIPT)
    module = importlib.util.module_from_spec(
        importlib.util.spec_from_loader("release_checks", loader))
    loader.exec_module(module)
    return module


checks = load_checks()


def entry(version, **extra):
    data = {"version": version, "kind": "minor", "minFrom": "v2.2.4",
            "kubernetes": "1.35.10", "crio": "1.35", "fedora": 43}
    data.update(extra)
    return data


def registry(manifests):
    """A lookup over {version: manifest} for graph_errors."""
    def lookup(image, version):
        assert image == IMAGE
        if version not in manifests:
            raise LookupError("%s:%s: not found" % (image, version))
        return manifests[version]
    return lookup


def index(digest):
    return {"mediaType": OCI_INDEX, "digest": digest, "size": 1234}


def test_a_graph_of_registry_index_digests_passes():
    doc = {"schema": 1, "image": IMAGE, "releases": [
        entry("v2.3.0", indexDigest="sha256:aaa"),
        entry("v2.4.0", indexDigest="sha256:bbb")]}
    lookup = registry({"v2.3.0": index("sha256:aaa"),
                       "v2.4.0": index("sha256:bbb")})
    assert checks.graph_errors(doc, lookup) == []


def test_a_docker_manifest_list_is_an_index_too():
    doc = {"image": IMAGE, "releases": [entry("v2.3.0", indexDigest="sha256:aaa")]}
    manifest = {"mediaType":
                "application/vnd.docker.distribution.manifest.list.v2+json",
                "digest": "sha256:aaa"}
    assert checks.graph_errors(doc, registry({"v2.3.0": manifest})) == []


def test_an_entry_with_digest_fails():
    # the graph that put v2.2.4 - v2.6.0 nodes in HOLD at STAGE on 18 Nov
    doc = {"image": IMAGE, "releases": [
        entry("v2.3.0", indexDigest="sha256:aaa", digest="sha256:aaa")]}
    errors = checks.graph_errors(doc, registry({"v2.3.0": index("sha256:aaa")}))
    assert len(errors) == 1 and "v2.3.0 has digest" in errors[0]


@pytest.mark.parametrize("manifests,extra,message", [
    ({"v2.3.0": index("sha256:new")}, {"indexDigest": "sha256:old"},
     "indexDigest is sha256:old, the registry has sha256:new"),
    ({"v2.3.0": index("sha256:aaa")}, {}, "v2.3.0 has no indexDigest"),
    ({}, {"indexDigest": "sha256:aaa"}, "cannot read %s:v2.3.0" % IMAGE),
    ({"v2.3.0": {"mediaType": "application/vnd.oci.image.manifest.v1+json",
                 "digest": "sha256:aaa"}},
     {"indexDigest": "sha256:aaa"}, "not a multi-arch index"),
])
def test_an_index_digest_that_is_not_the_registry_one_fails(manifests, extra,
                                                            message):
    doc = {"image": IMAGE, "releases": [entry("v2.3.0", **extra)]}
    errors = checks.graph_errors(doc, registry(manifests))
    assert len(errors) == 1 and message in errors[0]


@pytest.mark.parametrize("doc", [[], {"releases": [entry("v2.3.0")]},
                                 {"image": IMAGE, "releases": []}])
def test_a_graph_without_image_or_releases_fails(doc):
    assert checks.graph_errors(doc, registry({}))


def fake_docker(tmp_path, manifests):
    """A docker whose `buildx imagetools inspect REF --format ...` prints
    manifests[REF], as the real one prints {{json .Manifest}}."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (tmp_path / "registry.json").write_text(json.dumps(manifests))
    docker = bin_dir / "docker"
    docker.write_text(
        "#!%s\nimport json, sys\n"
        "ref = sys.argv[sys.argv.index('inspect') + 1]\n"
        "registry = json.load(open(%r))\n"
        "if ref not in registry:\n"
        "    sys.exit('ERROR: %%s: not found' %% ref)\n"
        "print(json.dumps(registry[ref]))\n"
        % (sys.executable, str(tmp_path / "registry.json")))
    docker.chmod(docker.stat().st_mode | stat.S_IEXEC)
    return dict(os.environ, PATH="%s%s%s" % (bin_dir, os.pathsep,
                                             os.environ["PATH"]))


def test_the_graph_command_reads_the_registry_with_docker(tmp_path):
    env = fake_docker(tmp_path, {IMAGE + ":v2.3.0": index("sha256:aaa"),
                                 IMAGE + ":v2.4.0": index("sha256:bbb")})
    path = tmp_path / "upgrade-graph.json"
    path.write_text(json.dumps({"schema": 1, "image": IMAGE, "releases": [
        entry("v2.3.0", indexDigest="sha256:aaa"),
        entry("v2.4.0", indexDigest="sha256:bbb")]}))
    proc = run("graph", str(path), env=env)
    assert proc.returncode == 0, proc.stderr
    assert "(2 releases)" in proc.stdout

    path.write_text(json.dumps({"schema": 1, "image": IMAGE, "releases": [
        entry("v2.3.0", indexDigest="sha256:aaa"),
        entry("v2.5.0", indexDigest="sha256:ccc", digest="sha256:ccc")]}))
    proc = run("graph", str(path), env=env)
    assert proc.returncode == 1
    assert "v2.5.0 has digest" in proc.stderr
    assert "cannot read %s:v2.5.0" % IMAGE in proc.stderr


def test_the_graph_command_fails_on_a_file_it_cannot_read(tmp_path):
    proc = run("graph", str(tmp_path / "missing.json"))
    assert proc.returncode == 1 and "cannot read" in proc.stderr


# --- graph: cluster patches (k4all#300) -----------------------------------------
MANIFEST = b"kind: ReleaseManifest\nspec:\n  osImage:\n    imageTag: v2.8.1\n"
MANIFEST_URL = "https://example.invalid/v2.8.1/k4all-release.yaml"


def cluster_graph(patches, releases=None):
    releases = releases or [
        entry("v2.8.0", minFrom="v2.7.8", indexDigest="sha256:aaa"),
        entry("v2.8.3", kind="patch", minFrom="v2.8.0", indexDigest="sha256:bbb")]
    return {"schema": 1, "image": IMAGE, "releases": releases,
            "clusterPatches": patches}


def cluster_patch(version="v2.8.1", image_release="v2.8.0", **extra):
    data = {"version": version, "imageRelease": image_release,
            "manifest": MANIFEST_URL,
            "manifestSha256": hashlib.sha256(MANIFEST).hexdigest(),
            "blocked": False, "notes": "n"}
    data.update(extra)
    return {key: value for key, value in data.items() if value is not None}


def assets(files):
    """A reader of manifest URLs over {url: bytes}; it notes what it read."""
    def read(url):
        read.asked.append(url)
        if url not in files:
            raise LookupError("HTTP 404")
        return files[url]
    read.asked = []
    return read


def patch_errors(patches, files=None, read=None, releases=None):
    return checks.cluster_patch_errors(
        cluster_graph(patches, releases), checks.load_tool(), files,
        read or assets({MANIFEST_URL: MANIFEST}))


def test_a_graph_from_before_cluster_patches_has_nothing_to_check():
    doc = {"image": IMAGE, "releases": [entry("v2.3.0", indexDigest="sha256:aaa")]}
    assert checks.cluster_patch_errors(doc, checks.load_tool(), read=assets({})) == []
    assert patch_errors([]) == []


@pytest.mark.parametrize("change", [
    lambda doc: doc.pop("clusterPatches"),
    lambda doc: doc.update(clusterPatches=None),
])
def test_a_graph_with_v2_8_0_has_the_list(change):
    """build-graph.py writes it from v2.8.0 on, also when it is empty: a
    graph that lost it would pass as one with nothing to check."""
    doc = cluster_graph([])
    change(doc)
    errors = checks.cluster_patch_errors(doc, checks.load_tool(), read=assets({}))
    assert errors == ["the graph lists v2.8.0 or a later release and has no "
                      "clusterPatches list: build-graph.py always writes it"]


@pytest.mark.parametrize("url", ["file:///etc/hostname", "ftp://example.invalid/x",
                                 "/etc/hostname"])
def test_a_manifest_that_is_no_http_url_is_not_read(url):
    read = assets({url: MANIFEST})
    errors = patch_errors([cluster_patch(manifest=url)], read=read)
    assert errors == ["cluster patch v2.8.1: its manifest %s is not an http(s) "
                      "URL" % url]
    assert read.asked == []


def test_a_manifest_argument_without_a_file_is_an_error_not_a_traceback(tmp_path):
    path = tmp_path / "upgrade-graph.json"
    path.write_text(json.dumps(cluster_graph([])))
    env = fake_docker(tmp_path, {IMAGE + ":v2.8.0": index("sha256:aaa"),
                                 IMAGE + ":v2.8.3": index("sha256:bbb")})
    for argument in ("v2.8.1", "v2.8.1="):
        proc = run("graph", str(path), "--manifest", argument, env=env)
        assert proc.returncode == 1 and "Traceback" not in proc.stderr
        assert "--manifest: write each one as VERSION=FILE" in proc.stderr


def test_a_cluster_patch_with_the_sha256_of_its_published_manifest_passes():
    read = assets({MANIFEST_URL: MANIFEST})
    assert patch_errors([cluster_patch()], read=read) == []
    assert read.asked == [MANIFEST_URL]


def test_a_published_manifest_that_changed_fails():
    # build-graph.py copies an older entry's sha256 from the graph before
    errors = patch_errors([cluster_patch()],
                          read=assets({MANIFEST_URL: MANIFEST + b"# again\n"}))
    assert len(errors) == 1
    assert "cluster patch v2.8.1: manifestSha256 is" in errors[0]
    assert "every node would refuse it" in errors[0]


def test_a_manifest_that_cannot_be_read_fails():
    errors = patch_errors([cluster_patch()], read=assets({}))
    assert errors == ["cluster patch v2.8.1: cannot read its manifest %s: "
                      "HTTP 404" % MANIFEST_URL]


def test_the_manifest_of_the_release_being_built_is_read_from_its_file(tmp_path):
    # its asset is uploaded after the graph is checked
    path = tmp_path / "k4all-release.yaml"
    path.write_bytes(MANIFEST)
    read = assets({})
    assert patch_errors([cluster_patch()], {"v2.8.1": str(path)}, read) == []
    assert read.asked == []
    path.write_bytes(MANIFEST + b"\n")
    errors = patch_errors([cluster_patch()], {"v2.8.1": str(path)}, read)
    assert len(errors) == 1 and "manifestSha256 is" in errors[0]
    errors = patch_errors([cluster_patch()], {"v2.8.1": str(tmp_path / "none")}, read)
    assert len(errors) == 1 and "cannot read" in errors[0]
    errors = patch_errors([cluster_patch()], {"v2.8.2": str(path)})
    assert errors == ["--manifest v2.8.2: the graph lists no such cluster patch"]


def test_a_blocked_cluster_patch_needs_no_manifest_and_none_is_read():
    read = assets({})
    assert patch_errors([cluster_patch(blocked=True, manifest=None,
                                       manifestSha256=None)], read=read) == []
    assert patch_errors([cluster_patch(blocked=True)], read=read) == []
    assert read.asked == []


@pytest.mark.parametrize("patch, message", [
    (cluster_patch(manifest=None), "cluster patch v2.8.1: it has no manifest"),
    (cluster_patch(manifestSha256=None), "it has no manifestSha256"),
    (cluster_patch(manifestSha256="sha256:abc"), "it has no manifestSha256"),
    ({"version": "v2.8.1"}, "is missing imageRelease"),
    ("v2.8.1", "a cluster patch must be an object"),
    (cluster_patch("v2.8.3"), "it is also in releases"),
    (cluster_patch(imageRelease="v2.8.9"), "its image release v2.8.9 is not in releases"),
])
def test_an_entry_a_node_would_drop_fails(patch, message):
    errors = patch_errors([patch])
    assert len(errors) == 1 and message in errors[0], errors
    assert "a node's upgrade tool does the same" in errors[0]


def test_a_cluster_patch_that_breaks_a_rule_of_the_graph_fails():
    # built on v2.8.0 although v2.8.3 came before it
    errors = patch_errors([cluster_patch("v2.8.4")],
                          read=assets({MANIFEST_URL: MANIFEST}))
    assert len(errors) == 1 and "its image release must be v2.8.3" in errors[0]


def test_the_graph_command_checks_the_cluster_patches(tmp_path, server, monkeypatch):
    monkeypatch.setitem(_Server.files, "/v2.8.1/k4all-release.yaml", MANIFEST)
    env = fake_docker(tmp_path, {IMAGE + ":v2.8.0": index("sha256:aaa"),
                                 IMAGE + ":v2.8.3": index("sha256:bbb")})
    env["no_proxy"] = "*"
    built = tmp_path / "k4all-release.yaml"
    built.write_bytes(b"kind: ReleaseManifest\n")
    path = tmp_path / "upgrade-graph.json"
    published = cluster_patch(manifest=server + "/v2.8.1/k4all-release.yaml")
    being_built = cluster_patch(
        "v2.8.2", manifest=server + "/v2.8.2/k4all-release.yaml",
        manifestSha256=hashlib.sha256(built.read_bytes()).hexdigest())
    path.write_text(json.dumps(cluster_graph([published, being_built])))
    proc = run("graph", str(path), "--manifest", "v2.8.2=%s" % built, env=env)
    assert proc.returncode == 0, proc.stderr
    assert "(2 releases)" in proc.stdout and "(2 cluster patches)" in proc.stdout
    # without its file the one being built is asked of the server: not there
    proc = run("graph", str(path), env=env)
    assert proc.returncode == 1
    assert "cluster patch v2.8.2: cannot read its manifest" in proc.stderr
    assert "HTTP 404" in proc.stderr


# --- latest -------------------------------------------------------------------
@pytest.mark.parametrize("version,tags,latest", [
    ("v2.6.1", TAGS, "true"),
    ("v2.6.2", TAGS + ["v2.6.2"], "true"),
    # 18 Nov: v2.3.0's release job finished last and took Latest from v2.6.0
    ("v2.3.0", TAGS, "false"),
    ("v2.6.0", TAGS, "false"),
    # GitHub never makes a prerelease Latest: neither the version nor a tag
    ("v2.7.0-rc1", TAGS + ["v2.7.0-rc1"], "false"),
    ("v2.6.2", TAGS + ["v2.6.2", "v2.7.0-rc1"], "true"),
    # versions compare as semver, not as strings
    ("v2.10.0", TAGS + ["v2.9.0", "v2.10.0"], "true"),
    ("v2.9.0", TAGS + ["v2.9.0", "v2.10.0"], "false"),
    # tags that are not v* release versions do not count
    ("v2.6.1", TAGS + ["image-based", "9.9.9", "headlamp-plugin-v0.1.2"], "true"),
    ("image-based", TAGS + ["image-based"], "false"),
])
def test_only_the_highest_release_becomes_latest(version, tags, latest):
    proc = run("latest", version, stdin=ls_remote(tags))
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == latest


@pytest.mark.parametrize("version, given_up, latest", [
    ("v2.6.2", ["v2.7.0"], "true"),             # the stream before is open again (k4all#413)
    ("v2.6.2", ["v2.7.0", "v2.7.1"], "true"),
    ("v2.6.2", [], "false"),
    ("v2.6.2", ["v2.7.1"], "false"),            # v2.7.0 is a good one
    ("v2.7.0", ["v2.7.0", "v2.7.1"], "false"),  # it never is Latest itself
    ("v2.7.1", ["v2.7.0"], "true"),             # releases.yaml refuses this one
])
def test_a_minor_that_was_given_up_is_no_higher_release(tmp_path, version, given_up, latest):
    (tmp_path / "releases.yaml").write_text(yaml.safe_dump({"releases": [], "givenUp": [
        {"version": tag, "date": "2027-01-08", "reason": "It loses routes.", "wasLatest": False}
        for tag in given_up]}))
    tags = TAGS + ["v2.6.2", "v2.7.0"] + ["v2.7.1"] * ("v2.7.1" in (version, *given_up))
    proc = run("latest", version, "--releases", str(tmp_path / "releases.yaml"), stdin=ls_remote(tags))
    assert (proc.returncode, proc.stdout.strip()) == (0, latest), proc.stderr


@pytest.mark.parametrize("text", ["givenUp: [v2.7.0]\n", "7\n", None])
def test_a_list_of_given_up_releases_that_cannot_be_read_says_nothing(tmp_path, text):
    if text:
        (tmp_path / "releases.yaml").write_text(text)
    proc = run("latest", "v2.6.1", "--releases", str(tmp_path / "releases.yaml"), stdin=ls_remote(TAGS))
    assert (proc.returncode, proc.stdout) == (1, "") and "cannot read which releases" in proc.stderr
    assert "Traceback" not in proc.stderr


@pytest.mark.parametrize("version,tags", [
    ("v2.8.1", []),             # git ls-remote failed: its error is all there is
    ("v2.8.1", TAGS),           # another repository, or a fork without the tag
    ("v2.6.0", ["v2.6.1"]),     # it would be false, but the list is still wrong
    ("main", TAGS),
])
def test_a_list_without_the_version_says_nothing_about_the_highest_release(version, tags):
    proc = run("latest", version, stdin=ls_remote(tags))
    assert proc.returncode == 1
    assert proc.stdout == ""    # a person looks for the word true
    assert "%s is not in the list of tags" % version in proc.stderr


# --- body ---------------------------------------------------------------------
# The release body of VERSION: bootc/upgrade/release-body.md, then
# docs/release-notes/VERSION.md. The release job published v2.6.7 without
# notes, and they were added by hand half an hour later. The body is a file
# the release step reads (body_path): the notes never pass through a
# ${{ }} expression, which a run script would execute.

def body(version, tmp_path, notes=None, env=None):
    if notes is not None:
        (tmp_path / ("%s.md" % version)).write_text(notes)
    return run("body", version, "--repository", "gpillon/k4all",
               "--notes-dir", str(tmp_path), env=env)


def test_the_body_names_the_version_and_the_repository(tmp_path):
    proc = body("v2.7.0", tmp_path, notes="")
    assert proc.returncode == 0, proc.stderr
    text = proc.stdout
    assert text.startswith("## K4All v2.7.0\n")
    assert "ghcr.io/gpillon/k4all-bootc:v2.7.0\n" in text
    assert ("https://github.com/gpillon/k4all/releases/download/v2.7.0/"
            "k4all-bridge.sh" in text)
    assert "k4all-attended-v2.7.0-x86_64.iso.zst.part-*" in text
    assert "@@" not in text


def test_the_body_ends_with_the_notes_of_the_version(tmp_path):
    notes = "### New in v2.7.0\n\n- `$(touch pwned)` and ${{ github.token }}\n"
    proc = body("v2.7.0", tmp_path, notes=notes)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.endswith("\n\n" + notes)
    assert not (tmp_path / "pwned").exists()


def test_notes_without_a_final_newline_get_one(tmp_path):
    proc = body("v2.7.0", tmp_path, notes="- Hangar")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.endswith("\n\n- Hangar\n")


def test_a_version_without_notes_gets_the_template_and_a_warning(tmp_path):
    env = dict(os.environ, GITHUB_ACTIONS="true")
    proc = body("v2.7.1", tmp_path, env=env)
    assert proc.returncode == 0, proc.stderr
    assert "## K4All v2.7.1\n" in proc.stdout
    assert proc.stderr.startswith("::warning::")
    assert "v2.7.1.md" in proc.stderr


# What it says of the ISOs: up to v2.7.7 it named only the x86_64 ones as split,
# while the aarch64 ones were split too, from v2.2.0 on.
ISO_KINDS = ("attended", "bootstrap", "control", "worker")
REASSEMBLE = "`cat <file>.iso.zst.part-* > <file>.iso.zst`"


def iso_files(split, whole=()):
    names = ["k4all-bridge.sh", "upgrade-graph.json"]
    for kind in ISO_KINDS:
        for arch in split:
            names += ["k4all-%s-v2.7.0-%s.iso.zst.part-%s" % (kind, arch, part)
                      for part in ("aa", "ab")]
        names += ["k4all-%s-v2.7.0-%s.iso.zst" % (kind, arch) for arch in whole]
    return names


def body_with_isos(tmp_path, names):
    isos = tmp_path / "isos"
    isos.mkdir()
    for name in names:
        (isos / name).touch()
    (tmp_path / "v2.7.0.md").write_text("")
    return run("body", "v2.7.0", "--repository", "gpillon/k4all",
               "--notes-dir", str(tmp_path), "--isos", str(isos))


def reassemble_line(text):
    lines = [line for line in text.splitlines() if REASSEMBLE in line]
    assert len(lines) == 1, lines
    return lines[0]


def test_the_body_says_that_every_iso_is_split(tmp_path):
    proc = body_with_isos(tmp_path, iso_files(("x86_64", "aarch64")))
    assert proc.returncode == 0, proc.stderr
    assert reassemble_line(proc.stdout) == (
        "The ISOs are split into parts (x86_64 and aarch64), "
        "reassemble them first: " + REASSEMBLE)
    assert "@@" not in proc.stdout


def test_the_body_names_the_only_architecture_that_is_split(tmp_path):
    proc = body_with_isos(tmp_path, iso_files(("x86_64",), whole=("aarch64",)))
    assert proc.returncode == 0, proc.stderr
    assert reassemble_line(proc.stdout) == (
        "The x86_64 ISOs are split into parts, reassemble them first: "
        + REASSEMBLE)


@pytest.mark.parametrize("names", [
    iso_files((), whole=("x86_64", "aarch64")),
    # one kind of an architecture is split, the others are not
    iso_files((), whole=("x86_64", "aarch64"))[:-1]
    + ["k4all-worker-v2.7.0-aarch64.iso.zst.part-aa"],
])
def test_the_body_names_no_architecture_that_is_not_all_split(tmp_path, names):
    proc = body_with_isos(tmp_path, names)
    assert proc.returncode == 0, proc.stderr
    assert reassemble_line(proc.stdout) == (
        "If an ISO is split into parts, reassemble it first: " + REASSEMBLE)


def test_the_body_without_the_isos_names_no_architecture(tmp_path):
    proc = body("v2.7.0", tmp_path, notes="")
    assert reassemble_line(proc.stdout) == (
        "If an ISO is split into parts, reassemble it first: " + REASSEMBLE)


def test_a_body_for_isos_that_cannot_be_listed_fails(tmp_path):
    proc = run("body", "v2.7.0", "--repository", "gpillon/k4all",
               "--notes-dir", str(tmp_path), "--isos", str(tmp_path / "none"))
    assert proc.returncode == 1
    assert proc.stdout == ""


def test_the_table_names_whole_and_split_isos_for_each_architecture(tmp_path):
    text = body("v2.7.0", tmp_path, notes="").stdout
    for kind in ISO_KINDS:
        for arch in ("x86_64", "aarch64"):
            assert "| `k4all-%s-*-%s.iso.zst*` |" % (kind, arch) in text


@pytest.mark.parametrize("version", ["../v2.7.0", "v2.7.0/x", "main", ""])
def test_a_body_is_made_only_for_a_version(tmp_path, version):
    proc = body(version, tmp_path)
    assert proc.returncode == 1
    assert proc.stdout == ""


def test_the_notes_dir_defaults_to_the_repo_docs():
    env = dict(os.environ, GITHUB_ACTIONS="true")
    proc = run("body", "v0.0.1", "--repository", "gpillon/k4all", env=env)
    assert proc.returncode == 0, proc.stderr
    assert os.path.join("docs", "release-notes", "v0.0.1.md") in proc.stderr


def test_every_notes_file_is_named_after_a_release_of_the_graph():
    # a misspelt file name would publish the release without its notes
    import yaml
    with open(os.path.join(REPO, "bootc", "upgrade", "releases.yaml"),
              encoding="utf-8") as fh:
        graph = yaml.safe_load(fh)
    notes = os.path.join(REPO, "docs", "release-notes")
    names = sorted(os.listdir(notes)) if os.path.isdir(notes) else []
    assert stray_notes(names, graph) == []


def stray_notes(names, graph):
    """The files of docs/release-notes that no release of ``graph`` owns: a
    release with an image, a cluster patch (k4all#300), or one that was given
    up (k4all#413), whose GitHub release stays."""
    versions = {rel["version"] for rel in graph["releases"]}
    versions |= {patch["version"] for patch in graph.get("clusterPatches") or []}
    versions |= {release["version"] for release in graph.get("givenUp") or []}
    return [name for name in names
            if name != "README.md" and (not name.endswith(".md")
                                        or name[:-len(".md")] not in versions)]


def test_a_cluster_patch_has_notes_too():
    graph = {"releases": [{"version": "v2.8.0"}],
             "clusterPatches": [{"version": "v2.8.1", "imageRelease": "v2.8.0"}]}
    names = ["README.md", "v2.8.0.md", "v2.8.1.md", "v2.8.2.md", "v2.8.1.txt"]
    assert stray_notes(names, graph) == ["v2.8.2.md", "v2.8.1.txt"]
    assert stray_notes(names, {"releases": graph["releases"]}) == [
        "v2.8.1.md", "v2.8.2.md", "v2.8.1.txt"]
    assert stray_notes(names, dict(graph, givenUp=[{"version": "v2.8.2"}])) == ["v2.8.1.txt"]


def workflow():
    import yaml
    with open(os.path.join(REPO, ".github", "workflows", "build.yaml"),
              encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def test_the_release_step_reads_the_body_from_a_file():
    steps = workflow()["jobs"]["release"]["steps"]
    by_name = {step.get("name"): step for step in steps}
    make = by_name["Release body"]
    create = by_name["Create the release as a draft"]
    assert steps.index(make) < steps.index(create)
    # made only when the release is created: a rerun keeps its body
    assert make.get("if") == "steps.published.outputs.published == 'false'"
    assert "release-checks.py body" in make["run"]
    # it says which ISOs are split from the files that are uploaded
    assert "--isos isos" in make["run"]
    assert "> release-body.md" in make["run"]
    assert create["with"]["body_path"] == "release-body.md"
    assert "body" not in create["with"]
    # the body file is not an asset of the release
    assert all(not line.strip().startswith("release-body")
               for line in create["with"]["files"].splitlines())


def test_no_run_script_expands_a_step_output_or_the_notes():
    # ${{ }} in a run script is expanded before the shell parses it: text
    # from a step output (or a file it came from) would run as shell.
    import re
    output = re.compile(r"\$\{\{[^}]*\bsteps\.")
    problems = []
    for job_name, job in workflow()["jobs"].items():
        for step in job.get("steps", []):
            script = step.get("run") or ""
            if output.search(script) or ("release-notes" in script and "${{" in script):
                problems.append((job_name, step.get("name")))
    assert problems == [], problems
    # and the check sees one
    assert output.search('echo "${{ steps.notes.outputs.notes }}"')


def test_the_iso_builder_is_pinned_by_digest():
    # A new bootc-image-builder can break every ISO (2026-12-07: its rpm
    # cannot read Fedora 45 packages). The ISO jobs and the local script run
    # the same builder, pinned by digest; it moves only on purpose.
    import re
    job = workflow()["jobs"]["build-iso"]
    pinned = job["env"]["BIB_IMAGE"]
    assert re.fullmatch(
        r"quay\.io/centos-bootc/bootc-image-builder@sha256:[0-9a-f]{64}", pinned), pinned
    build, = [s for s in job["steps"] if s.get("name", "").startswith("Build ISO")]
    assert '"${BIB_IMAGE}"' in build["run"]
    with open(os.path.join(REPO, ".github", "workflows", "build.yaml"), encoding="utf-8") as fh:
        assert "bootc-image-builder:" not in fh.read()
    with open(os.path.join(REPO, "bootc", "scripts", "build-iso.sh"), encoding="utf-8") as fh:
        script = fh.read()
    assert 'BIB_IMAGE="${BIB_IMAGE:-%s}"' % pinned in script
    assert '"${BIB_IMAGE}"' in script and "bootc-image-builder:" not in script


# --- cephcsi ------------------------------------------------------------------
CEPHCSI = "quay.io/cephcsi/cephcsi:v3.18.2"


def csi_manifest(image=CEPHCSI):
    comp = {"type": "helm", "version": "1.1.0", "chart": "ceph-csi-drivers"}
    if image is not None:
        comp["image"] = image
    return {"spec": {"components": {"ceph-csi-drivers": comp}}}


def has(*refs):
    """A lookup for cephcsi_errors over the images ``refs``."""
    def lookup(ref):
        if ref not in refs:
            raise LookupError("manifest unknown")
    return lookup


def test_both_cephcsi_builds_are_checked():
    assert checks.cephcsi_images(csi_manifest()) == [CEPHCSI, CEPHCSI + "-rocky9"]
    assert checks.cephcsi_errors(csi_manifest(), has(CEPHCSI, CEPHCSI + "-rocky9")) == []


@pytest.mark.parametrize("present,missing", [
    ((CEPHCSI,), [CEPHCSI + "-rocky9"]),
    ((CEPHCSI + "-rocky9",), [CEPHCSI]),
    ((), [CEPHCSI, CEPHCSI + "-rocky9"]),
])
def test_a_missing_cephcsi_build_fails(present, missing):
    errors = checks.cephcsi_errors(csi_manifest(), has(*present))
    assert errors == ["cannot read %s from the registry: manifest unknown" % ref
                      for ref in missing]


def test_a_manifest_without_a_cephcsi_image_passes():
    # releases before v2.7.2, and a manifest without Rook
    assert checks.cephcsi_errors(csi_manifest(None), has()) == []
    assert checks.cephcsi_errors({"spec": {"components": {}}}, has()) == []


@pytest.mark.parametrize("image", [
    CEPHCSI + "@sha256:" + "a" * 64,
    "quay.io/cephcsi/cephcsi",
    "registry.local:5000/cephcsi",
])
def test_a_cephcsi_image_without_a_tag_fails(image):
    errors = checks.cephcsi_errors(csi_manifest(image), has(image))
    assert len(errors) == 1 and "is not REPOSITORY:TAG" in errors[0]


def fake_skopeo(tmp_path, refs):
    """A skopeo whose `inspect --raw docker://REF` succeeds for ``refs``."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True)
    (tmp_path / "refs.json").write_text(json.dumps(list(refs)))
    skopeo = bin_dir / "skopeo"
    skopeo.write_text(
        "#!%s\nimport json, sys\n"
        "assert sys.argv[1:3] == ['inspect', '--raw'], sys.argv\n"
        "ref = sys.argv[3]\n"
        "assert ref.startswith('docker://'), ref\n"
        "if ref[len('docker://'):] not in json.load(open(%r)):\n"
        "    sys.exit('FATA[0000] Error parsing image name %%r: manifest unknown' %% ref)\n"
        "print('{}')\n"
        % (sys.executable, str(tmp_path / "refs.json")))
    skopeo.chmod(skopeo.stat().st_mode | stat.S_IEXEC)
    return dict(os.environ, PATH="%s%s%s" % (bin_dir, os.pathsep,
                                             os.environ["PATH"]))


def test_the_cephcsi_command_reads_the_registry_with_skopeo(tmp_path):
    import yaml
    manifest = tmp_path / "k4all-release.yaml"
    manifest.write_text(yaml.safe_dump(csi_manifest()))
    env = fake_skopeo(tmp_path, [CEPHCSI, CEPHCSI + "-rocky9"])
    proc = run("cephcsi", str(manifest), env=env)
    assert proc.returncode == 0, proc.stderr
    assert CEPHCSI + "-rocky9 are in the registry" in proc.stdout

    manifest.write_text(yaml.safe_dump(csi_manifest("quay.io/cephcsi/cephcsi:v9.9.9")))
    proc = run("cephcsi", str(manifest), env=env)
    assert proc.returncode == 1
    assert "cannot read quay.io/cephcsi/cephcsi:v9.9.9 from" in proc.stderr
    assert "cannot read quay.io/cephcsi/cephcsi:v9.9.9-rocky9 from" in proc.stderr


def test_the_cephcsi_command_reads_the_shipped_manifest_by_default(tmp_path):
    import yaml
    with open(checks.RELEASE_MANIFEST, encoding="utf-8") as fh:
        images = checks.cephcsi_images(yaml.safe_load(fh))
    assert images, "k4all-release.yaml names no cephcsi image"
    proc = run("cephcsi", env=fake_skopeo(tmp_path / "both", images))
    assert proc.returncode == 0, proc.stderr
    proc = run("cephcsi", env=fake_skopeo(tmp_path / "none", []))
    assert proc.returncode == 1


def test_the_cephcsi_command_fails_on_a_file_it_cannot_read(tmp_path):
    proc = run("cephcsi", str(tmp_path / "missing.yaml"))
    assert proc.returncode == 1 and "cannot read" in proc.stderr


def test_every_build_checks_the_cephcsi_builds_first():
    # before any image is built: the version job, which every build needs
    steps = workflow()["jobs"]["version"]["steps"]
    check, = [s for s in steps if "release-checks.py cephcsi" in (s.get("run") or "")]
    assert "if" not in check
    assert "version" in workflow()["jobs"]["build-image"]["needs"]


# --- pins ---------------------------------------------------------------------
# Every artifact the release manifest pins exists (each image for amd64 and
# arm64), and a final release pins no prerelease: a typo, a missing arm64
# image or a leftover -rc pin fails in minutes, not after the ISOs and the
# VM tests. Offline: the lookups are a fake with the methods of Network.
DIGEST = "sha256:" + "a" * 64
PLUGIN = "ghcr.io/gpillon/k4all-headlamp-plugin:0.3.1"
TOPOLVM_SIDECAR = "ghcr.io/topolvm/topolvm-with-sidecar:0.42.1@" + DIGEST
SNAPSHOTTER = "registry.k8s.io/sig-storage/snapshot-controller:v8.7.1"
MULTUS = "ghcr.io/k8snetworkplumbingwg/multus-cni:v4.3.2"
CHARTS = "https://charts.example.com"


def platform_index(*arches):
    return {"mediaType": OCI_INDEX, "manifests": [
        {"mediaType": "application/vnd.oci.image.manifest.v1+json",
         "platform": {"os": "linux", "architecture": arch}} for arch in arches]}


class Lookup:
    """What the registries and servers have: images {ref: manifest} (a
    multi-arch index of amd64 and arm64 for each ref of ``images``), charts
    {(repo, chart): [versions]}, urls. It records the images it is asked."""

    def __init__(self, images=(), charts=None, urls=(), manifests=None):
        self.images = {ref: platform_index("amd64", "arm64") for ref in images}
        self.images.update(manifests or {})
        self.charts = charts or {}
        self.urls = set(urls)
        self.asked = []

    def image(self, ref):
        self.asked.append(ref)
        if ref not in self.images:
            raise LookupError("manifest unknown")
        return self.images[ref]

    def chart_versions(self, repo, chart):
        if (repo, chart) not in self.charts:
            raise LookupError("its index.yaml has no chart %s" % chart)
        return self.charts[(repo, chart)]

    def url(self, url):
        if url not in self.urls:
            raise LookupError("HTTP 404")


def lookup_for(pins, **drop):
    """A Lookup that has each of ``pins``, as the registries name them."""
    images, charts, urls = [], {}, []
    for pin in pins:
        if pin.kind in ("image", "helm-oci"):
            name, _, digest = checks.split_image(pin.ref)
            images.append("%s@%s" % (name, digest) if digest else pin.ref)
        elif pin.kind == "helm":
            charts.setdefault((pin.ref, pin.chart), []).append(pin.version)
        else:
            urls.append(pin.ref)
    return Lookup(images=images, charts=charts, urls=urls)


def pin_manifest():
    """A release manifest with each way k4all-release.yaml pins an artifact."""
    deployment = (
        "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: snapshot-controller\n"
        "spec:\n  template:\n    spec:\n      containers:\n"
        "        - name: snapshot-controller\n          image: %s\n" % SNAPSHOTTER)
    multus_patch = json.dumps({"spec": {"template": {"spec": {
        "initContainers": [{"name": "install-multus-binary", "image": MULTUS}],
        "containers": [{"name": "kube-multus", "image": MULTUS}]}}}})
    return {"spec": {
        # the image this build makes: not a pin
        "osImage": {"repository": "ghcr.io/gpillon/k4all-bootc", "imageTag": "latest"},
        "components": {
            "calico": {"type": "manifest", "version": "v3.33.1",
                       "sources": ["https://calico.example.com/{{ version }}/crds.yaml",
                                   "https://calico.example.com/{{ version }}/operator.yaml"],
                       "upgradePath": [{"version": "v3.32.4"}],
                       "inlineManifests": ["kind: Installation\nspec: {}\n"]},
            "cilium": {"type": "helm-oci", "version": "1.20.5",
                       "repo": "quay.io/cilium/charts/cilium"},
            "cilium-cli": {"type": "binary", "version": "v0.20.3",
                           "source": "https://cli.example.com/{{ version }}/cli-linux-{{ arch }}.tar.gz",
                           "installPath": "/var/opt/k4all/bin"},
            "kube-vip": {"type": "static-pod", "version": "v1.3.1",
                         "image": "ghcr.io/kube-vip/kube-vip:{{ version }}"},
            "cert-manager": {"type": "helm", "version": "v1.21.3", "repo": CHARTS,
                             "chart": "cert-manager", "helmArgs": ["--set crds.enabled=true"],
                             "upgradePath": [{"version": "v1.20.5"}]},
            "topolvm": {"type": "helm", "version": "17.3.1", "repo": CHARTS, "chart": "topolvm",
                        "values": {"node": {"initContainers": [
                            {"name": "wait-for-lvmd", "image": TOPOLVM_SIDECAR}]}}},
            "headlamp": {"type": "helm", "version": "0.46.0", "repo": CHARTS + "/",
                         "chart": "headlamp",
                         "values": {"image": {"pullPolicy": "IfNotPresent"},
                                    "initContainers": [{"name": "k4all-plugin",
                                                        "image": PLUGIN}]}},
            "ceph-csi-drivers": {"type": "helm", "version": "1.1.0", "repo": CHARTS,
                                 "chart": "ceph-csi-drivers", "image": CEPHCSI},
            "snapshot-controller": {"type": "manifest", "version": "v8.7.1",
                                    "inlineManifests": [deployment]},
            "multus-cni": {"type": "manifest", "version": "v4.3.2",
                           "source": "https://multus.example.com/{{ version }}/ds.yml",
                           "patches": [{"target": {"kind": "DaemonSet", "name": "kube-multus-ds"},
                                        "type": "strategic", "patch": multus_patch}]},
            # removed, no sources: nothing to pin
            "kubevirt-manager": {"type": "manifest", "management": "Removed",
                                 "version": "v1.5.4"},
            "k4all-operator": {"type": "manifest", "version": "v0.7.1",
                               "versionUrl": "https://api.example.com/releases",
                               "source": "https://operator.example.com/{{ version }}/install.yaml"},
        }}}


PINNED = {
    "image": ["ghcr.io/kube-vip/kube-vip:v1.3.1", TOPOLVM_SIDECAR, PLUGIN, CEPHCSI,
              SNAPSHOTTER, MULTUS, CEPHCSI + "-rocky9", "ghcr.io/gpillon/k4all-operator:v0.7.1"],
    "helm": [("cert-manager", "v1.21.3"), ("cert-manager", "v1.20.5"), ("topolvm", "17.3.1"),
             ("headlamp", "0.46.0"), ("ceph-csi-drivers", "1.1.0")],
    "helm-oci": ["quay.io/cilium/charts/cilium:1.20.5"],
    "url": ["https://calico.example.com/v3.33.1/crds.yaml",
            "https://calico.example.com/v3.33.1/operator.yaml",
            "https://calico.example.com/v3.32.4/crds.yaml",
            "https://calico.example.com/v3.32.4/operator.yaml",
            "https://cli.example.com/v0.20.3/cli-linux-amd64.tar.gz",
            "https://cli.example.com/v0.20.3/cli-linux-arm64.tar.gz",
            "https://multus.example.com/v4.3.2/ds.yml",
            "https://operator.example.com/v0.7.1/install.yaml"],
}


def pins_of(manifest):
    pins, problems = checks.release_pins(manifest)
    assert problems == [], problems
    return pins


def problems_of(manifest, lookup=None, final=False):
    pins = pins_of(manifest)
    results = checks.check_pins(pins, lookup or lookup_for(pins), final=final)
    return [problem for _, found in results for problem in found]


def test_every_pin_is_listed_once_with_its_templates_resolved():
    pins = pins_of(pin_manifest())
    by_kind = {kind: [] for kind in PINNED}
    for pin in pins:
        by_kind[pin.kind].append((pin.chart, pin.version) if pin.kind == "helm" else pin.ref)
    assert by_kind == PINNED
    where = {pin.ref: pin.where for pin in pins if pin.kind == "image"}
    assert where[SNAPSHOTTER] == ("snapshot-controller.inlineManifests[0]"
                                  ".spec.template.spec.containers[0].image")
    assert where[MULTUS].startswith("multus-cni.patches[0].patch.spec")
    assert where[PLUGIN] == "headlamp.values.initContainers[0].image"


def test_a_manifest_whose_pins_are_all_there_passes():
    pins = pins_of(pin_manifest())
    lookup = lookup_for(pins)
    assert all(found == [] for _, found in checks.check_pins(pins, lookup, final=True))
    # skopeo refuses NAME:TAG@DIGEST: the digest is what the runtime pulls
    assert "ghcr.io/topolvm/topolvm-with-sidecar@" + DIGEST in lookup.asked
    assert TOPOLVM_SIDECAR not in lookup.asked


def test_a_missing_image_fails():
    pins = pins_of(pin_manifest())
    lookup = lookup_for(pins)
    del lookup.images[PLUGIN]
    assert problems_of(pin_manifest(), lookup) == [
        "cannot read %s: manifest unknown" % PLUGIN]


@pytest.mark.parametrize("manifest,message", [
    (platform_index("amd64"), "%s has no linux/arm64 image" % PLUGIN),
    (platform_index("arm64", "ppc64le"), "%s has no linux/amd64 image" % PLUGIN),
    ({"mediaType": "application/vnd.oci.image.manifest.v1+json", "config": {}},
     "%s is a single image (application/vnd.oci.image.manifest.v1+json), not a "
     "multi-arch index of linux/amd64 and linux/arm64" % PLUGIN),
])
def test_an_image_without_both_architectures_fails(manifest, message):
    lookup = lookup_for(pins_of(pin_manifest()))
    lookup.images[PLUGIN] = manifest
    assert problems_of(pin_manifest(), lookup) == [message]


def test_an_amd64_only_image_needs_amd64_alone():
    # KubeVirt's Velero plugin: one amd64 image upstream, listed with why
    image = "quay.io/kubevirt/kubevirt-velero-plugin:v0.9.1"
    assert "quay.io/kubevirt/kubevirt-velero-plugin" in checks.AMD64_ONLY
    pin = checks.Pin("image", image, "velero.values.initContainers[1].image", None, None)
    single = {"mediaType": "application/vnd.oci.image.manifest.v1+json", "config": {}}
    lookup = types.SimpleNamespace(image=lambda ref: single)
    assert checks.pin_problems(pin, lookup) == []
    lookup = types.SimpleNamespace(image=lambda ref: platform_index("amd64"))
    assert checks.pin_problems(pin, lookup) == []
    lookup = types.SimpleNamespace(image=lambda ref: platform_index("arm64"))
    assert checks.pin_problems(pin, lookup) == ["%s has no linux/amd64 image" % image]


def test_an_arm64_variant_and_attestations_do_not_matter():
    # quay.io/ceph/ceph names linux/arm64/v8; buildx adds unknown/unknown
    lookup = lookup_for(pins_of(pin_manifest()))
    index = platform_index("amd64", "arm64")
    index["manifests"][1]["platform"]["variant"] = "v8"
    index["manifests"].append({"platform": {"os": "unknown", "architecture": "unknown"}})
    lookup.images[PLUGIN] = index
    assert problems_of(pin_manifest(), lookup) == []


def test_a_missing_chart_version_fails():
    lookup = lookup_for(pins_of(pin_manifest()))
    lookup.charts[(CHARTS, "cert-manager")] = ["v1.21.3", "v1.19.6"]
    del lookup.charts[(CHARTS, "topolvm")]
    assert problems_of(pin_manifest(), lookup) == [
        "cert-manager v1.20.5 is not in the index.yaml of %s" % CHARTS,
        "cannot read topolvm 17.3.1 (%s): its index.yaml has no chart topolvm" % CHARTS]


def test_a_chart_version_matches_with_or_without_v():
    # Helm reads the version as a semver constraint: v1.21.3 is 1.21.3
    lookup = lookup_for(pins_of(pin_manifest()))
    lookup.charts[(CHARTS, "cert-manager")] = ["1.21.3", "1.20.5"]
    assert problems_of(pin_manifest(), lookup) == []


def test_a_missing_helm_oci_tag_fails():
    lookup = lookup_for(pins_of(pin_manifest()))
    del lookup.images["quay.io/cilium/charts/cilium:1.20.5"]
    assert problems_of(pin_manifest(), lookup) == [
        "cannot read quay.io/cilium/charts/cilium:1.20.5: manifest unknown"]


def test_a_missing_url_fails():
    lookup = lookup_for(pins_of(pin_manifest()))
    lookup.urls.discard("https://cli.example.com/v0.20.3/cli-linux-arm64.tar.gz")
    lookup.urls.discard("https://calico.example.com/v3.32.4/crds.yaml")
    assert problems_of(pin_manifest(), lookup) == [
        "cannot read https://calico.example.com/v3.32.4/crds.yaml: HTTP 404",
        "cannot read https://cli.example.com/v0.20.3/cli-linux-arm64.tar.gz: HTTP 404"]


# skopeo's message when ghcr.io refuses the anonymous token, as for an image
# that does not exist yet (Cellar's plugin before its first release).
GHCR_REFUSED = "Requesting bearer token: invalid status code from registry 403 (Forbidden)"


class Unpublished(Lookup):
    """A Lookup where the registry refuses the anonymous read of ``refused``."""

    def __init__(self, refused, **kwargs):
        super().__init__(**kwargs)
        self.refused = refused

    def image(self, ref):
        if ref == self.refused:
            self.asked.append(ref)
            raise LookupError(GHCR_REFUSED)
        return super().image(ref)


def test_a_pin_not_published_yet_says_so():
    # a console whose image and GitHub release come after the manifest pins
    # them: the check fails it, and says why in words
    manifest = pin_manifest()
    manifest["spec"]["components"]["k4all-operator"]["source"] = (
        "https://github.com/gpillon/k4all-operator/releases/download/{{ version }}/install.yaml")
    pins = pins_of(manifest)
    found = lookup_for(pins)
    lookup = Unpublished(PLUGIN, charts=found.charts,
                         urls=found.urls - {"https://github.com/gpillon/k4all-operator"
                                            "/releases/download/v0.7.1/install.yaml"})
    lookup.images = found.images
    assert problems_of(manifest, lookup) == [
        "cannot read %s: %s (no such image for an anonymous reader: not published yet, "
        "or private)" % (PLUGIN, GHCR_REFUSED),
        "cannot read https://github.com/gpillon/k4all-operator/releases/download/v0.7.1/"
        "install.yaml: HTTP 404 (no such release asset: the release is not published yet, "
        "or lacks the file)"]


def test_a_missing_pin_elsewhere_says_only_what_failed():
    # a 404 that is not a GitHub release asset, an image the registry does not
    # have: the failure as it came
    pin = checks.Pin("url", "https://github.com/x/y/raw/v1/a.yaml", "x.source", "v1", None)
    assert checks.pin_problems(pin, Lookup()) == [
        "cannot read https://github.com/x/y/raw/v1/a.yaml: HTTP 404"]
    pin = checks.Pin("image", PLUGIN, "x.image", "0.3.1", None)
    assert checks.pin_problems(pin, Lookup()) == ["cannot read %s: manifest unknown" % PLUGIN]


def rc_manifest():
    """test/v2.7.3's pins: the operator and the k4all addon at their rc."""
    manifest = pin_manifest()
    components = manifest["spec"]["components"]
    components["headlamp"]["values"]["initContainers"][0]["image"] = PLUGIN + "-rc.2"
    components["k4all-operator"]["version"] = "v0.7.1-rc.2"
    return manifest


def test_an_rc_pin_fails_only_a_final_release():
    assert problems_of(rc_manifest()) == []
    assert problems_of(rc_manifest(), final=True) == [
        "0.3.1-rc.2 is a prerelease (-rc.2)",
        "v0.7.1-rc.2 is a prerelease (-rc.2)",          # the install.yaml URL
        "v0.7.1-rc.2 is a prerelease (-rc.2)"]          # the operator image


@pytest.mark.parametrize("version", [
    "0.3.1-rc.2", "v0.7.1-rc.2", "v2.0.0-beta1", "1.2.3-alpha.0", "v1.4.0-lab.1",
    "v2.6.3-custom.1", "v0.7.1-3-gabc1234", "1.2.3rc1", "1.2.3.beta", "latest", "main"])
def test_a_prerelease_or_moving_version_is_not_final(version):
    assert checks.prerelease(version)


@pytest.mark.parametrize("version", [
    "v3.33.1", "1.20.5", "v20.2.4", "0.42.1", "42.4.3", "v1.21.3+build.1", "v8.7.1"])
def test_a_release_version_is_final(version):
    assert checks.prerelease(version) is None


def test_the_rocky9_build_is_no_prerelease():
    # upstream's tag for older CPUs, derived from the pinned one
    pins = pins_of(pin_manifest())
    rocky, = [pin for pin in pins if pin.ref == CEPHCSI + "-rocky9"]
    assert rocky.version == "v3.18.2"
    assert checks.final_problems(rocky) == []


@pytest.mark.parametrize("image,message", [
    ("ghcr.io/gpillon/k4all-headlamp-plugin", "has no tag"),
    ("ghcr.io/gpillon/k4all-headlamp-plugin:latest", "latest is a moving tag"),
    ("localhost/k4all-headlamp-plugin:0.3.1", "is a local image"),
    ("localhost:5000/k4all-headlamp-plugin:0.3.1", "is a local image"),
])
def test_a_moving_or_local_image_is_not_final(image, message):
    manifest = pin_manifest()
    manifest["spec"]["components"]["headlamp"]["values"]["initContainers"][0]["image"] = image
    assert problems_of(manifest) == []
    found = problems_of(manifest, final=True)
    assert len(found) == 1 and message in found[0], found


def test_an_image_pinned_by_digest_is_final():
    for image in ("ghcr.io/x/plugin@" + DIGEST, "ghcr.io/x/plugin:latest@" + DIGEST):
        manifest = pin_manifest()
        manifest["spec"]["components"]["headlamp"]["values"]["initContainers"][0]["image"] = image
        assert problems_of(manifest, final=True) == []


def test_a_url_on_a_moving_ref_is_not_final():
    manifest = pin_manifest()
    manifest["spec"]["components"]["multus-cni"]["source"] = (
        "https://raw.githubusercontent.com/k8snetworkplumbingwg/multus-cni/master/ds.yml")
    manifest["spec"]["components"]["calico"]["sources"] = [
        "https://github.com/projectcalico/calico/releases/latest/download/crds.yaml"]
    found = problems_of(manifest, final=True)
    assert len(found) == 2, found
    assert "follows the latest release" in found[0]
    assert "follows the branch master" in found[1]


@pytest.mark.parametrize("component,field,value,message", [
    # the operator resolves "{{ version }}" and "{{ arch }}", spaces included
    ("calico", "sources", ["https://calico.example.com/{{version}}/crds.yaml"],
     "has a template the operator does not resolve"),
    ("cilium-cli", "source", "https://cli.example.com/{{ version }}/cli-{{ os }}.tar.gz",
     "has a template the operator does not resolve"),
    ("kube-vip", "image", "ghcr.io/kube-vip/kube-vip:{{ Version }}",
     "has a template the operator does not resolve"),
    # resolved at install time from versionUrl
    ("k4all-operator", "version", "latest", "version latest is resolved at install time"),
    ("cert-manager", "version", "latest", "version latest is resolved at install time"),
    # YAML read 1.20 as a number
    ("cilium", "version", 1.2, "1.2 is not a version"),
    ("cert-manager", "version", "", "'' is not a version"),
    ("calico", "type", "kustomize", "type 'kustomize' is not one of"),
    ("cilium-cli", "source", None, "None is not a URL"),
    ("calico", "sources", ["ftp://calico.example.com/{{ version }}/crds.yaml"],
     "is not an http(s) URL"),
    ("multus-cni", "patches", [{"type": "strategic", "patch": '{"spec": ['}],
     "unreadable patch"),
    ("calico", "inlineManifests", ["kind: [unclosed"], "unreadable YAML"),
    ("headlamp", "values", {"initContainers": [{"image": "ghcr.io/x/plugin:{{ version }}"}]},
     "has a template the operator does not resolve here"),
    ("headlamp", "values", {"initContainers": [{"image": "ghcr.io/x/Plugin:0.3.1"}]},
     "is not an image reference"),
    ("headlamp", "values", {"image": {"repository": "ghcr.io/x/plugin"}},
     "the chart's default tag is not in the manifest"),
    ("headlamp", "values", {"image": {"tag": "0.3.1"}},
     "the chart's default repository is not in the manifest"),
    ("cert-manager", "helmArgs", ["--set image.tag=v1.21.3"], "sets a part of an image"),
])
def test_a_pin_that_cannot_be_resolved_fails(component, field, value, message):
    manifest = pin_manifest()
    manifest["spec"]["components"][component][field] = value
    _, problems = checks.release_pins(manifest)
    assert len(problems) == 1 and message in problems[0], problems
    assert problems[0].startswith(component)


def test_an_image_set_in_values_or_helm_args_is_a_pin():
    manifest = pin_manifest()
    components = manifest["spec"]["components"]
    components["headlamp"]["values"]["image"] = {
        "registry": "ghcr.io", "repository": "headlamp-k8s/headlamp", "tag": "v0.46.0"}
    components["cert-manager"]["helmArgs"].append(
        "--set webhook.image=quay.io/jetstack/cert-manager-webhook:v1.21.3")
    components["cert-manager"]["upgradePath"][0]["values"] = {
        "image": {"repository": "quay.io/jetstack/cert-manager-controller", "tag": "v1.20.5"}}
    refs = [pin.ref for pin in pins_of(manifest) if pin.kind == "image"]
    assert "ghcr.io/headlamp-k8s/headlamp:v0.46.0" in refs
    assert "quay.io/jetstack/cert-manager-webhook:v1.21.3" in refs
    assert "quay.io/jetstack/cert-manager-controller:v1.20.5" in refs


def test_a_manifest_without_components_fails():
    for manifest in (None, {}, {"spec": {}}, {"spec": {"components": {}}}):
        pins, problems = checks.release_pins(manifest)
        assert pins == [] and problems == [
            "spec.components: the manifest lists no component"]


def pins_command(tmp_path, manifest, *flags, lookup=None):
    import yaml
    path = tmp_path / "k4all-release.yaml"
    path.write_text(yaml.safe_dump(manifest))
    if lookup is None:
        lookup = lookup_for(pins_of(pin_manifest()))
    return checks.main(["pins", str(path)] + list(flags), lookup=lookup)


def test_the_pins_command_prints_each_pin_and_the_counts(tmp_path, capsys):
    assert pins_command(tmp_path, pin_manifest()) == 0
    out = capsys.readouterr().out
    assert ("22 pins checked (images 8, helm charts 5, helm-oci charts 1, URLs 8): "
            "each one is there\n") in out
    assert "ok   image    %s  [headlamp.values.initContainers[0].image]\n" % PLUGIN in out
    assert "ok   helm     cert-manager v1.20.5 (%s)  [cert-manager.upgradePath[0].version]" \
        % CHARTS in out

    assert pins_command(tmp_path, pin_manifest(), "--final") == 0
    assert "each one is there, and none is a prerelease" in capsys.readouterr().out


def test_the_pins_command_fails_on_a_missing_pin(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    lookup = lookup_for(pins_of(pin_manifest()))
    del lookup.images[PLUGIN]
    assert pins_command(tmp_path, pin_manifest(), lookup=lookup) == 1
    out, err = capsys.readouterr()
    assert "FAIL image    %s" % PLUGIN in out
    assert ": 1 problem\n" in out
    assert ("::error::%s: headlamp.values.initContainers[0].image: cannot read %s: "
            "manifest unknown" % (tmp_path / "k4all-release.yaml", PLUGIN)) in err


def test_the_pins_command_fails_on_an_rc_pin_only_with_final(tmp_path, capsys):
    lookup = lookup_for(pins_of(rc_manifest()))
    assert pins_command(tmp_path, rc_manifest(), lookup=lookup) == 0
    assert pins_command(tmp_path, rc_manifest(), "--final", lookup=lookup) == 1
    assert ": 3 problems\n" in capsys.readouterr().out


def test_the_pins_report_warns_and_exits_0(tmp_path, capsys, monkeypatch):
    # a pull request: the addon image of a release is published after its merge
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    lookup = lookup_for(pins_of(rc_manifest()))
    del lookup.images[PLUGIN + "-rc.2"]
    assert pins_command(tmp_path, rc_manifest(), "--report", "--final", lookup=lookup) == 0
    out, err = capsys.readouterr()
    assert ": 4 problems (report only)\n" in out
    lines = err.splitlines()
    assert len(lines) == 4 and all(line.startswith("::warning::") for line in lines)
    assert "cannot read %s-rc.2: manifest unknown" % PLUGIN in err


def test_the_pins_command_fails_on_a_pin_it_cannot_resolve(tmp_path, capsys):
    manifest = pin_manifest()
    manifest["spec"]["components"]["kube-vip"]["image"] = "ghcr.io/kube-vip/kube-vip:{{version}}"
    assert pins_command(tmp_path, manifest) == 1
    out = capsys.readouterr().out
    assert "FAIL ?        kube-vip.image: " in out
    assert "21 pins checked (images 7," in out and ": 1 problem\n" in out
    # report only: a warning
    assert pins_command(tmp_path, manifest, "--report") == 0


def test_the_pins_command_fails_on_a_file_it_cannot_read(tmp_path):
    proc = run("pins", str(tmp_path / "missing.yaml"))
    assert proc.returncode == 1 and "cannot read" in proc.stderr


def test_every_pin_of_the_shipped_manifest_resolves():
    # what the release build checks with --final, offline: each pin parses
    import yaml
    with open(checks.RELEASE_MANIFEST, encoding="utf-8") as fh:
        manifest = yaml.safe_load(fh)
    pins, problems = checks.release_pins(manifest)
    assert problems == [] and pins
    results = checks.check_pins(pins, lookup_for(pins))
    assert [found for _, found in results if found] == []


def test_the_operator_image_is_the_one_the_image_build_pulls():
    with open(os.path.join(REPO, "bootc", "Containerfile"), encoding="utf-8") as fh:
        containerfile = fh.read()
    assert '"%s:${OPERATOR_VERSION}"' % checks.OPERATOR_IMAGE in containerfile


def test_a_final_tag_build_checks_the_pins_before_the_isos():
    jobs = workflow()["jobs"]
    job = jobs["release-pins"]
    assert job["needs"] in ("version", ["version"])
    # no job-level if: a skipped job would skip the ISOs and the release of
    # every other build
    assert "if" not in job
    check, = [s for s in job["steps"] if "release-checks.py pins" in (s.get("run") or "")]
    assert "pins --final" in check["run"] and "--report" not in check["run"]
    # every build of a final tag, pushed or dispatched on the tag ref (both
    # reach the release job): test/* branches and rc tags pin rc builds on
    # purpose, and schedules and main never release
    condition = check["if"].replace(" ", "")
    for part in ("needs.version.outputs.is_tag=='true'",
                 "needs.version.outputs.prerelease=='false'"):
        assert part in condition
    assert "event_name" not in condition
    assert "||" not in condition
    for name in ("build-iso", "release"):
        assert "release-pins" in jobs[name]["needs"], name


# --- the VM test gates the release (ADR-0012) -----------------------------------
VM_TEST = "./.github/workflows/vm-test.yaml"


def vm_test_workflow():
    import yaml
    with open(os.path.join(REPO, ".github", "workflows", "vm-test.yaml"),
              encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def needs(job):
    value = job.get("needs", [])
    return [value] if isinstance(value, str) else value


# The two jobs that publish a GitHub release: of a release with an image,
# and of a cluster patch (k4all#300), which has its own VM test (the sync).
# A caller of vm-test.yaml gates the first unless it is named here.
RELEASE_JOBS = ("release", "release-cluster-patch")
RELEASE_JOB_OF = {"vm-sync": "release-cluster-patch"}
# The job behind both. What needs it tests a release that is published already,
# and gates its promotion (test_published_checks.py).
PUBLISHED = "published"


def gate_problems(build, vm_test):
    """How a VM test job that fails, is cancelled or is skipped could still
    let a release job of ``build`` run."""
    import re
    problems = []
    callers = [name for name, job in build["jobs"].items()
               if job.get("uses") == VM_TEST and PUBLISHED not in needs(job)]
    for release_name in RELEASE_JOBS:
        release = build["jobs"][release_name]
        gates = [name for name in callers
                 if RELEASE_JOB_OF.get(name, "release") == release_name]
        if not gates:
            problems.append("no job calls vm-test.yaml" if release_name == "release" else
                            "no job calls vm-test.yaml for %s" % release_name)
        for name in gates:
            if name not in needs(release):
                problems.append("%s does not need %s" % (release_name, name))
        # Without a status function in the if, GitHub adds success(): every
        # job in needs, and every job those need, must have succeeded. With
        # any of them, success() included, it adds nothing.
        if re.search(r"\b(always|failure|cancelled|success)\s*\(",
                     str(release.get("if", "")), re.I):
            problems.append("%s has a status function in its if" % release_name)
    if not set(RELEASE_JOBS) <= set(needs(build["jobs"][PUBLISHED])):
        problems.append("published does not wait for both release jobs")
    # A failure under continue-on-error counts as a success for needs.
    jobs = [("release needs", name, build["jobs"][name]) for name in callers]
    jobs += [("vm-test.yaml", name, job) for name, job in vm_test["jobs"].items()]
    for where, name, job in jobs:
        for part in [job] + job.get("steps", []):
            if part.get("continue-on-error", False) is not False:
                problems.append("%s: %s has continue-on-error" % (where, name))
    return problems


def test_every_vm_test_job_gates_the_release():
    assert gate_problems(workflow(), vm_test_workflow()) == []


def _drop_need(build, vm_test):
    build["jobs"]["release"]["needs"].remove("vm-test")


def _second_vm_test(build, vm_test):
    build["jobs"]["vm-test-lineage"] = dict(build["jobs"]["vm-test"])


def _no_vm_test(build, vm_test):
    del build["jobs"]["vm-test"]


def _release_if(prefix, job="release"):
    def change(build, vm_test):
        release = build["jobs"][job]
        release["if"] = "%s && %s" % (prefix, release["if"])
    return change


def _drop_sync_need(build, vm_test):
    build["jobs"]["release-cluster-patch"]["needs"].remove("vm-sync")


def _no_vm_sync(build, vm_test):
    del build["jobs"]["vm-sync"]


def _test_before_the_publishing(build, vm_test):
    # a VM test that only looks like one of the published files
    build["jobs"]["published-vm-test"]["needs"].remove("published")


def _published_too_early(build, vm_test):
    build["jobs"]["published"]["needs"] = ["release"]


def _job_continues(build, vm_test):
    vm_test["jobs"]["vm"]["continue-on-error"] = True


def _step_continues(build, vm_test):
    vm_test["jobs"]["vm"]["steps"][-2]["continue-on-error"] = "${{ matrix.job == 'hop' }}"


@pytest.mark.parametrize("change, problem", [
    (_drop_need, "release does not need vm-test"),
    (_second_vm_test, "release does not need vm-test-lineage"),
    (_no_vm_test, "no job calls vm-test.yaml"),
    (_test_before_the_publishing, "release does not need published-vm-test"),
    (_published_too_early, "published does not wait for both release jobs"),
    (_release_if("always()"), "release has a status function in its if"),
    (_release_if("!cancelled()"), "release has a status function in its if"),
    (_release_if("(success() || failure())"), "release has a status function in its if"),
    (_job_continues, "vm-test.yaml: vm has continue-on-error"),
    (_step_continues, "vm-test.yaml: vm has continue-on-error"),
    # the release of a cluster patch, behind its own VM test, the sync
    (_drop_sync_need, "release-cluster-patch does not need vm-sync"),
    (_no_vm_sync, "no job calls vm-test.yaml for release-cluster-patch"),
    (_release_if("!cancelled()", "release-cluster-patch"),
     "release-cluster-patch has a status function in its if"),
])
def test_a_release_that_escapes_the_vm_test_is_found(change, problem):
    build, vm_test = workflow(), vm_test_workflow()
    change(build, vm_test)
    assert gate_problems(build, vm_test) == [problem]


def vm_job(name, conclusion="success", number=1):
    return {"name": name, "conclusion": conclusion,
            "html_url": "https://github.com/o/r/actions/runs/1/job/%d" % number}


def vm_summary(*jobs):
    result = run("vm-summary", stdin=json.dumps(list(jobs)))
    assert result.returncode == 0, result.stderr
    return result.stdout


# The names of the v2.7.6 run (50343914964).
OTHER_JOBS = [vm_job("version"), vm_job("build-iso (amd64, attended)"),
              vm_job("release", None)]
GRAPH_OK = vm_job("vm-test / test graph")


def test_the_vm_summary_lists_the_tests_that_passed():
    assert vm_summary(*OTHER_JOBS, GRAPH_OK, vm_job("vm-test / fresh", number=7),
                      vm_job("vm-test / hop from v2.7.5", number=8)) == """\
### VM tests: 2 of 2 passed

| VM test | Result |
|---|---|
| [fresh](https://github.com/o/r/actions/runs/1/job/7) | passed |
| [hop from v2.7.5](https://github.com/o/r/actions/runs/1/job/8) | passed |
"""


def test_the_vm_summary_counts_no_job_that_is_no_test():
    # the name as vm-test.yaml has it (k4all#398)
    with open(os.path.join(REPO, ".github", "workflows", "vm-test.yaml"), encoding="utf-8") as fh:
        asks = yaml.safe_load(fh)["jobs"]["refused"]["name"]
    green = vm_summary(GRAPH_OK, vm_job("vm-test / fresh"), vm_job("vm-test / " + asks, "skipped"))
    assert green == vm_summary(GRAPH_OK, vm_job("vm-test / fresh"))
    red = vm_job("vm-sync / sync from v2.8.0", "failure")
    for result in ("success", "failure"):       # it says nothing about the release
        assert vm_summary(red, vm_job("vm-sync / " + asks, result)) == vm_summary(red)


def test_the_vm_summary_counts_the_sync_of_a_cluster_patch():
    """build.yaml calls vm-test.yaml as vm-sync for a cluster patch: its one
    job is the only test of the real host path, and it has no test graph."""
    assert vm_summary(*OTHER_JOBS,
                      vm_job("vm-sync / sync from v2.8.0", number=9)) == """\
### VM tests: 1 of 1 passed

| VM test | Result |
|---|---|
| [sync from v2.8.0](https://github.com/o/r/actions/runs/1/job/9) | passed |
"""
    failed = vm_summary(vm_job("vm-sync / sync from v2.8.0", "failure"))
    assert failed.startswith("### VM tests: 0 of 1 passed\n")
    assert "**failure**" in failed


def test_the_vm_summary_says_which_did_not_pass():
    text = vm_summary(GRAPH_OK, vm_job("vm-test / fresh", "failure"),
                      vm_job("vm-test / hop from v2.7.2", "cancelled"),
                      vm_job("vm-test / hop from v2.7.5"))
    assert text.startswith("### VM tests: 1 of 3 passed\n")
    results = [line.split("|")[2].strip() for line in text.splitlines()[4:]]
    assert results == ["**failure**", "**cancelled**", "passed"]


@pytest.mark.parametrize("jobs", [
    [vm_job("vm-test / test graph", "failure")],
    [vm_job("vm-test / test graph", "failure"), vm_job("vm-test / vm", "skipped")],
])
def test_the_vm_summary_without_a_test_graph_says_no_test_ran(jobs):
    text = vm_summary(*OTHER_JOBS, *jobs)
    assert text.startswith("### VM tests: none ran\n")
    assert "[test graph](https://github.com/o/r/actions/runs/1/job/1) | **failure**" in text
    assert "passed" not in text


def test_the_vm_summary_without_any_vm_job_says_no_test_ran():
    assert vm_summary(*OTHER_JOBS) == "### VM tests: none ran\n"


def test_the_vm_summary_refuses_what_is_not_a_job_list():
    result = run("vm-summary", stdin='{"message": "Not Found"}')
    assert result.returncode == 1 and "job list" in result.stderr


def test_the_run_summary_names_the_vm_tests_and_gates_nothing():
    jobs = workflow()["jobs"]
    job = jobs["vm-summary"]
    # the VM tests of a release with an image, and the sync of a cluster patch
    assert needs(job) == ["vm-test", "vm-sync"]
    # also after a red VM test: that is when it is read
    assert job["if"] == ("${{ !cancelled() && (needs.vm-test.result != 'skipped' "
                         "|| needs.vm-sync.result != 'skipped') }}")
    assert job["permissions"] == {"contents": "read", "actions": "read"}
    script = job["steps"][-1]["run"]
    assert "release-checks.py vm-summary" in script and "GITHUB_STEP_SUMMARY" in script
    # a summary that cannot be written stops no release
    assert [name for name, other in jobs.items() if "vm-summary" in needs(other)] == []


def test_the_required_check_reads_no_registry():
    # lint-and-test is main's required check: offline only
    with open(os.path.join(REPO, ".github", "workflows", "checks.yaml"), encoding="utf-8") as fh:
        assert "release-checks.py pins" not in fh.read()


def test_pull_requests_get_a_report_of_the_pins_only():
    import yaml
    with open(os.path.join(REPO, ".github", "workflows", "release-pins.yaml"),
              encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    on = doc.get("on", doc.get(True))      # YAML 1.1 reads `on` as true
    assert list(on) == ["pull_request"]
    assert doc["permissions"] == {"contents": "read"}
    runs = [step.get("run") or "" for job in doc["jobs"].values() for step in job["steps"]]
    check, = [script for script in runs if "release-checks.py pins" in script]
    assert "--report" in check


# The lookups the workflow uses, offline: a loopback HTTP server and a fake
# skopeo.
class _Server(http.server.BaseHTTPRequestHandler):
    files = {"/charts/index.yaml": (b"apiVersion: v1\nentries:\n  traefik:\n"
                                    b"    - version: 42.4.3\n    - version: v42.4.2\n"),
             "/assets/install.yaml": b"kind: List\n",
             "/assets/empty": b""}
    asked = []

    def do_HEAD(self):
        if self.path.startswith("/nohead/"):
            self.send_error(405)
        else:
            self._answer(body=False)

    def do_GET(self):
        self._answer(body=True)

    def _answer(self, body):
        self.asked.append(self.path)
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/assets/install.yaml")
            self.end_headers()
            return
        data = self.files.get(self.path.replace("/nohead/", "/", 1))
        if data is None:
            self.send_error(404)
            return
        if self.headers.get("Range") and not data:
            self.send_error(416)
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if body:
            self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setenv("no_proxy", "*")
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Server)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    _Server.asked = []
    yield "http://127.0.0.1:%d" % httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def test_the_network_lookup_reads_urls(server):
    network = checks.Network()
    for path in ("/assets/install.yaml", "/redirect", "/nohead/assets/install.yaml",
                 "/nohead/assets/empty"):
        network.url(server + path)
    with pytest.raises(LookupError, match="HTTP 404"):
        network.url(server + "/assets/missing.yaml")
    # a problem of its pin, not a traceback that names none
    with pytest.raises(LookupError, match="control characters"):
        network.url(server + "/assets/a b.yaml")


def test_the_network_lookup_reads_each_helm_index_once(server):
    network = checks.Network()
    assert network.chart_versions(server + "/charts", "traefik") == ["42.4.3", "v42.4.2"]
    assert network.chart_versions(server + "/charts/", "traefik") == ["42.4.3", "v42.4.2"]
    with pytest.raises(LookupError, match="has no chart topolvm"):
        network.chart_versions(server + "/charts", "topolvm")
    assert _Server.asked == ["/charts/index.yaml"]
    with pytest.raises(LookupError, match="HTTP 404"):
        network.chart_versions(server + "/nothing", "traefik")


def test_the_network_lookup_reads_images_with_skopeo(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    skopeo = bin_dir / "skopeo"
    skopeo.write_text(
        "#!%s\nimport json, sys\n"
        "assert sys.argv[1:5] == ['inspect', '--raw', '--no-creds', '--retry-times'], sys.argv\n"
        "ref = sys.argv[-1]\n"
        "if ref != 'docker://ghcr.io/x/plugin:0.3.1':\n"
        "    sys.exit('time=\"x\" level=fatal msg=\"Error parsing image name \\\\\"%%s\\\\\": "
        "reading manifest in ghcr.io/x/plugin: manifest unknown\"' %% ref)\n"
        "print(json.dumps(%r))\n"
        % (sys.executable, platform_index("amd64", "arm64")))
    skopeo.chmod(skopeo.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", "%s%s%s" % (bin_dir, os.pathsep, os.environ["PATH"]))
    network = checks.Network()
    assert network.image("ghcr.io/x/plugin:0.3.1") == platform_index("amd64", "arm64")
    with pytest.raises(LookupError) as exc:
        network.image("ghcr.io/x/plugin:9.9.9")
    assert str(exc.value) == "reading manifest in ghcr.io/x/plugin: manifest unknown"
