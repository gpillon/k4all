"""The API endpoint's name at first boot (k4all#175).

With apiEndPointUseHostName the cluster's endpoint is the bootstrap node's
name. kube-proxy, Cilium and the other nodes look it up in the nodes'
/etc/hosts and at the network's DNS servers. A name the DNS did not have
left kube-proxy without the `kubernetes` Service, and a fresh install
stalled without a word. `k4all-upgrade check-endpoint` checks the name
before kubeadm init and before kubeadm join, and stops the first boot with
the error in the journal, `status`, the motd and the console's login prompt.

The node is a small fake: its DNS servers, its interfaces and the ports that
answer. The node's own resolver (nss-myhostname, systemd-resolved and its
stub, which all answer the node's own name) is never asked, so the fake has
none.
"""

import json
import os
import socket
import struct

import pytest

from conftest import REPO, Proc, ku, run_cli

BIN = os.path.join(REPO, "bootc", "overlay", "usr", "local", "bin")
NAME = "kube-bootstrap-abcde.example.net"
NODE_IP = "198.51.100.144"
DNS = "198.51.100.1"

KUBEADM_CONFIG = """\
apiVersion: kubeadm.k8s.io/v1beta4
kind: InitConfiguration
---
apiVersion: kubeadm.k8s.io/v1beta4
kind: ClusterConfiguration
networking:
  podSubnet: 10.100.0.1/18
%s
"""


class Node(ku.Host):
    """A node at its first boot, with a fake network."""

    def __init__(self, root, hostname=NAME):
        super().__init__(str(root))
        self.name = hostname
        self.records = {}          # DNS name -> its addresses
        self.dns_down = set()      # DNS servers that never answer
        self.queries = []          # (server, name, type), in order
        self.listening = set()     # (address, port) where something answers
        # the DNS learns a name after this many sleeps (see add_later)
        self.later = {}
        self.sleeps = []
        self.calls = []
        self.logs = []
        self.links = [
            {"ifname": "lo", "addr_info": [
                {"family": "inet", "local": "127.0.0.1", "scope": "host"}]},
            {"ifname": "ens18", "addr_info": [
                {"family": "inet", "local": NODE_IP, "scope": "global"},
                {"family": "inet6", "local": "2001:db8::90", "scope": "global"},
                {"family": "inet6", "local": "fe80::1", "scope": "link"}]},
            {"ifname": "cni0", "addr_info": [
                {"family": "inet", "local": "10.85.0.1", "scope": "global"}]},
        ]
        self.write("/etc/hosts", "127.0.0.1 localhost localhost.localdomain\n"
                   "::1 localhost localhost.localdomain\n")
        # systemd-resolved's list of the network's servers, and its stub
        self.write("/run/systemd/resolve/resolv.conf",
                   "nameserver %s\nsearch example.net\n" % DNS)
        self.write("/etc/resolv.conf", "nameserver 127.0.0.53\noptions edns0\n")

    def endpoint(self, value):
        """kubeadm's controlPlaneEndpoint in /etc/k8s-config.yaml."""
        line = "controlPlaneEndpoint: \"%s\"" % value if value else ""
        self.write(ku.KUBEADM_CONFIG_FILE, KUBEADM_CONFIG % line)

    def hostname(self):
        return self.name.lower()

    def dns_query(self, server, name, qtype, timeout=None):
        self.queries.append((server, name, qtype))
        if server in self.dns_down:
            return None
        for after, (later_name, addresses) in list(self.later.items()):
            if len(self.sleeps) >= after:
                self.records[later_name] = addresses
        if name not in self.records:
            return ku.DNS_NXDOMAIN, []
        family = 4 if qtype == ku.DNS_TYPE_A else 6
        return 0, [a for a in self.records[name]
                   if (":" in a) == (family == 6)]

    def tcp_open(self, address, port, timeout=5):
        return (address, port) in self.listening

    def run(self, argv, check=True, input_text=None, timeout=None):
        self.calls.append(list(argv))
        if argv[:3] == ["ip", "-j", "addr"]:
            return Proc(stdout=json.dumps(self.links))
        return Proc()

    def sleep(self, seconds):
        self.sleeps.append(seconds)

    def log(self, message):
        self.logs.append(message)

    # --- what the user sees ------------------------------------------
    def error(self):
        return ku.first_boot_error(self)

    def shown(self):
        """The error files that exist: the status file, the motd, the issue."""
        return [p for p in (ku.FIRST_BOOT_ERROR_FILE, ku.FIRST_BOOT_MOTD,
                            ku.FIRST_BOOT_ISSUE) if self.exists(p)]

    def reloads(self):
        return self.calls.count(["agetty", "--reload"])


@pytest.fixture
def node(tmp_path):
    n = Node(tmp_path / "root")
    n.endpoint(NAME)
    return n


def check(node, *args):
    return run_cli(node, "check-endpoint", *args)


# --- before kubeadm init: the bootstrap node's own name -----------------------
def test_the_name_resolves_to_this_node(node):
    node.records[NAME] = [NODE_IP]
    assert check(node) == 0
    assert node.shown() == []
    assert ("the API endpoint %s resolves to %s (the DNS server %s), this node"
            % (NAME, NODE_IP, DNS)) in node.logs
    # the network's server, never systemd-resolved's stub (127.0.0.53),
    # which answers the node's own name by itself
    assert {q[0] for q in node.queries} == {DNS}


def test_a_name_that_does_not_resolve_stops_the_first_boot(node):
    assert check(node) == 1
    error = node.error()
    assert error.startswith(
        "the API endpoint %s, this node's name (apiEndPointUseHostName), does "
        "not resolve where kube-proxy, Cilium and the other nodes look it up: "
        "not in /etc/hosts, and the DNS server %s does not know it. kubeadm "
        "init waits for it. Fix it:" % (NAME, DNS))
    # what to do, with the name and the address
    assert ("  - add %s to the network's DNS, with this node's addresses "
            "(%s, 2001:db8::90);" % (NAME, NODE_IP)) in error
    assert ('  - or add the line "%s %s" to /etc/hosts on every node, before '
            "each one joins;" % (NODE_IP, NAME)) in error
    assert ("  - or turn apiEndPointUseHostName off: set it to false in "
            "/etc/k4all-config.yaml, and delete controlPlaneEndpoint from "
            "/etc/k8s-config.yaml.") in error
    assert "docs/networking.md" in error
    # everywhere the user looks
    assert node.shown() == [ku.FIRST_BOOT_ERROR_FILE, ku.FIRST_BOOT_MOTD,
                            ku.FIRST_BOOT_ISSUE]
    for path in (ku.FIRST_BOOT_MOTD, ku.FIRST_BOOT_ISSUE):
        assert "k4all: the first boot of this node is stopped:" in node.read(path)
        assert NAME in node.read(path)
    assert node.reloads() == 1, "agetty shows the new issue at once"
    assert ["restorecon", "-R", "/run/motd.d"] in node.calls, "sshd may read it"
    assert "ERROR: " + error.splitlines()[0] in node.logs, "and the journal"


def test_a_name_that_resolves_elsewhere_stops_the_first_boot(node):
    node.records[NAME] = ["198.51.100.99"]
    assert check(node) == 1
    error = node.error()
    assert ("resolves to 198.51.100.99 (the DNS server %s), not to an address "
            "of this node (%s, 2001:db8::90)" % (DNS, NODE_IP)) in error
    assert ("  - correct the record at the DNS server %s for %s: this node's "
            "addresses are %s, 2001:db8::90;" % (DNS, NAME, NODE_IP)) in error


def test_the_cni_and_loopback_addresses_are_not_this_node(node):
    # CRI-O's bridge has 10.85.0.1 here, but no other node reaches it
    node.records[NAME] = ["10.85.0.1"]
    assert check(node) == 1
    node.write("/etc/hosts", "127.0.1.1 %s\n" % NAME)
    assert check(node) == 1
    assert "resolves to 127.0.1.1 (/etc/hosts)" in node.error()
    assert "correct the line in /etc/hosts for %s" % NAME in node.error()


def test_etc_hosts_is_enough(node):
    node.write("/etc/hosts", "127.0.0.1 localhost\n%s %s  # k4all\n"
               % (NODE_IP, NAME.upper()))
    assert check(node) == 0
    assert node.queries == [], "a name in /etc/hosts goes to no DNS server"


def test_an_ipv6_address_of_this_node_counts(node):
    node.records[NAME] = ["2001:db8:0:0::90"]
    assert check(node) == 0
    assert "resolves to 2001:db8:0:0::90" in node.logs[-1]


def test_a_dns_record_with_one_more_address_still_resolves(node):
    node.records[NAME] = ["198.51.100.99", NODE_IP]
    assert check(node) == 0
    assert node.logs[-1].endswith("this node; also to 198.51.100.99, not "
                                  "this node's")


def test_no_dns_server_that_answers(node):
    node.dns_down.add(DNS)
    assert check(node) == 1
    assert ("not in /etc/hosts, and no DNS server answered (%s)" % DNS
            in node.error())


def test_only_the_stub_is_no_dns_server(node):
    os.remove(node.path("/run/systemd/resolve/resolv.conf"))
    assert check(node) == 1
    assert ("not in /etc/hosts, and /etc/resolv.conf names no DNS server of "
            "the network" in node.error())
    assert node.queries == [], "never systemd-resolved's stub"


def test_the_next_server_answers_for_one_that_does_not(node):
    node.write("/run/systemd/resolve/resolv.conf",
               "nameserver 192.0.2.53\nnameserver %s\n" % DNS)
    node.dns_down.add("192.0.2.53")
    node.records[NAME] = [NODE_IP]
    assert check(node) == 0


def test_a_short_name_takes_the_search_domains_first(tmp_path):
    node = Node(tmp_path / "root", hostname="kube-bootstrap-abcde")
    node.endpoint("kube-bootstrap-abcde")
    node.records[NAME] = [NODE_IP]
    assert check(node) == 0
    assert node.queries[0] == (DNS, NAME, ku.DNS_TYPE_A)


def test_the_check_waits_for_the_name(node):
    node.later = {2: (NAME, [NODE_IP])}
    assert check(node, "--wait", "60") == 0
    assert node.sleeps == [ku.ENDPOINT_POLL_SECONDS] * 2
    assert node.shown() == [], "the error goes once the name resolves"
    assert node.reloads() == 2, "agetty drops the issue line again"
    assert "fixed after 20 s" in node.logs
    first = [m for m in node.logs if m.startswith("ERROR: the API endpoint")]
    assert len(first) == 1, "the error is logged once, not at every poll"


def test_the_check_gives_up_after_its_wait(node):
    assert check(node, "--wait", "60") == 1
    assert sum(node.sleeps) == 60
    assert node.error() is not None


def test_an_error_of_an_earlier_try_goes_once_the_name_resolves(node):
    assert check(node) == 1
    node.records[NAME] = [NODE_IP]
    assert check(node) == 0
    assert node.shown() == []


@pytest.mark.parametrize("endpoint", [
    None, "198.51.100.200", "198.51.100.200:6443", "[2001:db8::1]:6443"])
def test_an_address_needs_no_lookup(tmp_path, endpoint):
    node = Node(tmp_path / "root")
    node.endpoint(endpoint)
    assert check(node) == 0
    assert node.queries == []
    assert node.shown() == []


def test_no_kubeadm_config_is_no_endpoint(tmp_path):
    node = Node(tmp_path / "root")
    assert check(node) == 0


def test_another_name_may_resolve_anywhere(node):
    # a customApiEndPoint: a load balancer in front of the control planes
    node.endpoint("api.example.net:6443")
    node.records["api.example.net"] = ["203.0.113.10"]
    assert check(node) == 0


def test_another_name_must_resolve(node):
    node.endpoint("api.example.net")
    assert check(node) == 1
    error = node.error()
    assert error.startswith("the API endpoint api.example.net does not resolve")
    assert ("  - add api.example.net to the network's DNS, or to /etc/hosts on "
            "every node, with the address of this node or of the load balancer "
            "in front of it.") in error
    assert "apiEndPointUseHostName" not in error


# --- before kubeadm join ------------------------------------------------------
def test_a_join_endpoint_that_resolves_and_answers(node):
    node.records[NAME] = ["198.51.100.10"]
    node.listening.add(("198.51.100.10", 6443))
    assert check(node, "--join", NAME + ":6443") == 0
    assert node.shown() == []


def test_a_join_endpoint_that_does_not_resolve(node):
    assert check(node, "--join", NAME + ":6443") == 1
    error = node.error()
    assert error.startswith(
        "the cluster's API endpoint %s, from the join command, does not resolve "
        "where kubeadm join and the cluster's pods on this node look it up"
        % NAME)
    assert ('  - or add the line "<the bootstrap node\'s address, or the API '
            'VIP> %s" to /etc/hosts on this node.' % NAME) in error
    assert node.shown() == [ku.FIRST_BOOT_ERROR_FILE, ku.FIRST_BOOT_MOTD,
                            ku.FIRST_BOOT_ISSUE]
    # nobody repeats a join with join_cluster.sh; only k4all-join, where the
    # installer wrote join data, runs again
    assert ("A join does not try again by itself: once it is fixed, run "
            "join_cluster.sh again. Only a node that was installed with a "
            "join volume or a kickstart that joins it (k4all-join) tries "
            "again by itself. See ") in error
    assert "The automatic join tries again by itself" not in error
    assert "k4all checks again by itself" not in error


def test_a_join_endpoint_that_resolves_elsewhere(node):
    node.records[NAME] = ["198.51.100.99"]
    node.listening.add(("198.51.100.10", 6443))
    assert check(node, "--join", NAME + ":6443") == 1
    assert ("resolves to 198.51.100.99 (the DNS server %s), and nothing "
            "answers there on port 6443: the name must point at the bootstrap "
            "node or the API VIP" % DNS) in node.error()


def test_a_join_endpoint_that_is_an_address(node):
    assert check(node, "--join", "198.51.100.200:6443") == 0
    assert node.queries == []


# --- `k4all-upgrade status` ---------------------------------------------------
def test_status_shows_the_stopped_first_boot(make_host, capsys):
    host = make_host()
    host.write(ku.FIRST_BOOT_ERROR_FILE, "the API endpoint x does not resolve.\n"
               "  - add x to the network's DNS.\n")
    capsys.readouterr()
    assert run_cli(host, "status") == 0
    out = capsys.readouterr().out
    assert ("Install:   STOPPED: the API endpoint x does not resolve.\n"
            "             - add x to the network's DNS.\n") in out
    assert run_cli(host, "status", "--json") == 0
    info = json.loads(capsys.readouterr().out)
    assert info["firstBootError"].startswith("the API endpoint x")


def test_status_says_nothing_without_it(make_host, capsys):
    host = make_host()
    capsys.readouterr()
    assert run_cli(host, "status") == 0
    assert "Install:" not in capsys.readouterr().out


# --- the DNS client -----------------------------------------------------------
def name_bytes(name):
    return b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\0"


def response(txid, question, answers, rcode=0):
    """A DNS response: answers are (type, rdata), each with a pointer to the
    question's name."""
    packet = struct.pack(">HHHHHH", txid, 0x8180 | rcode, 1, len(answers), 0, 0)
    packet += name_bytes(question) + struct.pack(">HH", 1, 1)
    for rtype, rdata in answers:
        packet += b"\xc0\x0c" + struct.pack(">HHIH", rtype, 1, 60, len(rdata))
        packet += rdata
    return packet


def test_the_query_asks_for_one_name_with_recursion():
    packet = ku.dns_query_packet(NAME + ".", ku.DNS_TYPE_AAAA, 0x1234)
    assert packet[:12] == struct.pack(">HHHHHH", 0x1234, 0x0100, 1, 0, 0, 0)
    assert packet[12:] == name_bytes(NAME) + struct.pack(">HH", 28, 1)
    with pytest.raises(ValueError):
        ku.dns_query_packet("a" * 64 + ".example.net", 1, 1)
    with pytest.raises(ValueError):
        ku.dns_query_packet("bad..name", 1, 1)


def test_the_answer_gives_the_addresses_after_a_cname():
    cname = name_bytes("api.example.net")
    packet = response(7, NAME, [
        (5, cname),
        (1, socket.inet_pton(socket.AF_INET, NODE_IP)),
        (28, socket.inet_pton(socket.AF_INET6, "2001:db8::90"))])
    assert ku.dns_answer(packet, 7) == (0, [NODE_IP, "2001:db8::90"])


def test_an_answer_to_another_query_or_cut_short_is_none():
    packet = response(7, NAME, [(1, socket.inet_pton(socket.AF_INET, NODE_IP))])
    assert ku.dns_answer(packet, 8) is None
    assert ku.dns_answer(packet[:-2], 7) is None
    assert ku.dns_answer(b"\x00\x07", 7) is None
    query = ku.dns_query_packet(NAME, 1, 7)
    assert ku.dns_answer(query, 7) is None, "a query is no response"


def test_nxdomain():
    assert ku.dns_answer(response(9, NAME, [], rcode=3), 9) == (3, [])


def test_resolv_conf_as_go_reads_it():
    servers, search, ndots = ku.resolv_conf(
        "# a comment\nnameserver 198.51.100.1\nnameserver 2001:db8::53 ; x\n"
        "search example.net. lab.example.net\noptions edns0 ndots:2\n")
    assert servers == ["198.51.100.1", "2001:db8::53"]
    assert search == ["example.net", "lab.example.net"]
    assert ndots == 2
    assert ku.resolv_conf("domain example.net\nsearch .\n")[1] == []


def test_hosts_lines():
    text = ("127.0.0.1 localhost\n# 198.51.100.7 %s\n"
            "198.51.100.8 other %s.\nnot-an-ip %s\n2001:db8::8 %s\n"
            % (NAME, NAME, NAME, NAME))
    assert ku.hosts_addresses(text, NAME) == ["198.51.100.8", "2001:db8::8"]


# --- the first-boot scripts ---------------------------------------------------
def read(*parts):
    with open(os.path.join(BIN, *parts), encoding="utf-8") as fh:
        return fh.read()


def test_the_bootstrap_node_checks_before_kubeadm_init():
    script = read("overrides", "bootstrap", "setup-k8s-init.sh")
    restore = script.index("restore-bootstrap-cluster.flag")
    checked = script.index("\n/usr/local/bin/k4all-upgrade check-endpoint --wait 60\n")
    init = script.index("\nkubeadm init --config")
    assert restore < checked < init, "a restored cluster keeps its endpoint"
    assert "set -euxo pipefail" in script, "a failed check fails the unit"


@pytest.mark.parametrize("role", ["worker", "control"])
def test_the_other_nodes_check_before_kubeadm_join(role):
    script = read("overrides", role, "join_cluster.sh")
    checked = script.index(
        'sudo /usr/local/bin/k4all-upgrade check-endpoint --join "$JOIN_ENDPOINT"')
    assert checked < script.index('sudo /usr/local/bin/k4all-node-ip')
    assert checked < script.index('sudo kubeadm join --config "$JOIN_DIR/join.yaml"')
