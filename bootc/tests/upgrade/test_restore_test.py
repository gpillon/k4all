"""The restore test (k4all#572), offline: what it compares (bootc/tests/vm/
restore-checks.py), its steps (restore-test.sh) with stand-ins for the VM and for the
installation, and what restore-on-node.sh does on the node."""

import base64
import copy
import json
import os
import re
import shutil
import subprocess
import sys

import pytest
import yaml

from conftest import REPO
from planner import UPGRADE
from release_planner import restore_test
from test_lab_workflow import WORKFLOWS

VM = os.path.join(REPO, "bootc", "tests", "vm")
CHECKS = os.path.join(VM, "restore-checks.py")
CONFIG = {"features": {"virt": {"enabled": False}, "argocd": {}},
          "nodes": {"kubelet": {"maxPods": 250}}, "networking": {"cni": {"type": "calico"}}}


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
    workloads = [("k4all-operator-system", "k4all-operator", "operator:" + operator)] + (
        [("kubevirt", "virt-operator", "virt-operator:v1.10.0")] if virt else [])
    return {
        "get clusterconfigs": {"kind": "List", "items": [
            {"kind": "ClusterConfig", "metadata": {"name": "k4all-cluster-config"}, "spec": config}, manifest,
            {"kind": "Node", "metadata": {"name": "node"}, "status": {
                "capacity": {"pods": str(max_pods)}, "nodeInfo": {"kubeletVersion": "v1.36.8"}}}] + [
            {"kind": "Deployment", "metadata": {"namespace": space, "name": name}, "spec": {"template": {
                "spec": {"containers": [{"image": image}]}}}} for space, name, image in workloads]},
        "get configmap": kept and {"kind": "ConfigMap", "data": {"written": "today"}, "metadata": {
            "namespace": "k4all-restore-test", "name": "kept", "uid": kept}},
        "get releasemanifest": manifest, "get pods": {"kind": "List", "items": []}}


AS_INSTALLED, CHANGED = cluster(), cluster(211, True, kept="uid-1")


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


def test_a_test_that_changed_nothing_proves_nothing(tmp_path):
    old, new = facts(AS_INSTALLED, tmp_path / "old"), facts(CHANGED, tmp_path / "new")
    assert checks("changed", old, new).returncode == 0
    proc = checks("changed", old, facts(cluster(211, False, kept="x"), tmp_path / "half"))
    assert proc.returncode == 1
    assert "✗ not changed: component kubevirt: Skipped as installed, Skipped before the backup" in proc.stdout


# --- its steps --------------------------------------------------------------------------
# The VM: WORLD/now.json has what kubectl gives, and WORLD/changed.json what it is after
# the changes of a user.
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
""" % sys.executable
INSTALL = r"""#!/bin/bash
# test-iso-install.sh: an installation is WORLD/now.json
set -eu
part="$(basename "$WORK_DIR")"
echo "$part $1 disk=${DATA_DISK:-} smbios=${BOOT_SMBIOS:-}" >> "$WORLD/install.log"
touch "$WORK_DIR/disk.qcow2" "$WORK_DIR/boot-serial.log"
[ -e "$WORK_DIR/../vm-before/disk.qcow2" ] && [ "$part" = vm-after ] && { echo "two disks"; exit 9; }
if [ "$part" = vm-after ]; then
    cp "$WORLD/after.json" "$WORLD/now.json"
    [ "${RESTORES:-yes}" = no ] || touch "$WORLD/restored"
fi
INSTALL_RESULT="${INSTALL_FAILS:-0}" bash -c "$AFTER_INSTALL"
"""


class Steps:
    def __init__(self, path, after=CHANGED, changed=CHANGED):
        self.path, self.world, self.evidence = path, path / "world", path / "evidence"
        for name in ("vm", "bin", "world"):
            (path / name).mkdir()
        for name in ("restore-test.sh", "restore-checks.py", "restore-on-node.sh", "node-checks.py"):
            shutil.copy(os.path.join(VM, name), path / "vm" / name)
        for name, text in (("vm/vm-ssh.sh", SSH), ("vm/install", INSTALL),
                           ("vm/collect.sh", '#!/bin/bash\nmkdir -p "$1"\n'),
                           # what is on the disk
                           ("bin/mke2fs", '#!/bin/bash\ncd "${@: -2:1}" && find . -type f | sort > "$WORLD/disk"\n'),
                           ("bin/qemu-img", '#!/bin/bash\ncp "$4" "$5"\n')):
            (path / name).write_text(text)
            (path / name).chmod(0o755)
        for name, objects in (("now", AS_INSTALLED), ("changed", changed), ("after", after)):
            (self.world / (name + ".json")).write_text(json.dumps(objects))

    def run(self, **env):
        proc = subprocess.run(
            ["bash", self.path / "vm" / "restore-test.sh", "x.iso"], capture_output=True, text=True, check=False,
            stdin=subprocess.DEVNULL, timeout=120, env=dict(
                os.environ, PATH="%s:%s" % (self.path / "bin", os.environ["PATH"]), WORLD=str(self.world),
                WORK_DIR=str(self.path / "work"), EVIDENCE_DIR=str(self.evidence), PAUSE="0", STILL_AFTER="0",
                SETTLE_TIMEOUT="2", CHANGE_TIMEOUT="2", INSTALL=str(self.path / "vm" / "install"), **env))
        self.said = proc.stdout + proc.stderr
        return proc.returncode

    def installs(self):
        return (self.world / "install.log").read_text().splitlines()


def test_a_cluster_that_comes_back_as_it_was_is_green(tmp_path):
    test = Steps(tmp_path)
    assert test.run() == 0, test.said
    assert "✓ the restored cluster is as it was before the backup" in test.said
    first, second = test.installs()
    assert first == "vm-before x.iso disk= smbios="
    assert second.startswith("vm-after x.iso disk=%s smbios=type=11,value=" % (tmp_path / "work/backup.qcow2"))
    # the backup, and what puts it into its place
    assert (test.world / "disk").read_text().split() == ["./k4all-backup-n-1.tar.gz", "./restore-on-node.sh"]
    # two looks at the restored cluster, and nothing left of the keys of the cluster
    assert (test.evidence / "differences.txt").read_text().count("✓ all 14 facts") == 2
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


def test_a_component_that_never_comes_back_is_red(tmp_path):
    after = copy.deepcopy(CHANGED)
    after["get clusterconfigs"]["items"].pop()
    test = Steps(tmp_path, after=after)
    assert test.run() == 1
    assert "✗ workload Deployment kubevirt/virt-operator: virt-operator:v1.10.0 before the backup, not there" in test.said


@pytest.mark.parametrize("changed, env, said, installed", [
    (AS_INSTALLED, {}, "✗ the changes are not done after 2 s: this says nothing about a restore", 1),
    (CHANGED, {"INSTALL_FAILS": "1"}, "✗ the first installation failed: this says nothing about a restore", 1),
    (CHANGED, {"RESTORES": "no"}, "✗ the node did not restore the backup", 2)])
def test_a_test_that_did_not_get_so_far_is_red_and_says_so(tmp_path, changed, env, said, installed):
    test = Steps(tmp_path, changed=changed)
    assert test.run(**env) == 1
    assert said in test.said and len(test.installs()) == installed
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
                     "assets": "${{ needs.look.outputs.assets }}", "evidence_name": "restore-test"}
    vm = VM_TEST["jobs"]["vm"]
    assert step(vm, "The ISO to install")["env"]["ISO_ASSETS"] == \
        "${{ (matrix.job == 'fresh' || matrix.job == 'restore') && inputs.assets || '' }}"
    run = step(vm, "Install, back up, install again, restore, compare")
    assert run["if"] == "matrix.job == 'restore'" and "restore-test.sh" in run["run"]
    # the other jobs are the ones that they were
    assert step(vm, "Install, ${{ matrix.job }}, check")["if"] == "matrix.job != 'restore'"


@pytest.mark.parametrize("env, matrix", [
    ({}, True), ({"SCRIPTS": "a" * 40}, True), ({"CANDIDATE": "v2.8.5-rc.1"}, True),
    ({"CANDIDATE": "main"}, False), ({"SYNC_FROM": "v2.8.0"}, False), ({"SCRIPTS": "main; id"}, False)])
def test_a_restore_test_is_the_only_job_of_its_run(tmp_path, env, matrix):
    (tmp_path / "output").write_text("")
    proc = subprocess.run(
        ["bash", "-c", step(VM_TEST["jobs"]["plan"], "The job of the restore test")["run"]], check=False,
        capture_output=True, text=True, env=dict(os.environ, **dict(
            dict(CANDIDATE="v2.8.5", SYNC_FROM="", SCRIPTS="", GITHUB_OUTPUT=str(tmp_path / "output")), **env)))
    assert (proc.returncode == 0) is matrix, proc.stdout
    found = (tmp_path / "output").read_text()
    assert [job["job"] for job in json.loads(found.partition("=")[2] or "[]")] == (["restore"] if matrix else [])
