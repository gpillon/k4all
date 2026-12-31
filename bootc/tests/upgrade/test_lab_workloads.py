"""Ceph, the guest and the golden disks of the lab's hop scenario
(bootc/tests/lab/lab-workloads.sh, lab-workload-checks.py, lab-golden.sh,
lab-golden.py), offline: the verdicts on facts as kubectl gives them, and the
real scripts on the stand-ins of test_lab_cluster.py."""

import datetime
import gzip
import importlib.util
import json
import os
import random
import re
import shutil
import subprocess
import time

import pytest
import yaml

from conftest import HANG, REPO
from test_lab_cluster import (CONTROL, WORKER1, WORKER2, alive, calls, free_port, hop,  # noqa: F401
                              install, lab, result)

LAB = os.path.join(REPO, "bootc", "tests", "lab")
SINCE = "2026-12-24T01:00:00Z"
BOOT, OTHER_BOOT = "0a" * 4 + "-0000-4000-8000-" + "0" * 12, "0b" * 4 + "-0000-4000-8000-" + "0" * 12


def module(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"),
                                                  os.path.join(LAB, name + ".py"))
    found = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(found)
    return found


GOLDEN, WORKLOADS = module("lab-golden"), module("lab-workload-checks")


# ---------------------------------------------------------------------------
# Ceph
# ---------------------------------------------------------------------------
def ceph(health="HEALTH_OK", details=(), phase="Ready", checked="2026-12-24T01:00:30Z"):
    return {"status": {"phase": phase, "message": "m", "ceph": {
        "health": health, "lastChecked": checked,
        "details": {name: {"severity": "HEALTH_WARN", "message": "why"} for name in details}}}}


def rolled(version="20.2.5-0"):
    """A CephCluster that Rook is done with."""
    found = dict(ceph(), metadata={"generation": 2})
    found["status"].update(version={"version": version}, observedGeneration=2)
    found["status"]["ceph"]["versions"] = {"overall": {
        "ceph version %s (a) tentacle (stable - RelWithDebInfo)" % version.partition("-")[0]: 10}}
    return found


def osds(up=3, down=0):
    return {"items": [{"status": {"availableReplicas": 1}}] * up + [{"status": {}}] * down}


@pytest.mark.parametrize("cluster,disks,want", [
    (ceph(), osds(), ""),
    (ceph("HEALTH_WARN", ["RECENT_CRASH"]), osds(), ""),
    # on slow disks, for a day after: the operator lets a drain go
    (ceph("HEALTH_WARN", ["BLUESTORE_SLOW_OP_ALERT"]), osds(), ""),
    (ceph("HEALTH_WARN", ["SLOW_OPS"]), osds(), "HEALTH_WARN: SLOW_OPS (why)"),
    (ceph("HEALTH_WARN", ["OSD_DOWN", "RECENT_CRASH"]), osds(), "HEALTH_WARN: OSD_DOWN (why)"),
    # k4all's gate accepts it on a small cluster only
    (ceph("HEALTH_WARN", ["POOL_NO_REDUNDANCY"]), osds(), "POOL_NO_REDUNDANCY"),
    (ceph("HEALTH_WARN"), osds(), "no reason given"),
    (ceph("HEALTH_ERR", ["PG_DAMAGED"]), osds(), "HEALTH_ERR: PG_DAMAGED"),
    (ceph(phase="Progressing"), osds(), "is Progressing"),
    (ceph(), osds(2, 1), "2 OSDs run, not 3"),
    # what Rook saw before the last node came back says nothing
    (ceph(checked="2026-12-24T00:59:59Z"), osds(), "has not looked at Ceph since"),
    (ceph(checked=None), osds(), "has not looked at Ceph since"),
    ({}, {}, "no CephCluster"),
])
def test_ceph_is_healthy_as_the_operator_would_say(cluster, disks, want):
    problems, _ = WORKLOADS.ceph_problems(cluster, disks, 3, SINCE)
    assert (want in "; ".join(problems)) if want else problems == []


# Ceph names a dump by the time of the crash. ceph-crash moves it when Ceph knows of it.
DUMP = "/var/lib/rook/rook-ceph/crash/%s_" + BOOT
POSTED = "/var/lib/rook/rook-ceph/crash/posted/%s_" + BOOT
OLD_ONE, NEW_ONE = "2026-12-24T00:59:59.900000Z", "2026-12-24T01:20:03.123456Z"
LATEST_ONE = NEW_ONE.replace("2026", "2099")


@pytest.mark.parametrize("health,sampled,dumps,level,want", [
    # there is always a line: that nobody looked is not that nothing was found
    ([], [], [], "WARN", "crashes of Ceph: none of 3 nodes was asked for its crash dumps"),
    ([], [], ["## a", "## b", None], "WARN", "crashes of Ceph: 2 of 3 nodes was asked for its crash dumps"),
    ([], [], ["## a", "## b"], "PASS", "crashes of Ceph: none, on 2 nodes"),
    (["BLUESTORE_SLOW_OP_ALERT"], ["SLOW_OPS"], ["## a", "/var/lib/rook/rook-ceph/crash/posted", "## b", "## c"],
     "PASS", "crashes of Ceph: none, on 3 nodes"),
    # Ceph says it, at the end or in one look
    (["RECENT_CRASH"], [], ["## a"], "WARN", "Ceph says RECENT_CRASH (1 why)"),
    (["RECENT_MGR_MODULE_CRASH"], [], ["## a"], "WARN", "Ceph says RECENT_MGR_MODULE_CRASH (1 why)"),
    ([], ["RECENT_CRASH"], ["## a"], "WARN", "Ceph says RECENT_CRASH (1 x)"),
    # Ceph does not know it yet: ceph-crash looks every ten minutes
    ([], [], ["## a", "## b", DUMP % NEW_ONE], "WARN", "1 since the guest was ready: b at 2026-12-24T01:20:03Z"),
    ([], [], ["## a", POSTED % "2026-12-24_01:20:03.1Z"], "WARN", "1 since the guest was ready: a at 2026-12-24T01:20:03Z"),
    ([], [], ["## a"] + [DUMP % NEW_ONE] * 7, "WARN", "7 since the guest was ready: " + ", ".join(
        ["a at 2026-12-24T01:20:03Z"] * 5) + " and 2 more"),
    # nobody knows what is on that node
    ([], [], ["## a", "## b", "not read"], "WARN", "the crash dumps on b could not be read"),
    ([], [], ["## a", POSTED % OLD_ONE, "## b", "not read"], "WARN", "the crash dumps on b could not be read"),
    # before the candidate came in: a crash of the older release, whatever Ceph says of it
    (["RECENT_CRASH"], ["RECENT_CRASH"], ["## a", POSTED % OLD_ONE], "PASS",
     "1 before that, of the older release: a at 2026-12-24T00:59:59Z"),
    (["RECENT_CRASH"], [], ["## a", POSTED % OLD_ONE, DUMP % NEW_ONE], "WARN", "1 since the guest was ready"),
    # one of the two left no dump
    (["RECENT_CRASH", "RECENT_MGR_MODULE_CRASH"], [], ["## a", POSTED % OLD_ONE], "WARN",
     "Ceph counts more of them than there are dumps"),
])
def test_a_crash_of_ceph_is_told_and_is_only_old_when_its_dump_is(health, sampled, dumps, level, want):
    said = dict({name: "1 x" for name in sampled}, **{name: "1 why" for name in health})
    # None: a node of which there is no line
    nodes = sum(1 for text in dumps if text is None or text.startswith("## ")) or 3
    found = WORKLOADS.judge_crashes(said, [text for text in dumps if text], WORKLOADS.when(SINCE), nodes)
    assert found[0] == level and want in found[1], found


@pytest.mark.parametrize("message,old,level", [
    ("1 daemons have recently crashed", 1, "PASS"), ("2 daemons have recently crashed", 2, "PASS"),
    # Ceph does not know one yet
    ("1 daemons have recently crashed", 2, "PASS"),
    # one crash is of nobody knows when, and left no dump
    ("2 daemons have recently crashed", 1, "WARN"), ("3 daemons have recently crashed", 1, "WARN"),
    ("daemons have recently crashed", 1, "WARN"), (None, 1, "WARN")])
def test_a_crash_is_only_old_when_ceph_counts_no_more_of_them_than_there_are_old_dumps(message, old, level):
    dumps = ["## a"] + [POSTED % OLD_ONE] * old
    found = WORKLOADS.judge_crashes({"RECENT_CRASH": message}, dumps, WORKLOADS.when(SINCE), 1)
    assert found[0] == level, found
    assert ("Ceph counts more of them than there are dumps" in found[1]) is (level == "WARN")


# ---------------------------------------------------------------------------
# The guest
# ---------------------------------------------------------------------------
def vmi(uid="u1", phase="Running", migrates="True"):
    return {"metadata": {"name": "guest", "uid": uid},
            "status": {"phase": phase, "nodeName": "w",
                       "conditions": [{"type": "LiveMigratable", "status": migrates}]}}


def vmim(drained="b", phase="Succeeded", name="guest", target="w", uid="m1"):
    """DRAINED: the node, None: KubeVirt's own update, "": who knows."""
    marks = {"kubevirt.io/evacuationMigration": drained} if drained else {
        "kubevirt.io/workloadUpdateMigration": ""} if drained is None else {}
    return {"metadata": {"annotations": marks, "creationTimestamp": SINCE, "uid": uid}, "spec": {"vmiName": name},
            "status": {"phase": phase, "migrationState": {
                "sourceNode": "b", "targetNode": target, "failureReason": "no" if phase == "Failed" else "", "startTimestamp": SINCE,
                "endTimestamp": "2026-12-24T01:00:42Z"}}}


NOW = WORKLOADS.now().replace(microsecond=0)


def at(seconds):
    """That many seconds before now, as the log of a node writes it."""
    return (NOW - datetime.timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%S.123456789+00:00")


def console(boot=BOOT, disk="ok", bad=0, times=range(300, -1, -10), first=1):
    return "%s stdout F login:\n" % at(301) + "".join(
        "%s stdout F k4all-lab-guest boot=%s up=%d n=%d bad=%d disk=%s\n"
        % (at(t), boot, 10 * n, n, bad, disk) for n, t in enumerate(times, first))


LATER, NEVER = WORKLOADS.LATER, WORKLOADS.NEVER


def steady(value):
    """The id of a parameter. The console has the time in it, and every process and
    every machine that runs these tests must give a test the same name."""
    return "console" if isinstance(value, str) and "\n" in value else None


@pytest.mark.parametrize("now,moved,said,code,want", [
    ([vmi()], [vmim()], console(), 0, "migrated live and never stopped: b -> w (a drain); up for 310 s, wrote and "
     "read back 31 times, silent for 10 s at most (0 lines not saved)"),
    # after a hop that also updated KubeVirt
    ([vmi()], [vmim(), vmim(None, target="x")], console(), 0, "b -> w (a drain), b -> x (KubeVirt's update); up"),
    ([], [vmim()], "", NEVER, "lost: it has no VirtualMachineInstance"),
    ([vmi(phase="Succeeded")], [], "", NEVER, "lost: it was shut down"),
    # its VirtualMachine started it again on another node: it runs, and was not migrated
    ([vmi(uid="u2")], [], console(OTHER_BOOT), NEVER, "started again and not migrated"),
    ([vmi()], [vmim()], console() + console(OTHER_BOOT, times=[0]), NEVER, "has booted again"),
    ([vmi()], [], console(), LATER, "nothing has migrated the guest"),
    ([vmi()], [vmim(name="another")], console(), LATER, "nothing has migrated the guest"),
    # KubeVirt is updated with the first node: it may move the guest before its node's drain
    ([vmi()], [vmim(None)], console(), "WARN", "b -> w (KubeVirt's update); no drain had to move it"),
    ([vmi()], [vmim(), vmim("")], console(), "WARN", "b -> w (cause unknown)"),
    # KubeVirt's roll-out ended one, and the next one worked: the guest never stopped
    ([vmi()], [vmim(phase="Failed"), vmim()], console(), "WARN",
     "b -> w (a drain); before that a migration failed: b -> w (a drain): no; up"),
    # a node refused the new pod, and KubeVirt tried another one: k4all-operator #205
    ([vmi()], [vmim(phase="Failed", uid="refused"), vmim()], console(), 0,
     "b -> w (a drain); before that a node refused a migration (k4all-operator #205): b -> w (a drain): no; up"),
    # as often as there are nodes, and more often: that is news of the release
    ([vmi()], [vmim(phase="Failed", uid="refused")] * 3 + [vmim()], console(), 0, "a drain): no; up"),
    ([vmi()], [vmim(phase="Failed", uid="refused")] * 4 + [vmim()], console(), "WARN",
     "that is more often than there are nodes"),
    # KubeVirt keeps five that ended: one that failed may be gone
    ([vmi()], [vmim()] * 4, console(), 0, "b -> w (a drain), b -> w (a drain); up"),
    ([vmi()], [vmim()] * 5, console(), "WARN", "KubeVirt keeps 5 migrations that ended, so an older one may be gone; up"),
    ([vmi()], [vmim(phase="Failed", uid="refused")] + [vmim()] * 3, console(), 0, "a node refused a migration"),
    ([vmi()], [vmim(phase="Failed", uid="refused")] + [vmim()] * 4, console(), "WARN", "an older one may be gone"),
    ([vmi()], [vmim(name="another")] * 5 + [vmim()], console(), 0, "b -> w (a drain); up"),
    # one more, for another reason
    ([vmi()], [vmim(phase="Failed", uid="refused"), vmim(phase="Failed"), vmim()], console(), "WARN",
     "before that a migration failed: b -> w (a drain): no, b -> w (a drain): no; up"),
    # no drain began it
    ([vmi()], [vmim(None, phase="Failed", uid="refused"), vmim()], console(), "WARN", "a migration failed"),
    ([vmi()], [vmim(), vmim(phase="Failed", uid="refused")], console(), LATER, "the last migration of the guest failed"),
    ([vmi()], [vmim(), vmim(None, phase="Failed")], console(), LATER,
     "the last migration of the guest failed: b -> w (KubeVirt's update): no"),
    ([vmi()], [vmim(phase="Failed")], console(), LATER, "the last migration of the guest failed"),
    ([vmi(uid="u2")], [vmim(phase="Failed"), vmim()], console(OTHER_BOOT), NEVER, "started again and not migrated"),
    ([vmi()], [vmim(), vmim(phase="Running")], console(), LATER, "has not ended"),
    # KubeVirt says Running of a guest that hangs since its migration
    ([vmi()], [vmim()], "", LATER, "says nothing on its console"),
    ([vmi()], [vmim()], console(times=range(300, 45, -10)), LATER, "says nothing on its console"),
    # a pause in the middle, long before the last lines
    ([vmi()], [vmim()], console(times=[300, 290, 244, 234, *range(224, -1, -10)]), NEVER,
     "stood still: silent for 46 s from"),
    ([vmi()], [vmim()], console(times=[300, 290, 245, *range(235, -1, -10)]), 0, "silent for 45 s at most"),
    # a write that failed in the migration, and all is well since
    ([vmi()], [vmim()], console(times=[300, 290]) + console(disk="failed", bad=1, times=[280], first=3)
     + console(bad=1, times=range(270, -1, -10), first=4), NEVER, "did not read back from Ceph what it wrote: 1 of 31"),
    # its line was lost, its count was not
    ([vmi()], [vmim()], console(times=[300, 290]) + console(bad=1, times=range(270, -1, -10), first=4),
     NEVER, "did not read back"),
    # the last lines of the pod it left were not saved: the guest did not stop
    ([vmi()], [vmim()], console(times=range(300, 200, -10)) + console(times=range(140, -1, -10), first=17),
     0, "(6 lines not saved)"),
    # the log of the pod it left is gone altogether
    ([vmi()], [vmim()], console(times=range(100, -1, -10), first=21), NEVER, "not known from before the first drain"),
    (None, [vmim()], console(), LATER, "could not be read"),
    ([vmi()], None, console(), LATER, "migrations could not be read"),
], ids=steady)
def test_a_migrated_guest_is_told_from_one_that_was_started_again(now, moved, said, code, want):
    got, level, text = WORKLOADS.judge_guest(
        vmi(), WORKLOADS.newest(WORKLOADS.spoken(console(times=range(300, 250, -10)))),
        {} if now is None else {"items": now},
        {} if moved is None else {"items": moved}, WORKLOADS.spoken(said), NOW, 3, refused={"refused"})
    assert want in text and (got, level) == (
        (0, code) if code == "WARN" else (code, "FAIL" if code else "PASS")), text


def lines_of(*spoken):
    """The console of a guest that wrote (seconds before now, by the node's log; its uptime)."""
    return "".join("%s stdout F k4all-lab-guest boot=%s up=%d n=%d bad=0 disk=ok\n" % (at(t), BOOT, up, n)
                   for n, (t, up) in enumerate(spoken, 1))


def runs(first, last, up):
    """It speaks every 10 s from FIRST to LAST seconds before now, and its uptime is UP at first."""
    return [(t, up + first - t) for t in range(first, last - 1, -10)]


HELD = [(200, up) for up in range(50, 121, 10)]         # eight lines at once, the first 70 s late

# What the guest wrote, whether that is red, and the longest silence in the text.
STORIES = {
    "a log that was held": (runs(310, 280, 10) + HELD + runs(190, 0, 130), "", 10),
    "a longer one": (runs(600, 580, 10) + [(200, up) for up in range(40, 411, 10)] + runs(190, 0, 420), "", 10),
    # its uptime stops with it, and never makes up for it
    "a guest that was paused": (runs(310, 200, 10) + runs(154, 0, 130), "red", 46),
    "paused, and its uptime counts the pause": (runs(310, 200, 10) + runs(154, 0, 166), "red", 46),
    "paused, and its uptime makes up for it later": (
        runs(310, 200, 10) + runs(154, 90, 130) + runs(80, 0, 240), "red", 46),
    "paused in the time that its log was held": (
        runs(310, 280, 10) + [(140, 50), (140, 60), (140, 70)] + runs(130, 0, 80), "red", 120),
    # the uptime is read before the round of the disk: the line comes late, and the next one has it
    "a disk that hung": (runs(310, 210, 10) + [(154, 120)] + runs(144, 0, 176), "red", 56),
    # One silence, and the uptime of the round is read in the middle of it. Each part has less
    # than 45 s. A live migration can do it: a write that hangs, and then the switch.
    "a disk that hung, then a pause": (runs(310, 210, 10) + [(140, 120)] + runs(130, 0, 160), "red", 70),
    "a pause, then a disk that hung": (runs(310, 210, 10) + [(134, 120)] + runs(124, 0, 163), "red", 76),
    "a pause that the uptime counts, then a disk that hung": (
        runs(310, 210, 10) + [(134, 153)] + runs(124, 0, 196), "red", 76),
    "the longest of them": (runs(310, 210, 100) + [(130, 210)] + runs(120, 0, 255), "red", 80),
    # the end of the last held round can be any time until its line came: here its begin is needed
    "a pause that the uptime counts, after a log that was held": (
        runs(310, 290, 10) + [(240, 40), (240, 50), (240, 60)] + runs(210, 0, 110), "red", 50),
    "a disk that hung for less": (runs(310, 210, 10) + [(180, 120)] + runs(170, 0, 150), "", 30),
    # a pause and a log that was held are two things
    "both": (runs(500, 470, 10) + [(390, up) for up in range(50, 121, 10)] + runs(380, 300, 130) + runs(240, 0, 220),
             "red", 60),
    # the uptime has whole seconds only, and says one more than the log: the shorter one counts
    "at the limit": (runs(310, 200, 10) + runs(155, 0, 166), "", 45),
    # nobody can tell this from a pause: every later line is as late as the first one
    "a log that stays behind": (runs(310, 200, 10) + runs(140, 0, 130), "red", 60),
    # a clock that goes wrong is no guest that stood still: the log has a line every 10 s
    "an uptime that jumps ahead": (runs(310, 200, 10) + runs(190, 0, 3700), "", 10),
}


@pytest.mark.parametrize("sync", [False, True], ids=["hop", "sync"])
@pytest.mark.parametrize("story", STORIES)
def test_a_log_that_comes_late_is_told_from_a_guest_that_stands_still(story, sync):
    said, red, longest = STORIES[story]
    got, level, text = WORKLOADS.judge_guest(
        vmi(), WORKLOADS.newest(WORKLOADS.spoken(lines_of(*said[:3]))), {"items": [vmi()]},
        {"items": [vmim(None if sync else "b")]}, WORKLOADS.spoken(lines_of(*said)), NOW, 3, sync=sync)
    assert (got, level) == ((0, "PASS") if not red else (0, "WARN") if sync else (NEVER, "FAIL")), text
    assert re.search(r"silent for %d s( at most| from )" % longest, text), text


@pytest.mark.parametrize("sync", [False, True], ids=["hop", "sync"])
def test_a_log_that_is_held_and_does_not_come_is_red(sync):
    """The guest may run or not: nobody knows it. Its lines have the time to come."""
    before = WORKLOADS.newest(WORKLOADS.spoken(console(times=[300])))
    for last, want in ((46, 0), (47, LATER)):       # a line has a part of a second, and NOW has none
        said = WORKLOADS.spoken(lines_of(*runs(260 + last, last, 10)))
        got, level, text = WORKLOADS.judge_guest(vmi(), before, {"items": [vmi()]},
                                                 {"items": [vmim(None if sync else "b")]}, said, NOW, 3, sync=sync)
        assert (got, level) == (want, "FAIL" if want else "PASS"), text
    assert "says nothing on its console: it does not run, or its log does not come" in text


def seen_now(said, sync, phase="Running", since=None):
    """The guest of a hop or a sync that wrote SAID, as the lab sees it at NOW."""
    lines = WORKLOADS.spoken(lines_of(*said))
    return WORKLOADS.judge_guest(vmi(), lines[0], {"items": [vmi(phase=phase)]}, {"items": [vmim(None if sync else "b")]},
                                 lines, NOW, 3, sync=sync, since=since)


@pytest.mark.parametrize("sync", [False, True], ids=["hop", "sync"])
@pytest.mark.parametrize("held", [55, 95, 125])
def test_a_log_that_is_catching_up_is_asked_again(held, sync):
    """The guest never stopped. Its log was held, and who reads it when it comes back has only the
    first of the late lines. The sampler reads it again up to 46 s later, and then all are there."""
    for ago in (0, 46):
        in_time, late = runs(held + ago + 100, held + ago, 10), [(ago, up) for up in range(120, 111 + held, 10)]
        got = [seen_now(in_time + late[:there], sync) for there in range(1, len(late) + 1)]
        codes = [code for code, _, _ in got]
        assert codes[0] == LATER and codes == sorted(codes, reverse=True) and codes[-1] == 0, got
        for code, level, text in got:
            assert level == (("WARN" if sync else "FAIL") if code else "PASS"), text
    # the next round of the sampler
    code, level, text = seen_now(in_time + late + runs(ago - 5, 0, 120 + held), sync)
    assert (code, level) == (0, "PASS") and "lines came late" in text, text


@pytest.mark.parametrize("sync", [False, True], ids=["hop", "sync"])
@pytest.mark.parametrize("since", [False, True], ids=["all", "since"])
@pytest.mark.parametrize("ago, again", [(0, True), (61, True), (62, False), (300, False)])
def test_a_guest_that_stood_still_counts_a_minute_after_its_next_line(ago, again, since, sync):
    """Until then it can be a log that is catching up. The time of the silence is the same.
    A line has a part of a second, and NOW has none: one of 61 is 60 s old."""
    said = runs(ago + 356, ago + 56, 10) + runs(ago, 0, 320)
    code, level, text = seen_now(said, sync, since=at(ago + 100) if since else None)
    assert (code, level) == (LATER if again else 0 if sync else NEVER, "WARN" if sync else "FAIL"), text
    assert re.search("stood still.* silent for 56 s", text), text
    assert sync or " from %s" % WORKLOADS.clock(WORKLOADS.when(at(ago + 56))) in text, text


def test_a_guest_that_does_not_run_is_red_also_when_its_log_catches_up():
    code, level, text = seen_now(runs(200, 56, 10) + [(0, 160)], True, phase="Scheduling")
    assert (code, level, text) == (LATER, "FAIL", "the guest is Scheduling")


@pytest.mark.parametrize("sync", [False, True], ids=["hop", "sync"])
def test_lines_that_came_late_are_told_with_the_seconds(sync):
    def told(said):
        return WORKLOADS.judge_guest(
            vmi(), WORKLOADS.newest(WORKLOADS.spoken(lines_of(*said[:3]))), {"items": [vmi()]},
            {"items": [vmim(None if sync else "b")]}, WORKLOADS.spoken(lines_of(*said)), NOW, 3, sync=sync)[2]
    held = told(STORIES["a log that was held"][0])
    # the last of the eight came in time
    assert held.endswith("; 7 lines came late to the node's log, by the guest's own uptime 70 s at most, at %s"
                         % WORKLOADS.clock(NOW - datetime.timedelta(seconds=200))), held
    # one by 3 s is the normal delay of a node, and one by 4 is not
    assert "came late" not in told(runs(310, 110, 10) + [(97, 220)] + runs(90, 0, 230))
    assert "; 1 line came late to the node's log, by the guest's own uptime 4 s at most, at " \
        in told(runs(310, 110, 10) + [(96, 220)] + runs(90, 0, 230))
    # the lines that were lost after a late one have their time too
    lost = lines_of(*runs(310, 110, 10), (60, 220), *runs(90, 0, 230)).splitlines(True)
    said = WORKLOADS.spoken("".join(lost[:22] + lost[26:]))
    assert WORKLOADS.heard(said, NOW)[1].startswith(
        "; 1 line came late to the node's log, by the guest's own uptime 40 s at most, at ")
    # a disk that hangs makes its line late by nobody's log, and so does a pause
    for story in ("a disk that hung for less", "a disk that hung", "a guest that was paused"):
        assert "came late" not in told(STORIES[story][0]), story
    # and here it is the clock of the guest that is wrong
    text = told(STORIES["an uptime that jumps ahead"][0])
    assert text.endswith("; by the guest's own uptime that was 3580 s: its clock jumped, or the line before "
                         "came late"), text


def test_an_uptime_that_makes_up_for_a_part_of_the_stop_makes_the_lines_late():
    """The limit of the rule: 30 s of a disk that hung and a pause of 30 s, and 50 s later the
    uptime jumps by the pause. Nobody can tell that from a log that was late, so it says that."""
    said = WORKLOADS.spoken(lines_of(*runs(310, 210, 10), (140, 120), *runs(130, 90, 160), *runs(80, 0, 240)))
    quiet, text = WORKLOADS.heard(said, NOW)
    assert max(quiet)[0] <= WORKLOADS.SILENCE and re.match(r"; \d lines came late .* 30 s at most", text), (quiet, text)


def test_no_silence_is_hidden_when_the_log_comes_in_time():
    """Guests that hang, or are paused, at any moment of a round, with an uptime that goes on or
    not, and up to three times. The log has the truth then, and the uptime takes nothing from it."""
    dice, long = random.Random(415), 0
    for _ in range(1500):
        clock, up, said = 0.0, 5.0, []
        stops = {(dice.randrange(5, 25), dice.choice(("disk", "sleep"))): None for _ in range(dice.randrange(1, 4))}
        for n in range(1, 31):
            read = up
            for part in ("disk", "sleep"):
                if part == "sleep":
                    said.append((clock, int(read)))
                    clock, up = clock + 10, up + 10
                for _ in range(2 if (n, part) in stops else 0):
                    stop = dice.uniform(0, 45)
                    clock, up = clock + stop, up + stop * dice.choice((0, 1))
        lines = WORKLOADS.spoken(lines_of(*[(int(clock - at_), read) for at_, read in said]))
        by_log = max(WORKLOADS.silences(lines, [line["at"] for line in lines], NOW))[0]
        assert max(WORKLOADS.heard(lines, NOW)[0])[0] >= by_log - 1, (said, by_log)
        long += by_log > WORKLOADS.SILENCE
    assert long > 500


def cpu(ago, waited, periods, node="n", container="c1"):
    """A sample with one reading of cpu.stat, AGO seconds before now."""
    return {"at": at(ago), "log_cpu": {node: {container: {
        "at": int(NOW.timestamp()) - ago, "nr_periods": 10 * (1000 - ago), "nr_throttled": periods,
        "throttled_usec": int(waited * 10**6)}}}}


def guest_log(said, *samples):
    return WORKLOADS.judge_guest_log(WORKLOADS.spoken(lines_of(*said)), NOW, list(samples))


LATE = STORIES["a log that was held"][0]        # 70 s, until 200 s before now
WAITED = [cpu(290, 3, 40), cpu(275, 3.5, 50), cpu(250, 3.5, 300), cpu(205, 3.5, 740), cpu(195, 74, 760), cpu(10, 76, 790)]


def test_the_cpu_limit_that_held_the_log_is_told():
    level, text = guest_log(LATE, {"at": at(600)}, *WAITED)
    # from the last reading before the first late line until the first one after they came
    assert level == "PASS" and text == (
        "the guest's console was late or silent for 70 s, until %s; on n the CPU limit of the container that logs it "
        "held that for 70.5 s from %s to %s, in 710 of 800 periods (73.0 s in all the 280 s that it was read)"
        % tuple(WORKLOADS.clock(NOW - datetime.timedelta(seconds=ago)) for ago in (200, 275, 195))), text
    # a limit that did not hold it is told in the same way
    level, text = guest_log(LATE, cpu(275, 3, 40), cpu(195, 3.2, 44))
    assert level == "PASS" and "held that for 0.2 s" in text and "in 4 of 800 periods" in text, text


def test_a_log_without_a_reading_is_told_and_is_never_red():
    nobody = "nobody read then how long the CPU limit held the container that logs it"
    early, after = cpu(290, 3, 40), cpu(195, 74, 760)
    for samples in ([], [{"at": at(230), "log_cpu": {}}], [early], [after], [cpu(400, 0, 0), early],
                    [cpu(230, 5, 50)],
                    # another container on each side: the guest has moved, or its pod is new
                    [early, cpu(195, 74, 760, container="c2")], [early, cpu(195, 74, 760, node="m")]):
        level, text = guest_log(LATE, *samples)
        assert level == "WARN" and nobody in text and "for 70 s" in text, (samples, text)


def test_each_container_that_was_there_is_told():
    text = guest_log(LATE, cpu(275, 1, 10), cpu(275, 5, 50, "m", "c2"), cpu(205, 1, 10), cpu(195, 45, 450, "m", "c2"))[1]
    assert "on n the CPU limit" in text and "held that for 0.0 s" in text, text
    assert "; on m the CPU limit" in text and "held that for 40.0 s" in text, text


@pytest.mark.parametrize("story, seconds", [("a guest that was paused", 46), ("a longer one", 370),
                                            ("a log that stays behind", 60), ("both", 70)])
def test_a_silence_of_the_guest_is_a_log_that_may_be_late(story, seconds):
    """There the reading helps most: a red guest, and it can be the log alone."""
    assert "late or silent for %d s, until " % seconds in guest_log(STORIES[story][0])[1]


def test_a_log_that_came_in_time_has_no_line():
    assert guest_log(runs(310, 0, 10), *WAITED) is None
    assert guest_log(STORIES["a disk that hung for less"][0], *WAITED) is None
    assert guest_log([], *WAITED) is None               # no guest: the check `guest` has it
    # one that booted again counts its lines from 1 again, and `guest` is red for the boot
    again = WORKLOADS.spoken(console(times=range(900, 300, -10)) + console(boot=OTHER_BOOT, times=range(290, -1, -10)))
    assert WORKLOADS.judge_guest_log(again, NOW, []) is None
    # a clock that jumped says nothing of the log, which had no such silence
    assert guest_log(STORIES["an uptime that jumps ahead"][0], *WAITED) is None
    # one that ends is late from its last line until now
    assert re.search(r"late or silent for (59|60) s, until ", guest_log(runs(310, 60, 10))[1])


def test_a_log_that_was_written_twice_is_no_silence():
    """Who reads the console's file starts again, and every line comes a second time."""
    said = runs(310, 0, 10)
    twice = lines_of(*said) + "".join(
        line.replace(line.split()[0], at(150 - n / 10)) + "\n" for n, line in enumerate(lines_of(*said[:16]).splitlines()))
    got = WORKLOADS.judge_guest(vmi(), WORKLOADS.newest(WORKLOADS.spoken(lines_of(*said[:3]))), {"items": [vmi()]},
                                {"items": [vmim()]}, WORKLOADS.spoken(twice), NOW, 3)
    assert got[:2] == (0, "PASS") and "silent for 10 s at most (0 lines not saved)" in got[2], got
    # only the second ones are late, also when the disk hung before one of them was written
    said = STORIES["a disk that hung for less"][0]
    twice = lines_of(*said) + lines_of(*[(150, up) for _, up in said[:12]])
    assert WORKLOADS.heard(WORKLOADS.spoken(twice), NOW)[1].startswith("; 12 lines came late"), twice


def test_the_guest_of_a_real_hop_did_not_stand_still():
    """Lab run 51985466077, Calico: seven lines came at 18:39:13, and three at 18:03:07."""
    with open(os.path.join(os.path.dirname(__file__), "data", "lab-guest-console-51985466077.txt"),
              encoding="utf-8") as fh:
        rows = [row.split() for row in fh]
    text = "".join("2026-12-26T%s+00:00 stdout F k4all-lab-guest boot=%s up=%s n=%s bad=0 disk=ok\n"
                   % (clock, BOOT, up, n) for clock, up, n in rows)
    said, until = WORKLOADS.spoken(text), WORKLOADS.when("2026-12-26T18:39:48Z")
    got = WORKLOADS.judge_guest(vmi(), said[0], {"items": [vmi()]}, {"items": [vmim()]}, said, until, 3)
    assert got[:2] == (0, "PASS") and got[2].endswith(
        "silent for 27 s at most (1 lines not saved); 8 lines came late to the node's log, by the guest's own "
        "uptime 63 s at most, at 18:39:13"), got
    # nobody read its container's cpu.stat in that run. As if somebody had, every 13 s:
    level, log = WORKLOADS.judge_guest_log(said, until, [])
    assert (level, log.split(";")[0]) == ("WARN", "the guest's console was late or silent for 63 s, until 18:39:13")
    first = int(WORKLOADS.when("2026-12-26T18:37:55Z").timestamp())
    looks = [{"log_cpu": {"worker2": {"c1": {"at": first + 13 * n, "nr_periods": 130 * n, "nr_throttled": 100 * n,
                                             "throttled_usec": 0 if n < 7 else 62 * 10**6}}}} for n in range(9)]
    level, log = WORKLOADS.judge_guest_log(said, until, looks)
    assert level == "PASS" and "held that for 62.0 s from 18:38:08 to 18:39:26, in 600 of 780 periods" in log, log
    # the same guest, paused once for as long as the log was held
    for line in said[100:]:
        line["at"] += datetime.timedelta(seconds=73)
    got = WORKLOADS.judge_guest(vmi(), said[0], {"items": [vmi()]}, {"items": [vmim()]}, said,
                                until + datetime.timedelta(seconds=73), 3)
    assert got[:2] == (NEVER, "FAIL") and "stood still" in got[2], got


def rollout(version="v1.10.0", kind="KubeVirt", phase="Deployed", observed=None, outdated=0, deployment="b",
            **conditions):
    """The KubeVirt or CDI resource."""
    name = "KubeVirtVersion" if kind == "KubeVirt" else "Version"
    good = dict({"Available": "True", "Progressing": "False", "Degraded": "False"}, **conditions)
    status = {"phase": phase, "target" + name: version, "observed" + name: observed or version,
              "conditions": [{"type": k, "status": v, "message": "m"} for k, v in good.items() if v]}
    if kind == "KubeVirt":
        status.update(outdatedVirtualMachineInstanceWorkloads=outdated, targetDeploymentID="b",
                      observedDeploymentID=deployment)
    return {"spec": {"configuration": {"developerConfiguration": {"useEmulation": True}}}, "status": status}


CDI = rollout("v1.67.0", "CDI")


@pytest.mark.parametrize("kubevirt,cdi,want", [
    (rollout(), CDI, ""),
    (rollout(phase="Deploying", observed="v1.9.1", Progressing="True"), CDI,
     "KubeVirt is Deploying, goes from v1.9.1 to v1.10.0, Progressing is True (m)"),
    (rollout(Available="False"), CDI, "KubeVirt Available is False (m)"),
    (rollout(Degraded="True"), CDI, "KubeVirt Degraded is True (m)"),
    (rollout(Progressing=None), CDI, "Progressing is not known"),
    (rollout(deployment="a"), CDI, "KubeVirt still rolls out"),
    # it waits for its own migration of the guest
    (rollout(outdated=1), CDI, "1 guests still have the old virt-launcher"),
    (rollout(outdated=None), CDI, "has not said"),
    (rollout(), rollout("v1.67.0", "CDI", observed="v1.66.1", phase="Upgrading"),
     "CDI is Upgrading, goes from v1.66.1 to v1.67.0"),
    ({}, CDI, "KubeVirt could not be read"),
    (rollout(), {}, "CDI could not be read"),
])
def test_kubevirt_and_cdi_have_finished_their_own_update(kubevirt, cdi, want):
    code, level, text = WORKLOADS.judge_kubevirt(kubevirt, cdi)
    assert (code, level) == ((LATER, "FAIL") if want else (0, "PASS")) and want in text, text


def test_a_line_that_the_migration_cut_is_no_failed_round():
    cut = console().rstrip("\n").rsplit("\n", 1)[-1]
    assert cut.endswith("disk=ok")
    assert WORKLOADS.spoken(cut[:-1]) == [] and len(WORKLOADS.spoken(cut)) == 1


def test_on_two_nodes_a_third_refusal_is_news():
    def level(refusals):
        moved = {"items": [vmim(phase="Failed", uid="refused")] * refusals + [vmim()]}
        return WORKLOADS.judge_guest(vmi(), WORKLOADS.newest(WORKLOADS.spoken(console())), {"items": [vmi()]}, moved,
                                     WORKLOADS.spoken(console()), NOW, 2, refused={"refused"})[1]
    assert (level(2), level(3)) == ("PASS", "WARN")


def test_a_guest_whose_boot_before_the_hop_is_unknown_is_not_green():
    code, level, text = WORKLOADS.judge_guest(
        vmi(), None, {"items": [vmi()]}, {"items": [vmim()]}, WORKLOADS.spoken(console()), NOW, 3)
    assert (code, level) == (NEVER, "FAIL") and "before the hop" in text


# ---------------------------------------------------------------------------
# Ceph and the memory, during the hop
# ---------------------------------------------------------------------------
def look(health="HEALTH_OK", mons=3, up=3, inside=3, pgs=("active+clean",), **checks):
    """`ceph status -f json`"""
    return {"health": {"status": health, "checks": {
                name: {"severity": health, "summary": {"message": text}} for name, text in checks.items()}},
            "quorum_names": list("abc")[:mons], "monmap": {"num_mons": 3},
            "osdmap": {"num_osds": 3, "num_up_osds": up, "num_in_osds": inside},
            "pgmap": {"pgs_by_state": [{"state_name": pg, "count": 1} for pg in pgs]}}


def samples(looks, every=10, memory=8000):
    """One every EVERY seconds, the last one now."""
    return [{"at": at(every * (len(looks) - 1 - i))[:19] + "Z", "memory_mb": memory,
             "ceph": one and WORKLOADS.ceph_sample(one)} for i, one in enumerate(looks)]


REBOOT = look("HEALTH_WARN", mons=2, up=2, pgs=["active+undersized+degraded", "active+clean"],
              MON_DOWN="1/3 mons down, quorum a,b", OSD_DOWN="1 osds down", OSD_HOST_DOWN="1 host (1 osds) down",
              PG_DEGRADED="Degraded data redundancy", OSD_FLAGS="1 host have flags set",
              OSDMAP_FLAGS="noout flag(s) set", RECENT_CRASH="1 daemons have recently crashed")
FAILOVER = look("HEALTH_ERR", mons=2, up=2, MDS_ALL_DOWN="1 filesystem is offline", FS_DEGRADED="x", MON_DOWN="x",
                MDS_INSUFFICIENT_STANDBY="x")
NO_QUORUM = look("HEALTH_WARN", mons=0, up=2, MON_DOWN="1/3 mons down, quorum b,c")
REPLAY = look("HEALTH_WARN", FS_DEGRADED="x", MDS_ESTIMATED_REPLAY_TIME="1 estimated journal replay time")
PEERING = look("HEALTH_WARN", pgs=["peering", "stale+active+clean"], PG_AVAILABILITY="Reduced data availability")


@pytest.mark.parametrize("looks,want", [
    ([look()] * 3, ""),
    ([look()] + [REBOOT] * 12 + [look()] * 2, ""),
    # placement groups agree anew, and a mgr that left goes on showing it for a while
    ([look()] + [PEERING] * 7 + [look()], ""),
    ([look()] + [PEERING] * 8 + [look()], "PG_AVAILABILITY for more than 60 s from "),
    ([look()] + [look(pgs=["unknown"])] * 8, "placement groups unknown for more than 60 s"),
    ([look()] + [look(pgs=[])] * 8, "no placement group known for more than 60 s"),
    # the MDS was drained: until the mons' next tick no other has its place
    ([look(), FAILOVER, look()], ""),
    ([look()] + [FAILOVER] * 8 + [look()], "MDS_ALL_DOWN for more than 60 s from "),
    ([look(), look("HEALTH_ERR", MDS_ALL_DOWN="x", PG_DAMAGED="x"), look()], "HEALTH_ERR (MDS_ALL_DOWN, PG_DAMAGED) at "),
    ([look(), look(pgs=["down"]), look()], "placement groups down at "),
    ([look(), look(pgs=["active+clean+inconsistent"]), look()], "placement groups active+clean+inconsistent"),
    ([look(), look("HEALTH_ERR", MON_DOWN="x"), look()], "HEALTH_ERR (MON_DOWN) at "),
    ([look(), look("HEALTH_WARN"), look()], "HEALTH_WARN (no reason given)"),
    # not what a reboot does, and named
    ([look(), look("HEALTH_WARN", OSD_NEARFULL="1 nearfull osd(s)", MON_DOWN="x"), look()],
     "OSD_NEARFULL (1 nearfull osd(s)) at "),
    ([look(), look("HEALTH_WARN", OSDMAP_FLAGS="noout,norecover flag(s) set"), look()], "OSDMAP_FLAGS (noout,norecover"),
    ([look(), look("HEALTH_WARN", mons=1, MON_DOWN="x"), look()], "1 of 3 mons in quorum"),
    ([look(), look("HEALTH_WARN", up=1, OSD_DOWN="x"), look()], "1 of 3 OSDs up"),
    ([look(), look(inside=2), look()], "2 of 3 OSDs in"),
    # a read that fails: once in an election, but not for long
    ([look(), None, None, look()], ""),
    # an election: no mon is in a quorum, for a while
    ([look()] + [NO_QUORUM] * 7 + [look()], ""),
    ([look()] + [NO_QUORUM] * 8 + [look()], "the mons had no quorum for more than 60 s from "),
    ([look()] + [NO_QUORUM] * 4 + [None] * 2 + [NO_QUORUM] * 2, "the mons had no quorum for more than 60 s from "),
    # nobody saw that it was over
    ([look()] + [NO_QUORUM] * 5 + [None] * 4 + [look()], "the mons had no quorum for more than 60 s from "),
    ([look()] + [NO_QUORUM] * 2 + [None] * 4 + [look()], ""),
    ([look()] + [PEERING] * 5 + [None] * 4 + [look()], "PG_AVAILABILITY for more than 60 s from "),
    # each of them is short, and it does not end
    (([NO_QUORUM] * 3 + [look()]) * 7, "the mons had no quorum for 210 s in all, more than 180"),
    ([look()] + [NO_QUORUM, look()] * 6, ""),
    # 11 elections of 5 s, as a good hop had them, are no reason to be red; their time is
    (([NO_QUORUM] + [look()] * 2) * 11, ""),
    ([look()] + [NO_QUORUM, look()] * 18, ""),
    ([look()] + [NO_QUORUM, look()] * 19, "the mons had no quorum for 190 s in all, more than 180"),
    # Rook replaces a mon: for a while Ceph has four, and one of them may be missing
    ([look(), dict(look("HEALTH_WARN", MON_DOWN="1/4 mons down, quorum a,b,c"), monmap={"num_mons": 4}), look()], ""),
    ([look(), dict(look("HEALTH_WARN", mons=2, MON_DOWN="x"), monmap={"num_mons": 4}), look()], "2 of 4 mons in quorum"),
    ([look()] + ([PEERING] * 3 + [look()]) * 6, ""),
    ([look()] + ([PEERING] * 3 + [look()] + [REPLAY] * 3 + [look()]) * 4,
     "MDS_ESTIMATED_REPLAY_TIME, PG_AVAILABILITY came and went: 240 s in all, more than 180"),
    ([look()] + [FAILOVER, look()] * 19, "MDS_ALL_DOWN came and went: 190 s in all"),
    # an MDS that takes over tells how long it may replay, for a moment
    ([look()] + [REPLAY] * 7 + [look()], ""),
    ([look()] + [REPLAY] * 8 + [look()], "MDS_ESTIMATED_REPLAY_TIME for more than 60 s from "),
    ([look()] + [None] * 6 + [look()], "no mon answered for 70 s from "),
    ([look()] + [None] * 7, "no mon answered for 70 s from "),
    ([None] * 7 + [look()], "no mon answered for 70 s from "),
    ([None] * 3, "nobody saw Ceph"),
    ([], "nobody saw Ceph"),
])
def test_only_what_one_reboot_does_to_ceph_is_accepted_during_the_hop(looks, want):
    since = NOW - datetime.timedelta(seconds=10 * max(0, len(looks) - 1))
    code, level, text = WORKLOADS.judge_ceph_hop(samples(looks), 3, since, NOW)
    assert (code, level) == ((NEVER, "FAIL") if want else (0, "PASS")), text
    assert want in text


NO_MDS = look("HEALTH_WARN", FS_DEGRADED="1 filesystem is degraded")


@pytest.mark.parametrize("looks,level,want", [
    ([look()] * 3, "PASS", None),
    ([look()] + [NO_MDS] + [look()], "PASS", "FS_DEGRADED once, for 0 to 20 s from "),
    ([look()] + [NO_MDS] * 7 + [look()], "PASS", "FS_DEGRADED once, for 60 to 80 s from "),
    ([look()] + [NO_MDS] * 8 + [look()], "WARN", "FS_DEGRADED for more than 60 s from "),
    ([look()] + [NO_MDS] * 19 + [look()], "WARN", "FS_DEGRADED once, for 180 to 200 s from "),
    ([look()] + [NO_MDS] * 20 + [look()], "FAIL", "FS_DEGRADED for more than 180 s from "),
    # it is not over at the end
    ([look()] + [NO_MDS] * 20, "FAIL", "FS_DEGRADED once, for 190 to 200 s from "),
    # each node may have its own: the sum has no limit, and the longest is told
    ([look()] + ([NO_MDS] * 7 + [look()]) * 6, "PASS", "FS_DEGRADED 6 times, the longest for 60 to 80 s from "),
    ([look()] + [NO_MDS, look()] + [NO_MDS] * 9 + [look()], "WARN", "FS_DEGRADED 2 times, the longest for 80 to 100 s from "),
    # nobody saw when it began
    ([NO_MDS] * 3 + [look()], "PASS", "FS_DEGRADED once, for 20 s or more, from before the first look at "),
    ([None] + [NO_MDS] * 3 + [look()], "PASS", "FS_DEGRADED once, for 20 s or more, from before the first look at "),
    ([NO_MDS] * 3 + [look()] + [NO_MDS] * 3 + [look()], "PASS",
     "FS_DEGRADED 2 times, the longest for 20 s or more, from before the first look at "),
    ([NO_MDS] * 8 + [look()], "WARN", "FS_DEGRADED for more than 60 s from "),
    # a look without an answer ends no spell, and is no proof that it went on
    ([look()] + [NO_MDS] * 6 + [None] * 4 + [look()], "PASS", "FS_DEGRADED once, for 50 to 110 s from "),
    ([look()] + [NO_MDS] * 4 + [None] * 2 + [NO_MDS] * 2 + [look()], "WARN", "FS_DEGRADED once, for 70 to 90 s from "),
])
def test_a_cephfs_that_stays_degraded_is_a_warning_and_then_red(looks, level, want):
    since = NOW - datetime.timedelta(seconds=10 * (len(looks) - 1))
    for hops in (1, 2):     # each spell by itself: a longer path gives it no more time
        code, got, text = WORKLOADS.judge_ceph_hop(samples(looks), 3, since, NOW, hops)
        assert (code, got) == (NEVER if level == "FAIL" else 0, level), text
        assert want in text if want else "FS_DEGRADED" not in text, text


def test_a_degraded_cephfs_and_an_election_of_a_real_hop_pass_and_are_told():
    _, _, text = WORKLOADS.judge_ceph_hop(*real_samples("13:58:00", "14:12:00", 51590146096))
    assert "FS_DEGRADED once, for 12 to 62 s from 13:59:03" in text and "FS_DEGRADED for more" not in text
    assert "1 look while the mons elected or one joined: 14:11:34 (a, c, d electing); " in text


@pytest.mark.parametrize("name", ["SLOW_OPS", "MON_CLOCK_SKEW", "OSD_SLOW_PING_TIME_BACK"])
def test_a_ceph_that_is_slow_during_the_hop_is_told_and_is_no_verdict(name):
    looks = [look(), look("HEALTH_WARN", MON_DOWN="x", **{name: "why"})] + [look()] * 2
    code, level, text = WORKLOADS.judge_ceph_hop(samples(looks), 3, NOW - datetime.timedelta(seconds=30), NOW)
    assert (code, level) == (0, "WARN") and name + " (why)" in text and "MON_DOWN 10 s" in text


def test_the_ceph_of_the_hop_is_summed_up_with_how_long_each_warning_lasted():
    _, _, text = WORKLOADS.judge_ceph_hop(samples([look()] + [REBOOT] * 10 + [look()]), 3,
                                          NOW - datetime.timedelta(seconds=110), NOW)
    assert "12 looks, 10 s apart at most: never less than 2 mons and 2 OSDs of 3" in text
    assert "MON_DOWN 100 s" in text


def real_samples(first, last, run=51549327130):
    """Of two hops of the lab from v2.7.8 to v2.8.0. The samples of 51549327130 do not
    have what each mon says of itself; those of 51590146096 are not all here."""
    with open(os.path.join(REPO, "bootc", "tests", "upgrade", "data", "lab-ceph-samples-%d.jsonl" % run),
              encoding="utf-8") as fh:
        rows = [json.loads(text) for text in fh]
    rows = [row for row in rows if first <= row["at"][11:19] <= last]
    return rows, 3, WORKLOADS.when(rows[0]["at"]), WORKLOADS.when(rows[-1]["at"])


def test_an_election_that_a_real_hop_had_passes_and_is_told():
    code, level, text = WORKLOADS.judge_ceph_hop(*real_samples("10:03:30", "10:04:40"))
    assert (code, level) == (0, "PASS"), text
    assert "no quorum of the mons at 10:04:00, for 24 s at most" in text
    assert "at 10:04:00 the quorum was, by ceph status none, its health b,c" in text
    assert "else never less than 2 mons" in text and "no mon told its own state, so a mon that Rook replaced would not be known" in text


def test_the_replay_of_an_mds_that_a_real_hop_had_passes_and_is_told():
    code, level, text = WORKLOADS.judge_ceph_hop(*real_samples("09:46:00", "09:46:55"))
    assert (code, level) == (0, "PASS") and "MDS_ESTIMATED_REPLAY_TIME 14 s" in text, text
    assert "no quorum" not in text


def test_a_mon_that_rook_replaced_in_a_real_hop_is_a_warning():
    code, level, text = WORKLOADS.judge_ceph_hop(*real_samples("13:58:00", "14:12:00", 51590146096))
    assert (code, level) == (0, "WARN"), text
    assert text.startswith("Rook replaced mon b by d (d first seen at 14:11:34, b last seen at 13:58:50); ")
    assert "b at 2 (gone since 13:58:50), " in text and "d at 3," not in text and "never less than 2 mons" in text
    # before it there was only a mon that is away
    _, level, text = WORKLOADS.judge_ceph_hop(*real_samples("13:58:00", "14:11:00", 51590146096))
    assert level == "PASS" and "Rook" not in text


@pytest.mark.parametrize("quorums,want", [
    (["abc", "ac", "acd", "ad", "ade"], ["Rook replaced mon b by d (d first seen at ", "Rook replaced mon c by e (e first seen at "]),
    (["abc", "ac", "acd", "ac", "ace"], ["Rook replaced mon b by d (", "Rook replaced mon d by e ("]),
    (["abc", "ac", "acd", "abc"], ["a new mon d appeared at ", " and left again, last seen at "]),
    (["abc", "abcd", "abcd"], ["a new mon d appeared at ", ", and none left"]),
    (["abc", "ac", "abc", "ab", "abc"], []),
])
def test_what_became_of_each_new_mon_is_told(quorums, want):
    rows = samples([look()] * len(quorums))
    for row, names in zip(rows, quorums):
        row["mons"] = {name: {"quorum": list(names)} for name in names}
        row["ceph"].update(quorum=list(names))
    since = NOW - datetime.timedelta(seconds=10 * (len(rows) - 1))
    _, level, text = WORKLOADS.judge_ceph_hop(rows, 3, since, NOW)
    assert level == ("WARN" if want else "PASS") and all(one in text for one in want), text
    assert text.count("Rook replaced") + text.count("a new mon") == sum(one[0] in "Ra" for one in want)


def test_the_longest_time_that_a_mon_was_away_is_told():
    own = {name: {"quorum": ["a", "b", "c"]} for name in "abc"}
    rows = samples([look()] * 12)
    for index, row in enumerate(rows):
        row["mons"] = {name: said for name, said in own.items()
                       if name == "a" or name == "b" and index not in (2, 5, 6, 7) or name == "c" and index < 9}
    text = WORKLOADS.judge_ceph_hop(rows, 3, NOW - datetime.timedelta(seconds=110), NOW)[2]
    clock = WORKLOADS.clock
    assert "a at 12, b at 8 (away for 40 s at most, from %s), c at 9 (away for 30 s at most, from %s)" % (
        clock(NOW - datetime.timedelta(seconds=70)), clock(NOW - datetime.timedelta(seconds=30))) in text


def mon_status(name, quorum, state="peon", epoch=34, mons="abc"):
    """`ceph --admin-daemon ... mon_status`"""
    return {"name": name, "rank": "abc".index(name), "state": state, "election_epoch": epoch,
            "quorum": ["abc".index(mon) for mon in quorum], "outside_quorum": [],
            "monmap": {"mons": [{"rank": rank, "name": mon} for rank, mon in enumerate(mons)]}}


def sampled(tmp_path, **nodes):
    """The row of one look. NODES: name -> (`ceph status`, mon_status) of each node."""
    answers = tmp_path / "answers"
    answers.mkdir(exist_ok=True)
    for name, (status, own) in nodes.items():
        (answers / name).write_text("mon %s\nceph %s\n" % (own and json.dumps(own) or "", status and json.dumps(status) or ""))
    assert WORKLOADS.main(["sample", str(tmp_path), str(answers)]) == 0
    return WORKLOADS.load_samples(str(tmp_path))[-1]


def judged(row):
    rows = [dict(row, at=at(20)[:19] + "Z"), dict(row, at=at(10)[:19] + "Z"), samples([look()])[0]]
    return WORKLOADS.judge_ceph_hop(rows, 3, NOW - datetime.timedelta(seconds=20), NOW)


def test_a_mon_outside_the_quorum_that_answers_is_no_loss_of_the_quorum(tmp_path):
    row = sampled(tmp_path, control=(NO_QUORUM, mon_status("a", "", "probing", 33)),
                  worker1=(None, mon_status("b", "bc", "leader")), worker2=(None, mon_status("c", "bc")))
    assert (row["ceph"]["mons"], row["ceph"]["quorum"], row["ceph"]["status_quorum"]) == (2, ["b", "c"], [])
    assert (row["ceph"]["health_quorum"], row["ceph"]["asked_on"]) == (["b", "c"], "control")
    assert row["mons"]["a"] == {"map": 3, "state": "probing", "epoch": 33, "quorum": [], "node": "control"}
    code, level, text = judged(row)
    assert (code, level) == (0, "PASS") and "no quorum" not in text and "no mon told" not in text
    assert "by ceph status none, its health b,c, the mons themselves b,c" in text


def test_a_quorum_is_counted_against_the_mons_that_its_own_members_know(tmp_path):
    # a mon outside knows of a fourth one already, those in the quorum do not
    outside = dict(NO_QUORUM, monmap={"num_mons": 4})
    row = sampled(tmp_path, control=(outside, mon_status("a", "", "probing", mons="abcd")),
                  worker1=(None, mon_status("b", "bc", "leader")))
    assert (row["ceph"]["mons"], row["ceph"]["map"], row["mons"]["a"]["map"]) == (2, 3, 4)
    code, _, text = judged(row)
    assert code == 0, text


def test_the_answer_of_a_mon_in_the_quorum_is_taken_before_that_of_one_outside(tmp_path):
    row = sampled(tmp_path, control=(NO_QUORUM, mon_status("a", "", "probing")),
                  worker1=(look("HEALTH_WARN", mons=2, MON_DOWN="1/3 mons down, quorum a,b"), None))
    assert (row["ceph"]["asked_on"], row["ceph"]["mons"]) == ("worker1", 2)


def test_only_when_every_mon_that_answers_is_outside_there_is_no_quorum(tmp_path):
    row = sampled(tmp_path, control=(NO_QUORUM, mon_status("a", "", "electing")),
                  worker1=(None, mon_status("b", "", "electing")), worker2=(None, None))
    assert row["ceph"]["mons"] == 0
    code, _, text = judged(row)
    assert code == 0 and "no quorum of the mons at " in text
    # the same when `ceph status` waits for a quorum, and only the mons' own sockets answer
    row = sampled(tmp_path, control=(None, mon_status("a", "", "electing")))
    assert row["ceph"] is None and "a" in row["mons"]
    rows = [dict(row, at=at(10)[:19] + "Z"), samples([look()])[0]]
    _, _, text = WORKLOADS.judge_ceph_hop([samples([look()] * 3)[0]] + rows, 3, NOW - datetime.timedelta(seconds=20), NOW)
    assert "no quorum of the mons at " in text and "for 20 s at most" in text


def mon_says(state, quorum="", epoch=34):
    return {"state": state, "epoch": epoch, "quorum": list(quorum)}


@pytest.mark.parametrize("mons,want", [
    ({"a": mon_says("leader", "abc"), "b": mon_says("peon", "abc"), "c": mon_says("peon", "abc")}, None),
    # one is away: nothing to agree on anew
    ({"a": mon_says("leader", "ab"), "b": mon_says("peon", "ab")}, None),
    ({}, None),
    ({"a": mon_says("electing"), "b": mon_says("electing")}, "(a, b electing)"),
    ({"a": mon_says("probing"), "b": mon_says("leader", "bc"), "c": mon_says("peon", "bc")}, "(a probing)"),
    ({"a": mon_says("leader", "ab"), "b": mon_says("synchronizing"), "c": mon_says("electing")}, "(b synchronizing, c electing)"),
    # each says that it is in a quorum, and not in the same one
    ({"a": mon_says("leader", "abc"), "b": mon_says("leader", "bc"), "c": mon_says("peon", "bc")}, "(a in a,b,c, b in b,c, c in b,c)"),
])
def test_a_look_in_the_middle_of_an_election_has_a_name_and_no_limit(mons, want):
    rows = samples([look()] * 3)
    rows[1]["mons"] = mons
    _, level, text = WORKLOADS.judge_ceph_hop(rows, 3, NOW - datetime.timedelta(seconds=20), NOW)
    at_1 = WORKLOADS.clock(NOW - datetime.timedelta(seconds=10))
    assert level == "PASS", text
    assert ("1 look while the mons elected or one joined: %s %s; " % (at_1, want) in text
            if want else "elected" not in text), text


def test_many_looks_in_an_election_do_not_fill_the_line():
    rows = samples([look()] * 40)
    for row in rows:
        row["mons"] = {"a": mon_says("electing")}
    _, level, text = WORKLOADS.judge_ceph_hop(rows, 3, NOW - datetime.timedelta(seconds=390), NOW)
    assert level == "PASS" and "40 looks while the mons elected or one joined: " in text and ", and 30 more; " in text
    assert text.count("(a electing)") == 10


@pytest.mark.parametrize("looks", [[look()] * 3, [look(up=0, inside=0)] * 3, []])
def test_a_list_of_nodes_that_could_not_be_read_is_red_and_says_so(tmp_path, capsys, looks):
    # without the nodes, no limit is known, and a Ceph without OSDs would be all of it
    rows = samples(looks)
    (tmp_path / "samples.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    since = at(20)[:19] + "Z"
    assert WORKLOADS.main(["ceph-hop", str(tmp_path), "--nodes", "0", "--since", since]) == NEVER
    assert capsys.readouterr().out.startswith("FAIL ceph-hop           the nodes could not be read")
    # and so it is after a sync
    code, level, text = WORKLOADS.judge_ceph_sync(rows, 0, WORKLOADS.when(since), NOW, True)
    assert (code, level) == (NEVER, "FAIL") and "the nodes could not be read" in text


def test_a_path_of_two_hops_has_the_time_of_two():
    looks = samples([look()] + [NO_QUORUM, look()] * 19)
    args = looks, 3, NOW - datetime.timedelta(seconds=380), NOW
    assert WORKLOADS.judge_ceph_hop(*args)[1] == "FAIL"
    assert WORKLOADS.judge_ceph_hop(*args, hops=2)[1] == "PASS"


def test_how_often_each_mon_told_its_state_and_the_elections_are_told_on_red_too():
    own = {"a": {"quorum": ["a", "b"]}, "b": {"quorum": ["a", "b"]}}
    rows = samples([look(), look(), NO_QUORUM, look("HEALTH_ERR", PG_DAMAGED="x")])
    rows[0]["mons"], rows[1]["mons"] = own, {"a": own["a"]}
    code, _, text = WORKLOADS.judge_ceph_hop(rows, 3, NOW - datetime.timedelta(seconds=30), NOW)
    assert code == NEVER and "HEALTH_ERR (PG_DAMAGED) at " in text and "no quorum of the mons at " in text
    assert "of 4 looks the mons told their own state: a at 2 (away " in text
    assert ", b at 1 (away for 30 s at most, from " in text and text.endswith("), c at none")


def test_a_sampler_that_stopped_during_the_hop_is_red():
    rows = [dict(row, at=at(600 - 10 * i)[:19] + "Z") for i, row in enumerate(samples([look()] * 10))]
    code, _, text = WORKLOADS.judge_ceph_hop(rows, 3, NOW - datetime.timedelta(seconds=600), NOW)
    assert code == NEVER and "no mon answered for 510 s" in text
    code, _, text = WORKLOADS.judge_memory(rows, NOW - datetime.timedelta(seconds=600), NOW)
    assert code == NEVER and "is not known for 510 s" in text


@pytest.mark.parametrize("memory,level,want", [
    (8000, "PASS", "at least 8000 MB"), (2047, "WARN", "at least 2047 MB"),
    (None, "FAIL", "was not recorded"),
])
def test_the_least_free_memory_is_told_and_must_be_known(memory, level, want):
    code, got, text = WORKLOADS.judge_memory(samples([None] * 5, memory=memory),
                                             NOW - datetime.timedelta(seconds=40), NOW)
    assert (code, got) == (NEVER if level == "FAIL" else 0, level) and want in text


def test_a_sample_takes_the_answer_of_any_node_and_keeps_every_line_of_the_guest(tmp_path):
    answers = tmp_path / "answers"
    answers.mkdir()
    one, two = console(times=[30, 20]), console(times=[10, 0], first=3)
    (answers / "control").write_text("")                    # reboots
    (answers / "worker1").write_text(one + "ceph \n")       # its mon is no part of a quorum
    (answers / "worker2").write_text("ceph \n" + json.dumps(REBOOT))
    assert WORKLOADS.main(["sample", str(tmp_path), str(answers)]) == 0
    (answers / "worker1").write_text("")                    # the guest left, its pod is gone
    (answers / "worker2").write_text(two + "ceph {\"health\": ")
    assert WORKLOADS.main(["sample", str(tmp_path), str(answers)]) == 0
    first, second = WORKLOADS.load_samples(str(tmp_path))
    assert (first["ceph"]["mons"], first["ceph"]["up"], second["ceph"]) == (2, 2, None)
    assert first["memory_mb"] > 0 and first["disk_free_gb"] >= 0
    said = WORKLOADS.spoken((tmp_path / "console.log").read_text())
    assert [line["n"] for line in said] == [1, 2, 3, 4]
    assert WORKLOADS.main(["sample", str(tmp_path), "-"]) == 0
    assert "ceph" not in WORKLOADS.load_samples(str(tmp_path))[-1]


@pytest.mark.parametrize("dd,bad", [
    ("", "0 0 0"),
    # says that it wrote, and did not
    ('case "$*" in *"of=$DISK"*) exit 0 ;; esac\n', "1 2 3"),
    ('case "$*" in *"of=$DISK"*) exit 1 ;; esac\n', "1 2 3"),
    ('case "$*" in *"if=$DISK"*) exit 1 ;; esac\n', "1 2 3"),
    # read back once, and gone when the next round starts
    ("", "0 1 2"),
])
def test_a_write_that_is_lost_shows_on_the_guests_console(tmp_path, dd, bad):
    with open(os.path.join(LAB, "workload-guest.yaml"), encoding="utf-8") as fh:
        script = list(yaml.safe_load_all(fh))[2]["spec"]["template"]["spec"]["volumes"][2]["cloudInitNoCloud"]["userData"]
    disk, said = tmp_path / "disk", tmp_path / "console"
    for old, new in (("/dev/vdb", disk), ("/proc/sys/vm/drop_caches", tmp_path / "drop"),
                     ("/dev/ttyS0", said), ("/tmp/pattern", tmp_path / "pattern"), ("sync\n", "\n"),
                     ("while true", "while [ $n -lt 3 ]"), ("sleep 10", ": >%s" % disk if bad == "0 1 2" else "sleep 0"), ("done &", "done")):
        assert old in script
        script = script.replace(old, str(new))
    script = script.replace(">%s" % said, ">>%s" % said)
    (tmp_path / "bin").mkdir()
    fake = tmp_path / "bin" / "dd"
    fake.write_text("#!/bin/sh\n" + dd + 'exec /usr/bin/dd "$@"\n')
    fake.chmod(0o755)
    subprocess.run(["sh"], input=script, text=True, check=True, timeout=HANG, env=dict(
        os.environ, DISK=str(disk), PATH="%s:%s" % (tmp_path / "bin", os.environ["PATH"])))
    lines = WORKLOADS.spoken("".join("%s stdout F %s\n" % (at(0), line) for line in said.read_text().splitlines()))
    assert " ".join(str(line["bad"]) for line in lines) == bad
    assert (tmp_path / "drop").read_text() == "3\n"


def test_the_guest_is_on_ceph_and_moves_in_a_drain():
    with open(os.path.join(LAB, "workload-guest.yaml"), encoding="utf-8") as fh:
        text = fh.read()
    _, claim, vm = yaml.safe_load_all(text)
    spec = vm["spec"]["template"]["spec"]
    assert claim["spec"]["accessModes"] == ["@ACCESS@"] and claim["spec"]["volumeMode"] == "Block"
    assert claim["spec"]["storageClassName"] == "ceph-rbd"
    assert {"name": "data", "persistentVolumeClaim": {"claimName": "data"}} in spec["volumes"]
    assert spec["domain"]["devices"]["disks"][1]["name"] == "data"      # /dev/vdb
    assert "@EVICTION@" in text and "@RUN@" in text
    script = spec["volumes"][2]["cloudInitNoCloud"]["userData"]
    subprocess.run(["sh", "-n"], input=script, text=True, check=True)
    assert "k4all-lab-guest boot=$boot up=${up%.*} n=$n bad=$bad disk=$disk" in script


def test_the_guest_starts_on_the_node_that_is_drained_first():
    # the bootstrap node, the only control plane of lab-3node: its drain is over before any
    # node has the new release, and so before KubeVirt's update can move the guest
    with open(os.path.join(LAB, "workload-guest.yaml"), encoding="utf-8") as fh:
        vm = list(yaml.safe_load_all(fh))[2]["spec"]["template"]["spec"]
    # preferred, never required: a migration must find another node
    assert vm["affinity"] == {"nodeAffinity": {"preferredDuringSchedulingIgnoredDuringExecution": [
        {"weight": 100, "preference": {"matchExpressions": [
            {"key": "node-role.kubernetes.io/control-plane", "operator": "Exists"}]}}]}}
    assert "nodeSelector" not in vm


@pytest.mark.parametrize("status,stays,want", [
    ("True", False, "PASS guest-before       runs on w and can migrate"),
    ("False", False, "the guest cannot migrate: why"),
    (None, False, "the guest cannot migrate: KubeVirt has not said"),
    # LAB_FAULT=lost-vmi: KubeVirt's update would move it to a node that is done
    ("False", True, "PASS guest-before       runs on w and cannot migrate: a drain shuts it down"),
    ("True", True, "KubeVirt does not say that the guest cannot migrate"),
    (None, True, "KubeVirt does not say that the guest cannot migrate"),
])
def test_a_guest_that_must_be_lost_is_one_that_cannot_migrate(tmp_path, capsys, status, stays, want):
    guest = vmi()
    guest["status"]["conditions"] = [{"type": "LiveMigratable", "status": status, "message": "why"}] if status else []
    (tmp_path / "vmis.json").write_text(json.dumps({"items": [guest]}))
    (tmp_path / "console.log").write_text(console())
    (tmp_path / "samples.jsonl").write_text(json.dumps({"at": SINCE, "memory_mb": 1, "ceph": look()}) + "\n")
    code = WORKLOADS.main(["guest-ready", str(tmp_path)] + ["--stays"] * stays)
    said = capsys.readouterr().out
    assert want in said and code == (0 if "PASS" in want else LATER), said


# ---------------------------------------------------------------------------
# Golden disks
# ---------------------------------------------------------------------------
SET = "v2.7.6/lab-3node/ceph-vm"
ASSETS = "".join("k4all-%s-v2.7.6-%s.iso.zst.part-aa sha256:%s\n" % (kind, arch, digit * 64)
                 for kind, digit in (("bootstrap", "a"), ("worker", "b"), ("control", "c"))
                 for arch in ("x86_64", "aarch64"))


def golden_set(tmp_path, name=SET, assets=ASSETS):
    """A whole set, sealed by the real tool, and its key."""
    key = tmp_path / "key.json"
    key.write_text(json.dumps(GOLDEN.make_key(name, assets.splitlines())))
    directory = tmp_path / "golden" / name
    directory.mkdir(parents=True)
    for disk in GOLDEN.expected(json.loads(key.read_text())):
        (directory / disk).write_text("".join(disk.split(".")[:2]))
    assert GOLDEN.main(["seal", str(directory), str(key)]) == 0
    return directory, json.loads(key.read_text())


def test_a_whole_set_may_be_used(tmp_path):
    directory, key = golden_set(tmp_path)
    assert set(key["isos"]) == {"k4all-%s-v2.7.6-x86_64.iso.zst.part-aa" % kind
                                for kind in ("bootstrap", "worker")}
    assert GOLDEN.refusal(str(directory), SET, key, time.time()) == ""


@pytest.mark.parametrize("break_it,want", [
    (lambda d, key: key.update(format=99), "stale: other format"),
    # an ISO that was uploaded again under the same name
    (lambda d, key: key["isos"].update(x="sha256:" + "d" * 64), "stale: other isos"),
    (lambda d, key: (d / "golden.json").unlink(), "half-written"),
    (lambda d, key: (d / "golden.json").write_text('{"key": '), "half-written"),
    (lambda d, key: (d / "worker2.data.qcow2").unlink(), "damaged"),
    (lambda d, key: (d / "control.disk.qcow2").write_text("c"), "damaged"),
    (lambda d, key: d.rename(d.parent / "x"), "there are no golden disks"),
])
def test_a_set_that_is_not_right_is_refused_with_the_reason(tmp_path, break_it, want):
    directory, key = golden_set(tmp_path)
    break_it(directory, key)
    assert want in GOLDEN.refusal(str(directory), SET, key, time.time())


def test_a_set_without_every_disk_is_not_sealed(tmp_path):
    directory, _ = golden_set(tmp_path)
    (directory / "golden.json").unlink()
    (directory / "worker1.disk.qcow2").unlink()
    assert GOLDEN.main(["seal", str(directory), str(tmp_path / "key.json")]) == 1
    assert not (directory / "golden.json").exists()


def test_a_set_whose_certificates_may_end_is_refused(tmp_path):
    directory, key = golden_set(tmp_path)
    assert "too old: 200 days" in GOLDEN.refusal(str(directory), SET, key, time.time() + 200.5 * 86400)


@pytest.mark.parametrize("assets", ["", ASSETS.replace("worker", "x"), ASSETS.replace("sha256:", "")])
def test_without_the_digest_of_both_isos_there_is_no_key(assets):
    with pytest.raises(ValueError):
        GOLDEN.make_key(SET, assets.splitlines())


def test_a_crash_that_only_one_look_of_the_sampler_saw_is_told(tmp_path, capsys):
    rows = samples([look(), look("HEALTH_WARN", RECENT_CRASH="10 daemons have recently crashed"), look()])
    (tmp_path / "crash-dumps.txt").write_text("## a\n%s\n## b\n%s\n## c\n" % (2 * (POSTED % OLD_ONE,)))

    def said(some, health):
        # Rook's last look at Ceph can be older than that
        (tmp_path / "cephcluster.json").write_text(json.dumps(health))
        (tmp_path / "samples.jsonl").write_text("".join(json.dumps(row) + "\n" for row in some))
        assert WORKLOADS.main(["ceph-crash", str(tmp_path), "--nodes", "3", "--since", SINCE]) == 0
        [row] = capsys.readouterr().out.splitlines()
        return row

    fewer = ceph("HEALTH_WARN", ["RECENT_CRASH"])
    fewer["status"]["ceph"]["details"]["RECENT_CRASH"]["message"] = "2 daemons have recently crashed"
    assert said(rows[::2], ceph()).startswith("PASS ceph-crash         crashes of Ceph: 2 before that")
    assert said(rows[::2], fewer).startswith("PASS ceph-crash ")
    for health in (ceph(), fewer):
        assert said(rows, health).startswith(
            "WARN ceph-crash         crashes of Ceph: Ceph says RECENT_CRASH (10 daemons have recently crashed); ")
    (tmp_path / "crash-dumps.txt").unlink()
    assert said(rows[::2], ceph()) == \
        "WARN ceph-crash         crashes of Ceph: none of 3 nodes was asked for its crash dumps"


def booted_facts(boot="new", ready="True", started="2026-12-24T01:05:00Z"):
    node = {"metadata": {"name": "b"}, "status": {
        "nodeInfo": {"bootID": boot}, "conditions": [{"type": "Ready", "status": ready}]}}
    pod = {"spec": {"nodeName": "b"}, "status": {"containerStatuses": [
        {"state": {"running": {"startedAt": started}}}, {"state": {"terminated": {}}}]}}
    return [node], [pod]


@pytest.mark.parametrize("facts,want", [
    (booted_facts(), ""),
    # all Ready, as the API remembers it from before the shutdown
    (booted_facts(boot="old"), "has not reported since the start"),
    (booted_facts(started="2026-12-01T01:00:00Z"), "1 pods still as before"),
    (booted_facts(ready="Unknown"), "not Ready"),
    (([], []), "not in the cluster"),
])
def test_what_the_api_remembers_is_no_proof_that_a_cluster_runs(facts, want):
    since = int(GOLDEN.seconds("2026-12-24T01:00:00Z"))
    waits = "; ".join(GOLDEN.boot_waits({"b": ("new", since)}, *facts))
    assert (want in waits) if want else waits == ""


# ---------------------------------------------------------------------------
# Rook after the hop, and the cordons during it
# ---------------------------------------------------------------------------
# Rook's operator in run 52022811826, as CRI-O writes it, with its lines that come all the time.
ROOK_SAID = "".join("2026-12-26T%s.1+00:00 stderr F 2026-12-26 %s.441214 %s\n" % (at, at, text) for at, text in (
    ("23:33:17", "I | cluster-controller: [rook-ceph/rook-ceph] reconciling ceph cluster"),
    ("23:45:33", 'W | op-mon: mon "a" not found in quorum, waiting for timeout (599 seconds left) before failover'),
    ("23:50:58", "I | op-osd: OSD 1 is not ok-to-stop. will try updating it again later"),
    ("23:50:59", "I | op-osd: 2 of the 3 storage nodes are valid"),
    ("23:51:00", 'W | op-osd: [rook-ceph] not updating OSD 1 on node "kube-worker-w60c1". node no longer exists in the storage spec. '
                 "if the user wishes to remove OSDs from the node, they must do so manually."),
    ("23:51:01", "I | op-osd: OSD 0 is not ok-to-stop. will try updating it again later"),
    ("23:51:02", "E | disruption: failed to get OSD status: failed to get osd.1 metadata"),
    ("23:59:20", "I | cluster-controller: [rook-ceph] done reconciling ceph cluster")))


def rook(phase="Ready", *cordoned, waits=None):
    """What lab-look.sh gives of the API server. WAITS: what the ClusterUpgrade says."""
    return {"cordoned": list(cordoned), "upgrade": waits and {"reason": "Progressing", "message": waits, "nodes": []}, "clusters": [{
        "name": "rook-ceph/rook-ceph", "phase": phase, "versions": None,
        "message": "Configuring Ceph Mons" if phase == "Progressing" else "Cluster created successfully"}]}


EARLY = datetime.datetime(2026, 12, 26, 23, 0, tzinfo=datetime.timezone.utc)


@pytest.mark.parametrize("name,since,want", [
    ("rook-ceph-osd-1", EARLY, 'Rook said at 23:51:00: op-osd: [rook-ceph] not updating OSD 1 on node "kube-worker-w60c1". node no longer'),
    ("rook-ceph-osd-0", EARLY, "Rook said at 23:51:01: op-osd: OSD 0 is not ok-to-stop"),
    ("rook-ceph-mon-a", EARLY, 'Rook said at 23:45:33: op-mon: mon "a" not found in quorum'),
    # no word on it: the last warning, which may hold up every daemon, and not as if it were of this one
    ("rook-ceph-osd-11", EARLY, "Rook said nothing of it, and last at 23:51:00: op-osd: [rook-ceph] not updating OSD 1"),
    ("rook-ceph-exporter-w", EARLY, "Rook said nothing of it, and last at 23:51:00: op-osd: [rook-ceph] not updating OSD 1"),
    # before the hop
    ("rook-ceph-osd-1", EARLY + datetime.timedelta(hours=1), "Rook says nothing of it since it began again"),
])
def test_the_reason_is_what_rook_said_last_of_that_daemon(name, since, want):
    # two nodes: the operator moved, and each keeps its own part
    first, second = ROOK_SAID.splitlines()[:4], ROOK_SAID.splitlines()[4:]
    said = "\n".join(["## worker1", *second, "## worker2", *first])
    assert WORKLOADS.said_of(name, WORKLOADS.rook_lines(said, since)).startswith(want)


def test_what_rook_said_before_it_began_again_is_no_reason():
    """As in run 52039853038: in a round during a drain Rook left an OSD out, and a later one moved it."""
    later = [("23:59:21", "I | cluster-controller: [rook-ceph/rook-ceph] reconciling ceph cluster")]
    for words, want in (([], "Rook says nothing of it since it began again"),
                        ([("23:59:30", "I | ceph-spec: not applying network settings")], "Rook says nothing of it since it began again"),
                        ([("23:59:40", 'E | op-mon: failed to check mon "a" health')], "Rook said nothing of it, and last at 23:59:40: op-mon: ")):
        again = "".join("2026-12-26 %s.000001 %s\n" % one for one in later + words)
        assert WORKLOADS.said_of("rook-ceph-osd-1", WORKLOADS.rook_lines(ROOK_SAID + again, EARLY)).startswith(want)


def test_a_word_on_osd_10_is_not_one_on_osd_1():
    spoken = WORKLOADS.rook_lines(ROOK_SAID.replace("OSD 0 is", "OSD 10 is"), EARLY)
    assert WORKLOADS.said_of("rook-ceph-osd-1", spoken).startswith("Rook said at 23:51:00: ")
    assert WORKLOADS.said_of("rook-ceph-osd-10", spoken).startswith("Rook said at 23:51:01: ")


@pytest.mark.parametrize("said", ["## control\nnot read\n## worker1\nnot read\n", "## control\n", None])
def test_a_log_of_rook_that_nobody_read_is_not_a_rook_that_said_nothing(tmp_path, capsys, said):
    old = daemons(version="20.2.4-0")
    for name, facts in (("cephcluster", {"status": {"version": {"version": "20.2.5-0"}}}), ("daemons", old), ("releasemanifest", RELEASE)):
        (tmp_path / (name + ".json")).write_text(json.dumps(facts))
    if said:
        (tmp_path / "rook-said.txt").write_text(said)
    assert WORKLOADS.main(["ceph-rollout", str(tmp_path), "--after", "1200", "--late", "--since", SINCE]) == NEVER
    text = capsys.readouterr().out
    assert text.count("; Rook's log could not be read") == 1 and "says nothing" not in text, text


def cordons(*looks, every=10):
    """The judge on LOOKS, one every EVERY seconds, the last one now."""
    rows = [{"at": at(every * (len(looks) - 1 - i))[:19] + "Z", "rook": one} for i, one in enumerate(looks)]
    return WORKLOADS.judge_cordons(rows, NOW - datetime.timedelta(seconds=every * len(looks)), NOW)


BUSY = rook("Progressing")


def test_a_node_that_is_cordoned_while_rook_works_is_told_with_the_phase_and_the_time():
    level, text = cordons(rook(), BUSY, rook("Progressing", "w"), rook("Progressing", "w"), rook("Progressing", "w"), rook("Ready", "w"), rook())
    assert level == "WARN" and text == (
        "cordoned while Rook was at work: w from %s, for 20 to 40 s (rook-ceph/rook-ceph Progressing: Configuring Ceph Mons)"
        % WORKLOADS.clock(WORKLOADS.when(at(40)))), text


@pytest.mark.parametrize("looks", [
    [rook(), rook("Ready", "w"), rook("Ready", "w"), rook()],                               # Rook had nothing to do
    [BUSY, BUSY, rook(), rook("Ready", "w"), rook()],                                       # it was done before
])
def test_a_cordon_beside_the_work_of_rook_is_good(looks):
    level, text = cordons(*looks)
    assert (level, text) == ("PASS", "no node was cordoned while Rook was at work, in %d looks" % len(looks))


def test_work_that_the_drain_itself_began_is_told_and_is_no_warning():
    """The drain moves Rook's operator, which looks at everything once when it starts."""
    level, text = cordons(rook(), rook("Ready", "w"), rook("Progressing", "w"), rook("Progressing", "w"), BUSY, rook())
    assert level == "PASS" and re.match(r"Rook was not at work when a node was cordoned, in 6 looks; "
                                        r"it began after the cordon: w from .*, for 10 to 30 s \(", text), text


def test_each_node_and_each_cordon_is_judged_alone():
    level, text = cordons(rook("Ready", "b"), rook("Progressing", "b"), BUSY, rook("Progressing", "w"), BUSY, rook("Progressing", "b"), BUSY)
    assert level == "WARN" and text.count("cordoned while Rook was at work: ") == 2 and text.count("Rook began after the cordon: b") == 1, text


@pytest.mark.parametrize("before", [[], [rook()], [rook(), None, None], [BUSY, None, None]])
def test_a_cordon_and_work_that_one_look_found_together_has_no_order(before):
    """Also when Rook was at work in an older look: it can have been done and begun again since."""
    level, text = cordons(*before, rook("Progressing", "w"), rook())
    assert level == "WARN" and "and nobody saw which came first" in text, text
    assert ("2 of 5 looks had no answer" in text) is (None in before), text


WAITS = "v2.8.3: waiting for Rook to replace rook-ceph-mon-b and 2 more: until 10 minutes after the last Ceph daemon it replaced"


def test_a_cordon_after_a_wait_for_rook_says_how_long_it_was():
    """So a wait that came to its end is told from one that was not there."""
    wait, last = rook("Progressing", waits=WAITS), rook("Progressing", waits=WAITS.replace("-b and 2 more", "-c"))
    both = rook("Progressing", "w", waits="v2.8.3: draining w")
    level, text = cordons(rook("Progressing", "b", waits=WAITS), BUSY, wait, None, last, both, rook("Ready"))
    assert level == "WARN" and re.search(
        r"\), after the operator had waited for Rook for 20 to 40 s, and said at \d\d:\d\d:\d\d: "
        r"v2.8.3: waiting for Rook to replace rook-ceph-mon-c: until", text), text
    assert text.count("after the operator had waited") == 1 and "at %s: v2.8.3" % WORKLOADS.clock(WORKLOADS.when(at(20))) in text, text


@pytest.mark.parametrize("what", ["to replace rook-ceph-osd-1", "to finish its work on Ceph"])
def test_both_waits_for_rook_are_known(what):
    wait = rook("Progressing", waits="v2.8.3: waiting for Rook %s: until 10 minutes after the last Ceph daemon it replaced" % what)
    assert "said at %s: v2.8.3: waiting for Rook %s: until" % (WORKLOADS.clock(WORKLOADS.when(at(10))), what) \
        in cordons(BUSY, wait, rook("Progressing", "w"))[1]


# the last is a finding of the readiness check, of a CephCluster without a phase
@pytest.mark.parametrize("says", [None, "", "v2.8.3: waiting for pod n/p on b to be Ready, for 5 minutes at most",
                                  "v2.8.3: waiting for Rook to report its state"])
def test_an_operator_that_says_nothing_of_a_wait_for_rook_changes_nothing(says):
    assert cordons(*[dict(one, upgrade={"reason": "Progressing", "message": says, "nodes": []}) for one in (BUSY, BUSY, rook("Progressing", "w"), BUSY)]) \
        == cordons(*[{key: one[key] for key in ("cordoned", "clusters")} for one in (BUSY, BUSY, rook("Progressing", "w"), BUSY)])


def test_a_look_without_an_answer_ends_no_cordon_and_is_told():
    level, text = cordons(BUSY, rook("Progressing", "w"), None, None, rook("Progressing", "w"), rook())
    assert level == "WARN" and text.count(" w from ") == 1 and "for 30 to 50 s" in text and "2 of 6 looks had no answer" in text, text


def test_a_look_without_an_answer_is_no_time_that_somebody_saw():
    """One look with the wait, and one with the cordon while Rook was at work; the others say nothing."""
    level, text = cordons(BUSY, rook("Progressing", waits=WAITS), None, None, None, rook("Progressing", "w"), None, None, rook())
    assert level == "WARN" and "had waited for Rook for 0 to 50 s" in text, text
    level, text = cordons(BUSY, rook("Progressing", "w"), None, None, rook())
    assert level == "WARN" and re.search(r"w from \S+, for 0 to 40 s \(", text), text


def test_an_api_server_that_never_answered_is_not_a_good_hop():
    level, text = cordons(None, None, None)
    assert level == "WARN" and text.startswith("nobody knows whether"), text


@pytest.mark.parametrize("rows", [
    [], [{"at": at(0)[:19] + "Z"}],                                                         # no Ceph
    [{"at": at(0)[:19] + "Z", "rook": {"cordoned": ["w"], "clusters": []}}],
    [{"at": at(0)[:19] + "Z", "rook": {"cordoned": ["w"], "clusters": [{"name": "c", "phase": None, "message": None}]}}],
])
def test_without_a_phase_there_is_no_line(tmp_path, capsys, rows):
    (tmp_path / "samples.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    assert WORKLOADS.main(["ceph-cordon", str(tmp_path), "--since", at(60)]) == 0
    assert capsys.readouterr().out == ""


# ---------------------------------------------------------------------------
# The scenario, on the stand-ins
# ---------------------------------------------------------------------------
# In front of test_lab_cluster.py's: what the workloads and golden disks ask.
SSH = r"""#!/bin/bash
# The scripts' own sleep takes no time here, and the looks of lab-sampler.sh do: on a slow
# machine a whole hop would fit between two of them. So a question about the guest has its answer
# when a round of the sampler has begun and ended since the last of these events. After two
# minutes without one, or with $C/nobody-looks, nobody waits: the scripts must say what is missing.
a_round_begins() {
    [ ! -e "$C/round" ] || mv -f "$C/round" "$C/round-before"      # that one has ended
    touch "$C/round"
}
looked_at() {
    local event
    for event in "$CLUSTER_DIR/"{sample-workloads,watched-since} "$C/"{hopped,synced}; do
        [ ! -e "$event" ] || [ "$C/round-before" -nt "$event" ] || return 1
    done
}
wait_for_the_sampler() {
    local try=0
    [ -e "$CLUSTER_DIR/sample-workloads" ] || return 0
    until looked_at || [ -e "$C/nobody-looks" ]; do
        try=$((try + 1))
        [ "$try" -lt 2400 ] || touch "$C/nobody-looks"
        command sleep 0.05
    done
}
case "$*" in
true) [ ! -e "$C/golden-broken" ] ;;
*boot_id*btime* | *btime*) case "$SSH_HOST" in *.11) n=b ;; *.21) n=w ;; *) n=x ;; esac; echo "$n boot-now 1000" ;;
*boot_id*)      # the boot that a hop is counted from
    if [ ! -e "$C/hopped" ] && grep -q "^qemu " "$C/calls"; then echo "boot-cold-${SSH_HOST##*.}"
    else exec "$(dirname "$0")/vm-ssh.real" "$@"; fi ;;
*"systemctl poweroff"*)
    echo "ssh $SSH_HOST $*" >>"$C/calls"
    touch "$C/off-$SSH_HOST"; exit 255 ;;
*"date -u"*) echo 2026-12-24T01:00:00Z ;;
*"patch clusterconfig"*) echo "ssh $SSH_HOST $*" >>"$C/calls" ;;
*"scale deployment rook-ceph-osd-0"*) touch "$C/osd-down" ;;
*"sudo sh -s collect"*) cat >/dev/null; [ "$SSH_HOST" = "${SSH_HOST%.21}" ] || exit 255; echo "log of $SSH_HOST" ;;
*rook-ceph-operator-*)      # what Rook's operator said on this node, by the real command
    [ -e "$C/rook-log-$SSH_HOST" ] || exit 255
    command=${*//\/var\/log\/k4all-lab-ceph\/rook-ceph-operator-\*.log/$C/rook-log-$SSH_HOST}
    exec bash -c "${command#sudo }" ;;
*"sudo sh -s"*)     # lab-look.sh
    script=$(cat)
    case "$SSH_HOST" in
    *.11) echo "rook $(cat "$C/$([ -e "$C/hopped" ] && echo rook-after || echo rook)")"
        echo "ceph " ;;       # no mon of a quorum
    *.21) [[ $script != *lab-look.sh* ]] || a_round_begins
        cat "$C/console"; echo "ceph $(cat "$C/$([ -e "$C/hopped" ] && echo look-after || echo look)")" ;;
    esac ;;
*"get cephcluster"*) [ -e "$C/osd-down" ] && cat "$C/ceph-warn" || cat "$C/ceph" ;;
*"get deployments -l rook_cluster"*) echo "look at the daemons" >>"$C/calls"; cat "$C/daemons" ;;
*"get deployments"*) cat "$C/osds" ;;
*"get releasemanifest"*) cat "$C/release" ;;
*"get kubevirt"*) [ -e "$C/hopped" ] && cat "$C/kubevirt-after" || cat "$C/kubevirt" ;;
*"get cdi"*) cat "$C/cdi" ;;
*"get vmim"*) cat "$C/vmims" ;;
*"-n k4all-lab-guest get pods "*) cat "$C/guest-pods" ;;
*"get vmi "*)
    wait_for_the_sampler
    # KubeVirt's own update saves a guest that can migrate, before its node's drain
    stays() { grep -q '^  accessModes: \["ReadWriteOnce"\]' "$C/applied"; }
    if stays && [ -e "$C/hopped" ]; then cat "$C/vmis-lost"
    elif stays; then cat "$C/vmis-stays"
    else cat "$C/vmis"; fi ;;
*"get nodes -o json"*) "$(dirname "$0")/vm-ssh.real" "$@" | sed 's/"status": {"conditions"/"status": {"nodeInfo": {"bootID": "boot-now"}, "conditions"/g' ;;
*"get pods -A -o json"*) echo '{"items": [{"metadata": {"namespace": "n", "name": "p"}, "spec": {"nodeName": "b"}, "status": {"phase": "Running", "containerStatuses": [{"ready": true, "state": {"running": {"startedAt": "2026-12-24T01:00:00Z"}}}]}}]}' ;;
*) exec "$(dirname "$0")/vm-ssh.real" "$@" ;;
esac
"""
TOOLS = {
    "gh": 'cat "$C/assets"\n',
    # create ... -b FROM TO, create ... TO SIZE, convert ... FROM TO
    "qemu-img": 'echo "qemu-img $*" >>"$C/calls"\nfor a; do case "$a" in "$C"/*work*.qcow2|*golden-new*) t=$a ;; esac; done\n'
                'echo disk >"$t"\n',
    "qemu-system-x86_64": 'echo "qemu $*" >>"$C/calls"\n[ ! -e "$C/golden-broken" ] || exit 1\n'
                          'echo $$ >>"$C/vms"\nexec sleep 600\n',
}


def fresh_console(**changes):
    """The guest speaks until long after the test."""
    return console(times=range(300, -10800, -10), **changes)


def in_the_hop(*moved):
    """Migrations of the guest, all after the start of the test."""
    return {"items": json.loads(json.dumps(moved).replace("2026-", "2099-"))}


def daemons(rook="v1.21.4", version="20.2.5-0"):
    return {"items": [{"metadata": {"name": name, "labels": {"ceph-version": version, "rook-version": rook}},
                       "status": {"availableReplicas": 1}} for name in ("mon-a", "osd-0", "osd-1", "osd-2")]}


RELEASE = {"spec": {"components": {"rook-ceph": {"version": "1.21.4", "image": "quay.io/ceph/ceph:v20.2.5"}}},
           "status": {"components": {"rook-ceph": {"state": "Installed"}}}}


def rook_is_late(world, looks, ssh="vm-ssh.sh"):
    """As in run 51751438438: the hop has ended, and Rook still has an OSD of the old Ceph.
    It moves that one when somebody has looked at the daemons LOOKS times (0: never), and
    until then the node checks find a pod Pending."""
    (world / "daemons-old").write_text(json.dumps(daemons(version="20.2.4-0")))
    ssh = world / "tests" / "vm" / ssh
    text = ssh.read_text()
    assert text.count('cat "$C/daemons" ;;') == 1
    ssh.write_text(text.replace('cat "$C/daemons" ;;', """
    [ "$(grep -c "^look at the daemons" "$C/calls")" != %d ] || touch "$C/moved"
    if [ -e "$C/moved" ]; then cat "$C/daemons"; else cat "$C/daemons-old"; fi ;;""" % looks))
    after = world / "tests" / "vm" / "after-install.sh"
    after.write_text(after.read_text().replace(
        'if [ -e "$C/red-$SSH_HOST" ]', 'if [ ! -e "$C/moved" ]'))


def ceph_is_late(world, healthy):
    """After rook_is_late: once the last daemon has moved, Ceph is healthy only while HEALTHY,
    a condition in bash, is true. Rook's first answer then is its look from before."""
    hour = "2026-12-24T02:00:"
    for name, facts in (("ceph-ok", ceph(checked=hour + "30Z")),
                        ("ceph-sick", ceph("HEALTH_WARN", ["OSD_DOWN"], checked=hour + "30Z"))):
        (world / name).write_text(json.dumps(facts))
    ssh = world / "tests" / "vm" / "vm-ssh.sh"
    text = ssh.read_text()
    for old, new in (
            ('*"date -u"*) ', '*"date -u"*) [ ! -e "$C/moved" ] || { echo %s00Z; exit; }; ' % hour),
            ('*"get cephcluster"*) ', """*"get cephcluster"*)
    if [ -e "$C/moved" ] && [ ! -e "$C/osd-down" ]; then
        echo "one look at Ceph" >>"$C/calls"
        if [ "$(grep -c "^one look at Ceph" "$C/calls")" = 1 ]; then cat "$C/ceph"
        elif %s; then touch "$C/healthy"; cat "$C/ceph-ok"
        else cat "$C/ceph-sick"; fi
        exit
    fi
    """ % healthy)):
        assert text.count(old) == 1
        text = text.replace(old, new)
    ssh.write_text(text)


@pytest.fixture
def world(lab, monkeypatch):  # noqa: F811
    ssh = lab / "tests" / "vm" / "vm-ssh.sh"
    ssh.rename(ssh.with_name("vm-ssh.real"))
    ssh.write_text(SSH)
    ssh.chmod(0o755)
    operator = lab / "operator"
    operator.write_text(operator.read_text().replace('names = ["b", "w"]', 'names = ["b", "w", "x"]'))
    for name, text in TOOLS.items():
        (lab / "bin" / name).write_text("#!/bin/bash\n" + text)
        (lab / "bin" / name).chmod(0o755)
    monkeypatch.setenv("PATH", "%s:%s" % (lab / "bin", os.environ["PATH"]))
    monkeypatch.setenv("GH_TOKEN", "t")
    monkeypatch.setenv("LAB_GOLDEN", str(lab / "golden"))
    monkeypatch.setenv("LAB_GOLDEN_DEVICE", str(lab / "no-device"))
    for name, facts in (("ceph", rolled()),
                        ("daemons", daemons()), ("release", RELEASE), ("ceph-warn", ceph("HEALTH_WARN", ["OSD_DOWN"])), ("osds", osds()),
                        ("vmis", {"items": [vmi()]}), ("vmis-lost", {"items": [vmi(phase="Succeeded")]}),
                        ("vmis-stays", {"items": [vmi(migrates="False")]}),
                        ("vmims", in_the_hop(vmim())), ("guest-pods", {"items": []}), ("kubevirt", rollout("v1.9.1")),
                        ("kubevirt-after", rollout("v1.10.0")), ("cdi", rollout("v1.67.0", "CDI")),
                        ("rook", rook()), ("rook-after", rook())):
        (lab / name).write_text(json.dumps(facts))
    (lab / "console").write_text(fresh_console())
    (lab / "look").write_text(json.dumps(look()))
    reboot = json.loads(json.dumps(REBOOT))
    del reboot["health"]["checks"]["RECENT_CRASH"]      # no hop of the lab had one
    (lab / "look-after").write_text(json.dumps(reboot))
    (lab / "assets").write_text(ASSETS)
    return lab


def ceph_hop(world, **env):
    env = dict({"LAB_WORKLOADS": "ceph-vm", "SETUP_TIMEOUT": "20", "GUEST_TIMEOUT": "20",
                "READINESS_TIMEOUT": "20",
                "CEPH_TIMEOUT": "2", "ROLLOUT_TIMEOUT": "2", "FAULT_SETTLE": "0"}, **env)
    return hop(world, "lab-3node", **env)


def cluster_checks(got):
    return {c["name"]: c["result"] for c in got["checks"] if c["node"] == "cluster"}


def test_a_hop_with_ceph_and_a_guest(world):
    proc = ceph_hop(world)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    got = result(world)
    assert (got["passed"], got["workloads"]) == (True, "ceph-vm")
    assert {"guest-before": "PASS", "ceph": "PASS", "guest": "PASS"}.items() <= cluster_checks(got).items()
    assert {"ceph-hop": "PASS", "ceph-crash": "PASS", "kubevirt": "PASS", "memory": "PASS",
            "old-image": "PASS", "old-image-avc": "PASS"}.items() <= cluster_checks(got).items()
    [seen] = [c["text"] for c in got["checks"] if c["name"] == "ceph-hop"]
    assert "never less than 2 mons and 2 OSDs of 3" in seen and "MON_DOWN" in seen
    assert got["least_memory_mb"] > 0
    assert got["migrations"] == [{"by": "drain", "seconds": 42}]
    assert isinstance(got["workloads_seconds"], int) and got["boot_seconds"] is None
    assert got["golden"]["used"] is False and "there are no golden disks of " + SET in got["golden"]["reason"]
    assert [c["text"] for c in got["checks"] if c["name"] == "ceph-crash"] == ["crashes of Ceph: none, on 3 nodes"]
    # each node has a blank disk for Ceph, and k4all sets both up
    assert len([c for c in calls(world, "qemu-img") if c.endswith("data.qcow2 30G")]) == 3
    [patch] = [c for c in calls(world, "ssh") if "patch clusterconfig" in c]
    assert json.loads(patch.split("-p '")[1].rstrip("'"))["spec"]["features"] == {
        "rook": {"enabled": True}, "virt": {"enabled": True, "emulation": "true"}}
    _, claim, guest = yaml.safe_load_all((world / "applied").read_text())
    # two nodes open the volume at once in a migration
    assert claim["spec"]["accessModes"] == ["ReadWriteMany"]
    guest = guest["spec"]
    assert guest["runStrategy"] == "Always"
    assert list(guest["template"]["spec"]["affinity"]["nodeAffinity"]) == ["preferredDuringSchedulingIgnoredDuringExecution"]
    assert guest["template"]["spec"]["evictionStrategy"] == "LiveMigrate"
    assert alive(world) == []
    # the logs of the mons and MDS, of each node that answers
    logs = world / "out" / "evidence" / "cluster" / "ceph-logs"
    assert sum(gzip.open(path).read().startswith(b"log of ") for path in logs.iterdir()) == 2
    assert "not all of its Ceph logs" in proc.stdout


def ceph_crashes(world, health=False):
    """A daemon crashed on the second node after the guest was ready, by the clock of this
    machine, and the third one cannot be asked. HEALTH: Ceph knows it already."""
    ssh = world / "tests" / "vm" / "vm-ssh.sh"
    ssh.write_text(ssh.read_text().replace('case "$*" in\n', """case "$*" in
*"find /var/lib/rook/rook-ceph "*/crash/*) case "$SSH_HOST" in *.11) ;; *.21) echo %s ;; *) exit 255 ;; esac ;;
""" % (DUMP % LATEST_ONE), 1))
    if health:
        facts = json.loads((world / "ceph").read_text())
        facts["status"]["ceph"].update(ceph("HEALTH_WARN", ["RECENT_CRASH"])["status"]["ceph"])
        (world / "ceph").write_text(json.dumps(facts))


@pytest.mark.parametrize("health", [False, True])
def test_a_hop_tells_a_crash_of_ceph(world, health):
    ceph_crashes(world, health)
    proc = ceph_hop(world)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    [row] = [c for c in result(world)["checks"] if c["name"] == "ceph-crash"]
    assert (row["node"], row["result"]) == ("cluster", "WARN")
    assert "1 since the guest was ready: worker1 at 2099-12-24T01:20:03Z" in row["text"], row
    assert "the crash dumps on worker2 could not be read" in row["text"]
    assert ("Ceph says RECENT_CRASH (why)" in row["text"]) is health
    # and what the operator would let go is still what `ceph` says
    assert cluster_checks(result(world))["ceph"] == ("WARN" if health else "PASS")


@pytest.mark.parametrize("name, guest", [("refused", "PASS"), ("another", "WARN")])
def test_a_hop_asks_whether_a_node_refused_the_migration_that_failed(world, name, guest):
    def launcher(name, **status):
        return {"metadata": {"namespace": "k4all-lab-guest", "name": name, "labels": {
            "kubevirt.io": "virt-launcher", "kubevirt.io/created-by": "u1",
            "kubevirt.io/migrationJobUID": "refused"}}, "status": status}
    (world / "vmims").write_text(json.dumps(in_the_hop(vmim(phase="Failed", uid=name), vmim())))
    (world / "guest-pods").write_text(json.dumps({"items": [
        launcher("a", phase="Failed", reason="UnexpectedAdmissionError"),
        launcher("b", phase="Running", containerStatuses=[{"ready": True}])]}))
    proc = ceph_hop(world)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert cluster_checks(result(world))["guest"] == guest


def test_a_blocked_drain_is_one_line_of_a_hop_with_ceph_and_a_guest(world):
    (world / "sequential").touch()
    proc = ceph_hop(world)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    got = result(world)
    [row] = [c for c in got["checks"] if c["name"] == "drain-blocked"]
    assert row["result"] == "PASS" and "DrainBlocked: b: EvictionRefused x/two" in row["text"]
    assert {"ceph-hop": "PASS", "kubevirt": "PASS", "guest": "PASS", "memory": "PASS"}.items() \
        <= cluster_checks(got).items()


@pytest.mark.parametrize("fault,red,want", [
    ("ceph-unhealthy", "ceph", "HEALTH_WARN: OSD_DOWN"),
    ("lost-vmi", "guest", "the guest is lost"),
    ("old-image", "old-image", "worker2: nmstate (handler-x) was not Ready for "),
])
def test_an_unhealthy_ceph_and_a_lost_guest_are_red_after_the_hop(world, fault, red, want):
    proc = ceph_hop(world, LAB_FAULT=fault)
    assert proc.returncode == 1
    got = result(world)
    [failure] = got["failures"]
    assert failure.startswith("cluster: FAIL %s " % red) and want in failure
    assert got["hop_seconds"] is not None
    # everything else was still checked
    assert {"hop": "PASS", "readiness-after": "PASS", "pdb": "PASS",
            "ceph-settled": "PASS"}.items() <= cluster_checks(got).items()
    # exactly one line is red, and the same Ceph was healthy before its OSD stopped
    lines = [(c["name"], c["result"]) for c in got["checks"] if c["node"] == "cluster"]
    assert [line for line in lines if line[1] == "FAIL"] == [(red, "FAIL")]
    if fault == "ceph-unhealthy":
        assert ("ceph", "PASS") in lines and lines[-4:] == [
            ("ceph", "FAIL"), ("old-image", "PASS"), ("old-image-avc", "PASS"), ("memory", "PASS")]
    elif fault == "old-image":
        # the guest can migrate, and to every node but the broken one
        _, _, guest = yaml.safe_load_all((world / "applied").read_text())
        guest = guest["spec"]["template"]["spec"]
        required = guest["affinity"]["nodeAffinity"].pop("requiredDuringSchedulingIgnoredDuringExecution")
        assert required == {"nodeSelectorTerms": [{"matchExpressions": [
            {"key": "kubernetes.io/hostname", "operator": "NotIn", "values": ["kube-" + WORKER2]}]}]}
        assert guest["evictionStrategy"] == "LiveMigrate" and len(guest["affinity"]["nodeAffinity"]) == 1
        [broken] = [c for c in calls(world, "ssh") if "k4all-lab-fault" in c]
        assert broken.startswith(WORKER2 + " sudo sh -c ")
    else:
        # KubeVirt moves no guest that cannot migrate, the operator lets None go, and
        # nothing starts it again
        _, claim, guest = yaml.safe_load_all((world / "applied").read_text())
        assert claim["spec"]["accessModes"] == ["ReadWriteOnce"]
        assert guest["spec"]["runStrategy"] == "Once"
        assert guest["spec"]["template"]["spec"]["evictionStrategy"] == "None"


def test_the_worker_that_hops_last_is_the_one_whose_old_image_is_broken(world):
    # the operator goes by the names of the nodes, which are random: worker1 may be the last.
    # The other one may have too little time to be surely red
    (world / ("hostname-" + WORKER1)).write_text("kube-z\n")
    assert ceph_hop(world, LAB_FAULT="old-image").returncode == 1
    [broken] = [c for c in calls(world, "ssh") if "k4all-lab-fault" in c]
    assert broken.startswith(WORKER1 + " ")
    assert "values: ['kube-z']" in (world / "applied").read_text()
    [failure] = result(world)["failures"]
    assert failure.startswith("cluster: FAIL old-image ") and "worker1: " in failure


def test_a_guest_that_outlives_the_fault_is_red(world):
    # run 51725294348: KubeVirt's update had moved it before its node's drain, and all was green
    ssh = world / "tests" / "vm" / "vm-ssh.sh"
    ssh.write_text(ssh.read_text().replace('cat "$C/vmis-lost"', 'cat "$C/vmis"'))
    proc = ceph_hop(world, LAB_FAULT="lost-vmi")
    assert proc.returncode == 1, proc.stdout
    got = result(world)
    assert cluster_checks(got)["guest"] == "PASS" and got["passed"] is False
    assert got["failures"] == ["the fault lost-vmi broke nothing: guest is not red"]


@pytest.mark.parametrize("name,text,red,want", [
    # Ceph is healthy again at the end, and was not all the time
    ("look-after", json.dumps(look("HEALTH_ERR", PG_DAMAGED="x")), "ceph-hop", "HEALTH_ERR (PG_DAMAGED)"),
    ("console-after", "bad", "guest", "did not read back from Ceph"),
])
def test_what_went_wrong_during_the_hop_only_is_red(world, name, text, red, want):
    if name == "console-after":
        ssh = world / "tests" / "vm" / "vm-ssh.sh"
        ssh.write_text(ssh.read_text().replace(
            'cat "$C/console"; echo', '[ ! -e "$C/hopped" ] && cat "$C/console" || cat "$C/console-after"; echo'))
        # one failed round, long before the last line
        text = fresh_console().replace("n=20 bad=0 disk=ok", "n=20 bad=1 disk=failed")
    (world / name).write_text(text)
    assert ceph_hop(world).returncode == 1
    [failure] = result(world)["failures"]
    assert failure.startswith("cluster: FAIL %s " % red) and want in failure


def test_the_node_checks_wait_until_rook_has_moved_every_daemon(world):
    rook_is_late(world, looks=3)
    proc = ceph_hop(world, ROLLOUT_TIMEOUT="20")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    checks = [c for c in result(world)["checks"] if c["node"] == "cluster"]
    names = [c["name"] for c in checks]
    # the last two come after this wait: they judge its time too
    assert [n for n in names if n.startswith("ceph")] == ["ceph-rollout", "ceph-settled", "ceph", "ceph-hop",
                                                              "ceph-cordon", "ceph-crash"]
    assert {c["result"] for c in checks} == {"PASS"}
    assert re.match(r"at most \d+ s after the lab saw the end of the hop every daemon",
                    checks[names.index("ceph-settled")]["text"])


def test_a_rook_that_never_finishes_ends_the_wait_and_hides_nothing(world):
    rook_is_late(world, looks=0)
    assert ceph_hop(world).returncode == 1
    got = result(world)
    assert [f.split(": ")[0] for f in got["failures"]] == ["control", "worker1", "worker2", "cluster"]
    assert all("FAIL pods" in f for f in got["failures"][:3]) and "FAIL ceph-rollout" in got["failures"][3]
    assert {"ceph-rollout": "FAIL", "ceph-settled": "WARN", "ceph": "PASS", "kubevirt": "PASS", "guest": "PASS",
            "ceph-hop": "PASS", "readiness-after": "PASS"}.items() <= cluster_checks(got).items()


def test_an_osd_that_rook_left_behind_is_red_with_the_reason_that_rook_gives(world):
    """Every node is good and Ceph is healthy: only this check knows it. The reason is in the
    log of the node where Rook's operator ran; one node does not answer."""
    left = daemons()
    left["items"][2]["metadata"].update(name="rook-ceph-osd-1", labels={"ceph-version": "20.2.4-0", "rook-version": "v1.21.4"})
    (world / "daemons").write_text(json.dumps(left))
    (world / ("rook-log-" + WORKER1)).write_text(ROOK_SAID.replace("2026-12-26", "2099-12-26"))
    (world / ("rook-log-" + CONTROL)).write_text("")
    proc = ceph_hop(world)
    assert proc.returncode == 1
    [failure] = result(world)["failures"]
    assert re.match(r"cluster: FAIL ceph-rollout +Rook is not done \d+ s after the end of the hop, and all must have Rook 1.21.4 "
                    r"and Ceph 20.2.5: rook-ceph-osd-1 has Ceph 20.2.4-0 \(Rook said at 23:51:00: op-osd: .* not updating OSD 1 "
                    r'on node "kube-worker-w60c1". node no longer exists in the storage spec', failure), failure
    # the seconds would make a new line of each look
    assert proc.stdout.count("waiting: ceph-rollout: ") == 1
    kept = (world / "out" / "evidence" / "cluster" / "rook-said.txt").read_text()
    assert kept.count("## ") == 3 and kept.count("not read") == 1 and "disruption" not in kept
    assert "] reconciling ceph cluster" in kept     # where its last round began


def test_a_ceph_that_counts_two_versions_is_waited_for(world):
    """The Deployments have the new version already, and one daemon still runs the old one."""
    ssh, facts = world / "tests" / "vm" / "vm-ssh.sh", json.loads((world / "ceph").read_text())
    facts["status"]["ceph"]["versions"] = {"overall": {"ceph version 20.2.4 (a) tentacle": 1, "ceph version 20.2.5 (b) tentacle": 9}}
    (world / "ceph-two").write_text(json.dumps(facts))
    text = ssh.read_text()
    old = '*"get cephcluster"*) '
    assert text.count(old) == 1
    ssh.write_text(text.replace(old, """*"get cephcluster"*)
    if [ -e "$C/hopped" ] && [ "$(grep -c "^look at the daemons" "$C/calls")" -lt 3 ]; then cat "$C/ceph-two"; exit; fi
    """))
    proc = ceph_hop(world, ROLLOUT_TIMEOUT="20")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "waiting: ceph-rollout: " in proc.stdout and "Ceph counts 1 with 20.2.4, 9 with 20.2.5" in proc.stdout


def test_the_time_of_rook_counts_from_the_end_of_the_hop(world):
    """What comes between the hop and the wait, as the look at a new CNI, is in it."""
    script = world / "tests" / "lab" / "lab-cluster-upgrade.sh"
    text, stamp = script.read_text(), 'date +%s >"$CLUSTER_DIR/ended"'
    assert text.count(stamp) == 1
    script.write_text(text.replace(stamp, 'echo $(($(date +%s) - 500)) >"$CLUSTER_DIR/ended"'))
    proc = ceph_hop(world)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    for name in ("ceph-rollout", "ceph-settled"):
        [said] = [c["text"] for c in result(world)["checks"] if c["name"] == name]
        assert 500 <= int(re.search(r"at most (\d+) s after", said).group(1)) < 560, said


def test_a_cordon_while_rook_is_at_work_is_told_and_is_red_for_nothing(world):
    (world / "rook-after").write_text(json.dumps(rook("Progressing", "w")))
    proc = ceph_hop(world)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    [said] = [c for c in result(world)["checks"] if c["name"] == "ceph-cordon"]
    assert said["result"] == "WARN" and "w from " in said["text"] and "Configuring Ceph Mons" in said["text"], said


def test_the_node_checks_wait_until_ceph_is_healthy_after_the_last_daemon(world):
    rook_is_late(world, looks=3)
    ceph_is_late(world, '[ "$(grep -c "^one look at Ceph" "$C/calls")" -gt 3 ]')
    after = world / "tests" / "vm" / "after-install.sh"
    after.write_text(after.read_text().replace('"$C/moved"', '"$C/healthy"'))
    proc = ceph_hop(world, ROLLOUT_TIMEOUT="20", CEPH_TIMEOUT="20")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert {"ceph-settled": "PASS", "ceph": "PASS"}.items() <= cluster_checks(result(world)).items()
    # what Rook saw before it moved the last daemon says nothing
    assert "waiting: ceph: Rook has not looked at Ceph since 2026-12-24T02:00:00Z" in proc.stdout


@pytest.mark.parametrize("healthy,settled,want", [
    # from the node checks on: Ceph has had its time, and gets no more
    ('[ -s "$C/jobs" ]', "WARN", r"HEALTH_WARN: OSD_DOWN .*, still so after 2 s, before the node checks$"),
    # until the node checks: ceph is looked at after them too
    ('[ ! -s "$C/jobs" ]', "PASS", r"HEALTH_WARN: OSD_DOWN \(\w+\)$"),
])
def test_a_ceph_that_is_not_healthy_in_time_is_red_before_and_after_the_node_checks(world, healthy, settled, want):
    rook_is_late(world, looks=3)
    ceph_is_late(world, healthy)
    assert ceph_hop(world, ROLLOUT_TIMEOUT="20").returncode == 1
    [failure] = result(world)["failures"]
    assert failure.startswith("cluster: FAIL ceph ") and re.search(want, failure), failure
    assert [(c["name"], c["result"]) for c in result(world)["checks"] if c["name"] in ("ceph-settled", "ceph")] == [
        ("ceph-settled", settled), ("ceph", "FAIL")]


def test_a_wait_that_is_cut_is_a_warning_and_no_reason_of_a_red_run(world):
    rook_is_late(world, looks=0)
    timeout = world / "bin" / "timeout"
    timeout.write_text(timeout.read_text().replace(
        "#!/bin/bash\n", '#!/bin/bash\n[ "$5" != settle ] || set -- -k 30 1 "${@:4}"\n'))
    assert ceph_hop(world, ROLLOUT_TIMEOUT="100000").returncode == 1
    got = result(world)
    assert [f.split(": ")[0] for f in got["failures"]] == ["control", "worker1", "worker2"]
    [row] = [c for c in got["checks"] if c["name"] == "ceph-settled"]
    assert row["result"] == "WARN" and "not done after 2700s" in row["text"]
    assert cluster_checks(got)["ceph"] == "PASS"


def test_a_hop_with_no_time_left_goes_without_the_wait_and_not_without_a_check(world):
    # 0 is no limit for `timeout`: only the wait, which has what the others left, sees it
    proc = ceph_hop(world, UP_TIMEOUT="0", WORKLOADS_TIMEOUT="0", GUEST_START_TIMEOUT="0", UPGRADE_TIMEOUT="0")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "settle: no time left" in proc.stdout and calls(world, "look") == []
    assert {"ceph-settled": "WARN", "ceph": "PASS", "ceph-hop": "PASS",
            "readiness-after": "PASS"}.items() <= cluster_checks(result(world)).items()


def test_a_late_ceph_of_an_earlier_run_in_the_same_directory_is_forgotten(world):
    (world / "out.work").mkdir()
    (world / "out.work" / "ceph-late").write_text("FAIL ceph               HEALTH_WARN: old\n")
    proc = ceph_hop(world)
    assert proc.returncode == 0 and cluster_checks(result(world))["ceph"] == "PASS", proc.stdout


def test_an_error_in_the_wait_does_not_end_a_hop_without_its_result(world):
    sed = world / "bin" / "sed"     # a full disk
    sed.write_text('#!/bin/bash\n[ "$2" != "/^settle: /d" ] || exit 4\nexec %s "$@"\n' % shutil.which("sed"))
    sed.chmod(0o755)
    ceph_hop(world, UP_TIMEOUT="0", WORKLOADS_TIMEOUT="0", GUEST_START_TIMEOUT="0", UPGRADE_TIMEOUT="0")
    assert {"ceph-settled": "WARN", "ceph": "PASS"}.items() <= cluster_checks(result(world)).items()


@pytest.mark.parametrize("broken,env,red", [
    ("hold", {}, "hop"), ("slow", {"HOP_TIMEOUT": "2"}, "hop"),
    ("blocker", {"LAB_FAULT": "stuck-pdb"}, "readiness-before")])
def test_a_hop_that_did_not_end_well_waits_for_no_daemon(world, broken, env, red):
    (world / broken).touch()
    rook_is_late(world, looks=0)
    assert ceph_hop(world, **env).returncode == 1
    [failure] = result(world)["failures"]
    assert failure.startswith("cluster: FAIL %s " % red)
    assert calls(world, "look") == [] and "ceph-settled" not in cluster_checks(result(world))


def test_a_kubevirt_that_does_not_finish_its_update_is_red_by_name(world):
    (world / "kubevirt-after").write_text(json.dumps(rollout(observed="v1.9.1", Progressing="True")))
    assert ceph_hop(world, KUBEVIRT_TIMEOUT="2").returncode == 1
    [failure] = result(world)["failures"]
    assert failure.startswith("cluster: FAIL kubevirt ") and "goes from v1.9.1 to v1.10.0" in failure


def held_console():
    """A guest that spoke all the time, and from NOW on the log has 60 s of each five minutes at
    once. The scripts look from the begin of the hop, and nobody knows how long after NOW that is."""
    times = [t - t % 300 if t < 0 and t % 300 < 70 else t for t in range(1500, -10800, -10)]
    return "".join("%s stdout F k4all-lab-guest boot=%s up=%d n=%d bad=0 disk=ok\n" % (at(t), BOOT, 10 * n, n)
                   for n, t in enumerate(times, 1))


@pytest.mark.parametrize("broken", ["", "crash"])
def test_a_hop_says_what_held_the_log_and_is_red_for_nothing_of_it(world, broken):
    (world / "console").write_text(held_console())
    if broken:                                          # and when the line itself cannot be made
        checks = world / "tests" / "lab" / "lab-workload-checks.py"
        checks.write_text(checks.read_text().replace("def cmd_guest_log(args):\n", "def cmd_guest_log(args):\n    1 / 0\n"))
    proc = ceph_hop(world)
    got = result(world)
    assert proc.returncode == 0 and got["passed"] and cluster_checks(got)["guest"] == "PASS", proc.stdout + proc.stderr
    rows = [c for c in got["checks"] if c["name"] == "guest-log"]
    assert [(c["node"], c["result"]) for c in rows] == ([] if broken else [("cluster", "WARN")]), rows
    assert broken or "nobody read" in rows[0]["text"]


@pytest.mark.parametrize("runs", [True, False])
def test_a_ceph_that_cannot_be_watched_ends_before_the_hop(world, runs):
    if runs:
        (world / "look").write_text("")
    else:
        (world / "tests" / "lab" / "lab-sampler.sh").write_text("#!/bin/bash\nexit 1\n")
        (world / "nobody-looks").touch()
    assert ceph_hop(world).returncode == 1
    got = result(world)
    assert "no mon answers the sampler" in got["failures"][0] and got["hop_seconds"] is None


def nobody_looks(world):
    """The sampler has ended when the watch over the hop or the sync begins: no look is in it."""
    for name, old, new in (
            ("lab-sampler.sh", "while :; do", 'while [ ! -e "$CLUSTER_DIR/last-look" ] || ! touch "$CLUSTER_DIR/no-more"; do'),
            ("lab-workloads.sh", '    date -u +%FT%TZ >"$CLUSTER_DIR/watched-since"', """
    touch "$CLUSTER_DIR/last-look"
    until [ -e "$CLUSTER_DIR/no-more" ]; do command sleep 0.05; done
    touch "$C/nobody-looks"
    command sleep 1     # the times of the looks are whole seconds
    date -u +%FT%TZ >"$CLUSTER_DIR/watched-since\"""")):
        script = world / "tests" / "lab" / name
        text = script.read_text()
        assert text.count(old) == 1
        script.write_text(text.replace(old, new))
    return world


def test_a_hop_that_nobody_watched_is_red(world):
    assert ceph_hop(nobody_looks(world)).returncode == 1
    got = result(world)
    assert cluster_checks(got)["guest-before"] == "PASS" and got["hop_seconds"] is not None
    assert "cluster: FAIL ceph-hop nobody saw Ceph during the hop" in [re.sub(" +", " ", said) for said in got["failures"]]


def test_a_sampler_that_does_not_run_is_red(lab):  # noqa: F811
    (lab / "tests" / "lab" / "lab-sampler.sh").write_text("#!/bin/bash\nexit 1\n")
    (lab / "no-samples").touch()
    assert hop(lab).returncode == 1
    got = result(lab)
    [failure] = got["failures"]
    assert failure.startswith("cluster: FAIL memory ") and got["least_memory_mb"] is None


# lab-look.sh's `timeout` without a clock, in $D: a machine that stands still for some seconds must
# not cut an answer that is only late. It writes its limit down. A tool that hangs is `stuck`, and
# is cut once Ceph has answered beside it. When that does not come, or nothing cuts it, it ends
# after a minute and says so.
LOOK_TOOLS = {
    "timeout": r"""#!/bin/bash
grace=0; [ "$1" != -k ] || { grace=$2; shift 2; }
echo "$(($1 + grace))" >>"$D/limits"; shift
"$@" &
while kill -0 $! 2>/dev/null; do
    if [ -e "$D/stuck-$!" ] && ceph-is-done; then kill $!; exit 124; fi
    sleep 0.05
done
wait $!
""",
    "stuck": r"""#!/bin/bash
touch "$D/stuck-$$"
for ((try = 0; try < 1200; try++)); do sleep 0.05; done
echo "$PPID" >>"$D/not-cut"
""",
    "ceph-is-done": r"""#!/bin/bash
[ -e "$D/answered" ] || { [ -e "$D/no-mon" ] && grep -qFe '--name ^mon$' "$D/asked"; }
"""}


def limits(directory):
    """In $D for lab-look.sh -> () -> the longest that a look with it could take, in seconds."""
    for name, text in LOOK_TOOLS.items():
        (directory / "bin" / name).write_text(text)
        (directory / "bin" / name).chmod(0o755)

    def longest():
        assert not (directory / "not-cut").exists(), "a tool that hangs has no limit, or the others wait for it"
        return max(int(limit) for limit in (directory / "limits").read_text().split())
    return longest


@pytest.mark.parametrize("hangs", [False, True])
def test_a_node_is_asked_for_the_console_and_its_mon(tmp_path, hangs):
    logs = tmp_path / "k4all-lab-guest_virt-launcher-guest-x_1" / "guest-console-log"
    logs.mkdir(parents=True)
    (logs / "0.log").write_text(console())
    (tmp_path / "bin").mkdir()
    crictl = tmp_path / "bin" / "crictl"
    crictl.write_text("#!/bin/bash\necho \"$*\" >>%s/asked\n"
                      "case $1 in ps) echo mon1 ;; exec) shift 2; [ \"$1\" != env ] || { %s shift 2; }; exec \"$@\" ;; esac\n"
                      % (tmp_path, 'exec stuck;' if hangs else ""))
    ceph_tool = tmp_path / "bin" / "ceph"
    ceph_tool.write_text("#!/bin/bash\necho \"$*\" >>%s/asked\n"
                         "case $1 in --admin-daemon) cat <<'X'\n%s\nX\nexit ;; esac\necho; cat <<'X'\n%s\nX\ntouch \"$D/answered\"\n"
                         % (tmp_path, json.dumps(mon_status("c", "bc"), indent=4), json.dumps(REBOOT)))
    (tmp_path / "ceph-mon.c.asok").touch()
    for tool in (crictl, ceph_tool):
        tool.chmod(0o755)
    with open(os.path.join(LAB, "lab-look.sh"), encoding="utf-8") as fh:
        script = fh.read().replace("/var/log/pods", str(tmp_path)).replace("/run/ceph", str(tmp_path))
    answers = tmp_path / "answers"
    answers.mkdir()
    longest = limits(tmp_path)
    env = dict(os.environ, ROOK_CEPH_MON_HOST="[v2:h:1],[v2:i:1]", D=str(tmp_path),
               PATH="%s:%s" % (tmp_path / "bin", os.environ["PATH"]))
    (answers / "n").write_text(subprocess.run(["sh", "-s"], input=script, text=True, check=True,
                                              capture_output=True, env=env).stdout)
    # the sampler gives a look 15 s, and what the mon's socket holds up is not lost
    assert longest() < 15
    assert hangs or "--admin-daemon %s/ceph-mon.c.asok mon_status" % tmp_path in (tmp_path / "asked").read_text()
    assert "-n mon. -k /etc/ceph/keyring-store/keyring -m [v2:h:1],[v2:i:1]" in (tmp_path / "asked").read_text()
    WORKLOADS.main(["sample", str(tmp_path), str(answers)])
    [row] = WORKLOADS.load_samples(str(tmp_path))
    assert row["ceph"]["mons"] == 2
    assert row["mons"] == ({} if hangs else {
        "c": {"map": 3, "state": "peon", "epoch": 34, "quorum": ["b", "c"], "node": "n"}})
    assert len(WORKLOADS.spoken((tmp_path / "console.log").read_text())) == 31


VERSIONS = {"ceph version 20.2.5 (a) tentacle (stable - RelWithDebInfo)": 1, "ceph version 20.2.6 (b) tentacle (stable - RelWithDebInfo)": 9}
API = {"kind": "List", "items": [
    {"kind": "Node", "metadata": {"name": "a"}, "spec": {}},
    {"kind": "Node", "metadata": {"name": "b"}, "spec": {"unschedulable": True}},
    {"kind": "CephCluster", "metadata": {"namespace": "rook-ceph", "name": "rook-ceph"}, "status": {
        "phase": "Progressing", "message": "Configuring Ceph Mons", "ceph": {"versions": {"overall": VERSIONS}}}},
    {"kind": "ClusterUpgrade", "metadata": {"name": "k4all"}, "status": {
        "nodes": [{"name": "a", "phase": "Done"}, {"name": "b", "phase": "Draining"}, {"name": "c", "phase": "Pending"}],
        "conditions": [{"type": "GraphAvailable", "reason": "Read", "message": "x"},
                       {"type": "Progressing", "status": "True", "reason": "Progressing", "message": "v2.8.3: waiting for \"Rook\""}]}}]}
STAT = "usage_usec 9000\nuser_usec 5000\nnr_periods %d\nnr_throttled %d\nthrottled_usec %d\nnr_bursts 0\n"


@pytest.fixture
def node(tmp_path):
    """A node of the control plane with the guest's container and a mon:
    () -> (the sample, what it was asked)."""
    scope = tmp_path / "cg" / "kubepods-burstable.slice" / "kubepods-burstable-pod1.slice" / "crio-abc123.scope"
    (scope / "container").mkdir(parents=True)
    # the limit is of the scope, or of what crun makes in it
    (scope / "cpu.stat").write_text(STAT % (0, 0, 0))
    (scope / "container" / "cpu.stat").write_text(STAT % (700, 650, 61000000))
    logs = tmp_path / "k4all-lab-guest_virt-launcher-guest-x_1" / "guest-console-log"
    logs.mkdir(parents=True)
    (logs / "0.log").write_text(console())
    (tmp_path / "bin").mkdir()
    crictl = tmp_path / "bin" / "crictl"
    crictl.write_text("#!/bin/bash\necho \"$*\" >>%s/asked\ncase \"$*\" in\n"
                      "*guest-console-log*) [ ! -e %s/hangs ] || exec stuck; echo abc123 ;;\n"
                      "ps*) [ -e %s/no-mon ] || echo mon1 ;;\n*mon_status*) echo '%s' ;;\n"
                      "*) echo '%s'; touch \"$D/answered\" ;; esac\n"
                      % (tmp_path, tmp_path, tmp_path, json.dumps(mon_status("c", "bc")), json.dumps(REBOOT)))
    kubectl = tmp_path / "bin" / "kubectl"
    kubectl.write_text("#!/bin/bash\necho \"kubectl $*\" >>%s/asked\n[ ! -e %s/api-hangs ] || exec stuck\n"
                       "[ ! -e %s/api-slow ] || for ((try = 0; try < 1200; try++)); do ! ceph-is-done || break; sleep 0.05; done\n"
                       "cat %s/api\necho \"API has answered\" >>%s/asked\n" % ((tmp_path,) * 5))
    (tmp_path / "api").write_text(json.dumps(API, indent=4))
    (tmp_path / "admin.conf").touch()
    for tool in (crictl, kubectl):
        tool.chmod(0o755)
    with open(os.path.join(LAB, "lab-look.sh"), encoding="utf-8") as fh:
        script = fh.read()
    for real, here in (("/var/log/pods", str(tmp_path)), ("/sys/fs/cgroup/kubepods.slice", str(tmp_path / "cg")),
                       ("/etc/kubernetes/admin.conf", str(tmp_path / "admin.conf"))):
        assert real in script
        script = script.replace(real, here)
    (tmp_path / "answers").mkdir()
    longest = limits(tmp_path)

    def look():
        # Into files, as in lab-sampler.sh: a pipe would wait for what the script left running.
        with open(tmp_path / "answers" / "n", "w", encoding="utf-8") as answer, \
                open(tmp_path / "errors", "w", encoding="utf-8") as errors:
            subprocess.run(["sh", "-s"], input=script, text=True, check=True, stdout=answer, stderr=errors,
                           env=dict(os.environ, D=str(tmp_path), PATH="%s:%s" % (tmp_path / "bin", os.environ["PATH"])))
        assert longest() < 15       # the sampler gives a look 15 s
        WORKLOADS.main(["sample", str(tmp_path), str(tmp_path / "answers")])
        assert (tmp_path / "errors").read_text() == ""
        return WORKLOADS.load_samples(str(tmp_path))[-1], (tmp_path / "asked").read_text()
    return look


def test_a_node_with_the_guest_says_what_its_log_waited_for_the_cpu(node):
    row, _ = node()
    [(container, said)] = row["log_cpu"].pop("n").items()
    assert container == "abc123" and abs(said.pop("at") - time.time()) < 30 and not row["log_cpu"]
    assert said == {"nr_periods": 700, "nr_throttled": 650, "throttled_usec": 61000000}
    assert row["ceph"]["mons"] == 2 and row["mons"]["c"]["state"] == "peon"


def test_a_node_without_the_guest_is_not_asked_for_its_log(node, tmp_path):
    shutil.rmtree(tmp_path / "k4all-lab-guest_virt-launcher-guest-x_1")
    row, asked = node()
    assert "guest-console-log" not in asked and "log_cpu" not in row
    assert row["ceph"]["mons"] == 2 and row["mons"]["c"]["state"] == "peon"


@pytest.mark.parametrize("mon", [True, False])
def test_the_control_plane_says_what_rook_does_and_who_is_cordoned(node, tmp_path, mon):
    (tmp_path / "api-slow").touch()     # Ceph answers before it, and the look waits for both
    if not mon:
        (tmp_path / "no-mon").touch()
    row, asked = node()
    assert row["rook"] == {"cordoned": ["b"], "clusters": [
        {"name": "rook-ceph/rook-ceph", "phase": "Progressing", "message": "Configuring Ceph Mons", "versions": VERSIONS}],
        "upgrade": {"reason": "Progressing", "message": 'v2.8.3: waiting for "Rook"', "nodes": ["b"]}}
    assert asked.count("kubectl ") == 1 and (row["ceph"] is not None) is mon and "log_cpu" in row
    assert " get nodes,cephclusters.ceph.rook.io,clusterupgrades.k4all.magesgate.com -A -o json" in asked
    assert asked.index("--name ^mon$") < asked.index("API has answered")


@pytest.mark.parametrize("status,want", [({}, None), ({"phase": "Ready"}, "Ready")])
@pytest.mark.parametrize("upgrade,says", [
    ([], None),
    ([{"kind": "ClusterUpgrade"}], {"nodes": [], "reason": None, "message": None}),
    ([{"kind": "ClusterUpgrade", "status": {"conditions": [{"type": "Progressing", "reason": "Idle", "message": ""}]}}],
     {"nodes": [], "reason": "Idle", "message": ""})])
def test_a_field_that_is_not_there_costs_no_other(node, tmp_path, status, want, upgrade, says):
    (tmp_path / "api").write_text(json.dumps({"items": [API["items"][0], dict(API["items"][2], status=status)] + upgrade}))
    row, _ = node()
    assert row["rook"] == {"cordoned": [], "upgrade": says, "clusters": [
        {"name": "rook-ceph/rook-ceph", "phase": want, "message": None, "versions": None}]}


@pytest.mark.parametrize("wrong", ["api-hangs", "no-answer", "half", "a worker", "no Node", "no CephCluster"])
def test_an_api_server_without_an_answer_costs_nothing_else(node, tmp_path, wrong):
    if wrong == "a worker":
        (tmp_path / "admin.conf").unlink()
    elif wrong == "api-hangs":
        (tmp_path / wrong).touch()
    else:
        # kubectl prints what it has when only one of its questions fails
        some = {"items": [item for item in API["items"] if "no " + item["kind"] != wrong]}
        (tmp_path / "api").write_text({"no-answer": "", "half": json.dumps(API)[:200]}.get(wrong, json.dumps(some)))
    row, asked = node()
    assert "rook" in row and row["rook"] is None and ("kubectl" in asked) is (wrong != "a worker")
    assert row["ceph"]["mons"] == 2 and row["mons"]["c"]["state"] == "peon" and "log_cpu" in row


@pytest.mark.parametrize("wrong", ["hangs", "no-cgroup", "no-mon", "not-numbers", "hangs no-mon"])
def test_a_reading_that_fails_costs_nothing_else(node, tmp_path, wrong):
    if wrong == "no-cgroup":
        shutil.rmtree(tmp_path / "cg")
    elif wrong == "not-numbers":
        for path in (tmp_path / "cg").rglob("cpu.stat"):
            path.write_text("max\nnr_periods x\nthrottled_usec\n")
    for name in ("hangs", "no-mon"):
        if name in wrong:
            (tmp_path / name).touch()
    row, _ = node()
    assert ("log_cpu" in row) is (wrong == "no-mon")
    assert len(WORKLOADS.spoken((tmp_path / "console.log").read_text())) == 31
    assert (row["ceph"] is None) is ("no-mon" in wrong)


def test_the_log_of_a_mon_or_an_mds_outlives_its_pod(tmp_path):
    with open(os.path.join(LAB, "lab-keep-ceph-logs.sh"), encoding="utf-8") as fh:
        script = fh.read().replace("/var/log", str(tmp_path))

    def run(*args):
        return subprocess.run(["sh", "-s", *args], input=script, text=True, check=True, capture_output=True).stdout
    assert run() == ""                                  # no Ceph yet
    pods = tmp_path / "pods"
    for pod, container in (("rook-ceph-mon-a-x_u1", "mon"), ("rook-ceph-mds-cephfs-b-x_u2", "mds"),
                           ("rook-ceph-operator-x_u4", "rook-ceph-operator"), ("rook-ceph-mgr-a-x_u3", "mgr")):
        (pods / ("rook-ceph_" + pod) / container).mkdir(parents=True)
        (pods / ("rook-ceph_" + pod) / container / "0.log").write_text("first of %s\n" % container)
    assert run() == run() == ""
    with open(pods / "rook-ceph_rook-ceph-mds-cephfs-b-x_u2" / "mds" / "0.log", "a", encoding="utf-8") as fh:
        fh.write("last of mds\n")
    shutil.rmtree(pods)                                 # a drain
    kept = run("collect")
    assert kept.count("## rook-ceph-mds-cephfs-b-x.") == kept.count("## rook-ceph-mon-a-x.") == 1
    assert "first of mds\nlast of mds\n" in kept and "first of mon\n" in kept and "mgr" not in kept
    assert "first of rook-ceph-operator\n" in kept


def test_the_operator_is_not_asked_about_an_osd_that_was_stopped_on_purpose(world):
    # its report has the OSD that is down, and its budget lets no pod go
    ssh = world / "tests" / "vm" / "vm-ssh.sh"
    ssh.write_text(ssh.read_text().replace(
        '*"scale deployment rook-ceph-osd-0"*)', '*"scale deployment rook-ceph-osd-0"*) touch "$C/blocker";'))
    assert ceph_hop(world, LAB_FAULT="ceph-unhealthy").returncode == 1
    [failure] = result(world)["failures"]
    assert failure.startswith("cluster: FAIL ceph ")


def test_osds_that_cannot_be_read_after_the_hop_are_not_those_from_before(world):
    ssh = world / "tests" / "vm" / "vm-ssh.sh"
    ssh.write_text(ssh.read_text().replace(
        '*"get deployments"*) cat', '*"get deployments"*) [ ! -e "$C/hopped" ] || exit 1; cat'))
    assert ceph_hop(world).returncode == 1
    [failure] = result(world)["failures"]
    assert failure.startswith("cluster: FAIL ceph ") and "0 OSDs run, not 3" in failure
    assert cluster_checks(result(world))["ceph-settled"] == "WARN"


def test_ceph_as_rook_saw_it_before_the_hop_ended_is_no_proof(world):
    ssh = world / "tests" / "vm" / "vm-ssh.sh"
    ssh.write_text(ssh.read_text().replace(
        '*"date -u"*) ', '*"date -u"*) [ ! -e "$C/hopped" ] || { echo 2026-12-24T02:00:00Z; exit; }; '))
    proc = ceph_hop(world)
    assert proc.returncode == 1
    [failure] = result(world)["failures"]
    assert failure.startswith("cluster: FAIL ceph ") and "has not looked at Ceph since" in failure
    # each try but the last is no verdict
    said = [line for line in proc.stdout.splitlines() if "has not looked at Ceph since" in line and " s: " not in line]
    assert "waiting: ceph: Rook has not looked" in said[0] and "FAIL" not in said[0]


def test_ceph_that_never_comes_up_ends_before_the_hop(world):
    (world / "ceph").write_text(json.dumps(ceph("HEALTH_ERR", ["MON_DOWN"])))
    assert ceph_hop(world, SETUP_TIMEOUT="1").returncode == 1
    got = result(world)
    assert "MON_DOWN" in got["failures"][0] and got["hop_seconds"] is None
    assert not [c for c in calls(world, "ssh") if "targetRelease" in c]


def test_a_hop_starts_from_golden_disks_and_installs_nothing(world):
    directory, _ = golden_set(world)
    built = time.gmtime(json.loads((directory / "golden.json").read_text())["builtAt"])
    proc = ceph_hop(world)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    got = result(world)
    assert got["golden"] == {"used": True, "set": SET, "reason": "", "warn": False,
                             "built": time.strftime("%Y-%m-%d", built)}
    assert isinstance(got["boot_seconds"], int)
    # the hop's one boot is counted from the cold start, not from the install
    digest = "sha256:" + 32 * "07"
    assert (world / "jobs").read_text().splitlines() == [
        "hopped v2.7.7 v2.7.6 %s boot-cold-%d" % (digest, ip) for ip in (11, 21, 22)]
    assert got["install_seconds"] is None and got["download_seconds"] is None
    assert calls(world, "fetch") == calls(world, "install") == [] and (world / "joined").read_text() == ""
    # each node on a copy on write of its own disks, with its own address
    copies = calls(world, "qemu-img")
    assert len(copies) == 6 and all("-b %s/" % directory in c for c in copies)
    vms = calls(world, "qemu")
    assert len(vms) == 3 and all("disk.qcow2" in vm and "data.qcow2" in vm for vm in vms)
    assert {vm.split("mac=")[1].split()[0] for vm in vms} == {
        "52:54:00:4b:34:0b", "52:54:00:4b:34:15", "52:54:00:4b:34:16"}
    # the disks of the lab stay as they are
    assert (directory / "control.disk.qcow2").read_text() == "controldisk"
    assert alive(world) == []


def warned(got, proc):
    """One line of the log says why the job installs, a WARN when a set should have worked."""
    [line] = [line for line in proc.stdout.splitlines() if "a fresh install: " in line]
    assert got["golden"]["reason"] in line
    assert (" WARN " in line) is got["golden"]["warn"], line
    return got["golden"]["warn"]


def test_golden_disks_that_do_not_start_are_no_failure_of_the_release(world):
    golden_set(world)
    (world / "golden-broken").touch()
    proc = ceph_hop(world)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    got = result(world)
    assert got["golden"]["used"] is False and "did not start" in got["golden"]["reason"]
    assert got["install_seconds"] is not None and got["boot_seconds"] is None and got["failures"] == []
    assert warned(got, proc)


def test_golden_disks_that_cannot_be_copied_are_not_reported_as_used(world):
    golden_set(world)
    tool = world / "bin" / "qemu-img"
    tool.write_text(tool.read_text().replace(
        "#!/bin/bash\n", '#!/bin/bash\ncase "$*" in *" -b "*) exit 1 ;; esac\n'))
    proc = ceph_hop(world)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    got = result(world)
    assert got["golden"]["used"] is False and "no copy" in got["golden"]["reason"]
    assert len(calls(world, "install")) == 3 and warned(got, proc)


def test_the_second_disk_does_not_move_the_network_card(world):
    # QEMU gives PCI slots in this order, and the installer, which knows the
    # card by its slot (enp0s3), saw no second disk
    golden_set(world)
    proc = ceph_hop(world)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    for vm in calls(world, "qemu"):
        assert vm.index("virtio-net-pci") < vm.index("virtio-rng-pci") < vm.index("drive=data0")
    with open(os.path.join(REPO, "bootc", "tests", "test-iso-install.sh"), encoding="utf-8") as fh:
        boot = fh.read().split("-name k4all-boot")[1]
    assert boot.index('"$NIC"') < boot.index("virtio-rng-pci") < boot.index('"${DATA_ARGS[@]}"')


def test_golden_disks_whose_api_only_remembers_are_not_used(world):
    golden_set(world)
    ssh = world / "tests" / "vm" / "vm-ssh.sh"
    ssh.write_text(ssh.read_text().replace('{"bootID": "boot-now"}', '{"bootID": "boot-old"}'))
    ceph_hop(world)
    got = result(world)
    assert got["golden"]["used"] is False
    assert "has not reported since the start" in got["golden"]["reason"]


@pytest.mark.parametrize("found,why,warn", [
    ("golden-not-ready", "not ready, or being deleted", True),
    ("golden-no-copy", "could not give this VM a copy", True),
    ("golden-stuck", "what it had begun to make went away late", True),
    ("mount", "cannot be mounted", True), ("read", "cannot be read", True),
    ("half", "are half-written", True), ("stale", "are stale: other isos", True), ("damaged", "are damaged", True),
    ("old", "are too old: 200 days", True), ("no-key", "cannot tell which ISOs the release has", True),
    # nothing is broken: the lab has no such set
    ("no-set-no-key", "cannot tell which ISOs the release has", False),
    ("other-set", "there are no golden disks of", False), (None, "there are no golden disks of", False)])
def test_a_job_without_the_golden_disks_of_its_lab_installs_and_says_why(world, monkeypatch, found, why, warn):
    # the launcher's word is the serial of a disk (runner/kubevirt/launcher.sh)
    monkeypatch.setenv("LAB_GOLDEN_NOTES", str(world / "virtio-golden-"))
    if found == "mount":
        (world / "no-device").touch()
        (world / "bin" / "mount").write_text("#!/bin/bash\necho 'bad superblock' >&2; exit 32\n")
        (world / "bin" / "mount").chmod(0o755)
        (world / "bin" / "sudo").write_text('#!/bin/bash\nexec "$@"\n')
        (world / "bin" / "sudo").chmod(0o755)
    elif found == "read":
        directory, _ = golden_set(world)
        (directory / "golden.json").write_text('{"files": {"x": 1}}')     # no key: not ours
    elif found == "other-set":
        golden_set(world, "v2.7.6/lab-3node/none")
    elif found in ("half", "stale", "damaged", "old", "no-key", "no-set-no-key"):
        directory, _ = golden_set(world)
        seal = json.loads((directory / "golden.json").read_text())
        if found == "half":
            (directory / "golden.json").unlink()
        elif found == "old":
            (directory / "golden.json").write_text(json.dumps(dict(seal, builtAt=time.time() - 200.5 * 86400)))
        elif found == "stale":
            (world / "assets").write_text(ASSETS.replace("a" * 64, "e" * 64))
        elif found == "damaged":
            (directory / "worker1.data.qcow2").unlink()
        else:
            (world / "assets").write_text("")
        if found == "no-set-no-key":
            shutil.rmtree(directory)
    elif found:
        (world / ("virtio-" + found)).touch()
    proc = ceph_hop(world)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    got = result(world)
    assert got["golden"]["used"] is False and why in got["golden"]["reason"]
    assert got["golden"]["set"] == SET and len(calls(world, "install")) == 3
    assert warned(got, proc) is warn


@pytest.mark.parametrize("env", [{"LAB_FRESH": "true"}, {"LAB_FAULT": "no-join"}])
def test_golden_disks_can_be_left_aside(world, env):
    golden_set(world)
    ceph_hop(world, **env)
    assert len(calls(world, "install")) == 3 and result(world)["golden"] is None


def test_an_install_never_starts_from_golden_disks(world):
    golden_set(world, "v2.7.6/lab-2node/none")
    assert install(world, "lab-2node").returncode == 0
    assert len(calls(world, "install")) == 2


def make(world, *sets, **env):
    # a node that is told to switch off does so
    script = world / "tests" / "test-iso-install.sh"
    script.write_text(script.read_text().replace(
        "exec sleep 600", 'echo disk >"$WORK_DIR/disk.qcow2"\n'
        'while [ ! -e "$C/off-$SSH_HOST" ]; do sleep 0.1; done'))
    return subprocess.run(
        [world / "tests" / "lab" / "lab-golden.sh", "make", *sets], capture_output=True, text=True,
        check=False, timeout=HANG, env=dict(
            os.environ, C=str(world), BASH_ENV=str(world / "clock"), POLL="1", READY_TIMEOUT="3", CLUSTER_DIR=str(world / "work"),
            GRAPH_BIND="127.0.0.1", GRAPH_PORT=free_port(), LAB_GOLDEN=str(world / "golden-new"),
            LAB_GOLDEN_OLD=str(world / "golden"), **env))


def test_a_set_is_a_settled_cluster_that_was_shut_down_cleanly(world):
    proc = make(world, SET)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    key = GOLDEN.make_key(SET, ASSETS.splitlines())
    directory = world / "golden-new" / SET
    assert GOLDEN.refusal(str(directory), SET, key, time.time()) == ""
    assert sorted(p.name for p in directory.glob("*.qcow2")) == sorted(
        "%s.%s.qcow2" % (n, d) for n in ("control", "worker1", "worker2") for d in ("disk", "data"))
    # no node may upgrade itself when it wakes up after its window
    for ip in (CONTROL, WORKER1, WORKER2):
        assert (world / ("config-" + ip)).read_text().startswith("mode: manual\n")
    off = [c.split()[0] for c in calls(world, "ssh") if "poweroff" in c]
    assert off == [WORKER2, WORKER1, CONTROL]


def test_good_sets_are_kept_and_the_others_built(world):
    golden_set(world)
    proc = make(world, SET)
    assert proc.returncode == 0 and "copying" in proc.stdout and calls(world, "install") == []
    assert (world / "golden-new" / SET / "golden.json").exists()


def test_a_set_that_was_not_built_is_never_used(world):
    (world / ("install-fails-" + WORKER2)).touch()
    proc = make(world, SET)
    assert proc.returncode == 1 and "FAIL " + SET in proc.stdout
    key = GOLDEN.make_key(SET, ASSETS.splitlines())
    assert "half-written" in GOLDEN.refusal(str(world / "golden-new" / SET), SET, key, time.time())
    assert alive(world) == []


def test_a_set_without_workloads_is_settled_too(world):
    name = "v2.7.6/lab-2node/none"
    ssh = world / "tests" / "vm" / "vm-ssh.sh"
    ssh.write_text(ssh.read_text().replace('"phase": "Running"', '"phase": "Pending"'))
    assert make(world, name, SETTLE_TIMEOUT="1").returncode == 1
    assert not (world / "golden-new" / name / "golden.json").exists()
    assert not [c for c in calls(world, "ssh") if "poweroff" in c]


def test_a_set_whose_ceph_is_not_healthy_is_never_used(world):
    (world / "ceph").write_text(json.dumps(ceph("HEALTH_ERR", ["MON_DOWN"])))
    assert make(world, SET, SETUP_TIMEOUT="1").returncode == 1
    assert not (world / "golden-new" / SET / "golden.json").exists()


@pytest.mark.parametrize("args,fits", [
    ("smoke lab-2node none none", True), ("smoke lab-2node none no-join", False), ("install lab-3node none no-join", True),
    ("hop lab-2node none stuck-pdb", True), ("hop lab-3node ceph-vm lost-vmi", True),
    ("hop lab-3node ceph-vm old-image", True), ("hop lab-3node none old-image", False),
    ("sync lab-3node ceph-vm old-image", False),
    ("hop lab-3node ceph-vm none", True), ("hop lab-2node ceph-vm none", False),
    ("install lab-3node ceph-vm none", False), ("hop lab-3node none ceph-unhealthy", False),
    ("install lab-3node none failed-unit", False), ("hop lab-3node none other", False),
    ("sync lab-2node none none", True), ("sync lab-2node none wrong-sha256", True), ("sync lab-3node none no-join", True),
    ("sync lab-3node none stuck-pdb", False), ("sync lab-3node ceph-vm none", True), ("sync lab-2node ceph-vm none", False),
    ("sync lab-3node ceph-vm hold", True), ("sync lab-3node none hold", False), ("hop lab-3node ceph-vm hold", False),
    ("sync lab-3node ceph-vm ceph-unhealthy", False), ("sync lab-3node ceph-vm lost-vmi", False),
    ("hop lab-3node none wrong-sha256", False), ("smoke lab-2node none wrong-sha256", False),
])
def test_inputs_that_do_not_fit_are_red_before_a_lab_works(args, fits):
    proc = subprocess.run([os.path.join(LAB, "lab-inputs.sh"), *args.split()], capture_output=True,
                          text=True, check=False)
    assert (proc.returncode == 0) is fits and bool(proc.stderr) is not fits
