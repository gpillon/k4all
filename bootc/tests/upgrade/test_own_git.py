"""A test that makes a repository writes into that one, also when the environment
names another: in a git hook, or when a person works from another folder. Without
the guard in the two conftest.py, `git init` changes the settings of the other
repository, and `git commit` goes onto its branch."""

import os
import subprocess
import sys

import pytest

from conftest import REPO

SUITES = [os.path.join(REPO, "bootc", "tests", "upgrade"),
          os.path.join(REPO, "k4all-anaconda-addon", "tests")]

# What the tests do that need a repository.
PROBE = '''
import os, subprocess

def git(*args):
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout.strip()

def test_a_repository_of_its_own(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "file").write_text("x")
    git("init", "-q", "-b", "main")
    git("config", "user.name", "x")
    git("config", "user.email", "x@example.invalid")
    git("add", ".")
    git("commit", "-qm", "of the test")
    git("tag", "v0.0.1")
    assert git("rev-parse", "--absolute-git-dir") == str(tmp_path / ".git")
    assert [name for name, value in os.environ.items() if %r in value] == []
'''


@pytest.fixture
def other(tmp_path):
    """The .git of a repository that has a second worktree, as a checkout of k4all can."""
    path = tmp_path / "other"
    for args in (["init", "-q", "-b", "main", path],
                 ["-C", path, "-c", "user.name=y", "-c", "user.email=y@example.invalid",
                  "commit", "-q", "--allow-empty", "-m", "theirs"],
                 ["-C", path, "worktree", "add", "-q", "-b", "work", tmp_path / "work"]):
        subprocess.run(["git", *args], check=True)
    return path / ".git"


def files(folder):
    return {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def probe(tmp_path, other, suite=None, **names):
    """Run PROBE with the conftest.py of a suite, or with none."""
    (tmp_path / "test_probe.py").write_text(PROBE % str(other))
    env = {name: value for name, value in os.environ.items() if not name.startswith("PYTEST_")}
    env.update({name: str(value) for name, value in names.items()}, PYTHONPATH=suite or "",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         *(["-p", "conftest"] if suite else []), "--basetemp", tmp_path / "base", "test_probe.py"],
        cwd=tmp_path, env=env, capture_output=True, text=True, check=False)


@pytest.mark.parametrize("suite", SUITES, ids=["upgrade", "addon"])
def test_no_test_writes_into_the_repository_that_the_environment_names(tmp_path, other, suite):
    before = files(other)
    proc = probe(
        tmp_path, other, suite, GIT_DIR=other / "worktrees" / "work", GIT_WORK_TREE=tmp_path / "work",
        GIT_COMMON_DIR=other, GIT_INDEX_FILE=other / "index", GIT_CONFIG=other / "config",
        GIT_OBJECT_DIRECTORY=other / "objects", GIT_ALTERNATE_OBJECT_DIRECTORIES=other / "objects",
        GIT_SHALLOW_FILE=other / "shallow", GIT_GRAFT_FILE=other / "info" / "grafts",
        GIT_NAMESPACE=other)
    assert proc.returncode == 0 and "1 passed" in proc.stdout, proc.stdout + proc.stderr
    assert files(other) == before


def test_without_the_guard_the_other_repository_is_changed(tmp_path, other):
    """What the test above would see: else it proves nothing."""
    proc = probe(tmp_path, other, GIT_DIR=other / "worktrees" / "work")
    assert proc.returncode == 1, proc.stdout + proc.stderr
    git = ["git", "-C", tmp_path / "work", "log", "-1", "--format=%s", "work"]
    assert subprocess.run(git, capture_output=True, text=True, check=True).stdout == "of the test\n"
    assert "bare = true" in (other / "config").read_text()
