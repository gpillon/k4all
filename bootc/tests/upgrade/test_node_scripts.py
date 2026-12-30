"""Node scripts that run outside k4all-upgrade: CRI-O's example CNI networks.

The functions of k4all-utils run for real in bash, on temporary directories
and with a fake kubectl.
"""

import base64
import json
import os
import stat
import subprocess

import pytest

from conftest import REPO
from test_no_keepalived import NODE_PATHS

BOOTC = os.path.join(REPO, "bootc")
BIN = os.path.join(BOOTC, "overlay", "usr", "local", "bin")
UTILS = os.path.join(BIN, "k4all-utils")
MIGRATE = os.path.join(BIN, "k4all-migrate-config.sh")

BRIDGE = "100-crio-bridge.conflist"
LOOPBACK = "200-loopback.conflist"
CALICO = "10-calico.conflist"


def read(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as fh:
        return fh.read()


@pytest.fixture
def cni(tmp_path):
    """/etc/cni/net.d and the image's copy of CRI-O's networks."""
    net = tmp_path / "net.d"
    share = tmp_path / "k4all-cni"
    net.mkdir()
    share.mkdir()
    for name in (BRIDGE, LOOPBACK):
        (share / name).write_text('{"name": "%s"}\n' % name)

    def call(function):
        env = dict(os.environ, CNI_NET_DIR=str(net), K4ALL_CNI_SHARE=str(share),
                   K4ALL_CNI_MARKER=str(tmp_path / "marker"))
        return subprocess.run(["bash", "-c", 'source "$1"; %s' % function,
                               "bash", UTILS], env=env, capture_output=True,
                              text=True, check=False)

    return net, call


def names(directory):
    return sorted(os.listdir(directory))


def test_a_new_bootstrap_node_borrows_the_bridge(cni):
    net, call = cni
    assert call("cluster_cni_present").returncode == 1
    assert call("lend_crio_bridge_cni").returncode == 0
    assert names(net) == [BRIDGE], "the bridge only, not the loopback network"
    assert call("cluster_cni_present").returncode == 1, "CRI-O's own does not count"
    assert (net.parent / "marker").exists(), "the node remembers it lent it"


def test_nothing_is_lent_once_the_cluster_has_its_cni(cni):
    net, call = cni
    (net / CALICO).write_text("{}")
    assert call("cluster_cni_present").returncode == 0
    call("lend_crio_bridge_cni")
    assert names(net) == [CALICO]


def test_crio_networks_go_once_the_cluster_cni_is_there(cni):
    net, call = cni
    (net / BRIDGE).write_text("{}")
    (net / LOOPBACK).write_text("{}")
    call("drop_crio_cni")
    assert names(net) == [BRIDGE, LOOPBACK], "no cluster CNI yet: kept"
    (net.parent / "marker").write_text("")
    (net / CALICO).write_text("{}")
    proc = call("drop_crio_cni")
    assert proc.returncode == 0
    assert names(net) == [CALICO]
    assert "Removed" in proc.stdout
    # VM round 2 (#117): pods can still be on the bridge; the handover
    # removes the marker after a pass that finds none.
    assert (net.parent / "marker").exists()


def test_without_the_cni_the_handover_keeps_the_bridge(cni):
    net, call = cni
    call("lend_crio_bridge_cni")
    proc = call("handover_crio_bridge 0")
    assert proc.returncode == 0, "nothing to try again: it gives up"
    assert names(net) == [BRIDGE] and (net.parent / "marker").exists()


# --- the MTU of the lent bridge ---------------------------------------------
# Seen in the lab: on a NIC with MTU 1280 the bridge had 1500, and HTTPS from
# a namespace like it got no answer.

CRIO_FILE = """{
  "cniVersion": "1.0.0",
  "name": "crio",
  "plugins": [
    {
      "type": "bridge",
      "bridge": "cni0",
      "ipam": {
        "type": "host-local",
        "routes": [
            { "dst": "0.0.0.0/0" },
            { "dst": "::/0" }
        ],
        "ranges": [
            [{ "subnet": "10.85.0.0/16" }],
            [{ "subnet": "1100:200::/24" }]
        ]
      }
    }
  ]
}
"""


@pytest.fixture
def lend(tmp_path):
    """lend_crio_bridge_cni as setup-k8s-init.sh runs it (set -euxo
    pipefail), on a node with these default routes and links."""
    net, share, fakes = (tmp_path / n for n in ("net.d", "k4all-cni", "bin"))
    for directory in (net, share, fakes):
        directory.mkdir()
    (share / BRIDGE).write_text(CRIO_FILE)

    def call(v4="", v6="", links=None, ip_rc=0, jq=None):
        shows = "".join('    *" link show dev %s") echo "2: %s: <UP> mtu %d qdisc '
                        'noqueue state UP" ;;\n' % (dev, dev, mtu)
                        for dev, mtu in (links or {}).items())
        fake_ip = ('#!/bin/bash\ncase " $*" in\n    " -4 route show default") '
                   'printf "%%b" "%s" ;;\n    " -6 route show default") printf "%%b" "%s" ;;\n'
                   '%s    *) exit 1 ;;\nesac\nexit %d\n' % (v4, v6, shows, ip_rc))
        for name, text in (("ip", fake_ip), ("jq", jq)):
            if text:
                (fakes / name).write_text(text)
                (fakes / name).chmod(0o755)
        env = dict(os.environ, CNI_NET_DIR=str(net), K4ALL_CNI_SHARE=str(share),
                   K4ALL_CNI_MARKER=str(tmp_path / "marker"),
                   PATH="%s:%s" % (fakes, os.environ["PATH"]))
        proc = subprocess.run(
            ["bash", "-c", 'set -euxo pipefail; source "$1"; lend_crio_bridge_cni; '
                           'echo THE FIRST BOOT GOES ON', "bash", UTILS],
            env=env, capture_output=True, text=True, check=False)
        assert proc.returncode == 0, proc.stderr
        assert proc.stdout.endswith("THE FIRST BOOT GOES ON\n")
        assert names(net) == [BRIDGE], "no temporary file stays"
        assert (tmp_path / "marker").exists()
        return (net / BRIDGE).read_text(), proc

    return call


ENS18 = "default via 192.0.2.1 dev ens18 proto dhcp metric 100\\n"
ENS18_V6 = "default via fe80::1 dev ens18 proto ra metric 100\\n"


@pytest.mark.parametrize("node", [
    {"v4": ENS18, "links": {"ens18": 1500}},
    {"v4": ENS18, "links": {"ens18": 9000}},
    {"links": {"ens18": 1280}},                    # no default route
    {"v4": ENS18, "links": {}},                    # the link cannot be read
    {"v4": ENS18, "links": {"ens18": 1280}, "ip_rc": 1},
], ids=["1500", "9000", "no-route", "no-link", "ip-fails"])
def test_the_lent_bridge_is_crio_s_file_byte_for_byte(lend, node):
    text, proc = lend(**node)
    assert text == CRIO_FILE
    assert "MTU" not in proc.stdout


@pytest.mark.parametrize("node, mtu, dev", [
    ({"v4": ENS18, "links": {"ens18": 1280}}, 1280, "ens18"),
    ({"v4": ENS18, "links": {"ens18": 1499}}, 1499, "ens18"),
    # the kernel takes no IPv6 address on a bridge below 1280
    ({"v4": ENS18, "links": {"ens18": 1200}}, 1280, "ens18"),
    ({"v6": ENS18_V6, "links": {"ens18": 1400}}, 1400, "ens18"),
    # IPv4 before IPv6, and the first route, the one with the lowest metric
    ({"v4": "default via 192.0.2.1 dev bond0.7 metric 100\\n"
            "default via 198.51.100.1 dev ens19 metric 200\\n",
      "v6": ENS18_V6, "links": {"bond0.7": 1450, "ens19": 1300, "ens18": 1400}},
     1450, "bond0.7"),
], ids=["1280", "1499", "1200", "ipv6-only", "two-routes"])
def test_the_lent_bridge_has_the_mtu_of_a_smaller_network(lend, node, mtu, dev):
    text, proc = lend(**node)
    want = json.loads(CRIO_FILE)
    want["plugins"][0]["mtu"] = mtu
    assert json.loads(text) == want, "nothing else changes"
    assert "CRI-O's bridge gets MTU %d: %s, " % (mtu, dev) in proc.stdout


def test_a_failing_jq_lends_the_bridge_as_it_is(lend):
    text, proc = lend(v4=ENS18, links={"ens18": 1280},
                      jq="#!/bin/bash\necho '{\"half\":'\nexit 5\n")
    assert text == CRIO_FILE
    assert "WARNING: CRI-O's bridge does not get MTU 1280 (of ens18)" in proc.stderr


# --- the handover on a node: fake kubectl, crictl and sleep ---------------
# CRI-O's own 100-crio-bridge.conflist (the image keeps it in k4all-cni)
BRIDGE_CONFIG = {
    "cniVersion": "1.0.0", "name": "crio",
    "plugins": [{"type": "bridge", "bridge": "cni0", "isGateway": True,
                 "ipMasq": True, "hairpinMode": True,
                 "ipam": {"type": "host-local",
                          "routes": [{"dst": "0.0.0.0/0"}, {"dst": "::/0"}],
                          "ranges": [[{"subnet": "10.85.0.0/16"}],
                                     [{"subnet": "1100:200::/24"}]]}}]}

# crictl: the global flags, then pods (one pass each) or inspectp. The
# sandboxes are sandboxes.json, replaced by sandboxes.<pass>.json when there
# is one. inspectp prints one object per sandbox, or an array ("array").
FAKE_CRICTL = r'''#!/bin/bash
d=%(dir)s
echo "crictl $*" >> "$d/crictl.log"
while [ $# -gt 0 ]; do
    case "$1" in
        --runtime-endpoint) shift 2 ;;
        --timeout=*) shift ;;
        *) break ;;
    esac
done
[ -e "$d/fail-crictl" ] && exit 1
case "$1" in
    pods)
        n=$(( $(cat "$d/pass" 2>/dev/null || echo 0) + 1 ))
        echo "$n" > "$d/pass"
        [ -e "$d/sandboxes.$n.json" ] && cp "$d/sandboxes.$n.json" "$d/sandboxes.json"
        jq -r '.[] | .status | select(.state == "SANDBOX_READY") | .id' "$d/sandboxes.json" ;;
    inspectp)
        shift 3
        ids=$(printf '%%s\n' "$@" | jq -Rn '[inputs]')
        filter='.[] | select(.status.id as $i | any($ids[]; . == $i))'
        if [ -e "$d/array" ]; then filter="[$filter]"; fi
        jq --argjson ids "$ids" "$filter" "$d/sandboxes.json" ;;
esac
'''

# kubectl: multus's pod (its delete makes multus write its config again,
# unless "stays"), the pod list (FAIL_GET_LATE: it fails once the bridge
# config is gone), and pod deletes, after which the kubelet stops the pods'
# sandboxes (unless the pod is named in "comes-back").
FAKE_KUBECTL = r'''#!/bin/bash
d=%(dir)s
echo "$*" >> "$d/kubectl.log"
case " $* " in
    *" -l name=multus "*) [ -e "$d/fail-multus-get" ] && exit 1
        cat "$d/multus-pods" ;;
    *" get pods "*) [ -e "$d/fail-get" ] && exit 1
        [ -n "$FAIL_GET_LATE" ] && [ ! -e "$d/net.d/%(bridge)s" ] && exit 1
        cat "$d/pods.json" ;;
    *" delete pod/kube-multus-"*) [ -e "$d/fail-multus-delete" ] && exit 1
        [ -e "$d/stays" ] || cp "$d/multus-new" "$d/net.d/%(multus)s" ;;
    *" delete pod "*) [ -e "$d/fail-delete" ] && exit 1
        ns="" gone=()
        while [ $# -gt 0 ]; do
            case "$1" in
                -n) ns=$2; shift 2; continue ;;
                --*) ;;
                *) [ -n "$ns" ] && gone+=("$1") ;;
            esac
            shift
        done
        stay=$(cat "$d/comes-back" 2>/dev/null)
        jq --arg ns "$ns" --arg gone "${gone[*]}" --arg stay "$stay" '
            [.[] | select(.status.metadata as $m | ($m.namespace != $ns)
                          or ($gone | split(" ") | index([$m.name]) | not)
                          or ($stay | split(" ") | index([$m.name])))]' \
            "$d/sandboxes.json" > "$d/sandboxes.tmp"
        mv "$d/sandboxes.tmp" "$d/sandboxes.json" ;;
esac
exit 0
'''

FAKE_SLEEP = '#!/bin/bash\necho "sleep $*" >> %(dir)s/sleep.log\n'


def sandbox(name, ns="kube-system", ip="10.85.0.2", uid=None, network="POD",
            state="SANDBOX_READY", more=()):
    """What `crictl inspectp -o json` says of a pod sandbox."""
    return {"status": {
        "id": "sb-" + name, "state": state,
        "metadata": {"name": name, "namespace": ns, "uid": uid or "uid-" + name,
                     "attempt": 0},
        "network": {"ip": ip, "additionalIps": [{"ip": a} for a in more]},
        "linux": {"namespaces": {"options": {"network": network, "pid": "CONTAINER",
                                             "ipc": "POD"}}}},
        "info": {"image": "registry.k8s.io/pause"}}


def pod(name, ns="kube-system", ip=None, owner="ReplicaSet", uid=None,
        host_network=False, mirror=None, deleting=False):
    """An API pod; ip is its reported podIP (None: not reported yet)."""
    meta = {"name": name, "namespace": ns, "uid": uid or "uid-" + name}
    if mirror:
        owner = "Node"
        meta["annotations"] = {"kubernetes.io/config.mirror": mirror,
                               "kubernetes.io/config.hash": mirror,
                               "kubernetes.io/config.source": "file"}
    if owner:
        meta["ownerReferences"] = [{"apiVersion": "v1", "kind": owner,
                                    "name": "owner", "uid": "owner-uid",
                                    "controller": True}]
    if deleting:
        meta["deletionTimestamp"] = "2026-01-01T00:00:00Z"
    return {"metadata": meta, "spec": {"hostNetwork": True} if host_network else {},
            "status": {"podIP": ip} if ip else {}}


class Node:
    """A bootstrap node that lent CRI-O's bridge, with the cluster's CNI
    (Calico) installed: /etc/cni/net.d, the image's copy of the bridge,
    the marker, the API's pods and CRI-O's sandboxes."""

    def __init__(self, tmp_path):
        self.dir = tmp_path
        self.net = tmp_path / "net.d"
        self.share = tmp_path / "share"
        self.marker = tmp_path / "marker"
        bin_dir = tmp_path / "bin"
        for directory in (self.net, self.share, bin_dir):
            directory.mkdir()
        for name, body in (("crictl", FAKE_CRICTL), ("kubectl", FAKE_KUBECTL),
                           ("sleep", FAKE_SLEEP)):
            path = bin_dir / name
            path.write_text(body % {"dir": tmp_path, "bridge": BRIDGE,
                                    "multus": "00-multus.conflist"})
            path.chmod(path.stat().st_mode | stat.S_IEXEC)
        self.share_bridge(BRIDGE_CONFIG)
        (self.net / BRIDGE).write_text(json.dumps(BRIDGE_CONFIG))
        (self.net / CALICO).write_text(json.dumps(
            {"name": "k8s-pod-network", "plugins": [{"type": "calico"}]}))
        self.marker.write_text("")
        self.pods([])
        self.sandboxes([])
        self.env = dict(os.environ, PATH="%s:%s" % (bin_dir, os.environ["PATH"]),
                        CNI_NET_DIR=str(self.net), K4ALL_CNI_SHARE=str(self.share),
                        K4ALL_CNI_MARKER=str(self.marker), K4ALL_MULTUS_WAIT="0",
                        KUBELET_CLIENT_CERT=str(tmp_path / "no-cert.pem"))

    def share_bridge(self, config):
        (self.share / BRIDGE).write_text(json.dumps(config))

    def pods(self, items):
        (self.dir / "pods.json").write_text(json.dumps({"items": items}))

    def sandboxes(self, items, at_pass=None):
        """CRI-O's sandboxes, from the given pass on (crictl pods) if any."""
        name = "sandboxes.json" if at_pass is None else "sandboxes.%d.json" % at_pass
        (self.dir / name).write_text(json.dumps(items))

    def flag(self, name, text=""):
        (self.dir / name).write_text(text)

    def log(self, name):
        path = self.dir / name
        return path.read_text().splitlines() if path.exists() else []

    def call(self, function, **env):
        proc = subprocess.run(["bash", "-c", 'source "$1"; %s' % function,
                               "bash", UTILS], env=dict(self.env, **env),
                              capture_output=True, text=True, check=False)
        return proc, self.log("kubectl.log")

    def deletes(self):
        return [c.split(" delete pod ", 1)[1] for c in self.log("kubectl.log")
                if " delete pod " in c]


@pytest.fixture
def node(tmp_path):
    return Node(tmp_path)


def delete(ns, *pods):
    return "-n %s %s --wait=false --ignore-not-found" % (ns, " ".join(pods))


def test_only_pods_whose_sandbox_is_on_the_bridge_are_recreated(node):
    node.pods([pod("coredns-a", ip="10.85.0.2"), pod("coredns-c", ip="10.85.0.3"),
               pod("cm-1", "cert-manager", ip="10.85.0.4"),
               pod("coredns-b", ip="10.100.12.4"),
               # the API's podIP alone: another node's pod, or one already
               # on the cluster's CNI whose status is late
               pod("elsewhere", ip="10.85.7.7")])
    node.sandboxes([sandbox("coredns-a", ip="10.85.0.2"),
                    sandbox("coredns-c", ip="10.85.0.3"),
                    sandbox("cm-1", "cert-manager", ip="10.85.0.4"),
                    sandbox("coredns-b", ip="10.100.12.4")])
    proc, _ = node.call("recreate_crio_bridge_pods")
    assert proc.returncode == 2, "it deleted some: check again"
    assert sorted(node.deletes()) == [
        delete("cert-manager", "cm-1"),
        delete("kube-system", "coredns-a", "coredns-c")], "one call per namespace"
    proc, _ = node.call("recreate_crio_bridge_pods")
    assert proc.returncode == 0, "their sandboxes are gone: nothing left to move"


# VM round 2 (#117): sandboxes made 10-60 s before the pod list had no
# podIP in the API yet, and the handover missed them for good.
@pytest.mark.parametrize("output", ["objects", "array"])
def test_a_pod_whose_podip_is_not_reported_yet_is_recreated(node, output):
    if output == "array":
        node.flag("array")
    node.pods([pod("virt-api-x", "kubevirt"), pod("cdi-apiserver-y", "cdi")])
    node.sandboxes([sandbox("virt-api-x", "kubevirt", ip="10.85.0.33"),
                    sandbox("cdi-apiserver-y", "cdi", ip="10.85.0.30")])
    proc, _ = node.call("handover_crio_bridge 0")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert sorted(node.deletes()) == [delete("cdi", "cdi-apiserver-y"),
                                      delete("kubevirt", "virt-api-x")]
    assert names(node.net) == [CALICO] and not node.marker.exists()


def test_a_pod_that_appears_after_the_first_pass_is_recreated(node):
    node.pods([pod("coredns-a", ip="10.85.0.2"), pod("topolvm-node-z", "topolvm-system")])
    node.sandboxes([sandbox("coredns-a")])
    # its sandbox was being created on the bridge during the first pass
    node.sandboxes([sandbox("topolvm-node-z", "topolvm-system", ip="10.85.0.26")],
                   at_pass=3)
    proc, _ = node.call("handover_crio_bridge 0")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert node.deletes() == [delete("kube-system", "coredns-a"),
                              delete("topolvm-system", "topolvm-node-z")]
    out = proc.stdout
    assert (out.index("coredns-a") < out.index("Removed %s/%s" % (node.net, BRIDGE))
            < out.index("topolvm-node-z") < out.index("the handover is done"))
    assert not node.marker.exists()


def test_a_clean_pass_counts_only_once_the_bridge_had_time_to_settle(node):
    proc, _ = node.call("handover_crio_bridge 0")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    # the first pass, then every 10 s from the bridge's removal up to 30 s
    assert node.log("sleep.log") == ["sleep 10"] * 3
    assert node.log("pass") == ["5"]
    assert node.log("kubectl.log") == [], "no sandbox on the bridge: no pod list"
    assert names(node.net) == [CALICO] and not node.marker.exists()


def test_host_network_and_static_pods_are_never_deleted(node):
    node.pods([
        # the node's own address is in the bridge's subnet
        pod("kube-proxy-a", ip="10.85.9.9", owner="DaemonSet", host_network=True),
        pod("odd-host", ip="10.85.9.9", owner="DaemonSet", host_network=True),
        pod("kube-vip-n", mirror="hash-vip"),
        pod("bare", "default", owner=None),
        pod("going", "default", deleting=True),
        pod("coredns-a")])
    node.sandboxes([
        sandbox("kube-proxy-a", ip="10.85.9.9", network="NODE"),
        sandbox("odd-host", ip="10.85.0.40"),
        # a static pod's sandbox has its manifest's uid
        sandbox("kube-vip-n", ip="10.85.0.41", uid="hash-vip"),
        sandbox("bare", "default", ip="10.85.0.42"),
        sandbox("going", "default", ip="10.85.0.43"),
        sandbox("coredns-a", ip="10.85.0.44"),
        sandbox("gone", ip="10.85.0.45", uid="no-such-pod"),
        sandbox("stopped", ip="10.85.0.46", state="SANDBOX_NOTREADY")])
    proc, _ = node.call("crio_bridge_sandboxes")
    assert [s["name"] for s in json.loads(proc.stdout)] == [
        "odd-host", "kube-vip-n", "bare", "going", "coredns-a", "gone"], \
        "not the host's network, not a stopped sandbox"
    proc, _ = node.call("handover_crio_bridge 0")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert node.deletes() == [delete("kube-system", "coredns-a")]
    warnings = [line for line in proc.stderr.splitlines() if "WARNING" in line]
    assert warnings == [
        "WARNING: kube-system/kube-vip-n (10.85.0.41) stays on CRI-O's bridge, "
        "where other nodes cannot reach it: it is a static pod, which k4all does "
        "not delete; it moves to the cluster's CNI at the node's next reboot",
        "WARNING: default/bare (10.85.0.42) stays on CRI-O's bridge, where other "
        "nodes cannot reach it: no controller owns it, so nothing would create it "
        "again; delete it and create it again to move it to the cluster's CNI"], \
        "once each, over every pass"
    assert names(node.net) == [CALICO] and not node.marker.exists(), \
        "they do not hold the handover"


def test_the_marker_stays_until_a_pass_finds_no_pod_on_the_bridge(node):
    node.pods([pod("coredns-a"), pod("stuck", "default")])
    node.sandboxes([sandbox("coredns-a"), sandbox("stuck", "default", ip="10.85.0.9")])
    node.flag("comes-back", "stuck")
    proc, _ = node.call("handover_crio_bridge 0", K4ALL_CNI_RECHECK="60")
    assert proc.returncode == 1, "the unit tries again"
    assert "60s after it went" in proc.stderr
    assert node.log("sleep.log") == ["sleep 10"] * 6, "bounded"
    assert names(node.net) == [CALICO], "the bridge went after the first pass"
    assert node.marker.exists()
    # a reboot halfway: the boot keeps the marker, and the handover goes on
    proc, _ = node.call("drop_crio_cni")
    assert node.marker.exists()
    (node.dir / "comes-back").unlink()
    proc, _ = node.call("handover_crio_bridge 1800")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not node.marker.exists()


@pytest.mark.parametrize("failure", ["fail-crictl", "fail-get", "fail-delete"])
def test_a_failed_first_pass_keeps_the_bridge_for_a_retry(node, failure):
    # Review 2 (#117 v2.7.1): a failed `kubectl get pods` still dropped the bridge.
    node.pods([pod("coredns-a")])
    node.sandboxes([sandbox("coredns-a")])
    node.flag(failure)
    proc, _ = node.call("handover_crio_bridge 0")
    assert proc.returncode == 1
    assert names(node.net) == sorted([BRIDGE, CALICO]) and node.marker.exists()
    (node.dir / failure).unlink()
    proc, _ = node.call("handover_crio_bridge 0")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert names(node.net) == [CALICO] and not node.marker.exists()


def test_a_failed_check_after_the_bridge_went_is_retried(node):
    node.pods([pod("coredns-a"), pod("late")])
    node.sandboxes([sandbox("coredns-a")])
    node.sandboxes([sandbox("late", ip="10.85.0.7")], at_pass=2)
    # the pod list fails once the bridge is gone
    proc, _ = node.call("handover_crio_bridge 0", K4ALL_CNI_RECHECK="20",
                        FAIL_GET_LATE="1")
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert node.deletes() == [delete("kube-system", "coredns-a")]
    assert names(node.net) == [CALICO] and node.marker.exists()
    proc, _ = node.call("handover_crio_bridge 0")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert node.deletes()[1:] == [delete("kube-system", "late")]
    assert not node.marker.exists()


def test_the_subnet_is_read_from_crios_bridge_config(node):
    config = json.loads(json.dumps(BRIDGE_CONFIG))
    config["plugins"][0]["ipam"] = {"type": "host-local", "subnet": "10.88.0.0/16"}
    node.share_bridge(config)
    node.pods([pod("a"), pod("b"), pod("v6")])
    node.sandboxes([sandbox("a", ip="10.85.0.2"), sandbox("b", ip="10.88.3.4")])
    proc, _ = node.call("recreate_crio_bridge_pods")
    assert proc.returncode == 2
    assert node.deletes() == [delete("kube-system", "b")]
    node.share_bridge(BRIDGE_CONFIG)
    node.sandboxes([sandbox("a", ip="10.100.0.2"),
                    sandbox("v6", ip="fd00:10:100::5", more=["1100:200::5"])])
    proc, _ = node.call("recreate_crio_bridge_pods")
    assert proc.returncode == 2
    assert node.deletes()[1:] == [delete("kube-system", "v6")], "IPv6 too"


def test_without_the_bridge_subnet_nothing_is_dropped(node):
    node.share_bridge({"name": "crio", "plugins": [{"type": "bridge"}]})
    proc, _ = node.call("handover_crio_bridge 0")
    assert proc.returncode == 1
    assert "Cannot read the subnet of CRI-O's bridge" in proc.stderr
    assert names(node.net) == sorted([BRIDGE, CALICO]) and node.marker.exists()


def test_nothing_is_listed_unless_the_bridge_was_lent(node):
    node.marker.unlink()
    node.sandboxes([sandbox("coredns-a")])
    for function in ("recreate_crio_bridge_pods", "handover_crio_bridge 0"):
        proc, calls = node.call(function)
        assert proc.returncode == 0 and calls == []
    assert node.log("crictl.log") == []


def test_the_handover_moves_the_pods_then_drops_the_bridge(node):
    node.pods([pod("coredns-a"), pod("cm-1", "cert-manager")])
    node.sandboxes([sandbox("coredns-a"), sandbox("cm-1", "cert-manager", ip="10.85.0.4")])
    proc, calls = node.call("handover_crio_bridge 0")
    assert proc.returncode == 0, proc.stderr
    assert len(node.deletes()) == 2
    assert names(node.net) == [CALICO] and not node.marker.exists()
    assert node.log("crictl.log")[0] == (
        "crictl --runtime-endpoint unix:///run/crio/crio.sock --timeout=30s "
        "pods --state ready -q")
    proc, calls = node.call("handover_crio_bridge 0")
    assert proc.returncode == 0 and len(node.deletes()) == 2, "done: nothing again"


# --- multus (features.ovsCni) and CRI-O's bridge (#117) ------------------
MULTUS = "00-multus.conflist"


def multus_config(delegate):
    """multus's own config as its thin plugin writes it, with one delegate."""
    return json.dumps({
        "cniVersion": "1.0.0", "name": "multus-cni-network",
        "plugins": [{"type": "multus",
                     "kubeconfig": "/etc/cni/net.d/multus.d/multus.kubeconfig",
                     "delegates": [{"cniVersion": "1.0.0", "name": delegate,
                                    "plugins": [{"type": delegate}]}]}]})


def test_multus_alone_is_not_the_cluster_cni(cni):
    net, call = cni
    (net / MULTUS).write_text(multus_config("crio"))
    assert call("cluster_cni_present").returncode == 1, "multus's own file"
    (net / "05-other.conf").write_text(json.dumps(
        {"cniVersion": "0.3.1", "name": "multus-cni-network", "type": "multus"}))
    (net / "06-other.conflist").write_text(json.dumps(
        {"name": "x", "plugins": [{"type": "multus-shim"}]}))
    assert call("cluster_cni_present").returncode == 1, "type multus or multus-shim"
    (net / CALICO).write_text(json.dumps(
        {"name": "k8s-pod-network", "plugins": [{"type": "calico"}]}))
    assert call("cluster_cni_present").returncode == 0, "multus plus Calico"


def test_the_first_boot_handover_waits_for_calico_not_multus(cni):
    # v2.7.1 round: multus wrote its config minutes before Calico, the
    # handover ran on it and the recreated pods got 10.85.x again.
    net, call = cni
    call("lend_crio_bridge_cni")
    (net / MULTUS).write_text(multus_config("crio"))
    proc = call("handover_crio_bridge 0")
    assert proc.returncode == 0
    assert "not installed yet" in proc.stdout
    assert names(net) == sorted([MULTUS, BRIDGE])
    assert (net.parent / "marker").exists(), "the handover is still to come"
    call("drop_crio_cni")
    assert names(net) == sorted([MULTUS, BRIDGE]), "the boot keeps it too"


@pytest.fixture
def multus(node):
    """The node with multus delegating to CRI-O's bridge: the fake kubectl's
    delete of multus's pod makes multus write its config again."""
    node.flag("multus-pods", "pod/kube-multus-ds-abcde\n")
    node.flag("multus-new", multus_config("k8s-pod-network"))
    (node.net / MULTUS).write_text(multus_config(BRIDGE_CONFIG["name"]))
    node.pods([pod("coredns-a", ip="10.85.0.2")])
    node.sandboxes([sandbox("coredns-a")])
    return node


def test_multus_on_the_bridge_restarts_before_the_pods_move(multus):
    # multus copies its delegate into its config when its pod starts and
    # does not look again: the pods it recreated would get 10.85.x again.
    proc, calls = multus.call("handover_crio_bridge 0")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    node = subprocess.run(["hostname"], capture_output=True, text=True,
                          check=True).stdout.strip().lower()
    assert calls[0] == (
        "--kubeconfig /etc/kubernetes/admin.conf -n kube-system get pods "
        "-l name=multus --field-selector spec.nodeName=%s -o name" % node)
    assert calls[1] == (
        "--kubeconfig /etc/kubernetes/admin.conf -n kube-system delete "
        "pod/kube-multus-ds-abcde --wait=false"), "this node's multus only"
    assert calls[2:] == [
        "--kubeconfig /etc/kubernetes/admin.conf get pods -A -o json",
        "--kubeconfig /etc/kubernetes/admin.conf delete pod -n kube-system "
        "coredns-a --wait=false --ignore-not-found"], "then the pods, once"
    assert names(multus.net) == sorted([MULTUS, CALICO])
    assert not multus.marker.exists()


@pytest.mark.parametrize("failure", ["fail-multus-get", "no-pod",
                                     "fail-multus-delete", "stays"])
def test_a_multus_still_on_the_bridge_keeps_it_for_a_retry(multus, failure):
    if failure == "no-pod":
        multus.flag("multus-pods")
    else:
        multus.flag(failure)
    proc, calls = multus.call("handover_crio_bridge 0")
    assert proc.returncode == 1, "the unit tries again"
    assert not [c for c in calls if " get pods -A " in c], "no pod is moved"
    assert names(multus.net) == sorted([MULTUS, BRIDGE, CALICO])
    assert multus.marker.exists()
    if failure != "no-pod":
        (multus.dir / failure).unlink()
    multus.flag("multus-pods", "pod/kube-multus-ds-fghij\n")
    proc, _ = multus.call("handover_crio_bridge 0")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert names(multus.net) == sorted([MULTUS, CALICO])
    assert not multus.marker.exists()


def test_multus_on_the_cluster_cni_is_left_alone(multus):
    (multus.net / MULTUS).write_text(multus_config("k8s-pod-network"))
    proc, calls = multus.call("handover_crio_bridge 0")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not [c for c in calls if "multus" in c]
    assert names(multus.net) == sorted([MULTUS, CALICO])
    assert not multus.marker.exists()


def test_migrate_config_drops_the_borrowed_bridge_at_boot(tmp_path):
    root = tmp_path / "root"
    (root / "usr/local/bin").mkdir(parents=True)
    (root / "usr/local/share/k4all-cni").mkdir(parents=True)
    (root / "etc/cni/net.d").mkdir(parents=True)
    with open(UTILS, encoding="utf-8") as fh:
        (root / "usr/local/bin/k4all-utils").write_text(fh.read())
    (root / "usr/local/share/k4all-cni" / BRIDGE).write_text("{}")
    net = root / "etc/cni/net.d"
    (net / BRIDGE).write_text("{}")
    marker = tmp_path / "marker"
    marker.write_text("")
    env = dict(os.environ, K4ALL_ROOT=str(root), K4ALL_CNI_MARKER=str(marker))

    def run():
        proc = subprocess.run(["bash", MIGRATE], env=env, capture_output=True,
                              text=True, check=False)
        assert proc.returncode == 0, proc.stdout + proc.stderr

    run()
    assert names(net) == [BRIDGE], "first boot of a new bootstrap: kept"
    (net / CALICO).write_text("{}")
    run()
    assert names(net) == [CALICO]
    # a reboot halfway through the handover: no pod starts on the bridge
    # again, and the handover after the boot finishes the job
    assert marker.exists()


# --- where the scripts call them ------------------------------------------
def test_the_image_keeps_crio_networks_out_of_net_d():
    text = read(BOOTC, "Containerfile")
    assert "for f in 100-crio-bridge.conflist 200-loopback.conflist" in text
    assert 'mv "/etc/cni/net.d/$f" /usr/local/share/k4all-cni/' in text
    # a new bootstrap node cannot start the operator without it
    assert "test -s /usr/local/share/k4all-cni/100-crio-bridge.conflist" in text


def test_only_a_new_cluster_borrows_the_bridge_before_kubeadm_init():
    script = read(BIN, "overrides", "bootstrap", "setup-k8s-init.sh")
    restore = script.index("restore-bootstrap-cluster.flag")
    lend = script.index("\nlend_crio_bridge_cni\n")
    init = script.index("\nkubeadm init --config")
    assert restore < lend < init
    for role in ("control", "worker"):
        for name in ("setup-k8s-init.sh", "join_cluster.sh"):
            assert "lend_crio_bridge_cni" not in read(BIN, "overrides", role, name)


def test_a_join_command_first_moves_pods_off_the_bridge():
    script = read(BIN, "overrides", "bootstrap-control", "generate_join.sh")
    handover = script.index("handover_crio_bridge >&2")
    token = script.index("kubeadm token create")
    assert handover < token


def test_the_first_boot_hands_the_bridge_over_once_the_cni_is_there():
    # Review: only generate_join.sh moved the pods; a cluster that never
    # printed a join command kept coredns on the bridge.
    script = read(BIN, "deploy-operator.sh")
    done = script.index('touch "$DONE_FILE"')
    handover = script.index(
        "systemctl start --no-block k4all-crio-bridge-handover.service")
    assert done < handover, "the unit's own work is recorded first"


def test_the_handover_runs_again_at_boot_until_it_is_done():
    # VM round 2 (#117): a transient unit was lost to a reboot, and
    # deploy-operator.sh does not run again once the operator is deployed.
    unit = read(BOOTC, "systemd", "k4all-crio-bridge-handover.service")
    assert "\nConditionPathExists=/var/lib/k4all/crio-bridge-lent\n" in unit
    assert "\nConditionPathExists=/etc/kubernetes/admin.conf\n" in unit
    assert "\nExecStart=/bin/bash -c 'source /usr/local/bin/k4all-utils; " \
        "handover_crio_bridge 1800'\n" in unit
    assert "\nRestart=on-failure\n" in unit, "what failed is tried again"
    assert "\nType=exec\n" in unit, "the boot does not wait for the CNI"
    assert "\nWantedBy=multi-user.target\n" in unit
    assert "After=crio.service kubelet.service fck8s-migrate.service" in unit
    assert "systemctl enable k4all-crio-bridge-handover.service" in read(
        BOOTC, "Containerfile")
    marker = read(UTILS).split('K4ALL_CNI_MARKER="${K4ALL_CNI_MARKER:-', 1)[1]
    assert marker.startswith("/var/lib/k4all/crio-bridge-lent}")


# --- worker join_cluster.sh ---------------------------------------------------
JOIN_WORKER = os.path.join(BIN, "overrides", "worker", "join_cluster.sh")


@pytest.fixture
def worker_join(tmp_path):
    """join_cluster.sh with fake sudo, kubectl, systemctl, hostname, sleep."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    # The script and k4all-utils, with the node's paths below a root of its own.
    root = tmp_path / "root"
    for name in ("etc/kubernetes", "usr/local/bin", "run/k4all", "root", "home/core"):
        (root / name).mkdir(parents=True)
    script = root / "usr/local/bin/join_cluster.sh"
    for source, target in ((JOIN_WORKER, script), (UTILS, script.parent / "k4all-utils")):
        target.write_text(NODE_PATHS.sub(str(root) + "/", read(source)))
    kubelet_conf = root / "etc/kubernetes/kubelet.conf"

    def fake(name, body):
        path = bin_dir / name
        path.write_text("#!/bin/bash\n" + body)
        path.chmod(path.stat().st_mode | stat.S_IEXEC)

    for name in ("chown", "restorecon", "agetty"):
        fake(name, "exit 0\n")

    def run(kubelet_active=True, joined=True, cert_name=None, endpoint_ok=True):
        # k4all-upgrade check-endpoint: the API endpoint's name (#175)
        fake("sudo", 'echo "sudo $*" >> %s\n'
             '[ "$1 $2" = "%s/usr/local/bin/k4all-upgrade check-endpoint" ]'
             ' && exit %d\n'
             '[ "$1 %s" != "kubeadm joined" ] || echo x > "%s"\n'
             'exit 0\n' % (log, root, 0 if endpoint_ok else 1,
                           "joined" if joined else "failed", kubelet_conf))
        fake("sleep", "exit 0\n")
        fake("id", "echo 0\n")
        fake("hostname", "echo Kube-Worker-26BKN\n")
        fake("systemctl", "exit %d\n" % (0 if kubelet_active else 3))
        # the Node authorizer: only the kubelet's own Node
        fake("kubectl", 'echo "kubectl $*" >> %s\n'
             'case " $* " in\n'
             '  *" get nodes "*) echo "forbidden: only its own Node" >&2; exit 1 ;;\n'
             '  *" get node kube-worker-26bkn "*|*" get node w-07 "*)'
             ' echo node/x ;;\n'
             '  *" get node "*) echo "forbidden" >&2; exit 1 ;;\n'
             "esac\n" % log)
        fake("openssl", ('echo "subject="; echo "    commonName = system:node:%s"\n'
                         % cert_name) if cert_name else "exit 1\n")
        env = dict(os.environ, PATH="%s:%s" % (bin_dir, os.environ["PATH"]),
                   KUBELET_CLIENT_CERT=str(tmp_path / "cert.pem"),
                   JOIN_CONFIG_TOOL=os.path.join(BIN, "k4all-join-config"),
                   TMPDIR=str(tmp_path))
        command = "kubeadm join 198.51.100.200:6443 --token " \
            "abcdef.0123456789abcdef --discovery-token-ca-cert-hash sha256:" + "a" * 64
        code = base64.b64encode(command.encode()).decode()
        proc = subprocess.run(["bash", str(script), code], env=env,
                              capture_output=True, text=True, check=False)
        calls = log.read_text().replace(str(root), "").splitlines() if log.exists() else []
        return proc, calls

    return run


# Multi-node lab: the worker joined ("This node has joined the cluster"),
# then the script failed: `kubectl get nodes` with kubelet.conf is forbidden.
def test_worker_join_is_verified_on_its_own_node(worker_join):
    proc, calls = worker_join()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "successfully joined" in proc.stdout
    assert calls[:2] == [
        "sudo /usr/local/bin/k4all-upgrade check-endpoint --join 198.51.100.200:6443",
        "sudo /usr/local/bin/k4all-node-ip"] and \
        calls[2].startswith("sudo kubeadm join --config "), \
        "the endpoint is checked, then the kubelet's node IP is pinned, " \
        "before kubeadm starts it"
    gets = [c for c in calls if c.startswith("kubectl")]
    assert gets and all(" get node kube-worker-26bkn " in c + " " for c in gets)
    assert not [c for c in calls if " get nodes" in c]


def test_worker_join_uses_the_name_in_the_kubelet_certificate(worker_join):
    proc, calls = worker_join(cert_name="w-07")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert [c for c in calls if " get node w-07" in c]


@pytest.mark.parametrize("kwargs", [{"kubelet_active": False}, {"joined": False}])
def test_worker_join_fails_when_the_node_did_not_join(worker_join, kwargs):
    proc, _ = worker_join(**kwargs)
    assert proc.returncode == 1
    assert "Verification failed" in proc.stdout


# #175: a name the network's DNS did not have stalled a fresh install.
def test_worker_join_stops_when_the_endpoint_does_not_resolve(worker_join):
    proc, calls = worker_join(endpoint_ok=False)
    assert proc.returncode == 1
    assert ("Not joining: see the error above about the API endpoint "
            "198.51.100.200:6443.") in proc.stdout
    assert calls == ["sudo /usr/local/bin/k4all-upgrade check-endpoint "
                     "--join 198.51.100.200:6443"], "no kubeadm join"
