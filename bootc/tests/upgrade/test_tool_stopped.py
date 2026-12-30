"""A hop whose tool was stopped in the middle: what is left, and what
`resume` does.

Seen in the lab on a single node (v2.7.7 to v2.7.8): the SSH session of
`run --yes` was killed while the tool stopped the pods, just before the
reboot. The phase REBOOT was saved, the kubelet was stopped, and no reboot
came. `status` showed `phase REBOOT` and nothing else. `resume` said "the
node rebooted but is still on v2.7.7", which was false, and said it again
after `clear-hold`. A plain reboot came back on the old release with the
downloaded image gone, and the same HOLD.

One test for each row of the table in docs/upgrades.md ("A hop that was
stopped in the middle").
"""

import contextlib
import fcntl
import io

import pytest

from conftest import ku, release, run_cli, write_graph

GRAPH = [
    release("v2.3.0", "minor", "v2.2.4", "1.35.10", "1.35", 43),
    release("v2.3.1", "patch", "v2.3.0", "1.35.10", "1.35", 43),
]
TO_136 = [
    release("v2.5.0", "minor", "v2.4.0", "1.35.10", "1.35", 45),
    release("v2.6.0", "minor", "v2.5.0", "1.36.6", "1.36", 45),
]
STOPPED = ("Stopped:   the upgrade is not running: no k4all-upgrade works on "
           "this hop. `sudo k4all-upgrade resume` continues it")
# at REBOOT, before the reboot came: what `resume` does there must be said
REBOOTS = STOPPED + (": it REBOOTS the node into v2.3.1. It stops the pods "
                     "first and does not drain again")
# past the reboot: the work of the unit that runs at boot
UNIT = ("Stopped:   no k4all-upgrade works on this hop now. The unit "
        "k4all-upgrade-resume goes on with it after the reboot: `sudo "
        "systemctl start k4all-upgrade-resume` starts it, or waits for it "
        "when it is still to start")


class Killed(BaseException):
    """The tool dies here: no handler of the tool catches it, as none
    catches a SIGKILL."""


def state(host):
    return ku.load_state(host)


def commands(host, prefix):
    return [c for c in host.calls if c[:len(prefix)] == prefix]


def status(host):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert run_cli(host, "status") == 0
    return out.getvalue().splitlines()


def killed_in(monkeypatch, host, step, *argv, before=None):
    """Run the tool and kill it when it enters ``step`` of the Upgrader."""
    real = getattr(ku.Upgrader, step)

    def dies(self, *args, **kwargs):
        if before:
            before(self)
        raise Killed()
    monkeypatch.setattr(ku.Upgrader, step, dies)
    with pytest.raises(Killed):
        run_cli(host, *argv)
    monkeypatch.setattr(ku.Upgrader, step, real)


def finish(host, limit=10):
    for _ in range(limit):
        st = state(host)
        if not st or st["phase"] == "DONE" or st.get("hold"):
            return st
        run_cli(host, "resume", "--boot")
    raise AssertionError("the upgrade did not settle")


@pytest.fixture
def node(make_host):
    host = make_host(version="v2.3.0", kubernetes="1.35.10")
    write_graph(host, GRAPH)
    return host


def stopped_before_the_reboot(monkeypatch, host):
    """The lab's case: the phase REBOOT is saved, the kubelet is stopped,
    and the tool is gone before `bootc upgrade --apply`."""
    def kubelet_down(upgrader):
        upgrader.host.kubelet_running = False
    killed_in(monkeypatch, host, "stop_pods", "run", "--yes", before=kubelet_down)
    st = state(host)
    assert st["phase"] == "REBOOT" and not st.get("hold")
    assert host.reboots == 0 and host.staged


# --- REBOOT: the reboot never came -------------------------------------------------
def test_status_says_that_nothing_works_on_the_hop(monkeypatch, node):
    stopped_before_the_reboot(monkeypatch, node)
    lines = status(node)
    assert "Upgrade:   target v2.3.1, phase REBOOT" in lines
    assert lines[-1] == REBOOTS, "`resume` reboots here: said before it is typed"


def test_status_says_nothing_of_it_while_a_tool_works(monkeypatch, node):
    stopped_before_the_reboot(monkeypatch, node)
    with open(node.path(ku.STATE_DIR + "/lock"), encoding="utf-8") as other:
        fcntl.flock(other, fcntl.LOCK_EX)       # a `run` or a `resume`
        assert ku.tool_running(node) is True
        assert not [line for line in status(node) if line.startswith("Stopped")]
    assert ku.tool_running(node) is False


def test_resume_runs_the_reboot_step_again(monkeypatch, node):
    """Never "the node rebooted": it did not."""
    stopped_before_the_reboot(monkeypatch, node)
    assert run_cli(node, "resume") == 0
    assert not any("the node rebooted" in line for line in node.logs)
    assert any(line.startswith("the node has not rebooted since this hop "
                               "reached REBOOT") and line.endswith(
        "the pods are stopped and the node REBOOTS now, with no new drain")
        for line in node.logs)
    assert node.reboots == 1 and state(node)["phase"] == "REBOOT"
    assert len(commands(node, ["bootc", "upgrade", "--from-downloaded",
                               "--apply"])) == 1
    st = finish(node)
    assert st["phase"] == "DONE" and st["current"] == "v2.3.1"
    assert st["history"][-1]["result"] == "ok"


def test_resume_at_boot_does_not_repeat_a_reboot_that_came(node):
    """The usual hop: the boot id changed, so REBOOT means "rebooted"."""
    assert run_cli(node, "run", "--yes") == 0
    assert state(node)["hop"]["rebootFromBoot"] == "boot-0"
    assert node.boot_id() == "boot-1"
    st = finish(node)
    assert st["phase"] == "DONE" and node.reboots == 1


def test_a_second_run_still_points_to_resume(monkeypatch, node):
    stopped_before_the_reboot(monkeypatch, node)
    assert run_cli(node, "run", "--yes") == 2
    assert node.logs[-1] == ("error: an upgrade is already in progress (phase "
                             "REBOOT); use `k4all-upgrade resume` to go on with "
                             "it, or `k4all-upgrade clear-hold --abandon` to "
                             "forget it")


# --- REBOOT: a reboot that the hop did not make ------------------------------------
def test_a_plain_reboot_is_a_hold_that_says_what_happened(monkeypatch, node):
    stopped_before_the_reboot(monkeypatch, node)
    node.plain_reboot()
    assert run_cli(node, "resume", "--boot") == 1
    st = state(node)
    assert st["hold"]["reason"] == (
        "the node rebooted but is still on v2.3.0: that reboot did not apply "
        "the image of v2.3.1 (a reboot that the hop did not make drops the "
        "downloaded image). To try the hop again, which downloads the image "
        "again: `k4all-upgrade clear-hold && k4all-upgrade resume`. To give "
        "it up: `k4all-upgrade clear-hold --abandon`")
    assert st["phase"] == "STAGE" and st["hold"]["phase"] == "STAGE"
    assert ku.ANNOTATION_IN_PROGRESS not in node.annotations
    assert STOPPED not in status(node)


def test_its_advice_works(monkeypatch, node):
    """`clear-hold && resume` gave the same HOLD again, for ever."""
    stopped_before_the_reboot(monkeypatch, node)
    node.plain_reboot()
    assert run_cli(node, "resume", "--boot") == 1
    assert run_cli(node, "clear-hold") == 0
    assert run_cli(node, "resume") == 0
    assert len(commands(node, ["bootc", "switch", "--download-only"])) == 2, \
        "the image is downloaded again"
    assert node.reboots == 2 and state(node)["phase"] == "REBOOT"
    st = finish(node)
    assert st["phase"] == "DONE" and st["current"] == "v2.3.1"


def test_abandon_gives_the_hop_up(monkeypatch, node):
    stopped_before_the_reboot(monkeypatch, node)
    node.plain_reboot()
    run_cli(node, "resume", "--boot")
    assert run_cli(node, "clear-hold", "--abandon") == 0
    st = state(node)
    assert st["phase"] == "DONE" and st["hop"] is None
    assert "Upgrade:   none in progress (the last plan, to v2.3.1, is over)" \
        in status(node)


def test_a_state_file_of_an_older_tool_is_read_as_before(monkeypatch, node):
    """It has no boot id: REBOOT means "rebooted", as it always did. The
    hop into v2.8.0 runs the tool of the release it leaves (ADR-0004)."""
    stopped_before_the_reboot(monkeypatch, node)
    st = state(node)
    del st["hop"]["rebootFromBoot"]
    ku.save_state(node, st)
    assert run_cli(node, "resume") == 1
    st = state(node)
    assert st["hold"]["reason"] == "the node rebooted but is still on v2.3.0"
    assert st["phase"] == "REBOOT" and node.reboots == 0


def test_a_boot_id_that_cannot_be_read_is_read_as_before(monkeypatch, node):
    monkeypatch.setattr(type(node), "boot_id", lambda self: None)
    stopped_before_the_reboot(monkeypatch, node)
    assert state(node)["hop"]["rebootFromBoot"] is None
    assert run_cli(node, "resume") == 1
    assert state(node)["hold"]["reason"] == \
        "the node rebooted but is still on v2.3.0"


def test_the_boot_id_is_the_kernels(tmp_path):
    host = ku.Host(root=str(tmp_path))
    assert host.boot_id() is None
    path = tmp_path / ku.BOOT_ID_FILE.lstrip("/")
    path.parent.mkdir(parents=True)
    path.write_text("0b6dc0c0-cd74-5b48-9d5f-a18d49a591b5\n")
    assert host.boot_id() == "0b6dc0c0-cd74-5b48-9d5f-a18d49a591b5"
    assert ku.BOOT_ID_FILE == "/proc/sys/kernel/random/boot_id"


# --- the HOLD of an older tool, and the image applied by hand ------------------------
def held_by_an_older_tool(monkeypatch, node):
    """A tool before v2.8.0 was stopped before its reboot, and its `resume`
    wrote the HOLD that was false."""
    stopped_before_the_reboot(monkeypatch, node)
    st = state(node)
    del st["hop"]["rebootFromBoot"]
    ku.save_state(node, st)
    assert run_cli(node, "resume") == 1
    assert state(node)["hold"]["phase"] == "REBOOT"


def test_the_image_applied_by_hand_ends_the_hold_of_an_older_tool(monkeypatch,
                                                                  node):
    """The lab's way out, 3 of 3: `sudo bootc upgrade --from-downloaded
    --apply`. The node boots the new release with the HOLD "still on the
    old one" in its state file: `k4all-upgrade-resume` lifts it at boot and
    runs the checks after the reboot. It needed `clear-hold`, then `resume`,
    by hand."""
    held_by_an_older_tool(monkeypatch, node)
    node.reboot_now()               # bootc applies the staged image
    assert run_cli(node, "resume", "--boot") == 0
    st = state(node)
    assert st["phase"] == "DONE" and st["current"] == "v2.3.1"
    assert st["hold"] is None and st["history"][-1]["result"] == "ok"
    assert any(line.startswith("the node now runs v2.3.1, so the HOLD is over "
                               "(it was: the node rebooted but is still on "
                               "v2.3.0)") for line in node.logs)
    assert ku.ANNOTATION_IN_PROGRESS not in node.annotations


def test_that_hold_stays_while_the_node_runs_the_old_release(monkeypatch, node):
    held_by_an_older_tool(monkeypatch, node)
    for boot in (False, True):
        assert run_cli(node, "resume", *(["--boot"] if boot else [])) == 0
        assert node.logs[-1] == "on hold: the node rebooted but is still on v2.3.0"
        assert state(node)["hold"] and state(node)["phase"] == "REBOOT"
    node.plain_reboot()
    assert run_cli(node, "resume", "--boot") == 0
    assert state(node)["hold"]


@pytest.mark.parametrize("change", [
    {"reason": "node booted v2.9.9 instead of v2.3.1"},
    {"reason": "the node did not become healthy", "code": "x"},
    {"phase": "SYNC"},
])
def test_no_other_hold_is_lifted(monkeypatch, node, change):
    held_by_an_older_tool(monkeypatch, node)
    node.reboot_now()
    st = state(node)
    st["hold"].update(change)
    ku.save_state(node, st)
    assert run_cli(node, "resume", "--boot") == 0
    assert state(node)["hold"] and state(node)["phase"] == "REBOOT"


# --- the phases before REBOOT ------------------------------------------------------
def test_stopped_while_it_downloads(monkeypatch, node):
    killed_in(monkeypatch, node, "stage", "run", "--yes")
    st = state(node)
    assert st["phase"] == "STAGE" and node.reboots == 0
    assert STOPPED in status(node)
    assert run_cli(node, "resume") == 0
    assert node.reboots == 1
    assert finish(node)["current"] == "v2.3.1"


def test_stopped_in_the_steps_before_the_reboot(monkeypatch, make_host):
    """kubeadm ran, or was cut: `resume` runs the step again, and kubeadm
    upgrade apply is not run twice once it ended."""
    host = make_host(version="v2.5.0", kubernetes="1.35.10")
    write_graph(host, TO_136)
    killed_in(monkeypatch, host, "drain", "run", "--yes")
    st = state(host)
    assert st["phase"] == "DRAIN" and st["hop"]["kubeadmApplied"] == "1.36.6"
    applies = [c for c in host.calls if c[1:3] == ["upgrade", "apply"]]
    assert applies
    assert STOPPED in status(host)
    assert run_cli(host, "resume") == 0
    assert [c for c in host.calls if c[1:3] == ["upgrade", "apply"]] == applies
    assert host.reboots == 1
    assert finish(host)["current"] == "v2.6.0"


def test_stopped_before_kubeadm_ended(monkeypatch, make_host):
    host = make_host(version="v2.5.0", kubernetes="1.35.10")
    write_graph(host, TO_136)
    killed_in(monkeypatch, host, "pre_reboot", "run", "--yes")
    assert state(host)["phase"] == "PRE_REBOOT"
    assert STOPPED in status(host)
    assert run_cli(host, "resume") == 0
    assert len([c for c in host.calls if c[1:3] == ["upgrade", "apply"]]) >= 1
    assert finish(host)["current"] == "v2.6.0"


def test_stopped_during_a_drain(monkeypatch, make_host):
    """The node is cordoned and partly drained: `resume` drains again and
    reboots."""
    host = make_host(version="v2.3.0", kubernetes="1.35.10", role="control")
    write_graph(host, GRAPH)
    host.node_count = 2

    def cordoned(upgrader):
        upgrader.host.unschedulable = True
    killed_in(monkeypatch, host, "_label_draining", "run", "--yes",
              before=cordoned)
    assert state(host)["phase"] == "DRAIN" and host.reboots == 0
    assert STOPPED in status(host)
    assert run_cli(host, "resume") == 0
    assert [c for c in host.calls if c[3:5] == ["drain", "k4all-node-1"]]
    assert host.reboots == 1
    finish(host)
    assert not host.unschedulable, "uncordoned after the reboot"


# --- after the reboot ---------------------------------------------------------------
def test_stopped_after_the_reboot(monkeypatch, node):
    """`k4all-upgrade-resume` goes on at boot. When it is stopped too, the
    phase REBOOT stays, with the new boot: `resume` checks the node."""
    assert run_cli(node, "run", "--yes") == 0
    killed_in(monkeypatch, node, "post_boot", "resume", "--boot")
    assert state(node)["phase"] == "REBOOT"
    assert status(node)[-1] == UNIT
    assert run_cli(node, "resume") == 0
    assert node.reboots == 1, "no second reboot"
    assert state(node)["phase"] == "DONE"


def test_status_points_to_the_boot_unit_on_a_healthy_hop_after_its_reboot(node):
    """Between the boot and the start of `k4all-upgrade-resume` nothing holds
    the lock, on every healthy hop. "`resume` continues it" was the advice
    there: typed, it took the lock, and the unit waited ten minutes for it
    and ended with "another k4all-upgrade is running"."""
    assert run_cli(node, "run", "--yes") == 0
    assert node.reboots == 1 and state(node)["phase"] == "REBOOT"
    lines = status(node)
    assert lines[-1] == UNIT and STOPPED not in " ".join(lines)
    assert run_cli(node, "resume", "--boot") == 0       # the unit
    assert state(node)["phase"] == "DONE"
    assert not [line for line in status(node) if line.startswith("Stopped")]


@pytest.mark.parametrize("phase", ["SYNC", "COMMIT"])
def test_the_phases_after_the_reboot_point_to_the_unit_too(node, phase):
    assert run_cli(node, "run", "--yes") == 0
    st = state(node)
    st["phase"] = phase
    ku.save_state(node, st)
    assert status(node)[-1] == UNIT


def test_a_boot_id_that_stays_does_not_reboot_the_node_again(monkeypatch, node):
    """A reboot that keeps the kernel's boot id (a soft reboot): the node
    runs the new release. The boot id alone said "the reboot never came",
    and each `resume` rebooted the node again, three times in the review's
    probe."""
    monkeypatch.setattr(type(node), "boot_id", lambda self: "the-same")
    assert run_cli(node, "run", "--yes") == 0
    assert node.reboots == 1 and state(node)["hop"]["rebootFromBoot"] == "the-same"
    assert status(node)[-1] == UNIT, "not: `resume` reboots the node"
    for _ in range(3):
        assert run_cli(node, "resume", "--boot") == 0
    assert node.reboots == 1
    st = state(node)
    assert st["phase"] == "DONE" and st["current"] == "v2.3.1"


def test_a_reboot_by_hand_is_not_told_that_resume_reboots(monkeypatch, node):
    """The node was rebooted by hand and runs the old release, in another
    boot than the one that saved REBOOT, and the unit has not run yet: its
    work, and it ends in the HOLD that says what happened. "`resume`
    REBOOTS the node" is for the boot in which the reboot did not come."""
    stopped_before_the_reboot(monkeypatch, node)
    node.plain_reboot()
    assert status(node)[-1] == UNIT
    assert run_cli(node, "resume", "--boot") == 1
    assert node.reboots == 1, "the one by hand"
    assert state(node)["hold"]["reason"].startswith(
        "the node rebooted but is still on v2.3.0: that reboot did not apply")


def test_status_does_not_promise_a_reboot_it_cannot_tell(monkeypatch, node):
    """The release of the node cannot be read: `resume` does not reboot a
    node it cannot see on the old release, it ends in a HOLD with the
    error. `status` said "it REBOOTS the node" there."""
    stopped_before_the_reboot(monkeypatch, node)

    def fails(*args, **kwargs):
        raise ku.UpgradeError("bootc status --json failed (rc=1): boom")
    monkeypatch.setattr(ku, "current_version", fails)
    lines = status(node)
    assert lines[0].startswith("Release:   unknown (bootc status --json failed")
    assert lines[-1] == (
        "Stopped:   the upgrade is not running: no k4all-upgrade works on "
        "this hop. The release this node runs cannot be read (the line "
        "Release: above), so `sudo k4all-upgrade resume` cannot tell whether "
        "the reboot came: it ends in a HOLD with that error. Fix that first")
    assert run_cli(node, "resume") == 1
    assert node.reboots == 0
    hold = state(node)["hold"]
    assert hold["phase"] == "REBOOT" and "bootc status --json failed" in hold["reason"]


def test_the_release_that_cannot_be_read_does_not_reboot_the_node(monkeypatch,
                                                                  node):
    stopped_before_the_reboot(monkeypatch, node)

    def fails(*args, **kwargs):
        raise ku.UpgradeError("bootc status failed")
    upgrader = ku.Upgrader(node, ku.load_config(node))
    monkeypatch.setattr(ku, "current_version", fails)
    assert upgrader.reboot_did_not_happen(state(node)) is False


@pytest.mark.parametrize("waits", [
    {"phase": "PREFLIGHT", "waiting": "the apiserver is not ready"},
    {"phase": "IDLE"},
    {"phase": "STAGE", "hold": {"reason": "bootc did not stage", "phase":
                                "STAGE", "at": "2026-12-24T04:00:00"}},
])
def test_status_keeps_quiet_where_no_tool_has_to_run(monkeypatch, node, waits):
    killed_in(monkeypatch, node, "stage", "run", "--yes")
    st = state(node)
    st.update(waits)
    ku.save_state(node, st)
    assert STOPPED not in status(node)
