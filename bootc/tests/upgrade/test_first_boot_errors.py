# SPDX-License-Identifier: GPL-3.0-or-later
"""kubeadm init, the wait for a Ready node and the automatic join say at the
login prompt that they do not go on, and take it back once they do.

The scripts run for real below a temporary root (the Node of
test_no_keepalived.py), with fakes for kubeadm, kubectl and the join.
"""

import base64
import json
import os

import pytest

from test_no_keepalived import Node, config
from test_restore_scripts import BIN, YQ, fake

INIT = os.path.join(BIN, "overrides", "bootstrap", "setup-k8s-init.sh")
READY = os.path.join(BIN, "node-ready-and-schedulable.sh")
JOIN = os.path.join(BIN, "overrides", "control-worker", "auto-join.sh")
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
