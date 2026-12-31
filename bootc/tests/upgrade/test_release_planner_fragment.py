"""release-planner.py fragment: the change fragment of a pull request against
its diff, and the path rules that say when one is needed."""

import os
import re
import shutil
import subprocess
import sys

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
        changes.mkdir(parents=True, exist_ok=True)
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


def to_copy(proc):
    """The text that the check offers for the fragment of the pull request, or None."""
    found = re.search(r"The file `bootc/upgrade/changes/290.yaml`, to copy:\n\n"
                      r"```yaml\n(.*?)```\n", proc.stdout, re.DOTALL)
    return found.group(1) if found else None


# --- when one is needed -------------------------------------------------------
@pytest.mark.parametrize("path, area", [(MANIFEST, "release manifest"), (HOST, "host")])
def test_a_missing_fragment_is_red_and_says_which_file_to_add(check, path, area):
    assert_red(check([path, "README.md"]), "the " + area, "`%s`" % path,
               "add the file `bootc/upgrade/changes/290.yaml`")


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


# --- a fragment to copy -------------------------------------------------------
@pytest.mark.parametrize("paths, files, text", [
    ([MANIFEST], None, "class: cluster\npreReboot: false\n"),
    ([HOST], None, "class: node\npreReboot: false\n"),
    ([MANIFEST, HOST], {"290.yaml": "class: patch"}, "class: node\npreReboot: false\n"),
    # what the author said stays, except what the diff excludes
    ([HOST], fragment("cluster", "true"), "class: node\npreReboot: true\n"),
    ([MANIFEST], fragment("minor", "true"), "class: minor\npreReboot: false\n"),
])
def test_red_gives_a_fragment_to_copy_that_is_green(check, paths, files, text):
    proc = check(paths, files)
    assert_red(proc)
    assert to_copy(proc) == text
    assert_green(check(paths, {"290.yaml": text}), "class")


@pytest.mark.parametrize("paths, files", [
    ([], None),
    ([HOST], fragment("node")),
    (["bootc/upgrade/changes/277.yaml"], {"277.yaml": "class: patch"}),
])
def test_nothing_to_copy_when_its_own_fragment_is_not_what_is_wrong(check, paths, files):
    assert to_copy(check(paths, files)) is None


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


def test_a_path_cannot_write_a_workflow_command(check):
    proc = check(["bootc/systemd/x\n::error::y"], actions=True)
    assert proc.stderr.count("::error::no change fragment") == 1
    assert not re.search("^::error::y", proc.stdout + proc.stderr, re.MULTILINE)


def workflow():
    with open(os.path.join(REPO, ".github/workflows/change-fragment.yaml"),
              encoding="utf-8") as fh:
        return fh.read()


def test_the_workflow_runs_on_every_pull_request_also_from_a_fork():
    doc = yaml.safe_load(workflow())
    assert doc[True] == {"pull_request": None}      # YAML 1.1 reads `on` as true
    assert doc["permissions"] == {"contents": "read"}
    assert not re.search(r"secrets\.|github\.token|environment:|\bif:", workflow())


@pytest.mark.parametrize("path, code", [("bootc/systemd/new.service", 1), ("docs/new.md", 0)])
def test_the_job_of_the_workflow_fails_without_a_fragment(tmp_path, path, code):
    # its own step, on a merge commit as GitHub makes it: the exit code comes through `tee`
    [job] = yaml.safe_load(workflow())["jobs"].values()
    step = job["steps"][-1]
    assert not [each for each in [job, *job["steps"]] if "continue-on-error" in each]
    repo, summary = tmp_path / "repo", tmp_path / "summary"
    shutil.copytree(os.path.join(REPO, "bootc", "upgrade"), repo / "bootc" / "upgrade",
                    ignore=shutil.ignore_patterns("__pycache__"))
    env = dict({name: value for name, value in os.environ.items()
                if not name.startswith(("GIT_", "GITHUB_"))},
               GIT_CONFIG_GLOBAL=os.devnull, GITHUB_ACTIONS="true", NUMBER="290",
               GITHUB_STEP_SUMMARY=str(summary), PYTHONDONTWRITEBYTECODE="1",
               PATH=os.path.dirname(sys.executable) + os.pathsep + os.environ["PATH"])

    def git(*args):
        subprocess.run(["git", "-c", "user.name=n", "-c", "user.email=n@example.com", *args],
                       cwd=repo, env=env, check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    git("add", ".")
    git("commit", "-q", "-m", "base")
    git("checkout", "-q", "-b", "pull")
    (repo / path).parent.mkdir(parents=True)
    (repo / path).write_text("x")
    git("add", ".")
    git("commit", "-q", "-m", "change")
    git("checkout", "-q", "main")
    git("merge", "-q", "--no-ff", "-m", "merge", "pull")
    proc = subprocess.run(["bash", "--noprofile", "--norc", "-e", "-c", step["run"]], cwd=repo,
                          env=env, capture_output=True, text=True, check=False)
    assert proc.returncode == code, proc.stdout + proc.stderr
    assert ("`bootc/upgrade/changes/290.yaml`, to copy" in summary.read_text()) == bool(code)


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
