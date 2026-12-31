"""release-planner.py release-notes: the parts of the notes of a release that
the release automation cuts, and image-facts.sh, which looks up what the
images are built for."""

import functools
import json
import os
import re
import shutil
import subprocess

import pytest
import yaml

from conftest import HANG, REPO
from planner import DATA, UPGRADE, run
from release_planner import rehearsal_pins
from test_graph import missing_tag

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

    def policy(self, name, **fields):
        path = self.path / "repo" / "bootc" / "upgrade" / "bump-policy.yaml"
        doc = yaml.safe_load(path.read_text())
        entry = doc["components"].setdefault(name, {})
        entry.update(fields)
        doc["components"][name] = {key: value for key, value in entry.items() if value is not None}
        path.write_text(yaml.safe_dump(doc, sort_keys=False))

    def container(self, render, container):
        """One more container in the DaemonSet of Multus of a render."""
        path = self.path / "facts" / render / "source-0.yaml"
        path.write_text(path.read_text() + "        - %s\n" % container)


@pytest.fixture
def case(tmp_path):
    shutil.copytree(FIXTURES, tmp_path / "case", ignore=shutil.ignore_patterns("real"))
    return Case(tmp_path / "case")


def green(proc):
    assert proc.returncode == 0 and "error" not in proc.stderr, proc.stderr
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
    assert section(text, "New component images") == "\n\n".join([
        "This release has no new component image.", KUBERNETES])


KUBERNETES = ("The images of Kubernetes itself are not named here: they change only in a release "
              "with a new OS image.")
DOWNLOADS = ("The update also downloads the Helm charts and manifests of the components that "
             "change, from the sites of their projects.")


def only(case, *names):
    """Only these components change."""
    old, new = [yaml.safe_load((case.path / name).read_text()) for name in ("old.yaml", "new.yaml")]
    for name in names:
        old["spec"]["components"][name] = new["spec"]["components"][name]
    (case.path / "new.yaml").write_text(yaml.safe_dump(old))


def test_without_a_new_image_the_section_does_not_speak_of_a_list(case):
    only(case, "cdi")
    facts = case.path / "facts" / "cdi-new-v1.67.1" / "source-0.yaml"
    facts.write_text("kind: CustomResourceDefinition\n")
    assert section(green(case.changes()), "New component images") == "\n\n".join(
        ["This release has no new component image.", DOWNLOADS, KUBERNETES])
    case.policy("cdi", moreImages={"1.67": "also `example.org/x:v{version}`"})
    assert section(green(case.changes()), "New component images") == "\n\n".join([
        "The Helm charts and manifests of the components name no new image. But look at these "
        "components:", "- cdi v1.67.1: also `example.org/x:v1.67.1`", DOWNLOADS, KUBERNETES])
    shutil.rmtree(facts.parent)
    assert "- cdi v1.67.1: its images could not be read" in case.changes().stdout


def test_the_notes_list_the_images_to_mirror_and_what_is_not_in_the_list(case):
    text = section(green(case.changes()), "New component images")
    before, images, after = text.split("```")
    assert images.split() == NEW_IMAGES
    assert "since v2.8.1" in before and "before you update" in before
    assert "skipped" in before      # the lists of the releases in between
    # what the component starts by itself is named, for each minor
    assert "- cilium 1.20.6: with Hubble on, also `quay.io/cilium/hubble-relay:v1.20.6`\n" in after
    assert "- cilium 1.19.12: with Hubble on, also `quay.io/cilium/hubble-old:v1.19.12`\n" in after
    assert "metallb" not in after
    assert after.rstrip().endswith(DOWNLOADS + "\n\n" + KUBERNETES)


def test_without_a_known_case_the_list_still_says_that_it_can_be_incomplete(case):
    case.policy("cilium", moreImages=None)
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


@pytest.mark.parametrize("texts", [
    {"1.20": "a text"},                             # the step to 1.19 has none
    {"1.20": "a text", "1.19.11": "of the step before"},
    {"1.20": "a text", "1.1": "of another minor"},
])
def test_a_version_without_a_text_is_a_line_and_an_error(case, texts):
    """What a component starts by itself changes with its version: the text of
    another minor names images that do not exist."""
    case.policy("cilium", moreImages=texts)
    key = "1.19.12" if "1.19.11" in texts else "1.19"       # as the others are
    for proc in (case.changes(), case.images()):
        assert proc.returncode == 1 and "Traceback" not in proc.stderr
        # the component, the key and the file come first: pytest cuts long lines
        assert ('error: cilium 1.19.12: add "%s" to moreImages of cilium in '
                'bootc/upgrade/bump-policy.yaml' % key) in proc.stderr
        assert "cilium 1.20.6" not in proc.stderr
    after = section(case.changes().stdout, "New component images").split("```")[2]
    assert "- cilium 1.19.12: it starts more images, and nobody looked up which ones" in after
    assert "- cilium 1.20.6: a text" in after


def test_the_text_of_one_version_wins_over_the_text_of_its_minor(case):
    case.policy("cilium", moreImages={
        "1.20": "minor", "1.20.6": "{version}", "1.20.5": "other", "1.19": "minor"})
    text = green(case.changes())
    assert "- cilium 1.20.6: 1.20.6\n" in text and "- cilium 1.19.12: minor\n" in text


def test_the_version_in_a_text_has_no_v(case):
    case.policy("multus-cni", moreImages={"4.3": "also `example.org/x:v{version}`"})
    assert "- multus-cni v4.3.2: also `example.org/x:v4.3.2`\n" in green(case.changes())


@pytest.mark.parametrize("texts", [
    "a text", ["quay.io/cilium/hubble-relay"], {}, {"1.20": 1}, {"v1.20": "a text"},
    {1.2: "a text"},        # 1.20 without quotes
])
def test_more_images_is_a_text_for_each_minor_or_version(case, texts):
    case.policy("cilium", moreImages=texts)
    proc = case.changes()
    assert (proc.returncode, proc.stdout) == (1, "") and "Traceback" not in proc.stderr
    assert "cilium: moreImages" in proc.stderr


@pytest.mark.parametrize("policy, argument, missing", [
    # the manifest names the images that the component starts by itself
    ({"imageArgs": ["--uploader"]}, None, False),
    ({"imageArgs": ["--uploader"], "moreImages": {"1.66": "of an older version"}}, None, False),
    ({"imageArgs": ["--uploader", "--helper"]}, "--helper=busybox:1.37", False),
    ({"imageArgs": ["--uploader", "--helper"]}, "--helper\", \"busybox:1.37", False),
    # it does not, or not all of them
    ({"imageArgs": ["--helper"]}, None, True),
    ({"imageArgs": ["--uploader", "--helper"]}, None, True),
    ({"imageArgs": ["--uploader", "--helper"]}, "--helper=", True),
    ({"imageArgs": ["--uploader", "--helper"]}, "--helper", True),
    ({"imageArgs": ["--uploader", "--helper"]}, "--helper-image=busybox:1.37", True),
    ({"imageArgs": ["--helper"], "moreImages": {"1.66": "of an older version"}}, None, True),
    # then a text does
    ({"imageArgs": ["--helper"], "moreImages": {"1.67.1": "a text"}}, None, False),
])
def test_a_manifest_that_names_its_images_in_arguments_needs_no_text(case, policy, argument,
                                                                      missing):
    case.policy("cdi", **policy)
    if argument:
        file = case.path / "facts" / "cdi-new-v1.67.1" / "source-0.yaml"
        file.write_text(file.read_text().replace('args: ["', 'args: ["%s", "' % argument))
    for proc in (case.changes(), case.images()):
        assert proc.returncode == int(missing), proc.stderr
        assert ('cdi v1.67.1: add "1.67.1" to moreImages of cdi in ' in proc.stderr) == missing
    text = case.changes().stdout
    assert ("- cdi v1.67.1: it starts more images, and nobody looked up which ones" in text
            ) == missing
    assert ("- cdi v1.67.1: a text" in text) == ("1.67.1" in str(policy))
    assert ("docker.io/library/busybox:1.37\n" in text) == (
        argument is not None and argument.startswith("--helper") and not missing)


def test_a_manifest_that_was_not_read_is_not_said_to_name_no_images(case):
    case.policy("cdi", imageArgs=["--uploader"])
    shutil.rmtree(case.path / "facts" / "cdi-new-v1.67.1")
    stderr = case.images().stderr
    assert "cannot read the images of cdi v1.67.1" in stderr and "moreImages" not in stderr
    # with a text for other versions somebody has to look
    case.policy("cdi", moreImages={"1.66": "a text"})
    assert "cdi v1.67.1: add " in case.images().stderr


@pytest.mark.parametrize("value", ["--uploader", [], ["uploader"], ["--uploader="], [1]])
def test_image_args_is_a_list_of_arguments(case, value):
    case.policy("cdi", imageArgs=value)
    proc = case.changes()
    assert (proc.returncode, proc.stdout) == (1, "") and "cdi: imageArgs" in proc.stderr


# --- k4all's patches and the images ------------------------------------------------------
MULTUS = "ghcr.io/k8snetworkplumbingwg/multus-cni:"


def test_a_patch_stands_for_the_container_that_it_names_only(case):
    case.container("multus-cni-new-v4.3.2", '{name: debug, image: "%sv4.3.2-debug"}' % MULTUS)
    case.container("multus-cni-old-v4.3.1", '{name: debug, image: "%sv4.3.1-debug"}' % MULTUS)
    images = green(case.images()).splitlines()
    assert MULTUS + "v4.3.2-debug" in images and MULTUS + "snapshot" not in images


def test_a_patch_is_for_the_object_that_it_names(case):
    file = case.path / "facts" / "multus-cni-new-v4.3.2" / "source-0.yaml"
    text = file.read_text()
    others = (("name: kube-multus-ds", "name: other"), ("kind: DaemonSet", "kind: Deployment"))
    for i, (old, new) in enumerate(others):
        assert old in text
        file.write_text(text + "---\n" + text.replace(old, new).replace(
            ":snapshot", ":other-%d" % i))
        assert MULTUS + "other-%d" % i in green(case.images()).splitlines()


def test_a_patch_finds_its_object_in_a_list_too(case):
    file = case.path / "facts" / "multus-cni-new-v4.3.2" / "source-0.yaml"
    doc = yaml.safe_load(file.read_text())
    crd = {"kind": "CustomResourceDefinition", "spec": {"image": "quay.io/x/not-of-a-pod:v1"}}
    file.write_text(yaml.safe_dump({"kind": "List", "items": [doc, crd]}))
    assert green(case.images()).splitlines() == NEW_IMAGES


def test_a_patch_can_have_lists_without_names(case):
    """As k4all's patch for virt-operator and KubeVirt's own manifest have."""
    affinity = {"nodeAffinity": {"preferredDuringSchedulingIgnoredDuringExecution": [
        {"weight": 100, "preference": {"matchExpressions": [{"key": "a", "operator": "Exists"}]}}]}}
    for name, version in (("old.yaml", "v4.3.1"), ("new.yaml", "v4.3.2")):
        case.edit(name, "multus-cni", patches=[{
            "target": {"kind": "DaemonSet", "name": "kube-multus-ds"}, "type": "strategic",
            "patch": json.dumps({"spec": {"template": {"spec": {
                "affinity": affinity, "tolerations": [{"operator": "Exists"}],
                "containers": [{"name": "kube-multus", "image": MULTUS + version}]}}}})}])
    file = case.path / "facts" / "multus-cni-new-v4.3.2" / "source-0.yaml"
    doc = yaml.safe_load(file.read_text())
    doc["spec"]["template"]["spec"].update(affinity=affinity, tolerations=[{"key": "x"}])
    file.write_text(yaml.safe_dump(doc))
    assert [image for image in green(case.images()).splitlines() if image.startswith(MULTUS)] == [
        MULTUS + "v4.3.2"]


def test_a_patch_that_goes_away_at_the_same_version_brings_upstreams_image(case):
    shutil.copy(case.path / "old.yaml", case.path / "new.yaml")
    case.edit("new.yaml", "multus-cni", patches=[])
    ids = [each["id"] for each in json.loads(green(case.notes("plan")))["renders"]]
    assert ids == ["multus-cni-old-v4.3.1", "multus-cni-new-v4.3.1"]
    shutil.copytree(case.path / "facts" / "multus-cni-old-v4.3.1",
                    case.path / "facts" / "multus-cni-new-v4.3.1")
    assert green(case.images()).splitlines() == [MULTUS + "snapshot"]


def test_a_patch_of_a_chart_counts_too(case):
    shutil.copy(case.path / "old.yaml", case.path / "new.yaml")
    case.edit("old.yaml", "argocd", patches=[{
        "target": {"kind": "Deployment", "name": "argocd-server"}, "type": "strategic",
        "patch": json.dumps({"spec": {"template": {"spec": {"containers": [
            {"name": "redis", "image": "redis:8.0.0"}]}}}})}])
    shutil.copytree(case.path / "facts" / "argocd-old-10.20.13",
                    case.path / "facts" / "argocd-new-10.20.13")
    assert green(case.images()).splitlines() == ["docker.io/library/redis:8.6.3"]


def test_a_new_component_does_not_bring_the_image_that_a_patch_replaces(case):
    path = case.path / "old.yaml"
    doc = yaml.safe_load(path.read_text())
    del doc["spec"]["components"]["multus-cni"]
    path.write_text(yaml.safe_dump(doc))
    assert [image for image in green(case.images()).splitlines() if image.startswith(MULTUS)] == [
        MULTUS + "v4.3.2"]


def test_the_plan_of_chart_pins_has_no_patches(case):
    assert "patches" not in green(case.notes("plan"))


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


def test_a_pin_that_moves_without_the_first_one_of_its_entry_is_a_change(case):
    case.policy("hangar", source="github:kalik1/hangar",
                pins=["hangar.version", "hangar-guest-bridge.version", "ghcr.io/kalik1/plugin"])
    for name, version in (("old.yaml", "v0.3.1"), ("new.yaml", "v0.3.2")):
        case.edit(name, "hangar", type="binary", version="v0.3.1", source="https://example.org/x",
                  image="ghcr.io/kalik1/plugin:0.3.1")
        case.edit(name, "hangar-guest-bridge", type="binary", version=version,
                  source="https://example.org/x")
    table = section(green(case.changes()), "Component versions")
    assert "| hangar | `v0.3.1` | `v0.3.1, v0.3.2` |" in table


def test_a_component_that_k4all_removes_at_the_same_version_is_removed(case):
    case.edit("new.yaml", "metallb", management="Removed")
    text = green(case.changes())
    assert "| metallb | `v0.16.2` | removed |" in section(text, "Component versions")
    assert "- metallb" not in text


def test_a_link_of_upstream_is_a_web_address(case):
    file = case.path / "upstream.json"
    file.write_text(file.read_text().replace("https://github.com/cilium/cilium/releases/tag/",
                                             "javascript:alert"))
    table = section(green(case.changes("--upstream", file)), "Component versions")
    assert "javascript" not in table
    assert "| `1.20.6` | [releases](https://github.com/cilium/cilium/releases) |" in table


def test_only_the_sources_of_what_moved_are_fetched(case):
    wanted = json.loads(green(case.notes("sources")))["sources"]
    # each that `changes` reads, and no other one
    empty = case.changes("--upstream", case.json("empty.json", {"sources": {}})).stderr
    asked = {line.partition(": not fetched")[0].rpartition(" ")[2] for line in empty.splitlines()
             if ": not fetched" in line}
    assert asked and set(wanted) == asked
    assert "github:metallb/metallb" not in wanted
    # with the new versions, as bump-sources writes them: the fetcher stops at the last one
    assert wanted["github:k8snetworkplumbingwg/multus-cni"] == [bare(case, "multus-cni")]
    assert all(versions and not re.match(r"v\d", version)
               for versions in wanted.values() for version in versions)


def bare(case, component):
    doc = yaml.safe_load((case.path / "new.yaml").read_text())
    return doc["spec"]["components"][component]["version"].removeprefix("v")


def test_an_upstream_file_of_another_kind_is_named(case):
    proc = case.changes("--upstream", case.json("other.json", {"versions": []}))
    assert (proc.returncode, proc.stdout) == (1, "")
    assert "other.json has no `sources`" in proc.stderr and "Traceback" not in proc.stderr


def test_what_upstream_did_not_tell_is_a_warning(case):
    assert "warning: " in case.changes().stderr and "--upstream" in case.changes().stderr
    proc = case.changes("--upstream", case.path / "upstream.json")
    warnings = proc.stderr.splitlines()
    assert proc.returncode == 0 and all(line.startswith("warning: ") for line in warnings)
    assert [line for line in warnings if "containerized-data-importer: HTTP 502" in line]
    assert [line for line in warnings if "multus-cni: not fetched" in line]
    # Cilium's is there, and nobody asked for the one of MetalLB, which stays
    assert "cilium" not in proc.stderr and "metallb" not in proc.stderr


def released_manifest(tmp_path):
    """The manifest of this checkout. The test build of a rehearsal counts as the final
    version that it tests."""
    file = tmp_path / "released.yaml"
    file.write_text(rehearsal_pins.released_manifest(REPO), encoding="utf-8")
    return file


def test_the_real_policy_has_a_link_for_every_component(tmp_path):
    """From nothing to the manifest of this checkout: every entry gets a row."""
    old = tmp_path / "old.yaml"
    old.write_text("spec: {components: {none: {type: binary, version: v1.0.0, "
                   "source: 'https://example.org/x'}}}\n")
    proc = run("release-notes", "changes", "--old", old, "--since", "v0.0.0", "--facts", tmp_path,
               "--new", released_manifest(tmp_path))
    assert proc.returncode == 1 and "Traceback" not in proc.stderr      # no facts here
    rows = [line for line in section(proc.stdout, "Component versions").splitlines()
            if line.startswith("| ")][1:]
    policy = yaml.safe_load(open(os.path.join(UPGRADE, "bump-policy.yaml"), encoding="utf-8"))
    names = [name for name, entry in policy["components"].items()
             if not entry["pins"][0].startswith("ARG ")]
    linked = [row for row in rows if not row.endswith("| none |")]
    assert [row.split(" | ")[0][2:] for row in linked if "(intermediate" not in row] == names
    # not in the policy: the old manifest's own. kubevirt-manager is `Removed`
    assert [row.split(" | ")[0][2:] for row in rows if row not in linked] == ["none"]


def test_every_pinned_version_has_its_text_in_more_images(tmp_path):
    """Red here: the release manifest pins a new version, and nobody looked up
    which images its operator starts by itself. The failure says what to add to
    bump-policy.yaml: a text for the minor, or for this one version where the
    other texts are for one version. For the test build of a rehearsal nobody has
    to: its images can still change, and the release pins the published version."""
    old = tmp_path / "old.yaml"
    old.write_text("spec: {components: {none: {type: binary, version: v1.0.0, "
                   "source: 'https://example.org/x'}}}\n")
    manifest = released_manifest(tmp_path)
    proc = run("release-notes", "changes", "--old", old, "--since", "v0.0.0", "--facts", tmp_path,
               "--new", manifest)
    tested = tuple("%s %s: " % (build.component, rehearsal_pins.final_version(
        REPO, build.component, build.version)) for build in rehearsal_pins.load(REPO))
    missing = [line.partition(": ")[2] for line in proc.stderr.splitlines()
               if "moreImages" in line]
    missing = [line for line in missing if not line.startswith(tested)]
    if missing:
        pytest.fail("\n".join(missing), pytrace=False)
    gaps = [line for line in section(proc.stdout, "New component images").splitlines()
            if line.startswith("- ") and "could not be read" not in line]
    assert not [line for line in gaps if "{" in line
                or "nobody looked up" in line and not line[len("- "):].startswith(tested)]

    policy = yaml.safe_load(open(os.path.join(UPGRADE, "bump-policy.yaml"), encoding="utf-8"))
    components = yaml.safe_load(open(manifest, encoding="utf-8"))["spec"]["components"]
    # the operators that were seen starting images that no chart names
    for name in ("calico", "cilium", "rook-ceph", "kubevirt", "k4all-operator", "cloister"):
        entry = policy["components"][name]
        if "moreImages" not in entry:
            assert entry["imageArgs"]       # its own manifest names them
            continue
        pinned = [each["version"] for each in [components[name]]
                  + (components[name].get("upgradePath") or [])]
        assert [version for version in pinned
                if not [line for line in gaps if line.startswith("- %s %s: " % (name, version))]] == []


# --- the real releases ---------------------------------------------------------------------
# real/RELEASE.yaml: what the real charts and manifests gave for the release.
#   newImages  the images that are new since the release before
#   renders    {COMPONENT-VERSION: its objects}, where they are not the same as in
#              an earlier file: chart-facts.sh's output for `release-notes plan`,
#              but only the objects that name an image, and without what cannot
#              name one (labels, probes, volumes, ...)
# The manifests before v2.4.0 pin `latest`, so nobody can say what they bring.
REAL = os.path.join(FIXTURES, "real")


def number(release):
    return [int(part) for part in release[1:].split(".")]


REAL_RELEASES = sorted((name[:-len(".yaml")] for name in os.listdir(REAL)), key=number)


@functools.lru_cache(maxsize=None)
def real_facts(release):
    with open(os.path.join(REAL, release + ".yaml"), encoding="utf-8") as fh:
        return yaml.load(fh, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))


def shipped_manifest(release, path):
    """The release manifest as the release shipped it, from its tag."""
    proc = subprocess.run(
        ["git", "-C", REPO, "show",
         release + ":bootc/overlay/usr/local/share/k4all-release.yaml"],
        capture_output=True, check=False)
    if proc.returncode:
        missing_tag(release)
    file = path / (release + ".yaml")
    file.write_bytes(proc.stdout)
    return file


def test_the_real_releases_have_no_gap():
    with open(os.path.join(UPGRADE, "releases.yaml"), encoding="utf-8") as fh:
        graph = yaml.safe_load(fh)
    listed = sorted((entry["version"] for entry in graph["releases"] + graph["clusterPatches"]
                     if "-" not in entry["version"]), key=number)
    first, last = listed.index("v2.4.0"), listed.index("v2.8.1")
    assert listed[first:last + 1] == REAL_RELEASES


def real_objects(component, version, release):
    """What the version of the component gave, as the release had it."""
    known = REAL_RELEASES[:REAL_RELEASES.index(release) + 1]
    return next(facts["%s-%s" % (component, version)] for facts in (
        real_facts(each)["renders"] for each in reversed(known))
        if "%s-%s" % (component, version) in facts)


def real_changes(path, old, new, manifest=None, objects_of=real_objects, repo=REPO):
    """`release-notes changes` between two real releases, or with another new
    manifest."""
    manifests = ["--old", shipped_manifest(old, path),
                 "--new", manifest or shipped_manifest(new, path)]
    plan = json.loads(green(run("release-notes", "plan", *manifests)))
    new_ids = {change["new"] for change in plan["changes"]}
    for render in plan["renders"]:
        if not render.get("urls", True):
            continue        # nothing to fetch
        objects = objects_of(render["component"], render["version"],
                             new if render["id"] in new_ids else old)
        directory = path / "facts" / render["id"]
        directory.mkdir(parents=True)
        # all in the first source
        (directory / ("source-0.yaml" if "urls" in render else "manifests.yaml")).write_text(
            "".join("---\n%s\n" % json.dumps(each) for each in objects) or "kind: None\n")
        for i in range(1, len(render.get("urls", []))):
            (directory / ("source-%d.yaml" % i)).write_text("kind: None\n")
    return run("release-notes", "changes", *manifests, "--facts", path / "facts",
               "--since", old, "--repo", repo)


@pytest.mark.parametrize("old, new", list(zip(REAL_RELEASES, REAL_RELEASES[1:])))
def test_the_notes_of_a_real_release(tmp_path, old, new):
    proc = real_changes(tmp_path, old, new)
    assert "Traceback" not in proc.stderr and "cannot read" not in proc.stderr
    images = (section(proc.stdout, "New component images").split("```") + [""])[1]
    assert images.split() == real_facts(new)["newImages"]
    # nobody will look up what the operator started before v0.8.0
    errors = [line for line in proc.stderr.splitlines() if line.startswith("error: ")]
    assert [line for line in errors if not line.startswith("error: k4all-operator v0.")] == []
    if REAL_RELEASES.index(new) >= REAL_RELEASES.index("v2.8.0"):
        assert (proc.returncode, errors) == (0, [])


@pytest.mark.parametrize("texts", [True, False])
@pytest.mark.parametrize("named", [True, False])
def test_the_next_operator_names_its_images_or_has_a_text(tmp_path, named, texts):
    """The real operator and policy, one version later. named: its manifest has
    the two arguments. texts: the policy still has the texts of the older ones."""
    helpers = ["docker.io/library/busybox:1.38-musl@sha256:" + "5" * 64,
               "ghcr.io/gpillon/k4all-tools:v1"]
    path = shipped_manifest("v2.8.1", tmp_path)
    manifest = tmp_path / "next.yaml"
    manifest.write_text(path.read_text().replace("v0.8.1", "v0.8.2"))
    policy = yaml.safe_load(open(os.path.join(UPGRADE, "bump-policy.yaml"), encoding="utf-8"))
    entry = policy["components"]["k4all-operator"]
    assert entry["imageArgs"] == ["--node-runner-image", "--tools-image"]
    entry.pop("moreImages", None)
    if texts:
        entry["moreImages"] = {"0.8.1": "a text"}
    (tmp_path / "bootc" / "upgrade").mkdir(parents=True)
    (tmp_path / "bootc" / "upgrade" / "bump-policy.yaml").write_text(yaml.safe_dump(policy))

    def objects_of(component, version, release):
        if version != "v0.8.2":
            return real_objects(component, version, release)
        objects = json.loads(json.dumps(real_objects(component, "v0.8.1", release)))
        if component == "k4all-operator" and named:
            container, = [each for doc in objects if doc["kind"] == "Deployment"
                          for each in doc["spec"]["template"]["spec"]["containers"]]
            container["args"] += ["%s=%s" % pair for pair in zip(entry["imageArgs"], helpers)]
        return objects

    proc = real_changes(tmp_path, "v2.8.0", "v2.8.1", manifest, objects_of, tmp_path)
    error = ('error: k4all-operator v0.8.2: add "0.8.2" to moreImages of k4all-operator in '
             "bootc/upgrade/bump-policy.yaml")
    assert (proc.returncode, error in proc.stderr) == ((0, False) if named else (1, True))
    images = section(proc.stdout, "New component images").split("```")[1].split()
    assert [image for image in helpers if image in images] == (helpers if named else [])


def real_text(name, minor):
    with open(os.path.join(UPGRADE, "bump-policy.yaml"), encoding="utf-8") as fh:
        return yaml.safe_load(fh)["components"][name]["moreImages"][minor]


def test_calico_has_one_image_from_3_33_on():
    """In 3.32 each part has its own: read from pkg/components/calico.go of the
    tigera-operator that each version pins."""
    assert "`calico`" in real_text("calico", "3.33") and "`cni`" not in real_text("calico", "3.33")
    for part in ("apiserver", "cni", "csi", "kube-controllers", "node", "node-driver-registrar",
                 "pod2daemon-flexvol", "typha"):
        assert "`%s`" % part in real_text("calico", "3.32")
    assert "`calico`" not in real_text("calico", "3.32")


def test_kubevirt_runs_templates_from_1_9_on():
    for minor in ("1.6", "1.7", "1.8", "1.9", "1.10"):
        assert "`virt-exportserver`" in real_text("kubevirt", minor)
        assert ("virt-template" in real_text("kubevirt", minor)) == (minor in ("1.9", "1.10"))


# --- what was tested ---------------------------------------------------------------
ARM64 = "No virtual machine test ran on arm64"


def results_notes(tmp_path, results):
    file = tmp_path / "results.json"
    file.write_text(json.dumps(results))
    return run("release-notes", "tests", "--results", file)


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
    ([{"level": ["vm"], "result": "passed"}], "level"),
    ([{"level": "vm", "name": "update"}], "has no result"),
    ([{"level": "vm", "result": "passed"}, {"level": "vm", "name": "", "result": "failure"}],
     "two results"),
    ([{"level": "vm", "result": "passed", "link": "javascript:x"}], "link"),
])
def test_results_that_cannot_be_read_print_no_notes(tmp_path, results, why):
    proc = results_notes(tmp_path, results)
    assert (proc.returncode, proc.stdout) == (1, "")
    assert why in proc.stderr and "Traceback" not in proc.stderr


def test_that_arm64_had_no_vm_test_is_always_said(tmp_path):
    """Also for a release with no new image and no ISO: arm64 clusters take it."""
    assert ARM64 in green(results_notes(tmp_path, []))
    assert ARM64 in green(results_notes(tmp_path, [
        {"level": level, "result": "passed"} for level in ("checks", "kind", "vm", "lab")]))


# --- the words ------------------------------------------------------------------------
def test_the_notes_have_no_words_of_our_internals(case, tmp_path):
    text = green(case.changes("--upstream", case.path / "upstream.json",
                              "--platforms", case.json("platforms.json", {NEW_IMAGES[0]: BOTH})))
    text += green(results_notes(tmp_path, []))
    for word in ("planner", "candidate", "L1", "L2", "L3", "L4", "upgradePath", "bump", "pin "):
        assert word not in text


# --- image-facts.sh --------------------------------------------------------------------
SKOPEO = """#!/bin/bash
cat > /dev/null         # as a program that reads what the script reads
echo "$*" >> "$LOG"
case "$*" in
  *--raw*docker://quay.io/x/index:v1) echo '{"manifests": [
     {"platform": {"os": "linux", "architecture": "arm64", "variant": "v8"}},
     {"platform": {"os": "linux", "architecture": "amd64"}},
     {"platform": {"os": "windows", "architecture": "s390x"}},
     {"platform": {"os": "unknown", "architecture": "unknown"}}]}';;
  *--raw*docker://quay.io/x/pinned@sha256:*) echo '{"manifests": [
     {"platform": {"os": "linux", "architecture": "amd64"}}]}';;
  *--raw*docker://quay.io/x/untold:v1) echo '{"manifests": [{"digest": "sha256:1"}]}';;
  *--raw*docker://quay.io/x/single:v1) echo '{"config": {}}';;
  *--config*docker://quay.io/x/single:v1) echo '{"os": "linux", "architecture": "amd64"}';;
  *--raw*docker://quay.io/x/hangs:*)    # skopeo gives up when its --command-timeout is over
     read -r now < "$CLOCK"; echo "$((now + ${2%s}))" > "$CLOCK"; echo "timed out" >&2; exit 1;;
  *) echo "manifest unknown" >&2; exit 1;;
esac
"""
# image-facts.sh reads the time in bash's SECONDS. They count the seconds of the machine's clock, so
# "one second" is over after any time up to that. Here only a registry that hangs takes time, and that
# goes through a file.
CLOCK = r"""
unset SECONDS
set -o functrace        # its functions read the time too
trap 'read -r SECONDS < "$CLOCK"' DEBUG
"""


@pytest.fixture
def image_facts(tmp_path):
    tool = tmp_path / "bin" / "skopeo"
    tool.parent.mkdir()
    tool.write_text(SKOPEO)
    tool.chmod(0o755)
    (tmp_path / "clock.sh").write_text(CLOCK)

    def call(images, **env):
        """(the process, the calls of skopeo)"""
        log = tmp_path / "log"
        log.write_text("")
        (tmp_path / "clock").write_text("0\n")
        proc = subprocess.run(
            ["bash", os.path.join(UPGRADE, "image-facts.sh")], input="\n".join(images),
            env=dict(os.environ, PATH="%s:%s" % (tool.parent, os.environ["PATH"]),
                     LOG=str(log), CLOCK=str(tmp_path / "clock"), BASH_ENV=str(tmp_path / "clock.sh"),
                     **env),
            capture_output=True, text=True, check=False, timeout=HANG)
        return proc, log.read_text().splitlines()
    return call


def test_image_facts_looks_up_the_architectures(image_facts):
    digest = "@sha256:" + "a" * 64
    images = ["quay.io/x/index:v1", "quay.io/x/pinned:v1" + digest, "quay.io/x/single:v1",
              "quay.io/x/gone:v1", "quay.io/x/untold:v1", "quay.io/x/index:v1"]
    proc, asked = image_facts(images)       # the last line has no line break
    assert json.loads(proc.stdout) == {images[0]: BOTH, images[1]: ["amd64"],
                                       images[2]: ["amd64"], images[3]: None, images[4]: None}
    assert proc.returncode == 1
    assert "quay.io/x/gone:v1" in proc.stderr and "quay.io/x/untold:v1" in proc.stderr
    assert [line.rpartition("/")[2] for line in asked][-1] == "index:v1"
    # as a node asks: with nobody's password. skopeo refuses NAME:TAG@DIGEST
    assert all("--no-creds" in line for line in asked)
    assert any(line.endswith("docker://quay.io/x/pinned" + digest) for line in asked)


def test_image_facts_does_not_wait_for_a_registry_for_ever(image_facts):
    _, asked = image_facts(["quay.io/x/index:v1"])
    assert asked[0].startswith("--command-timeout 60s inspect ")
    images = ["quay.io/x/hangs:v1", "quay.io/x/hangs:v2", "quay.io/x/index:v1", "quay.io/x/single:v1"]
    proc, asked = image_facts(images, IMAGE_FACTS_SECONDS="90")
    # the second one gets what the first has left of the time of the whole list, and the others are not asked
    assert [line.partition(" inspect ")[0] for line in asked] == ["--command-timeout 60s", "--command-timeout 30s"]
    assert proc.returncode == 1 and json.loads(proc.stdout) == dict.fromkeys(images)
    assert "quay.io/x/single:v1: no time left" in proc.stderr


def test_image_facts_without_an_image_is_an_empty_answer(image_facts):
    proc, asked = image_facts([])
    assert (proc.returncode, json.loads(proc.stdout), asked) == (0, {}, [])
