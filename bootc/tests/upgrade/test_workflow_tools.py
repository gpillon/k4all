"""Who looks for new versions of the code that the workflows run (k4all#481): Dependabot
for the actions, the watch for the tools, and the watch for the commits of the actions."""

import datetime
import json
import os
import re
import shutil
import subprocess

import pytest
import yaml

from conftest import REPO
from planner import UPGRADE
from release_planner import bumps, workflow_tools
from release_planner.facts import Facts
from release_planner.watch_checks import workflow_tools as check
from test_fetch_upstream import fetch
from test_lab_workflow import WORKFLOWS

SHA = "a" * 40
OTHER = "b" * 40


@pytest.fixture
def repo(tmp_path):
    """A repository with one BuildKit, one binfmt and one action."""
    folder = tmp_path / "repo" / ".github" / "workflows"
    folder.mkdir(parents=True)
    (folder / "a.yaml").write_text(
        "      - uses: docker/x-action@%s  # v3.7.0\n"
        "          image: docker.io/tonistiigi/binfmt:qemu-v10.2.3-68@sha256:1\n"
        "          driver-opts: image=docker.io/moby/buildkit:v0.35.2@sha256:2\n" % SHA)
    return tmp_path / "repo"


def rows(*versions, **extra):
    return {"versions": [dict({"version": version, "date": "2026-12-20T10:00:00Z",
                               "url": "https://example.org/" + version}, **extra) for version in versions]}


def look(tmp_path, repo, sources=None, tags=None):
    facts = tmp_path / "facts"
    facts.mkdir(exist_ok=True)
    if sources is not None:
        (facts / "workflow-tools.json").write_text(json.dumps({"sources": sources}))
    if tags is not None:
        (facts / "action-tags.json").write_text(json.dumps(tags))
    red, lines = check.check(Facts(str(facts), datetime.date(2026, 12, 31), str(repo)))
    return red, "\n".join(lines)


BUILDKIT, BINFMT = "github:moby/buildkit", "github:tonistiigi/binfmt"
GOOD = {"docker/x-action v3.7.0": SHA}


# --- Dependabot --------------------------------------------------------------------
def test_dependabot_opens_one_pull_request_with_the_actions():
    with open(os.path.join(REPO, ".github", "dependabot.yml"), encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    assert doc["version"] == 2
    [actions] = doc["updates"]
    assert (actions["package-ecosystem"], actions["directory"]) == ("github-actions", "/")
    assert actions["open-pull-requests-limit"] == 1
    assert [group["patterns"] for group in actions["groups"].values()] == [["*"]]
    assert actions["cooldown"] == {"default-days": bumps.MINIMUM_AGE_DAYS}
    # a person tries it first: test_artifact_pins.py. The watch tells of a new one
    assert actions["ignore"] == [{"dependency-name": "actions/download-artifact"}]
    assert "actions/download-artifact" in {tool.name for tool in workflow_tools.TOOLS}


# --- the pins of this repository ---------------------------------------------------
def test_every_tool_is_found_in_this_repository():
    pins, missing = workflow_tools.read_pins(REPO)
    assert missing == []
    for pin in pins:
        assert workflow_tools.key(pin.tool, pin.version), pin
    # one version everywhere
    assert len({pin.tool.name for pin in pins}) == len(pins)


def test_every_action_of_this_repository_is_looked_at():
    used = {line for text in WORKFLOWS.values()
            for line in re.findall(r"uses: ([^.\s][^@\s]*@[0-9a-f]{40})", text)}
    seen = {commit for commits in workflow_tools.read_actions(REPO).values() for commit in commits}
    assert used and {each.rpartition("@")[2] for each in used} == seen


@pytest.mark.parametrize("line", [
    "image: docker.io/", "KIND_VERSION: ", "pytest==", "pip install --user [\\w'-]+==",
])
def test_what_a_workflow_pins_is_a_tool_or_is_named(line):
    """A new image or package in a workflow is looked at, or somebody said why not."""
    known = "|".join(tool.pin for tool in workflow_tools.TOOLS)
    for name, text in WORKFLOWS.items():
        for each in text.splitlines():
            if re.search(line, each) and not each.lstrip().startswith("#"):
                assert re.search(known, each), (name, each)


# --- the watch ---------------------------------------------------------------------
def test_a_newer_tool_is_told_with_its_day_and_its_place(tmp_path, repo):
    red, text = look(tmp_path, repo, {
        BUILDKIT: rows("v0.36.0", "v0.35.2", "dockerfile/1.29.0", "v0.37.0-rc1"),
        BINFMT: rows("deploy/v10.2.3-68", "desktop/v10.2.9-90", "buildkit/v10.2.9-90")}, GOOD)
    assert red == []
    assert ("BuildKit v0.35.2 → `v0.36.0`, released 2026-12-20, [notes](https://example.org/v0.36.0). "
            "A person moves it, in `.github/workflows/a.yaml`") in text
    assert "No update: binfmt v10.2.3-68" in text


def test_a_prerelease_is_no_update_and_a_later_build_is(tmp_path, repo):
    _, text = look(tmp_path, repo, {
        BUILDKIT: {"versions": rows("v0.35.2")["versions"] + rows("v0.36.0", prerelease=True)["versions"]},
        BINFMT: rows("deploy/v10.2.3-68", "deploy/v10.2.3-70", "deploy/v10.2.3-9")}, GOOD)
    assert "No update: BuildKit v0.35.2" in text
    assert "binfmt v10.2.3-68 → `deploy/v10.2.3-70`" in text


@pytest.mark.parametrize("sources, why", [
    (None, "Not looked at: BuildKit v0.35.2 ("),
    ({}, "Not looked at: BuildKit v0.35.2 (its source was not asked)"),
    ({BUILDKIT: {"error": "HTTP 500"}}, "Not looked at: BuildKit v0.35.2 (HTTP 500)"),
    ({BUILDKIT: rows("v0.36.0")}, "Not looked at: BuildKit v0.35.2 (its list does not have"),
    ({BUILDKIT: {"versions": [{}]}}, "Not looked at: BuildKit v0.35.2 ("),
    ({BUILDKIT: None}, "Not looked at: BuildKit v0.35.2 ("),
])
def test_what_could_not_be_read_is_never_fine_and_never_red(tmp_path, repo, sources, why):
    red, text = look(tmp_path, repo, sources, GOOD)
    assert red == []
    assert why in text
    assert "No update" not in text


def test_a_tool_that_moved_to_another_place_is_not_forgotten(tmp_path, repo):
    _, text = look(tmp_path, repo, {}, GOOD)
    assert "Not looked at: kind (no pin found in the repository)" in text
    assert "Not looked at: bootc-image-builder" in text


# --- the commits of the actions ----------------------------------------------------
def test_an_action_at_the_commit_of_its_version_is_fine(tmp_path, repo):
    red, text = look(tmp_path, repo, {}, GOOD)
    assert red == []
    assert "1 actions are at the commit of the version beside them" in text


@pytest.mark.parametrize("tag, said", [
    (OTHER, "that tag is the commit `%s`" % OTHER[:12]), (None, "its repository has no such tag")])
def test_an_action_at_another_commit_is_red(tmp_path, repo, tag, said):
    [red], text = look(tmp_path, repo, {}, {"docker/x-action v3.7.0": tag})
    assert red.startswith("docker/x-action v3.7.0 runs at the commit %s, and %s" % (SHA[:12], said))
    assert "`.github/workflows/a.yaml`" in red
    assert "are at the commit" not in text


@pytest.mark.parametrize("tags", [None, {}, []])
def test_an_action_that_could_not_be_asked_is_named(tmp_path, repo, tags):
    red, text = look(tmp_path, repo, {}, tags)
    assert red == []
    assert "Not looked at: the commits of docker/x-action v3.7.0" in text


# --- the facts ---------------------------------------------------------------------
def test_the_script_asks_each_repository_for_its_tags(tmp_path):
    """With repositories of its own in place of GitHub, and no answer from any source."""
    upgrade = tmp_path / "bootc" / "upgrade"
    shutil.copytree(UPGRADE, upgrade, ignore=shutil.ignore_patterns("__pycache__"))
    (upgrade / "fetch-upstream.py").write_text(
        "import sys\nsys.stdin.read()\nprint('{\"sources\": {}}')\n")
    folder = tmp_path / ".github" / "workflows"
    folder.mkdir(parents=True)
    server = tmp_path / "server"
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "GITHUB_SERVER": str(server),
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "x", "GIT_AUTHOR_EMAIL": "x@example.org",
           "GIT_COMMITTER_NAME": "x", "GIT_COMMITTER_EMAIL": "x@example.org"}

    def git(*command):
        return subprocess.run(["git", "-C", str(server / "own" / "one"), *command], env=env,
                              check=True, capture_output=True, text=True).stdout.strip()

    (server / "own" / "one").mkdir(parents=True)
    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "x")
    git("tag", "v1.0.0")
    git("tag", "-a", "-m", "x", "v2.0.0")      # its own object, and behind it the commit
    (folder / "a.yaml").write_text("".join("      - uses: own/%s@%s  # %s\n" % (name, SHA, version)
                                           for name, version in (("one", "v1.0.0"), ("one", "v2.0.0"),
                                                                 ("one", "v3.0.0"), ("gone", "v1.0.0"))))
    facts = tmp_path / "facts"
    facts.mkdir()
    done = subprocess.run(["bash", str(upgrade / "watch-facts" / "workflow-tools.sh"), str(facts)],
                          env=env, capture_output=True, text=True)
    assert done.returncode == 1, done.stderr
    assert "own/gone: its repository did not answer" in done.stderr
    commit = git("rev-parse", "HEAD")
    assert json.loads((facts / "action-tags.json").read_text()) == {
        "own/one v1.0.0": commit, "own/one v2.0.0": commit, "own/one v3.0.0": None}
    assert json.loads((facts / "workflow-tools.json").read_text()) == {"sources": {}}


def test_pypi_gives_the_day_of_a_version_and_leaves_out_what_was_withdrawn():
    def file(day, yanked=False):
        return [{"upload_time_iso_8601": day + "T10:11:12.131415Z", "yanked": yanked}]

    answer = {"releases": {"9.1.0": file("2026-06-19"), "9.1.1": file("2026-06-20", True), "9.3.0": []}}
    assert fetch("pypi:pytest", {"https://pypi.org/pypi/pytest/json": answer})["versions"] == [
        {"version": "9.1.0", "date": "2026-06-19T10:11:12Z", "url": "https://pypi.org/project/pytest/9.1.0/"}]
