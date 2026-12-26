"""No hop takes Kubernetes back to an older minor (k4all#413).

v2.9.0 was given up and v2.10.0 takes its place, with the Kubernetes minor of v2.8. The
graph lets a node on v2.9.0 go there: no rule of the graph knows what a given-up release
had. So the tool of v2.9.0 stops the hop in PREFLIGHT, before anything changes. A HOLD: it
does not end by itself.
"""

import datetime

import pytest

from conftest import ku, publish_graph, release, run_cli, write_graph

GRAPH = [
    release("v2.8.0", "minor", "v2.7.8", "1.36.8", "1.36", 45),
    release("v2.8.1", "patch", "v2.8.0", "1.36.9", "1.36", 45),
    release("v2.10.0", "minor", "v2.8.0", "1.36.9", "1.36", 45),
]
SATURDAY = datetime.datetime(2026, 11, 21, 2, 45)   # inside the window
GUIDE = "https://github.com/gpillon/k4all/blob/main/docs/upgrades.md#giving-up-a-minor"
WHY = ("v2.10.0 has Kubernetes 1.36.9, and this node runs 1.37.1. Kubernetes does not go back to an older "
       "minor: this cluster cannot go to v2.10.0, and has to be installed again. See " + GUIDE)
# this cluster is well: its node is behind, and nobody has to install it again
BEHIND = ("v2.8.1 has Kubernetes 1.36.9, and the control plane runs 1.37.1. Kubernetes does not go back to an "
          "older minor: this node cannot go to v2.8.1, and needs a release with Kubernetes 1.37 or newer. "
          "See " + GUIDE)
PHASE, MESSAGE, TARGET = ku.ANNOTATION_PHASE, ku.ANNOTATION_MESSAGE, ku.ANNOTATION_TARGET


@pytest.fixture
def node(make_host):
    def factory(version="v2.9.0", kubernetes="1.37.1", mode="manual", allow="patch", **kwargs):
        host = make_host(version=version, kubernetes=kubernetes, **kwargs)
        write_graph(host, GRAPH)
        publish_graph(host, GRAPH)
        host.write(ku.CONFIG_FILE, "mode: %s\nautoAllow: %s\n" % (mode, allow))
        host.clock = SATURDAY
        return host
    return factory


def nothing_started(host):
    """Nothing was downloaded, drained or changed."""
    changed = [call for call in host.calls if call[:2] == ["bootc", "switch"]
               or call[0].endswith("k4all-backup.sh") or call[0].endswith("kubeadm")
               or {"drain", "cordon"} & set(call)]
    return not changed and host.reboots == 0 and not host.unschedulable


@pytest.mark.parametrize("role", ["bootstrap", "control", "worker"])
def test_the_hop_is_held_before_it_starts(node, role):
    host = node(role=role)
    assert run_cli(host, "run", "--to", "v2.10.0", "--yes") == 1
    hold = ku.load_state(host)["hold"]
    assert hold["reason"] == WHY and hold["phase"] == "PREFLIGHT"
    assert nothing_started(host)


def test_the_timer_holds_it_once(node):
    host = node(mode="auto", allow="minor")
    assert run_cli(host, "auto") == 0
    held = ku.load_state(host)["hold"]
    assert held["reason"] == WHY and nothing_started(host)
    # each window looks again, and says nothing while nothing changed
    logs = list(host.logs)
    host.clock += datetime.timedelta(days=7)
    assert run_cli(host, "auto") == 0
    assert ku.load_state(host)["hold"] == held and host.logs == logs and nothing_started(host)


def test_the_timer_starts_no_minor_by_default(node):
    host = node(mode="auto")
    assert run_cli(host, "auto") == 0
    assert ku.load_state(host) is None and nothing_started(host)


def test_the_operator_gets_the_reason_and_the_agent_is_quiet(node):
    host = node(mode="managed")
    host.annotations[TARGET] = "v2.10.0"
    assert run_cli(host, "agent") == 1
    assert host.annotations[PHASE] == "HOLD" and WHY in host.annotations[MESSAGE]
    logs, patches = list(host.logs), len(host.patches)
    for _ in range(3):
        host.clock += datetime.timedelta(minutes=1)
        assert run_cli(host, "agent") == 0
    assert host.logs[len(logs):] == [] and len(host.patches) == patches and nothing_started(host)


def test_the_control_plane_does_not_go_back_either(node):
    # the image of this node went back to v2.8.0 after kubeadm had moved the control plane
    host = node(version="v2.8.0", kubernetes="1.36.8")
    host.cluster_config["kubernetesVersion"] = "v1.37.1"
    assert run_cli(host, "run", "--to", "v2.10.0", "--yes") == 1
    assert ku.load_state(host)["hold"]["reason"] == BEHIND
    assert nothing_started(host)


@pytest.mark.parametrize("version, kubernetes", [
    ("v2.8.0", "1.36.8"), ("v2.9.0", "1.36.8"), ("v2.9.0", "1.36.9"),
    ("v2.9.0", "1.36.10"),      # a patch is no minor
    ("v2.9.0", "1.35.7")])
def test_the_same_or_a_newer_minor_goes_on(node, version, kubernetes):
    host = node(version=version, kubernetes=kubernetes)
    assert run_cli(host, "run", "--to", "v2.10.0", "--yes") == 0
    assert ku.load_state(host)["phase"] == "REBOOT"


def test_a_worker_that_is_behind_is_not_stopped(node):
    # its next hop has an older minor than the control plane, which went on alone
    host = node(version="v2.8.0", kubernetes="1.36.8", role="worker")
    host.unschedulable, host.apiserver = True, "1.37.1"
    host.cluster_config["kubernetesVersion"] = "v1.37.1"
    assert run_cli(host, "run", "--to", "v2.8.1", "--yes") == 0
    assert ku.load_state(host)["phase"] == "REBOOT"


def test_a_control_plane_with_no_known_version_is_not_stopped():
    hop = {"to": "v2.10.0", "kubernetes": "1.36.9"}
    assert ku.older_kubernetes(hop) is None
