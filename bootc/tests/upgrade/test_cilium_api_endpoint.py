"""Cilium gets the API server's endpoint before the sync (#172).

With kube-proxy replacement on, the Cilium agents reach the API server through
the kubernetes Service, which they serve themselves. On a cluster with one
control plane, the agents on the workers drop its backend while that node
reboots and never learn it again, so a k4all-operator pod on a worker loses
its lease and the sync waits on it. After the bootstrap node's reboot, before
the sync, the tool gives the Cilium pods KUBERNETES_SERVICE_HOST and _PORT, the
endpoint k4all-operator v0.7.0 gives the chart (gpillon/k4all-operator#91).
"""

import json

import pytest
import yaml

from conftest import FakeHost, Proc, json_patch, ku, run_cli, write_graph
from test_driver import NEW_MANIFEST, STREAM_26, finish

HOST, PORT = ku.SERVICE_HOST_ENV, ku.SERVICE_PORT_ENV


def workload(kind, name, init=(), containers=()):
    """A DaemonSet or Deployment as the Cilium 1.20 chart renders it,
    without k8sServiceHost: (container name, env names) pairs."""
    def ctrs(items):
        return [{"name": n, "image": "quay.io/cilium/%s:v1.20.5" % name,
                 **({"env": [{"name": e, "value": "x"} for e in env]} if env else {})}
                for n, env in items]
    spec = {"containers": ctrs(containers)}
    if init:
        spec["initContainers"] = ctrs(init)
    return {"apiVersion": "apps/v1", "kind": kind,
            "metadata": {"name": name, "namespace": "kube-system"},
            "spec": {"template": {"spec": spec}}}


def cilium_objects(envoy=True):
    objects = {
        "daemonset/cilium": workload("DaemonSet", "cilium", init=[
            ("config", ["K8S_NODE_NAME", "CILIUM_K8S_NAMESPACE"]),
            ("mount-cgroup", ["CGROUP_ROOT", "BIN_PATH"]),
            ("apply-sysctl-overwrites", ["BIN_PATH"]),
            ("mount-bpf-fs", []),
            ("clean-cilium-state", ["CILIUM_ALL_STATE", "CILIUM_BPF_STATE"]),
            ("install-cni-binaries", []),
        ], containers=[("cilium-agent", ["K8S_NODE_NAME", "GOMEMLIMIT"])]),
        "deployment/cilium-operator": workload("Deployment", "cilium-operator",
                                               containers=[("cilium-operator", [
                                                   "K8S_NODE_NAME"])]),
    }
    if envoy:
        objects["daemonset/cilium-envoy"] = workload(
            "DaemonSet", "cilium-envoy", containers=[("cilium-envoy", ["K8S_NODE_NAME"])])
    return objects


def apiserver_pod(endpoint, node="k4all-node-1"):
    return {"metadata": {"name": "kube-apiserver-" + node, "namespace": "kube-system",
                         "labels": {"component": "kube-apiserver", "tier": "control-plane"},
                         "annotations": {ku.APISERVER_ENDPOINT_ANNOTATION: endpoint}}}


class CiliumClusterHost(FakeHost):
    """A cluster with Cilium (kube-proxy replacement on, kube-proxy running),
    two nodes, one control plane, no API server endpoint in the Cilium pods."""

    def __init__(self, root, nodes=2, **kw):
        super().__init__(root, nodes=nodes, **kw)
        self.kube_system_objects = cilium_objects()
        self.cilium_data = {"kube-proxy-replacement": "true", "routing-mode": "tunnel"}
        self.apiserver_pods = [apiserver_pod("192.0.2.10:6443")]

    def _kubectl(self, args, input_text, kubeconfig=""):
        if args[:5] == ["-n", "kube-system", "get", "configmap", "cilium-config"]:
            if self.cilium_data is None:
                return Proc(returncode=1, stderr='Error from server (NotFound): '
                            'configmaps "cilium-config" not found')
            return Proc(json.dumps({"data": dict(self.cilium_data)}))
        return super()._kubectl(args, input_text, kubeconfig)


@pytest.fixture
def make(tmp_path):
    def factory(**kw):
        return CiliumClusterHost(tmp_path / "root", **kw)
    return factory


def upgrader(host):
    return ku.Upgrader(host, ku.load_config(host))


def env_of(host, key):
    """{container: {name: value}} of a kube-system workload."""
    spec = host.kube_system_objects[key]["spec"]["template"]["spec"]
    return {c["name"]: {e["name"]: e.get("value", e.get("valueFrom"))
                        for e in c.get("env") or []}
            for c in (spec.get("initContainers") or []) + spec["containers"]}


def assert_endpoint(host, key, address, port):
    for container, env in env_of(host, key).items():
        assert env[HOST] == address and env[PORT] == str(port), container


def warnings(host):
    return [m for m in host.logs if m.startswith("WARNING:")]


# --- every condition true -----------------------------------------------------
@pytest.mark.parametrize("endpoint,address,port", [
    ("192.0.2.100:6443", "192.0.2.100", 6443),      # kube-vip's VIP
    ("192.0.2.100", "192.0.2.100", 6443),           # no port: kubeadm's
    ("api.cluster.example.test:8443", "api.cluster.example.test", 8443),
    ("[2001:db8::100]:6443", "2001:db8::100", 6443),
    ("2001:db8::100", "2001:db8::100", 6443),
])
def test_the_control_plane_endpoint_reaches_every_container(make, endpoint, address, port):
    host = make()
    host.cluster_config["controlPlaneEndpoint"] = endpoint
    before = {key: env_of(host, key) for key in host.kube_system_objects}
    upgrader(host)._cilium_api_endpoint()
    assert [key for key, _ in host.object_patches] == [
        "daemonset/cilium", "daemonset/cilium-envoy", "deployment/cilium-operator"]
    for key in host.kube_system_objects:
        assert_endpoint(host, key, address, port)
        for container, env in before[key].items():    # the chart's env stays
            assert env.items() <= env_of(host, key)[container].items()
    assert warnings(host) == []
    assert any("%s=%s %s=%s" % (HOST, address, PORT, port) in m and "roll" in m
               for m in host.logs)


def test_without_control_plane_endpoint_the_advertised_address(make):
    host = make()
    assert "controlPlaneEndpoint" not in host.cluster_config
    upgrader(host)._cilium_api_endpoint()
    for key in host.kube_system_objects:
        assert_endpoint(host, key, "192.0.2.10", 6443)


def test_the_control_plane_endpoint_comes_before_the_advertised_address(make):
    host = make()
    host.cluster_config["controlPlaneEndpoint"] = "192.0.2.100:6443"
    host.apiserver_pods = [apiserver_pod("192.0.2.10:6443")]
    upgrader(host)._cilium_api_endpoint()
    assert_endpoint(host, "daemonset/cilium", "192.0.2.100", 6443)


def test_without_cilium_envoy_cilium_and_its_operator(make):
    host = make()
    del host.kube_system_objects["daemonset/cilium-envoy"]
    upgrader(host)._cilium_api_endpoint()
    assert [key for key, _ in host.object_patches] == [
        "daemonset/cilium", "deployment/cilium-operator"]
    assert warnings(host) == []


def test_one_json_patch_per_object_that_tests_each_container_first(make):
    host = make()
    upgrader(host)._cilium_api_endpoint()
    key, ops = host.object_patches[0]
    names = [op["value"] for op in ops if op["op"] == "test"
             and op["path"].endswith("/name") and "/env/" not in op["path"]]
    assert names == ["config", "mount-cgroup", "apply-sysctl-overwrites", "mount-bpf-fs",
                     "clean-cilium-state", "install-cni-binaries", "cilium-agent"]
    # a template changed since it was read fails the patch, untouched
    swapped = json.loads(json.dumps(host.kube_system_objects[key]))
    spec = swapped["spec"]["template"]["spec"]
    spec["initContainers"].reverse()
    with pytest.raises(AssertionError):
        json_patch(swapped, ops)


def test_an_env_set_otherwise_is_replaced(make):
    """The kubelet's port for the Service, a valueFrom: the endpoint wins."""
    host = make()
    op = host.kube_system_objects["deployment/cilium-operator"]
    op["spec"]["template"]["spec"]["containers"][0]["env"] += [
        {"name": PORT, "value": "443"},
        {"name": HOST, "valueFrom": {"configMapKeyRef": {"name": "x", "key": "host"}}}]
    upgrader(host)._cilium_api_endpoint()
    env = host.kube_system_objects["deployment/cilium-operator"][
        "spec"]["template"]["spec"]["containers"][0]["env"]
    assert env[1:] == [{"name": PORT, "value": "6443"},
                       {"name": HOST, "value": "192.0.2.10"}]
    assert len(env) == 3


# --- any condition false: nothing changes ---------------------------------------
@pytest.mark.parametrize("change", [
    "no cilium", "kube-proxy replacement off", "kube-proxy replacement unset",
    "no cilium-config", "the agent has the endpoint", "one node", "a worker",
    "a control plane",
])
def test_any_condition_false_changes_nothing(make, change):
    kw = {"role": "worker"} if change == "a worker" else \
        {"role": "control"} if change == "a control plane" else \
        {"nodes": 1} if change == "one node" else {}
    host = make(**kw)
    if change == "no cilium":
        host.kube_system_objects = {}
    elif change == "kube-proxy replacement off":
        host.cilium_data["kube-proxy-replacement"] = "false"
    elif change == "kube-proxy replacement unset":
        del host.cilium_data["kube-proxy-replacement"]
    elif change == "no cilium-config":
        host.cilium_data = None
    elif change == "the agent has the endpoint":
        agent = host.kube_system_objects["daemonset/cilium"]["spec"]["template"][
            "spec"]["containers"][0]
        agent["env"].append({"name": HOST, "value": "192.0.2.10"})
    upgrader(host)._cilium_api_endpoint()
    assert host.object_patches == []
    assert warnings(host) == []


@pytest.mark.parametrize("components,patched", [
    ({"cilium": {"type": "helm", "management": "Unmanaged"}}, False),
    ({"cilium": {"type": "helm", "management": "Managed"}}, True),
    ({"cilium": {"type": "helm"}}, True),                 # Managed by default
    ({"k4all-operator": {"type": "manifest"}}, True),     # no cilium entry
    (None, True),                                         # no ReleaseManifest
])
def test_an_unmanaged_cilium_is_the_admins(make, components, patched):
    """k4all never touches an Unmanaged component, the host neither."""
    host = make()
    if components is not None:
        host.release_manifest = {"metadata": {"name": "k4all"},
                                 "spec": {"components": components}}
    upgrader(host)._cilium_api_endpoint()
    assert bool(host.object_patches) is patched
    skipped = [m for m in host.logs if "Cilium is Unmanaged: its API endpoint "
               "is left to you" in m]
    assert len(skipped) == (0 if patched else 1)
    assert warnings(host) == []


def test_the_second_pass_changes_nothing(make):
    """Later hops, a SYNC run again after a HOLD: the env is there."""
    host = make()
    up = upgrader(host)
    up._cilium_api_endpoint()
    patched = list(host.object_patches)
    up._cilium_api_endpoint()
    assert host.object_patches == patched
    assert warnings(host) == []


@pytest.mark.parametrize("pods,why", [
    ([], "no kube-apiserver pod has"),
    ([apiserver_pod("192.0.2.10:6443"), apiserver_pod("192.0.2.11:6443", "k4all-node-2")],
     "advertise several (192.0.2.10:6443, 192.0.2.11:6443)"),
])
def test_no_endpoint_is_guessed(make, pods, why):
    host = make()
    host.apiserver_pods = pods
    upgrader(host)._cilium_api_endpoint()
    assert host.object_patches == []
    warning, = warnings(host)
    assert why in warning and "the sync may wait" in warning


def test_an_endpoint_that_is_none_is_a_warning(make):
    host = make()
    host.cluster_config["controlPlaneEndpoint"] = "192.0.2.100:http"
    upgrader(host)._cilium_api_endpoint()
    assert host.object_patches == []
    warning, = warnings(host)
    assert "'192.0.2.100:http' is no host[:port]" in warning


def test_a_failed_patch_is_a_warning_and_the_others_go_on(make):
    host = make()
    host.patch_fails = {"daemonset/cilium"}
    upgrader(host)._cilium_api_endpoint()
    assert [key for key, _ in host.object_patches] == [
        "daemonset/cilium", "daemonset/cilium-envoy", "deployment/cilium-operator"]
    warning, = warnings(host)
    assert "daemonset/cilium not patched with %s=192.0.2.10 %s=6443" % (HOST, PORT) in warning
    assert "admission webhook denied" in warning
    assert HOST not in env_of(host, "daemonset/cilium")["cilium-agent"]
    assert_endpoint(host, "deployment/cilium-operator", "192.0.2.10", 6443)


def test_an_api_that_does_not_answer_is_a_warning(make):
    host = make()
    host.apiserver_up = False
    upgrader(host)._cilium_api_endpoint()
    warning, = warnings(host)
    assert "daemonset/cilium cannot be read" in warning


# --- where it runs in the hop -----------------------------------------------------
def test_the_sync_phase_heals_cilium_before_the_operator_and_the_sync(make, monkeypatch):
    host = make()
    up = upgrader(host)
    order = []
    monkeypatch.setattr(up, "resume_operator_or_fail", lambda hop: order.append(
        ("resume", len(host.object_patches))))
    monkeypatch.setattr(up, "sync_manifest", lambda state=None: order.append(
        ("sync", len(host.object_patches))))
    up.sync({"hop": {"syncManifest": True}})
    assert order == [("resume", 3), ("sync", 3)]


def two_node_hop(make):
    """v2.6.0 -> v2.6.1, a patch with a sync, on the bootstrap node of a
    cluster with a worker."""
    host = make(version="v2.6.0", kubernetes="1.36.6")
    write_graph(host, STREAM_26)
    image = json.loads(json.dumps(NEW_MANIFEST))
    image["spec"]["components"]["k4all-operator"]["version"] = "v0.5.1"
    host.write(ku.IMAGE_RELEASE_MANIFEST, yaml.safe_dump(image))
    cluster = json.loads(json.dumps(image))
    cluster["spec"]["components"]["k4all-operator"]["version"] = "v0.5.0"
    host.release_manifest = cluster
    host.operator_running = "v0.5.0"
    return host


def test_the_hop_heals_cilium_after_the_reboot_before_step_1(make):
    host = two_node_hop(make)
    assert run_cli(host, "run", "--to", "v2.6.1", "--yes") == 0
    assert host.object_patches == [], "not before the reboot"
    st = finish(host)
    assert st["phase"] == "DONE" and st["current"] == "v2.6.1"
    for key in host.kube_system_objects:
        assert_endpoint(host, key, "192.0.2.10", 6443)
    patch = next(i for i, c in enumerate(host.calls)
                 if c[:1] == ["kubectl"] and c[3:6] == ["-n", "kube-system", "patch"])
    step_1 = next(i for i, c in enumerate(host.calls)
                  if c[:1] == ["kubectl"] and c[3:5] == ["patch", "releasemanifest"]
                  and "json" in c)
    assert patch < step_1


def test_a_failed_patch_lets_the_hop_go_on(make):
    host = two_node_hop(make)
    host.patch_fails = {"daemonset/cilium", "daemonset/cilium-envoy",
                        "deployment/cilium-operator"}
    assert run_cli(host, "run", "--to", "v2.6.1", "--yes") == 0
    st = finish(host)
    assert st["phase"] == "DONE" and st["current"] == "v2.6.1"
    assert len([w for w in warnings(host) if "cilium: the API server's endpoint" in w]) == 3
    assert host.applied_manifests, "the sync went on"


# --- the endpoint as k4all-operator reads it ---------------------------------------
@pytest.mark.parametrize("text,want", [
    ("192.0.2.10:6443", ("192.0.2.10", 6443)),
    ("192.0.2.10", ("192.0.2.10", 6443)),
    ("api.example.test:443", ("api.example.test", 443)),
    ("api.example.test", ("api.example.test", 6443)),
    ("[2001:db8::1]:8443", ("2001:db8::1", 8443)),
    ("[2001:db8::1]", ("2001:db8::1", 6443)),
    ("2001:db8::1", ("2001:db8::1", 6443)),
    ("::ffff:192.0.2.10", ("::ffff:192.0.2.10", 6443)),
    ("192.0.2.10:06443", ("192.0.2.10", 6443)),
    ("", None),
    (":6443", None),
    ("192.0.2.10:", None),
    ("192.0.2.10:0", None),
    ("192.0.2.10:65536", None),
    ("192.0.2.10:-1", None),
    ("192.0.2.10:https", None),
    ("a:b:c", None),
    ("[2001:db8::1]x", None),
    ("2001:db8::1%eth0", None),
    ("[]", None),
])
def test_parse_endpoint(text, want):
    assert ku.parse_endpoint(text) == want
