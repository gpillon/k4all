"""k4all-cni-switch, the per-node step of a cold CNI switch (k4all#311,
section 6): what `check` says, what `clean` removes and what it leaves,
when `reboot` reboots, and every refusal.

The tool runs in-process against a fake node: a root directory that holds
what Calico and Cilium left on the lab's node, and a small model of
firewalld, CRI-O and systemd in place of their commands. The tables of the
CNIs' firewalld ports and interfaces are read for real, in bash, from the
repository's k4all-utils.
"""

import datetime
import functools
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys

import pytest

from conftest import REPO

BIN = os.path.join(REPO, "bootc", "overlay", "usr", "local", "bin")
TOOL = os.path.join(BIN, "k4all-cni-switch")
UTILS = os.path.join(BIN, "k4all-utils")


def _load_tool():
    loader = importlib.machinery.SourceFileLoader("k4all_cni_switch", TOOL)
    spec = importlib.util.spec_from_loader("k4all_cni_switch", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


cs = _load_tool()

BOOT_1 = "5b0f3a52-9d0c-4d1e-8a35-0c8f5d3a1e11"
BOOT_2 = "c2a1e0b7-64f3-4c0f-b1a9-2f7d9e6b4a22"
ID = "1a2b3c4d"
NOW = datetime.datetime(2027, 1, 10, 21, 0, 0, tzinfo=datetime.timezone.utc)

# What the CNIs write in /etc/cni/net.d (trimmed).
CALICO = {"name": "k8s-pod-network", "cniVersion": "0.3.1",
          "plugins": [{"type": "calico", "datastore_type": "kubernetes",
                       "kubernetes": {"kubeconfig": "/etc/cni/net.d/calico-kubeconfig"}},
                      {"type": "bandwidth"}, {"type": "portmap"}]}
CILIUM = {"cniVersion": "0.3.1", "name": "cilium",
          "plugins": [{"type": "cilium-cni", "enable-debug": False}]}
FLANNEL = {"name": "cbr0", "cniVersion": "0.3.1",
           "plugins": [{"type": "flannel"}, {"type": "portmap"}]}
CRIO_BRIDGE = {"cniVersion": "1.0.0", "name": "crio",
               "plugins": [{"type": "bridge", "bridge": "cni0"}]}


def multus_on(delegate):
    return {"cniVersion": "0.3.1", "name": "multus-cni-network",
            "plugins": [{"type": "multus", "delegates": [delegate],
                         "kubeconfig": "/etc/cni/net.d/multus.d/multus.kubeconfig"}]}


# What each CNI has on a node, as the lab listed it (cni-cold/results.md).
CALICO_FILES = ["/etc/cni/net.d/10-calico.conflist",
                "/etc/cni/net.d/calico-kubeconfig",
                "/opt/cni/bin/calico", "/opt/cni/bin/calico-ipam",
                "/var/lib/calico", "/var/log/calico"]
CILIUM_FILES = ["/etc/cni/net.d/05-cilium.conflist",
                "/etc/cni/net.d/100-crio-bridge.conflist.cilium_bak",
                "/opt/cni/bin/cilium-cni", "/var/opt/k4all/bin/cilium"]
FILES = {"calico": CALICO_FILES, "cilium": CILIUM_FILES}
INTERFACES = {"calico": ["cali0a1b2c3d4e5", "vxlan.calico"],
              "cilium": ["cilium_host", "cilium_net", "cilium_vxlan",
                         "lxc4f5a6b7c8d9", "lxc_health"]}
AGENT = {"calico": {"k8s-app": "calico-node"}, "cilium": {"k8s-app": "cilium"}}


@functools.lru_cache(maxsize=None)
def table(function, cni):
    """A table of k4all-utils, as the host reads it."""
    out = subprocess.run(["bash", "-c", 'source "$1"; %s "$2"' % function, "bash",
                          UTILS, cni], capture_output=True, text=True, check=True)
    return tuple(out.stdout.split())


def ports_of(cni):
    return list(table("cni_firewalld_ports", cni))


def interfaces_of(cni):
    return list(table("cni_firewalld_interfaces", cni))


class Firewalld:
    """firewalld, as far as the tool may use it: it lists and it removes.
    Anything else (an add, a reload) is an error of the test."""

    def __init__(self, default_zone="public"):
        self.running = True
        self.default_zone = default_zone
        self.ports = {"permanent": {default_zone: []}, "runtime": {default_zone: []}}
        self.interfaces = {"permanent": {default_zone: ["ens18", "ovs-bridge"]},
                           "runtime": {default_zone: ["ens18", "ovs-bridge"]}}
        self.fail = None        # an argument that makes firewall-cmd fail once

    def open(self, ports=(), interfaces=(), zone=None, stores=("permanent", "runtime")):
        for store in stores:
            self.ports[store].setdefault(zone or self.default_zone, []).extend(ports)
            self.interfaces[store].setdefault(zone or self.default_zone,
                                              []).extend(interfaces)

    def open_cni(self, cni):
        """What k4all-cni-firewalld did for a CNI that ran here."""
        self.open(ports_of(cni), interfaces_of(cni))

    def cmd(self, args):
        if not self.running:
            return 252, "", "FirewallD is not running"
        args = list(args)
        if self.fail in args:
            self.fail = None
            return 1, "", "Error: COMMAND_FAILED"
        store = "runtime"
        if args[0] == "--permanent":
            store = "permanent"
            args.pop(0)
        zone = self.default_zone
        if args[0].startswith("--zone="):
            zone = args.pop(0)[len("--zone="):]
        (arg,) = args
        ports = self.ports[store].setdefault(zone, [])
        interfaces = self.interfaces[store].setdefault(zone, [])
        if arg == "--get-default-zone" and store == "runtime":
            return 0, self.default_zone + "\n", ""
        if arg == "--list-ports":
            return 0, " ".join(ports) + "\n", ""
        if arg == "--list-interfaces":
            return 0, " ".join(interfaces) + "\n", ""
        if arg.startswith("--remove-port="):
            ports.remove(arg.split("=", 1)[1])
            return 0, "success\n", ""
        if arg.startswith("--remove-interface="):
            interfaces.remove(arg.split("=", 1)[1])
            return 0, "success\n", ""
        raise AssertionError("unexpected firewall-cmd %s" % " ".join(args))


class FakeNode(cs.Host):
    """A k4all node: its files under a root, and a model of what the tool
    asks firewalld, CRI-O and systemd."""

    def __init__(self, tmp_path):
        super().__init__(str(tmp_path / "root"))
        self.uid = 0
        self.now = NOW
        self.firewalld = None        # None: not installed
        self.sandboxes = []          # the labels of each ready pod sandbox
        self.crictl_error = ""
        self.reboot_timer = False    # the transient timer of `reboot` waits
        self.systemd_run_error = ""
        self.handover_error = ""
        self.commands = []
        self.logged = []
        for path in ("/etc/cni/net.d/multus.d", "/opt/cni/bin",
                     "/usr/local/share/k4all-cni", "/usr/local/bin",
                     "/var/lib/k4all/upgrade", "/var/opt/k4all/bin",
                     "/etc/kubernetes/manifests", "/proc/sys/kernel/random"):
            os.makedirs(self.path(path))
        os.symlink(UTILS, self.path(cs.UTILS))
        self.boot(BOOT_1)
        # What is on every k4all node and is nobody's to remove.
        self.put("/usr/local/share/k4all-cni/100-crio-bridge.conflist", CRIO_BRIDGE)
        self.put("/etc/cni/net.d/110-crio-ipv4-bridge.conflist.disabled", CRIO_BRIDGE)
        self.put("/etc/cni/net.d/multus.d/multus.kubeconfig", "multus's own")
        self.put("/etc/kubernetes/manifests/kube-vip.yaml", "kube-vip")
        for plugin in ("bridge", "host-local", "loopback", "portmap", "tuning",
                       "flannel", "multus", "ovs"):
            self.put("/opt/cni/bin/" + plugin, plugin)
        self.put("/var/opt/k4all/bin/generate_join.sh", "a role script")
        for device in ("lo", "ens18", "ovs-bridge", "ovs-system"):
            self.device(device)

    # --- what the node has ------------------------------------------------
    def put(self, path, content="x"):
        full = self.path(path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(content if isinstance(content, str) else json.dumps(content, indent=2))

    def device(self, name):
        os.makedirs(self.path(cs.SYS_NET), exist_ok=True)
        self.put(os.path.join(cs.SYS_NET, name), "")

    def boot(self, boot_id):
        """A (new) boot: the devices and the running pods of a CNI are gone."""
        self.put(cs.BOOT_ID_FILE, boot_id + "\n")
        for name in self.listdir(cs.SYS_NET):
            if name not in ("lo", "ens18", "ovs-bridge", "ovs-system"):
                os.remove(self.path(os.path.join(cs.SYS_NET, name)))
        self.reboot_timer = False

    def calico(self, running=True):
        """Calico as it runs on a node; with running=False, only what its
        teardown in the cluster leaves there."""
        self.put("/etc/cni/net.d/10-calico.conflist", CALICO)
        self.put("/etc/cni/net.d/calico-kubeconfig", "a kubeconfig")
        self.put("/opt/cni/bin/calico", "binary")
        self.put("/opt/cni/bin/calico-ipam", "binary")
        self.put("/var/lib/calico/nodename", "node")
        self.put("/var/lib/calico/mtu", "1450")
        self.put("/var/log/calico/cni/cni.log", "log")
        for name in INTERFACES["calico"]:
            self.device(name)
        if running:
            self.sandboxes.append(AGENT["calico"])

    def cilium(self, running=True):
        self.put("/etc/cni/net.d/05-cilium.conflist", CILIUM)
        self.put("/etc/cni/net.d/100-crio-bridge.conflist.cilium_bak", CRIO_BRIDGE)
        self.put("/opt/cni/bin/cilium-cni", "binary")
        self.put("/var/opt/k4all/bin/cilium", "the CLI")
        for name in INTERFACES["cilium"]:
            self.device(name)
        if running:
            self.sandboxes.append(AGENT["cilium"])

    def has(self, cni, running=False):
        getattr(self, cni)(running=running)

    def upgrade_state(self, state):
        self.put(cs.UPGRADE_STATE_FILE, state)

    def tree(self):
        """Every path under the root with what it holds."""
        found = {}
        for base, dirs, files in os.walk(self.root):
            rel = "/" + os.path.relpath(base, self.root).replace(os.sep, "/")
            rel = "" if rel == "/." else rel
            for name in dirs:
                found[rel + "/" + name] = "<dir>"
            for name in files:
                full = os.path.join(base, name)
                if os.path.islink(full):
                    found[rel + "/" + name] = "-> " + os.readlink(full)
                else:
                    with open(full, encoding="utf-8") as fh:
                        found[rel + "/" + name] = fh.read()
        return found

    def state(self):
        if not os.path.exists(self.path(cs.STATE_FILE)):
            return None
        with open(self.path(cs.STATE_FILE), encoding="utf-8") as fh:
            return json.load(fh)

    # --- Host -------------------------------------------------------------
    def euid(self):
        return self.uid

    def utcnow(self):
        return self.now

    def log(self, text):
        self.logged.append(text)

    def run(self, argv, env=None, timeout=120):
        self.commands.append(list(argv))
        done = subprocess.CompletedProcess
        if argv[0] == "bash":
            # the tables and lend_crio_bridge_cni of k4all-utils, for real
            assert argv[1] == "-c" and argv[4] == self.path(cs.UTILS), argv
            return super().run(argv, env=env, timeout=timeout)
        if argv == ["systemctl", "is-active", "--quiet", "firewalld"]:
            if self.firewalld == "no systemctl":
                return done(argv, 127, "", "No such file or directory: 'systemctl'")
            return done(argv, 0 if self.firewalld and self.firewalld.running else 3,
                        "", "")
        if argv == ["systemctl", "is-active", "--quiet", cs.REBOOT_UNIT + ".timer"]:
            return done(argv, 0 if self.reboot_timer else 3, "", "")
        if argv == ["systemctl", "start", "--no-block", cs.HANDOVER_UNIT]:
            return done(argv, 1 if self.handover_error else 0, "", self.handover_error)
        if argv[0] == "firewall-cmd":
            assert isinstance(self.firewalld, Firewalld), "no firewalld to ask"
            code, out, err = self.firewalld.cmd(argv[1:])
            return done(argv, code, out, err)
        if argv[0] == "crictl":
            assert argv[1:4] == ["--runtime-endpoint", "unix:///run/crio/crio.sock",
                                 "--timeout=30s"], argv
            assert argv[4:7] == ["pods", "--state", "ready"], argv
            assert argv[7] == "--label" and argv[9:] == ["-q"], argv
            if self.crictl_error:
                return done(argv, 1, "", self.crictl_error)
            key, value = argv[8].split("=")
            ids = ["sandbox%d" % i for i, labels in enumerate(self.sandboxes)
                   if labels.get(key) == value]
            return done(argv, 0, "".join(i + "\n" for i in ids), "")
        if argv[0] == "systemd-run":
            if self.systemd_run_error:
                return done(argv, 1, "", self.systemd_run_error)
            self.reboot_timer = True
            return done(argv, 0, "", "")
        raise AssertionError("unexpected command: %s" % " ".join(argv))

    def ran(self, name):
        return [argv for argv in self.commands if argv[0] == name]


@pytest.fixture
def uplink(tmp_path, monkeypatch):
    """The node's default route, for lend_crio_bridge_cni: through ens18,
    whose MTU the test sets. Not that of the machine that runs the tests."""
    def mtu(value):
        fake = tmp_path / "fakes" / "ip"
        fake.parent.mkdir(exist_ok=True)
        fake.write_text('#!/bin/bash\ncase "$*" in\n'
                        '    "-4 route show default") echo "default via 192.0.2.1 dev ens18" ;;\n'
                        '    *"link show dev ens18") echo "2: ens18: <UP> mtu %d qdisc x" ;;\n'
                        'esac\n' % value)
        fake.chmod(0o755)
    mtu(1500)
    monkeypatch.setenv("PATH", "%s:%s" % (tmp_path / "fakes", os.environ["PATH"]))
    return mtu


@pytest.fixture
def node(tmp_path, uplink):
    return FakeNode(tmp_path)


def run(node, capsys, *argv):
    """(exit code, result): one verb on the node. The result is the one
    line the tool prints for whoever started it."""
    capsys.readouterr()
    code = cs.main(list(argv), host=node)
    out = capsys.readouterr()
    lines = out.out.splitlines()
    assert len(lines) == 1, "exactly one line on stdout: %r" % out.out
    assert lines[0].startswith("K4ALL-RESULT {"), lines[0]
    assert "Traceback" not in out.err
    result = json.loads(lines[0][len("K4ALL-RESULT "):])
    assert result["version"] == 1
    return code, result


def result_of(node, capsys, *argv):
    code, result = run(node, capsys, *argv)
    assert code == 0, result
    assert "error" not in result
    return result


def refusal_of(node, capsys, *argv):
    code, result = run(node, capsys, *argv)
    assert code == 1, result
    assert result["message"]
    return result


def gone(before, after):
    """The top paths that are in ``before`` and no longer in ``after``."""
    lost = sorted(set(before) - set(after))
    return [p for p in lost if not any(p.startswith(q + "/") for q in lost)]


def other(cni):
    return "cilium" if cni == "calico" else "calico"


# --- check ------------------------------------------------------------------

@pytest.mark.parametrize("cni", ["calico", "cilium"])
def test_check_on_a_fresh_node_names_its_cni_and_no_leftover(node, capsys, cni):
    node.has(cni, running=True)
    before = node.tree()
    assert result_of(node, capsys, "check") == {
        "version": 1, "cni": [cni], "leftovers": [], "bootID": BOOT_1,
        "firewalld": "off",
        "switch": {"id": "", "from": "", "cleaned": False, "rebooted": False}}
    assert node.tree() == before, "check changes nothing"


@pytest.mark.parametrize("cni", ["calico", "cilium"])
def test_check_with_firewalld_and_multus_on_has_no_leftover(node, capsys, cni):
    """The node of the lab's variant run: its CNI's ports are open and
    Multus delegates to it."""
    node.has(cni, running=True)
    node.put("/etc/cni/net.d/00-multus.conflist",
             multus_on(CALICO if cni == "calico" else CILIUM))
    node.firewalld = Firewalld()
    node.firewalld.open(["22/tcp", "6443/tcp", "30000-32767/tcp"])
    node.firewalld.open_cni(cni)
    before = (node.tree(), json.dumps(vars(node.firewalld), sort_keys=True))
    result = result_of(node, capsys, "check")
    assert (result["cni"], result["leftovers"], result["firewalld"]) == ([cni], [], "on")
    assert (node.tree(), json.dumps(vars(node.firewalld), sort_keys=True)) == before


@pytest.mark.parametrize("old", ["calico", "cilium"])
def test_check_lists_what_the_other_cni_left(node, capsys, old):
    """After today's switch (the lab's E2 and E3): the new CNI runs, and the
    old one's files, devices and firewalld entries are still there."""
    new = other(old)
    node.has(new, running=True)
    node.has(old)
    os.remove(node.path(FILES[old][0]))
    node.device("tunl0")
    node.firewalld = Firewalld()
    node.firewalld.open(["22/tcp"])
    node.firewalld.open_cni(old)
    node.firewalld.open_cni(new)
    result = result_of(node, capsys, "check")
    assert result["cni"] == [new]
    want = FILES[old][1:] + ["interface:" + name for name in INTERFACES[old]] \
        + ["firewalld-port:" + port for port in ports_of(old)] \
        + ["firewalld-interface:" + iface for iface in interfaces_of(old)]
    assert sorted(result["leftovers"]) == sorted(want)
    assert "interface:tunl0" not in result["leftovers"], "the kernel's own device"


def test_check_names_both_cnis_on_a_mixed_node(node, capsys):
    node.has("calico")
    node.has("cilium", running=True)
    result = result_of(node, capsys, "check")
    assert result["cni"] == ["calico", "cilium"]
    assert result["leftovers"] == []


def test_multus_and_the_lent_bridge_are_not_a_cni(node, capsys):
    """Multus's copy names Calico, and Calico's own configuration is gone:
    the copy is a leftover, not a CNI. CRI-O's bridge is nobody's CNI."""
    node.put("/etc/cni/net.d/00-multus.conflist", multus_on(CALICO))
    node.put("/etc/cni/net.d/100-crio-bridge.conflist", CRIO_BRIDGE)
    result = result_of(node, capsys, "check")
    assert result["cni"] == []
    assert result["leftovers"] == ["/etc/cni/net.d/00-multus.conflist"]


def test_check_names_a_cni_it_does_not_clean(node, capsys):
    node.put("/etc/cni/net.d/10-flannel.conflist", FLANNEL)
    assert result_of(node, capsys, "check")["cni"] == ["flannel"]


def test_check_sees_the_file_an_orphan_agent_wrote_again(node, capsys):
    """The lab's trap: a calico-node that nobody removed writes its
    configuration again 13 s after the boot. The second fence."""
    node.has("calico")
    result_of(node, capsys, "clean", "--from", "calico", "--id", ID)
    assert result_of(node, capsys, "check") == {
        "version": 1, "cni": [],
        "leftovers": ["interface:" + name for name in INTERFACES["calico"]],
        "bootID": BOOT_1, "firewalld": "off",
        "switch": {"id": ID, "from": "calico", "cleaned": True, "rebooted": False}}
    node.boot(BOOT_2)
    result = result_of(node, capsys, "check")
    assert (result["cni"], result["leftovers"]) == ([], [])
    assert result["switch"] == {"id": ID, "from": "calico", "cleaned": True,
                                "rebooted": True}
    node.put("/etc/cni/net.d/10-calico.conflist", CALICO)
    node.put("/etc/cni/net.d/calico-kubeconfig", "a kubeconfig")
    result = result_of(node, capsys, "check")
    assert result["cni"] == ["calico"]
    assert result["switch"]["rebooted"] is True


# --- clean ------------------------------------------------------------------

@pytest.mark.parametrize("cni", ["calico", "cilium"])
def test_clean_removes_the_old_cni_and_nothing_else(node, capsys, cni):
    node.has(cni)
    before = node.tree()
    result = result_of(node, capsys, "clean", "--from", cni, "--id", ID)
    assert result == {"version": 1, "id": ID, "from": cni, "cleaned": True,
                      "removed": sorted(FILES[cni][:2]) + FILES[cni][2:],
                      "firewalld": "off", "bootID": BOOT_1, "rebooted": False}
    after = node.tree()
    assert gone(before, after) == sorted(FILES[cni])
    assert sorted(set(after) - set(before)) == [cs.STATE_FILE]
    assert {p: after[p] for p in before if p in after} \
        == {p: before[p] for p in before if p in after}, "nothing else changed"
    assert node.state() == {"id": ID, "from": cni, "bootID": BOOT_1,
                            "cleanedAt": "2027-01-10T21:00:00Z"}
    # no reboot, no device deleted: the reboot removes them
    assert not node.ran("systemd-run") and not node.ran("ip")
    assert [n for n in node.listdir(cs.SYS_NET) if n in INTERFACES[cni]] \
        == sorted(INTERFACES[cni])


@pytest.mark.parametrize("cni", ["calico", "cilium"])
def test_clean_leaves_the_other_cni_alone(node, capsys, cni):
    """A node that was away during a switch: the new CNI's agent runs, the
    old CNI's files are still there (and Cilium's would stay first)."""
    new = other(cni)
    node.has(cni)
    node.has(new, running=True)
    node.firewalld = Firewalld()
    node.firewalld.open_cni(cni)
    node.firewalld.open_cni(new)
    before = node.tree()
    result_of(node, capsys, "clean", "--from", cni, "--id", ID)
    assert gone(before, node.tree()) == sorted(FILES[cni])
    for store in ("permanent", "runtime"):
        assert node.firewalld.ports[store]["public"] == ports_of(new)
        assert node.firewalld.interfaces[store]["public"] \
            == ["ens18", "ovs-bridge"] + interfaces_of(new)
    assert result_of(node, capsys, "check")["cni"] == [new]


@pytest.mark.parametrize("cni", ["calico", "cilium"])
def test_clean_closes_the_old_cni_in_firewalld(node, capsys, cni):
    """k4all-cni-firewalld only adds: the lab saw Calico's 5 ports and 6
    interface names stay open on Cilium, runtime and permanent."""
    node.has(cni)
    node.firewalld = Firewalld()
    kept = ["22/tcp", "6443/tcp", "10250/tcp", "30000-32767/tcp"]
    node.firewalld.open(kept)
    node.firewalld.open_cni(cni)
    result = result_of(node, capsys, "clean", "--from", cni, "--id", ID)
    assert result["firewalld"] == "closed"
    assert result["removed"] == sorted(FILES[cni][:2]) + FILES[cni][2:] \
        + ["firewalld-port:" + port for port in ports_of(cni)] \
        + ["firewalld-interface:" + iface for iface in interfaces_of(cni)]
    for store in ("permanent", "runtime"):
        assert node.firewalld.ports[store] == {"public": kept}
        assert node.firewalld.interfaces[store] == {"public": ["ens18", "ovs-bridge"]}
    assert result_of(node, capsys, "check")["leftovers"] \
        == ["interface:" + name for name in INTERFACES[cni]]


def test_clean_closes_only_what_k4all_opened(node, capsys):
    """A range an admin opened that holds a port of the CNI, and an
    interface the admin put in another zone, stay. An entry in one store
    only goes from that store."""
    node.has("calico")
    node.firewalld = Firewalld()
    node.firewalld.open(["4000-5000/udp", "179/tcp"])
    node.firewalld.open(["5473/tcp"], ["vxlan.calico"], stores=("runtime",))
    node.firewalld.open([], ["cali+"], zone="trusted")
    result = result_of(node, capsys, "clean", "--from", "calico", "--id", ID)
    assert result["removed"][-3:] == ["firewalld-port:179/tcp", "firewalld-port:5473/tcp",
                                      "firewalld-interface:vxlan.calico"]
    for store in ("permanent", "runtime"):
        assert node.firewalld.ports[store]["public"] == ["4000-5000/udp"]
        assert node.firewalld.interfaces[store]["public"] == ["ens18", "ovs-bridge"]
        assert node.firewalld.interfaces[store]["trusted"] == ["cali+"]


def test_clean_keeps_open_what_a_cni_that_stays_needs(node, capsys):
    """Cilium and Flannel share 8472/udp in the host's tables."""
    assert "8472/udp" in ports_of("cilium") and "8472/udp" in ports_of("flannel")
    node.has("cilium")
    node.put("/etc/cni/net.d/10-flannel.conflist", FLANNEL)
    node.firewalld = Firewalld()
    node.firewalld.open_cni("cilium")
    result = result_of(node, capsys, "clean", "--from", "cilium", "--id", ID)
    assert "firewalld-port:8472/udp" not in result["removed"]
    assert node.firewalld.ports["runtime"]["public"] == ["8472/udp"]
    assert os.path.exists(node.path("/etc/cni/net.d/10-flannel.conflist"))


@pytest.mark.parametrize("state", ["off", "not installed", "no systemctl"])
def test_clean_without_firewalld(node, capsys, state):
    node.has("calico")
    if state == "off":
        node.firewalld = Firewalld()
        node.firewalld.running = False
        node.firewalld.open_cni("calico")
    elif state == "no systemctl":
        node.firewalld = "no systemctl"
    result = result_of(node, capsys, "clean", "--from", "calico", "--id", ID)
    assert result["firewalld"] == "off"
    assert not node.ran("firewall-cmd")
    assert not [r for r in result["removed"] if r.startswith("firewalld")]


def test_the_firewalld_tables_are_the_hosts_own(node, capsys):
    """One source of truth: a port that k4all-utils gains is closed, with no
    change here."""
    os.remove(node.path(cs.UTILS))
    with open(UTILS, encoding="utf-8") as fh:
        text = fh.read()
    assert "calico  179/tcp    BGP\n" in text
    node.put(cs.UTILS, text.replace("calico  179/tcp    BGP\n",
                                    "calico  179/tcp    BGP\ncalico  9999/tcp   new\n"))
    node.has("calico")
    node.firewalld = Firewalld()
    node.firewalld.open(["9999/tcp", "22/tcp"])
    result = result_of(node, capsys, "clean", "--from", "calico", "--id", ID)
    assert "firewalld-port:9999/tcp" in result["removed"]
    assert node.firewalld.ports["permanent"]["public"] == ["22/tcp"]


def test_the_tool_holds_no_copy_of_the_tables():
    with open(TOOL, encoding="utf-8") as fh:
        source = fh.read()
    for cni in ("calico", "cilium"):
        for port in ports_of(cni):
            assert port not in source and port.split("/")[0] not in source, port
        for iface in interfaces_of(cni):
            if iface not in cs.KERNEL_DEVICES:
                assert '"%s"' % iface not in source, iface


def test_clean_stops_before_it_removes_when_the_tables_cannot_be_read(node, capsys):
    os.remove(node.path(cs.UTILS))
    node.has("calico")
    node.firewalld = Firewalld()
    node.firewalld.open_cni("calico")
    before = node.tree()
    result = refusal_of(node, capsys, "clean", "--from", "calico", "--id", ID)
    assert result["error"] == "Failed" and "k4all-utils" in result["message"]
    assert node.tree() == before
    # without firewalld nothing is read from there
    node.firewalld = None
    assert result_of(node, capsys, "clean", "--from", "calico", "--id", ID)["cleaned"]


def test_a_firewalld_that_fails_is_a_refusal_and_a_second_run_ends_it(node, capsys):
    node.has("calico")
    node.firewalld = Firewalld()
    node.firewalld.open_cni("calico")
    node.firewalld.fail = "--remove-port=5473/tcp"
    result = refusal_of(node, capsys, "clean", "--from", "calico", "--id", ID)
    assert result["error"] == "Failed" and "5473/tcp" in result["message"]
    assert node.state() is None, "not cleaned yet"
    result = result_of(node, capsys, "clean", "--from", "calico", "--id", ID)
    assert result["cleaned"] and result["firewalld"] == "closed"
    assert node.firewalld.ports == {"permanent": {"public": []}, "runtime": {"public": []}}
    assert node.state()["id"] == ID


def test_clean_removes_multus_copy_of_the_old_cni_only(node, capsys):
    """Multus writes its configuration from the cluster's CNI when its pod
    starts: the copy that names the old CNI goes, so that Multus writes it
    again. Multus's own files stay."""
    node.has("calico")
    node.put("/etc/cni/net.d/00-multus.conflist", multus_on(CALICO))
    before = node.tree()
    result = result_of(node, capsys, "clean", "--from", "calico", "--id", ID)
    assert "/etc/cni/net.d/00-multus.conflist" in result["removed"]
    assert gone(before, node.tree()) == sorted(
        CALICO_FILES + ["/etc/cni/net.d/00-multus.conflist"])
    assert os.path.exists(node.path("/etc/cni/net.d/multus.d/multus.kubeconfig"))
    assert os.path.exists(node.path("/opt/cni/bin/multus"))
    # After the reboot Multus took CRI-O's lent bridge: not the old CNI's.
    node.boot(BOOT_2)
    node.put("/etc/cni/net.d/00-multus.conflist", multus_on(CRIO_BRIDGE))
    result = result_of(node, capsys, "clean", "--from", "calico", "--id", ID)
    assert result["removed"] == [] and result["rebooted"] is True
    assert os.path.exists(node.path("/etc/cni/net.d/00-multus.conflist"))


@pytest.mark.parametrize("cni", ["calico", "cilium"])
def test_a_second_clean_changes_nothing(node, capsys, cni):
    node.has(cni)
    first = result_of(node, capsys, "clean", "--from", cni, "--id", ID)
    after = node.tree()
    node.now = NOW + datetime.timedelta(minutes=3)
    second = result_of(node, capsys, "clean", "--from", cni, "--id", ID)
    assert second == dict(first, removed=[])
    assert node.tree() == after, "the state file keeps its time"
    # and after the reboot: still the same clean, and it says so
    node.boot(BOOT_2)
    third = result_of(node, capsys, "clean", "--from", cni, "--id", ID)
    assert third == dict(first, removed=[], rebooted=True)
    assert node.tree()[cs.STATE_FILE] == after[cs.STATE_FILE]


def test_a_clean_that_removes_again_asks_for_a_new_reboot(node, capsys):
    """Something wrote the old CNI's configuration again after the reboot:
    pods may have started on it, so the node reboots once more."""
    node.has("calico")
    result_of(node, capsys, "clean", "--from", "calico", "--id", ID)
    node.boot(BOOT_2)
    node.put("/etc/cni/net.d/10-calico.conflist", CALICO)
    node.now = NOW + datetime.timedelta(minutes=5)
    result = result_of(node, capsys, "clean", "--from", "calico", "--id", ID)
    assert result["removed"] == ["/etc/cni/net.d/10-calico.conflist"]
    assert (result["bootID"], result["rebooted"]) == (BOOT_2, False)
    assert node.state() == {"id": ID, "from": "calico", "bootID": BOOT_2,
                            "cleanedAt": "2027-01-10T21:05:00Z"}


@pytest.mark.parametrize("cni", ["calico", "cilium"])
def test_clean_on_a_node_that_never_had_that_cni(node, capsys, cni):
    """A node with no CNI at all (it joined and waits for one)."""
    before = node.tree()
    result = result_of(node, capsys, "clean", "--from", cni, "--id", ID)
    assert (result["cleaned"], result["removed"]) == (True, [])
    assert gone(before, node.tree()) == []
    assert node.state()["from"] == cni


def test_a_new_switch_replaces_the_note_of_the_last_one(node, capsys):
    """The way back is a second switch, with its own id."""
    node.has("calico")
    result_of(node, capsys, "clean", "--from", "calico", "--id", ID)
    node.boot(BOOT_2)
    node.has("cilium")
    result = result_of(node, capsys, "clean", "--from", "cilium", "--id", "9f8e7d6c")
    assert (result["id"], result["bootID"], result["rebooted"]) == ("9f8e7d6c", BOOT_2, False)
    assert node.state()["id"] == "9f8e7d6c" and node.state()["from"] == "cilium"


def test_a_note_that_cannot_be_read_is_no_clean(node, capsys):
    node.has("calico")
    node.put(cs.STATE_FILE, "{ half a fi")
    assert result_of(node, capsys, "check")["switch"]["cleaned"] is False
    assert refusal_of(node, capsys, "reboot", "--id", ID)["error"] == "NotCleaned"
    assert result_of(node, capsys, "clean", "--from", "calico", "--id", ID)["cleaned"]
    assert node.state()["id"] == ID


@pytest.mark.parametrize("cni", ["calico", "cilium"])
def test_clean_refuses_while_the_old_cni_still_runs(node, capsys, cni):
    """The operator removes the CNI from the cluster first. Its agent would
    write the configuration again: an error to report, nothing to force."""
    node.has(cni, running=True)
    before = node.tree()
    result = refusal_of(node, capsys, "clean", "--from", cni, "--id", ID)
    assert result["error"] == "CNIRunning" and result["id"] == ID
    assert cni in result["message"] and "first" in result["message"]
    assert node.tree() == before and node.state() is None
    # the other CNI's agent is not this one's
    node.sandboxes = [AGENT[other(cni)], {"k8s-app": "kube-proxy"}]
    assert result_of(node, capsys, "clean", "--from", cni, "--id", ID)["cleaned"]


def test_clean_refuses_when_crio_cannot_say_which_pods_run(node, capsys):
    node.has("calico")
    node.crictl_error = "connect: no such file or directory"
    before = node.tree()
    result = refusal_of(node, capsys, "clean", "--from", "calico", "--id", ID)
    assert result["error"] == "PodsUnknown" and "crio" in result["message"]
    assert node.tree() == before


@pytest.mark.parametrize("cni", ["calico", "cilium"])
def test_clean_refuses_a_from_that_is_not_the_cni_found(node, capsys, cni):
    node.has(other(cni), running=True)
    before = node.tree()
    result = refusal_of(node, capsys, "clean", "--from", cni, "--id", ID)
    assert result["error"] == "WrongCNI"
    assert other(cni) in result["message"]
    assert node.tree() == before


def test_a_clean_run_again_after_the_new_cni_came_finds_nothing(node, capsys):
    """An operator that lost its status goes on from the removal of the old
    CNI, and every act from there is safe to repeat: the clean of a node
    that already has the new CNI is not a refusal, and asks for no reboot."""
    node.has("calico")
    result_of(node, capsys, "clean", "--from", "calico", "--id", ID)
    node.boot(BOOT_2)
    node.has("cilium", running=True)
    before = node.tree()
    result = result_of(node, capsys, "clean", "--from", "calico", "--id", ID)
    assert (result["removed"], result["bootID"], result["rebooted"]) == ([], BOOT_1, True)
    assert node.tree() == before


def test_clean_refuses_an_id_that_is_another_cnis_switch_here(node, capsys):
    node.has("calico")
    result_of(node, capsys, "clean", "--from", "calico", "--id", ID)
    before = node.tree()
    result = refusal_of(node, capsys, "clean", "--from", "cilium", "--id", ID)
    assert result["error"] == "WrongID"
    assert node.tree() == before


HOP = {"from": "v2.8.0", "to": "v2.8.1", "kind": "patch"}


@pytest.mark.parametrize("state,word", [
    # a hop that changed the node: staged, draining, between its reboot and
    # its commit, rolling back
    ({"phase": "STAGE", "hop": HOP, "pending": []}, "phase STAGE"),
    ({"phase": "DRAIN", "hop": HOP, "pending": []}, "phase DRAIN"),
    ({"phase": "REBOOT", "hop": HOP, "pending": []}, "phase REBOOT"),
    ({"phase": "ROLLBACK_REBOOT", "hop": HOP, "pending": []}, "ROLLBACK_REBOOT"),
    # a hop on hold, wherever it stopped
    ({"phase": "PREFLIGHT", "hop": HOP, "pending": [],
      "hold": {"reason": "a PodDisruptionBudget"}}, "on hold"),
    # a cluster patch sync that is being applied (k4all#300)
    ({"phase": "DONE", "hop": None, "pending": [],
      "clusterSync": {"release": "v2.8.1", "phase": "SYNC"}}, "cluster patch"),
    # a state file nobody can read: nobody can tell
    ("{ half", "cannot be read"),
    ([1], "cannot be read"),
])
def test_clean_and_reboot_refuse_while_k4all_upgrade_is_in_work(node, capsys, state, word):
    node.has("calico")
    result_of(node, capsys, "clean", "--from", "calico", "--id", ID)
    node.has("calico")
    node.upgrade_state(state)
    before = node.tree()
    for argv in (["clean", "--from", "calico", "--id", ID], ["reboot", "--id", ID]):
        result = refusal_of(node, capsys, *argv)
        assert result["error"] == "UpgradeInWork", result
        assert word in result["message"], result["message"]
    assert node.tree() == before and not node.ran("systemd-run")
    # check and done still answer
    assert result_of(node, capsys, "check")["cni"] == ["calico"]
    assert result_of(node, capsys, "done", "--id", ID)["done"] is True


@pytest.mark.parametrize("state", [
    None,
    {"phase": "DONE", "hop": None, "pending": [], "hold": None},
    {"phase": "IDLE", "hop": None, "pending": [], "abandoned": {"to": "v2.8.1"}},
    # A hop that has not started waits for the CNI switch itself (the mark
    # on the Nodes): if it held the clean, the two would wait for ever.
    {"phase": "PREFLIGHT", "hop": HOP, "pending": [],
     "waiting": "a CNI switch is in work (node n1)"},
    {"phase": "IDLE", "hop": None, "pending": [{"version": "v2.8.1"}]},
    {"phase": "DONE", "hop": None, "pending": [],
     "clusterSync": {"release": "v2.8.1", "phase": "PREFLIGHT",
                     "waiting": "a CNI switch is in work (node n1)"}},
    {"phase": "DONE", "hop": None, "pending": [],
     "clusterSync": {"release": "v2.8.1", "phase": "DONE"}},
])
def test_an_upgrade_that_has_not_started_does_not_hold_the_switch(node, capsys, state):
    node.has("calico")
    if state is not None:
        node.upgrade_state(state)
    assert result_of(node, capsys, "clean", "--from", "calico", "--id", ID)["cleaned"]
    assert result_of(node, capsys, "reboot", "--id", ID)["rebooting"] is True


@pytest.mark.parametrize("argv,error,code", [
    (["clean", "--from", "calico"], "BadID", 1),
    (["clean", "--from", "calico", "--id", ""], "BadID", 1),
    (["clean", "--from", "calico", "--id", "a b; reboot"], "BadID", 1),
    (["reboot"], "BadID", 1),
    (["done"], "BadID", 1),
    (["clean", "--id", ID], "Usage", 2),
    (["clean", "--from", "flannel", "--id", ID], "Usage", 2),
    (["clean", "--from", "calico", "--id", ID, "--force"], "Usage", 2),
    (["wipe"], "Usage", 2),
    ([], "Usage", 2),
])
def test_a_wrong_command_line_is_a_result_too(node, capsys, argv, error, code):
    node.has("calico")
    before = node.tree()
    got, result = run(node, capsys, *argv)
    assert (got, result["error"]) == (code, error), result
    assert result["message"]
    assert node.tree() == before and node.commands == []


@pytest.mark.parametrize("argv", [
    ["check"], ["clean", "--from", "calico", "--id", ID],
    ["reboot", "--id", ID], ["done", "--id", ID]])
def test_every_verb_refuses_without_root(node, capsys, argv):
    node.has("calico")
    node.put(cs.STATE_FILE, {"id": ID, "from": "calico", "bootID": BOOT_1,
                             "cleanedAt": "2027-01-10T21:00:00Z"})
    node.uid = 1000
    before = node.tree()
    result = refusal_of(node, capsys, *argv)
    assert result["error"] == "NotRoot" and "sudo" in result["message"]
    assert node.tree() == before and node.commands == []


def test_what_goes_wrong_unseen_is_a_result_not_a_traceback(node, capsys, monkeypatch):
    node.has("calico")

    def broken(path):
        raise PermissionError(13, "Permission denied", path)
    monkeypatch.setattr(node, "remove", broken)
    result = refusal_of(node, capsys, "clean", "--from", "calico", "--id", ID)
    assert result["error"] == "Failed" and "Permission denied" in result["message"]
    assert result["id"] == ID
    assert node.state() is None


# --- clean --lend-bridge ------------------------------------------------------

def test_clean_never_lends_the_bridge_by_itself(node, capsys):
    """The design: a cleaned node has no CNI until the new one comes."""
    node.has("calico")
    node.put(cs.ADMIN_KUBECONFIG, "admin")
    result = result_of(node, capsys, "clean", "--from", "calico", "--id", ID)
    assert "bridge" not in result
    assert not os.path.exists(node.path("/etc/cni/net.d/100-crio-bridge.conflist"))
    assert not os.path.exists(node.path(cs.CRIO_BRIDGE_MARKER))


def test_lend_bridge_does_what_a_new_bootstrap_node_does(node, capsys):
    """The way the lab saw work on one node: the host's own
    lend_crio_bridge_cni writes the config and the handover's marker."""
    node.has("cilium")
    node.put(cs.ADMIN_KUBECONFIG, "admin")
    result = result_of(node, capsys, "clean", "--from", "cilium", "--id", ID,
                       "--lend-bridge")
    assert result["bridge"] == "lent"
    with open(node.path("/etc/cni/net.d/100-crio-bridge.conflist"), encoding="utf-8") as fh:
        assert json.load(fh) == CRIO_BRIDGE
    assert os.path.exists(node.path(cs.CRIO_BRIDGE_MARKER))
    # the handover waits for the new CNI from now on; a reboot starts it again
    assert ["systemctl", "start", "--no-block",
            "k4all-crio-bridge-handover.service"] in node.commands
    assert not os.path.exists(node.path("/etc/cni/net.d/100-crio-bridge.conflist.cilium_bak"))
    assert result_of(node, capsys, "check")["cni"] == []
    assert result_of(node, capsys, "clean", "--from", "cilium", "--id", ID,
                     "--lend-bridge")["removed"] == []


def test_the_bridge_a_switch_lends_has_the_mtu_of_the_network(node, uplink, capsys):
    node.has("cilium")
    node.put(cs.ADMIN_KUBECONFIG, "admin")
    uplink(1280)
    result = result_of(node, capsys, "clean", "--from", "cilium", "--id", ID,
                       "--lend-bridge")
    assert result["bridge"] == "lent"
    with open(node.path("/etc/cni/net.d/100-crio-bridge.conflist"), encoding="utf-8") as fh:
        assert json.load(fh)["plugins"] == [dict(CRIO_BRIDGE["plugins"][0], mtu=1280)]


def test_a_bridge_nobody_would_take_back_is_not_a_clean(node, capsys):
    node.has("calico")
    node.put(cs.ADMIN_KUBECONFIG, "admin")
    node.handover_error = "Unit k4all-crio-bridge-handover.service not found."
    result = refusal_of(node, capsys, "clean", "--from", "calico", "--id", ID,
                        "--lend-bridge")
    assert result["error"] == "Failed" and "handover" in result["message"]
    assert node.state() is None
    node.handover_error = ""
    result = result_of(node, capsys, "clean", "--from", "calico", "--id", ID,
                       "--lend-bridge")
    assert (result["bridge"], result["cleaned"]) == ("lent", True)


def test_a_cni_that_stays_needs_no_bridge(node, capsys):
    node.has("calico")
    node.has("cilium", running=True)
    node.put(cs.ADMIN_KUBECONFIG, "admin")
    result = result_of(node, capsys, "clean", "--from", "calico", "--id", ID,
                       "--lend-bridge")
    assert result["bridge"] == "kept"
    assert not os.path.exists(node.path(cs.CRIO_BRIDGE_MARKER))
    assert not node.ran("systemctl")[1:], "the handover is not started"


def test_lend_bridge_refuses_where_nothing_takes_the_bridge_back(node, capsys):
    """The handover unit runs only where the admin kubeconfig is: never on
    a worker."""
    node.has("calico")
    before = node.tree()
    result = refusal_of(node, capsys, "clean", "--from", "calico", "--id", ID,
                        "--lend-bridge")
    assert result["error"] == "BridgeRefused"
    assert node.tree() == before


# --- reboot -----------------------------------------------------------------

def test_reboot_asks_systemd_for_a_reboot_ten_seconds_later(node, capsys):
    node.has("calico")
    result_of(node, capsys, "clean", "--from", "calico", "--id", ID)
    assert result_of(node, capsys, "reboot", "--id", ID) == {
        "version": 1, "id": ID, "rebooting": True, "rebooted": False, "bootID": BOOT_1}
    (argv,) = node.ran("systemd-run")
    assert "--on-active=10" in argv and argv[-2:] == ["systemctl", "reboot"]
    assert argv[argv.index("--unit") + 1] == "k4all-cni-switch-reboot"
    # asked again before the 10 s are over: the same answer, one reboot
    assert result_of(node, capsys, "reboot", "--id", ID)["rebooting"] is True
    assert len(node.ran("systemd-run")) == 1


def test_reboot_does_nothing_on_a_node_that_booted_since_the_clean(node, capsys):
    node.has("calico")
    result_of(node, capsys, "clean", "--from", "calico", "--id", ID)
    node.boot(BOOT_2)
    # also with an upgrade in work: there is nothing to refuse
    node.upgrade_state({"phase": "STAGE", "hop": HOP, "pending": []})
    node.commands.clear()
    assert result_of(node, capsys, "reboot", "--id", ID) == {
        "version": 1, "id": ID, "rebooting": False, "rebooted": True, "bootID": BOOT_2}
    assert not node.ran("systemd-run") and not node.ran("systemctl")


def test_reboot_only_follows_a_clean_with_the_same_id(node, capsys):
    node.has("calico")
    result = refusal_of(node, capsys, "reboot", "--id", ID)
    assert result["error"] == "NotCleaned" and "clean" in result["message"]
    result_of(node, capsys, "clean", "--from", "calico", "--id", ID)
    result = refusal_of(node, capsys, "reboot", "--id", "9f8e7d6c")
    assert result["error"] == "WrongID" and ID in result["message"]
    assert not node.ran("systemd-run")


def test_a_reboot_systemd_refuses_is_a_refusal(node, capsys):
    node.has("calico")
    result_of(node, capsys, "clean", "--from", "calico", "--id", ID)
    node.systemd_run_error = "Failed to start transient timer unit: Access denied"
    result = refusal_of(node, capsys, "reboot", "--id", ID)
    assert result["error"] == "Failed" and "Access denied" in result["message"]


# --- done -------------------------------------------------------------------

def test_done_removes_the_note(node, capsys):
    node.has("calico")
    result_of(node, capsys, "clean", "--from", "calico", "--id", ID)
    node.boot(BOOT_2)
    before = node.tree()
    assert result_of(node, capsys, "done", "--id", ID) == {
        "version": 1, "id": ID, "done": True}
    assert gone(before, node.tree()) == [cs.STATE_FILE]
    assert result_of(node, capsys, "check")["switch"] == {
        "id": "", "from": "", "cleaned": False, "rebooted": False}
    # again, and on a node that was never cleaned: done all the same
    assert result_of(node, capsys, "done", "--id", ID)["done"] is True


def test_done_keeps_the_note_of_another_switch(node, capsys):
    node.has("calico")
    result_of(node, capsys, "clean", "--from", "calico", "--id", ID)
    result = refusal_of(node, capsys, "done", "--id", "9f8e7d6c")
    assert result["error"] == "WrongID"
    assert node.state()["id"] == ID


# --- the whole step, as the operator runs it ----------------------------------

@pytest.mark.parametrize("old", ["calico", "cilium"])
def test_a_switch_on_one_node_from_check_to_done(node, capsys, old):
    new = other(old)
    node.has(old, running=True)
    node.firewalld = Firewalld()
    node.firewalld.open_cni(old)
    assert result_of(node, capsys, "check")["cni"] == [old]
    # the operator removed the old CNI from the cluster: its agent is gone
    node.sandboxes = []
    cleaned = result_of(node, capsys, "clean", "--from", old, "--id", ID)
    assert result_of(node, capsys, "reboot", "--id", ID)["rebooting"] is True
    node.boot(BOOT_2)
    after = result_of(node, capsys, "check")
    assert after["bootID"] != cleaned["bootID"]
    assert (after["cni"], after["leftovers"]) == ([], [])
    assert after["switch"] == {"id": ID, "from": old, "cleaned": True, "rebooted": True}
    assert result_of(node, capsys, "reboot", "--id", ID)["rebooted"] is True
    # the new CNI comes, and k4all-cni-firewalld opens its ports
    node.has(new, running=True)
    node.firewalld.open_cni(new)
    result_of(node, capsys, "done", "--id", ID)
    assert result_of(node, capsys, "check") == {
        "version": 1, "cni": [new], "leftovers": [], "bootID": BOOT_2,
        "firewalld": "on",
        "switch": {"id": "", "from": "", "cleaned": False, "rebooted": False}}


# --- the script itself --------------------------------------------------------

def script(*argv):
    return subprocess.run([sys.executable, TOOL, *argv], capture_output=True,
                          text=True, check=False)


def test_the_script_is_executable_and_has_no_dependency():
    assert os.access(TOOL, os.X_OK)
    with open(TOOL, encoding="utf-8") as fh:
        assert fh.readline() == "#!/usr/bin/env python3\n"
    proc = script("--help")
    assert proc.returncode == 0 and "clean" in proc.stdout


def test_the_script_answers_a_wrong_verb_with_one_result_line():
    proc = script("wipe")
    assert proc.returncode == 2
    (line,) = proc.stdout.splitlines()
    assert json.loads(line[len("K4ALL-RESULT "):])["error"] == "Usage"
    assert "Traceback" not in proc.stderr


def test_the_script_checks_a_root_as_the_node_runs_it(tmp_path):
    """The real Host, on the fake root. Without root it refuses; as root
    (a container) it answers. `check` runs nothing that changes a machine."""
    node = FakeNode(tmp_path)
    node.has("calico", running=True)
    proc = script("--root", node.root, "check")
    (line,) = proc.stdout.splitlines()
    result = json.loads(line[len("K4ALL-RESULT "):])
    assert "Traceback" not in proc.stderr
    if os.geteuid() != 0:
        assert (proc.returncode, result["error"]) == (1, "NotRoot")
        return
    assert proc.returncode == 0, proc.stderr
    assert result["cni"] == ["calico"]
    assert [x for x in result["leftovers"] if not x.startswith("firewalld")] == []
    assert shutil.which("bash")
