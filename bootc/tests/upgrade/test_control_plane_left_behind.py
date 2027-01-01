"""A control plane that is older than its kubelet.

A restore brings etcd and the static pods of the backup, and the kubelet comes with the ISO:
k4all 1.8.2 (Kubernetes 1.35.12) on the ISO of v2.8.5 (1.36.8). No hop leaves that. So a hop
judges a control plane by the older of the two: kubeadm brings it up at the next hop, with the
hooks and the waits of any new Kubernetes, and a distance of two minors is refused before
anything starts. In a normal cluster nothing changes, also in the middle of its hops.
"""

import json

import pytest

from conftest import Proc, ku, release, run_cli, write_graph
from test_kubernetes_patch_hop import (asked_for_its_version, bootstrap_node, commands, finish, index_of,
                                       kubeadm_calls, reboot_at, state)

OLD, HERE = "1.35.12", "1.36.8"
GUIDE = "See https://github.com/gpillon/k4all/blob/main/docs/upgrade-stopped.md#the-control-plane-is-older-than-the-kubelet"
TOO_FAR = ("v2.9.0 has Kubernetes 1.37.1, and the control plane of this node runs 1.35.12. It goes up one minor "
           "at a time: this node needs a release with Kubernetes 1.36 first, or a restore with an ISO that has "
           "Kubernetes 1.35. " + GUIDE)
WARNING = "Warning:   the control plane of this node runs Kubernetes 1.35.12, older than its kubelet (1.36.8). "
FLAG = "flex-volume-plugin-dir"

START = [release("v2.8.0", "minor", "v2.7.8", HERE, "1.36", 45),
         release("v2.8.5", "patch", "v2.8.0", HERE, "1.36", 45)]
SAME = release("v2.8.6", "patch", "v2.8.5", HERE, "1.36", 45)
PATCH = release("v2.8.6", "patch", "v2.8.5", "1.36.9", "1.36", 45)
MINOR = release("v2.9.0", "minor", "v2.8.5", "1.37.1", "1.37", 45)


@pytest.fixture
def node(make_host):
    def factory(*releases, control_plane=OLD, kubernetes=HERE, **kwargs):
        host = make_host(version="v2.8.5", kubernetes=kubernetes, **kwargs)
        write_graph(host, START + list(releases))
        if control_plane:
            if kwargs.get("role") == "worker":
                host.apiserver = control_plane
            else:
                host.control_plane_of_a_backup(control_plane)
        return host
    return factory


def own_version(host):
    return ku.own_control_plane_version(host)


def no_kubeadm(host):
    return not kubeadm_calls(host, "apply") and not kubeadm_calls(host, "node")


def status(host, capsys):
    capsys.readouterr()
    assert run_cli(host, "status") == 0
    text = capsys.readouterr().out
    assert run_cli(host, "status", "--json") == 0
    return text, json.loads(capsys.readouterr().out)


# --- the bootstrap node ---------------------------------------------------------------------

@pytest.mark.parametrize("target", [SAME, PATCH], ids=["the kubelet's version", "a newer patch"])
def test_the_next_hop_brings_the_control_plane_up(node, target):
    host = node(target)
    assert FLAG in json.dumps(host.cluster_config)
    assert run_cli(host, "run", "--yes") == 0
    version = target["kubernetes"]
    assert [c[3] for c in kubeadm_calls(host, "apply")] == ["v" + version]
    assert index_of(host, lambda c: c[1:3] == ["upgrade", "apply"]) < reboot_at(host)
    assert FLAG not in json.dumps(host.cluster_config), "the hook of the minor that the control plane enters"
    assert asked_for_its_version(host), "and the wait for its own API server"
    assert finish(host)["current"] == "v2.8.6" and own_version(host) == version == host.apiserver


def test_the_hop_after_that_is_a_normal_one(node):
    host = node(SAME, release("v2.8.7", "patch", "v2.8.5", HERE, "1.36", 45))
    assert run_cli(host, "run", "--to", "v2.8.6", "--yes") == 0
    finish(host)
    assert run_cli(host, "run", "--yes") == 0
    assert finish(host)["current"] == "v2.8.7" and len(kubeadm_calls(host, "apply")) == 1


def test_two_minors_are_refused_before_anything_starts(node, capsys):
    host = node(MINOR)
    assert run_cli(host, "run", "--yes") == 1
    st = state(host)
    assert (st["phase"], st["hold"]["reason"]) == ("PREFLIGHT", TOO_FAR)
    assert no_kubeadm(host) and not commands(host, ["bootc", "switch"]) and not host.reboots
    assert "HOLD:      " + TOO_FAR in status(host, capsys)[0]


def test_a_release_in_between_is_the_way(node):
    host = node(PATCH, dict(MINOR, minFrom="v2.8.6"))
    assert run_cli(host, "run", "--yes") == 0
    assert finish(host)["current"] == "v2.9.0"
    assert [c[3] for c in kubeadm_calls(host, "apply")] == ["v1.36.9", "v1.37.1"]


def test_a_kubelet_two_minors_ahead_needs_another_iso(node, capsys):
    host = node(kubernetes="1.37.1")
    write_graph(host, [release("v2.8.0", "minor", "v2.7.8", "1.37.1", "1.37", 45),
                       release("v2.8.5", "patch", "v2.8.0", "1.37.1", "1.37", 45),
                       release("v2.8.6", "patch", "v2.8.5", "1.37.1", "1.37", 45)])
    assert "No upgrade can bring it up: it needs a restore with an ISO that has Kubernetes 1.35 or 1.36. " \
        in status(host, capsys)[0]
    assert run_cli(host, "run", "--yes") == 1
    st = state(host)
    assert st["phase"] == "PREFLIGHT" and no_kubeadm(host)
    assert "this node needs a restore with an ISO that has Kubernetes 1.35 or 1.36. " in st["hold"]["reason"]


def test_a_kubeadm_that_stopped_halfway_runs_again(node):
    """The static pods are at the version of the kubelet then, and look as if nothing is to do."""
    host = node(SAME)
    real = host._kubeadm

    def failing(cmd, args):
        proc = real(cmd, args)
        return Proc(returncode=1, stderr="addon/coredns: timeout") if args[:2] == ["upgrade", "apply"] else proc
    host._kubeadm = failing
    assert run_cli(host, "run", "--yes") == 1
    assert state(host)["phase"] == "PRE_REBOOT" and own_version(host) == HERE
    host._kubeadm = real
    before = len(kubeadm_calls(host, "apply"))
    assert run_cli(host, "clear-hold") == 0 and run_cli(host, "resume") == 0
    assert len(kubeadm_calls(host, "apply")) == before + 1
    assert finish(host)["current"] == "v2.8.6"


def test_after_the_hold_for_the_own_api_server_it_is_asked_again(node):
    host = node(SAME)
    host.own_api_first = [None] * 1000
    assert run_cli(host, "run", "--yes") == 1
    assert "the apiserver of this node" in state(host)["hold"]["reason"]
    assert run_cli(host, "clear-hold") == 0 and run_cli(host, "resume") == 1, "still not there"
    host.own_api_first = []
    assert run_cli(host, "clear-hold") == 0 and run_cli(host, "resume") == 0
    assert len(kubeadm_calls(host, "apply")) == 1 and finish(host)["current"] == "v2.8.6"


def test_the_operator_is_paused_as_for_a_new_kubernetes(node):
    host = node(SAME)
    assert run_cli(host, "run", "--yes") == 0
    scaled = index_of(host, lambda c: "scale" in c and "--replicas=0" in c)
    assert scaled < index_of(host, lambda c: c[1:3] == ["upgrade", "apply"])
    # and again in DRAIN, after a HOLD there gave it back
    st, upgrader = state(host), ku.Upgrader(host, ku.load_config(host))
    count = len([c for c in host.calls if "--replicas=0" in c])
    assert upgrader.resume_operator(st["hop"]) and "operatorReplicas" not in st["hop"]
    upgrader._pause_for_hop(st)
    assert len([c for c in host.calls if "--replicas=0" in c]) == count + 1


# --- another control plane, and a worker ----------------------------------------------------

def control(node, *releases, cluster, **kwargs):
    host = node(*releases, role="control", **kwargs)
    host.apiserver = host.cluster_version = cluster
    host.cluster_config["kubernetesVersion"] = "v" + cluster
    host.extra_nodes = [bootstrap_node("v2.8.6", HERE)]
    return host


def test_another_control_plane_follows_the_bootstrap_node(node):
    host = control(node, SAME, cluster=HERE)
    assert run_cli(host, "run", "--yes") == 0
    assert len(kubeadm_calls(host, "node")) == 1 and own_version(host) == HERE


def test_it_is_not_held_where_the_cluster_is_behind_too(node):
    # the bootstrap node was restored with the ISO of v2.8.6: only its next hop moves the cluster
    host = control(node, SAME, cluster=OLD)
    assert run_cli(host, "run", "--yes") == 0
    assert no_kubeadm(host) and finish(host)["current"] == "v2.8.6"


@pytest.mark.parametrize("times", [2, 10000])
def test_an_api_server_that_does_not_say_the_version_of_the_cluster(node, times):
    host = control(node, SAME, cluster=HERE)
    real, away = host._kubectl, [times]

    def kubectl(args, input_text, kubeconfig=""):
        if "kubeadm-config" in args and away[0]:
            away[0] -= 1
            return Proc(returncode=1, stderr="connection refused")
        return real(args, input_text, kubeconfig)
    host._kubectl = kubectl
    if times == 2:
        assert run_cli(host, "run", "--yes") == 0
        assert len(kubeadm_calls(host, "node")) == 1, "it was waited for"
        return
    assert run_cli(host, "run", "--yes") == 1
    reason = state(host)["hold"]["reason"]
    assert "cannot read the Kubernetes version of the cluster: " in reason and "(still after 5 minutes)" in reason
    assert no_kubeadm(host) and not host.reboots


def test_a_worker_has_no_control_plane(node, capsys):
    host = node(SAME, role="worker")
    host.unschedulable = True
    text, info = status(host, capsys)
    assert "older than its kubelet" not in text and "controlPlaneBehind" not in info
    assert run_cli(host, "run", "--yes") == 0
    assert no_kubeadm(host) and finish(host)["current"] == "v2.8.6"


# --- a normal cluster -----------------------------------------------------------------------

def test_a_normal_hop_runs_kubeadm_once_and_never_warns(node, capsys):
    """Three control planes, and the API address at one that is still old."""
    host = node(PATCH, release("v2.8.7", "patch", "v2.8.5", "1.36.9", "1.36", 45), control_plane=None, nodes=3)
    host.address_elsewhere = HERE
    seen = []
    real = host._dispatch

    def watching(argv, input_text):
        if argv[0] != "kubelet":
            seen.append(ku.left_behind(host, host.booted["kubernetes"]))
        return real(argv, input_text)
    host._dispatch = watching
    assert run_cli(host, "run", "--to", "v2.8.6", "--yes") == 0
    assert finish(host)["current"] == "v2.8.6" and host.booted["kubernetes"] == "1.36.9"
    # its kubelet is newer than the control planes that come after it, one of which answers
    assert "older than its kubelet" not in status(host, capsys)[0]
    assert run_cli(host, "run", "--yes") == 0
    assert finish(host)["current"] == "v2.8.7"
    assert [c[3] for c in kubeadm_calls(host, "apply")] == ["v1.36.9"] and set(seen) == {None}


@pytest.mark.parametrize("role", ["bootstrap", "control"])
def test_without_a_new_kubernetes_no_api_server_is_asked(node, role):
    host = node(SAME, control_plane=None, role=role)
    host.extra_nodes = [bootstrap_node("v2.8.6", HERE)] if role == "control" else []
    assert run_cli(host, "run", "--yes") == 0
    assert no_kubeadm(host) and not [c for c in host.calls if "kubeadm-config" in c]
    assert "Kubernetes stays at 1.36.8" in host.logs


@pytest.mark.parametrize("pods", ["none", "no tag", "broken"])
def test_static_pods_that_name_no_version_leave_the_kubelet_to_decide(node, pods, capsys):
    host = node(SAME)
    for path in ku.CONTROL_PLANE_MANIFESTS:
        host.write(path, {"none": "", "broken": "spec: [\n",
                          "no tag": "spec: {containers: [{image: mirror/kube@sha256:0}]}\n"}[pods])
    assert "older than its kubelet" not in status(host, capsys)[0]
    assert run_cli(host, "run", "--yes") == 0 and no_kubeadm(host)


# --- what a person sees ---------------------------------------------------------------------

def test_status_says_it_until_the_hop_has_repaired_it(node, capsys):
    host = node(SAME)
    host.apiserver_up = False       # it is read from the node's own files
    text, info = status(host, capsys)
    assert WARNING + ("The next hop to a node release with Kubernetes 1.36 brings it up, a cluster patch does "
                      "not. " + GUIDE) in text.splitlines()
    assert info["controlPlaneBehind"] == {"controlPlane": OLD, "kubelet": HERE}
    host.apiserver_up = True
    assert run_cli(host, "run", "--yes") == 0
    finish(host)
    text, info = status(host, capsys)
    assert "older than its kubelet" not in text and "controlPlaneBehind" not in info


def test_a_patch_behind_needs_no_special_release(node, capsys):
    host = node(SAME, control_plane="1.36.6")
    assert "(1.36.8). The next hop to a node release brings it up, a cluster patch does not." in status(host, capsys)[0]
    assert run_cli(host, "run", "--yes") == 0
    assert [c[3] for c in kubeadm_calls(host, "apply")] == ["v1.36.8"]


def test_one_static_pod_that_is_behind_counts(node):
    host = node(SAME, control_plane=None)
    path = ku.CONTROL_PLANE_MANIFESTS[-1]
    host.write(path, host.read(path).replace(HERE, OLD))
    assert own_version(host) == OLD
