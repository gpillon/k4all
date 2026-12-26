"""A pod that failed for good ends the wait for the cluster (node-checks.py settled and
those who ask it), and no other failed pod does, offline. The pods are those of the lab
run 51893845161, a hop that went well and then waited an hour for one that can never run."""

import copy
import datetime
import json
import os
import shutil
import subprocess

import pytest

import test_lab_cluster as cluster
import test_lab_sync as sync_tests
import test_lab_workloads as workloads
from conftest import HANG
from test_lab_cluster import CONTROL, TESTS, lab  # noqa: F401 (a fixture)
from test_vm_test import evidence, node_checks

with open(os.path.join(os.path.dirname(__file__), "data", "lab-hop-pods-51893845161.json"), encoding="utf-8") as _fh:
    REAL = json.load(_fh)
GUEST = "9cb782b4-41d8-4d62-9b58-9ec509bdb866"
REFUSED = "k4all-lab-guest/virt-launcher-guest-js4p9"
# When the first node check began to wait: the pod had failed at 04:56:22.
WAIT_BEGAN = "2026-12-26T05:23:09Z"
WAITS, NEVER = 1, 3


def seconds(text):
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def real(*added, **changes):
    """The pods of that run, with more, and with the refused one changed."""
    pods = copy.deepcopy(REAL["items"])
    [pod] = [p for p in pods if p["metadata"]["name"] == "virt-launcher-guest-js4p9"]
    pod["metadata"].update(changes.pop("metadata", {}))
    pod["status"].update(changes)
    return pods + list(added)


def settled(tmp_path, monkeypatch, pods, now=WAIT_BEGAN, **states):
    components = copy.deepcopy(REAL["components"])
    components.update({name: {"state": state} for name, state in states.items()})
    (tmp_path / "releasemanifest.json").write_text(json.dumps(
        {"spec": {"components": dict.fromkeys(components, {})}, "status": {"components": components}}))
    (tmp_path / "pods.json").write_text(json.dumps({"items": pods}))
    monkeypatch.setattr("time.time", lambda: seconds(now))
    return node_checks.main(["settled", str(tmp_path)])


def said_of_pods(tmp_path, pods, capsys):
    (tmp_path / "pods.json").write_text(json.dumps({"items": pods}))
    capsys.readouterr()
    node_checks.check_pods(node_checks.Report(), str(tmp_path))
    return [line for line in capsys.readouterr().out.splitlines() if line.split()[1] == "pods"]


def failed(name="p", owner=None, at="2026-12-26T04:50:00Z", **status):
    """A pod that failed long ago. OWNER: (kind, uid)"""
    owners = [{"kind": owner[0], "name": "o", "uid": owner[1], "controller": True}] if owner else []
    return {"metadata": {"namespace": "x", "name": name, "ownerReferences": owners}, "spec": {"nodeName": "w"},
            "status": dict({"phase": "Failed", "reason": "UnexpectedAdmissionError", "startTime": at,
                            "message": "Pod was rejected: no room"}, **status)}


def runs(name, owner, **changes):
    pod = failed(name, owner)
    pod["status"] = dict({"phase": "Running", "containerStatuses": [{"ready": True}]}, **changes)
    return pod


def ends(pod):
    """It is being deleted, and runs until its grace period is over."""
    pod["metadata"]["deletionTimestamp"] = "2026-12-26T05:23:30Z"
    return pod


# ---------------------------------------------------------------------------
# The real run
# ---------------------------------------------------------------------------
def test_the_pod_that_a_node_refused_in_the_known_race_is_not_waited_for_and_not_red(tmp_path, monkeypatch, capsys):
    """k4all-operator #205: that rule comes first, and what it lets go never gets to this one."""
    assert settled(tmp_path, monkeypatch, real()) == 0
    said = said_of_pods(tmp_path, real(), capsys)
    assert [line.split()[0] for line in said] == ["PASS", "WARN"] and REFUSED in said[1]


SENTENCE = ("the pod k4all-lab-guest/virt-launcher-guest-js4p9 failed on 2026-12-26 at 04:56:22 UTC on the node "
            "kube-bootstrap-vnbsh, before it ran, and will never run: its virtual machine runs in another pod, and "
            "nothing starts this one again. The reason it gives: UnexpectedAdmissionError, Pod was "
            "rejected: Allocate failed due to no healthy devices present; cannot allocate unhealthy devices "
            "devices.kubevirt.io/tun, which is unexpected")


def test_that_night_the_wait_would_have_ended_at_its_first_look(tmp_path, monkeypatch, capsys):
    # the rule for the known race did not exist yet
    monkeypatch.setattr(node_checks, "refused_launchers", lambda pods: {})
    assert settled(tmp_path, monkeypatch, real()) == NEVER
    assert capsys.readouterr().out == "not waiting any longer: %s\n" % SENTENCE
    [line] = said_of_pods(tmp_path, real(), capsys)
    assert line == "FAIL pods               not Running and ready: %s Failed 0/0; %s" % (REFUSED, SENTENCE)


@pytest.mark.parametrize("changes", [
    {"reason": "OutOfcpu"},                                         # refused for another reason
    {"containerStatuses": [{"ready": False}]},                      # it ran
    {"metadata": {"labels": {"kubevirt.io": "virt-launcher", "kubevirt.io/created-by": GUEST}}},    # no migration's
])
def test_any_other_pod_of_a_guest_that_runs_elsewhere_ends_the_wait(tmp_path, monkeypatch, changes):
    assert settled(tmp_path, monkeypatch, real(**changes)) == NEVER


@pytest.mark.parametrize("later, code", [
    (299, WAITS), (300, NEVER),
    (-7200, WAITS)])        # the clock of its node is ahead: nobody knows how long ago that was
def test_a_pod_must_have_failed_for_five_minutes(tmp_path, monkeypatch, later, code):
    now = datetime.datetime.fromtimestamp(seconds("2026-12-26T04:56:22Z") + later, datetime.timezone.utc)
    assert settled(tmp_path, monkeypatch, real(reason="OutOfcpu"), now.isoformat()) == code


# ---------------------------------------------------------------------------
# A pod that nothing owns
# ---------------------------------------------------------------------------
ENDED = {"reason": None, "message": None, "containerStatuses": [
    {"name": "main", "ready": False, "state": {"terminated": {
        "reason": "Error", "exitCode": 7, "finishedAt": "2026-12-26T04:52:00Z"}}}]}


@pytest.mark.parametrize("status, text", [
    ({}, "failed on 2026-12-26 at 04:50:00 UTC on the node w, before it ran, and will never run: nothing owns it, so "
         "nothing makes another one. The reason it gives: UnexpectedAdmissionError, Pod was rejected: no room"),
    # the time is the last one that the pod knows
    (ENDED, "failed on 2026-12-26 at 04:52:00 UTC on the node w, and will never run again: nothing owns it, so "
            "nothing makes another one. The reason it gives: main ended with Error, exit code 7"),
    # one of two ended well
    (dict(ENDED, containerStatuses=[{"name": "side", "ready": False, "state": {"terminated": {
        "reason": "Completed", "exitCode": 0, "finishedAt": "2026-12-26T04:51:00Z"}}}] + ENDED["containerStatuses"]),
     "at 04:52:00 UTC on the node w, and will never run again: nothing owns it, so nothing makes another one. The "
     "reason it gives: main ended with Error, exit code 7"),
    # an init container ended it, and the container never began
    ({"reason": None, "message": None, "initContainerStatuses": ENDED["containerStatuses"],
      "containerStatuses": [{"name": "late", "ready": False, "state": {"waiting": {"reason": "PodInitializing"}}}]},
     "at 04:52:00 UTC on the node w, and will never run again: nothing owns it, so nothing makes another one. The "
     "reason it gives: main ended with Error, exit code 7"),
    ({"conditions": [{"type": "Ready", "status": "False", "lastTransitionTime": "2026-12-26T04:51:00Z"}],
      "reason": "Evicted", "message": "The node was low\n on memory. "},
     "at 04:51:00 UTC on the node w, before it ran, and will never run: nothing owns it, so nothing makes another "
     "one. The reason it gives: Evicted, The node was low on memory."),
    ({"reason": None, "message": None}, "The reason it gives: none"),
])
def test_a_failed_pod_that_nothing_owns_ends_the_wait(tmp_path, monkeypatch, capsys, status, text):
    pods = real(failed(**status))
    assert settled(tmp_path, monkeypatch, pods) == NEVER
    out = capsys.readouterr().out
    assert out.startswith("not waiting any longer: the pod x/p ") and out.rstrip("\n").endswith(text), out
    [line, _] = said_of_pods(tmp_path, pods, capsys)
    assert line.startswith("FAIL") and line.endswith(text)


def test_a_long_reason_is_cut(tmp_path, monkeypatch, capsys):
    assert settled(tmp_path, monkeypatch, real(failed(message="no room " * 100))) == NEVER
    out = capsys.readouterr().out
    assert len(out) < 600 and out.endswith("...\n")


def test_each_pod_that_failed_for_good_is_named(tmp_path, monkeypatch, capsys):
    assert settled(tmp_path, monkeypatch, real(failed("one"), failed("two"))) == NEVER
    out = capsys.readouterr().out
    assert "the pod x/one failed" in out and "; the pod x/two failed" in out and out.count("\n") == 1


def test_a_pod_that_failed_for_good_holds_nothing_by_its_old_address(tmp_path, monkeypatch):
    # an address of CRI-O's bridge is a wait of its own
    assert settled(tmp_path, monkeypatch, real(failed(podIP="10.85.0.4"))) == NEVER


# ---------------------------------------------------------------------------
# What may still come
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("more, states", [
    ([runs("slow", None, containerStatuses=[{"ready": False}])], {}),
    ([failed("new", at="2026-12-26T05:22:00Z")], {}),       # this one failed a minute ago
    ([runs("early", None, podIP="10.85.0.4")], {}),         # it gets another address
    ([], {"cilium": "Upgrading"}),
])
def test_what_else_the_cluster_waits_for_has_its_time(tmp_path, monkeypatch, capsys, more, states):
    """Else the checks would call red what is only not ready yet."""
    assert settled(tmp_path, monkeypatch, real(failed(), *more), **states) == WAITS
    assert capsys.readouterr().out.startswith("waiting for: ")


SET, JOB, VMI = ("ReplicaSet", "r"), ("Job", "j"), "VirtualMachineInstance"
PULL = [{"ready": False, "state": {"waiting": {"reason": "ImagePullBackOff"}}}]
CRASH = [{"ready": False, "state": {"waiting": {"reason": "CrashLoopBackOff"}},
          "lastState": {"terminated": {"finishedAt": "2026-12-26T04:52:00Z"}}}]
DISK = [{"type": "PodScheduled", "status": "False", "reason": "Unschedulable",
         "lastTransitionTime": "2026-12-26T04:50:00Z"}]


@pytest.mark.parametrize("pods", [
    # its owner replaces it, or did
    [failed(owner=SET), runs("other", SET)],
    [failed(owner=("DaemonSet", "d")), runs("other-node", ("DaemonSet", "d"))],
    [failed(owner=JOB, **ENDED), runs("retry", JOB)],
    [failed(owner=SET)],
    [failed(owner=("DaemonSet", "d"))],
    [failed(owner=("StatefulSet", "s"))],
    [failed(owner=JOB, **ENDED)],
    [failed(owner=("Node", "n"))],                                      # a static pod
    [failed(owner=("CephCluster", "c"))],                               # who knows
    [dict(failed(), metadata={"namespace": "x", "name": "p", "ownerReferences": [{"kind": "A"}, {"kind": "B"}]})],
    # KubeVirt starts the guest again: a new pod of a new instance, or none yet
    [failed(owner=(VMI, "old")), runs("again", (VMI, "new"))],
    [failed(owner=(VMI, "old"))],
    [failed(owner=(VMI, "old")), runs("again", (VMI, "old"), containerStatuses=[{"ready": False}])],
    [failed(owner=(VMI, "old")), runs("again", (VMI, "old"), containerStatuses=None)],
    [failed(owner=(VMI, "old")), runs("again", (VMI, "old"), phase="Succeeded")],
    # the guest is being stopped, or started again: the failed pod goes with its instance
    [failed(owner=(VMI, "old")), ends(runs("stops", (VMI, "old")))],
    # a pod of a finished Job
    [failed(owner=JOB), runs("done", JOB, phase="Succeeded", containerStatuses=[{"ready": False}])],
    # evicted, with a healthy one in its place
    [failed(owner=SET, reason="Evicted"), runs("healthy", SET)],
    [failed(owner=(VMI, "v"), reason="Evicted"), runs("healthy", (VMI, "v"))],
    # only slow
    [runs("pull", None, phase="Pending", containerStatuses=PULL, startTime="2026-12-26T04:50:00Z")],
    [runs("crash", None, containerStatuses=CRASH, startTime="2026-12-26T04:50:00Z")],
    [runs("disk", None, phase="Pending", containerStatuses=None, conditions=DISK)],
    [failed(phase="Unknown")],                                          # its node does not answer
    # nobody can say
    [dict(failed(), metadata={"namespace": "x", "name": "p", "deletionTimestamp": "2026-12-26T05:23:00Z"})],
    [failed(at=None)],
    [failed(at="yesterday")],
])
def test_the_wait_for_any_other_pod_goes_on_as_ever(tmp_path, monkeypatch, capsys, pods):
    pods = real(*pods)
    assert settled(tmp_path, monkeypatch, pods) == WAITS
    assert capsys.readouterr().out.startswith("waiting for: x/")
    # and what the check says at the end of the wait is what it always said
    line = said_of_pods(tmp_path, pods, capsys)[0]
    assert line.startswith("FAIL") and "never" not in line and ";" not in line


# ---------------------------------------------------------------------------
# Those who wait
# ---------------------------------------------------------------------------
# The clock of these scripts goes on by their own sleep only.
CLOCK = """
slept() { awk '{ s += $1 } END { print s + 0 }' "$C/slept"; }
sleep() { echo "$1" >>"$C/slept"; }
date() { if [ "$*" = +%s ]; then echo $((1000 + $(slept))); else command date "$@"; fi; }
"""
# The pod failed when the wait began, by the clock of the one who judges.
SSH = r"""#!/bin/bash
[ -t 0 ] || cat >/dev/null      # as the real one: else who pipes into it can die of SIGPIPE
case "$*" in
*boot_id*) echo boot-0 ;;
*"k4all-upgrade plan"*) echo '10.0.0.1 - - [x] "GET /upgrade-graph.json HTTP/1.1" 200 -' >>"$C/server.log" ;;
*"get releasemanifest"*) cat "$C/evidence/releasemanifest.json" ;;
*"get pods"*) sed "s/@FAILED@/$(command date -u -d "$(slept) seconds ago" +%FT%TZ)/" "$C/evidence/pods.json" ;;
esac
"""


def node_check(tmp_path, pod):
    """after-install.sh, as each node of the lab and the VM test run it, on a node where all is
    well but POD: what it said, how long it waited, and its checks."""
    d, graph = evidence(tmp_path)
    for name in ("after-install.sh", "node-checks.py"):
        shutil.copy(os.path.join(TESTS, "vm", name), tmp_path)
    pods = json.loads((d / "pods.json").read_text())
    (d / "pods.json").write_text(json.dumps({"items": pods["items"] + [pod]}))
    for name, text in (("vm-ssh.sh", SSH), ("clock", CLOCK), ("collect.sh", """#!/bin/bash
cp "$C/evidence"/* "$1/"; "$C/vm-ssh.sh" get pods >"$1/pods.json"
""")):
        (tmp_path / name).write_text(text)
        (tmp_path / name).chmod(0o755)
    for name in ("slept", "server.log"):
        (tmp_path / name).touch()
    proc = subprocess.run(
        [tmp_path / "after-install.sh"], capture_output=True, text=True, check=False, timeout=HANG,
        env=dict(os.environ, C=str(tmp_path), BASH_ENV=str(tmp_path / "clock"), SSH_HOST="10.0.0.1", VM_JOB="fresh",
                 VM_CANDIDATE="v2.7.3", VM_GRAPH=str(graph), GRAPH_SERVER_LOG=str(tmp_path / "server.log"),
                 EVIDENCE_DIR=str(tmp_path / "out")))
    checks = (tmp_path / "out" / "checks.txt").read_text().splitlines()
    return proc, sum(int(s) for s in (tmp_path / "slept").read_text().split()), checks


def test_a_node_check_is_red_after_five_minutes_and_not_after_its_limit(tmp_path):
    proc, waited, checks = node_check(tmp_path, failed(at="@FAILED@"))
    assert proc.returncode == 1 and 300 <= waited <= 320, (waited, proc.stdout + proc.stderr)
    assert "not waiting any longer: the pod x/p failed on 20" in proc.stdout
    assert "collecting the evidence" in proc.stdout and "not settled within" not in proc.stdout
    [red] = [line for line in checks if line.startswith("FAIL pods")]
    assert "the pod x/p failed on 20" in red and "will never run" in red


def test_a_node_check_does_not_wait_when_all_is_well(tmp_path):
    proc, waited, checks = node_check(tmp_path, runs("p", None))
    assert waited == 0 and "settled: every component final, every pod ready" in proc.stdout, proc.stdout
    assert not [line for line in checks if line.startswith("FAIL pods")]


def test_a_node_check_waits_to_its_limit_for_a_pod_that_may_be_replaced(tmp_path):
    proc, waited, checks = node_check(tmp_path, failed(at="@FAILED@", owner=SET))
    assert proc.returncode == 1 and waited == 1800
    assert "not settled within 1800s" in proc.stdout and "not waiting any longer" not in proc.stdout
    assert [line for line in checks if line.startswith("FAIL pods")] == [
        "FAIL pods               not Running and ready: x/p Failed 0/0"]


def has_pods(lab, *pods):  # noqa: F811
    """The fake cluster of the lab has these, and once those of first-pods.json before."""
    (lab / "more-pods.json").write_text(json.dumps({"items": list(pods)}))
    operator = lab / "operator"
    text = operator.read_text()
    assert text.count("answer = None\n") == 1
    operator.write_text(text.replace("answer = None\n", 'answer = None\nif "get pods" in args:\n'
                                     '    first, now = (os.path.join(C, name + "-pods.json") for name in ("first", "more"))\n'
                                     '    print(open(first if os.path.exists(first) else now).read())\n'
                                     '    if os.path.exists(first): os.remove(first)\n    sys.exit()\n'))


def test_a_hop_does_not_begin_on_such_a_cluster(lab):  # noqa: F811
    has_pods(lab, failed())
    proc = cluster.hop(lab, START_TIMEOUT="1800")
    assert proc.returncode == 1, proc.stdout + proc.stderr
    [failure] = cluster.result(lab)["failures"]
    assert failure.startswith("cluster: FAIL can-start") and "the pod x/p failed on 2026-12-26 at 04:50:00 UTC" in failure
    assert not [c for c in cluster.calls(lab, "ssh") if "targetRelease" in c]
    assert (lab / "out" / "evidence" / "control").is_dir()


def test_a_hop_waits_for_a_pod_that_may_be_replaced(lab):  # noqa: F811
    has_pods(lab, failed(owner=SET))
    assert cluster.hop(lab, START_TIMEOUT="3").returncode == 1
    [failure] = cluster.result(lab)["failures"]
    assert failure.startswith("cluster: FAIL can-start") and "waiting for: x/p Failed 0/0" in failure


def test_a_hop_begins_when_the_pod_is_replaced(lab):  # noqa: F811
    has_pods(lab, runs("p", SET))
    (lab / "first-pods.json").write_text(json.dumps({"items": [failed(owner=SET)]}))
    proc = cluster.hop(lab, START_TIMEOUT="1800")
    assert "waiting for: x/p Failed 0/0" in proc.stdout and not (lab / "first-pods.json").exists()
    assert [c for c in cluster.calls(lab, "ssh") if "targetRelease" in c], proc.stdout + proc.stderr


world = sync_tests.world


@pytest.mark.parametrize("name, red, synced", [("pods-before.json", "can-start", 0), ("pods.json", "pods", 1)])
def test_a_sync_does_not_wait_for_it_before_or_after(world, name, red, synced):  # noqa: F811
    facts = json.loads((world / name).read_text())
    facts["items"].append(failed())
    (world / name).write_text(json.dumps(facts))
    if red == "pods":       # what each node's check reads, too
        for ip in (CONTROL, cluster.WORKER1):
            shutil.copy(world / name, world / ("facts-" + ip) / "pods.json")
    proc = sync_tests.sync(world, START_TIMEOUT="1800", SETTLE_TIMEOUT="1800")
    assert proc.returncode == 1 and "not waiting any longer: the pod x/p failed" in proc.stdout, proc.stdout
    assert "not settled within" not in proc.stdout and len(sync_tests.runs(world)) == synced
    failures = cluster.result(world)["failures"]
    assert failures and all("FAIL %s " % red in line and "the pod x/p failed on 2026-12-26 at 04:50:00 UTC" in line
                            for line in failures), failures


def test_a_sync_still_says_what_its_wait_did_not_see(world):  # noqa: F811
    facts = json.loads((world / "pods.json").read_text())
    facts["items"].append(failed(owner=SET))
    (world / "pods.json").write_text(json.dumps(facts))
    assert "not settled within 3s: the checks say what is left" in sync_tests.sync(world, SETTLE_TIMEOUT="3").stdout


with_ceph = workloads.world


def also(there, more):
    """The fake cluster has these pods too. MORE: JSON, each with a comma behind it"""
    ssh = there / "tests" / "vm" / "vm-ssh.sh"
    old = """*"get pods -A -o json"*) echo '{"items": ["""
    assert ssh.read_text().count(old) == 1
    ssh.write_text(ssh.read_text().replace(old, old + more))


def test_ceph_and_kubevirt_are_waited_for_beside_a_pod_that_is_replaced(with_ceph):  # noqa: F811
    (with_ceph / "first").write_text(json.dumps(failed(owner=SET)) + ",")
    also(with_ceph, """'"$(cat "$C/first" 2>/dev/null; rm -f "$C/first")"'""")
    proc = workloads.ceph_hop(with_ceph)
    assert "waiting for: x/p Failed 0/0" in proc.stdout and not (with_ceph / "first").exists()
    assert not [line for line in cluster.result(with_ceph)["failures"] if "Ceph or KubeVirt is not ready" in line]


def test_ceph_and_kubevirt_are_not_waited_for_beside_it(with_ceph):  # noqa: F811
    also(with_ceph, json.dumps(failed()) + ", ")
    assert workloads.ceph_hop(with_ceph, SETUP_TIMEOUT="3000").returncode == 1
    [failure] = cluster.result(with_ceph)["failures"]
    assert failure.startswith("Ceph or KubeVirt is not ready: not waiting any longer: the pod x/p failed on 2026-12-26")


def test_golden_disks_wait_for_what_takes_the_pod_away(with_ceph):  # noqa: F811
    """This wait has no early end: a set that is not made is an install in every later test."""
    (with_ceph / "first").write_text(json.dumps(failed()) + ",")
    also(with_ceph, """'"$(cat "$C/first" 2>/dev/null; rm -f "$C/first")"'""")
    name = "v2.7.6/lab-2node/none"      # one with Ceph asks before, too, and there the wait ends early
    proc = workloads.make(with_ceph, name)
    assert "the pod x/p failed on 2026-12-26 at 04:50:00 UTC" in proc.stdout and not (with_ceph / "first").exists()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (with_ceph / "golden-new" / name / "golden.json").exists()
