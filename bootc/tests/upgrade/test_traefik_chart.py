"""The Traefik chart, rendered with the release's values.

The operator's Traefik hook adds the Service, the host ports, the default
class and the HTTPS read timeout to these values: HOST_PORTS and DEDICATED_IP
are what it adds in its two modes. Needs helm (K4ALL_TEST_HELM or PATH; GitHub's
runners have it) and the chart's repository. Without helm the tests are
skipped, and so they are when the chart cannot be downloaded, except on
GitHub, where that is a failure.
"""

import copy
import os
import shutil
import subprocess

import pytest
import yaml

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))
MANIFEST = os.path.join(REPO, "bootc", "overlay", "usr", "local", "share",
                        "k4all-release.yaml")
HELM = os.environ.get("K4ALL_TEST_HELM") or shutil.which("helm")

pytestmark = pytest.mark.skipif(HELM is None, reason="needs helm (K4ALL_TEST_HELM or PATH)")

HTTPS_TIMEOUT = {"transport": {"respondingTimeouts": {"readTimeout": "12h"}}}
HOST_PORTS = {
    "service": {"labels": {"k4all-ingress": "traefik"},
                "spec": {"type": "ClusterIP", "externalIPs": ["192.0.2.10"]}},
    "ingressClass": {"isDefaultClass": True},
    "ports": {"web": {"hostPort": 80}, "websecure": dict(HTTPS_TIMEOUT, hostPort=443)},
    "updateStrategy": {"rollingUpdate": {"maxUnavailable": 1, "maxSurge": 0}},
}
DEDICATED_IP = {
    "service": {"labels": {"k4all-ingress": "traefik"},
                "spec": {"type": "LoadBalancer", "loadBalancerIP": "192.0.2.20",
                         "loadBalancerClass": "kube-vip.io/kube-vip-class"}},
    "ingressClass": {"isDefaultClass": True},
    "ports": {"websecure": HTTPS_TIMEOUT},
}


def merged(base, over):
    """over on top of base, map by map, as the operator layers values."""
    out = copy.deepcopy(base)
    for key, value in over.items():
        both = isinstance(value, dict) and isinstance(out.get(key), dict)
        out[key] = merged(out[key], value) if both else copy.deepcopy(value)
    return out


@pytest.fixture(scope="module")
def chart(tmp_path_factory):
    """The pinned chart, unpacked, with the component's entry."""
    with open(MANIFEST, encoding="utf-8") as stream:
        component = yaml.safe_load(stream)["spec"]["components"]["traefik"]
    folder = tmp_path_factory.mktemp("traefik-chart")
    env = dict(os.environ, HELM_CACHE_HOME=str(folder / "cache"),
               HELM_CONFIG_HOME=str(folder / "config"), HELM_DATA_HOME=str(folder / "data"))
    command = [HELM, "pull", component["chart"], "--repo", component["repo"],
               "--version", component["version"], "--untar", "--untardir", str(folder / "chart")]
    for _ in range(3):
        pull = subprocess.run(command, env=env, capture_output=True, text=True, check=False)
        if pull.returncode == 0:
            return component, str(folder / "chart" / component["chart"]), env
        shutil.rmtree(folder / "chart", ignore_errors=True)
    message = "cannot download the Traefik chart: %s" % pull.stderr.strip()
    if os.environ.get("GITHUB_ACTIONS") == "true":
        pytest.fail(message)
    pytest.skip(message)


@pytest.fixture
def render(chart, tmp_path):
    component, path, env = chart

    def run(hook_values):
        values = tmp_path / "values.yaml"
        values.write_text(yaml.safe_dump(merged(component["values"], hook_values)))
        # helm also checks the values against the chart's schema here
        out = subprocess.run(
            [HELM, "template", "traefik", path, "--namespace", component["namespace"],
             "--values", str(values)], env=env, capture_output=True, text=True, check=False)
        assert out.returncode == 0, out.stderr
        docs = [doc for doc in yaml.safe_load_all(out.stdout) if doc]
        return {(doc["kind"], doc["metadata"]["name"]): doc for doc in docs}
    return run


def container_of(objects):
    container, = objects[("DaemonSet", "traefik")]["spec"]["template"]["spec"]["containers"]
    return container


@pytest.mark.parametrize("hook_values", [HOST_PORTS, DEDICATED_IP],
                         ids=["host-ports", "dedicated-ip"])
def test_both_entry_points_read_long_uploads(render, hook_values):
    # k4all#228: Traefik cuts a request it has not read within 60 s
    args = container_of(render(hook_values))["args"]
    for entry_point in ("web", "websecure"):
        flag = "--entryPoints.%s.transport.respondingTimeouts.readTimeout=" % entry_point
        assert [a for a in args if a.startswith(flag)] == [flag + "12h"]


def test_ingresses_of_class_nginx_are_served(render):
    objects = render(HOST_PORTS)
    args = container_of(objects)["args"]
    assert "--providers.kubernetesingressnginx" in args
    assert "--providers.kubernetesingressnginx.httpEntryPoint=web" in args
    assert "--providers.kubernetesingressnginx.httpsEntryPoint=websecure" in args
    nginx = objects[("IngressClass", "nginx")]
    assert nginx["spec"]["controller"] == "k8s.io/ingress-nginx"
    default = "ingressclass.kubernetes.io/is-default-class"
    assert nginx["metadata"]["annotations"][default] == "false"
    assert objects[("IngressClass", "traefik")]["metadata"]["annotations"][default] == "true"


def test_the_gateway_provider_stays_off(render):
    # Traefik 3.8 needs the Gateway API CRDs of 1.7 for it; Cilium pins 1.6
    args = container_of(render(HOST_PORTS))["args"]
    assert not [a for a in args if a.lower().startswith("--providers.kubernetesgateway")]


def test_the_redirect_to_https_is_there(render):
    objects = render(HOST_PORTS)
    # an Ingress names it across providers (...@kubernetescrd): from Traefik
    # 3.8.1 an empty crossProviderNamespaces refuses every such name
    args = container_of(objects)["args"]
    assert not [a for a in args if "crossprovidernamespaces" in a.lower()]
    middleware = objects[("Middleware", "redirect-https")]
    assert middleware["metadata"]["namespace"] == "traefik"
    assert middleware["spec"] == {"redirectScheme": {"scheme": "https", "permanent": True}}


def test_host_ports_without_a_dedicated_ip(render):
    objects = render(HOST_PORTS)
    ports = {p["name"]: p.get("hostPort") for p in container_of(objects)["ports"]}
    assert (ports["web"], ports["websecure"]) == (80, 443)
    assert objects[("Service", "traefik")]["spec"]["type"] == "ClusterIP"


def test_the_dedicated_ip_and_its_load_balancer_class(render):
    objects = render(DEDICATED_IP)
    spec = objects[("Service", "traefik")]["spec"]
    assert spec["type"] == "LoadBalancer"
    assert spec["loadBalancerIP"] == "192.0.2.20"
    assert spec["loadBalancerClass"] == "kube-vip.io/kube-vip-class"
    assert not [p for p in container_of(objects)["ports"] if "hostPort" in p]
