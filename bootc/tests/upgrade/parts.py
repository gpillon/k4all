#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The tests of this directory, in parts for more than one machine (checks.yaml).

    parts.py              every test, in one process per CPU
    parts.py 2/4          every fourth test, from the second on
    parts.py --verdict    did all parts together run every test, and skip none?
                          $NEEDS has the jobs of the workflow, as GitHub's
                          toJSON(needs)
    --short               for both: when this run is the one of a pull request that
                          changes only texts, only the tests that read them. In
                          doubt, and for every other run, all tests

pytest says which tests there are, so a new file is taken in by itself, and there
is no list to keep. A run compares what ran with what pytest found before. The
verdict compares what the parts found, each on a machine of its own.

Exit codes: 0 every test ran and is green, else not 0.
"""

import argparse
import ast
import collections
import functools
import hashlib
import importlib.util
import itertools
import json
import os
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ElementTree

SUITE = os.path.dirname(os.path.abspath(__file__))
# Not docs/errata/: a program follows what those files say.
TEXTS = re.compile(r"docs/(?!errata/)([\w.-]+/)*[\w.-]+\.md|(README|CONTRIBUTING|GLOSSARY)\.md", re.ASCII)
# How a test names a text of this repository, or asks git for all files.
NAMES_A_TEXT = re.compile(r"""REPO, *["'](docs["'/]|(README|CONTRIBUTING|GLOSSARY)\.md)|^DOCS = "docs/|ls-files""", re.M)
# It copies the texts into repositories of its own and says nothing about them, and
# takes 40 minutes of a processor. test_release_planner_release_ladder.py has the table.
ONLY_COPIES = {"test_cluster_track_cut.py"}


def of_part(tests, part, of):
    """One by one in turn: the slow tests stand next to each other."""
    return tests[part - 1::of]


def a_part(text):
    found = re.fullmatch(r"(\d+)/(\d+)", text)
    part, of = map(int, found.groups()) if found else (0, 0)
    if not 1 <= part <= of:
        raise argparse.ArgumentTypeError("not a part: %s" % text)
    return part, of


# --- a pull request that changes only texts ---------------------------------------
def only_texts():
    """In doubt: no. build.yaml calls checks.yaml for main, tags and the nightly run,
    and the release takes that result as proof: those are never short."""
    if (os.environ.get("GITHUB_EVENT_NAME") != "pull_request"
            or "/.github/workflows/checks.yaml@" not in os.environ.get("GITHUB_WORKFLOW_REF", "")):
        return False

    def git(*args):
        return subprocess.run(["git", "-C", SUITE, *args], check=True, stdout=subprocess.PIPE).stdout.decode()
    try:
        # GitHub checks out the merge of the pull request into its base
        _, base, _ = git("rev-list", "--parents", "-n", "1", "HEAD").split()
        changed = git("diff", "--raw", "--no-renames", "-z", base, "HEAD").split("\0")[:-1]
    except (OSError, ValueError, subprocess.CalledProcessError) as err:
        print("all tests: nobody can say which files change: %s" % err)
        return False
    # ":100644 100644 <old> <new> M", then the path. Another mode is a link or a program.
    return bool(changed) and all(
        re.match(r":(100644|000000) (100644|000000) ", mode) and TEXTS.fullmatch(path)
        for mode, path in zip(changed[::2], changed[1::2], strict=True))


@functools.cache
def names_with_texts(path):
    """What stands at the top of a test file and names a text, itself or through
    another name of the file: a constant, a fixture, a helper."""
    with open(path, encoding="utf-8") as fh:
        source = fh.read()
    lines, named = source.splitlines(), collections.defaultdict(str)
    for node in ast.parse(source).body:
        first = min([node.lineno] + [at.lineno for at in getattr(node, "decorator_list", [])])
        for name in [node.name] if hasattr(node, "name") else [
                part.id for part in ast.walk(node)
                if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Store)]:
            named[name] += "\n".join(lines[first - 1:node.end_lineno]) + "\n"
    found, more = set(), {name for name, text in named.items() if NAMES_A_TEXT.search(text)}
    while more:
        found |= more
        more = {name for name, text in named.items()
                if name not in found and found & set(re.findall(r"\w+", text))}
    return found


def reads_texts(item):
    name = item.nodeid.split("[")[0].split("::")[1]
    if item.path.name in ONLY_COPIES:
        return False
    return item.path.name.startswith("test_docs_") or name in names_with_texts(item.path)


# --- in pytest: conftest.py imports these two ------------------------------------
def pytest_addoption(parser):
    parser.addoption("--part", type=a_part, metavar="N/ALL",
                     help="only every ALL-th test, from the N-th on")
    parser.addoption("--texts", action="store_true", help="only the tests that read the documentation")


def pytest_collection_modifyitems(config, items):
    # pytest that starts from a folder above reads conftest.py too late for options
    if config.getoption("--texts", False):
        chosen = [reads_texts(item) for item in items]
        config.hook.pytest_deselected(items=[item for item, is_in in zip(items, chosen) if not is_in])
        items[:] = itertools.compress(items, chosen)
    part = config.getoption("--part", None)
    if part:
        items[:] = of_part(items, *part)


# --- the run of a part -----------------------------------------------------------
def pytest_with(*args, **kwargs):
    return subprocess.run([sys.executable, "-m", "pytest", "-q", *args, SUITE], check=False, **kwargs)


def all_tests(*only):
    """The ids of all tests in pytest's order, or None when it does not say."""
    proc = pytest_with("--collect-only", "--disable-warnings", *only, stdout=subprocess.PIPE, text=True)
    tests = proc.stdout.split("\n\n")[0].splitlines()
    if proc.returncode or not re.search(r"^%d(/\d+)? tests? collected " % len(tests), proc.stdout, re.M):
        print(proc.stdout)
        return None
    return tests


def in_the_report(test):
    """(classname, name) of a test in pytest's JUnit report."""
    path, bracket, values = test.partition("[")
    names = path.split("::")
    names[0] = names[0].removesuffix(".py").replace("/", ".")
    return ".".join(names[:-1]), names[-1] + bracket + values


def run(part, of, processes, short=False):
    only = ["--texts"] if short and only_texts() else []
    if only:
        print("only texts change: only the tests that read them", flush=True)
    tests = all_tests(*only)
    if tests is None:
        return error("pytest cannot say which tests there are")
    options = [*only, "--part=%d/%d" % (part, of), "--durations=20", "-rs"]
    if importlib.util.find_spec("xdist"):
        # the next free process takes the next test: some take a second, some a minute
        options += ["-n", str(processes), "--dist", "worksteal"]
    else:
        print("one process: pytest-xdist is not installed", flush=True)
    with tempfile.TemporaryDirectory() as work:
        report = os.path.join(work, "report.xml")
        status = pytest_with("--junitxml=" + report, *options).returncode
        if status:
            return status
        cases = list(ElementTree.parse(report).iter("testcase"))
    ran = sorted((case.get("classname"), case.get("name")) for case in cases)
    mine = sorted(map(in_the_report, of_part(tests, part, of)))
    if ran != mine:
        return error("%d tests should have run, and %d did. For example: %s" % (
            len(mine), len(ran), sorted(set(mine) ^ set(ran))[:5]))
    skipped = collections.Counter(
        " ".join((case.find("skipped").get("message") or "no reason").split())[:200]
        for case in cases if case.find("skipped") is not None)
    said = {"part": part, "of": of, "tests": len(tests), "ran": len(ran), "skipped": skipped,
            "texts": bool(only), "list": hashlib.sha256("\n".join(tests).encode()).hexdigest()}
    print("part %d of %d: %d of %d tests ran, %d of them skipped" % (
        part, of, len(ran), len(tests), sum(skipped.values())))
    if "GITHUB_OUTPUT" in os.environ:
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
            fh.write("part-%d=%s\n" % (part, json.dumps(said)))
    return 0


# --- the verdict -----------------------------------------------------------------
def error(text):
    print("::error::" + text)
    return 1


def verdict(needs, short=False):
    red = ["%s: %s" % (name, job["result"]) for name, job in needs.items()
           if job["result"] != "success"]
    if red:
        return error("not every job is green: " + ", ".join(red))
    outputs = needs.get("tests", {}).get("outputs", {})
    parts = [json.loads(outputs[name]) for name in sorted(outputs) if outputs[name]]
    for part in parts:
        print("part %(part)d of %(of)d: %(ran)d of %(tests)d tests, list %(list).12s" % part)
    if not parts:
        return error("no part of the tests says that it ran")
    if len({(part["of"], part["tests"], part["list"]) for part in parts}) > 1:
        return error("the parts did not find the same tests. If somebody pushed a tag meanwhile, start "
                     "all jobs again. If not, a test has a name that changes, for example with the time")
    texts = any(part.get("texts") for part in parts)
    if texts and not (short and only_texts()):
        return error("only the tests that read the texts ran, and this run needs all tests")
    if sorted(part["part"] for part in parts) != list(range(1, parts[0]["of"] + 1)):
        return error("not every part says that it ran")
    ran = sum(part["ran"] for part in parts)
    if ran != parts[0]["tests"]:
        return error("%d tests ran, and there are %d" % (ran, parts[0]["tests"]))
    skipped = sum((collections.Counter(part["skipped"]) for part in parts), collections.Counter())
    print("%d tests ran in %d parts, skipped: %d" % (ran, len(parts), sum(skipped.values())))
    if skipped:
        # They skip themselves for a person's computer. The runner has all that they need.
        return error("%d tests were skipped, so nobody knows whether they are green. The runner lacks "
                     "what they need, for example a tool: put it back in checks.yaml. The reasons: %s. "
                     "The logs of the parts name the tests (SKIPPED)" % (
                         sum(skipped.values()),
                         ", ".join("%s (%d)" % reason for reason in skipped.most_common())))
    if texts:
        said = ("This pull request changes only texts: the %d tests that read them ran, and the linters. "
                "All tests run on main after the merge." % ran)
        print(said)
        if "GITHUB_STEP_SUMMARY" in os.environ:
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
                fh.write(said + "\n")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("part", nargs="?", type=a_part, default=(1, 1), metavar="N/ALL")
    parser.add_argument("--processes", type=int, default=len(os.sched_getaffinity(0)),
                        help="at the same time (default: one per CPU)")
    parser.add_argument("--verdict", action="store_true")
    parser.add_argument("--short", action="store_true",
                        help="only the tests that read the texts, for a pull request that changes nothing else")
    args = parser.parse_args()
    if args.verdict:
        return verdict(json.loads(os.environ["NEEDS"]), args.short)
    return run(*args.part, args.processes, args.short)


if __name__ == "__main__":
    sys.exit(main())
