"""What keeps a lent lab safe: which workflows may reach a lab runner, and
the runner recipe of bootc/tests/lab/runner."""

import contextlib
import glob
import hashlib
import ipaddress
import json
import os
import re
import shutil
import signal
import subprocess

import pytest
import yaml

from conftest import HANG, REPO, wait_until

LAB = os.path.join(REPO, "bootc", "tests", "lab")
RECIPE = os.path.join(LAB, "runner")
WORKFLOWS = {os.path.basename(path): open(path, encoding="utf-8").read()
             for path in glob.glob(os.path.join(REPO, ".github", "workflows", "*.y*ml"))}
# None of these runs the code of a fork. workflow_call has its caller's event.
SAFE_TRIGGERS = {"workflow_dispatch", "schedule", "workflow_call"}


def triggers(workflow):
    on = workflow.get("on", workflow.get(True))     # YAML 1.1 reads "on" as true
    return {on} if isinstance(on, str) else set(on)


def unsafe_lab_workflows(texts):
    """[(workflow, trigger)] that could bring other people's code to a lab:
    workflows with a job for a self-hosted runner, or that call one."""
    parsed = {name: yaml.safe_load(text) for name, text in texts.items()}
    lab = {name for name, doc in parsed.items() for job in doc["jobs"].values()
           # also inside a matrix or an expression: anywhere in the job
           if re.search(r"k4all-lab\b(?!-)|self-hosted|lab-[23]node", yaml.safe_dump(job))}
    while True:
        callers = {name for name, doc in parsed.items() for job in doc["jobs"].values()
                   if os.path.basename(job.get("uses", "")) in lab} - lab
        if not callers:
            break
        lab |= callers
    return sorted((name, trigger) for name in lab
                  for trigger in triggers(parsed[name]) - SAFE_TRIGGERS)


def test_no_workflow_brings_a_pull_request_to_a_lab():
    assert unsafe_lab_workflows(WORKFLOWS) == []


@pytest.mark.parametrize("on", ["pull_request", "[workflow_dispatch, pull_request]",
                                "{workflow_dispatch: , pull_request_target: {types: [opened]}}",
                                "{workflow_run: {workflows: [Checks]}}"])
@pytest.mark.parametrize("job", [
    "runs-on: k4all-lab",
    "runs-on: [self-hosted, k4all-lab, lab-3node]",
    "runs-on: {labels: k4all-lab}",
    "{runs-on: '${{ matrix.on }}', strategy: {matrix: {on: [k4all-lab]}}}",
    "uses: ./.github/workflows/lab.yaml",
])
def test_such_a_workflow_is_found(on, job):
    texts = dict(WORKFLOWS, **{"new.yaml": "on: %s\njobs:\n  x: %s\n" % (
        on, job if job.startswith("{") else "{%s}" % job)})
    assert {name for name, _ in unsafe_lab_workflows(texts)} == {"new.yaml"}


HOSTED = re.compile(r"(ubuntu|windows|macos)-[\w.-]+")


def on_github(job):
    """Whether only GitHub's own runners can take the job. False for what cannot
    be read here: another expression, a group, a label that is not theirs."""
    asked = job["runs-on"]
    name = re.fullmatch(r"\$\{\{ matrix\.(\w+) \}\}", asked) if isinstance(asked, str) else None
    if name:
        matrix = job["strategy"]["matrix"]
        asked = matrix.get(name[1], []) + [
            row[name[1]] for row in matrix.get("include", []) if name[1] in row]
    asked = [asked] if isinstance(asked, str) else asked
    return bool(asked) and isinstance(asked, list) and all(
        isinstance(label, str) and HOSTED.fullmatch(label) for label in asked)


def cache_modes(texts):
    """{(workflow, job): its cache-mode} of the jobs that run on a machine of
    somebody else. None: GitHub's default for the event. A job that calls a
    workflow has no runner: the called one says it."""
    return {(name, key): job.get("cache-mode", doc.get("cache-mode"))
            for name, doc in ((name, yaml.safe_load(text)) for name, text in texts.items())
            for key, job in doc["jobs"].items() if "uses" not in job and not on_github(job)}


def test_no_machine_of_somebody_else_has_our_cache():
    # what a run on main leaves in the cache is read by the builds after it
    assert cache_modes(WORKFLOWS) == {("lab.yaml", "scenario"): "none"}


@pytest.mark.parametrize("top, job, mode", [
    ("", "runs-on: k4all-lab", None),
    ("", "runs-on: [self-hosted, linux]", None),
    ("", "runs-on: some-scale-set", None),
    ("", "runs-on: {group: lab}", None),
    ("", "runs-on: '${{ inputs.runner }}'", None),
    ("", "{runs-on: '${{ matrix.on }}', strategy: {matrix: {on: [ubuntu-24.04, k4all-lab]}}}", None),
    ("", "{runs-on: '${{ matrix.on }}', strategy: {matrix: {include: [{on: k4all-lab}]}}}", None),
    ("cache-mode: read", "runs-on: k4all-lab", "read"),
    # a job may take back what the workflow says
    ("cache-mode: none", "{runs-on: k4all-lab, cache-mode: write}", "write"),
    ("cache-mode: none", "runs-on: k4all-lab", "none")])
def test_a_job_on_such_a_machine_is_found_with_its_mode(top, job, mode):
    new = "on: schedule\n%s\njobs:\n  x: %s\n" % (top, job if job.startswith("{") else "{%s}" % job)
    assert cache_modes({"new.yaml": new}) == {("new.yaml", "x"): mode}


def test_the_lab_job_holds_no_credentials():
    workflow = yaml.safe_load(WORKFLOWS["lab.yaml"])
    assert workflow["permissions"] == {"contents": "read"}
    # nor the cache, and no job of the run takes that back
    assert workflow["cache-mode"] == "none"
    assert not any("cache-mode" in job for job in workflow["jobs"].values())
    job = workflow["jobs"]["scenario"]
    assert "k4all-lab" in job["runs-on"]
    assert not {"environment", "permissions", "secrets"} & set(job)
    assert "secrets." not in WORKFLOWS["lab.yaml"]


def runs_on(scenario, size):
    """The labels of the lab job: GitHub's expression, evaluated by hand."""
    text = yaml.safe_load(WORKFLOWS["lab.yaml"])["jobs"]["scenario"]["runs-on"]
    smoke, sized = re.fullmatch(
        r"\$\{\{ fromJSON\(inputs\.scenario == 'smoke' && '([^']+)' "
        r"\|\| format\('([^']+)', inputs\.size == 'lab-3control' && 'lab-3node' \|\| inputs\.size\)\) \}\}", text).groups()
    return json.loads(smoke if scenario == "smoke" else sized.replace("{0}", "lab-3node" if size == "lab-3control" else size))


def test_only_a_cluster_asks_for_a_size():
    inputs = yaml.safe_load(WORKFLOWS["lab.yaml"])[True]["workflow_dispatch"]["inputs"]
    assert inputs["scenario"]["default"] == "smoke"
    assert runs_on("smoke", "lab-3node") == ["self-hosted", "k4all-lab"]
    for size in inputs["size"]["options"]:
        for scenario in ("install", "hop"):
            # three control planes need the machine of three nodes, whose owner offers no other label
            assert runs_on(scenario, size) == ["self-hosted", "k4all-lab", {"lab-3control": "lab-3node"}.get(size, size)]
        # the preflight knows it too
        proc = subprocess.run([os.path.join(LAB, "lab-preflight.sh"), size],
                              capture_output=True, text=True, check=False)
        assert proc.returncode != 2, proc.stderr
    for scenario in inputs["scenario"]["options"]:
        assert os.access(os.path.join(LAB, "lab-%s.sh" % scenario), os.X_OK)


def preflight(tmp_path, size, cpus, mem_gib, disk_gb, **env):
    """The lines of lab-preflight.sh about the size of a machine that has so much."""
    # MemTotal is less than what the hypervisor gave: the kernel has its part
    (tmp_path / "meminfo").write_text("MemTotal: %d kB\n" % (mem_gib * 1048576 - 400000))
    for tool, text in (("nproc", "echo %d" % cpus), ("df", "echo Avail; echo %d" % disk_gb)):
        script(tmp_path / tool, text + "\n")
    env = {**{key: value for key, value in os.environ.items() if key != "NODE_MEM_MB"},
           "PATH": "%s:%s" % (tmp_path, os.environ["PATH"]),
           "PREFLIGHT_MEMINFO": str(tmp_path / "meminfo"), **env}
    proc = subprocess.run([os.path.join(LAB, "lab-preflight.sh"), size], capture_output=True,
                          text=True, check=False, env=env, timeout=HANG)
    lines = [line for line in proc.stdout.splitlines()
             if re.match(r"(ok  |FAIL) (vCPU|RAM|free disk|NODE_MEM_MB)", line)]
    failed = [line for line in lines if line.startswith("FAIL")]
    assert proc.returncode == 1 if failed else proc.returncode in (0, 1), proc.stderr
    return lines, failed


@pytest.mark.parametrize("size,cpus,mem_gib,disk_gb", [
    ("lab-3node", 12, 47, 360), ("lab-2node", 8, 31, 60), ("lab-3small", 8, 24, 60), ("smoke", 4, 15, 60)])
def test_a_machine_of_the_documented_size_is_a_runner_and_a_smaller_one_is_not(
        tmp_path, size, cpus, mem_gib, disk_gb):
    lines, failed = preflight(tmp_path, size, cpus, mem_gib, disk_gb)
    assert len(lines) == 3 and not failed, lines
    for less, what in (((cpus - 1, mem_gib, disk_gb), "vCPU"), ((cpus, mem_gib - 1, disk_gb), "RAM"),
                       ((cpus, mem_gib, disk_gb - 1), "free disk")):
        _, failed = preflight(tmp_path, size, *less)
        assert len(failed) == 1 and what in failed[0], (less, failed)


# The VM of bootc/tests/lab/runner/kubevirt, which takes every job
@pytest.mark.parametrize("size", ["lab-3node", "lab-2node", "lab-3small", "smoke"])
def test_the_vm_of_the_recipe_takes_every_size(tmp_path, size):
    assert preflight(tmp_path, size, 12, 48, 400)[1] == []


def test_the_small_size_counts_with_its_own_nodes(tmp_path):
    with open(os.path.join(LAB, "lab-cluster.sh"), encoding="utf-8") as fh:
        [node] = re.findall(r"lab-3small\) .*\bMEM_MB=(\d+)", fh.read())
    # what the runner sets for its two nodes is not for these
    for env in ({}, {"NODE_MEM_MB": "8192"}):
        _, [failed] = preflight(tmp_path, "lab-3small", 8, 16, 60, **env)
        assert failed == ("FAIL RAM, GiB: 15, at least %d needed: 3 nodes of %s MiB (lab-cluster.sh) "
                          "and 6 GiB for the rest" % (-(-3 * int(node) // 1024) + 6, node))


@pytest.mark.parametrize("scenario", ["smoke", "hop", "sync"])
def test_the_small_size_is_for_an_install_only(scenario):
    def fits(what, *more):
        return subprocess.run([os.path.join(LAB, "lab-inputs.sh"), what, "lab-3small", "none", "none", *more],
                              capture_output=True, text=True, check=False)
    proc = fits(scenario)
    assert proc.returncode == 1 and "lab-3small is for the scenario install" in proc.stderr
    assert fits("install").returncode == fits("install", "command", "cilium").returncode == 0


def test_two_smaller_nodes_need_a_smaller_machine(tmp_path):
    small = (8, 16, 72)
    assert preflight(tmp_path, "lab-2node", *small, NODE_MEM_MB="4608")[1] == []
    for node in ("8192", ""):
        _, failed = preflight(tmp_path, "lab-2node", *small, NODE_MEM_MB=node)
        assert any("RAM" in line for line in failed), (node, failed)
    # the reason names the nodes, whose size the lab's owner can change
    _, [failed] = preflight(tmp_path, "lab-2node", *small, NODE_MEM_MB="8192")
    assert failed == ("FAIL RAM, GiB: 15, at least 22 needed: "
                      "2 nodes of 8192 MiB (NODE_MEM_MB) and 6 GiB for the rest")
    # and bigger nodes need a bigger one than the documented size
    assert preflight(tmp_path, "lab-2node", 8, 32, 72, NODE_MEM_MB="16384")[1]


@pytest.mark.parametrize("node", ["2048", "4095", "8G", "-8192", "0x2000", "08192"])
def test_nodes_too_small_for_k4all_are_refused(tmp_path, node):
    _, failed = preflight(tmp_path, "lab-2node", 12, 48, 400, NODE_MEM_MB=node)
    assert len(failed) == 1 and failed[0].startswith("FAIL NODE_MEM_MB: '%s'" % node), failed


# lab-cluster.sh gives the setting to three nodes too. Bigger ones would not fit
# in the machine that the check asks for.
@pytest.mark.parametrize("node", ["4608", "8192", "12288", "16384", "junk"])
def test_three_nodes_have_the_memory_that_ceph_needs(tmp_path, node):
    _, failed = preflight(tmp_path, "lab-3node", 12, 48, 400, NODE_MEM_MB=node)
    assert len(failed) == 1 and failed[0].startswith("FAIL NODE_MEM_MB: '%s'" % node), failed
    for same in ("", "13312"):
        assert preflight(tmp_path, "lab-3node", 12, 48, 400, NODE_MEM_MB=same)[1] == []


@pytest.mark.parametrize("env,more", [({}, []), ({"NODE_MEM_MB": ""}, []),
                                      ({"NODE_MEM_MB": "8192"}, ["NODE_MEM_MB=8192"])])
def test_the_runner_gives_every_job_its_hooks_and_the_memory_of_a_node(tmp_path, env, more):
    # Exactly these six lines of install.sh, and nothing else of it: what follows them makes
    # a service that switches the machine off. They write to RUNNER_DIR only, and PATH has
    # no command but cat.
    with open(os.path.join(RECIPE, "install.sh"), encoding="utf-8") as fh:
        text = fh.read()
    [part] = re.findall(r'^cat >"\$RUNNER_DIR/\.env" <<CONF\n(?:[A-Z_]+=[\w./$-]+\n){3}CONF\n'
                        r'\[ -z "\$\{NODE_MEM_MB:-\}" \] \|\| echo "NODE_MEM_MB=\$NODE_MEM_MB" >>?"\$RUNNER_DIR/\.env"\n',
                        text, re.M)
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "cat").symlink_to(shutil.which("cat"))
    for _ in range(2):      # installed again, nothing is there twice
        subprocess.run([shutil.which("bash"), "--noprofile", "--norc", "-euo", "pipefail", "-c", part],
                       cwd=tmp_path, check=True, timeout=HANG,
                       env={"PATH": str(tmp_path / "bin"), "HOME": str(tmp_path),
                            "RUNNER_DIR": str(tmp_path), "LIB": "/lib/k4all-lab", **env})
        assert (tmp_path / ".env").read_text().splitlines() == [
            "LANG=C.UTF-8", "ACTIONS_RUNNER_HOOK_JOB_STARTED=/lib/k4all-lab/job-started.sh",
            "ACTIONS_RUNNER_HOOK_JOB_COMPLETED=/lib/k4all-lab/job-completed.sh"] + more


@pytest.mark.parametrize("scenario,steps", [("install", 5), ("hop", 9)])
def test_a_scenario_ends_before_github_ends_the_job(scenario, steps):
    # a job that runs into its limit uploads nothing
    with open(os.path.join(LAB, "lab-%s.sh" % scenario), encoding="utf-8") as fh:
        limits = re.findall(r"\b[A-Z_]+_TIMEOUT:-(\d+)", fh.read())
    job = yaml.safe_load(WORKFLOWS["lab.yaml"])["jobs"]["scenario"]
    assert len(limits) == steps
    assert sum(map(int, limits)) / 60 + 30 <= job["timeout-minutes"]


def test_the_wait_for_ceph_before_the_node_checks_has_time_and_takes_none_of_the_job_s():
    text = {}
    for name in ("workloads", "hop"):
        with open(os.path.join(LAB, "lab-%s.sh" % name), encoding="utf-8") as fh:
            text[name] = fh.read()
    inside = dict(re.findall(r"^([A-Z]+)_TIMEOUT=.*:-(\d+)", text["workloads"], re.M))
    with open(os.path.join(LAB, "scenario.sh"), encoding="utf-8") as fh:
        [limit] = re.findall(r"within (\d+) workloads settle", fh.read())
    assert int(limit) > int(inside["ROLLOUT"]) + int(inside["CEPH"])
    # it ends when the steps before it had to, so the sum of a hop's limits has no more
    [before] = re.findall(r"SCENARIO_TIMEOUT=\$\(\((.*)\)\) settle ", text["hop"])
    start = text["hop"].index("\ninstalled() {")
    steps = re.findall(r'limited "\$(\w+_TIMEOUT)"', text["hop"][start:text["hop"].index(" settle ")])
    assert sorted(before.split(" + ")) == sorted(steps)
    # and the sync before a hop from a cluster patch has what an install has in its place,
    # with its logs and with what it does after them
    [first] = re.findall(r"^FIRST_STEP=\$\(\((.*)\)\)$", text["hop"], re.M)
    install = text["hop"][start:text["hop"].index("\n}\n", start)]
    assert first.split(" + ") == re.findall(r'limited "\$(\w+)"', install)
    synced = text["hop"][text["hop"].index("\nsynced() {"):]
    synced = synced[:synced.index("\n}\n")]
    assert "SCENARIO_TIMEOUT=$((FIRST_STEP - LOGS_TIMEOUT - 600)) " in synced and 'limited "$FIRST_STEP" sync ' in synced
    assert synced.count("limited ") == install.count("limited ") - 1


def graph_step(tmp_path, scenario="hop", version="v2.7.7", start="", url="", assets=(),
               digests=True, fault="none"):
    """Runs the step that finds the graph, with ASSETS as what GitHub serves."""
    [step] = [step for step in yaml.safe_load(WORKFLOWS["lab.yaml"])["jobs"]["release"]["steps"]
              if step.get("id") == "graph"]
    for path in ("bootc", ".github"):
        (tmp_path / path).symlink_to(os.path.join(REPO, path))
    entries = [{"version": v, "kind": "patch", "minFrom": "v2.7.2", "kubernetes": "1.36.7",
                "crio": "1.36", "fedora": 45, "syncManifest": True, "blocked": False, "notes": "",
                "indexDigest": "sha256:" + 64 * v[-1]} for v in ("v2.7.5", "v2.7.6", "v2.7.7")]
    if not digests:
        for entry in entries:
            del entry["indexDigest"]
    (tmp_path / "web").mkdir()
    for number, (address, upto) in enumerate(dict(assets).items()):
        (tmp_path / "web" / str(number)).write_text(json.dumps(
            {"schema": 1, "image": "i", "releases": [e for e in entries if e["version"] <= upto]}))
        with open(tmp_path / "web" / "index", "a", encoding="utf-8") as fh:
            fh.write("%s %d\n" % (address, number))
    script(tmp_path / "curl", 'n=$(awk -v u="${@: -1}" \'$1 == u { print $2 }\' "%s/web/index")\n'
           '[ -n "$n" ] || exit 22\nwhile [ $# -gt 1 ] && [ "$1" != -o ]; do shift; done\ncp "%s/web/$n" "$2"\n'
           % (tmp_path, tmp_path))
    script(tmp_path / "docker", "echo '{\"digest\": \"sha256:%s\"}'\n" % (64 * "c"))
    base = "https://github.com/gpillon/k4all/releases"
    proc = subprocess.run(
        ["bash", "-c", step["run"]], cwd=tmp_path, capture_output=True, text=True, check=False,
        env=dict(os.environ, PATH="%s:%s" % (tmp_path, os.environ["PATH"]), SCENARIO=scenario,
                 VERSION=version, START=start, GRAPH_URL=url, FAULT=fault, RELEASES=base, IMAGE="i",
                 GITHUB_OUTPUT=str(tmp_path / "output")))
    graph = tmp_path / "graph" / "upgrade-graph.json"
    entry = json.loads(graph.read_text())["releases"][-1] if graph.exists() else {}
    output = (tmp_path / "output").read_text().split() if (tmp_path / "output").exists() else []
    return proc, output, entry.get("indexDigest", "")[7:8]


OWN = "https://github.com/gpillon/k4all/releases/download/v2.7.7/upgrade-graph.json"
LATEST = "https://github.com/gpillon/k4all/releases/latest/download/upgrade-graph.json"
OTHER = "https://github.com/gpillon/k4all/releases/download/v2.7.7-rc.1/upgrade-graph.json"


@pytest.mark.parametrize("args,digest", [
    # a release, a graph somewhere else, and an image with a tag only
    ({"assets": {OWN: "v2.7.7"}}, "7"),
    ({"assets": {OWN: "v2.7.6", OTHER: "v2.7.7"}, "url": OTHER}, "7"),
    ({"assets": {LATEST: "v2.7.6"}}, "c"),
])
def test_a_candidate_is_found_with_and_without_a_release(tmp_path, args, digest):
    proc, output, found = graph_step(tmp_path, **args)
    assert proc.returncode == 0, proc.stderr
    assert output[:2] == ["version=v2.7.7", 'hops=[{"name":"hop","start":"v2.7.6"}]'] and found == digest


@pytest.mark.parametrize("args,hops", [
    # the graph of graph_step says minFrom v2.7.2 for each
    ({"start": "both"}, [("hop-from-v2.7.6", "v2.7.6"), ("hop-from-v2.7.2", "v2.7.2")]),
    ({"start": "v2.7.5"}, [("hop", "v2.7.5")]),
    ({"scenario": "install", "start": "both"}, [("install", "")]),
    ({"scenario": "smoke"}, [("smoke", "")]),
])
def test_one_dispatch_has_a_job_for_each_start_release(tmp_path, args, hops):
    proc, output, _ = graph_step(tmp_path, assets={OWN: "v2.7.7"}, **args)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(output[1].split("=", 1)[1]) == [{"name": n, "start": s} for n, s in hops]


def test_a_hop_says_which_graph_the_lab_gets_and_which_one_that_is_from(tmp_path):
    # the lab's one ends with the candidate; the promotion knows the published one
    proc, output, _ = graph_step(tmp_path, version="v2.7.6", assets={OWN: "v2.7.7"}, url=OWN)
    assert proc.returncode == 0, proc.stderr
    files = json.loads(output[2].removeprefix("files="))
    published, given = (hashlib.sha256(path.read_bytes()).hexdigest() for path in (
        tmp_path / "web" / "0", tmp_path / "graph" / "upgrade-graph.json"))
    assert files == {"graph": published, "given": given} and published != given


def test_each_hop_has_its_own_job_artifact_and_part_of_the_report(tmp_path):
    jobs = yaml.safe_load(WORKFLOWS["lab.yaml"])["jobs"]
    lab, report = jobs["scenario"], jobs["report"]
    assert lab["strategy"] == {"fail-fast": False,
                               "matrix": {"hop": "${{ fromJSON(needs.release.outputs.hops) }}"}}
    assert lab["name"] == "${{ matrix.hop.name }}"
    [upload] = [s for s in lab["steps"] if "upload" in s.get("uses", "")]
    assert upload["with"]["name"] == "lab-${{ matrix.hop.name }}"
    [step] = [s for s in report["steps"] if s.get("id") == "report"]
    script(tmp_path / "gh", "echo '{}'\n")
    script(tmp_path / "python3", 'echo "$*" >"%s/args"\n' % tmp_path)
    asked = {"SCENARIO": "scenario", "VERSION": "version", "SIZE": "size", "WORKLOADS": "workloads",
             "FAULT": "fault", "VIA": "via", "START": "start", "CNI": "cni"}
    assert step["env"]["FILES"] == "${{ needs.release.outputs.files }}"
    assert jobs["release"]["outputs"]["files"] == "${{ steps.graph.outputs.files }}"
    assert {name: value for name, value in step["env"].items() if name in asked} == {
        name: "${{ needs.release.outputs.version }}" if name == "VERSION" else "${{ inputs.%s }}" % key
        for name, key in asked.items()}
    for hops, want in (('[{"name":"hop-from-v1","start":"v1","image":"v0"},{"name":"hop-from-v2","start":"v2"}]',
                        [("hop-from-v1", "v1", "v0"), ("hop-from-v2", "v2", "")]),
                       ('[{"name":"install","start":""}]', [("install", "", "")]),
                       ("", [("hop", "", "")])):       # the job Release failed
        subprocess.run(["bash", "-e", "-c", step["run"]], cwd=tmp_path, check=True, stdout=subprocess.DEVNULL,
                       env=dict(os.environ, PATH="%s:%s" % (tmp_path, os.environ["PATH"]), HOPS=hops,
                                SCENARIO="hop", VERSION="v3", SIZE="s", WORKLOADS="w", FAULT="f", VIA="command", CNI="c", FILES="{}",
                                START="both",
                                GITHUB_OUTPUT="o", GITHUB_STEP_SUMMARY=str(tmp_path / "s"),
                                GITHUB_REPOSITORY="o/r", GITHUB_RUN_ID="1", GITHUB_RUN_ATTEMPT="1"))
        assert (tmp_path / "args").read_text() == (
            "bootc/upgrade/release-planner.py lab --jobs jobs.json --scenario hop --version v3 --size s "
            "--workloads w --fault f --via command --cni c --files {} --asked-start both --run run.json --check-result lab.json" + "".join(
                " --job %s --start %s --image %s --result result/lab-%s/result.json" % (n, start, image, n)
                for n, start, image in want)
            + " --output o\n")


def test_every_choice_of_the_workflow_is_known_to_the_scripts():
    inputs = yaml.safe_load(WORKFLOWS["lab.yaml"])[True]["workflow_dispatch"]["inputs"]
    for key in ("workloads", "fault", "cni"):
        for value in inputs[key]["options"]:
            args = ["sync", "lab-2node", "none", value] if value == "wrong-sha256" else \
                ["sync", "lab-3node", "ceph-vm", value] if value == "hold" else \
                ["sync", "lab-3node", "none", value, "command", "cilium"] if value == "cilium-agent" else \
                ["install", "lab-3control", "none", value] if value in ("etcd-away", "address-away") else \
                ["hop", "lab-3control", "none", value] if value == "etcd-stays-away" else \
                ["hop", "lab-3node", "none", "none", "command", value] if key == "cni" else \
                ["hop", "lab-3node", "ceph-vm", value] if key == "fault" else \
                ["hop", "lab-3node", value, "none"]
            subprocess.run([os.path.join(LAB, "lab-inputs.sh"), *args], check=True)


def test_every_input_of_a_hop_reaches_the_scripts():
    # one that is lost gives a green hop without what was asked for
    jobs = yaml.safe_load(WORKFLOWS["lab.yaml"])["jobs"]
    [run] = [step for step in jobs["scenario"]["steps"] if step["name"] == "Install and check"]
    assert {name: run["env"][name] for name in run["env"] if name != "GH_TOKEN"} == {
        "LAB_" + name.upper(): "${{ inputs.%s }}" % name for name in ("fault", "workloads", "fresh", "via", "cni")}
    [fit] = [step for step in jobs["release"]["steps"] if step["name"] == "The inputs fit together"]
    assert fit["env"] == {name.upper(): "${{ inputs.%s }}" % name
                          for name in ("scenario", "size", "workloads", "fault", "via", "cni")}
    assert re.findall(r'"\$(\w+)"', fit["run"]) == [*fit["env"]]


def test_the_graph_step_knows_the_faults_of_each_scenario():
    workflow = yaml.safe_load(WORKFLOWS["lab.yaml"])
    [step] = [step for step in workflow["jobs"]["release"]["steps"] if step.get("id") == "graph"]
    [known] = re.findall(r'case "\$SCENARIO \$FAULT" in.*?esac', step["run"], re.S)
    inputs = workflow[True]["workflow_dispatch"]["inputs"]
    for scenario in ("install", "hop", "sync"):
        for fault in inputs["fault"]["options"]:
            proc = subprocess.run(["bash", "-c", known], check=False, capture_output=True,
                                  env=dict(os.environ, SCENARIO=scenario, FAULT=fault))
            # with whatever a fault may need besides
            fits = any(subprocess.run(
                [os.path.join(LAB, "lab-inputs.sh"), scenario, size, workloads, fault, "command", cni],
                capture_output=True, check=False).returncode == 0
                       for size in ("lab-3node", "lab-3control")
                       for workloads in ("none", "ceph-vm") for cni in ("calico", "cilium"))
            assert (proc.returncode == 0) is fits, (scenario, fault)


@pytest.mark.parametrize("args, fine", [
    (["smoke", "lab-3node", "none", "none", "command", "cilium"], False),
    (["install", "lab-2node", "none", "none", "command", "cilium"], True),
    (["install", "lab-2node", "none", "none", "command", "x"], False),
    (["install", "lab-2node", "none", "none"], True),       # without the input: Calico
    (["sync", "lab-3node", "none", "cilium-agent", "command", "cilium"], True),
    # it breaks what these do not have, or do not look at after it
    (["sync", "lab-3node", "none", "cilium-agent", "command", "calico"], False),
    (["sync", "lab-3node", "none", "cilium-agent"], False),
    (["hop", "lab-3node", "none", "cilium-agent", "command", "cilium"], False)])
def test_cilium_is_for_what_has_a_cluster(args, fine):
    proc = subprocess.run([os.path.join(LAB, "lab-inputs.sh"), *args], capture_output=True, text=True, check=False)
    assert (proc.returncode == 0) is fine and (fine or "ilium" in proc.stderr or "CNI" in proc.stderr)


@pytest.mark.parametrize("scenario", ["smoke", "install"])
def test_a_release_whose_graph_has_no_digest_can_still_be_installed(tmp_path, scenario):
    # v2.6.0 and older: only a hop needs the digest, and a release before it
    proc, output, _ = graph_step(tmp_path, scenario=scenario, version="v2.7.5", digests=False,
                                 assets={OWN.replace("v2.7.7", "v2.7.5"): "v2.7.5"})
    assert proc.returncode == 0, proc.stderr
    # and the lab's matrix is not empty
    assert output == ["version=v2.7.5", 'hops=[{"name":"%s","start":""}]' % scenario]


@pytest.mark.parametrize("args", [
    {"assets": {LATEST: "v2.7.6"}, "scenario": "install"},              # no release to install
    {"assets": {OWN: "v2.7.7"}, "url": OTHER},                          # a mistyped URL
    {"assets": {OWN: "v2.7.7"}, "start": "v2.7.7"},
])
def test_what_no_lab_can_test_is_red_before_it_waits_for_one(tmp_path, args):
    proc, output, _ = graph_step(tmp_path, **args)
    assert proc.returncode != 0 and output == []


@pytest.mark.parametrize("scenario,fault,fine", [
    ("smoke", "none", True), ("smoke", "no-join", False),
    ("install", "no-join", True), ("install", "stuck-pdb", False), ("install", "failed-unit", False),
    ("hop", "no-join", True), ("hop", "stuck-pdb", True), ("hop", "failed-unit", True),
    ("hop", "ceph-unhealthy", True), ("hop", "lost-vmi", True), ("install", "lost-vmi", False),
    ("hop", "old-image", True), ("sync", "old-image", False),
])
def test_a_fault_that_the_scenario_ignores_is_refused(tmp_path, scenario, fault, fine):
    proc, output, _ = graph_step(tmp_path, scenario=scenario, fault=fault, assets={OWN: "v2.7.7"})
    assert (proc.returncode == 0) is fine and bool(output) is fine
    assert fine or fault in proc.stdout


def test_the_planner_says_what_a_release_is():
    # the glob v[0-9]*.[0-9]*.[0-9]* takes v2.8.0-rc1 too
    [step] = [step for step in yaml.safe_load(WORKFLOWS["lab.yaml"])["jobs"]["release"]["steps"]
              if step.get("id") == "latest"]
    assert "latest-release.sh" in step["run"] and "[0-9]" not in step["run"]


def test_nothing_is_uploaded_unless_it_was_redacted():
    steps = yaml.safe_load(WORKFLOWS["lab.yaml"])["jobs"]["scenario"]["steps"]
    uploads = [i for i, step in enumerate(steps) if "upload" in step.get("uses", "")]
    redact = [i for i, step in enumerate(steps) if step.get("id") == "redact"]
    assert len(uploads) == len(redact) == 1 and redact[0] < uploads[0]
    assert "steps.redact.outcome == 'success'" in steps[uploads[0]]["if"]


# ---------------------------------------------------------------------------
# The private network
# ---------------------------------------------------------------------------
def network():
    names = ("LAB_SUBNET", "LAB_NODES", "LAB_DHCP_RANGE")
    out = subprocess.run(["bash", "-c", '. "$1"; shift; for n; do printf "%s\\0" "${!n}"; done',
                          "-", os.path.join(LAB, "network.env"), *names],
                         capture_output=True, text=True, check=True).stdout
    return dict(zip(names, out.split("\0")))


@pytest.mark.parametrize("used", ["10.100.0.0/18", "10.96.0.0/16", "10.85.0.0/16",
                                  "10.0.2.0/24", "172.17.0.0/16", "192.168.122.0/24"])
def test_the_bridge_meets_no_network_of_a_node(used):
    ours = ipaddress.ip_network(network()["LAB_SUBNET"])
    assert not ours.overlaps(ipaddress.ip_network(used))


def test_every_nested_node_has_its_own_address():
    env = network()
    ours = ipaddress.ip_network(env["LAB_SUBNET"])
    nodes = [line.split("=") for line in env["LAB_NODES"].splitlines()]
    assert [name for name, _, _ in nodes] == ["control", "worker1", "worker2"]
    addresses = [ipaddress.ip_address(ip) for _, _, ip in nodes]
    low, high = map(ipaddress.ip_address, env["LAB_DHCP_RANGE"].split(","))
    assert len(set(addresses)) == len({mac for _, mac, _ in nodes}) == 3
    assert all(a in ours and not low <= a <= high for a in addresses)
    for name, mac, ip in nodes:
        proc = subprocess.run([os.path.join(LAB, "lab-network.sh"), "node", name],
                              capture_output=True, text=True, check=True)
        assert proc.stdout.split() == ["lab-" + name, mac, ip]
        assert len("lab-" + name) <= 15     # the kernel's limit


@pytest.mark.parametrize("mtu", [1500, 1280])
def test_the_nested_nodes_send_and_ask_for_no_more_than_the_lab_carries(tmp_path, mtu):
    # The VM of a Kubernetes lab is behind a tunnel. The nodes' bridge has 1500,
    # and an answer that is too large for the lab never arrives.
    for name, text in {
            "ip": 'case "$*" in\n"-j route get "*) echo \'[{"dst":"1.1.1.1","dev":"up0"}]\' ;;\n'
                  '"-j link show dev up0") echo \'[{"ifname":"up0","mtu":%d}]\' ;;\n'
                  '-j*) echo "[]" ;;\nesac\n' % mtu,
            "iptables": 'echo "$*" >>"%s/rules"\n' % tmp_path,
            "sysctl": "", "dnsmasq": ""}.items():
        script(tmp_path / name, text)
    subprocess.run([os.path.join(LAB, "lab-network.sh"), "up"], check=True, timeout=HANG,
                   env=dict(os.environ, LAB_RUN=str(tmp_path / "run"),
                            PATH="%s:%s" % (tmp_path, os.environ["PATH"])))
    rules = (tmp_path / "rules").read_text().splitlines()
    clamps = [i for i, rule in enumerate(rules) if "TCPMSS" in rule]
    accepts = [i for i, rule in enumerate(rules)
               if rule.endswith("ACCEPT") and "-i k4alllab0 -o k4alllab0" not in rule]
    assert [re.search(r"-([io]) k4alllab0 .*--set-mss (\d+)", rules[i]).groups()
            for i in clamps] == [("i", str(mtu - 40)), ("o", str(mtu - 40))]
    assert max(clamps) < min(accepts)


# ---------------------------------------------------------------------------
# The recipe
# ---------------------------------------------------------------------------
def script(path, text):
    path.write_text("#!/bin/bash\n" + text)
    path.chmod(0o755)


@pytest.fixture
def vm(tmp_path):
    """A runner VM's directories, with stand-ins for GitHub's runner."""
    for name in ("etc", "state", "runner"):
        (tmp_path / name).mkdir()
    script(tmp_path / "runner" / "config.sh",
           'echo "$ACTIONS_RUNNER_INPUT_TOKEN|$*" >>"%s/config.log"; touch .runner\n' % tmp_path)
    script(tmp_path / "runner" / "run.sh", 'echo ran >>"%s/run.log"\n' % tmp_path)
    return tmp_path


def in_vm(vm, name, *args, mode="ephemeral", stdin="", **env):
    (vm / "etc" / "settings.env").write_text(
        "LAB_SIZE=lab-2node\nLAB_REGISTRATION=%s\n" % mode)
    user = subprocess.run(["id", "-un"], capture_output=True, text=True, check=True).stdout.strip()
    return subprocess.run(
        [os.path.join(RECIPE, name), *args], input=stdin, capture_output=True, text=True,
        timeout=HANG, check=False,
        # As under systemd. A test run in the background of a shell ignores it,
        # and bash cannot trap what it was started without.
        preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
        env=dict(os.environ, LAB_ETC=str(vm / "etc"), LAB_STATE=str(vm / "state"),
                 RUNNER_DIR=str(vm / "runner"), RUNNER_USER=user, POLL="0.1", **env))


@pytest.mark.parametrize("mode,ephemeral", [("ephemeral", True), ("persistent", False)])
def test_one_line_of_the_settings_sets_the_registration(vm, mode, ephemeral):
    proc = in_vm(vm, "register.sh", mode=mode, stdin="T0KEN\n")
    assert proc.returncode == 0, proc.stderr
    token, args = (vm / "config.log").read_text().strip().split("|")
    assert token == "T0KEN" and "T0KEN" not in args + proc.stdout + proc.stderr
    assert ("--ephemeral" in args.split()) is ephemeral
    assert "--labels k4all-lab,lab-2node" in args


def test_a_vm_takes_one_job_and_no_more_until_it_is_reset(vm):
    assert in_vm(vm, "register.sh", "--needs-token").returncode == 0
    in_vm(vm, "register.sh", stdin="T\n")
    assert in_vm(vm, "register.sh", "--needs-token").returncode != 0
    assert in_vm(vm, "run-one-job.sh").returncode == 0
    (vm / "runner" / ".runner").unlink()        # an ephemeral runner removes it
    assert in_vm(vm, "register.sh", "--needs-token").returncode != 0
    assert in_vm(vm, "run-one-job.sh").returncode != 0
    assert (vm / "run.log").read_text() == "ran\n"


def test_a_persistent_runner_stops_after_its_first_job(vm):
    (vm / "runner" / ".runner").touch()
    (vm / "runner" / "bin").mkdir()
    # The listener goes on until it gets a signal; its first job ends at once.
    script(vm / "runner" / "bin" / "Runner.Listener",
           'trap \'echo stopped >>"%s/run.log"; exit 0\' INT\n'
           'touch "$LAB_STATE/job-done"\nwhile true; do sleep 0.1; done\n' % vm)
    script(vm / "runner" / "run.sh", '"$RUNNER_DIR/bin/Runner.Listener"\n')
    assert in_vm(vm, "run-one-job.sh", mode="persistent").returncode == 0
    assert (vm / "run.log").read_text() == "stopped\n"


@pytest.mark.parametrize("wanted,result,kept", [
    # no verdict is no good one: an empty file is what a full disk leaves
    (True, '{"passed": false}', True), (True, None, True), (True, "{", True), (True, "", True),
    (True, '{"passed": true}', False), (False, '{"passed": false}', False)])
def test_the_disks_of_a_red_run_stay_when_the_lab_wants_them(vm, wanted, result, kept):
    # GitHub's runner empties RUNNER_TEMP right after this hook
    temp, red = vm / "temp", vm / "state" / "red"
    (temp / "work" / "control").mkdir(parents=True)
    (temp / "work" / "control" / "disk.qcow2").write_text("disk")
    (temp / "out").mkdir()
    if result is not None:
        (temp / "out" / "result.json").write_text(result)
    if wanted:
        red.mkdir()
    proc = in_vm(vm, "job-completed.sh", RUNNER_TEMP=str(temp))
    assert proc.returncode == 0, proc.stderr
    assert (vm / "state" / "job-done").exists()
    assert (red / "work" / "control" / "disk.qcow2").exists() is kept
    assert (red / "out").exists() is kept
    assert (temp / "work").exists() is not kept
    assert red.exists() is wanted


def test_the_hook_after_a_job_never_fails_it(vm):
    # a job that ended before its first step has no work
    (vm / "state" / "red").mkdir()
    assert in_vm(vm, "job-completed.sh", RUNNER_TEMP=str(vm / "none")).returncode == 0
    (vm / "state" / "job-done").unlink()
    (vm / "temp" / "work").mkdir(parents=True)
    (vm / "state" / "red" / "work" / "x").mkdir(parents=True)       # it cannot be moved there
    proc = in_vm(vm, "job-completed.sh", RUNNER_TEMP=str(vm / "temp"))
    assert proc.returncode == 0 and "not kept" in proc.stdout
    assert (vm / "state" / "job-done").exists()


def test_without_a_folder_of_the_runner_the_hook_moves_nothing_of_the_machine(vm):
    # "$RUNNER_TEMP/work" is then /work. The machine that runs this test may have one: so
    # the hook's commands get a made-up root in front of every path outside of it.
    root = vm / "root"
    for name in ("work", "out"):
        (root / name).mkdir(parents=True)
    (vm / "state" / "red").mkdir()
    (vm / "bash.env").write_text("""
inside() { ARGS=(); for a; do case "$a" in "%(vm)s"/*) ;; /*) a="%(vm)s/root$a" ;; esac; ARGS+=("$a"); done; }
[() { inside "$@"; builtin [ "${ARGS[@]}"; }
mv() { inside "$@"; command mv "${ARGS[@]}"; }
""" % {"vm": vm})
    proc = in_vm(vm, "job-completed.sh", RUNNER_TEMP="", BASH_ENV=str(vm / "bash.env"))
    assert proc.returncode == 0 and (vm / "state" / "job-done").exists(), proc.stderr
    assert (root / "work").exists() and (root / "out").exists()
    assert list((vm / "state" / "red").iterdir()) == []


def test_a_jit_runner_reads_its_one_job_config_from_the_attached_disk(vm):
    script(vm / "runner" / "run.sh",
           'echo "$ACTIONS_RUNNER_INPUT_JITCONFIG|$*" >>"%s/run.log"\n' % vm)
    (vm / "jit").mkdir()
    env = {"mode": "jit", "LAB_JIT": str(vm / "jit")}
    # nobody registers this VM: without its disk it only waits
    assert in_vm(vm, "register.sh", "--needs-token", **env).returncode != 0
    proc = in_vm(vm, "run-one-job.sh", JIT_TIMEOUT="1", **env)
    assert proc.returncode != 0 and "no config" in proc.stderr      # and the VM goes off
    assert not (vm / "run.log").exists()
    (vm / "jit" / "jitToken").write_text("SjFU")
    proc = in_vm(vm, "run-one-job.sh", **env)
    assert proc.returncode == 0, proc.stderr
    # in the environment, on no command line and in no log
    assert (vm / "run.log").read_text() == "SjFU|\n"
    assert "SjFU" not in proc.stdout + proc.stderr
    assert in_vm(vm, "run-one-job.sh", **env).returncode != 0      # one job
    assert (vm / "run.log").read_text() == "SjFU|\n"


@pytest.mark.parametrize("job", [True, False])
def test_a_jit_vm_that_gets_no_job_goes_off(vm, job):
    # ARC starts it for a job that waits: a VM without one is broken (no
    # network, a runner that is too old), and holds the lab's only place.
    (vm / "jit").mkdir()
    (vm / "jit" / "jitToken").write_text("SjFU")
    # The time limit passes in one sleep of the watch, which with a job comes
    # after the hook's mark. The job goes on until the watch, a child of the
    # same process, has ended.
    (vm / "clock").write_text(
        'unset SECONDS; SECONDS=0\nsleep() { until [ -n "$IDLE" ] || [ -e "$LAB_STATE/job-started" ]; do '
        'command sleep 0.05; done; SECONDS=$((SECONDS + 900)); }\n')
    script(vm / "runner" / "run.sh",
           "GITHUB_EVENT_NAME=schedule '%s/job-started.sh'\n"
           "while pgrep -P $$ >/dev/null; do command sleep 0.05; done\necho ran >>'%s/run.log'\n"
           % (RECIPE, vm) if job else "exec sleep %d\n" % (2 * HANG))
    proc = in_vm(vm, "run-one-job.sh", mode="jit", LAB_JIT=str(vm / "jit"), IDLE_TIMEOUT="900",
                 IDLE="" if job else "yes", BASH_ENV=str(vm / "clock"))
    assert (proc.returncode == 0) is job
    assert (vm / "run.log").exists() is job


def start_job(vm, event, off="exit 0"):
    """Starts a copy of the hook, next to a stand-in for end-machine.sh: the
    real one would switch off the machine that runs the tests."""
    hooks = vm / "hooks"
    hooks.mkdir()
    shutil.copy(os.path.join(RECIPE, "job-started.sh"), hooks)
    script(hooks / "end-machine.sh", 'echo off >>"%s/off.log"\n%s\n' % (vm, off))
    # as the runner starts it
    (vm / "clock").write_text('sleep() { echo >>"%s/sleeps"; command sleep 0.05; }\n' % vm)
    return subprocess.Popen(["bash", "-e", hooks / "job-started.sh"], stdout=subprocess.DEVNULL,
                            env=dict(os.environ, GITHUB_EVENT_NAME=event, LAB_STATE=str(vm / "state"),
                                     BASH_ENV=str(vm / "clock")), start_new_session=True)


@pytest.mark.parametrize("event", ["workflow_dispatch", "schedule"])
def test_the_runner_takes_the_events_that_only_a_maintainer_starts(vm, event):
    assert start_job(vm, event).wait(timeout=HANG) == 0
    assert not (vm / "off.log").exists()


@pytest.mark.parametrize("event", ["pull_request", "pull_request_target", "push", ""])
@pytest.mark.parametrize("off", ["exit 0", "exit 1"])
def test_a_refused_job_ends_the_machine_and_never_reaches_its_steps(vm, event, off):
    # A hook that returns, also with an error, lets the job go on to its
    # steps with `if: always()`.
    hook = start_job(vm, event, off)
    try:
        # it has slept three times, or it has returned
        sleeps = vm / "sleeps"
        wait_until(lambda: hook.poll() is not None
                   or sleeps.exists() and len(sleeps.read_text()) >= 3)
        assert hook.poll() is None
        assert (vm / "off.log").read_text() == "off\n"
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(hook.pid, signal.SIGKILL)
        hook.wait()


@pytest.mark.parametrize("lab", [True, False])
def test_the_machine_is_switched_off_at_once_and_only_a_lab_runner(vm, lab):
    with open(os.path.join(RECIPE, "end-machine.sh"), encoding="utf-8") as fh:
        text = fh.read()
    # never the real one: a copy with a stand-in for sudo
    assert text.count("/usr/bin/sudo") == text.count("sudo") > 0
    script(vm / "sudo", 'echo "$*" >>"%s/sudo.log"; cat >/dev/null\n' % vm)
    script(vm / "end-machine.sh", text.replace("/usr/bin/sudo", str(vm / "sudo"))
           .replace("/etc/k4all-lab", str(vm / "etc")))
    if lab:
        (vm / "etc" / "settings.env").touch()
    subprocess.run([vm / "end-machine.sh"], stdin=subprocess.DEVNULL, timeout=HANG, check=False)
    log = (vm / "sudo.log").read_text().splitlines() if (vm / "sudo.log").exists() else []
    # twice --force: no service is stopped first, so nothing can delay it
    assert log[:1] == (["-n /usr/bin/systemctl poweroff --force --force"] if lab else [])


def test_the_template_gets_every_script_of_the_recipe_that_runs_in_the_vm():
    with open(os.path.join(RECIPE, "install.sh"), encoding="utf-8") as fh:
        [names] = re.findall(r'"\$HERE"/\{([\w,-]+)\}\.sh "\$LIB/"', fh.read())
    scripts = {name[:-3] for name in os.listdir(RECIPE) if name.endswith(".sh")}
    assert set(names.split(",")) == scripts - {"install", "reset-loop"}


@pytest.mark.parametrize("off,waits,reset,want", [
    (True, False, "true", ["reset", "start"]),
    (True, False, "false", ["reset"]),              # never start a dirty VM
    (False, True, "true", ["token T0KEN"]),
    (False, False, "true", []),                     # a job is running
])
def test_the_reset_loop(tmp_path, off, waits, reset, want):
    log = tmp_path / "log"
    log.touch()
    script(tmp_path / "vm", 'case "$*" in\n*--needs-token) exit %d ;;\n'
           '*register.sh) echo "token $(cat)" >>"%s" ;;\nesac\n' % (0 if waits else 1, log))
    (tmp_path / "conf").write_text(
        "VM_OFF=%s\nVM_RESET='echo reset >>%s; %s'\nVM_START='echo start >>%s'\n"
        "VM_SSH=%s/vm\nTOKEN_COMMAND='echo T0KEN'\n"
        % (str(off).lower(), log, reset, log, tmp_path))
    proc = subprocess.run([os.path.join(RECIPE, "reset-loop.sh"), tmp_path / "conf", "--once"],
                          capture_output=True, text=True, check=False)
    assert log.read_text().splitlines() == want, proc.stderr
    assert "T0KEN" not in proc.stdout + proc.stderr


def test_the_example_settings_are_valid():
    subprocess.run(["python3", os.path.join(LAB, "lab-redact.py"), "check", "--settings",
                    os.path.join(RECIPE, "settings.env.example")], check=True)
