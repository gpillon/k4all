"""release-planner.py release-notes: the parts of the notes of a release that
the release automation cuts, and image-facts.sh, which looks up what the
images are built for."""

import json
import os
import re
import shutil
import subprocess

import pytest
import yaml

from conftest import REPO
from planner import DATA, UPGRADE, run

FIXTURES = os.path.join(DATA, "release-notes")
NEW_IMAGES = [
    "docker.io/library/redis:8.6.4",
    "ghcr.io/k8snetworkplumbingwg/multus-cni:v4.3.2",
    "quay.io/argoproj/argocd:v3.6.8",
    "quay.io/cephcsi/cephcsi:v3.18.3",
    "quay.io/cephcsi/cephcsi:v3.18.3-rocky9",
    "quay.io/cilium/cilium:v1.19.12@sha256:" + "4" * 64,
    "quay.io/cilium/cilium:v1.20.6@sha256:" + "2" * 64,
    "quay.io/kubevirt/cdi-importer:v1.67.1",
    "quay.io/kubevirt/cdi-operator:v1.67.1",
    "quay.io/kubevirt/cdi-uploadserver:v1.67.1",
]
BOTH = ["amd64", "arm64"]


class Case:
    """A copy of the fixtures, which a test may break: two release manifests,
    the policy, and the facts of what they pin."""

    def __init__(self, path):
        self.path = path

    def notes(self, mode, *args):
        return run("release-notes", mode, "--old", self.path / "old.yaml",
                   "--new", self.path / "new.yaml", "--repo", self.path / "repo", *args)

    def images(self):
        return self.notes("images", "--facts", self.path / "facts")

    def changes(self, *args):
        return self.notes("changes", "--facts", self.path / "facts", "--since", "v2.8.1", *args)

    def json(self, name, doc):
        (self.path / name).write_text(json.dumps(doc))
        return self.path / name

    def edit(self, name, component, **fields):
        path = self.path / name
        doc = yaml.safe_load(path.read_text())
        doc["spec"]["components"].setdefault(component, {}).update(fields)
        path.write_text(yaml.safe_dump(doc))


@pytest.fixture
def case(tmp_path):
    shutil.copytree(FIXTURES, tmp_path / "case")
    return Case(tmp_path / "case")


def green(proc):
    assert (proc.returncode, proc.stderr) == (0, ""), proc.stderr
    return proc.stdout


def section(text, title):
    """The text of one section, without its title."""
    [part] = [part for part in text.split("### ")[1:] if part.startswith(title + "\n")]
    return part.partition("\n")[2].strip()


# --- the new images ---------------------------------------------------------------
def test_the_new_images_are_complete_references_in_order(case):
    # the chart of ceph-csi-drivers did not move, but the image beside it did;
    # Envoy's image is the same before and after; redis has no registry
    assert green(case.images()).splitlines() == NEW_IMAGES


def test_the_plan_has_the_charts_whose_values_changed_too(case):
    # an image that only a new value turns on is new
    case.edit("new.yaml", "metallb", version="v0.16.2")
    ids = [each["id"] for each in json.loads(green(case.notes("plan")))["renders"]]
    assert "ceph-csi-drivers-new-1.1.0" not in ids and "cdi-new-v1.67.1" in ids
    case.edit("new.yaml", "ceph-csi-drivers", values={"monitoring": True})
    ids = [each["id"] for each in json.loads(green(case.notes("plan")))["renders"]]
    assert "ceph-csi-drivers-old-1.1.0" in ids and "ceph-csi-drivers-new-1.1.0" in ids
    for side, image in (("old", ""), ("new", "containers: [{image: 'quay.io/x/metrics:v1'}]")):
        directory = case.path / "facts" / ("ceph-csi-drivers-%s-1.1.0" % side)
        directory.mkdir()
        (directory / "manifests.yaml").write_text("kind: Pod\n" + image)
    assert "quay.io/x/metrics:v1" in green(case.images()).splitlines()


def test_no_pin_moved_is_said(case):
    shutil.copy(case.path / "old.yaml", case.path / "new.yaml")
    assert green(case.images()) == ""
    text = green(case.changes())
    assert section(text, "Component versions") == "No component version changes in this release."
    assert section(text, "New component images") == "This release has no new component image."


def test_the_notes_list_the_images_to_mirror_and_what_is_not_in_the_list(case):
    text = section(green(case.changes()), "New component images")
    before, images, after = text.split("```")
    assert images.split() == NEW_IMAGES
    assert "since v2.8.1" in before and "before you update" in before
    assert "skipped" in before      # the lists of the releases in between
    # what the component starts by itself is named; the version is the new one
    assert "- cilium 1.20.6: with Hubble on, also `quay.io/cilium/hubble-relay:v1.20.6`" in after
    assert "- cilium 1.19.12: with Hubble on, also" in after
    assert "metallb" not in after
    assert "Helm charts and manifests" in after and "images of Kubernetes itself" in after


def test_without_a_known_case_the_list_still_says_that_it_can_be_incomplete(case):
    path = case.path / "repo" / "bootc" / "upgrade" / "bump-policy.yaml"
    doc = yaml.safe_load(path.read_text())
    del doc["components"]["cilium"]["moreImages"]
    path.write_text(yaml.safe_dump(doc))
    after = section(green(case.changes()), "New component images").split("```")[2]
    assert "may be incomplete" in after and "- " not in after


@pytest.mark.parametrize("break_it, name", [
    (lambda facts: shutil.rmtree(facts / "cdi-new-v1.67.1"), "cdi v1.67.1"),
    (lambda facts: (facts / "cdi-new-v1.67.1" / "source-0.yaml").write_text("<html>404</html>"),
     "cdi v1.67.1"),
    (lambda facts: (facts / "cilium-new-1.20.6" / "manifests.yaml").write_text(""),
     "cilium 1.20.6"),
    (lambda facts: (facts / "cilium-new-1.20.6" / "manifests.yaml").write_text(
        "kind: Pod\ncontainers: [{image: 'quay.io/x/{{ .Values.y }}'}]"), "cilium 1.20.6"),
])
def test_what_could_not_be_read_is_a_line_in_the_notes_and_an_error(case, break_it, name):
    break_it(case.path / "facts")
    for proc in (case.changes(), case.images()):
        assert proc.returncode == 1 and "Traceback" not in proc.stderr
        assert "error: cannot read the images of %s: " % name in proc.stderr
    after = section(case.changes().stdout, "New component images").split("```")[2]
    assert "- %s: its images could not be read, so they are missing here" % name in after


def test_an_old_chart_that_cannot_be_read_is_an_error_and_no_gap(case):
    shutil.rmtree(case.path / "facts" / "cdi-old-v1.67.0")
    proc = case.changes()
    assert proc.returncode == 1 and "cannot read the images of cdi v1.67.0" in proc.stderr
    assert "could not be read" not in proc.stdout
    assert "quay.io/kubevirt/cdi-importer:v1.67.1" in proc.stdout


def test_a_manifest_that_cannot_be_read_prints_no_notes(case):
    case.edit("new.yaml", "argocd", image="not an image")
    for proc in (case.images(), case.changes()):
        assert (proc.returncode, proc.stdout) == (1, "")
        assert "argocd.image" in proc.stderr and "Traceback" not in proc.stderr
    (case.path / "new.yaml").write_text("spec: 1\n")
    for proc in (case.images(), case.changes(), case.notes("plan")):
        assert (proc.returncode, proc.stdout) == (1, "") and "Traceback" not in proc.stderr


def test_more_images_is_a_text(case):
    path = case.path / "repo" / "bootc" / "upgrade" / "bump-policy.yaml"
    doc = yaml.safe_load(path.read_text())
    doc["components"]["cilium"]["moreImages"] = ["quay.io/cilium/hubble-relay"]
    path.write_text(yaml.safe_dump(doc))
    proc = case.changes()
    assert (proc.returncode, proc.stdout) == (1, "") and "moreImages" in proc.stderr


# --- what the images are built for ---------------------------------------------------
def test_an_image_for_one_architecture_is_named(case):
    platforms = dict.fromkeys(NEW_IMAGES, BOTH + ["s390x"])
    file = case.json("platforms.json", platforms)
    text = section(green(case.changes("--platforms", file)), "New component images")
    assert "Each image has an amd64 and an arm64 build.\n" in text
    platforms[NEW_IMAGES[1]], platforms[NEW_IMAGES[2]] = ["amd64"], None
    del platforms[NEW_IMAGES[3]]
    file = case.json("platforms.json", platforms)
    text = section(green(case.changes("--platforms", file)), "New component images")
    assert "Each image has an amd64 and an arm64 build, except:" in text
    assert "- `%s`: amd64 only" % NEW_IMAGES[1] in text
    for image in NEW_IMAGES[2:4]:
        assert "- `%s`: not known, its registry could not be read" % image in text


def test_architectures_that_nobody_looked_up_are_not_claimed(case):
    assert "amd64" not in green(case.changes())


# --- the component table ----------------------------------------------------------
def test_every_component_has_from_to_and_a_link_to_upstream(case):
    table = section(green(case.changes("--upstream", case.path / "upstream.json")),
                    "Component versions")
    assert table.splitlines()[:9] == [
        "| Component | From (v2.8.1) | To | Upstream |",
        "|---|---|---|---|",
        "| cilium | `1.20.5` | `1.20.6` "
        "| [notes](https://github.com/cilium/cilium/releases/tag/v1.20.6) |",
        # upstream.json does not have it: the page with all the releases
        "| cilium (intermediate version) | `1.19.11` | `1.19.12` "
        "| [releases](https://github.com/cilium/cilium/releases) |",
        "| multus-cni | `v4.3.1` | `v4.3.2` "
        "| [releases](https://github.com/k8snetworkplumbingwg/multus-cni/releases) |",
        "| cephcsi | `v3.18.2` | `v3.18.3` | [notes](https://example.org/cephcsi/3.18.3) |",
        "| argocd | `10.20.13` (application `v3.6.7`) | `10.20.14` (application `v3.6.8`) "
        "| [notes](https://github.com/argoproj/argo-helm/releases/tag/argo-cd-10.20.14) |",
        # upstream could not be read
        "| cdi | `v1.67.0` | `v1.67.1` "
        "| [releases](https://github.com/kubevirt/containerized-data-importer/releases) |",
        "",
    ]
    assert "The other components do not change." in table
    assert "intermediate version" in table.split("|")[-1]       # and what that is


def test_a_component_that_is_new_or_gone_is_in_the_table(case):
    path = case.path / "old.yaml"
    doc = yaml.safe_load(path.read_text())
    del doc["spec"]["components"]["cdi"]
    doc["spec"]["components"]["cilium"]["upgradePath"] = [{"version": "1.18.9"}]
    path.write_text(yaml.safe_dump(doc))
    path = case.path / "new.yaml"
    doc = yaml.safe_load(path.read_text())
    del doc["spec"]["components"]["metallb"]
    path.write_text(yaml.safe_dump(doc))
    shutil.rmtree(case.path / "facts" / "cdi-old-v1.67.0")
    shutil.copytree(case.path / "facts" / "cilium-old-1.19.11",
                    case.path / "facts" / "cilium-old-1.18.9")
    table = section(green(case.changes()), "Component versions")
    assert "| cdi | new | `v1.67.1` |" in table
    assert "| metallb | `v0.16.2` | removed |" in table
    assert "| cilium (intermediate version) | new | `1.19.12` |" in table
    assert "| cilium (intermediate version) | `1.18.9` | removed |" in table


def test_a_component_that_the_policy_does_not_have_is_in_the_table_too(case):
    # else "The other components do not change" would be wrong
    case.edit("old.yaml", "gone", type="binary", version="v1.0.0", source="https://example.org/x")
    table = section(green(case.changes()), "Component versions")
    assert "| gone | `v1.0.0` | removed | none |" in table


def test_the_version_that_becomes_an_intermediate_one_is_not_a_change(case):
    # a new minor: the old version is now a step on the way, and nothing is new
    case.edit("new.yaml", "cdi", version="v1.68.0", upgradePath=[{"version": "v1.67.0"}])
    shutil.move(case.path / "facts" / "cdi-new-v1.67.1", case.path / "facts" / "cdi-new-v1.68.0")
    table = section(green(case.changes()), "Component versions")
    assert "| cdi | `v1.67.0` | `v1.68.0` |" in table
    assert "| cdi (intermediate version)" not in table


def test_the_application_is_named_only_when_it_has_a_version_of_its_own(case):
    file = case.path / "upstream.json"
    file.write_text(file.read_text().replace('"appVersion": "v3.6.', '"appVersion": "v10.20.')
                    .replace("v10.20.7", "10.20.13").replace("v10.20.8", "v10.20.14"))
    table = section(green(case.changes("--upstream", file)), "Component versions")
    assert "| argocd | `10.20.13` | `10.20.14` |" in table


def test_the_real_policy_has_a_link_for_every_component(tmp_path):
    """From nothing to the manifest of this checkout: every entry gets a row."""
    old = tmp_path / "old.yaml"
    old.write_text("spec: {components: {none: {type: binary, version: v1.0.0, "
                   "source: 'https://example.org/x'}}}\n")
    proc = run("release-notes", "changes", "--old", old, "--since", "v0.0.0", "--facts", tmp_path,
               "--new", os.path.join(REPO, "bootc/overlay/usr/local/share/k4all-release.yaml"))
    assert proc.returncode == 1 and "Traceback" not in proc.stderr      # no facts here
    rows = [line for line in section(proc.stdout, "Component versions").splitlines()
            if line.startswith("| ")][1:]
    policy = yaml.safe_load(open(os.path.join(UPGRADE, "bump-policy.yaml"), encoding="utf-8"))
    names = [name for name, entry in policy["components"].items()
             if not entry["pins"][0].startswith("ARG ")]
    linked = [row for row in rows if not row.endswith("| none |")]
    assert [row.split(" | ")[0][2:] for row in linked if "(intermediate" not in row] == names
    # not in the policy: the old manifest's own, and the one that k4all removes
    assert [row.split(" | ")[0][2:] for row in rows if row not in linked] == [
        "none", "kubevirt-manager"]
    # and every text about more images has its version filled in
    gaps = section(proc.stdout, "New component images")
    assert "{" not in gaps
    # the operators that were seen starting images that no chart names
    for name in ("calico", "cilium", "rook-ceph", "kubevirt", "k4all-operator", "cloister"):
        assert policy["components"][name]["moreImages"]
    assert re.search(r"^- kubevirt v[\d.]+: the operator starts `virt-api`", gaps, re.M)


# --- what was tested ---------------------------------------------------------------
ARM64 = "No virtual machine test ran on arm64"


def results_notes(tmp_path, results, *args):
    file = tmp_path / "results.json"
    file.write_text(json.dumps(results))
    return run("release-notes", "tests", "--results", file, *args)


def rows(proc):
    """[(test, result)] of the table."""
    lines = [line for line in green(proc).splitlines() if line.startswith("| ")]
    assert lines[0] == "| Test | Result |"
    return [tuple(line[2:-2].split(" | ")) for line in lines[1:]]


def test_each_level_has_its_result(tmp_path):
    link = "https://github.com/gpillon/k4all/actions/runs/1"
    proc = results_notes(tmp_path, [
        {"level": "lab", "name": "update from v2.8.0", "result": "passed", "link": link},
        {"level": "checks", "result": "passed"},
        {"level": "vm", "name": "update from v2.8.0", "result": "failure", "link": link},
        {"level": "vm", "name": "update from v2.8.1", "result": "passed", "link": None},
        {"level": "kind", "name": None, "result": "success", "link": link},
    ])
    assert rows(proc) == [
        ("Unit tests and static checks", "passed"),
        ("The components on a small test cluster in containers (kind)", "[passed](%s)" % link),
        ("One node in a virtual machine: update from v2.8.0", "[**not passed** (failure)](%s)" % link),
        ("One node in a virtual machine: update from v2.8.1", "passed"),
        ("Several nodes in a lab: update from v2.8.0", "[passed](%s)" % link),
    ]


@pytest.mark.parametrize("result", [None, "", "skipped"])
def test_a_missing_result_is_not_tested_and_never_left_out(tmp_path, result):
    assert [each for _, each in rows(results_notes(tmp_path, []))] == ["not tested"] * 4
    proc = results_notes(tmp_path, [{"level": "vm", "name": "update from v2.8.0", "result": result}])
    assert [each for _, each in rows(proc)] == ["not tested"] * 4
    assert ("One node in a virtual machine: update from v2.8.0", "not tested") in rows(proc)


def test_a_name_cannot_break_the_table(tmp_path):
    proc = results_notes(tmp_path, [{"level": "vm", "name": "a | b\n| c", "result": "x|y\nz"}])
    assert ("One node in a virtual machine: a / b / c", "**not passed** (x/y z)") in rows(proc)


@pytest.mark.parametrize("results, why", [
    ({}, "not a list"),
    ([{"level": "L2", "result": "passed"}], "L2"),
    ([{"result": "passed"}], "level"),
    (["vm"], "not a mapping"),
    ([{"level": "vm", "result": True}], "result"),
    ([{"level": "vm", "result": "passed", "link": "javascript:x"}], "link"),
])
def test_results_that_cannot_be_read_print_no_notes(tmp_path, results, why):
    proc = results_notes(tmp_path, results)
    assert (proc.returncode, proc.stdout) == (1, "")
    assert why in proc.stderr and "Traceback" not in proc.stderr


def test_arm64_without_a_vm_test_is_said_when_the_release_has_arm64(tmp_path):
    def said(platforms=None, assets=None):
        args = []
        if platforms is not None:
            (tmp_path / "platforms.json").write_text(json.dumps(platforms))
            args += ["--platforms", tmp_path / "platforms.json"]
        if assets is not None:
            (tmp_path / "assets").write_text("\n".join(assets))
            args += ["--assets", tmp_path / "assets"]
        return ARM64 in green(results_notes(tmp_path, [], *args))

    iso = "k4all-bootstrap-v2.8.2-%s.iso.zst"
    assert said(platforms={"a/b:1": BOTH})
    assert not said(platforms={"a/b:1": ["amd64"]})
    assert not said(platforms={}, assets=["k4all-release.yaml"])
    assert said(platforms={"a/b:1": ["amd64"]}, assets=[iso % "x86_64", iso % "aarch64"])
    assert said(assets=[(iso % "aarch64") + ".part-aa"])
    assert not said(assets=[iso % "x86_64"])
    # nobody knows: then it is said
    assert said() and said(platforms={"a/b:1": None})


# --- the words ------------------------------------------------------------------------
def test_the_notes_have_no_words_of_our_internals(case, tmp_path):
    text = green(case.changes("--upstream", case.path / "upstream.json",
                              "--platforms", case.json("platforms.json", {NEW_IMAGES[0]: BOTH})))
    text += green(results_notes(tmp_path, []))
    for word in ("planner", "candidate", "L1", "L2", "L3", "L4", "upgradePath", "bump", "pin "):
        assert word not in text


# --- image-facts.sh --------------------------------------------------------------------
SKOPEO = """#!/bin/bash
echo "$*" >> "$LOG"
case "$*" in
  *--raw*docker://quay.io/x/index:v1) echo '{"manifests": [
     {"platform": {"os": "linux", "architecture": "arm64", "variant": "v8"}},
     {"platform": {"os": "linux", "architecture": "amd64"}},
     {"platform": {"os": "windows", "architecture": "s390x"}},
     {"platform": {"os": "unknown", "architecture": "unknown"}}]}';;
  *--raw*docker://quay.io/x/pinned@sha256:*) echo '{"manifests": [
     {"platform": {"os": "linux", "architecture": "amd64"}}]}';;
  *--raw*docker://quay.io/x/single:v1) echo '{"config": {}}';;
  *--config*docker://quay.io/x/single:v1) echo '{"os": "linux", "architecture": "amd64"}';;
  *) echo "manifest unknown" >&2; exit 1;;
esac
"""


def test_image_facts_looks_up_the_architectures(tmp_path):
    tool = tmp_path / "bin" / "skopeo"
    tool.parent.mkdir()
    tool.write_text(SKOPEO)
    tool.chmod(0o755)
    digest = "@sha256:" + "a" * 64
    images = ["quay.io/x/index:v1", "quay.io/x/pinned:v1" + digest, "quay.io/x/single:v1",
              "quay.io/x/gone:v1"]
    proc = subprocess.run(
        ["bash", os.path.join(UPGRADE, "image-facts.sh")], input="\n".join(images) + "\n",
        env=dict(os.environ, PATH="%s:%s" % (tool.parent, os.environ["PATH"]),
                 LOG=str(tmp_path / "log")),
        capture_output=True, text=True, check=False)
    assert json.loads(proc.stdout) == {images[0]: BOTH, images[1]: ["amd64"],
                                       images[2]: ["amd64"], images[3]: None}
    assert proc.returncode == 1 and "quay.io/x/gone:v1" in proc.stderr
    # as a node asks: with nobody's password. skopeo refuses NAME:TAG@DIGEST
    asked = (tmp_path / "log").read_text().splitlines()
    assert all("--no-creds" in line for line in asked)
    assert any(line.endswith("docker://quay.io/x/pinned" + digest) for line in asked)


def test_image_facts_without_an_image_is_an_empty_answer():
    proc = subprocess.run(["bash", os.path.join(UPGRADE, "image-facts.sh")], input="",
                          capture_output=True, text=True, check=False)
    assert (proc.returncode, json.loads(proc.stdout)) == (0, {})
