"""watch-facts/advisories.sh: what it asks about the holes that cross a security
border, and what it leaves for the planner (release_planner/guest_escapes.py).

Stand-ins on PATH take the place of curl, docker, skopeo, git and gh: nothing here
reaches the network. The versions of KubeVirt (v9.x) are made up.
"""

import json
import os
import subprocess
import sys
import time

import pytest
import yaml

import test_latest_release as latest_tests
from conftest import REPO
from planner import UPGRADE

hub = latest_tests.hub      # the fixture: a gh, a git and more on PATH
OSV = "https://api.osv.dev/v1/query"
RED_HAT = "https://access.redhat.com/hydra/rest/securitydata/"
LIST = RED_HAT + "cve.json?package=qemu-kvm&after=2024-01-01&per_page=1000"
SPEC = "https://gitlab.com/redhat/centos-stream/rpms/qemu-kvm/-/raw/c%ss/qemu-kvm.spec"
CVE_RECORD = "https://cveawg.mitre.org/api/cve/%s"
BODHI = "https://bodhi.fedoraproject.org/updates/?releases=F45&%spackages=kernel&rows_per_page=%s"

STAND_INS = {
    # osv: {"version token": the answer}; web: {address: the answer, or a text}
    "curl": """
[url] = [arg for arg in args if arg.startswith("https://")]
out = args[args.index("-o") + 1]
if url == %r:
    asked = json.load(sys.stdin)
    assert asked["package"] == {"ecosystem": "Linux", "name": "Kernel"}
    answer = api["osv"].get("%%s %%s" %% (asked["version"], asked.get("page_token", "")))
else:
    answer = web.get(url)
if answer is None:
    sys.exit(22)
open(out, "w").write(answer if isinstance(answer, str) else json.dumps(answer))
if "-w" in args:
    print(200)
""" % OSV,
    "docker": """
print(" ".join(args), file=open(%r, "a"))
if args[0] == "run" and "rpm" in args:
    print("kernel-core\\t7.3.9-300.fc45")
elif args[0] == "run":
    assert args[-1] == "--version" and args[args.index("--entrypoint") + 1] == "/usr/libexec/qemu-kvm"
    print("QEMU emulator version 1 (qemu-kvm-%%s)\\nCopyright" %% api["qemu"][args[-2].split(":")[1]])
""",
    "skopeo": """
assert args[-1] == "docker://quay.io/fedora/fedora-bootc:45", args
print(json.dumps({"config": {"Labels": api["base"]}}))
""",
    "git": """
print("spec: {components: {kubevirt: {version: v9.1.0}}}")
"""}


def kernel_package(*events):
    return {"package": {"ecosystem": "Linux", "name": "Kernel"}, "versions": ["7.3.9"], "ranges": [
        {"type": "GIT", "events": [{"introduced": "abc"}]}, {"type": "ECOSYSTEM", "events": list(events)}]}


def cve_record(cve, *affected):
    return {"cveMetadata": {"cveId": cve}, "containers": {"cna": {"affected": [
        {"product": "Linux", "programFiles": files} if files else {"product": "Linux"}
        for files in affected]}}}


def tagged(tag, **fields):
    return dict({"tag_name": tag, "draft": False, "prerelease": False}, **fields)


@pytest.fixture
def world(hub, tmp_path):
    """The hub, with every source of this script; ``world.facts()`` runs it."""
    hub.latest("v2.8.0")
    for name, code in STAND_INS.items():
        if name == "docker":
            code %= str(hub.path / "docker.log")
        (hub.path / name).write_text("#!%s\nimport json, sys\nargs = sys.argv[1:]\napi, web = json.load(open(%r))\n%s"
                                     % (sys.executable, str(hub.path / "answers"), code))
        (hub.path / name).chmod(0o755)
    hub.api.update({
        "osv": {
            "6.1.1 ": {"next_page_token": "a"},                 # a page can be empty
            "6.1.1 a": {"vulns": [{"id": "CVE-2024-1", "affected": [], "severity": [
                {"type": "CVSS_V3", "score": "x"}]},
                                  {"id": "CVE-2024-2", "affected": []}], "next_page_token": "b"},
            "7.3.9 ": {"vulns": [{"id": "CVE-2026-1", "summary": "one", "details": "long",
                                   "published": "2026-12-22T13:44:01Z", "affected": [
                kernel_package({"introduced": "0"}, {"fixed": "7.3.10"}),
                {"package": {"ecosystem": "Debian", "name": "linux"}, "ranges": []}, {"ranges": []}],
                "severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/S:C/x"}]}], "next_page_token": "c"},
            "7.3.9 c": {"next_page_token": "d"},
            "7.3.9 d": {"vulns": [{"id": "CVE-2026-2", "affected": [], "severity": [
                {"type": "CVSS_V3", "score": "CVSS:3.1/S:U/x"}]}]}},
        "base": {"ostree.linux": "7.3.10-300.fc45.x86_64"},
        "qemu": {"v9.1.0": "10.1.0-20.el9", "v9.1.10": "10.1.0-26.el9", "v9.3.0": "11.1.0-9.el10"},
        "repos/kubevirt/kubevirt/releases?per_page=100": (200, "", [
            tagged("v9.4.0", draft=True), tagged("v9.4.0-rc.1", prerelease=True), tagged("v9.3.0"),
            tagged("v9.2.1"), tagged("v9.1.10"), tagged("v9.1.9"), tagged("v9.1.0"), tagged("v9.0.9")])})
    hub.web.update({
        CVE_RECORD % "CVE-2026-1": cve_record("CVE-2026-1", ["b.c", "a.c"], ["a.c"]),
        BODHI % ("status=stable&", 20): {"updates": [1]}, BODHI % ("type=security&", 100): {"updates": []},
        LIST: [{"CVE": "CVE-2026-3", "bugzilla_description": "three", "cvss3_scoring_vector": "x",
                "affected_packages": []}],
        RED_HAT + "cve/CVE-2026-3.json": {"name": "CVE-2026-3", "details": ["long"],
                                          "package_state": [{"fix_state": "Affected"}]},
        SPEC % 9: "Name: qemu-kvm\n%changelog\n* nine\n", SPEC % 10: "x\n%changelog\n* ten\n"})

    facts = tmp_path / "facts"
    facts.mkdir()

    def run(**env):
        proc = hub.run("bash", os.path.join(UPGRADE, "watch-facts", "advisories.sh"), str(facts), **env)
        return proc, {path.name[len("advisories-"):-len(".json")]: json.loads(path.read_text())
                      for path in facts.glob("advisories-*.json")}
    hub.facts = run
    return hub


def test_the_pages_of_osv_become_one_answer_about_the_shipped_kernel(world):
    _, facts = world.facts()
    first, second = facts["osv-kernel"]["holes"]
    assert [facts["osv-kernel"][name] for name in ("version", "control", "control_scored")] == ["7.3.9", 2, 1]
    # only what the planner reads: a kernel of some months has thousands of them
    assert first == {"id": "CVE-2026-1", "summary": "one", "withdrawn": None,
                     "published": "2026-12-22T13:44:01Z",
                     "severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/S:C/x"}],
                     "affected": [{"ranges": [{"events": [{"introduced": "0"}, {"fixed": "7.3.10"}]}]}]}
    assert second["id"] == "CVE-2026-2"


def test_what_could_be_taken_today(world):
    _, facts = world.facts()
    assert facts["bodhi-stable"] == {"updates": [1]}
    assert facts["base-kernel"] == {"image": "quay.io/fedora/fedora-bootc:45",
                                    "kernel": "7.3.10-300.fc45.x86_64"}
    # the KubeVirt of the Latest release, the newest one of its minor, and the newest
    assert facts["launcher"] == {"v9.1.0": "10.1.0-20.el9", "v9.1.10": "10.1.0-26.el9",
                                 "v9.3.0": "11.1.0-9.el10"}
    log = (world.path / "docker.log").read_text().splitlines()
    for version in facts["launcher"]:       # the disk of a runner is small
        assert "image rm quay.io/kubevirt/virt-launcher:" + version in log


def test_the_newest_kubevirt_has_nobody_to_compare_with(world):
    world.api["repos/kubevirt/kubevirt/releases?per_page=100"][2][:] = [tagged("v9.1.0")]
    _, facts = world.facts()
    assert facts["launcher"] == {"v9.1.0": "10.1.0-20.el9"}
    assert facts["qemu-changelog"] == {"9": "* nine\n"}


def test_what_red_hat_and_centos_stream_say_of_qemu(world):
    _, facts = world.facts()
    assert facts["qemu"] == {
        "list": [{"CVE": "CVE-2026-3", "bugzilla_description": "three", "cvss3_scoring_vector": "x"}],
        "details": {"CVE-2026-3": {"package_state": [{"fix_state": "Affected"}], "affected_release": None}}}
    assert facts["qemu-changelog"] == {"9": "* nine\n", "10": "* ten\n"}


@pytest.mark.parametrize("broken, missing, said", [
    (lambda hub: hub.api["osv"].pop("7.3.9 d"), {"osv-kernel", "kernel-files"}, "the vulnerabilities of the kernel in OSV"),
    (lambda hub: hub.api["osv"].pop("6.1.1 "), {"osv-kernel", "kernel-files"}, "the vulnerabilities of the kernel in OSV"),
    (lambda hub: hub.api["osv"].update({"7.3.9 d": "<html>"}), {"osv-kernel", "kernel-files"}, "in OSV"),
    (lambda hub: hub.api.update(base={}), {"base-kernel"}, "the kernel of the base image"),
    (lambda hub: hub.web.pop(BODHI % ("status=stable&", 20)), {"bodhi-stable"}, "the kernels of Fedora"),
    (lambda hub: hub.api["qemu"].pop("v9.3.0"), {"launcher", "qemu-changelog"}, "the QEMU of KubeVirt"),
    (lambda hub: hub.api.pop("repos/kubevirt/kubevirt/releases?per_page=100"),
     {"launcher", "qemu-changelog"}, "the QEMU of KubeVirt"),
    (lambda hub: hub.web.pop(LIST), {"qemu"}, "Red Hat's list for QEMU"),
    (lambda hub: hub.web.pop(SPEC % 10), {"qemu-changelog"}, "the changelog of QEMU"),
    (lambda hub: hub.web.update({SPEC % 10: "no list"}), {"qemu-changelog"}, "the changelog of QEMU"),
])
def test_a_source_that_fails_leaves_its_fact_out_and_no_other(world, broken, missing, said):
    every = {"osv-kernel", "kernel-files", "base-kernel", "bodhi-stable", "launcher", "qemu", "qemu-changelog"}
    assert every <= set(world.facts()[1])
    for path in (world.path.parent / "facts").iterdir():
        path.unlink()
    broken(world)
    proc, facts = world.facts()
    assert proc.returncode == 1 and "could not fetch " in proc.stderr and said in proc.stderr
    assert every - set(facts) == missing


def test_the_files_of_the_holes_that_cross_a_border(world):
    # the other one does not, and nobody asks for its record
    proc, facts = world.facts()
    assert facts["kernel-files"] == {"CVE-2026-1": ["a.c", "b.c"]}
    assert "a CVE record of the kernel" not in proc.stderr


@pytest.mark.parametrize("record, files", [
    (cve_record("CVE-2026-1", ["a.c"], None), {"CVE-2026-1": []}),      # one part says nothing
    ({"cveMetadata": {"cveId": "CVE-2026-1", "state": "REJECTED"}, "containers": {"cna": {}}},
     {"CVE-2026-1": []})])
def test_a_record_that_does_not_say_every_file_says_none(world, record, files):
    world.web[CVE_RECORD % "CVE-2026-1"] = record
    assert world.facts()[1]["kernel-files"] == files


def test_the_log_names_no_hole_that_it_could_not_ask_about(world):
    # a run is public, and nobody knows yet whether there is a repair
    world.web.pop(CVE_RECORD % "CVE-2026-1")
    world.web.pop(RED_HAT + "cve/CVE-2026-3.json")
    proc, facts = world.facts()
    assert facts["kernel-files"] == {} and "could not fetch a CVE record of the kernel" in proc.stderr
    assert proc.returncode == 1 and "CVE-2026" not in proc.stdout + proc.stderr


def test_a_page_of_red_hat_that_is_missing_is_not_taken_for_an_answer(world):
    world.web.pop(RED_HAT + "cve/CVE-2026-3.json")
    proc, facts = world.facts()
    assert proc.returncode == 1 and "no answer about one of them" in proc.stderr
    assert facts["qemu"]["details"] == {} and len(facts["qemu"]["list"]) == 1


def test_a_source_that_fails_does_not_leave_its_old_answer(world):
    # a maintainer can use the folder again
    assert "qemu" in world.facts()[1]
    (world.path.parent / "facts" / "other.json").write_text("{}")
    world.web.pop(LIST)
    assert "qemu" not in world.facts()[1]
    assert (world.path.parent / "facts" / "other.json").exists()


def test_the_pages_of_a_source_that_takes_too_long_are_left_out(world):
    proc, facts = world.facts(PAGES_SECONDS="0")
    assert proc.returncode == 1 and facts["qemu"]["details"] == {} and facts["kernel-files"] == {}
    assert facts["launcher"] and facts["qemu-changelog"]        # the ones after it are there


def test_an_image_that_takes_too_long_costs_only_what_needs_it(world):
    docker = world.path / "docker"
    docker.write_text(docker.read_text().replace(
        'if args[0] == "run"', 'if args[0] == "pull" and "launcher" in args[-1]:\n'
        '    __import__("time").sleep(60)\nif args[0] == "run"', 1))
    # The other images have all the time they need, however slow the machine is. A pull that
    # nobody stops ends well after a minute, and then the fact is there
    timeout = world.path / "timeout"
    timeout.write_text('''#!/bin/bash
[[ "$*" = "--foreground 1 docker pull "* && "$*" != *launcher* ]] || exec /usr/bin/timeout "$@"
shift 2; exec "$@"
''')
    timeout.chmod(0o755)
    proc, facts = world.facts(PULL_SECONDS="1")
    assert proc.returncode == 1
    assert "launcher" not in facts and {"shipped", "osv-kernel", "qemu"} <= set(facts)


@pytest.mark.parametrize("seconds, ran", [
    ({"SCRIPT_SECONDS": "2"}, ["a", "b", "c"]),                         # only the one that hangs
    ({"SCRIPT_SECONDS": "60", "FACTS_SECONDS": "2"}, ["a", "b"])])      # no time left for the others
def test_a_script_that_hangs_does_not_keep_the_report_from_coming(tmp_path, seconds, ran):
    """The step of the weekly watch, with scripts of its own."""
    with open(os.path.join(REPO, ".github/workflows/release-watch.yaml"), encoding="utf-8") as fh:
        job = yaml.safe_load(fh)["jobs"]["watch"]
    [step] = [step for step in job["steps"] if step["name"] == "Fetch the facts"]
    limits = step["env"]
    # one source can hang for ten minutes, and the steps after this one need some too
    assert 600 < limits["SCRIPT_SECONDS"] < limits["FACTS_SECONDS"] <= (job["timeout-minutes"] - 4) * 60
    scripts = tmp_path / "bootc/upgrade/watch-facts"
    scripts.mkdir(parents=True)
    for name, more in (("a", ""), ("b", "sleep 60 & wait"), ("c", "")):
        (scripts / (name + ".sh")).write_text("touch $1/%s\n%s\n" % (name, more))
    before = time.monotonic()
    proc = subprocess.run(
        ["bash", "-e", "-c", step["run"]], cwd=tmp_path, capture_output=True, text=True, timeout=50,
        env={**os.environ, **{name: str(value) for name, value in limits.items()}, **seconds})
    assert proc.returncode == 0 and time.monotonic() - before < 40
    assert sorted(path.name for path in (tmp_path / "facts").iterdir()) == ran
    failed = [line for line in proc.stdout.splitlines() if line.startswith("::warning::")]
    assert len(failed) == 4 - len(ran) and "b.sh failed" in failed[0]


def test_an_answer_of_osv_without_an_end_is_no_answer(world):
    world.api["osv"]["7.3.9 d"]["next_page_token"] = "c"
    proc, facts = world.facts(OSV_SECONDS="0")
    assert "OSV did not end its answer" in proc.stderr and "osv-kernel" not in facts
