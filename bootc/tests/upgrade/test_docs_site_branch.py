# SPDX-License-Identifier: GPL-3.0-or-later
"""The branch docs-site (k4all#542) with real repositories, its way into the site that the status
page publishes, and the workflow. The status page never waits for the documentation, and never
fails with it."""

import glob
import json
import os
import shutil
import subprocess
import time

import pytest
import yaml

from conftest import REPO
from planner import UPGRADE
from test_docs_site import entry, site
from test_lab_workflow import WORKFLOWS
from test_workflow_rights import Context, value

from docs_site import BRANCH, branch

ALONE = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull, "GIT_AUTHOR_NAME": "a",
         "GIT_AUTHOR_EMAIL": "a@b.c", "GIT_COMMITTER_NAME": "a", "GIT_COMMITTER_EMAIL": "a@b.c"}


class Place:
    """A server with main, and the checkouts of jobs."""

    def __init__(self, path):
        self.path, self.origin = path, path / "origin.git"
        self.env = {**{key: text for key, text in os.environ.items() if not key.startswith("GITHUB_")},
                    **ALONE}
        first = path / "first"
        programs = first / "bootc/upgrade"
        shutil.copytree(os.path.join(UPGRADE, "docs_site"), programs / "docs_site",
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(os.path.join(UPGRADE, "release_planner"), programs / "release_planner",
                        ignore=shutil.ignore_patterns("__pycache__"))
        for name in glob.glob(os.path.join(UPGRADE, "docs-site*")):
            shutil.copy(name, programs)
        self.git("init", "-q", "--bare", "-b", "main", self.origin)
        self.git("init", "-q", "-b", "main", first)
        self.git("add", "-A", cwd=first)
        self.git("commit", "-q", "-m", "main", cwd=first)
        self.git("push", "-q", self.origin, "main", cwd=first)

    def git(self, *words, cwd=None):
        return subprocess.run(["git", *map(str, words)], cwd=cwd or self.path, env=self.env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def job(self, name):
        self.git("clone", "-q", self.origin, self.path / name)
        return self.path / name

    def script(self, name, *words, checkout=None, **env):
        folder = checkout / "bootc/upgrade" if checkout else UPGRADE
        return subprocess.run(["bash", os.path.join(folder, name), *map(str, words)], cwd=self.path,
                              env={**self.env, **env}, capture_output=True, text=True, check=False)

    def write(self, name, kinds, build, checkout=None, **env):
        """What the job "write" does: {version: kind} is the plan."""
        plan = self.path / (name + ".json")
        plan.write_text(json.dumps({"releases": [entry(*one) for one in kinds.items()], "build": build}))
        new = self.path / (name + "-new")
        new.mkdir()
        for version in build:
            site(new / version)
        return self.script("docs-site-write.sh", plan, new, checkout=checkout or self.job(name), **env)

    def tip(self, ref=BRANCH):
        return self.git("--git-dir", self.origin, "rev-parse", "--verify", "-q", "refs/heads/" + ref)

    def files(self):
        return self.git("--git-dir", self.origin, "ls-tree", "-r", "--name-only", BRANCH).splitlines()


@pytest.fixture
def place(tmp_path):
    return Place(tmp_path)


# --- the writer ------------------------------------------------------------------------------------
def test_the_first_run_makes_the_branch_and_the_next_ones_replace_it(place):
    main = place.tip("main")
    done = place.write("one", {"v2.8.1": "latest"}, ["v2.8.1"])
    assert done.returncode == 0, done.stderr
    assert {"v2.8.1/index.html", "versions.json", "latest/networking/index.html", "404.html"} <= set(place.files())
    assert not [name for name in place.files() if name.startswith("bootc/")]
    first = place.tip()

    done = place.write("two", {"v2.8.2": "next", "v2.8.1": "latest"}, ["v2.8.2"],
                       GITHUB_RUN_ID="7", GITHUB_REPOSITORY="a/b")
    assert done.returncode == 0, done.stderr
    assert {"v2.8.1/index.html", "v2.8.2/index.html"} <= set(place.files()) and place.tip() != first
    # one commit, so a clone of the repository does not carry every build of the past
    assert place.git("--git-dir", place.origin, "rev-list", "--count", BRANCH) == "1"
    told = place.git("--git-dir", place.origin, "log", "-1", "--format=%an %B", BRANCH)
    assert told.startswith("github-actions[bot] ") and "https://github.com/a/b/actions/runs/7" in told
    assert place.tip("main") == main


def test_nothing_is_pushed_when_nothing_changed(place):
    place.write("one", {"v2.8.1": "latest"}, ["v2.8.1"])
    before = place.tip()
    done = place.write("two", {"v2.8.1": "latest"}, [])
    assert done.returncode == 0 and "has all of it already" in done.stdout and place.tip() == before


def test_a_run_that_was_overtaken_changes_nothing(place):
    place.write("one", {"v2.8.1": "latest"}, ["v2.8.1"])
    slow = place.job("slow")
    # somebody writes between the reading and the push of this one
    hook = slow / ".git/hooks/pre-push"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/bash\ngit --git-dir '%s' update-ref refs/heads/%s refs/heads/main\n"
                    % (place.origin, BRANCH))
    hook.chmod(0o755)
    done = place.write("two", {"v2.8.2": "next", "v2.8.1": "latest"}, ["v2.8.2"], checkout=slow)
    assert done.returncode != 0 and place.tip() == place.tip("main")


def test_what_has_a_fault_is_not_written(place):
    place.write("one", {"v2.8.1": "latest"}, ["v2.8.1"])
    before = place.tip()
    done = place.write("two", {"v2.8.2": "next", "v2.8.1": "latest"}, [])
    assert done.returncode == 1 and "v2.8.2 is not on the branch" in done.stderr and place.tip() == before


def test_no_answer_is_not_the_same_as_no_branch(place):
    checkout, empty = place.job("one"), place.path / "empty"
    empty.mkdir()
    done = place.script("docs-site-read.sh", empty, checkout=checkout)
    assert (done.returncode, done.stdout) == (0, "")
    place.git("remote", "set-url", "origin", place.path / "gone.git", cwd=checkout)
    assert place.script("docs-site-read.sh", empty, checkout=checkout).returncode == 1
    # so a run without an answer never begins from nothing
    assert place.write("two", {"v2.8.1": "latest"}, ["v2.8.1"], checkout=checkout).returncode == 1


def test_the_push_names_one_branch():
    with open(os.path.join(UPGRADE, "docs-site-write.sh"), encoding="utf-8") as opened:
        [push] = [line for line in opened if line.lstrip().startswith("git push")]
    assert push.split()[3:] == ['--force-with-lease="refs/heads/${branch}:${tip}"', "origin",
                                '"${commit}:refs/heads/${branch}"']
    for name in ("docs-site-write.sh", "docs-site-read.sh", "docs-site-add.sh"):
        with open(os.path.join(UPGRADE, name), encoding="utf-8") as opened:
            text = opened.read()
        assert "branch=%s " % BRANCH in text or "--branch %s " % BRANCH in text, name


# --- the way into the site of the status page ------------------------------------------------------------
@pytest.fixture
def status(tmp_path):
    folder = tmp_path / "site"
    folder.mkdir()
    (folder / "index.html").write_text("the status page")
    (folder / "status.json").write_text("{}")
    return folder


def add(place, status, remote=None, **env):
    done = place.script("docs-site-add.sh", status, DOCS_SITE_REMOTE=str(remote or place.origin), **env)
    # whatever happened: it is green, and the page is as it was
    assert done.returncode == 0
    assert (status / "index.html").read_text() == "the status page"
    assert (status / "status.json").read_text() == "{}"
    assert {path.name for path in status.iterdir()} == {"index.html", "status.json", "docs", "404.html"}
    assert not glob.glob(str(status) + ".docs.*")
    return done


def is_the_page_that_says_so(status, done):
    assert "::warning title=Documentation site::" in done.stdout
    assert [path.name for path in (status / "docs").iterdir()] == ["index.html"]
    return "github.com/gpillon/k4all" in (status / "docs" / "index.html").read_text()


def test_the_documentation_is_added(place, status):
    place.write("one", {"v2.8.1": "latest"}, ["v2.8.1"])
    done = add(place, status)
    assert "::warning" not in done.stdout
    assert (status / "docs/v2.8.1/networking/index.html").is_file() and not (status / "docs/.git").exists()
    assert not (status / "docs/404.html").exists()      # GitHub Pages looks for it at the root


def test_without_the_branch_the_page_is_published_as_always(place, status):
    assert is_the_page_that_says_so(status, add(place, status))


def test_with_a_broken_branch_too(place, status):
    broken = place.job("broken")
    place.git("push", "-q", "origin", "HEAD:refs/heads/" + BRANCH, cwd=broken)
    assert is_the_page_that_says_so(status, add(place, status))


def test_with_a_server_that_does_not_answer_too(place, status):
    folder = place.path / "slow"
    folder.mkdir()
    (folder / "git").write_text("#!/bin/bash\nexec sleep 60\n")
    (folder / "git").chmod(0o755)
    before = time.monotonic()
    done = add(place, status, DOCS_SITE_WAIT="1", PATH="%s:%s" % (folder, os.environ["PATH"]))
    assert is_the_page_that_says_so(status, done) and time.monotonic() - before < 20


def test_the_jobs_that_publish_need_nothing_but_python(place, status):
    folder = place.path / "none"
    folder.mkdir()
    (folder / "yaml.py").write_text("raise ImportError('no PyYAML')\n")
    done = place.write("one", {"v2.8.1": "latest"}, ["v2.8.1"], PYTHONPATH=str(folder))
    assert done.returncode == 0, done.stderr
    assert "::warning" not in add(place, status, PYTHONPATH=str(folder)).stdout


def test_a_folder_that_is_not_there_is_no_error(place):
    assert place.script("docs-site-add.sh", place.path / "nowhere").returncode == 0


def test_a_link_on_the_branch_is_not_published(tmp_path):
    output = tmp_path / "out"
    output.mkdir()
    site(tmp_path / "new" / "v2.8.1")
    branch.assemble({"releases": [entry("v2.8.1", "latest")], "build": ["v2.8.1"]}, tmp_path / "no",
                    tmp_path / "new", output)
    (output / "v2.8.1" / "x.txt").symlink_to("/etc/passwd")
    assert branch.look(output) == ["v2.8.1/x.txt is a link"]


# --- the workflow ---------------------------------------------------------------------------------------------
WORKFLOW = yaml.safe_load(WORKFLOWS["docs-site.yaml"])
PAGE = yaml.safe_load(WORKFLOWS["status-page.yaml"])


def words(job):
    return yaml.safe_dump(WORKFLOW["jobs"][job])


def test_npm_runs_without_a_right_and_without_a_secret():
    npm = [name for name in WORKFLOW["jobs"] if "npm" in words(name) or "docs-site-build.sh" in words(name)]
    assert npm == ["build"]
    job = WORKFLOW["jobs"]["build"]
    assert job["permissions"] == {"contents": "read"} and "environment" not in job
    assert not [word for word in ("secrets.", "github.token", "GH_TOKEN") if word in words("build")]
    [checkout] = [step for step in job["steps"] if "checkout" in step.get("uses", "")]
    assert checkout["with"]["persist-credentials"] is False
    # what stands in the lock file, and no program that a package brings along
    [install] = [step["run"] for step in job["steps"] if "npm" in step.get("run", "")]
    assert install.startswith("npm ci --ignore-scripts")
    # and the job that writes takes the files, and no code, from there
    assert "docs-site-write.sh" in words("write") and "setup-node" not in words("write")


def test_no_text_of_a_person_is_part_of_a_script():
    assert not [step["run"] for job in WORKFLOW["jobs"].values() for step in job["steps"]
                if "${{" in step.get("run", "")]


def start(number=1, **run):
    """What GitHub says about a run: after another workflow, or without one."""
    return {"github": Context(ref="refs/heads/main", run_id=number,
                              event={"workflow_run": run} if run else {})}


def test_a_push_and_a_person_start_the_plan():
    assert value(WORKFLOW["jobs"]["plan"]["if"], start())


@pytest.mark.parametrize("workflow, branch_of_it, result, goes", [
    ("Build K4All", "v2.8.3", "success", True), ("Build K4All", "main", "success", False),
    ("Build K4All", "ra/x", "failure", False), ("Promotion", "main", "success", True),
    ("Promotion", "main", "skipped", False), ("Approval", "main", "success", True)])
def test_only_what_can_make_a_release_starts_it(workflow, branch_of_it, result, goes):
    now, later = [start(number, name=workflow, conclusion=result, head_branch=branch_of_it)
                  for number in (1, 2)]
    assert bool(value(WORKFLOW["jobs"]["plan"]["if"], now)) is goes
    # a run that does nothing never takes the place of one that waits
    group = WORKFLOW["concurrency"]["group"]
    assert (value(group, now) == value(group, later)) is goes


@pytest.mark.parametrize("built, work, ref, goes", [
    ("success", "true", "main", True), ("skipped", "true", "main", True), ("failure", "true", "main", False),
    ("cancelled", "true", "main", False), ("skipped", "false", "main", False), ("success", "true", "x", False)])
def test_when_the_branch_is_written(built, work, ref, goes):
    text = WORKFLOW["jobs"]["write"]["if"].replace("cancelled()", "false")
    contexts = {"github": Context(ref="refs/heads/" + ref), "needs": Context(
        plan={"result": "success", "outputs": {"work": work}}, build={"result": built})}
    assert bool(value(text, contexts)) is goes


def test_the_workflow_runs_when_its_files_change():
    paths = WORKFLOW[True]["push"]["paths"]
    assert all(glob.glob(os.path.join(REPO, path), recursive=True) for path in paths)
    # any page of docs/ can be one that a release takes from main
    assert {"docs/**", "docs-site/**"} <= set(paths) and WORKFLOW[True]["push"]["branches"] == ["main"]
    names = {yaml.safe_load(text)["name"] for text in WORKFLOWS.values()}
    assert set(WORKFLOW[True]["workflow_run"]["workflows"]) <= names
    # and after it the page publishes what it wrote
    assert WORKFLOW["name"] in PAGE[True]["workflow_run"]["workflows"]


def test_the_page_is_published_whatever_the_documentation_does():
    job = PAGE["jobs"]["publish"]
    names = [step["name"] for step in job["steps"]]
    first, last = names.index("Check that it is the page"), names.index("Upload it for GitHub Pages")
    ours = job["steps"][first + 1:last]
    assert len(ours) == 2 and "docs-site-add.sh" in ours[1]["run"]
    assert all(step["continue-on-error"] is True and step["timeout-minutes"] <= 4 for step in ours)
    # the script ends by itself before GitHub ends it: two tries, the check, the page in its place
    assert 2 * (80 + 5) + 40 + 20 <= ours[1]["timeout-minutes"] * 60
    assert sum(step["timeout-minutes"] for step in ours) + 15 <= job["timeout-minutes"]
