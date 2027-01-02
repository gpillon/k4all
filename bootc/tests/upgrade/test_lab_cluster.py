"""The clusters of the lab runner (bootc/tests/lab/lab-cluster.sh,
lab-install.sh, lab-hop.sh), offline: the real scripts between stand-ins for
the install of one node, the SSH connection with the cluster behind it, and the
VM test's checks."""

import base64
import gzip
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request

import pytest
import yaml

from conftest import HANG, REPO, wait_until

TESTS = os.path.join(REPO, "bootc", "tests")
CONTROL, WORKER1, WORKER2 = "10.213.77.11", "10.213.77.21", "10.213.77.22"
JOIN = ("kubeadm join 10.213.77.11:6443 --token abcdef.0123456789abcdef "
        "--discovery-token-ca-cert-hash sha256:" + "ab" * 32)

# The end of a real installer's console that stood still (lab run 51604168292, worker2),
# and what a good one (worker1 of the same run) writes next. Both ask the terminal for
# its size, and no serial port of these VMs answers.
SWITCH_ROOT = ("         Starting \x1b[0;1;39minitrd-switch-root.service\x1b[0m - Switch Root...\r\r\r\n"
               "\x1b[18t\x1b7\x1b[32766;32766H\x1b[6n\x1b8")
GOES_ON = ("\x1b[!p\x1b]104\x1b\\\x1b[0m\x1b[?7h\x1b[1G\x1b[0J[\x1b[0;32m  OK  \x1b[0m] Stopped "
           "\x1b[0;1;39minitrd-switch-root.service\x1b[0m - Switch Root.\r\r\r\n")

# QEMU's monitor. $C/wakes-ADDRESS: that install goes on when it gets a key.
MONITOR = r"""#!/usr/bin/env python3
import os, socket
C, ip = os.environ["C"], os.environ["SSH_HOST"]
os.chdir(os.environ["WORK_DIR"])
server = socket.socket(socket.AF_UNIX)
server.bind("monitor.sock")
server.listen()
while True:
    conn, _ = server.accept()
    conn.sendall(b"QEMU 8.2.2 monitor - type 'help' for more information\r\n(qemu) ")
    while True:
        command = conn.recv(100).decode().strip()
        if not command:
            break
        open(os.path.join(C, "calls"), "a").write("monitor %s %s\n" % (ip, command))
        conn.sendall(command.encode() + b"\r\nRIP=ffffffff HLT=1\r\n(qemu) ")
        if command.startswith("sendkey") and os.path.exists(os.path.join(C, "wakes-" + ip)):
            open("install-serial.log", "ab").write(open(os.path.join(C, "wakes-" + ip), "rb").read())
            open("woken", "w").close()
"""

# $C is the world: "calls", "joined" (addresses), and what is broken. console-ADDRESS is
# the console of its install; while stalls-ADDRESS has a line, an install takes it
# and stands still.
FAKES = {
    "test-iso-install.sh": r"""
[ "${INSTALL_STALL_SECONDS:-}" = 0 ] || exit 3      # the lab itself looks for a stall
echo "install $NODE_ROLE $NET_TAP $SSH_HOST $(basename "$1")" >>"$C/calls"
echo "$MEM_MB" >>"$C/memory"
echo "console of $SSH_HOST" >"$WORK_DIR/boot-serial.log"
[ ! -e "$C/vm-$SSH_HOST" ] || ! kill -0 "$(cat "$C/vm-$SSH_HOST")" 2>/dev/null || echo "$SSH_HOST" >>"$C/tap-is-busy"
echo $$ >"$C/vm-$SSH_HOST"
[ ! -e "$C/console-$SSH_HOST" ] || cat "$C/console-$SSH_HOST" >"$WORK_DIR/install-serial.log"
[ ! -e "$WORK_DIR/disk.qcow2" ] || echo "$SSH_HOST" >>"$C/old-disks"
touch "$WORK_DIR/disk.qcow2"
if [ -s "$C/stalls-$SSH_HOST" ]; then
    sed -i 1d "$C/stalls-$SSH_HOST"
    echo $$ >>"$C/vms"
    [ -e "$C/no-monitor" ] || "$C/monitor" &
    until [ -e "$WORK_DIR/woken" ]; do command sleep 0.05; done
    command sleep 1
fi
[ ! -e "$C/slow-$SSH_HOST" ] || { command sleep 1; cat "$C/slow-$SSH_HOST" >>"$WORK_DIR/install-serial.log"; }
[ ! -e "$C/install-fails-$SSH_HOST" ] || { echo "no disk"; exit 1; }
INSTALL_RESULT=$([ -e "$C/unhealthy-$SSH_HOST" ] && echo 1 || echo 0) bash -c "$AFTER_INSTALL"
echo $$ >>"$C/vms"
exec sleep 600
""",
    "vm/fetch-iso.sh": r"""
echo "fetch $ISO_KIND $2" >>"$C/calls"
[ ! -e "$C/no-iso" ] || exit 1
mkdir -p "$3"; touch "$3/k4all-$ISO_KIND-$2.iso"; echo "$3/k4all-$ISO_KIND-$2.iso"
""",
    "vm/vm-ssh.sh": r"""
echo "ssh $SSH_HOST $*" >>"$C/calls"
case "$*" in
*generate_join.sh*) echo "a message" >&2; cat "$C/join" ;;
*join_cluster.sh*)
    [ ! -e "$C/join-hangs" ] || exec sleep 60
    read -r code; echo "$code" >>"$C/codes"; echo "$SSH_HOST" >>"$C/joined" ;;
*"get nodes --no-headers"*)
    echo "kube-bootstrap-a Ready control-plane 5m v1.36.7"
    while read -r ip; do echo "kube-$ip Ready <none> 1m v1.36.7"; done <"$C/joined" ;;
hostname) cat "$C/hostname-$SSH_HOST" 2>/dev/null || echo "kube-$SSH_HOST" ;;
*"tee /etc/k4all-upgrade.yaml"*) cat >"$C/config-$SSH_HOST" ;;
*k4all-lab-fault*) cat >"$C/fault-$SSH_HOST" ;;
*"apply -f -"*) cat >"$C/applied" ;;
*boot_id*) cat "$C/hopped" 2>/dev/null || echo "boot-0-${SSH_HOST##*.}" ;;
*"get nodes,releasemanifests,pods"*) exec "$C/looks" "$(dirname "$0")/vm-ssh.sh" ;;
*"get events --field-selector type=Warning"*) [ -e "$C/nobody-looks" ] || echo '{"items": []}'; exit ;;
*kubectl*) exec "$C/operator" "$@" ;;
esac
""",
    "vm/after-install.sh": r"""
echo "check $SSH_HOST cluster=$CLUSTER_SSH_HOST nodes=$VM_NODES" >>"$C/calls"
echo "$VM_JOB $VM_CANDIDATE $VM_START $VM_CANDIDATE_DIGEST $VM_BOOT_BEFORE" >>"$C/jobs"
curl -fsS "http://127.0.0.1:$GRAPH_PORT/upgrade-graph.json" | cmp - "$VM_GRAPH" || exit 1
mkdir -p "$EVIDENCE_DIR"
echo "## boot -1 ${VM_BOOT_BEFORE//-/} audit-lines=5" >"$EVIDENCE_DIR/avc.txt"
if [ -e "$C/red-$SSH_HOST" ]; then
    echo "FAIL pods               x/y Pending" >"$EVIDENCE_DIR/checks.txt"; exit 1
fi
echo "PASS: 0 check(s) failed" >"$EVIDENCE_DIR/checks.txt"
[ ! -e "$C/no-reboot-$SSH_HOST" ]
""",
    "vm/collect.sh": r"""
mkdir -p "$1"; echo "$SSH_HOST" >"$1/journal.txt.gz"
before="$CLUSTER_DIR/$(basename "$1")/boot-before"
[ ! -e "$before" ] || echo "## boot -1 $(tr -d - <"$before") audit-lines=5" >"$1/avc.txt"
""",
}

# What lab-old-image.sh sees: the first time the cluster before the hop, then the first node
# with the new image and the new release, and at the end all of them. $1: the connection.
# With LAB_FAULT=old-image a pod on the broken worker has an error until then. That fault sends
# no text, the unit of failed-unit is one. CLOCK gives these looks their time.
LOOKS = r"""#!/usr/bin/env python3
import json, os, re, subprocess, sys
C = os.environ["C"]
there = lambda name: os.path.exists(os.path.join(C, name))
empty = lambda name: there(name) and not os.path.getsize(os.path.join(C, name))
names = json.loads(re.search(r"^names = (.*)", open(os.path.join(C, "operator")).read(), re.M).group(1))
with open(os.path.join(C, "looks-made"), "a") as fh:
    fh.write("x")
    number = fh.tell()
new = number > 1
items = [{"kind": "ReleaseManifest", "spec": {"osImage": {"imageTag": "v2.7.7" if new else "v2.7.6"}, "components": {}}}]
for name in names:
    ip = "10.213.77.%d" % {"b": 11, "w": 21, "x": 22}[name]
    done = there("hopped") or new and name == "b"
    boot = "boot-1" if done else subprocess.run([sys.argv[1], "boot_id"], env=dict(os.environ, SSH_HOST=ip),
                                                capture_output=True, text=True).stdout.strip()
    items.append({"kind": "Node", "metadata": {"name": name, "annotations": {
        "k4all.magesgate.com/release": "v2.7.7" if done else "v2.7.6"}}, "status": {
            "nodeInfo": {"bootID": boot}, "conditions": [{"type": "Ready", "status": "True"}]}})
    down = number > 1 and empty("fault-" + ip)
    items.append({"kind": "Pod", "metadata": {
        "namespace": "nmstate", "name": "handler-" + name, "uid": name, "creationTimestamp": "2026-12-24T01:00:00Z",
        "ownerReferences": [{"kind": "DaemonSet", "name": "handler", "controller": True}]},
        "spec": {"nodeName": name, "containers": [{"name": "c", "image": "x"}]}, "status": {
            "conditions": [{"type": "Ready", "status": str(not down), "lastTransitionTime": "2026-12-24T01:00:00Z"}],
            "containerStatuses": [{"name": "c", "restartCount": 0, "state": {"waiting": {
                "reason": "CreateContainerError", "message": "no such device"}} if down else {"running": {}}}]}})
print(json.dumps({"items": items}))
if number > 4:                  # now the hop may end: three looks saw it for sure, 200 s
    open(os.path.join(C, "looked"), "w").close()
"""

# The cluster's API, with an operator that upgrades it. $C has what is broken.
OPERATOR = r"""#!/usr/bin/env python3
import json, os, re, sys
C, K = os.environ["C"], "k4all.magesgate.com/"
path, args = os.path.join(C, "cu.json"), " ".join(sys.argv[1:])
broken = lambda name: os.path.exists(os.path.join(C, name))
if os.path.exists(path):
    cu = json.load(open(path))
else:
    cu = {"metadata": {"name": "k4all", "generation": 1, "annotations": {}}, "spec": {},
          "status": {"phase": "Idle", "observedGeneration": 1, "polls": 0, "checks": 0}}
status = cu["status"]
names = ["b", "w"]
def node(name):
    marks = {K + "release": "v2.7.5" if broken("other-release") else "v2.7.6", K + "node-type": "worker"}
    return {"metadata": {"name": name, "annotations": marks},
            "spec": {"unschedulable": broken("cordoned")},
            "status": {"conditions": [{"type": "Ready", "status": "True"}]}}
answer = None
if "patch clusterupgrade" in args:
    cu["spec"].update(json.loads(re.search(r"-p '(.*)'", args).group(1))["spec"])
    cu["metadata"]["generation"] += 1
    status["graphUrl"] = cu["spec"]["graphUrl"]
    status["conditions"] = [{"type": "GraphAvailable", "status": "True"}]
    status["availableReleases"] = [{"version": "v2.7.7"}]
elif "annotate clusterupgrade" in args:
    status["checks"] += 1
    found = [{"severity": "Blocks", "kind": "PDBNeverAllows", "message": "allows none",
              "object": {"namespace": "x", "name": "stuck"}}] if broken("blocker") or (
                  broken("late-blocker") and cu["spec"].get("targetRelease")) else []
    status["readiness"] = {"checkedAt": "check-%d" % status["checks"], "dryRun": True,
                           "release": "v2.7.7", "nodes": [{"name": n, "findings": found} for n in names]}
elif "get clusterupgrade" in args:
    if cu["spec"].get("targetRelease"):
        status["polls"] += 1
        if status["polls"] == 2:
            json.dump(cu, open(path, "w"))
            sys.exit("the connection to the server was refused")
        status.update(observedGeneration=cu["metadata"]["generation"], phase="Progressing",
                      message="draining w")
        if broken("hold"):
            status.update(phase="Failed", message="w: HOLD: no space")
        elif broken("held"):
            status["conditions"] = [{"type": "Blocked", "status": "True", "reason": "DrainBlocked",
                                     "message": "a budget"}]
        elif broken("sequential") and status["polls"] in (3, 4, 5):
            # the last with another message: the same budget still holds it
            status["conditions"] = [{"type": "Blocked", "status": "True",
                                     "reason": "WaitingForApproval" if broken("approval") else "DrainBlocked"}]
            status["nodes"] = [{"name": "b", "blockers": [
                {"severity": "Blocks", "kind": "EvictionRefused", "message": "needs 1 healthy pods, poll %d" % status["polls"],
                 "object": {"kind": "PodDisruptionBudget", "namespace": "x", "name": "two"}}]}]
        elif broken("sequential") and not (broken("looked") or broken("nobody-looks")):
            status["conditions"] = []       # who looks is slower than the budget
        elif status["polls"] > 3 and not broken("slow") and (broken("looked") or broken("nobody-looks")):
            open(os.path.join(C, "hopped"), "w").write("boot-1")
            if broken("sequential"):
                status["conditions"] = []
            status.update(phase="Succeeded", currentRelease="v2.7.7", message="", nodes=[
                {"name": n, "role": "worker", "phase": "Done", "release": "v2.7.7",
                 "startedAt": "2026-12-24T01:00:00Z", "completedAt": "2026-12-24T01:05:00Z"}
                for n in names])
    answer = cu
elif "get releasemanifest" in args:
    moved = "v2" if os.path.exists(os.path.join(C, "hopped")) else "v1"
    answer = {"spec": {"components": {"headlamp": {"version": moved}, "velero": {"version": moved}}},
              "status": {"components": {
                  "headlamp": {"state": "Installed", "installedVersion": moved},
                  "velero": {"state": "Skipped", "message": "disabled by ClusterConfig feature gate"}}}}
elif "get nodes" in args:
    answer = {"items": [node(n) for n in names]}
elif "get pods" in args or "get poddisruptionbudgets" in args:
    answer = {"items": []}
json.dump(cu, open(path, "w"))
if answer:
    print(json.dumps(answer))
"""
# The limits of the scripts are in seconds of $SECONDS. Here only their own sleep
# moves it, by whole seconds: they see the same however slow the machine is.
CLOCK = r"""
unset SECONDS; SECONDS=0
sleep() { local s=${1%.*}; SECONDS=$((SECONDS + (${s:-0} > 0 ? s : 1))); command sleep 0.05; }
# For who looks at the old image 100 s go by from one row to the next. A look that is stopped
# while it asks has no row, and takes no time.
date() {
    case "$0 $*" in
    */"lab-old-image.sh -u +%FT%TZ")
        command date -u -d "@$(($(stat -c %Y "$C/looks") + 100 * $(cat "$FACTS/old-image.jsonl" 2>/dev/null | wc -l)))" +%FT%TZ ;;
    *) command date "$@" ;;
    esac
}
# A VM that hangs in the kernel: no signal ends it, or only the last one, and late.
kill() {
    case "$C $*" in
    *" -0 "*) builtin kill "$@"; return ;;
    esac
    if [ -e "$C/unkillable" ]; then return 0; fi
    if [ -e "$C/dies-late" ]; then
        [ "$1" != -9 ] || { command sleep 0.5; builtin kill "$@"; } &
        return 0
    fi
    builtin kill "$@"
}
"""
# `timeout -k 30 6` ends its command once the hop has been asked for, not after 6 s.
TIMEOUT = r"""#!/bin/bash
# lab-sampler.sh is a program of its own, and a whole hop takes seconds here: one that starts late
# would see nothing of it. So lab-hop.sh's hop begins once the sampler has written a line. After
# two minutes, or with $C/no-samples, it begins without one: the scripts must say what is missing.
if [ "${4##*/} ${5:-} ${7:-}" = "lab-cluster-upgrade.sh hop $C/out" ]; then
    for ((try = 0; try < 2400; try++)); do
        if [ -s "$7/evidence/cluster/samples.jsonl" ] || [ -e "$C/no-samples" ]; then break; fi
        command sleep 0.05
    done
fi
[ "$3" = 6 ] || exec /usr/bin/timeout "$@"
shift 3
setsid "$@" &
until grep -q targetRelease "$C/calls"; do command sleep 0.05; done
kill -- "-$!"; wait; exit 124
"""
GRAPH = {"schema": 1, "image": "ghcr.io/gpillon/k4all-bootc", "releases": [
    {"version": version, "kind": "patch", "minFrom": min_from, "kubernetes": "1.36.7",
     "crio": "1.36", "fedora": 45, "syncManifest": True, "blocked": False, "notes": "",
     "indexDigest": "sha256:" + 32 * digit}
    for version, min_from, digit in (("v2.7.6", "v2.7.5", "06"), ("v2.7.7", "v2.7.6", "07"),
                                     ("v2.7.8", "v2.7.6", "08"))]}


TAKEN = []      # sockets that hold, until this process ends, the ports it was given


def free_port():
    """A port for a script that listens later. Tests run next to each other, so no
    other process may get it until then: the kernel by itself gives out higher ones
    (from 32768 on), and here the same UDP port says that it is taken."""
    for port in range(20000, 32000):
        mark = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            mark.bind(("127.0.0.1", port))
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", port))
        except OSError:
            mark.close()
            continue
        TAKEN.append(mark)
        return str(port)
    raise AssertionError("no free port")


def test_no_two_tests_get_the_same_port():
    ask = [sys.executable, "-c", "from test_lab_cluster import free_port; print(free_port())"]
    mine = [free_port(), free_port()]
    other = subprocess.run(ask, cwd=os.path.dirname(__file__), capture_output=True, text=True,
                           check=True).stdout.strip()
    assert len({*mine, other}) == 3


def children(lab):
    """The processes that a test of this world started, however deep: each has its $C."""
    found = []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open("/proc/%s/environ" % pid, "rb") as fh:
                if b"C=%s" % str(lab).encode() in fh.read().split(b"\0"):
                    found.append(int(pid))
        except OSError:
            pass        # it has ended, or is not ours
    return found


def end_children(lab):
    """A test that runs into its limit ends only the script, not what that started."""
    end = time.monotonic() + 10
    while (pids := children(lab)) and time.monotonic() < end:
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        time.sleep(0.02)


@pytest.fixture
def lab(tmp_path):
    yield make_lab(tmp_path)
    end_children(tmp_path)


def make_lab(tmp_path):
    tests = tmp_path / "tests"
    (tests / "vm").mkdir(parents=True)
    shutil.copytree(os.path.join(TESTS, "lab"), tests / "lab")
    for name, text in FAKES.items():
        (tests / name).write_text("#!/bin/bash\n" + text)
        (tests / name).chmod(0o755)
    for name in ("vm-graph.py", "node-checks.py"):
        shutil.copy(os.path.join(TESTS, "vm", name), tests / "vm")
    (tmp_path / "overlay").symlink_to(os.path.join(REPO, "bootc", "overlay"))
    (tmp_path / "operator").write_text(OPERATOR)
    (tmp_path / "operator").chmod(0o755)
    (tmp_path / "looks").write_text(LOOKS)
    (tmp_path / "looks").chmod(0o755)
    (tmp_path / "monitor").write_text(MONITOR)
    (tmp_path / "monitor").chmod(0o755)
    (tmp_path / "clock").write_text(CLOCK)
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "timeout").write_text(TIMEOUT)
    (tmp_path / "bin" / "timeout").chmod(0o755)
    # Which ISOs has the release? No test asks GitHub.
    (tmp_path / "bin" / "gh").write_text("#!/bin/bash\nexit 1\n")
    (tmp_path / "bin" / "gh").chmod(0o755)
    (tmp_path / "graph.json").write_text(json.dumps(GRAPH))
    (tmp_path / "join").write_text(JOIN + " \n")
    for name in ("joined", "calls", "vms"):
        (tmp_path / name).touch()
    return tmp_path


def scenario(lab, name, version, size, **env):
    env = dict({"START_TIMEOUT": "20", "READINESS_TIMEOUT": "4", "GH_TOKEN": "t"}, **env)
    return subprocess.run(
        [lab / "tests" / "lab" / ("lab-%s.sh" % name), version, size, lab / "graph.json",
         lab / "out"],
        capture_output=True, text=True, check=False, timeout=HANG,
        env=dict(os.environ, C=str(lab), BASH_ENV=str(lab / "clock"), POLL="1",
                 PATH="%s:%s" % (lab / "bin", os.environ["PATH"]), READY_TIMEOUT="2", GRAPH_BIND="127.0.0.1",
                 GRAPH_PORT=free_port(), **env))


def install(lab, size="lab-3node", **env):
    return scenario(lab, "install", "v2.7.6", size, **env)


def hop(lab, size="lab-2node", **env):
    return scenario(lab, "hop", "v2.7.7", size, **env)


def result(lab):
    return json.loads((lab / "out" / "result.json").read_text())


def calls(lab, what):
    return [line[len(what) + 1:] for line in (lab / "calls").read_text().splitlines()
            if line.startswith(what + " ")]


def alive(lab):
    return [pid for pid in (lab / "vms").read_text().split() if os.path.exists("/proc/%s/exe" % pid)]


def test_nothing_that_a_test_started_outlives_it(tmp_path):
    # as a script does that `timeout` started: a session of its own, and no end
    subprocess.run(["bash", "-c", "setsid sh -c 'while :; do :; done' >/dev/null 2>&1 &"], check=True,
                   env=dict(os.environ, C=str(tmp_path)))
    wait_until(lambda: children(tmp_path))
    end_children(tmp_path)
    assert children(tmp_path) == []


@pytest.mark.parametrize("size,workers", [("lab-3node", [WORKER1, WORKER2]),
                                          ("lab-3small", [WORKER1, WORKER2]),
                                          ("lab-2node", [WORKER1])])
def test_a_cluster_is_installed_joined_and_checked_on_every_node(lab, size, workers):
    proc = install(lab, size)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert sorted(calls(lab, "fetch")) == ["bootstrap v2.7.6", "worker v2.7.6"]
    assert sorted(calls(lab, "install")) == sorted(
        ["bootstrap lab-control %s bootstrap.iso" % CONTROL]
        + ["worker lab-worker%d %s worker.iso" % (i, ip) for i, ip in enumerate(workers, 1)])
    assert (lab / "joined").read_text().split() == workers
    count = len(workers) + 1
    assert calls(lab, "check") == ["%s cluster=%s nodes=%d" % (ip, CONTROL, count)
                                   for ip in [CONTROL] + workers]
    got = result(lab)
    assert (got["scenario"], got["version"], got["size"], got["nodes"], got["passed"],
            got["failures"]) == ("install", "v2.7.6", size, count, True, [])
    assert all(isinstance(got[key], int)
               for key in ("seconds", "download_seconds", "install_seconds"))
    assert alive(lab) == []


@pytest.mark.parametrize("size, runner, memory", [
    ("lab-3node", {}, "12288"), ("lab-2node", {}, "12288"), ("lab-2node", {"NODE_MEM_MB": "8192"}, "8192"),
    # the preflight counts with this one, whatever the runner has for its two nodes
    ("lab-3small", {}, "5632"), ("lab-3small", {"NODE_MEM_MB": "8192"}, "5632")])
def test_the_nodes_have_the_memory_of_their_size(lab, size, runner, memory):
    proc = install(lab, size, **{"NODE_MEM_MB": "", **runner})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert set((lab / "memory").read_text().split()) == {memory}


def test_the_join_code_is_in_no_log(lab):
    # sudo writes command lines to the node's journal, which gets public
    proc = install(lab, "lab-2node")
    code = (lab / "codes").read_text().strip()
    assert base64.b64decode(code).decode().strip() == JOIN
    logs = proc.stdout + proc.stderr + (lab / "calls").read_text() + "".join(
        path.read_text() for path in (lab / "out").rglob("*") if path.is_file())
    assert code not in logs and "abcdef.0123456789abcdef" not in logs


def test_a_node_that_never_joins_ends_red_with_the_logs_of_every_node(lab):
    proc = install(lab, LAB_FAULT="no-join")
    assert proc.returncode == 1
    assert (lab / "joined").read_text().split() == [WORKER1]
    got = result(lab)
    assert got["passed"] is False and got["install_seconds"] is None
    [failure] = got["failures"]
    assert "not 3 Ready nodes" in failure and "kube-" + WORKER1 in failure
    for name, ip in (("control", CONTROL), ("worker1", WORKER1), ("worker2", WORKER2)):
        assert (lab / "out" / "nodes" / name / "boot-serial.log").read_text() \
            == "console of %s\n" % ip
        assert (lab / "out" / "evidence" / name / "journal.txt.gz").read_text() == ip + "\n"
    assert alive(lab) == []


def test_an_install_whose_fault_broke_nothing_is_red(lab):
    script = lab / "tests" / "lab" / "lab-cluster.sh"
    text = script.read_text()
    assert text.count('[ "${LAB_FAULT:-}" = no-join ]') == 1
    script.write_text(text.replace('[ "${LAB_FAULT:-}" = no-join ]', "false"))
    proc = install(lab, "lab-2node", LAB_FAULT="no-join")
    assert proc.returncode == 1, proc.stdout
    assert result(lab)["failures"] == ["the fault no-join broke nothing: the join of the last node is not red"]


FAULTS = {"no-join": None, "stuck-pdb": ("cluster", "readiness-before"), "failed-unit": ("worker2", "systemd"),
          "ceph-unhealthy": ("cluster", "ceph"), "lost-vmi": ("cluster", "guest"),
          "hold": ("cluster", "sync"), "wrong-sha256": ("cluster", "sync"),
          "cilium-agent": ("cluster", "cni"), "old-image": ("cluster", "old-image"),
          "etcd-away": ("cluster", "etcd-members"), "address-away": ("cluster", "api-address"),
          "etcd-stays-away": ("cluster", "etcd-members")}


def write_result(tmp_path, fault, lines, code=1, failures="", times=""):
    """lab-result.py, after a scenario that ended with CODE. LINES: {node: its checks.txt}"""
    (tmp_path / "state").mkdir()
    for name, text in (("nodes", "control\nworker1\nworker2\n"), ("failures", failures), ("times", times)):
        (tmp_path / "state" / name).write_text(text)
    for node, text in lines.items():
        (tmp_path / "out" / "evidence" / node).mkdir(parents=True)
        (tmp_path / "out" / "evidence" / node / "checks.txt").write_text(text)
    (tmp_path / "out").mkdir(exist_ok=True)
    proc = subprocess.run([os.path.join(REPO, "bootc", "tests", "lab", "lab-result.py"), tmp_path / "out", tmp_path / "state",
                           "--scenario", "hop", "--version", "v2.7.7", "--size", "lab-3node", "--exit-code", str(code),
                           "--seconds", "1", "--fault", fault], capture_output=True, text=True, check=False, timeout=HANG)
    return proc.returncode, json.loads((tmp_path / "out" / "result.json").read_text())


def test_every_fault_of_the_workflow_has_a_check_that_it_must_turn_red():
    with open(os.path.join(REPO, ".github", "workflows", "lab.yaml"), encoding="utf-8") as fh:
        faults = yaml.safe_load(fh)[True]["workflow_dispatch"]["inputs"]["fault"]["options"]
    assert set(FAULTS) == set(faults) - {"none"}


@pytest.mark.parametrize("fault", FAULTS)
def test_a_fault_that_broke_nothing_is_red_and_says_so(tmp_path, fault):
    checks = {node: "".join("PASS %-18s fine\n" % name for name in (
        "systemd", "ceph", "guest", "sync", "readiness-before", "cni", "old-image", "etcd-members", "api-address"))
              for node in ("control", "worker1", "worker2", "cluster")}
    code, got = write_result(tmp_path, fault, checks, code=0, times="install 5\n")
    assert code == 1 and got["passed"] is False
    [failure] = got["failures"]
    assert failure.startswith("the fault %s broke nothing: " % fault), failure
    assert (FAULTS[fault] or ("", "the join of the last node"))[1] + " is not red" in failure


@pytest.mark.parametrize("fault", FAULTS)
def test_a_fault_that_did_its_work_has_its_own_line_only(tmp_path, fault):
    node, name = FAULTS[fault] or ("", "")
    lines = {node: "PASS %-18s fine\nFAIL %-18s broken\n" % (name, name)} if node else {}
    code, got = write_result(tmp_path, fault, lines, failures="" if node else "not 3 Ready nodes within 9s: x\n")
    assert code == 1 and got["passed"] is False
    assert got["failures"] == ["%s: FAIL %-18s broken" % (node, name) if node else "not 3 Ready nodes within 9s: x"]


@pytest.mark.parametrize("fault,lines,failures,want", [
    # Ceph was sick after the hop, and well once the OSD should have stopped
    ("ceph-unhealthy", {"cluster": "FAIL ceph sick\nPASS ceph fine\n"}, "", "broke nothing: ceph is not red"),
    # another node's unit, another check, and a cluster that never came to its nodes
    ("failed-unit", {"worker1": "FAIL systemd x\n", "worker2": "PASS systemd fine\n"}, "",
     "broke nothing: systemd is not red"),
    ("lost-vmi", {"cluster": "FAIL hop x\n"}, "", "proved nothing: there is no verdict of guest"),
    ("no-join", {}, "cannot fetch the worker ISO of v2.7.7\n",
     "proved nothing: there is no verdict of the join of the last node"),
    # the OSD stopped, and the sync was not held: that fault did break something
    ("hold", {"cluster": "FAIL held the sync started\n"}, "", "proved nothing: there is no verdict of sync"),
])
def test_another_red_is_not_the_fault_s(tmp_path, fault, lines, failures, want):
    code, got = write_result(tmp_path, fault, lines, failures=failures)
    assert code == 1 and len(got["failures"]) == 2, got["failures"]
    assert got["failures"][-1] == "the fault %s %s" % (fault, want)


def test_a_job_that_left_nothing_has_a_result_all_the_same(tmp_path):
    for fault in FAULTS:
        out = tmp_path / fault
        out.mkdir()
        proc = subprocess.run([os.path.join(REPO, "bootc", "tests", "lab", "lab-result.py"), out, tmp_path / "no-state",
                               "--scenario", "hop", "--version", "v2.7.7", "--size", "lab-3node", "--exit-code", "1",
                               "--seconds", "1", "--fault", fault], capture_output=True, text=True, check=False, timeout=HANG)
        [failure] = json.loads((out / "result.json").read_text())["failures"]
        assert proc.returncode == 1 and failure.startswith("the fault %s proved nothing: " % fault), proc.stderr


@pytest.mark.parametrize("code", [0, 1])
def test_without_a_fault_the_scenario_s_exit_code_is_the_verdict(tmp_path, code):
    assert write_result(tmp_path, "none", {"cluster": "PASS guest fine\n"}, code=code)[0] == 0
    got = json.loads((tmp_path / "out" / "result.json").read_text())
    assert got["passed"] is (code == 0) and got["failures"] == ([] if code == 0 else ["see the job's log"])


@pytest.mark.parametrize("broken,env,want", [
    ("install-fails-" + WORKER2, {}, "worker2: the install or the first boot failed"),
    ("unhealthy-" + CONTROL, {}, "control: its checks after the install failed"),
    ("no-iso", {}, "cannot fetch the bootstrap ISO of v2.7.6"),
    ("join-hangs", {"JOIN_TIMEOUT": "1"}, "worker1: join_cluster.sh failed"),
    ("join-hangs", {"UP_TIMEOUT": "2"}, "up: not done after 2s"),
    ("red-" + WORKER1, {}, "worker1: FAIL pods"),
])
def test_what_goes_wrong_is_named_and_no_vm_stays(lab, broken, env, want):
    (lab / broken).touch()
    proc = install(lab, **env)
    assert proc.returncode == 1
    assert any(want in line for line in result(lab)["failures"]), result(lab)
    wait_until(lambda: alive(lab) == [])


def stall(lab, ip, times, console=SWITCH_ROOT):
    (lab / ("console-" + ip)).write_bytes(console.encode())
    (lab / ("stalls-" + ip)).write_text("once\n" * times)


def stalling(lab, **env):
    return install(lab, **dict({"STALL_SECONDS": "5", "NUDGE_SECONDS": "3"}, **env))


@pytest.mark.parametrize("console", [SWITCH_ROOT, SWITCH_ROOT.split("\x1b[18t")[0]])
@pytest.mark.parametrize("monitor", [True, False])
def test_an_install_that_stands_still_at_switch_root_is_started_again_and_says_so(
        lab, console, monitor):
    stall(lab, WORKER2, 1, console)
    if not monitor:
        (lab / "no-monitor").touch()
    proc = stalling(lab)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    # only that node, on a new disk, and the VM that stood still is off
    assert sorted(calls(lab, "install")) == [
        "bootstrap lab-control %s bootstrap.iso" % CONTROL,
        "worker lab-worker1 %s worker.iso" % WORKER1] + 2 * [
        "worker lab-worker2 %s worker.iso" % WORKER2]
    assert not (lab / "old-disks").exists()
    wait_until(lambda: alive(lab) == [])
    # one key, and only that node got it
    keys = [call for call in calls(lab, "monitor") if "sendkey" in call]
    assert keys == ([WORKER2 + " sendkey ret"] if monitor else [])
    got = result(lab)
    assert got["passed"] is True and got["failures"] == []
    [nudge, retry] = got["install_stalls"]
    assert nudge.startswith("worker2: ") and "Switch Root for 5s" in nudge
    assert ("one key pressed on the VM's keyboard" if monitor
            else "no key could be pressed on the VM's keyboard") in nudge
    assert re.fullmatch(r"worker2: .*started again on a new disk \(1 of 1\)", retry)
    for line in (nudge, retry):
        assert proc.stdout.count("WARN " + line) == 1
    # what it looked like stays beside the good install's
    kept = lab / "out" / "nodes" / "worker2"
    assert (kept / "install-serial-stalled-1.log").read_bytes() == console.encode()
    assert (kept / "node-stalled-1.log").exists()
    assert ("HLT=1" in (kept / "monitor-stalled-1.log").read_text()) == monitor


def test_an_install_that_a_key_wakes_goes_on_and_says_so(lab):
    stall(lab, WORKER2, 1)
    (lab / ("wakes-" + WORKER2)).write_bytes(GOES_ON.encode())
    proc = stalling(lab, NUDGE_SECONDS="600")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(calls(lab, "install")) == 3
    [nudge, moved] = result(lab)["install_stalls"]
    assert "one key pressed" in nudge and "went on after the key" in moved
    assert "WARN " + moved in proc.stdout


def test_the_echo_of_the_key_is_not_an_install_that_goes_on(lab):
    stall(lab, WORKER2, 1)
    (lab / ("wakes-" + WORKER2)).write_bytes(b"^M\r\n")
    stalling(lab, NUDGE_SECONDS="1")
    [_, retry] = result(lab)["install_stalls"]
    assert "started again" in retry


def test_the_new_install_waits_until_the_old_vm_is_gone(lab):
    # QEMU holds the node's network device until it is
    stall(lab, WORKER2, 1)
    (lab / "dies-late").touch()
    proc = stalling(lab)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(calls(lab, "install")) == 4
    assert not (lab / "tap-is-busy").exists()


def test_a_stalled_vm_that_cannot_be_ended_is_red_and_named(lab):
    stall(lab, WORKER2, 1)
    (lab / "unkillable").touch()
    try:
        assert stalling(lab).returncode == 1
        assert len(calls(lab, "install")) == 3      # no second VM beside it
        got = result(lab)
        pid = (lab / ("vm-" + WORKER2)).read_text().strip()
        [failure] = got["failures"]
        assert failure.startswith("worker2: ") and "cannot be ended" in failure
        assert "process %s " % pid in failure
        assert not any("started again" in line for line in got["install_stalls"])
    finally:
        for ip in (CONTROL, WORKER1, WORKER2):
            pid = int((lab / ("vm-" + ip)).read_text())
            if os.path.exists("/proc/%d" % pid):
                os.killpg(pid, signal.SIGKILL)


def test_vms_that_do_not_end_leave_a_green_run_green(lab):
    # the runner's own VM is thrown away after the job
    (lab / "unkillable").touch()
    try:
        proc = install(lab)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert result(lab)["passed"] is True
    finally:
        for pid in [*lab.glob("vm-*"), *lab.glob("*/graph/pid")]:
            os.killpg(int(pid.read_text()), signal.SIGKILL)


def test_an_install_that_stands_still_again_is_red_and_named(lab):
    stall(lab, WORKER1, 5)
    proc = stalling(lab)
    assert proc.returncode == 1
    assert len([call for call in calls(lab, "install") if WORKER1 in call]) == 2
    got = result(lab)
    [failure] = got["failures"]
    assert failure.startswith("worker1: ") and "Switch Root" in failure and "again" in failure
    assert len([line for line in got["install_stalls"] if "started again" in line]) == 1
    wait_until(lambda: alive(lab) == [])


@pytest.mark.parametrize("before,after,limit", [
    (SWITCH_ROOT + GOES_ON, "", "5"),   # past the line, and quiet for long: installs are
    ("[  OK  ] Reached target Basic System.\r\n", "", "5"),
    (SWITCH_ROOT, GOES_ON, "600"),      # at the line for less than the limit
])
def test_an_install_that_only_takes_its_time_is_left_alone(lab, before, after, limit):
    (lab / ("console-" + WORKER1)).write_bytes(before.encode())
    (lab / ("slow-" + WORKER1)).write_bytes(after.encode())
    proc = install(lab, STALL_SECONDS=limit)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(calls(lab, "install")) == 3 and calls(lab, "monitor") == []
    assert "WARN" not in proc.stdout and result(lab)["install_stalls"] == []
    assert not list((lab / "out").rglob("*stalled*"))


def test_an_install_that_fails_for_another_reason_is_not_started_again(lab):
    (lab / ("install-fails-" + WORKER2)).touch()
    (lab / ("console-" + WORKER2)).write_bytes(SWITCH_ROOT.encode())
    assert stalling(lab).returncode == 1
    assert len(calls(lab, "install")) == 3
    assert result(lab)["failures"] == ["worker2: the install or the first boot failed"]
    assert result(lab)["install_stalls"] == []


def test_the_limits_of_a_stalled_install_are_on_purpose():
    # Too short, and a slow lab installs a good node twice. The reasons are beside them.
    with open(os.path.join(TESTS, "lab", "lab-cluster.sh"), encoding="utf-8") as fh:
        text = fh.read()
    for limit in ('STALL_SECONDS="${STALL_SECONDS:-300}"', 'NUDGE_SECONDS="${NUDGE_SECONDS:-60}"',
                  "STALL_RETRIES=1 "):
        assert "\n" + limit in text


@pytest.mark.parametrize("name,directory,monitor", [
    ("k4all-install", "w", True), ("k4all-boot", "w", False),
    ("k4all-install", "w" * 120, False)])       # QEMU would not start with such a path
def test_only_the_installer_s_vm_gets_a_monitor(tmp_path, name, directory, monitor):
    real = tmp_path / "real"
    real.write_text('#!/bin/bash\nprintf "%s\\n" "$@"\n')
    real.chmod(0o755)
    args = ["-name", name, "-append", "a b  c", "-serial", "file:x"]
    work = "/%s" % directory
    proc = subprocess.run([os.path.join(TESTS, "lab", "qemu", "qemu-system-x86_64")] + args,
                          capture_output=True, text=True, check=True,
                          env=dict(os.environ, LAB_QEMU=str(real), WORK_DIR=work))
    assert proc.stdout.splitlines() == args + (
        ["-monitor", "unix:%s/monitor.sock,server=on,wait=off" % work] if monitor else [])


def test_the_installer_s_vm_gets_a_port_for_its_log_when_somebody_asks(tmp_path):
    real = tmp_path / "real"
    real.write_text('#!/bin/bash\nprintf "%s\\n" "$@"\n')
    real.chmod(0o755)
    for name, wanted in (("k4all-install", True), ("k4all-boot", False)):
        proc = subprocess.run([os.path.join(TESTS, "lab", "qemu", "qemu-system-x86_64"), "-name", name, "-x"],
                              capture_output=True, text=True, check=True,
                              env=dict(os.environ, LAB_QEMU=str(real), WORK_DIR="/w", INSTALLER_LOG="/w/installer.log"))
        # the last of all: QEMU gives the places in order, and the network card is named after its own
        assert proc.stdout.splitlines()[-6:] == [
            "-device", "virtio-serial-pci", "-chardev", "file,id=installer,path=/w/installer.log",
            "-device", "virtserialport,chardev=installer,name=org.fedoraproject.anaconda.log.0"] if wanted else (
                proc.stdout.splitlines() == ["-name", name, "-x"])


def test_a_red_node_does_not_hide_the_others(lab):
    (lab / ("red-" + CONTROL)).touch()
    install(lab)
    assert len(calls(lab, "check")) == 3
    assert result(lab)["failures"] == ["control: FAIL pods               x/y Pending"]


def test_a_step_that_fails_before_the_node_checks_names_its_node(lab):
    # its checks are green, and so are the other nodes'
    (lab / ("no-reboot-" + WORKER1)).touch()
    assert install(lab).returncode == 1
    [failure] = result(lab)["failures"]
    assert failure.startswith("worker1: ") and "job's log" in failure


@pytest.mark.parametrize("reader,boot,result", [
    (WORKER1, "boot-1", 0),
    (CONTROL, "boot-1", 1),     # the server is for all nodes: another one's GET is no proof
    (WORKER1, "boot-0", 1),
])
def test_a_hopped_node_has_read_the_graph_itself_and_has_rebooted(tmp_path, reader, boot, result):
    shutil.copy(os.path.join(TESTS, "vm", "after-install.sh"), tmp_path)
    log = tmp_path / "server.log"
    log.write_text('%s - - [x] "GET /upgrade-graph.json HTTP/1.1" 200 -\n' % WORKER1)
    for name, text in (
            ("vm-ssh.sh", 'case "$*" in *boot_id*) echo %s ;; *"k4all-upgrade plan"*) echo \'%s - - [x] '
                          '"GET /upgrade-graph.json HTTP/1.1" 200 -\' >>%s ;; esac' % (boot, reader, log)),
            ("collect.sh", "true")):
        (tmp_path / name).write_text("#!/bin/bash\n%s\n" % text)
        (tmp_path / name).chmod(0o755)
    (tmp_path / "node-checks.py").write_text("import sys; print(sys.argv)")
    (tmp_path / "graph.json").write_text("{}")
    proc = subprocess.run(
        [tmp_path / "after-install.sh"], capture_output=True, text=True, check=False, timeout=HANG,
        env=dict(os.environ, SSH_HOST=WORKER1, CLUSTER_SSH_HOST=CONTROL, VM_JOB="hopped",
                 VM_CANDIDATE="v2.7.7", VM_START="v2.7.6", VM_BOOT_BEFORE="boot-0",
                 VM_GRAPH=str(tmp_path / "graph.json"), GRAPH_SERVER_LOG=str(log),
                 EVIDENCE_DIR=str(tmp_path / "e")))
    assert proc.returncode == result, proc.stdout + proc.stderr
    assert (tmp_path / "e" / "boot-before.txt").read_text() == "boot-0\n"
    assert "'--start', 'v2.7.6'" in proc.stdout and "'--boot-before', 'boot-0'" in proc.stdout
    assert (tmp_path / "e" / "boot-candidate.txt").read_text() == boot + "\n"


def test_an_installed_node_gives_the_boot_it_was_installed_with(tmp_path):
    shutil.copy(os.path.join(TESTS, "vm", "after-install.sh"), tmp_path)
    log = tmp_path / "server.log"
    log.touch()
    for name, text in (
            # it reads what is piped into it, as the real one does: else the writer can die of SIGPIPE
            ("vm-ssh.sh", '[ -t 0 ] || cat >/dev/null; case "$*" in *boot_id*) echo boot-0 ;; *"k4all-upgrade plan"*) '
                          'echo \'%s - - [x] "GET /upgrade-graph.json HTTP/1.1" 200 -\' >>%s ;; esac'
             % (WORKER1, log)),
            ("collect.sh", "true")):
        (tmp_path / name).write_text("#!/bin/bash\n%s\n" % text)
        (tmp_path / name).chmod(0o755)
    (tmp_path / "node-checks.py").write_text("import sys; print(sys.argv)")
    (tmp_path / "graph.json").write_text("{}")
    proc = subprocess.run(
        [tmp_path / "after-install.sh"], capture_output=True, text=True, check=False, timeout=HANG,
        env=dict(os.environ, SSH_HOST=WORKER1, VM_JOB="fresh", VM_CANDIDATE="v2.7.7",
                 VM_GRAPH=str(tmp_path / "graph.json"), GRAPH_SERVER_LOG=str(log),
                 EVIDENCE_DIR=str(tmp_path / "e")))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "'--boot-before', 'boot-0'" in proc.stdout and "--start" not in proc.stdout


def test_the_nodes_stay_on_for_a_scenario_until_it_ends_them(lab):
    env = dict(os.environ, C=str(lab), POLL="0.1", CLUSTER_DIR=str(lab / "state"))
    tool = lab / "tests" / "lab" / "lab-cluster.sh"
    subprocess.run([tool, "up", "v2.7.6", "lab-2node"], env=env, check=True, timeout=HANG,
                   stdout=subprocess.DEVNULL)
    assert len(alive(lab)) == 2
    out = subprocess.run([tool, "ssh", "worker1", "hostname"], env=env, check=True, timeout=HANG,
                         capture_output=True, text=True).stdout
    assert out == "kube-%s\n" % WORKER1
    subprocess.run([tool, "down"], env=env, check=True, timeout=HANG)
    assert alive(lab) == []


def test_every_node_reads_one_graph_and_upgrades_on_request_only(lab):
    env = dict(os.environ, C=str(lab), POLL="0.1", CLUSTER_DIR=str(lab / "state"),
               GRAPH_BIND="127.0.0.1", GRAPH_PORT=free_port())
    tool = lab / "tests" / "lab" / "lab-cluster.sh"
    subprocess.run([tool, "up", "v2.7.6", "lab-2node"], env=env, check=True, timeout=HANG,
                   stdout=subprocess.DEVNULL)
    subprocess.run([tool, "serve", lab / "graph.json"], env=env, check=True, timeout=HANG,
                   stdout=subprocess.DEVNULL)
    url = "http://127.0.0.1:%s/upgrade-graph.json" % env["GRAPH_PORT"]
    with urllib.request.urlopen(url) as answer:
        assert json.load(answer) == GRAPH
    for ip in (CONTROL, WORKER1):
        assert (lab / ("config-" + ip)).read_text() == \
            "mode: manual\ngraphUrl: http://10.213.77.1:%s/upgrade-graph.json\n" % env["GRAPH_PORT"]
    subprocess.run([tool, "down"], env=env, check=True, timeout=HANG)
    with pytest.raises(OSError):
        urllib.request.urlopen(url)


def test_a_cluster_hops_to_the_candidate_through_the_operator(lab):
    proc = hop(lab)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert sorted(calls(lab, "fetch")) == ["bootstrap v2.7.6", "worker v2.7.6"]
    assert [c for c in calls(lab, "ssh") if "k4all-upgrade run" in c] == []
    # nothing newer than the candidate, and the whole hop reads it
    served = json.loads((lab / "out.work" / "graph" / "www" / "upgrade-graph.json").read_text())
    assert [r["version"] for r in served["releases"]] == ["v2.7.6", "v2.7.7"]
    digest = "sha256:" + 32 * "07"
    assert (lab / "jobs").read_text().splitlines() == \
        ["hopped v2.7.7 v2.7.6 %s boot-0-%d" % (digest, ip) for ip in (11, 21)]
    got = result(lab)
    assert (got["scenario"], got["fault"], got["version"], got["start"], got["digest"], got["path"],
            got["size"], got["nodes"], got["passed"], got["failures"]) == (
        "hop", "none", "v2.7.7", "v2.7.6", digest, ["v2.7.7"], "lab-2node", 2, True, [])
    # what the run gave to the lab, and not the one that the nodes read
    assert got["graph_sha256"] == hashlib.sha256((lab / "graph.json").read_bytes()).hexdigest()
    # no Ceph was asked for, so none is judged
    assert not {"ceph", "ceph-hop", "guest"} & {c["name"] for c in got["checks"]}
    assert got["node_hops"] == 2 * [{"role": "worker", "seconds": 300}]
    assert all(isinstance(got[key], int) for key in
               ("seconds", "download_seconds", "install_seconds", "hop_seconds"))
    assert [(c["name"], c["result"]) for c in got["checks"]
            if c["node"] == "cluster" and c["name"] != "component"] == [
        (name, "PASS") for name in ("start", "readiness-before", "drain-blocked", "hop", "readiness-after",
                                    "cluster-upgrade", "nodes", "pdb", "old-image", "old-image-avc", "memory")]
    # what the release changes, and this cluster has or does not have
    assert [(c["result"], c["text"]) for c in got["checks"] if c["name"] == "component"] == [
        ("PASS", "headlamp v1 -> v2: installed"),
        ("WARN", "velero v1 -> v2: not installed on this cluster (Skipped), not compared")]
    # who read the graph, and when: a node check counts on it
    assert "GET /upgrade-graph.json" in (lab / "out" / "graph-server.log").read_text()
    assert alive(lab) == []
    assert_nobody_looks_any_more(lab)


def assert_nobody_looks_any_more(lab):
    made = (lab / "looks-made").read_text()
    time.sleep(1.5)
    assert made and (lab / "looks-made").read_text() == made


def test_a_hop_that_does_not_end_well_leaves_nobody_who_looks(lab):
    (lab / "slow").touch()          # it never ends
    assert hop(lab, HOP_TIMEOUT="3").returncode == 1
    assert [c["result"] for c in result(lab)["checks"] if c["name"] == "hop"] == ["FAIL"]
    # and that its nodes never came to the new image is said, not guessed
    [row] = [c for c in result(lab)["checks"] if c["name"] == "old-image"]
    assert row["result"] == "WARN" and "was not seen to leave the old image" in row["text"], row
    assert_nobody_looks_any_more(lab)


def test_a_hop_does_not_take_the_old_manifest_for_the_new_one(lab):
    # with the one from before the hop nothing would seem to change, and nothing be untested
    operator = lab / "operator"
    old = 'elif "get releasemanifest" in args:\n'
    assert operator.read_text().count(old) == 1
    operator.write_text(operator.read_text().replace(old, old + '    if broken("hopped"):\n        sys.exit(1)\n'))
    proc = hop(lab)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    [row] = [c for c in result(lab)["checks"] if c["name"] == "component"]
    assert row["result"] == "WARN" and "could not be read" in row["text"], row


def test_a_hop_that_nobody_looked_at_is_green_and_says_so(lab):
    # the hop itself went well: the gate of a release wants more (lab_gate.py)
    (lab / "nobody-looks").touch()
    (lab / "looks").write_text("#!/bin/sh\nexit 1\n")
    proc = hop(lab, LAST_FOR="2")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    rows = {c["name"]: (c["result"], c["text"]) for c in result(lab)["checks"]}
    assert rows["old-image"][0] == "WARN" and "nobody looked" in rows["old-image"][1]
    assert rows["old-image-avc"][0] == "WARN"


def test_a_component_that_does_not_run_on_the_old_image_makes_the_hop_red(lab):
    (lab / ("fault-" + WORKER1)).touch()
    assert hop(lab).returncode == 1
    [failure] = result(lab)["failures"]
    assert re.match(r"cluster: FAIL old-image +worker1: nmstate \(handler-w\) was not Ready for \d+ s .*"
                    r"CreateContainerError: no such device", failure)


def drain_blocked(lab):
    return [c for c in result(lab)["checks"] if c["name"] == "drain-blocked"]


def test_a_hop_without_a_blocked_drain_says_so(lab):
    assert hop(lab).returncode == 0
    assert drain_blocked(lab) == [{"node": "cluster", "name": "drain-blocked", "result": "PASS",
                                   "text": "none seen, with a look every 1 s"}]


def test_a_drain_that_a_budget_held_for_a_while_is_in_the_result(lab):
    (lab / "sequential").touch()
    proc = hop(lab)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert drain_blocked(lab) == [{
        "node": "cluster", "name": "drain-blocked", "result": "PASS",
        "text": "3 s (+/- 1 s, limit 900 s) DrainBlocked: b: EvictionRefused x/two: needs 1 healthy pods, poll 3"}]


def test_a_wait_for_an_approval_is_not_a_blocked_drain(lab):
    for name in ("sequential", "approval"):
        (lab / name).touch()
    assert hop(lab).returncode == 0
    rows = {c["name"]: (c["result"], c["text"]) for c in result(lab)["checks"]}
    assert rows["drain-blocked"] == ("PASS", "none seen, with a look every 1 s")
    assert rows["approval-wait"] == ("PASS", "3 s (+/- 1 s, limit 900 s) WaitingForApproval: "
                                             "b: EvictionRefused x/two: needs 1 healthy pods, poll 3")


@pytest.mark.parametrize("env,seconds", [({"BLOCKED_LIMIT": "3"}, "3"), ({"HOP_TIMEOUT": "4"}, "2")])
def test_a_drain_still_blocked_at_the_end_is_in_the_result_and_adds_no_failure(lab, env, seconds):
    (lab / "held").touch()
    assert hop(lab, **env).returncode == 1
    # The API server did not answer at the second look: nobody knows, a new spell.
    [before, row] = drain_blocked(lab)
    assert (before["result"], row["result"]) == ("PASS", "WARN")
    assert "then no answer from the API server, DrainBlocked: a budget" in before["text"]
    assert re.fullmatch(seconds + r" s \(.*\), still so at the end of the hop, DrainBlocked: a budget", row["text"])
    [failure] = result(lab)["failures"]
    assert failure.startswith("cluster: FAIL hop ")


@pytest.mark.parametrize("broken,env,want", [
    ("other-release", {"START_TIMEOUT": "2"}, "can-start .*b runs v2.7.5, not v2.7.6"),
    ("blocker", {}, "readiness-before.*b: PDBNeverAllows x/stuck"),
    ("hold", {}, "hop .*Failed: w: HOLD: no space"),
    ("held", {"BLOCKED_LIMIT": "1"}, "hop .*DrainBlocked: a budget"),
    ("slow", {"HOP_TIMEOUT": "2"}, "hop .*not over after 2s: Progressing: draining w"),
    ("slow", {"UPGRADE_TIMEOUT": "6"}, "hop: not done after 6s"),
    ("late-blocker", {}, "readiness-after.*b: PDBNeverAllows x/stuck"),
    ("cordoned", {}, "nodes .*b: cordoned"),
    ("red-" + WORKER1, {}, "worker1: FAIL pods"),
])
def test_a_hop_that_goes_wrong_is_red_and_says_why(lab, broken, env, want):
    (lab / broken).touch()
    proc = hop(lab, **env)
    assert proc.returncode == 1
    got = result(lab)
    assert got["passed"] is False
    assert any(re.search(want, line) for line in got["failures"]), got
    ended = broken in ("late-blocker", "cordoned", "red-" + WORKER1)
    assert (got["hop_seconds"] is not None) is ended
    # nothing is asked of the cluster when the hop could not end
    target = [c for c in calls(lab, "ssh") if "targetRelease" in c]
    assert len(target) == (0 if broken in ("blocker", "other-release") else 1)
    for name in ("control", "worker1"):
        assert (lab / "out" / "evidence" / name).is_dir()
    assert alive(lab) == []


def test_a_hop_can_be_broken_on_purpose(lab):
    assert hop(lab, LAB_FAULT="stuck-pdb").returncode == 1      # the stand-in has no drain
    assert result(lab)["failures"] == [
        "the fault stuck-pdb broke nothing: readiness-before is not red"]
    applied = list(yaml.safe_load_all((lab / "applied").read_text()))
    assert [doc["kind"] for doc in applied] == ["Namespace", "Deployment", "PodDisruptionBudget"]
    [_, deployment, budget] = applied
    assert deployment["spec"]["template"]["spec"]["nodeSelector"] == {
        "kubernetes.io/hostname": "kube-" + WORKER1}
    assert budget["spec"]["minAvailable"] == deployment["spec"]["replicas"] == 1


def test_a_service_that_fails_at_boot_can_be_left_on_a_worker(lab):
    assert hop(lab, LAB_FAULT="failed-unit").returncode == 1    # nor a boot
    # and its node checks have no systemd
    assert result(lab)["failures"] == ["the fault failed-unit proved nothing: there is no verdict of systemd"]
    assert result(lab)["fault"] == "failed-unit"
    assert "ExecStart=/usr/bin/false" in (lab / ("fault-" + WORKER1)).read_text()


def test_the_new_virt_handler_can_be_kept_from_starting_on_a_worker(tmp_path):
    """The command that lab-hop.sh sends, here on a directory: the pod that runs keeps what it
    has, no container starts with it, and nothing of it is outside /run, which the reboot empties."""
    with open(os.path.join(TESTS, "lab", "lab-hop.sh"), encoding="utf-8") as fh:
        [command] = re.findall(r"sudo sh -c '(cd /run [^']*)'", fh.read().replace("\\\n", ""))
    (tmp_path / "kubevirt-libvirt-runtimes").mkdir()
    (tmp_path / "kubevirt-libvirt-runtimes" / "socket").touch()
    subprocess.run(["sh", "-c", command.replace("/run ", str(tmp_path) + " ")], check=True)
    assert (tmp_path / "k4all-lab-fault" / "socket").exists()
    with pytest.raises(OSError, match="Too many levels of symbolic links"):
        os.stat(tmp_path / "kubevirt-libvirt-runtimes")
    # without the directory there is no KubeVirt, and the fault must not look as if it worked
    assert subprocess.run(["sh", "-c", command.replace("/run ", str(tmp_path / "k4all-lab-fault") + " ")],
                          check=False, capture_output=True).returncode != 0


def test_a_hop_without_the_digest_of_the_candidate_is_not_checked(lab):
    # node-checks.py compares no image without one, and would be green
    (lab / "state").mkdir()
    (lab / "state" / "nodes").write_text("control\n")
    (lab / "state" / "graph").mkdir()
    (lab / "state" / "graph" / "pid").write_text("0")
    graph = json.loads(json.dumps(GRAPH))
    del graph["releases"][1]["indexDigest"]
    (lab / "graph.json").write_text(json.dumps(graph))
    proc = subprocess.run(
        [lab / "tests" / "lab" / "lab-cluster.sh", "check", "v2.7.7", lab / "graph.json", lab / "out",
         "v2.7.6"], capture_output=True, text=True, check=False, timeout=HANG,
        env=dict(os.environ, C=str(lab), CLUSTER_DIR=str(lab / "state")))
    assert proc.returncode == 1 and calls(lab, "check") == []
    assert "digest" in (lab / "state" / "failures").read_text()


def test_a_candidate_that_the_start_cannot_reach_installs_nothing(lab):
    proc = hop(lab, START="v2.7.8")
    assert proc.returncode != 0 and "not older" in proc.stderr
    assert calls(lab, "install") == []


def test_a_worker_s_evidence_has_the_cluster_s_objects(tmp_path):
    # only the control plane can read them
    shutil.copy(os.path.join(TESTS, "vm", "collect.sh"), tmp_path)
    fake = tmp_path / "vm-ssh.sh"
    fake.write_text('#!/bin/bash\necho "$SSH_HOST"\n')
    fake.chmod(0o755)
    env = dict(os.environ, SSH_HOST=WORKER1)
    for cluster, want in ((CONTROL, CONTROL), (None, WORKER1)):
        subprocess.run([tmp_path / "collect.sh", tmp_path / "e"], check=True,
                       stdout=subprocess.DEVNULL,
                       env=dict(env, **({"CLUSTER_SSH_HOST": cluster} if cluster else {})))
        for name, host in (("pods.json", want), ("releasemanifest.json", want),
                           ("status.json", WORKER1), ("selinux.txt", WORKER1)):
            assert (tmp_path / "e" / name).read_text() == host + "\n", name


def test_the_journal_in_the_evidence_has_no_join_token(tmp_path):
    shutil.copy(os.path.join(TESTS, "vm", "collect.sh"), tmp_path)
    fake = tmp_path / "vm-ssh.sh"
    fake.write_text('#!/bin/bash\necho "[bootstrap-token] Using token: abcdef.0123456789abcdef"\n'
                    'echo "COMMAND=/usr/sbin/bash -c \'%s\'"\n' % JOIN)
    fake.chmod(0o755)
    subprocess.run([tmp_path / "collect.sh", tmp_path / "e"], check=True,
                   stdout=subprocess.DEVNULL)
    with gzip.open(tmp_path / "e" / "journal.txt.gz", "rt") as fh:
        journal = fh.read()
    assert "Using token: ***" in journal and "--token ***" in journal
    assert "0123456789abcdef" not in journal


@pytest.mark.parametrize("answer,want,lost", [
    ("echo 'audit: avc:  denied  { x }'; echo other", "## boot 0 %s audit-lines=2\naudit: avc:  denied  { x }\n", False),
    ("echo 'audit: op=setxattr invalid_context=\"x\"'; echo other",
     "## boot 0 %s audit-lines=2\naudit: op=setxattr invalid_context=\"x\"\n", False),
    ("echo other", "## boot 0 %s audit-lines=1\n", False),
    ("echo 'audit: avc:  denied  { x }'; exit 255", None, True),      # the connection broke
])
def test_a_failed_read_of_the_denials_is_kept(tmp_path, answer, want, lost):
    shutil.copy(os.path.join(TESTS, "vm", "collect.sh"), tmp_path)
    fake = tmp_path / "vm-ssh.sh"
    fake.write_text('#!/bin/bash\ncase "$*" in *list-boots*) echo " 0 %s Thu" ;; *TRANSPORT=audit*) %s ;; esac\n'
                    % (32 * "a", answer))
    fake.chmod(0o755)
    subprocess.run([tmp_path / "collect.sh", tmp_path / "e"], check=True, stdout=subprocess.DEVNULL)
    if want:
        assert (tmp_path / "e" / "avc.txt").read_text() == want % (32 * "a")
    assert (tmp_path / "e" / "avc.txt.err").exists() is lost


@pytest.mark.parametrize("kind", [None, "worker"])
def test_each_kind_of_node_has_its_own_iso(tmp_path, kind):
    src = tmp_path / "src"
    src.mkdir()
    for name in ("bootstrap", "worker"):
        (src / ("k4all-%s-v2.7.6-x86_64.iso.zst" % name)).write_text(name)
    (tmp_path / "zstd").write_text('#!/bin/bash\ncat >"${@: -1}"\n')
    (tmp_path / "zstd").chmod(0o755)
    proc = subprocess.run([os.path.join(TESTS, "vm", "fetch-iso.sh"), "dir", src, tmp_path / "out"],
                          capture_output=True, text=True, check=True,
                          env=dict(os.environ, PATH="%s:%s" % (tmp_path, os.environ["PATH"]),
                                   **({"ISO_KIND": kind} if kind else {})))
    with open(proc.stdout.splitlines()[-1], encoding="utf-8") as fh:
        assert fh.read() == (kind or "bootstrap")
