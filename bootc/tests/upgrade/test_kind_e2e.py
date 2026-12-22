"""The kind e2e's own logic, offline: bootc/tests/kind/kind-e2e.py says when
it runs, which manifests it installs, and what kind cannot run of them."""

import importlib.machinery
import importlib.util
import json
import os
import re
import subprocess
import sys

import pytest
import yaml

from conftest import REPO

SCRIPT = os.path.join(REPO, "bootc", "tests", "kind", "kind-e2e.py")
WORKFLOW = os.path.join(REPO, ".github", "workflows", "kind-e2e.yaml")
MANIFEST = "bootc/overlay/usr/local/share/k4all-release.yaml"


def _load():
    loader = importlib.machinery.SourceFileLoader("kind_e2e", SCRIPT)
    spec = importlib.util.spec_from_loader("kind_e2e", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


kind_e2e = _load()


def run(*args, stdin=""):
    return subprocess.run([sys.executable, SCRIPT] + [str(a) for a in args],
                          input=stdin, capture_output=True, text=True, check=False)


# --- affected -----------------------------------------------------------------
@pytest.mark.parametrize("changed, expected", [
    ([MANIFEST], "true"),
    (["README.md", MANIFEST], "true"),
    (["bootc/tests/kind/kind-e2e.py"], "true"),
    ([".github/workflows/kind-e2e.yaml"], "true"),
    (["README.md", "bootc/Containerfile"], "false"),
    (["bootc/overlay/usr/local/share/k4all-release.yaml.md"], "false"),
    ([], "false"),
])
def test_it_runs_only_when_the_release_manifest_or_the_test_changes(changed, expected):
    proc = run("affected", stdin="".join(path + "\n" for path in changed))
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == expected


# --- select -------------------------------------------------------------------
RELEASES = [
    {"tagName": "v2.8.0-rc.1", "isDraft": False, "isPrerelease": True},
    {"tagName": "v2.7.7", "isDraft": True, "isPrerelease": False},
    {"tagName": "headlamp-plugin-v0.5.0", "isDraft": False, "isPrerelease": False},
    {"tagName": "v2.7.6", "isDraft": False, "isPrerelease": False},
    {"tagName": "v2.7.10", "isDraft": False, "isPrerelease": True},
    {"tagName": "v2.7.5", "isDraft": False, "isPrerelease": False},
]
TAGS = "v2.7.5\nv2.7.6\nv2.7.7-rc.1\nv2.7.10\n"


def select(tmp_path, candidate=None, tags=TAGS, listed=("v2.7.6", "v2.7.7")):
    releases = tmp_path / "releases.json"
    releases.write_text(json.dumps(RELEASES))
    graph = tmp_path / "releases.yaml"
    graph.write_text(yaml.safe_dump({"releases": [{"version": v} for v in listed]}))
    args = ["select", "--releases", releases, "--graph", graph]
    if candidate is not None:
        args += ["--candidate", candidate]
    return run(*args, stdin=tags)


@pytest.mark.parametrize("candidate, expected", [
    # a pull request: the checked-out manifest, after the latest release's
    (None, "from=v2.7.6\nto=\n"),
    ("", "from=v2.7.6\nto=\n"),
    # a candidate with a tag: the manifest it was built from
    ("v2.7.7-rc.1", "from=v2.7.6\nto=v2.7.7-rc.1\n"),
    ("2.7.7-rc.1", "from=v2.7.6\nto=v2.7.7-rc.1\n"),
    # published dark, as a prerelease (#254): not its own previous release
    ("v2.7.10", "from=v2.7.6\nto=v2.7.10\n"),
    # not tagged yet, but an entry of releases.yaml: the checked-out manifest
    ("v2.7.7", "from=v2.7.6\nto=\n"),
    # the latest release itself: after the one before it
    ("v2.7.6", "from=v2.7.5\nto=v2.7.6\n"),
])
def test_the_new_manifest_follows_the_latest_release(tmp_path, candidate, expected):
    proc = select(tmp_path, candidate)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == expected


@pytest.mark.parametrize("candidate, why", [
    ("v2.7.8", "neither a tag nor an entry of releases.yaml"),
    ("main", "not a release version"),
    ("v2.7.5", "no published release before v2.7.5"),
])
def test_a_candidate_it_cannot_test_is_refused(tmp_path, candidate, why):
    proc = select(tmp_path, candidate)
    assert proc.returncode == 1
    assert why in proc.stderr
    assert proc.stdout == ""


# --- operator -----------------------------------------------------------------
def manifest(**components):
    return {"apiVersion": "k4all.magesgate.com/v1alpha1", "kind": "ReleaseManifest",
            "metadata": {"name": "k4all"}, "spec": {"components": components}}


def write(path, data):
    path.write_text(yaml.safe_dump(data))
    return path


def test_the_operator_is_the_one_the_manifest_pins(tmp_path):
    path = write(tmp_path / "m.yaml", manifest(**{"k4all-operator": {
        "type": "manifest", "version": "v9.8.7",
        "source": "https://example.com/{{ version }}/install.yaml"}}))
    proc = run("operator", path)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == ("version=v9.8.7\n"
                           "install=https://example.com/v9.8.7/install.yaml\n")


def test_a_manifest_without_an_operator_pin_is_refused(tmp_path):
    proc = run("operator", write(tmp_path / "m.yaml", manifest(calico={"version": "v1"})))
    assert proc.returncode == 1
    assert "k4all-operator" in proc.stderr


# --- prepare ------------------------------------------------------------------
CONFIG = {"kind": "ClusterConfig", "spec": {
    "networking": {"cni": {"type": "calico"}},
    "features": {"virt": {"enabled": False}, "argocd": {"enabled": False}},
    "componentOverrides": {"cert-manager": {"helmArgs": ["--set a=b"]}}}}


def prepare(tmp_path, old, new):
    out = tmp_path / "out"
    out.mkdir()
    proc = run("prepare", "--from", write(tmp_path / "old.yaml", old),
               "--to", write(tmp_path / "new.yaml", new),
               "--config", write(tmp_path / "config.yaml", CONFIG), "--out", out)
    return proc, out


def components(path):
    return yaml.safe_load(path.read_text())["spec"]["components"]


def test_what_the_operator_would_not_install_is_left_out_with_its_reason():
    kept, left_out = kind_e2e.split_components({
        "calico": {"version": "1"},
        "cilium": {"version": "1"},
        "cilium-cli": {"version": "1"},
        "kube-vip": {"version": "1", "management": "Unmanaged"},
        "by-hand": {"version": "1", "management": "Unmanaged"},
        "k4all-operator": {"version": "1", "management": "Managed"},
        "kubevirt": {"version": "1", "featureGate": "virt"},
        "rook-ceph": {"version": "1", "featureGate": "rook"},
        "brand-new": {"version": "1", "featureGate": "warp"},
        "headlamp": {"version": "1"},
    })
    assert kept == ["calico", "headlamp"]
    assert sorted(left_out) == ["brand-new", "by-hand", "cilium", "cilium-cli",
                                "k4all-operator", "kube-vip", "kubevirt", "rook-ceph"]
    assert "calico" in left_out["cilium"]
    assert "/dev/kvm" in left_out["kubevirt"]
    assert "disk" in left_out["rook-ceph"]
    assert "Unmanaged" in left_out["by-hand"]
    # a gate this test does not know is said, never installed by guess
    assert "warp" in left_out["brand-new"]


def test_a_component_without_a_gate_goes_in_without_being_listed_here():
    kept, left_out = kind_e2e.split_components({"tomorrow": {"version": "1"}})
    assert (kept, left_out) == (["tomorrow"], {})


def test_both_manifests_are_filtered_and_nothing_else_of_them_changes(tmp_path):
    calico = {"version": "v1", "dependsOn": ["cilium"], "inlineManifests": ["a: 1\n"]}
    old = manifest(calico=calico, cilium={"version": "1.0"})
    new = manifest(calico=dict(calico, version="v2"), cilium={"version": "1.1"},
                   velero={"version": "9", "featureGate": "velero"})
    proc, out = prepare(tmp_path, old, new)
    assert proc.returncode == 0, proc.stderr
    assert components(out / "from.yaml") == {"calico": calico}
    assert components(out / "to.yaml") == {"calico": dict(calico, version="v2")}
    assert yaml.safe_load((out / "to.yaml").read_text())["metadata"] == {"name": "k4all"}


def test_a_component_the_new_release_removes_stays_to_be_uninstalled(tmp_path):
    old = manifest(calico={"version": "v1"}, nginx={"version": "4"})
    new = manifest(calico={"version": "v1"},
                   nginx={"version": "4", "management": "Removed"})
    proc, out = prepare(tmp_path, old, new)
    assert proc.returncode == 0, proc.stderr
    assert components(out / "to.yaml")["nginx"]["management"] == "Removed"
    assert "| nginx | 4 | removed |" in proc.stdout


def test_the_cluster_config_turns_on_the_features_kind_can_run(tmp_path):
    proc, out = prepare(tmp_path, manifest(calico={"version": "v1"}),
                        manifest(calico={"version": "v1"}))
    assert proc.returncode == 0, proc.stderr
    config = yaml.safe_load((out / "cluster-config.yaml").read_text())
    for feature in kind_e2e.FEATURES_ON:
        assert config["spec"]["features"][feature] == {"enabled": True}
    assert config["spec"]["features"]["virt"] == {"enabled": False}
    assert config["spec"]["componentOverrides"] == CONFIG["spec"]["componentOverrides"]


def test_the_summary_lists_what_ran_and_what_was_left_out(tmp_path):
    old = manifest(calico={"version": "v1"})
    new = manifest(calico={"version": "v2"}, metallb={"version": "v5"},
                   cilium={"version": "1.1"})
    proc, _ = prepare(tmp_path, old, new)
    assert "| calico | v1 | v2 |" in proc.stdout
    assert "| metallb | - | v5 |" in proc.stdout
    assert re.search(r"\| cilium \| 1\.1 \| .*calico.* \|", proc.stdout)


def test_equal_manifests_are_said_to_test_no_upgrade(tmp_path):
    old = manifest(calico={"version": "v1"}, cilium={"version": "1.0"})
    new = manifest(calico={"version": "v1"}, cilium={"version": "1.1"})
    proc, _ = prepare(tmp_path, old, new)
    assert "nothing to upgrade in kind" in proc.stdout


# --- settled --------------------------------------------------------------------
def pod(namespace, name, ready=True, phase="Running", waiting=None, owner="ReplicaSet",
        init_waiting=None, deleted=False):
    def status(reason):
        return [{"name": "c", "state": {"waiting": {"reason": reason}}}] if reason else []
    metadata = {"namespace": namespace, "name": name, "ownerReferences": [{"kind": owner}]}
    if deleted:
        metadata["deletionTimestamp"] = "2026-12-22T00:00:00Z"
    return {"metadata": metadata, "status": {
        "phase": phase,
        "conditions": [{"type": "Ready", "status": "True" if ready else "False"}],
        "containerStatuses": status(waiting),
        "initContainerStatuses": status(init_waiting)}}


def settled(tmp_path, pods, state="Installed", version="v2", message="", spec=None):
    files = {
        "to.yaml": manifest(traefik=dict({"version": "v2"}, **(spec or {}))),
        "release.json": {"status": {"components": {
            "traefik": {"state": state, "installedVersion": version, "message": message},
            "kubevirt-cr": {"state": "Failed"}}}},
        "pods.json": {"items": pods}}
    for name, data in files.items():
        (tmp_path / name).write_text(json.dumps(data))
    return run("settled", "--manifest", tmp_path / "to.yaml",
               "--release", tmp_path / "release.json", "--pods", tmp_path / "pods.json")


def test_a_cluster_with_every_component_and_pod_ready_has_settled(tmp_path):
    proc = settled(tmp_path, [
        pod("traefik", "traefik-1"),
        pod("argocd", "init-1", ready=False, phase="Succeeded", owner="Job"),
        pod("argocd", "init-0", ready=False, phase="Failed", owner="Job"),
        pod("traefik", "traefik-0", ready=False, deleted=True)])
    assert (proc.returncode, proc.stdout) == (0, ""), proc.stderr


def test_a_pod_whose_image_does_not_exist_is_a_problem(tmp_path):
    # Helm components are Installed without their pods, and a rolling update
    # keeps the old pod serving: only the pods tell of a broken image pin
    proc = settled(tmp_path, [
        pod("headlamp", "headlamp-old"),
        pod("headlamp", "headlamp-new", ready=False, phase="Pending",
            init_waiting="ImagePullBackOff")])
    assert proc.returncode == 1
    assert "headlamp/headlamp-new" in proc.stdout and "ImagePullBackOff" in proc.stdout
    assert "headlamp-old" not in proc.stdout


def test_the_pods_kind_cannot_run_may_wait_but_not_for_an_image(tmp_path):
    waiting = pod("topolvm-system", "topolvm-lvmd-0-7m5bx", ready=False,
                  waiting="CrashLoopBackOff", owner="DaemonSet")
    assert settled(tmp_path, [waiting]).returncode == 0
    broken = pod("topolvm-system", "topolvm-lvmd-0-7m5bx", ready=False,
                 waiting="ErrImagePull", owner="DaemonSet")
    proc = settled(tmp_path, [broken])
    assert proc.returncode == 1 and "ErrImagePull" in proc.stdout
    other = pod("topolvm-system", "topolvm-controller-1", ready=False)
    assert settled(tmp_path, [other]).returncode == 1


@pytest.mark.parametrize("state, version", [("Failed", "v2"), ("Installed", "v1")])
def test_a_component_that_is_not_at_its_version_is_a_problem(tmp_path, state, version):
    proc = settled(tmp_path, [pod("a", "b")], state=state, version=version,
                   message="chart not found")
    assert proc.returncode == 1
    assert "traefik" in proc.stdout and "chart not found" in proc.stdout


def test_a_removed_component_has_settled_once_it_is_gone(tmp_path):
    removed = {"management": "Removed"}
    pods = [pod("a", "b")]
    assert settled(tmp_path, pods, "Removed", "", spec=removed).returncode == 0
    assert settled(tmp_path, pods, "Installed", spec=removed).returncode == 1


def test_no_pods_at_all_is_a_problem(tmp_path):
    assert settled(tmp_path, []).returncode == 1


def test_the_summary_names_the_pods_kind_cannot_run(tmp_path):
    old = manifest(topolvm={"version": "1"})
    proc, _ = prepare(tmp_path, old, old)
    assert "topolvm-system/topolvm-lvmd-" in proc.stdout


# --- the release manifest the image ships ---------------------------------------
def test_the_shipped_manifest_keeps_what_the_operators_suite_checks():
    with open(os.path.join(REPO, MANIFEST), encoding="utf-8") as fh:
        shipped = yaml.safe_load(fh)["spec"]["components"]
    kept, left_out = kind_e2e.split_components(shipped)
    assert {"calico", "cert-manager", "metrics-server", "metallb", "traefik",
            "headlamp", "gateway-api"} <= set(kept)
    assert {"cilium", "kubevirt", "rook-ceph", "k4all-operator"} <= set(left_out)
    assert not set(kept) & set(left_out)
    assert set(kept) | set(left_out) == set(shipped)


# --- the workflow ---------------------------------------------------------------
def workflow():
    with open(WORKFLOW, encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    data["on"] = data.pop(True, data.get("on"))     # YAML 1.1 reads "on" as true
    return data


def test_the_job_reports_on_every_pull_request():
    # a required check that does not run blocks the merge: no filter on the
    # trigger, no condition or matrix on the job
    data = workflow()
    assert data["on"]["pull_request"] is None
    assert list(data["jobs"]) == ["kind-e2e"]
    job = data["jobs"]["kind-e2e"]
    assert "if" not in job and "strategy" not in job
    assert job["name"] == "kind-e2e"
    assert "candidate_version" in data["on"]["workflow_dispatch"]["inputs"]


def test_every_step_after_the_decision_waits_for_it():
    steps = workflow()["jobs"]["kind-e2e"]["steps"]
    decision = next(i for i, step in enumerate(steps) if step.get("id") == "decide")
    for step in steps[decision + 1:]:
        assert "steps.decide.outputs.run" in step.get("if", ""), step["name"]


def test_kind_runs_the_kubernetes_minor_the_image_ships():
    with open(os.path.join(REPO, "bootc", "Containerfile"), encoding="utf-8") as fh:
        shipped = re.search(r"^ARG KUBERNETES_VERSION=(\d+\.\d+)\.", fh.read(), re.M).group(1)
    node = workflow()["env"]["KIND_NODE_IMAGE"]
    assert node.startswith("kindest/node:v%s." % shipped), (
        "bump KIND_NODE_IMAGE (and KIND_VERSION, KIND_SHA256) with the image's Kubernetes minor")


def run_step(tmp_path, name, **commands):
    """Runs the shell of a step of the workflow, with a stand-in for each of
    ``commands`` {name: shell}."""
    [step] = [step for step in workflow()["jobs"]["kind-e2e"]["steps"] if step["name"] == name]
    tools = tmp_path / "bin"
    tools.mkdir()
    for command, text in commands.items():
        (tools / command).write_text("#!/bin/bash\n" + text)
        (tools / command).chmod(0o755)
    (tmp_path / "bootc").symlink_to(os.path.join(REPO, "bootc"))
    return subprocess.run(
        ["bash", "-e", "-c", step["run"]], cwd=tmp_path, capture_output=True, text=True,
        check=False, timeout=60, env=dict(
            os.environ, **workflow()["env"], RUNNER_TEMP=str(tmp_path), GITHUB_STEP_SUMMARY=str(
                tmp_path / "summary"), PATH="%s:%s" % (tools, os.environ["PATH"])))


@pytest.mark.parametrize("answers, code, text", [
    ("[ $n -gt 2 ]", 0, "every component"),     # the first two calls fail
    ("false", 1, "kubectl"),
])
def test_one_kubectl_call_that_fails_does_not_end_the_wait(tmp_path, answers, code, text):
    (tmp_path / "operator" / "k4all").mkdir(parents=True)
    write(tmp_path / "operator" / "k4all" / "to.yaml", manifest(traefik={"version": "v2"}))
    (tmp_path / "answer-releasemanifest").write_text(json.dumps({"status": {"components": {
        "traefik": {"state": "Installed", "installedVersion": "v2"}}}}))
    (tmp_path / "answer-pods").write_text(json.dumps({"items": [pod("a", "b")]}))
    proc = run_step(tmp_path, "Every component and its pods settle", sleep="", kubectl=(
        'echo x >> calls; n=$(wc -l < calls)\n%s && cat "answer-$2"\n' % answers))
    assert proc.returncode == code, proc.stderr
    assert text in proc.stdout.lower()


@pytest.mark.parametrize("right", [True, False])
def test_a_kind_that_is_not_the_pinned_one_is_not_installed(tmp_path, right):
    log = tmp_path / "log"
    sums = 'exit 0\n' if right else 'exec /usr/bin/sha256sum "$@"\n'
    proc = run_step(
        tmp_path, "Create the kind cluster", sudo='echo "sudo $*" >> log\n',
        kind='echo "kind $1" >> log\n', sha256sum=sums,
        curl='while [ "$1" != -o ]; do shift; done; echo something else > "$2"\n')
    assert (proc.returncode == 0) is right
    assert log.exists() is right
