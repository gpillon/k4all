"""The lab runner on a Kubernetes cluster: the launcher that ARC starts for
each job, and the manifests of bootc/tests/lab/runner/kubevirt."""

import ipaddress
import os
import re
import signal
import subprocess
import time

import pytest
import yaml

from conftest import REPO

RECIPE = os.path.join(REPO, "bootc", "tests", "lab", "runner")
KUBEVIRT = os.path.join(RECIPE, "kubevirt")
POD = "k4all-lab-x2k9p-runner-7tq4z"
UID = "1f0c5a9e-0000-4000-8000-000000000001"
VM = POD + "-1f0c5"

# A cluster of one namespace: objects are files, and the VM's phases come one
# by one from $C/phases ("gone": somebody deleted the VM, "down": the API does
# not answer). The last one stays.
KUBECTL = r"""#!/bin/bash
while [[ "$1" == --* ]]; do shift; done
echo "$*" >>"$C/calls"
case "$1 $2" in
"create -f")
    cat >"$C/created.yaml"
    [ ! -e "$C/refuse" ] || { echo "admission webhook denied it" >&2; exit 1; }
    touch "$C/vm" "$C/disk" ;;
"get volumesnapshot")
    [ -e "$C/template" ] || { echo "not found" >&2; exit 1; }
    cat "$C/template" ;;
"get vmi")
    PHASE=$(head -1 "$C/phases")
    [ "$(wc -l <"$C/phases")" = 1 ] || sed -i 1d "$C/phases"
    case "$PHASE" in
        down) echo "etcdserver: request timed out" >&2; exit 1 ;;
        gone) ;;
        *) echo "vm/$PHASE" ;;
    esac ;;
"delete vmi,pvc")
    [ "$3" = "$(cat "$C/name")" ] && rm -f "$C/vm" "$C/disk" ;;
*) echo "unexpected: $*" >&2; exit 1 ;;
esac
"""


@pytest.fixture
def cluster(tmp_path):
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "kubectl").write_text(KUBECTL)
    (tmp_path / "bin" / "kubectl").chmod(0o755)
    (tmp_path / "name").write_text(VM)
    (tmp_path / "template").write_text(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    return tmp_path


def launch(cluster, *phases, **env):
    (cluster / "phases").write_text("\n".join(phases) + "\n")
    return subprocess.Popen(
        [os.path.join(KUBEVIRT, "launcher.sh")], text=True,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True,
        env=dict(os.environ, C=str(cluster), PATH="%s:%s" % (cluster / "bin", os.environ["PATH"]),
                 POD_NAME=POD, POD_UID=UID, VM_YAML=os.path.join(KUBEVIRT, "vm.yaml"),
                 ACTIONS_RUNNER_INPUT_JITCONFIG="SjFU", **dict({"POLL": "0.05"}, **env)))


def left(cluster):
    return sorted(name for name in ("vm", "disk") if (cluster / name).exists())


def created(cluster):
    docs = yaml.safe_load_all((cluster / "created.yaml").read_text())
    return {doc["kind"]: doc for doc in docs}


def test_a_job_gets_a_vm_with_a_new_disk_and_nothing_of_it_stays(cluster):
    proc = launch(cluster, "", "Pending", "Scheduled", "Running", "Running", "Succeeded")
    out, _ = proc.communicate(timeout=20)
    assert proc.returncode == 0, out
    assert left(cluster) == []
    assert "SjFU" not in out + (cluster / "created.yaml").read_text()
    made = created(cluster)
    assert set(made) == {"PersistentVolumeClaim", "VirtualMachineInstance"}
    disk, vm = made["PersistentVolumeClaim"], made["VirtualMachineInstance"]
    assert disk["spec"]["dataSource"] == {
        "apiGroup": "snapshot.storage.k8s.io", "kind": "VolumeSnapshot",
        "name": "k4all-lab-template"}
    volumes = {volume["name"]: volume for volume in vm["spec"]["volumes"]}
    assert volumes["root"]["persistentVolumeClaim"]["claimName"] == disk["metadata"]["name"] == VM
    # ARC names the Secret of the one-job config like the pod
    assert volumes["jit"]["secret"]["secretName"] == POD


def test_the_cluster_removes_the_vm_and_the_disk_of_a_launcher_that_was_killed(cluster):
    proc = launch(cluster, "Running")
    wait_for(cluster / "vm")
    os.killpg(proc.pid, signal.SIGKILL)
    proc.wait()
    assert left(cluster) == ["disk", "vm"]      # it could do nothing itself
    for made in created(cluster).values():
        assert made["metadata"]["ownerReferences"] == [
            {"apiVersion": "v1", "kind": "Pod", "name": POD, "uid": UID}]


def wait_for(path):
    end = time.time() + 10
    while not path.exists():
        assert time.time() < end, "no %s" % path.name
        time.sleep(0.02)


@pytest.mark.parametrize("phase", ["Scheduling", "Running", "down"])
def test_a_cancelled_job_ends_the_vm_at_once(cluster, phase):
    proc = launch(cluster, phase, POLL="60")
    wait_for(cluster / "vm")
    time.sleep(0.3)
    proc.send_signal(signal.SIGTERM)            # ARC deletes the pod
    out, _ = proc.communicate(timeout=10)
    assert proc.returncode != 0
    assert left(cluster) == [], out


@pytest.mark.parametrize("phases", [["Failed"], ["Scheduled", "Failed"], ["Pending", "gone"],
                                    ["Scheduling"]])
def test_a_vm_that_never_ran_is_a_failure(cluster, phases):
    # ARC may try again: no job can have reached it
    proc = launch(cluster, *phases, START_TIMEOUT="1")
    out, _ = proc.communicate(timeout=20)
    assert proc.returncode != 0
    assert "FAIL" in out and left(cluster) == []


@pytest.mark.parametrize("end", ["Succeeded", "Failed", "gone"])
def test_a_vm_that_ran_is_never_started_again(cluster, end):
    # A refused job switches the VM off, maybe before ARC knows that it had a
    # job. Any other exit code makes ARC start this launcher again.
    proc = launch(cluster, "Scheduled", "Running", end)
    out, _ = proc.communicate(timeout=20)
    assert proc.returncode == 0, out
    assert left(cluster) == []
    assert (cluster / "calls").read_text().count("create -f") == 1


def test_a_vm_that_never_ends_is_ended(cluster):
    proc = launch(cluster, "Running", RUN_TIMEOUT="1")
    out, _ = proc.communicate(timeout=20)
    assert proc.returncode == 0
    assert "FAIL" in out and left(cluster) == []


def test_an_api_that_does_not_answer_ends_no_job(cluster):
    proc = launch(cluster, "Running", "down", "down", "Running", "Succeeded")
    out, _ = proc.communicate(timeout=20)
    assert proc.returncode == 0, out
    assert (cluster / "phases").read_text().strip() == "Succeeded"


def test_no_vm_without_a_template_and_half_a_vm_is_removed(cluster):
    (cluster / "refuse").touch()
    (cluster / "disk").touch()                  # the first of the two objects was made
    out, _ = (proc := launch(cluster, "Running")).communicate(timeout=20)
    assert proc.returncode != 0 and "admission webhook" in out and left(cluster) == []
    (cluster / "template").unlink()
    (cluster / "created.yaml").unlink()
    out, _ = (proc := launch(cluster, "Running")).communicate(timeout=20)
    assert proc.returncode != 0 and "k4all-lab-template" in out
    assert not (cluster / "created.yaml").exists()


@pytest.mark.parametrize("days,old", [(1, False), (54, False), (56, True)])
def test_the_launcher_says_when_the_template_gets_too_old(cluster, days, old):
    (cluster / "template").write_text(
        time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - days * 86400 - 60)))
    out, _ = (proc := launch(cluster, "Running", "Succeeded")).communicate(timeout=20)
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


def only_values():
    [values] = manifests("arc-runners.yaml")
    return values


VMS = ("vm.yaml", "template-vm.yaml")


def test_every_lab_job_finds_this_lab_and_one_at_a_time():
    values = only_values()
    with open(os.path.join(REPO, ".github", "workflows", "lab.yaml"), encoding="utf-8") as fh:
        wants = yaml.safe_load(fh)["jobs"]["smoke"]["runs-on"]
    assert set(wants) | {"lab-3node", "lab-2node"} == set(values["scaleSetLabels"])
    assert (values["minRunners"], values["maxRunners"]) == (0, 1)


def test_arc_starts_the_launcher_of_this_folder():
    spec = only_values()["template"]["spec"]
    [runner] = spec["containers"]
    # ARC gives the config to the container of this name and reads its exit code
    assert runner["name"] == "runner" and "@sha256:" in runner["image"]
    [volume] = spec["volumes"]
    [generated] = manifests("kustomization.yaml")[0]["configMapGenerator"]
    assert volume["configMap"]["name"] == generated["name"]
    assert generated["files"] == ["launcher.sh", "vm.yaml"]
    [mount] = runner["volumeMounts"]
    assert runner["command"] == [mount["mountPath"] + "/launcher.sh"]
    assert spec["serviceAccountName"] == only("rbac.yaml", "ServiceAccount")["metadata"]["name"]


def test_the_launcher_may_read_no_secret():
    granted = {resource: set(rule["verbs"]) for rule in only("rbac.yaml", "Role")["rules"]
               for resource in rule["resources"]}
    assert granted == {"virtualmachineinstances": {"create", "get", "delete"},
                       "persistentvolumeclaims": {"create", "get", "delete"},
                       "volumesnapshots": {"get"}}


@pytest.mark.parametrize("name", VMS)
def test_the_vms_are_behind_the_network_policy_and_get_no_token(name):
    vm = only(name, "VirtualMachineInstance")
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


def test_the_vm_of_a_job_fits_its_template():
    job, template = (only(name, "VirtualMachineInstance")["spec"] for name in VMS)
    for key in ("cpu", "memory"):
        assert job["domain"][key] == template["domain"][key]
    # Ubuntu ties its network settings to the first boot's MAC
    macs = [spec["domain"]["devices"]["interfaces"][0]["macAddress"] for spec in (job, template)]
    assert macs[0] == macs[1]
    assert only("vm.yaml", "PersistentVolumeClaim")["spec"]["resources"] \
        == only("template-vm.yaml", "DataVolume")["spec"]["storage"]["resources"]


def test_the_vm_mounts_the_disk_that_the_launcher_attaches():
    [label] = [volume["secret"]["volumeLabel"]
               for volume in only("vm.yaml", "VirtualMachineInstance")["spec"]["volumes"]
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
"create -f") cat >"$C/doc"; sed -n 's/^kind: /create /p' "$C/doc" >>"$C/log" ;;
"get vmi") echo "$PHASE" ;;
"logs -l") cat "$C/console" ;;
"delete "*|"wait "*) echo "$1 $2" >>"$C/log" ;;
*) echo "unexpected: $*" >&2; exit 1 ;;
esac
"""


def build(tmp_path, console="", phase="Succeeded", mode="jit", **env):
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
        [os.path.join(KUBEVIRT, "build-template.sh"), tmp_path / "settings.env"],
        capture_output=True, text=True, timeout=30, check=False,
        env=dict(os.environ, C=str(tmp_path), PHASE=phase, POLL="0.05",
                 PATH="%s:%s" % (tmp_path / "bin", os.environ["PATH"]), **env))
    return proc, (tmp_path / "log").read_text().splitlines()


def test_a_template_replaces_the_one_before_when_it_is_installed(tmp_path):
    proc, log = build(tmp_path, "...\nk4all-lab-template: exit 0\n", LAB_REF="v2.8.0")
    assert proc.returncode == 0, proc.stderr
    assert log == ["secret", "create DataVolume", "create VirtualMachineInstance", "delete vmi",
                   "delete volumesnapshot", "create VolumeSnapshot",
                   "wait volumesnapshot/k4all-lab-template", "delete vmi,datavolume,secret"]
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
    assert "delete volumesnapshot" not in log
    assert log[-1] == "delete vmi,datavolume,secret"


def test_a_template_of_another_registration_mode_is_refused(tmp_path):
    proc, log = build(tmp_path, mode="persistent")
    assert proc.returncode != 0 and "LAB_REGISTRATION=jit" in proc.stderr and log == []
