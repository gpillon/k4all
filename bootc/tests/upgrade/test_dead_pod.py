"""A pod that failed for good ends the wait for the cluster (node-checks.py settled and
those who ask it), and no other failed pod does, offline. The pods are those of the lab
run 51893845161, a hop that went well and then waited an hour for one that can never run."""

import copy
import datetime
import json
import os
import re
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
*"get pods"*)
    # Look 1 is the wait's, 2 the evidence's, and the others come after it. The last one stays.
    n=$(($(cat "$C/looks" 2>/dev/null || echo 0) + 1)); echo "$n" >"$C/looks"
    while [ "$n" -gt 1 ] && [ ! -e "$C/evidence/look-$n" ]; do n=$((n - 1)); done
    look=$C/evidence/look-$n; [ -e "$look" ] || look=$C/evidence/pods.json
    [ -s "$look" ] || exit 1        # the API does not answer
    sed "s/@FAILED@/$(command date -u -d "$(slept) seconds ago" +%FT%TZ)/" "$look" ;;
esac
"""


def node_check(tmp_path, pod, *looks):
    """after-install.sh, as each node of the lab and the VM test run it, on a node where all is
    well but POD: what it said, how long it waited, and its checks. LOOKS: the pods beside the
    healthy ones at each look, instead of POD; None: no answer."""
    d, graph = evidence(tmp_path)
    for name in ("after-install.sh", "node-checks.py"):
        shutil.copy(os.path.join(TESTS, "vm", name), tmp_path)
    pods = json.loads((d / "pods.json").read_text())
    (d / "pods.json").write_text(json.dumps({"items": pods["items"] + [pod]}))
    for n, more in enumerate(looks, 1):
        (d / ("look-%d" % n)).write_text("" if more is None else json.dumps({"items": pods["items"] + more}))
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


# ---------------------------------------------------------------------------
# A pod that was made after the cluster had settled
# ---------------------------------------------------------------------------
def made(name="new", uid="n1", phase="Pending", **changes):
    """A pod that starts: KubeVirt made one like it when it moved the guest (lab run 51985466077)."""
    pod = runs(name, ("VirtualMachineInstance", "g"), phase=phase, containerStatuses=[
        {"name": "compute", "ready": phase == "Running"}])
    pod["metadata"]["uid"] = uid
    pod["status"].update(changes)
    return pod


READY, SLOW, OLD = made(phase="Running"), made(phase="Running", containerStatuses=[{"ready": False}]), runs("old", SET)
SICK = runs("old", SET, containerStatuses=[{"ready": False}])
CRASHED = made(phase="Running", containerStatuses=[{"ready": False, "restartCount": 2}])


def hidden(tmp_path):
    """What the script should have taken away from the evidence."""
    return [name for name in os.listdir(tmp_path / "out") if name.startswith(".")]


@pytest.mark.parametrize("looks, waits", [
    ([[OLD], [OLD, made()], [OLD, READY]], 5),
    # and a moment has no answer
    ([[], [made()], None, [SLOW], [READY]], 15),
    # a new pod with an old name
    ([[made(uid="n0", phase="Running")], [made()], [READY]], 5),
])
def test_a_pod_made_after_the_cluster_settled_has_time_to_start(tmp_path, looks, waits):
    proc, waited, checks = node_check(tmp_path, OLD, *looks)
    [line] = [line for line in checks if line.split()[1] == "pods"]
    assert line.startswith("PASS") and line.endswith(
        "each Running and ready, or Succeeded; x/new did not run yet when they were read first, and it was made "
        "after the cluster had settled"), line
    assert waited == waits and "made after the cluster settled, and not ready yet: x/new" in proc.stdout, proc.stdout
    # both looks are in the evidence, and nothing else of the second one
    first = json.loads((tmp_path / "out" / "pods.json").read_text())["items"]
    last = json.loads((tmp_path / "out" / "pods-again.json").read_text())["items"]
    assert node_checks.pod_problems({"items": first}) and not node_checks.pod_problems({"items": last})
    assert not hidden(tmp_path)


@pytest.mark.parametrize("looks, waits, told", [
    # another one takes its place
    ([[], [made()], [made("other", "n2")], [made("other", "n2", "Running")]], 10, "x/new was"),
    ([[], [made()], [made(uid="n2", phase="Running")]], 5, "x/new was"),
    # who makes them makes no more, or makes the next one in a moment
    ([[OLD], [OLD, made(), made("too", "n2")], [OLD]], 5, "x/new, x/too were"),
])
def test_a_new_pod_that_went_away_is_not_told_as_one_that_started(tmp_path, looks, waits, told):
    _, waited, checks = node_check(tmp_path, OLD, *looks)
    [line] = [line for line in checks if line.split()[1] == "pods"]
    assert waited == waits and line.startswith("PASS") and line.endswith(
        "or Succeeded; %s not ready when they were read first, and gone at the last look" % told), line


def test_one_that_started_and_one_that_went_away_are_told_apart(tmp_path):
    _, _, checks = node_check(tmp_path, OLD, [OLD], [OLD, made(), made("too", "n2")], [OLD, READY])
    [line] = [line for line in checks if line.split()[1] == "pods"]
    assert "; x/new did not run yet when they were read first, and it was made after the cluster had settled; " \
        "x/too was not ready when they were read first, and gone at the last look" in line, line


@pytest.mark.parametrize("looks, said", [
    ([[], [made()]], "x/new Pending 0/1"),
    ([[], [SLOW]], "x/new Running 0/1"),
    # new ones that come and never run have the time of one
    ([[]] + [[made("new-%d" % n, "n%d" % n)] for n in range(40)], r"x/new-1\d Pending 0/1"),
    # nobody knows more than the last answer said
    ([[], [made()], None], "x/new Pending 0/1"), ([[], [made()], [SLOW], None], "x/new Running 0/1"),
])
def test_a_new_pod_that_does_not_start_is_red_as_ever_after_a_minute(tmp_path, looks, said):
    proc, waited, checks = node_check(tmp_path, OLD, *looks)
    assert proc.returncode == 1 and 60 <= waited <= 65, (waited, proc.stdout)
    [line] = [line for line in checks if line.split()[1] == "pods"]
    assert re.fullmatch("FAIL pods               not Running and ready: " + said, line), line
    assert "still not ready after 60s" in proc.stdout and not hidden(tmp_path)


@pytest.mark.parametrize("looks, said", [
    # it ran when the cluster settled: that it stopped is news
    ([[OLD], [SICK], [OLD]], "x/old Running 0/1"),
    ([[OLD], [SICK, made()], [OLD, READY]], "x/old Running 0/1, x/new Pending 0/1"),
    # it has ended
    ([[], [failed("new")], [READY]], "x/new Failed 0/0; the pod x/new failed on .*"),
    ([[], [failed("new", SET)], [READY]], "x/new Failed 0/0"),
    # it ran and ended: a crash loop is ready for a moment at each turn
    ([[], [CRASHED], [READY]], "x/new Running 0/1"),
    ([[], [made(initContainerStatuses=[{"ready": False, "restartCount": 1}])], [READY]], "x/new Pending 0/1"),
])
def test_any_other_pod_is_red_at_once(tmp_path, looks, said):
    proc, waited, checks = node_check(tmp_path, OLD, *looks)
    [line] = [line for line in checks if line.split()[1] == "pods"]
    assert re.fullmatch("FAIL pods               not Running and ready: " + said, line), line
    assert waited == 0 and not (tmp_path / "out" / "pods-again.json").exists(), proc.stdout


def test_what_the_second_look_finds_is_red_too(tmp_path):
    _, waited, checks = node_check(tmp_path, OLD, [OLD], [OLD, made()], [SICK, READY], [OLD, READY])
    assert waited == 5 and "FAIL pods               not Running and ready: x/old Running 0/1" in checks, checks
    # and so is one that has crashed since
    (tmp_path / "crash").mkdir()
    _, waited, checks = node_check(tmp_path / "crash", OLD, [], [made()], [CRASHED], [READY])
    assert waited == 5 and "FAIL pods               not Running and ready: x/new Running 0/1" in checks, checks


@pytest.mark.parametrize("pod, waited", [(made(), 1800), (failed(at="@FAILED@"), 300)])
def test_there_is_no_second_look_at_a_cluster_that_never_settled(tmp_path, pod, waited):
    _, seconds_waited, checks = node_check(tmp_path, pod)
    assert waited <= seconds_waited <= waited + 20 and [line for line in checks if line.startswith("FAIL pods")]


def test_a_pod_that_is_new_when_the_wait_ran_out_gets_no_second_look(tmp_path, monkeypatch):
    monkeypatch.setenv("SETTLE_TIMEOUT", "40")
    _, waited, checks = node_check(tmp_path, OLD, [SICK], [SICK], [OLD, made()], [OLD, READY])
    assert waited == 40 and "FAIL pods               not Running and ready: x/new Pending 0/1" in checks, checks


def test_a_second_look_of_another_day_says_nothing(tmp_path):
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "pods-again.json").write_text(json.dumps({"items": [OLD]}))
    _, waited, checks = node_check(tmp_path, OLD, [OLD], [SICK])
    assert waited == 0 and "FAIL pods               not Running and ready: x/old Running 0/1" in checks, checks


def test_the_known_race_beside_a_new_pod_is_nobodys_wait(tmp_path, capsys):
    """k4all-operator #205: the refused pod is not red, so it takes no time from the new one."""
    for name, pods in (("pods.json", real(made())), ("settled.json", real())):
        (tmp_path / name).write_text(json.dumps({"items": pods}))
    assert node_checks.main(["starting", str(tmp_path), str(tmp_path / "settled.json")]) == 0
    assert capsys.readouterr().out == "x/new\n"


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
