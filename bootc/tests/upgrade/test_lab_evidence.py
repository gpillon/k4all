"""What a hop and a sync of the lab leave for a person to read, and no check judges: etcd's
log (bootc/tests/lab/lab-keep-ceph-logs.sh) and the list of Rook's own log files, before and
after (lab-workloads.sh). Offline, on the stand-ins of the scenarios' own tests."""

import itertools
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
# The names of the crash dumps. This one is judged: it is the line `ceph-crash`
DUMPS = "sudo find /var/lib/rook/rook-ceph -maxdepth 3 "
# In front of a scenario's own stand-in for SSH: these questions, and the keeper of the logs
# before a hop (the sampler sends it together with lab-look.sh). With $C/silent they fail, and
# with $C/hangs they do not end: a node that nobody stopped says "gave up".
SSH = r"""#!/bin/bash
no_answer() {
    [ ! -e "$C/hangs" ] || { command sleep 15; echo "gave up $SSH_HOST $*" >>"$C/calls"; exit 255; }
    [ ! -e "$C/silent" ] || exit 255
}
case "$*" in
*"get cephcluster"*) echo "look at Ceph" >>"$C/calls" ;;
*"sh -s collect etcd" | *"/var/lib/rook"*)
    echo "ssh $SSH_HOST $*" >>"$C/calls"
    no_answer "$@"
    echo "$SSH_HOST $([ -e "$C/hopped" ] || [ -e "$C/synced" ] && echo after || echo before) $(cat "$C/leaks")"
    exit ;;
"sudo sh -s")
    script=$(cat)
    if [[ $script != *lab-look.sh* ]]; then
        echo "keep $SSH_HOST" >>"$C/calls"
        no_answer "$@"
    fi
    exec "$(dirname "$0")/vm-ssh.scenario" "$@" <<<"$script" ;;
esac
exec "$(dirname "$0")/vm-ssh.scenario" "$@"
"""


# The limits of these questions, 30 and 90 s, are 1 s here.
TIMEOUT = cluster.TIMEOUT.replace("#!/bin/bash\n", """#!/bin/bash
case "$1" in 30 | 90) shift; set -- 1 "$@" ;; esac
""", 1)


def ready(directory):
    ssh = directory / "tests" / "vm" / "vm-ssh.sh"
    ssh.rename(ssh.with_name("vm-ssh.scenario"))
    ssh.write_text(SSH)
    ssh.chmod(0o755)
    (directory / "leaks").write_text(LEAKS)
    return directory


def run(request, name):
    """One of the four scenarios, with nodes that answer, or do not."""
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
    # names, sizes and times: a log of Rook can hold keys, and so can a dump
    asked = [c.split(" ", 1)[1] for c in cluster.calls(there, "ssh") if "/var/lib/rook" in c]
    dumps = [c for c in asked if c.startswith(DUMPS)]
    assert all("-name '*Z_*'" in c and "-exec" not in c and ";" not in c for c in dumps)
    assert (asked.count(LIST), len(dumps), len(asked)) == ((6, 3, 9) if name.endswith("ceph") else (0, 0, 0))
    # they answered, and named no dump
    assert crashes(there) == ([("PASS", "crashes of Ceph: none, on 3 nodes")] if name.endswith("ceph") else [])
    # what the job does before it uploads anything
    assert redact("tree", there / "out", tmp_path=tmp_path).returncode == 0
    for path in [etcd] + [path for path in lists if path.exists()]:
        assert "***" in path.read_text()
        assert_clean(path.read_text())


@pytest.mark.parametrize("how", ["silent", "hangs"])
@pytest.mark.parametrize("name", SCENARIOS)
def test_nodes_that_do_not_give_them_change_no_result(request, name, how):
    there, start = run(request, name)
    (there / how).touch()
    if how == "hangs":
        (there / "bin" / "timeout").write_text(TIMEOUT)
    proc = start()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    got = cluster.result(there)
    assert (got["passed"], got["failures"]) == (True, [])
    assert "control: not all of etcd's log" in proc.stdout
    # but nobody knows then whether a daemon crashed, and the promotion wants to know
    unread = ("WARN", "the crash dumps on control, worker1, worker2 could not be read")
    assert [(result, text[-len(unread[1]):]) for result, text in crashes(there)] == (
        [unread] if name.endswith("ceph") else [])
    # each was asked, and none was waited for until it gave up
    asked = cluster.calls(there, "keep") + [c for c in cluster.calls(there, "ssh") if "etcd" in c or "/var/lib/rook" in c]
    assert len(asked) == {"hop": 2, "hop-ceph": 11, "sync": 1, "sync-ceph": 10}[name]
    assert cluster.calls(there, "gave up") == []
    assert name.startswith("sync") or [c for c in cluster.calls(there, "ssh") if "targetRelease" in c]


def crashes(there):
    return [(c["result"], c["text"]) for c in cluster.result(there)["checks"] if c["name"] == "ceph-crash"]


def order(there):
    """What was asked for, the health of Ceph or Rook's logs, each once for as long as it was only that."""
    asked = ["Ceph" if call == "look at Ceph" else "list" for call in (there / "calls").read_text().splitlines()
             if call == "look at Ceph" or LIST in call]
    return [what for what, _ in itertools.groupby(asked)]


@pytest.mark.parametrize("name", ["hop-ceph", "sync-ceph"])
def test_the_list_after_is_from_after_the_wait_for_ceph(request, name):
    # Rook deletes the file when it moves its daemons, which a list from before that does not show
    there, start = run(request, name)
    assert start().returncode == 0
    assert order(there) == 2 * ["Ceph", "list"]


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
    proc = sick.ceph_sync(ready(world), START)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert order(world) == 4 * ["Ceph", "list"]
    for out in (world / "out" / "hop", world / "out"):
        for when in ("before", "after"):
            assert (out / "evidence" / "cluster" / ("rook-logs-%s.txt" % when)).read_text().startswith("## control\n")


def keep(tmp_path, *args):
    with open(os.path.join(REPO, "bootc", "tests", "lab", "lab-keep-ceph-logs.sh"), encoding="utf-8") as fh:
        script = fh.read().replace("/var/log", str(tmp_path))
    return subprocess.run(["sh", "-s", *args], input=script, text=True, check=True, capture_output=True).stdout


def test_the_log_of_etcd_outlives_its_pod_and_a_rotation(tmp_path):
    assert keep(tmp_path, "collect", "etcd") == ""                # a worker
    old, new = (tmp_path / "pods" / ("kube-system_etcd-kube-bootstrap-a_%s" % uid) / "etcd" for uid in ("u1", "u2"))
    mon = tmp_path / "pods" / "rook-ceph_rook-ceph-mon-a-x_u3" / "mon"
    for directory in (old, new, mon):
        directory.mkdir(parents=True)
    (mon / "0.log").write_text("of the mon\n")
    (old / "0.log").write_text("before the hop\n")
    assert keep(tmp_path) == ""
    with open(old / "0.log", "a", encoding="utf-8") as fh:
        fh.write("the drain\n")
    shutil.rmtree(old.parent)                           # etcd has another manifest
    (new / "0.log").write_text("slow fdatasync\n")
    (new / "0.log").rename(new / "0.log.20261225-110555")
    (new / "0.log").write_text("after the rotation\n")
    # what the kubelet packed, or is packing, is no plain log
    (new / "0.log.20261225-100555.gz").write_text("packed\n")
    kept = keep(tmp_path, "collect", "etcd")
    assert kept.count("## etcd-kube-bootstrap-a.") == 3
    assert kept.count("before the hop\nthe drain\n") == kept.count("slow fdatasync\n") == 1
    assert "after the rotation\n" in kept and "packed" not in kept and "of the mon" not in kept
    # the logs of Ceph have their own files, the last 5 MB of each
    (mon / "0.log").write_text("y" * 5_000_000 + "of the mon\n")
    ceph = keep(tmp_path, "collect")
    assert "of the mon\n" in ceph and ceph.count("y") < 5_000_000 and "etcd" not in ceph


def test_a_cut_of_etcds_log_loses_the_oldest_and_says_so(tmp_path):
    log = tmp_path / "pods" / "kube-system_etcd-a_u1" / "etcd"
    log.mkdir(parents=True)
    # not in the order of their names, nor of their inodes
    ages = {"0": 3, "1": 1, "2": 4, "3": 2}
    for name, age in ages.items():
        path = log / (name + ".log")
        path.write_text("first of %s\n" % name + 8_000_000 * name + "\nlast of %s\n" % name)
        os.utime(path, (1_800_000_000 - age, 1_800_000_000 - age))
    keep(tmp_path)
    lines = keep(tmp_path, "collect", "etcd").splitlines()
    assert [line for line in lines if line.startswith(("first", "last"))] == [
        "first of 1", "last of 1", "first of 3", "last of 3", "last of 0"]
    heads = [line for line in lines if line.startswith("## ")]
    size = (log / "0.log").stat().st_size
    assert len(heads) == 3 and ["without" in head for head in heads] == [False, False, True]
    assert heads[2].endswith(", without its first %d bytes, and without what is older" % (3 * size - 20_000_000))
    assert sum(len(line) + 1 for line in lines if not line.startswith("## ")) == 20_000_000
