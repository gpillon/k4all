"""A hop started by hand goes on when its terminal goes away.

`sudo k4all-upgrade run --yes` over SSH: when the session drops, the kernel
sends SIGHUP to what runs in it, and a write to the dead terminal fails with
EIO. The tool died of the first at once, in whatever phase it was, with no
HOLD: before the reboot that can leave kubeadm half way or the node drained.
The commands a person starts ignore SIGHUP now, and the log goes on in the
journal.
"""

import contextlib
import os
import pty
import sys
import time

import pytest

from conftest import TOOL, ku, release, run_cli, write_graph

PROGRAM = """
import importlib.machinery, importlib.util, signal, subprocess, sys, time
# pytest under nohup hands down an ignored SIGHUP: a terminal's does not
signal.signal(signal.SIGHUP, signal.SIG_DFL)
loader = importlib.machinery.SourceFileLoader("k4all_upgrade", sys.argv[1])
ku = importlib.util.module_from_spec(importlib.util.spec_from_loader("k4all_upgrade", loader))
loader.exec_module(ku)
out = sys.argv[2]
def note(text):
    with open(out, "a") as fh:
        fh.write(text + "\\n")
if sys.argv[3] == "outlive":
    ku.outlive_the_terminal()
host = ku.Host()
print("ready", flush=True)
child = subprocess.Popen(["sleep", "2"])     # as kubeadm would be
for step in range(8):
    host.log("step %d" % step)
    note("step %d" % step)
    time.sleep(0.25)
note("child %d" % child.wait())
note("end")
"""


def after_a_hangup(tmp_path, how):
    """What the program noted, run in a terminal that goes away while it
    works."""
    program = tmp_path / "program.py"
    program.write_text(PROGRAM)
    noted = tmp_path / "noted.txt"
    pid, fd = pty.fork()
    if pid == 0:
        os.execv(sys.executable, [sys.executable, str(program), TOOL,
                                  str(noted), how])
    seen = b""
    while b"ready" not in seen:         # the program runs: hang up
        seen += os.read(fd, 1024)
    time.sleep(0.3)
    os.close(fd)
    os.waitpid(pid, 0)
    return noted.read_text().splitlines()


def test_a_command_started_by_hand_outlives_its_terminal(tmp_path):
    noted = after_a_hangup(tmp_path, "outlive")
    assert noted[-1] == "end" and "step 7" in noted
    assert "child 0" in noted, "what the tool started was not killed either"


def test_without_it_the_hangup_kills_the_program(tmp_path):
    """So the test above does test a hangup."""
    noted = after_a_hangup(tmp_path, "die")
    assert "end" not in noted and "step 7" not in noted


def test_the_log_goes_on_in_the_journal_when_stdout_is_gone(monkeypatch):
    import syslog
    printed, journal = [], []

    def dead(*args, **kwargs):
        printed.append(args)
        raise OSError(5, "Input/output error")
    monkeypatch.setattr("builtins.print", dead)
    monkeypatch.setattr(syslog, "syslog", journal.append)
    host = ku.Host()
    host.log("kubeadm upgrade node")
    host.log("draining")
    assert journal == ["[k4all-upgrade] kubeadm upgrade node",
                       "[k4all-upgrade] draining"]
    assert len(printed) == 1, "the dead terminal is not tried again"


def test_a_journal_that_cannot_be_written_stops_nothing(monkeypatch):
    import syslog

    def dead(*args, **kwargs):
        raise OSError(5, "Input/output error")
    monkeypatch.setattr("builtins.print", dead)
    monkeypatch.setattr(syslog, "syslog", dead)
    ku.Host().log("still running")


GRAPH = [release("v2.3.0", "minor", "v2.2.4", "1.35.10", "1.35", 43),
         release("v2.3.1", "patch", "v2.3.0", "1.35.10", "1.35", 43)]


@pytest.mark.parametrize("command, outlives", [
    (["run", "--yes"], True), (["resume"], True), (["sync-manifest"], True),
    (["auto"], False), (["agent"], False), (["status"], False), (["plan"], False),
])
def test_only_what_a_person_starts_changes_the_signal(make_host, monkeypatch,
                                                      command, outlives):
    """The timer and the agent are started as before."""
    host = make_host(version="v2.3.0", kubernetes="1.35.10")
    write_graph(host, GRAPH)
    called = []
    monkeypatch.setattr(ku, "outlive_the_terminal", lambda: called.append(1))
    with contextlib.suppress(FileNotFoundError):    # this node has no manifest to sync
        run_cli(host, *command)
    assert bool(called) is outlives


def test_without_a_terminal_the_signal_is_left_alone(monkeypatch):
    """A unit of systemd, a pipe: nothing to outlive."""
    import signal
    changed = []
    monkeypatch.setattr(signal, "signal", lambda *args: changed.append(args))
    for name in ("stdin", "stdout", "stderr"):
        monkeypatch.setattr(sys, name, open(os.devnull, "r+"))
    ku.outlive_the_terminal()
    assert changed == []

