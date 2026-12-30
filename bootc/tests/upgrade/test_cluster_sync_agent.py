"""Managed mode: the k4all-operator asks for a cluster patch (k4all#300,
"Managed mode: the request and the answer").

The request reuses the annotations of ADR-0006: `upgrade-target: <cluster
patch>` on the Node of the sync node, with no cordon. The agent syncs it,
shows `upgrade-phase: SYNC`, and answers `upgrade-done: <cluster patch>`;
its `release` stays the image release. The operator chooses the sync node:
the agent takes the request on any node that has the admin kubeconfig.
"""

import datetime
import json

import pytest

from conftest import ku, publish_graph, run_cli
from test_cluster_sync import (  # noqa: F401  (cluster is a fixture)
    C, DONE, GRAPH, MESSAGE, NODE_PATCH, PHASE, R, REASON, RELEASE, TARGET,
    TUESDAY, cluster, cluster_release, logged, network, nothing_changed, other,
    patch, patch_manifest, state, sync_of, verdict)


@pytest.fixture
def managed(cluster):  # noqa: F811
    """A node in managed mode, outside the window, asked for v2.8.1."""
    def factory(target=C, **kwargs):
        host = cluster(mode="managed", **kwargs)
        host.clock = TUESDAY
        if target:
            host.annotations[TARGET] = target
        return host
    return factory


def agent(host):
    return run_cli(host, "agent")


def rejected(host):
    """HOLD with TargetRejected, and nothing done."""
    assert agent(host) == 0
    assert host.annotations[PHASE] == "HOLD"
    assert host.annotations[REASON] == "TargetRejected"
    assert DONE not in host.annotations
    assert nothing_changed(host) and sync_of(host) is None
    return host.annotations[MESSAGE]


def waiting(host):
    """A wait with its reason: no HOLD, no rejection, nothing done."""
    assert agent(host) == 0
    assert PHASE not in host.annotations and REASON not in host.annotations
    assert DONE not in host.annotations
    assert not host.applied_manifests and not host.rm_patches
    assert host.annotations[MESSAGE].startswith("waiting: ")
    return host.annotations[MESSAGE][len("waiting: "):]


# --- the request is taken ----------------------------------------------------
def test_the_agent_syncs_the_cluster_patch_the_operator_asks_for(managed):
    host = managed()
    assert agent(host) == 0
    assert cluster_release(host) == C
    assert sync_of(host)["phase"] == "DONE" and sync_of(host)["mode"] == "operator"
    assert host.annotations[DONE] == C
    assert host.annotations[RELEASE] == R, "release never names a cluster patch"
    assert PHASE not in host.annotations and MESSAGE not in host.annotations
    assert logged(host, "the cluster is now on v2.8.1")


def test_the_agent_syncs_a_prerelease_the_operator_asks_for_by_name(managed):
    """The rehearsal of a cluster patch: upgrade-target names v2.8.1-rc.1.
    No cluster takes a prerelease by itself (test_cluster_sync.py)."""
    rc = "v2.8.1-rc.1"
    host = managed(target=rc, patches=(rc,))
    assert agent(host) == 0
    assert cluster_release(host) == rc
    assert sync_of(host)["phase"] == "DONE" and sync_of(host)["release"] == rc
    assert host.annotations[DONE] == rc
    assert host.annotations[RELEASE] == R


def test_the_node_reports_sync_and_then_done(managed):
    host = managed()
    agent(host)
    phases = [p[PHASE] for p in host.patches if PHASE in p]
    assert phases == ["SYNC", None]
    done = [i for i, p in enumerate(host.patches) if p.get(DONE) == C]
    synced = [i for i, p in enumerate(host.patches) if p.get(PHASE) == "SYNC"]
    assert len(done) == 1 and synced[0] < done[0]
    applied = max(i for i, c in enumerate(host.calls)
                  if c[:1] == ["kubectl"] and c[3:5] == ["apply", "--server-side"])
    answered = min(i for i, c in enumerate(host.calls)
                   if c[:1] == ["kubectl"] and c[3:4] == ["patch"]
                   and '"%s": "%s"' % (DONE, C) in c[c.index("-p") + 1])
    assert applied < answered, "the components settled before upgrade-done"


def test_nothing_is_cordoned_drained_or_rebooted(managed):
    host = managed()
    agent(host)
    assert host.reboots == 0 and not host.unschedulable
    assert host.operator_scale_history == []
    assert ku.LABEL_DRAINING not in host.labels
    for argv in host.calls:
        assert argv[0] != "bootc" or argv[1] == "status", argv
        assert "drain" not in argv and "cordon" not in argv, argv


def test_the_request_does_not_make_the_sync_wait_for_itself(managed):
    """The upgrade-target on this node's own Node names the cluster patch
    being synced: it is the request, not another upgrade."""
    host = managed()
    host.extra_nodes = [other("worker-2")]
    assert agent(host) == 0
    assert cluster_release(host) == C and host.annotations[DONE] == C


def test_the_answer_stays_until_the_operator_removes_the_request(managed):
    host = managed()
    agent(host)
    agent(host)
    assert host.annotations[DONE] == C
    assert len(host.applied_manifests) == 1, "it is synced once"
    del host.annotations[TARGET]
    agent(host)
    assert DONE not in host.annotations and PHASE not in host.annotations
    assert sync_of(host)["phase"] == "DONE", "the state keeps what was synced"


def test_a_control_plane_takes_the_request(managed):
    """The operator chooses the sync node: the agent does not compute the
    rule, and takes the request on any node with the admin kubeconfig."""
    host = managed(role="control")
    host.extra_nodes = [other("kube-bootstrap-0", node_type="bootstrap")]
    assert agent(host) == 0
    assert cluster_release(host) == C and host.annotations[DONE] == C


def test_the_request_is_taken_outside_the_window_and_in_any_mode(cluster):  # noqa: F811
    for mode in ("auto", "manual", "managed"):
        host = cluster(mode=mode)
        host.clock = TUESDAY
        host.annotations[TARGET] = C
        assert agent(host) == 0
        assert host.annotations[DONE] == C, mode
        host.urls.clear()
        host.release_manifest = None


def test_a_cluster_already_on_the_cluster_patch_is_answered_at_once(managed):
    host = managed(runs=C)
    assert agent(host) == 0
    assert host.annotations[DONE] == C and host.annotations[RELEASE] == R
    assert not host.applied_manifests and not host.rm_patches
    assert state(host) is None
    assert logged(host, "agent: already on v2.8.1: upgrade-done")


def test_a_cluster_past_the_cluster_patch_is_answered_at_once(managed):
    host = managed(patches=("v2.8.1", "v2.8.2"), runs="v2.8.2")
    assert agent(host) == 0
    assert host.annotations[DONE] == C
    assert not host.applied_manifests and not host.rm_patches


def test_done_at_once_also_for_a_cluster_patch_that_is_blocked_now(managed):
    """A cluster on a blocked cluster patch stays on it."""
    host = managed(patches=(), runs=C)
    publish_graph(host, GRAPH, [patch(host, blocked=True)])
    assert agent(host) == 0
    assert host.annotations[DONE] == C and PHASE not in host.annotations


# --- a target the node cannot take: HOLD with TargetRejected -------------------
def test_a_worker_rejects_a_cluster_patch(managed):
    """A node without the admin kubeconfig."""
    host = managed(role="worker")
    assert rejected(host) == (
        "upgrade-target v2.8.1: v2.8.1 is a cluster patch: a control plane "
        "syncs it, and this node has no admin kubeconfig")


def test_a_blocked_cluster_patch_is_rejected(managed):
    host = managed(patches=())
    publish_graph(host, GRAPH, [patch(host, blocked=True)])
    assert rejected(host) == "upgrade-target v2.8.1: cluster patch v2.8.1 is blocked"


def test_a_cluster_patch_of_a_blocked_release_is_rejected(managed):
    """A blocked release blocks its cluster patches (k4all#300, section 1)."""
    host = managed(graph=[GRAPH[0], dict(GRAPH[1], blocked=True)])
    assert rejected(host) == ("upgrade-target v2.8.1: cluster patch v2.8.1 is "
                              "blocked with its image release v2.8.0")


def test_a_cluster_patch_of_another_image_release_is_rejected(managed):
    host = managed(patches=(), graph=GRAPH + [NODE_PATCH], target="v2.8.4")
    publish_graph(host, GRAPH + [NODE_PATCH], [patch(host, "v2.8.4", "v2.8.3")])
    assert rejected(host) == (
        "upgrade-target v2.8.4: cluster patch v2.8.4 is for nodes on v2.8.3, "
        "this node runs v2.8.0")


def test_a_cluster_patch_the_published_graph_does_not_list_is_rejected(managed):
    """Unknown against a published graph: as a release nobody published."""
    host = managed(target="v2.8.2")
    assert "not in the upgrade graph" in rejected(host)


def test_a_rejection_goes_away_with_the_target(managed):
    host = managed(role="worker")
    rejected(host)
    del host.annotations[TARGET]
    agent(host)
    assert PHASE not in host.annotations and REASON not in host.annotations
    assert MESSAGE not in host.annotations


# --- what must pass first: a wait, never a rejection ------------------------------
def test_a_graph_that_cannot_be_fetched_is_a_wait(managed):
    """The graph in the image may list the cluster patch, but it has no
    manifest for it."""
    host = managed()
    host.urls.clear()
    host.write(ku.LOCAL_GRAPH_FILE, json.dumps({
        "releases": GRAPH, "clusterPatches": [{"version": C, "imageRelease": R}]}))
    assert waiting(host) == (
        "cluster patch v2.8.1 waits: the upgrade graph cannot be fetched, and "
        "the graph in this image has no manifest for cluster patch v2.8.1")
    assert state(host) is None
    assert logged(host, "agent: waiting: cluster patch v2.8.1 waits")


def test_a_graph_that_cannot_be_fetched_and_an_image_older_than_the_patch(managed):
    """The image was built before the cluster patch: its graph does not list
    it at all. Still a wait."""
    host = managed()
    host.urls.clear()
    assert waiting(host) == ("the upgrade graph cannot be fetched, and the "
                             "graph in this image does not list v2.8.1")
    # the graph answers again: the sync runs
    publish_graph(host, GRAPH, [patch(host)])
    assert agent(host) == 0
    assert host.annotations[DONE] == C and MESSAGE not in host.annotations


def test_a_node_that_is_behind_is_a_wait(managed):
    host = managed()
    host.extra_nodes = [other("worker-2", "v2.7.8")]
    assert waiting(host) == ("cluster patch v2.8.1 waits: node worker-2 reports "
                             "v2.7.8, every node must run v2.8.0")
    sync = sync_of(host)
    assert (sync["phase"], sync["mode"], sync["hold"]) == ("PREFLIGHT", "operator", None)
    host.extra_nodes = [other("worker-2")]
    assert agent(host) == 0
    assert host.annotations[DONE] == C


@pytest.mark.parametrize("annotations,why", [
    ({PHASE: "STAGE"}, "node worker-2 is in an upgrade (phase STAGE)"),
    ({TARGET: "v2.8.3"}, "node worker-2 is asked for v2.8.3"),
    ({ku.ANNOTATION_CNI_SWITCH: "x"}, "a CNI switch is in work (node worker-2)"),
])
def test_another_large_thing_in_work_is_a_wait(managed, annotations, why):
    host = managed()
    host.extra_nodes = [other("worker-2", **annotations)]
    assert waiting(host) == "cluster patch v2.8.1 waits: " + why


def test_a_node_network_rollout_is_a_wait(managed):
    host = managed()
    host.network_bridges = [network("br1", "Applying")]
    assert waiting(host) == ("cluster patch v2.8.1 waits: NetworkBridge br1 is "
                             "being applied")


def test_a_cluster_release_the_graph_does_not_list_is_a_wait(managed):
    host = managed(runs="v2.8.0-rc.1")
    assert waiting(host) == (
        "cluster patch v2.8.1 waits: the cluster runs v2.8.0-rc.1, a release "
        "the upgrade graph does not list")


def test_a_manifest_that_cannot_be_fetched_is_a_wait(managed):
    host = managed(patches=())
    publish_graph(host, GRAPH, [patch(host, serve=False)])
    assert waiting(host).startswith(
        "cluster patch v2.8.1 waits: cannot fetch the manifest of cluster "
        "patch v2.8.1")


def test_a_sync_that_is_owed_is_a_wait(managed):
    host = managed()
    owed = {"release": R, "at": "2026-11-16T02:00:00"}
    host.write(ku.state_path(), json.dumps({
        "phase": "DONE", "current": R, "hop": None, "pending": [],
        "history": [], "syncPending": owed}))
    assert agent(host) == 0
    assert PHASE not in host.annotations and REASON not in host.annotations
    assert nothing_changed(host)
    assert sync_of(host)["waiting"] == ku.sync_pending_message(owed)
    assert ku.sync_pending_message(owed) in host.annotations[MESSAGE]


def test_the_operator_checked_before_it_asked(managed):
    """Its own verdict does not hold a sync it asks for."""
    host = managed()
    host.annotations[ku.ANNOTATION_DRAIN_READINESS] = verdict(host)
    assert agent(host) == 0
    assert host.annotations[DONE] == C


def test_a_wait_is_tried_again_every_pass_and_written_once(managed):
    host = managed()
    host.extra_nodes = [other("worker-2", "v2.7.8")]
    waiting(host)
    at, patches = state(host)["updatedAt"], len(host.patches)
    host.clock += datetime.timedelta(minutes=1)
    waiting(host)
    assert state(host)["updatedAt"] == at and len(host.patches) == patches


def test_a_request_that_goes_away_while_it_waits_leaves_nothing(managed):
    host = managed()
    host.extra_nodes = [other("worker-2", "v2.7.8")]
    waiting(host)
    del host.annotations[TARGET]
    assert agent(host) == 0
    assert sync_of(host) is None and MESSAGE not in host.annotations
    # and nothing starts it later
    host.extra_nodes = []
    agent(host)
    assert nothing_changed(host)


# --- a failure is HOLD, with no TargetRejected -----------------------------------------
def test_a_sync_that_fails_is_hold_with_its_message(managed):
    host = managed()
    host.components_after_sync = "Upgrading"
    assert agent(host) == 1
    assert host.annotations[PHASE] == "HOLD"
    assert host.annotations[MESSAGE] == (
        "cluster patch v2.8.1: components still reconciling after 45 minutes: "
        "traefik")
    assert REASON not in host.annotations, "a HostHold, not a rejection"
    assert DONE not in host.annotations
    # the next passes change nothing: `resume` tries again
    applies = len(host.applied_manifests)
    assert agent(host) == 0
    assert host.annotations[PHASE] == "HOLD" and DONE not in host.annotations
    assert len(host.applied_manifests) == applies
    host.components_after_sync = "Installed"
    host._refresh_status()
    assert run_cli(host, "resume") == 0
    assert host.annotations[DONE] == C and PHASE not in host.annotations


def test_a_sync_that_was_interrupted_goes_on_while_it_is_asked_for(managed):
    host = managed()
    host.write(ku.state_path(), json.dumps({
        "phase": "DONE", "current": R, "hop": None, "pending": [], "history": [],
        "clusterSync": {"release": C, "imageRelease": R, "from": R,
                        "mode": "operator", "phase": "SYNC", "applied": False,
                        "waiting": None, "hold": None, "at": "2026-11-17T09:00:00"}}))
    assert agent(host) == 0
    assert cluster_release(host) == C and host.annotations[DONE] == C


def interrupted(host, mode="run", **sync):
    """What a sync leaves when its process dies at SYNC."""
    host.write(ku.state_path(), json.dumps({
        "phase": "DONE", "current": R, "hop": None, "pending": [], "history": [],
        "clusterSync": dict({
            "release": C, "imageRelease": R, "from": R, "mode": mode,
            "phase": "SYNC", "applied": False, "waiting": None, "hold": None,
            "at": "2026-11-17T09:00:00"}, **sync)}))
    return host


@pytest.mark.parametrize("mode, target", [
    ("run", None),          # the session of `run --yes` dropped
    ("auto", None),
    ("operator", C),        # the operator still asks for it
])
def test_the_agent_goes_on_with_an_interrupted_sync(managed, mode, target):
    """The agent holds the node's lock, so no process owns a sync that is at
    SYNC. Nothing else went on with it: the Node said SYNC for ever and no
    hop started on this node."""
    host = interrupted(managed(target=target), mode)
    host.annotations[PHASE] = "SYNC"
    assert agent(host) == 0
    assert cluster_release(host) == C and sync_of(host)["phase"] == "DONE"
    assert [h["result"] for h in state(host)["history"]] == ["synced"]
    assert logged(host, "agent: the sync of cluster patch v2.8.1 was "
                        "interrupted: it goes on")
    assert PHASE not in host.annotations and REASON not in host.annotations
    if target:
        # the next pass answers the request
        assert agent(host) == 0
        assert host.annotations[DONE] == C


def test_a_hop_the_operator_asks_for_is_not_rejected_for_an_interrupted_sync(managed):
    """It was answered with TargetRejected, "the sync of cluster patch
    v2.8.1 has started on this node and has not ended", for as long as
    nobody ran `resume`. Now the sync gets its try first. The request for
    the hop is work on this node, so the sync, whose manifest is not
    written, steps back and waits; then the hop starts, and its own sync
    carries the pins."""
    host = interrupted(managed(graph=GRAPH + [NODE_PATCH], target="v2.8.3"))
    host.annotations[ku.ANNOTATION_CORDONED] = "true"
    host.annotations[PHASE] = "SYNC"
    assert agent(host) == 0
    assert REASON not in host.annotations and nothing_changed(host)
    waits = sync_of(host)
    assert waits["phase"] == "PREFLIGHT" and waits["waiting"]
    assert PHASE not in host.annotations, "the Node no longer says SYNC"
    agent(host)
    assert state(host)["hop"]["to"] == "v2.8.3"
    assert REASON not in host.annotations


def test_an_interrupted_sync_nobody_asks_for_any_more_is_a_hold(managed):
    """The operator asked, nothing was written in the manifest, and the
    request is gone (a ClusterUpgrade that was cancelled): a person
    decides, and the Node says HOLD instead of SYNC."""
    host = interrupted(managed(target=None), "operator")
    host.annotations[PHASE] = "SYNC"
    assert agent(host) == 1
    assert nothing_changed(host)
    on_hold = sync_of(host)
    assert on_hold["phase"] == "SYNC" and on_hold["hold"]["reason"].startswith(
        "the sync was interrupted before the manifest was written, and the "
        "k4all-operator no longer asks for it")
    assert host.annotations[PHASE] == "HOLD"
    assert host.annotations[MESSAGE].startswith("cluster patch v2.8.1: the sync "
                                                "was interrupted")
    # it stays so, quietly
    lines = len(host.logs)
    assert agent(host) == 0 and len(host.logs) == lines
    assert host.annotations[PHASE] == "HOLD"
    # `resume` goes on with it
    assert run_cli(host, "resume") == 0
    assert cluster_release(host) == C and sync_of(host)["phase"] == "DONE"


def test_clear_hold_abandon_forgets_that_sync(managed):
    host = interrupted(managed(target=None), "operator")
    assert agent(host) == 1
    assert run_cli(host, "clear-hold", "--abandon") == 0
    assert sync_of(host) is None and nothing_changed(host)
    assert agent(host) == 0
    assert PHASE not in host.annotations


def test_an_interrupted_sync_that_reached_the_cluster_goes_on(managed):
    """The operator no longer asks, but the manifest is written: only the
    end of the sync says whether its components settle."""
    host = interrupted(managed(target=None), "operator")
    host.release_manifest = patch_manifest(C)
    host._refresh_status()
    assert agent(host) == 0
    assert not host.applied_manifests
    done = sync_of(host)
    assert done["phase"] == "DONE" and done["applied"] is True
    assert [h["result"] for h in state(host)["history"]] == ["synced"]


def test_the_agent_fails_its_pass_on_a_hold_of_the_sync(managed):
    """The unit shows as failed, as for a hop."""
    host = managed()
    host.components_after_sync = "Upgrading"
    assert agent(host) == 1
    assert sync_of(host)["hold"] and host.annotations[PHASE] == "HOLD"
    assert DONE not in host.annotations
    host = interrupted(managed(target=C), "operator")
    host.components_after_sync = "Upgrading"
    assert agent(host) == 1
    assert sync_of(host)["hold"]


def test_a_hop_the_operator_asks_for_supersedes_a_held_sync(managed):
    host = managed()
    host.components_after_sync = "Upgrading"
    assert agent(host) == 1
    host.components_after_sync = "Installed"
    publish_graph(host, GRAPH + [NODE_PATCH], [patch(host)])
    host.annotations[TARGET] = "v2.8.3"
    host.annotations[ku.ANNOTATION_CORDONED] = "true"
    agent(host)
    st = state(host)
    assert st["hop"]["to"] == "v2.8.3" and "clusterSync" not in st
    assert st["mode"] == "operator"


# --- what the Node says, from the state alone --------------------------------------------
def report(sync, target=None, **kwargs):
    st = {"phase": "DONE", "current": R, "hop": None, "pending": [],
          "clusterSync": dict({"release": C, "imageRelease": R, "from": R,
                               "mode": "auto", "applied": False, "waiting": None,
                               "hold": None}, **sync)}
    return ku.node_report(st, "bootstrap", target=target, **kwargs)


def test_the_report_of_each_phase_of_a_cluster_sync():
    waits = report({"phase": "PREFLIGHT", "waiting": "nodes not Ready: w"})
    assert (waits[PHASE], waits[REASON]) == (None, None)
    assert waits[MESSAGE] == "waiting: cluster patch v2.8.1 waits: nodes not Ready: w"
    running = report({"phase": "SYNC"})
    assert (running[PHASE], running[MESSAGE], running[REASON]) == (
        "SYNC", None, ku.REASON_APPLYING)
    held = report({"phase": "SYNC", "applied": True,
                   "hold": {"reason": "components failed after the sync: x"}})
    assert (held[PHASE], held[REASON]) == ("HOLD", None)
    assert held[MESSAGE] == "cluster patch v2.8.1: components failed after the sync: x"
    done = report({"phase": "DONE", "applied": True})
    assert (done[PHASE], done[MESSAGE], done[REASON]) == (None, None, None)
    for want in (waits, running, held, done):
        assert want[RELEASE] == R


def test_upgrade_done_names_the_cluster_patch_only_when_it_is_synced():
    for sync in ({"phase": "PREFLIGHT", "waiting": "x"}, {"phase": "SYNC"},
                 {"phase": "SYNC", "hold": {"reason": "x"}}):
        assert DONE not in report(sync, target=C), sync
    assert report({"phase": "DONE"}, target=C)[DONE] == C
    assert report({"phase": "DONE"}, target="2.8.1")[DONE] == C
    assert report({"phase": "DONE"}, target=None)[DONE] is None
    assert DONE not in report({"phase": "DONE"}, target="v2.8.2")
    # the release the node boots is still answered as before
    assert report({"phase": "DONE"}, target=R)[DONE] == R
    assert report({"phase": "SYNC"}, target=R)[DONE] == R


def test_a_rejected_target_shows_before_a_held_sync():
    held = report({"phase": "SYNC", "hold": {"reason": "x"}}, target="v9.9.9",
                  problem="upgrade-target v9.9.9: not in the upgrade graph")
    assert held[REASON] == "TargetRejected"
    assert held[MESSAGE].startswith("upgrade-target v9.9.9")


# --- clear-hold --abandon of a sync the operator asked for ---------------------------
ABANDONED = ("the sync of cluster patch v2.8.1 abandoned with `k4all-upgrade "
             "clear-hold --abandon`; it was on hold: ")


def work_done(host):
    """What the tool wrote to the cluster's ReleaseManifest so far."""
    return len(host.applied_manifests), len(host.rm_patches)


def held_for_the_operator(managed, applied):
    """The operator's sync on HOLD: before the manifest was written (the new
    operator never came up), or after it (the components never settled)."""
    host = managed()
    if applied:
        host.components_after_sync = "Upgrading"
    else:
        host.operator_adopts = False
    assert agent(host) == 1
    sync = sync_of(host)
    assert sync["hold"] and sync["applied"] is applied
    assert host.annotations[PHASE] == "HOLD"
    host.operator_adopts = True         # what stopped it is fixed or passing
    host.components_after_sync = "Installed"
    host._refresh_status()
    return host


@pytest.mark.parametrize("applied", [False, True])
def test_an_abandoned_sync_of_the_operator_stays_abandoned(managed, applied):
    """The target stayed on the Node, so a minute later the agent started
    the sync again: it applied the cluster patch the admin had just told
    the node to forget, or, when the manifest was written already, answered
    upgrade-done for a sync whose components had failed."""
    host = held_for_the_operator(managed, applied)
    work = work_done(host)
    assert run_cli(host, "clear-hold", "--abandon") == 0
    assert TARGET not in host.annotations, "the request is taken off the Node"
    st = state(host)
    assert "clusterSync" not in st
    assert st["abandoned"]["target"] == C and st["abandoned"]["targetRemoved"]
    assert st["history"][-1]["result"] == "abandoned"
    assert host.annotations[PHASE] == "ABANDONED"
    assert host.annotations[MESSAGE].startswith(ABANDONED)
    for _ in range(3):
        assert agent(host) == 0
        assert sync_of(host) is None and DONE not in host.annotations
        assert work_done(host) == work
        assert host.annotations[PHASE] == "ABANDONED"
    assert cluster_release(host) == (C if applied else R)


@pytest.mark.parametrize("api_down", [False, True])
def test_the_request_and_abandoned_change_in_one_patch(managed, api_down):
    """The k4all-operator reads a target that is gone, with no ABANDONED on
    the Node, as a cluster step that ended well, also when the manifest
    already names the cluster patch. The two are one patch."""
    host = held_for_the_operator(managed, applied=True)
    host.apiserver_up = not api_down
    assert run_cli(host, "clear-hold", "--abandon") == 0
    host.apiserver_up = True
    if api_down:
        assert agent(host) == 0
    removal, = [p for p in host.patches if TARGET in p and p[TARGET] is None]
    assert removal[PHASE] == "ABANDONED"
    assert removal[MESSAGE].startswith(ABANDONED)
    # an upgrade-done left on the Node must not stand next to ABANDONED
    assert DONE in removal and removal[DONE] is None
    assert DONE not in host.annotations


def test_the_operator_asks_again_after_an_abandon(managed):
    """A target written after the removal is a new request."""
    host = held_for_the_operator(managed, applied=False)
    run_cli(host, "clear-hold", "--abandon")
    agent(host)
    host.annotations[TARGET] = C
    assert agent(host) == 0
    assert cluster_release(host) == C and sync_of(host)["phase"] == "DONE"
    assert "abandoned" not in state(host)
    assert PHASE not in host.annotations
    assert agent(host) == 0
    assert host.annotations[DONE] == C


def test_a_target_that_cannot_be_removed_now_is_removed_by_the_agent(managed):
    """The API does not answer when the admin abandons: the agent's next
    pass removes the target, and still does not sync."""
    host = held_for_the_operator(managed, applied=False)
    host.apiserver_up = False
    assert run_cli(host, "clear-hold", "--abandon") == 0
    assert host.annotations[TARGET] == C
    assert state(host)["abandoned"]["targetRemoved"] is False
    host.apiserver_up = True
    work = work_done(host)
    assert agent(host) == 0
    assert TARGET not in host.annotations
    assert state(host)["abandoned"]["targetRemoved"] is True
    assert sync_of(host) is None and work_done(host) == work


def test_a_sync_of_run_that_the_operator_asks_for_too_is_abandoned_the_same(managed):
    host = managed()
    host.operator_adopts = False
    assert run_cli(host, "run", "--yes", "--to", C) == 1
    assert sync_of(host)["mode"] == "run" and sync_of(host)["hold"]
    host.operator_adopts = True
    host._refresh_status()
    work = work_done(host)
    assert run_cli(host, "clear-hold", "--abandon") == 0
    assert TARGET not in host.annotations
    assert agent(host) == 0
    assert sync_of(host) is None and work_done(host) == work


def test_a_waiting_sync_of_the_operator_is_abandoned_the_same(managed):
    host = managed()
    host.extra_nodes = [other("worker-2", "v2.7.8")]
    waiting(host)
    assert sync_of(host)["phase"] == "PREFLIGHT"
    assert run_cli(host, "clear-hold", "--abandon") == 0
    assert TARGET not in host.annotations and sync_of(host) is None
    assert state(host)["history"] == [], "it never started"
    assert agent(host) == 0
    assert sync_of(host) is None


def test_a_sync_nobody_asked_the_node_for_leaves_no_abandoned_mark(cluster):  # noqa: F811
    """The timer's sync, on HOLD: as before. Nothing is on the Node to take
    off, and the timer takes the cluster patch again in its window."""
    host = cluster()
    host.operator_adopts = False
    run_cli(host, "auto")
    assert sync_of(host)["hold"]
    assert run_cli(host, "clear-hold", "--abandon") == 0
    st = state(host)
    assert "abandoned" not in st and "clusterSync" not in st
    assert PHASE not in host.annotations
