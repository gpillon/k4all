"""bootc/tests/test-iso-install.sh, offline: with stand-ins for QEMU, the ISO
tools and the SSH connection. What it does on a real VM only a real VM shows."""

import json
import os
import re
import subprocess

import pytest

from conftest import REPO

SCRIPT = os.path.join(REPO, "bootc", "tests", "test-iso-install.sh")

# The install (-kernel) fills the disk and ends, or hangs, or is INSTALLER; the boot stays on.
QEMU = r"""
echo $$ >>"$C/qemu.pids"
echo "$*" >>"$C/qemu.log"
case "$*" in
*-kernel*) [ -z "${HANG:-}" ] || exec sleep 60
           [ -z "${INSTALLER:-}" ] || exec "$C/installer" "$@"
           all="$*"; disk="${all#*file=}"; truncate -s 20M "${disk%%,*}" ;;
*) exec sleep 60 ;;
esac
"""
# An installer with a console and a monitor. INSTALLER says what it does: "still" waits for
# ever at Switch Root, "busy" works for ever without a word, "slow" shows one sign of life at
# a time and then ends well. With TASKS it answers the SysRq key.
INSTALLER = r"""#!/usr/bin/env python3
import os, socket, sys, threading, time
args = dict(zip(sys.argv[1:], sys.argv[2:]))
console = open(args["-serial"][len("file:"):], "ab", buffering=0)
disk = args["-drive"][len("file="):].split(",")[0]
console.write(b"[    1.0] first line\r\n         Starting \x1b[0;1;39minitrd-switch-root.service\x1b[0m"
              b" - Switch Root...\r\r\r\n\x1b[18t\x1b7\x1b[32766;32766H\x1b[6n\x1b8")

def monitor():
    server = socket.socket(socket.AF_UNIX)
    server.bind(args["-monitor"][len("unix:"):].split(",")[0])
    server.listen()
    while True:
        conn, _ = server.accept()
        conn.sendall(b"QEMU 8.2.2 monitor - type 'help' for more information\r\n(qemu) ")
        while True:
            command = conn.recv(1000).decode().strip()
            if not command:
                break
            open(os.path.join(os.environ["C"], "monitor.calls"), "a").write(command + "\n")
            if command.startswith("screendump"):
                open(command.split()[1], "w").write("a picture")
            if command == "sendkey alt-sysrq-t" and "TASKS" in os.environ:
                console.write(b"[  99.0] sysrq: Show State\r\n[  99.0] task:systemd state:S\r\n")
            conn.sendall(command.encode() + b"\r\nRIP=ffffffff HLT=1\r\n(qemu) ")

threading.Thread(target=monitor, daemon=True).start()
mode, start = os.environ["INSTALLER"], time.monotonic()
while mode == "still":
    time.sleep(1)
while mode == "busy" or time.monotonic() < start + 2:
    pass
while time.monotonic() < start + 4:
    open(disk, "ab").write(b"x")
    time.sleep(0.02)
while time.monotonic() < start + 6:
    console.write(b".")
    time.sleep(0.02)
os.truncate(disk, 20 << 20)
"""
SSHPASS = r"""
all="$*"; cmd="${all##*core@127.0.0.1 }"
echo "$cmd" >>"$C/ssh.log"
case "$cmd" in
*"daemonset/traefik"*) eval "awk ${cmd##*| awk }" <"$C/pods" ;;     # phase E: its look at the pods
*"get nodes,pods"*) cat "$C/pods.json" ;;
*"kubectl get nodes"*) [ -e "$C/pods" ] ;;
*setup-ph3.done*) [ -e "$C/ready" ] ;;
*"vg_size rootvg"*) echo 80 ;;
*"vg_size vg_data"*) echo 20 ;;
*kubectl*) echo "a worker has no admin.conf" >&2; exit 1 ;;
esac
"""
XORRISO = r"""
case "$*" in
*grub.cfg*) printf 'linux /images/pxeboot/vmlinuz inst.stage2=x\n' >"${@: -1}" ;;
*) echo x >"${@: -1}" ;;
esac
"""


@pytest.fixture
def host(tmp_path):
    (tmp_path / "bin").mkdir()
    for name, text in {"qemu-system-x86_64": QEMU, "sshpass": SSHPASS, "xorriso": XORRISO,
                       "qemu-img": "touch \"$4\"\n", "sleep": 'exec /bin/sleep "${1/10/0.1}"\n'
                       }.items():
        path = tmp_path / "bin" / name
        path.write_text("#!/bin/bash\n" + text)
        path.chmod(0o755)
    (tmp_path / "x.iso").touch()
    (tmp_path / "installer").write_text(INSTALLER)
    (tmp_path / "installer").chmod(0o755)
    return tmp_path


def install(host, **env):
    return subprocess.run(
        [SCRIPT, str(host / "x.iso")], capture_output=True, text=True, check=False, timeout=60,
        env=dict(dict(os.environ, PATH="%s:%s" % (host / "bin", os.environ["PATH"]), C=str(host),
                      WORK_DIR=str(host / "work"), KEEP_WORK_DIR="true", NET_TAP="t", NET_MAC="m",
                      SSH_HOST="127.0.0.1", SSH_PORT="1", GUEST_HOST_IP="127.0.0.1"), **env))


def alive(host):
    return [pid for pid in (host / "qemu.pids").read_text().split()
            if os.path.exists("/proc/%s/exe" % pid)]


@pytest.mark.parametrize("role", ["worker", "control"])
@pytest.mark.parametrize("ready", [True, False])
def test_a_node_that_joins_is_installed_when_it_can_do_so(host, role, ready):
    (host / "work").mkdir()
    if ready:
        (host / "ready").touch()
    proc = install(host, NODE_ROLE=role, CLUSTER_TIMEOUT="20",
                   AFTER_INSTALL='echo "$INSTALL_RESULT" >"$WORK_DIR/up"')
    assert (proc.returncode == 0) is ready, proc.stdout + proc.stderr
    assert (host / "work" / "up").read_text() == ("0\n" if ready else "1\n")
    # it has no cluster yet: nothing asks it for one
    assert "kubectl" not in (host / "ssh.log").read_text()
    assert alive(host) == []


@pytest.mark.parametrize("role", ["worker", "control"])
def test_the_first_boot_is_over_after_the_last_step_of_that_role(host, role, tmp_path):
    """The command itself, on a node's files: a worker reboots after phase 3, another control
    plane does not."""
    (host / "work").mkdir()
    (host / "ready").touch()
    assert install(host, NODE_ROLE=role, CLUSTER_TIMEOUT="20").returncode == 0
    [command] = {line for line in re.findall(r"^.*?setup-ph3\.done.*?--quiet crio$", (host / "ssh.log").read_text(), re.M | re.S)}
    command = command[command.index("sudo test"):]
    k4all, proc_stat, tools = tmp_path / "k4all", tmp_path / "stat", tmp_path / "tools"
    k4all.mkdir()
    tools.mkdir()
    for name, text in (("sudo", 'exec "$@"'), ("systemctl", '[ -e "%s/crio" ]' % tmp_path)):
        (tools / name).write_text("#!/bin/bash\n%s\n" % text)
        (tools / name).chmod(0o755)

    def over():
        text = command.replace("/opt/k4all", str(k4all)).replace("/proc/stat", str(proc_stat))
        return subprocess.run(["bash", "-c", text], check=False, capture_output=True,
                              env=dict(os.environ, PATH="%s:%s" % (tools, os.environ["PATH"]))).returncode == 0
    (tmp_path / "crio").touch()
    proc_stat.write_text("cpu 1\nbtime 1000\n")
    assert not over()
    (k4all / "setup-ph3.done").touch()
    assert not over()                       # a worker reboots now, a control plane has a step to go
    if role == "worker":
        proc_stat.write_text("cpu 1\nbtime 99999999999\n")
    else:
        (k4all / "k8s-setup-init.done").touch()
    assert over()
    (tmp_path / "crio").unlink()
    assert not over()


def operator(name, ready=True, namespace="kube-system", app="operator", reason="Unschedulable", phase=None, of="7c9"):
    """A pod of cilium-operator, as the API gives it. The words are those of a real cluster of
    one node: they name the port, not the anti-affinity."""
    status = {"phase": "Running", "containerStatuses": [{"ready": True}]} if ready else {
        "phase": phase or "Pending", "conditions": [
            {"type": "PodScheduled", "status": "False", "reason": reason,
             "message": "0/1 nodes are available: 1 node(s) didn't have free ports for the requested pod ports."}]}
    return {"kind": "Pod", "metadata": {"namespace": namespace, "name": "cilium-operator-7c9-" + name,
                                        "labels": dict({"io.cilium/app": app}, **(
                                            {"pod-template-hash": of} if of else {}))}, "status": status}


def phase_e(host, pods, nodes=1, rows=""):
    """(whether the first node's install calls these pods ready, whether it asked for more of them)"""
    (host / "work").mkdir()
    (host / "pods").write_text("traefik traefik-x 1/1 Running 0 5m\n" + rows + "".join(
        "%s %s %s %s 0 5m\n" % (pod["metadata"]["namespace"], pod["metadata"]["name"],
                                "1/1" if pod["status"]["phase"] == "Running" else "0/1", pod["status"]["phase"])
        for pod in pods))
    (host / "pods.json").write_text(json.dumps({"items": [{"kind": "Node"}] * nodes + pods}))
    proc = install(host, CLUSTER_TIMEOUT="20", OPERATOR_TIMEOUT="20")
    good = "all non-completed pods are ready" in proc.stdout
    assert ("did not become ready within 20s" in proc.stdout) is not good, proc.stdout + proc.stderr
    return good, "get nodes,pods" in (host / "ssh.log").read_text()


@pytest.mark.parametrize("row, good", [
    ("default job 0/1 Completed 0 5m\n", True), ("default web 0/1 Running 0 5m\n", False),
    ("default web 0/1 Pending 0 5m\n", False)])
def test_the_first_node_waits_for_every_pod(host, row, good):
    # and without Cilium it asks for nothing more
    assert phase_e(host, [], rows=row) == (good, False)


def test_a_cluster_of_one_node_has_no_place_for_the_second_cilium_operator(host):
    assert phase_e(host, [operator("a"), operator("b", ready=False)]) == (True, True)


@pytest.mark.parametrize("pods, nodes, rows", [
    ([operator("a"), operator("b", ready=False)], 2, ""),       # it has a place now
    ([operator("a", ready=False), operator("b", ready=False)], 1, ""),
    ([operator("b", ready=False)], 1, ""),
    # a new template: a roll-out that stands still
    ([operator("a"), operator("b", ready=False, of="5ff")], 1, ""),
    ([operator("a", of=None), operator("b", ready=False, of=None)], 1, ""),
    ([operator("a"), operator("b", ready=False)], 1, "default web 0/1 Pending 0 5m\n"),
    ([operator("a"), operator("b", ready=False, phase="Failed")], 1, ""),
    ([operator("a"), operator("b", ready=False, reason="SchedulingGated")], 1, ""),
    ([operator("a"), operator("b", ready=False, app="other")], 1, ""),
    ([operator("a"), operator("c"), operator("b", ready=False, app="other")], 1, ""),
    ([operator("a"), operator("b", ready=False, namespace="default")], 1, "")])
def test_no_other_pod_that_waits_is_left_out(host, pods, nodes, rows):
    assert phase_e(host, pods, nodes, rows)[0] is False


def test_an_install_that_hangs_leaves_no_vm(host):
    (host / "work").mkdir()
    proc = install(host, INSTALL_TIMEOUT="20", HANG="1")
    assert proc.returncode == 1 and "did not finish" in proc.stdout
    assert alive(host) == []


# A look is a tenth of a second here, not 10 s: these are 5 looks.
STALL = {"INSTALL_STALL_SECONDS": "50", "NODE_ROLE": "worker", "CLUSTER_TIMEOUT": "20"}


@pytest.mark.parametrize("tasks", [True, False])
def test_an_installer_that_stands_still_is_named_with_what_is_known_of_it(host, tasks):
    (host / "work").mkdir()
    kept = host / "work" / "evidence" / "install-stall"
    proc = install(host, INSTALLER="still", INSTALL_TIMEOUT="3000", GITHUB_ACTIONS="true",
                   **dict(STALL, **({"TASKS": "1"} if tasks else {})))
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "did not finish" not in proc.stdout
    said = [line for line in proc.stdout.splitlines() if "the installer stood still for 50s" in line]
    assert len(said) == 2 and all(
        line.endswith("at:          Starting initrd-switch-root.service - Switch Root...") for line in said)
    assert said[1].startswith("::error::No verdict on the candidate: ")
    assert "This says nothing about the candidate" in proc.stdout
    # the console as it was before the first key, which comes after all the rest
    assert "Switch Root" in (kept / "console-end.log").read_text()
    assert "sysrq" not in (kept / "console-end.log").read_text()
    assert "HLT=1" in (kept / "monitor.log").read_text()
    assert (kept / "screen.png").read_text() == "a picture"
    calls = (host / "monitor.calls").read_text().splitlines()
    first = [call.startswith("sendkey") for call in calls].index(True)
    assert first == 5 and all(call.startswith("sendkey alt-sysrq-") for call in calls[first:])
    assert ("task:systemd" in (kept / "tasks.log").read_text()) is tasks
    assert ("no task dump: the guest did not accept the key" in proc.stdout) is not tasks
    assert alive(host) == []


def test_a_slow_installer_that_shows_one_sign_of_life_is_not_called_dead(host):
    # only its CPU, only its disk, only its console: each for much longer than a stall may take
    (host / "work").mkdir()
    (host / "ready").touch()
    proc = install(host, INSTALLER="slow", **STALL)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "stood still" not in proc.stdout and not (host / "work" / "evidence").exists()


def test_an_installer_that_works_without_a_word_has_all_its_time(host):
    (host / "work").mkdir()
    proc = install(host, INSTALLER="busy", INSTALL_TIMEOUT="200", TASKS="1", **STALL)
    assert proc.returncode == 1 and "did not finish within 200s" in proc.stdout, proc.stdout + proc.stderr
    assert "stood still" not in proc.stdout
    assert "task:systemd" in (host / "work" / "evidence" / "install-stall" / "tasks.log").read_text()
    assert alive(host) == []


def test_only_the_installer_has_a_monitor(host):
    (host / "work").mkdir()
    (host / "ready").touch()
    proc = install(host, NODE_ROLE="worker", CLUSTER_TIMEOUT="20")
    assert proc.returncode == 0 and "stood still" not in proc.stdout, proc.stdout + proc.stderr
    setup, boot = (host / "qemu.log").read_text().splitlines()
    assert setup.endswith(" -monitor unix:%s/monitor.sock,server=on,wait=off" % (host / "work"))
    assert "-monitor" not in boot


def test_the_installer_runs_without_plymouth_and_writes_on_the_serial_port(host):
    # k4all#363: with plymouth it can stand still until somebody presses a key
    (host / "work").mkdir()
    (host / "ready").touch()
    proc = install(host, NODE_ROLE="worker", CLUSTER_TIMEOUT="20")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    setup = (host / "qemu.log").read_text().splitlines()[0].split()
    assert "plymouth.enable=0" in setup and "systemd.show_status=1" in setup
    # systemd writes on the last one, and the evidence is the log of the serial port
    assert [arg for arg in setup if arg.startswith("console=")][-1] == "console=ttyS0,115200n8"


def test_the_installer_of_a_lab_has_a_monitor_and_nothing_else_changes(host):
    # lab-cluster.sh starts it so. Without the monitor no key reaches a stalled installer.
    (host / "ready").touch()
    logs, lab = [], os.path.join(REPO, "bootc", "tests", "lab", "qemu")
    for env in ({}, {"LAB_QEMU": str(host / "bin" / "qemu-system-x86_64"),
                     "PATH": "%s:%s:%s" % (lab, host / "bin", os.environ["PATH"])}):
        (host / "work").mkdir(exist_ok=True)
        (host / "qemu.log").write_text("")
        proc = install(host, NODE_ROLE="worker", CLUSTER_TIMEOUT="20", INSTALL_STALL_SECONDS="0", **env)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        logs.append((host / "qemu.log").read_text().splitlines())
    (setup, boot), (lab_setup, lab_boot) = logs
    assert lab_boot == boot
    assert lab_setup == setup + " -monitor unix:%s/monitor.sock,server=on,wait=off" % (host / "work")
