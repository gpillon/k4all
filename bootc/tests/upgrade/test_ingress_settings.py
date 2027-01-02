"""ingress.nginx in the ClusterConfig of the cluster (k4all-operator#267).

The CRD of k4all v2.9.0 has no spec.ingress.nginx. From the moment it is
applied the API server drops the key, so a ClusterConfig that has only that
key (an old file was written back) would lose the dedicated IP of Traefik.
Every sync moves the settings before the new operator, with which the CRD
comes. What k4all-migrate-config.sh does with the file is in
test_ingress_scripts.py, and so is the comparison of the two.
"""

import copy

import pytest
import yaml

from conftest import Proc, ku, publish_graph, release, run_cli, write_graph
from test_cluster_sync import manifest, patch

R, C, NEXT = "v2.8.0", "v2.8.1", "v2.9.0"
GRAPH = [
    release("v2.7.8", "patch", "v2.7.0", "1.36.8", "1.36", 45),
    release(R, "minor", "v2.7.8", "1.36.8", "1.36", 45, syncManifest=True),
    release(NEXT, "minor", R, "1.36.8", "1.36", 45, syncManifest=True),
]
IP = "198.51.100.40"
GONE = "v0.10.0"        # the k4all-operator whose CRD has no ingress.nginx
OLD = {"nginx": {"dedicatedIP": IP, "isDefault": False},
       "cilium": {"dedicatedIP": "198.51.100.41"}}
MOVED = {"traefik": OLD["nginx"], "cilium": OLD["cilium"]}


@pytest.fixture
def cluster(make_host):
    """The bootstrap node of a cluster of v2.8.0 whose ClusterConfig has
    ``ingress``. With the new k4all-operator comes a CRD without
    ingress.nginx: from then on the API server drops that key."""
    def factory(ingress=None, mode="auto"):
        host = make_host(version=R, kubernetes="1.36.8", role="bootstrap")
        write_graph(host, GRAPH)
        host.write(ku.CONFIG_FILE, "mode: %s\n" % mode)
        host.write(ku.IMAGE_RELEASE_MANIFEST, yaml.safe_dump(manifest(R)))
        host.release_manifest = manifest(R)
        host._refresh_status()
        host.annotations.update({ku.ANNOTATION_RELEASE: R,
                                 ku.ANNOTATION_NODE_TYPE: "bootstrap"})
        host.labels[ku.LABEL_CONTROL_PLANE] = ""
        host.k4all_config = {
            "kind": "ClusterConfig", "metadata": {"name": "k4all-cluster-config"},
            "spec": {"ingress": copy.deepcopy(OLD if ingress is None else ingress),
                     "proxy": {"httpProxy": ""}}}
        update = host._update_manifest

        def update_manifest(kind, body):
            update(kind, body)
            if operator_of(host).startswith("v0.10.0"):
                host.ingress_keys = {"traefik", "cilium"}
                ingress_of(host).pop("nginx", None)
        host._update_manifest = update_manifest
        return host
    return factory


def operator_of(host):
    return host.release_manifest["spec"]["components"]["k4all-operator"]["version"]


def ingress_of(host):
    return host.k4all_config["spec"]["ingress"]


def move(host, operator=GONE):
    ku.Upgrader(host, ku.load_config(host)).move_ingress_settings(
        ku.ADMIN_KUBECONFIG, manifest(NEXT, operator=operator))


def written(host):
    """The kubectl commands that write the ClusterConfig, the dry runs too."""
    return [c for c in host.calls if "clusterconfigs" in c and "get" not in c]


def hop(host, operator=GONE):
    """The hop into v2.9.0, with the tool of the new image after the reboot."""
    run_cli(host, "run", "--to", NEXT, "--yes")
    host.write(ku.IMAGE_RELEASE_MANIFEST, yaml.safe_dump(
        manifest(NEXT, operator=operator, traefik="39.0.1")))
    run_cli(host, "resume", "--boot")
    return ku.load_state(host)


def cluster_patch(host, operator=GONE):
    publish_graph(host, GRAPH[:2], [patch(host, C, image=R, doc=manifest(
        C, operator=operator, traefik="39.0.1"))])
    run_cli(host, "auto")
    return ku.load_state(host)


def by_hand(host, operator=GONE):
    host.write(ku.IMAGE_RELEASE_MANIFEST, yaml.safe_dump(
        manifest(C, operator=operator, traefik="39.0.1")))
    host.cli = run_cli(host, "sync-manifest")
    return {}


@pytest.mark.parametrize("sync", [hop, cluster_patch, by_hand])
def test_the_dedicated_ip_of_traefik_stays_in_every_sync(cluster, sync):
    host = cluster()
    st = sync(host)
    assert operator_of(host) != "v0.8.0", "the new operator is there"
    assert ingress_of(host) == MOVED
    assert "hold" not in st or not st["hold"]
    assert ("ClusterConfig: moved spec.ingress.nginx to spec.ingress.traefik "
            "(dedicatedIP '%s', isDefault false)" % IP) in host.logs
    assert len(host.config_patches) == 1


def test_the_settings_move_before_the_new_operator_is_written(cluster):
    host = cluster()
    hop(host)
    writes = [c for c in host.calls if "kubectl" in c and "--dry-run=server" not in c
              and ("patch" in c or "apply" in c)
              and {"clusterconfigs", "releasemanifest", "apply"} & set(c)]
    kinds = ["clusterconfigs" in c for c in writes]
    assert kinds == [True, False, False], "the settings, step 1, step 2"


@pytest.mark.parametrize("ingress", [
    {"traefik": {"dedicatedIP": IP, "isDefault": True}},
    {"cilium": {"dedicatedIP": ""}}, {}])
def test_without_the_old_key_nothing_is_written(cluster, ingress):
    host = cluster(ingress)
    hop(host)
    assert ingress_of(host) == ingress and written(host) == []
    assert operator_of(host) == GONE


@pytest.mark.parametrize("config", [None, {"metadata": {"name": "a"}},
                                    {"metadata": {"name": "a"}, "spec": {}}])
def test_a_cluster_without_ingress_settings_is_no_error(cluster, config):
    host = cluster()
    host._update_manifest = type(host)._update_manifest.__get__(host)
    host.k4all_config = config
    hop(host)
    assert written(host) == [] and operator_of(host) == GONE


def test_a_second_run_writes_nothing(cluster):
    host = cluster()
    move(host)
    assert ingress_of(host) == MOVED
    commands = len(written(host))
    move(host)
    assert len(written(host)) == commands and ingress_of(host) == MOVED


def test_the_settings_alone_for_a_restored_cluster(cluster):
    """deploy-operator.sh applies the new CRDs itself, before the sync."""
    host = cluster()
    image_operator(host, GONE)
    assert run_cli(host, "sync-manifest", "--settings-only") == 0
    assert ingress_of(host) == MOVED and operator_of(host) == "v0.8.0"
    assert host.rm_patches == [] and host.applied_manifests == []


def test_the_settings_alone_say_when_they_do_not_move(cluster):
    host = cluster()
    image_operator(host, GONE)
    host.config_patch_fails = REFUSED
    assert run_cli(host, "sync-manifest", "--settings-only") == 2


def image_operator(host, version):
    host.write(ku.IMAGE_RELEASE_MANIFEST, yaml.safe_dump(
        manifest(NEXT, operator=version)))


# --- which k4all-operator ------------------------------------------------------
@pytest.mark.parametrize("sync", [hop, cluster_patch, by_hand])
def test_an_operator_that_still_has_the_key_leaves_it(cluster, sync):
    """k4all v2.8.6 brings operator v0.9.0. Not even a cluster in which the
    move would stop is held: with ingress-nginx, or a Service without a class."""
    host = with_ha(cluster(), "kubevip", OF_METALLB)
    component(host, "ingress-nginx", {"version": "4.13.0"})
    host.config_patch_fails = REFUSED
    st = sync(host, "v0.9.0")
    assert operator_of(host) == "v0.9.0" and not st.get("hold")
    assert ingress_of(host) == OLD and written(host) == []


@pytest.mark.parametrize("version, moves", [
    ("v0.8.3", False), ("v0.9.0", False), ("v0.9.12", False), ("0.9.1", False),
    ("v0.9.1-rc.1", False),
    ("v0.10.0-alpha.12.1", True), ("v0.10.0-rc.1", True), ("v0.10.0", True),
    ("0.10.0", True), ("v0.10.1", True), ("v1.0.0", True),
    # No release: the settings move, for a copy loses nothing.
    ("latest", True), ("main-0a1b2c3", True), ("sha256:0a1b", True), (None, True)])
def test_the_settings_move_for_an_operator_without_the_key(cluster, version, moves):
    host = cluster()
    image_operator(host, version)
    before = len(host.calls)
    assert run_cli(host, "sync-manifest", "--settings-only") == 0
    assert ingress_of(host) == (MOVED if moves else OLD)
    assert moves or not [c for c in host.calls[before:] if "clusterconfigs" in c]


# --- ingress-nginx still serves ------------------------------------------------
def component(host, name, spec):
    host.release_manifest["spec"]["components"][name] = spec


@pytest.mark.parametrize("ingress", [OLD, dict(OLD, traefik=OLD["nginx"])])
@pytest.mark.parametrize("nginx", [{}, {"management": "Managed"},
                                   {"management": "Unmanaged"}])
@pytest.mark.parametrize("sync", [hop, cluster_patch])
def test_an_ingress_nginx_that_serves_stops_the_sync(cluster, sync, nginx, ingress):
    host = cluster(ingress)
    component(host, "ingress-nginx", dict(nginx, version="4.13.0"))
    st = sync(host)
    held = (st.get("clusterSync") or st)["hold"]["reason"]
    assert "ingress-nginx still serves this cluster" in held
    assert ("kubectl patch releasemanifest k4all --type merge -p '{\"spec\": "
            '{"components": {"ingress-nginx": {"management": "Removed"}}}}\'') in held
    assert "Nothing was changed" in held and len(held) < ku.MESSAGE_MAX
    assert ingress_of(host) == ingress and written(host) == []
    assert operator_of(host) == "v0.8.0"
    assert host.applied_manifests == [] and host.rm_patches == []

    # What it says, done.
    component(host, "ingress-nginx", {"version": "4.13.0", "management": "Removed"})
    run_cli(host, "clear-hold")
    run_cli(host, "resume")
    assert ingress_of(host) == MOVED and operator_of(host) == GONE


def test_an_ingress_nginx_without_settings_does_not_stop_the_sync(cluster):
    host = cluster({"traefik": dict(OLD["nginx"])})
    component(host, "ingress-nginx", {"version": "4.13.0"})
    hop(host)
    assert operator_of(host) == GONE and written(host) == []


def test_an_edit_made_meanwhile_is_not_lost(cluster):
    host = cluster()

    def edit(config):
        config["spec"]["ingress"]["nginx"]["dedicatedIP"] = "198.51.100.50"
        config["spec"]["proxy"]["httpProxy"] = "http://proxy.example:3128"
    host.edit_config = edit
    hop(host)
    assert ingress_of(host)["traefik"] == {"dedicatedIP": "198.51.100.50",
                                           "isDefault": False}
    assert host.k4all_config["spec"]["proxy"] == {
        "httpProxy": "http://proxy.example:3128"}


def test_a_traefik_key_that_is_set_meanwhile_stays(cluster):
    host = cluster()
    mine = {"dedicatedIP": "198.51.100.60", "isDefault": True}
    host.edit_config = lambda c: c["spec"]["ingress"].update(traefik=dict(mine))
    hop(host)
    assert ingress_of(host) == {"traefik": mine, "cilium": OLD["cilium"]}


REFUSED = 'Error from server (Forbidden): clusterconfigs "k4all-cluster-config"'


@pytest.mark.parametrize("sync", [hop, cluster_patch])
def test_a_write_that_fails_holds_the_sync_before_the_new_operator(cluster, sync):
    host = cluster()
    host.config_patch_fails = REFUSED
    st = sync(host)
    held = (st.get("clusterSync") or st)["hold"]["reason"]
    assert "cannot write the ClusterConfig" in held and REFUSED in held
    assert operator_of(host) == "v0.8.0" and ingress_of(host) == OLD
    assert host.applied_manifests == [] and host.rm_patches == []

    host.config_patch_fails = ""
    run_cli(host, "clear-hold")
    run_cli(host, "resume")
    assert ingress_of(host) == MOVED and operator_of(host) != "v0.8.0"


def test_a_crd_that_would_drop_the_copy_holds_the_sync(cluster):
    """The API server drops a key that its CRD does not have, and says so in a
    warning only: the dry run finds it, and the old key stays."""
    host = cluster()
    host.ingress_keys = {"nginx", "cilium"}
    st = hop(host)
    assert "does not keep spec.ingress.traefik" in st["hold"]["reason"]
    assert IP in st["hold"]["reason"]
    assert ingress_of(host) == OLD and operator_of(host) == "v0.8.0"


@pytest.mark.parametrize("what", ["read", "write"])
def test_an_api_server_that_is_away_is_waited_for(cluster, what):
    tool = ku.Upgrader(cluster(), {})
    assert tool.api_away(ku.UpgradeError(
        "cannot %s the ClusterConfig: Unable to connect to the server" % what))


def test_a_config_that_cannot_be_read_stops_the_sync(cluster, monkeypatch):
    host = cluster()
    real = host._kubectl

    def answer(args, input_text, kubeconfig=""):
        if args[:2] == ["get", "clusterconfigs"]:
            return Proc(returncode=1, stderr="Error from server (Forbidden): no")
        return real(args, input_text, kubeconfig)
    monkeypatch.setattr(host, "_kubectl", answer)
    st = hop(host)
    assert "cannot read the ClusterConfig" in st["hold"]["reason"]
    assert operator_of(host) == "v0.8.0"


# --- kube-vip: the copy gives Traefik's Service a class ------------------------
OF_METALLB = {"type": "LoadBalancer", "loadBalancerIP": IP}
OF_KUBE_VIP = dict(OF_METALLB, loadBalancerClass="kube-vip.io/kube-vip-class")


def with_ha(host, ha, *services):
    host.k4all_config["spec"]["cluster"] = {"ha": {"type": ha}}
    host.traefik_services = list(services)
    return host


@pytest.mark.parametrize("sync", [hop, cluster_patch])
def test_a_service_that_cannot_get_kube_vips_class_stops_the_sync(cluster, sync):
    """The API server refuses a loadBalancerClass on a LoadBalancer Service
    that has none, and MetalLB gives the address up."""
    host = with_ha(cluster(), "kubevip", OF_METALLB)
    st = sync(host)
    held = (st.get("clusterSync") or st)["hold"]["reason"]
    assert ("kubectl patch clusterconfig k4all-cluster-config --type merge -p "
            '\'{"spec": {"ingress": {"traefik": {"dedicatedIP": "%s", '
            '"isDefault": false}}}}\'' % IP) in held
    assert "kubectl -n traefik delete service -l k4all-ingress=traefik" in held
    assert "No Ingress answers" in held and len(held) < ku.MESSAGE_MAX
    assert ingress_of(host) == OLD and written(host) == []
    assert operator_of(host) == "v0.8.0"

    # What it says, done: the key by hand, and the Service made again.
    ingress_of(host)["traefik"] = dict(OLD["nginx"])
    host.traefik_services = [OF_KUBE_VIP]
    run_cli(host, "clear-hold")
    run_cli(host, "resume")
    assert ingress_of(host) == MOVED and operator_of(host) != "v0.8.0"


def test_the_service_of_an_unmanaged_traefik_is_not_to_be_deleted(cluster):
    """The operator would not make it again."""
    host = with_ha(cluster(), "kubevip", OF_METALLB)
    component(host, "traefik", {"version": "39.0.0", "management": "Unmanaged"})
    held = hop(host)["hold"]["reason"]
    assert "Traefik is Unmanaged" in held and "delete" not in held
    assert ('kubectl patch clusterconfig k4all-cluster-config --type merge -p '
            '\'{"spec": {"ingress": {"traefik": {"dedicatedIP": "%s"' % IP) in held
    assert "your own Service with loadBalancerClass " + ku.KUBE_VIP_CLASS in held
    assert len(held) < ku.MESSAGE_MAX
    assert ingress_of(host) == OLD and written(host) == []


@pytest.mark.parametrize("ha, services", [
    ("kubevip", []), ("kubevip", [OF_KUBE_VIP]),
    ("kubevip", [{"type": "ClusterIP"}]),       # it may get type and class at once
    ("keepalived", [OF_METALLB]), ("none", [OF_METALLB])])
def test_the_settings_move_where_the_service_can_follow(cluster, ha, services):
    # Not a hop: its preflight refuses keepalived before it gets here.
    host = with_ha(cluster(), ha, *services)
    move(host)
    assert ingress_of(host) == MOVED and len(host.config_patches) == 1


@pytest.mark.parametrize("ingress", [
    {"nginx": {"dedicatedIP": "", "isDefault": True}},
    {"nginx": OLD["nginx"], "traefik": {"dedicatedIP": IP, "isDefault": True}}])
def test_without_an_address_to_move_the_service_does_not_matter(cluster, ingress):
    host = with_ha(cluster(ingress), "kubevip", OF_METALLB)
    hop(host)
    assert "nginx" not in ingress_of(host) and operator_of(host) == GONE


def test_a_service_that_cannot_be_read_stops_the_sync(cluster):
    host = with_ha(cluster(), "kubevip")
    host.traefik_services = None
    st = hop(host)
    assert "cannot read the Service of Traefik" in st["hold"]["reason"]
    assert written(host) == [] and operator_of(host) == "v0.8.0"
