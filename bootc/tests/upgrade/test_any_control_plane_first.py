# SPDX-License-Identifier: GPL-3.0-or-later
# ruff: noqa: F811 (the fixtures of the other file)
"""An upgrade of Kubernetes starts on any control plane (k4all#557, k4all#313
section 6).

The first control plane that finds the cluster on the older Kubernetes runs
`kubeadm upgrade apply`, every other one `kubeadm upgrade node`. One control
plane at a time is in a hop: it has the turn, an annotation on its own Node. The
nodes here are fake hosts with one cluster between them, as in
test_any_control_plane_syncs.py. OLD is a published tool.
"""

import itertools
import os
import threading
import types

import pytest
import yaml

from conftest import Proc, ku, run_cli
from test_any_control_plane_syncs import (  # noqa: F401
    GATE, NEW_KUBERNETES, NOT_YET, PHASE, REASON, Y, cluster, end, hop, of, old,
    start)

TURN = ku.ANNOTATION_TURN
MARK = ku.ANNOTATION_KUBEADM_APPLIED
WAITS = "not yet: one control plane at a time: "
THREE = {"c1": "control", "c2": "control", "c3": "control"}


def kubeadm(node):
    """What `kubeadm upgrade` did on a node, in order."""
    return [c[2] for c in node.calls if c[1:2] == ["upgrade"]
            and "kubeadm" in c[0]]


def waits(node, to=NEW_KUBERNETES):
    """`run` on ``node`` starts nothing, and says why."""
    before, calls = len(node.logs), len(node.calls)
    assert run_cli(node, "run", "--to", to, "--yes") == NOT_YET
    assert ku.load_state(node) is None or not ku.load_state(node).get("hop")
    assert not [c for c in node.calls[calls:]
                if c[1:2] == ["upgrade"] or c[:2] == ["bootc", "switch"]]
    assert TURN not in node.annotations, "it keeps nobody else waiting"
    said, = [line for line in node.logs[before:] if line.startswith("not yet: ")]
    return said


# --- the first step, and the others --------------------------------------------
@pytest.mark.parametrize("order", itertools.permutations(THREE), ids="-".join)
def test_whoever_comes_first_takes_the_cluster_to_the_new_kubernetes(cluster, order):
    c = cluster(**THREE)
    nodes = [getattr(c, name) for name in order]
    for node in nodes:
        assert hop(node, NEW_KUBERNETES)["current"] == NEW_KUBERNETES
        assert TURN not in node.annotations, "the turn ends with the hop"
        assert ku.own_control_plane_version(node) == "1.36.9"
    assert [kubeadm(node) for node in nodes] == [["apply"], ["node"], ["node"]]
    assert c.applied() == [(order[0], NEW_KUBERNETES)], "and the manifest"
    assert c.kubernetes["kubeadm_config_annotations"] == {MARK: "1.36.9"}


@pytest.mark.parametrize("order", ["b1 c1", "c1 b1"])
def test_the_node_that_created_the_cluster_is_one_of_them(cluster, order):
    c = cluster(b1="bootstrap", c1="control")
    first, second = (getattr(c, name) for name in order.split())
    hop(first, NEW_KUBERNETES)
    hop(second, NEW_KUBERNETES)
    assert (kubeadm(first), kubeadm(second)) == (["apply"], ["node"])
    assert c.applied() == [(first.name, NEW_KUBERNETES)]


def test_only_the_first_one_changes_kubeadm_config_in_a_hook(cluster, monkeypatch):
    seen = []
    monkeypatch.setattr(
        ku.Upgrader, "_run_hooks", lambda self, current, target, first:
        seen.append((self.host.name, current, target, first)))
    c = cluster(b1="bootstrap", c1="control")
    hop(c.c1, NEW_KUBERNETES)
    hop(c.b1, NEW_KUBERNETES)
    assert seen == [("c1", "1.36.8", "1.36.9", True), ("b1", "1.36.8", "1.36.9", False)]


def test_a_control_plane_that_is_a_release_behind_goes_first(cluster):
    c = cluster(c1="control", c2="control")
    hop(c.c1, Y)
    said = waits(c.c1)
    assert "the control plane c2 runs v2.8.0, this node v2.8.6: its hop comes first" in said
    hop(c.c2, Y)
    hop(c.c1, NEW_KUBERNETES)


@pytest.mark.parametrize("release,node_type,behind", [
    ("v2.8.6", "control", False), ("v2.8.7", "control", False),
    ("v2.8.5", "control", True), ("v2.8.5", "bootstrap", True),
    ("v2.8.5", "worker", False),            # it goes after them
    (None, "control", False), ("latest", "control", False)])
def test_who_counts_as_behind(release, node_type, behind):
    ann = {ku.ANNOTATION_NODE_TYPE: node_type}
    if release:
        ann[ku.ANNOTATION_RELEASE] = release
    other = {"metadata": {"name": "n", "annotations": ann}}
    assert bool(ku.control_plane_behind([other], "me", {"from": "v2.8.6"})) == behind
    assert ku.control_plane_behind([other], "n", {"from": "v2.8.6"}) is None
    assert ku.control_plane_behind(None, "me", {"from": "v2.8.6"}) is None


# --- one at a time --------------------------------------------------------------
STEPS = ["backup", "stage", "pre_reboot", "drain", "reboot", "post_boot", "sync",
         "commit"]


@pytest.mark.parametrize("step", STEPS)
@pytest.mark.parametrize("first,second", ["c1 c2".split(), "c2 c1".split()])
def test_no_other_one_starts_while_one_is_in_its_hop(cluster, monkeypatch, step,
                                                    first, second):
    """By hand, with no operator, at every step of the hop."""
    c = cluster(c1="control", c2="control")
    first, second, said = getattr(c, first), getattr(c, second), []
    real = getattr(ku.Upgrader, step)

    def meanwhile(self, *args):
        if self.host is first:
            said.append(waits(second))
        return real(self, *args)
    monkeypatch.setattr(ku.Upgrader, step, meanwhile)
    hop(first, NEW_KUBERNETES)
    assert len(said) == 1 and said[0].startswith(
        WAITS + "%s makes its hop to v2.8.7" % first.name)
    hop(second, NEW_KUBERNETES)
    assert (kubeadm(first), kubeadm(second)) == (["apply"], ["node"])


def test_not_even_while_kubeadm_runs(cluster):
    c = cluster(c1="control", c2="control")
    real, said = c.c1._kubeadm, []

    def slow(cmd, args):
        if args[:2] == ["upgrade", "apply"]:
            said.append(waits(c.c2))
        return real(cmd, args)
    c.c1._kubeadm = slow
    hop(c.c1, NEW_KUBERNETES)
    assert said == [WAITS + "c1 makes its hop to v2.8.7 (PRE_REBOOT)"]


def test_two_requests_at_once_go_one_after_the_other(cluster):
    """The operator asked c1, was cut off, and another one asked c2."""
    c = cluster(c1="control", c2="control")
    for node in c.nodes:
        node.write(ku.CONFIG_FILE, "mode: managed\n")
        node.annotations[ku.ANNOTATION_TARGET] = NEW_KUBERNETES
        node.annotations[ku.ANNOTATION_CORDONED] = "true"
        node.write(ku.IMAGE_RELEASE_MANIFEST, yaml.safe_dump(of(NEW_KUBERNETES)))
    assert run_cli(c.c2, "agent") == 0
    assert run_cli(c.c1, "agent") == 0
    assert ku.load_state(c.c2)["phase"] == "REBOOT"
    waiting = ku.load_state(c.c1)
    assert waiting["phase"] == "PREFLIGHT" and not waiting["hold"]
    assert c.c1.annotations[ku.ANNOTATION_MESSAGE] == \
        "waiting: one control plane at a time: c2 makes its hop to v2.8.7 (REBOOT)"
    end(c.c2)
    assert run_cli(c.c1, "agent") == 0
    end(c.c1)
    assert (kubeadm(c.c1), kubeadm(c.c2)) == (["node"], ["apply"])


def test_a_hop_that_keeps_kubernetes_has_its_turn_too(cluster):
    # two of three etcd members would reboot at once
    c = cluster(**THREE)
    start(c.c2, Y)
    assert waits(c.c3, Y).startswith(WAITS + "c2 makes its hop to v2.8.6")
    end(c.c2)
    hop(c.c3, Y)


def test_a_worker_has_no_turn(cluster):
    c = cluster(c1="control", w1="worker")
    c.w1.unschedulable = True
    c.w1.apiserver = "1.36.8"
    start(c.w1, Y)
    assert not [p for p in c.w1.patches if p.get(TURN)]


# --- two that ask in the same moment ----------------------------------------------
class Dies(BaseException):
    """The tool, or its node, is gone."""


def interleave(schedule, dies=None):
    """Run take_turn on the nodes a and b, one call of the API at a time in the
    order of ``schedule``; then each to its end. (who has the turn, the
    annotations). ``dies``: (node, the call before which it is gone)."""
    notes = {"a": {}, "b": {}}
    go = {n: threading.Semaphore(0) for n in notes}
    back = threading.Semaphore(0)
    over, won, calls = set(), {}, {"a": 0, "b": 0}

    def step(name):
        """Let ``name`` make its next call, and wait until it is before another."""
        if name not in over:
            go[name].release()
            back.acquire()

    def upgrader(name):
        def call(answer):
            back.release()
            go[name].acquire()
            calls[name] += 1
            if dies == (name, calls[name]):
                raise Dies()
            return answer()

        def patch(changes):
            for key, value in changes.items():
                if value is None:
                    notes[name].pop(key, None)
                else:
                    notes[name][key] = value
            return True
        me = types.SimpleNamespace(
            host=types.SimpleNamespace(sleep=lambda seconds: None, log=print),
            _node_name=lambda: name, _role=lambda: "control",
            _kubeconfig=lambda: ku.ADMIN_KUBECONFIG,
            patch_annotations=lambda changes: call(lambda: patch(changes)))
        me._cluster_nodes = lambda: call(lambda: [
            {"metadata": {"name": n, "annotations": dict(notes[n])}} for n in notes])
        me._nodes_listed = lambda: (None, (me._cluster_nodes(), False))
        return me

    def run(name):
        state = {"hop": {"from": "v2.9.0", "to": "v2.9.1"}}
        try:
            ku.Upgrader.take_turn(upgrader(name), state)
        except (ku.NotYet, Dies):
            pass
        won[name] = bool(state["hop"].get("turn"))
        over.add(name)
        back.release()
    for name in notes:
        threading.Thread(target=run, args=(name,), daemon=True).start()
        back.acquire()
    for name in schedule:
        step(name)
        assert sum(won.values()) <= 1, schedule
    for name in notes:
        while name not in over:
            step(name)
    return [n for n in sorted(won) if won[n]], notes


@pytest.mark.parametrize("dies", [None] + [(n, i) for n in "ab" for i in (2, 3, 4)])
def test_two_that_ask_in_the_same_moment_never_both_have_it(dies):
    """Every order of their first calls, and a node that is gone in the middle."""
    results = set()
    for schedule in itertools.product("ab", repeat=8):
        winners, notes = interleave(schedule, dies)
        assert len(winners) <= 1, schedule
        for name, annotations in notes.items():
            left = name in winners or (dies and dies[0] == name)
            assert left or not annotations, ("left behind", schedule)
        results.add(tuple(winners))
    assert ("a",) in results or ("b",) in results
    if dies is None:
        assert results == {("a",), ("b",)} or results == {("a",), ("b",), ()}
        assert interleave("aaaabbbb")[0] == ["a"] and interleave("bbbbaaaa")[0] == ["b"]


# --- the first one stops in the middle ---------------------------------------------
def kubeadm_fails(node, after_the_control_plane):
    real = node._kubeadm

    def failing(cmd, args):
        if args[:2] == ["upgrade", "apply"]:
            if after_the_control_plane:
                proxy = node.kube_proxy
                real(cmd, args)
                node.kube_proxy = proxy
            return Proc(returncode=1, stderr="timed out")
        return real(cmd, args)
    node._kubeadm = failing
    return lambda: setattr(node, "_kubeadm", real)


@pytest.mark.parametrize("half", [False, True], ids=["before", "after kubeadm-config"])
@pytest.mark.parametrize("way_out", ["resume", "abandon", "node deleted"])
def test_kubeadm_stops_on_the_first_one(cluster, half, way_out):
    c = cluster(**THREE)
    heal = kubeadm_fails(c.c2, half)
    st = start_on_hold(c.c2)
    assert st["phase"] == "PRE_REBOOT"
    assert GATE not in c.c2.annotations and c.c2.annotations[PHASE] == "HOLD"
    assert c.c2.annotations[TURN] == NEW_KUBERNETES
    said = waits(c.c1)
    assert said.startswith(WAITS + "c2 makes its hop to v2.8.7, which stopped (HOLD). On c2 go on")
    assert "k4all-upgrade clear-hold --abandon" in said
    if way_out == "resume":
        heal()
        run_cli(c.c2, "clear-hold")
        assert run_cli(c.c2, "resume") == 0
        end(c.c2)
        rest, first = [c.c1, c.c3], []
    else:
        if way_out == "abandon":
            assert run_cli(c.c2, "clear-hold", "--abandon") == 0
            assert TURN not in c.c2.annotations
        else:
            c.nodes.remove(c.c2)
        rest, first = [c.c1, c.c3], ["apply"]
    for node in rest:
        hop(node, NEW_KUBERNETES)
    # the half of an apply is no apply: the next one runs it whole
    assert [kubeadm(node) for node in rest] == [first or ["node"], ["node"]]
    assert c.kubernetes["kube_proxy"].endswith("v1.36.9")
    if way_out == "abandon":
        heal()
        c.c2.calls.clear()
        hop(c.c2, NEW_KUBERNETES)
        assert kubeadm(c.c2) == ["node"]


def start_on_hold(node, to=NEW_KUBERNETES):
    node.write(ku.IMAGE_RELEASE_MANIFEST, yaml.safe_dump(of(to)))
    assert run_cli(node, "run", "--to", to, "--yes") == 1
    st = ku.load_state(node)
    assert st["hold"]
    return st


def test_a_hold_that_changed_nothing_gives_the_turn_back(cluster, monkeypatch):
    c = cluster(c1="control", c2="control")
    real = ku.Upgrader._download

    def no_registry(self, image):
        if self.host is c.c1:
            raise ku.UpgradeError("no route to the registry")
        return real(self, image)
    monkeypatch.setattr(ku.Upgrader, "_download", no_registry)
    assert start_on_hold(c.c1)["phase"] == "STAGE"
    assert TURN not in c.c1.annotations
    start(c.c2, NEW_KUBERNETES)
    assert kubeadm(c.c2) == ["apply"]

    # c1 goes on meanwhile: it has its image now, and waits at its start
    monkeypatch.setattr(ku.Upgrader, "_download", real)
    run_cli(c.c1, "clear-hold")
    assert run_cli(c.c1, "resume") == 0
    st = ku.load_state(c.c1)
    assert (st["phase"], st["hold"]) == ("PREFLIGHT", None)
    assert st["waiting"].startswith("one control plane at a time: c2 ")
    assert GATE not in c.c1.annotations and TURN not in c.c1.annotations
    assert c.c1.operator_replicas == 1 and kubeadm(c.c1) == []
    end(c.c2)
    assert run_cli(c.c1, "resume") == 0
    end(c.c1)
    assert kubeadm(c.c1) == ["node"]


def test_who_has_the_turn_keeps_it_while_another_one_asks(cluster, monkeypatch):
    # c1 looked before c2 wrote its turn, and wrote its own after c2 looked
    c = cluster(c1="control", c2="control")
    real, slept = ku.Upgrader.pre_reboot, []

    def meanwhile(self, state):
        c.c1.annotations[TURN] = NEW_KUBERNETES
        self.host.sleep = lambda seconds: (
            slept.append(seconds), c.c1.annotations.pop(TURN, None))
        return real(self, state)
    monkeypatch.setattr(ku.Upgrader, "pre_reboot", meanwhile)
    st = start(c.c2, NEW_KUBERNETES)
    assert (st["phase"], slept[0]) == ("REBOOT", ku.TURN_SECONDS)
    assert kubeadm(c.c2) == ["apply"] and c.c2.annotations[TURN] == NEW_KUBERNETES


def test_a_node_that_lost_its_turn_after_kubeadm_does_not_go_on(cluster):
    # its Node was deleted and made again, and another one took over
    c = cluster(c1="control", c2="control")
    heal = kubeadm_fails(c.c1, True)
    start_on_hold(c.c1)
    del c.c1.annotations[TURN]
    start(c.c2, NEW_KUBERNETES)
    heal()
    run_cli(c.c1, "clear-hold")
    c.c1.calls.clear()
    assert run_cli(c.c1, "resume") == 1
    st = ku.load_state(c.c1)
    assert st["phase"] == "PRE_REBOOT" and "c2 makes its hop" in st["hold"]["reason"]
    assert kubeadm(c.c1) == []
    end(c.c2)
    run_cli(c.c1, "clear-hold")
    assert run_cli(c.c1, "resume") == 0 and kubeadm(c.c1) == ["node"]


def test_a_silent_api_costs_no_turn(cluster):
    """`resume` in the middle of kubeadm, while the API server is away."""
    c = cluster(c1="control", c2="control")
    heal = kubeadm_fails(c.c1, True)
    start_on_hold(c.c1)
    real, asked = ku.Upgrader._list_nodes, []

    def list_nodes(self):
        asked.append(self.host.name)
        return (None, False) if silent(len(asked)) else real(self)
    ku.Upgrader._list_nodes = list_nodes
    try:
        silent = bool                           # it does not come back
        run_cli(c.c1, "clear-hold")
        assert run_cli(c.c1, "resume") == 1
        st = ku.load_state(c.c1)
        assert st["hold"]["reason"].startswith(ku.NO_NODES + " (still after ")
        assert st["hop"]["turn"] and c.c1.annotations[TURN] == NEW_KUBERNETES
        asked.clear()
        silent = lambda times: times < 3        # noqa: E731  it was starting
        heal()
        run_cli(c.c1, "clear-hold")
        assert run_cli(c.c1, "resume") == 0
    finally:
        ku.Upgrader._list_nodes = real
    waits(c.c2)
    end(c.c1)
    hop(c.c2, NEW_KUBERNETES)
    assert kubeadm(c.c2) == ["node"]


def test_the_first_one_goes_back_to_the_image_before(cluster):
    c = cluster(c1="control", c2="control")
    start(c.c1, NEW_KUBERNETES)
    c.c1.node_is_ready = False
    st = end(c.c1)
    assert st["phase"] == "ROLLBACK_REBOOT"
    c.c1.node_is_ready = True
    st = end(c.c1)
    assert st["hold"]["code"] == ku.REASON_ROLLBACK_REBOOTED
    assert c.c1.annotations[TURN] == NEW_KUBERNETES
    assert "which stopped (HOLD)" in waits(c.c2)
    # a person gives it up: its apply went through, so the next one follows
    assert run_cli(c.c1, "clear-hold", "--abandon") == 0
    hop(c.c2, NEW_KUBERNETES)
    assert kubeadm(c.c2) == ["node"]


def test_the_message_names_a_node_that_is_away_and_one_that_was_stopped():
    def says(ready=True, **annotations):
        return ku.turn_message({"metadata": {"name": "c1", "annotations": {
            TURN: Y, **annotations}}, "status": {"conditions": [
                {"type": "Ready", "status": str(ready)}]}})
    assert says(**{PHASE: "SYNC"}).endswith("c1 makes its hop to v2.8.6 (SYNC)")
    assert "Delete the Node of a machine" in says(ready=False, **{PHASE: "REBOOT"})
    assert "which stopped (STAGE)" in says(**{PHASE: "STAGE", REASON: ku.REASON_STOPPED})
    assert says().endswith("to v2.8.6")


# --- what the turn needs ------------------------------------------------------------
def test_without_the_api_nobody_takes_a_turn(cluster):
    c = cluster(c1="control", c2="control")
    c.c1.forbid_patch = True
    assert waits(c.c1).startswith("not yet: cannot write k4all.magesgate.com/upgrade-turn on Node c1")
    c.c1.forbid_patch = False
    hop(c.c1, NEW_KUBERNETES)


def test_a_turn_that_no_hop_has_goes_with_the_next_pass_of_the_agent(cluster):
    # killed between the annotation and the state file; or the API was away when
    # the hop was given up
    c = cluster(c1="control", c2="control")
    c.c1.annotations[TURN] = NEW_KUBERNETES
    waits(c.c2)
    assert run_cli(c.c1, "agent") == 0
    assert TURN not in c.c1.annotations
    hop(c.c2, NEW_KUBERNETES)


def test_a_control_plane_without_admin_conf_shows_its_turn(cluster):
    c = cluster(c1="control", c2="control")
    hop(c.c1, NEW_KUBERNETES)
    os.rename(c.c2.path(ku.ADMIN_KUBECONFIG), c.c2.path(ku.KUBELET_KUBECONFIG))
    c.c2.unschedulable = True
    start(c.c2, NEW_KUBERNETES)
    assert c.c2.annotations[TURN] == NEW_KUBERNETES and kubeadm(c.c2) == ["node"]
    assert any("cannot see whether another control plane is in a hop" in line
               for line in c.c2.logs)


# --- the hop into the first release with this tool ------------------------------------
def test_the_tool_before_still_needs_the_bootstrap_node(cluster, old):
    c = cluster(b1="bootstrap", c1="control")
    assert not (start(c.c1, NEW_KUBERNETES, old) or {}).get("hop")
    hop(c.b1, NEW_KUBERNETES, old, ku)
    hop(c.c1, NEW_KUBERNETES, old, ku)
    assert (kubeadm(c.b1), kubeadm(c.c1)) == (["apply"], ["node"])
    assert all(TURN not in node.annotations for node in c.nodes)


def test_an_apply_that_nobody_vouches_for_is_made_again(cluster, old):
    # the tool before does not write that its apply went through
    c = cluster(b1="bootstrap", c1="control")
    hop(c.b1, NEW_KUBERNETES, old, ku)
    hop(c.c1, NEW_KUBERNETES)
    assert kubeadm(c.c1) == ["apply"], "it does all that `upgrade node` does"
    assert any("nobody says that a kubeadm upgrade apply went through" in line
               for line in c.c1.logs)


# --- the components at the end ----------------------------------------------------------
@pytest.mark.parametrize("role", ["bootstrap", "control"])
def test_the_one_that_brings_the_components_looks_before_its_reboot(cluster, role):
    c = cluster(c1=role, c2="control")
    c.c1.release_manifest["status"]["conditions"] = [
        {"type": "Ready", "status": "False", "reason": "Held",
         "message": "held", "observedGeneration": 1}]
    held = []
    real = ku.Upgrader._components_held
    ku.Upgrader._components_held = lambda self, kc: held.append(self.host.name)
    try:
        start(c.c1, Y)
        end(c.c1)
        start(c.c2, Y)
    finally:
        ku.Upgrader._components_held = real
    assert held == ["c1"], "the second one brings none"
