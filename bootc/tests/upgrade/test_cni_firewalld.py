"""firewalld and the CNI (issue #63): the ports of the CNI that runs on the
node, not the CNI an installer guessed; and the CNI's interfaces in the
default zone, so that firewalld forwards the pods' traffic (issue #224).

The functions of k4all-utils and k4all-cni-firewalld run for real in bash,
on a fake root, with fake `systemctl` and `firewall-cmd` that keep the
firewall in files.
"""

import json
import os
import re
import subprocess
import textwrap

import pytest

from conftest import REPO

BOOTC = os.path.join(REPO, "bootc")
BIN = os.path.join(BOOTC, "overlay", "usr", "local", "bin")
UTILS = os.path.join(BIN, "k4all-utils")
SCRIPT = os.path.join(BIN, "k4all-cni-firewalld")
PH2 = os.path.join(BIN, "setup-k8s-ph2.sh")
SYSTEMD = os.path.join(BOOTC, "systemd")


def read(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as fh:
        return fh.read()


# What the CNIs write in /etc/cni/net.d (trimmed).
CILIUM = {"cniVersion": "0.3.1", "name": "cilium",
          "plugins": [{"type": "cilium-cni", "enable-debug": False}]}
CALICO = {"name": "k8s-pod-network", "cniVersion": "0.3.1",
          "plugins": [{"type": "calico", "datastore_type": "kubernetes"},
                      {"type": "bandwidth"}, {"type": "portmap"}]}
FLANNEL = {"name": "cbr0", "cniVersion": "0.3.1",
           "plugins": [{"type": "flannel"}, {"type": "portmap"}]}
MULTUS_ON_CILIUM = {"cniVersion": "0.3.1", "name": "multus-cni-network",
                    "plugins": [{"type": "multus", "delegates": [CILIUM]}]}
CRIO_BRIDGE = {"cniVersion": "1.0.0", "name": "crio",
               "plugins": [{"type": "bridge", "bridge": "cni0"}]}

FAKE_SYSTEMCTL = """\
    [ "$*" = "is-active --quiet firewalld" ] || { echo "unexpected: $*" >&2; exit 1; }
    [ -f "$FW/running" ]
    """

# Ports in $FW/permanent and $FW/runtime, one per line; the interfaces of
# the zones in $FW/permanent.zones and $FW/runtime.zones ("zone interface"
# per line); "store zone" per line in $FW/no-forward for a zone that does
# not forward; the default zone in $FW/default-zone; calls in $FW/calls.
# Exit codes and messages as firewalld 2.5's.
FAKE_FIREWALL_CMD = """\
    echo "firewall-cmd $*" >> "$FW/calls"
    store="$FW/runtime"
    [ "$1" = --permanent ] && { store="$FW/permanent"; shift; }
    zone=$(cat "$FW/default-zone")
    case "$1" in --zone=*) zone="${1#--zone=}"; shift ;; esac
    touch "$store" "$store.zones" "$FW/no-forward"
    case "$1" in
      --get-default-zone)
        [ "$store" = "$FW/runtime" ] || { echo "Can't use stand-alone options" >&2; exit 2; }
        echo "$zone" ;;
      --query-port=*) grep -qx "${1#--query-port=}" "$store" ;;
      --add-port=*) echo "${1#--add-port=}" >> "$store" ;;
      --query-forward) ! grep -qx "${store##*/} $zone" "$FW/no-forward" ;;
      --query-interface=*) grep -qx "$zone ${1#*=}" "$store.zones" ;;
      --get-zone-of-interface=*)
        bound=$(awk -v i="${1#*=}" '$2 == i {print $1}' "$store.zones")
        [ -n "$bound" ] || { echo "no zone"; exit 2; }
        echo "$bound" ;;
      --add-interface=*)
        bound=$(awk -v i="${1#*=}" '$2 == i {print $1}' "$store.zones")
        [ -z "$bound" ] || { echo "Error: ZONE_CONFLICT: '${1#*=}' already bound to '$bound'" >&2; exit 18; }
        echo "$zone ${1#*=}" >> "$store.zones" ;;
      *) echo "unexpected: $*" >&2; exit 2 ;;
    esac
    """


class Node:
    def __init__(self, tmp):
        self.root = tmp / "root"
        self.fw = tmp / "fw"
        self.bin = tmp / "bin"
        self.net_d = self.root / "etc" / "cni" / "net.d"
        self.share = self.root / "usr" / "local" / "share" / "k4all-cni"
        for d in (self.fw, self.bin, self.net_d, self.share,
                  self.root / "usr" / "local" / "bin"):
            d.mkdir(parents=True)
        os.symlink(UTILS, self.root / "usr" / "local" / "bin" / "k4all-utils")
        (self.share / "100-crio-bridge.conflist").write_text(json.dumps(CRIO_BRIDGE))
        for name, body in (("systemctl", FAKE_SYSTEMCTL),
                           ("firewall-cmd", FAKE_FIREWALL_CMD)):
            path = self.bin / name
            path.write_text("#!/bin/bash\n" + textwrap.dedent(body))
            path.chmod(0o755)

    def cni(self, name, conf):
        (self.net_d / name).write_text(json.dumps(conf, indent=2))

    def firewalld(self, running=True, permanent=(), runtime=(), default_zone="public",
                  zones=(("public", "ens18"),), runtime_zones=None, no_forward=()):
        """A firewall with these ports; `zones` binds interfaces in both
        stores, `runtime_zones` (when given) in the running firewall only;
        `no_forward` lists the (store, zone) pairs that do not forward."""
        if running:
            (self.fw / "running").write_text("")
        (self.fw / "permanent").write_text("".join(p + "\n" for p in permanent))
        (self.fw / "runtime").write_text("".join(p + "\n" for p in runtime))
        (self.fw / "default-zone").write_text(default_zone + "\n")
        bindings = {"permanent": zones,
                    "runtime": zones if runtime_zones is None else runtime_zones}
        for store, pairs in bindings.items():
            (self.fw / (store + ".zones")).write_text(
                "".join("%s %s\n" % pair for pair in pairs))
        (self.fw / "no-forward").write_text("".join("%s %s\n" % pair for pair in no_forward))

    def env(self):
        return dict(os.environ, K4ALL_ROOT=str(self.root), FW=str(self.fw),
                    CNI_NET_DIR=str(self.net_d), K4ALL_CNI_SHARE=str(self.share),
                    PATH="%s:%s" % (self.bin, os.environ["PATH"]))

    def utils(self, function):
        return subprocess.run(["bash", "-c", 'source "$1"; %s' % function, "bash", UTILS],
                              env=self.env(), capture_output=True, text=True, check=False)

    def script(self):
        return subprocess.run(["bash", SCRIPT], env=self.env(), capture_output=True,
                              text=True, check=False)

    def ports(self, store):
        path = self.fw / store
        return path.read_text().split() if path.exists() else []

    def zones(self, store):
        """The (zone, interface) bindings of a store, in their order."""
        path = self.fw / (store + ".zones")
        lines = path.read_text().splitlines() if path.exists() else []
        return [tuple(line.split()) for line in lines]

    def calls(self):
        path = self.fw / "calls"
        return path.read_text().splitlines() if path.exists() else []


@pytest.fixture
def node(tmp_path):
    return Node(tmp_path)


def ports(node, cni):
    return node.utils("cni_firewalld_ports %s" % cni).stdout.split()


def interfaces(node, cni):
    return node.utils("cni_firewalld_interfaces %s" % cni).stdout.split()


# --- the ports and the CNI on the node --------------------------------------

def test_the_cilium_ports_include_its_tunnel_and_health(node):
    cilium = ports(node, "cilium")
    for port in ("8472/udp", "4240/tcp", "4244/tcp"):
        assert port in cilium
    assert "179/tcp" in ports(node, "calico")
    assert ports(node, "flannel") == ["8472/udp"]
    assert ports(node, "weave") == []


def test_every_port_is_valid_firewalld_syntax(node):
    for cni in ("calico", "cilium", "flannel"):
        for port in ports(node, cni):
            assert re.fullmatch(r"\d+(-\d+)?/(tcp|udp)", port), port


def test_each_cni_has_its_interfaces(node):
    """#224: the pods' veths and the CNI's tunnels of each CNI k4all knows."""
    calico = interfaces(node, "calico")
    for iface in ("cali+", "vxlan.calico", "vxlan-v6.calico", "tunl0",
                  "wireguard.cali", "wg-v6.cali"):
        assert iface in calico
    assert interfaces(node, "cilium") == ["lxc+", "cilium_+"]
    assert interfaces(node, "flannel") == ["cni0", "flannel+"]
    assert interfaces(node, "weave") == []


def test_every_interface_is_a_valid_name_without_a_broad_pattern(node):
    for cni in ("calico", "cilium", "flannel"):
        for iface in interfaces(node, cni):
            # Linux names are at most 15 bytes; firewalld's + only at the end.
            assert re.fullmatch(r"[A-Za-z0-9_.-]{1,15}\+?", iface), iface
            # A pattern names the CNI: never every veth, bridge or tunnel.
            assert iface.rstrip("+") not in ("veth", "vxlan", "br", "eth", "en", ""), iface


@pytest.mark.parametrize("files,expected", [
    ({"05-cilium.conflist": CILIUM}, ["cilium"]),
    ({"10-calico.conflist": CALICO}, ["calico"]),
    ({"10-flannel.conflist": FLANNEL}, ["flannel"]),
    # Multus in front of Cilium (KubeVirt with ovs-cni)
    ({"00-multus.conflist": MULTUS_ON_CILIUM, "05-cilium.conflist": CILIUM}, ["cilium"]),
    # During a CNI switch both are there: both get their ports.
    ({"05-cilium.conflist": CILIUM, "10-calico.conflist": CALICO}, ["calico", "cilium"]),
    # CRI-O's bridge, lent to a new bootstrap node, is not the cluster's CNI.
    ({"100-crio-bridge.conflist": CRIO_BRIDGE}, []),
    ({}, []),
])
def test_running_cnis(node, files, expected):
    for name, conf in files.items():
        node.cni(name, conf)
    assert node.utils("running_cnis").stdout.split() == expected


# --- k4all-cni-firewalld -----------------------------------------------------

def test_a_cilium_worker_gets_the_cilium_ports(node):
    node.cni("05-cilium.conflist", CILIUM)
    node.firewalld(permanent=["22/tcp", "4240/tcp"], runtime=["22/tcp"])
    proc = node.script()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    want = ports(node, "cilium")
    assert set(want) <= set(node.ports("permanent"))
    assert set(want) <= set(node.ports("runtime"))
    assert node.ports("permanent").count("4240/tcp") == 1, "an open port is left as it is"
    assert "179/tcp" not in node.ports("permanent"), "no Calico port on a Cilium node"
    for store in ("permanent", "runtime"):
        assert ("public", "lxc+") in node.zones(store)
        assert ("public", "cilium_+") in node.zones(store)
        assert ("public", "cali+") not in node.zones(store), "no Calico interface on a Cilium node"
    assert not [c for c in node.calls() if "--reload" in c], "no reload on a running node"


def test_a_second_run_changes_nothing(node):
    node.cni("10-calico.conflist", CALICO)
    node.firewalld()
    assert node.script().returncode == 0
    before = [(node.ports(s), node.zones(s)) for s in ("permanent", "runtime")]
    (node.fw / "calls").unlink()
    proc = node.script()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert [(node.ports(s), node.zones(s)) for s in ("permanent", "runtime")] == before
    assert not [c for c in node.calls() if "--add-" in c]
    assert "firewalld:" not in proc.stdout + proc.stderr


def test_without_firewalld_nothing_is_touched(node):
    node.cni("05-cilium.conflist", CILIUM)
    node.firewalld(running=False)
    proc = node.script()
    assert proc.returncode == 0, proc.stderr
    assert node.calls() == []
    assert "firewalld is not running" in proc.stdout


def test_before_the_cni_nothing_is_opened(node):
    node.cni("100-crio-bridge.conflist", CRIO_BRIDGE)
    node.firewalld()
    proc = node.script()
    assert proc.returncode == 0, proc.stderr
    assert node.calls() == []


# --- forwarding the pods' traffic (#224) ------------------------------------

CALICO_INTERFACES = ["cali+", "vxlan.calico", "vxlan-v6.calico", "tunl0",
                     "wireguard.cali", "wg-v6.cali"]


def test_a_calico_node_lets_firewalld_forward_pod_traffic(node):
    """#224: firewalld's forward hook rejected a new connection that leaves
    on cali* or vxlan.calico (interfaces of no zone): no pod traffic between
    nodes. The CNI's interfaces go into the default zone, the zone of the
    node's NIC, whose forwarding then accepts them."""
    node.cni("10-calico.conflist", CALICO)
    node.firewalld()
    proc = node.script()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    for store in ("permanent", "runtime"):
        zones = node.zones(store)
        for iface in CALICO_INTERFACES:
            assert ("public", iface) in zones, (store, iface)
        assert ("public", "ens18") in zones, "the NIC stays in its zone"
        assert len(zones) == 1 + len(CALICO_INTERFACES), zones
    assert "firewalld: cali+ in zone public (permanent)" in proc.stdout
    assert "firewalld: cali+ in zone public\n" in proc.stdout
    calls = node.calls()
    assert not [c for c in calls if "--reload" in c], "no reload on a running node"
    assert not [c for c in calls if re.search(r"--(remove|change)-|--add-forward|--set-", c)], calls


def test_the_interfaces_go_into_the_default_zone(node):
    """The zone where an interface of no zone already is: what pods may
    reach on the host stays as it was, and the zone of k4all's ports."""
    node.cni("10-flannel.conflist", FLANNEL)
    node.firewalld(default_zone="internal", zones=[("internal", "ens18")])
    proc = node.script()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    for store in ("permanent", "runtime"):
        assert node.zones(store) == [("internal", "ens18"), ("internal", "cni0"),
                                     ("internal", "flannel+")]


def test_an_interface_an_admin_put_in_another_zone_stays_there(node):
    node.cni("10-calico.conflist", CALICO)
    node.firewalld(zones=[("public", "ens18"), ("trusted", "cali+")],
                   runtime_zones=[("public", "ens18")])
    proc = node.script()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    permanent = node.zones("permanent")
    assert ("trusted", "cali+") in permanent and ("public", "cali+") not in permanent
    assert ("public", "vxlan.calico") in permanent, "the others still go in"
    assert ("public", "cali+") in node.zones("runtime")
    assert "cali+ is in zone trusted in the permanent configuration: left there" in proc.stderr


def test_a_zone_that_does_not_forward_is_reported_not_changed(node):
    """Turning forwarding on would let more than the pods' traffic through
    (between every interface of the zone): k4all says so and leaves it."""
    node.cni("10-calico.conflist", CALICO)
    node.firewalld(no_forward=[("permanent", "public"), ("runtime", "public")])
    proc = node.script()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "zone public does not forward in the permanent configuration" in proc.stderr
    assert "zone public does not forward in the running firewall" in proc.stderr
    assert "(firewall-cmd --permanent --zone=public --add-forward)" in proc.stderr
    assert "(firewall-cmd --zone=public --add-forward)" in proc.stderr
    assert not [c for c in node.calls() if "--add-forward" in c]
    assert ("public", "cali+") in node.zones("runtime")


def test_during_a_cni_switch_both_cnis_get_their_interfaces(node):
    node.cni("05-cilium.conflist", CILIUM)
    node.cni("10-calico.conflist", CALICO)
    node.firewalld()
    proc = node.script()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    zones = node.zones("runtime")
    for iface in CALICO_INTERFACES + ["lxc+", "cilium_+"]:
        assert ("public", iface) in zones, iface


def test_without_firewalld_no_interface_is_touched(node):
    node.cni("10-calico.conflist", CALICO)
    node.firewalld(running=False)
    assert node.script().returncode == 0
    assert node.calls() == []
    assert node.zones("runtime") == [("public", "ens18")]


# --- where it runs -----------------------------------------------------------

def test_the_path_unit_runs_it_when_the_cni_configuration_changes():
    path = read(SYSTEMD, "k4all-cni-firewalld.path")
    assert "PathChanged=/etc/cni/net.d" in path
    assert "Unit=k4all-cni-firewalld.service" in path
    service = read(SYSTEMD, "k4all-cni-firewalld.service")
    assert "ExecStart=/usr/local/bin/k4all-cni-firewalld" in service
    assert "After=firewalld.service" in service
    assert os.access(SCRIPT, os.X_OK)
    containerfile = read(BOOTC, "Containerfile")
    assert "COPY systemd/*.path /etc/systemd/system/" in containerfile
    assert "systemctl enable k4all-cni-firewalld.path" in containerfile


def test_a_burst_of_cni_changes_does_not_stop_the_path_unit():
    """#212: Calico rewrites /etc/cni/net.d six times in ten seconds at the
    boot after a hop. With systemd's start limit (5 in 10 s) the service
    failed, and the path unit with it: it watched no more."""
    service = read(SYSTEMD, "k4all-cni-firewalld.service")
    unit = service.split("[Service]")[0]
    assert re.search(r"^StartLimitIntervalSec=0$", unit, re.M), unit


def test_phase_2_takes_the_cni_from_the_configuration_only_on_the_bootstrap_node():
    script = read(PH2)
    block = script[script.index("# The CNI's ports."):script.index("firewall-cmd --reload")]
    assert '= "bootstrap" ]' in block
    assert "cni_firewalld_ports \"$CNI_TYPE\"" in block
    assert "8472/udp" not in script, "the port lists live in k4all-utils"
