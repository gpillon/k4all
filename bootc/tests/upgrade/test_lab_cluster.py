"""The multi-node install of the lab runner (bootc/tests/lab/lab-cluster.sh,
lab-install.sh), offline: the real scripts between stand-ins for the install
of one node, the SSH connection and the VM test's checks."""

import base64
import gzip
import json
import os
import shutil
import subprocess
import time

import pytest

from conftest import REPO

TESTS = os.path.join(REPO, "bootc", "tests")
CONTROL, WORKER1, WORKER2 = "10.213.77.11", "10.213.77.21", "10.213.77.22"
JOIN = ("kubeadm join 10.213.77.11:6443 --token abcdef.0123456789abcdef "
        "--discovery-token-ca-cert-hash sha256:" + "ab" * 32)

# $C is the world: "calls", "joined" (addresses), and what is broken.
FAKES = {
    "test-iso-install.sh": r"""
echo "install $NODE_ROLE $NET_TAP $SSH_HOST $(basename "$1")" >>"$C/calls"
echo "console of $SSH_HOST" >"$WORK_DIR/boot-serial.log"
[ ! -e "$C/install-fails-$SSH_HOST" ] || { echo "no disk"; exit 1; }
INSTALL_RESULT=$([ -e "$C/unhealthy-$SSH_HOST" ] && echo 1 || echo 0) bash -c "$AFTER_INSTALL"
echo $$ >>"$C/vms"
exec sleep 60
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
*"get nodes"*)
    echo "kube-bootstrap-a Ready control-plane 5m v1.36.7"
    while read -r ip; do echo "kube-$ip Ready <none> 1m v1.36.7"; done <"$C/joined" ;;
hostname) echo "kube-$SSH_HOST" ;;
esac
""",
    "vm/after-install.sh": r"""
echo "check $SSH_HOST cluster=$CLUSTER_SSH_HOST nodes=$VM_NODES" >>"$C/calls"
mkdir -p "$EVIDENCE_DIR"
if [ -e "$C/red-$SSH_HOST" ]; then
    echo "FAIL pods               x/y Pending" >"$EVIDENCE_DIR/checks.txt"; exit 1
fi
echo "PASS: 0 check(s) failed" >"$EVIDENCE_DIR/checks.txt"
""",
    "vm/collect.sh": 'mkdir -p "$1"; echo "$SSH_HOST" >"$1/journal.txt.gz"\n',
}


@pytest.fixture
def lab(tmp_path):
    tests = tmp_path / "tests"
    (tests / "vm").mkdir(parents=True)
    shutil.copytree(os.path.join(TESTS, "lab"), tests / "lab")
    for name, text in FAKES.items():
        (tests / name).write_text("#!/bin/bash\n" + text)
        (tests / name).chmod(0o755)
    (tmp_path / "join").write_text(JOIN + " \n")
    for name in ("joined", "calls", "vms"):
        (tmp_path / name).touch()
    return tmp_path


def install(lab, size="lab-3node", **env):
    return subprocess.run(
        [lab / "tests" / "lab" / "lab-install.sh", "v2.7.6", size, lab / "graph.json", lab / "out"],
        capture_output=True, text=True, check=False, timeout=60,
        env=dict(os.environ, C=str(lab), POLL="0.1", READY_TIMEOUT="2", **env))


def result(lab):
    return json.loads((lab / "out" / "result.json").read_text())


def calls(lab, what):
    return [line[len(what) + 1:] for line in (lab / "calls").read_text().splitlines()
            if line.startswith(what + " ")]


def alive(lab):
    return [pid for pid in (lab / "vms").read_text().split() if os.path.exists("/proc/%s/exe" % pid)]


@pytest.mark.parametrize("size,workers", [("lab-3node", [WORKER1, WORKER2]),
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
    time.sleep(0.2)
    assert alive(lab) == []


def test_a_red_node_does_not_hide_the_others(lab):
    (lab / ("red-" + CONTROL)).touch()
    install(lab)
    assert len(calls(lab, "check")) == 3
    assert result(lab)["failures"] == ["control: FAIL pods               x/y Pending"]


def test_the_nodes_stay_on_for_a_scenario_until_it_ends_them(lab):
    env = dict(os.environ, C=str(lab), POLL="0.1", CLUSTER_DIR=str(lab / "state"))
    tool = lab / "tests" / "lab" / "lab-cluster.sh"
    subprocess.run([tool, "up", "v2.7.6", "lab-2node"], env=env, check=True, timeout=30,
                   stdout=subprocess.DEVNULL)
    assert len(alive(lab)) == 2
    out = subprocess.run([tool, "ssh", "worker1", "hostname"], env=env, check=True, timeout=30,
                         capture_output=True, text=True).stdout
    assert out == "kube-%s\n" % WORKER1
    subprocess.run([tool, "down"], env=env, check=True, timeout=30)
    assert alive(lab) == []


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
