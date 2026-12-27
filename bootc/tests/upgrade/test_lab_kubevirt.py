"""The lab runner on a Kubernetes cluster: the launcher that ARC starts for
each job, and the manifests of bootc/tests/lab/runner/kubevirt."""

import ipaddress
import json
import os
import re
import shutil
import signal
import subprocess
import time

import pytest
import yaml

from conftest import HANG, REPO, wait_until

RECIPE = os.path.join(REPO, "bootc", "tests", "lab", "runner")
KUBEVIRT = os.path.join(RECIPE, "kubevirt")
POD = "k4all-lab-x2k9p-runner-7tq4z"
UID = "1f0c5a9e-0000-4000-8000-000000000001"
VM = POD + "-1f0c5"

# A cluster of one namespace: objects are files, and the VM's phases come one
# by one from $C/phases. Not phases: "gone" (the machine was deleted), "again"
# (KubeVirt started a second one), "down" (the API does not answer), and
# "vm-Halted" and "vm-gone" (somebody stopped or deleted the VirtualMachine).
# The last one stays. $C/objects has what was created and not deleted. A VM with
# golden disks stays in the phase of $C/golden-phase, when there is one. What
# matches $C/stays is still there after a delete, Terminating, and goes with the
# one after $C/rounds more. $C/delete-answers: one line for each delete, "down"
# when the API does not answer it.
KUBECTL = r"""#!/bin/bash
# With --request-timeout the real one forgets that it runs in a pod.
[[ "$*" != *--request-timeout* ]] || { echo "localhost:8080 was refused" >&2; exit 1; }
echo "$*" >>"$C/calls"
case "$1 $2" in
"create -f")
    cat >"$C/created.yaml"
    cat "$C/created.yaml" >>"$C/all-created.yaml"
    grep -q -- '-golden"$' "$C/created.yaml" && touch "$C/with-golden" || rm -f "$C/with-golden"
    awk '/^kind:/ { kind = tolower($2) } /^  name:/ { gsub("\"", ""); print kind "/" $2 }' \
        "$C/created.yaml" >>"$C/objects"
    [ ! -e "$C/slow-create" ] || { sleep 3; echo 3 >"$C/seconds"; }
    [ ! -e "$C/refuse" ] || { echo "admission webhook denied it" >&2; exit 1; }
    [ ! -e "$C/refuse-golden" ] || [ ! -e "$C/with-golden" ] || { echo "exceeded quota" >&2; exit 1; }
    touch "$C/vm" "$C/disk" ;;
"get volumesnapshot")
    if [ "$3 $4" = "-l app.kubernetes.io/name=k4all-lab-golden" ]; then
        [ ! -e "$C/no-list" ] || { echo "Forbidden" >&2; exit 1; }
        cat "$C/golden" 2>/dev/null; exit 0
    fi
    if [[ "$3" = k4all-lab-golden-* ]]; then
        [ "$3" != "$(cat "$C/vanished" 2>/dev/null)" ] || { echo "not found" >&2; exit 1; }
        [ "$3" != "$(cat "$C/deleting" 2>/dev/null)" ] || echo 2026-12-24T01:00:00Z
        exit 0
    fi
    [ -e "$C/template" ] || { echo "not found" >&2; exit 1; }
    cat "$C/template" ;;
"get vm")
    [ ! -e "$C/golden-phase" ] || [ ! -e "$C/with-golden" ] || { echo Once; exit 0; }
    case "$(head -1 "$C/phases")" in
        down) sed -i 1d "$C/phases"; echo "etcdserver: request timed out" >&2; exit 1 ;;
        vm-gone) ;;
        vm-*) echo Halted ;;
        *) echo Once ;;
    esac ;;
"get vmi")
    if [[ "$*" = *"-o name" ]]; then
        [ ! -e "$C/vmi-stays" ] || echo "virtualmachineinstance.kubevirt.io/$3"
        exit 0
    fi
    if [ -e "$C/golden-phase" ] && [ -e "$C/with-golden" ]; then
        PHASE=$(head -1 "$C/golden-phase")
        [ "$(wc -l <"$C/golden-phase")" = 1 ] || sed -i 1d "$C/golden-phase"
        [ "$PHASE" != down ] || { echo "etcdserver: request timed out" >&2; exit 1; }
        [ -z "$PHASE" ] || echo "uid-0/$PHASE"
        exit 0
    fi
    PHASE=$(head -1 "$C/phases")
    [ "$(wc -l <"$C/phases")" = 1 ] || sed -i 1d "$C/phases"
    case "$PHASE" in
        down) echo "etcdserver: request timed out" >&2; exit 1 ;;
        gone) ;;
        again) echo "uid-2/Scheduling" ;;
        *) echo "uid-1/$PHASE" ;;
    esac ;;
"delete vm,pvc")
    [ ! -e "$C/no-delete" ] || { echo "etcdserver: request timed out" >&2; exit 1; }
    ANSWER=$(head -1 "$C/delete-answers" 2>/dev/null); sed -i 1d "$C/delete-answers" 2>/dev/null
    [ "$ANSWER" != down ] || { echo "etcdserver: request timed out" >&2; exit 1; }
    ROUNDS=$(cat "$C/rounds" 2>/dev/null)
    [ ! -e "$C/rounds" ] || echo $((ROUNDS - 1)) >"$C/rounds"
    [ "${ROUNDS:-0}" -gt 0 ] && STAYS=$(cat "$C/stays") || STAYS='^$'
    for name in "${@:3}"; do
        case "$name" in -*) continue ;; esac
        grep "/$name\$" "$C/objects"
        { grep -v "/$name\$" "$C/objects"; grep "/$name\$" "$C/objects" | grep -E "$STAYS"; } >"$C/objects.new"
        mv "$C/objects.new" "$C/objects"
    done
    [ "$3" = "$(cat "$C/name")" ] && rm -f "$C/vm" "$C/disk"
    echo "$4" >"$C/deleted" ;;
*) echo "unexpected: $*" >&2; exit 1 ;;
esac
"""

# The launcher's limits are in seconds of $SECONDS. Here each of its waits is one
# second, however slow the machine is. It sleeps in the background, so the time
# goes through a file.
CLOCK = r"""
[ "${0##*/}" = launcher.sh ] || return 0
unset SECONDS; echo 0 >"$C/seconds"
set -o functrace        # its functions read the time too
trap 'read -r SECONDS <"$C/seconds"' DEBUG
sleep() {
    [ "$BASHPID" != $$ ] || { command sleep "$@"; return; }
    echo $((SECONDS + 1)) >"$C/seconds"
    exec sleep "$@"
}
"""


@pytest.fixture
def cluster(tmp_path):
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "kubectl").write_text(KUBECTL)
    (tmp_path / "bin" / "kubectl").chmod(0o755)
    (tmp_path / "name").write_text(VM)
    (tmp_path / "clock").write_text(CLOCK)
    (tmp_path / "template").write_text(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    return tmp_path


def launch(cluster, *phases, **env):
    (cluster / "phases").write_text("\n".join(phases) + "\n")
    return subprocess.Popen(
        [os.path.join(KUBEVIRT, "launcher.sh")], text=True,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True,
        env=dict(os.environ, C=str(cluster), BASH_ENV=str(cluster / "clock"),
                 PATH="%s:%s" % (cluster / "bin", os.environ["PATH"]),
                 POD_NAME=POD, POD_UID=UID, VM_YAML=os.path.join(KUBEVIRT, "vm.yaml"),
                 GOLDEN_YAML=os.path.join(KUBEVIRT, "golden-disk.yaml"),
                 ACTIONS_RUNNER_INPUT_JITCONFIG="SjFU", **dict({"POLL": "0.05"}, **env)))


def left(cluster):
    return sorted(name for name in ("vm", "disk") if (cluster / name).exists())


def created(cluster):
    docs = yaml.safe_load_all((cluster / "created.yaml").read_text())
    return {doc["kind"]: doc for doc in docs}


def test_a_job_gets_a_vm_with_a_new_disk_and_nothing_of_it_stays(cluster):
    proc = launch(cluster, "gone", "", "Pending", "Scheduled", "Running", "Running", "Succeeded")
    out, _ = proc.communicate(timeout=HANG)
    assert proc.returncode == 0, out
    assert left(cluster) == []
    assert "SjFU" not in out + (cluster / "created.yaml").read_text()
    made = created(cluster)
    assert set(made) == {"PersistentVolumeClaim", "VirtualMachine"}
    disk, vm = made["PersistentVolumeClaim"], made["VirtualMachine"]["spec"]["template"]
    assert disk["spec"]["dataSource"] == {
        "apiGroup": "snapshot.storage.k8s.io", "kind": "VolumeSnapshot",
        "name": "k4all-lab-template"}
    volumes = {volume["name"]: volume for volume in vm["spec"]["volumes"]}
    assert volumes["root"]["persistentVolumeClaim"]["claimName"] == disk["metadata"]["name"] == VM
    # ARC names the Secret of the one-job config like the pod
    assert volumes["jit"]["secret"]["secretName"] == POD


def test_a_job_gets_its_own_copy_of_the_golden_disks(cluster):
    # not ready: the VM would wait for it for ever. No answer: the rights of an
    # older `kubectl apply -k`
    old, new, half = ("k4all-lab-golden-2026122%d000000" % day for day in (1, 2, 3))
    for golden, disks in (("", 1), (half + " false\n", 1), (half + " \n", 1), (None, 1),
                          ("%s true\n%s true\n%s false\n" % (old, new, half), 2)):
        (cluster / "golden").write_text(old + " true\n" if golden is None else golden)
        (cluster / "no-list").unlink(missing_ok=True)
        if golden is None:
            (cluster / "no-list").touch()
        proc = launch(cluster, "Running", "Succeeded")
        out, _ = proc.communicate(timeout=20)
        assert proc.returncode == 0, out
        docs = list(yaml.safe_load_all((cluster / "created.yaml").read_text()))
        claims = [doc for doc in docs if doc["kind"] == "PersistentVolumeClaim"]
        [vm] = [doc for doc in docs if doc["kind"] == "VirtualMachine"]
        assert len(claims) == disks
        used = {volume["persistentVolumeClaim"]["claimName"]
                for volume in vm["spec"]["template"]["spec"]["volumes"] if "persistentVolumeClaim" in volume}
        assert used == {claim["metadata"]["name"] for claim in claims}
        assert "@" not in json.dumps(docs)
        assert {disk["name"] for disk in vm["spec"]["template"]["spec"]["domain"]["devices"]["disks"]} \
            == {volume["name"] for volume in vm["spec"]["template"]["spec"]["volumes"]}
    copy = claims[1]
    assert copy["metadata"]["ownerReferences"][0]["uid"] == UID
    assert copy["spec"]["dataSource"]["name"] == new
    assert (cluster / "deleted").read_text() == VM + "-golden\n"


OLD, NEW = "k4all-lab-golden-20261221000000", "k4all-lab-golden-20261222000000"
GET_VM = ["get vm %s --ignore-not-found -o jsonpath={.spec.runStrategy}" % VM,
          "get vmi %s --ignore-not-found -o jsonpath={.metadata.uid}/{.status.phase}" % VM]


def note(vm):
    """What the launcher tells the job: the serial of the disk with its config."""
    [jit] = [disk for disk in vm["spec"]["template"]["spec"]["domain"]["devices"]["disks"]
             if disk["name"] == "jit"]
    return jit.get("serial")


def vms(cluster):
    """Each VM that was created, in order."""
    text = (cluster / "all-created.yaml").read_text().replace("# The VM of one job", "---\n# The VM of one job")
    return [doc for doc in yaml.safe_load_all(text) if doc and doc["kind"] == "VirtualMachine"]


def test_a_lab_without_golden_disks_sees_nothing_of_them(cluster):
    # to the byte: the releases are tested on this path
    out, _ = (proc := launch(cluster, "Running", "Succeeded")).communicate(timeout=HANG)
    assert proc.returncode == 0, out
    with open(os.path.join(KUBEVIRT, "vm.yaml"), encoding="utf-8") as fh:
        want = "".join(line for line in fh if not line.endswith(("# golden\n", "# golden-note\n")))
    for name, value in (("VM", VM), ("POD_NAME", POD), ("POD_UID", UID), ("TEMPLATE", "k4all-lab-template")):
        want = want.replace("@%s@" % name, value)
    assert (cluster / "created.yaml").read_text() == want
    assert note(created(cluster)["VirtualMachine"]) is None
    assert (cluster / "calls").read_text().replace('{"\\n"}', "{NL}").splitlines() == [
        "get volumesnapshot k4all-lab-template -o jsonpath={.metadata.creationTimestamp}",
        "get volumesnapshot -l app.kubernetes.io/name=k4all-lab-golden -o jsonpath="
        "{range .items[*]}{.metadata.name} {.status.readyToUse}{NL}{end}",
        "create -f -", *GET_VM, *GET_VM,
        "delete vm,pvc %s --ignore-not-found --wait=false" % VM]


@pytest.mark.parametrize("golden", ["", NEW + " true\n"])
def test_the_time_to_start_begins_when_the_vm_is_there(cluster, golden):
    # an API that is slow to create it takes nothing from the VM's time
    (cluster / "golden").write_text(golden)
    (cluster / "slow-create").touch()
    out, _ = (proc := launch(cluster, "Running", "Succeeded")).communicate(timeout=HANG)
    assert proc.returncode == 0, out
    assert int(re.search(r"VM: Running, after (\d+) s", out).group(1)) < 3, out


@pytest.mark.parametrize("snapshots,gone,want", [
    ([NEW + " false"], {}, None), ([NEW + " "], {}, None),
    ([NEW + " true"], {"deleting": NEW}, None), ([NEW + " true"], {"vanished": NEW}, None),
    ([OLD + " true", NEW + " true"], {"deleting": NEW}, OLD),
    ([NEW + " true", OLD + " true"], {}, NEW), ([OLD + " true", NEW + " false"], {}, OLD)])
def test_a_golden_snapshot_that_gives_no_disk_is_not_waited_for(cluster, snapshots, gone, want):
    (cluster / "golden").write_text("\n".join(snapshots) + "\n")
    for name, snapshot in gone.items():
        (cluster / name).write_text(snapshot)
    out, _ = (proc := launch(cluster, "Running", "Succeeded")).communicate(timeout=HANG)
    assert proc.returncode == 0, out
    [vm] = vms(cluster)
    sources = re.findall("name: \"?(k4all-lab-golden-[0-9]+)", (cluster / "created.yaml").read_text())
    assert sources == ([want] if want else [])
    assert note(vm) == (None if want else "golden-not-ready")
    assert "golden disks: %s\n" % (want or "none") in out


# Pending: no room in the pool, so no node for the pod. Scheduling: the copy
# never comes. "": not even a machine. Failed: the disk is there and broken.
@pytest.mark.parametrize("phase", ["Pending", "Scheduling", "", "Failed", "refused"])
def test_a_job_runs_without_golden_disks_when_their_copy_does_not_come(cluster, phase):
    (cluster / "golden").write_text(NEW + " true\n")
    if phase == "refused":
        (cluster / "refuse-golden").touch()
    else:
        (cluster / "golden-phase").write_text(phase + "\n")
    proc = launch(cluster, "gone", "Scheduling", "Running", "Succeeded", GOLDEN_TIMEOUT="3")
    out, _ = proc.communicate(timeout=HANG)
    assert proc.returncode == 0, out
    assert "WARNING" in out and NEW in out
    first, second = vms(cluster)
    # another name: the first may take a while to go
    names = [vm["metadata"]["name"] for vm in (first, second)]
    assert names == [VM, VM + "-b"]
    assert (note(first), note(second)) == (None, "golden-no-copy")
    assert set(created(cluster)) == {"PersistentVolumeClaim", "VirtualMachine"}
    assert {volume["name"] for volume in second["spec"]["template"]["spec"]["volumes"]} == {"root", "jit"}
    # both disks of the first go, and before the second comes
    calls = (cluster / "calls").read_text().splitlines()
    acts = [call.split(" --")[0] for call in calls if call.startswith(("create", "delete"))]
    # the second delete asks whether the first is done
    assert acts.pop(2) == acts[1]
    assert acts == ["create -f -", "delete vm,pvc %s %s-golden" % (VM, VM), "create -f -",
                    "delete vm,pvc %s-b" % VM]
    assert (cluster / "objects").read_text() == ""


@pytest.mark.parametrize("stays", ["virtualmachine/", "claim/.*-golden$", "."])
def test_the_second_vm_waits_until_the_first_and_its_disks_are_gone(cluster, stays):
    (cluster / "golden").write_text(NEW + " true\n")
    (cluster / "refuse-golden").touch()
    (cluster / "stays").write_text(stays)
    (cluster / "rounds").write_text("3")
    out, _ = (proc := launch(cluster, "Running", "Succeeded")).communicate(timeout=HANG)
    assert proc.returncode == 0, out
    assert len(vms(cluster)) == 2 and (cluster / "objects").read_text() == ""
    acts = [call.split()[0] for call in (cluster / "calls").read_text().splitlines()
            if call.startswith(("create", "delete"))]
    assert acts == ["create", *5 * ["delete"], "create", "delete"]
    assert "FAIL" not in out and note(vms(cluster)[1]) == "golden-no-copy"


def test_an_api_that_does_not_answer_does_not_show_that_the_first_vm_is_gone(cluster):
    (cluster / "golden").write_text(NEW + " true\n")
    (cluster / "refuse-golden").touch()
    (cluster / "delete-answers").write_text("ok\ndown\ndown\nok\n")
    out, _ = (proc := launch(cluster, "Running", "Succeeded")).communicate(timeout=HANG)
    assert proc.returncode == 0, out
    acts = [call.split()[0] for call in (cluster / "calls").read_text().splitlines()
            if call.startswith(("create", "delete"))]
    assert acts == ["create", *4 * ["delete"], "create", "delete"]


def test_the_job_goes_on_when_the_first_vm_is_gone_late(cluster):
    # the launcher stays: it holds the lab's only place, so nothing piles up
    (cluster / "golden").write_text(NEW + " true\n")
    (cluster / "refuse-golden").touch()
    (cluster / "stays").write_text("claim/.*-golden$")
    (cluster / "rounds").write_text("60")
    proc = launch(cluster, "Running", "Succeeded", GONE_TIMEOUT="1")
    out, _ = proc.communicate(timeout=HANG)
    assert proc.returncode == 0 and (cluster / "objects").read_text() == "", out
    [fail] = [line for line in out.splitlines() if "FAIL" in line]
    assert "persistentvolumeclaim/%s-golden" % VM in fail
    # and the job can tell
    assert [note(vm) for vm in vms(cluster)] == [None, "golden-stuck"]


@pytest.mark.parametrize("stays,names", [
    ("virtualmachine/", ["virtualmachine/" + VM]), ("claim/.*-golden$", ["persistentvolumeclaim/%s-golden" % VM]),
    (".", ["virtualmachine/" + VM, "persistentvolumeclaim/" + VM, "persistentvolumeclaim/%s-golden" % VM]),
    ("vmi", ["virtualmachineinstance.kubevirt.io/" + VM])])
def test_no_second_vm_next_to_what_stays_of_the_first(cluster, stays, names):
    # two do not fit in the memory of a lab, and each job would leave volumes
    (cluster / "golden").write_text(NEW + " true\n")
    (cluster / "golden-phase").write_text("Scheduling\n")
    if stays == "vmi":
        (cluster / "vmi-stays").touch()
    else:
        (cluster / "stays").write_text(stays)
        (cluster / "rounds").write_text("1000000")
    proc = launch(cluster, "Running", "Succeeded", GOLDEN_TIMEOUT="1", GONE_TIMEOUT="2", RUN_TIMEOUT="6")
    out, _ = proc.communicate(timeout=HANG)
    assert proc.returncode == 1 and len(vms(cluster)) == 1, out
    [fail] = [line for line in out.splitlines() if "FAIL" in line]
    [last] = [line for line in out.splitlines() if "giving up" in line]
    assert "after 2 s" in fail and "after 6 s" in last
    for line in (fail, last):
        assert set(re.findall(r"[a-z.]+/[^ ,]+", line)) == set(names)


@pytest.mark.parametrize("limit", ["120", "0"])
def test_a_cancelled_job_does_not_wait_for_the_first_vm_to_go(cluster, limit):
    (cluster / "golden").write_text(NEW + " true\n")
    (cluster / "refuse-golden").touch()
    (cluster / "vmi-stays").touch()
    proc = launch(cluster, "Running", GONE_TIMEOUT=limit, POLL="%d" % (2 * HANG))
    wait_until(lambda: waits(proc.pid))
    proc.send_signal(signal.SIGTERM)
    out, _ = proc.communicate(timeout=HANG)
    assert proc.returncode == 143 and len(vms(cluster)) == 1, out
    assert ("FAIL" in out) is (limit == "0")


def test_the_limits_of_golden_disks_are_on_purpose():
    # Too short, and a good copy on a busy node is thrown away; too long, and a
    # bad snapshot holds every job. The reasons are beside them.
    with open(os.path.join(KUBEVIRT, "launcher.sh"), encoding="utf-8") as fh:
        limits = dict(re.findall(r'^(\w+)="\$\{\w+:-(\d+)\}"', fh.read(), re.M))
    assert [limits[name + "_TIMEOUT"] for name in ("GOLDEN", "GONE", "START", "RUN")] == [
        "180", "120", "1200", "36000"]


def test_a_slow_copy_of_the_golden_disks_is_used(cluster):
    (cluster / "golden").write_text(NEW + " true\n")
    out, _ = (proc := launch(cluster, "Scheduling", "Scheduling", "Running", "Running", "Running",
                             "Running", "Succeeded", GOLDEN_TIMEOUT="4")).communicate(timeout=HANG)
    assert proc.returncode == 0 and len(vms(cluster)) == 1, out


@pytest.mark.parametrize("phases", [
    # it ran, or may have: a job can have started, and a second VM would lose it
    ["Running", "Failed"], ["Scheduling", "down", "Failed"], ["Scheduling"] + ["down"] * 100])
def test_a_vm_with_golden_disks_that_may_have_run_gets_no_successor(cluster, phases):
    (cluster / "golden").write_text(NEW + " true\n")
    proc = launch(cluster, *phases, GOLDEN_TIMEOUT="2", START_TIMEOUT="4")
    out, _ = proc.communicate(timeout=HANG)
    assert proc.returncode == 0 and len(vms(cluster)) == 1, out


def test_a_vm_whose_state_is_unknown_may_hold_a_job(cluster):
    # its node does not report. Long after both limits it is still there
    (cluster / "golden").write_text(NEW + " true\n")
    proc = launch(cluster, "Scheduling", *["Unknown"] * 150, "Failed", GOLDEN_TIMEOUT="2", START_TIMEOUT="4")
    out, _ = proc.communicate(timeout=HANG)
    assert proc.returncode == 0 and len(vms(cluster)) == 1, out
    assert (cluster / "phases").read_text().strip() == "Failed"
    assert (cluster / "calls").read_text().count("delete ") == 1


def test_an_api_that_answers_again_shows_that_the_copy_never_came(cluster):
    (cluster / "golden").write_text(NEW + " true\n")
    (cluster / "golden-phase").write_text("Scheduling\n" + "down\n" * 5 + "Scheduling\n")
    proc = launch(cluster, "Running", "Succeeded", GOLDEN_TIMEOUT="3")
    out, _ = proc.communicate(timeout=HANG)
    assert proc.returncode == 0 and len(vms(cluster)) == 2, out


def test_there_are_never_two_vms_for_one_job(cluster):
    # the first cannot be deleted: it may still run, with the same config
    (cluster / "golden").write_text(NEW + " true\n")
    (cluster / "golden-phase").write_text("Scheduling\n")
    (cluster / "no-delete").touch()
    proc = launch(cluster, "Running", GOLDEN_TIMEOUT="2")
    out, _ = proc.communicate(timeout=HANG)
    assert proc.returncode == 1 and "FAIL" in out and len(vms(cluster)) == 1, out


def test_the_vm_without_golden_disks_has_the_whole_time_to_start_and_no_third_try(cluster):
    (cluster / "golden").write_text(NEW + " true\n")
    (cluster / "golden-phase").write_text("Scheduling\n")
    proc = launch(cluster, "Scheduling", GOLDEN_TIMEOUT="3", START_TIMEOUT="5")
    out, _ = proc.communicate(timeout=HANG)
    assert proc.returncode == 1 and "does not run after 5 s" in out, out
    assert len(vms(cluster)) == 2 and (cluster / "objects").read_text() == ""
    # each VM's time starts with it
    assert [int(n) < 3 for n in re.findall(r"VM: Scheduling, after (\d+) s", out)] == [True, True], out


def test_a_job_cancelled_after_the_fall_back_leaves_nothing(cluster):
    (cluster / "golden").write_text(NEW + " true\n")
    (cluster / "refuse-golden").touch()
    proc = launch(cluster, "Running", POLL="%d" % (2 * HANG))
    wait_until(lambda: waits(proc.pid))
    proc.send_signal(signal.SIGTERM)
    out, _ = proc.communicate(timeout=HANG)
    assert proc.returncode != 0 and (cluster / "objects").read_text() == "", out


def test_the_job_knows_every_word_of_the_launcher():
    with open(os.path.join(KUBEVIRT, "launcher.sh"), encoding="utf-8") as fh:
        words = set(re.findall(r"(?:NOTE|note)=golden-(\S+)", fh.read()))
    with open(os.path.join(RECIPE, "..", "lab-golden.sh"), encoding="utf-8") as fh:
        read = set(re.findall(r'"\$NOTES"([a-z-]+)', fh.read()))
    assert words == read == {"not-ready", "no-copy", "stuck"}
    # what a virtio disk can hold
    assert all(len("golden-" + word) <= 20 for word in words)


def test_the_cluster_removes_the_vm_and_the_disk_of_a_launcher_that_was_killed(cluster):
    proc = launch(cluster, "Running")
    wait_until((cluster / "vm").exists)
    os.killpg(proc.pid, signal.SIGKILL)
    proc.wait()
    assert left(cluster) == ["disk", "vm"]      # it could do nothing itself
    for made in created(cluster).values():
        assert made["metadata"]["ownerReferences"] == [
            {"apiVersion": "v1", "kind": "Pod", "name": POD, "uid": UID}]


def waits(pid):
    """Whether the launcher waits for its sleep. bash runs a trap that comes
    just before `wait` only after it."""
    children = subprocess.run(["ps", "-o", "comm=", "--ppid", str(pid)], capture_output=True,
                              text=True, check=False).stdout.split()
    with open("/proc/%d/stat" % pid, encoding="utf-8") as fh:
        return children == ["sleep"] and fh.read().rsplit(")", 1)[1].split()[0] == "S"


@pytest.mark.parametrize("phase", ["Scheduling", "Running", "down"])
def test_a_cancelled_job_ends_the_vm_at_once(cluster, phase):
    proc = launch(cluster, phase, phase, POLL="%d" % (2 * HANG))
    wait_until(lambda: waits(proc.pid))
    proc.send_signal(signal.SIGTERM)            # ARC deletes the pod
    out, _ = proc.communicate(timeout=HANG)       # at once: long before the next look
    assert proc.returncode != 0
    assert left(cluster) == [], out


@pytest.mark.parametrize("phases", [["Failed"], ["Scheduled", "Failed"], ["Pending", "gone"],
                                    ["Scheduling"], ["gone"], ["Pending", "vm-gone"]])
def test_a_vm_that_never_ran_is_a_failure(cluster, phases):
    # ARC may try again: no job can have reached it
    proc = launch(cluster, *phases, START_TIMEOUT="5")
    out, _ = proc.communicate(timeout=HANG)
    assert proc.returncode != 0
    assert "FAIL" in out and left(cluster) == []


@pytest.mark.parametrize("end", ["Succeeded", "Failed", "gone", "again", "vm-Halted", "vm-gone"])
def test_a_vm_that_ran_is_never_started_again(cluster, end):
    # A refused job switches the VM off, maybe before ARC knows that it had a
    # job. Any other exit code makes ARC start this launcher again. And a
    # person can stop the VM, or start it once more, in Hangar.
    proc = launch(cluster, "Scheduled", "Running", end)
    out, _ = proc.communicate(timeout=HANG)
    assert proc.returncode == 0, out
    assert left(cluster) == []
    assert (cluster / "calls").read_text().count("create -f") == 1


def test_a_vm_that_never_ends_is_ended(cluster):
    proc = launch(cluster, "Running", RUN_TIMEOUT="1")
    out, _ = proc.communicate(timeout=HANG)
    assert proc.returncode == 0
    assert "FAIL" in out and left(cluster) == []


def test_an_api_that_does_not_answer_ends_no_job(cluster):
    proc = launch(cluster, "Running", "down", "down", "Running", "Succeeded")
    out, _ = proc.communicate(timeout=HANG)
    assert proc.returncode == 0, out
    assert (cluster / "phases").read_text().strip() == "Succeeded"


@pytest.mark.parametrize("phases,why", [
    (["Scheduling", "down", "Failed"], "ended before it ran"),
    (["Scheduling", "down", "gone"], "ended before it ran"),
    (["Scheduling"] + ["down"] * 100, "does not run after 5 s")])
def test_a_vm_that_may_have_run_unseen_is_never_started_again(cluster, phases, why):
    proc = launch(cluster, *phases, START_TIMEOUT="5")
    out, _ = proc.communicate(timeout=HANG)
    assert proc.returncode == 0, out
    assert "FAIL: the VM " + why in out and left(cluster) == []


def test_no_vm_without_a_template_and_half_a_vm_is_removed(cluster):
    (cluster / "refuse").touch()
    (cluster / "disk").touch()                  # the first of the two objects was made
    out, _ = (proc := launch(cluster, "Running")).communicate(timeout=HANG)
    assert proc.returncode != 0 and "admission webhook" in out and left(cluster) == []
    (cluster / "template").unlink()
    (cluster / "created.yaml").unlink()
    out, _ = (proc := launch(cluster, "Running")).communicate(timeout=HANG)
    assert proc.returncode != 0 and "k4all-lab-template" in out
    assert not (cluster / "created.yaml").exists()


@pytest.mark.parametrize("days,old", [(1, False), (54, False), (56, True)])
def test_the_launcher_says_when_the_template_gets_too_old(cluster, days, old):
    (cluster / "template").write_text(
        time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - days * 86400 - 60)))
    out, _ = (proc := launch(cluster, "Running", "Succeeded")).communicate(timeout=HANG)
    assert proc.returncode == 0
    assert ("build it again" in out) is old


# ---------------------------------------------------------------------------
# The manifests
# ---------------------------------------------------------------------------
def manifests(name):
    with open(os.path.join(KUBEVIRT, name), encoding="utf-8") as fh:
        return list(yaml.safe_load_all(fh))


def only(name, kind):
    [doc] = [doc for doc in manifests(name) if doc["kind"] == kind]
    return doc


def machine(name):
    """What KubeVirt makes the VirtualMachineInstance from."""
    return only(name, "VirtualMachine")["spec"]["template"]


def only_values():
    [values] = manifests("arc-runners.yaml")
    return values


VMS = ("vm.yaml", "template-vm.yaml")


def test_every_lab_job_finds_this_lab_and_one_at_a_time():
    values = only_values()
    with open(os.path.join(REPO, ".github", "workflows", "lab.yaml"), encoding="utf-8") as fh:
        sizes = yaml.safe_load(fh)[True]["workflow_dispatch"]["inputs"]["size"]["options"]
    # three control planes need the machine of lab-3node, and ask for that one
    assert {"self-hosted", "k4all-lab", *sizes} - {"lab-3control"} == set(values["scaleSetLabels"])
    assert (values["minRunners"], values["maxRunners"]) == (0, 1)


def test_arc_starts_the_launcher_of_this_folder():
    spec = only_values()["template"]["spec"]
    [runner] = spec["containers"]
    # ARC gives the config to the container of this name and reads its exit code
    assert runner["name"] == "runner" and "@sha256:" in runner["image"]
    [volume] = spec["volumes"]
    generated = manifests("kustomization.yaml")[0]["configMapGenerator"][0]
    assert volume["configMap"]["name"] == generated["name"]
    assert generated["files"] == ["launcher.sh", "vm.yaml", "golden-disk.yaml"]
    [mount] = runner["volumeMounts"]
    assert runner["command"] == [mount["mountPath"] + "/launcher.sh"]
    assert spec["serviceAccountName"] == only("rbac.yaml", "ServiceAccount")["metadata"]["name"]


def test_the_launcher_may_read_no_secret():
    granted = {resource: set(rule["verbs"]) for rule in only("rbac.yaml", "Role")["rules"]
               for resource in rule["resources"]}
    assert granted == {"virtualmachines": {"create", "get", "delete"},
                       "virtualmachineinstances": {"get"},
                       "persistentvolumeclaims": {"create", "delete"},
                       "volumesnapshots": {"get", "list"}}


@pytest.mark.parametrize("name", VMS)
def test_the_vms_are_behind_the_network_policy_and_get_no_token(name):
    vm = machine(name)
    selector = only("networkpolicy.yaml", "NetworkPolicy")["spec"]["podSelector"]["matchLabels"]
    assert selector.items() <= vm["metadata"]["labels"].items()
    kinds = {key for volume in vm["spec"]["volumes"] for key in volume} - {"name"}
    assert kinds <= {"persistentVolumeClaim", "dataVolume", "secret", "cloudInitNoCloud"}
    # nothing of the cluster in the resolver: lab-facts.sh would redact it
    # from the evidence of the nested nodes
    assert vm["spec"]["dnsPolicy"] == "None"
    assert vm["spec"]["dnsConfig"]["searches"] == ["k4all-lab.invalid"]


@pytest.mark.parametrize("address,open_", [
    ("10.96.0.1", False), ("10.96.0.10", False), ("10.100.0.7", False), ("192.168.1.10", False),
    ("172.16.4.4", False), ("100.101.102.103", False), ("169.254.169.254", False),
    ("1.1.1.1", True), ("140.82.121.4", True), ("185.199.108.133", True)])
def test_the_vms_reach_the_internet_only(address, open_):
    spec = only("networkpolicy.yaml", "NetworkPolicy")["spec"]
    assert set(spec["policyTypes"]) == {"Ingress", "Egress"} and "ingress" not in spec
    [rule] = spec["egress"]
    [target] = rule["to"]
    block = target["ipBlock"]
    ip = ipaddress.ip_address(address)
    reached = ip in ipaddress.ip_network(block["cidr"]) and not any(
        ip in ipaddress.ip_network(net) for net in block["except"])
    assert reached is open_


@pytest.mark.parametrize("name", VMS)
def test_hangar_shows_the_vms_and_nothing_restarts_them(name):
    # Hangar lists VirtualMachines, and a namespace without one by its label
    assert only(name, "VirtualMachine")["spec"]["runStrategy"] == "Once"
    labels = only("namespace.yaml", "Namespace")["metadata"]["labels"]
    assert labels["hangar.magesgate.com/folder"] == "true"


def test_the_vm_of_a_job_fits_its_template():
    job, template = (machine(name)["spec"] for name in VMS)
    for key in ("cpu", "memory"):
        assert job["domain"][key] == template["domain"][key]
    # Ubuntu ties its network settings to the first boot's MAC
    macs = [spec["domain"]["devices"]["interfaces"][0]["macAddress"] for spec in (job, template)]
    assert macs[0] == macs[1]
    assert only("vm.yaml", "PersistentVolumeClaim")["spec"]["resources"] \
        == only("template-vm.yaml", "DataVolume")["spec"]["storage"]["resources"]


def test_the_vm_mounts_the_disk_that_the_launcher_attaches():
    [label] = [volume["secret"]["volumeLabel"]
               for volume in machine("vm.yaml")["spec"]["volumes"]
               if "secret" in volume]
    with open(os.path.join(RECIPE, "install.sh"), encoding="utf-8") as fh:
        [(mounted, where)] = re.findall(r'echo "LABEL=(\S+) (\S+) iso9660 ', fh.read())
    assert mounted == label
    with open(os.path.join(RECIPE, "run-one-job.sh"), encoding="utf-8") as fh:
        assert 'LAB_JIT="${LAB_JIT:-%s}"' % where in fh.read()


# ---------------------------------------------------------------------------
# The template
# ---------------------------------------------------------------------------
BUILD_KUBECTL = r"""#!/bin/bash
[ "$1 $2" = "--namespace k4all-lab" ] || exit 1
shift 2
case "$1 $2" in
"create secret") cp "${5#--from-file=userdata=}" "$C/userdata"; echo "secret" >>"$C/log" ;;
"create -f") cat >"$C/doc"; cat "$C/doc" >>"$C/docs"; grep -E '^(kind|  name):' "$C/doc" | paste - - | awk '{ print "create", $2, $4 }' >>"$C/log" ;;
"get vmi") echo "$PHASE" ;;
"get volumesnapshot") [ ! -e "$C/golden" ] || cat "$C/golden" ;;
"logs -l") cat "$C/console" ;;
"wait "*)
    echo "$1 $2" >>"$C/log"
    [ ! -e "$C/interrupt" ] || { kill -s "$(cat "$C/interrupt")" $PPID; sleep 1; }
    [ ! -e "$C/no-snapshot" ] || { echo "timed out waiting" >&2; exit 1; } ;;
"delete "*) echo "$*" >>"$C/all"; echo "$1 $2 $3" >>"$C/log" ;;
*) echo "unexpected: $*" >&2; exit 1 ;;
esac
"""


def build(tmp_path, console="", phase="Succeeded", mode="jit", command=(), **env):
    (tmp_path / "bin").mkdir()
    for name, text in (("kubectl", BUILD_KUBECTL), ("curl", "#!/bin/bash\necho '%s "
                       "*ubuntu-24.04-server-cloudimg-amd64.img'\n" % ("a" * 64))):
        (tmp_path / "bin" / name).write_text(text)
        (tmp_path / "bin" / name).chmod(0o755)
    (tmp_path / "console").write_text(console)
    (tmp_path / "log").touch()
    (tmp_path / "settings.env").write_text(
        "LAB_SIZE=lab-3node\nLAB_REGISTRATION=%s\nLAB_WORDS=hypervisor7\n" % mode)
    proc = subprocess.run(
        command or [os.path.join(KUBEVIRT, "build-template.sh"), tmp_path / "settings.env"],
        capture_output=True, text=True, timeout=HANG, check=False,
        env=dict(os.environ, C=str(tmp_path), PHASE=phase, POLL="0.05",
                 PATH="%s:%s" % (tmp_path / "bin", os.environ["PATH"]), **env))
    return proc, (tmp_path / "log").read_text().splitlines()


def steps(log):
    """The log with a stable name in place of the build's own, which has the time."""
    return [re.sub(r"k4all-lab-template-\d{14}", "BUILD", line).replace('"', "") for line in log]


LAST = "delete vm,datavolume,volumesnapshot,secret BUILD"


def test_a_template_replaces_the_one_before_when_it_is_installed(tmp_path):
    proc, log = build(tmp_path, "...\nk4all-lab-template: exit 0\n", LAB_REF="v2.8.0")
    assert proc.returncode == 0, proc.stderr
    assert steps(log) == [
        "secret", "create DataVolume BUILD", "create VirtualMachine BUILD", "delete vm BUILD",
        "create VolumeSnapshot BUILD", "wait volumesnapshot/BUILD",
        "delete volumesnapshot k4all-lab-template", "create VolumeSnapshot k4all-lab-template",
        "wait volumesnapshot/k4all-lab-template", LAST]
    userdata = (tmp_path / "userdata").read_text()
    assert "'v2.8.0'" in userdata
    subprocess.run(["bash", "-n", tmp_path / "userdata"], check=True)
    # the settings go to the VM and nowhere else
    assert "hypervisor7" not in proc.stdout + proc.stderr


@pytest.mark.parametrize("console,phase,env", [
    ("k4all-lab-template: exit 1\n", "Succeeded", {}), ("", "Failed", {}),
    ("", "Running", {"TIMEOUT": "1"})])
def test_a_failed_build_leaves_the_template_as_it_was(tmp_path, console, phase, env):
    proc, log = build(tmp_path, console, phase, **env)
    assert proc.returncode != 0 and "FAIL" in proc.stdout
    assert "delete volumesnapshot k4all-lab-template" not in log
    assert steps(log)[-1] == LAST


def test_a_cluster_that_makes_no_snapshot_keeps_the_template_it_has(tmp_path):
    # no such snapshot class, a full pool
    (tmp_path / "no-snapshot").touch()
    proc, log = build(tmp_path, "k4all-lab-template: exit 0\n")
    assert proc.returncode != 0 and "FAIL" in proc.stdout
    assert "delete volumesnapshot k4all-lab-template" not in log
    assert steps(log)[-1] == LAST


def test_a_template_of_another_registration_mode_is_refused(tmp_path):
    proc, log = build(tmp_path, mode="persistent")
    assert proc.returncode != 0 and "LAB_REGISTRATION=jit" in proc.stderr and log == []


def golden_steps(log):
    return [re.sub(r"k4all-lab-golden-2026(?!122[012]0)\d{10}|k4all-lab-golden-20(?!26)\d{12}", "BUILD", line)
            .replace('"', "") for line in log]


GOLDEN = [os.path.join(KUBEVIRT, "build-golden.sh"), "v2.7.7/lab-3node/ceph-vm", "v2.7.2/lab-3node/ceph-vm"]


@pytest.mark.parametrize("before", [False, True])
def test_golden_disks_replace_the_ones_before_when_all_are_there(tmp_path, before):
    if before:
        # an older one and one that never got ready stay from builds that were killed
        (tmp_path / "golden").write_text("".join("k4all-lab-golden-%s\n" % text for text in (
            "20261220000000 true", "20261221000000 true", "20261222000000 ")))
    proc, log = build(tmp_path, "k4all-lab-golden: exit 0\n", command=GOLDEN, LAB_REF="v2.8.0")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    if before:
        assert "name: k4all-lab-golden-20261221000000" in (tmp_path / "docs").read_text()
    old = "k4all-lab-golden-20261220000000"
    assert golden_steps(log) == [
        "secret", "create DataVolume BUILD", "create VirtualMachine BUILD",
        "create PersistentVolumeClaim BUILD-golden"] + before * ["create PersistentVolumeClaim BUILD-old"] + [
        "delete vm BUILD", "create VolumeSnapshot BUILD", "wait volumesnapshot/BUILD",
        ] + before * ["delete volumesnapshot " + old] + ["delete vm,datavolume,pvc,secret BUILD"]
    # all of them, and the new one is not among them
    deleted = [line for line in (tmp_path / "all").read_text().splitlines()
               if line.startswith("delete volumesnapshot")]
    assert [re.findall(r"golden-(\d+)", line) for line in deleted] == before * [
        ["20261220000000", "20261221000000", "20261222000000"]]
    userdata = (tmp_path / "userdata").read_text()
    subprocess.run(["bash", "-n", tmp_path / "userdata"], check=True)
    assert "lab-golden.sh make %s %s\n" % tuple(GOLDEN[1:]) in userdata and "'v2.8.0'" in userdata


def test_golden_disks_stay_when_one_set_could_not_be_made(tmp_path):
    proc, log = build(tmp_path, "k4all-lab-golden: exit 1\n", command=GOLDEN)
    assert proc.returncode != 0 and "FAIL" in proc.stdout
    assert not [line for line in log if "volumesnapshot" in line.lower()]


@pytest.mark.parametrize("how", ["no-snapshot", "INT", "TERM", "KILL"])
def test_an_interrupted_build_leaves_golden_disks_that_jobs_can_use(tmp_path, how):
    # stopped while the new snapshot is not ready yet: nothing deletes the one
    # before, nor the new one, which may still get ready
    (tmp_path / "golden").write_text("k4all-lab-golden-20261221000000 true\n")
    if how == "no-snapshot":
        (tmp_path / how).touch()
    else:
        (tmp_path / "interrupt").write_text(how)
    proc, log = build(tmp_path, "k4all-lab-golden: exit 0\n", command=GOLDEN)
    assert proc.returncode != 0
    assert "create VolumeSnapshot BUILD" in golden_steps(log)
    assert not [line for line in log if line.startswith("delete") and "volumesnapshot" in line]
    # what a kill -9 leaves is in docs/lab-runner.md
    assert (golden_steps(log)[-1] == "delete vm,datavolume,pvc,secret BUILD") is (how != "KILL")


def test_golden_disks_that_are_not_ready_do_not_hold_the_lab(tmp_path):
    # a disk from such a snapshot never comes, and the VM waits for it for hours
    (tmp_path / "golden").write_text("k4all-lab-golden-20261221000000 false\n")
    proc, log = build(tmp_path, "k4all-lab-golden: exit 0\n", command=GOLDEN)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not [line for line in log if line.endswith('-old"') or line.endswith("-old")]


def test_nothing_else_uses_apt_while_golden_disks_are_built(tmp_path):
    build(tmp_path, command=GOLDEN)
    userdata = (tmp_path / "userdata").read_text()
    assert userdata.index("systemctl disable --now apt-daily.timer") < userdata.index("apt-get update")


@pytest.mark.parametrize("name", ["v2.7.7; reboot", "v2.7.7/lab-3node/ceph-vm-cilium; reboot", "v2.7.7/lab-3node/ceph-vm-x"])
def test_a_golden_set_is_named_in_full(tmp_path, name):
    proc, log = build(tmp_path, command=[GOLDEN[0], name])
    assert proc.returncode != 0 and log == []


def test_golden_disks_with_cilium_have_a_name_of_their_own(tmp_path):
    sets = [GOLDEN[1], GOLDEN[1] + "-cilium"]
    proc, _ = build(tmp_path, "k4all-lab-golden: exit 0\n", command=[GOLDEN[0], *sets])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "lab-golden.sh make %s %s\n" % tuple(sets) in (tmp_path / "userdata").read_text()


def test_the_golden_disks_of_a_job_are_as_large_as_they_were_made():
    [claim] = manifests("golden-disk.yaml")
    with open(GOLDEN[0], encoding="utf-8") as fh:
        [size] = re.findall(r"storage: (\S+)", fh.read())
    assert claim["spec"]["resources"]["requests"]["storage"] == size


# ---------------------------------------------------------------------------
# The refresh of the golden disks
# ---------------------------------------------------------------------------
# $C/pods, vms and places are what the cluster answers; without a file: no answer.
REFRESH_KUBECTL = r"""#!/bin/bash
[ "$1 $2" = "--namespace k4all-lab" ] || exit 1
shift 2
case "$1 $2" in
"get pod") cat "$C/pods" ;;
"get vm,vmi") cat "$C/vms" ;;
"get vm") cat "$C/building" 2>/dev/null; true ;;
"get autoscalingrunnerset") cat "$C/places" ;;
"get volumesnapshot") cat "$C/snapshots" ;;
*) echo "unexpected: $*" >&2; exit 1 ;;
esac
"""
NEXT = ["v2.7.8/lab-3node/ceph-vm", "v2.8.0/lab-3node/ceph-vm"]
WITH_CILIUM = [name + "-cilium" for name in NEXT]
# First those that every release needs, then the others: a build copies what is there.
BUILDS = ["build " + " ".join(NEXT), "build " + " ".join(NEXT + WITH_CILIUM)]
# A build that ended leaves one snapshot, with the sets that it was asked for.
BUILD_GOLDEN = r"""#!/bin/bash
echo "build $*" >>"$C/log"
echo "$TIMEOUT" >>"$C/timeouts"
[ ! -e "$C/build" ] || . "$C/build"
jq -n --arg sets "$*" '{items: [{metadata: {name: "k4all-lab-golden-20261225000000", annotations: {
    "k4all.magesgate.com/lab-golden-sets": $sets}}, status: {readyToUse: true}}]}' >"$C/snapshots"
"""


def snapshot(name, sets=(), ready=True, **metadata):
    return {"metadata": dict({"name": "k4all-lab-golden-" + name, "annotations": {
        "k4all.magesgate.com/lab-golden-sets": " ".join(sets)}}, **metadata), "status": {"readyToUse": ready}}


@pytest.fixture
def idle_lab(tmp_path):
    """A lab with nothing to do, golden disks of older releases, and a build that ends at once."""
    shutil.copytree(KUBEVIRT, tmp_path / "golden")
    (tmp_path / "bin").mkdir()
    (tmp_path / "log").touch()
    for name, text in (("bin/kubectl", REFRESH_KUBECTL),
                       ("bin/curl", '#!/bin/bash\necho "${@: -1}" >"$C/address"\ncat "$C/graph"\n'),
                       ("golden/build-golden.sh", BUILD_GOLDEN)):
        (tmp_path / name).write_text(text)
        (tmp_path / name).chmod(0o755)
    (tmp_path / "graph").write_text(json.dumps({
        "releases": [{"version": "v2.7.8", "minFrom": "v2.7.2"}, {"version": "v2.8.0", "minFrom": "v2.7.8"},
                     {"version": "v2.7.10", "minFrom": "v2.7.2"},
                     {"version": "v2.9.0-rc.1", "minFrom": "v2.8.0"},
                     {"version": "v2.9.0", "minFrom": "v2.8.0", "blocked": True}],
        "clusterPatches": [{"version": "v2.8.1", "imageRelease": "v2.8.0"}]}))
    for name, text in (("pods", ""), ("vms", ""), ("places", "1")):
        (tmp_path / name).write_text(text)
    golden_disks(tmp_path, snapshot("20261221000000", ["v2.7.8/lab-3node/ceph-vm"]))
    return tmp_path


def golden_disks(lab, *snapshots):
    (lab / "snapshots").write_text(json.dumps({"items": snapshots}))


def refresh(lab, **env):
    proc = subprocess.run([lab / "golden" / "refresh-golden.sh"], capture_output=True, text=True, timeout=HANG,
                          check=False, env=dict(os.environ, C=str(lab), PATH="%s:%s" % (
                              lab / "bin", os.environ["PATH"]), **dict({"POLL": "0.05", "WAIT": "60"}, **env)))
    return proc, (lab / "log").read_text().splitlines()


def test_after_a_promotion_the_lab_makes_the_golden_disks_of_the_next_test(idle_lab):
    # the newest release with an image that is not blocked, and its minFrom
    proc, log = refresh(idle_lab)
    assert (proc.returncode, log) == (0, BUILDS), proc.stderr
    assert (idle_lab / "address").read_text() == \
        "https://github.com/gpillon/k4all/releases/latest/download/upgrade-graph.json\n"


def test_the_newest_release_is_the_highest_number_and_not_the_last_word(idle_lab):
    (idle_lab / "graph").write_text(json.dumps({"releases": [
        {"version": "v2.10.0", "minFrom": "v2.9.0"}, {"version": "v2.9.0"}]}))
    assert refresh(idle_lab)[1][0] == "build v2.10.0/lab-3node/ceph-vm v2.9.0/lab-3node/ceph-vm"


@pytest.mark.parametrize("snapshots, builds", [
    ([snapshot("20261221000000", NEXT + WITH_CILIUM)], []),
    # somebody wants more of them
    ([snapshot("20261221000000", NEXT + WITH_CILIUM + ["v2.7.2/lab-3node/ceph-vm"])], []),
    ([], BUILDS),
    ([snapshot("20261221000000", annotations=None)], BUILDS),          # from before this
    ([snapshot("20261221000000", NEXT, ready=False)], BUILDS),
    ([snapshot("20261221000000", NEXT, deletionTimestamp="2026-12-25T00:00:00Z")], BUILDS),
    # the launcher takes the newest one
    ([snapshot("20261222000000", NEXT[:1]), snapshot("20261221000000", NEXT)], BUILDS),
    ([snapshot("20261220000000"), snapshot("20261221000000", (NEXT + WITH_CILIUM)[::-1])], []),
    # a lab from before Cilium, and one whose second build a job stopped yesterday
    ([snapshot("20261221000000", NEXT)], BUILDS[1:]),
    # the first build keeps what is there of the second: each names all that shall stay
    ([snapshot("20261221000000", NEXT[:1] + WITH_CILIUM[:1])],
     ["build " + " ".join(NEXT + WITH_CILIUM[:1]), BUILDS[1]]),
    ([snapshot("20261221000000", WITH_CILIUM)], ["build " + " ".join(NEXT + WITH_CILIUM)]),
])
def test_nothing_is_built_that_is_there(idle_lab, snapshots, builds):
    golden_disks(idle_lab, *snapshots)
    proc, log = refresh(idle_lab)
    assert (proc.returncode, log) == (0, builds), proc.stderr


def test_a_job_that_comes_in_the_second_build_waits_for_nothing_and_loses_nothing(idle_lab):
    golden_disks(idle_lab, snapshot("20261221000000", NEXT))
    (idle_lab / "build").write_text(SLOW % 'echo pod/x >"$C/pods"')
    proc, log = refresh(idle_lab)
    assert (proc.returncode, log) == (0, [BUILDS[1], "stopped", BUILDS[1]]), proc.stdout + proc.stderr
    # and one that comes between the two builds too: both ask whether the lab is idle
    golden_disks(idle_lab)
    (idle_lab / "log").write_text("")
    (idle_lab / "build").write_text('echo pod/x >"$C/pods"')
    proc, log = refresh(idle_lab, WAIT="3")
    assert (proc.returncode, log) == (0, BUILDS[:1]) and "not idle for long enough" in proc.stdout


def test_the_second_build_gets_only_the_time_that_is_left(idle_lab):
    (idle_lab / "build").write_text('rm "$C/build"; sleep 2')
    assert refresh(idle_lab)[1] == BUILDS
    first, second = map(int, (idle_lab / "timeouts").read_text().split())
    assert 58 <= first <= 60 and second <= first - 2


@pytest.mark.parametrize("name, text", [
    ("pods", "pod/k4all-lab-x-runner-y\n"), ("vms", "virtualmachine.kubevirt.io/x\n"),
    ("places", "0"), ("places", ""),
    ("pods", None), ("vms", None), ("places", None)])      # the cluster does not answer
def test_nothing_is_built_while_the_lab_is_not_idle(idle_lab, name, text):
    if text is None:
        (idle_lab / name).unlink()
    else:
        (idle_lab / name).write_text(text)
    proc, log = refresh(idle_lab, WAIT="1")
    # no failure: it looks again tomorrow
    assert (proc.returncode, log) == (0, []) and "not idle for long enough" in proc.stdout


# A build that ends when it is told to, as the real one does, or by itself after a while.
SLOW = """touch "$C/building"; echo virtualmachine.kubevirt.io/golden >"$C/building"
trap 'rm "$C/building"; : >"$C/pods"; echo stopped >>"$C/log"; exit 1' TERM
rm "$C/build"
%s
for _ in $(seq 40); do sleep 0.05; done
rm "$C/building"; : >"$C/pods"; echo done >>"$C/log"
"""


def test_a_job_that_comes_goes_first_and_the_build_starts_again(idle_lab):
    (idle_lab / "build").write_text(SLOW % 'echo pod/x >"$C/pods"')
    proc, log = refresh(idle_lab)
    assert (proc.returncode, log) == (0, [BUILDS[0], "stopped", *BUILDS]), proc.stdout + proc.stderr
    assert "a job came" in proc.stdout


@pytest.mark.parametrize("what", [
    'rm "$C/building"; echo pod/x >"$C/pods"; touch "$C/building"',     # only its snapshot is not ready yet
    'rm "$C/pods"'])                                                    # the cluster does not answer
def test_a_build_that_is_in_nobodys_way_goes_on(idle_lab, what):
    (idle_lab / "build").write_text(SLOW % what)
    proc, log = refresh(idle_lab)
    assert (proc.returncode, log) == (0, [BUILDS[0], "done", BUILDS[1]]), proc.stdout + proc.stderr


def test_a_build_that_fails_is_tried_again_tomorrow_and_not_at_once(idle_lab):
    (idle_lab / "build").write_text("exit 3")
    proc, log = refresh(idle_lab)
    assert (proc.returncode, len(log)) == (3, 1)


@pytest.mark.parametrize("text", ["", "{", "{}", '{"releases": []}'])
def test_a_graph_that_cannot_be_read_builds_nothing(idle_lab, text):
    (idle_lab / "graph").write_text(text)
    proc, log = refresh(idle_lab)
    assert proc.returncode != 0 and log == []


def test_the_cluster_removes_a_build_whose_pod_is_gone(tmp_path):
    proc, _ = build(tmp_path, "k4all-lab-golden: exit 0\n", command=GOLDEN, OWNER_NAME="pod-1", OWNER_UID="uid-1")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    docs = list(yaml.safe_load_all((tmp_path / "docs").read_text().replace(
        "apiVersion: snapshot", "---\napiVersion: snapshot")))
    owners = {doc["kind"]: doc["metadata"].get("ownerReferences") for doc in docs}
    owner = [{"apiVersion": "v1", "kind": "Pod", "name": "pod-1", "uid": "uid-1"}]
    assert owners == {"DataVolume": owner, "VirtualMachine": owner, "PersistentVolumeClaim": owner,
                      "VolumeSnapshot": None}           # what stays
    [made] = [doc for doc in docs if doc["kind"] == "VolumeSnapshot"]
    # the next refresh reads there what it has
    assert made["metadata"]["annotations"] == {
        "k4all.magesgate.com/lab-golden-sets": " ".join(GOLDEN[1:])}


def test_a_build_by_hand_belongs_to_no_pod(tmp_path):
    # the cluster refuses an owner without a name
    proc, _ = build(tmp_path, "k4all-lab-golden: exit 0\n", command=GOLDEN)
    assert proc.returncode == 0 and "ownerReferences" not in (tmp_path / "docs").read_text()


def test_the_refresh_has_its_files_and_the_time_it_takes():
    cron = only("golden-refresh.yaml", "CronJob")["spec"]
    job = cron["jobTemplate"]["spec"]
    pod = job["template"]["spec"]
    [container], [volume] = pod["containers"], pod["volumes"]
    files = {config["name"]: config["files"] for config in manifests("kustomization.yaml")[0]["configMapGenerator"]}
    assert "golden-refresh.yaml" in manifests("kustomization.yaml")[0]["resources"]
    names = files[volume["configMap"]["name"]]
    assert container["command"] == [container["volumeMounts"][0]["mountPath"] + "/refresh-golden.sh"]
    for name in ("refresh-golden.sh", "build-golden.sh"):
        with open(os.path.join(KUBEVIRT, name), encoding="utf-8") as fh:
            text = fh.read()
        assert name in names and set(re.findall(r'"?\$HERE/([\w.-]+)', text)) <= set(names)
    [limit] = re.findall(r"WAIT:-(\d+)", open(os.path.join(KUBEVIRT, "refresh-golden.sh"), encoding="utf-8").read())
    assert int(limit) + 1800 < job["activeDeadlineSeconds"]
    # one at a time, and no second try on the same day
    assert (cron["concurrencyPolicy"], job["backoffLimit"], pod["restartPolicy"]) == ("Forbid", 0, "Never")
    assert container["image"] == only_values()["template"]["spec"]["containers"][0]["image"]
    assert pod["serviceAccountName"] == only("golden-refresh.yaml", "ServiceAccount")["metadata"]["name"]


def test_the_refresh_comes_after_the_promotion_and_makes_what_the_lab_test_starts_from():
    from planner import UPGRADE     # puts release_planner on the path
    from release_planner import lab_gate
    assert UPGRADE
    with open(os.path.join(REPO, ".github", "workflows", "promotion.yaml"), encoding="utf-8") as fh:
        promotion = yaml.safe_load(fh)[True]["schedule"][0]     # and what a later one promotes, on the next day
    cron = only("golden-refresh.yaml", "CronJob")["spec"]
    (minute, hour, *days), (at, promoted, *_) = cron["schedule"].split(), promotion["cron"].split()
    assert cron["timeZone"] == "Etc/UTC" and days == ["*", "*", "*"]
    assert int(hour) * 60 + int(minute) > int(promoted) * 60 + int(at) + 60
    with open(os.path.join(KUBEVIRT, "refresh-golden.sh"), encoding="utf-8") as fh:
        [kinds] = re.findall(r"KINDS:-([\w/ -]+)", fh.read())
    [first] = {"%(size)s/%(workloads)s" % test for test in lab_gate.TESTS.values()}
    # in the order of the tests: every release needs the first one. Three control planes are installed each time
    assert kinds.split() == [first + ("" if cni == lab_gate.CALICO else "-" + cni)
                             for cni in lab_gate.WITH if cni != lab_gate.CONTROLS]


def test_the_refresh_may_read_no_secret_and_change_no_runner():
    granted = {resource: set(rule["verbs"]) for rule in only("golden-refresh.yaml", "Role")["rules"]
               for resource in rule["resources"]}
    assert granted["secrets"] == {"create", "delete"} and granted["pods"] == {"get", "list"}
    assert granted["autoscalingrunnersets"] == {"get", "list"}
    assert not any("*" in verbs or "patch" in verbs or "update" in verbs for verbs in granted.values())


# ---------------------------------------------------------------------------
# ARC through Argo CD
# ---------------------------------------------------------------------------
CHARTS = "ghcr.io/actions/actions-runner-controller-charts"


def applications():
    [controller] = manifests("argocd-controller.yaml")
    [runners] = manifests("argocd-runners.yaml")
    return controller, runners


def test_argo_cd_installs_the_two_charts_of_the_docs():
    with open(os.path.join(REPO, "docs", "lab-runner.md"), encoding="utf-8") as fh:
        docs = fh.read()
    installs = re.findall(r"helm install (\S+) \$CHARTS/(\S+) --version (\S+) \\\n\s+--namespace (\S+)",
                          docs)
    assert "CHARTS=oci://%s\n" % CHARTS in docs and len(installs) == 2
    controller, runners = applications()
    for app, chart in ((controller, controller["spec"]["source"]),
                       (runners, runners["spec"]["sources"][0])):
        assert app["kind"] == "Application" and app["metadata"]["namespace"] == "argocd"
        assert chart["repoURL"] == CHARTS
        assert (chart["helm"]["releaseName"], chart["chart"], chart["targetRevision"],
                app["spec"]["destination"]["namespace"]) in installs
        # a push to the repository changes nothing on the lab's cluster alone
        assert "automated" not in app["spec"]["syncPolicy"]
        # ARC's CRDs do not fit in the annotation of a client-side apply
        assert "ServerSideApply=true" in app["spec"]["syncPolicy"]["syncOptions"]


def test_the_scale_set_has_one_file_of_values():
    [chart, values] = applications()[1]["spec"]["sources"]
    assert values == {"repoURL": "https://github.com/gpillon/k4all", "targetRevision": "main",
                      "ref": "values"}
    [path] = chart["helm"]["valueFiles"]
    assert os.path.samefile(path.replace("$values", REPO),
                            os.path.join(KUBEVIRT, "arc-runners.yaml"))
    assert set(chart["helm"]) == {"releaseName", "valueFiles", "valuesObject"}
    # only what the docs change on the cluster, and nothing that differs
    assert chart["helm"]["valuesObject"] == {"maxRunners": only_values()["maxRunners"]}


def test_a_pause_changes_nothing_but_the_number_of_runners():
    # the labels of a smaller lab are beside it: a pause once dropped them
    with open(os.path.join(REPO, "docs", "lab-runner.md"), encoding="utf-8") as fh:
        patches = [json.loads(text) for text in
                   re.findall(r"application k4all-lab-runners --type json -p \\\n\s+'([^']+)'", fh.read())]
    assert [patch["value"] for [patch] in patches] == [0, 1]
    for [patch] in patches:
        assert patch["op"] == "replace"
        here = applications()[1]
        for key in patch["path"].strip("/").split("/"):
            here = here[int(key) if isinstance(here, list) else key]
        assert here == 1


def test_the_scale_set_names_its_controller():
    # Argo CD renders the chart without the cluster: it cannot look it up
    controller = applications()[0]["spec"]
    assert only_values()["controllerServiceAccount"] == {
        "namespace": controller["destination"]["namespace"],
        "name": controller["source"]["helm"]["releaseName"] + "-gha-rs-controller"}


def test_the_app_secret_is_named_and_never_kept_here():
    name = only_values()["githubConfigSecret"]
    with open(os.path.join(REPO, "docs", "lab-runner.md"), encoding="utf-8") as fh:
        assert "create secret generic %s " % name in fh.read()
    kinds = {doc["kind"] for path in os.listdir(KUBEVIRT) if path.endswith(".yaml")
             for doc in manifests(path) if doc and "kind" in doc}
    assert "Secret" not in kinds and "Application" in kinds
