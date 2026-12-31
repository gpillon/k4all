"""release-planner.py fragment: the change fragment of a pull request against
its diff, and the path rules that say when one is needed."""

import os
import re
import shutil

import pytest
import yaml

from conftest import REPO
from planner import run

MANIFEST = "bootc/overlay/usr/local/share/k4all-release.yaml"
HOST = "bootc/overlay/usr/local/bin/k4all-utils"
AREAS = "bootc/upgrade/change-areas.yaml"


@pytest.fixture
def check(tmp_path):
    """Checks pull request 290 whose diff has ``paths``, in a repository with
    the real path rules and ``fragments``, {file name: text}."""
    def check(paths, fragments=None, *options, actions=False):
        changes = tmp_path / "bootc" / "upgrade" / "changes"
        changes.mkdir(parents=True)
        with open(os.path.join(REPO, AREAS), encoding="utf-8") as fh:
            (tmp_path / AREAS).write_text(fh.read())
        for name, text in (fragments or {}).items():
            (changes / name).write_text(text)
        return run("fragment", "--pull-request", 290, "--repo", tmp_path, *options,
                   stdin="".join(path + "\0" for path in paths),
                   actions=actions)
    return check


def fragment(release_class, pre_reboot="false"):
    return {"290.yaml": "class: %s\npreReboot: %s\n" % (release_class, pre_reboot)}


def assert_green(proc, text):
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "RED" not in proc.stdout and text in proc.stdout


def assert_red(proc, *texts):
    assert proc.returncode == 1 and proc.stderr.count("error: ") >= 1, proc.stderr
    assert "**RED**" in proc.stdout
    for text in texts:
        assert text in proc.stdout


# --- when one is needed -------------------------------------------------------
@pytest.mark.parametrize("path, area", [(MANIFEST, "release manifest"), (HOST, "host")])
def test_a_missing_fragment_is_red_and_says_which_file_to_add(check, path, area):
    assert_red(check([path, "README.md"]), "the " + area, "`%s`" % path,
               "`bootc/upgrade/changes/290.yaml`")


def test_a_diff_that_touches_neither_needs_none(check):
    assert_green(check(["README.md", ".github/workflows/build.yaml"]), "not needed")


def test_the_fragment_of_another_pull_request_does_not_count(check):
    assert_red(check([HOST], {"289.yaml": "class: node\npreReboot: false\n"}), "290.yaml")


def test_an_empty_diff_is_red_never_not_needed(check):
    assert_red(check([]), "could not check")


# --- against the diff ---------------------------------------------------------
@pytest.mark.parametrize("paths, files", [
    ([MANIFEST], fragment("cluster")),
    ([MANIFEST], fragment("node")),         # needs a host change
    ([MANIFEST], fragment("minor")),
    ([HOST], fragment("node")),
    ([HOST], fragment("node", "true")),
    ([MANIFEST, HOST], fragment("node")),
    ([HOST], fragment("minor", "true")),
])
def test_a_fragment_that_matches_the_diff_is_green(check, paths, files):
    assert_green(check(paths, files), "class")


@pytest.mark.parametrize("paths, files, reason", [
    ([HOST], fragment("cluster"), "`class: cluster`"),
    ([MANIFEST, HOST], fragment("cluster"), "`class: cluster`"),
    ([MANIFEST], fragment("cluster", "true"), "`preReboot: true`"),
    ([MANIFEST], fragment("node", "true"), "`preReboot: true`"),
])
def test_a_fragment_that_contradicts_the_diff_is_red(check, paths, files, reason):
    assert_red(check(paths, files), reason)


# --- the format ---------------------------------------------------------------
@pytest.mark.parametrize("text", [
    "", "class: node", "preReboot: false", "[]", "class: [",
    "class: patch\npreReboot: false", "class: [node]\npreReboot: false",
    "class: node\npreReboot: 'false'", "class: node\npreReboot: 0",
    "class: node\npreReboot: false\nprereboot: true",
])
def test_an_invalid_fragment_is_red(check, text):
    assert_red(check([HOST], {"290.yaml": text}), "changes/290.yaml")


NODE = "class: node\npreReboot: false\n"


@pytest.mark.parametrize("more", [
    'summary: "The installer no longer takes a data partition that is not empty."', "hideUntilRelease: true",
    "summary: %s" % ("x" * 160), "summary: Più rete è più sicura.\nhideUntilRelease: true"])
def test_a_line_for_people_changes_nothing_that_the_check_says(check, more, tmp_path):
    found = []
    for name, text in (("with", NODE + more), ("without", NODE)):
        proc = check([HOST], {"290.yaml": text})
        found.append((proc.returncode, proc.stdout, proc.stderr))
        shutil.rmtree(tmp_path / "bootc")
    assert found[0] == found[1] and found[0][0] == 0


@pytest.mark.parametrize("more, said", [
    ("summary:", "`summary`"), ("summary: 5", "`summary`"), ("summary: [a]", "`summary`"),
    ("summary: ''", "`summary`"), ("summary: '  '", "`summary`"), ('summary: "a\\nb"', "`summary`"),
    ("summary: |\n  one line, and the end of it\n", "`summary`"), ('summary: "a\\u202eb"', "`summary`"),
    ("summary: " + "x" * 161, "160"),
    ("hideUntilRelease: false", "`hideUntilRelease`"), ("hideUntilRelease: 'true'", "`hideUntilRelease`"),
    ("hideUntilRelease: 1", "`hideUntilRelease`"), ("hideUntilRelease:", "`hideUntilRelease`"),
    ("Summary: x", "`Summary`"), ("hide: true", "`hide`"), ("5: x", "`5`"),
    ("prereboot: true", "`prereboot`")])
def test_a_wrong_line_for_people_is_red_and_named(check, more, said):
    assert_red(check([HOST], {"290.yaml": NODE + more}), "changes/290.yaml", said)


def test_the_name_of_a_wrong_key_is_no_command_and_short(check):
    proc = check([HOST], {"290.yaml": NODE + '"a\\n::error::b`%s": x' % ("c" * 900)}, actions=True)
    assert proc.returncode == 1 and "c" * 100 not in proc.stdout + proc.stderr
    assert not re.search("^::error::b", proc.stdout + proc.stderr, re.M)


def test_a_fragment_the_diff_adds_for_an_older_pull_request_is_checked_too(check):
    # how a change that was merged without one, or with a wrong one, is put right
    path = "bootc/upgrade/changes/277.yaml"
    assert_red(check([path], {"277.yaml": "class: patch\npreReboot: false\n"}), path)


def test_a_valid_fragment_for_an_older_pull_request_is_green(check):
    assert_green(check(["bootc/upgrade/changes/277.yaml"],
                       {"277.yaml": "class: cluster\npreReboot: false\n"}), "not needed")


def test_a_removed_fragment_is_no_problem(check):
    assert_green(check(["bootc/upgrade/changes/277.yaml"]), "not needed")


@pytest.mark.parametrize("name", ["my-branch.yaml", "290.yml", "0290.yaml"])
def test_a_file_not_named_after_a_pull_request_is_red(check, name):
    text = "class: node\npreReboot: false\n"
    assert_red(check(["bootc/upgrade/changes/" + name], {name: text}), name, "290.yaml")


# --- on the pull request ------------------------------------------------------
def test_under_actions_red_is_an_error_annotation(check):
    proc = check([HOST], actions=True)
    assert proc.returncode == 1 and "**RED**" in proc.stdout
    assert proc.stderr.startswith("::error::no change fragment")


def test_report_warns_and_passes(check):
    proc = check([HOST], None, "--report", actions=True)
    assert proc.returncode == 0
    assert "**RED**" in proc.stdout
    assert proc.stderr.startswith("::warning title=Change fragment::")


def test_a_path_cannot_write_a_workflow_command(check):
    proc = check(["bootc/systemd/x\n::error::y"], None, "--report", actions=True)
    assert "\n::error" not in proc.stdout + proc.stderr


def test_the_workflow_reports_on_every_pull_request():
    with open(os.path.join(REPO, ".github/workflows/change-fragment.yaml"),
              encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    assert doc[True] == {"pull_request": None}      # YAML 1.1 reads `on` as true
    assert doc["permissions"] == {"contents": "read"}


# --- the path rules -----------------------------------------------------------
@pytest.mark.parametrize("path", [
    "bootc/Containerfile",
    "bootc/overlay/usr/local/share/k4all-upgrade.yaml.default",
    "bootc/systemd/k4all-upgrade.service",
    "bootc/iso/ks/ks-worker.cfg",
    "k4all-anaconda-addon/com_k4all_installer/constants.py",
])
def test_what_ships_only_with_a_new_image_or_iso_is_the_host(check, path):
    assert_red(check([path], fragment("cluster")), "the host", path)


@pytest.mark.parametrize("path", [
    "bootc/upgrade/releases.yaml",          # every release adds its entry
    "bootc/upgrade/release-planner.py",
    "bootc/tests/upgrade/data/release-planner/watch/repo/bootc/Containerfile",
    "bootc/README.md",
    "headlamp-plugin/plugin/package.json",
    "k4all-anaconda-addon/tests/test_service.py",
    "docs/upgrades.md",
])
def test_what_no_release_class_depends_on_needs_no_fragment(check, path):
    assert_green(check([path]), "not needed")


def test_every_path_rule_names_something_in_the_repository():
    with open(os.path.join(REPO, AREAS), encoding="utf-8") as fh:
        areas = yaml.safe_load(fh)
    assert areas["manifest"] == [MANIFEST]
    for rule in areas["manifest"] + areas["host"] + areas["kindE2e"]:
        path = os.path.join(REPO, rule)
        assert os.path.isdir(path) if rule.endswith("/") else os.path.isfile(path), rule


def test_everything_the_image_copies_is_covered(check):
    with open(os.path.join(REPO, "bootc", "Containerfile"), encoding="utf-8") as fh:
        sources = re.findall(r"^(?:COPY|ADD) +(\S+)", fh.read(), re.MULTILINE)
    assert "overlay/usr/local/bin/" in sources
    sources.remove("upgrade/releases.yaml")
    proc = check(["bootc/" + source for source in sources], None)
    assert "(%d files" % len(sources) in proc.stdout
