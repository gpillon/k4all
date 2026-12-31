# SPDX-License-Identifier: GPL-3.0-or-later
"""A node whose first boot is stopped takes no update by itself (#451), whoever
asks for it: the timer, the plan that goes on after a reboot, the k4all-operator.
Neither does one that waits for its first join. A person can still start one."""

import datetime
import os

import pytest

from conftest import ku, run_cli, write_graph
from test_agent import GRAPH, MESSAGE, TARGET, agent, commands, state
from test_no_keepalived import BIN, read

WINDOW = datetime.datetime(2026, 11, 21, 2, 45)     # Saturday
WHY = "the first boot of this node is stopped"


def stop(host):
    host.write(ku.FIRST_BOOT_ERROR_FILE, "The restore of the backup x.tar.gz failed\n")


def goes_on(host):
    os.remove(host.path(ku.FIRST_BOOT_ERROR_FILE))


def nothing_started(host):
    return host.reboots == 0 and not commands(host, ["bootc", "switch"]) \
        and not commands(host, ["systemctl", "stop"])


@pytest.fixture
def node(make_host):
    def factory(mode="auto", allow="patch", **kwargs):
        host = make_host(version="v2.3.0", kubernetes="1.35.10", **kwargs)
        write_graph(host, GRAPH)
        host.write(ku.CONFIG_FILE, "mode: %s\nautoAllow: %s\n" % (mode, allow))
        host.clock = WINDOW
        return host
    return factory


def test_the_timer_starts_no_hop_until_the_first_boot_has_gone_through(node):
    host = node()
    stop(host)
    assert run_cli(host, "auto") == 0
    assert state(host) is None and nothing_started(host)
    assert any("no new plan: " + WHY in m for m in host.logs)
    goes_on(host)
    assert run_cli(host, "auto") == 0
    assert state(host)["hop"]["to"] == "v2.3.1" and host.reboots == 1


def test_a_hop_that_waited_before_does_not_start_either(node):
    host = node(role="worker")
    assert run_cli(host, "auto") == 0
    assert "is not cordoned" in state(host)["waiting"]
    host.unschedulable = True
    stop(host)
    host.write("/opt/k4all/restore.done", "")
    assert run_cli(host, "auto") == 0
    assert state(host)["phase"] == "PREFLIGHT" and nothing_started(host)
    assert any("the hop waits: " + WHY in m for m in host.logs)
    goes_on(host)
    assert run_cli(host, "auto") == 0
    assert host.reboots == 1


def test_the_next_hop_of_a_plan_waits_after_the_reboot(node):
    host = node(allow="minor")
    assert run_cli(host, "auto") == 0
    assert host.reboots == 1
    stop(host)
    assert run_cli(host, "resume", "--boot") == 0
    st = state(host)
    assert st["current"] == "v2.3.1", "the hop that ran is over"
    assert st["phase"] == "IDLE" and st["pending"] and host.reboots == 1
    assert run_cli(host, "auto") == 0
    assert host.reboots == 1
    assert run_cli(host, "resume") == 0, "by hand"
    assert host.reboots == 2


@pytest.mark.parametrize("mode", ["auto", "manual", "managed"])
def test_a_request_of_the_operator_waits_and_the_node_says_why(node, mode):
    # The Node of a restored cluster can still carry the request.
    host = node(mode)
    host.annotations[TARGET] = "v2.3.1"
    stop(host)
    assert agent(host) == 0
    assert state(host) is None and nothing_started(host)
    assert host.annotations[MESSAGE].startswith("waiting: " + WHY)
    goes_on(host)
    assert agent(host) == 0
    assert state(host)["hop"]["to"] == "v2.3.1" and host.reboots == 1


@pytest.mark.parametrize("sign", ["/opt/k4all/k8s-setup-init.done",
                                  "/etc/kubernetes/kubelet.conf"])
def test_a_node_that_was_set_up_although_its_restore_failed_takes_updates(node, sign, capsys):
    # Up to v2.7. Its restore fails at every boot, and its first boot is long over.
    host = node()
    stop(host)
    host.write(sign, "")
    capsys.readouterr()
    run_cli(host, "status")
    assert ku.FIRST_BOOT_NO_UPDATES not in capsys.readouterr().out
    assert run_cli(host, "auto") == 0
    assert host.reboots == 1


@pytest.mark.parametrize("sign,also", [
    ("/etc/kubernetes/kubelet.conf", "/opt/k4all/restore-started"),     # of the backup
    ("/opt/k4all/k8s-setup-init.done", "/opt/k4all/restore.done"),      # a later step
])
def test_a_restore_halfway_and_a_later_step_do_wait(node, sign, also):
    host = node()
    stop(host)
    for path in (sign, also):
        host.write(path, "")
    assert run_cli(host, "auto") == 0
    assert nothing_started(host)


@pytest.mark.parametrize("mode", ["auto", "manual", "managed"])
def test_a_person_starts_one_all_the_same(node, mode):
    host = node(mode)
    stop(host)
    assert run_cli(host, "run", "--to", "v2.3.1", "--yes") == 0
    assert host.reboots == 1


def test_status_and_the_login_say_so(node, capsys):
    host = node()
    stop(host)
    capsys.readouterr()
    assert run_cli(host, "status") == 0
    assert ("Install:   STOPPED: The restore of the backup x.tar.gz failed\n"
            "           %s By hand: sudo k4all-upgrade run\n"
            % ku.FIRST_BOOT_NO_UPDATES) in capsys.readouterr().out
    ku.report_first_boot_error(host, "why")
    for path in (ku.FIRST_BOOT_MOTD, ku.FIRST_BOOT_ISSUE):
        assert "why\n" + ku.FIRST_BOOT_NO_UPDATES in host.read(path)
    # the shell steps say it with the same words
    assert 'FIRST_BOOT_NO_UPDATES="%s"\n' % ku.FIRST_BOOT_NO_UPDATES \
        in read(BIN, "k4all-utils")


# --- a worker or a control plane that waits for its first join -------------------
JOINED = {"control": ku.ADMIN_KUBECONFIG, "worker": ku.KUBELET_KUBECONFIG}
NO_CLUSTER = "this node is in no cluster yet"


@pytest.fixture
def not_joined(make_host):
    def factory(role, version="v2.5.0", allow="minor"):
        host = make_host(version=version, kubernetes="1.35.10", role=role)
        write_graph(host, GRAPH)
        host.write(ku.CONFIG_FILE, "mode: auto\nautoAllow: %s\n" % allow)
        host.clock = WINDOW
        os.remove(host.path(JOINED[role]))
        return host
    return factory


@pytest.mark.parametrize("role", sorted(JOINED))
@pytest.mark.parametrize("version,allow,to", [
    ("v2.5.0", "minor", "v2.6.0"),      # Kubernetes 1.36, and the cluster has 1.35
    ("v2.3.0", "patch", "v2.3.1"),
])
def test_a_node_that_is_to_join_does_not_go_ahead_of_its_cluster(not_joined, role, version, allow, to):
    host = not_joined(role, version, allow)
    assert run_cli(host, "auto") == 0
    assert state(host) is None and nothing_started(host)
    assert [m for m in host.logs if "no new plan: " + NO_CLUSTER in m]
    host.write(JOINED[role], "fake\n")
    assert run_cli(host, "auto") == 0
    assert state(host)["hop"]["to"] == to


@pytest.mark.parametrize("role", sorted(JOINED))
def test_a_person_updates_a_node_that_is_to_join(not_joined, role):
    host = not_joined(role)
    assert run_cli(host, "run", "--to", "v2.6.0", "--yes") == 0
    assert host.reboots == 1


def test_status_says_that_the_node_waits_for_its_join(not_joined, capsys):
    host = not_joined("worker")
    capsys.readouterr()
    assert run_cli(host, "status") == 0
    assert "\nInstall:   waits for the join: " in capsys.readouterr().out
    stop(host)      # a join that failed says so, and the updates once
    assert run_cli(host, "status") == 0
    out = capsys.readouterr().out
    assert ku.FIRST_BOOT_NO_UPDATES in out and "waits for the join" not in out
    os.remove(host.path(ku.FIRST_BOOT_ERROR_FILE))
    host.write(ku.KUBELET_KUBECONFIG, "fake\n")
    run_cli(host, "status")
    assert "Install:" not in capsys.readouterr().out
