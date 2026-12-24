"""A HOLD of PREFLIGHT is looked at again.

Lab, a node on v2.7.5: a deployment staged by hand put a hop on HOLD in its
preflight. Days later nothing was staged any more, the k4all-operator drained
the node and asked for the hop, and the saved HOLD still stopped it: nothing
looked again, and `status` did not say how old the HOLD was.

A hop that its own preflight refuses has not started: nothing was downloaded,
drained or changed. So whoever owns the plan looks again, as for a hop that
waits: the timer inside the window, the agent while upgrade-target asks for
the hop, `resume` by hand. Every other HOLD stays until `clear-hold`.
"""

import contextlib
import datetime
import io

import pytest

from conftest import Proc, ku, publish_graph, release, run_cli, write_graph

GRAPH = [
    release("v2.3.0", "minor", "v2.2.4", "1.35.10", "1.35", 43),
    release("v2.3.1", "patch", "v2.3.0", "1.35.10", "1.35", 43),
    release("v2.3.2", "patch", "v2.3.0", "1.35.10", "1.35", 43),
]
TUESDAY = datetime.datetime(2026, 11, 17, 10, 0)    # outside the window
SATURDAY = datetime.datetime(2026, 11, 21, 2, 45)   # inside it
FOREIGN = {"version": "v9.9.9", "kubernetes": "1.35.10",
           "image": "quay.io/someone/else:1"}
STAGED = ("another deployment is already staged (quay.io/someone/else:1); "
          "remove it before upgrading")

PHASE, MESSAGE = ku.ANNOTATION_PHASE, ku.ANNOTATION_MESSAGE
TARGET, DONE = ku.ANNOTATION_TARGET, ku.ANNOTATION_DONE


def state(host):
    return ku.load_state(host)


def switches(host):
    return [c for c in host.calls if c[:2] == ["bootc", "switch"]]


def finish(host):
    for _ in range(10):
        st = state(host)
        if not st or st["phase"] == "DONE" or st.get("hold"):
            return st
        run_cli(host, "resume")
    return state(host)


def status(host):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        run_cli(host, "status")
    return out.getvalue()


@pytest.fixture
def held(make_host):
    """A node on v2.3.0 whose hop to v2.3.1 is on HOLD in its preflight: a
    deployment that is not the hop's is staged."""
    def factory(mode, clock=SATURDAY):
        host = make_host(version="v2.3.0", kubernetes="1.35.10")
        write_graph(host, GRAPH[:2])
        publish_graph(host, GRAPH[:2])
        host.write(ku.CONFIG_FILE, "mode: %s\n" % {
            "operator": "managed", "run": "manual"}.get(mode, mode))
        host.staged = dict(FOREIGN)
        host.clock = clock
        if mode == "auto":
            assert run_cli(host, "auto") == 0
        elif mode == "operator":
            host.annotations[TARGET] = "v2.3.1"
            assert run_cli(host, "agent") == 1
        else:
            assert run_cli(host, "run", "--to", "v2.3.1", "--yes") == 1
        st = state(host)
        assert st["hold"]["reason"] == STAGED and st["hold"]["phase"] == "PREFLIGHT"
        assert st["hold"]["recheck"] is True and st["mode"] == mode
        assert not switches(host)
        host.clock += datetime.timedelta(days=4)
        return host
    return factory


# --- the cause is gone ---------------------------------------------------------
def test_the_timer_looks_again_inside_the_window(held):
    host = held("auto")
    host.clock = SATURDAY + datetime.timedelta(days=7)
    assert run_cli(host, "auto") == 0
    assert state(host)["hold"]["reason"] == STAGED, "the cause is still there"
    host.staged = None
    assert run_cli(host, "auto") == 0
    assert finish(host)["current"] == "v2.3.1"
    assert any("the cause of the HOLD is gone (on hold since 2026-11-21T02:45:00"
               in line for line in host.logs)


def test_the_timer_does_not_look_outside_the_window(held):
    host = held("auto")
    host.staged = None
    host.clock = TUESDAY
    calls = len(host.calls)
    assert run_cli(host, "auto") == 0
    assert state(host)["hold"]["reason"] == STAGED
    assert len(host.calls) == calls, "not even a look"


def test_the_agent_looks_again_while_the_target_asks_for_the_hop(held):
    """The lab's case: the operator asks for the hop, days after its HOLD."""
    host = held("operator", clock=TUESDAY)
    assert host.annotations[PHASE] == "HOLD"
    host.staged = None
    run_cli(host, "agent")
    st = finish(host)
    assert st["current"] == "v2.3.1" and not st.get("hold")
    run_cli(host, "agent")
    assert host.annotations[DONE] == "v2.3.1"


def test_the_agent_is_quiet_while_the_cause_is_there(held):
    """It asks every minute: no new plan, no line in the log, no write to
    the Node, and the HOLD keeps its date."""
    host = held("operator", clock=TUESDAY)
    before, logs, patches = state(host), list(host.logs), len(host.patches)
    for _ in range(3):
        host.clock += datetime.timedelta(minutes=1)
        assert run_cli(host, "agent") == 0
    after = state(host)
    assert after["hold"] == before["hold"] and after["history"] == before["history"]
    assert host.logs == logs and len(host.patches) == patches
    assert host.annotations[PHASE] == "HOLD"


def test_resume_by_hand_looks_again(held):
    host = held("run")
    assert run_cli(host, "resume") == 0
    assert state(host)["hold"]["reason"] == STAGED
    host.staged = None
    run_cli(host, "resume")
    assert finish(host)["current"] == "v2.3.1"


def test_resume_at_boot_starts_nothing(held):
    """A reboot for another reason must not start a hop."""
    host = held("run")
    host.staged = None
    assert run_cli(host, "resume", "--boot") == 0
    assert state(host)["hold"]["reason"] == STAGED and not switches(host)


def test_resume_keeps_the_rules_of_the_plans_owner(held):
    host = held("auto")
    host.staged = None
    host.clock = TUESDAY
    assert run_cli(host, "resume") == 0
    assert state(host)["hold"]["reason"] == STAGED, "the timer's plan, outside the window"
    host.clock = SATURDAY + datetime.timedelta(days=7)
    run_cli(host, "resume")
    assert finish(host)["current"] == "v2.3.1"


# --- the cause changed, or cannot be told ---------------------------------------
def test_another_cause_takes_the_place_of_the_first(held):
    host = held("run")
    host.staged = None
    host.free_gib = lambda p: 0.5
    assert run_cli(host, "resume") == 0
    hold = state(host)["hold"]
    assert hold["reason"].startswith("less than ") and hold["recheck"] is True
    assert hold["at"] == "2026-11-21T02:45:00", "on hold since the first one"
    assert not switches(host)


def test_a_preflight_that_cannot_look_now_proves_nothing(held):
    """bootc is busy: that wait comes before every check."""
    host = held("run")
    host.staged = None
    host.bootc_busy = True
    assert run_cli(host, "resume") == 0
    assert state(host)["hold"]["reason"] == STAGED
    assert state(host)["hold"]["at"] == "2026-11-21T02:45:00"
    assert "waiting" not in state(host)


SWITCH = "a CNI switch is in work (node k4all-node-1)"


@pytest.mark.parametrize("mode, look", [
    ("auto", "auto"), ("operator", "agent"), ("run", "resume")])
def test_a_hold_that_is_over_gives_way_to_the_wait_the_hop_meets(held, mode,
                                                                 look):
    """The cause is gone, and the preflight meets a wait behind it. The
    HOLD stayed, with the old cause and the old date: a week later `status`
    still said "another deployment is already staged", and nothing said
    what the hop really waited for."""
    host = held(mode, clock=SATURDAY)
    host.clock = SATURDAY + datetime.timedelta(days=7)
    host.staged = None
    host.annotations[ku.ANNOTATION_CNI_SWITCH] = "x"
    assert run_cli(host, look) == 0
    st = state(host)
    assert st["hold"] is None and st["waiting"] == SWITCH
    assert st["phase"] == "PREFLIGHT" and st["mode"] == mode
    assert host.annotations[PHASE] == "PREFLIGHT"
    assert host.annotations[MESSAGE] == "waiting: " + SWITCH
    assert any(line.startswith(
        "the cause of the HOLD is gone (on hold since 2026-11-21T02:45:00: "
        "another deployment is already staged") and SWITCH in line
        for line in host.logs)
    text = status(host)
    assert "already staged" not in text and "HOLD" not in text and SWITCH in text
    assert not switches(host)
    del host.annotations[ku.ANNOTATION_CNI_SWITCH]
    run_cli(host, look)
    assert finish(host)["current"] == "v2.3.1"


@pytest.fixture
def held_for_its_drain(make_host):
    """A control plane that drains itself, on HOLD for a pod its drain
    would refuse: that check comes after the waits of the preflight."""
    host = make_host(version="v2.3.0", kubernetes="1.35.10", role="control")
    host.node_count = 2
    write_graph(host, GRAPH[:2])
    publish_graph(host, GRAPH[:2])
    host.pods = [{"metadata": {"name": "debug", "namespace": "default"},
                  "spec": {"nodeName": "k4all-node-1"}}]
    host.clock = SATURDAY
    assert run_cli(host, "run", "--to", "v2.3.1", "--yes") == 1
    hold = state(host)["hold"]
    assert "declare no controller" in hold["reason"]
    assert hold["recheck"] is True and hold["afterWaits"] is True
    return host


def test_a_wait_does_not_end_a_hold_whose_check_comes_after_it(
        held_for_its_drain):
    """The preflight stopped at the wait: it did not look at the drain."""
    host = held_for_its_drain
    before = state(host)["hold"]
    host.annotations[ku.ANNOTATION_CNI_SWITCH] = "x"
    host.pods = []
    assert run_cli(host, "resume") == 0
    assert state(host)["hold"] == before and "waiting" not in state(host)
    del host.annotations[ku.ANNOTATION_CNI_SWITCH]
    assert run_cli(host, "resume") == 0
    assert finish(host)["current"] == "v2.3.1"


def test_the_mark_follows_the_cause(held_for_its_drain):
    """Another cause takes the place of the first: an early one is ended
    by a wait, a late one is not."""
    host = held_for_its_drain
    host.pods = []
    host.free_gib = lambda p: 0.5
    assert run_cli(host, "resume") == 0
    hold = state(host)["hold"]
    assert hold["reason"].startswith("less than ") and "afterWaits" not in hold
    host.free_gib = lambda p: 100.0
    host.annotations[ku.ANNOTATION_CNI_SWITCH] = "x"
    assert run_cli(host, "resume") == 0
    assert state(host)["hold"] is None and state(host)["waiting"] == SWITCH


def test_a_late_cause_in_place_of_an_early_one_gets_the_mark(make_host):
    """The other direction: on HOLD for a staged deployment, then that is
    gone and the drain would refuse a pod. The new HOLD is one that a wait
    does not end."""
    host = make_host(version="v2.3.0", kubernetes="1.35.10", role="control")
    host.node_count = 2
    write_graph(host, GRAPH[:2])
    publish_graph(host, GRAPH[:2])
    host.staged = dict(FOREIGN)
    host.clock = SATURDAY
    assert run_cli(host, "run", "--to", "v2.3.1", "--yes") == 1
    assert state(host)["hold"]["reason"] == STAGED
    assert "afterWaits" not in state(host)["hold"]
    host.staged = None
    host.pods = [{"metadata": {"name": "debug", "namespace": "default"},
                  "spec": {"nodeName": "k4all-node-1"}}]
    assert run_cli(host, "resume") == 0
    hold = state(host)["hold"]
    assert "declare no controller" in hold["reason"] and hold["afterWaits"] is True
    assert hold["at"] == "2026-11-21T02:45:00"
    host.annotations[ku.ANNOTATION_CNI_SWITCH] = "x"
    assert run_cli(host, "resume") == 0
    assert state(host)["hold"] == hold, "a wait in front of it proves nothing"


def test_a_budget_that_blocks_the_drain_is_a_late_cause(make_host):
    host = make_host(version="v2.3.0", kubernetes="1.35.10", role="control")
    host.node_count = 2
    write_graph(host, GRAPH[:2])
    publish_graph(host, GRAPH[:2])
    labels = {"cnpg.io/cluster": "app-pg", "role": "primary"}
    host.pdbs = [{"metadata": {"namespace": "db", "name": "app-pg-primary",
                               "generation": 1},
                  "spec": {"minAvailable": 1,
                           "selector": {"matchLabels": labels}},
                  "status": {"observedGeneration": 1, "disruptionsAllowed": 0,
                             "currentHealthy": 1, "desiredHealthy": 1,
                             "expectedPods": 1}}]
    host.pods = [{"metadata": {"namespace": "db", "name": "app-pg-1",
                               "labels": labels, "ownerReferences": [{
                                   "apiVersion": "apps/v1", "kind": "Cluster",
                                   "name": "x", "uid": "u", "controller": True}]},
                  "spec": {"nodeName": "k4all-node-1"},
                  "status": {"phase": "Running", "conditions": [
                      {"type": "Ready", "status": "True"}]}}]
    assert run_cli(host, "run", "--to", "v2.3.1", "--yes") == 1
    hold = state(host)["hold"]
    assert "allows no disruption" in hold["reason"] and hold["afterWaits"] is True
    host.annotations[ku.ANNOTATION_CNI_SWITCH] = "x"
    host.pdbs = []
    assert run_cli(host, "resume") == 0
    assert state(host)["hold"] == hold
    del host.annotations[ku.ANNOTATION_CNI_SWITCH]
    assert run_cli(host, "resume") == 0
    assert state(host)["hold"] is None and switches(host)


# --- the operator's plan and a graph that cannot be fetched -----------------------
def test_a_graph_that_cannot_be_fetched_keeps_the_held_plan(held):
    """One failed fetch, and the graph in the image does not list the target
    (it is newer than the image). The plan was closed as superseded; with
    the graph back the agent planned again and was on HOLD again with a new
    date, and exit 1: HOLD, wait, HOLD on the Node, and a ClusterUpgrade
    that went Failed, Progressing, Failed for a network blip."""
    host = held("operator", clock=TUESDAY)
    write_graph(host, GRAPH[:1])
    graph = host.urls.pop(ku.DEFAULT_CONFIG["graphUrl"])
    before, patches = state(host), len(host.patches)
    for _ in range(2):
        host.clock += datetime.timedelta(minutes=1)
        assert run_cli(host, "agent") == 0
        assert state(host)["hold"] == before["hold"]
        assert state(host)["history"] == before["history"]
        assert host.annotations[PHASE] == "HOLD"
        assert STAGED in host.annotations[MESSAGE]
    assert len(host.patches) == patches, "nothing new on the Node"
    host.urls[ku.DEFAULT_CONFIG["graphUrl"]] = graph
    host.clock += datetime.timedelta(minutes=1)
    assert run_cli(host, "agent") == 0
    assert state(host)["hold"] == before["hold"], "the same HOLD, the same date"
    host.staged = None
    run_cli(host, "agent")
    assert finish(host)["current"] == "v2.3.1"


def test_a_graph_that_cannot_be_fetched_keeps_only_the_plan_of_that_target(held):
    host = held("operator", clock=TUESDAY)
    write_graph(host, GRAPH[:1])
    host.urls.pop(ku.DEFAULT_CONFIG["graphUrl"])
    host.annotations[TARGET] = "v2.3.2"
    assert run_cli(host, "agent") == 0
    st = state(host)
    assert st["phase"] == "DONE" and not st.get("hold")
    assert st["history"][-1]["result"] == "superseded"


# --- the operator's plan when its target changes ----------------------------------
def test_a_target_that_is_gone_closes_the_held_plan(held):
    """Nothing started for it, so nothing is left to clear by hand."""
    host = held("operator", clock=TUESDAY)
    del host.annotations[TARGET]
    assert run_cli(host, "agent") == 0
    st = state(host)
    assert st["phase"] == "DONE" and not st.get("hold")
    assert st["history"][-1]["result"] == "target removed"
    assert PHASE not in host.annotations and MESSAGE not in host.annotations


def test_another_target_takes_the_place_of_the_held_hop(held):
    host = held("operator", clock=TUESDAY)
    write_graph(host, GRAPH)
    publish_graph(host, GRAPH)
    host.staged = None
    host.annotations[TARGET] = "v2.3.2"
    run_cli(host, "agent")
    assert finish(host)["current"] == "v2.3.2"


def test_the_operator_takes_over_a_hop_the_timer_left_on_hold(held):
    """As it takes over one that waits."""
    host = held("auto")
    host.staged = None
    host.clock = TUESDAY
    host.annotations[TARGET] = "v2.3.1"
    run_cli(host, "agent")
    st = finish(host)
    assert st["current"] == "v2.3.1" and st["mode"] == "operator"


# --- every other HOLD stays -------------------------------------------------------
def test_a_hold_after_the_preflight_is_not_looked_at_again(make_host):
    host = make_host(version="v2.3.0", kubernetes="1.35.10")
    write_graph(host, GRAPH[:2])
    host.write(ku.CONFIG_FILE, "mode: auto\n")
    bootc, broken = host._bootc, [True]
    host._bootc = lambda args: Proc(returncode=1, stderr="registry unreachable") \
        if broken[0] and args[:1] == ["switch"] else bootc(args)
    assert run_cli(host, "auto") == 0
    hold = state(host)["hold"]
    assert hold["phase"] != "PREFLIGHT" and "recheck" not in hold
    broken[0] = False
    calls = len(switches(host))
    host.clock += datetime.timedelta(days=7)
    assert run_cli(host, "auto") == 0
    assert run_cli(host, "resume") == 0
    assert state(host)["hold"] == hold and len(switches(host)) == calls
    assert "; " not in status(host).split("Since:")[1].splitlines()[0]
    # `clear-hold` is still the way
    assert run_cli(host, "clear-hold") == 0
    run_cli(host, "resume")
    assert finish(host)["current"] == "v2.3.1"


def test_a_plan_no_path_reaches_any_more_stays_on_hold(held):
    """It needs a decision: `clear-hold --abandon`."""
    host = held("run")
    host.staged = None
    st = state(host)
    upgrader = ku.Upgrader(host, ku.load_config(host))
    st["hold"] = None
    upgrader.hold(st, "no path leads to v2.3.1 any more")
    assert "recheck" not in state(host)["hold"]
    assert run_cli(host, "resume") == 0
    assert state(host)["hold"]["reason"] == "no path leads to v2.3.1 any more"
    assert not switches(host)


def test_clear_hold_still_clears_a_hold_of_the_preflight(held):
    host = held("run")
    host.staged = None
    assert run_cli(host, "clear-hold") == 0
    run_cli(host, "resume")
    assert finish(host)["current"] == "v2.3.1"


# --- what the admin reads -----------------------------------------------------------
@pytest.mark.parametrize("mode, who", [
    ("auto", "the timer looks again inside the window, or now: "
             "`k4all-upgrade resume`"),
    ("operator", "the agent looks again every minute while upgrade-target "
                 "asks for it"),
    ("run", "`k4all-upgrade resume` looks again"),
])
def test_status_says_since_when_and_who_looks_again(held, mode, who):
    host = held(mode, clock=TUESDAY if mode == "operator" else SATURDAY)
    at = "2026-11-17T10:00:00" if mode == "operator" else "2026-11-21T02:45:00"
    text = status(host)
    assert "HOLD:      %s\n" % STAGED in text
    assert "Since:     %s (PREFLIGHT); %s\n" % (at, who) in text
    assert any(line == "Fix the cause: %s" % who for line in host.logs)
