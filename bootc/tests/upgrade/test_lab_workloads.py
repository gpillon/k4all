"""Ceph, the guest and the golden disks of the lab's hop scenario
(bootc/tests/lab/lab-workloads.sh, lab-workload-checks.py, lab-golden.sh,
lab-golden.py), offline: the verdicts on facts as kubectl gives them, and the
real scripts on the stand-ins of test_lab_cluster.py."""

import importlib.util
import json
import os
import subprocess
import time

import pytest
import yaml

from conftest import HANG, REPO
from test_lab_cluster import (CONTROL, WORKER1, WORKER2, alive, calls, free_port, hop,  # noqa: F401
                              install, lab, result)

LAB = os.path.join(REPO, "bootc", "tests", "lab")
SINCE = "2026-12-24T01:00:00Z"
BOOT, OTHER_BOOT = "0a" * 4 + "-0000-4000-8000-" + "0" * 12, "0b" * 4 + "-0000-4000-8000-" + "0" * 12


def module(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"),
                                                  os.path.join(LAB, name + ".py"))
    found = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(found)
    return found


GOLDEN, WORKLOADS = module("lab-golden"), module("lab-workload-checks")


# ---------------------------------------------------------------------------
# Ceph
# ---------------------------------------------------------------------------
def ceph(health="HEALTH_OK", details=(), phase="Ready", checked="2026-12-24T01:00:30Z"):
    return {"status": {"phase": phase, "message": "m", "ceph": {
        "health": health, "lastChecked": checked,
        "details": {name: {"severity": "HEALTH_WARN", "message": "why"} for name in details}}}}


def osds(up=3, down=0):
    return {"items": [{"status": {"availableReplicas": 1}}] * up + [{"status": {}}] * down}


@pytest.mark.parametrize("cluster,disks,want", [
    (ceph(), osds(), ""),
    (ceph("HEALTH_WARN", ["RECENT_CRASH"]), osds(), ""),
    # on slow disks, for a day after: the operator lets a drain go
    (ceph("HEALTH_WARN", ["BLUESTORE_SLOW_OP_ALERT"]), osds(), ""),
    (ceph("HEALTH_WARN", ["SLOW_OPS"]), osds(), "HEALTH_WARN: SLOW_OPS (why)"),
    (ceph("HEALTH_WARN", ["OSD_DOWN", "RECENT_CRASH"]), osds(), "HEALTH_WARN: OSD_DOWN (why)"),
    # k4all's gate accepts it on a small cluster only
    (ceph("HEALTH_WARN", ["POOL_NO_REDUNDANCY"]), osds(), "POOL_NO_REDUNDANCY"),
    (ceph("HEALTH_WARN"), osds(), "no reason given"),
    (ceph("HEALTH_ERR", ["PG_DAMAGED"]), osds(), "HEALTH_ERR: PG_DAMAGED"),
    (ceph(phase="Progressing"), osds(), "is Progressing"),
    (ceph(), osds(2, 1), "2 OSDs run, not 3"),
    # what Rook saw before the last node came back says nothing
    (ceph(checked="2026-12-24T00:59:59Z"), osds(), "has not looked at Ceph since"),
    (ceph(checked=None), osds(), "has not looked at Ceph since"),
    ({}, {}, "no CephCluster"),
])
def test_ceph_is_healthy_as_the_operator_would_say(cluster, disks, want):
    problems, _ = WORKLOADS.ceph_problems(cluster, disks, 3, SINCE)
    assert (want in "; ".join(problems)) if want else problems == []


# ---------------------------------------------------------------------------
# The guest
# ---------------------------------------------------------------------------
def vmi(uid="u1", phase="Running"):
    return {"metadata": {"name": "guest", "uid": uid},
            "status": {"phase": phase, "nodeName": "w",
                       "conditions": [{"type": "LiveMigratable", "status": "True"}]}}


def vmim(drained="b", phase="Succeeded", name="guest", target="w"):
    marks = {"kubevirt.io/evacuationMigration": drained} if drained else {
        "kubevirt.io/workloadUpdateMigration": ""}
    return {"metadata": {"annotations": marks, "creationTimestamp": SINCE}, "spec": {"vmiName": name},
            "status": {"phase": phase, "migrationState": {
                "sourceNode": "b", "targetNode": target, "startTimestamp": SINCE,
                "endTimestamp": "2026-12-24T01:00:42Z"}}}


def console(boot=BOOT, disk="ok"):
    return "login:\nk4all-lab-guest boot=%s up=100 disk=%s\n" % (boot, disk)


LATER, NEVER = WORKLOADS.LATER, WORKLOADS.NEVER


@pytest.mark.parametrize("now,moved,said,code,want", [
    ([vmi()], [vmim()], console(), 0, "migrated live and never stopped: b -> w; up for 100 s"),
    # after a hop that also updated KubeVirt
    ([vmi()], [vmim(), vmim(None, target="x")], console(), 0, "b -> w, b -> x (not by a drain)"),
    ([], [vmim()], "", NEVER, "lost: it has no VirtualMachineInstance"),
    ([vmi(phase="Succeeded")], [], "", NEVER, "lost: it was shut down"),
    # its VirtualMachine started it again on another node: it runs, and was not migrated
    ([vmi(uid="u2")], [], console(OTHER_BOOT), NEVER, "started again and not migrated"),
    ([vmi()], [vmim()], console(OTHER_BOOT), NEVER, "has booted again"),
    ([vmi()], [], console(), LATER, "no drain has migrated the guest"),
    ([vmi()], [vmim(None)], console(), LATER, "no drain has migrated the guest (1 other"),
    ([vmi()], [vmim(phase="Failed")], console(), LATER, "no drain has migrated the guest"),
    ([vmi()], [vmim(name="another")], console(), LATER, "no drain has migrated the guest"),
    ([vmi()], [vmim(), vmim(phase="Running")], console(), LATER, "has not ended"),
    # KubeVirt says Running of a guest that hangs since its migration
    ([vmi()], [vmim()], "", LATER, "says nothing on its console"),
    ([vmi()], [vmim()], console(disk="failed"), LATER, "cannot write to its disk on Ceph"),
    (None, [vmim()], console(), LATER, "could not be read"),
    ([vmi()], None, console(), LATER, "migrations could not be read"),
])
def test_a_migrated_guest_is_told_from_one_that_was_started_again(now, moved, said, code, want):
    got, level, text = WORKLOADS.judge_guest(
        vmi(), WORKLOADS.last_words(console()), {} if now is None else {"items": now},
        {} if moved is None else {"items": moved}, WORKLOADS.last_words(said))
    assert got == code and want in text and level == ("FAIL" if code else "PASS")


def test_a_guest_whose_boot_before_the_hop_is_unknown_is_not_green():
    code, level, text = WORKLOADS.judge_guest(
        vmi(), None, {"items": [vmi()]}, {"items": [vmim()]}, WORKLOADS.last_words(console()))
    assert (code, level) == (NEVER, "FAIL") and "before the hop" in text


def test_the_guest_is_on_ceph_and_moves_in_a_drain():
    with open(os.path.join(LAB, "workload-guest.yaml"), encoding="utf-8") as fh:
        text = fh.read()
    _, claim, vm = yaml.safe_load_all(text)
    spec = vm["spec"]["template"]["spec"]
    # two nodes open the volume at once in a migration
    assert claim["spec"]["accessModes"] == ["ReadWriteMany"] and claim["spec"]["volumeMode"] == "Block"
    assert claim["spec"]["storageClassName"] == "ceph-rbd"
    assert {"name": "data", "persistentVolumeClaim": {"claimName": "data"}} in spec["volumes"]
    assert spec["domain"]["devices"]["disks"][1]["name"] == "data"      # /dev/vdb
    assert "@EVICTION@" in text and "@RUN@" in text
    script = spec["volumes"][2]["cloudInitNoCloud"]["userData"]
    subprocess.run(["sh", "-n"], input=script, text=True, check=True)
    assert "k4all-lab-guest boot=$boot up=${up%.*} disk=$disk" in script


# ---------------------------------------------------------------------------
# Golden disks
# ---------------------------------------------------------------------------
SET = "v2.7.6/lab-3node/ceph-vm"
ASSETS = "".join("k4all-%s-v2.7.6-%s.iso.zst.part-aa sha256:%s\n" % (kind, arch, digit * 64)
                 for kind, digit in (("bootstrap", "a"), ("worker", "b"), ("control", "c"))
                 for arch in ("x86_64", "aarch64"))


def golden_set(tmp_path, name=SET, assets=ASSETS):
    """A whole set, sealed by the real tool, and its key."""
    key = tmp_path / "key.json"
    key.write_text(json.dumps(GOLDEN.make_key(name, assets.splitlines())))
    directory = tmp_path / "golden" / name
    directory.mkdir(parents=True)
    for disk in GOLDEN.expected(json.loads(key.read_text())):
        (directory / disk).write_text("".join(disk.split(".")[:2]))
    assert GOLDEN.main(["seal", str(directory), str(key)]) == 0
    return directory, json.loads(key.read_text())


def test_a_whole_set_may_be_used(tmp_path):
    directory, key = golden_set(tmp_path)
    assert set(key["isos"]) == {"k4all-%s-v2.7.6-x86_64.iso.zst.part-aa" % kind
                                for kind in ("bootstrap", "worker")}
    assert GOLDEN.refusal(str(directory), SET, key, time.time()) == ""


@pytest.mark.parametrize("break_it,want", [
    (lambda d, key: key.update(format=99), "stale: other format"),
    # an ISO that was uploaded again under the same name
    (lambda d, key: key["isos"].update(x="sha256:" + "d" * 64), "stale: other isos"),
    (lambda d, key: (d / "golden.json").unlink(), "half-written"),
    (lambda d, key: (d / "golden.json").write_text('{"key": '), "half-written"),
    (lambda d, key: (d / "worker2.data.qcow2").unlink(), "damaged"),
    (lambda d, key: (d / "control.disk.qcow2").write_text("c"), "damaged"),
    (lambda d, key: d.rename(d.parent / "x"), "there are no golden disks"),
])
def test_a_set_that_is_not_right_is_refused_with_the_reason(tmp_path, break_it, want):
    directory, key = golden_set(tmp_path)
    break_it(directory, key)
    assert want in GOLDEN.refusal(str(directory), SET, key, time.time())


def test_a_set_without_every_disk_is_not_sealed(tmp_path):
    directory, _ = golden_set(tmp_path)
    (directory / "golden.json").unlink()
    (directory / "worker1.disk.qcow2").unlink()
    assert GOLDEN.main(["seal", str(directory), str(tmp_path / "key.json")]) == 1
    assert not (directory / "golden.json").exists()


def test_a_set_whose_certificates_may_end_is_refused(tmp_path):
    directory, key = golden_set(tmp_path)
    assert "too old: 200 days" in GOLDEN.refusal(str(directory), SET, key, time.time() + 200.5 * 86400)


@pytest.mark.parametrize("assets", ["", ASSETS.replace("worker", "x"), ASSETS.replace("sha256:", "")])
def test_without_the_digest_of_both_isos_there_is_no_key(assets):
    with pytest.raises(ValueError):
        GOLDEN.make_key(SET, assets.splitlines())


def booted_facts(boot="new", ready="True", started="2026-12-24T01:05:00Z"):
    node = {"metadata": {"name": "b"}, "status": {
        "nodeInfo": {"bootID": boot}, "conditions": [{"type": "Ready", "status": ready}]}}
    pod = {"spec": {"nodeName": "b"}, "status": {"containerStatuses": [
        {"state": {"running": {"startedAt": started}}}, {"state": {"terminated": {}}}]}}
    return [node], [pod]


@pytest.mark.parametrize("facts,want", [
    (booted_facts(), ""),
    # all Ready, as the API remembers it from before the shutdown
    (booted_facts(boot="old"), "has not reported since the start"),
    (booted_facts(started="2026-12-01T01:00:00Z"), "1 pods still as before"),
    (booted_facts(ready="Unknown"), "not Ready"),
    (([], []), "not in the cluster"),
])
def test_what_the_api_remembers_is_no_proof_that_a_cluster_runs(facts, want):
    since = int(GOLDEN.seconds("2026-12-24T01:00:00Z"))
    waits = "; ".join(GOLDEN.boot_waits({"b": ("new", since)}, *facts))
    assert (want in waits) if want else waits == ""


# ---------------------------------------------------------------------------
# The scenario, on the stand-ins
# ---------------------------------------------------------------------------
# In front of test_lab_cluster.py's: what the workloads and golden disks ask.
SSH = r"""#!/bin/bash
case "$*" in
true) [ ! -e "$C/golden-broken" ] ;;
*boot_id*btime* | *btime*) case "$SSH_HOST" in *.11) n=b ;; *.21) n=w ;; *) n=x ;; esac; echo "$n boot-now 1000" ;;
*boot_id*)      # the boot that a hop is counted from
    if [ ! -e "$C/hopped" ] && grep -q "^qemu " "$C/calls"; then echo boot-cold
    else exec "$(dirname "$0")/vm-ssh.real" "$@"; fi ;;
*"systemctl poweroff"*)
    echo "ssh $SSH_HOST $*" >>"$C/calls"
    touch "$C/off-$SSH_HOST"; exit 255 ;;
*"date -u"*) echo 2026-12-24T01:00:00Z ;;
*"patch clusterconfig"*) echo "ssh $SSH_HOST $*" >>"$C/calls" ;;
*"scale deployment rook-ceph-osd-0"*) touch "$C/osd-down" ;;
*guest-console-log*) cat "$C/console" ;;
*"get cephcluster"*) [ -e "$C/osd-down" ] && cat "$C/ceph-warn" || cat "$C/ceph" ;;
*"get deployments"*) cat "$C/osds" ;;
*"get kubevirt"*) echo '{"status": {"phase": "Deployed"}, "spec": {"configuration": {"developerConfiguration": {"useEmulation": true}}}}' ;;
*"get vmim"*) cat "$C/vmims" ;;
*"get vmi "*)
    if grep -q "evictionStrategy: \"None\"" "$C/applied" && [ -e "$C/hopped" ]; then cat "$C/vmis-lost"
    else cat "$C/vmis"; fi ;;
*"get nodes -o json"*) "$(dirname "$0")/vm-ssh.real" "$@" | sed 's/"status": {"conditions"/"status": {"nodeInfo": {"bootID": "boot-now"}, "conditions"/g' ;;
*"get pods -A -o json"*) echo '{"items": [{"metadata": {"namespace": "n", "name": "p"}, "spec": {"nodeName": "b"}, "status": {"phase": "Running", "containerStatuses": [{"ready": true, "state": {"running": {"startedAt": "2026-12-24T01:00:00Z"}}}]}}]}' ;;
*) exec "$(dirname "$0")/vm-ssh.real" "$@" ;;
esac
"""
TOOLS = {
    "gh": 'cat "$C/assets"\n',
    # create ... -b FROM TO, create ... TO SIZE, convert ... FROM TO
    "qemu-img": 'echo "qemu-img $*" >>"$C/calls"\nfor a; do case "$a" in "$C"/*work*.qcow2|*golden-new*) t=$a ;; esac; done\n'
                'echo disk >"$t"\n',
    "qemu-system-x86_64": 'echo "qemu $*" >>"$C/calls"\n[ ! -e "$C/golden-broken" ] || exit 1\n'
                          'echo $$ >>"$C/vms"\nexec sleep 600\n',
}


@pytest.fixture
def world(lab, monkeypatch):  # noqa: F811
    ssh = lab / "tests" / "vm" / "vm-ssh.sh"
    ssh.rename(ssh.with_name("vm-ssh.real"))
    ssh.write_text(SSH)
    ssh.chmod(0o755)
    operator = lab / "operator"
    operator.write_text(operator.read_text().replace('names = ["b", "w"]', 'names = ["b", "w", "x"]'))
    for name, text in TOOLS.items():
        (lab / "bin" / name).write_text("#!/bin/bash\n" + text)
        (lab / "bin" / name).chmod(0o755)
    monkeypatch.setenv("PATH", "%s:%s" % (lab / "bin", os.environ["PATH"]))
    monkeypatch.setenv("GH_TOKEN", "t")
    monkeypatch.setenv("LAB_GOLDEN", str(lab / "golden"))
    monkeypatch.setenv("LAB_GOLDEN_DEVICE", str(lab / "no-device"))
    for name, facts in (("ceph", ceph()), ("ceph-warn", ceph("HEALTH_WARN", ["OSD_DOWN"])), ("osds", osds()),
                        ("vmis", {"items": [vmi()]}), ("vmis-lost", {"items": [vmi(phase="Succeeded")]}),
                        ("vmims", {"items": [vmim()]})):
        (lab / name).write_text(json.dumps(facts))
    (lab / "console").write_text(console())
    (lab / "assets").write_text(ASSETS)
    return lab


def ceph_hop(world, **env):
    env = dict({"LAB_WORKLOADS": "ceph-vm", "SETUP_TIMEOUT": "20", "GUEST_TIMEOUT": "2",
                "READINESS_TIMEOUT": "20",
                "CEPH_TIMEOUT": "2", "FAULT_SETTLE": "0"}, **env)
    return hop(world, "lab-3node", **env)


def cluster_checks(got):
    return {c["name"]: c["result"] for c in got["checks"] if c["node"] == "cluster"}


def test_a_hop_with_ceph_and_a_guest(world):
    proc = ceph_hop(world)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    got = result(world)
    assert (got["passed"], got["workloads"]) == (True, "ceph-vm")
    assert {"guest-before": "PASS", "ceph": "PASS", "guest": "PASS"}.items() <= cluster_checks(got).items()
    assert got["migrations"] == [{"by": "drain", "seconds": 42}]
    assert isinstance(got["workloads_seconds"], int) and got["boot_seconds"] is None
    assert got["golden"]["used"] is False and "there are no golden disks of " + SET in got["golden"]["reason"]
    # each node has a blank disk for Ceph, and k4all sets both up
    assert len([c for c in calls(world, "qemu-img") if c.endswith("data.qcow2 30G")]) == 3
    [patch] = [c for c in calls(world, "ssh") if "patch clusterconfig" in c]
    assert json.loads(patch.split("-p '")[1].rstrip("'"))["spec"]["features"] == {
        "rook": {"enabled": True}, "virt": {"enabled": True, "emulation": "true"}}
    guest = list(yaml.safe_load_all((world / "applied").read_text()))[2]["spec"]
    assert guest["runStrategy"] == "Always"
    assert guest["template"]["spec"]["evictionStrategy"] == "LiveMigrate"
    assert alive(world) == []


@pytest.mark.parametrize("fault,red,want", [
    ("ceph-unhealthy", "ceph", "HEALTH_WARN: OSD_DOWN"),
    ("lost-vmi", "guest", "the guest is lost"),
])
def test_an_unhealthy_ceph_and_a_lost_guest_are_red_after_the_hop(world, fault, red, want):
    proc = ceph_hop(world, LAB_FAULT=fault)
    assert proc.returncode == 1
    got = result(world)
    [failure] = got["failures"]
    assert failure.startswith("cluster: FAIL %s " % red) and want in failure
    assert got["hop_seconds"] is not None
    # everything else was still checked
    assert {"hop": "PASS", "readiness-after": "PASS", "pdb": "PASS"}.items() <= cluster_checks(got).items()
    # exactly one line is red, and the same Ceph was healthy before its OSD stopped
    lines = [(c["name"], c["result"]) for c in got["checks"] if c["node"] == "cluster"]
    assert [line for line in lines if line[1] == "FAIL"] == [(red, "FAIL")]
    if fault == "ceph-unhealthy":
        assert ("ceph", "PASS") in lines and lines[-1] == ("ceph", "FAIL")


def test_the_operator_is_not_asked_about_an_osd_that_was_stopped_on_purpose(world):
    # its report has the OSD that is down, and its budget lets no pod go
    ssh = world / "tests" / "vm" / "vm-ssh.sh"
    ssh.write_text(ssh.read_text().replace(
        '*"scale deployment rook-ceph-osd-0"*)', '*"scale deployment rook-ceph-osd-0"*) touch "$C/blocker";'))
    assert ceph_hop(world, LAB_FAULT="ceph-unhealthy").returncode == 1
    [failure] = result(world)["failures"]
    assert failure.startswith("cluster: FAIL ceph ")


def test_osds_that_cannot_be_read_after_the_hop_are_not_those_from_before(world):
    ssh = world / "tests" / "vm" / "vm-ssh.sh"
    ssh.write_text(ssh.read_text().replace(
        '*"get deployments"*) cat', '*"get deployments"*) [ ! -e "$C/hopped" ] || exit 1; cat'))
    assert ceph_hop(world).returncode == 1
    [failure] = result(world)["failures"]
    assert failure.startswith("cluster: FAIL ceph ") and "0 OSDs run, not 3" in failure


def test_ceph_as_rook_saw_it_before_the_hop_ended_is_no_proof(world):
    ssh = world / "tests" / "vm" / "vm-ssh.sh"
    ssh.write_text(ssh.read_text().replace(
        '*"date -u"*) ', '*"date -u"*) [ ! -e "$C/hopped" ] || { echo 2026-12-24T02:00:00Z; exit; }; '))
    assert ceph_hop(world).returncode == 1
    [failure] = result(world)["failures"]
    assert failure.startswith("cluster: FAIL ceph ") and "has not looked at Ceph since" in failure


def test_ceph_that_never_comes_up_ends_before_the_hop(world):
    (world / "ceph").write_text(json.dumps(ceph("HEALTH_ERR", ["MON_DOWN"])))
    assert ceph_hop(world, SETUP_TIMEOUT="1").returncode == 1
    got = result(world)
    assert "MON_DOWN" in got["failures"][0] and got["hop_seconds"] is None
    assert not [c for c in calls(world, "ssh") if "targetRelease" in c]


def test_a_hop_starts_from_golden_disks_and_installs_nothing(world):
    directory, _ = golden_set(world)
    proc = ceph_hop(world)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    got = result(world)
    assert got["golden"] == {"used": True, "set": SET, "reason": "",
                             "built": time.strftime("%Y-%m-%d", time.gmtime())}
    assert isinstance(got["boot_seconds"], int)
    # the hop's one boot is counted from the cold start, not from the install
    digest = "sha256:" + 32 * "07"
    assert (world / "jobs").read_text().splitlines() == 3 * ["hopped v2.7.7 v2.7.6 %s boot-cold" % digest]
    assert got["install_seconds"] is None and got["download_seconds"] is None
    assert calls(world, "fetch") == calls(world, "install") == [] and (world / "joined").read_text() == ""
    # each node on a copy on write of its own disks, with its own address
    copies = calls(world, "qemu-img")
    assert len(copies) == 6 and all("-b %s/" % directory in c for c in copies)
    vms = calls(world, "qemu")
    assert len(vms) == 3 and all("disk.qcow2" in vm and "data.qcow2" in vm for vm in vms)
    assert {vm.split("mac=")[1].split()[0] for vm in vms} == {
        "52:54:00:4b:34:0b", "52:54:00:4b:34:15", "52:54:00:4b:34:16"}
    # the disks of the lab stay as they are
    assert (directory / "control.disk.qcow2").read_text() == "controldisk"
    assert alive(world) == []


def test_golden_disks_that_do_not_start_are_no_failure_of_the_release(world):
    golden_set(world)
    (world / "golden-broken").touch()
    proc = ceph_hop(world)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    got = result(world)
    assert got["golden"]["used"] is False and "did not start" in got["golden"]["reason"]
    assert got["install_seconds"] is not None and got["boot_seconds"] is None and got["failures"] == []


def test_golden_disks_that_cannot_be_copied_are_not_reported_as_used(world):
    golden_set(world)
    tool = world / "bin" / "qemu-img"
    tool.write_text(tool.read_text().replace(
        "#!/bin/bash\n", '#!/bin/bash\ncase "$*" in *" -b "*) exit 1 ;; esac\n'))
    proc = ceph_hop(world)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    got = result(world)
    assert got["golden"]["used"] is False and "no copy" in got["golden"]["reason"]
    assert len(calls(world, "install")) == 3


def test_the_second_disk_does_not_move_the_network_card(world):
    # QEMU gives PCI slots in this order, and the installer, which knows the
    # card by its slot (enp0s3), saw no second disk
    golden_set(world)
    assert ceph_hop(world).returncode == 0
    for vm in calls(world, "qemu"):
        assert vm.index("virtio-net-pci") < vm.index("virtio-rng-pci") < vm.index("drive=data0")
    with open(os.path.join(REPO, "bootc", "tests", "test-iso-install.sh"), encoding="utf-8") as fh:
        boot = fh.read().split("-name k4all-boot")[1]
    assert boot.index('"$NIC"') < boot.index("virtio-rng-pci") < boot.index('"${DATA_ARGS[@]}"')


def test_golden_disks_whose_api_only_remembers_are_not_used(world):
    golden_set(world)
    ssh = world / "tests" / "vm" / "vm-ssh.sh"
    ssh.write_text(ssh.read_text().replace('{"bootID": "boot-now"}', '{"bootID": "boot-old"}'))
    ceph_hop(world)
    got = result(world)
    assert got["golden"]["used"] is False
    assert "has not reported since the start" in got["golden"]["reason"]


@pytest.mark.parametrize("env", [{"LAB_FRESH": "true"}, {"LAB_FAULT": "no-join"}])
def test_golden_disks_can_be_left_aside(world, env):
    golden_set(world)
    ceph_hop(world, **env)
    assert len(calls(world, "install")) == 3 and result(world)["golden"] is None


def test_an_install_never_starts_from_golden_disks(world):
    golden_set(world, "v2.7.6/lab-2node/none")
    assert install(world, "lab-2node").returncode == 0
    assert len(calls(world, "install")) == 2


def make(world, *sets, **env):
    # a node that is told to switch off does so
    script = world / "tests" / "test-iso-install.sh"
    script.write_text(script.read_text().replace(
        "exec sleep 600", 'echo disk >"$WORK_DIR/disk.qcow2"\n'
        'while [ ! -e "$C/off-$SSH_HOST" ]; do sleep 0.1; done'))
    return subprocess.run(
        [world / "tests" / "lab" / "lab-golden.sh", "make", *sets], capture_output=True, text=True,
        check=False, timeout=HANG, env=dict(
            os.environ, C=str(world), BASH_ENV=str(world / "clock"), POLL="1", READY_TIMEOUT="3", CLUSTER_DIR=str(world / "work"),
            GRAPH_BIND="127.0.0.1", GRAPH_PORT=free_port(), LAB_GOLDEN=str(world / "golden-new"),
            LAB_GOLDEN_OLD=str(world / "golden"), **env))


def test_a_set_is_a_settled_cluster_that_was_shut_down_cleanly(world):
    proc = make(world, SET)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    key = GOLDEN.make_key(SET, ASSETS.splitlines())
    directory = world / "golden-new" / SET
    assert GOLDEN.refusal(str(directory), SET, key, time.time()) == ""
    assert sorted(p.name for p in directory.glob("*.qcow2")) == sorted(
        "%s.%s.qcow2" % (n, d) for n in ("control", "worker1", "worker2") for d in ("disk", "data"))
    # no node may upgrade itself when it wakes up after its window
    for ip in (CONTROL, WORKER1, WORKER2):
        assert (world / ("config-" + ip)).read_text().startswith("mode: manual\n")
    off = [c.split()[0] for c in calls(world, "ssh") if "poweroff" in c]
    assert off == [WORKER2, WORKER1, CONTROL]


def test_good_sets_are_kept_and_the_others_built(world):
    golden_set(world)
    proc = make(world, SET)
    assert proc.returncode == 0 and "copying" in proc.stdout and calls(world, "install") == []
    assert (world / "golden-new" / SET / "golden.json").exists()


def test_a_set_that_was_not_built_is_never_used(world):
    (world / ("install-fails-" + WORKER2)).touch()
    proc = make(world, SET)
    assert proc.returncode == 1 and "FAIL " + SET in proc.stdout
    key = GOLDEN.make_key(SET, ASSETS.splitlines())
    assert "half-written" in GOLDEN.refusal(str(world / "golden-new" / SET), SET, key, time.time())
    assert alive(world) == []


def test_a_set_without_workloads_is_settled_too(world):
    name = "v2.7.6/lab-2node/none"
    ssh = world / "tests" / "vm" / "vm-ssh.sh"
    ssh.write_text(ssh.read_text().replace('"phase": "Running"', '"phase": "Pending"'))
    assert make(world, name, SETTLE_TIMEOUT="1").returncode == 1
    assert not (world / "golden-new" / name / "golden.json").exists()
    assert not [c for c in calls(world, "ssh") if "poweroff" in c]


def test_a_set_whose_ceph_is_not_healthy_is_never_used(world):
    (world / "ceph").write_text(json.dumps(ceph("HEALTH_ERR", ["MON_DOWN"])))
    assert make(world, SET, SETUP_TIMEOUT="1").returncode == 1
    assert not (world / "golden-new" / SET / "golden.json").exists()


@pytest.mark.parametrize("args,fits", [
    ("smoke lab-2node none none", True), ("smoke lab-2node none no-join", False), ("install lab-3node none no-join", True),
    ("hop lab-2node none stuck-pdb", True), ("hop lab-3node ceph-vm lost-vmi", True),
    ("hop lab-3node ceph-vm none", True), ("hop lab-2node ceph-vm none", False),
    ("install lab-3node ceph-vm none", False), ("hop lab-3node none ceph-unhealthy", False),
    ("install lab-3node none failed-unit", False), ("hop lab-3node none other", False),
])
def test_inputs_that_do_not_fit_are_red_before_a_lab_works(args, fits):
    proc = subprocess.run([os.path.join(LAB, "lab-inputs.sh"), *args.split()], capture_output=True,
                          text=True, check=False)
    assert (proc.returncode == 0) is fits and bool(proc.stderr) is not fits
