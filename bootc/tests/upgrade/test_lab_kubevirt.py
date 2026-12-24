"""The lab runner on a Kubernetes cluster: the launcher that ARC starts for
each job, and the manifests of bootc/tests/lab/runner/kubevirt."""

import ipaddress
import json
import os
import re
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
# The last one stays.
KUBECTL = r"""#!/bin/bash
# With --request-timeout the real one forgets that it runs in a pod.
[[ "$*" != *--request-timeout* ]] || { echo "localhost:8080 was refused" >&2; exit 1; }
echo "$*" >>"$C/calls"
case "$1 $2" in
"create -f")
    cat >"$C/created.yaml"
    [ ! -e "$C/refuse" ] || { echo "admission webhook denied it" >&2; exit 1; }
    touch "$C/vm" "$C/disk" ;;
"get volumesnapshot")
    if [ "$3 $4" = "-l app.kubernetes.io/name=k4all-lab-golden" ]; then
        [ ! -e "$C/no-list" ] || { echo "Forbidden" >&2; exit 1; }
        cat "$C/golden" 2>/dev/null; exit 0
    fi
    [ -e "$C/template" ] || { echo "not found" >&2; exit 1; }
    cat "$C/template" ;;
"get vm")
    case "$(head -1 "$C/phases")" in
        down) sed -i 1d "$C/phases"; echo "etcdserver: request timed out" >&2; exit 1 ;;
        vm-gone) ;;
        vm-*) echo Halted ;;
        *) echo Once ;;
    esac ;;
"get vmi")
    PHASE=$(head -1 "$C/phases")
    [ "$(wc -l <"$C/phases")" = 1 ] || sed -i 1d "$C/phases"
    case "$PHASE" in
        down) echo "etcdserver: request timed out" >&2; exit 1 ;;
        gone) ;;
        again) echo "uid-2/Scheduling" ;;
        *) echo "uid-1/$PHASE" ;;
    esac ;;
"delete vm,pvc")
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
    assert {"self-hosted", "k4all-lab", *sizes} == set(values["scaleSetLabels"])
    assert (values["minRunners"], values["maxRunners"]) == (0, 1)


def test_arc_starts_the_launcher_of_this_folder():
    spec = only_values()["template"]["spec"]
    [runner] = spec["containers"]
    # ARC gives the config to the container of this name and reads its exit code
    assert runner["name"] == "runner" and "@sha256:" in runner["image"]
    [volume] = spec["volumes"]
    [generated] = manifests("kustomization.yaml")[0]["configMapGenerator"]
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


def test_a_golden_set_is_named_in_full(tmp_path):
    proc, log = build(tmp_path, command=[GOLDEN[0], "v2.7.7; reboot"])
    assert proc.returncode != 0 and log == []


def test_the_golden_disks_of_a_job_are_as_large_as_they_were_made():
    [claim] = manifests("golden-disk.yaml")
    with open(GOLDEN[0], encoding="utf-8") as fh:
        [size] = re.findall(r"storage: (\S+)", fh.read())
    assert claim["spec"]["resources"]["requests"]["storage"] == size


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
