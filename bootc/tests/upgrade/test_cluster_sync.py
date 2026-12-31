"""The sync of a cluster patch on the host (k4all#300, section 3).

A cluster patch has no OS image. The sync node fetches its ReleaseManifest,
checks it against the sha256 of the upgrade graph and syncs it, with no
drain and no reboot. Before the sync starts everything is a wait: nothing
changed, and the next pass tries again. Once it started a failure is a HOLD
of the cluster sync, never a rollback.

The agent's side (a request of the k4all-operator) is in
test_cluster_sync_agent.py; who the sync node is, in test_sync_node.py.
"""

import contextlib
import datetime
import hashlib
import io
import json
import os

import pytest
import yaml

from conftest import ku, publish_graph, release, run_cli, write_graph

R, C = "v2.8.0", "v2.8.1"
GRAPH = [
    release("v2.7.8", "patch", "v2.7.0", "1.36.8", "1.36", 45),
    release(R, "minor", "v2.7.8", "1.36.8", "1.36", 45, syncManifest=True),
]
NODE_PATCH = release("v2.8.3", "patch", R, "1.36.8", "1.36", 45,
                     syncManifest=True)
URL = "https://releases.example/%s/k4all-release.yaml"
TUESDAY = datetime.datetime(2026, 11, 17, 10, 0)    # outside the window

PHASE, MESSAGE = ku.ANNOTATION_PHASE, ku.ANNOTATION_MESSAGE
REASON, DONE = ku.ANNOTATION_REASON, ku.ANNOTATION_DONE
RELEASE, TARGET = ku.ANNOTATION_RELEASE, ku.ANNOTATION_TARGET
NODE_TYPE = ku.ANNOTATION_NODE_TYPE


def manifest(version, operator="v0.8.0", traefik="39.0.0", kube_vip="v1.3.1"):
    return {"apiVersion": "k4all.magesgate.com/v1alpha1",
            "kind": "ReleaseManifest", "metadata": {"name": "k4all"},
            "spec": {"osImage": {"name": "k4all-bootc", "imageTag": version},
                     "components": {
                         "k4all-operator": {"version": operator},
                         "kube-vip": {"version": kube_vip,
                                      "management": "Unmanaged"},
                         "traefik": {"version": traefik}}}}


def patch_manifest(version):
    """The manifest a cluster patch ships: a new operator and a new Traefik."""
    return manifest(version, operator="v0.8.1", traefik="39.0.1")


def patch(host, version=C, image=R, doc=None, serve=True, **extra):
    """The graph's entry of a cluster patch. The host can fetch its
    manifest, unless ``serve`` is False."""
    data = yaml.safe_dump(doc or patch_manifest(version)).encode()
    url = URL % version
    if serve:
        host.urls[url] = data
    return dict({"version": version, "imageRelease": image, "manifest": url,
                 "manifestSha256": hashlib.sha256(data).hexdigest()}, **extra)


def other(name, node_release=R, node_type="worker", ready=True, **annotations):
    """Another Node of the cluster."""
    ann = {NODE_TYPE: node_type}
    if node_release:
        ann[RELEASE] = node_release
    ann.update(annotations)
    labels = {} if node_type == "worker" else {ku.LABEL_CONTROL_PLANE: ""}
    return {"metadata": {"name": name, "annotations": ann, "labels": labels},
            "status": {"conditions": [
                {"type": "Ready", "status": "True" if ready else "False"}]}}


@pytest.fixture
def cluster(make_host):
    """A node on v2.8.0 whose cluster runs v2.8.0's manifest, inside the
    window, with a published graph that lists the cluster patch v2.8.1."""
    def factory(version=R, role="bootstrap", mode="auto", graph=GRAPH,
                patches=(C,), runs=None):
        host = make_host(version=version, kubernetes="1.36.8", role=role)
        write_graph(host, graph)
        host.write(ku.CONFIG_FILE, "mode: %s\n" % mode)
        host.write(ku.IMAGE_RELEASE_MANIFEST, yaml.safe_dump(manifest(version)))
        host.release_manifest = manifest(runs or version)
        host._refresh_status()
        host.annotations.update({RELEASE: version, NODE_TYPE: role})
        if role != "worker":
            host.labels[ku.LABEL_CONTROL_PLANE] = ""
        publish_graph(host, graph, [patch(host, v) for v in patches])
        return host
    return factory


def state(host):
    return ku.load_state(host)


def sync_of(host):
    return (state(host) or {}).get("clusterSync")


def cluster_release(host):
    return host.release_manifest["spec"]["osImage"]["imageTag"]


def nothing_changed(host):
    """No write reached the cluster's ReleaseManifest."""
    return not host.applied_manifests and not host.rm_patches \
        and cluster_release(host) == R


def logged(host, text):
    return any(text in line for line in host.logs)


def printed(host, *argv):
    """(rc, what the command printed). Of `plan`, without the Readiness:
    lines, which are the same as for a hop."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = run_cli(host, *argv)
    text = out.getvalue()
    if argv[0] == "plan":
        text = "".join(line for line in text.splitlines(True)
                       if not line.startswith("Readiness:"))
    return rc, text


def upgrader(host):
    return ku.Upgrader(host, ku.load_config(host))


# --- which cluster patch ----------------------------------------------------
def graph_of(patches, releases=GRAPH):
    loaded = ku.load_graph({"releases": releases})
    return ku.Graph(loaded, ku.load_cluster_patches(
        {"clusterPatches": patches}, loaded), published=True)


def entry(version, image=R, **extra):
    return dict({"version": version, "imageRelease": image,
                 "manifest": URL % version, "manifestSha256": "a" * 64}, **extra)


def chosen(patches, node=R, runs=R, releases=GRAPH):
    got, why = ku.choose_cluster_patch(graph_of(patches, releases), node, runs)
    return (got.version if got else None), why


def test_the_newest_cluster_patch_of_the_nodes_release_is_chosen():
    patches = [entry("v2.8.1"), entry("v2.8.2")]
    assert chosen(patches) == ("v2.8.2", None), "the ones in between are skipped"
    assert chosen(patches, runs="v2.8.1") == ("v2.8.2", None)
    assert chosen(patches, runs="v2.8.2") == (None, None), "nothing is ahead"
    assert chosen([]) == (None, None)


def test_a_blocked_cluster_patch_is_skipped_and_the_next_one_takes_over():
    """R-9."""
    patches = [entry("v2.8.1"), entry("v2.8.2", blocked=True)]
    assert chosen(patches) == ("v2.8.1", None)
    assert chosen(patches + [entry("v2.8.4")]) == ("v2.8.4", None)
    assert chosen([entry("v2.8.1", blocked=True)]) == (None, None)


def test_a_cluster_on_a_blocked_cluster_patch_stays_and_is_offered_the_next():
    """R-9."""
    patches = [entry("v2.8.1", blocked=True)]
    assert chosen(patches, runs="v2.8.1") == (None, None)
    assert chosen(patches + [entry("v2.8.2")], runs="v2.8.1") == ("v2.8.2", None)


BLOCKED_IMAGE = [GRAPH[0], dict(GRAPH[1], blocked=True)]


# --- a prerelease is taken only by name -----------------------------------------------
RC = "v2.8.1-rc.1"


def test_a_prerelease_is_never_the_newest_cluster_patch():
    """A rehearsal entry that reached a graph real clusters read is not
    synced by them."""
    assert chosen([entry(RC)]) == (None, None)
    assert chosen([entry("v2.8.1"), entry("v2.8.2-rc.1")]) == ("v2.8.1", None), \
        "the next one that is no prerelease takes over"
    assert chosen([entry("v2.8.1"), entry("v2.8.2-rc.1")], runs="v2.8.1") \
        == (None, None)
    # a cluster that runs a prerelease: the next prerelease is by name too,
    # the release itself follows
    assert chosen([entry(RC), entry("v2.8.1-rc.2")], runs=RC) == (None, None)
    assert chosen([entry(RC), entry("v2.8.1-rc.2"), entry("v2.8.1")], runs=RC) \
        == ("v2.8.1", None)
    # with nothing but a prerelease ahead, an unlisted release is no wait
    assert chosen([entry(RC)], runs="v2.8.0-rc.9") == (None, None)
    patches = ku.load_cluster_patches(
        {"clusterPatches": [entry(RC), entry("v2.8.1")]},
        ku.load_graph({"releases": GRAPH}))
    assert [p.prerelease for p in patches] == [True, False]
    assert ku.next_cluster_patch(patches[:1], R, R) is None
    assert ku.next_cluster_patch(patches, R, R).version == "v2.8.1"


def test_a_prerelease_is_never_what_may_be_ahead(cluster):
    """`run` on a cluster whose release cannot be read ends with 3 when a
    cluster patch may be ahead. A prerelease never is."""
    host = cluster(mode="manual", patches=(RC,))
    host.release_manifest = None
    assert run_cli(host, "run", "--yes") == 0
    assert logged(host, "v2.8.0 is already the latest reachable release")


@pytest.mark.parametrize("mode", ["auto", "manual", "managed"])
def test_no_cluster_takes_a_prerelease_by_itself(cluster, mode):
    host = cluster(mode=mode, patches=(RC,))
    assert run_cli(host, "auto") == 0
    assert run_cli(host, "agent") == 0
    assert run_cli(host, "resume") == 0
    assert nothing_changed(host) and sync_of(host) is None
    assert MESSAGE not in host.annotations and PHASE not in host.annotations
    rc, text = printed(host, "plan")
    assert (rc, text) == (0, "v2.8.0 is already the latest reachable release\n")
    rc, text = printed(host, "status")
    assert "rc" not in text
    if mode == "manual":
        assert run_cli(host, "run", "--yes") == 0
        assert nothing_changed(host)


def test_run_syncs_a_prerelease_that_is_asked_for_by_name(cluster):
    """The rehearsal: `run --to` names it."""
    host = cluster(mode="manual", patches=(RC, "v2.8.1-rc.2"))
    rc, text = printed(host, "plan", "--to", RC)
    assert rc == 0 and text.startswith(
        "v2.8.0 -> v2.8.1-rc.1  [cluster patch] manifest sync, no reboot")
    assert run_cli(host, "run", "--yes", "--to", RC) == 0
    assert cluster_release(host) == RC
    assert sync_of(host)["release"] == RC and sync_of(host)["phase"] == "DONE"
    # the next prerelease is not taken by itself either
    assert run_cli(host, "run", "--yes") == 0
    assert run_cli(host, "auto") == 0
    assert cluster_release(host) == RC
    assert run_cli(host, "run", "--yes", "--to", "v2.8.1-rc.2") == 0
    assert cluster_release(host) == "v2.8.1-rc.2"


def test_the_release_follows_its_prerelease_by_itself(cluster):
    host = cluster(mode="manual", patches=(RC, C))
    assert run_cli(host, "run", "--yes", "--to", RC) == 0
    assert cluster_release(host) == RC
    host.write(ku.CONFIG_FILE, "mode: auto\n")
    assert run_cli(host, "auto") == 0
    assert cluster_release(host) == C


def test_a_prerelease_on_hold_is_left_to_the_one_who_asked(cluster):
    """Its sync was asked for by hand and is on hold: the timer's pass finds
    no cluster patch of its own, and neither drops that one nor tries it."""
    host = cluster(mode="auto", patches=(RC,))
    host.operator_adopts = False        # the new operator never comes up
    assert run_cli(host, "run", "--yes", "--to", RC) == 1
    on_hold = sync_of(host)
    assert on_hold["release"] == RC and on_hold["hold"]
    host.operator_adopts = True
    lines = len(host.logs)
    assert run_cli(host, "auto") == 0
    assert sync_of(host) == on_hold and len(host.logs) == lines
    # `resume` by hand tries it again, by its name
    host._refresh_status()
    assert run_cli(host, "resume") == 0
    assert cluster_release(host) == RC


def test_a_blocked_release_blocks_its_cluster_patches():
    """k4all#300, section 1, on the node too: build-graph.py publishes no
    such graph, but a cluster without internet reads a copy somebody keeps
    by hand."""
    assert chosen([entry(C)], releases=BLOCKED_IMAGE) == (None, None)
    assert chosen([entry(C)]) == (C, None), "the same entry, on a release that is not"
    patches = graph_of([entry(C)], BLOCKED_IMAGE).cluster_patches
    assert ku.next_cluster_patch(patches, R, R) is None
    assert patches[0].blocked is False and patches[0].withdrawn() == (
        "cluster patch v2.8.1 is blocked with its image release v2.8.0")


def test_the_loader_reads_releases_that_carry_their_key_only():
    """The release planner reads the cluster patches with this function
    (release_planner/cluster_patches.py) and gives it each release as an
    object with its key and nothing else. A release it says nothing about
    is not a blocked one."""
    import types
    releases = [types.SimpleNamespace(key=ku.parse_version(rel["version"]))
                for rel in GRAPH]
    said = []
    patches = ku.load_cluster_patches({"clusterPatches": [entry(C)]}, releases,
                                      warn=said.append)
    assert [p.version for p in patches] == [C] and said == []
    assert patches[0].image_blocked is False and patches[0].withdrawn() is None


def test_no_command_syncs_a_cluster_patch_of_a_blocked_release(cluster):
    host = cluster(graph=BLOCKED_IMAGE)
    assert run_cli(host, "auto") == 0
    assert nothing_changed(host) and sync_of(host) is None
    rc, out = printed(host, "plan")
    assert rc == 0 and "cluster patch" not in out
    host.write(ku.CONFIG_FILE, "mode: manual\n")
    assert run_cli(host, "run", "--yes", "--to", C) == 2
    assert logged(host, "cluster patch v2.8.1 is blocked with its image "
                        "release v2.8.0")
    assert nothing_changed(host) and sync_of(host) is None


@pytest.mark.parametrize("release_", ["latest", "", None, "main-1a2b3c4"])
def test_a_release_that_is_no_version_has_no_next_cluster_patch(release_):
    """The manifest in git is stamped `latest`, and so is an image that CI
    did not build: nothing raises, and nothing is offered."""
    patches = graph_of([entry(C)]).cluster_patches
    assert ku.next_cluster_patch(patches, R, release_) is None
    assert ku.next_cluster_patch(patches, release_, R) is None
    assert ku.next_cluster_patch(patches, R, R).version == C


def test_only_a_cluster_patch_of_the_release_the_nodes_run_is_chosen():
    releases = GRAPH + [NODE_PATCH]
    patches = [entry("v2.8.1"), entry("v2.8.4", image="v2.8.3")]
    assert chosen(patches, releases=releases) == ("v2.8.1", None)
    assert chosen(patches, node="v2.8.3", runs="v2.8.3",
                  releases=releases) == ("v2.8.4", None)
    assert chosen(patches, node="v2.7.8", runs="v2.7.8",
                  releases=releases) == (None, None)


def test_a_cluster_that_is_behind_its_nodes_gets_the_cluster_patch():
    """A node patch that did not sync left the cluster on an older release."""
    assert chosen([entry("v2.8.1")], runs="v2.7.8") == ("v2.8.1", None)


@pytest.mark.parametrize("runs", ["v2.8.7", "latest", ""])
def test_a_cluster_release_the_graph_does_not_list_is_a_wait(runs):
    got, why = chosen([entry("v2.8.1")], runs=runs)
    assert got == "v2.8.1"
    assert why == ("the cluster runs %s, a release the upgrade graph does not "
                   "list" % (runs or "no release"))
    # with no cluster patch for the nodes there is nothing to wait for
    assert chosen([], runs=runs) == (None, None)


def test_a_cluster_whose_release_the_graph_does_not_list_waits(cluster):
    host = cluster(runs="v2.8.7")
    assert run_cli(host, "auto") == 0
    assert sync_of(host)["waiting"] == (
        "the cluster runs v2.8.7, a release the upgrade graph does not list")
    assert not host.applied_manifests and not host.rm_patches


# --- the sync, in the three modes ---------------------------------------------
def test_the_timer_syncs_the_cluster_patch_inside_the_window(cluster):
    host = cluster()
    assert run_cli(host, "auto") == 0
    assert cluster_release(host) == C
    comps = host.release_manifest["spec"]["components"]
    assert comps["k4all-operator"]["version"] == "v0.8.1"
    assert comps["traefik"]["version"] == "39.0.1"
    assert sync_of(host) == {
        "release": C, "imageRelease": R, "from": R, "mode": "auto",
        "phase": "DONE", "applied": True, "waiting": None, "hold": None,
        "at": host.now().isoformat(timespec="seconds")}
    assert state(host)["history"][-1] == {
        "from": R, "to": C, "result": "synced",
        "at": host.now().isoformat(timespec="seconds")}
    assert logged(host, "the cluster is now on v2.8.1")


def test_nothing_of_a_hop_happens_in_a_sync(cluster):
    """No drain, no cordon, no reboot, no image, no pause of the operator,
    no backup."""
    host = cluster()
    assert run_cli(host, "auto") == 0
    assert host.reboots == 0 and not host.unschedulable
    assert host.operator_scale_history == []
    for argv in host.calls:
        assert argv[0] not in ("bootc", "kubeadm", "podman", "skopeo"), argv
        assert "drain" not in argv and "cordon" not in argv, argv
        assert not any(ku.ANNOTATION_IN_PROGRESS in str(a) for a in argv), argv
    assert not host.exists(ku.STATE_DIR + "/backup")


def test_the_node_stays_on_its_release_and_no_plan_names_the_cluster_patch(cluster):
    """current, target, hop and pending never name a cluster patch: older
    tools read them after a rollback by hand."""
    host = cluster()
    run_cli(host, "auto")
    st = state(host)
    assert st["current"] == R and st["target"] is None
    assert st["hop"] is None and st["pending"] == [] and st["phase"] == "DONE"
    assert host.annotations[RELEASE] == R
    assert host.read(ku.VERSION_FILE).strip() == R
    assert not ku._active(st)


def test_the_sync_shows_on_the_node_as_sync_then_nothing(cluster):
    host = cluster()
    run_cli(host, "auto")
    phases = [p[PHASE] for p in host.patches if PHASE in p]
    assert phases == ["SYNC", None]
    assert PHASE not in host.annotations and MESSAGE not in host.annotations


def test_the_manifest_is_synced_in_two_steps_as_a_hop_syncs_it(cluster):
    """Step 1, a JSON patch of the k4all-operator alone; step 2, a
    server-side apply of the whole manifest; custom values and Unmanaged
    components of the cluster are kept."""
    host = cluster()
    comps = host.release_manifest["spec"]["components"]
    comps["traefik"]["custom"] = {"replicas": 3}
    comps["hangar"] = {"version": "v0.3.0"}
    host._refresh_status()
    run_cli(host, "auto")
    assert host.rm_patches == [("json", [
        {"op": "test", "path": "/spec/osImage/imageTag", "value": R},
        {"op": "add", "path": "/spec/components/k4all-operator",
         "value": {"version": "v0.8.1"}}])]
    assert len(host.applied_manifests) == 1
    applied = host.applied_manifests[0]["spec"]["components"]
    assert applied["traefik"] == {"version": "39.0.1", "custom": {"replicas": 3}}
    assert applied["hangar"] == {"version": "v0.3.0"}, "kept: not in the manifest"
    assert applied["kube-vip"]["management"] == "Unmanaged"


def test_outside_the_window_the_timer_syncs_nothing(cluster):
    host = cluster()
    host.clock = TUESDAY
    assert run_cli(host, "auto") == 0
    assert nothing_changed(host) and state(host) is None


@pytest.mark.parametrize("mode", ["manual", "managed"])
def test_the_timer_syncs_only_in_mode_auto(cluster, mode):
    host = cluster(mode=mode)
    assert run_cli(host, "auto") == 0
    assert nothing_changed(host) and state(host) is None


def test_run_syncs_in_the_foreground(cluster):
    host = cluster(mode="manual")
    host.clock = TUESDAY                # the admin's command: no window
    assert run_cli(host, "run", "--yes") == 0
    assert cluster_release(host) == C
    assert sync_of(host)["phase"] == "DONE" and sync_of(host)["mode"] == "run"
    assert logged(host, "plan: v2.8.0 -> v2.8.1 (cluster patch)")


def test_run_takes_a_cluster_patch_as_its_target(cluster):
    host = cluster(mode="manual", patches=("v2.8.1", "v2.8.2"))
    assert run_cli(host, "run", "--yes", "--to", "v2.8.1") == 0
    assert cluster_release(host) == "v2.8.1"
    # and without a target, the newest
    assert run_cli(host, "run", "--yes") == 0
    assert cluster_release(host) == "v2.8.2"


def test_run_refuses_a_blocked_cluster_patch(cluster):
    host = cluster(mode="manual", patches=())
    publish_graph(host, GRAPH, [patch(host, blocked=True)])
    assert run_cli(host, "run", "--yes", "--to", C) == 2
    assert logged(host, "cluster patch v2.8.1 is blocked")
    assert nothing_changed(host)


def test_run_asks_before_it_syncs(cluster, monkeypatch):
    host = cluster(mode="manual")
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert run_cli(host, "run") == 2
    assert logged(host, "refusing to sync without --yes")
    assert nothing_changed(host)


def test_run_that_cannot_start_leaves_nothing_behind(cluster):
    host = cluster(mode="manual")
    host.extra_nodes = [other("worker-2", "v2.7.8")]
    assert run_cli(host, "run", "--yes") == 3
    assert state(host) is None and nothing_changed(host)
    assert PHASE not in host.annotations and MESSAGE not in host.annotations
    assert logged(host, "cluster patch v2.8.1 cannot be synced yet: node "
                        "worker-2 reports v2.7.8, every node must run v2.8.0")
    assert logged(host, "the sync cannot start yet; nothing changed")


def test_run_hops_to_the_image_release_and_then_syncs(cluster):
    """`run` on the sync node: the hops, if any, then the cluster patch."""
    host = cluster(version="v2.7.8", mode="manual")
    assert run_cli(host, "run", "--yes") == 0
    assert logged(host, "plan: v2.7.8 -> v2.8.0 -> v2.8.1 (cluster patch)")
    planned = sync_of(host)
    assert planned["phase"] == "PREFLIGHT" and planned["release"] == C
    assert planned["waiting"] == "the hops to v2.8.0 come first"
    assert state(host)["target"] == R, "the plan names node releases only"
    host.write(ku.IMAGE_RELEASE_MANIFEST, yaml.safe_dump(manifest(R)))
    host.annotations[RELEASE] = R       # the agent's, after the reboot
    for _ in range(6):
        if not ku._active(state(host)):
            break
        run_cli(host, "resume", "--boot")
    assert host.reboots == 1 and state(host)["current"] == R
    assert cluster_release(host) == C
    assert sync_of(host)["phase"] == "DONE"
    assert [h["result"] for h in state(host)["history"]] == ["ok", "synced"]


def test_the_sync_after_the_hops_goes_with_the_plan(cluster):
    """The hops' release is taken back while its image downloads: the plan
    is dropped, and no sync is left that waits for its hops."""
    host = cluster(version="v2.7.8", mode="manual")
    bootc = host._bootc

    def slow(args):
        if args[:1] == ["switch"]:
            publish_graph(host, GRAPH[:1], [])
        return bootc(args)
    host._bootc = slow
    assert run_cli(host, "run", "--yes") == 3
    assert [h["result"] for h in state(host)["history"]] == ["dropped"]
    assert sync_of(host) is None and host.reboots == 0


def test_a_plan_past_the_image_release_does_not_sync_its_cluster_patch(cluster):
    """Hops come first: the newer release's sync carries its pins."""
    host = cluster(mode="manual", graph=GRAPH + [NODE_PATCH])
    assert run_cli(host, "run", "--yes") == 0
    assert logged(host, "plan: v2.8.0 -> v2.8.3")
    assert state(host)["hop"]["to"] == "v2.8.3"
    assert sync_of(host) is None and cluster_release(host) == R


def test_the_timer_takes_a_hop_before_a_cluster_patch(cluster):
    host = cluster(graph=GRAPH + [NODE_PATCH])
    assert run_cli(host, "auto") == 0
    assert state(host)["hop"]["to"] == "v2.8.3" and sync_of(host) is None
    assert cluster_release(host) == R


def test_the_timer_syncs_when_the_only_hop_ahead_is_not_its_to_run(cluster):
    """autoAllow patch: a minor waits for `run`, a cluster patch is a patch."""
    minor = release("v2.9.0", "minor", R, "1.37.1", "1.37", 45)
    host = cluster(graph=GRAPH + [minor])
    rc = run_cli(host, "auto")
    assert rc == 0, host.logs
    assert cluster_release(host) == C and not ku._active(state(host))


# --- who syncs --------------------------------------------------------------------
def test_another_control_plane_does_not_sync(cluster):
    host = cluster(role="control")
    host.extra_nodes = [other("kube-bootstrap-0", node_type="bootstrap")]
    assert run_cli(host, "auto") == 0
    assert nothing_changed(host) and state(host) is None
    assert run_cli(host, "run", "--yes") == 0
    assert logged(host, "cluster patch v2.8.1: node kube-bootstrap-0 syncs it")
    assert nothing_changed(host)
    assert run_cli(host, "run", "--yes", "--to", C) == 2
    assert logged(host, "cluster patch v2.8.1 is not synced by this node: "
                        "node kube-bootstrap-0 syncs it")
    assert nothing_changed(host)


def test_a_control_plane_syncs_when_no_node_is_the_bootstrap_node(cluster):
    """The Node of a lost bootstrap machine was deleted: the first Ready
    control plane by name is the sync node."""
    host = cluster(role="control")
    host.extra_nodes = [other("k4all-node-2", node_type="control")]
    assert run_cli(host, "auto") == 0
    assert cluster_release(host) == C


def test_a_bootstrap_node_that_is_not_ready_is_not_passed_by(cluster):
    host = cluster(role="control")
    host.extra_nodes = [other("kube-bootstrap-0", node_type="bootstrap",
                              ready=False)]
    assert run_cli(host, "auto") == 0
    assert nothing_changed(host) and state(host) is None
    assert logged(host, "auto: cluster patch v2.8.1 waits: no bootstrap node "
                        "is Ready (kube-bootstrap-0)")


def test_a_worker_never_syncs(cluster):
    host = cluster(role="worker")
    assert run_cli(host, "auto") == 0
    assert run_cli(host, "run", "--yes") == 0
    assert nothing_changed(host)
    assert run_cli(host, "run", "--yes", "--to", C) == 2
    assert logged(host, "v2.8.1 is a cluster patch: a control plane syncs it, "
                        "and this node has no admin kubeconfig")


def test_a_node_that_reads_only_its_image_graph_never_syncs(cluster):
    """The graph in the image lists the cluster patch without a manifest."""
    host = cluster()
    host.urls.clear()
    host.write(ku.LOCAL_GRAPH_FILE, json.dumps({
        "releases": GRAPH, "clusterPatches": [
            {"version": C, "imageRelease": R}]}))
    assert run_cli(host, "auto") == 0
    assert run_cli(host, "run", "--yes") == 0
    assert nothing_changed(host) and state(host) is None
    assert run_cli(host, "run", "--yes", "--to", C) == 2
    assert logged(host, "the upgrade graph cannot be fetched, and the graph in "
                        "this image has no manifest for cluster patch v2.8.1")


# --- the preconditions: each one is a wait ------------------------------------------
def waits(host):
    """One pass of the timer that must wait: nothing changed, no HOLD."""
    assert run_cli(host, "auto") == 0
    sync = sync_of(host)
    assert sync is not None, "the timer keeps why it waits"
    assert sync["phase"] == "PREFLIGHT" and sync["hold"] is None
    assert sync["applied"] is False and sync["release"] == C
    assert nothing_changed(host)
    assert PHASE not in host.annotations, "a wait sets no upgrade-phase"
    assert host.annotations[MESSAGE] == (
        "waiting: cluster patch v2.8.1 waits: %s" % sync["waiting"])
    return sync["waiting"]


def test_a_node_that_is_behind_holds_the_cluster_patch(cluster):
    host = cluster()
    host.extra_nodes = [other("worker-1"), other("worker-2", "v2.7.8")]
    assert waits(host) == ("node worker-2 reports v2.7.8, every node must run "
                           "v2.8.0")
    # the node catches up: the next pass syncs
    host.extra_nodes[1] = other("worker-2")
    assert run_cli(host, "auto") == 0
    assert cluster_release(host) == C and sync_of(host)["phase"] == "DONE"
    assert MESSAGE not in host.annotations


def test_a_node_that_has_not_reported_its_release_holds_it(cluster):
    host = cluster()
    host.extra_nodes = [other("worker-2", None)]
    assert waits(host) == ("node worker-2 has not reported its release yet, "
                           "every node must run v2.8.0")


def test_a_node_that_is_not_ready_holds_it(cluster):
    host = cluster()
    host.extra_nodes = [other("worker-2", ready=False)]
    assert waits(host) == "nodes not Ready: worker-2"


def test_a_node_being_deleted_holds_it(cluster):
    host = cluster()
    host.extra_nodes = [other("worker-2")]
    host.extra_nodes[0]["metadata"]["deletionTimestamp"] = "2026-11-21T02:00:00Z"
    assert waits(host) == "nodes not Ready: worker-2"


def test_an_api_server_that_is_not_ready_holds_it(cluster):
    host = cluster()
    host.readyz_failures = 1
    assert waits(host).startswith("the apiserver is not ready")


@pytest.mark.parametrize("annotations,why", [
    ({ku.ANNOTATION_IN_PROGRESS: "v2.8.0->v2.8.3"},
     "node worker-2 runs the hop v2.8.0->v2.8.3"),
    ({ku.ANNOTATION_CORDONED: "true"}, "node worker-2 is in its upgrade hop"),
    ({TARGET: "v2.8.3"}, "node worker-2 is asked for v2.8.3"),
    # a node in auto or manual mode sets none of the three while it
    # downloads its image: the pause gate comes at the end of STAGE
    ({PHASE: "STAGE"}, "node worker-2 is in an upgrade (phase STAGE)"),
    ({PHASE: "BACKUP"}, "node worker-2 is in an upgrade (phase BACKUP)"),
    # a hop on hold, also one that PREFLIGHT refused
    ({PHASE: "HOLD"}, "node worker-2 is in an upgrade (phase HOLD)"),
    # a hop the operator asked for and that waits in PREFLIGHT: its request
    ({PHASE: "PREFLIGHT", TARGET: "v2.8.3"}, "node worker-2 is asked for v2.8.3"),
    # a sync in work on another control plane
    ({PHASE: "SYNC"}, "node worker-2 is in an upgrade (phase SYNC)"),
    ({TARGET: C}, "node worker-2 is asked for v2.8.1"),
    ({ku.ANNOTATION_NS_STEP: "{}"}, "node worker-2 is taking new node settings"),
    ({ku.ANNOTATION_NS_TARGET: "abc", ku.ANNOTATION_NS_APPLIED: "123"},
     "node worker-2 is taking new node settings"),
    ({ku.ANNOTATION_NS_TARGET: "abc"}, "node worker-2 is taking new node settings"),
    ({ku.ANNOTATION_CNI_SWITCH: '{"step":"Pending"}'},
     "a CNI switch is in work (node worker-2)"),
])
def test_one_large_thing_at_a_time(cluster, annotations, why):
    host = cluster()
    host.extra_nodes = [other("worker-1"), other("worker-2", **annotations)]
    assert waits(host) == why


@pytest.mark.parametrize("annotations", [
    {PHASE: "ABANDONED", MESSAGE: "hop abandoned"},
    # a hop that has not started: it changed nothing on its node
    {PHASE: "PREFLIGHT", MESSAGE: "waiting: run the upgrade on the bootstrap "
                                  "node first"},
    {PHASE: "IDLE"},
    {ku.ANNOTATION_NS_TARGET: "abc", ku.ANNOTATION_NS_APPLIED: "abc"},
    {ku.ANNOTATION_CNI_SWITCH: ""},
    {DONE: R},
])
def test_what_is_not_in_work_does_not_hold_it(cluster, annotations):
    host = cluster()
    host.extra_nodes = [other("worker-2", **annotations)]
    assert run_cli(host, "auto") == 0
    assert cluster_release(host) == C


def test_the_cni_switch_is_read_by_its_presence_only():
    """Never its value: the operator's own, which may change."""
    for value in ("x", '{"id":"0a1b2c3d","step":"Ready"}', "false", "0"):
        nodes = [other("a"), other("b", **{ku.ANNOTATION_CNI_SWITCH: value})]
        assert ku.cni_switch_in_work(nodes) == "a CNI switch is in work (node b)"
    assert ku.cni_switch_in_work([other("a")]) is None


def network(name, phase, nodes=(), confirmation=None):
    status = {"phase": phase, "nodes": [
        dict({"name": n, "phase": p}, **({"reason": r} if r else {}))
        for n, p, r in nodes]}
    if confirmation:
        status["confirmation"] = {"state": confirmation}
    return {"metadata": {"name": name}, "status": status}


NETWORK_STATES = [
    # the object, and why it holds (None: it does not)
    (network("br1", "Applying", [("a", "Applying", "Applying")]),
     "NetworkBridge br1 is being applied"),
    (network("br1", "Ready", [("a", "Ready", None)], "Waiting"),
     "NetworkBridge br1 waits to be confirmed"),
    (network("br1", "Ready", [("a", "Ready", None)], "Reverting"),
     "NetworkBridge br1 is being reverted"),
    (network("br1", "Pending", [("a", "Ready", None),
                                ("b", "Pending", "WaitsForTurn")]),
     "NetworkBridge br1 is being rolled out (it is on a, not yet on every node)"),
    (network("br1", "Pending", [("a", "Ready", None),
                                ("b", "Pending", "NodesBusy"),
                                ("c", "Pending", "WaitsForCilium")]),
     "NetworkBridge br1 is being rolled out (it is on a, not yet on every node)"),
    # a node passed by: the message names it and the two ways out
    (network("br1", "Pending", [("a", "Ready", None),
                                ("b", "Pending", "NotReady")]),
     "NetworkBridge br1 is on a and passed by node b, which is not Ready or "
     "does not report its network. Bring it back, or remove the Node object "
     "of a node that is gone for good"),
    (network("br1", "Pending", [("a", "Ready", None), ("d", "Ready", None),
                                ("c", "Pending", "Unreported"),
                                ("b", "Pending", "NotReady")]),
     "NetworkBridge br1 is on a, d and passed by node b, c, which is not "
     "Ready or does not report its network. Bring them back, or remove the "
     "Node object of a node that is gone for good"),
    # it waits for the upgrade itself: holding on it would be a deadlock
    (network("br1", "Pending", [("a", "Ready", None),
                                ("b", "Pending", "NodesBusy"),
                                ("c", "Pending", "NodesBusy")]), None),
    (network("br1", "Pending", [("a", "Pending", "NodesBusy")]), None),
    # no node has changed yet
    (network("br1", "Pending", [("a", "Pending", "WaitsForTurn"),
                                ("b", "Pending", "NoNmstate")]), None),
    (network("br1", "Pending", [("a", "Adopted", "Adopted"),
                                ("b", "Pending", "WaitsForTurn")]), None),
    (network("br1", "Ready", [("a", "Ready", None)], "Confirmed"), None),
    (network("br1", "Ready", [("a", "Ready", None)]), None),
    (network("br1", "Failed", [("a", "Failed", "ApplyFailed")]), None),
    (network("br1", "RolledBack", [("a", "RolledBack", "ApplyFailed")],
             "Reverted"), None),
    ({"metadata": {"name": "br1"}}, None),
]


@pytest.mark.parametrize("obj,why", NETWORK_STATES)
def test_which_network_state_holds(obj, why):
    assert ku.network_holds("NetworkBridge", obj) == why


CONFIRMED = "network.k4all.magesgate.com/confirmed-generation"


def not_undone(accepted=None, phase="RolledBack", **meta):
    """A bridge whose undo failed on node a, as operator v0.8.5 writes it."""
    obj = network("br1", phase, [("a", phase, "ApplyFailed"),
                                 ("b", "Ready", None)], "RevertFailed")
    obj["metadata"].update(meta, generation=5)
    if accepted is not None:
        obj["metadata"]["annotations"] = {CONFIRMED: accepted}
    return obj


@pytest.mark.parametrize("phase", ["RolledBack", "Failed"])
def test_an_undo_that_failed_holds_and_says_the_two_ways_out(phase):
    obj = not_undone(phase=phase)
    why = ku.network_holds("NetworkBridge", obj)
    assert why == (
        "NetworkBridge br1 has a change that nobody confirmed and that could "
        "not be undone on node a: after a reboot the node may not be reached "
        "any more. Either repair the node and change its spec, or accept it as "
        "it is: kubectl annotate networkbridge br1 %s=5 --overwrite" % CONFIRMED)
    # the node of the hop is the one that would reboot
    assert ku.network_holds("NetworkBridge", obj, hop_node="a") == why
    gone = not_undone(phase=phase, deletionTimestamp="2026-12-30T10:00:00Z")
    assert "Either remove it from the node, and it goes, or accept it" in \
        ku.network_holds("ClusterNetwork", gone)


@pytest.mark.parametrize("accepted, holds", [
    ("5", False), ("4", True), ("", True), (" 5", True), ("05", True),
])
def test_an_undo_that_failed_is_accepted_for_its_generation(accepted, holds):
    """As the operator reads the annotation: the generation, and no other."""
    got = ku.network_holds("NetworkBridge", not_undone(accepted))
    assert (got is not None) == holds


def test_what_is_accepted_still_holds_for_what_is_in_work():
    assert ku.network_holds("NetworkBridge", not_undone("5", "Applying")) == \
        "NetworkBridge br1 is being applied"


def test_the_timer_waits_for_an_undo_that_failed(cluster):
    """In mode auto, and `status` says why; it goes on once it is accepted."""
    host = cluster(graph=GRAPH + [NODE_PATCH], patches=())
    host.network_bridges = [not_undone()]
    run_cli(host, "auto")
    assert host.staged is None and host.reboots == 0
    assert "could not be undone on node a" in state(host)["waiting"]
    _, text = printed(host, "status")
    assert "%s=5 --overwrite" % CONFIRMED in " ".join(text.split())
    host.network_bridges = [not_undone("5")]
    run_cli(host, "auto")
    assert [c for c in host.calls if c[:2] == ["bootc", "switch"]]


def test_run_waits_for_an_undo_that_failed_until_it_is_accepted(cluster):
    host = cluster(version="v2.7.8", mode="manual", patches=())
    host.network_bridges = [not_undone()]
    assert run_cli(host, "run", "--to", R, "--yes") == 3
    assert state(host) is None and host.reboots == 0
    assert logged(host, "%s=5 --overwrite" % CONFIRMED)
    host.network_bridges = [not_undone("5")]
    assert run_cli(host, "run", "--to", R, "--yes") == 0


@pytest.mark.parametrize("nodes, why", [
    # the rollout waits for the node of the hop alone: it cannot hold its
    # own hop
    ([("a", "Ready", None), ("me", "Pending", "NotReady")], None),
    ([("a", "Ready", None), ("me", "Pending", "Unreported")], None),
    # another node was passed by too: that one holds, and only it is named
    ([("a", "Ready", None), ("me", "Pending", "NotReady"),
      ("b", "Pending", "NotReady")],
     "NetworkBridge br1 is on a and passed by node b, which is not Ready or "
     "does not report its network. Bring it back, or remove the Node object "
     "of a node that is gone for good"),
    # the rollout is in work on another node
    ([("a", "Ready", None), ("me", "Pending", "NotReady"),
      ("b", "Pending", "WaitsForTurn")],
     "NetworkBridge br1 is being rolled out (it is on a, not yet on every "
     "node)"),
    # this node waits its turn: not passed by
    ([("a", "Ready", None), ("me", "Pending", "WaitsForTurn")],
     "NetworkBridge br1 is being rolled out (it is on a, not yet on every "
     "node)"),
])
def test_the_node_of_a_hop_is_never_passed_by_for_that_hop(nodes, why):
    obj = network("br1", "Pending", nodes)
    assert ku.network_holds("NetworkBridge", obj, hop_node="me") == why
    # for a cluster patch sync, and for every other node, it holds
    assert ku.network_holds("NetworkBridge", obj) is not None
    assert ku.network_holds("NetworkBridge", obj, hop_node="z") is not None


def test_a_hop_is_not_held_by_a_rollout_that_passed_its_own_node_by(cluster):
    """The hop gives its own Node's name, and only a hop does."""
    passed = [network("ovs-bridge", "Pending", [
        ("worker-2", "Ready", None), ("k4all-node-1", "Pending", "NotReady")])]
    host = cluster()
    host.network_bridges = passed
    assert waits(host).startswith("NetworkBridge ovs-bridge is on worker-2 and "
                                  "passed by node k4all-node-1")
    host = cluster(graph=GRAPH + [NODE_PATCH], patches=())
    host.network_bridges = passed
    run_cli(host, "auto")
    assert state(host).get("waiting") is None
    assert [c for c in host.calls if c[:2] == ["bootc", "switch"]]


@pytest.mark.parametrize("kind", ["network_bridges", "cluster_networks"])
def test_a_node_network_rollout_holds_the_cluster_patch(cluster, kind):
    host = cluster()
    setattr(host, kind, [network("n1", "Applying")])
    assert waits(host) == "%s n1 is being applied" % (
        "NetworkBridge" if kind == "network_bridges" else "ClusterNetwork")
    setattr(host, kind, [not_undone()])
    assert "could not be undone" in waits(host)
    setattr(host, kind, [network("n1", "Pending", [("a", "Pending", "NodesBusy")])])
    assert run_cli(host, "auto") == 0
    assert cluster_release(host) == C


def test_a_cluster_without_the_node_network_has_none_in_work(cluster):
    host = cluster()
    host.network_bridges = host.cluster_networks = None
    assert run_cli(host, "auto") == 0
    assert cluster_release(host) == C


# --- components that the k4all-operator holds -----------------------------------------
HELD = ("components are left as they are: calico, cilium (two CNIs are "
        "present); see the CNISwitch condition")


def hold_components(host, message=HELD):
    """The operator's answer while a CNI is half removed or two are there."""
    host.release_manifest.setdefault("status", {})["conditions"] = [
        {"type": "Ready", "status": "False", "reason": "ComponentsHeld",
         "message": message}]


def apply_components(host):
    host.release_manifest["status"]["conditions"] = [
        {"type": "Ready", "status": "True",
         "reason": "AllComponentsReconciled", "message": ""}]


def test_components_that_the_operator_holds_hold_the_cluster_patch(cluster):
    """The sync would wait for them until its deadline and end in a HOLD."""
    host = cluster()
    hold_components(host)
    assert waits(host) == ("the k4all-operator holds the components, so a "
                           "ReleaseManifest sync would not end: %s" % HELD)
    # the operator applies components again: the next pass syncs
    apply_components(host)
    assert run_cli(host, "auto") == 0
    assert cluster_release(host) == C and sync_of(host)["phase"] == "DONE"


def test_run_does_not_start_a_sync_onto_held_components(cluster):
    host = cluster(mode="manual")
    hold_components(host)
    assert run_cli(host, "run", "--yes") == 3
    assert nothing_changed(host) and sync_of(host) is None
    assert logged(host, "the k4all-operator holds the components")


def test_a_hop_that_syncs_waits_before_its_reboot_for_held_components(cluster):
    """Not 45 minutes after the reboot, in a HOLD: nothing has started."""
    host = cluster(version="v2.7.8", mode="manual", patches=())
    hold_components(host)
    assert run_cli(host, "run", "--to", R, "--yes") == 3
    assert state(host) is None, "a run that cannot start leaves no plan"
    assert host.reboots == 0 and host.staged is None
    assert logged(host, "not yet: the k4all-operator holds the components, "
                        "so a ReleaseManifest sync would not end: %s" % HELD)
    # it is a wait: the same command starts the hop once the operator
    # applies components again
    apply_components(host)
    assert run_cli(host, "run", "--to", R, "--yes") == 0
    assert state(host)["phase"] == "REBOOT"


def test_the_timer_keeps_a_hop_waiting_for_held_components(cluster):
    host = cluster(version="v2.7.8", patches=())
    host.write(ku.CONFIG_FILE, "mode: auto\nautoAllow: minor\n")
    hold_components(host)
    assert run_cli(host, "auto") == 0
    held = state(host)
    assert held["phase"] == "PREFLIGHT" and held["hold"] is None
    assert held["waiting"].startswith("the k4all-operator holds the components")
    assert host.reboots == 0 and host.staged is None
    apply_components(host)
    assert run_cli(host, "auto") == 0
    assert state(host)["phase"] == "REBOOT" and not state(host).get("waiting")


@pytest.mark.parametrize("role, release_", [
    ("control", R),             # the bootstrap node syncs, not this one
    ("bootstrap", "v2.7.9"),    # this hop syncs no ReleaseManifest
])
def test_a_hop_that_syncs_nothing_does_not_wait_for_them(cluster, role, release_):
    graph = [GRAPH[0], release("v2.7.9", "patch", "v2.7.8", "1.36.8", "1.36", 45),
             dict(GRAPH[1], minFrom="v2.7.8")]
    host = cluster(version="v2.7.8", role=role, mode="manual", graph=graph,
                   patches=())
    if role == "control":
        host.extra_nodes = [other("kube-bootstrap-1", R, "bootstrap")]
    hold_components(host)
    assert run_cli(host, "run", "--to", release_, "--yes") == 0
    assert state(host)["phase"] == "REBOOT"


def test_a_releasemanifest_that_cannot_be_read_does_not_stop_the_preflight(cluster):
    """The cluster has none before its first sync; the sync says so itself."""
    host = cluster(version="v2.7.8", mode="manual", patches=())
    host.release_manifest = None
    assert run_cli(host, "run", "--to", R, "--yes") == 0
    assert state(host)["phase"] == "REBOOT"


def test_held_components_are_waited_for_and_never_read_as_applied():
    cr = {"metadata": {"generation": 7},
          "spec": {"components": {"traefik": {"version": "39.0.1"}}},
          "status": {"components": {"traefik": {
              "state": "Installed", "installedVersion": "39.0.1"}},
              "conditions": [{"type": "Ready", "status": "False",
                              "observedGeneration": 7,
                              "reason": "ComponentsHeld", "message": HELD}]}}
    assert ku.components_settled(cr) == (
        False, [], ["(operator holds components: %s)" % HELD])
    assert ku.components_held(cr) == HELD
    assert "ComponentsHeld" not in ku.RECONCILE_ENDED_REASONS
    assert not ku.component_checked(cr, "traefik", 6)
    # Ready True, or another reason: not held
    for cond in ({"status": "True", "reason": "ComponentsHeld"},
                 {"status": "False", "reason": "ComponentsUpgrading"}):
        cr["status"]["conditions"] = [dict(cond, type="Ready", message=HELD)]
        assert ku.components_held(cr) is None
    assert ku.components_held(None) is None and ku.components_held({}) is None
    # a long message is one bounded line
    cr["status"]["conditions"] = [{"type": "Ready", "status": "False",
                                   "reason": "ComponentsHeld",
                                   "message": "a\n" * 2000}]
    assert len(ku.components_held(cr)) <= ku.MESSAGE_MAX
    assert "\n" not in ku.components_held(cr)


def test_a_sync_is_owed_or_a_plan_is_open_on_this_node(cluster):
    """Precondition 4 reads the state file of the node that runs the check."""
    host = cluster()
    up = upgrader(host)
    entry_ = graph_of([entry(C)]).cluster_patches[0]
    assert up.cluster_sync_waits(None, entry_, "auto") is None
    owed = {"syncPending": {"release": R, "at": "2026-11-20T02:00:00"}}
    assert up.cluster_sync_waits(owed, entry_, "auto") == \
        ku.sync_pending_message(owed["syncPending"])
    plan = {"phase": "PREFLIGHT", "target": "v2.8.3", "hold": None,
            "hop": {"to": "v2.8.3"}, "pending": []}
    assert up.cluster_sync_waits(plan, entry_, "auto") == (
        "an upgrade is open on this node (target v2.8.3, phase PREFLIGHT)")
    plan["hold"] = {"reason": "less than 5 GiB free on /var"}
    assert up.cluster_sync_waits(plan, entry_, "auto") == (
        "an upgrade hop is on hold on this node: less than 5 GiB free on /var")


def test_the_node_must_boot_the_image_release(cluster):
    host = cluster()
    newer = graph_of([entry("v2.8.4", image="v2.8.3")],
                     GRAPH + [NODE_PATCH]).cluster_patches[0]
    assert upgrader(host).cluster_sync_waits(None, newer, "run") == (
        "this node boots v2.8.0, cluster patch v2.8.4 is for nodes on v2.8.3")


def verdict(host, release_=C, blocks=1, age_minutes=5):
    at = host.utcnow() - datetime.timedelta(minutes=age_minutes)
    return json.dumps({
        "v": 1, "at": at.strftime("%Y-%m-%dT%H:%M:%SZ"), "release": release_,
        "blocks": blocks, "disrupts": 0,
        "first": ["Ceph is not healthy: HEALTH_ERR"] if blocks else []})


def test_the_operators_blocks_hold_the_cluster_patch(cluster):
    """Its fresh verdict for the cluster patch counts as for a hop, as a
    wait: in auto and manual mode only Blocks count."""
    host = cluster()
    host.annotations[ku.ANNOTATION_DRAIN_READINESS] = verdict(host)
    why = waits(host)
    assert why.startswith("the k4all-operator found 1 thing that stops the sync")
    assert why.endswith("for v2.8.1): Ceph is not healthy: HEALTH_ERR")


@pytest.mark.parametrize("change", [
    {"blocks": 0}, {"release_": "v2.8.3"}, {"age_minutes": 90}])
def test_a_verdict_that_is_clear_stale_or_for_another_release_does_not(cluster, change):
    host = cluster()
    host.annotations[ku.ANNOTATION_DRAIN_READINESS] = verdict(host, **change)
    assert run_cli(host, "auto") == 0
    assert cluster_release(host) == C


def test_the_same_wait_is_written_once(cluster):
    host = cluster()
    host.extra_nodes = [other("worker-2", "v2.7.8")]
    waits(host)
    at, patches, lines = state(host)["updatedAt"], len(host.patches), len(host.logs)
    host.clock += datetime.timedelta(minutes=10)
    waits(host)
    assert state(host)["updatedAt"] == at and len(host.patches) == patches
    assert len(host.logs) == lines


def test_a_wait_that_is_over_leaves_nothing(cluster):
    """The cluster patch was blocked while it waited."""
    host = cluster()
    host.extra_nodes = [other("worker-2", "v2.7.8")]
    waits(host)
    publish_graph(host, GRAPH, [patch(host, blocked=True)])
    assert run_cli(host, "auto") == 0
    assert sync_of(host) is None and MESSAGE not in host.annotations
    assert state(host)["history"] == []


# --- the fetch and the checks of the file ---------------------------------------------
def test_the_manifest_goes_into_the_state_directory_only(cluster):
    """Never over the image's file nor /etc/k4all-release.yaml: the node
    reads its own release from them."""
    host = cluster()
    host.write(ku.K4ALL_RELEASE_FILE, yaml.safe_dump(manifest(R)))
    image, etc = host.read(ku.IMAGE_RELEASE_MANIFEST), host.read(ku.K4ALL_RELEASE_FILE)
    run_cli(host, "auto")
    assert ku.CLUSTER_PATCH_MANIFEST.startswith(ku.STATE_DIR + "/")
    assert yaml.safe_load(host.read(ku.CLUSTER_PATCH_MANIFEST)) == patch_manifest(C)
    assert host.read(ku.IMAGE_RELEASE_MANIFEST) == image
    assert host.read(ku.K4ALL_RELEASE_FILE) == etc


def test_a_manifest_that_cannot_be_fetched_is_a_wait(cluster):
    host = cluster(patches=())
    publish_graph(host, GRAPH, [patch(host, serve=False)])
    assert waits(host) == ("cannot fetch the manifest of cluster patch v2.8.1 "
                           "(%s): offline" % (URL % C))
    assert not host.exists(ku.CLUSTER_PATCH_MANIFEST)


def test_a_manifest_with_another_sha256_is_not_applied(cluster):
    host = cluster()
    host.urls[URL % C] = yaml.safe_dump(manifest(C, traefik="66.6.6")).encode()
    why = waits(host)
    assert why.startswith("the manifest of cluster patch v2.8.1 (%s) has the "
                          "sha256 " % (URL % C))
    assert why.endswith(": not applied")
    assert not host.exists(ku.CLUSTER_PATCH_MANIFEST), "it never reaches the disk"


@pytest.mark.parametrize("doc,why", [
    (dict(patch_manifest(C), kind="ConfigMap"), "is not a ReleaseManifest"),
    (["not", "a", "manifest"], "is not a ReleaseManifest"),
    (patch_manifest("v2.8.2"), "is stamped v2.8.2, not v2.8.1"),
    (patch_manifest("latest"), "is stamped latest, not v2.8.1"),
    (manifest(C, kube_vip="v1.3.2"),
     "pins kube-vip v1.3.2, this node's release pins v1.3.1: a cluster patch "
     "never moves it"),
])
def test_a_file_that_is_not_the_manifest_of_the_cluster_patch_is_not_applied(
        cluster, doc, why):
    """Its sha256 is the graph's, and it is still refused."""
    host = cluster(patches=())
    publish_graph(host, GRAPH, [patch(host, doc=doc)])
    assert waits(host) == ("the manifest of cluster patch v2.8.1 %s: not "
                           "applied" % why)


def test_a_file_that_fails_a_check_does_not_stay_on_disk(cluster):
    """Its sha256 is the graph's, so it passed the first check."""
    host = cluster(patches=())
    publish_graph(host, GRAPH, [patch(host, doc=patch_manifest("v2.8.2"))])
    assert waits(host).endswith("is stamped v2.8.2, not v2.8.1: not applied")
    assert not host.exists(ku.CLUSTER_PATCH_MANIFEST)


def test_a_manifest_that_is_too_large_is_not_read(cluster, monkeypatch):
    assert 1 << 20 <= ku.CLUSTER_PATCH_MAX_BYTES <= 16 << 20
    monkeypatch.setattr(ku, "CLUSTER_PATCH_MAX_BYTES", 64)
    host = cluster()
    assert waits(host) == ("cannot fetch the manifest of cluster patch v2.8.1 "
                           "(%s): it is larger than 64 bytes" % (URL % C))
    assert not host.exists(ku.CLUSTER_PATCH_MANIFEST)


HTTP_MANIFEST = "http://10.0.2.2:8000/k4all-release.yaml"
HTTP_GRAPH = "http://10.0.2.2:8000/upgrade-graph.json"


def served_over_http(host, graph_url=None):
    """The graph names a manifest on plain http; with ``graph_url`` the node
    reads the graph there too."""
    item = patch(host, serve=False)
    item["manifest"] = HTTP_MANIFEST
    host.urls[HTTP_MANIFEST] = yaml.safe_dump(patch_manifest(C)).encode()
    publish_graph(host, GRAPH, [item])
    if graph_url:
        host.urls[graph_url] = host.urls.pop(ku.DEFAULT_CONFIG["graphUrl"])
        host.write(ku.CONFIG_FILE, "mode: auto\ngraphUrl: %s\n" % graph_url)


def test_the_manifest_is_fetched_over_https_only(cluster):
    host = cluster(patches=())
    served_over_http(host)
    fetched = []
    fetch = host.fetch
    host.fetch = lambda url, timeout=20: fetched.append(url) or fetch(url, timeout)
    assert waits(host) == (
        "the manifest of cluster patch v2.8.1 is not fetched: its URL %s is "
        "plain http and graphUrl is not: https only" % HTTP_MANIFEST)
    assert HTTP_MANIFEST not in fetched
    assert not host.exists(ku.CLUSTER_PATCH_MANIFEST)


def test_plain_http_passes_where_the_graph_itself_is_read_over_plain_http(cluster):
    """A VM test, or a cluster without internet whose admin set graphUrl so
    in /etc/k4all-upgrade.yaml. The sha256 of the graph still binds it."""
    host = cluster(patches=())
    served_over_http(host, HTTP_GRAPH)
    assert run_cli(host, "auto") == 0
    assert cluster_release(host) == C


@pytest.mark.parametrize("graph_url", [None, HTTP_GRAPH])
@pytest.mark.parametrize("url", [
    "file:///etc/kubernetes/admin.conf", "ftp://10.0.2.2/k4all-release.yaml",
    "/etc/k4all-release.yaml", "{'url': 'https://releases.example/x'}",
    "HTTPS-is-not-a-scheme-here",
])
def test_nothing_but_a_web_url_is_opened(cluster, url, graph_url):
    host = cluster(patches=())
    served_over_http(host, graph_url)
    doc = json.loads(host.urls[graph_url or ku.DEFAULT_CONFIG["graphUrl"]])
    doc["clusterPatches"][0]["manifest"] = url
    host.urls[graph_url or ku.DEFAULT_CONFIG["graphUrl"]] = json.dumps(doc).encode()
    host.urls[url] = host.urls[HTTP_MANIFEST]
    assert waits(host) == ("the manifest of cluster patch v2.8.1 is not "
                           "fetched: its URL %s is not an https URL" % url)
    assert not host.exists(ku.CLUSTER_PATCH_MANIFEST)


def test_a_broken_entry_is_named_once_and_in_short(make_host):
    """A command reads the graph more than once."""
    host = make_host(version=R, kubernetes="1.36.8")
    write_graph(host, GRAPH)
    publish_graph(host, GRAPH, ["x" * 5000, {"version": "v2.8.2"}])
    cfg = ku.load_config(host)
    for _ in range(3):
        assert ku.load_best_graph(host, cfg).cluster_patches == []
    warnings = [m for m in host.logs if m.startswith("WARNING: upgrade graph: ")]
    assert len(warnings) == 2, warnings
    assert max(len(m) for m in warnings) < 160
    assert warnings[0].endswith("xxx...: dropped")


# --- the guard: no sync moves the cluster's release back ------------------------------
def test_the_guard_refuses_a_manifest_older_than_the_clusters_release(cluster):
    host = cluster(runs=C)
    with pytest.raises(ku.ManifestOlder) as err:
        upgrader(host).sync_manifest()
    assert str(err.value) == ("the cluster runs v2.8.1 and this manifest is "
                              "v2.8.0's, an older release: it is not applied")
    with pytest.raises(ku.ManifestOlder):
        upgrader(host).sync_manifest(manifest=manifest("v2.8.0"))
    assert not host.applied_manifests and not host.rm_patches


@pytest.mark.parametrize("runs,image", [
    (R, R), ("v2.7.8", R), ("latest", R), (C, "latest"), ("", R)])
def test_the_guard_lets_every_other_sync_through(cluster, runs, image):
    """The same release again, a newer one, and a release that is not a
    version (a development build), which cannot be compared."""
    host = cluster(runs=runs)
    host.write(ku.IMAGE_RELEASE_MANIFEST, yaml.safe_dump(manifest(image)))
    upgrader(host).sync_manifest()
    assert len(host.applied_manifests) == 1


def test_sync_manifest_by_hand_does_not_move_the_cluster_back(cluster):
    """The cluster runs the cluster patch, and someone applies the image's
    manifest again."""
    host = cluster(runs=C)
    host.write(ku.state_path(), json.dumps({
        "phase": "DONE", "current": R, "hop": None, "pending": [],
        "history": [], "syncPending": {"release": R, "at": "2026-11-20"}}))
    assert run_cli(host, "sync-manifest") == 0
    assert cluster_release(host) == C
    assert not host.applied_manifests and not host.rm_patches
    assert logged(host, "nothing to sync: the cluster runs v2.8.1 and this "
                        "manifest is v2.8.0's")
    assert "syncPending" not in state(host), "that sync is no longer owed"


def test_the_sync_of_a_hop_back_into_the_image_release_is_skipped(cluster):
    """After a `bootc rollback` by hand the node hops into v2.8.0 again,
    while the cluster runs v2.8.0's cluster patch: the cluster keeps it."""
    host = cluster(version="v2.7.8", mode="manual", runs=C)
    assert run_cli(host, "run", "--yes", "--to", R) == 0
    host.write(ku.IMAGE_RELEASE_MANIFEST, yaml.safe_dump(manifest(R)))
    for _ in range(6):
        if not ku._active(state(host)):
            break
        run_cli(host, "resume", "--boot")
    st = state(host)
    assert st["current"] == R and st["hold"] is None
    assert st["history"][-1]["result"] == "ok"
    assert cluster_release(host) == C
    assert not host.applied_manifests and not host.rm_patches
    assert logged(host, "this node does not apply the manifest of v2.8.0: the "
                        "cluster has it or a newer one")


def test_a_cluster_patch_the_cluster_is_already_past_is_not_synced(cluster):
    host = cluster(mode="manual", patches=("v2.8.1", "v2.8.2"), runs="v2.8.2")
    assert run_cli(host, "run", "--yes", "--to", "v2.8.1") == 0
    assert cluster_release(host) == "v2.8.2"
    assert not host.applied_manifests and not host.rm_patches


# --- a failure once the sync started is a HOLD, never a rollback -----------------------
def held(host, before_step_2=False):
    """A sync that ends in HOLD: the operator never comes up (before step
    2), or the components never settle (after it)."""
    if before_step_2:
        host.operator_adopts = False
    else:
        host.components_after_sync = "Upgrading"
    run_cli(host, "auto")
    sync = sync_of(host)
    assert sync["phase"] == "SYNC" and sync["hold"]["phase"] == "SYNC"
    assert sync["applied"] is not before_step_2
    host.operator_adopts = True         # what stopped it is fixed
    if before_step_2:
        host._refresh_status()
    return sync


def test_components_that_do_not_settle_end_in_hold(cluster):
    host = cluster()
    sync = held(host)
    assert sync["hold"]["reason"] == ("components still reconciling after 45 "
                                      "minutes: traefik")
    assert cluster_release(host) == C, "the cluster is on it: no rollback"
    assert host.reboots == 0
    assert host.annotations[PHASE] == "HOLD"
    assert host.annotations[MESSAGE] == (
        "cluster patch v2.8.1: " + sync["hold"]["reason"])
    assert REASON not in host.annotations
    assert host.annotations[RELEASE] == R
    assert state(host)["hold"] is None, "the HOLD of a hop is another thing"
    assert logged(host, "HOLD: cluster patch v2.8.1: components still")


def test_a_hold_before_the_manifest_is_written_leaves_the_clusters_release(cluster):
    host = cluster()
    sync = held(host, before_step_2=True)
    assert "k4all-operator v0.8.1 not running after 45 minutes" in \
        sync["hold"]["reason"]
    assert cluster_release(host) == R and not host.applied_manifests


def test_status_shows_the_hold_and_the_failed_components(cluster):
    host = cluster()
    host.component_status = {"traefik": {"state": "Failed",
                                         "message": "helm upgrade failed"}}
    run_cli(host, "auto")
    assert sync_of(host)["hold"]["reason"] == "components failed after the sync: traefik"
    rc, out = printed(host, "status")
    assert rc == 0
    assert "Cluster:   v2.8.1 (cluster patch); cluster patch v2.8.1 is on hold\n" in out
    assert "Failed:    traefik: helm upgrade failed\n" in out
    assert ("HOLD:      cluster patch v2.8.1: components failed after the sync: "
            "traefik. Nothing is rolled back; `k4all-upgrade resume` tries "
            "again\n") in out


OF_1X = "Warning:   the ingress-nginx of k4all 1.x"


def restored_from(host, backup):
    host.write(ku.RESTORED_FROM_FILE, backup + "\n")
    host.ingress_classes = {"nginx": "ingress-nginx", "traefik": "traefik"}
    host.component_status = {"traefik": {"state": "Failed", "message": "exists"}}
    host._refresh_status()


def test_status_names_the_ingress_nginx_of_1x_that_keeps_traefik_away(cluster):
    # After a restore of a 1.x backup nobody uninstalled it (#581).
    host = cluster()
    restored_from(host, "1.8.2")
    rc, out = printed(host, "status")
    assert rc == 0
    line = [one for one in out.splitlines() if one.startswith(OF_1X)]
    assert len(line) == 1, out
    assert "helm -n ingress-nginx uninstall ingress-nginx" in line[0]
    assert "no Ingress answers" in line[0]
    rc, out = printed(host, "status", "--json")
    assert "ingress-nginx" in json.loads(out)["oldIngress"]
    host.ingress_classes = {}           # uninstalled, and Traefik is on its way
    assert OF_1X not in printed(host, "status")[1]


@pytest.mark.parametrize("case", ["2.x", "never restored", "Traefik is there", "Unmanaged",
                                  "a class of somebody else"])
def test_status_says_nothing_of_it_on_another_cluster(cluster, case):
    host = cluster()
    restored_from(host, "unknown" if case == "2.x" else "1.8.2")
    if case == "never restored":
        os.remove(host.path(ku.RESTORED_FROM_FILE))
    elif case == "Traefik is there":
        host.component_status = {}
    elif case == "Unmanaged":
        host.component_status = {}
        host.release_manifest["spec"]["components"]["traefik"]["management"] = "Unmanaged"
    elif case == "a class of somebody else":
        host.ingress_classes = {"nginx": "my-nginx"}
    host._refresh_status()
    rc, out = printed(host, "status")
    assert rc == 0 and "Release:" in out and OF_1X not in out


def test_resume_waits_for_the_components_again(cluster):
    """The manifest was written: the cluster is on the cluster patch."""
    host = cluster()
    held(host)
    applies = len(host.applied_manifests)
    host.components_after_sync = "Installed"
    host._refresh_status()
    assert run_cli(host, "resume") == 0
    assert sync_of(host)["phase"] == "DONE" and sync_of(host)["hold"] is None
    assert len(host.applied_manifests) == applies, "nothing is applied again"
    assert state(host)["history"][-1]["result"] == "synced"
    assert PHASE not in host.annotations and MESSAGE not in host.annotations


def operator_is_behind(host):
    """Every component Installed, from the manifest before (#643)."""
    host.components_after_sync = "Installed"
    host._refresh_status()
    host.release_manifest["metadata"]["generation"] = 8
    host.release_manifest["status"]["conditions"] = [{
        "type": "Ready", "status": "True", "observedGeneration": 7,
        "reason": "AllComponentsReconciled"}]


def test_resume_waits_for_the_operators_look_too(cluster):
    host = cluster()
    held(host)
    operator_is_behind(host)
    assert run_cli(host, "resume") == 1
    assert "has not looked at this ReleaseManifest yet" in str(sync_of(host)["hold"])
    host.release_manifest["status"]["conditions"][0]["observedGeneration"] = 8
    assert run_cli(host, "resume") == 0
    assert sync_of(host)["phase"] == "DONE"


def test_a_pause_adds_its_own_time_to_the_wait_for_the_look(cluster, monkeypatch):
    """Half an hour of another node's hop: 45 minutes and that half hour."""
    host = cluster()
    held(host)
    operator_is_behind(host)
    start = host.now()
    paused = lambda self, told, state=None: "worker-1" if (
        host.now() - start).total_seconds() < 1800 else None
    monkeypatch.setattr(ku.Upgrader, "_operator_paused", paused)
    assert run_cli(host, "resume") == 1
    assert 74 <= (host.now() - start).total_seconds() / 60 <= 77


def test_resume_tries_a_sync_again_that_held_before_the_manifest_was_written(cluster):
    host = cluster()
    held(host, before_step_2=True)
    assert run_cli(host, "resume") == 0
    assert cluster_release(host) == C and sync_of(host)["phase"] == "DONE"


def test_resume_at_boot_starts_no_cluster_sync(cluster):
    host = cluster()
    held(host, before_step_2=True)
    assert run_cli(host, "resume", "--boot") == 0
    assert sync_of(host)["hold"] and cluster_release(host) == R
    assert logged(host, "cluster patch v2.8.1 is on hold:")


def test_the_timer_leaves_a_held_sync_alone(cluster):
    host = cluster()
    held(host, before_step_2=True)
    writes = len(host.rm_patches)
    assert run_cli(host, "auto") == 0
    assert sync_of(host)["hold"] and len(host.rm_patches) == writes


def test_clear_hold_lets_the_sync_go_on(cluster):
    host = cluster()
    held(host, before_step_2=True)
    assert run_cli(host, "clear-hold") == 0
    assert sync_of(host)["hold"] is None and sync_of(host)["phase"] == "SYNC"
    assert host.annotations[PHASE] == "SYNC"
    # it started: the timer goes on with it, also outside the window
    host.clock = TUESDAY
    assert run_cli(host, "auto") == 0
    assert cluster_release(host) == C and sync_of(host)["phase"] == "DONE"


def test_clear_hold_abandon_forgets_the_sync(cluster):
    host = cluster()
    held(host)
    assert run_cli(host, "clear-hold", "--abandon") == 0
    assert sync_of(host) is None
    assert state(host)["history"][-1]["result"] == "abandoned"
    assert state(host)["history"][-1]["to"] == C
    assert PHASE not in host.annotations and MESSAGE not in host.annotations
    assert cluster_release(host) == C, "the cluster stays as it is"


# --- a held sync is superseded: it never needs a person on every cluster ----------------
def test_a_newer_cluster_patch_takes_over_a_held_sync(cluster):
    """R-9 for a cluster in HOLD."""
    host = cluster()
    held(host, before_step_2=True)
    publish_graph(host, GRAPH, [patch(host, blocked=True), patch(host, "v2.8.2")])
    assert run_cli(host, "auto") == 0
    assert cluster_release(host) == "v2.8.2"
    assert sync_of(host)["release"] == "v2.8.2" and sync_of(host)["phase"] == "DONE"
    assert [h["result"] for h in state(host)["history"]] == ["dropped", "synced"]


def test_a_newer_cluster_patch_takes_over_a_sync_whose_components_did_not_settle(cluster):
    host = cluster()
    held(host)
    host.components_after_sync = "Installed"
    publish_graph(host, GRAPH, [patch(host), patch(host, "v2.8.2")])
    assert run_cli(host, "auto") == 0
    assert cluster_release(host) == "v2.8.2" and sync_of(host)["hold"] is None
    history = state(host)["history"]
    assert [h["result"] for h in history] == ["superseded", "synced"]
    assert history[0]["to"] == C and "cluster patch v2.8.2" in history[0]["reason"]
    assert history[1]["from"] == C


def test_a_hop_starts_although_a_cluster_sync_holds(cluster):
    """The newer release's sync carries its pins."""
    host = cluster()
    held(host, before_step_2=True)
    publish_graph(host, GRAPH + [NODE_PATCH], [patch(host)])
    assert run_cli(host, "auto") == 0
    st = state(host)
    assert st["hop"]["to"] == "v2.8.3" and "clusterSync" not in st
    assert logged(host, "the sync of cluster patch v2.8.1, on hold, is "
                        "superseded by the hop to v2.8.3")


# --- a sync that was interrupted, or applied and not written down ----------------------
def interrupted(host, mode="run", applied=False, **sync):
    """What a sync leaves when its process dies at SYNC: the session of
    `run` dropped, the node rebooted, the tool was killed."""
    host.write(ku.state_path(), json.dumps({
        "phase": "DONE", "current": R, "hop": None, "pending": [], "history": [],
        "clusterSync": dict({
            "release": C, "imageRelease": R, "from": R, "mode": mode,
            "phase": "SYNC", "applied": applied, "waiting": None, "hold": None,
            "at": "2026-11-21T02:00:00"}, **sync)}))
    return host


def write_manifest_unseen(host):
    """The manifest of the cluster patch reached the cluster and the node
    never wrote that down: the tool died between the apply and the save, or
    the apply timed out on the client."""
    host.release_manifest = patch_manifest(C)
    host._refresh_status()


@pytest.mark.parametrize("mode", ["auto", "run"])
def test_the_timer_goes_on_with_an_interrupted_sync(cluster, mode):
    """Also one that `run` started, and outside the window: this pass holds
    the node's lock, so no process owns that sync."""
    host = interrupted(cluster(), mode)
    host.clock = TUESDAY
    assert run_cli(host, "auto") == 0
    assert cluster_release(host) == C and sync_of(host)["phase"] == "DONE"
    assert [h["result"] for h in state(host)["history"]] == ["synced"]
    assert PHASE not in host.annotations


def test_the_timer_leaves_an_interrupted_sync_of_the_operator_to_the_agent(cluster):
    """The agent knows whether the request still stands."""
    host = interrupted(cluster(), "operator")
    assert run_cli(host, "auto") == 0
    assert nothing_changed(host) and sync_of(host)["phase"] == "SYNC"


def test_a_sync_that_was_applied_is_not_written_down_as_never_applied(cluster):
    """`resume` finds the cluster on the cluster patch: only its components
    are waited for, and the history says synced, not superseded."""
    host = interrupted(cluster(mode="manual"))
    write_manifest_unseen(host)
    assert run_cli(host, "resume") == 0
    assert not host.applied_manifests, "nothing is applied again"
    assert sync_of(host)["phase"] == "DONE" and sync_of(host)["applied"] is True
    assert [h["result"] for h in state(host)["history"]] == ["synced"]
    assert logged(host, "cluster patch v2.8.1: the cluster runs it, so its "
                        "manifest was written before the sync stopped")
    assert not logged(host, "is not synced")


def test_its_components_are_still_waited_for(cluster):
    """What the record is for: a component that failed is reported."""
    host = interrupted(cluster(mode="manual"))
    host.component_status = {"traefik": {"state": "Failed",
                                         "message": "helm upgrade failed"}}
    write_manifest_unseen(host)
    assert run_cli(host, "resume") == 1
    on_hold = sync_of(host)
    assert on_hold["applied"] is True
    assert on_hold["hold"]["reason"] == "components failed after the sync: traefik"


@pytest.mark.parametrize("command", ["auto", "resume"])
def test_a_held_sync_that_was_applied_is_not_dropped_when_it_is_blocked(
        cluster, command):
    """A cluster patch is blocked because it is bad: the moment when the
    record that the cluster runs it matters most."""
    host = cluster()
    for was_marked in (True, False):
        interrupted(host, "auto", applied=was_marked, hold={
            "reason": "kubectl apply timed out", "phase": "SYNC",
            "at": "2026-11-21T02:10:00"})
        write_manifest_unseen(host)
        publish_graph(host, GRAPH, [patch(host, blocked=True)])
        assert run_cli(host, command) == 0
        results = [h["result"] for h in state(host)["history"]]
        assert "dropped" not in results and "superseded" not in results
        kept = sync_of(host)
        assert kept["release"] == C and kept["applied"] is True
        # the timer leaves a HOLD on hold; `resume` waits for the components
        assert (kept["phase"], bool(kept["hold"])) == (
            ("SYNC", True) if command == "auto" else ("DONE", False))


def test_run_names_a_held_sync_and_exits_1(cluster):
    """`k4all-upgrade run --yes && next-step` must not go on over a failed
    sync: the cluster runs the cluster patch, and its components failed."""
    host = cluster(mode="manual")
    host.component_status = {"traefik": {"state": "Failed",
                                         "message": "helm upgrade failed"}}
    assert run_cli(host, "run", "--yes") == 1
    assert cluster_release(host) == C and sync_of(host)["hold"]
    lines = len(host.logs)
    assert run_cli(host, "run", "--yes") == 1
    assert host.logs[lines:] == [
        "HOLD: cluster patch v2.8.1: components failed after the sync: "
        "traefik. Nothing is rolled back; `k4all-upgrade resume` tries again"]
    assert not any("already the latest" in line for line in host.logs)
    rc, text = printed(host, "plan")
    assert rc == 0 and text == (
        "HOLD: cluster patch v2.8.1: components failed after the sync: "
        "traefik. Nothing is rolled back; `k4all-upgrade resume` tries again\n")


def test_plan_names_a_held_sync_next_to_what_is_ahead(cluster):
    host = cluster()
    held(host, before_step_2=True)
    rc, text = printed(host, "plan")
    assert rc == 0
    assert text.startswith("v2.8.0 -> v2.8.1  [cluster patch] manifest sync, "
                           "no reboot\n")
    assert "HOLD:      cluster patch v2.8.1: " in text


def test_run_does_not_say_latest_when_the_cluster_cannot_be_read(cluster):
    """A cluster patch may be ahead and nothing would say so."""
    host = cluster(mode="manual")
    host.release_manifest = None        # as when the API does not give it
    lines = len(host.logs)
    assert run_cli(host, "run", "--yes") == 3
    said = host.logs[lines:]
    assert said[0].startswith("cannot tell whether cluster patch v2.8.1 is "
                              "ahead: ")
    assert said[1] == ("nothing changed: start it again with `k4all-upgrade "
                       "run` once the cluster answers")
    assert not any("already the latest" in line for line in said)
    assert not host.applied_manifests and not host.rm_patches
    rc, text = printed(host, "plan")
    assert rc == 0 and text.startswith("Not yet:   cannot tell whether cluster "
                                       "patch v2.8.1 is ahead: ")


def test_run_says_latest_where_no_cluster_patch_can_be_ahead(cluster):
    """A graph with no cluster patch of this release: as before."""
    host = cluster(mode="manual", patches=())
    host.release_manifest = None
    assert run_cli(host, "run", "--yes") == 0
    assert logged(host, "v2.8.0 is already the latest reachable release")


def test_resume_by_hand_asks_who_the_sync_node_is(cluster):
    """The sync node may have changed since the sync was written down. Then
    the record is dropped, not kept as a wait: the sync node syncs the
    cluster patch, and nothing would ever take the wait off this node."""
    host = cluster(role="control", mode="manual")
    host.extra_nodes = [other("kube-bootstrap-0", node_type="bootstrap")]
    interrupted(host, phase="PREFLIGHT", waiting="node worker-2 reports v2.7.8")
    assert run_cli(host, "resume") == 0
    assert nothing_changed(host) and sync_of(host) is None
    assert logged(host, "cluster patch v2.8.1 is not synced by this node: node "
                        "kube-bootstrap-0 syncs cluster patches, not this node")
    assert state(host)["history"] == [], "it had not started"
    assert not [line for line in status_lines(host) if "waits" in line]


def test_a_former_sync_node_drops_its_interrupted_sync(cluster):
    """Its `run` was interrupted, and another node is the sync node now. The
    wait stayed on the Node and in `status`, also after the real sync node
    had synced the cluster patch."""
    host = cluster(role="control", mode="manual")
    host.extra_nodes = [other("kube-bootstrap-0", node_type="bootstrap")]
    interrupted(host)
    host.annotations[PHASE] = "SYNC"
    assert run_cli(host, "agent") == 0
    assert nothing_changed(host) and sync_of(host) is None
    entry, = state(host)["history"]
    assert (entry["to"], entry["result"]) == (C, "dropped")
    assert entry["reason"] == ("node kube-bootstrap-0 syncs cluster patches, "
                               "not this node")
    assert PHASE not in host.annotations and MESSAGE not in host.annotations
    lines = len(host.logs)
    assert run_cli(host, "agent") == 0 and len(host.logs) == lines


def test_a_sync_node_that_is_not_ready_is_still_a_wait(cluster):
    """Only "another node is the sync node" drops the record."""
    host = cluster(role="control", mode="manual")
    host.extra_nodes = [other("kube-bootstrap-0", node_type="bootstrap",
                              ready=False)]
    interrupted(host, phase="PREFLIGHT", mode="auto", waiting="x")
    assert run_cli(host, "resume") == 0
    assert sync_of(host)["waiting"] == "nodes not Ready: kube-bootstrap-0"


def test_an_interrupted_sync_says_that_it_waits_for_the_graph(cluster):
    """It stays at SYNC until the graph says whether its cluster patch still
    stands. One log line per agent pass was all that said so."""
    host = interrupted(cluster(mode="manual"))
    host.annotations[PHASE] = "SYNC"
    graph = host.urls.pop(ku.DEFAULT_CONFIG["graphUrl"])
    assert run_cli(host, "agent") == 0
    assert nothing_changed(host)
    assert sync_of(host)["phase"] == "SYNC" and sync_of(host)["waiting"] == \
        "the upgrade graph cannot be fetched"
    assert host.annotations[PHASE] == "SYNC"
    assert host.annotations[MESSAGE] == ("waiting: cluster patch v2.8.1 waits: "
                                         "the upgrade graph cannot be fetched")
    assert status_lines(host)[1].endswith(
        "cluster patch v2.8.1 is being synced, and waits: the upgrade graph "
        "cannot be fetched")
    lines = len(host.logs)
    assert run_cli(host, "agent") == 0
    assert [line for line in host.logs[lines:] if "cluster patch" in line] == [], \
        "said once"
    host.urls[ku.DEFAULT_CONFIG["graphUrl"]] = graph
    assert run_cli(host, "agent") == 0
    assert cluster_release(host) == C and sync_of(host)["phase"] == "DONE"
    assert sync_of(host)["waiting"] is None
    assert MESSAGE not in host.annotations and PHASE not in host.annotations


def test_resume_by_hand_waits_for_a_cluster_release_the_graph_lists(cluster):
    host = cluster(mode="manual", runs="v2.8.0-lab")
    interrupted(host, phase="PREFLIGHT", waiting="node worker-2 reports v2.7.8")
    assert run_cli(host, "resume") == 0
    assert not host.applied_manifests and not host.rm_patches
    assert sync_of(host)["waiting"] == ku.unlisted_cluster_release("v2.8.0-lab")


def test_a_hop_that_supersedes_a_held_sync_is_in_the_history(cluster):
    """Also when that sync was applied: the cluster ran it, and the node's
    history says so."""
    host = cluster()
    on_hold = held(host)
    assert on_hold["applied"] is True
    publish_graph(host, GRAPH + [NODE_PATCH], [patch(host)])
    assert run_cli(host, "auto") == 0
    st = state(host)
    assert st["hop"]["to"] == "v2.8.3" and "clusterSync" not in st
    entry, = st["history"]
    assert (entry["to"], entry["result"]) == (C, "superseded")
    assert entry["reason"].startswith("the hop to v2.8.3; it was on hold: "
                                      "components still reconciling")


def test_a_read_error_of_the_node_network_is_a_wait(cluster):
    """Not "none in work": only a resource type that does not exist is."""
    host = cluster()
    host.network_read_fails = True
    assert waits(host).startswith("cannot read the ")
    host.network_read_fails = False
    assert run_cli(host, "auto") == 0
    assert cluster_release(host) == C


def test_status_is_quiet_on_a_control_plane_that_is_not_the_sync_node(cluster):
    """Until a cluster patch runs: `status` does not read the graph."""
    host = cluster(role="control", patches=())
    host.extra_nodes = [other("kube-bootstrap-0", node_type="bootstrap")]
    rc, text = printed(host, "status")
    assert rc == 0 and "Cluster:   v2.8.0\n" in text
    assert "syncs cluster patches" not in text
    host.release_manifest = patch_manifest(C)
    host._refresh_status()
    rc, text = printed(host, "status")
    assert "Cluster:   v2.8.1 (cluster patch); node kube-bootstrap-0 syncs " \
        "cluster patches\n" in text


def test_no_hop_starts_while_a_cluster_sync_runs(cluster):
    """One that started and has not ended: with the refusal of a sync that
    is owed."""
    host = cluster(mode="manual", graph=GRAPH + [NODE_PATCH], patches=())
    host.write(ku.state_path(), json.dumps({
        "phase": "DONE", "current": R, "hop": None, "pending": [], "history": [],
        "clusterSync": {"release": C, "imageRelease": R, "from": R,
                        "mode": "run", "phase": "SYNC", "applied": False,
                        "waiting": None, "hold": None, "at": "2026-11-21T02:00:00"}}))
    assert run_cli(host, "run", "--yes") == 2
    assert logged(host, "the sync of cluster patch v2.8.1 has started on this "
                        "node and has not ended. `k4all-upgrade resume` goes on "
                        "with it")
    assert state(host)["hop"] is None


@pytest.mark.parametrize("change,reason", [
    (lambda host: [patch(host, blocked=True)], "the upgrade graph blocks it now"),
    (lambda host: [], "the upgrade graph no longer lists it"),
])
def test_resume_drops_a_held_cluster_patch_the_graph_took_back(cluster, change, reason):
    """Before the manifest was written: nothing is applied."""
    host = cluster()
    held(host, before_step_2=True)
    writes = len(host.rm_patches)
    publish_graph(host, GRAPH, change(host))
    assert run_cli(host, "resume") == 0
    assert sync_of(host) is None and cluster_release(host) == R
    assert not host.applied_manifests and len(host.rm_patches) == writes
    last = state(host)["history"][-1]
    assert (last["to"], last["result"], last["reason"]) == (C, "dropped", reason)
    assert PHASE not in host.annotations


def test_resume_only_waits_again_when_the_blocked_patch_was_already_written(cluster):
    """The cluster is on it: a cluster on a blocked cluster patch stays."""
    host = cluster()
    held(host)
    applies = len(host.applied_manifests)
    host.components_after_sync = "Installed"
    host._refresh_status()
    publish_graph(host, GRAPH, [patch(host, blocked=True)])
    assert run_cli(host, "resume") == 0
    assert sync_of(host)["phase"] == "DONE" and cluster_release(host) == C
    assert len(host.applied_manifests) == applies


def test_resume_without_the_graph_changes_nothing(cluster):
    host = cluster()
    held(host, before_step_2=True)
    host.urls.clear()
    assert run_cli(host, "resume") == 1
    assert sync_of(host)["hold"] and cluster_release(host) == R
    assert logged(host, "cluster patch v2.8.1: the upgrade graph cannot be "
                        "fetched; nothing changed")


# --- a pause of the operator during the sync is a wait -----------------------------------
def test_the_time_a_hop_pauses_the_operator_does_not_count(cluster):
    """A hop starts on another node after the sync started: its pause gate
    stops the operator for longer than the components' timeout. The sync
    goes on waiting, and ends when the gate is gone."""
    host = cluster()
    host.components_after_sync = "Upgrading"
    host.extra_nodes = [other("worker-2")]
    paused = {"since": None}
    real_sleep = host.sleep

    seen = {}

    def sleep(seconds):
        real_sleep(seconds)
        if host.applied_manifests and paused["since"] is None:
            paused["since"] = host.clock
            host.extra_nodes = [other("worker-2", **{
                ku.ANNOTATION_IN_PROGRESS: "v2.8.0->v2.8.3"})]
        elif paused["since"] and host.clock - paused["since"] >= \
                datetime.timedelta(minutes=120) and host.extra_nodes[0][
                    "metadata"]["annotations"].get(ku.ANNOTATION_IN_PROGRESS):
            # What the Node and `status` said during the pause: this wait
            # has no end of its own, so it must not be a silent one.
            seen["node"] = dict(host.annotations)
            seen["status"] = ku.cluster_line(state(host), R, C)
            host.extra_nodes = [other("worker-2")]
            host.components_after_sync = "Installed"
            host._refresh_status()
        elif "node" in seen and "after" not in seen:
            seen["after"] = dict(host.annotations)
    host.sleep = sleep
    started = host.clock
    assert run_cli(host, "auto") == 0
    assert host.clock - started > datetime.timedelta(minutes=120)
    assert sync_of(host)["phase"] == "DONE" and sync_of(host)["hold"] is None
    assert logged(host, "the hop of node worker-2 pauses the k4all-operator: "
                        "the sync waits for it")
    said = ("cluster patch v2.8.1 waits: the hop of node worker-2 pauses the "
            "k4all-operator, and the sync goes on when that hop ends")
    assert seen["node"][PHASE] == "SYNC"
    assert seen["node"][MESSAGE] == "waiting: " + said
    assert seen["status"] == ("Cluster:   v2.8.1 (cluster patch); cluster patch "
                              "v2.8.1 is being synced, and waits: the hop of "
                              "node worker-2 pauses the k4all-operator, and "
                              "the sync goes on when that hop ends")
    assert sync_of(host)["waiting"] is None
    assert MESSAGE not in host.annotations and PHASE not in host.annotations


def test_without_a_pause_the_timeout_still_ends_in_hold(cluster):
    host = cluster()
    host.extra_nodes = [other("worker-2")]
    held(host)


# --- what plan and status say --------------------------------------------------------------
def test_plan_on_the_sync_node(cluster):
    host = cluster(mode="manual")
    assert printed(host, "plan") == (
        0, "v2.8.0 -> v2.8.1  [cluster patch] manifest sync, no reboot\n")
    assert printed(host, "plan", "--to", C)[1] == (
        "v2.8.0 -> v2.8.1  [cluster patch] manifest sync, no reboot\n")
    run_cli(host, "run", "--yes")
    assert printed(host, "plan") == (
        0, "v2.8.0 is already the latest reachable release; the cluster runs "
           "v2.8.1\n")


def test_plan_says_nothing_new_when_no_cluster_patch_is_ahead(cluster):
    host = cluster(patches=())
    assert printed(host, "plan") == (
        0, "v2.8.0 is already the latest reachable release\n")


def test_plan_shows_the_hops_and_then_the_cluster_patch(cluster):
    host = cluster(version="v2.7.8", mode="manual")
    assert printed(host, "plan") == (0, (
        "v2.7.8 -> v2.8.0  [minor] Kubernetes 1.36.8, CRI-O 1.36, Fedora 45\n"
        "v2.8.0 -> v2.8.1  [cluster patch] manifest sync, no reboot\n"))


def test_plan_on_another_control_plane_names_the_node_that_syncs(cluster):
    host = cluster(role="control", mode="manual")
    host.extra_nodes = [other("kube-bootstrap-0", node_type="bootstrap")]
    assert printed(host, "plan") == (
        0, "v2.8.0 -> v2.8.1  [cluster patch] manifest sync, no reboot: node "
           "kube-bootstrap-0 syncs it\n")
    host.extra_nodes[0]["status"]["conditions"][0]["status"] = "False"
    assert printed(host, "plan")[1] == (
        "v2.8.0 -> v2.8.1  [cluster patch] manifest sync, no reboot: no node "
        "can sync it now (no bootstrap node is Ready (kube-bootstrap-0))\n")


def test_plan_on_a_worker_knows_nothing_of_the_cluster(cluster):
    host = cluster(role="worker", mode="manual")
    assert printed(host, "plan") == (
        0, "v2.8.0 is already the latest reachable release\n")


def test_plan_says_why_a_cluster_patch_cannot_be_chosen(cluster):
    host = cluster(mode="manual", runs="v2.8.7")
    assert printed(host, "plan")[1] == (
        "v2.8.7 -> v2.8.1  [cluster patch] manifest sync, no reboot\n"
        "Not yet:   the cluster runs v2.8.7, a release the upgrade graph does "
        "not list\n")


def status_lines(host):
    rc, out = printed(host, "status")
    assert rc == 0
    return out.splitlines()


def test_status_names_the_clusters_release(cluster):
    host = cluster()
    lines = status_lines(host)
    assert lines[:2] == ["Release:   v2.8.0", "Cluster:   v2.8.0"]
    assert "Upgrade:   none" in lines
    run_cli(host, "auto")
    lines = status_lines(host)
    assert lines[:2] == ["Release:   v2.8.0",
                         "Cluster:   v2.8.1 (cluster patch, synced 2026-11-21)"]
    assert "Upgrade:   none" in lines, "a sync is not a plan"


def test_status_says_why_a_cluster_patch_waits(cluster):
    host = cluster()
    host.extra_nodes = [other("worker-2", "v2.7.8")]
    run_cli(host, "auto")
    assert status_lines(host)[1] == (
        "Cluster:   v2.8.0; cluster patch v2.8.1 waits: node worker-2 reports "
        "v2.7.8, every node must run v2.8.0")


def test_status_says_when_a_wait_was_seen_and_what_looks_again(cluster):
    """The timer looks only inside its window: a reason seen on Saturday is
    in `status` all week, also when its cause is gone."""
    host = cluster()
    host.extra_nodes = [other("worker-2", "v2.7.8")]
    run_cli(host, "auto")
    host.extra_nodes = [other("worker-2")]
    host.clock = TUESDAY
    assert run_cli(host, "auto") == 0 and nothing_changed(host)
    lines = status_lines(host)
    assert lines[1].startswith("Cluster:   v2.8.0; cluster patch v2.8.1 waits: "
                               "node worker-2 reports v2.7.8")
    assert ("Waiting:   cluster patch v2.8.1, seen %s; the timer tries again "
            "inside the window, or now: `k4all-upgrade resume`"
            % sync_of(host)["at"][:16].replace("T", " ")) in lines
    assert run_cli(host, "resume") == 0
    assert cluster_release(host) == C
    assert not [line for line in status_lines(host) if line.startswith("Waiting:")]


def test_status_on_another_control_plane_names_the_node_that_syncs(cluster):
    host = cluster(role="control", runs=C)
    host.extra_nodes = [other("kube-bootstrap-0", node_type="bootstrap")]
    assert status_lines(host)[1] == (
        "Cluster:   v2.8.1 (cluster patch); node kube-bootstrap-0 syncs "
        "cluster patches")


def test_status_on_a_worker_says_where_the_clusters_release_is(cluster):
    # k4all#374: a worker cannot read it, and said nothing
    host = cluster(role="worker", runs=C)
    assert status_lines(host)[:2] == [
        "Release:   v2.8.0",
        "Cluster:   see `k4all-upgrade status` on a control plane"]
    assert "cluster" not in json.loads(printed(host, "status", "--json")[1])


def test_status_of_a_worker_before_its_join_has_no_cluster(cluster):
    host = cluster(role="worker")
    os.remove(host.path(ku.KUBELET_KUBECONFIG))
    assert not [line for line in status_lines(host) if line.startswith("Cluster:")]


def checked_for(host, release):
    """The k4all-operator's check on this node, made for ``release``."""
    host.annotations[ku.ANNOTATION_DRAIN_READINESS] = json.dumps({
        "v": 1, "at": host.now().strftime("%Y-%m-%dT%H:%M:%SZ"), "release": release,
        "blocks": 1, "disrupts": 0, "first": ["VMShutdown vms/db: the drain shuts the VM down"]})


def plan_readiness(host, *argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert run_cli(host, "plan", *argv) == 0
    text = out.getvalue()
    return text, text[text.index("Readiness:"):] if "Readiness:" in text else ""


@pytest.mark.parametrize("argv", [(), ("--to", C)])
def test_plan_of_a_cluster_patch_shows_no_check_of_a_drain(cluster, argv):
    # k4all#374: "the drain shuts the VM down", for a sync that drains nothing
    host = cluster(mode="manual")
    checked_for(host, R)
    text, shown = plan_readiness(host, *argv)
    assert "[cluster patch] manifest sync, no reboot" in text and not shown
    # the operator's check for the patch itself is about the cluster: it holds the sync
    checked_for(host, C)
    assert plan_readiness(host, *argv)[1].startswith("Readiness: 1 blocks")
    del host.annotations[ku.ANNOTATION_DRAIN_READINESS]
    assert not plan_readiness(host, *argv)[1]
    host.annotations[ku.ANNOTATION_DRAIN_READINESS] = "{"
    assert "unreadable" in plan_readiness(host, *argv)[1]


def test_plan_on_a_node_that_does_not_sync_shows_no_check_for_a_cluster_patch(cluster):
    # A target v2.8.1 from v2.7.8: the check of the hop's drain says v2.8.1 too.
    host = cluster(role="control", mode="manual")
    host.extra_nodes = [other("kube-bootstrap-0", node_type="bootstrap")]
    checked_for(host, C)
    text, shown = plan_readiness(host)
    assert "node kube-bootstrap-0 syncs it" in text and not shown


def test_status_after_a_cluster_patch_calls_its_check_up_to_date(cluster):
    host = cluster(mode="manual", runs=C)
    checked_for(host, C)
    assert "drain" not in printed(host, "status")[1]
    (line,) = [x for x in status_lines(host) if x.startswith("Readiness:")]
    assert "up to date" in line and line.endswith("was for v2.8.1, the release the cluster runs")
    host.release_manifest = manifest("v2.8.3")
    host._refresh_status()
    assert "was for v2.8.1, older than the release the cluster runs (v2.8.3)" in \
        printed(host, "status")[1]
    checked_for(host, "v2.9.0")
    assert "for v2.9.0" in printed(host, "status")[1] \
        and "the drain shuts" in printed(host, "status")[1], "a release ahead is no word of the past"


def test_status_keeps_the_check_of_a_hop_that_the_bootstrap_node_did_first(cluster):
    # That node's hop synced the manifest, so the cluster's release is newer
    # than this node's, and it is no cluster patch.
    host = cluster(version="v2.7.8", role="control", mode="manual", runs=R)
    host.extra_nodes = [other("kube-bootstrap-0", node_type="bootstrap")]
    checked_for(host, R)
    out = printed(host, "status")[1]
    assert "Cluster:   v2.8.0 (this node is still on v2.7.8)\n" in out
    assert "1 blocks" in out and "the drain shuts" in out and "up to date" not in out
    readiness = json.loads(printed(host, "status", "--json")[1])["readiness"]
    assert readiness["state"] == "fresh" and "upToDate" not in readiness


@pytest.mark.parametrize("phase", ["SYNC", "HOLD"])
def test_status_keeps_the_check_while_the_bootstrap_node_is_in_its_hop(cluster, phase):
    # Its hop writes the manifest in SYNC, and reports the release at the end.
    host = cluster(version="v2.7.8", role="control", mode="manual", runs=R)
    host.extra_nodes = [other("kube-bootstrap-0", "v2.7.8", "bootstrap", **{PHASE: phase})]
    checked_for(host, R)
    out = printed(host, "status")[1]
    assert "Cluster:   v2.8.0\n" in out, "a hop or a cluster patch: not sure yet"
    assert "the drain shuts" in out and "up to date" not in out


@pytest.mark.parametrize("node,line", [
    (other("worker-2", "v2.7.8"), "v2.8.1 (cluster patch)"),
    (other("worker-2", None), "v2.8.1\n"),
    (other("worker-2", ready=False), "v2.8.1 (cluster patch)"),
], ids=["older", "no release", "not Ready"])
def test_status_is_not_sure_of_a_cluster_patch_while_a_node_differs(cluster, node, line):
    host = cluster(mode="manual", runs=C)
    host.extra_nodes = [node]
    checked_for(host, C)
    out = printed(host, "status")[1]
    assert "Cluster:   " + line in out
    assert "the drain shuts" in out and "up to date" not in out


def test_status_json_has_the_clusters_release(cluster):
    host = cluster()
    run_cli(host, "auto")
    rc, out = printed(host, "status", "--json")
    info = json.loads(out)
    assert rc == 0 and info["version"] == R
    assert info["cluster"] == {"release": C, "syncNode": "k4all-node-1"}
    assert info["state"]["clusterSync"]["phase"] == "DONE"


def test_status_without_the_api_says_nothing_of_the_cluster(cluster):
    host = cluster()
    host.apiserver_up = False
    assert not [line for line in status_lines(host) if line.startswith("Cluster:")]


# --- an upgrade hop waits for the other large changes too ------------------------------------
def hop_waits(host):
    assert run_cli(host, "auto") == 0
    st = state(host)
    assert st["phase"] == "PREFLIGHT" and st["hold"] is None
    assert not [c for c in host.calls if c[:2] == ["bootc", "switch"]]
    return st.get("waiting")


def test_a_hop_waits_for_a_cni_switch(cluster):
    host = cluster(graph=GRAPH + [NODE_PATCH], patches=())
    host.extra_nodes = [other("worker-2", **{ku.ANNOTATION_CNI_SWITCH: "x"})]
    assert hop_waits(host) == "a CNI switch is in work (node worker-2)"
    host.extra_nodes = [other("worker-2")]
    host.pods = []
    run_cli(host, "auto")
    assert state(host).get("waiting") != "a CNI switch is in work (node worker-2)"
    assert state(host)["phase"] != "PREFLIGHT" or state(host)["hold"]


def test_a_worker_reads_the_cni_switch_on_its_own_node(cluster):
    """Its kubelet.conf reads no other Node: the operator marks every Node."""
    host = cluster(role="worker", graph=GRAPH + [NODE_PATCH], patches=())
    host.annotations[ku.ANNOTATION_CNI_SWITCH] = '{"step":"Cleaned"}'
    host.annotations[ku.ANNOTATION_CORDONED] = "true"
    host.annotations[TARGET] = "v2.8.3"
    assert run_cli(host, "agent") == 0
    assert state(host)["waiting"] == "a CNI switch is in work (node k4all-node-1)"
    assert host.annotations[PHASE] == "PREFLIGHT" and REASON not in host.annotations


def test_a_hop_waits_for_a_node_network_rollout(cluster):
    host = cluster(graph=GRAPH + [NODE_PATCH], patches=())
    host.network_bridges = [network("ovs-bridge", "Applying")]
    assert hop_waits(host) == "NetworkBridge ovs-bridge is being applied"


def test_a_hop_does_not_wait_for_a_rollout_that_waits_for_it(cluster):
    host = cluster(graph=GRAPH + [NODE_PATCH], patches=())
    host.network_bridges = [network("ovs-bridge", "Pending", [
        ("k4all-node-1", "Pending", "NodesBusy")])]
    run_cli(host, "auto")
    assert state(host).get("waiting") is None
    assert [c for c in host.calls if c[:2] == ["bootc", "switch"]]
