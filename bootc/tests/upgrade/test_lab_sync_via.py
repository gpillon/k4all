"""How the lab's sync scenario asks for the cluster patch (LAB_VIA): by the
command, through the operator's ClusterUpgrade, or by the node's own timer.
Offline, on the stand-ins of test_lab_sync.py: what the node's tool leaves there
is what the real tool of this tree leaves for the same way."""

import copy
import json
import os
import re
import subprocess

import pytest
import yaml

import test_lab_cluster as cluster
import test_lab_sync as base
import test_lab_workflow as workflow
from conftest import HANG, REPO
from test_lab_sync import (CONTROL, IMAGE, LAB, PATCH, START, TOOL, WORKER1, graph, lab,  # noqa: F401
                           manifest, node_facts, plan, put, report, results, runs, sync, tool, world, write)

CONFIG = {"command": "mode: manual\n", "operator": "mode: manual\n",
          "timer": "mode: auto\nwindow: {days: [Mon], start: '00:00', durationMinutes: 1440}\n"}
STATE = {"command": "done", "operator": "agent done", "timer": "auto done"}


def asked(world, via, **env):  # noqa: F811
    """The scenario on nodes that say what each way leaves in their files."""
    for ip in (CONTROL, WORKER1):
        write(world / ("facts-" + ip), {k: v for k, v in facts(via, ip == CONTROL).items()
                                        if k in ("state.json", "status.json", "status.txt", "plan.txt")})
    return sync(world, LAB_VIA=via, **env)


def facts(via, sync_node=True):
    found = node_facts(sync_node, STATE[via])
    found["upgrade-config.yaml"] = CONFIG[via] + "graphUrl: %s\n" % base.GRAPH_URL
    return found


def line(world, name, node="cluster"):  # noqa: F811
    return [c for c in cluster.result(world)["checks"] if (c["node"], c["name"]) == (node, name)]


# ---------------------------------------------------------------------------
# The checks of the sync node
# ---------------------------------------------------------------------------
def check_node(tmp_path, found, via, sync_node=True):
    (tmp_path / "graph.json").write_text(json.dumps(graph()))
    (tmp_path / "patch.yaml").write_bytes(base.MANIFEST)
    return tool("node", write(tmp_path / "e", found), "--patch", PATCH, "--image", IMAGE, "--nodes", 2,
                "--graph", tmp_path / "graph.json", "--graph-url", base.GRAPH_URL, "--graph-reads", 1,
                "--manifest", tmp_path / "patch.yaml", "--via", via, *(["--sync-node"] if sync_node else []))


@pytest.mark.parametrize("via,how", [("command", "k4all-upgrade run started the sync"),
                                     ("operator", "the operator's request started the sync"),
                                     ("timer", "the node's own timer started the sync")])
def test_the_check_says_by_which_way_the_sync_was_asked(tmp_path, via, how):
    proc = check_node(tmp_path, facts(via), via)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    [said] = [row for row in proc.stdout.splitlines() if " sync-asked " in row]
    assert said.startswith("PASS") and how in said
    assert check_node(tmp_path, facts(via, False), via, sync_node=False).returncode == 0


@pytest.mark.parametrize("via", list(STATE))
def test_a_sync_that_another_way_did_is_red(tmp_path, via):
    for other in set(STATE) - {via}:
        found = dict(facts(via), **{"state.json": TOOL[STATE[other]]["state.json"]})
        proc = check_node(tmp_path, found, via)
        assert proc.returncode == 1 and results(proc)["sync-asked"] == "FAIL", proc.stdout


@pytest.mark.parametrize("via,config", [
    ("timer", "mode: manual\ngraphUrl: %s\n" % base.GRAPH_URL), ("timer", "mode: auto\ngraphUrl: https://x\n"),
    ("timer", ": ["), ("operator", "mode: auto\ngraphUrl: %s\n" % base.GRAPH_URL)])
def test_the_config_of_the_node_is_the_one_of_the_way(tmp_path, via, config):
    found = dict(facts(via), **{"upgrade-config.yaml": config})
    proc = check_node(tmp_path, found, via)
    assert results(proc)["upgrade-config"] == "FAIL", proc.stdout


# ---------------------------------------------------------------------------
# operator
# ---------------------------------------------------------------------------
def test_the_operator_is_asked_and_its_own_report_ends_the_sync(world):  # noqa: F811
    proc = asked(world, "operator")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert runs(world) == []
    [ask] = [c for c in cluster.calls(world, "ssh") if "targetRelease" in c]
    assert '{"spec": {"targetRelease": "%s"}}' % PATCH in ask
    got = cluster.result(world)
    assert got["via"] == "operator" and isinstance(got["sync_seconds"], int)
    [said] = line(world, "sync")
    assert said["result"] == "PASS" and "through the ClusterUpgrade" in said["text"]
    [check] = line(world, "sync-readiness")
    assert check["result"] == "PASS" and "2026-12-24T02:01:00Z" in check["text"]
    assert "the operator's request" in line(world, "sync-asked", "control")[0]["text"]


@pytest.mark.parametrize("via", ["operator", "timer"])
def test_an_operator_that_did_not_check_the_cluster_is_a_warning(world, via):  # noqa: F811
    (world / "no-check").touch()
    assert asked(world, via, CHECKED_TIMEOUT="3").returncode == 0
    assert line(world, "sync-readiness")[0]["result"] == "WARN"


@pytest.mark.parametrize("what", ["pods -A", "events -A", "clusterupgrade"])
def test_one_lost_answer_after_the_sync_is_no_failure(world, what):  # noqa: F811
    # only once the checks have begun: collect.sh runs after the settling and the readiness
    collect = world / "tests" / "vm" / "collect.sh"
    collect.write_text(collect.read_text() + 'touch "$C/collected"\n')
    ssh = world / "tests" / "vm" / "vm-ssh.sh"
    ssh.write_text(ssh.read_text().replace("#!/bin/bash\n", """#!/bin/bash
if [[ "$*" = *"get %s"* ]] && [ -e "$C/collected" ] && [ ! -e "$C/lost" ]; then touch "$C/lost"; exit 255; fi
""" % what, 1))
    proc = asked(world, "command")
    assert (world / "lost").exists() and proc.returncode == 0, cluster.result(world)["failures"]


def test_a_step_that_waits_and_then_starts_is_no_failure(world):  # noqa: F811
    (world / "operator-says").write_text("blocked blocked asked syncing done")
    proc = asked(world, "operator")
    assert proc.returncode == 0 and "ClusterStepWaiting" in proc.stdout, proc.stdout + proc.stderr


@pytest.mark.parametrize("says,env,want", [
    ("hold", {}, "Failed: b: HOLD: .*components failed after the sync: traefik"),
    ("sha", {}, "refused: .*not applied"),
    ("held", {"ASKED_TIMEOUT": "5"}, "has not started 5s after it was asked: CephNotHealthy: .*OSD_DOWN"),
    ("silent", {"ASKED_TIMEOUT": "5"}, "has not started 5s after it was asked: .*waiting for b to start"),
    ("unseen", {"ASKED_TIMEOUT": "5"}, "has not started 5s after it was asked: the operator has not seen"),
    ("syncing", {"SYNC_TIMEOUT": "9"}, "not over after 9s: .*b syncs the cluster patch"),
    # one of the two says done, the other does not
    ("liar", {}, "the operator says Succeeded, and the tool's state says: no sync of v2.8.1"),
])
def test_a_request_that_goes_wrong_is_red_and_says_why(world, says, env, want):  # noqa: F811
    (world / "operator-says").write_text(says)
    assert asked(world, "operator", **env).returncode == 1
    got = cluster.result(world)
    [failure] = got["failures"]
    assert re.search("cluster: FAIL sync .*" + want, failure), failure
    assert got["sync_seconds"] is None and runs(world) == [] and cluster.alive(world) == []


@pytest.mark.parametrize("target,current,seen,code", [
    (PATCH, PATCH, 1, 0), (PATCH, IMAGE, 1, 10),        # Succeeded, and the cluster is not there
    (IMAGE, IMAGE, 1, 10), (PATCH, PATCH, 0, 10)])      # the hop's own Succeeded
def test_an_old_succeeded_is_not_the_end_of_the_sync(tmp_path, target, current, seen, code):
    doc = base.clusterupgrade(current)
    doc["spec"]["targetRelease"] = target
    doc["status"]["observedGeneration"] = seen
    assert tool("operator-state", write(tmp_path, {"clusterupgrade.json": doc}), "--patch", PATCH).returncode == code


def test_a_tool_on_hold_that_the_operator_never_reports_is_red(world):  # noqa: F811
    write(world, {"operator-says": "syncing", "tool.json": dict(
        json.loads((world / "tool.json").read_text()), **{"agent interrupted": TOOL["agent hold"]})})
    assert asked(world, "operator", REPORT_TIMEOUT="4").returncode == 1
    [failure] = cluster.result(world)["failures"]
    assert "the tool says HOLD: components failed" in failure and "the operator does not say so" in failure


# ---------------------------------------------------------------------------
# timer
# ---------------------------------------------------------------------------
def test_the_node_s_own_timer_does_it_and_nobody_starts_its_unit(world):  # noqa: F811
    proc = asked(world, "timer")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    calls = cluster.calls(world, "ssh")
    assert runs(world) == [] and not [c for c in calls if "targetRelease" in c]
    # a unit that the lab starts is no timer
    assert not [c for c in calls if re.search(r"systemctl (re)?start", c)]
    for ip in (CONTROL, WORKER1):
        config = yaml.safe_load((world / ("config-" + ip)).read_text())
        assert config["mode"] == "auto" and config["graphUrl"].endswith("/upgrade-graph.json")
        assert config["window"] == {"days": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
                                    "start": "00:00", "durationMinutes": 1440}
    [said] = line(world, "sync")
    assert said["result"] == "PASS" and "by the node's own timer" in said["text"]
    [fired] = line(world, "sync-timer")
    assert fired["result"] == "PASS" and "600 s after" in fired["text"] and "nobody started its unit" in fired["text"]
    assert line(world, "sync-readiness")[0]["result"] == "PASS"
    assert "the node's own timer" in line(world, "sync-asked", "control")[0]["text"]
    assert cluster.result(world)["via"] == "timer"


def test_the_tool_accepts_the_window_that_the_lab_writes():
    text = open(os.path.join(LAB, "lab-cluster-sync.sh"), encoding="utf-8").read()
    [window] = re.findall(r"^TIMER_WINDOW='(.*)'$", text, re.M)
    config = yaml.safe_load(window)["window"]
    for day in range(1, 8):
        for hour in (0, 12, 23):
            assert base.ku.in_window(base.ku.datetime.datetime(2026, 12, day, hour, 59), config)


def test_a_timer_whose_first_pass_waits_is_waited_for(world):  # noqa: F811
    (world / "timer-says").write_text("none wait wait interrupted done\n")
    proc = asked(world, "timer")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "node worker-2 reports v2.7.8" in proc.stdout


@pytest.mark.parametrize("says,broken,env,want", [
    ("none", "", {"ASKED_TIMEOUT": "5"}, "has not started 5s after it was asked: no sync of v2.8.1"),
    ("wait", "", {"ASKED_TIMEOUT": "5"}, "has not started 5s after it was asked: WAITING: node worker-2"),
    ("sha", "", {}, "refused: .*not applied"),
    ("hold", "", {}, "HOLD: components failed after the sync: traefik"),
    ("interrupted", "", {"SYNC_TIMEOUT": "9"}, "not over after 9s: phase=SYNC"),
    ("done", "no-timer", {}, "k4all-upgrade.timer is inactive"),
    # it cannot be the pass of the timer after the lab asked
    ("done", "timer-old", {}, "fired last 60 s before the lab asked"),
])
def test_a_timer_that_goes_wrong_is_red_and_says_why(world, says, broken, env, want):  # noqa: F811
    (world / "timer-says").write_text(says + "\n")
    if broken:
        (world / broken).touch()
    assert asked(world, "timer", **env).returncode == 1
    got = cluster.result(world)
    assert any(re.search("cluster: FAIL sync .*" + want, f) for f in got["failures"]), got["failures"]
    assert runs(world) == [] and cluster.alive(world) == []


def test_the_limits_leave_the_timer_two_passes():
    with open(os.path.join(REPO, "bootc", "systemd", "k4all-upgrade.timer"), encoding="utf-8") as fh:
        unit = fh.read()
    assert "OnCalendar=*:0/15\n" in unit and "RandomizedDelaySec=120\n" in unit
    text = open(os.path.join(LAB, "lab-cluster-sync.sh"), encoding="utf-8").read()
    [limit] = re.findall(r"timer\) ASKED_TIMEOUT=\"\$\{ASKED_TIMEOUT:-(\d+)\}\"", text)
    assert int(limit) >= 2 * (15 * 60 + 120)


# ---------------------------------------------------------------------------
# The plan, the workflow and the report
# ---------------------------------------------------------------------------
def test_a_timer_never_takes_a_prerelease_and_the_plan_says_so(tmp_path):
    rc = "v2.8.1-rc.1"
    for via, code in (("command", 0), ("operator", 0), ("timer", 1)):
        proc = plan(tmp_path, graph(version=rc), "--via", via, patch=rc)
        assert proc.returncode == code, proc.stderr
    assert "v2.8.1-rc.1 is a prerelease" in proc.stderr and "only by its name" in proc.stderr
    assert plan(tmp_path, graph(), "--via", "timer").returncode == 0


def test_a_timer_and_a_prerelease_are_refused_before_a_lab_is_used(tmp_path):
    rc = "v2.8.1-rc.1"
    data = yaml.safe_dump(manifest(rc))
    doc = graph(version=rc, manifestSha256=base.hashlib.sha256(data.encode()).hexdigest())
    proc, output = base.graph_step(tmp_path, version=rc, doc=doc, via="timer")
    assert proc.returncode != 0 and output == [] and "prerelease" in proc.stderr


@pytest.mark.parametrize("args,fits", [
    ("sync lab-2node none none command", True), ("sync lab-2node none none operator", True),
    ("sync lab-2node none none timer", True), ("sync lab-2node none wrong-sha256 timer", True),
    ("sync lab-2node none none", True), ("hop lab-2node none none", True), ("hop lab-2node none none command", True),
    ("hop lab-2node none none operator", False), ("install lab-2node none none timer", False),
    ("smoke lab-2node none none timer", False), ("sync lab-2node none none cron", False)])
def test_the_way_is_for_a_sync_only(args, fits):
    proc = subprocess.run([os.path.join(LAB, "lab-inputs.sh"), *args.split()], capture_output=True, text=True,
                          check=False, timeout=HANG)
    assert (proc.returncode == 0) is fits, proc.stderr


def test_the_way_reaches_the_scripts_and_the_report():
    doc = yaml.safe_load(workflow.WORKFLOWS["lab.yaml"])
    via = doc[True]["workflow_dispatch"]["inputs"]["via"]
    assert (via["type"], via["options"], via["default"]) == ("choice", ["command", "operator", "timer"], "command")
    steps = [s for job in doc["jobs"].values() for s in job["steps"]]
    [run] = [s for s in steps if s["name"] == "Install and check"]
    [found] = [s for s in steps if s.get("id") == "graph"]
    assert run["env"]["LAB_VIA"] == found["env"]["LAB_VIA"] == "${{ inputs.via }}"
    [said] = [s for s in steps if s.get("id") == "report"]
    assert said["env"]["VIA"] == "${{ inputs.via }}" and '--via "$VIA"' in said["run"]


@pytest.mark.parametrize("via,how", [("command", "by k4all-upgrade run"), ("operator", "through the ClusterUpgrade"),
                                     ("timer", "by the node's own timer")])
def test_the_report_says_by_which_way(tmp_path, via, how):
    proc = report(tmp_path, via=via, **{})
    assert (proc.returncode == 0) is (via == "command")      # the result is of a command
    write(tmp_path, {"x": ""})
    result = json.loads((tmp_path / "result.json").read_text())
    proc = base.report_of(tmp_path, dict(copy.deepcopy(result), via=via), via=via)
    assert proc.returncode == 0 and "in 5 minutes, " + how in proc.stdout, proc.stdout


@pytest.mark.parametrize("change", [put("via", "timer")])
def test_the_result_of_another_way_is_no_answer(tmp_path, change):
    proc = report(tmp_path)
    result = json.loads((tmp_path / "result.json").read_text())
    change(result)
    proc = base.report_of(tmp_path, result)
    assert proc.returncode == 1 and "via timer, not command" in proc.stdout


def test_an_older_release_hops_first_and_then_the_way_is_used(world):  # noqa: F811
    write(world, {"facts-%s/%s" % (CONTROL, k): v for k, v in facts("operator").items()
                  if k in ("state.json", "status.json", "status.txt", "plan.txt")})
    proc = sync(world, START, LAB_VIA="operator")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    targets = [re.search(r'targetRelease": "(\S+?)"', c).group(1) for c in cluster.calls(world, "ssh")
               if "targetRelease" in c]
    assert targets == [IMAGE, PATCH] and runs(world) == []
