"""What the tests of the Latest release do when it is a cluster patch: a release
with no OS image and no ISO (k4all#300). latest-release.sh decides; the weekly VM
test, the lab without a version and the watch's advisories use it."""

import json
import os
import re
import subprocess
import sys

import pytest
import yaml

from conftest import HANG, REPO, release
from planner import UPGRADE
from test_lab_workflow import WORKFLOWS, script
from test_release_planner_cluster_patches import NO_ISOS, github, isos, patch

DOWNLOAD = "https://github.com/gpillon/k4all/releases/download/%s/upgrade-graph.json"
RELEASES = [github("v2.8.1", *NO_ISOS), github("v2.8.0", *isos("v2.8.0")),
            github("v2.7.8", *isos("v2.7.8"))]


def graph(*patches):
    return {"schema": 1, "image": "ghcr.io/gpillon/k4all-bootc", "releases": [
        release("v2.7.8", "patch", "v2.7.2", "1.36.7", "1.36", 45, syncManifest=True),
        release("v2.8.0", "minor", "v2.7.8", "1.36.8", "1.36", 45, syncManifest=True)],
        "clusterPatches": list(patches)}


# Latest: (its own graph, what a test installs, what it syncs then)
LATEST = {"v2.8.0": (graph(), "v2.8.0", ""),
          "v2.8.1": (graph(patch("v2.8.1")), "v2.8.0", "v2.8.1")}


class GitHub:
    """A `gh` and a `curl` on PATH that know the releases, and which is Latest."""

    def __init__(self, path):
        self.path, self.api, self.web = path, {}, {}
        for name, code in {
                "gh": "path = args[-1]\nif path not in api: print('HTTP/2.0 404 Not Found\\n\\n{}'); sys.exit(1)\n"
                      "status, headers, body = api[path]\n"
                      "print('HTTP/2.0 %d x\\n%s\\n%s' % (status, headers, json.dumps(body)))\n"
                      "sys.exit(status != 200)\n",
                "curl": "[url] = [a for a in args if a.startswith('https://')]\n"
                        "if url not in web: sys.exit(22)\n"
                        "open(args[args.index('-o') + 1], 'w').write(json.dumps(web[url]))\n",
                "skopeo": "sys.exit(1)\n",
                # `git show TAG:FILE`: a manifest that says which tag it is of
                "git": "import re\n"
                       "found = re.fullmatch('(v[0-9.]+|):bootc/overlay/usr/local/share/k4all-release.yaml', args[-1])\n"
                       # `git show :FILE` is the file of the checkout
                       "if args[-2] != 'show' or not found or 'git' in api: sys.exit(128)\n"
                       "print('spec: {components: {headlamp: {version: \"0.46.0\", of: %s}}}' % found[1])\n",
                "docker": "print(' '.join(args), file=open(%r, 'a'))\n"
                          "if args[0] == 'run': print('runc\\t1.5.4-1.fc45\\nkernel-core\\t7.3.9-300.fc45')\n"
                          % str(path / "docker.log")}.items():
            (path / name).write_text("#!%s\nimport json, sys\nargs = sys.argv[1:]\napi, web = json.load(open(%r))\n%s"
                                     % (sys.executable, str(path / "answers"), code))
            (path / name).chmod(0o755)

    def latest(self, tag, doc=None):
        self.api = {"repos/gpillon/k4all/releases/latest": (200, "", {"tag_name": tag}),
                    "repos/gpillon/k4all/releases?per_page=100": (200, "", RELEASES)}
        self.web = {DOWNLOAD % tag: doc or LATEST[tag][0]} if doc or tag in LATEST else {}
        return self

    def run(self, *command, **env):
        (self.path / "answers").write_text(json.dumps([self.api, self.web]))
        keep = {name: value for name, value in os.environ.items()
                if not name.startswith("GITHUB_") and name not in ("REPOSITORY", "RATE_LIMIT_NOTE", "RUNNER_TEMP")}
        return subprocess.run(command, cwd=REPO, capture_output=True, text=True, check=False, timeout=HANG,
                              env=dict(keep, PATH="%s:%s" % (self.path, os.environ["PATH"]), **env))


@pytest.fixture
def hub(tmp_path):
    (tmp_path / "bin").mkdir()
    return GitHub(tmp_path / "bin")


def decide(hub, **env):
    return hub.run(os.path.join(UPGRADE, "latest-release.sh"), **env)


# --- the script -----------------------------------------------------------------
@pytest.mark.parametrize("tag", sorted(LATEST))
def test_what_a_test_of_latest_installs_and_syncs(hub, tag):
    proc = decide(hub.latest(tag))
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "latest=%s\ninstall=%s\nsync=%s\n" % ((tag,) + LATEST[tag][1:])


def test_a_fork_asks_for_its_own_releases(hub):
    hub.latest("v2.8.0")
    hub.api = {path.replace("gpillon", "someone"): answer for path, answer in hub.api.items()}
    hub.web = {url.replace("gpillon", "someone"): doc for url, doc in hub.web.items()}
    assert decide(hub).returncode == 1
    assert decide(hub, GITHUB_REPOSITORY="someone/k4all").stdout.startswith("latest=v2.8.0\n")


@pytest.mark.parametrize("tag, doc, why", [
    ("headlamp-plugin-v0.6.0", None, "not a final k4all release"),
    ("v2.8.1-rc.1", graph(patch("v2.8.1-rc.1")), "not a final k4all release"),
    ("v2.8.2", None, "the upgrade graph of v2.8.2"),            # it cannot be fetched
    ("v2.8.1", graph(), "v2.8.1 is not in the graph"),
    ("v2.8.1", graph(patch("v2.8.1", blocked=True)), "v2.8.1 is blocked"),
])
def test_a_latest_that_cannot_be_tested_is_an_error_and_no_answer(hub, tag, doc, why):
    proc = decide(hub.latest(tag, doc))
    assert proc.returncode == 1 and proc.stdout == ""
    assert why in proc.stderr and "Traceback" not in proc.stderr


# --- the weekly VM test ---------------------------------------------------------
VM_TEST = "./.github/workflows/vm-test.yaml"


def step_of(job, **fields):
    [step] = [s for s in job["steps"] if all(s.get(key) == value for key, value in fields.items())]
    return step


def run_step(hub, tmp_path, step):
    """(the process, its outputs) of a workflow's step, run as GitHub runs it:
    with -e, and without pipefail."""
    path = tmp_path / "output"
    path.write_text("")
    proc = hub.run("bash", "-e", "-c", step["run"], GITHUB_OUTPUT=str(path), GITHUB_REPOSITORY="gpillon/k4all")
    return proc, dict(line.split("=", 1) for line in path.read_text().splitlines())


def outputs(hub, tmp_path, step):
    proc, found = run_step(hub, tmp_path, step)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return found


@pytest.mark.parametrize("name, job", [("vm-test-weekly.yaml", "latest"), ("lab.yaml", "release")])
def test_the_step_is_red_when_nobody_knows_what_to_install(hub, tmp_path, name, job):
    step = step_of(yaml.safe_load(WORKFLOWS[name])["jobs"][job], id="latest")
    assert "shell" not in step
    proc, found = run_step(hub.latest("v2.8.2"), tmp_path, step)     # a Latest without a graph
    assert proc.returncode != 0 and found == {}


def called(jobs, found):
    """{job: the inputs it gives vm-test.yaml}, of the jobs that run, on a schedule."""
    def value(text):
        text = re.sub(r"\$\{\{ needs\.latest\.outputs\.(\w+) \}\}", lambda m: found[m.group(1)], text)
        return re.sub(r"\$\{\{ inputs\.\w+ \|\| '([^']*)' \}\}", r"\1", text)
    runs = {}
    for name, job in jobs.items():
        if job.get("uses") != VM_TEST:
            continue
        assert job["needs"] == "latest", name
        condition = job.get("if")
        assert condition in (None, "needs.latest.outputs.sync != ''"), name
        if condition is None or found["sync"]:
            runs[name] = {key: value(text) for key, text in job["with"].items()}
            assert "${{" not in str(runs[name])
    return runs


IMAGE_TEST = {"candidate_version": "v2.8.0", "iso_source": "release", "lineage_from": '["v2.6.7"]'}


@pytest.mark.parametrize("tag, want", [
    ("v2.8.0", {"vm-test": IMAGE_TEST}),
    ("v2.8.1", {"vm-test": IMAGE_TEST,
                "vm-sync": {"candidate_version": "v2.8.1", "sync_from": "v2.8.0", "sync_assets": "release",
                            "iso_source": "release", "graph_artifact": "vm-test-graph-sync"}}),
])
def test_the_weekly_test_installs_the_image_release_and_syncs_the_cluster_patch(hub, tmp_path, tag, want):
    jobs = yaml.safe_load(WORKFLOWS["vm-test-weekly.yaml"])["jobs"]
    declared = {name: "${{ steps.latest.outputs.%s }}" % name for name in jobs["latest"]["outputs"]}
    assert jobs["latest"]["outputs"] == declared
    found = outputs(hub.latest(tag), tmp_path, step_of(jobs["latest"], id="latest"))
    assert called(jobs, {name: found[name] for name in declared}) == want


def graph_artifact(job):
    return (job.get("with") or {}).get("graph_artifact", "vm-test-graph")


def test_two_vm_tests_of_one_run_share_no_artifact():
    vm_test = yaml.safe_load(WORKFLOWS["vm-test.yaml"])
    on = vm_test[True]
    assert on["workflow_call"]["inputs"]["graph_artifact"]["default"] == "vm-test-graph"
    # a dispatch has no such input: its artifact keeps its name
    name = "${{ inputs.graph_artifact || 'vm-test-graph' }}"
    plan, vm = (vm_test["jobs"][job]["steps"] for job in ("plan", "vm"))
    names = [s["with"]["name"] for s in plan + vm if "upload-artifact" in s.get("uses", "")]
    # the matrix ids are fresh, hop-V and lineage-V, or sync-V
    evidence = "${{ inputs.evidence_name || 'vm-test' }}"
    assert names == [name, evidence + "-why-${{ matrix.id }}", evidence + "-${{ matrix.id }}"]
    assert [s["with"]["name"] for s in vm if s["name"] == "Download the test graph"] == [name]
    weekly = yaml.safe_load(WORKFLOWS["vm-test-weekly.yaml"])["jobs"]
    graphs = [graph_artifact(job) for job in weekly.values() if job.get("uses") == VM_TEST]
    assert len(graphs) == len(set(graphs)) == 2
    # build.yaml calls it before the publishing and after it (test_published_checks.py)
    build = yaml.safe_load(WORKFLOWS["build.yaml"])["jobs"]
    assert {graph_artifact(job) for name, job in build.items()
            if job.get("uses") == VM_TEST and not name.startswith("published-")} == {"vm-test-graph"}


# --- the lab without a version ---------------------------------------------------
@pytest.mark.parametrize("tag", sorted(LATEST))
def test_a_lab_run_without_a_version_takes_the_image_release_and_says_so(hub, tmp_path, tag):
    jobs = yaml.safe_load(WORKFLOWS["lab.yaml"])["jobs"]
    job = jobs["release"]
    _, install, sync = LATEST[tag]
    found = outputs(hub.latest(tag), tmp_path, step_of(job, id="latest"))
    assert (found["install"], found["sync"]) == (install, sync)
    # a sync has no default: it needs its version, and the next step says so
    assert step_of(job, id="latest")["if"] == "${{ !inputs.version && inputs.scenario != 'sync' }}"
    # so all the rest is as with version=INSTALL
    assert step_of(job, id="graph")["env"]["VERSION"] == "${{ inputs.version || steps.latest.outputs.install }}"
    assert job["outputs"]["untested"] == "${{ steps.latest.outputs.sync }}"
    step = step_of(jobs["report"], id="report")
    assert step["env"]["UNTESTED"] == "${{ needs.release.outputs.untested }}"

    fake = tmp_path / "fake"
    fake.mkdir()
    script(fake / "gh", "echo '{}'\n")
    script(fake / "python3", 'printf "%%s\\n" "$@" >"%s/args"\n' % fake)
    subprocess.run(["bash", "-e", "-c", step["run"]], cwd=tmp_path, check=True, stdout=subprocess.DEVNULL,
                   env=dict(os.environ, PATH="%s:%s" % (fake, os.environ["PATH"]), UNTESTED=sync,
                            SCENARIO="smoke", VERSION=install, HOPS='[{"name":"smoke","start":""}]', SIZE="s",
                            WORKLOADS="none", FAULT="none", VIA="command", GITHUB_OUTPUT="o",
                            GITHUB_STEP_SUMMARY=str(tmp_path / "s"), GITHUB_REPOSITORY="o/r", GITHUB_RUN_ID="1",
                            GITHUB_RUN_ATTEMPT="1"))
    args = (fake / "args").read_text().splitlines()
    assert ("--untested" in args) is bool(sync)
    if sync:
        assert args[args.index("--untested") + 1] == sync


# --- the watch's advisories ------------------------------------------------------
@pytest.mark.parametrize("tag", sorted(LATEST))
def test_the_advisories_are_about_the_image_release(hub, tmp_path, tag):
    facts = tmp_path / "facts"
    facts.mkdir()
    hub.run("bash", os.path.join(UPGRADE, "watch-facts", "advisories.sh"), str(facts))
    assert not (facts / "advisories-shipped.json").exists()
    hub.latest(tag)
    hub.run("bash", os.path.join(UPGRADE, "watch-facts", "advisories.sh"), str(facts))
    assert json.loads((facts / "advisories-shipped.json").read_text()) == {
        "release": "v2.8.0", "packages": {"runc": "1.5.4-1.fc45", "kernel-core": "7.3.9-300.fc45"}}
    images = {word for word in (hub.path / "docker.log").read_text().split() if "k4all-bootc" in word}
    assert images == {"ghcr.io/gpillon/k4all-bootc:v2.8.0"}
    # what the clusters have on it is in the manifest of Latest itself
    assert json.loads((facts / "advisories-manifest.json").read_text()) == {
        "release": tag, "components": {"headlamp": {"version": "0.46.0", "of": tag}}}


@pytest.mark.parametrize("broken", ["latest", "git"])
def test_no_manifest_is_a_fact_that_is_missing(hub, tmp_path, broken):
    facts = tmp_path / "facts"
    facts.mkdir()
    hub.latest("v2.8.2" if broken == "latest" else "v2.8.0")
    if broken == "git":
        hub.api["git"] = None
    proc = hub.run("bash", os.path.join(UPGRADE, "watch-facts", "advisories.sh"), str(facts))
    assert proc.returncode == 1 and not (facts / "advisories-manifest.json").exists()
    assert "could not fetch the release manifest of the Latest release" in proc.stderr
    assert (facts / "advisories-shipped.json").exists() is (broken == "git")


def test_a_rate_limit_of_the_release_is_noted_for_the_watch(hub, tmp_path):
    facts = tmp_path / "facts"
    facts.mkdir()
    hub.latest("v2.8.1").api["repos/gpillon/k4all/releases?per_page=100"] = (403, "Retry-After: 9999\n", {})
    proc = hub.run("bash", os.path.join(UPGRADE, "watch-facts", "advisories.sh"), str(facts))
    assert proc.returncode == 1 and not (facts / "advisories-shipped.json").exists()
    assert "rate limit" in (facts / "advisories-shipped.json.rate-limit").read_text()
