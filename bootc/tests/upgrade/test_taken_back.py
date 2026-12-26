"""A release that is taken back after a node planned it.

A person takes a release back by making the one before it Latest again: the
published graph then ends at that older release (docs/releasing.md, "To take
a promotion back"). A node that saved a plan for the bad release drops it,
or plans again, before the hop starts and once more when its image is
downloaded. From the first change of the cluster on, the hop goes to its
end. A node that cannot read the published graph goes on with its plan.

The graph of a release that was taken back is the graph from before its
promotion, and GitHub can serve that one for minutes after a promotion too:
a release that is only not listed is looked for twice.
"""

import datetime

import pytest

from conftest import (Proc, index_digest, ku, publish_graph, release, run_cli,
                      write_graph)

SATURDAY = datetime.datetime(2026, 11, 21, 2, 45)       # inside the window
NEXT_SATURDAY = datetime.datetime(2026, 11, 28, 2, 45)


def rel(version, kind, min_from, kubernetes="1.36.8", **extra):
    return release(version, kind, min_from, kubernetes, "1.36", 45, **extra)


BEFORE = [
    rel("v2.7.8", "patch", "v2.7.0"),
    rel("v2.8.0", "minor", "v2.7.8"),
    rel("v2.8.2", "patch", "v2.8.0"),
]
WITH_BAD = BEFORE + [rel("v2.8.3", "patch", "v2.8.0")]
WITH_BAD_KUBERNETES = BEFORE + [rel("v2.8.3", "patch", "v2.8.0", "1.36.9")]
WITH_NEXT = BEFORE + [rel("v2.8.3", "patch", "v2.8.0", blocked=True),
                      rel("v2.8.4", "patch", "v2.8.0")]
GIVEN_UP = BEFORE + [rel("v2.8.4", "patch", "v2.8.0")]
CANDIDATE_GRAPH = "https://github.com/gpillon/k4all/releases/download/" \
                  "v2.9.0-rc.1/upgrade-graph.json"
GONE = "v2.8.3 is not in the published graph (it was taken back, or GitHub " \
       "still serves an older graph)"


@pytest.fixture
def node(make_host):
    """A node on v2.8.2 (or ``version``) while v2.8.3 is Latest. The graph
    in its image ends at its own release."""
    def make(mode="manual", version="v2.8.2", graph=WITH_BAD, allow="patch",
             **kw):
        kw.setdefault("role", "bootstrap")
        host = make_host(version=version, kubernetes="1.36.8", **kw)
        write_graph(host, [r for r in BEFORE
                           if ku.parse_version(r["version"])
                           <= ku.parse_version(version)])
        publish_graph(host, graph)
        host.write(ku.CONFIG_FILE, "mode: %s\nautoAllow: %s\n" % (mode, allow))
        host.clock = SATURDAY
        return host
    return make


def take_back(host):
    publish_graph(host, BEFORE)


def state(host):
    return ku.load_state(host)


def last(host):
    return state(host)["history"][-1]


def downloaded(host):
    return [c[-1].rsplit(":", 1)[-1] for c in host.calls
            if c[:3] == ["bootc", "switch", "--download-only"]]


def dropped(host, why=GONE):
    """The plan is over, with a message and without a HOLD."""
    st = state(host)
    assert (st["phase"], st["hop"], st["pending"], st["hold"]) \
        == ("DONE", None, [], None)
    assert (last(host)["to"], last(host)["result"]) == ("v2.8.3", "dropped")
    assert last(host)["reason"].startswith(why)
    assert [m for m in host.logs if m.startswith("plan dropped: " + why)]
    assert host.booted["version"] != "v2.8.3"
    return True


def cluster_untouched(host):
    """Nothing of a hop that was given up after its download is left."""
    assert host.staged is None
    assert not host.unschedulable
    assert ku.ANNOTATION_IN_PROGRESS not in host.annotations
    assert ku.LABEL_DRAINING not in host.labels
    return True


def during_the_download(host, change):
    """``change`` happens while bootc downloads the image."""
    bootc = host._bootc

    def slow(args):
        if args[:1] == ["switch"]:
            change(host)
        return bootc(args)
    host._bootc = slow


def during_the_wait(host, change):
    """``change`` happens between the two looks at the graph."""
    sleep = host.sleep

    def longer(seconds):
        sleep(seconds)
        if seconds == ku.GRAPH_AGAIN_SECONDS:
            change(host)
    host.sleep = longer


def breaks(host, step):
    """The command of ``step`` fails until the returned function is called."""
    real, broken = host._dispatch, [True]

    def dispatch(argv, text):
        if broken and step(argv):
            return Proc(returncode=1, stderr="broken")
        return real(argv, text)
    host._dispatch = dispatch
    return broken.clear


def is_drain(argv):
    return argv[0] == "kubectl" and "drain" in argv


def is_switch(argv):
    return argv[:2] == ["bootc", "switch"]


def is_scale(argv):
    return argv[0] == "kubectl" and "scale" in argv


def is_unpause(argv):
    return argv[-2:] == [ku.ANNOTATION_IN_PROGRESS + "-", "--overwrite"]


def is_kubeadm_apply(argv):
    return argv[1:3] == ["upgrade", "apply"]


# --- before the hop starts -------------------------------------------------
@pytest.mark.parametrize("command", ["auto", "resume"])
def test_a_worker_that_waited_for_its_drain_does_not_go(node, command):
    host = node("auto", role="worker")
    run_cli(host, "auto")
    assert "is not cordoned" in state(host)["waiting"]
    take_back(host)
    host.unschedulable = True
    host.clock = NEXT_SATURDAY
    assert run_cli(host, command) == 0
    assert dropped(host) and not downloaded(host)
    assert [m for m in host.logs if "is still cordoned" in m], \
        "whoever drained it hears that there is no hop to wait for"


def test_a_hold_whose_cause_is_gone_does_not_go(node):
    host = node("auto")
    host.free_gib = lambda path: 1.0
    run_cli(host, "auto")
    assert state(host)["hold"]
    take_back(host)
    host.free_gib = lambda path: 50.0
    host.clock = NEXT_SATURDAY
    run_cli(host, "auto")
    assert dropped(host) and not downloaded(host)


def test_the_rest_of_a_timer_plan_goes_to_the_release_that_is_latest(node):
    host = node("auto", version="v2.7.8", allow="minor")
    run_cli(host, "auto")
    host.clock += datetime.timedelta(days=2)
    run_cli(host, "resume", "--boot")
    assert [r["version"] for r in state(host)["pending"]] == ["v2.8.3"]
    take_back(host)
    host.clock = NEXT_SATURDAY
    run_cli(host, "auto")
    assert host.booted["version"] == "v2.8.2"
    assert last(host)["result"] == "replanned"


def test_the_rest_of_a_run_is_dropped_after_its_reboot(node):
    host = node(version="v2.7.8")
    run_cli(host, "run", "--yes")
    assert host.booted["version"] == "v2.8.0"
    take_back(host)
    assert run_cli(host, "resume", "--boot") == 0
    assert dropped(host, GONE + ": `k4all-upgrade run` makes a new plan")
    assert run_cli(host, "run", "--yes") == 0, "nothing is in the way of it"
    assert host.booted["version"] == "v2.8.2"


def test_the_agent_takes_no_target_that_was_taken_back(node):
    host = node("managed")
    take_back(host)
    host.annotations[ku.ANNOTATION_TARGET] = "v2.8.3"
    run_cli(host, "agent")
    assert not downloaded(host)
    assert host.annotations[ku.ANNOTATION_REASON] == ku.REASON_TARGET_REJECTED


@pytest.mark.parametrize("graph", [WITH_NEXT, GIVEN_UP],
                         ids=["blocked", "not listed"])
@pytest.mark.parametrize("mode", ["auto", "manual"])
def test_a_hold_that_never_ends_does_not_keep_the_node_from_the_next_release(
        node, mode, graph):
    """The preflight refuses v2.8.3 for a reason that does not go away, such
    as an older Kubernetes minor. v2.8.4 takes its place and is Latest."""
    host = node(mode)
    real = ku.Upgrader.preflight

    def preflight(self, st):
        if st["hop"]["to"] == "v2.8.3":
            raise ku.UpgradeError("this node cannot go to v2.8.3")
        real(self, st)
    ku.Upgrader.preflight = preflight
    try:
        run_cli(host, *(["auto"] if mode == "auto" else ["run", "--yes"]))
        assert "cannot go to v2.8.3" in state(host)["hold"]["reason"]
        publish_graph(host, graph)
        host.clock = NEXT_SATURDAY
        run_cli(host, "auto" if mode == "auto" else "resume")
    finally:
        ku.Upgrader.preflight = real
    if mode == "auto":
        assert host.booted["version"] == "v2.8.4"
    elif graph is GIVEN_UP:
        assert dropped(host)
    else:
        assert "v2.8.3 is blocked" in state(host)["hold"]["reason"], \
            "the target of a person: a person decides"


# --- a graph that is old for a moment ----------------------------------------
@pytest.mark.parametrize("moment", ["before", "download"])
def test_an_old_graph_for_a_moment_does_not_end_a_good_plan(node, moment):
    host = node("auto", role="worker")
    if moment == "before":
        run_cli(host, "auto")
        take_back(host)
    else:
        during_the_download(host, take_back)
    during_the_wait(host, lambda h: publish_graph(h, WITH_BAD))
    host.unschedulable = True
    host.clock = NEXT_SATURDAY
    run_cli(host, "auto")
    assert host.booted["version"] == "v2.8.3"
    assert downloaded(host) == ["v2.8.3"]
    assert host.sleeps.count(ku.GRAPH_AGAIN_SECONDS) == 1


def test_a_graph_that_cannot_be_read_the_second_time_changes_nothing(node):
    host = node()
    during_the_download(host, take_back)
    during_the_wait(host, lambda h: h.urls.clear())
    assert run_cli(host, "run", "--yes") == 3
    assert dropped(host) and cluster_untouched(host)


def test_a_blocked_release_is_certain_at_once(node):
    host = node("auto")
    during_the_download(host, lambda h: publish_graph(h, WITH_NEXT))
    run_cli(host, "auto")
    assert ku.GRAPH_AGAIN_SECONDS not in host.sleeps


@pytest.mark.parametrize("answer", [
    b"", b"<html>", b"[]", b'{"message": "Not Found"}', b'{"releases": null}',
    b'{"releases": []}', b'{"releases": [{"version": "v2.8.2"}]}'])
def test_an_answer_that_is_no_graph_changes_nothing(node, answer):
    host = node()

    def change(host):
        host.urls = dict.fromkeys(host.urls, answer)
    during_the_download(host, change)
    assert run_cli(host, "run", "--yes") == 0
    assert host.booted["version"] == "v2.8.3"


# --- the image is downloaded -----------------------------------------------
@pytest.mark.parametrize("mode", ["auto", "manual"])
def test_taken_back_during_the_download(node, mode):
    host = node(mode)
    during_the_download(host, take_back)
    if mode == "auto":
        assert run_cli(host, "auto") == 0
    else:
        assert run_cli(host, "run", "--yes") == 3, "it is not on its target"
    assert downloaded(host) == ["v2.8.3"]
    assert dropped(host) and cluster_untouched(host)
    assert host.reboots == 0


def test_the_paused_operator_comes_back(node):
    host = node(graph=WITH_BAD_KUBERNETES)
    during_the_download(host, take_back)
    assert run_cli(host, "run", "--yes") == 3
    assert host.operator_scale_history == [0, 1]
    assert dropped(host) and cluster_untouched(host)


def test_a_blocked_release_and_its_successor_during_the_download(node):
    host = node("auto")
    during_the_download(host, lambda h: publish_graph(h, WITH_NEXT))
    run_cli(host, "auto")
    assert downloaded(host) == ["v2.8.3", "v2.8.4"]
    assert host.booted["version"] == "v2.8.4"


def test_a_run_whose_target_is_blocked_during_the_download(node):
    host = node()
    during_the_download(host, lambda h: publish_graph(h, WITH_NEXT))
    assert run_cli(host, "run", "--yes") == 3
    assert dropped(host, "v2.8.3 is blocked") and cluster_untouched(host)


def test_a_hold_in_the_drain_that_goes_on_days_later(node):
    host = node(nodes=2)
    repair = breaks(host, is_drain)
    run_cli(host, "run", "--yes")
    assert state(host)["hold"]["phase"] == "DRAIN"
    host.unschedulable = True       # kubectl drain cordons before it fails
    repair()
    take_back(host)
    run_cli(host, "clear-hold")
    assert run_cli(host, "resume") == 0
    assert dropped(host) and cluster_untouched(host)


def test_an_image_that_cannot_be_removed_is_said(node):
    host = node()
    host.cleanup_fails = True
    during_the_download(host, take_back)
    assert run_cli(host, "run", "--yes") == 3
    assert dropped(host)
    assert [m for m in host.logs if m.startswith("WARNING: the downloaded "
                                                 "image of v2.8.3")]


def test_a_bootc_that_does_not_answer_does_not_stop_the_end(node):
    """The image is gone by then: a HOLD would let the hop go on without
    one when the release is listed again."""
    host = node()
    during_the_download(host, take_back)
    real, cleaned = host._dispatch, []

    def dispatch(argv, text):
        if argv[:2] == ["rpm-ostree", "cleanup"]:
            cleaned.append(argv)
        elif cleaned and argv[:2] == ["bootc", "status"]:
            return Proc(returncode=124, stderr="timed out")
        return real(argv, text)
    host._dispatch = dispatch
    assert run_cli(host, "run", "--yes") == 3
    assert dropped(host) and cluster_untouched(host)
    assert [m for m in host.logs if m.startswith(
        "WARNING: the downloaded image of v2.8.3 may still be there")]


@pytest.mark.parametrize("phase, step", [("PRE_REBOOT", is_kubeadm_apply),
                                         ("DRAIN", is_drain)])
def test_a_hop_without_its_image_downloads_it_again(node, phase, step):
    """No kubeadm and no reboot with nothing staged."""
    host = node(nodes=2, graph=WITH_BAD_KUBERNETES)
    repair = breaks(host, step)
    run_cli(host, "run", "--yes")
    assert state(host)["hold"]["phase"] == phase
    repair()
    host.staged = None              # a reboot by hand drops it
    host.calls.clear()
    run_cli(host, "clear-hold")
    run_cli(host, "resume")
    assert host.booted["version"] == "v2.8.3"
    names = [c[:2] for c in host.calls]
    assert names.count(["bootc", "switch"]) == 1
    if phase == "PRE_REBOOT":
        first = next(i for i, c in enumerate(host.calls) if is_kubeadm_apply(c))
        assert names.index(["bootc", "switch"]) < first


@pytest.mark.parametrize("listed_again", [False, True])
def test_a_pause_that_cannot_be_removed_is_a_hold(node, listed_again):
    """Left behind in silence, it stops the k4all-operator on the whole
    cluster."""
    host = node()
    during_the_download(host, take_back)
    repair = breaks(host, is_unpause)
    assert run_cli(host, "run", "--yes") == 1
    assert ku.ANNOTATION_IN_PROGRESS in state(host)["hold"]["reason"]
    assert host.staged, "the hop can still go on"
    repair()
    if listed_again:
        publish_graph(host, WITH_BAD)
    run_cli(host, "clear-hold")
    run_cli(host, "resume")
    if listed_again:
        assert host.booted["version"] == "v2.8.3"
    else:
        assert dropped(host) and cluster_untouched(host)


def test_a_pause_that_goes_at_the_second_try(node):
    host = node()
    during_the_download(host, take_back)
    repair, real = breaks(host, is_unpause), host._dispatch

    def once(argv, text):
        got = real(argv, text)
        if is_unpause(argv):
            repair()
        return got
    host._dispatch = once
    assert run_cli(host, "run", "--yes") == 3
    assert dropped(host) and cluster_untouched(host)


# --- the node runs the target, and the hop does not know it ------------------
def reboot_that_does_not_start(host):
    """bootc releases the downloaded image for the next boot, and the reboot
    does not start."""
    bootc = host._bootc

    def apply(args):
        if args[:1] == ["upgrade"]:
            host._bootc = bootc
            return Proc(returncode=1, stderr="Failed to start reboot.target")
        return bootc(args)
    host._bootc = apply


@pytest.mark.parametrize("graph", [WITH_BAD, BEFORE],
                         ids=["listed", "taken back"])
@pytest.mark.parametrize("mode", ["auto", "manual", "managed"])
def test_a_node_that_booted_the_target_ends_its_hop(node, mode, graph):
    host = node(mode, nodes=2)
    reboot_that_does_not_start(host)
    if mode == "managed":
        host.annotations[ku.ANNOTATION_TARGET] = "v2.8.3"
        run_cli(host, "agent")
    else:
        run_cli(host, *(["auto"] if mode == "auto" else ["run", "--yes"]))
    assert state(host)["hold"]["phase"] == "DRAIN"
    host.unschedulable = True           # by the tool, or by the operator
    host.reboot_now()                   # a person: `systemctl reboot`
    publish_graph(host, graph)
    host.calls.clear()
    run_cli(host, "clear-hold")
    assert run_cli(host, "resume") == 0
    st = state(host)
    assert (st["phase"], st["current"], st["hold"]) == ("DONE", "v2.8.3", None)
    assert last(host)["result"] == "ok"
    assert not downloaded(host) and host.reboots == 1
    assert not [c for c in host.calls if is_drain(c)]
    assert host.unschedulable == (mode == "managed"), \
        "the operator uncordons the node that it cordoned"


def test_the_image_applied_by_hand_after_a_drain_that_failed(node):
    host = node(nodes=2)
    breaks(host, is_drain)
    run_cli(host, "run", "--yes")
    host.unschedulable = True       # kubectl drain cordons before it fails
    host.reboot_now()
    run_cli(host, "clear-hold")
    assert run_cli(host, "resume") == 0
    assert state(host)["current"] == "v2.8.3"
    assert not host.unschedulable


def test_another_image_of_the_same_version_is_not_the_target(node):
    host = node()
    reboot_that_does_not_start(host)
    run_cli(host, "run", "--yes")
    image = state(host)["hop"]["image"]
    host.reboot_now()
    host.booted.update(image="localhost/k4all-bootc:v2.8.3",
                       digest="sha256:" + "0" * 64)
    host.calls.clear()
    run_cli(host, "clear-hold")
    run_cli(host, "resume")
    assert downloaded(host) == ["v2.8.3"]
    assert host.booted["image"] == image


def by_index_digest(graph):
    """``graph`` as it is published: each hop's image is named by the digest
    of its index, which `bootc status` does not know."""
    return [dict(r, indexDigest=index_digest(r["version"])) for r in graph]


@pytest.mark.parametrize("how", ["the hop's image", "by tag", "unreadable"])
@pytest.mark.parametrize("phase, step", [("STAGE", is_switch),
                                         ("PRE_REBOOT", is_kubeadm_apply)])
def test_a_target_booted_before_kubeadm_was_over_is_not_the_end(
        node, phase, step, how):
    """A person helps with `bootc switch ... --apply`. The checks after the
    reboot do not see a control plane that stayed behind, so the hop would
    end well."""
    host = node(graph=by_index_digest(WITH_BAD_KUBERNETES), nodes=2)
    repair = breaks(host, step)
    run_cli(host, "run", "--yes")
    st = state(host)
    assert st["hold"]["phase"] == phase
    assert st["hop"]["image"].endswith("@" + index_digest("v2.8.3"))
    repair()
    ref = "ghcr.io/gpillon/k4all-bootc:v2.8.3" if how == "by tag" \
        else st["hop"]["image"]
    host.run(["bootc", "switch", "--download-only", ref])
    host.reboot_now()
    if how == "unreadable":
        host.booted.update(image="", digest="")
    host.calls.clear()
    run_cli(host, "clear-hold")
    assert run_cli(host, "resume") == 1
    reason = state(host)["hold"]["reason"]
    assert "drain the node, go back with `bootc rollback`" in reason
    assert "do not go back: an older etcd" in reason
    assert len(reason) < ku.MESSAGE_MAX, "the Node shows all of it"
    assert not downloaded(host) and not [c for c in host.calls if is_drain(c)]
    assert host.apiserver == "1.36.8" and state(host)["current"] == "v2.8.2"

    host.unschedulable = True           # the advice: a drain, and back
    host.run(["bootc", "rollback"])
    host.reboot_now()
    run_cli(host, "clear-hold")
    run_cli(host, "resume")
    run_cli(host, "resume", "--boot")
    assert (state(host)["phase"], state(host)["current"]) == ("DONE", "v2.8.3")
    assert host.apiserver == "1.36.9"
    assert not host.unschedulable


def test_a_cordon_of_a_person_after_the_reboot_stays(node):
    """The hop uncordons once. A HOLD in SYNC can last for days."""
    host = node(graph=WITH_BAD_KUBERNETES, nodes=2)
    run_cli(host, "run", "--yes")
    host.unschedulable = True           # by the drain of the hop
    repair = breaks(host, is_scale)
    run_cli(host, "resume", "--boot")
    assert state(host)["hold"]["phase"] == "SYNC"
    assert not host.unschedulable
    host.unschedulable = True           # by a person
    repair()
    run_cli(host, "clear-hold")
    assert run_cli(host, "resume") == 0
    assert state(host)["phase"] == "DONE"
    assert host.unschedulable


# --- hops that go to their end ---------------------------------------------
def test_a_hop_that_changed_the_cluster_goes_to_its_end(node):
    host = node(graph=WITH_BAD_KUBERNETES)
    repair = breaks(host, is_kubeadm_apply)
    run_cli(host, "run", "--yes")
    assert state(host)["hold"]["phase"] == "PRE_REBOOT"
    repair()
    take_back(host)
    run_cli(host, "clear-hold")
    run_cli(host, "resume")
    assert host.booted["version"] == "v2.8.3"


def test_a_hop_of_the_operator_goes_to_its_end(node):
    host = node("managed")
    during_the_download(host, take_back)
    host.annotations[ku.ANNOTATION_TARGET] = "v2.8.3"
    run_cli(host, "agent")
    assert host.booted["version"] == "v2.8.3"


@pytest.mark.parametrize("moment", ["before", "download"])
def test_a_node_that_cannot_read_the_graph_goes_on(node, moment):
    host = node("auto", role="worker")
    if moment == "before":
        run_cli(host, "auto")
        host.urls.clear()
    else:
        during_the_download(host, lambda h: h.urls.clear())
    host.unschedulable = True
    host.clock = NEXT_SATURDAY
    run_cli(host, "auto")
    assert host.booted["version"] == "v2.8.3"


def test_a_candidate_asked_for_by_its_graph_is_reached(node):
    """graphUrl names the graph of the candidate, which is never Latest."""
    host = node()
    latest = dict(host.urls)
    publish_graph(host, BEFORE + [rel("v2.9.0-rc.1", "minor", "v2.8.2")])
    host.urls = dict(latest, **{CANDIDATE_GRAPH: host.urls.popitem()[1]})
    host.write(ku.CONFIG_FILE, "mode: manual\ngraphUrl: %s\n" % CANDIDATE_GRAPH)
    assert run_cli(host, "run", "--to", "v2.9.0-rc.1", "--yes") == 0
    assert host.booted["version"] == "v2.9.0-rc.1"


# --- what a person reads ---------------------------------------------------
def test_status_says_that_the_plan_was_dropped(node, capsys):
    host = node()
    during_the_download(host, take_back)
    run_cli(host, "run", "--yes")
    capsys.readouterr()
    assert run_cli(host, "status") == 0
    assert "Dropped:   " + GONE in capsys.readouterr().out
