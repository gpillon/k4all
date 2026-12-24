"""release-planner.py coupled-pins: the pins that move together, or not at all."""

import json
import os
import re
import shutil

import pytest
import yaml

from conftest import REPO
from planner import run

MANIFEST = "bootc/overlay/usr/local/share/k4all-release.yaml"
CONTAINERFILE = "bootc/Containerfile"
POLICY = "bootc/upgrade/bump-policy.yaml"
KUBERNETES_REPO = "bootc/overlay/etc/yum.repos.d/kubernetes.repo"

SIDECAR = "ghcr.io/topolvm/topolvm-with-sidecar"
EXAMPLE = "ghcr.io/example/example"
DIGEST, NEW_DIGEST = "@sha256:" + "a" * 64, "@sha256:" + "b" * 64

ENTRIES = {
    "kubevirt": {"source": "github:kubevirt/kubevirt",
                 "pins": ["kubevirt.version", "virtctl.version"]},
    # invented: today the node image has no text copy of a pin
    "example": {"source": "helm:https://example.org/charts#example",
                "notes": "https://example.org/{version}",
                "pins": ["example.version", EXAMPLE]},
    "topolvm": {"source": "helm:https://topolvm.github.io/topolvm#topolvm",
                "releases": "github:topolvm/topolvm", "line": "chart",
                "pins": ["topolvm.version"], "appPins": [SIDECAR]},
    "cilium": {"source": "oci:quay.io/cilium/charts/cilium", "releases": "github:cilium/cilium",
               "group": "cilium", "pins": ["cilium.version"]},
    "cilium-cli": {"source": "github:cilium/cilium-cli", "group": "cilium",
                   "pins": ["cilium-cli.version"]},
    "metallb": {"source": "github:metallb/metallb", "pins": ["metallb.version"]},
    "kubernetes": {"source": "github:kubernetes/kubernetes", "pins": ["ARG KUBERNETES_VERSION"],
                   "minorPins": ["ARG CRIO_PACKAGE", "ARG CRIO_MINOR", KUBERNETES_REPO]},
}
BASE = {"kubevirt": "v1.9.1", "virtctl": "v1.9.1", "example": "1.0.0", "plugin": "v1.0.0",
        "copy": "v1.0.0", "topolvm": "17.3.1", "sidecar": "0.42.1" + DIGEST,
        "cilium": "1.20.5", "cilium_cli": "v0.20.3", "metallb": "v0.16.2",
        "kubernetes": "1.36.8", "crio_package": "cri-o1.36", "crio_minor": "1.36",
        "baseurl": "v1.36", "gpgkey": "v1.36"}


def write_tree(path, pins, policy=None):
    """A repository whose places have the versions of ``pins``."""
    pins = dict(BASE, **pins)
    components = {
        "kubevirt": {"version": pins["kubevirt"]},
        "virtctl": {"version": pins["virtctl"]},
        "example": {"version": pins["example"]},
        "headlamp": {"version": "0.46.0", "values": {"image": EXAMPLE + ":" + pins["plugin"]}},
        "topolvm": {"version": pins["topolvm"],
                    "values": {"image": SIDECAR + ":" + pins["sidecar"]}},
        "cilium": {"version": pins["cilium"], "upgradePath": [{"version": "1.19.10"}]},
        "cilium-cli": {"version": pins["cilium_cli"]},
        "metallb": {"version": pins["metallb"]},
    }
    for name, text in {
            MANIFEST: yaml.safe_dump({"spec": {"components": components}}),
            CONTAINERFILE: "FROM x\nARG EXAMPLE_IMAGE=%s:%s\n" % (EXAMPLE, pins["copy"])
            + "ARG KUBERNETES_VERSION=%(kubernetes)s\nARG CRIO_PACKAGE=%(crio_package)s\n"
              "ARG CRIO_MINOR=%(crio_minor)s\n" % pins,
            KUBERNETES_REPO: "[kubernetes]\n# was https://pkgs.k8s.io/core:/stable:/v1.30/rpm/\n"
            "baseurl=https://pkgs.k8s.io/core:/stable:/%(baseurl)s/rpm/\nenabled=1\n"
            "gpgkey=https://pkgs.k8s.io/core:/stable:/%(gpgkey)s/rpm/repodata/repomd.xml.key\n"
            % pins,
            POLICY: yaml.safe_dump({"components": policy or ENTRIES})}.items():
        os.makedirs(os.path.dirname(path / name), exist_ok=True)
        (path / name).write_text(text)


@pytest.fixture
def check(tmp_path):
    """The check on a pull request that writes the versions ``new`` over
    ``old``, both on top of BASE."""
    def check(new=None, old=None, policy=None, args=(), **kwargs):
        write_tree(tmp_path / "old", old or {}, policy)
        write_tree(tmp_path / "new", new or {}, policy)
        return run("coupled-pins", "--old", tmp_path / "old", "--repo", tmp_path / "new",
                   *args, **kwargs)
    return check


def assert_red(proc, *texts):
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "**RED**" in proc.stdout
    assert proc.stderr.startswith("error: ")
    for text in texts:
        assert text in proc.stdout and text in proc.stderr


def assert_green(proc, text):
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "**RED**" not in proc.stdout and proc.stderr == ""
    assert text in proc.stdout


def assert_warns(proc, *texts):
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "**RED**" not in proc.stdout
    assert proc.stderr.startswith("warning: ")
    for text in texts:
        assert text in proc.stdout and text in proc.stderr


# --- nothing to say -----------------------------------------------------------

def test_no_change_is_green(check):
    assert_green(check(), "No coupled pin changed")


def test_a_pin_that_nothing_is_coupled_to_is_green(check):
    assert_green(check({"metallb": "v0.16.3"}), "No coupled pin changed")


def test_the_repository_against_itself_is_green():
    # the real policy and pins: a digest, a split image, tags without the v
    assert_green(run("coupled-pins", "--old", REPO), "No coupled pin changed")


# --- one version in several places ----------------------------------------------

def test_a_whole_group_that_moved_is_green(check):
    assert_green(check({"kubevirt": "v1.9.2", "virtctl": "v1.9.2"}), "kubevirt")


@pytest.mark.parametrize("moved, left", [("kubevirt", "virtctl"), ("virtctl", "kubevirt")])
def test_one_of_two_places_moved_is_red_and_names_the_other(check, moved, left):
    assert_red(check({moved: "v1.9.2"}), "did not move: %s.version (v1.9.1)" % left)


def test_a_chart_moved_without_the_node_images_copy_is_red(check):
    assert_red(check({"example": "1.0.1", "plugin": "v1.0.1"}),
               "did not move: %s in ARG EXAMPLE_IMAGE (v1.0.0)" % EXAMPLE)


def test_a_chart_moved_with_every_copy_is_green(check):
    # the chart's number has no v, the images' tags have one
    assert_green(check({"example": "1.0.1", "plugin": "v1.0.1", "copy": "v1.0.1"}), "example")


def test_places_that_all_moved_to_different_versions_are_red(check):
    assert_red(check({"kubevirt": "v1.9.2", "virtctl": "v1.9.3"}), "v1.9.2", "v1.9.3")


def test_a_place_that_is_gone_is_red(check, tmp_path):
    policy = dict(ENTRIES, kubevirt=dict(ENTRIES["kubevirt"], pins=["kubevirt.version", "x/gone"]))
    write_tree(tmp_path / "old", {}, policy)
    write_tree(tmp_path / "new", {"kubevirt": "v1.9.2"}, policy)
    assert_red(run("coupled-pins", "--old", tmp_path / "old", "--repo", tmp_path / "new"),
               "x/gone")


def test_a_disagreement_the_pull_request_did_not_make_only_warns(check):
    apart = {"kubevirt": "v1.9.2"}
    assert_warns(check(dict(apart, metallb="v0.16.3"), old=apart), "virtctl.version")


def test_the_pull_request_that_repairs_it_is_green(check):
    assert_green(check({"kubevirt": "v1.9.2", "virtctl": "v1.9.2"}, old={"kubevirt": "v1.9.2"}),
                 "kubevirt")


def test_a_component_new_to_the_manifest_is_green(check, tmp_path):
    check({"kubevirt": "v1.9.2", "virtctl": "v1.9.2"})
    old = yaml.safe_load((tmp_path / "old" / MANIFEST).read_text())
    for name in ("kubevirt", "virtctl", "topolvm"):
        del old["spec"]["components"][name]
    (tmp_path / "old" / MANIFEST).write_text(yaml.safe_dump(old))
    assert_green(run("coupled-pins", "--old", tmp_path / "old", "--repo", tmp_path / "new"),
                 "kubevirt")


# --- an image that follows its chart ----------------------------------------------

def test_topolvms_image_moved_without_its_chart_is_red(check):
    assert_red(check({"sidecar": "0.42.2" + NEW_DIGEST}),
               "did not move: topolvm.version (17.3.1)")


def test_topolvms_chart_and_image_moved_is_green(check):
    assert_green(check({"topolvm": "17.3.2", "sidecar": "0.42.2" + NEW_DIGEST}), "topolvm")


def test_topolvms_chart_moved_alone_warns(check):
    # right when both charts have the same application, and the diff cannot tell
    assert_warns(check({"topolvm": "17.3.2"}), SIDECAR, "0.42.1")


def test_a_tag_that_moved_without_its_digest_is_red(check):
    assert_red(check({"topolvm": "17.3.2", "sidecar": "0.42.2" + DIGEST}), "digest", SIDECAR)


def test_a_rebuild_of_the_same_tag_is_green(check):
    assert_green(check({"sidecar": "0.42.1" + NEW_DIGEST}), "topolvm")


# --- parts with version numbers of their own ----------------------------------------

@pytest.mark.parametrize("new, left", [
    ({"cilium": "1.20.6"}, "cilium-cli.version (v0.20.3)"),
    ({"cilium_cli": "v0.20.4"}, "cilium.version (1.20.5)")])
def test_one_part_of_a_group_moved_warns_and_names_the_other(check, new, left):
    assert_warns(check(new), left)


def test_both_parts_of_a_group_moved_is_green(check):
    assert_green(check({"cilium": "1.20.6", "cilium_cli": "v0.20.4"}), "cilium")


def test_a_warning_is_an_annotation_in_a_workflow(check):
    proc = check({"cilium": "1.20.6"}, actions=True)
    assert proc.returncode == 0
    assert proc.stderr.startswith("::warning title=Coupled pins::")


# --- places that have only the minor of a version ---------------------------------------

CRIO = {"crio_package": "cri-o1.37", "crio_minor": "1.37"}
STREAM = {"baseurl": "v1.37", "gpgkey": "v1.37"}


def test_kubernetes_moved_to_a_new_minor_with_crio_and_the_repository_is_green(check):
    assert_green(check(dict(CRIO, **STREAM, kubernetes="1.37.0")),
                 "Coupled pins changed: kubernetes.")


def test_a_kubernetes_patch_inside_the_minor_moves_alone(check):
    # what the policy lets a bot do: CRI-O's patch is not pinned
    assert_green(check({"kubernetes": "1.36.9"}), "Coupled pins changed: kubernetes.")


@pytest.mark.parametrize("moved, left", [
    (STREAM, ["ARG CRIO_PACKAGE (cri-o1.36)", "ARG CRIO_MINOR (1.36)"]),
    (CRIO, [KUBERNETES_REPO + " baseurl (v1.36)", KUBERNETES_REPO + " gpgkey (v1.36)"]),
    (dict(STREAM, crio_package="cri-o1.37"), ["ARG CRIO_MINOR (1.36)"]),
    (dict(STREAM, crio_minor="1.37"), ["ARG CRIO_PACKAGE (cri-o1.36)"]),
    (dict(CRIO, baseurl="v1.37"), [KUBERNETES_REPO + " gpgkey (v1.36)"]),
], ids=["crio", "repository", "crio-minor", "crio-package", "gpgkey"])
def test_kubernetes_moved_to_a_new_minor_without_a_place_is_red_and_names_it(check, moved, left):
    proc = check(dict(moved, kubernetes="1.37.0"))
    assert_red(proc, "kubernetes moved in part: ARG KUBERNETES_VERSION (1.37.0) wants the "
                     "minor 1.37 in: " + ", ".join(sorted(left)) + "\n")


@pytest.mark.parametrize("moved", [CRIO, STREAM], ids=["crio", "repository"])
def test_what_follows_kubernetes_moved_alone_is_red(check, moved):
    assert_red(check(moved), "ARG KUBERNETES_VERSION (1.36.8) wants the minor 1.36 in: ")


@pytest.mark.parametrize("package", ["cri-o", "cri-o1.36.9", "cri-o11.36"])
def test_a_place_that_does_not_have_the_minor_is_red(check, package):
    assert_red(check({"crio_package": package}), "ARG CRIO_PACKAGE (%s)" % package)


@pytest.mark.parametrize("baseurl", [
    "v1.36/rpm/ https://example.org/v1.37", "v1.37/rpm/\n  https://example.org/v1.36"],
    ids=["one-line", "next-line"])
def test_every_url_of_a_setting_counts(check, baseurl):
    # dnf takes a list of URLs, on one line or on more
    assert_red(check(dict(CRIO, kubernetes="1.37.0", gpgkey="v1.37", baseurl=baseurl)),
               "wants the minor 1.37 in: %s baseurl (v1.36)\n" % KUBERNETES_REPO)


def test_a_comment_inside_a_setting_does_not_count(check):
    assert_green(check(dict(CRIO, kubernetes="1.37.0", gpgkey="v1.37",
                            baseurl="v1.37/rpm/\n# https://example.org/v1.36")), "kubernetes")


def test_a_minor_is_compared_whole(check):
    # 1.3 is not 1.36
    assert_red(check({"kubernetes": "1.3.0"}), "wants the minor 1.3 in: ")


def test_a_place_with_the_minor_that_is_gone_is_red(check, tmp_path):
    check({"kubernetes": "1.36.9"})
    os.remove(tmp_path / "new" / KUBERNETES_REPO)
    assert_red(run("coupled-pins", "--old", tmp_path / "old", "--repo", tmp_path / "new"),
               "%s (not found)" % KUBERNETES_REPO)


def test_a_minor_that_was_already_apart_only_warns(check):
    assert_warns(check(dict(CRIO, metallb="v0.16.3"), old=CRIO),
                 "ARG CRIO_MINOR (1.37)", "This change did not touch them")


def test_the_repair_of_a_minor_is_green(check):
    assert_green(check(old=CRIO), "kubernetes")


@pytest.mark.parametrize("pin", ["CRIO_MINOR", "metallb.version", "bootc/overlay/etc/other.repo"])
def test_a_minor_pin_that_nothing_reads_is_refused(check, pin):
    policy = dict(ENTRIES, kubernetes=dict(ENTRIES["kubernetes"], minorPins=[pin]))
    assert_red(check(policy=policy), "could not check", "minorPins: %s" % pin)


# --- the repository's own files ---------------------------------------------------------

@pytest.fixture
def real(tmp_path):
    """The check on an edit of the repository's own files: {file: [(old text,
    new text)]}."""
    def real(edits):
        for path in (MANIFEST, CONTAINERFILE, KUBERNETES_REPO, POLICY):
            (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
            with open(os.path.join(REPO, path), encoding="utf-8") as fh:
                text = fh.read()
            for old, new in edits.get(path, []):
                assert re.search(old, text, re.M), old
                text = re.sub(old, new, text, flags=re.M)
            (tmp_path / path).write_text(text)
        return run("coupled-pins", "--old", REPO, "--repo", tmp_path)
    return real


NEW_KUBERNETES = (r"^ARG KUBERNETES_VERSION=.*", "ARG KUBERNETES_VERSION=9.99.0")
NEW_CRIO = [(r"^ARG CRIO_PACKAGE=.*", "ARG CRIO_PACKAGE=cri-o9.99"),
            (r"^ARG CRIO_MINOR=.*", "ARG CRIO_MINOR=9.99")]
NEW_STREAM = [(r"/v[\d.]+/", "/v9.99/")]


def test_the_real_files_of_a_new_kubernetes_minor_move_together(real):
    assert_green(real({CONTAINERFILE: [NEW_KUBERNETES] + NEW_CRIO, KUBERNETES_REPO: NEW_STREAM}),
                 "Coupled pins changed: kubernetes.")


def test_the_real_files_of_a_new_kubernetes_minor_that_were_left_are_red(real):
    assert_red(real({CONTAINERFILE: [NEW_KUBERNETES]}),
               "ARG CRIO_PACKAGE", "ARG CRIO_MINOR", KUBERNETES_REPO + " baseurl",
               KUBERNETES_REPO + " gpgkey")


# --- what cannot be checked, and the output ------------------------------------------

@pytest.mark.parametrize("tree, name", [
    ("old", MANIFEST), ("old", CONTAINERFILE), ("new", MANIFEST), ("new", POLICY)])
def test_a_file_that_is_missing_could_not_be_checked(check, tmp_path, tree, name):
    check()
    os.remove(tmp_path / tree / name)
    assert_red(run("coupled-pins", "--old", tmp_path / "old", "--repo", tmp_path / "new"),
               "could not check")


def test_the_old_tree_needs_only_the_files_with_pins(check, tmp_path):
    check()
    shutil.rmtree(tmp_path / "old" / "bootc" / "upgrade")
    assert_green(run("coupled-pins", "--old", tmp_path / "old", "--repo", tmp_path / "new"),
                 "No coupled pin changed")


def test_a_version_cannot_write_a_workflow_command(check):
    proc = check({"kubevirt": "v1.9.2\n::error::x"}, actions=True)
    assert proc.returncode == 1
    assert "\n::error::x" not in proc.stdout + proc.stderr


def test_the_verdict_file_is_one_of_the_cluster_track(check, tmp_path):
    check({"kubevirt": "v1.9.2"}, args=("--verdict", tmp_path / "verdict.json"))
    doc = json.loads((tmp_path / "verdict.json").read_text())
    assert doc["track"] == "cluster"
    assert len(doc["red"]) == 1 and "virtctl.version" in doc["red"][0]


# --- the workflow ---------------------------------------------------------------------

def test_the_workflow_reports_on_every_pull_request():
    with open(os.path.join(REPO, ".github", "workflows", "coupled-pins.yaml"),
              encoding="utf-8") as fh:
        doc = yaml.load(fh, Loader=yaml.BaseLoader)
    # a filter or a condition would leave a required check without a result
    assert doc["on"] == {"pull_request": ""}
    assert doc["permissions"] == {"contents": "read"}
    [job] = doc["jobs"].values()
    assert job["name"] == "coupled-pins"
    assert "if" not in job and not any("if" in step for step in job["steps"])
    # every file with pins, from the base branch too
    [archive] = [step["run"] for step in job["steps"] if "git archive" in step.get("run", "")]
    for path in (CONTAINERFILE, MANIFEST, os.path.dirname(KUBERNETES_REPO)):
        assert path in archive
