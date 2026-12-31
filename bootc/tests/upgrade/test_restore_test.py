"""The restore test (k4all#572), offline: what it compares (bootc/tests/vm/
restore-checks.py), its steps (restore-test.sh) with stand-ins for the VM and for the
installation, and what restore-on-node.sh does on the node."""

import base64
import copy
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys

import pytest
import yaml

from conftest import REPO
from planner import UPGRADE
from release_planner import restore_test
from test_lab_workflow import WORKFLOWS
from test_published_checks import real_graph

VM = os.path.join(REPO, "bootc", "tests", "vm")
CHECKS = os.path.join(VM, "restore-checks.py")
CONFIG = {"features": {"virt": {"enabled": False}, "argocd": {}},
          "nodes": {"kubelet": {"maxPods": 250}}, "networking": {"cni": {"type": "calico"}}}


def deployed(phase="Deployed", available="True", progressing="False"):
    """The resource KubeVirt or CDI. Its operator has not looked at it yet when ``phase`` is None."""
    return {"kind": "List", "items": [{"kind": "x", "metadata": {"namespace": "x", "name": "x"}, "status": phase and {
        "phase": phase, "conditions": [{"type": "Available", "status": available, "message": "m"},
                                       {"type": "Progressing", "status": progressing, "message": "m"}]}}]}


def workload(space, name, image, kind="Deployment"):
    return {"kind": kind, "metadata": {"namespace": space, "name": name},
            "spec": {"template": {"spec": {"containers": [{"image": image}]}}}}


def cluster(max_pods=250, virt=False, release="v2.8.5", operator="v0.8.4", kept=None):
    """What kubectl gives, by the first words of the command."""
    config = copy.deepcopy(CONFIG)
    config["features"]["virt"]["enabled"] = virt
    config["nodes"]["kubelet"]["maxPods"] = max_pods
    kubevirt = {"state": "Installed", "installedVersion": "v1.10.0"} if virt else {"state": "Skipped"}
    manifest = {"kind": "ReleaseManifest", "metadata": {"name": "k4all"}, "spec": {
        "osImage": {"imageTag": release}, "components": {
            "k4all-operator": {"version": operator}, "kubevirt": {"version": "v1.10.0"}}},
        "status": {"components": {"k4all-operator": {"state": "Installed", "installedVersion": operator},
                                  "kubevirt": kubevirt}}}
    workloads = [workload("k4all-operator-system", "k4all-operator", "operator:" + operator)] + (
        [workload("kubevirt", "virt-operator", "virt-operator:v1.10.0")] if virt else [])
    return {
        "get clusterconfigs": {"kind": "List", "items": [
            {"kind": "ClusterConfig", "metadata": {"name": "k4all-cluster-config"}, "spec": config}, manifest,
            {"kind": "Node", "metadata": {"name": "node"}, "status": {
                "capacity": {"pods": str(max_pods)}, "nodeInfo": {"kubeletVersion": "v1.36.8"}}}] + workloads},
        "get configmap": kept and {"kind": "ConfigMap", "data": {"written": "today"}, "metadata": {
            "namespace": "k4all-restore-test", "name": "kept", "uid": kept}},
        "get releasemanifest": manifest, "get pods": {"kind": "List", "items": []},
        "get deployments": {"kind": "List", "items": workloads},
        # kubectl fails on a kind that the cluster does not have
        **({"get kubevirts": deployed()} if virt else {})}


AS_INSTALLED, CHANGED = cluster(), cluster(211, True, kept="uid-1")
PATCHED = cluster(211, True, release="v2.8.999", kept="uid-1")


def checks(*args, given=""):
    return subprocess.run([sys.executable, CHECKS, *map(str, args)], input=given, capture_output=True,
                          text=True, check=False)


def facts(world, path):
    given = "\n".join(json.dumps(world[name]) for name in ("get clusterconfigs", "get configmap") if world[name])
    proc = checks("facts", given=given)
    assert proc.returncode == 0, proc.stderr
    path.write_text(proc.stdout)
    return path


# --- what it compares ------------------------------------------------------------------
def test_a_fact_has_a_name_that_a_person_understands(tmp_path):
    found = json.loads(facts(CHANGED, tmp_path / "x").read_text())
    assert found == {
        "setting features.virt.enabled": "true", "setting features.argocd": "{}",
        "setting nodes.kubelet.maxPods": "211", "setting networking.cni.type": "calico",
        "release osImage.imageTag": "v2.8.5", "release components.k4all-operator.version": "v0.8.4",
        "release components.kubevirt.version": "v1.10.0",
        "component k4all-operator": "Installed v0.8.4", "component kubevirt": "Installed v1.10.0",
        "node maxPods": "211", "node kubelet": "v1.36.8",
        "workload Deployment k4all-operator-system/k4all-operator": "operator:v0.8.4",
        "workload Deployment kubevirt/virt-operator": "virt-operator:v1.10.0",
        "object configmap k4all-restore-test/kept": '{"written": "today"}, uid uid-1'}


@pytest.mark.parametrize("after, code, said", [
    (CHANGED, 0, "✓ all 14 facts are as before the backup"),
    # k4all#562: the settings of the installation are back
    (cluster(250, True, kept="uid-1"), 1,
     "✗ setting nodes.kubelet.maxPods: 211 before the backup, 250 after the restore"),
    (cluster(211, False, kept="uid-1"), 1,
     "✗ component kubevirt: Installed v1.10.0 before the backup, Skipped after the restore"),
    # and the release of the image, after a cluster patch
    (cluster(211, True, release="v2.8.0", kept="uid-1"), 1,
     "✗ release osImage.imageTag: v2.8.5 before the backup, v2.8.0 after the restore"),
    # a new cluster is no restored one
    (cluster(211, True), 1, "object configmap k4all-restore-test/kept: "
                            '{"written": "today"}, uid uid-1 before the backup, not there after the restore'),
    (cluster(211, True, kept="uid-2"), 1, "uid uid-1 before the backup, "),
])
def test_what_differs_is_named_with_both_values(tmp_path, after, code, said):
    proc = checks("compare", facts(CHANGED, tmp_path / "before"), facts(after, tmp_path / "after"))
    assert (proc.returncode, proc.stderr) == (code, "") and said in proc.stdout


@pytest.mark.parametrize("name", ["component kubevirt", "workload Deployment kubevirt/virt-operator", "node maxPods"])
def test_what_the_operator_still_works_on_may_be_late(tmp_path, name):
    before, after = facts(CHANGED, tmp_path / "before"), tmp_path / "after"
    found = json.loads(before.read_text())
    del found[name]
    after.write_text(json.dumps(found))
    assert checks("compare", before, after).returncode == 3
    after.write_text(json.dumps(dict(found, **{"setting nodes.kubelet.maxPods": "250"})))
    assert checks("compare", before, after).returncode == 1


@pytest.mark.parametrize("given", ["", '{"kind": "List", "items": []}', "{", json.dumps(AS_INSTALLED["get releasemanifest"])])
def test_a_cluster_that_cannot_be_read_has_no_facts(given):
    proc = checks("facts", given=given)
    assert proc.returncode == 1 and proc.stdout == "" and "cannot read the cluster" in proc.stderr


def test_what_is_not_set_in_two_ways_is_one_line_at_the_end(tmp_path):
    # an installation writes `false` and "", and the cluster leaves them out
    before, after = facts(CHANGED, tmp_path / "before"), facts(cluster(250, False), tmp_path / "after")
    found = json.loads(after.read_text())
    del found["setting features.argocd"]
    after.write_text(json.dumps(dict(found, **{"setting features.argocd.enabled": "false", "setting proxy.httpProxy": ""})))
    lines = checks("compare", before, after).stdout.splitlines()
    assert lines[:2] == [
        "✗ setting features.virt.enabled: true before the backup, false after the restore",
        "✗ setting nodes.kubelet.maxPods: 211 before the backup, 250 after the restore"]
    assert lines[-1] == ("✗ not set, before and after, and written in another way: features.argocd, "
                         "features.argocd.enabled, proxy.httpProxy")
    # it counts: for some settings `false` and nothing are not the same
    found = dict(json.loads(before.read_text()), **{"setting features.virt.hangar.nodeAgent": "false"})
    after.write_text(json.dumps(found))
    assert checks("compare", before, after).returncode == 1


def test_a_test_that_changed_nothing_proves_nothing(tmp_path):
    old, new = facts(AS_INSTALLED, tmp_path / "old"), facts(CHANGED, tmp_path / "new")
    assert checks("changed", old, new).returncode == 0
    proc = checks("changed", old, facts(cluster(211, False, kept="x"), tmp_path / "half"))
    assert proc.returncode == 1
    assert "✗ not changed: component kubevirt: Skipped as installed, Skipped before the backup" in proc.stdout
    patched = facts(PATCHED, tmp_path / "patched")
    assert checks("changed", new, patched, "release osImage.imageTag").returncode == 0
    assert checks("changed", new, new, "release osImage.imageTag").returncode == 1


# --- its steps --------------------------------------------------------------------------
# The VM: WORLD/now.json has what kubectl gives, WORLD/changed.json what it is after
# the changes of a user, and WORLD/patched.json after the cluster patch.
SSH = r"""#!%s
import json, os, sys
world, command = os.environ["WORLD"], " ".join(sys.argv[1:])
path = lambda name: os.path.join(world, name)
with open(path("ssh.log"), "a") as fh:
    fh.write(command + "\n")
now = json.load(open(path("now.json")))
ARCHIVE = "/var/opt/k4all/backups/k4all-backup-n-1.tar.gz"
if "patch clusterconfig" in command:
    os.replace(path("changed.json"), path("now.json"))
elif "k4all-upgrade status --json" in command:
    print('{"version": "v2.8.5"}')
elif "cat /usr/local/share/k4all-release.yaml" in command:
    print("the manifest of the image")
elif "k4all-upgrade run --yes" in command:
    import urllib.request
    # the node reads what the host serves
    urllib.request.urlopen("http://127.0.0.1:%%s/upgrade-graph.json" %% os.environ["GRAPH_PORT"]).read()
    if os.environ.get("SYNC_FAILS"):
        sys.exit(int(os.environ["SYNC_FAILS"]))
    os.replace(path("patched.json"), path("now.json"))
elif "k4all-backup.sh" in command:
    open(path("backup"), "w").write("the archive")
elif "ls /var/opt" in command:
    print(ARCHIVE)
elif "sha256sum " + ARCHIVE in command:
    import hashlib
    print(hashlib.sha256(open(path("backup"), "rb").read()).hexdigest() + "  x")
elif "cat " + ARCHIVE in command:
    sys.stdout.write(open(path("backup")).read())
elif "test -e /opt/k4all/restore.done" in command:
    sys.exit(0 if os.path.exists(path("restored")) else 1)
elif "tee " in command:
    sys.stdin.read()
elif "journalctl" in command:
    print("x restore test: the backup is in /var/opt/k4all/restore")
elif "create namespace" not in command:
    for words, answer in now.items():
        if words in command:
            if answer:
                print(json.dumps(answer))
            break
    else:
        sys.exit("unknown: " + command)
    # after the changes of the user the cluster goes on with each look at its pods
    later = sorted(name for name in os.listdir(world) if name.startswith("later-"))
    if "get pods" in command and later and not os.path.exists(path("changed.json")):
        os.replace(path(later[0]), path("now.json"))
""" % sys.executable
INSTALL = r"""#!/bin/bash
# test-iso-install.sh: an installation is WORLD/now.json
set -eu
part="$(basename "$WORK_DIR")"
echo "$part $1 disk=${DATA_DISK:-} smbios=${BOOT_SMBIOS:-}" >> "$WORLD/install.log"
touch "$WORK_DIR/disk.qcow2" "$WORK_DIR/boot-serial.log"
[ "$(ls "$WORK_DIR"/../vm-*/disk.qcow2 | wc -l)" = 1 ] || { echo "two disks"; exit 9; }
if [ "$part" != vm-before ]; then
    cp "$WORLD/${part#vm-}-restored.json" "$WORLD/now.json"
    [ "${RESTORES:-yes}" = no ] || touch "$WORLD/restored"
fi
GUEST_HOST_IP=127.0.0.1 GUEST_HOST_BIND=127.0.0.1 INSTALL_RESULT="${INSTALL_FAILS:-0}" bash -c "$AFTER_INSTALL"
"""


NEXT_PATCH = r"""#!/usr/bin/env python3
import os, sys
assert sys.argv[1:4] == ["next-patch", os.environ["VM_GRAPH"], "v2.8.5"], sys.argv
out = sys.argv[-1]
os.makedirs(out)
for name in ("upgrade-graph.json", "k4all-release.yaml"):
    open(os.path.join(out, name), "w").write(open(sys.argv[4]).read())
print("v2.8.999")
"""


def free_port():
    with socket.socket() as one:
        one.bind(("127.0.0.1", 0))
        return one.getsockname()[1]


# Time for a machine with much to do. A test that waits for the end of it takes SHORT.
ENOUGH = {"SETTLE_TIMEOUT": "100", "CHANGE_TIMEOUT": "100"}
SHORT = {"SETTLE_TIMEOUT": "2", "CHANGE_TIMEOUT": "2"}


class Steps:
    def __init__(self, path, after=CHANGED, changed=CHANGED, patched=PATCHED, later=()):
        self.path, self.world, self.evidence = path, path / "world", path / "evidence"
        for name in ("vm", "bin", "world"):
            (path / name).mkdir()
        for name in ("restore-test.sh", "restore-checks.py", "restore-on-node.sh", "node-checks.py"):
            shutil.copy(os.path.join(VM, name), path / "vm" / name)
        for name, text in (("vm/vm-ssh.sh", SSH), ("vm/install", INSTALL), ("vm/vm-graph.py", NEXT_PATCH),
                           ("vm/collect.sh", '#!/bin/bash\nmkdir -p "$1"\n'),
                           # what is on the disk
                           ("bin/mke2fs", '#!/bin/bash\ncd "${@: -2:1}" && find . -type f | sort > "$WORLD/disk"\n'),
                           ("bin/qemu-img", '#!/bin/bash\ncp "$4" "$5"\n')):
            (path / name).write_text(text)
            (path / name).chmod(0o755)
        for name, objects in (("now", AS_INSTALLED), ("changed", changed), ("after-restored", after),
                              ("patched", PATCHED), ("patched-restored", patched),
                              *(("later-%d" % at, objects) for at, objects in enumerate(later))):
            (self.world / (name + ".json")).write_text(json.dumps(objects))

    def run(self, **env):
        proc = subprocess.run(
            ["bash", self.path / "vm" / "restore-test.sh", "x.iso"], capture_output=True, text=True, check=False,
            stdin=subprocess.DEVNULL, timeout=120, env=dict(
                os.environ, PATH="%s:%s" % (self.path / "bin", os.environ["PATH"]), WORLD=str(self.world),
                WORK_DIR=str(self.path / "work"), EVIDENCE_DIR=str(self.evidence), PAUSE="0", STILL_AFTER="0",
                STILL_AFTER_PATCH="0", VM_GRAPH="the graph of the release", GRAPH_PORT=str(free_port()),
                INSTALL=str(self.path / "vm" / "install"), **{**ENOUGH, **env}))
        self.said = proc.stdout + proc.stderr
        return proc.returncode

    def installs(self):
        return (self.world / "install.log").read_text().splitlines()


def test_a_cluster_that_comes_back_as_it_was_is_green(tmp_path):
    test = Steps(tmp_path)
    assert test.run() == 0, test.said
    assert "✓ the restored cluster is as it was before the backup, in both rounds" in test.said
    first, second, third = test.installs()
    assert third == second.replace("vm-after", "vm-patched")
    assert first == "vm-before x.iso disk= smbios="
    assert second.startswith("vm-after x.iso disk=%s smbios=type=11,value=" % (tmp_path / "work/backup.qcow2"))
    # the backup, and what puts it into its place
    assert (test.world / "disk").read_text().split() == ["./k4all-backup-n-1.tar.gz", "./restore-on-node.sh"]
    # two looks at each restored cluster, and nothing left of the keys of the cluster
    assert (test.evidence / "differences.txt").read_text().count("✓ all 14 facts") == 4
    assert "✓ changed: release osImage.imageTag: v2.8.5 as installed, v2.8.999 before the backup" in test.said
    # no timer of the restored node asks for a graph that nobody serves any more
    config = [line for line in (test.world / "ssh.log").read_text().splitlines() if "k4all-upgrade.yaml" in line]
    assert len(config) == 3
    assert not list(tmp_path.glob("work/**/*backup*"))
    assert not [name for name in test.evidence.rglob("*") if "tar" in name.name]


def test_the_node_gets_a_unit_that_runs_before_its_restore(tmp_path):
    test = Steps(tmp_path)
    test.run()
    credentials = dict(part.partition("=")[2].removeprefix("io.systemd.credential.binary:").split("=", 1)
                       for part in test.installs()[1].partition("smbios=")[2].split(",")[1:])
    units = {name: base64.b64decode(text).decode() for name, text in credentials.items()}
    assert set(units) == {"systemd.extra-unit.restore-test-backup.service",
                          "systemd.unit-dropin.fck8s-restore.service"}
    assert "Requires=restore-test-backup.service" in units["systemd.unit-dropin.fck8s-restore.service"]
    unit = units["systemd.extra-unit.restore-test-backup.service"]
    assert re.search(r"^Before=fck8s-restore.service ", unit, re.M)
    assert "ExecStart=/bin/bash /run/restore-disk/restore-on-node.sh\n" in unit


@pytest.mark.parametrize("after, said", [
    (AS_INSTALLED, "✗ setting nodes.kubelet.maxPods: 211 before the backup, 250 after the restore"),
    (cluster(211, True, release="v2.8.4", kept="uid-1"),
     "✗ release osImage.imageTag: v2.8.5 before the backup, v2.8.4 after the restore"),
    # a component that never comes
    (cluster(211, True, operator="v0.8.5", kept="uid-1"), "✗ component k4all-operator: Installed v0.8.4 before")])
def test_a_cluster_that_differs_is_red_and_says_what(tmp_path, after, said):
    test = Steps(tmp_path, after=after)
    assert test.run() == 1
    end = test.said.partition("✗ the restored cluster is not as it was before the backup:")[2]
    assert said in end, test.said


def test_the_release_of_the_image_over_a_newer_cluster_patch_is_red(tmp_path):
    # k4all#562, and the first round does not see it
    test = Steps(tmp_path, patched=CHANGED)
    assert test.run() == 1 and len(test.installs()) == 3, test.said
    assert "✓ the first round: a cluster on the release of the ISO" in test.said
    assert test.said.rstrip().endswith(
        "✗ release osImage.imageTag: v2.8.999 before the backup, v2.8.5 after the restore")


def test_a_component_that_never_comes_back_is_red(tmp_path):
    after = copy.deepcopy(CHANGED)
    after["get clusterconfigs"]["items"].pop()
    test = Steps(tmp_path, after=after)
    assert test.run(SETTLE_TIMEOUT="8") == 1
    assert "✗ workload Deployment kubevirt/virt-operator: virt-operator:v1.10.0 before the backup, not there" in test.said


# A node after Virtualization was turned on (run 52666811728): kubevirt and cdi are Installed, and
# every pod that is there is ready. virt-operator makes its workloads up to a minute later.
CDI = [("Deployment", name) for name in ("cdi-operator", "cdi-apiserver", "cdi-deployment", "cdi-uploadproxy")]
VIRT = [("Deployment", "virt-api"), ("Deployment", "virt-controller"), ("DaemonSet", "virt-handler"),
        ("Deployment", "virt-exportproxy")]
TEMPLATE = [("Deployment", "virt-template-apiserver"), ("Deployment", "virt-template-controller")]


def moment(made, kubevirt, starting=()):
    """The cluster when virt-operator has ``made`` these, of which ``starting`` are not ready."""
    world = copy.deepcopy(CHANGED)
    virt = [("Deployment", "virt-operator")] + made
    more = [workload("cdi", name, name + ":v1.67.0", kind) for kind, name in CDI] + [
        workload("kubevirt", name, name + ":v1.10.0", kind) for kind, name in made]
    for words in ("get clusterconfigs", "get deployments"):
        world[words]["items"] += more
    world["get releasemanifest"]["status"]["components"]["cdi"] = {"state": "Installed"}
    world["get pods"]["items"] = [
        {"metadata": {"namespace": space, "name": name + "-x"}, "status": {
            "phase": "Running", "containerStatuses": [{"ready": name not in starting}]}}
        for space, names in (("cdi", CDI), ("kubevirt", virt)) for _, name in names]
    return dict(world, **{"get kubevirts": kubevirt, "get cdis": deployed()})


DONE = moment(VIRT + TEMPLATE, deployed())


@pytest.mark.parametrize("moments, waited_for", [
    ([moment([], deployed(None)), moment([], deployed("Deploying", "False", "True")),
      moment(VIRT[:1], deployed("Deploying", "False", "True"), starting=["virt-api"])],
     ["waiting for: KubeVirt is not begun, KubeVirt Available is not known (no reason given), ",
      "waiting for: KubeVirt is Deploying, KubeVirt Available is False (m), KubeVirt Progressing is True (m)",
      "waiting for: kubevirt/virt-api-x Running 0/1"]),
    # and one that comes when KubeVirt says that it is done
    ([moment(VIRT, deployed())], ["waiting for: the same workloads in two looks"])])
def test_the_backup_waits_for_what_virt_operator_still_has_to_make(tmp_path, moments, waited_for):
    test = Steps(tmp_path, after=DONE, changed=moments[0], later=moments[1:] + [DONE])
    code = test.run()
    before = json.loads((test.evidence / "before.json").read_text())
    assert [name for kind, name in VIRT + TEMPLATE if "workload %s kubevirt/%s" % (kind, name) not in before] == []
    assert code == 0, test.said
    assert [text for text in waited_for if text not in test.said] == [], test.said
    assert "at rest: every component final, every pod ready, the same 12 workloads in two looks" in test.said


@pytest.mark.parametrize("words, answer, said", [
    ("get kubevirts", deployed(None), "KubeVirt is not begun, "), ("get cdis", deployed("Deploying"), "CDI is Deploying"),
    ("get kubevirts", deployed(available="False"), "KubeVirt Available is False (m)"),
    ("get kubevirts", deployed(progressing="True"), "KubeVirt Progressing is True (m)"),
    ("get cdis", {"kind": "List", "items": []}, "CDI is not there"), ("get cdis", None, "CDI cannot be read"),
    ("get deployments", None, "the workloads cannot be read"),
    ("get deployments", {"kind": "List", "items": []}, "the workloads cannot be read"),
    ("get releasemanifest", None, "the workloads cannot be read"), ("get nothing", None, "")])
def test_a_component_with_an_operator_of_its_own_is_there_when_that_one_says_so(tmp_path, words, answer, said):
    world = dict(DONE, **{words: answer})
    for name, asked in (("releasemanifest", "get releasemanifest"), ("kubevirts.kubevirt.io", "get kubevirts"),
                        ("cdis.cdi.kubevirt.io", "get cdis"), ("deployments,daemonsets,statefulsets", "get deployments")):
        (tmp_path / (name + ".json")).write_text(json.dumps(world[asked]) if world[asked] else "")
    proc = checks("made", tmp_path)
    assert (proc.returncode, proc.stderr) == (1 if said else 0, "") and said in proc.stdout
    if not said:
        assert "DaemonSet kubevirt/virt-handler: virt-handler:v1.10.0\n" in proc.stdout


def test_nobody_asks_for_kubevirt_where_it_is_not_installed(tmp_path):
    for name, asked in (("releasemanifest", "get releasemanifest"), ("deployments,daemonsets,statefulsets", "get deployments")):
        (tmp_path / (name + ".json")).write_text(json.dumps(AS_INSTALLED[asked]))
    assert checks("made", tmp_path).returncode == 0


@pytest.mark.parametrize("changed, env, said, installed", [
    (AS_INSTALLED, SHORT, "✗ the changes are not done after 2 s: this says nothing about a restore", 1),
    (CHANGED, {"INSTALL_FAILS": "1"}, "✗ the first installation failed: this says nothing about a restore", 1),
    (CHANGED, {"SYNC_FAILS": "1"}, "✗ the cluster did not get v2.8.999 (exit 1): this says nothing about a restore", 2),
    (CHANGED, {"SYNC_FAILS": "3", "SETTLE_TIMEOUT": "8"}, "✗ the cluster did not get v2.8.999 (exit 3): this says nothing about a restore", 2),
    (CHANGED, {"RESTORES": "no"}, "✗ the node did not restore the backup", 2)])
def test_a_test_that_did_not_get_so_far_is_red_and_says_so(tmp_path, changed, env, said, installed):
    test = Steps(tmp_path, changed=changed)
    assert test.run(**env) == 1
    assert said in test.said and len(test.installs()) == installed, test.said
    assert "✗ the restore test failed: the reason is above" in test.said


def test_other_scripts_are_on_the_disk_only_when_asked_for_and_the_run_says_so(tmp_path):
    test, scripts = Steps(tmp_path), tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "deploy-operator.sh").write_text("x")
    assert test.run(RESTORE_SCRIPTS=str(scripts)) == 0
    assert "./scripts/deploy-operator.sh" in (test.world / "disk").read_text()
    assert "✗✗ NOT the scripts of the image: this run says nothing about x.iso" in test.said


# --- on the node ------------------------------------------------------------------------
def test_the_node_gets_the_backup_once_and_the_scripts_at_every_boot(tmp_path):
    with open(os.path.join(VM, "restore-on-node.sh"), encoding="utf-8") as fh:
        text = fh.read()
    # one pass: a path that has the folder of the test already stays as it is
    text, found = re.subn(r"(?<![\w/])/(?:var/opt/k4all|opt/k4all|run/restore-test)\b",
                          lambda match: str(tmp_path) + match.group(), text)
    assert 0 < found == text.count(str(tmp_path))
    disk = tmp_path / "disk"
    (disk / "scripts").mkdir(parents=True)
    (disk / "restore-on-node.sh").write_text(text)
    (disk / "k4all-backup-n-1.tar.gz").write_text("x")
    (disk / "scripts" / "deploy-operator.sh").write_text("y")
    (tmp_path / "opt/k4all").mkdir(parents=True)
    (tmp_path / "bin").mkdir()
    for name in ("restorecon", "chcon", "mount"):
        (tmp_path / "bin" / name).write_text('#!/bin/bash\necho "%s $*" >> "%s/log"\n' % (name, tmp_path))
        (tmp_path / "bin" / name).chmod(0o755)

    def boot():
        (tmp_path / "log").write_text("")
        subprocess.run(["bash", disk / "restore-on-node.sh"], check=True, capture_output=True, env=dict(
            os.environ, PATH="%s:%s" % (tmp_path / "bin", os.environ["PATH"])))
        return (tmp_path / "log").read_text()
    archive = tmp_path / "var/opt/k4all/restore/k4all-backup-n-1.tar.gz"
    assert "mount --bind %s/run/restore-test/deploy-operator.sh /usr/local/bin/deploy-operator.sh" % tmp_path in boot()
    assert archive.read_text() == "x"
    archive.unlink()
    (tmp_path / "opt/k4all/restore.done").write_text("")
    assert "mount --bind" in boot() and not archive.exists()


# --- the workflows ----------------------------------------------------------------------
TEST, VM_TEST = (yaml.safe_load(WORKFLOWS[name]) for name in (restore_test.WORKFLOW, "vm-test.yaml"))
JOBS = TEST["jobs"]


def triggers(workflow):
    return workflow.get("on", workflow.get(True))       # YAML 1.1 reads "on" as true


def step(job, name):
    (found,) = [each for each in job["steps"] if each.get("name") == name]
    return found


def test_the_restore_test_follows_the_build_of_a_tag_and_is_no_part_of_it():
    assert triggers(TEST)["workflow_run"] == {"workflows": ["Build K4All"], "types": ["completed"]}
    assert set(triggers(TEST)) == {"workflow_run", "workflow_dispatch"}
    # as the lab test of the candidate, so both begin at the same time
    assert JOBS["look"]["if"] == yaml.safe_load(WORKFLOWS["lab-candidate.yaml"])["jobs"]["start"]["if"]
    assert "restore" not in yaml.safe_load(WORKFLOWS["build.yaml"])["jobs"]
    for name, text in WORKFLOWS.items():
        assert name == restore_test.WORKFLOW or restore_test.WORKFLOW not in text or name == "vm-test.yaml"


def test_the_promotion_finds_the_run_by_its_title():
    with open(os.path.join(UPGRADE, "promote-facts.sh"), encoding="utf-8") as fh:
        facts = fh.read()
    title = TEST["run-name"].partition(" ${{")[0]
    assert '--arg title "%s $1"' % title in facts and "workflows/%s/runs" % restore_test.WORKFLOW in facts
    keep = step(JOBS["result"], "Keep the result")["with"]
    assert (keep["name"], keep["path"]) == ("check-result-restore", "results/restore.json")


def test_only_a_release_that_needs_the_test_gets_one():
    look = JOBS["look"]
    assert look["outputs"]["assets"] == "${{ steps.look.outputs.assets }}"
    assert JOBS["restore"]["if"] == "${{ needs.look.outputs.assets }}"
    assert JOBS["result"]["if"] == "${{ always() && needs.look.outputs.assets }}"
    text = WORKFLOWS[restore_test.WORKFLOW]
    # the first release is written in one place
    assert "restore-due" in step(look, "Does the release need the test?")["run"]
    assert text.count(restore_test.SINCE) == 1      # the comment at the top


LOOK = """#!/bin/bash
[ "$1 $2" = "api repos/gpillon/k4all/releases/tags/v2.8.5" ] || exit 9
case "$ANSWER" in
    release) echo '{"tag_name": "v2.8.5", "draft": false, "assets": [
        {"name": "x", "state": "uploaded", "created_at": "2026-12-25T17:20:49Z", "digest": "sha256:%064d"}]}' ;;
    *) echo "gh: $ANSWER" >&2; exit 1 ;;
esac
""" % 0


@pytest.mark.parametrize("version, answer, code, output", [
    ("v2.8.5", "release", 0, 'version=v2.8.5\nassets={"x": "sha256:%064d"}\n' % 0),
    ("v2.8.5", "Not Found (HTTP 404)", 0, ""), ("v2.8.5", "Bad gateway (HTTP 502)", 1, ""),
    ("v2.8.4", "it is not asked", 0, ""), ("main", "it is not asked", 0, "")])
def test_the_look_at_a_release(tmp_path, version, answer, code, output):
    entry = {"kind": "patch", "minFrom": "v2.7.0", "kubernetes": "1.36.8", "crio": "1.36", "fedora": 45,
             "notes": "x", "syncManifest": True}
    shutil.copytree(UPGRADE, tmp_path / "bootc" / "upgrade")
    os.symlink(os.path.join(REPO, "bootc", "overlay"), tmp_path / "bootc" / "overlay")
    (tmp_path / "bootc/upgrade/releases.yaml").write_text(json.dumps({"releases": [
        dict(entry, version=tag) for tag in ("v2.8.4", "v2.8.5")]}))
    (tmp_path / "bin").mkdir()
    for name, text in (("gh", LOOK), ("sleep", "#!/bin/bash\n")):
        (tmp_path / "bin" / name).write_text(text)
        (tmp_path / "bin" / name).chmod(0o755)
    (tmp_path / "output").write_text("")
    proc = subprocess.run(
        ["bash", "-c", step(JOBS["look"], "Does the release need the test?")["run"]], cwd=tmp_path, check=False,
        capture_output=True, text=True, env=dict(
            os.environ, PATH="%s:%s" % (tmp_path / "bin", os.environ["PATH"]), VERSION=version, ANSWER=answer,
            RUNNER_TEMP=str(tmp_path), GITHUB_REPOSITORY="gpillon/k4all", GITHUB_OUTPUT=str(tmp_path / "output"),
            GITHUB_STEP_SUMMARY=str(tmp_path / "summary")))
    assert proc.returncode == code, proc.stdout + proc.stderr
    assert (tmp_path / "output").read_text() == output


def test_a_run_with_other_scripts_can_never_leave_a_result():
    # they are an input of a dispatch of vm-test.yaml, which writes no result, and of no call
    assert "restore_scripts" in triggers(VM_TEST)["workflow_dispatch"]["inputs"]
    assert "restore_scripts" not in triggers(VM_TEST)["workflow_call"]["inputs"]
    assert "restore_scripts" not in WORKFLOWS[restore_test.WORKFLOW]
    assert "check-result" not in WORKFLOWS["vm-test.yaml"]
    # and no other workflow leaves one with this name
    assert [name for name, text in WORKFLOWS.items() if "check-result-restore" in text] == [restore_test.WORKFLOW]
    for name, value in VM_TEST["jobs"]["vm"]["steps"][-1]["with"].items():
        assert "RESTORE_SCRIPTS" not in str(value), name


def test_the_test_takes_the_published_files_and_compares_them():
    given = JOBS["restore"]["with"]
    assert given == {"candidate_version": "${{ needs.look.outputs.version }}", "restore": True, "iso_source": "release",
                     "graph_artifact": "restore-test-graph", "assets": "${{ needs.look.outputs.assets }}", "evidence_name": "restore-test"}
    vm = VM_TEST["jobs"]["vm"]
    assert step(vm, "The ISO to install")["env"]["ISO_ASSETS"] == \
        "${{ (matrix.job == 'fresh' || matrix.job == 'restore') && inputs.assets || '' }}"
    run = step(vm, "Install, back up, install again, restore, compare")
    assert run["if"] == "matrix.job == 'restore'" and "restore-test.sh" in run["run"]
    # the other jobs are the ones that they were
    assert step(vm, "Install, ${{ matrix.job }}, check")["if"] == "matrix.job != 'restore'"


@pytest.mark.parametrize("env, matrix", [
    ({}, True), ({"SCRIPTS": "a" * 40}, True), ({"CANDIDATE": "v2.8.5-rc.1"}, True),
    ({"ISO_SOURCE": "artifact"}, False), ({"ASSETS": '{"upgrade-graph.json": "sha256:%064d"}' % 0}, False),
    ({"CANDIDATE": "main"}, False), ({"SYNC_FROM": "v2.8.0"}, False), ({"SCRIPTS": "main; id"}, False)])
def test_a_restore_test_is_the_only_job_of_its_run(tmp_path, env, matrix):
    (tmp_path / "output").write_text("")
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "curl").write_text('#!/bin/bash\necho "${@: -1}" > "$3"\n')
    (tmp_path / "bin" / "curl").chmod(0o755)
    os.symlink(os.path.join(REPO, "bootc"), tmp_path / "bootc")
    proc = subprocess.run(
        ["bash", "-c", step(VM_TEST["jobs"]["plan"], "The graph and the job of the restore test")["run"]], check=False,
        cwd=tmp_path, capture_output=True, text=True, env=dict(os.environ, **dict(
            dict(CANDIDATE="v2.8.5", SYNC_FROM="", SCRIPTS="", ISO_SOURCE="release", ASSETS="",
                 PATH="%s:%s" % (tmp_path / "bin", os.environ["PATH"]), RUNNER_TEMP=str(tmp_path),
                 GITHUB_REPOSITORY="gpillon/k4all", GITHUB_OUTPUT=str(tmp_path / "output")), **env)))
    assert (proc.returncode == 0) is matrix, proc.stdout
    found = (tmp_path / "output").read_text()
    assert [job["job"] for job in json.loads(found.partition("=")[2] or "[]")] == (["restore"] if matrix else [])
    if matrix:
        assert (tmp_path / "vm-test/upgrade-graph.json").read_text() == (
            "https://github.com/gpillon/k4all/releases/download/%s/upgrade-graph.json\n" % env.get("CANDIDATE", "v2.8.5"))


# --- the cluster patch that no release has -----------------------------------------------
def test_the_made_up_cluster_patch_is_one_that_the_cluster_takes(tmp_path):
    newest = "v2.8.998"     # newer than each release of releases.yaml, also a later one
    (tmp_path / "graph.json").write_text(json.dumps(real_graph(newest)))
    with open(os.path.join(REPO, "bootc/overlay/usr/local/share/k4all-release.yaml"), encoding="utf-8") as fh:
        image = fh.read()
    (tmp_path / "image.yaml").write_text(image)
    url, out = "http://10.0.2.2:8099/k4all-release.yaml", tmp_path / "www"

    def next_patch(release):
        return subprocess.run(
            [sys.executable, os.path.join(VM, "vm-graph.py"), "next-patch", tmp_path / "graph.json", release,
             tmp_path / "image.yaml", "--manifest-url", url, "--output-dir", out],
            capture_output=True, text=True, check=False)
    proc = next_patch(newest)
    assert (proc.returncode, proc.stdout) == (0, "v2.8.999\n"), proc.stderr
    data = (out / "k4all-release.yaml").read_bytes()
    entry = json.loads((out / "upgrade-graph.json").read_text())["clusterPatches"][-1]
    assert (entry["version"], entry["imageRelease"], entry["manifest"], entry["manifestSha256"]) == (
        "v2.8.999", newest, url, hashlib.sha256(data).hexdigest())
    # nothing but the release is another one
    made, old = yaml.safe_load(data), yaml.safe_load(image)
    assert made["spec"]["osImage"].pop("imageTag") == "v2.8.999"
    del old["spec"]["osImage"]["imageTag"]
    assert made == old
    # of a release that is not the end of the graph the node would take a hop first
    assert next_patch("v2.7.8").returncode == 1
