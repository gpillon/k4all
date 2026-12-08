"""bootc/upgrade/release-checks.py: the guards of the release workflow."""

import importlib.machinery
import importlib.util
import json
import os
import stat
import subprocess
import sys

import pytest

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
    ("main", TAGS, "false"),
])
def test_only_the_highest_release_becomes_latest(version, tags, latest):
    proc = run("latest", version, stdin=ls_remote(tags))
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == latest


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
        versions = {rel["version"] for rel in yaml.safe_load(fh)["releases"]}
    notes = os.path.join(REPO, "docs", "release-notes")
    names = sorted(os.listdir(notes)) if os.path.isdir(notes) else []
    stray = [name for name in names
             if name != "README.md" and (not name.endswith(".md")
                                         or name[:-len(".md")] not in versions)]
    assert stray == [], stray


def workflow():
    import yaml
    with open(os.path.join(REPO, ".github", "workflows", "build.yaml"),
              encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def test_the_release_step_reads_the_body_from_a_file():
    steps = workflow()["jobs"]["release"]["steps"]
    by_name = {step.get("name"): step for step in steps}
    make = by_name["Release body"]
    create = by_name["Create GitHub Release"]
    assert steps.index(make) < steps.index(create)
    # made only when the release is created: a rerun keeps its body
    assert make.get("if") == "steps.published.outputs.published == 'false'"
    assert "release-checks.py body" in make["run"]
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
