# SPDX-License-Identifier: GPL-3.0-or-later
"""kubeadm init, the wait for a Ready node and the automatic join say at the
login prompt that they do not go on, and take it back once they do.

The scripts run for real below a temporary root (the Node of
test_no_keepalived.py), with fakes for kubeadm, kubectl and the join.
"""

import base64
import json
import os
import subprocess
import time

import pytest

from test_no_keepalived import Node, config
from test_restore_scripts import BIN, BOOTC, YQ, fake, read

INIT = os.path.join(BIN, "overrides", "bootstrap", "setup-k8s-init.sh")
READY = os.path.join(BIN, "node-ready-and-schedulable.sh")
JOIN = os.path.join(BIN, "overrides", "control-worker", "auto-join.sh")
CONTROL_JOIN = os.path.join(BIN, "overrides", "control", "join_cluster.sh")
RESET = "kubeadm reset --force"

pytestmark = pytest.mark.skipif(
    YQ is None, reason="needs mikefarah yq v4 (K4ALL_TEST_YQ or PATH)")


@pytest.fixture
def node(tmp_path):
    node = Node(tmp_path)
    for d in ("etc/bash_completion.d", "etc/kubernetes", "home/core"):
        (node.root / d).mkdir(parents=True)
    (node.root / "etc/node-type").write_text("bootstrap\n")
    (node.root / "etc/k4all-config.yaml").write_text(config("none"))
    (node.root / "etc/k8s-config.yaml").write_text(
        "kind: ClusterConfiguration\n---\nkind: KubeletConfiguration\n")
    fake(node.bin, "kubelet", "echo Kubernetes v1.36.0")
    fake(node.bin, "kubectl", "exit 0")
    fake(node.bin, "chown", "exit 0")
    fake(node.bin, "sleep", "exit 0")
    tool(node, 0)
    return node


def tool(node, rc, says=""):
    """k4all-upgrade check-endpoint: it reports its own error."""
    error = node.root / "run/k4all/first-boot-error"
    fake(node.root / "usr/local/bin", "k4all-upgrade", """\
        [ -z "%s" ] || { mkdir -p "%s"; echo "%s" > "%s"; }
        exit %d
        """ % (says, error.parent, says, error, rc))


def kubeadm(node, rc):
    fake(node.bin, "kubeadm", """\
        echo "kubeadm $*" >> "%s"
        [ %d = 0 ] || exit %d
        echo conf > "%s/etc/kubernetes/admin.conf"
        """ % (node.calls, rc, rc, node.root))


# --- kubeadm init ----------------------------------------------------------------
def test_a_failed_kubeadm_init_is_said_until_a_try_works(node):
    kubeadm(node, 1)
    assert node.run(INIT).returncode == 1
    said = node.stopped()
    assert "this command failed: kubeadm init --config /etc/k8s-config.yaml" in said
    assert "journalctl -u fck8s-k8s-setup-init" in said
    assert "tried again every 30 seconds" in said
    assert RESET + " && rm -f /opt/k4all/setup-ph3.done && reboot" in said

    kubeadm(node, 0)
    proc = node.run(INIT)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (node.root / "opt/k4all/k8s-setup-init.done").exists()
    assert node.stopped() is None


def test_the_endpoint_check_keeps_its_own_words(node):
    kubeadm(node, 0)
    tool(node, 1, "the name does not resolve")
    assert node.run(INIT).returncode == 1
    assert (node.root / "run/k4all/first-boot-error").read_text() == \
        "the name does not resolve\n"
    assert not [c for c in node.ran() if c.startswith("kubeadm init")]


def test_a_restored_cluster_is_never_told_to_reset(node):
    # admin.conf is not in the backup: the kubeconfig cannot be copied.
    (node.root / "opt/k4all/restore-bootstrap-cluster.flag").touch()
    (node.root / "opt/k4all/restore-source.txt").write_text("a backup\n")
    (node.root / "var/lib/kubelet").mkdir()
    (node.root / "var/lib/kubelet/config.yaml").touch()
    assert node.run(INIT).returncode == 1
    said = node.stopped()
    assert "this command failed: cp " in said and RESET not in said


# --- the wait for a Ready node ------------------------------------------------------
def not_ready(node, tries):
    """kubectl answers with a Ready node after ``tries`` polls."""
    nodes = {"items": [{"metadata": {"name": "node-1"}, "spec": {},
                        "status": {"conditions": [{"type": "Ready", "status": "True"}]}}]}
    count = node.root / "tmp/polls"
    fake(node.bin, "kubectl", """\
        case "$*" in *json*) ;; *) echo "node-1 NotReady"; exit 0 ;; esac
        echo x >> "%s"
        [ "$(wc -l < "%s")" -gt %d ] && echo '%s' || echo '{"items": []}'
        # what the user sees while it waits
        [ ! -e "%s" ] || cp "%s" "%s"
        """ % (count, count, tries, json.dumps(nodes),
               *[node.root / "run/k4all/first-boot-error"] * 2, node.root / "tmp/seen"))
    return node.root / "tmp/seen"


def test_a_node_that_does_not_get_ready_is_said_while_it_waits(node, monkeypatch):
    monkeypatch.setenv("REPORT_AFTER", "0")
    seen = not_ready(node, 3)
    proc = node.run(READY)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    text = seen.read_text()
    assert "No node is Ready and schedulable" in text and "node-1 NotReady" in text
    assert "goes on by itself" in text
    assert "journalctl -u fck8s-node-ready-and-schedulable" in text
    assert node.ran().count("agetty --reload") == 2, "said once, taken back once"
    assert node.stopped() is None


@pytest.mark.parametrize("case", ["early", "in use", "a control plane"])
def test_the_wait_is_not_said(node, monkeypatch, case):
    monkeypatch.setenv("REPORT_AFTER", "600" if case == "early" else "0")
    if case == "in use":        # the unit runs at every boot
        (node.root / "opt/k4all/operator-deployed.done").touch()
    if case == "a control plane":
        (node.root / "etc/node-type").write_text("control\n")
    seen = not_ready(node, 3)
    assert node.run(READY).returncode == 0
    assert not seen.exists() and "agetty --reload" not in node.ran()


# --- the automatic join -------------------------------------------------------------
@pytest.fixture
def joining(node):
    command = "kubeadm join 192.0.2.10:6443 --token abcdef.0123456789abcdef " \
        "--discovery-token-ca-cert-hash sha256:" + "a" * 64
    (node.root / "etc/node-type").write_text("worker\n")
    (node.root / "etc/k4all-config.json").write_text(json.dumps(
        {"autoJoin": base64.b64encode(command.encode()).decode()}))
    join(node, 1)
    return node


def join(node, rc, script=""):
    fake(node.root / "var/opt/k4all/bin", "join_cluster.sh", script + "\nexit %d\n" % rc)


def test_a_failed_join_is_said_until_it_works(joining):
    assert joining.run(JOIN).returncode == 1
    said = joining.stopped()
    assert "could not join the cluster" in said and "generate_join.sh" in said
    assert "journalctl -u fck8s-auto-join" in said
    join(joining, 0)
    assert joining.run(JOIN).returncode == 0
    assert joining.stopped() is None


def test_a_join_command_over_many_lines_is_taken(joining):
    # printf writes line by line: with these lines it is still writing when a
    # reader that stops at the match is gone.
    path = joining.root / "etc/k4all-config.json"
    command = base64.b64decode(json.loads(path.read_text())["autoJoin"]).decode()
    command = command.replace(" --", " \\\n    --") + "\n" + "#\n" * 20000
    path.write_text(json.dumps({"autoJoin": base64.b64encode(command.encode()).decode()}))
    join(joining, 0)
    proc = joining.run(JOIN)
    assert "skipping" not in proc.stdout
    assert proc.returncode == 0 and joined(joining)


@pytest.mark.parametrize("old,new,said", [
    ("kubeadm join", "echo join", "does not start with 'kubeadm join'"),
    ("kubeadm join", "x; kubeadm join", "does not start with 'kubeadm join'"),
    ("--token abcdef.0123456789abcdef", "", "token missing or malformed"),
    ("--token abcdef.0123456789abcdef", "--token abcdef", "token missing or malformed"),
    ("--discovery-token-ca-cert-hash sha256:" + "a" * 64, "", "hash missing or malformed"),
    ("a" * 64, "a" * 63, "hash missing or malformed"),
], ids=["another command", "not at the start", "no token", "half a token", "no hash", "a short hash"])
def test_a_join_command_that_is_none_is_not_run(joining, old, new, said):
    path = joining.root / "etc/k4all-config.json"
    command = base64.b64decode(json.loads(path.read_text())["autoJoin"]).decode()
    assert old in command
    path.write_text(json.dumps({"autoJoin": base64.b64encode(
        command.replace(old, new).encode()).decode()}))
    join(joining, 0, "echo it ran")
    proc = joining.run(JOIN)
    assert proc.returncode == 0 and not joined(joining)
    assert said in proc.stdout and "it ran" not in proc.stdout


def test_the_joins_endpoint_check_keeps_its_own_words(joining):
    error = joining.root / "run/k4all/first-boot-error"
    join(joining, 1, 'mkdir -p "%s"; echo "no such name" > "%s"' % (error.parent, error))
    assert joining.run(JOIN).returncode == 1
    assert error.read_text() == "no such name\n"


@pytest.mark.parametrize("by_hand", [True, False])
def test_a_join_by_hand_takes_the_message_away_and_a_half_one_does_not(joining, by_hand):
    assert joining.run(JOIN).returncode == 1
    if by_hand:     # join_cluster.sh's endpoint check removed the tool's files
        for name in ("k4all/first-boot-error", "motd.d/k4all-first-boot"):
            (joining.root / "run" / name).unlink()
    (joining.root / "etc/kubernetes/kubelet.conf").touch()
    assert joining.run(JOIN).returncode == 0
    if by_hand:
        assert joining.stopped() is None
    else:
        assert "could not join" in joining.stopped()


# --- a control plane's join ---------------------------------------------------------
# What kubeadm 1.36 leaves on the node when it stops after each step.
PREPARED = ["pki/ca.crt", "admin.conf", "manifests/kube-apiserver.yaml"]
STOPPED = {
    "the certificates": ["pki/ca.crt"],
    "the kubelet's start": PREPARED + ["bootstrap-kubelet.conf"],
    "the etcd member": PREPARED + ["bootstrap-kubelet.conf", "manifests/etcd.yaml"],
    "the control plane's label": PREPARED + ["kubelet.conf", "manifests/etcd.yaml"],
}


@pytest.fixture
def control(joining):
    """The real join_cluster.sh of a control plane, below the test's root."""
    (joining.root / "etc/node-type").write_text("control\n")
    joining.install(CONTROL_JOIN, "var/opt/k4all/bin/join_cluster.sh").chmod(0o755)
    fake(joining.root / "usr/local/bin", "k4all-node-ip", "exit 0")
    fake(joining.bin, "sudo", 'exec "$@"')
    return joining


def kubeadm_join(node, rc, files=()):
    kubernetes = node.root / "etc/kubernetes"
    fake(node.bin, "kubeadm", 'echo "kubeadm $*" >> "%s"\n' % node.calls + "".join(
        'mkdir -p "%s"; echo x > "%s"\n' % ((kubernetes / name).parent, kubernetes / name)
        for name in files) + "exit %d\n" % rc)


def joins(node):
    return len([c for c in node.ran() if c.startswith("kubeadm join")])


def state(node):
    path = node.root / "opt/k4all/control-join.state"
    return path.read_text().strip() if path.exists() else None


def joined(node):
    return (node.root / "opt/k4all/auto-join.done").exists()


def is_joined(node, answer="Ready"):
    """The files of a join that worked, and the node's own API server."""
    kubernetes = node.root / "etc/kubernetes"
    for name in STOPPED["the control plane's label"]:
        (kubernetes / name).parent.mkdir(exist_ok=True)
        (kubernetes / name).write_text("x\n")
    (kubernetes / "manifests/kube-apiserver.yaml").write_text(
        "    - --advertise-address=192.0.2.11\n    - --secure-port=6443\n")
    (node.root / "var/lib/etcd/member").mkdir(parents=True, exist_ok=True)
    labels = {} if answer == "no role" else {"node-role.kubernetes.io/control-plane": ""}
    status = "Unknown" if answer == "not Ready" else "True"
    fake(node.bin, "kubectl", """\
        echo "kubectl $*" >> "%s"
        case "$*" in *"--server=https://192.0.2.11:6443 get node node-1 "*) ;; *) exit 1 ;; esac
        [ "%s" != "no answer" ] || exit 1
        echo '%s'
        """ % (node.calls, answer, json.dumps(
            {"metadata": {"labels": labels},
             "status": {"conditions": [{"type": "Ready", "status": status}]}})))


def join_code(node):
    return json.loads((node.root / "etc/k4all-config.json").read_text())["autoJoin"]


JOIN_WITH_ARGUMENT = '/var/opt/k4all/bin/join_cluster.sh "%s"\n'


def by_hand(node, how=JOIN_WITH_ARGUMENT):
    script = node.root / "tmp/by-hand.sh"
    # the node's own path: Node.run moves it below the root
    script.write_text(how % join_code(node))
    return node.run(str(script))


STDIN = "/var/opt/k4all/bin/join_cluster.sh <<<'%s'\n"


def test_a_control_plane_that_joins_is_done(control):
    kubeadm_join(control, 0, STOPPED["the control plane's label"])
    proc = control.run(JOIN)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert joins(control) == 1 and joined(control)
    assert state(control) is None and control.stopped() is None


def test_a_join_that_wrote_nothing_is_tried_again(control):
    kubeadm_join(control, 1)            # the token, the endpoint, a preflight check
    assert control.run(JOIN).returncode == 1, "systemd starts the unit again"
    assert joins(control) == 5 and not joined(control)
    assert state(control) is None
    assert "could not join the cluster" in control.stopped()
    kubeadm_join(control, 0, ["kubelet.conf"])
    assert control.run(JOIN).returncode == 0
    assert joined(control) and control.stopped() is None


@pytest.mark.parametrize("after", STOPPED)
def test_a_half_join_is_not_done_and_not_tried_again(control, after):
    kubeadm_join(control, 1, STOPPED[after])
    assert control.run(JOIN).returncode == 3
    assert joins(control) == 1 and not joined(control)
    said = control.stopped()
    assert "stopped halfway" in said and "/etc/kubernetes/pki" in said
    member, reset = said.index("remove this node's etcd member"), said.index(RESET)
    assert member < reset, "reset first can wipe a member that still votes"
    # without sudo the script prints an error and a join command that must
    # not be used; without its path it is not found
    assert "Then sudo /var/opt/k4all/bin/generate_join.sh control\n" in said
    # #379: the delete can wait for TopoLVM, and a person interrupts it
    assert "about 5 minutes: do not interrupt it" in said and "no longer lists node-1" in said

    # the next boot: /run is empty, the state is not
    for path in (control.root / "run").rglob("*"):
        if path.is_file():
            path.unlink()
    assert control.run(JOIN).returncode == 3
    assert joins(control) == 1 and not joined(control) and control.stopped() == said


@pytest.mark.parametrize("files,rc", [(["pki/ca.crt"], 3), ([], 0)])
def test_a_join_that_a_power_cut_ended(control, files, rc):
    (control.root / "opt/k4all/control-join.state").write_text("started\n")
    for name in files:
        (control.root / "etc/kubernetes" / name).parent.mkdir(exist_ok=True)
        (control.root / "etc/kubernetes" / name).touch()
    kubeadm_join(control, 0, ["kubelet.conf"])
    assert control.run(JOIN).returncode == rc
    assert joins(control) == (0 if rc else 1)


def test_after_the_clean_up_the_join_is_the_admins(control):
    # kubeadm reset cleans the node, and cannot say whether the member is gone.
    (control.root / "opt/k4all/control-join.state").write_text("half\n")
    kubeadm_join(control, 1)
    assert control.run(JOIN).returncode == 3
    assert joins(control) == 0 and "nothing any more" in control.stopped()
    assert by_hand(control).returncode == 1
    assert state(control) == "half", "a join with an old token changes nothing"
    kubeadm_join(control, 0, ["kubelet.conf", "admin.conf"])
    assert by_hand(control).returncode == 0
    assert state(control) is None and control.stopped() is None


WAITS = "kubeadm can wait up to five minutes without a word"


def role_joins(control, role):
    """The real join_cluster.sh of ROLE, with a worker's kubelet that is off."""
    control.install(os.path.join(BIN, "overrides", role, "join_cluster.sh"),
                    "var/opt/k4all/bin/join_cluster.sh").chmod(0o755)
    fake(control.bin, "systemctl", "exit 3")


@pytest.mark.parametrize("role", ["control", "worker"])
def test_a_join_that_changed_nothing_says_what_to_do(control, role):
    # Seen in the lab: an expired token, 300 s of silence, then no advice.
    role_joins(control, role)
    kubeadm_join(control, 1)
    fake(control.bin, "kubeadm", 'echo "KUBEADM RUNS"; exit 1')
    proc = by_hand(control)
    assert proc.returncode == 1
    assert 0 <= proc.stdout.index(WAITS) < proc.stdout.index("KUBEADM RUNS"), \
        "said before the wait, not after it"
    said = proc.stderr.replace(str(control.root), "")
    said = said[said.index("ERROR: the join failed before it changed anything"):]
    assert "If the join command has expired (a control plane's after 2 hours, " \
           "a worker's after a day)" in said, "a condition: the cause is not guessed"
    make = said.index("sudo /var/opt/k4all/bin/generate_join.sh %s\n" % role)
    assert make < said.index("paste the new code: sudo /var/opt/k4all/bin/join_cluster.sh\n")
    assert "does not need to be installed again" in said
    assert state(control) is None and control.stopped() is None


@pytest.mark.parametrize("role,rc,files", [
    ("control", 1, ["pki/ca.crt"]), ("worker", 1, ["pki/ca.crt"]),
    ("worker", 1, ["bootstrap-kubelet.conf"]), ("worker", 0, []),
])
def test_a_join_that_changed_something_is_not_called_unchanged(control, role, rc, files):
    role_joins(control, role)
    kubeadm_join(control, rc, files)
    proc = by_hand(control)
    assert proc.returncode == 1
    assert "changed nothing" not in proc.stderr and "before it changed" not in proc.stderr


def test_a_control_plane_in_the_cluster_is_never_told_to_reset(control):
    (control.root / "etc/kubernetes/kubelet.conf").touch()
    proc = by_hand(control)
    assert proc.returncode == 4 and "in a cluster already" in proc.stderr
    assert joins(control) == 0 and state(control) is None and control.stopped() is None


def test_systemd_does_not_start_a_half_join_again():
    assert "\nRestartPreventExitStatus=3\n" in \
        read(BOOTC, "systemd", "fck8s-auto-join.service")


def set_state(node, text):
    (node.root / "opt/k4all/control-join.state").write_text(text + "\n")


# --- the state file is not believed when the node has joined since --------------------
@pytest.mark.parametrize("was", [
    "half",         # after kubeadm reset, a plain `kubeadm join`
    "started",      # a power cut between kubeadm's success and the script's rm
])
def test_a_control_plane_that_joined_since_is_done(control, was):
    set_state(control, was)
    is_joined(control)
    proc = control.run(JOIN)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert joined(control) and state(control) is None and control.stopped() is None
    assert joins(control) == 0 and "is joined" in proc.stdout


@pytest.mark.parametrize("answer", ["no answer", "not Ready", "no role"])
def test_a_node_that_cannot_tell_keeps_the_message(control, monkeypatch, answer):
    monkeypatch.setenv("JOINED_WAIT", "0")
    set_state(control, "half")
    is_joined(control, answer)
    assert control.run(JOIN).returncode == 3
    said = control.stopped()
    assert said.index("do NOT reset it") < said.index("remove this node's etcd member")
    assert state(control) == "half" and not joined(control)


def test_the_check_waits_for_the_nodes_own_api_server(control, monkeypatch):
    monkeypatch.setenv("JOINED_WAIT", "20")
    set_state(control, "half")
    is_joined(control)
    good = (control.bin / "kubectl").read_text()
    is_joined(control, "no answer")
    (control.root / "tmp/good").write_text(good)
    fake(control.bin, "sleep", 'cp "%s" "%s"' % (control.root / "tmp/good",
                                                control.bin / "kubectl"))
    assert control.run(JOIN).returncode == 0
    assert joined(control)


def test_a_join_by_hand_on_a_node_that_joined_since_does_nothing(control):
    set_state(control, "half")
    is_joined(control)
    assert by_hand(control).returncode == 4
    assert joins(control) == 0 and state(control) is None


@pytest.mark.parametrize("role", ["control", "worker"])
def test_a_join_by_hand_as_core_runs_as_root(control, role, how=JOIN_WITH_ARGUMENT):
    # As core, kubeadm (with sudo) worked, and the removal of the state did not.
    control.install(os.path.join(BIN, "overrides", role, "join_cluster.sh"),
                    "var/opt/k4all/bin/join_cluster.sh").chmod(0o755)
    fake(control.bin, "id", '[ -n "$AS_ROOT" ] && echo 0 || echo 1000')
    fake(control.bin, "sudo", """\
        [ -n "$AS_ROOT" ] || echo "as root: $*" >> "%s"
        AS_ROOT=1 exec "$@"
        """ % control.calls)
    fake(control.bin, "systemctl", "exit 0")
    kubeadm_join(control, 0, ["kubelet.conf", "admin.conf"])
    if role == "control":
        set_state(control, "half")
    proc = by_hand(control, how)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    whole = [c for c in control.ran() if c.startswith("as root: ")]
    assert len(whole) == 1 and "join_cluster.sh" in whole[0], "all of it, not some steps"
    assert joins(control) == 1 and state(control) is None


# --- the code is a secret (#372) -------------------------------------------------------
@pytest.mark.parametrize("as_core", [False, True], ids=["as root", "as core"])
@pytest.mark.parametrize("role", ["control", "worker"])
def test_sudo_never_sees_the_join_code(control, role, as_core):
    # sudo writes its command line to the journal.
    control.install(os.path.join(BIN, "overrides", role, "join_cluster.sh"),
                    "var/opt/k4all/bin/join_cluster.sh").chmod(0o755)
    if as_core:
        fake(control.bin, "id", '[ -n "$AS_ROOT" ] && echo 0 || echo 1000')
    fake(control.bin, "sudo", 'echo "sudo $*" >> "%s"\nAS_ROOT=1 exec "$@"' % control.calls)
    fake(control.bin, "systemctl", "exit 0")
    kubeadm_join(control, 0, ["kubelet.conf", "admin.conf"])
    proc = by_hand(control, STDIN)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stderr.count("Paste the join code") == 1, "asked once, also without a terminal"
    code = join_code(control)
    command = base64.b64decode(code).decode()
    (joined_with,) = [c for c in control.ran() if c.startswith("kubeadm join")]
    assert joined_with.split() == command.split(), "the whole command arrives"
    seen = [c for c in control.ran() if c.startswith("sudo ")]
    assert len(seen) >= (3 if as_core else 2)
    token = command.split("--token ")[1].split()[0]
    for text in seen + [proc.stdout, proc.stderr]:
        assert code not in text and token not in text


JOIN_SH = "/var/opt/k4all/bin/join_cluster.sh"


@pytest.mark.parametrize("how,error", [
    (JOIN_SH + " </dev/null # %s\n", "no join code"),
    ("printf '\\n%%s\\n' '%s' | " + JOIN_SH + "\n", "not a whole join code"),
    ("echo 'join_cluster.sh %s' | " + JOIN_SH + "\n", "not a whole join code"),
    ("echo '%s' | fold -w 76 | " + JOIN_SH + "\n", "not a whole join code"),
    ("echo 'kubeadm join --discovery-token x' | " + JOIN_SH + " # %s\n", "not a whole join code"),
], ids=["nothing", "a blank line first", "the old command line", "wrapped", "clear text"])
@pytest.mark.parametrize("role", ["control", "worker"])
def test_what_is_not_a_join_code_does_nothing(control, role, how, error):
    role_joins(control, role)
    kubeadm_join(control, 0)
    proc = by_hand(control, how)
    assert proc.returncode == 1 and error in proc.stderr
    assert joins(control) == 0 and state(control) is None


@pytest.mark.parametrize("how", [
    JOIN_SH + " \"$(echo '%s' | fold -w 76)\"\n",
    "printf '%%s\\r\\n' '%s' | " + JOIN_SH + "\n",
    "printf '%%s' '%s' | " + JOIN_SH + "\n",
], ids=["a wrapped argument", "CRLF", "no last newline"])
@pytest.mark.parametrize("role", ["control", "worker"])
def test_a_whole_code_arrives_whole(control, role, how):
    # As core: the script runs itself again as root, and gives the code on.
    test_a_join_by_hand_as_core_runs_as_root(control, role, how)
    (joined_with,) = [c for c in control.ran() if c.startswith("kubeadm join")]
    assert joined_with.split() == base64.b64decode(join_code(control)).decode().split()


@pytest.mark.parametrize("role", ["control", "worker"])
def test_the_code_that_generate_join_prints_is_the_one_to_paste(control, role):
    command = ("kubeadm join 192.0.2.234:6443 --token abcdef.0123456789abcdef "
               "--discovery-token-ca-cert-hash sha256:" + "a" * 64)
    fake(control.bin, "kubeadm", """\
        case "$*" in
          "token create "*) echo "%s " ;;
          "init phase upload-certs "*) echo "a message"; echo %s ;;
        esac""" % (command, "c" * 64))
    fake(control.bin, "kubectl", 'cat "%s/nodes"; echo -n " node-9" >> "%s/nodes"' % (
        (control.root / "tmp",) * 2))
    fake(control.bin, "sleep", "exit 0")
    (control.root / "tmp/nodes").write_text("node-1")
    script = control.root / "tmp/generate.sh"
    script.write_text(open(os.path.join(BIN, "overrides/bootstrap-control/generate_join.sh"),
                           encoding="utf-8").read().replace('"$@"', role))
    proc = control.run(str(script))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    lines = [line.strip() for line in proc.stdout.replace(str(control.root), "").splitlines()]
    assert "sudo /var/opt/k4all/bin/join_cluster.sh" in lines, "no code on that command line"
    assert any("older than k4all v2.8.3" in line and line.endswith("join_cluster.sh <code>")
               for line in lines)
    code = lines[lines.index("The code. Keep it secret: it lets a node into the cluster.") + 1]
    made = base64.b64decode(code).decode().split()
    want = command.split() + (["--control-plane", "--certificate-key", "c" * 64]
                              if role == "control" else [])
    assert made == want


# --- what counts as left over ---------------------------------------------------------
def test_empty_directories_are_not_left_by_a_join(control):
    # the kubelet's package has an empty manifests directory
    for name in ("etc/kubernetes/manifests", "etc/kubernetes/pki", "var/lib/etcd/member"):
        (control.root / name).mkdir(parents=True)
    kubeadm_join(control, 1)
    assert control.run(JOIN).returncode == 1
    assert joins(control) == 5 and state(control) is None


@pytest.mark.parametrize("name", ["etc/kubernetes/manifests/etcd.yaml",
                                  "var/lib/etcd/member/snap/db"])
def test_a_file_in_each_directory_of_a_join_counts(control, name):
    kubeadm_join(control, 1, ["../../" + name])
    assert control.run(JOIN).returncode == 3
    assert joins(control) == 1 and "/" + os.path.dirname(name).split("/member")[0] in \
        control.stopped()


def test_a_half_join_that_was_not_cleaned_is_not_called_joined(control):
    kubeadm_join(control, 1, STOPPED["the control plane's label"])
    assert control.run(JOIN).returncode == 3
    proc = by_hand(control)
    assert proc.returncode == 1 and "in a cluster already" not in proc.stderr
    assert "stopped halfway" in control.stopped() and state(control) == "half"


# --- one join at a time ---------------------------------------------------------------
@pytest.mark.parametrize("unit_first", [False, True])
def test_the_unit_and_a_join_by_hand_do_not_meet(control, unit_first):
    """While a good join by hand is halfway, the unit neither calls it half
    nor starts a second kubeadm, nor calls the node joined."""
    marks = control.root / "tmp"
    # The first kubeadm to run writes files, waits for the test, then ends well.
    # With unit_first the unit is past its first checks and between two tries.
    kubernetes = control.root / "etc/kubernetes"
    fake(control.bin, "kubeadm", """\
        echo "kubeadm $*" >> "%s"
        if [ ! -e "%s/hand" ]; then exit 1; fi
        mkdir -p "%s/pki"; echo x > "%s/pki/ca.crt"; echo x > "%s/admin.conf"
        touch "%s/halfway"
        for i in $(seq 200); do [ -e "%s/go" ] && break; /bin/sleep 0.05; done
        echo x > "%s/kubelet.conf"
        """ % (control.calls, marks, *[kubernetes] * 3, marks, marks, kubernetes))
    fake(control.bin, "sleep", """\
        touch "%s/between"
        for i in $(seq 200); do [ -e "%s/halfway" ] && break; /bin/sleep 0.05; done
        """ % (marks, marks))
    env = dict(os.environ, PATH="%s:%s" % (control.bin, os.environ["PATH"]))

    def start(script, name):
        return subprocess.Popen(["bash", str(control.install(script, "tmp/" + name))],
                                env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True)

    def wait_for(name):
        deadline = time.monotonic() + 15
        while not (marks / name).exists():
            assert time.monotonic() < deadline, name
            time.sleep(0.02)

    code = json.loads((control.root / "etc/k4all-config.json").read_text())["autoJoin"]
    hand_script = marks / "hand-source.sh"
    hand_script.write_text('exec bash /var/opt/k4all/bin/join_cluster.sh "%s"\n' % code)
    unit = start(JOIN, "unit.sh") if unit_first else None
    if unit_first:
        wait_for("between")
    (marks / "hand").touch()
    hand = start(str(hand_script), "hand.sh")
    wait_for("halfway")
    unit = unit or start(JOIN, "unit.sh")
    time.sleep(0.5)
    assert unit.poll() is None, "it waits"
    assert not joined(control) and control.stopped() is None
    (marks / "go").touch()
    out = hand.communicate(timeout=20)[0]
    assert hand.returncode == 0, out
    out = unit.communicate(timeout=20)[0]
    assert unit.returncode == 0, out
    assert joins(control) == (2 if unit_first else 1), "no second kubeadm meanwhile"
    assert joined(control) and state(control) is None and control.stopped() is None


def test_a_join_by_hand_that_starts_between_two_tries_is_not_half(control):
    # The unit's try has just failed; a join by hand holds the lock already.
    root = control.root
    join(control, 0, """\
        [ ! -e "{r}/tmp/second" ] || exit 4
        touch "{r}/tmp/second"
        mkdir -p "{r}/run/k4all" "{r}/etc/kubernetes/pki"
        exec 9>"{r}/run/k4all/control-join.lock"; flock 9
        echo started > "{r}/opt/k4all/control-join.state"
        echo x > "{r}/etc/kubernetes/pki/ca.crt"
        ( /bin/sleep 1; echo x > "{r}/etc/kubernetes/kubelet.conf"
          rm "{r}/opt/k4all/control-join.state" ) >/dev/null 2>&1 &
        exit 1""".format(r=root))
    proc = control.run(JOIN)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert joined(control) and control.stopped() is None
