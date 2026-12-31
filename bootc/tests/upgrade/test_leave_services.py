"""The pods of a node that reboots leave their Services first (k4all#376).

A drain leaves the pods of DaemonSets, Traefik's among them. The tool stops
the kubelet and then the pods, so nothing told the API that they stop. They
stayed ready endpoints until Kubernetes counted the node as lost, and in that
minute the other nodes sent a part of the requests there.

Now the tool writes that they are not ready, between the kubelet's stop and
theirs, and gives the other nodes a moment. The next kubelet that starts
writes how its pods really are, so nothing has to be taken back.
"""

import json
import os

import pytest

from conftest import Proc, ku, run_cli, sandbox, write_graph
from test_drain import STREAM_23

ME = "k4all-node-1"
WAIT = 5            # seconds for the other nodes to follow
STAY = "pods of this node can stay in their Services"


class PowerLoss(BaseException):
    """Nothing of the tool runs after it."""


def pod(namespace, name, node=ME, ready=True, static=False):
    owner = {"kind": "Node", "name": node} if static else {
        "kind": "DaemonSet", "name": name.rsplit("-", 1)[0]}
    return {"apiVersion": "v1", "kind": "Pod",
            "metadata": {"namespace": namespace, "name": name,
                         "resourceVersion": "41", "labels": {"app": name},
                         "annotations": {ku.MIRROR_ANNOTATION: "x"} if static else {},
                         "ownerReferences": [dict(owner, controller=True)]},
            "spec": {"nodeName": node, "containers": [{"name": "main"}]},
            "status": {"phase": "Running", "conditions": [
                {"type": "PodScheduled", "status": "True"},
                {"type": "Ready", "status": "True" if ready else "False",
                 "lastTransitionTime": "2026-01-01T00:00:00Z"}]}}


def ready(host):
    """The names of the pods that the API has as ready."""
    return {p["metadata"]["name"] for p in host.pods if ku.node_ready(p)}


def cluster(make_host, role="control", nodes=3):
    """A node with two DaemonSet pods behind Services, one that is not ready
    and a static pod; Traefik runs on the next node too. The API is told how
    a pod is by the kubelet while it runs, and by `replace` when not.
    ``host.seen``: (command, the ready pods, the clock) at each command."""
    host = make_host(version="v2.3.0", kubernetes="1.35.10", role=role)
    write_graph(host, STREAM_23)
    host.node_count = nodes
    host.pods = [pod("traefik", "traefik-aaaaa"), pod("shop", "web-bbbbb"),
                 pod("shop", "broken-ccccc", ready=False),
                 pod("kube-system", "kube-apiserver-" + ME, static=True),
                 pod("traefik", "traefik-ddddd", node="k4all-node-2")]
    host.sandboxes = [sandbox("p-traefik", "traefik", "traefik-aaaaa")]
    host.seen, host.replaced, host.conflicts = [], [], ()
    host.api_gone_after_kubelet = False
    host.before = lambda argv: None     # called before each command
    dispatch, kubectl = host._dispatch, host._kubectl

    def command(argv, input_text):
        host.seen.append((list(argv), ready(host), host.clock))
        host.before(argv)
        return dispatch(argv, input_text)

    def answer(args, input_text, kubeconfig=""):
        if host.api_gone_after_kubelet and not host.kubelet_running:
            return Proc(returncode=1, stderr="Unable to connect to the server: "
                        "context deadline exceeded")
        if args[0] == "patch" and args[1].startswith("pod") \
                and kubeconfig.endswith("/kubelet.conf"):
            # Node authorizer: update and patch of pods/status, no get
            return Proc(returncode=1, stderr="pods is forbidden: cannot get "
                        "resource \"pods/status\"")
        if args[:2] != ["replace", "--subresource=status"]:
            return kubectl(args, input_text, kubeconfig)
        out, err = [], []
        for new in json.loads(input_text)["items"]:
            name = new["metadata"]["name"]
            if name in host.conflicts:
                err.append("Error from server (Conflict): " + name)
                continue
            host.replaced.append(new)
            out.append("pod/%s replaced\n" % name)
            if not host.kubelet_running:
                host.pods = [new if p["metadata"]["name"] == name else p
                             for p in host.pods]
        return Proc("".join(out), 1 if err else 0, "\n".join(err))
    host._dispatch, host._kubectl = command, answer
    return host


def hop(host):
    assert run_cli(host, "run", "--to", "v2.3.1", "--yes") == 0


def at(host, *command):
    """(the ready pods, the clock) when ``command`` ran last."""
    return [seen[1:] for seen in host.seen
            if tuple(seen[0][:len(command)]) == command][-1]


def why_not(host):
    return [line for line in host.logs if STAY in line]


@pytest.mark.parametrize("role", ["bootstrap", "control"])
def test_the_pods_leave_their_services_before_they_stop(make_host, role):
    host = cluster(make_host, role)
    hop(host)
    assert host.reboots == 1
    stays = {"kube-apiserver-" + ME, "traefik-ddddd"}
    _, kubelet = at(host, "systemctl", "stop", "kubelet")
    left, stopped = at(host, "sh", "-c", ku.STOP_PODS_SCRIPT)
    assert left == stays
    # the other nodes had their time in between
    assert (stopped - kubelet).total_seconds() == WAIT
    assert not why_not(host)


def test_only_the_condition_of_the_pods_changes(make_host):
    """No label, annotation or taint that somebody has to take away."""
    host = cluster(make_host)
    before = {p["metadata"]["name"]: json.loads(json.dumps(p)) for p in host.pods}
    hop(host)
    assert [p["metadata"]["name"] for p in host.replaced] == [
        "traefik-aaaaa", "web-bbbbb"]
    for new in host.replaced:
        cond = new["status"]["conditions"][1]
        assert (cond["type"], cond["status"]) == ("Ready", "False")
        assert cond["lastTransitionTime"] > "2026-01-01T00:00:00Z"
        old = before[new["metadata"]["name"]]
        old["status"]["conditions"][1] = cond
        assert new == old


def test_a_worker_does_it_with_its_kubelet_conf(make_host):
    """It may write the status of its own pods, but not read pods/status."""
    host = cluster(make_host, "worker")
    host.unschedulable = True
    hop(host)
    assert host.reboots == 1
    assert at(host, "sh", "-c", ku.STOP_PODS_SCRIPT)[0] == {
        "kube-apiserver-" + ME, "traefik-ddddd"}
    assert not why_not(host)


def test_a_single_node_does_not_wait(make_host):
    host = cluster(make_host, "bootstrap", nodes=1)
    hop(host)
    assert host.reboots == 1 and not host.replaced
    assert at(host, "sh", "-c", ku.STOP_PODS_SCRIPT)[1] == \
        at(host, "systemctl", "stop", "kubelet")[1]
    assert not why_not(host)


def test_a_bootstrap_node_without_its_admin_conf_does_it_too(make_host):
    """Its kubelet.conf may not list the Nodes, so it does not ask for them."""
    host = cluster(make_host, "bootstrap")
    os.unlink(host.path(ku.ADMIN_KUBECONFIG))
    host.write(ku.KUBELET_KUBECONFIG, "")
    host.kubelet_running = False
    ku.Upgrader(host, ku.load_config(host)).leave_services()
    assert ready(host) == {"kube-apiserver-" + ME, "traefik-ddddd"}
    assert not why_not(host)
    assert not [cmd for cmd, _, _ in host.seen if "nodes" in cmd]


@pytest.mark.parametrize("role", ["bootstrap", "control"])
def test_an_api_that_does_not_answer_does_not_stop_the_hop(make_host, role):
    host = cluster(make_host, role)
    host.api_gone_after_kubelet = True
    hop(host)
    assert host.reboots == 1 and host.pods_stopped
    assert at(host, "sh", "-c", ku.STOP_PODS_SCRIPT)[1] == \
        at(host, "systemctl", "stop", "kubelet")[1]
    assert len(why_not(host)) == 1 and "context deadline" in why_not(host)[0]


def test_one_pod_that_cannot_be_written_holds_nothing(make_host):
    host = cluster(make_host)
    host.conflicts = ("traefik-aaaaa",)
    hop(host)
    assert host.reboots == 1
    left, stopped = at(host, "sh", "-c", ku.STOP_PODS_SCRIPT)
    assert "web-bbbbb" not in left
    assert (stopped - at(host, "systemctl", "stop", "kubelet")[1]
            ).total_seconds() == WAIT
    assert len(why_not(host)) == 1
    assert "1 of 2 pods" in why_not(host)[0] and "Conflict" in why_not(host)[0]


def test_resume_does_the_step_again(make_host):
    """The tool is killed after the pods left their Services: `resume` makes
    the reboot, and has nothing more to write or to wait for."""
    host = cluster(make_host)

    def lose(argv):
        if argv[0] == "sh":
            raise PowerLoss()
    host.before = lose
    with pytest.raises(PowerLoss):
        hop(host)
    assert host.reboots == 0 and len(host.replaced) == 2
    host.before = lambda argv: None
    run_cli(host, "resume")
    assert host.reboots == 1 and len(host.replaced) == 2
    assert at(host, "sh", "-c", ku.STOP_PODS_SCRIPT)[1] == \
        at(host, "systemctl", "stop", "kubelet")[1]


def test_the_rollback_reboot_does_it_too(make_host):
    host = cluster(make_host)
    host.healthy_after_boot = False
    hop(host)
    host.pods = [pod("traefik", "traefik-aaaaa")]   # the new kubelet's word
    run_cli(host, "resume")
    assert ku.load_state(host)["phase"] == "ROLLBACK_REBOOT"
    assert len(host.replaced) == 3 and ready(host) == set()
