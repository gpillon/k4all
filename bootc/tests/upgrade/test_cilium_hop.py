"""Cilium during a hop, on clusters with the OVS bridge.

Cilium 1.20 skips the OVS bridge in its device detection: after the hop's
reboot, the agent of a cluster synced by an older k4all-operator cannot start
on a node whose IP is on ovs-bridge. POST_BOOT writes the keys k4all-operator
v0.5.3 renders and restarts the node's agent; after the sync the bootstrap
restarts its agent (and Multus) when cilium-config changed.
"""

import json

import pytest
import yaml

from conftest import FakeHost, Proc, ku


class CiliumHost(FakeHost):
    """FakeHost with cilium-config and the DaemonSet pods of this node."""

    def __init__(self, root, management="Managed", cilium=True, bridge=True, **kw):
        super().__init__(root, **kw)
        self.cilium_data = {"kube-proxy-replacement": "true", "devices": ""} if cilium else None
        self.cm_patches = []
        self.deleted = []           # label selectors of `delete pod`
        self.api_answers = True     # cilium-config readable
        self.release_manifest = {"spec": {"components": {
            "cilium": {"type": "helm", "management": management, "version": "1.20.4"}}}}
        if bridge:
            self.write(ku.OVS_BRIDGE_SYSFS + "/type", "1\n")

    def _kubectl(self, args, input_text, kubeconfig=""):
        if args[:5] == ["-n", "kube-system", "get", "configmap", "cilium-config"]:
            if not self.api_answers:
                return Proc(returncode=1, stderr="The connection to the server was refused")
            if self.cilium_data is None:
                return Proc(returncode=1, stderr='Error from server (NotFound): '
                            'configmaps "cilium-config" not found')
            return Proc(json.dumps({"data": dict(self.cilium_data)}))
        if args[:5] == ["-n", "kube-system", "patch", "configmap", "cilium-config"]:
            body = json.loads(args[args.index("-p") + 1])
            self.cm_patches.append(body)
            self.cilium_data.update(body["data"])
            return Proc()
        if args[:4] == ["-n", "kube-system", "delete", "pod"]:
            assert "spec.nodeName=" + self.node_name() in args
            self.deleted.append(args[args.index("-l") + 1])
            return Proc()
        return super()._kubectl(args, input_text, kubeconfig)


def upgrader(host):
    return ku.Upgrader(host, ku.load_config(host))


@pytest.fixture
def make(tmp_path):
    def factory(**kw):
        return CiliumHost(tmp_path / "root", **kw)
    return factory


def test_the_bootstrap_names_ovs_bridge_and_restarts_its_agent(make):
    host = make()
    hop = {}
    upgrader(host)._cilium_devices_in_hop(hop)
    assert host.cm_patches == [{"data": {"devices": "ovs-bridge",
                                         "force-device-detection": "true"}}]
    assert host.deleted == ["k8s-app=cilium"]
    assert hop["ciliumDevices"] == "patched"


def test_devices_already_listed_are_kept_after_ovs_bridge(make):
    host = make()
    host.cilium_data["devices"] = "eth1"
    upgrader(host)._cilium_devices_in_hop({})
    assert host.cm_patches[0]["data"]["devices"] == "ovs-bridge eth1"


def test_nothing_to_do_when_ovs_bridge_is_named(make):
    host = make()
    host.cilium_data["devices"] = "ovs-bridge"
    hop = {}
    upgrader(host)._cilium_devices_in_hop(hop)
    assert host.cm_patches == [] and host.deleted == []
    assert hop["ciliumDevices"] == "skip"


@pytest.mark.parametrize("kw", [{"management": "Unmanaged"}, {"cilium": False},
                                {"bridge": False}, {"role": "worker"}])
def test_left_alone(make, kw):
    """Unmanaged Cilium (the admin's, 1.19 on restored clusters), no Cilium,
    no OVS bridge, a worker (no rights on cilium-config)."""
    host = make(**kw)
    hop = {}
    upgrader(host)._cilium_devices_in_hop(hop)
    assert host.cm_patches == [] and host.deleted == []
    assert hop["ciliumDevices"] == "skip"


def test_retried_until_the_api_answers(make):
    host = make()
    host.api_answers = False
    hop = {}
    up = upgrader(host)
    up._cilium_devices_in_hop(hop)
    assert "ciliumDevices" not in hop and host.cm_patches == []
    host.api_answers = True
    up._cilium_devices_in_hop(hop)
    assert hop["ciliumDevices"] == "patched"
    up._cilium_devices_in_hop(hop)
    assert len(host.cm_patches) == 1, "once per hop"


def test_post_boot_fixes_cilium_before_the_health_check(make, monkeypatch):
    host = make()
    up = upgrader(host)
    order = []
    monkeypatch.setattr(up, "_cilium_devices_in_hop", lambda hop: order.append("cilium"))
    monkeypatch.setattr(up, "_node_healthy", lambda hop: (order.append("health"), (True, ""))[1])
    monkeypatch.setattr(up, "_kube_vip_in_hop", lambda hop, wait: None)
    host.write(ku.VERSION_FILE, "v2.6.4\n")
    up.post_boot({"hop": {"from": "v2.6.3", "to": "v2.6.4", "kubernetes": "1.35.6"}})
    assert order[:2] == ["cilium", "health"]


def test_after_the_sync_a_changed_config_restarts_cilium_then_multus(make):
    host = make()
    before = {"devices": "ovs-bridge"}
    host.cilium_data = {"devices": "ovs-bridge", "bpf-lb-sock-hostns-only": "true"}
    upgrader(host)._cilium_after_sync(before)
    assert host.deleted == ["k8s-app=cilium", "name=multus"]


@pytest.mark.parametrize("before,data", [
    ({"devices": "ovs-bridge"}, {"devices": "ovs-bridge"}),   # unchanged
    (None, {"devices": "ovs-bridge"}),                         # unreadable before
    ({"devices": ""}, None),                                   # no Cilium
])
def test_after_the_sync_nothing_restarts(make, before, data):
    host = make(cilium=data is not None)
    if data is not None:
        host.cilium_data = data
    upgrader(host)._cilium_after_sync(before)
    assert host.deleted == []


def test_after_the_sync_unmanaged_cilium_is_not_restarted(make):
    host = make(management="Unmanaged")
    host.cilium_data = {"devices": "x"}
    upgrader(host)._cilium_after_sync({"devices": ""})
    assert host.deleted == []


def test_the_sync_phase_restarts_cilium_when_the_operator_changed_it(make, monkeypatch):
    host = make()
    up = upgrader(host)
    monkeypatch.setattr(up, "resume_operator_or_fail", lambda hop: None)

    def sync_manifest(state=None):
        host.cilium_data["cni-exclusive"] = "false"
    monkeypatch.setattr(up, "sync_manifest", sync_manifest)
    up.sync({"phase": "SYNC", "hop": {"to": "v2.8.6", "syncManifest": True}})
    assert host.deleted == ["k8s-app=cilium", "name=multus"]


def with_operator(host, version, applied="h1"):
    host.release_manifest["spec"]["components"]["k4all-operator"] = {
        "type": "manifest", "management": "Managed", "version": version}
    host.release_manifest["status"] = {"components": {"cilium": {"state": "Installed",
                                                                 "appliedHash": applied}}}
    return json.loads(json.dumps(host.release_manifest))


def test_a_new_operator_is_waited_for_before_comparing(make, monkeypatch):
    """The operator is paused during the hop: it re-applies Cilium after the
    sync already looked settled. The restart waits for that re-apply."""
    host = make()
    before_rm = with_operator(host, "v0.5.1")
    with_operator(host, "v0.5.3")              # the sync changed the pin
    before = dict(host.cilium_data)
    sleeps = []
    real_sleep = host.sleep

    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 3:                   # the operator re-applies Cilium
            host.cilium_data["bpf-lb-sock-hostns-only"] = "true"
            host.release_manifest["status"]["components"]["cilium"]["appliedHash"] = "h2"
        real_sleep(seconds)
    monkeypatch.setattr(host, "sleep", sleep)
    upgrader(host)._cilium_after_sync(before, before_rm)
    assert len(sleeps) >= 3
    assert host.deleted == ["k8s-app=cilium", "name=multus"]


def test_a_reapply_that_changes_nothing_restarts_nothing(make, monkeypatch):
    host = make()
    before_rm = with_operator(host, "v0.5.1")
    with_operator(host, "v0.5.3")
    before = dict(host.cilium_data)
    calls = []

    def sleep(seconds):
        calls.append(seconds)
        if len(calls) == 2:
            host.release_manifest["status"]["components"]["cilium"]["appliedHash"] = "h2"
        host.clock += __import__("datetime").timedelta(seconds=seconds)
    monkeypatch.setattr(host, "sleep", sleep)
    upgrader(host)._cilium_after_sync(before, before_rm)
    assert len(calls) == 2, "stops waiting once the operator re-applied Cilium"
    assert host.deleted == []


def test_the_wait_for_a_new_operator_is_bounded(make):
    host = make()
    before_rm = with_operator(host, "v0.5.1")
    with_operator(host, "v0.5.3")
    start = host.now()
    upgrader(host)._cilium_after_sync(dict(host.cilium_data), before_rm)
    assert host.deleted == []
    assert (host.now() - start).total_seconds() <= 5 * 60 + 10


def test_the_same_operator_is_not_waited_for(make):
    host = make()
    before_rm = with_operator(host, "v0.5.3")
    start = host.now()
    upgrader(host)._cilium_after_sync(dict(host.cilium_data), before_rm)
    assert host.now() == start and host.deleted == []


# --- a new operator with nothing to change for Cilium (#273) -------------------
class SyncHost(CiliumHost):
    """CiliumHost whose ReleaseManifest has a generation, as the API server
    numbers it, and an operator that ends a reconcile of the components as
    k4all-operator does: with a Ready condition for the generation it read."""

    def __init__(self, root, **kw):
        super().__init__(root, **kw)
        self.component_status = {"cilium": {"appliedHash": "h1"}}
        self.release_manifest = manifest_with("v0.7.3", "v0.3.0")
        self.release_manifest["metadata"]["generation"] = 25
        self._refresh_status()
        self.end_reconcile()
        self.reconciles = True      # False: the operator has not looked yet
        self.ready_reason = "AllComponentsReconciled"
        self.ready_generation = None    # None: the current one

    def _kubectl(self, args, input_text, kubeconfig=""):
        before = json.dumps(self.release_manifest["spec"], sort_keys=True)
        conditions = self.release_manifest["status"]["conditions"]
        got = super()._kubectl(args, input_text, kubeconfig)
        self.release_manifest["status"]["conditions"] = conditions
        if json.dumps(self.release_manifest["spec"], sort_keys=True) != before:
            self.release_manifest["metadata"]["generation"] += 1
            if self.reconciles:
                self.end_reconcile(self.ready_reason, self.ready_generation)
        return got

    def end_reconcile(self, reason="AllComponentsReconciled", generation=None):
        self.release_manifest["status"]["conditions"] = [{
            "type": "Ready", "reason": reason,
            "status": "True" if reason == "AllComponentsReconciled" else "False",
            "observedGeneration": generation or
            self.release_manifest["metadata"]["generation"]}]

    def reapply_cilium(self):
        """The operator renders Cilium again, then writes the status."""
        self.cilium_data["bpf-lb-sock-hostns-only"] = "true"
        self.release_manifest["status"]["components"]["cilium"]["appliedHash"] = "h2"
        self.end_reconcile()

    def after_sleep(self, number, act):
        """Run ``act`` at the end of the tool's sleep ``number``."""
        real_sleep = self.sleep

        def sleep(seconds):
            real_sleep(seconds)
            if len(self.sleeps) == number:
                act()
        self.sleep = sleep


def manifest_with(operator, hangar):
    return {"apiVersion": "k4all.magesgate.com/v1alpha1", "kind": "ReleaseManifest",
            "metadata": {"name": "k4all"},
            "spec": {"components": {
                "cilium": {"type": "helm", "version": "1.20.5"},
                "hangar": {"type": "manifest", "version": hangar},
                "k4all-operator": {"type": "manifest", "version": operator}}}}


@pytest.fixture
def sync_host(tmp_path):
    return SyncHost(tmp_path / "root")


def run_sync(host, hangar="v0.3.1", components_wait=True):
    """The SYNC phase with an image that brings k4all-operator v0.7.4; the
    seconds it waited. ``components_wait`` False: the components looked
    settled from their old states."""
    host.write(ku.IMAGE_RELEASE_MANIFEST,
               yaml.safe_dump(manifest_with("v0.7.4", hangar)))
    up = upgrader(host)
    if not components_wait:
        up._wait_components = lambda kc, state: \
            host.log("components reconciled") or []
    start = host.now()
    up.sync({"phase": "SYNC", "hop": {"to": "v2.8.6", "syncManifest": True}})
    return (host.now() - start).total_seconds()


def cilium_log(host):
    return [line for line in host.logs if line.startswith("cilium: ")]


def test_a_new_operator_that_leaves_cilium_alone_is_not_waited_for(sync_host):
    assert run_sync(sync_host) == 0
    assert sync_host.deleted == [] and cilium_log(sync_host) == []


def test_the_wait_ends_with_the_reconcile_that_leaves_cilium_alone(sync_host):
    sync_host.reconciles = False
    sync_host.after_sleep(3, sync_host.end_reconcile)
    assert run_sync(sync_host, components_wait=False) == 30
    assert sync_host.deleted == []


def test_a_reconcile_the_replaced_operator_may_have_ended_is_no_answer(sync_host):
    """The second step changes nothing: the operator the manifest sync
    replaced read this generation too, when it installed the new one."""
    assert run_sync(sync_host, hangar="v0.3.0") == 300


@pytest.mark.parametrize("reason", [
    "ComponentsFailed", "ComponentsUninstalling", "ComponentsUpgrading",
    "UninstallRefused"])
def test_what_other_components_wait_for_does_not_matter(sync_host, reason):
    sync_host.ready_reason = reason
    assert run_sync(sync_host, components_wait=False) == 0


@pytest.mark.parametrize("reason,generation,cilium", [
    ("AllComponentsReconciled", 25, "Installed"),   # the manifest before
    ("UpgradeInProgress", None, "Installed"),       # no component looked at
    ("MigrationFailed", None, "Installed"),
    ("SomeLaterReason", None, "Installed"),
    ("ComponentsUpgrading", None, "Pending"),       # Helm busy: it comes back
    ("UninstallRefused", None, "Pending"),
    ("ComponentsFailed", None, "Failed"),
])
def test_a_ready_condition_that_proves_no_check_of_cilium_is_no_answer(
        sync_host, reason, generation, cilium):
    sync_host.ready_reason, sync_host.ready_generation = reason, generation
    sync_host.component_status["cilium"]["state"] = cilium
    assert run_sync(sync_host, components_wait=False) == 300


def test_cilium_reapplied_after_the_components_looked_settled_restarts(sync_host):
    sync_host.reconciles = False
    sync_host.after_sleep(3, sync_host.reapply_cilium)
    assert run_sync(sync_host, components_wait=False) == 30
    assert sync_host.deleted == ["k8s-app=cilium", "name=multus"]


@pytest.mark.parametrize("read", ["configmap", "releasemanifest"])
@pytest.mark.parametrize("sleeps", [0, 1])
def test_a_reconcile_that_ends_between_two_reads_is_not_missed(
        sync_host, monkeypatch, read, sleeps):
    """The operator re-applies Cilium right after the tool read one of the
    two objects: the first time it looks, or while it waits."""
    host = sync_host
    host.reconciles = False
    real_kubectl = host._kubectl
    done = []

    def kubectl(args, input_text, kubeconfig=""):
        got = real_kubectl(args, input_text, kubeconfig)
        if "components reconciled" in host.logs and len(host.sleeps) == sleeps \
                and not done and "get" in args and read in args:
            done.append(True)
            host.reapply_cilium()
        return got
    monkeypatch.setattr(host, "_kubectl", kubectl)
    run_sync(host, components_wait=False)
    assert done and host.deleted == ["k8s-app=cilium", "name=multus"]


@pytest.mark.parametrize("unread", ["configmap", "releasemanifest"])
def test_a_failed_read_does_not_end_the_wait(sync_host, monkeypatch, unread):
    """The API server does not answer once while the tool waits; the operator
    re-applies Cilium later."""
    host = sync_host
    host.reconciles = False
    real_kubectl = host._kubectl

    def kubectl(args, input_text, kubeconfig=""):
        if len(host.sleeps) == 1 and "get" in args and unread in args:
            return Proc(returncode=1, stderr="The connection to the server was refused")
        return real_kubectl(args, input_text, kubeconfig)
    monkeypatch.setattr(host, "_kubectl", kubectl)
    host.after_sleep(3, host.reapply_cilium)
    assert run_sync(host, components_wait=False) == 30
    assert host.deleted == ["k8s-app=cilium", "name=multus"]


def test_an_operator_run_by_hand_is_not_waited_for(sync_host):
    """k4all-operator Unmanaged: the manifest names another version, but
    nobody installs it."""
    comps = sync_host.release_manifest["spec"]["components"]
    comps["k4all-operator"]["management"] = "Unmanaged"
    assert run_sync(sync_host) == 0
    assert cilium_log(sync_host) == []


def test_the_log_says_what_the_hop_waits_for_and_when_it_gave_up(sync_host):
    sync_host.reconciles = False
    assert run_sync(sync_host, components_wait=False) == 300
    assert cilium_log(sync_host) == [
        "cilium: waiting until k4all-operator v0.7.4 has checked Cilium "
        "(5 minutes at most)",
        "cilium: k4all-operator v0.7.4 did not say in 5 minutes that it "
        "checked Cilium, going on; if it changes cilium-config later, restart "
        "this node's Cilium agent, then Multus where it runs"]


# --- a component whose values change and whose version stays (#643) ------------
def sync_new_values(host):
    """The SYNC phase with an image that changes only hangar's values."""
    doc = manifest_with("v0.7.3", "v0.3.0")
    doc["spec"]["components"]["hangar"]["values"] = {"replicas": 2}
    host.write(ku.IMAGE_RELEASE_MANIFEST, yaml.safe_dump(doc))
    start = host.now()
    upgrader(host).sync({"phase": "SYNC", "hop": {"to": "v2.8.6", "syncManifest": True}})
    return (host.now() - start).total_seconds()


def hangar_is(host, state, reason):
    """The operator has looked: what it says about hangar, and its Ready."""
    def act():
        host.component_status["hangar"] = {"state": state, "message": "no node fits"}
        host.release_manifest["status"]["components"]["hangar"].update(
            host.component_status["hangar"])
        host.end_reconcile(reason)
    return act


def test_new_values_alone_wait_for_the_operators_look(sync_host):
    sync_host.reconciles = False
    sync_host.after_sleep(2, sync_host.end_reconcile)
    assert sync_new_values(sync_host) == 10
    assert "components reconciled" in sync_host.logs


def test_a_component_that_fails_with_its_new_values_is_not_reconciled(sync_host):
    sync_host.reconciles = False
    sync_host.after_sleep(1, hangar_is(sync_host, "Failed", "ComponentsFailed"))
    with pytest.raises(ku.UpgradeError, match="components failed after the sync: hangar"):
        sync_new_values(sync_host)
    assert "components reconciled" not in sync_host.logs


def test_a_component_that_does_not_roll_out_with_its_new_values_is_waited_for(sync_host):
    sync_host.reconciles = False
    sync_host.after_sleep(1, hangar_is(sync_host, "Installing", "ComponentsUpgrading"))
    with pytest.raises(ku.UpgradeError, match="still reconciling after 45 minutes: hangar"):
        sync_new_values(sync_host)


@pytest.mark.parametrize("reason,said", [
    (None, "it has not looked at this ReleaseManifest yet"),
    ("MigrationFailed", "MigrationFailed: no message")])
def test_an_operator_that_does_not_come_to_the_components_ends_in_a_hold(
        sync_host, reason, said):
    sync_host.reconciles = bool(reason)
    sync_host.ready_reason = reason
    with pytest.raises(ku.UpgradeError, match="(k4all-operator: %s)" % said):
        sync_new_values(sync_host)


def test_a_manifest_that_changes_nothing_is_not_waited_for(sync_host):
    sync_new_values(sync_host)
    assert sync_new_values(sync_host) == 0


BEHIND = {"observedGeneration": 25, "status": "True"}


@pytest.mark.parametrize("generation,condition,operator,unseen", [
    (26, BEHIND, {"version": "v0.8.4"}, True),
    (None, BEHIND, {"version": "v0.8.4"}, False),
    (26, {"status": "True"}, {"version": "v0.8.4"}, False),     # it tells none
    (26, None, {"version": "v0.8.4"}, False),
    (26, {"observedGeneration": 26, "status": "False", "reason": "UninstallRefused"},
     {"version": "v0.8.4"}, False),
    (26, BEHIND, {"version": "v0.8.4", "management": "Unmanaged"}, False),
    (26, BEHIND, None, False),
])
def test_when_the_operator_is_behind(generation, condition, operator, unseen):
    cr = {"metadata": {"generation": generation} if generation else {},
          "spec": {"components": {"k4all-operator": operator} if operator else {}},
          "status": {"conditions": [dict(condition, type="Ready")] if condition else []}}
    assert bool(ku.manifest_unseen(cr)) == unseen
