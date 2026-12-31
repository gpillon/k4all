"""checks.yaml runs these tests in parts, one runner each: no test may get lost
between them, and `lint-and-test` may only be green when every part is."""

import json
import os
import re
import shutil
import subprocess
import sys

import pytest
import yaml

import parts
from test_lab_workflow import WORKFLOWS

HERE = os.path.dirname(os.path.abspath(__file__))
CONFTEST = "from parts import pytest_addoption, pytest_collection_modifyitems\n"
CHECKS = yaml.safe_load(WORKFLOWS["checks.yaml"])["jobs"]


@pytest.fixture
def suite(tmp_path):
    """A small suite of 9 tests in two files, which write down that they ran."""
    path = tmp_path / "suite"
    path.mkdir()
    shutil.copy(os.path.join(HERE, "parts.py"), path)
    (path / "conftest.py").write_text(CONFTEST)
    (path / "test_a.py").write_text(
        "import os, pytest\n"
        "def ran(name):\n"
        "    open(os.path.join(os.path.dirname(__file__), 'ran'), 'a').write(name + '\\n')\n"
        "@pytest.mark.parametrize('x', ['a::b', 'a/b.py', '[', 'e\\u0300 \\n', 'x y', '-', '7'])\n"
        "def test_a(x):\n    ran(repr(x))\n")
    (path / "test_b.py").write_text(
        "from test_a import ran\n"
        "class TestB:\n    def test_b(self):\n        ran('b')\n"
        "def test_c():\n    ran('c')\n")
    return path


def run(suite, *args):
    """(process, the part as the workflow gets it or None)"""
    output = suite.parent / "output"
    output.write_text("")
    env = {name: value for name, value in os.environ.items() if not name.startswith("PYTEST_")}
    proc = subprocess.run([sys.executable, suite / "parts.py", "--processes", "2", *args],
                          env=dict(env, GITHUB_OUTPUT=str(output)), cwd=suite.parent,
                          capture_output=True, text=True, check=False)
    lines = output.read_text().splitlines()
    return proc, dict(line.split("=", 1) for line in lines) if lines else None


def verdict(needs):
    return subprocess.run([sys.executable, os.path.join(HERE, "parts.py"), "--verdict"],
                          env=dict(os.environ, NEEDS=json.dumps(needs)),
                          capture_output=True, text=True, check=False)


def test_the_parts_together_run_every_test_once(suite):
    outputs = {}
    for part in ("1/4", "2/4", "3/4", "4/4"):
        proc, output = run(suite, part)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        outputs.update(output)
    ran = (suite / "ran").read_text().splitlines()
    assert len(ran) == len(set(ran)) == 9
    assert [json.loads(outputs["part-%d" % n])["ran"] for n in (1, 2, 3, 4)] == [3, 2, 2, 2]
    proc = verdict({"tests": {"result": "success", "outputs": outputs}})
    assert proc.returncode == 0, proc.stdout
    assert "9 tests ran in 4 parts, skipped: 0" in proc.stdout


def test_a_run_without_a_part_is_the_whole_suite(suite):
    proc, output = run(suite)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len((suite / "ran").read_text().splitlines()) == 9
    assert json.loads(output["part-1"])["of"] == 1


def test_a_new_file_is_taken_in_by_itself(suite):
    (suite / "test_new.py").write_text("def test_new():\n    pass\n")
    assert json.loads(run(suite, "1/2")[1]["part-1"])["tests"] == 10


@pytest.mark.parametrize("name, text", [
    ("test_new.py", "def test_new():\n    assert False\n"),
    ("test_new.py", "import no_such_module\n"),
    # a process of the tests dies in the middle
    ("test_new.py", "import os\ndef test_new():\n    os._exit(0)\n"),
    # there, but something keeps it from running
    ("conftest.py", CONFTEST.replace("pytest_collection_modifyitems", "part_of") + (
        "def pytest_collection_modifyitems(config, items):\n"
        "    if not config.option.collectonly:\n        del items[-1]\n")),
])
def test_a_part_that_did_not_run_its_tests_is_red(suite, name, text):
    if name == "conftest.py":
        text = text.replace("part_of", "pytest_collection_modifyitems as part_of")
    (suite / name).write_text(text)
    proc, output = run(suite)
    assert proc.returncode != 0 and output is None, proc.stdout


@pytest.mark.parametrize("conftest, test", [
    # as many tests as there are, but with other names
    (CONFTEST, "import time, pytest\n"
               "@pytest.mark.parametrize('x', [str(time.time_ns())])\ndef test_new(x):\n    pass\n"),
    # one of them twice
    (CONFTEST.replace("pytest_collection_modifyitems", "pytest_collection_modifyitems as part_of") + (
        "def pytest_collection_modifyitems(config, items):\n"
        "    if not config.option.collectonly:\n        items.append(items[0])\n"),
     "def test_new():\n    pass\n"),
], ids=["other names", "one twice"])
def test_a_part_that_ran_other_tests_than_its_own_is_red(suite, conftest, test):
    (suite / "conftest.py").write_text(conftest)
    (suite / "test_new.py").write_text(test)
    # one process: with more, xdist itself sees some of it
    proc, output = run(suite, "--processes", "1")
    assert "tests should have run, and" in proc.stdout, proc.stdout + proc.stderr
    assert proc.returncode == 1 and output is None


def test_a_part_says_what_was_skipped_and_the_last_job_is_red_for_it(suite):
    (suite / "test_new.py").write_text(
        "import pytest\n"
        "@pytest.mark.parametrize('x', [1, 2])\n"
        "@pytest.mark.skipif(True, reason='needs\\n yq')\ndef test_new(x):\n    pass\n"
        "def test_other():\n    pytest.skip('needs jq')\n")
    outputs = {}
    for part in ("1/2", "2/2"):
        proc, output = run(suite, part)
        assert proc.returncode == 0, proc.stdout + proc.stderr     # a person can go on without yq
        assert "SKIPPED" in proc.stdout and "test_new.py" in proc.stdout, "which tests"
        outputs.update(output)
    proc = verdict({"tests": {"result": "success", "outputs": outputs}})
    assert proc.returncode == 1 and "12 tests ran in 2 parts, skipped: 3" in proc.stdout
    [said] = [line for line in proc.stdout.splitlines() if line.startswith("::error::")]
    assert "3 tests were skipped" in said and "needs yq (2), needs jq (1)" in said
    assert "checks.yaml" in said


@pytest.mark.parametrize("above", [".", "a", "a/b"])
def test_pytest_starts_from_a_folder_above_too(suite, tmp_path, above):
    # a person or an editor: conftest.py is read after the options then
    (tmp_path / "a" / "b").mkdir(parents=True)
    shutil.move(suite, tmp_path / "a" / "b" / "suite")
    proc = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                           tmp_path / above], cwd=tmp_path, capture_output=True, text=True, check=False,
                          env={name: value for name, value in os.environ.items()
                               if not name.startswith("PYTEST_")})
    assert proc.returncode == 0 and "9 passed" in proc.stdout, proc.stdout + proc.stderr


def test_a_suite_without_tests_is_red(suite):
    for name in ("test_a.py", "test_b.py"):
        (suite / name).unlink()
    assert run(suite)[0].returncode != 0


@pytest.mark.parametrize("part", ["0/4", "5/4", "4", "1/0", "a/b", "1/4/4"])
def test_a_part_that_there_is_not_is_refused(suite, part):
    proc, output = run(suite, part)
    assert proc.returncode == 2 and output is None


# --- the verdict ---------------------------------------------------------------
def needs(**outputs):
    """What GitHub hands over when all is green: two parts of 9 tests."""
    one = {"part": 1, "of": 2, "tests": 9, "ran": 5, "skipped": {}, "list": "abc"}
    two = dict(one, part=2, ran=4)
    given = {"part-1": json.dumps(one), "part-2": json.dumps(dict(two, **outputs))}
    return {"lint": {"result": "success", "outputs": {}},
            "tests": {"result": "success", "outputs": given}}


def test_it_is_green_when_every_part_is():
    proc = verdict(needs())
    assert proc.returncode == 0 and "::error::" not in proc.stdout


def test_a_skipped_test_makes_it_red():
    proc = verdict(needs(skipped={"needs helm": 1}))
    assert proc.returncode == 1 and "needs helm (1)" in proc.stdout


@pytest.mark.parametrize("job", ["lint", "tests"])
@pytest.mark.parametrize("result", ["failure", "cancelled", "skipped", ""])
def test_a_job_that_is_not_green_makes_it_red(job, result):
    jobs = needs()
    jobs[job]["result"] = result
    proc = verdict(jobs)
    assert proc.returncode == 1 and "%s: %s" % (job, result) in proc.stdout


@pytest.mark.parametrize("change", [
    dict(list="abd"), dict(tests=10), dict(ran=3), dict(part=1), dict(of=3), dict(part=3)])
def test_parts_that_do_not_fit_together_are_red(change):
    # the list can differ: each part has a checkout of its own, and a tag that
    # somebody pushes in between can bring new tests
    proc = verdict(needs(**change))
    assert proc.returncode == 1 and "::error::" in proc.stdout


@pytest.mark.parametrize("gone", [["part-1"], ["part-1", "part-2"]])
def test_a_part_that_says_nothing_is_red(gone):
    jobs = needs()
    for name in gone:
        jobs["tests"]["outputs"][name] = ""
    assert verdict(jobs).returncode == 1
    for name in gone:
        del jobs["tests"]["outputs"][name]
    assert verdict(jobs).returncode == 1


def test_without_the_jobs_it_is_red():
    for jobs in ({}, {"lint": needs()["lint"]}):
        assert verdict(jobs).returncode == 1


# --- a pull request that changes only texts --------------------------------------
@pytest.fixture
def pull(suite, monkeypatch):
    """commit(files) makes the merge of a pull request that changes them, as GitHub checks it out."""
    def git(*args):
        subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=x@example.org", "-C", suite.parent,
                        *args], check=True, capture_output=True)

    def commit(*files):
        git("checkout", "-q", "-b", "change")
        for file in files:
            path = suite.parent / file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("new")
        git("add", "--", ".")
        git("commit", "-q", "--allow-empty", "-m", "change")
        git("checkout", "-q", "main")
        git("merge", "-q", "--no-ff", "-m", "merge", "change")

    (suite / "test_text.py").write_text(
        "import os, pytest\nfrom test_a import ran\nREPO = '.'\nPAGE = os.path.join(REPO, 'docs', 'x.md')\n"
        "@pytest.fixture\ndef page():\n    return PAGE\n"
        "def test_text(page):\n    ran('text')\n"
        "@pytest.mark.parametrize('x', [PAGE])\ndef test_each(x):\n    ran('each')\n"
        "def test_other():\n    ran('other')\n")
    (suite / "test_docs_x.py").write_text("from test_a import ran\ndef test_x():\n    ran('docs')\n")
    git("init", "-q", "-b", "main")
    (suite.parent / ".gitignore").write_text("output\nran\n__pycache__\n.pytest_cache\n")
    git("add", ".")
    git("commit", "-q", "-m", "base")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("GITHUB_WORKFLOW_REF", "o/r/.github/workflows/checks.yaml@refs/pull/1/merge")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(suite.parent / "output-summary"))
    return commit


def short(suite):
    """What ran, and the process of the verdict on it."""
    proc, output = run(suite, "--short")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    judge = subprocess.run(
        [sys.executable, suite / "parts.py", "--verdict", "--short"], capture_output=True, text=True, check=False,
        env=dict(os.environ, NEEDS=json.dumps({"tests": {"result": "success", "outputs": output}})))
    return sorted((suite / "ran").read_text().split("\n")[:-1]), judge


def test_only_texts_run_only_the_tests_that_read_them(suite, pull, monkeypatch):
    pull("docs/a/x.md", "README.md")
    ran, judge = short(suite)
    assert ran == ["docs", "each", "text"] and judge.returncode == 0, judge.stdout
    assert "the 3 tests that read them ran" in (suite.parent / "output-summary").read_text()
    # the same result in a run that needs all tests, and without --short
    [said] = [json.loads(run(suite, "--short")[1]["part-1"])]
    given = {"tests": {"result": "success", "outputs": {"part-1": json.dumps(said)}}}
    assert "needs all tests" in verdict(given).stdout and verdict(given).returncode == 1


@pytest.mark.parametrize("files", [
    [], ["docs/x.md", "bootc/x.py"], ["docs/x.md", "docs/x.py"], ["docs/errata/x.md"],
    ["bootc/README.md"], ["docs/x\ny.md"], ["AGENTS.md"]])
def test_anything_else_runs_all_tests(suite, pull, files):
    pull(*files)
    ran, judge = short(suite)
    assert len(ran) == 13 and judge.returncode == 0 and "only texts" not in judge.stdout, judge.stdout


@pytest.mark.parametrize("name, value", [
    ("GITHUB_EVENT_NAME", "push"), ("GITHUB_EVENT_NAME", "schedule"), ("GITHUB_EVENT_NAME", ""),
    # workflow_call: GitHub names the workflow that calls
    ("GITHUB_WORKFLOW_REF", "o/r/.github/workflows/build.yaml@refs/heads/main")])
def test_a_run_for_main_a_tag_or_the_night_is_never_short(suite, pull, monkeypatch, name, value):
    pull("docs/x.md")
    monkeypatch.setenv(name, value)
    assert len(short(suite)[0]) == 13


def test_when_git_cannot_say_what_changes_all_tests_run(suite, pull):
    # no merge: the last commit alone is not the whole pull request
    assert len(short(suite)[0]) == 13


# --- the workflow --------------------------------------------------------------
def test_the_required_check_waits_for_every_other_job_and_is_never_skipped():
    # The rules of main ask for a check with this name. GitHub takes one that is
    # skipped for passed, and without always() a job is skipped when one before it
    # is red.
    last = CHECKS["lint-and-test"]
    assert last["name"] == "lint-and-test" and "strategy" not in last
    assert sorted(last["needs"]) == sorted(set(CHECKS) - {"lint-and-test"})
    assert last["if"] == "${{ always() }}"
    # the other one asks whether this is a rehearsal (test_rehearsal_pins.py)
    [judge] = [step for step in last["steps"] if "run" in step and "rehearsal-pins" not in step["run"]]
    assert judge["run"] == "python3 bootc/tests/upgrade/parts.py --verdict --short"
    assert judge["env"] == {"NEEDS": "${{ toJSON(needs) }}"}
    for job in CHECKS.values():
        assert "continue-on-error" not in job
        assert not any("continue-on-error" in step for step in job["steps"])


def test_no_other_job_can_be_skipped():
    for name, job in CHECKS.items():
        assert name == "lint-and-test" or not {"if", "needs"} & set(job), name


def test_the_workflow_starts_every_part_and_hears_from_each():
    job = CHECKS["tests"]
    numbers = job["strategy"]["matrix"]["part"]
    assert list(job["strategy"]["matrix"]) == ["part"]
    assert numbers == list(range(1, len(numbers) + 1))
    [step] = [step for step in job["steps"] if step.get("id") == "part"]
    assert step["run"] == \
        "python3 bootc/tests/upgrade/parts.py ${{ matrix.part }}/${{ strategy.job-total }} --short"
    assert job["outputs"] == {"part-%d" % n: "${{ steps.part.outputs.part-%d }}" % n
                              for n in numbers}


def test_what_runs_the_tests_has_a_fixed_version():
    # a new pytest must not turn the required check red on a day of its own choice
    for name in ("tests", "lint"):
        installs = [step["run"] for step in CHECKS[name]["steps"] if "pip install" in step.get("run", "")]
        [install] = [run for run in installs if "pytest" in run]
        assert all("--require-hashes" in run for run in installs if run != install)
        assert set(re.findall(r"\b(?:pytest\S*|execnet\S*)", install)) \
            == set(re.findall(r"\b(?:pytest(?:-xdist)?|execnet)==[\d.]+(?!\S)", install)), install


def test_a_test_belongs_to_one_part():
    for of in range(1, 8):
        found = [test for part in range(1, of + 1) for test in parts.of_part(range(50), part, of)]
        assert sorted(found) == list(range(50))
