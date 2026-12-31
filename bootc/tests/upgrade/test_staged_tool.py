"""The tool of the release that a node enters does the work on Kubernetes
before the reboot (k4all#545, ADR-0030).

The tool of the release that the node leaves asks the one in the staged image
whether it can, starts it, and waits. When it cannot, the old one does the work
itself; when it fails, the hop is on HOLD. The last tests run both for real, as
two processes, with the oldest Python that a release of the graph has.
"""

import ast
import contextlib
import hashlib
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import types

import pytest
import yaml

from conftest import (HANG, REPO, TOOL, FakeHost, Proc, index_digest, ku, manifest_digest, publish_graph,
                      release, run_cli, wait_until, write_graph)
from test_graph import shipped_tool
from test_shipped_tools import published_tags, tool_of

# The first release whose tool hands over (ADR-0004 names it too).
FIRST_THAT_HANDS_OVER = "v2.8.7"
STREAM = [
    release("v2.8.7", "patch", "v2.8.0", "1.36.8", "1.36", 45),
    release("v2.8.8", "patch", "v2.8.7", "1.36.9", "1.36", 45),
]
NEW = "the k4all-upgrade of v2.8.8, before the reboot: "
OWN_FAULT = "the fault of the release that the node leaves"


def state(host):
    return ku.load_state(host)


def upgrades(host):
    """The verbs of every `kubeadm upgrade`, in order."""
    return [c[2] for c in host.calls if c[1:2] == ["upgrade"] and "kubeadm" in c[0]]


def handed_over(host):
    return [c for c in host.calls if ku.KUBERNETES_WORK in c]


def status(host):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        run_cli(host, "status")
    return out.getvalue()


def finish(host):
    for _ in range(10):
        st = state(host)
        if st["phase"] == "DONE" or st.get("hold"):
            return st
        run_cli(host, "resume")
    raise AssertionError("upgrade did not settle")


@pytest.fixture
def node(make_host):
    """A node on v2.8.7. v2.8.8 has another Kubernetes."""
    def make(role="bootstrap", nodes=1, **kwargs):
        host = make_host(version="v2.8.7", kubernetes="1.36.8", role=role, nodes=nodes, **kwargs)
        write_graph(host, STREAM)
        return host
    return make


@pytest.fixture
def faulty_own_tool(monkeypatch):
    """The work on Kubernetes fails in the tool that the node leaves. The one
    in the staged image is another program, so it is not touched."""
    real = ku.Upgrader.kubernetes_work

    def work(self, st, current):
        if not getattr(self.host, "in_the_new_tool", False):
            raise ku.UpgradeError(OWN_FAULT)
        return real(self, st, current)
    monkeypatch.setattr(ku.Upgrader, "kubernetes_work", work)


def staged(work=None, capabilities=None):
    """The tool of a staged image: today's, with its ``work`` on Kubernetes or
    its ``capabilities`` replaced."""
    def main(argv, host):
        if argv[-1:] == ["capabilities"] and capabilities is not None:
            print(capabilities)
            return 0
        if work and ku.KUBERNETES_WORK in argv:
            return work(host)
        host.in_the_new_tool = True
        try:
            return ku.main(argv, host=host)
        finally:
            host.in_the_new_tool = False
    return types.SimpleNamespace(main=main)


def answers(host, code=0, **work):
    """What a new tool writes into the hop, and its exit code."""
    st = state(host)
    st["hop"][ku.WORK_KEY].update(work)
    ku.save_state(host, st)
    return code


# --- the new tool repairs the old one -------------------------------------------
@pytest.mark.parametrize("role, nodes, verb", [("bootstrap", 1, "apply"), ("bootstrap", 3, "apply"),
                                               ("control", 3, "node"), ("worker", 3, "node")])
def test_a_fault_of_the_release_that_the_node_leaves_does_not_stop_the_hop(
        node, faulty_own_tool, role, nodes, verb):
    host = node(role, nodes)
    host.staged_tool = staged()
    if role != "bootstrap":     # the bootstrap node went first
        host.apiserver = host.cluster_version = "1.36.9"
        host.cluster_config["kubernetesVersion"] = "v1.36.9"
        host.unschedulable = role == "worker"
    run_cli(host, "run", "--to", "v2.8.8", "--yes")
    st = finish(host)
    assert (st["current"], st["hold"]) == ("v2.8.8", None)
    assert upgrades(host) == [verb]
    assert st["history"][-1]["kubernetesBy"] == "v2.8.8"
    texts = "\n".join(host.logs)
    assert "the k4all-upgrade of v2.8.8 does the work on Kubernetes" in texts
    assert "the work on Kubernetes is done: the k4all-upgrade of v2.8.7 goes on" in texts


def test_a_hop_that_keeps_kubernetes_has_no_change_of_hands(make_host):
    host = make_host(version="v2.8.7", kubernetes="1.36.8")
    write_graph(host, [STREAM[0], dict(STREAM[1], kubernetes="1.36.8")])
    run_cli(host, "run", "--to", "v2.8.8", "--yes")
    assert finish(host)["current"] == "v2.8.8"
    assert not [c for c in host.calls if c[0] == sys.executable]
    assert "kubernetesBy" not in state(host)["history"][-1]


# --- the staged tool cannot take over: as before -----------------------------------
def older_tool(host, tmp_path):
    host.staged_tool = shipped_tool("v2.8.0", tmp_path)


def no_tool(host, tmp_path):
    host.staged_tool = None


def without_the_word(host, tmp_path):
    host.staged_tool = staged(capabilities='{"capabilities": ["kubeadm-from-staged"]}')


def says_nothing(host, tmp_path):
    host.staged_tool = staged(capabilities="")


def does_not_start(host, tmp_path):
    """As a tool that this Python cannot read."""
    host.staged_tool = types.SimpleNamespace(main=lambda argv, host: 1)


def no_ostree(host, tmp_path):
    real = host._status

    def composefs():
        found = real()
        for entry in found["status"].values():
            (entry or {}).pop("ostree", None)
        return found
    host._status = composefs
    host.run_bytes = lambda argv, timeout=None: host.calls.append(list(argv)) or b""
    url, kubeadm = "https://dl.k8s.io/release/v1.36.9/bin/linux/amd64/kubeadm", b"#!kubeadm v1.36.9\n"
    host.urls.update({url: kubeadm,
                      url + ".sha256": hashlib.sha256(kubeadm).hexdigest().encode()})


@pytest.mark.parametrize("image", [older_tool, no_tool, without_the_word, says_nothing,
                                   does_not_start, no_ostree])
def test_the_old_tool_does_the_work_when_the_staged_one_cannot(node, tmp_path, image):
    host = node()
    image(host, tmp_path)
    run_cli(host, "run", "--to", "v2.8.8", "--yes")
    assert not handed_over(host) and upgrades(host) == ["apply"]
    assert [line for line in host.logs if "the k4all-upgrade of v2.8.8 cannot do the work on "
            "Kubernetes here (" in line and line.endswith("): the one of v2.8.7 does it")]
    assert state(host)["hop"][ku.WORK_KEY] == {"tool": "v2.8.7", "result": "done"}
    host.staged_tool = ku
    st = finish(host)
    assert st["current"] == "v2.8.8" and st["history"][-1]["kubernetesBy"] == "v2.8.7"


def test_no_tool_runs_from_an_image_that_is_not_the_one_of_the_hop(node, monkeypatch):
    """Somebody staged another image after the hop's own."""
    host = node()
    real = ku.Upgrader._staged_tool

    def after_a_switch(self, hop):
        host.staged.update(image="example.org/other:latest", digest="sha256:other")
        try:
            return real(self, hop)
        finally:
            host.staged.update(image=hop["image"])
    monkeypatch.setattr(ku.Upgrader, "_staged_tool", after_a_switch)
    run_cli(host, "run", "--to", "v2.8.8", "--yes")
    assert not [c for c in host.calls if c[-1] == ku.TOOL_IN_IMAGE or c[0] == sys.executable]
    assert "the staged image is not the one of the hop" in "\n".join(host.logs)
    assert finish(host)["current"] == "v2.8.8"


def test_an_image_named_by_its_index_digest_is_the_one_of_the_hop(make_host):
    host = make_host(version="v2.8.7", kubernetes="1.36.8")
    entries = [STREAM[0], dict(STREAM[1], indexDigest=index_digest("v2.8.8"),
                               imageDigests={"amd64": manifest_digest("v2.8.8")})]
    write_graph(host, entries)
    publish_graph(host, entries)
    run_cli(host, "run", "--to", "v2.8.8", "--yes")
    assert len(handed_over(host)) == 1
    assert finish(host)["current"] == "v2.8.8"


# --- the new tool stops in the middle -----------------------------------------------
def fails_once(host, monkeypatch):
    """kubeadm upgrade fails, twice in a row as the tool tries it."""
    real = host._kubeadm

    def failing(cmd, args):
        if args[:1] == ["upgrade"]:
            return Proc(returncode=1, stderr="etcd unhealthy")
        return real(cmd, args)
    monkeypatch.setattr(host, "_kubeadm", failing)
    return lambda: monkeypatch.setattr(host, "_kubeadm", real)


def test_a_failure_is_a_hold_that_names_the_tool(node, monkeypatch):
    host = node()
    heal = fails_once(host, monkeypatch)
    assert run_cli(host, "run", "--to", "v2.8.8", "--yes") != 0
    st = state(host)
    assert st["phase"] == "PRE_REBOOT" and st["hold"]["phase"] == "PRE_REBOOT"
    assert st["hold"]["reason"].startswith(NEW + "upgrade apply failed")
    assert "etcd unhealthy" in st["hold"]["reason"]
    assert host.annotations[ku.ANNOTATION_MESSAGE].startswith(NEW), "for the k4all-operator"
    assert host.operator_replicas == 1 and ku.ANNOTATION_IN_PROGRESS not in host.annotations
    assert host.reboots == 0
    assert "Kubernetes: 1.36.9, by the k4all-upgrade of v2.8.8\n" in status(host)
    # and it goes on as any other HOLD
    heal()
    run_cli(host, "clear-hold")
    run_cli(host, "resume")
    st = finish(host)
    assert st["current"] == "v2.8.8" and st["history"][-1]["kubernetesBy"] == "v2.8.8"


def test_an_error_of_the_new_tool_itself_is_on_the_node_too(node, monkeypatch, capsys):
    host = node()

    def broken(self, st, current):
        raise KeyError("clusterName")
    monkeypatch.setattr(ku.Upgrader, "kubernetes_work", broken)
    run_cli(host, "run", "--to", "v2.8.8", "--yes")
    assert state(host)["hold"]["reason"] == NEW + "KeyError: 'clusterName'"
    assert "Traceback" in capsys.readouterr().err


@pytest.mark.parametrize("stopped", [
    lambda host: -9,                                    # killed
    lambda host: 0,                                     # says nothing about its end
    lambda host: answers(host, code=3, result="done"),  # done, and then an error
    lambda host: ku.Host.write(host, ku.state_path(), "{") or 1,
], ids=["killed", "no answer", "done with an error", "no state file"])
def test_without_a_done_the_node_does_not_reboot(node, stopped):
    host = node()
    host.staged_tool = staged(work=stopped)
    run_cli(host, "run", "--to", "v2.8.8", "--yes")
    st = state(host)
    assert st["phase"] == "PRE_REBOOT" and host.reboots == 0 and upgrades(host) == []
    assert st["hold"]["reason"].startswith(NEW + "it stopped without an answer (exit code ")
    assert "`k4all-upgrade resume --own-tool`" in st["hold"]["reason"]


def test_a_person_can_choose_the_old_tool_for_the_rest_of_the_hop(node):
    host = node()
    host.staged_tool = staged(work=lambda host: -9)
    run_cli(host, "run", "--to", "v2.8.8", "--yes")
    run_cli(host, "clear-hold")
    run_cli(host, "resume")
    assert len(handed_over(host)) == 2 and state(host)["hold"], "the new one again, by itself"
    run_cli(host, "clear-hold")
    run_cli(host, "resume", "--own-tool")
    assert len(handed_over(host)) == 2 and upgrades(host) == ["apply"]
    host.staged_tool = ku
    st = finish(host)
    assert st["current"] == "v2.8.8" and st["history"][-1]["kubernetesBy"] == "v2.8.7"


def test_a_kubeadm_that_ended_well_does_not_run_twice(node):
    """The new tool stops after `kubeadm upgrade apply`, before its answer."""
    def after_kubeadm(host):
        ku.main([ku.KUBERNETES_WORK, "--to", "v2.8.8"], host=host)
        st = state(host)
        del st["hop"][ku.WORK_KEY]["result"]
        ku.save_state(host, st)
        return -9
    host = node()
    host.staged_tool = staged(work=after_kubeadm)
    run_cli(host, "run", "--to", "v2.8.8", "--yes")
    assert upgrades(host) == ["apply"] and state(host)["hop"]["kubeadmApplied"] == "1.36.9"
    host.staged_tool = ku
    run_cli(host, "clear-hold")
    run_cli(host, "resume")
    assert finish(host)["current"] == "v2.8.8"
    assert upgrades(host) == ["apply"]


def test_a_reboot_in_between_downloads_the_image_and_starts_the_step_again(node, monkeypatch):
    host = node()
    heal = fails_once(host, monkeypatch)
    run_cli(host, "run", "--to", "v2.8.8", "--yes")
    heal()
    host.plain_reboot()
    run_cli(host, "clear-hold")
    run_cli(host, "resume")
    assert len(handed_over(host)) == 2
    assert finish(host)["current"] == "v2.8.8"


def test_abandon_after_the_new_tool_stopped(node, monkeypatch):
    host = node()
    fails_once(host, monkeypatch)
    run_cli(host, "run", "--to", "v2.8.8", "--yes")
    run_cli(host, "clear-hold", "--abandon")
    st = state(host)
    assert (st["phase"], st["hop"], st["hold"], st["current"]) == ("DONE", None, None, "v2.8.7")
    assert host.operator_replicas == 1 and ku.ANNOTATION_IN_PROGRESS not in host.annotations


def test_a_rollback_after_the_reboot_is_as_it_was(node):
    host = node()
    host.healthy_after_boot = False
    run_cli(host, "run", "--to", "v2.8.8", "--yes")
    st = finish(host)
    assert host.booted["version"] == "v2.8.7" and host.apiserver == "1.36.9"
    assert st["hold"]["code"] == ku.REASON_ROLLBACK_REBOOTED
    assert st["hold"]["reason"].startswith("rolled back to v2.8.7")
    assert st["current"] == "v2.8.7" and st["rollbacks"] == 1


# --- the state file --------------------------------------------------------------------
def test_phase_plan_and_hold_stay_with_the_old_tool(node):
    def writes_everything(host):
        st = state(host)
        st.update(phase="COMMIT", pending=[{"version": "v9.9.9"}], hold={"reason": "x"}, mode="auto")
        st["hop"]["forLater"] = "a key of the new release"
        ku.save_state(host, st)
        host.apiserver = "1.36.9"
        return answers(host, result="done")
    host = node()
    host.staged_tool = staged(work=writes_everything)
    run_cli(host, "run", "--to", "v2.8.8", "--yes")
    st = state(host)
    assert (st["phase"], st["pending"], st["hold"], st["mode"]) == ("REBOOT", [], None, "run")
    assert st["hop"]["forLater"] == "a key of the new release", "it has it back after the reboot"


def test_the_answer_of_another_hop_does_not_count(node):
    def another(host):
        st = state(host)
        st["hop"]["startedAt"] = "2020-01-01T00:00:00"
        st["hop"][ku.WORK_KEY]["result"] = "done"
        ku.save_state(host, st)
        return 0
    host = node()
    host.staged_tool = staged(work=another)
    run_cli(host, "run", "--to", "v2.8.8", "--yes")
    st = state(host)
    assert st["hold"] and st["hop"]["startedAt"] != "2020-01-01T00:00:00" and host.reboots == 0


@pytest.mark.parametrize("phase, to, locked", [
    ("PRE_REBOOT", "v2.8.8", False), ("PRE_REBOOT", "v2.8.9", True), ("DRAIN", "v2.8.8", True)])
def test_only_the_tool_that_runs_the_hop_starts_the_step(node, monkeypatch, phase, to, locked):
    host = node()
    fails_once(host, monkeypatch)
    run_cli(host, "run", "--to", "v2.8.8", "--yes")
    st = state(host)
    st["phase"] = phase
    ku.save_state(host, st)
    before = upgrades(host)
    with ku.Lock(host) if locked else contextlib.nullcontext():
        assert run_cli(host, ku.KUBERNETES_WORK, "--to", to) == 2
    assert upgrades(host) == before


# --- the contract with published releases ---------------------------------------------
def test_the_contract_is_what_published_releases_have(node, capsys):
    """Written out on purpose. A published tool cannot change: a tool that
    calls it otherwise, or answers it otherwise, needs a new word next to this
    one (ADR-0030)."""
    assert run_cli(node(), "capabilities") == 0
    assert "kubernetes-work" in json.loads(capsys.readouterr().out)["capabilities"]
    host = node()
    seen = []

    def work(host):
        seen.append(state(host)["hop"])
        return answers(host, result="done")
    host.staged_tool = staged(work=work)
    run_cli(host, "run", "--to", "v2.8.8", "--yes")
    path = host.path("/var/lib/k4all/upgrade/bin/k4all-upgrade-v2.8.8")
    assert [c for c in host.calls if c[0] == sys.executable] == [
        [sys.executable, "-I", path, "--root", host.root, "capabilities"],
        [sys.executable, "-I", path, "--root", host.root, "kubernetes-work", "--to", "v2.8.8"]]
    hop, = seen
    assert hop["kubernetesWork"] == {"tool": "v2.8.8"} and hop["clusterChanged"] is True
    assert (hop["from"], hop["to"], hop["kubernetes"]) == ("v2.8.7", "v2.8.8", "1.36.9")
    assert "/usr/local/bin/k4all-upgrade" in [c[-1] for c in host.calls if c[0] == "ostree"]


def test_every_published_tool_that_hands_over_can_use_this_one(tmp_path):
    """The tool of this branch is always one of them, so that this is tested
    before the first release that has it, too."""
    tools = {"this branch": ku}
    for tag in published_tags():
        if ku.parse_version(tag) >= ku.parse_version(FIRST_THAT_HANDS_OVER):
            tools[tag] = tool_of(tag, tmp_path)
    for name, old in tools.items():
        assert "kubernetes-work" in old.CAPABILITIES, "%s does not have it" % name
        host = FakeHost(tmp_path / name, version="v2.8.7", kubernetes="1.36.8")
        write_graph(host, STREAM)
        assert old.main(["run", "--to", "v2.8.8", "--yes"], host=host) == 0
        assert len(handed_over(host)) == 1 and host.booted["version"] == "v2.8.8"


def test_the_tool_is_one_file_with_pythons_own_modules():
    """It runs from /var, on the system of an older release."""
    with open(TOOL, encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    names = set()
    for step in ast.walk(tree):
        if isinstance(step, ast.Import):
            names |= {alias.name.split(".")[0] for alias in step.names}
        elif isinstance(step, ast.ImportFrom):
            names.add(step.module.split(".")[0])
    assert names - set(sys.stdlib_module_names) == {"yaml"}, \
        "yaml only with yq in its place (load_yaml_text)"


# --- for real: two processes, and the oldest Python ---------------------------------
# The python3 of each Fedora that a release in the graph is built on.
FEDORA_PYTHON = {43: (3, 14), 45: (3, 15)}

STAND_IN = r"""#!/bin/bash
# every command of the node; the folder of the test is @ROOT@
name=${0##*/}
echo "$name $*" >> @ROOT@/calls
case "$name $*" in
  "kubelet --version") echo "Kubernetes v1.36.8" ;;
  "bootc status --json"*) echo "$(< @ROOT@/bootc.json)" ;;
  "ostree "*" cat c-new "*) /usr/bin/cat "@ROOT@/image${!#}" ;;
  *" version -o json"*)
    echo "{\"serverVersion\": {\"gitVersion\": \"v$(< @ROOT@/kubernetes)\"}}" ;;
  *"get configmap kubeadm-config"*)
    echo "{\"data\": {\"ClusterConfiguration\": \"kubernetesVersion: v$(< @ROOT@/kubernetes)\"}}" ;;
  *"get daemonset kube-proxy"*) ;;
  systemctl*|systemd-run*|podman*) ;;
  *) echo "$name: no stand-in for: $*" >&2; exit 1 ;;
esac
"""

KUBEADM = r"""#!/bin/bash
if [ "$1" = version ]; then echo v1.37.1; exit; fi
tr '\0' ' ' < /proc/$PPID/cmdline >> @ROOT@/parents
echo "kubeadm $*" >> @ROOT@/calls
if [ "$1" = upgrade ]; then
  while [ -e @ROOT@/wait ]; do /usr/bin/sleep 0.05; done
  [ "$2" = node ] || echo 1.37.1 > @ROOT@/kubernetes
fi
"""


def oldest_python():
    with open(os.path.join(REPO, "bootc", "upgrade", "releases.yaml"), encoding="utf-8") as fh:
        fedoras = {r["fedora"] for r in yaml.safe_load(fh)["releases"]}
    assert fedoras <= set(FEDORA_PYTHON), "say in FEDORA_PYTHON which python3 this Fedora has"
    return min(FEDORA_PYTHON[f] for f in fedoras)


def python_of_the_oldest_release():
    """An interpreter that is not newer than the oldest one. Never skipped: on
    a runner whose own Python is newer, install the one that the text names."""
    oldest = oldest_python()
    if sys.version_info[:2] <= oldest:
        return sys.executable
    found = shutil.which("python%d.%d" % oldest)
    assert found, "this test needs python%d.%d: this Python is newer than the one of the " \
        "oldest release" % oldest
    return found


class Node:
    """A folder with the files of a node in PRE_REBOOT, and stand-ins for all
    of its commands. Nothing else is on the PATH."""

    def __init__(self, folder, role):
        self.root, self.bin = folder / "node", folder / "bin"
        self.host = ku.Host(str(self.root))
        self.python = python_of_the_oldest_release()
        with open(TOOL, encoding="utf-8") as fh:
            tool = fh.read()
        head = "        host, hop = self.host, state[\"hop\"]\n        target = hop[\"kubernetes\"]\n" \
            "        role = self._role()\n"
        assert tool.count(head) == 1
        image = self.root / "image"
        for path, text in [
                (self.root / "old-tool", tool.replace(
                    head, "        raise UpgradeError(%r)\n" % OWN_FAULT)),
                (image / "usr/local/bin/k4all-upgrade", tool),
                (image / "usr/bin/kubeadm", KUBEADM.replace("@ROOT@", str(self.root))),
                (self.root / "kubernetes", "1.36.8\n"),
                (self.root / "etc/node-type", role + "\n"),
                (self.root / "etc/k8s-config.yaml",
                 "apiVersion: kubeadm.k8s.io/v1beta3\nkind: ClusterConfiguration\n"),
                (self.root / ku.VERSION_FILE.lstrip("/"), "v2.8.7\n"),
                (self.root / "etc/kubernetes" / ("kubelet.conf" if role == "worker" else "admin.conf"),
                 "fake\n"),
                (self.root / "bootc.json", json.dumps({"status": {
                    "booted": self.deployment("v2.8.7", "c-old"),
                    "staged": self.deployment("v2.9.0", "c-new")}}))]:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.bin.mkdir()
        (self.bin / "stand-in").write_text(STAND_IN.replace("@ROOT@", str(self.root)))
        (self.bin / "stand-in").chmod(0o755)
        for name in ("bootc", "crictl", "kubectl", "kubelet", "ostree", "podman", "rpm-ostree",
                     "systemctl", "systemd-run", "journalctl"):
            (self.bin / name).symlink_to("stand-in")
        (self.bin / "tr").symlink_to(shutil.which("tr"))
        (self.bin / "bash").symlink_to(shutil.which("bash"))
        yq = os.environ.get("K4ALL_TEST_YQ") or shutil.which("yq")
        assert yq, "needs mikefarah yq v4 (K4ALL_TEST_YQ or PATH)"
        (self.bin / "yq").symlink_to(yq)
        hop = release("v2.9.0", "minor", "v2.8.7", "1.37.1", "1.37", 45)
        st = ku.new_state("v2.9.0", "operator", [ku.Release(hop)], "v2.8.7", "example.org/k4all")
        ku.start_next_hop(st)
        st.update(phase="PRE_REBOOT")
        st["hop"]["startedAt"] = "2026-12-31T00:00:00"
        ku.save_state(self.host, st)

    @staticmethod
    def deployment(version, checksum):
        return {"image": {"image": {"image": "example.org/k4all:" + version}},
                "ostree": {"checksum": checksum, "stateroot": "default", "deploySerial": 0}}

    def resume(self):
        """`resume` of the tool that the node leaves, as a process."""
        return subprocess.Popen(
            [self.python, str(self.root / "old-tool"), "--root", str(self.root), "resume"],
            env={"PATH": str(self.bin)}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, start_new_session=True)

    def calls(self, start):
        path = self.root / "calls"
        lines = path.read_text().splitlines() if path.exists() else []
        return [line for line in lines if line.startswith(start)]


@pytest.mark.parametrize("role, verb", [("bootstrap", "apply v1.37.1 --yes"), ("control", "node"),
                                        ("worker", "node")])
def test_the_new_tool_runs_on_the_oldest_python(tmp_path, role, verb):
    node = Node(tmp_path, role)
    tool = node.resume()
    out, _ = tool.communicate(timeout=HANG)
    st = ku.load_state(node.host)
    assert (tool.returncode, st["hold"], st["phase"]) == (0, None, "REBOOT"), out
    assert st["hop"][ku.WORK_KEY] == {"tool": "v2.9.0", "result": "done"}
    assert len(node.calls("kubeadm upgrade " + verb)) == 1, out
    # the new tool ran kubeadm, with the same Python and nothing from beside it
    new = node.host.path("/var/lib/k4all/upgrade/bin/k4all-upgrade-v2.9.0")
    parents = (node.root / "parents").read_text()
    assert "%s -I %s --root %s kubernetes-work --to v2.9.0" % (node.python, new, node.root) in parents
    # its hook for 1.37 ran, and its lines came through while it worked
    assert ku.V1BETA4 in (node.root / "etc/k8s-config.yaml").read_text()
    lines = [out.index(text) for text in (
        "does the work on Kubernetes", "converted /etc/k8s-config.yaml", "kubeadm upgrade ",
        "the work on Kubernetes is done")]
    assert lines == sorted(lines)


def test_the_node_stays_locked_while_the_new_tool_works_without_the_old_one(tmp_path):
    node = Node(tmp_path, "bootstrap")
    (node.root / "wait").touch()
    old = node.resume()
    try:
        wait_until(lambda: node.calls("kubeadm upgrade apply"))
        os.kill(old.pid, signal.SIGKILL)
        old.wait(timeout=HANG)
        assert ku.tool_running(node.host) is True, "`resume` waits, and starts no second kubeadm"
        assert ku.load_state(node.host)["phase"] == "PRE_REBOOT"
    finally:
        (node.root / "wait").unlink()
    wait_until(lambda: ku.tool_running(node.host) is False)
    old.stdout.close()
    hop = ku.load_state(node.host)["hop"]
    assert hop["kubeadmApplied"] == "1.37.1" and hop[ku.WORK_KEY]["result"] == "done"
    # `resume` goes on, and what is done stays done
    out, _ = node.resume().communicate(timeout=HANG)
    assert ku.load_state(node.host)["phase"] == "REBOOT", out
    assert len(node.calls("kubeadm upgrade apply")) == 1
