#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The tests of this directory, in parts for more than one machine (checks.yaml).

    parts.py              every test, in one process per CPU
    parts.py 2/4          every fourth test, from the second on
    parts.py --verdict    did all parts together run every test, and skip none?
                          $NEEDS has the jobs of the workflow, as GitHub's
                          toJSON(needs)

pytest says which tests there are, so a new file is taken in by itself, and there
is no list to keep. A run compares what ran with what pytest found before. The
verdict compares what the parts found, each on a machine of its own.

Exit codes: 0 every test ran and is green, else not 0.
"""

import argparse
import collections
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ElementTree

SUITE = os.path.dirname(os.path.abspath(__file__))


def of_part(tests, part, of):
    """One by one in turn: the slow tests stand next to each other."""
    return tests[part - 1::of]


def a_part(text):
    found = re.fullmatch(r"(\d+)/(\d+)", text)
    part, of = map(int, found.groups()) if found else (0, 0)
    if not 1 <= part <= of:
        raise argparse.ArgumentTypeError("not a part: %s" % text)
    return part, of


# --- in pytest: conftest.py imports these two ------------------------------------
def pytest_addoption(parser):
    parser.addoption("--part", type=a_part, metavar="N/ALL",
                     help="only every ALL-th test, from the N-th on")


def pytest_collection_modifyitems(config, items):
    # pytest that starts from a folder above reads conftest.py too late for options
    part = config.getoption("--part", None)
    if part:
        items[:] = of_part(items, *part)


# --- the run of a part -----------------------------------------------------------
def pytest_with(*args, **kwargs):
    return subprocess.run([sys.executable, "-m", "pytest", "-q", *args, SUITE], check=False, **kwargs)


def all_tests():
    """The ids of all tests in pytest's order, or None when it does not say."""
    proc = pytest_with("--collect-only", "--disable-warnings", stdout=subprocess.PIPE, text=True)
    tests = proc.stdout.split("\n\n")[0].splitlines()
    if proc.returncode or not re.search(r"^%d tests? collected in " % len(tests), proc.stdout, re.M):
        print(proc.stdout)
        return None
    return tests


def in_the_report(test):
    """(classname, name) of a test in pytest's JUnit report."""
    path, bracket, values = test.partition("[")
    names = path.split("::")
    names[0] = names[0].removesuffix(".py").replace("/", ".")
    return ".".join(names[:-1]), names[-1] + bracket + values


def run(part, of, processes):
    tests = all_tests()
    if tests is None:
        return error("pytest cannot say which tests there are")
    options = ["--part=%d/%d" % (part, of), "--durations=20", "-rs"]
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
            "list": hashlib.sha256("\n".join(tests).encode()).hexdigest()}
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


def verdict(needs):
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
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("part", nargs="?", type=a_part, default=(1, 1), metavar="N/ALL")
    parser.add_argument("--processes", type=int, default=len(os.sched_getaffinity(0)),
                        help="at the same time (default: one per CPU)")
    parser.add_argument("--verdict", action="store_true")
    args = parser.parse_args()
    if args.verdict:
        return verdict(json.loads(os.environ["NEEDS"]))
    return run(*args.part, args.processes)


if __name__ == "__main__":
    sys.exit(main())
