"""Before a control plane reboots, another one takes the API address
(k4all#375).

kube-vip that stops together with its API server cannot give its lease up,
and the address is away until that runs out. Stopped alone, by the kubelet,
it gives it up at once. So its manifest goes aside for that moment. It is in
its place again before the reboot, and after a power loss.
"""

import json

import pytest
import yaml

from conftest import Proc, ku, run_cli, write_graph
from test_kube_vip import (GRAPH, PH3_V22, RELEASE_MANIFEST, cluster_config,
                           env, written)
from test_kube_vip_interface import ME, control_plane_node, mirror_pod

VIP = "198.51.100.200"
NOT_GIVEN = "the API address is not given to another control plane: "


class PowerLoss(BaseException):
    """Nothing of the tool runs after it."""


@pytest.fixture
def three(make_host):
    """This node has the API address, and two more control planes run
    kube-vip. ``host.seen``: before each command, where the manifest is."""
    host = make_host(version="v2.3.0", kubernetes="1.35.10")
    write_graph(host, GRAPH)
    host.write(ku.IMAGE_RELEASE_MANIFEST, yaml.safe_dump(RELEASE_MANIFEST))
    host.write(ku.SUPER_ADMIN_KUBECONFIG, "fake\n")
    host.write(ku.KUBE_VIP_MANIFEST, PH3_V22)
    host.k4all_config = cluster_config()
    host.labels = {ku.LABEL_CONTROL_PLANE: ""}
    host.extra_nodes = [control_plane_node(name) for name in ("cp-a", "cp-b")]
    host.vip_pods = [mirror_pod(name, "ens18") for name in (ME, "cp-a", "cp-b")]
    host.vip_holder = ME
    host.takes_after = 1        # seconds; None: no other node ever takes it
    host.address_stays = False  # on this node, also without kube-vip
    host.before = lambda argv: None     # called before each command
    host.seen, host.vip_starts, host.gone_at = [], 0, None
    host.vip_runs = True
    dispatch, kubectl, reboot = host._dispatch, host._kubectl, host.reboot_now

    def kubelet():
        """What the kubelet and kube-vip did since the last command."""
        there = host.exists(ku.KUBE_VIP_MANIFEST)
        if host.kubelet_running and there and not host.vip_runs:
            host.vip_runs, host.vip_starts = True, host.vip_starts + 1
        if host.kubelet_running and not there and host.vip_runs:
            host.vip_runs, host.gone_at = False, host.clock
        if host.gone_at and host.vip_holder == ME \
                and host.takes_after is not None \
                and (host.clock - host.gone_at).seconds >= host.takes_after:
            host.vip_holder = "cp-a"

    def on_this_node():
        return host.address_stays or (host.vip_runs and host.vip_holder == ME)

    def command(argv, input_text):
        kubelet()
        host.seen.append((list(argv), host.exists(ku.KUBE_VIP_MANIFEST),
                          host.exists(ku.KUBE_VIP_ASIDE)))
        host.before(argv)
        if argv[:5] == ["ip", "-o", "addr", "show", "to"]:
            assert argv[5:] == [VIP]
            return Proc("2: ens18    inet %s/32 scope global ens18\n" % VIP
                        if on_this_node() else "")
        return dispatch(argv, input_text)

    def answer(args, input_text, kubeconfig=""):
        if "--server" in args:
            assert args[:3] == ["get", "--raw", "/readyz"]
            assert args[args.index("--server") + 1] == "https://%s:6443" % VIP
            if on_this_node() or host.vip_holder != ME:
                return Proc("ok")
            return Proc(returncode=1, stderr="no route to host")
        if args[:4] == ["-n", "kube-system", "get", "pods"]:
            return Proc(json.dumps({"items": host.vip_pods}))
        if args[:5] == ["-n", "kube-system", "get", "lease", "plndr-cp-lock"]:
            if host.vip_holder is None:
                return Proc(returncode=1, stderr="etcdserver: request timed out")
            return Proc(json.dumps(
                {"spec": {"holderIdentity": host.vip_holder}}))
        return kubectl(args, input_text, kubeconfig)

    def reboot_now():
        reboot()
        host.vip_runs = host.exists(ku.KUBE_VIP_MANIFEST)
    host._dispatch, host._kubectl, host.reboot_now = command, answer, reboot_now
    return host


def power_loss_at(host, *command):
    def lose(argv):
        # crictl also reads the pods while the kubelet runs
        if tuple(argv[:len(command)]) == command \
                and (command != ("crictl",) or not host.kubelet_running):
            raise PowerLoss()
    host.before = lose
    with pytest.raises(PowerLoss):
        hop(host)
    host.before = lambda argv: None


def hop(host):
    return run_cli(host, "run", "--to", "v2.4.0", "--yes")


def places(host, *command):
    """(manifest in its place, manifest aside) when ``command`` ran last."""
    return [seen[1:] for seen in host.seen
            if tuple(seen[0][:len(command)]) == command][-1]


def on_disk(host):
    return host.exists(ku.KUBE_VIP_MANIFEST), host.exists(ku.KUBE_VIP_ASIDE)


def not_given(host):
    return [line.split(NOT_GIVEN)[1] for line in host.logs if NOT_GIVEN in line]


def test_another_control_plane_has_the_address_before_this_one_stops(three):
    assert hop(three) == 0
    assert three.reboots == 1 and three.vip_holder == "cp-a"
    # aside while the kubelet runs, back once it cannot start kube-vip again
    assert places(three, "systemctl", "stop", "kubelet") == (False, True)
    assert places(three, "crictl") == (True, False)
    assert places(three, "bootc", "upgrade", "--from-downloaded") == (True, False)
    assert three.vip_starts == 0
    assert three.read(ku.KUBE_VIP_MANIFEST) == PH3_V22
    assert not not_given(three)
    assert any("another control plane has the API address " + VIP in line
               for line in three.logs)


def no_kube_vip(host):
    ku.os.remove(host.path(ku.KUBE_VIP_MANIFEST))


def the_operators_pod(host):
    host.write(ku.KUBE_VIP_MANIFEST, "kind: Pod\nspec: {containers: []}\n")


def not_ready(host):
    host.extra_nodes = [control_plane_node(n, ready=False)
                        for n in ("cp-a", "cp-b")]


def kube_vip_not_ready(host):
    host.vip_pods = [mirror_pod(n, "ens18", ready=n == ME)
                     for n in (ME, "cp-a", "cp-b")]


def ready_ones_do_not_match(host):
    host.extra_nodes[0] = control_plane_node("cp-a", ready=False)
    host.vip_pods.pop()


@pytest.mark.parametrize("change,why", [
    (the_operators_pod, "names no address"),
    (lambda host: setattr(host, "vip_holder", "cp-b"), "cp-b has it"),
    (lambda host: setattr(host, "vip_holder", ""), "no node has it"),
    (lambda host: setattr(host, "vip_holder", None), "request timed out"),
    (lambda host: setattr(host, "extra_nodes", []), "there is no other one"),
    (not_ready, "no other one is Ready"),
    (kube_vip_not_ready, "no other one is Ready"),
    (ready_ones_do_not_match, "no other one is Ready"),
])
def test_the_step_is_skipped_with_one_line(three, change, why):
    # after the preflight, which waits for every node
    three.before = lambda argv: argv[:2] == ["bootc", "switch"] and change(three)
    assert hop(three) == 0
    assert three.reboots == 1
    assert len(not_given(three)) == 1 and why in not_given(three)[0]
    assert not any(aside for _, _, aside in three.seen), "it never moved"
    assert on_disk(three) == (True, False)


def test_without_kube_vip_there_is_nothing_to_say(three):
    """A worker, or a cluster whose API has no address of its own."""
    no_kube_vip(three)
    assert hop(three) == 0
    assert three.reboots == 1
    assert not any("API address" in line for line in three.logs)
    assert on_disk(three) == (False, False)


@pytest.mark.parametrize("stays", [False, True])
def test_after_15_seconds_the_hop_goes_on_as_without_the_step(three, stays):
    """Nobody answers, or only this node does, which keeps the address."""
    three.takes_after, three.address_stays = None, stays
    assert hop(three) == 0
    assert three.reboots == 1
    assert not_given(three) == ["none answers at %s after 15 s" % VIP]
    assert places(three, "bootc", "upgrade", "--from-downloaded") == (True, False)
    assert three.vip_starts == 0
    assert (three.clock - three.gone_at).seconds < 20


def test_a_manifest_that_cannot_move_does_not_stop_the_hop(three, monkeypatch):
    replace = ku.os.replace

    def refused(src, dst):
        if dst == three.path(ku.KUBE_VIP_ASIDE):
            raise OSError(30, "Read-only file system")
        return replace(src, dst)
    monkeypatch.setattr(ku.os, "replace", refused)
    assert hop(three) == 0
    assert three.reboots == 1 and "Read-only" in not_given(three)[0]
    assert on_disk(three) == (True, False)


# --- a power loss -------------------------------------------------------------
def lose_power(host, before):
    power_loss_at(host, *before)
    left = on_disk(host)
    host.plain_reboot()
    host.vip_runs = host.exists(ku.KUBE_VIP_MANIFEST)
    host.vip_holder = "cp-a"
    return left


@pytest.mark.parametrize("before,left", [
    (("ip", "-o", "addr"), (False, True)),              # just set aside
    (("systemctl", "stop", "kubelet"), (False, True)),
    (("crictl",), (True, False)),                       # just put back
    (("bootc", "upgrade"), (True, False)),
])
@pytest.mark.parametrize("command", [("resume", "--boot"), ("agent",)])
def test_a_power_loss_leaves_one_manifest_and_the_next_boot_has_it(
        three, before, left, command):
    assert lose_power(three, before) == left
    run_cli(three, *command)
    assert on_disk(three) == (True, False)
    assert three.read(ku.KUBE_VIP_MANIFEST) == PH3_V22
    # the hop itself: as after any reboot that it did not make
    assert three.booted["version"] == "v2.3.0"


def test_a_tool_that_was_stopped_goes_on(three):
    power_loss_at(three, "ip", "-o", "addr")    # a kill: the node runs on
    assert on_disk(three) == (False, True)
    assert run_cli(three, "resume") == 0
    assert three.reboots == 1 and on_disk(three) == (True, False)


def test_a_manifest_written_meanwhile_stays(three):
    three.write(ku.KUBE_VIP_ASIDE, "old")
    ku.put_kube_vip_back(three)
    assert on_disk(three) == (True, False)
    assert three.read(ku.KUBE_VIP_MANIFEST) == PH3_V22


# --- the next boot ------------------------------------------------------------
@pytest.mark.parametrize("aside", [False, True])
def test_the_first_boot_of_the_new_release_accepts_a_missing_manifest(
        three, aside):
    assert hop(three) == 0
    if aside:       # it could not go back before the reboot
        three.write(ku.KUBE_VIP_ASIDE, PH3_V22)
    no_kube_vip(three)
    assert run_cli(three, "resume", "--boot") == 0
    assert on_disk(three) == (True, False)
    got = env(written(three))
    assert got["address"] == VIP
    assert ("bgp_routerid" in got) is aside, "its own settings, where it is"
    assert ku.load_state(three)["current"] == "v2.4.0"


def test_a_rollback_gives_the_address_away_too(three):
    three.healthy_after_boot = False
    assert hop(three) == 0
    three.vip_holder, three.gone_at = ME, None
    three.seen.clear()
    run_cli(three, "resume", "--boot")
    assert ku.load_state(three)["phase"] == "ROLLBACK_REBOOT"
    assert places(three, "systemctl", "stop", "kubelet") == (False, True)
    assert places(three, "systemctl", "reboot") == (True, False)
