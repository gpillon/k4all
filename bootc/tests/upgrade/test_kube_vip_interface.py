"""kube-vip follows the node's address to the main bridge (k4all#488).

The install writes kube-vip's static pod before the main bridge exists, and a
restore can bring one that names a NIC the machine does not have. The agent
puts it right: at the end of the first boot, and at a boot.
"""

import json
import os

import pytest
import yaml

from conftest import Proc, ku, run_cli
from test_kube_vip import (PH3_V22, RELEASE_MANIFEST, cluster_config, env,
                           written)

ME = "k4all-node-1"
NNCP = "nodenetworkconfigurationpolicies.nmstate.io"


def nic(host, *names):
    for name in names:
        host.write("/sys/class/net/%s/type" % name, "1\n")


def named(interface):
    return PH3_V22.replace('"ens18"', '"%s"' % interface)


def interface(host):
    return env(written(host))["vip_interface"]


def control_plane_node(name, ready=True, **annotations):
    return {"metadata": {"name": name, "labels": {ku.LABEL_CONTROL_PLANE: ""},
                         "annotations": annotations},
            "status": {"conditions": [
                {"type": "Ready", "status": "True" if ready else "False"}]}}


def mirror_pod(node, name, ready=True):
    pod = yaml.safe_load(named(name))
    pod["metadata"]["name"] = "kube-vip-" + node
    pod["status"] = {"conditions": [
        {"type": "Ready", "status": "True" if ready else "False"}]}
    return pod


@pytest.fixture
def installed(make_host):
    """A bootstrap node at the end of its first boot, with the main bridge:
    kube-vip's file still names the NIC."""
    def factory(role="bootstrap", names="ens18", **ha):
        host = make_host(version="v2.4.0", kubernetes="1.35.10", role=role)
        host.write(ku.IMAGE_RELEASE_MANIFEST, yaml.safe_dump(RELEASE_MANIFEST))
        config = cluster_config(**ha)
        config["spec"]["features"] = {"ovsBridge": {"enabled": True}}
        host.k4all_config = config
        host.write(ku.K4ALL_CONFIG_FILE, yaml.safe_dump(config))
        host.write(ku.KUBE_VIP_MANIFEST, named(names))
        if role == "bootstrap":
            host.write(ku.SUPER_ADMIN_KUBECONFIG, "fake\n")
            host.write(ku.OPERATOR_DEPLOYED, "")
        nic(host, "ens18", "ovs-bridge")
        host.default_route_dev = "ovs-bridge"
        host.labels = {ku.LABEL_CONTROL_PLANE: ""}
        host.bridge_policy = "Available"    # None: there is none
        host.vip_pods, host.vip_holder = [], ME
        kubectl = host._kubectl

        def answer(args, input_text, kubeconfig=""):
            if host.apiserver_up and args[:2] == ["get", NNCP]:
                assert args[2] == "ovs-bridge-" + ME
                if host.bridge_policy is None:
                    return Proc(returncode=1, stderr="Error from server "
                                '(NotFound): %s "x" not found' % NNCP)
                return Proc(json.dumps({"status": {"conditions": [
                    {"type": "Available", "status": "False"},
                    {"type": host.bridge_policy, "status": "True"}]}}))
            if args[:4] == ["-n", "kube-system", "get", "pods"] \
                    and args[4] == "-o":
                return Proc(json.dumps({"items": host.vip_pods}))
            if args[:5] == ["-n", "kube-system", "get", "lease",
                            "plndr-cp-lock"]:
                return Proc(json.dumps(
                    {"spec": {"holderIdentity": host.vip_holder}}))
            return kubectl(args, input_text, kubeconfig)
        host._kubectl = answer
        return host
    return factory


def agent(host):
    assert run_cli(host, "agent") == 0


def test_the_address_goes_to_the_main_bridge_at_the_end_of_the_first_boot(
        installed):
    host = installed()
    agent(host)
    assert interface(host) == "ovs-bridge"
    assert env(written(host))["address"] == "198.51.100.200"
    said = "\n".join(host.logs)
    assert "the node's address is on ovs-bridge" in said
    assert "names ens18" in said and "away for some seconds" in said
    # the API address moves: this pass asks the API for nothing more
    assert not host.patches
    agent(host)
    assert host.patches


def test_before_the_bridge_is_there_the_agent_keeps_looking(installed):
    host = installed()
    host.default_route_dev = "ens18"
    agent(host)
    assert interface(host) == "ens18"
    host.default_route_dev = "ovs-bridge"
    agent(host)
    assert interface(host) == "ovs-bridge"


@pytest.mark.parametrize("policy", ["Progressing", "Degraded"])
def test_nmstate_may_still_take_the_bridge_back(installed, policy):
    host = installed()
    host.bridge_policy = policy
    agent(host)
    assert interface(host) == "ens18"


def test_a_bridge_without_a_policy_is_the_nodes_own(installed):
    host = installed()
    host.bridge_policy = None
    agent(host)
    assert interface(host) == "ovs-bridge"


def test_the_first_boot_is_over_first(installed):
    host = installed()
    os.remove(host.path(ku.OPERATOR_DEPLOYED))
    agent(host)
    assert interface(host) == "ens18"
    host.write(ku.OPERATOR_DEPLOYED, "")
    host.write(ku.CRIO_BRIDGE_LENT, "")
    agent(host)
    assert interface(host) == "ens18"
    os.remove(host.path(ku.CRIO_BRIDGE_LENT))
    agent(host)
    assert interface(host) == "ovs-bridge"


def test_a_restore_on_another_card_gets_its_api_address(installed):
    """No interface, no API address, no API: the file of the node is enough,
    and the first boot goes on only with it."""
    host = installed(names="eno1")
    os.remove(host.path(ku.OPERATOR_DEPLOYED))
    host.default_route_dev = "ens18"
    host.apiserver_up = False
    agent(host)
    assert interface(host) == "ens18"
    assert any("names the interface eno1, which this node does not have"
               in line for line in host.logs)


def test_without_a_default_route_nothing_is_guessed(installed):
    host = installed(names="eno1")
    host.default_route_dev = ""
    run = host.run
    host.run = lambda argv, *a, **k: Proc("") if argv[:3] == [
        "ip", "-o", "route"] else run(argv, *a, **k)
    agent(host)
    assert interface(host) == "eno1"


@pytest.mark.parametrize("names", ["ens18", "eno1"])
def test_an_interface_set_by_hand_wins(installed, names):
    host = installed(names=names, interface=names)
    agent(host)
    assert interface(host) == names


def test_nothing_happens_without_kube_vip(installed):
    host = installed()
    os.remove(host.path(ku.KUBE_VIP_MANIFEST))
    agent(host)
    assert not host.exists(ku.KUBE_VIP_MANIFEST)
    assert not [c for c in host.calls if "clusterconfigs" in c]


@pytest.mark.parametrize("names", ["ens18", "eno1"])
def test_nothing_happens_while_the_first_boot_is_stopped(installed, names):
    host = installed(names=names)
    host.write(ku.FIRST_BOOT_ERROR_FILE, "the name does not resolve\n")
    agent(host)
    assert interface(host) == names


@pytest.mark.parametrize("names", ["ens18", "eno1"])
def test_nothing_happens_during_an_upgrade_of_the_node(installed, names):
    host = installed(names=names)
    state = {"phase": "STAGE", "current": "v2.4.0", "target": "v2.5.0",
             "hop": {"from": "v2.4.0", "to": "v2.5.0"}, "pending": [],
             "history": [], "mode": "run", "hold": {"reason": "x"}}
    assert not ku.kube_vip_interface_pass(
        host, ku.Upgrader(host, ku.load_config(host)), state)
    assert interface(host) == names


@pytest.mark.parametrize("key", [ku.ANNOTATION_PHASE, ku.ANNOTATION_CORDONED,
                                 ku.ANNOTATION_IN_PROGRESS])
def test_nothing_happens_during_an_upgrade_of_another_node(installed, key):
    host = installed()
    host.extra_nodes = [{"metadata": {"name": "worker-1",
                                      "annotations": {key: "STAGE"}}}]
    agent(host)
    assert interface(host) == "ens18"
    assert any("an upgrade is in work on worker-1" in ln for ln in host.logs)


def test_once_right_it_is_left_alone_until_the_next_boot(installed):
    """A later change of the network is the operator's, which moves the API
    address itself."""
    host = installed(names="ovs-bridge")
    agent(host)
    nic(host, "br1")
    host.default_route_dev = "br1"
    agent(host)
    assert interface(host) == "ovs-bridge"
    os.remove(host.path(ku.KUBE_VIP_LOOK))      # /run is empty after a boot
    agent(host)
    assert interface(host) == "br1"


# --- several control planes --------------------------------------------------
def join(host, others, mine="ens18", holder=ME):
    """``others``: name -> the interface of its kube-vip."""
    host.extra_nodes = [control_plane_node(name) for name in others]
    host.vip_pods = [mirror_pod(ME, mine)] + [
        mirror_pod(name, itf) for name, itf in others.items()]
    host.vip_holder = holder


@pytest.mark.parametrize("others,holder,moves", [
    # a control plane that joined: the address is elsewhere and stays there
    ({"cp-a": "ovs-bridge"}, "cp-a", True),
    ({"cp-a": "ens18"}, "cp-a", True),          # the holder comes last
    ({"cp-a": "ens18", "cp-b": "ens18"}, "cp-b", False),        # cp-a first
    ({"cp-a": "ovs-bridge", "z": "ens18"}, "cp-a", True),
    # this node holds it: only once all the others are done
    ({"cp-a": "ovs-bridge", "z": "ens18"}, ME, False),
    ({"cp-a": "ovs-bridge", "z": "ovs-bridge"}, ME, True),
    ({"cp-a": "ovs-bridge"}, "", False),        # nobody holds it
])
def test_the_turn_of_a_control_plane(installed, others, holder, moves):
    host = installed(role="control")
    join(host, others, holder=holder)
    agent(host)
    assert interface(host) == ("ovs-bridge" if moves else "ens18")


@pytest.mark.parametrize("holder", [ME, "cp-a"])
@pytest.mark.parametrize("gone", ["node", "pod", "pod not ready"])
def test_all_the_others_have_to_be_ready(installed, holder, gone):
    host = installed(role="control")
    join(host, {"cp-a": "ovs-bridge", "z": "ovs-bridge"}, holder=holder)
    if gone == "node":
        host.extra_nodes[1] = control_plane_node("z", ready=False)
    else:
        host.vip_pods.pop()
        if gone == "pod not ready":
            host.vip_pods.append(mirror_pod("z", "ovs-bridge", ready=False))
    agent(host)
    agent(host)
    assert interface(host) == "ens18"
    waits = [ln for ln in host.logs if "stays on ens18 for now" in ln]
    assert len(waits) == 1 and "z is not Ready" in waits[0]


@pytest.mark.parametrize("holder", ["cp-a", "cp-b", "cp-c"])
def test_never_two_at_the_same_moment_and_the_address_moves_once(
        installed, holder):
    """Three control planes look at the same moment, again and again."""
    names = ["cp-a", "cp-b", "cp-c"]
    host = installed(role="control")
    tool = ku.Upgrader(host, ku.load_config(host))
    on = dict.fromkeys(names, "ens18")
    host._node = lambda: control_plane_node(names[0])
    host.extra_nodes = [control_plane_node(n) for n in names[1:]]
    host.vip_holder, order = holder, []
    while len(order) < 3:
        host.vip_pods = [mirror_pod(n, itf) for n, itf in on.items()]
        may = []
        for name in names:
            tool._name = name
            if on[name] == "ens18" and tool._kube_vip_turn(
                    ku.ADMIN_KUBECONFIG, "ovs-bridge") is None:
                may.append(name)
        assert len(may) == 1, may
        order += may
        on[may[0]] = "ovs-bridge"
    assert order[-1] == holder
