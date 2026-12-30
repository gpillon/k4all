"""The image of a hop is downloaded before the node is drained (#356).

The k4all-operator writes `upgrade-download: <release>` on the next node and
drains it once the node answers `upgrade-download-state: <release> Done`. The
hop, which `upgrade-target` starts after the drain, finds the image there.
"""

import datetime

import pytest

from conftest import ku, release, run_cli, write_graph
from test_agent import GRAPH, TUESDAY, commands, finish

ASKED, STATE = ku.ANNOTATION_DOWNLOAD, ku.ANNOTATION_DOWNLOAD_STATE
TARGET = ku.ANNOTATION_TARGET
SWITCH = ["bootc", "switch", "--download-only"]
CLEANUP = ["rpm-ostree", "cleanup", "--pending"]


@pytest.fixture
def node(make_host):
    host = make_host(version="v2.4.0", kubernetes="1.35.10")
    write_graph(host, GRAPH)
    host.clock = TUESDAY
    return host


def publish_v241(host):
    write_graph(host, GRAPH + [release("v2.4.1", "patch", "v2.4.0", "1.35.10",
                                       "1.35", 43)])


def agent(host):
    return run_cli(host, "agent")


def ask(host, value="v2.5.0"):
    host.annotations[ASKED] = value


def start(host, value="v2.5.0"):
    """SetTarget of the operator: one patch, after its drain."""
    host.annotations.pop(ASKED, None)
    host.annotations.pop(STATE, None)
    host.annotations[TARGET] = value


def answers(host):
    return [p[STATE] for p in host.patches if p.get(STATE)]


def failing_switch(host, monkeypatch, stderr="no space left on device"):
    run = host.run
    failing = {"on": True}

    def fake(argv, check=True, input_text=None, timeout=None):
        if failing["on"] and argv[:3] == SWITCH:
            host.calls.append(argv)
            raise ku.UpgradeError("bootc switch failed: " + stderr)
        return run(argv, check=check, input_text=input_text, timeout=timeout)
    monkeypatch.setattr(host, "run", fake)
    return failing


def test_the_image_is_there_before_the_hop_which_does_not_download_it(node):
    ask(node)
    agent(node)
    assert answers(node) == ["v2.5.0 Downloading", "v2.5.0 Done"]
    assert node.staged["version"] == "v2.5.0"
    assert ku.load_state(node) is None      # no hop, no plan, no phase
    assert ku.ANNOTATION_PHASE not in node.annotations
    start(node)
    agent(node)
    assert finish(node)["phase"] == "DONE"
    assert node.booted["version"] == "v2.5.0"
    assert len(commands(node, SWITCH)) == 1
    assert ku.load_download(node) is None


def test_the_next_passes_only_look(node):
    ask(node)
    agent(node)
    patches = len(node.patches)
    agent(node)
    assert len(commands(node, SWITCH)) == 1
    assert len(node.patches) == patches


def test_without_the_request_of_a_new_operator_the_hop_downloads(node):
    start(node)
    agent(node)
    assert finish(node)["phase"] == "DONE"
    assert len(commands(node, SWITCH)) == 1
    assert answers(node) == []


def test_a_failed_download_says_why_and_is_tried_again_later(node, monkeypatch):
    failing = failing_switch(node, monkeypatch)
    ask(node)
    agent(node)
    assert node.annotations[STATE] == \
        "v2.5.0 Failed: bootc switch failed: no space left on device"
    node.clock = TUESDAY + datetime.timedelta(minutes=5)
    agent(node)
    assert len(commands(node, SWITCH)) == 1
    failing["on"] = False
    node.clock = TUESDAY + datetime.timedelta(minutes=11)
    agent(node)
    assert node.annotations[STATE] == "v2.5.0 Done"


def test_what_bootc_says_last_is_the_reason(node, monkeypatch):
    # What Host.run raises on a node whose registry does not answer: the
    # command alone is longer than the line of a ClusterUpgrade.
    image = "ghcr.io/gpillon/k4all-bootc@sha256:" + "b9" * 32
    failing_switch(node, monkeypatch, stderr=(
        "systemd-run --wait --collect --quiet --unit k4all-bootc-switch-1 -- "
        "/usr/bin/bootc switch --download-only %s failed (rc=1): Started.\n"
        "error: Switching: Switching (ostree): Preparing import: Fetching "
        "manifest: failed to invoke method OpenImage: fetching manifest in "
        "%s: pinging container registry ghcr.io: Get \"https://ghcr.io/v2/\": "
        "dial tcp 192.0.2.1:443: i/o timeout\n"
        "k4all-bootc-switch-1.service: Failed with result 'exit-code'."
        % (image, image)))
    ask(node)
    agent(node)
    assert node.annotations[STATE] == (
        "v2.5.0 Failed: pinging container registry ghcr.io: Get "
        "\"https://ghcr.io/v2/\": dial tcp 192.0.2.1:443: i/o timeout")


def test_a_power_loss_in_the_download_goes_on_after_the_boot(node, monkeypatch):
    class PowerLoss(BaseException):
        pass

    run = node.run

    def fake(argv, **kwargs):
        if argv[:3] == SWITCH:
            node.free = 2.5     # the layers it has: less than a new hop needs
            raise PowerLoss
        return run(argv, **kwargs)
    ask(node)
    with monkeypatch.context() as cut, pytest.raises(PowerLoss):
        cut.setattr(node, "run", fake)
        cut.setattr(node, "free_gib", lambda where: node.free)
        node.free = 4
        agent(node)
    assert node.annotations[STATE] == "v2.5.0 Downloading"
    monkeypatch.setattr(node, "free_gib", lambda where: node.free)
    agent(node)
    assert node.annotations[STATE] == "v2.5.0 Done"


def test_a_reboot_before_the_drain_drops_the_image_and_it_is_fetched_again(node):
    ask(node)
    agent(node)
    node.staged = None
    agent(node)
    assert node.staged["version"] == "v2.5.0"
    assert node.annotations[STATE] == "v2.5.0 Done"


@pytest.mark.parametrize("then", ["the request goes", "another target",
                                  "another download"])
def test_an_image_nobody_asks_for_any_more_is_not_left_staged(node, then):
    ask(node)
    agent(node)
    publish_v241(node)
    if then == "the request goes":
        node.annotations.pop(ASKED)
    elif then == "another target":
        start(node, "v2.4.1")
    else:
        ask(node, "v2.4.1")
    agent(node)
    assert commands(node, CLEANUP)
    if then == "the request goes":
        assert node.staged is None
        assert STATE not in node.annotations
        assert ku.load_download(node) is None
    elif then == "another target":
        assert finish(node)["phase"] == "DONE"
        assert node.booted["version"] == "v2.4.1"
    else:
        assert node.staged["version"] == "v2.4.1"
        assert node.annotations[STATE] == "v2.4.1 Done"


def test_the_image_of_a_person_is_neither_used_nor_removed(node):
    publish_v241(node)
    node.run(SWITCH + ["ghcr.io/gpillon/k4all-bootc:v2.4.1"])
    write_graph(node, GRAPH)
    ask(node)
    agent(node)
    assert node.annotations[STATE].startswith(
        "v2.5.0 Failed: another deployment is already staged")
    node.annotations.pop(ASKED)
    agent(node)
    assert node.staged["version"] == "v2.4.1"
    assert not commands(node, CLEANUP)


def test_no_room_is_said_before_anything_is_downloaded(node, monkeypatch):
    monkeypatch.setattr(node, "free_gib", lambda where: 1.0)
    ask(node)
    agent(node)
    assert node.annotations[STATE].startswith("v2.5.0 Failed: less than 3 GiB")
    assert not commands(node, SWITCH)


def test_the_room_the_image_took_does_not_hold_the_hop(node, monkeypatch):
    """5 GiB let the download start and 1.5 GiB are left: a hop that held in
    its preflight now would hold on a drained node."""
    monkeypatch.setattr(node, "free_gib",
                        lambda where: 1.5 if node.staged else 5.0)
    ask(node)
    agent(node)
    start(node)
    agent(node)
    assert finish(node)["phase"] == "DONE"


@pytest.mark.parametrize("value,why", [
    ("v2.3.0", ""), ("latest", "not a release version"),
    ("v2.9.9", "")])
def test_a_release_that_is_no_hop_is_refused_before_the_drain(node, value, why):
    ask(node, value)
    agent(node)
    assert node.annotations[STATE].startswith(value + " Failed: ")
    assert why in node.annotations[STATE]
    assert not commands(node, SWITCH)


def test_a_release_the_node_runs_already_needs_no_answer(node):
    ask(node, "v2.4.0")
    agent(node)
    assert STATE not in node.annotations
    assert not commands(node, SWITCH)


def test_bootc_at_work_reads_as_a_download(node):
    ask(node)
    node.bootc_busy = True
    agent(node)
    assert node.annotations[STATE] == "v2.5.0 Downloading"


def test_status_names_the_download(node, capsys):
    ask(node)
    agent(node)
    capsys.readouterr()
    run_cli(node, "status")
    assert "Download:  the image of v2.5.0, before the drain of this node: done" \
        in capsys.readouterr().out
