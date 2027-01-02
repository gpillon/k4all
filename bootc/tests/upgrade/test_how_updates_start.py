"""How an update starts on a node: by a person, or by itself (k4all#656).

The default is `manual` from v2.8.6 on, and it was `auto` before. So in the
upgrade into v2.8.6 the nodes of a cluster differ: one that has booted it has
the new default, the others have the old one and the tool of their release. OLD
is that tool, from its tag.
"""

import datetime
import json
import os
import re

import pytest
import yaml

from conftest import FakeHost, REPO, ku, publish_graph, release, run_cli
from test_any_control_plane_syncs import Cluster, Y, of
from test_cluster_sync import (C, R, cluster as sync_cluster,  # noqa: F401
                               cluster_release, patch, printed, sync_of)
from test_graph import shipped_tool

OLD, NEXT = "v2.8.5", "v2.8.9"
IN_WINDOW = datetime.datetime(2026, 11, 21, 2, 45)      # a Saturday
AFTER_IT = datetime.datetime(2026, 11, 21, 10, 0)
IMAGE_FILE = os.path.join(REPO, "bootc", "overlay", "usr", "local", "share",
                          "k4all-upgrade.yaml.default")


def text_of(*path):
    with open(os.path.join(REPO, *path), encoding="utf-8") as fh:
        return fh.read()


def new_default(host):
    """No file of the node, and this image's defaults for those of conftest.py."""
    host.write(ku.CONFIG_DEFAULT_FILE, text_of(IMAGE_FILE))
    if host.exists(ku.CONFIG_FILE):
        os.remove(host.path(ku.CONFIG_FILE))


def runs(host):
    return ku.current_version(host)


def is_worker(host):
    return ku.node_role(host) == "worker"


def state(host):
    return ku.load_state(host)


# --- the default, and a file that somebody wrote ----------------------------
def test_every_place_that_names_the_default_has_the_same():
    table = dict(re.findall(r"^\| `(mode|autoAllow)` \| `(\w+)` \|",
                            text_of("docs", "upgrade-settings.md"), re.M))
    assert table == {key: ku.DEFAULT_CONFIG[key] for key in ("mode", "autoAllow")}
    assert ku.DEFAULT_CONFIG["mode"] == "manual"
    assert ku.merge_config(yaml.safe_load(text_of(IMAGE_FILE))) == ku.merge_config({})


def test_no_installer_writes_the_file():
    """A new node has the default of its image."""
    for top in ("bootc/iso", "bootc/overlay", "k4all-anaconda-addon/com_k4all_installer"):
        for folder, _, names in os.walk(os.path.join(REPO, top)):
            for name in names:
                path = os.path.join(folder, name)
                if os.path.islink(path) or name.endswith((".pyc", ".png")):
                    continue
                with open(path, encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
                assert not re.search(r"(>|tee|cp \S+|write\w*\()\s*\"?\S*/etc/"
                                     r"k4all-upgrade\.yaml", text), path


@pytest.mark.parametrize("text,mode", [
    ("", "manual"),
    ("graphUrl: https://example.com/graph.json\n", "manual"),
    ("mode: auto\n", "auto"),
    ("mode: managed\nwindow: {days: [Sun]}\n", "managed"),
    ("mode: manual\nautoAllow: minor\n", "manual"),
    # only the timer reads these two: it was wanted
    ("window: {days: [Sun]}\n", "auto"),
    ("autoAllow: minor\n", "auto"),
])
def test_a_file_that_somebody_wrote_keeps_its_meaning(make_host, text, mode):
    host = make_host(version=Y)
    new_default(host)
    host.write(ku.CONFIG_FILE, text)
    assert ku.load_config(host)["mode"] == mode


# --- the upgrade into the release with the new default --------------------------
@pytest.fixture
def old(tmp_path):
    return shipped_tool(OLD, tmp_path)


def graph(*later):
    return [release("v2.8.0", "minor", "v2.7.8", "1.36.8", "1.36", 45,
                    syncManifest=True),
            release(Y, "patch", "v2.8.0", "1.36.8", "1.36", 45,
                    syncManifest=True)] + [
        release(v, "patch", Y, "1.36.8", "1.36", 45) for v in later]


CLUSTERS = {"one node": {"b1": "bootstrap"},
            "three control planes": {"b1": "bootstrap", "c1": "control",
                                     "c2": "control"},
            "with a worker": {"b1": "bootstrap", "w1": "worker"}}


@pytest.fixture(params=sorted(CLUSTERS))
def cluster(request, tmp_path):
    made = Cluster(tmp_path / "nodes", **CLUSTERS[request.param])
    for node in made.nodes:
        if is_worker(node):
            node.labels.pop(ku.LABEL_CONTROL_PLANE)
        node.clock = IN_WINDOW
        publish_graph(node, graph(NEXT))
    return made


def tool_of(node, old):
    return old if runs(node) == "v2.8.0" else ku


def boot(node, at=None):
    """The node boots the new image, with its tool and its default. ``at``: the
    time when it is back."""
    assert state(node)["phase"] == "REBOOT", state(node)
    node.clock = at or node.clock
    node.write(ku.IMAGE_RELEASE_MANIFEST, yaml.safe_dump(of(Y)))
    new_default(node)
    run_cli(node, "resume", "--boot")


def timers(cluster, old, back=None):
    """One pass of the timer of each node, the last node first."""
    for node in reversed(cluster.nodes):
        if is_worker(node):
            node.unschedulable = True       # an admin drained it
        tool_of(node, old).main(["auto"], host=node)
        if (state(node) or {}).get("phase") == "REBOOT":
            boot(node, back)


@pytest.mark.parametrize("back", [IN_WINDOW, AFTER_IT])
def test_the_timers_bring_every_node_to_it_and_none_further(cluster, old, back):
    """The plan of each timer goes on to NEXT. All nodes stop at Y, whether
    the window is still open when they are back or not."""
    for _ in range(3):
        timers(cluster, old, back)
    for node in cluster.nodes:      # and a week later
        node.clock = IN_WINDOW + datetime.timedelta(days=7)
    timers(cluster, old)
    for node in cluster.nodes:
        st = state(node)
        assert (runs(node), st["phase"], st["current"]) == (Y, "DONE", Y)
        assert not st["pending"] and not st["hold"] and node.reboots == 1
        assert ku.ANNOTATION_PHASE not in node.annotations
        assert st["history"][-1]["result"] == "dropped"
        assert "a person does" in st["history"][-1]["reason"]
    assert cluster.applied() == [("b1", Y)], "the components came once"
    assert cluster.release == Y


def test_a_node_that_comes_a_week_later_stops_at_it_too(cluster, old):
    last = cluster.nodes[-1]
    for node in cluster.nodes:
        publish_graph(node, graph())
    others, cluster.nodes = cluster.nodes, cluster.nodes[:-1]
    for _ in range(3):
        timers(cluster, old)
    cluster.nodes = others
    for node in cluster.nodes:
        node.clock = IN_WINDOW + datetime.timedelta(days=7)
        publish_graph(node, graph(NEXT))
    for _ in range(3):
        timers(cluster, old)
    assert {runs(n) for n in cluster.nodes} == {Y}
    assert state(last)["phase"] == "DONE"


def test_a_cluster_upgrade_goes_on_over_nodes_with_either_default(cluster, old):
    for target in (Y, NEXT):
        for node in cluster.nodes:
            node.clock = AFTER_IT
            node.annotations[ku.ANNOTATION_CORDONED] = "true"
            node.annotations[ku.ANNOTATION_TARGET] = target
            tool_of(node, old).main(["agent"], host=node)
            boot(node)
            assert node.annotations[ku.ANNOTATION_DONE] == target
            assert runs(node) == target
            # and no timer starts something beside it
            node.clock = IN_WINDOW
            run_cli(node, "auto")
            assert state(node)["phase"] == "DONE"


# --- a hop that is under way ---------------------------------------------------
@pytest.fixture
def booted(make_host, old):
    """One node whose old timer started the hop, before the first start of the
    new tool."""
    host = make_host(version="v2.8.0", kubernetes="1.36.8")
    host.clock = IN_WINDOW
    publish_graph(host, graph())
    host.release_manifest = of("v2.8.0")
    old.main(["auto"], host=host)
    assert state(host)["mode"] == "auto" and state(host)["phase"] == "REBOOT"
    host.write(ku.IMAGE_RELEASE_MANIFEST, yaml.safe_dump(of(Y)))
    new_default(host)
    return host


def test_a_hold_after_the_reboot_is_ended_as_before(booted, monkeypatch):
    real = ku.Upgrader.sync
    monkeypatch.setattr(ku.Upgrader, "sync", lambda *_: (_ for _ in ()).throw(
        ku.UpgradeError("components failed after the sync: traefik")))
    run_cli(booted, "resume", "--boot")
    held = state(booted)
    assert held["phase"] == "SYNC" and "traefik" in held["hold"]["reason"]
    run_cli(booted, "auto")
    assert state(booted) == held, "the timer leaves it alone, as with auto"
    monkeypatch.setattr(ku.Upgrader, "sync", real)
    assert run_cli(booted, "clear-hold") == 0
    assert run_cli(booted, "resume") == 0
    assert state(booted)["phase"] == "DONE" and state(booted)["current"] == Y


def test_a_reboot_in_the_middle_of_the_sync_goes_on(booted, monkeypatch):
    real = ku.Upgrader.sync
    monkeypatch.setattr(ku.Upgrader, "sync", lambda *_: (_ for _ in ()).throw(
        KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        run_cli(booted, "resume", "--boot")
    assert state(booted)["phase"] == "SYNC"
    monkeypatch.setattr(ku.Upgrader, "sync", real)
    run_cli(booted, "auto")
    assert state(booted)["phase"] == "SYNC", "it is not the timer's, as with auto"
    run_cli(booted, "resume", "--boot")
    assert state(booted)["phase"] == "DONE"


def test_a_rollback_is_tried_again_by_the_old_timer(booted, old, monkeypatch):
    """Back on the old image the node has the old default again."""
    real = ku.Upgrader.post_boot
    monkeypatch.setattr(ku.Upgrader, "post_boot", lambda *_: (_ for _ in ()).throw(
        ku.RollbackNeeded("the kubelet is not healthy")))
    run_cli(booted, "resume", "--boot")
    assert state(booted)["phase"] == "ROLLBACK_REBOOT"
    assert runs(booted) == "v2.8.0"
    monkeypatch.setattr(ku.Upgrader, "post_boot", real)
    booted.write(ku.CONFIG_DEFAULT_FILE, "mode: auto\n")
    old.main(["resume", "--boot"], host=booted)
    assert state(booted)["hold"]["reason"].startswith("rolled back to v2.8.0")
    old.main(["clear-hold", "--abandon"], host=booted)
    old.main(["auto"], host=booted)
    boot(booted)
    assert state(booted)["phase"] == "DONE" and runs(booted) == Y


# --- the sync of a cluster patch -----------------------------------------------
def timers_sync(host, phase, **more):
    """A sync that the timer chose when the mode was auto."""
    st = ku.new_state(None, "auto", [], R, "img")
    st["phase"] = "DONE"
    st["clusterSync"] = dict(ku.new_cluster_sync(
        ku.find_cluster_patch(ku.load_best_graph(host, ku.load_config(host)), C),
        R, "auto", IN_WINDOW.isoformat()), phase=phase, **more)
    ku.save_state(host, st)
    new_default(host)


def test_a_sync_that_was_interrupted_goes_on_with_the_agent(sync_cluster):  # noqa: F811
    host = sync_cluster()
    timers_sync(host, ku.CLUSTER_SYNC_SYNC)
    run_cli(host, "auto")
    assert cluster_release(host) == R
    assert run_cli(host, "agent") == 0
    assert sync_of(host)["phase"] == ku.CLUSTER_SYNC_DONE
    assert cluster_release(host) == C


def test_a_sync_on_hold_waits_for_resume(sync_cluster):  # noqa: F811
    host = sync_cluster()
    timers_sync(host, ku.CLUSTER_SYNC_SYNC,
                hold={"reason": "failed", "phase": "SYNC", "at": "x"})
    run_cli(host, "auto")
    run_cli(host, "agent")
    assert sync_of(host)["hold"]
    assert run_cli(host, "resume") == 0
    assert cluster_release(host) == C


def test_a_sync_that_only_waited_is_forgotten(sync_cluster):  # noqa: F811
    """Nobody would look at it again, and `status` said that the timer does."""
    host = sync_cluster()
    timers_sync(host, ku.CLUSTER_SYNC_PREFLIGHT, waiting="node w1 is behind")
    run_cli(host, "auto")
    assert sync_of(host) is None and cluster_release(host) == R
    assert "the timer" not in printed(host, "status")[1]


# --- a person writes the mode while a hop of the timer waits ---------------------
@pytest.fixture(params=["manual", "managed"])
def waits(request, make_host):
    """A worker whose hop waits for its drain."""
    host = make_host(version=Y, kubernetes="1.36.8", role="worker")
    publish_graph(host, graph(NEXT))
    host.clock = IN_WINDOW
    run_cli(host, "auto")
    assert state(host)["waiting"] and state(host)["phase"] == "PREFLIGHT"
    host.write(ku.CONFIG_FILE, "mode: %s\n" % request.param)
    return host


@pytest.mark.parametrize("command", ["auto", "resume"])
def test_its_plan_is_dropped(waits, command):
    waits.unschedulable = True
    assert run_cli(waits, command) == 0
    st = state(waits)
    assert st["phase"] == "DONE" and not st["hop"] and waits.reboots == 0
    out = printed(waits, "status")[1]
    assert "Dropped:   v2.8.9 waits: in mode " in out and "Waiting:" not in out


def test_run_starts_the_hop_at_once(waits):
    waits.unschedulable = True
    waits.clock = AFTER_IT
    assert run_cli(waits, "run", "--yes") == 0
    assert state(waits)["mode"] == "run" and state(waits)["phase"] == "REBOOT"


# --- what status and the login say ---------------------------------------------
@pytest.mark.parametrize("config,says", [
    ({}, "started by a person"),
    ({"mode": "managed"}, "started by a person, on the Upgrades page of Headlamp"),
    ({"mode": "auto"}, "by itself, Saturday 02:30; a new minor is started by a person"),
    ({"mode": "auto", "autoAllow": "minor", "window": {"days": ["Sun", "Wed"], "start": "23:00"}},
     "by itself, Wednesday, Sunday 23:00"),
    ({"mode": "auto", "autoAllow": "minor", "window": {"days": ku.DAY_NAMES}},
     "by itself, every day 02:30"),
    ({"mode": "auto", "window": {"days": []}},
     "by itself, but the window has no day, so never"),
])
def test_how_updates_start(config, says):
    assert ku.how_updates_start(ku.merge_config(config)) == says


def node(make_host, *later, config=None, role="bootstrap"):
    host = make_host(version=Y, kubernetes="1.36.8", role=role)
    new_default(host)
    if config:
        host.write(ku.CONFIG_FILE, config)
    host.clock = AFTER_IT
    publish_graph(host, graph(*later))
    return host


def updates(host):
    """The two lines, which `status` and the login message have."""
    lines = printed(host, "status", "--updates")[1].splitlines()
    assert "\n".join(lines) + "\n" in printed(host, "status")[1]
    return lines


BY_HAND = ("New:       %s is there. To start it: k4all > Upgrades in Headlamp, "
           "or `sudo k4all-upgrade run`")


def test_the_timer_looks_and_starts_nothing(make_host):
    host = node(make_host, NEXT)
    assert updates(host) == ["Updates:   started by a person"], "before its first look"
    host.clock = IN_WINDOW
    assert run_cli(host, "auto") == 0
    assert updates(host) == ["Updates:   started by a person", BY_HAND % NEXT]
    assert json.loads(printed(host, "status", "--json")[1])["updates"] == {
        "start": "started by a person", "new": [NEXT]}
    assert state(host) is None and not host.reboots
    # the line goes with the update
    run_cli(host, "run", "--yes")
    assert len(updates(host)) == 1, "the lines of the upgrade say it now"
    run_cli(host, "resume", "--boot")
    assert runs(host) == NEXT and len(updates(host)) == 1


def test_it_looks_every_six_hours(make_host, monkeypatch):
    host, looks = node(make_host), []
    fetch = FakeHost.fetch
    monkeypatch.setattr(FakeHost, "fetch", lambda *a, **k: looks.append(1) or fetch(*a, **k))
    for _ in range(3):
        run_cli(host, "auto")
    assert len(looks) == 1
    publish_graph(host, graph(NEXT))
    host.clock += datetime.timedelta(hours=7)
    run_cli(host, "auto")
    assert len(looks) == 2 and len(updates(host)) == 2
    # no answer: what it saw stays, and the journal has one line in six hours
    host.urls.clear()
    host.clock += datetime.timedelta(hours=7)
    for _ in range(3):
        run_cli(host, "auto")
    assert len(looks) == 3 and len(updates(host)) == 2


@pytest.mark.parametrize("config,says", [
    ("mode: auto\n", ["New:       v2.8.9 is there, and starts by itself",
                      BY_HAND % "v2.9.0"]),
    ("mode: auto\nautoAllow: minor\n",
     ["New:       v2.9.0 is there, and starts by itself"]),
    ("mode: manual\n", [BY_HAND % "v2.9.0"]),
])
def test_a_minor_waits_for_a_person_also_in_mode_auto(make_host, config, says):
    host = node(make_host, config=config)
    publish_graph(host, graph(NEXT) + [
        release("v2.9.0", "minor", NEXT, "1.37.0", "1.37", 45)])
    run_cli(host, "auto")
    assert updates(host)[1:] == says


def test_a_cluster_patch_is_named_until_the_cluster_runs_it(sync_cluster):  # noqa: F811
    host = sync_cluster()
    new_default(host)
    host.clock = IN_WINDOW
    run_cli(host, "auto")
    assert cluster_release(host) == R, "nothing started"
    assert updates(host)[1] == BY_HAND % C
    assert run_cli(host, "run", "--yes") == 0
    assert cluster_release(host) == C and len(updates(host)) == 1


@pytest.mark.parametrize("sync,named", [
    ({"phase": ku.CLUSTER_SYNC_SYNC}, False),
    ({"phase": ku.CLUSTER_SYNC_PREFLIGHT, "waiting": "a node is away"}, False),
    ({"phase": ku.CLUSTER_SYNC_SYNC, "hold": {"reason": "no"}}, False),
    ({"phase": ku.CLUSTER_SYNC_DONE}, True),        # the cluster went back since
    ({"phase": ku.CLUSTER_SYNC_SYNC, "release": R}, True),      # an older one
])
def test_a_cluster_patch_that_is_being_synced_is_not_offered(
        sync_cluster, sync, named):  # noqa: F811
    host = sync_cluster()
    new_default(host)
    host.clock = IN_WINDOW
    run_cli(host, "auto")
    ku.save_state(host, {"clusterSync": {"release": C, **sync}})
    assert updates(host)[1:] == ([BY_HAND % C] if named else [])


def test_a_prerelease_is_not_named(sync_cluster):  # noqa: F811
    host = sync_cluster(patches=())
    new_default(host)
    publish_graph(host, graph()[:1], [patch(host, "v2.8.1-rc.1")])
    run_cli(host, "auto")
    assert len(updates(host)) == 1
