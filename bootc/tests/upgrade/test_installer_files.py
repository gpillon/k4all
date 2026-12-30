"""The files of the installer that a release publishes for a boot server (k4all#560):
bootc/upgrade/installer-files.py, and the jobs of build.yaml that use it.

No real ISO: a stand-in for xorriso copies the files out of a folder.
"""

import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys

import pytest

from conftest import REPO
from test_release_path import needs, step, workflow

SCRIPT = os.path.join(REPO, "bootc", "upgrade", "installer-files.py")
VERSION, DIGEST = "v2.8.6", "sha256:" + "a" * 64
IMAGE = "ghcr.io/gpillon/k4all-bootc"
ARCHES = ("aarch64", "x86_64")
PATHS = ("images/install.img", "images/k4all_updates.img", "images/product.img",
         "images/pxeboot/initrd.img", "images/pxeboot/vmlinuz")
TAKE, UPLOAD = "Build ISO (${{ matrix.mode }} / ${{ matrix.arch }})", "Upload the installer files"
DOWNLOAD, LIST = "Download the installer files", "List the installer files"

# xorriso -osirrox on -indev ISO -extract PATH FILE...: the ISO is a folder here. Like the
# real one, it goes on after a path that is not there, and ends red.
XORRISO = r"""#!/bin/bash
[ "$1 $2 $3" = "-osirrox on -indev" ] || exit 2
iso="$4" status=0
shift 4
while [ $# -gt 0 ]; do
    [ "$1" = -extract ] || exit 2
    cp "$iso$2" "$3" && chmod 400 "$3" || status=5
    shift 3
done
exit "$status"
"""


@pytest.fixture
def iso(tmp_path):
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "xorriso").write_text(XORRISO)
    (tmp_path / "bin" / "xorriso").chmod(0o755)
    for arch in ARCHES:
        for path in PATHS:
            file = tmp_path / arch / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("%s of %s" % (path, arch))
    return tmp_path


def run(tmp_path, *args):
    return subprocess.run(
        [sys.executable, SCRIPT, *map(str, args)], capture_output=True, text=True, check=False,
        env=dict(os.environ, PATH="%s:%s" % (tmp_path / "bin", os.environ["PATH"])))


def take(iso, arch="x86_64", release=VERSION):
    return run(iso, "take", iso / arch, "--release", release, "--arch", arch, "--out", iso / "out")


def write_list(iso, release=VERSION, digest=DIGEST):
    return run(iso, "list", iso / "out", "--release", release, "--image", IMAGE,
               "--index-digest", digest, "-o", iso / "out" / "installer-files.json")


def name_of(path, arch):
    return "k4all-installer-%s-%s-%s" % (VERSION, arch, os.path.basename(path))


def test_the_files_are_the_bytes_of_the_iso_and_the_list_says_so(iso):
    for arch in ARCHES:
        done = take(iso, arch)
        assert done.returncode == 0, done.stderr
    done = write_list(iso)
    assert done.returncode == 0, done.stderr
    found = json.loads((iso / "out" / "installer-files.json").read_text())
    files = found.pop("files")
    assert found == {"schema": 1, "release": VERSION, "image": IMAGE, "indexDigest": DIGEST}
    assert sorted((file["architecture"], file["path"]) for file in files) == \
        [(arch, path) for arch in ARCHES for path in PATHS]
    for file in files:
        data = (iso / file["architecture"] / file["path"]).read_bytes()
        assert (iso / "out" / file["name"]).read_bytes() == data
        assert file == {"name": name_of(file["path"], file["architecture"]),
                        "architecture": file["architecture"], "path": file["path"],
                        "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    assert sorted(os.listdir(iso / "out")) == \
        sorted([file["name"] for file in files] + ["installer-files.json"])


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("empty", [False, True])
def test_an_iso_without_one_of_the_files_stops_the_build(iso, path, empty):
    file = iso / "x86_64" / path
    file.unlink()
    if empty:
        file.touch()
    done = take(iso)
    assert done.returncode == 1 and path in done.stderr, done.stderr


def test_there_is_no_list_when_a_file_is_missing(iso):
    assert take(iso).returncode == 0 and take(iso, "aarch64").returncode == 0
    (iso / "out" / name_of("vmlinuz", "aarch64")).unlink()
    done = write_list(iso)
    assert done.returncode == 1 and name_of("vmlinuz", "aarch64") in done.stderr
    assert not (iso / "out" / "installer-files.json").exists()


@pytest.mark.parametrize("other", [{"release": "v2.8.7"}, {"digest": ""}, {"digest": "v2.8.6"}])
def test_there_is_no_list_for_another_release_or_without_the_digest_of_the_image(iso, other):
    assert take(iso).returncode == 0 and take(iso, "aarch64").returncode == 0
    done = write_list(iso, **other)
    assert done.returncode == 1 and "error" in done.stderr
    assert not (iso / "out" / "installer-files.json").exists()


# --- build.yaml ---------------------------------------------------------------------
def test_the_files_come_from_the_iso_that_the_vm_test_installs():
    job = workflow()["jobs"]["build-iso"]
    build = step(job, TAKE)["run"]
    # after the last change of the ISO, and before zstd deletes it
    order = [build.index(text) for text in (
        "remaster-iso.sh", 'mv "$FINAL" "$VERSIONED"', "installer-files.py take", "zstd -T0")]
    assert order == sorted(order)
    assert re.search(r'if \[ "\$MODE" = unattended-bootstrap \]; then\n\s*python3 '
                     r'bootc/upgrade/installer-files\.py take "\$VERSIONED"', build)
    upload = step(job, UPLOAD)
    assert upload["if"] == "matrix.mode == 'unattended-bootstrap'"
    # a name of its own: the VM tests take isos-bootstrap-amd64 and do not need these
    assert upload["with"]["name"] == "installer-${{ matrix.arch }}"
    assert upload["with"]["if-no-files-found"] == "error"
    assert upload["with"]["path"] == "installer/"
    assert upload["with"]["retention-days"] == step(job, "Upload ISO artifacts")["with"][
        "retention-days"]


def test_the_release_publishes_the_files_and_the_list(iso):
    job = workflow()["jobs"]["release"]
    names = [part["name"] for part in job["steps"]]
    download, made = step(job, DOWNLOAD), step(job, LIST)
    isos = step(job, "Download all ISO artifacts")
    assert download["uses"] == isos["uses"] and download["if"] == made["if"] == isos["if"]
    assert download["with"] == dict(isos["with"], pattern="installer-*")
    create = "Create the release as a draft"
    assert names.index(DOWNLOAD) < names.index(LIST) < names.index(
        "Clear what a stalled upload left in the draft") < names.index(create)
    assert "push-manifest" in needs(job)
    assert made["env"]["INDEX_DIGEST"] == "${{ needs.push-manifest.outputs.digest }}"
    assert "installer-files.py list isos" in made["run"]
    assert "-o isos/installer-files.json" in made["run"]
    patterns = step(job, create)["with"]["files"].split()
    for name in [name_of(path, arch) for path in PATHS for arch in ARCHES] + [
            "installer-files.json"]:
        assert any(fnmatch.fnmatch("isos/" + name, pattern) for pattern in patterns), name


def test_a_cluster_patch_publishes_no_file_of_the_installer():
    # its graph names the image release, whose files count
    jobs = workflow()["jobs"]
    for name in ("cluster-patch", "release-cluster-patch"):
        assert "installer" not in json.dumps(jobs[name]), name
