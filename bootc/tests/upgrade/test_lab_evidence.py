"""What a hop and a sync of the lab leave for a person to read, and no check judges: etcd's
log (bootc/tests/lab/lab-keep-ceph-logs.sh) and the list of Rook's own log files, before and
after (lab-workloads.sh). Offline, on the stand-ins of the scenarios' own tests."""

import os
import shutil
import subprocess

import pytest

import test_lab_cluster as cluster
import test_lab_sync as base
import test_lab_sync_ceph as sick
import test_lab_workloads as hop
from conftest import REPO
from test_lab_redact import LEAKS, assert_clean, redact
from test_lab_sync import START, lab, world  # noqa: F401
from test_lab_sync_golden import golden  # noqa: F401
from test_lab_workloads import world as hop_world  # noqa: F401

LIST = "sudo ls -l --time-style=full-iso /var/lib/rook/rook-ceph/log"
# In front of a scenario's own stand-in for SSH: the two questions, and what else goes to the
# keeper of the logs. With $C/silent no node answers them, nor the keeper where no sampler
# needs its answer.
SSH = r"""#!/bin/bash
case "$*" in
*"sh -s collect etcd" | *"/var/lib/rook"*)
    echo "ssh $SSH_HOST $*" >>"$C/calls"
    [ ! -e "$C/silent" ] || exit 255
    echo "$SSH_HOST $([ -e "$C/hopped" ] || [ -e "$C/synced" ] && echo after || echo before) $(cat "$C/leaks")"
    exit ;;
"sudo sh -s")
    echo "keep $SSH_HOST" >>"$C/calls"
    [ ! -e "$C/silent" ] || [ -e "$C/ceph" ] || exit 255 ;;
esac
exec "$(dirname "$0")/vm-ssh.scenario" "$@"
"""


def run(request, name):
    """One of the four scenarios, with nodes that answer, or are silent."""
    def ready(directory):
        ssh = directory / "tests" / "vm" / "vm-ssh.sh"
        ssh.rename(ssh.with_name("vm-ssh.scenario"))
        ssh.write_text(SSH)
        ssh.chmod(0o755)
        (directory / "leaks").write_text(LEAKS)
        return directory
    if name.startswith("hop"):
        there = ready(request.getfixturevalue("hop_world" if name == "hop-ceph" else "lab"))
        return there, lambda: hop.ceph_hop(there) if name == "hop-ceph" else cluster.hop(there)
    there = request.getfixturevalue("world")
    if name == "sync-ceph":
        there = ready(sick.ceph_world(there))
        return there, lambda: sick.ceph_sync(there)
    ready(there)
    return there, lambda: base.sync(there)


SCENARIOS = ["hop", "hop-ceph", "sync", "sync-ceph"]


@pytest.mark.parametrize("name", SCENARIOS)
def test_a_hop_and_a_sync_leave_etcds_log_and_the_list_of_rooks(request, tmp_path, name):
    there, start = run(request, name)
    proc = start()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    evidence = there / "out" / "evidence"
    etcd = evidence / "control" / "etcd.log"
    assert etcd.read_text().startswith(cluster.CONTROL + " after ")
    lists = [evidence / "cluster" / ("rook-logs-%s.txt" % when) for when in ("before", "after")]
    if name.endswith("ceph"):
        for path, when in zip(lists, ("before", "after")):
            assert [row.split(";")[0].rsplit(" ", 1)[0] for row in path.read_text().splitlines()] == [
                word for node, ip in (("control", cluster.CONTROL), ("worker1", cluster.WORKER1), ("worker2", cluster.WORKER2))
                for word in ("##", "%s %s" % (ip, when))]
    else:
        assert not any(path.exists() for path in lists)
    # names, sizes and times: a log of Rook can hold keys
    asked = [c.split(" ", 1)[1] for c in cluster.calls(there, "ssh") if "/var/lib/rook" in c]
    assert set(asked) <= {LIST} and len(asked) == (6 if name.endswith("ceph") else 0)
    # what the job does before it uploads anything
    assert redact("tree", there / "out", tmp_path=tmp_path).returncode == 0
    for path in [etcd] + [path for path in lists if path.exists()]:
        assert "***" in path.read_text()
        assert_clean(path.read_text())


@pytest.mark.parametrize("name", SCENARIOS)
def test_nodes_that_do_not_give_them_change_no_result(request, name):
    there, start = run(request, name)
    (there / "silent").touch()
    proc = start()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    got = cluster.result(there)
    assert (got["passed"], got["failures"]) == (True, [])
    assert "control: not all of etcd's log" in proc.stdout


def test_a_hop_keeps_the_log_of_the_etcd_from_before_it(request):
    # without workloads nothing else keeps it: a new manifest of etcd is a new pod
    there, start = run(request, "hop")
    assert start().returncode == 0
    calls = (there / "calls").read_text().splitlines()
    [kept] = [i for i, call in enumerate(calls) if call == "keep " + cluster.CONTROL]
    [asked] = [i for i, call in enumerate(calls) if "targetRelease" in call]
    assert kept < asked


def test_the_hop_before_a_sync_has_its_own_list_of_rooks_logs(golden, world):  # noqa: F811
    sick.ceph_world(world)
    golden(START + "/lab-3node/ceph-vm")
    proc = sick.ceph_sync(world, START)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    for out in (world / "out" / "hop", world / "out"):
        for when in ("before", "after"):
            assert (out / "evidence" / "cluster" / ("rook-logs-%s.txt" % when)).read_text().startswith("## control\n")


def test_the_log_of_etcd_outlives_its_pod_and_a_rotation(tmp_path):
    with open(os.path.join(REPO, "bootc", "tests", "lab", "lab-keep-ceph-logs.sh"), encoding="utf-8") as fh:
        script = fh.read().replace("/var/log", str(tmp_path))

    def keep(*args):
        return subprocess.run(["sh", "-s", *args], input=script, text=True, check=True, capture_output=True).stdout
    assert keep("collect", "etcd") == ""                # a worker
    old, new = (tmp_path / "pods" / ("kube-system_etcd-kube-bootstrap-a_%s" % uid) / "etcd" for uid in ("u1", "u2"))
    mon = tmp_path / "pods" / "rook-ceph_rook-ceph-mon-a-x_u3" / "mon"
    for directory in (old, new, mon):
        directory.mkdir(parents=True)
    (mon / "0.log").write_text("of the mon\n")
    (old / "0.log").write_text("x" * 5_000_000 + "\nbefore the hop\n")
    assert keep() == ""
    with open(old / "0.log", "a", encoding="utf-8") as fh:
        fh.write("the drain\n")
    shutil.rmtree(old.parent)                           # etcd has another manifest
    (new / "0.log").write_text("slow fdatasync\n")
    (new / "0.log").rename(new / "0.log.20261225-110555")
    (new / "0.log").write_text("after the rotation\n")
    # what the kubelet packed, or is packing, is no plain log
    (new / "0.log.20261225-100555.gz").write_text("packed\n")
    kept = keep("collect", "etcd")
    assert kept.count("## etcd-kube-bootstrap-a.") == 3
    assert kept.count("before the hop\nthe drain\n") == kept.count("slow fdatasync\n") == 1
    assert "after the rotation\n" in kept and "packed" not in kept and "of the mon" not in kept
    assert kept.count("x") < 5_000_000                  # the end of each, 5 MB
    # the logs of Ceph have their own files
    assert "of the mon\n" in keep("collect") and "etcd" not in keep("collect")
