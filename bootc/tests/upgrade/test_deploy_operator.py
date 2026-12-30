# SPDX-License-Identifier: GPL-3.0-or-later
"""deploy-operator.sh, the first boot's last step: a config with keepalived
never gets to the ClusterConfig's create, and a step that fails says why at
the login prompt.

The script runs for real below a temporary root (the Node of
test_no_keepalived.py), with a kubectl that refuses what a test tells it to.
"""

import os
import re

import pytest

from conftest import REPO
from test_no_keepalived import GUIDE, Node, config
from test_restore_scripts import BIN, BOOTC, YQ, fake, read

DEPLOY = os.path.join(BIN, "deploy-operator.sh")
REFUSED = ('The ClusterConfig "k4all" is invalid: spec.cluster.ha.type: '
           'Unsupported value: "other": supported values: "none", "kubevip"')

pytestmark = pytest.mark.skipif(
    YQ is None, reason="needs mikefarah yq v4 (K4ALL_TEST_YQ or PATH)")


@pytest.fixture
def node(tmp_path):
    node = Node(tmp_path)
    (node.root / "etc/k4all-config.yaml").write_text(config("kubevip"))
    (node.root / "etc/k4all-release.yaml").write_text(
        "spec:\n  components:\n    k4all-operator:\n"
        "      version: v0.8.0\n      source: https://example.com/install.yaml\n")
    (node.root / "usr/local/share").mkdir()
    (node.root / "usr/local/share/k4all-operator-install.yaml").write_text("kind: List\n")
    fake(node.bin, "curl", "exit 22")       # no network: the manifest of the image
    fake(node.bin, "sleep", "exit 0")
    kubectl(node)
    return node


def kubectl(node, refuse="nothing", ready=True):
    """An API server that refuses the file named ``refuse``."""
    fake(node.bin, "kubectl", """\
        echo "kubectl $*" >> "%s"
        case "$*" in
            *readyz*) exit %d ;;
            *%s*) echo '%s' >&2; exit 1 ;;
        esac
        echo applied
        """ % (node.calls, 0 if ready else 1, refuse, REFUSED))


def applied(node):
    return [os.path.basename(c.split()[-1]) for c in node.ran()
            if c.startswith("kubectl apply")]


def done(node):
    return (node.root / "opt/k4all/operator-deployed.done").exists()


def test_a_good_config_is_applied_and_says_nothing(node):
    proc = node.run(DEPLOY)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert applied(node) == ["k4all-operator-install.yaml", "k4all-config.yaml",
                             "k4all-release.yaml"]
    assert done(node) and node.stopped() is None


def test_keepalived_stops_before_anything_is_applied(node):
    # Phase 3 refuses it too, but runs once: the file may change after it.
    (node.root / "etc/k4all-config.yaml").write_text(config("keepalived"))
    proc = node.run(DEPLOY)
    assert proc.returncode == 1
    said = node.stopped()
    assert "/etc/k4all-config.yaml has ha.type keepalived" in said and GUIDE in said
    assert "systemctl restart fck8s-operator-deploy" in said
    assert not [c for c in node.ran() if c.startswith("kubectl")]
    assert not done(node)


@pytest.mark.parametrize("name", ["k4all-operator-install.yaml", "k4all-config.yaml",
                                  "k4all-release.yaml"])
def test_what_the_api_server_refuses_is_said_at_the_login_prompt(node, name):
    kubectl(node, refuse=name)
    proc = node.run(DEPLOY)
    assert proc.returncode == 1
    assert REFUSED in proc.stderr, "the journal has it too"
    said = node.stopped()
    assert "the cluster did not accept" in said and name in said and REFUSED in said
    assert "systemctl restart fck8s-operator-deploy" in said
    assert applied(node)[-1] == name and not done(node)

    kubectl(node)
    assert node.run(DEPLOY).returncode == 0
    assert done(node) and node.stopped() is None, "the message goes once it works"


def test_an_api_server_that_does_not_answer_is_said_too(node):
    kubectl(node, ready=False)
    assert node.run(DEPLOY).returncode == 1
    assert "the API server is not ready after 300s" in node.stopped()


def test_a_timeout_of_the_unit_is_said_too(node):
    # systemd sends SIGTERM to the script and to what it runs.
    fake(node.bin, "curl", 'kill -TERM "$PPID"; exit 0')
    assert "TimeoutStartSec=600" in unit("fck8s-operator-deploy")
    assert node.run(DEPLOY).returncode == 1
    assert "stopped before it was done" in node.stopped()
    assert not done(node)


def test_a_command_that_fails_is_named(node):
    (node.root / "etc/k4all-release.yaml").write_text("spec: [\n")
    assert node.run(DEPLOY).returncode != 0
    assert "this command failed:" in node.stopped()


# --- every path to the create passes the restore and phase 3 first ----------------
def unit(name):
    return read(BOOTC, "systemd", name + ".service").splitlines()


@pytest.mark.parametrize("later,earlier", [
    ("fck8s-operator-deploy", "fck8s-node-ready-and-schedulable"),
    ("fck8s-node-ready-and-schedulable", "fck8s-k8s-setup-init"),
    ("fck8s-k8s-setup-init", "fck8s-k8s-setup-ph3"),
    ("fck8s-k8s-setup-ph3", "fck8s-restore"),
])
def test_the_step_needs_the_ones_that_refuse_keepalived(later, earlier):
    for key in ("Requires", "After"):
        assert [line for line in unit(later) if line.startswith(key + "=")
                and earlier + ".service" in line.split("=", 1)[1].split()], key


def test_the_1x_config_is_yaml_before_phase_3_reads_it():
    assert "Before=fck8s-k8s-setup-ph3.service" in unit("fck8s-migrate")
    assert "After=fck8s-restore.service" in unit("fck8s-migrate")


def test_only_the_unit_of_the_bootstrap_node_runs_the_script():
    dispatcher = read(BIN, "k4all-role-dispatcher.sh")
    enabled = "systemctl enable fck8s-operator-deploy.service"
    cases = dict(re.findall(r"^    (bootstrap|control|worker)\)\n(.*?);;",
                            dispatcher, re.M | re.S))
    # A worker has no unit of its own, so it can be missing here.
    assert {"bootstrap", "control"} <= set(cases)
    assert [role for role, lines in cases.items() if enabled in lines] == ["bootstrap"]
    runs = set()
    for top in ("overlay", "systemd"):
        for root, dirs, files in os.walk(os.path.join(REPO, "bootc", top)):
            # the other tests import the upgrade tool, and Python caches it
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for name in files:
                with open(os.path.join(root, name), encoding="utf-8",
                          errors="replace") as fh:
                    if any("deploy-operator.sh" in line.split("#", 1)[0] for line in fh):
                        runs.add(name)
    # the upgrade tool only names it, in a docstring
    assert runs - {"k4all-upgrade"} == {"fck8s-operator-deploy.service"}
