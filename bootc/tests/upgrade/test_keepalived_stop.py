"""No hop into v2.8.0 while keepalived is there (v2.7.8).

From v2.8.0 k4all has no keepalived. The work before the reboot runs with the
tool of the release a node leaves (ADR-0004), so the tool of v2.7.8 stops the
hop in PREFLIGHT, before anything changes, and says where the way to kube-vip
is. Not a HOLD: the stop is read again at every try.
"""

import datetime
import os

import pytest
import yaml

from conftest import ku, release, run_cli, write_graph

GRAPH = [
    release("v2.7.7", "patch", "v2.7.2", "1.36.8", "1.36", 45),
    release("v2.7.8", "patch", "v2.7.2", "1.36.8", "1.36", 45),
    release("v2.8.0", "minor", "v2.7.8", "1.36.8", "1.36", 45),
    release("v2.9.0", "minor", "v2.8.0", "1.37.2", "1.37", 45),
]
GUIDE = "https://github.com/gpillon/k4all/wiki/Keepalived-to-kube-vip"
SAID = "keepalived is not supported from k4all v2.8.0"
IN_FILE = "ha.type is keepalived in /etc/k4all-config.yaml"
IN_CLUSTER = "ha.type is keepalived in the ClusterConfig"
TUESDAY = datetime.datetime(2026, 11, 17, 10, 0)    # outside the window

PHASE, MESSAGE = ku.ANNOTATION_PHASE, ku.ANNOTATION_MESSAGE
TARGET, RELEASE = ku.ANNOTATION_TARGET, ku.ANNOTATION_RELEASE
NODE_TYPE = ku.ANNOTATION_NODE_TYPE


def config(ha_type):
    return {"apiVersion": "k4all.magesgate.com/v1alpha1", "kind": "ClusterConfig",
            "metadata": {"name": "k4all-cluster-config"},
            "spec": {"cluster": {"ha": {
                "type": ha_type, "interface": "auto",
                "apiControlEndpoint": "198.51.100.200",
                "apiControlEndpointSubnetSize": "24"}}}}


def set_ha(host, in_file=None, in_cluster=None, unit=()):
    """What the node finds: ha.type in its own file and in the ClusterConfig
    (None: no HA section, no ClusterConfig), and the state of its unit."""
    host.write(ku.K4ALL_CONFIG_FILE, yaml.safe_dump(
        config(in_file) if in_file else {"spec": {"cluster": {}}}))
    host.k4all_config = config(in_cluster) if in_cluster else None
    host.keepalived_unit = tuple(unit)


@pytest.fixture
def node(make_host):
    """A node on v2.7.8 (or ``version``) of a cluster with keepalived, as
    its role finds it. The bootstrap node: what the installer left. A
    control plane that joined: ha.type none in its own file. A worker: no HA
    in its file, and a kubelet.conf that may not read the ClusterConfig."""
    def factory(role="bootstrap", version="v2.7.8", **kwargs):
        host = make_host(version=version, kubernetes="1.36.8", role=role, **kwargs)
        write_graph(host, GRAPH)
        if role == "bootstrap":
            set_ha(host, "keepalived", "keepalived", ("enabled", "active"))
        elif role == "control":
            set_ha(host, "none", "keepalived")
            host.extra_nodes = [bootstrap("v2.7.8")]
        else:
            set_ha(host, None, "keepalived")
            host.unschedulable = True       # drained from a control plane
        return host
    return factory


def bootstrap(version):
    return {"metadata": {"name": "kube-bootstrap-1", "annotations": {
        RELEASE: version, NODE_TYPE: "bootstrap"}},
        "status": {"conditions": [{"type": "Ready", "status": "True"}]}}


def moved_to_kube_vip(host):
    """What the node finds once the API address is on kube-vip."""
    role = host.read("/etc/node-type").strip()
    set_ha(host, "kubevip" if role != "worker" else None, "kubevip")


def state(host):
    return ku.load_state(host)


def started(host):
    return [c for c in host.calls if c[:2] == ["bootc", "switch"]]


def not_yet(host):
    return [m for m in host.logs if m.startswith("not yet: ")]


# --- the stop --------------------------------------------------------------------
def test_a_hop_into_v2_8_0_does_not_start_with_keepalived(node):
    host = node()
    assert run_cli(host, "run", "--to", "v2.8.0", "--yes") == 3
    said, = not_yet(host)
    assert said == ("not yet: %s, and this cluster still has it: %s; %s; the "
                    "keepalived unit is enabled and active on this node. Move "
                    "the API address to kube-vip first: %s"
                    % (SAID, IN_CLUSTER, IN_FILE, GUIDE))
    assert state(host) is None, "run leaves no plan behind"
    assert not started(host) and host.reboots == 0
    assert not [c for c in host.calls if c[0].endswith("k4all-backup.sh")]


def test_a_hop_inside_2_7_is_never_stopped(node):
    host = node(version="v2.7.7")
    assert run_cli(host, "run", "--to", "v2.7.8", "--yes") == 0
    assert state(host)["phase"] == "REBOOT" and not not_yet(host)
    assert not [c for c in host.calls if c[:1] == ["systemctl"]
                and c[2:] == ["keepalived"]], "not even looked at"


@pytest.mark.parametrize("ha_type", ["kubevip", "none"])
def test_kube_vip_and_no_ha_are_not_stopped(node, ha_type):
    host = node()
    set_ha(host, ha_type, ha_type)
    assert run_cli(host, "run", "--to", "v2.8.0", "--yes") == 0
    assert state(host)["phase"] == "REBOOT" and not not_yet(host)


def test_a_node_without_config_and_cluster_config_is_not_stopped(node):
    host = node()
    set_ha(host)
    os.remove(host.path(ku.K4ALL_CONFIG_FILE))
    assert run_cli(host, "run", "--to", "v2.8.0", "--yes") == 0
    assert state(host)["phase"] == "REBOOT"


@pytest.mark.parametrize("found,expected", [
    (dict(in_file="keepalived", in_cluster="kubevip"), IN_FILE),
    (dict(in_file="kubevip", in_cluster="keepalived"), IN_CLUSTER),
    (dict(in_file="kubevip", in_cluster="kubevip", unit=("enabled",)),
     "the keepalived unit is enabled on this node"),
    (dict(in_file="none", in_cluster="none", unit=("active",)),
     "the keepalived unit is active on this node"),
])
def test_each_place_alone_stops_the_hop_and_is_named(node, found, expected):
    host = node()
    set_ha(host, **found)
    assert run_cli(host, "run", "--to", "v2.8.0", "--yes") == 3
    said, = not_yet(host)
    assert said == ("not yet: %s, and this cluster still has it: %s. Move the "
                    "API address to kube-vip first: %s" % (SAID, expected, GUIDE))


@pytest.mark.parametrize("target", ["v2.8.0-rc.1", "v2.8.1", "v2.9.0", "v3.0.0"])
def test_every_release_from_v2_8_0_on_counts(node, target):
    host = node()
    upgrader = ku.Upgrader(host, ku.load_config(host))
    with pytest.raises(ku.NotYet, match=SAID):
        upgrader._no_keepalived({"to": target})
    upgrader._no_keepalived({"to": "v2.7.9"})


def test_a_file_that_cannot_be_read_is_not_keepalived(node):
    host = node()
    set_ha(host, None, "kubevip")
    for text in ("- a list\n", "spec: [1]\n", "spec:\n  cluster:\n    ha: kubevip\n",
                 "{ not yaml"):
        host.write(ku.K4ALL_CONFIG_FILE, text)
        assert ku.Upgrader(host, ku.load_config(host)).keepalived_found() == []


# --- each role ---------------------------------------------------------------------
def test_the_bootstrap_node_of_several_nodes_stops_before_its_drain(node):
    host = node(nodes=3)
    assert run_cli(host, "run", "--to", "v2.8.0", "--yes") == 3
    assert SAID in not_yet(host)[0]
    assert not host.unschedulable and not started(host)


def test_a_control_plane_that_joined_reads_the_cluster_config(node):
    # its own file says none, and keepalived never ran on it
    host = node(role="control")
    assert run_cli(host, "run", "--to", "v2.8.0", "--yes") == 3
    said, = not_yet(host)
    assert IN_CLUSTER in said and IN_FILE not in said and "unit" not in said
    assert GUIDE in said and not started(host)


def test_a_control_plane_is_told_of_keepalived_before_the_order(node):
    host = node(role="control")
    host.extra_nodes[0]["metadata"]["annotations"][ku.ANNOTATION_TURN] = "v2.8.0"
    assert ku.turns_of_others(host.extra_nodes, "k4all-node-1")
    run_cli(host, "run", "--to", "v2.8.0", "--yes")
    assert SAID in not_yet(host)[0]


def test_a_control_plane_without_admin_conf_has_its_file_and_unit_only(node):
    host = node(role="control")
    os.rename(host.path(ku.ADMIN_KUBECONFIG), host.path(ku.KUBELET_KUBECONFIG))
    upgrader = ku.Upgrader(host, ku.load_config(host))
    assert upgrader.keepalived_found() == []
    set_ha(host, "keepalived", "keepalived", ("enabled",))
    assert upgrader.keepalived_found() == [
        IN_FILE, "the keepalived unit is enabled on this node"]


def test_a_worker_whose_file_names_keepalived_stops(node):
    host = node(role="worker")
    set_ha(host, "keepalived", "keepalived")
    assert run_cli(host, "run", "--to", "v2.8.0", "--yes") == 3
    said, = not_yet(host)
    assert IN_FILE in said and IN_CLUSTER not in said and GUIDE in said


def test_a_worker_that_names_keepalived_nowhere_cannot_know(node):
    """The limit of the stop: a worker's kubelet.conf may read neither the
    ClusterConfig nor another Node, and keepalived never ran on it. Once it
    is drained by hand its hop starts, as before. A ClusterUpgrade never gets
    here: it stops at the bootstrap node, which goes first."""
    host = node(role="worker")
    assert run_cli(host, "run", "--to", "v2.8.0", "--yes") == 0
    assert state(host)["phase"] == "REBOOT"


# --- it is read again, and passes by itself ----------------------------------------
@pytest.mark.parametrize("role", ["bootstrap", "control"])
def test_run_passes_once_the_address_is_on_kube_vip(node, role):
    host = node(role=role)
    assert run_cli(host, "run", "--to", "v2.8.0", "--yes") == 3
    moved_to_kube_vip(host)
    if role == "control":
        host.extra_nodes = [bootstrap("v2.8.0")]
    assert run_cli(host, "run", "--to", "v2.8.0", "--yes") == 0
    assert state(host)["phase"] == "REBOOT" and state(host)["hold"] is None


def test_the_timer_waits_says_why_and_starts_by_itself(node, capsys):
    host = node()
    host.write(ku.CONFIG_FILE, "mode: auto\nautoAllow: minor\n")
    assert run_cli(host, "auto") == 0
    st = state(host)
    assert st["phase"] == "PREFLIGHT" and st["hold"] is None
    assert st["waiting"].startswith(SAID) and st["waiting"].endswith(GUIDE)
    assert host.annotations[PHASE] == "PREFLIGHT"
    assert host.annotations[MESSAGE] == "waiting: " + st["waiting"]
    assert len(host.annotations[MESSAGE]) < ku.MESSAGE_MAX

    capsys.readouterr()
    assert run_cli(host, "status") == 0
    out = capsys.readouterr().out
    assert "Waiting:   %s" % SAID in out and GUIDE in out and "HOLD:" not in out
    assert "the timer tries again inside the window" in out

    assert run_cli(host, "auto") == 0, "read again: still there"
    assert state(host)["phase"] == "PREFLIGHT" and not started(host)

    moved_to_kube_vip(host)
    assert run_cli(host, "auto") == 0, "no clear-hold, no other command"
    st = state(host)
    assert st["phase"] == "REBOOT" and "waiting" not in st and st["hold"] is None
    assert MESSAGE not in host.annotations


def test_resume_by_hand_tries_at_once(node):
    host = node()
    host.write(ku.CONFIG_FILE, "mode: auto\nautoAllow: minor\n")
    run_cli(host, "auto")
    moved_to_kube_vip(host)
    assert run_cli(host, "resume", "--boot") == 0
    assert state(host)["phase"] == "PREFLIGHT", "never at boot"
    assert run_cli(host, "resume") == 0
    assert state(host)["phase"] == "REBOOT"


@pytest.mark.parametrize("role", ["bootstrap", "control", "worker"])
def test_a_hop_the_operator_asks_for_waits_and_goes_on(node, role):
    """A ClusterUpgrade: the node is cordoned and drained already, and its
    agent answers on the Node. No HOLD: the agent tries again every minute."""
    host = node(role=role)
    if role == "worker":
        set_ha(host, "keepalived", "keepalived")
    host.write(ku.CONFIG_FILE, "mode: managed\n")
    host.clock = TUESDAY
    host.unschedulable = True
    host.annotations[TARGET] = "v2.8.0"
    assert run_cli(host, "agent") == 0
    st = state(host)
    assert st["mode"] == "operator" and st["phase"] == "PREFLIGHT"
    assert st["hold"] is None and SAID in st["waiting"]
    assert host.annotations[PHASE] == "PREFLIGHT"
    assert host.annotations[MESSAGE].startswith("waiting: " + SAID)
    assert GUIDE in host.annotations[MESSAGE]
    assert ku.ANNOTATION_REASON not in host.annotations
    assert not started(host)

    assert run_cli(host, "agent") == 0
    assert state(host)["phase"] == "PREFLIGHT" and not started(host)

    moved_to_kube_vip(host)
    if role == "control":
        host.extra_nodes = [bootstrap("v2.8.0")]
    assert run_cli(host, "agent") == 0
    st = state(host)
    assert st["phase"] == "REBOOT" and "waiting" not in st
    assert MESSAGE not in host.annotations
