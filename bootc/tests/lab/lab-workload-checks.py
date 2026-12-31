#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Ceph, the guest and the memory of the lab's hop scenario, read from what
lab-workloads.sh (kubectl's own answers) and lab-sampler.sh saved in DIR.

    lab-workload-checks.py setup DIR --nodes N --since T
    lab-workload-checks.py ceph DIR --nodes N --since T
    lab-workload-checks.py guest-ready DIR [--stays]
    lab-workload-checks.py kubevirt DIR
    lab-workload-checks.py guest DIR --nodes N [--sync] [--since T]
    lab-workload-checks.py guest-log DIR [--since T]
    lab-workload-checks.py ceph-rollout DIR [--after SECONDS --of hop|sync] [--late [--since T]]
    lab-workload-checks.py ceph-cordon DIR --since T
    lab-workload-checks.py ceph-sync DIR --nodes N --since T
    lab-workload-checks.py ceph-hop DIR --nodes N --since T [--hops N]
    lab-workload-checks.py ceph-crash DIR --nodes N --since T
    lab-workload-checks.py memory DIR --since T
    lab-workload-checks.py sample DIR ANSWERS

setup: exit 0 once Ceph is healthy and KubeVirt is deployed, in emulation.
ceph: Ceph is healthy, with an OSD on each of N nodes, by what Rook saw after T
(cephcluster.json, osds.json). As the operator's readiness check, it accepts a
HEALTH_WARN that only says that something crashed or was slow before: a WARN here.

guest-ready: the guest runs, can migrate, and its console speaks; and Ceph
answers the sampler, which ceph-hop needs later. --stays: it is one that must be lost
in a drain, and KubeVirt says that it cannot migrate.
kubevirt: after the hop, KubeVirt and CDI (kubevirt.json, cdi.json) have finished
their own update, and no guest still waits to be moved to a new virt-launcher.
guest: after that. guest-before.json and console-before.txt are from before,
vmis.json and vmims.json from now, console.log is all it ever wrote. T: when "before" was.
A silence and a migration that were over by then do not count: a guest can have the sync
before the hop behind it. The guest must have moved, not started again:
  - the same VirtualMachineInstance (a new start makes a new one), Running;
  - the same boot, which the guest says itself, on its console;
  - at least one migration, all of them over, and the last one good. Each is listed
    with its cause: a drain (KubeVirt writes the drained node on it), or KubeVirt's
    own update, which moves every guest once more. A WARN: another cause; a guest
    that no drain had to move, because the update had moved it before; and one that
    failed before a good one, as KubeVirt's roll-out may end it without harm;
  - it was never silent for more than SILENCE seconds, from T until now. Lines
    that reached the node's log late are told, and are no silence (begun). Exit 10 until
    the line that ended it is CATCH_UP seconds old: late lines can still come;
  - it read back from its disk on Ceph all that it wrote.

guest-log: only when the guest's console reached the node's log late, or was silent for
more than SILENCE seconds: how long the CPU limit of the container that logs it held that
then, by the readings in samples.jsonl. PASS, or a WARN when nobody read it: never red.

ceph-hop: Ceph from T until now, in samples.jsonl: what a reboot of one node does
to it (EXPECTED, PASSING) and nothing else, and no time that nobody saw. That it was
slow (SLOW) is a WARN. Mons without a quorum pass as an election, for as long as
PASSING, and are told in the line. A quorum of too few mons is red at once. What passes has a limit
for all of the hop too, or of the N hops of a path. CephFS that stays degraded is a WARN
after DEGRADED_WARN seconds at a time, and red after DEGRADED_LIMIT.
After the sync of a cluster patch no node was away. guest --sync wants the same guest,
which need not have moved; a silence before its last lines, and any migration that is not
KubeVirt's own update, are WARNs. kubevirt --sync warns too. ceph-sync: ceph-hop's limits
but for FS_DEGRADED, for the time of the sync. RESTART_LIMIT, and a Ceph that warns although
the cluster patch does not change it, are untested: a WARN.
ceph-rollout: after a hop and after a sync, Rook is done: every daemon runs, with the
versions of the ReleaseManifest on its Deployment; Ceph itself counts that version alone; and
the CephCluster is Ready, in its last change. What is not there is not done yet: Rook drops
Ceph's count when it could not ask for it.
Exit 10 until then, and with --late, when the time for it is over, exit 1. Then the line has
what Rook said last of each daemon that stayed behind, since it began again the last time, and
from T on: rook-said.txt, the lines of its operator's log on each node after "## NODE", or
"not read".
ceph-cordon: after a hop, whether a node was cordoned while Rook was at work on Ceph, by the
looks of the sampler since T. A WARN with the node, what Rook did and how long, and never red:
that the guest or the mons stood still has its own checks, and this can be why. It has the time
that k4all's operator had waited for Rook before that cordon, and its last word on it, when it
said so. No line when no CephCluster said a phase.
ceph-crash: the crashes of Ceph's daemons: a PASS without one, or when all of them are
from before T, else a WARN. A cluster in use has old ones, so `ceph` accepts them. This
one is hours old, and before T only the older release was on it. They are all old when
Ceph counts no more of them than there are old dumps: not each crash leaves one.
crash-dumps.txt: the paths of the dumps on each node after "## NODE", or "not read".
memory: the free memory of the machine that runs the nodes, from T until now.

sample: one round of lab-sampler.sh. ANSWERS has what each node said to
lab-look.sh, or is "-" while there is no guest. Adds a line to samples.jsonl:
  {"at": T, "memory_mb": N or null, "disk_free_gb": N, "ceph": {...} or null, "mons": {...},
   "rook": {"cordoned": [NODE], "clusters": [{"name", "phase", "message", "versions"}],
            "upgrade": {"reason", "message", "nodes"} or null} or null}
ceph is null when no node had an answer; without a guest both are not there. mons
has what each mon said of itself at this look: its node, its state, its election
epoch and the quorum it is in. Any mon may have answered `ceph status` (asked_on:
the node it was asked on), also one outside the quorum: its quorum is
status_quorum, its health's last word is health_quorum, and "mons" and "quorum" of
ceph are the largest that any mon is in. rook is what the API server said: the nodes that
are cordoned, and of each CephCluster status.phase, its message, and status.ceph.versions.overall,
{version: daemons}, which Rook asks Ceph for about once a minute. upgrade is the condition
Progressing of the ClusterUpgrade, and the nodes it is at. null without an answer.
Where the guest runs there is also log_cpu:
{node: {container: {at, nr_periods, nr_throttled, throttled_usec}}}, the cpu.stat of the
container that logs its console, at that second of the node's clock.

Exit 0 when it is so, 10 while it may still come, 1 when it never will. The last
line is the check, as node-checks.py prints them: PASS, WARN or FAIL, name, text.
"""

import argparse
import datetime
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import sys

LATER, NEVER = 10, 1
# What the operator's gate lets go on 3 nodes: cephHealthAllowlist in its
# internal/readiness/rules/ceph.yaml. All of it is history.
HISTORY = {"RECENT_CRASH", "RECENT_MGR_MODULE_CRASH", "BLUESTORE_SLOW_OP_ALERT"}
CRASHED = ("RECENT_CRASH", "RECENT_MGR_MODULE_CRASH")
# The directory of a crash: its time, by the clock of its node, and a UUID.
DUMP_RE = re.compile(r"/(\d{4}-\d\d-\d\d)[T_](\d\d:\d\d:\d\d)[.\d]*Z_[0-9a-f-]{36}$")
NAMED = 5               # crashes that the line names
# KubeVirt keeps that many finished migrations of a guest, and deletes an older one with its
# pod, also one that failed (v1.9.1, garbageCollectFinalizedMigrations).
KEPT = 5
OLDER_GONE = "KubeVirt keeps %d migrations that ended, so an older one may be gone" % KEPT
BY_DRAIN, BY_UPDATE = "kubevirt.io/evacuationMigration", "kubevirt.io/workloadUpdateMigration"
# Why Ceph may be in HEALTH_WARN while one node is drained and reboots.
EXPECTED = HISTORY | {
    "MON_DOWN", "OSD_DOWN", "OSD_HOST_DOWN",    # its own; how many is counted below
    "PG_DEGRADED",                              # two copies of three
    "OSD_FLAGS",                                # Rook sets noout for the drained host
    "MGR_DOWN",                                 # until the other mgr takes over
    "FS_DEGRADED", "MDS_INSUFFICIENT_STANDBY",  # the same for the MDS of CephFS
}
# Only in passing: placement groups agree anew each time an OSD goes or comes, and
# a new mgr knows none of them at first; and an MDS that a drain stops leaves CephFS
# with none until the mons' next tick, 5 s at most, which is even HEALTH_ERR.
# What the mons show of the placement groups is the mgr's last word: when it left
# with the node, for 30 s (mon_mgr_beacon_grace) and the 20 s that the next one waits
# for the OSDs. The guest tells how long I/O really stood still.
# An MDS that takes over replays its journal. The mons estimate how long once its
# clock is over 30 s, and that of a standby-replay runs since it began to follow.
PASSING = {"PG_AVAILABILITY", "MDS_ALL_DOWN", "FS_WITH_FAILED_MDS", "MDS_ESTIMATED_REPLAY_TIME"}
PASSING_LIMIT = 60      # seconds
# In a hop each node goes once and comes back once. So all the passing states of a hop
# together may take the limit once for each node; what comes and goes for longer is no
# reboot. The states of EXPECTED have no limit, but for FS_DEGRADED: they last as long
# as the node is away, and the check "ceph" wants them gone at the end.
# The same for the time without a quorum: the mons elect a leader when one goes, about
# 5 s, and when one is back. How often has no limit: the good hop to v2.8.0 (run
# 51590146096) had 11 elections, 54 s in all and 10 s the longest, because Rook
# replaced a mon. When every node is slow and Rook replaces each mon (k4all#356), a good
# hop has about 100 s. A look counts until the next one, 13 s, and meets an election by
# chance. So, simulated at the pace of real runs, that slow hop is over 120 s in 19 % of
# the cases and over 180 s in 0.04 %. A quorum that is there in one look of four for five
# minutes, 216 s, is still red.
NO_QUORUM_LIMIT = 60    # seconds, for each node and hop: 180 for one hop of 3 nodes
# CephFS is degraded until another MDS has taken over, which does not wait for the node
# to come back. Good hops of three nodes had 45 s at most at a time, and 65 s in all. So
# each time counts by itself: neither more nodes nor a path of more hops give one more
# time, and the sum has no limit. What counts is the time from the first look that saw it
# to the last one, with no good look in between. It may have been up to two looks (26 to
# 52 s) longer. Looks without an answer in between may hide that it was over for a while,
# and one good look makes two times of it.
DEGRADED_WARN, DEGRADED_LIMIT = 60, 180     # seconds
TOLD = 10               # looks in an election that the line names, with no limit on them
# Says how fast the nodes' machine is, or that a node's clock was off after its boot,
# and not that something was lost: a WARN here. One that stays keeps Ceph from
# HEALTH_OK, and the check "ceph" is red.
SLOW = {"SLOW_OPS", "MON_CLOCK_SKEW", "OSD_SLOW_PING_TIME_BACK", "OSD_SLOW_PING_TIME_FRONT",
        "MDS_SLOW_METADATA_IO", "MDS_SLOW_REQUEST"}
# A state of a placement group that is never right, whatever else it says.
BROKEN_PG = {"down", "incomplete", "inconsistent", "failed_repair", "snaptrim_error",
             "recovery_unfound", "backfill_unfound", "recovery_toofull", "backfill_toofull"}
# Seconds that Ceph may be out of sight: a new election of the mons takes some, and
# while two of them are gone none answers. Ceph's own limit for a mon is a minute.
UNSEEN = 60
# Seconds between two lines of the guest. It writes one every PACE; its migration
# took 3; and an OSD that dies without a word holds a write for 20, until the others
# miss it (osd_heartbeat_grace). The rest is margin, for slow disks.
PACE, SILENCE = 10, 45
# Seconds that a line takes at most from the guest to the node's log. What takes longer is
# told. In 20 of 22 lab runs no line took one second; in run 51992221113 one took 4, and in
# run 51985466077 nine took 4 to 63.
LOG_DELAY = 3
# Seconds after the line that ended a silence until that silence counts. A log that was held
# comes back with its oldest line, and only the later ones say that the guest did not stop. Who
# reads the log just then has a part of them, until the sampler's next round is over: a pause of
# 10 s and two looks of 17 s at most. The rest is margin.
CATCH_UP = 60
# In the sync of a cluster patch no node goes away. When it changes Rook or Ceph, Rook
# restarts mons, mgr, MDS and OSDs one by one, each when Ceph says ok-to-stop; else
# nothing may touch Ceph at all. PROPOSED and untested: how long one daemon of a kind
# may be away (96 s at most in the first three good syncs, all of v2.8.1). The limits
# of a hop held in all three, so a sync that breaks one of them is red.
RESTART_LIMIT = 300     # seconds
UNTESTED = " (untested: no verdict)"
MEMORY_UNSEEN, MEMORY_LOW = 120, 2048   # seconds, MB
MUTE = "the guest says nothing on its console: it does not run, or its log does not come"
CONSOLE_RE = re.compile(r"^(\S+) std\w+ \w .*?k4all-lab-guest boot=([0-9a-f-]{36}) up=(\d+) "
                        r"n=(\d+) bad=(\d+) disk=(ok|failed)\b", re.M)
# In the log of Rook's operator: its time, its level, who speaks, and what. Rook watches the
# drains and calls Ceph's tools too: these lines are not about why a daemon has to wait.
ROOK_RE = re.compile(r"(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d)\.\d+ ([A-Z]) \| ([\w-]+): (.+)$", re.M)
NO_REASON = {"disruption", "exec", "cephclient"}
# How k4all's operator says that the next node waits for Rook (its settle.go).
WAIT_RE = re.compile(r"waiting for Rook to (replace|finish its work on Ceph)")
LOG_CPU_RE = re.compile(r"^log-cpu ([0-9a-f]+) (\d+) (.*)$", re.M)
CPU_STAT = ("nr_periods", "nr_throttled", "throttled_usec")


def load(directory, name):
    try:
        with open(os.path.join(directory, name), encoding="utf-8", errors="replace") as fh:
            return json.load(fh) if name.endswith(".json") else fh.read()
    except (OSError, ValueError):
        return {} if name.endswith(".json") else ""


def line(level, name, text):
    print("%-4s %-18s %s" % (level, name, text))


def when(stamp):
    try:        # CRI-O writes nanoseconds
        return datetime.datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", stamp.replace("Z", "+00:00")))
    except (AttributeError, ValueError):
        return datetime.datetime.fromtimestamp(0, datetime.timezone.utc)


def now():
    return datetime.datetime.now(datetime.timezone.utc)


def seconds(first, last):
    return int((last - first).total_seconds())


def clock(moment):
    return moment.strftime("%H:%M:%S")


def ceph_problems(cluster, osds, nodes, since):
    """(problems, Ceph's own warnings that do not count)"""
    status = cluster.get("status") or {}
    ceph = status.get("ceph") or {}
    if not status:
        return ["no CephCluster"], []
    if when(ceph.get("lastChecked")) < when(since):
        return ["Rook has not looked at Ceph since %s" % since], []
    checks = ceph.get("details") or {}
    said = ["%s (%s)" % (name, (checks[name] or {}).get("message")) for name in sorted(checks)]
    problems = []
    if status.get("phase") != "Ready":
        problems.append("the CephCluster is %s: %s" % (status.get("phase"), status.get("message")))
    health = ceph.get("health")
    only_history = health == "HEALTH_WARN" and checks and set(checks) <= HISTORY
    if health != "HEALTH_OK" and not only_history:
        problems.append("%s: %s" % (health, "; ".join(said) or "no reason given"))
    up = sum(1 for osd in osds.get("items") or [] if (osd.get("status") or {}).get("availableReplicas"))
    if up != nodes:
        problems.append("%d OSDs run, not %d" % (up, nodes))
    return problems, said if only_history else []


def cmd_ceph(args):
    problems, history = ceph_problems(load(args.dir, "cephcluster.json"), load(args.dir, "osds.json"),
                                      args.nodes, args.since)
    if problems:
        line("FAIL", "ceph", "; ".join(problems))
        return LATER
    line("WARN" if history else "PASS", "ceph",
         "%s%d OSDs" % ("; ".join(history) + ", else healthy, " if history else "HEALTH_OK, ", args.nodes))
    return 0


def cmd_setup(args):
    problems, _ = ceph_problems(load(args.dir, "cephcluster.json"), load(args.dir, "osds.json"),
                                args.nodes, args.since)
    kubevirt = load(args.dir, "kubevirt.json")
    if (kubevirt.get("status") or {}).get("phase") != "Deployed":
        problems.append("KubeVirt is %s" % ((kubevirt.get("status") or {}).get("phase") or "not there"))
    developer = ((kubevirt.get("spec") or {}).get("configuration") or {}).get("developerConfiguration") or {}
    if not developer.get("useEmulation"):
        problems.append("KubeVirt is not in emulation")
    if problems:
        line("FAIL", "workloads", "; ".join(problems))
        return LATER
    line("PASS", "workloads", "Ceph is healthy, KubeVirt is deployed")
    return 0


def log_cpu(text):
    """{container: what its cpu.stat says}, in the answer of one node. A container has two
    of them, and only the one with the limit counts anything."""
    found = {}
    for container, at, stat in LOG_CPU_RE.findall(text):
        numbers = {key: int(value) for key, value in re.findall(r"(\w+) (\d+)(?!\S)", stat) if key in CPU_STAT}
        if len(numbers) == len(CPU_STAT):
            known = found.setdefault(container[:12], {"at": int(at)})
            known.update((key, max(value, known.get(key, 0))) for key, value in numbers.items())
    return found


def spoken(text):
    """What the guest wrote, by its own count: [{at, boot, up, n, bad, disk}]. The
    log of a node has the time of each line in front."""
    lines = [dict(zip(("at", "boot", "up", "n", "bad", "disk"), found))
             for found in CONSOLE_RE.findall(text)]
    for said in lines:
        said.update(at=when(said["at"]), up=int(said["up"]), n=int(said["n"]), bad=int(said["bad"]))
    return sorted(lines, key=lambda said: (said["n"], said["at"]))


def newest(said):
    return max(said, key=lambda line: line["at"], default=None)


def begun(said):
    """When the guest began the round of each line, at the latest. The time of a line in the
    node's log says when it came there, which can be long after the guest wrote it. But each
    line has the guest's uptime, read at the begin of its round, and that never goes faster
    than the node's clock. So a later line that came in time dates the ones before it.

    A guest that stands still stays visible, whatever its uptime does then. When it stops too
    (a pause), every later line is late by as much. When it goes on (a disk that hangs, a
    pause that the uptime counts), it is the uptime of the next line that jumps. A log that
    is late from some line until the end looks like a pause, and counts as one."""
    found, start = [], None
    for line in reversed(said):
        boot = line["at"] - datetime.timedelta(seconds=line["up"])
        start = boot if start is None else min(start, boot)
        found.append(start + datetime.timedelta(seconds=line["up"]))
    return found[::-1]


def written(said, began):
    """When the guest wrote each line, at the latest: PACE seconds before it BEGAN the next
    round, and before the line was in the log. In a log that is in time it is the time there."""
    found, later, last = [], None, None
    for line, start in reversed(list(zip(said, began))):
        if last and last[0] != line["n"]:       # not the same line for the second time
            later = last
        last = line["n"], start
        found.append(min(line["at"], later[1] - datetime.timedelta(seconds=PACE * (later[0] - line["n"])))
                     if later else line["at"])
    return found[::-1]


def silences(said, times, until):
    """[(seconds, from)] between the TIMES of the lines, and since the last one. A line that
    was not saved (its pod went) is no silence: the guest's own count has it."""
    found = [(seconds(one, two) - PACE * max(0, after["n"] - before["n"] - 1), one)
             for one, two, before, after in zip(times, times[1:], said, said[1:])]
    return found + [(seconds(times[-1], until), times[-1])]


def came_late(said):
    """[(seconds, when)] of the lines that took more than LOG_DELAY to the node's log."""
    late = [(seconds(wrote, line["at"]), line["at"]) for line, wrote in zip(said, written(said, begun(said)))]
    return [found for found in late if found[0] > LOG_DELAY]


def heard(said, until):
    """(silences(), what to tell of the log). By the times of the node's log or by the uptime
    of the guest, whichever knows of the shorter silence: a log can be late, and an uptime can
    jump. A guest that stood still shows in both. For the uptime the longer silence counts of
    those between the begins and between the ends of its rounds: a stop can be partly before
    and partly after the moment when the round reads the uptime."""
    if not said:
        return [], ""
    began = begun(said)
    wrote = written(said, began)
    by_log = silences(said, [line["at"] for line in said], until)
    by_uptime = max(silences(said, began, until), silences(said, wrote, until), key=max)
    quiet, longest = min(by_log, by_uptime, key=max), max(by_uptime)[0]
    if longest > max(by_log)[0] + LOG_DELAY:
        return quiet, "; by the guest's own uptime that was %d s: its clock jumped, or the line before came late" % longest
    late = came_late(said)
    return quiet, "; %d line%s came late to the node's log, by the guest's own uptime %d s at most, at %s" % (
        len(late), "s" if len(late) > 1 else "", max(late)[0], clock(max(late)[1])) if late else ""


def heard_since(said, since):
    """SAID without what was over at SINCE, if there is one: from the last line before it on."""
    first = max((line["n"] for line in said if since and line["at"] <= when(since)), default=0)
    return [line for line in said if line["n"] >= first]


def moved_since(vmims, since):
    """VMIMS without those that had ended at SINCE, if there is one."""
    def over(item):
        status = item.get("status") or {}
        ended = (status.get("migrationState") or {}).get("endTimestamp") or item["metadata"].get("creationTimestamp")
        return status.get("phase") in ("Succeeded", "Failed") and bool(ended) and when(ended) <= when(since)
    if not since or "items" not in vmims:
        return vmims
    return dict(vmims, items=[item for item in vmims["items"] or [] if not over(item)])


def the_guest(vmis):
    return next(iter(vmis.get("items") or []), None)


def cmd_guest_ready(args):
    vmi = the_guest(load(args.dir, "vmis.json"))
    status = (vmi or {}).get("status") or {}
    words = newest(spoken(load(args.dir, "console.log")))
    problems = []
    if status.get("phase") != "Running":
        problems.append("the guest is %s" % (status.get("phase") or "not there"))
    else:
        said = next((c for c in status.get("conditions") or [] if c.get("type") == "LiveMigratable"), {})
        if args.stays and said.get("status") != "False":
            problems.append("KubeVirt does not say that the guest cannot migrate: no drain is sure to shut it down")
        elif not args.stays and said.get("status") != "True":
            problems.append("the guest cannot migrate: %s" % (said.get("message") or "KubeVirt has not said"))
    if not words:
        problems.append("the guest says nothing on its console")
    elif words["bad"] or words["disk"] != "ok":
        problems.append("the guest does not read back what it wrote to its disk")
    samples = load_samples(args.dir)
    if not samples or not samples[-1].get("ceph"):
        problems.append("no mon answers the sampler: Ceph could not be watched during the hop")
    if problems:
        line("FAIL", "guest-before", "; ".join(problems))
        return LATER
    line("PASS", "guest-before", "runs on %s and %s" % (status.get("nodeName"), (
        "cannot migrate: a drain shuts it down" if args.stays else "can migrate")))
    return 0


def refused_migrations(pods):
    """The uids of the migrations whose new pod a node refused, by the rule of node-checks.py."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "vm", "node-checks.py")
    loader = importlib.machinery.SourceFileLoader("node_checks", path)
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("node_checks", loader))
    sys.dont_write_bytecode = True
    loader.exec_module(module)
    return set(module.refused_launchers(pods).values())


def moves(vmims, vmi_name, refused=()):
    """[{cause, phase, text, refused}] of the guest's migrations, oldest first."""
    found = []
    for item in sorted(vmims.get("items") or [], key=lambda i: i["metadata"].get("creationTimestamp") or ""):
        if (item.get("spec") or {}).get("vmiName") != vmi_name:
            continue
        marks, status = item["metadata"].get("annotations") or {}, item.get("status") or {}
        state = status.get("migrationState") or {}
        cause = "drain" if marks.get(BY_DRAIN) else "update" if BY_UPDATE in marks else "unknown"
        text = "%s -> %s (%s)" % (state.get("sourceNode"), state.get("targetNode"), {
            "drain": "a drain", "update": "KubeVirt's update", "unknown": "cause unknown"}[cause])
        if status.get("phase") == "Failed" and state.get("failureReason"):
            text += ": " + state["failureReason"]
        found.append({"cause": cause, "phase": status.get("phase"), "text": text,
                      "refused": item["metadata"].get("uid") in refused})
    return found


def rollout_problems(name, item, observed, target):
    """Why the KubeVirt or CDI resource ITEM has not finished its own update."""
    status = item.get("status") or {}
    if not status:
        return ["%s could not be read" % name]
    problems = []
    if status.get("phase") != "Deployed":
        problems.append("is %s" % status.get("phase"))
    if not status.get(target) or status.get(observed) != status[target]:
        problems.append("goes from %s to %s" % (status.get(observed), status.get(target)))
    for kind, good in (("Available", "True"), ("Progressing", "False"), ("Degraded", "False")):
        now_so = next((c for c in status.get("conditions") or [] if c.get("type") == kind), {})
        if now_so.get("status") != good:
            problems.append("%s is %s (%s)" % (kind, now_so.get("status") or "not known",
                                               now_so.get("message") or now_so.get("reason") or "no reason given"))
    return ["%s %s" % (name, ", ".join(problems))] if problems else []


def judge_kubevirt(kubevirt, cdi):
    """(exit code, level, text)"""
    problems = rollout_problems("KubeVirt", kubevirt, "observedKubeVirtVersion", "targetKubeVirtVersion")
    status = kubevirt.get("status") or {}
    if not problems:
        # KubeVirt counts them once its own update is over, and moves them then.
        old = status.get("outdatedVirtualMachineInstanceWorkloads")
        if status.get("observedDeploymentID") != status.get("targetDeploymentID"):
            problems.append("KubeVirt still rolls out")
        elif old != 0:
            problems.append("KubeVirt has not said if a guest has an old virt-launcher" if old is None
                            else "%d guests still have the old virt-launcher" % old)
    problems += rollout_problems("CDI", cdi, "observedVersion", "targetVersion")
    if problems:
        return LATER, "FAIL", "; ".join(problems)
    return 0, "PASS", "KubeVirt %s and CDI %s are rolled out, no guest has an old virt-launcher" % (
        status["observedKubeVirtVersion"], cdi["status"]["observedVersion"])


def cmd_kubevirt(args):
    code, level, text = judge_kubevirt(load(args.dir, "kubevirt.json"), load(args.dir, "cdi.json"))
    line("WARN" if args.sync and level == "FAIL" else level, "kubevirt", text)
    return code


def judge_guest(before, words_before, vmis, vmims, said, until, nodes, sync=False, refused=(), since=None):
    """(exit code, level, text). SAID: spoken(), all of it. SYNC: after the sync of a
    cluster patch, which drains no node: the guest need not move. REFUSED: refused_migrations().
    SINCE: when BEFORE was; see guest above.
    In a hop such a one is no news of the release: the operator drained a node while KubeVirt
    still replaced its own pods on another (k4all-operator #205), and KubeVirt tried again.
    That explains one or two of them, and not more than there are NODES."""
    if "items" not in vmis:
        return LATER, "FAIL", "the guest could not be read"
    vmi = the_guest(vmis)
    if not vmi:
        return NEVER, "FAIL", "the guest is lost: it has no VirtualMachineInstance"
    phase = (vmi.get("status") or {}).get("phase")
    if vmi["metadata"]["uid"] != before["metadata"]["uid"]:
        return NEVER, "FAIL", ("the guest was started again and not migrated: another "
                               "VirtualMachineInstance than before the hop (now %s)" % phase)
    if phase in ("Succeeded", "Failed"):
        return NEVER, "FAIL", "the guest is lost: it was shut down (%s)" % phase
    if not words_before:
        return NEVER, "FAIL", "no boot of the guest is known from before the hop"
    if any(line["boot"] != words_before["boot"] for line in said):
        return NEVER, "FAIL", "the guest has booted again since before the hop"
    if said and said[0]["n"] > words_before["n"]:
        return NEVER, "FAIL", "the guest's console is not known from before the first drain"
    bad = max([line["bad"] for line in said] + [sum(line["disk"] != "ok" for line in said)])
    if bad:
        return NEVER, "FAIL", ("the guest did not read back from Ceph what it wrote: %d of %d times"
                               % (bad, said[-1]["n"]))
    lines = heard_since(said, since)
    quiet, log = heard(lines, until)
    longest, start = max(quiet, default=(0, None))
    ended = longest > SILENCE and quiet[-1][0] != longest
    # one silence for each line, until the next one
    fresh = ended and seconds(lines[quiet.index((longest, start)) + 1]["at"], until) <= CATCH_UP
    if not sync and ended:
        return LATER if fresh else NEVER, "FAIL", "the guest stood still: silent for %d s from %s" % (longest, clock(start))
    moved = moves(moved_since(vmims, since), vmi["metadata"]["name"], refused)
    failed = [move["text"] for move in moved if move["phase"] == "Failed"]
    known = [move["text"] for move in moved
             if (move["phase"], move["cause"], move["refused"]) == ("Failed", "drain", True)]
    # What KubeVirt has deleted may have failed.
    cut = sum(1 for move in moved if move["phase"] in ("Succeeded", "Failed")) >= KEPT
    problems = []
    if sync:
        return judge_guest_sync(phase, moved, failed, said, quiet, longest, "items" in vmims, cut, log, fresh)
    if phase != "Running":
        problems.append("the guest is %s" % phase)
    if any(move["phase"] not in ("Succeeded", "Failed") for move in moved):
        problems.append("a migration has not ended")
    if "items" not in vmims:
        problems.append("the migrations could not be read")
    elif not moved:
        problems.append("nothing has migrated the guest")
    elif moved[-1]["phase"] == "Failed":
        problems.append("the last migration of the guest failed: %s" % failed[-1])
    if not said or longest > SILENCE:
        problems.append(MUTE)
    if problems:
        return LATER, "FAIL", "; ".join(problems)
    good = [move for move in moved if move["phase"] == "Succeeded"]
    path, causes = ", ".join(move["text"] for move in good), {move["cause"] for move in good}
    if "drain" not in causes:
        path += "; no drain had to move it"
    if len(failed) > len(known):
        path += "; before that a migration failed: " + ", ".join(failed)
    elif known:
        path += "; before that a node refused a migration (k4all-operator #205): " + ", ".join(known)
    if len(known) > nodes:
        path += "; that is more often than there are nodes"
    if cut:
        path += "; " + OLDER_GONE
    level = "WARN" if len(failed) > len(known) or len(known) > nodes or cut \
        or "unknown" in causes or "drain" not in causes else "PASS"
    return 0, level, ("migrated live and never stopped: %s; up for %s s, wrote and read back %d "
                       "times, silent for %d s at most (%d lines not saved)%s"
                       % (path, said[-1]["up"], said[-1]["n"], longest,
                          said[-1]["n"] - len({line["n"] for line in said}), log))


def judge_guest_sync(phase, moved, failed, said, quiet, longest, known, cut, log, fresh):
    """The end of judge_guest for a sync: the same guest, the same boot, no bad round. FRESH:
    the longest silence ended less than CATCH_UP seconds ago."""
    if phase != "Running" or not said or quiet[-1][0] > SILENCE:
        return LATER, "FAIL", "the guest is %s" % phase if phase != "Running" else MUTE
    if any(move["phase"] not in ("Succeeded", "Failed") for move in moved):
        return LATER, "WARN", "a migration has not ended"
    notes = [] if known else ["the migrations could not be read"]
    if failed:
        notes.append("a migration failed: %s" % ", ".join(failed))
    if cut:
        notes.append(OLDER_GONE)
    if any(move["cause"] != "update" for move in moved):
        notes.append("something else than KubeVirt's update moved it")
    if longest > SILENCE:
        notes.append("it stood still for a while")
    good = [move["text"] for move in moved if move["phase"] == "Succeeded"]
    text = "%s and never stopped; up for %s s, wrote and read back %d times, silent for %d s at most" % (
        "migrated live (%s)" % ", ".join(good) if good else "never moved", said[-1]["up"], said[-1]["n"], longest)
    return LATER if fresh else 0, "WARN" if notes else "PASS", "; ".join(notes + [text]) + log


def cmd_guest(args):
    code, level, text = judge_guest(
        load(args.dir, "guest-before.json"), newest(spoken(load(args.dir, "console-before.txt"))),
        load(args.dir, "vmis.json"), load(args.dir, "vmims.json"),
        spoken(load(args.dir, "console.log")), now(), args.nodes, args.sync,
        refused_migrations(load(args.dir, "guest-pods.json")), args.since)
    line(level, "guest", text)
    return code


def judge_guest_log(said, until, samples):
    """(level, text) of the longest time that the guest's console was late or silent, or None
    when it never was. A red `guest` can be a log that never came: then this says it. Nothing for
    a guest that booted again: it counts its lines from 1 again, and `guest` says that it did."""
    if len({line["boot"] for line in said}) != 1:
        return None
    # While a line waits no later one comes. So a log without such a silence was not late: the
    # guest's clock has jumped.
    gap = max(silences(said, [line["at"] for line in said], until))[0]
    held = [(late, at - datetime.timedelta(seconds=late)) for late, at in came_late(said) if late <= gap] \
        + [found for found in heard(said, until)[0] if found[0] > SILENCE]
    if not held:
        return None
    longest, start = max(held)
    end, read = start + datetime.timedelta(seconds=longest), {}
    for sample in samples:
        for node, containers in (sample.get("log_cpu") or {}).items():
            for container, stat in containers.items():
                read.setdefault((node, container), []).append(stat)
    told = []
    for (node, _), stats in sorted(read.items()):
        # The kernel counts the time when it ends: the first reading after it has it all.
        first = max((s for s in stats if s["at"] <= start.timestamp()), key=lambda s: s["at"], default=stats[0])
        last = min((s for s in stats if s["at"] >= end.timestamp()), key=lambda s: s["at"], default=stats[-1])
        if first["at"] >= end.timestamp() or last["at"] <= start.timestamp() or first is last:
            continue
        waited, periods, throttled = (last[key] - first[key] for key in ("throttled_usec", "nr_periods", "nr_throttled"))
        told.append("on %s the CPU limit of the container that logs it held that for %.1f s from %s to %s, in %d of %d "
                    "periods (%.1f s in all the %d s that it was read)" % (
                        node, waited / 10**6, *(clock(datetime.datetime.fromtimestamp(s["at"], datetime.timezone.utc))
                                                for s in (first, last)), throttled, periods,
                        (stats[-1]["throttled_usec"] - stats[0]["throttled_usec"]) / 10**6,
                        stats[-1]["at"] - stats[0]["at"]))
    return "PASS" if told else "WARN", "the guest's console was late or silent for %d s, until %s; %s" % (
        longest, clock(end), "; ".join(told)
        or "nobody read then how long the CPU limit held the container that logs it")


def cmd_guest_log(args):
    found = judge_guest_log(heard_since(spoken(load(args.dir, "console.log")), args.since), now(),
                            load_samples(args.dir))
    if found:
        line(found[0], "guest-log", found[1])
    return 0


# ---------------------------------------------------------------------------
# The samples
# ---------------------------------------------------------------------------
def health_quorum(checks):
    """The quorum by the words of MON_DOWN ("1/3 mons down, quorum b,c"), or None."""
    found = re.search(r"quorum ([\w,-]+)", checks.get("MON_DOWN") or "")
    return found and found.group(1).split(",")


def mon_sample(own):
    """(name, what a mon says of itself), of its `mon_status`. Raises as ceph_sample."""
    names = {mon["rank"]: mon["name"] for mon in own["monmap"]["mons"]}
    return own["name"], {"map": len(names), "state": own["state"], "epoch": own["election_epoch"],
                         "quorum": [names[rank] for rank in own["quorum"]]}


def ceph_sample(status):
    """What ceph-hop needs of `ceph status -f json`. Raises for another answer."""
    osd = status["osdmap"]
    return {"health": status["health"]["status"],
            "checks": {name: check["summary"]["message"]
                       for name, check in status["health"]["checks"].items()},
            "mons": len(status["quorum_names"]),
            "map": (status.get("monmap") or {}).get("num_mons"), "quorum": status["quorum_names"],
            "status_quorum": status["quorum_names"],
            "health_quorum": health_quorum({name: check["summary"]["message"] for name, check
                                            in status["health"]["checks"].items()}),
            "osds": osd["num_osds"],
            "up": osd["num_up_osds"], "in": osd["num_in_osds"],
            "pgs": {pg["state_name"]: pg["count"] for pg in status["pgmap"]["pgs_by_state"]}}


def cmd_sample(args):
    row = {"at": now().strftime("%Y-%m-%dT%H:%M:%SZ"), "memory_mb": None,
           "disk_free_gb": shutil.disk_usage(args.dir).free // 10**9}   # the nodes' disks are on it too
    found = re.search(r"^MemAvailable: +(\d+) kB", load("/proc", "meminfo"), re.M)
    if found:
        row["memory_mb"] = int(found.group(1)) // 1024
    if args.answers != "-":
        row["ceph"], row["mons"], row["rook"] = None, {}, None
        console = set(load(args.dir, "console.log").splitlines())
        for name in sorted(os.listdir(args.answers)):
            text = load(args.answers, name)
            console |= {said for said in text.splitlines() if CONSOLE_RE.search(said)}
            waited = log_cpu(text)
            if waited:
                row.setdefault("log_cpu", {})[name] = waited
            answer = re.search(r"^ceph (.*)", text, re.M | re.S)
            try:
                ceph = dict(ceph_sample(json.loads(answer.group(1))), asked_on=name)
                if not row["ceph"] or ceph["mons"] > row["ceph"]["mons"]:
                    row["ceph"] = ceph
            except (AttributeError, KeyError, TypeError, ValueError):
                pass    # no mon there, or none that answers: another node may
            asked = re.search(r"^rook (\{.*)", text, re.M)
            try:
                row["rook"] = json.loads(asked.group(1))
            except (AttributeError, ValueError):
                pass    # not the control plane, or the API server gave no answer
            own = re.search(r"^mon (.*)", text, re.M)
            try:
                mon, said = mon_sample(json.loads(own.group(1)))
                row["mons"][mon] = dict(said, node=name)
            except (AttributeError, KeyError, TypeError, ValueError):
                pass    # no mon there, or it only starts
        largest = max(row["mons"].values(), key=lambda mon: len(mon["quorum"]), default=None)
        if row["ceph"] and largest and len(largest["quorum"]) > row["ceph"]["mons"]:
            row["ceph"].update(mons=len(largest["quorum"]), quorum=largest["quorum"], map=largest["map"])
        path = os.path.join(args.dir, "console.log")
        with open(path + ".new", "w", encoding="utf-8") as fh:
            fh.write("".join(said + "\n" for said in sorted(console)))
        os.replace(path + ".new", path)
    with open(os.path.join(args.dir, "samples.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")
    return 0


def load_samples(directory):
    rows = []
    for text in load(directory, "samples.jsonl").splitlines():
        try:
            rows.append(json.loads(text))
        except ValueError:
            pass        # the sampler was stopped at its last line
    return rows


def unseen(times, since, until):
    """(seconds, from): the longest time between two looks."""
    marks = [since] + [t for t in times if since < t < until] + [until]
    return max((seconds(one, two), one) for one, two in zip(marks, marks[1:]))


def ceph_faults(ceph, nodes):
    """(what one node's reboot does not explain, what it explains in passing)"""
    checks, wrong, passing = ceph["checks"], [], []
    if ceph["health"] != "HEALTH_OK":
        # The noout flag for all OSDs is as good as Rook's for one host.
        names = {name for name in checks
                 if not (name == "OSDMAP_FLAGS" and checks[name] == "noout flag(s) set")}
        unknown = sorted(names - EXPECTED - PASSING - SLOW)
        failover = "MDS_ALL_DOWN" in names and not unknown
        if ceph["health"] != "HEALTH_WARN" and not failover or not checks:
            wrong.append("%s (%s)" % (ceph["health"], ", ".join(sorted(checks)) or "no reason given"))
        elif unknown:
            wrong.append(", ".join("%s (%s)" % (name, checks[name]) for name in unknown))
        passing += sorted(names & PASSING)
    # Of those that Ceph has at this look: four while Rook replaces one.
    mons = max(nodes, ceph.get("map") or 0)
    if 0 < ceph["mons"] < mons - 1:         # none: no_quorum()
        wrong.append("%d of %d mons in quorum" % (ceph["mons"], mons))
    if ceph["up"] < nodes - 1:
        wrong.append("%d of %d OSDs up" % (ceph["up"], nodes))
    if ceph["in"] != nodes:
        wrong.append("%d of %d OSDs in" % (ceph["in"], nodes))
    if not ceph["pgs"]:
        passing.append("no placement group known")
    for state in sorted(ceph["pgs"]):
        words = set(state.split("+"))
        if words & BROKEN_PG:
            wrong.append("placement groups %s" % state)
        elif "active" not in words or "stale" in words:
            passing.append("placement groups %s" % state)
    return wrong, passing


def spells(looks, until):
    """[(first bad look, last look before a good one, the good look, seconds at most)]
    of LOOKS, [(at, bad)]. BAD None is a look without an answer: it starts no spell,
    and it goes on with one, because nobody saw that it was over."""
    found, first, last, before = [], None, None, None
    for at, bad in looks:
        if bad or bad is None and first:
            first, last = first or at, at
        elif bad is not None:
            if first:
                found.append((first, last, at, seconds(before or first, at)))
            first, before = None, at
    if first:
        found.append((first, last, until, seconds(before or first, until)))
    return found


def degraded_spells(samples, until):
    """[(seconds from the first look that saw it to the last, seconds between the good
    looks around them, first look)] of each time CephFS was degraded. Without a good
    look before it nobody saw when it began: the second number is then infinite."""
    looks = [(when(row["at"]), "FS_DEGRADED" in row["ceph"]["checks"] if row.get("ceph") else None) for row in samples]
    # The last look of a spell may be one without an answer, which proves nothing.
    good = min((at for at, bad in looks if bad is False), default=until)
    return [(seconds(first, max(at for at, bad in looks if bad and first <= at <= last)),
             most if good < first else float("inf"), first)
            for first, last, _, most in spells(looks, until)]


def no_quorum(row):
    """True, False, or None when no mon answered."""
    if row.get("ceph"):
        return not row["ceph"]["mons"]
    return not any(mon["quorum"] for mon in row["mons"].values()) if row.get("mons") else None


def mon_words(samples, nodes):
    """(how often each mon told its own state and how long it was away, what became
    of each mon that is new since the hop began, or "")."""
    seen, own = {}, {}      # name -> the looks that name it, that it answered
    for row in samples:
        at, ceph = when(row["at"]), row.get("ceph") or {}
        names = set(row.get("mons") or {}) | set(ceph.get("quorum") or [])
        for name in names | set(health_quorum(ceph.get("checks") or {}) or []):
            seen.setdefault(name, []).append(at)
        for name in row.get("mons") or {}:
            own.setdefault(name, []).append(at)
    if not own:
        return "no mon told its own state, so a mon that Rook replaced would not be known", ""
    looks = [when(row["at"]) for row in samples]
    # The first ones, one for each node, are those from before the hop.
    new = sorted(sorted(seen), key=lambda name: seen[name][0])[nodes:]
    last = max(max(times) for times in seen.values())
    gone = sorted((name for name in seen if new and max(seen[name]) < last), key=lambda name: max(seen[name]))
    said = []
    for name in sorted(seen):
        times, away = own.get(name) or [], ""
        if name in gone:
            away = " (gone since %s)" % clock(max(times or seen[name]))
        elif times:
            marks = ([] if name in new else looks[:1]) + times + looks[-1:]
            missed = [(seconds(one, two), one) for one, two in zip(marks, marks[1:])
                      if any(one < at < two for at in looks) or two not in times and one != two]
            if missed:
                away = " (away for %d s at most, from %s)" % (max(missed)[0], clock(max(missed)[1]))
        said.append("%s at %s%s" % (name, len(times) or "none", away))
    if len(said) < nodes:
        said.append("%d more at none" % (nodes - len(said)))
    left, fate = list(gone), []
    for name in new:
        first, lost = clock(seen[name][0]), next((one for one in left if seen[one][0] < seen[name][0]), None)
        if lost:
            left.remove(lost)
            fate.append("Rook replaced mon %s by %s (%s first seen at %s, %s last seen at %s)" % (
                lost, name, name, first, lost, clock(max(own.get(lost) or seen[lost]))))
        elif name in gone:
            fate.append("a new mon %s appeared at %s and left again, last seen at %s" % (
                name, first, clock(max(own.get(name) or seen[name]))))
        else:
            fate.append("a new mon %s appeared at %s, and none left" % (name, first))
    return "of %d looks the mons told their own state: %s" % (len(samples), ", ".join(said)), "; ".join(fate)


def quorum_views(ceph):
    """What the answers of one look say of the quorum, when they do not agree."""
    said = ceph.get("status_quorum")
    views = [("ceph status", ceph["mons"] if said is None else len(said), said),
             ("its health", len(health_quorum(ceph["checks"]) or []), health_quorum(ceph["checks"])),
             ("the mons themselves", ceph["mons"], ceph.get("quorum"))]
    views = [(who, count, names) for who, count, names in views if names is not None or who == "ceph status"]
    if len({(count, tuple(sorted(names or []))) if said is not None else count
            for _, count, names in views}) < 2:
        return ""
    return ", ".join("%s %s" % (who, ",".join(names) if names else "%d mons" % count if count else "none")
                     for who, count, names in views)


def in_election(row):
    """What the mons' own answers of one look say of an election, or "". A mon that is
    only away does not answer, and the others agree on their quorum."""
    mons, states = row.get("mons") or {}, {}
    for name in sorted(mons):
        if mons[name].get("state") in ("electing", "probing", "synchronizing"):
            states.setdefault(mons[name]["state"], []).append(name)
    if states:
        return ", ".join("%s %s" % (", ".join(names), state) for state, names in states.items())
    if len({frozenset(mon["quorum"]) for mon in mons.values()}) > 1:
        return ", ".join("%s in %s" % (name, ",".join(mons[name]["quorum"]) or "none") for name in sorted(mons))
    return ""


def judge_ceph_hop(samples, nodes, since, until, hops=1, sync=False):
    """(exit code, level, text). SYNC: for ceph-sync, which has no limit for FS_DEGRADED."""
    if nodes < 1:       # every limit counts them, and 0 OSDs would be all of them
        return NEVER, "FAIL", "the nodes could not be read: the lab's list of them is empty, so Ceph was not judged"
    samples = [row for row in samples if since <= when(row.get("at")) <= until]
    rows = [(when(row["at"]), row["ceph"]) for row in samples if row.get("ceph")]
    if not rows:
        return NEVER, "FAIL", "nobody saw Ceph during the hop"
    problems, seen, slow = {}, {}, {}
    dark, start = unseen([at for at, _ in rows], since, until)
    if dark > UNSEEN:
        problems["no mon answered for %d s from %s" % (dark, clock(start))] = ""
    told, lost = [], spells([(when(row["at"]), no_quorum(row)) for row in samples], until)
    for first, last, _, most in lost:
        if seconds(first, last) > PASSING_LIMIT:
            problems.setdefault("the mons had no quorum for more than %d s" % PASSING_LIMIT, " from " + clock(first))
        told.append("no quorum of the mons at %s, for %d s at most" % (
            clock(first) if first == last else "%s to %s" % (clock(first), clock(last)), most))
    total, limit = sum(seconds(first, good) for first, _, good, _ in lost), nodes * hops * NO_QUORUM_LIMIT
    if total > limit:
        problems["the mons had no quorum for %d s in all, more than %d" % (total, limit)] = ""
    if len(lost) > 1:
        told.append("%d times without a quorum, %d s in all" % (len(lost), total))
    told += ["at %s the quorum was, by %s" % (clock(at), quorum_views(ceph))
             for at, ceph in rows if quorum_views(ceph)]
    elections = ["%s (%s)" % (clock(when(row["at"])), in_election(row)) for row in samples if in_election(row)]
    if elections:
        told.append("%d look%s while the mons elected or one joined: %s" % (
            len(elections), "s"[:len(elections) - 1], ", ".join(elections[:TOLD])
            + (", and %d more" % (len(elections) - TOLD) if elections[TOLD:] else "")))
    degraded = degraded_spells(samples, until)
    if degraded:
        least, most, first = max(degraded)
        told.append("FS_DEGRADED %s for %d%s %s" % (
            "once," if len(degraded) == 1 else "%d times, the longest" % len(degraded), least,
            " s or more, from before the first look at" if most == float("inf") else " to %d s from" % most, clock(first)))
    for least, _, first in [] if sync else degraded:
        if least > DEGRADED_LIMIT:
            problems.setdefault("FS_DEGRADED for more than %d s" % DEGRADED_LIMIT, " from " + clock(first))
        elif least > DEGRADED_WARN:
            slow.setdefault("FS_DEGRADED for more than %d s" % DEGRADED_WARN, " from " + clock(first))
    words, replaced = mon_words(samples, nodes)
    told = ([replaced] if replaced else []) + told + [words]
    looks = [(when(row["at"]), ceph_faults(row["ceph"], nodes)[1] if row.get("ceph") else None) for row in samples]
    flaps, names = spells(looks, until), dict(looks)
    for first, last, _, _ in flaps:
        if seconds(first, last) > PASSING_LIMIT:
            problems.setdefault("%s for more than %d s" % (names[first][0], PASSING_LIMIT), " from " + clock(first))
    total = sum(seconds(first, good) for first, _, good, _ in flaps)
    if total > PASSING_LIMIT * nodes * hops:
        problems["%s came and went: %d s in all, more than %d" % (
            ", ".join(sorted({names[first][0] for first, _, _, _ in flaps})), total, PASSING_LIMIT * nodes * hops)] = ""
    for index, (at, ceph) in enumerate(rows):
        for text in ceph_faults(ceph, nodes)[0]:
            problems.setdefault(text, " at " + clock(at))
        # Until the next look: so long it was so at most.
        lasted = seconds(at, rows[index + 1][0] if index + 1 < len(rows) else until)
        for name in ceph["checks"]:
            seen[name] = seen.get(name, 0) + lasted
            if name in SLOW:
                slow.setdefault("%s (%s)" % (name, ceph["checks"][name]), " at " + clock(at))
    if problems:
        return NEVER, "FAIL", "; ".join([text + at for text, at in problems.items()] + told)
    return 0, "WARN" if slow or replaced else "PASS", (
        "%s%d looks, %d s apart at most: %snever less than %d mons and %d OSDs of %d; %s"
        % ("".join([text + at + "; " for text, at in slow.items()] + [text + "; " for text in told]),
           len(rows), dark, "else " if lost else "",
           min((ceph["mons"] for _, ceph in rows if ceph["mons"]), default=0), min(ceph["up"] for _, ceph in rows), nodes,
           ", ".join("%s %d s" % item for item in sorted(seen.items())) or "no warning"))


def cmd_ceph_hop(args):
    code, level, text = judge_ceph_hop(load_samples(args.dir), args.nodes, when(args.since), now(), args.hops)
    line(level, "ceph-hop", text)
    return code


def how_many(message):
    """The number with which one of Ceph's warnings begins. Without one: any number."""
    found = re.match(r"\d+", str(message))
    return int(found[0]) if found else float("inf")


def judge_crashes(said, dumps, since, count):
    """(level, text). SAID: {name: message} of Ceph's own warnings. DUMPS: the lines of
    crash-dumps.txt. COUNT: how many nodes there are."""
    new, old, unread, nodes = [], [], [], []
    for text in dumps:
        found = DUMP_RE.search(text)
        if text.startswith("## "):
            nodes.append(text[3:])
        elif text == "not read":
            unread += nodes[-1:]
        elif found:
            at = "%sT%sZ" % found.groups()
            (new if when(at) >= since else old).append("%s at %s" % (nodes[-1], at))
    counted = sum(how_many(said[name]) for name in CRASHED if name in said)

    def named(found):
        return ", ".join(found[:NAMED]) + (" and %d more" % len(found[NAMED:]) if found[NAMED:] else "")
    told = ["%s (%s)" % (name, said[name]) for name in CRASHED if name in said]
    parts = ["Ceph says " + ", ".join(told)] if told else []
    parts += ["Ceph counts more of them than there are dumps"] if counted > len(old + new) else []
    parts += ["%d since the guest was ready: %s" % (len(new), named(new))] if new else []
    parts += ["the crash dumps on %s could not be read" % ", ".join(unread)] if unread else []
    parts += ["%d before that, of the older release: %s" % (len(old), named(old))] if old else []
    parts += [] if len(nodes) == count else [
        "%s of %d nodes was asked for its crash dumps" % (len(nodes) or "none", count)]
    return ("WARN" if new or unread or len(nodes) != count or counted > len(old) else "PASS",
            "crashes of Ceph: " + ("; ".join(parts) or "none, on %d nodes" % len(nodes)))


def cmd_ceph_crash(args):
    ceph = (load(args.dir, "cephcluster.json").get("status") or {}).get("ceph") or {}
    looks = [(row.get("ceph") or {}).get("checks") or {} for row in load_samples(args.dir)] + [
        {name: (check or {}).get("message") for name, check in (ceph.get("details") or {}).items()}]
    said = {}
    for name, message in ((name, look[name]) for look in looks for name in look):
        # Rook's last look can be older than one of the sampler: the highest number counts
        said[name] = max(said.get(name, message), message, key=how_many)
    level, text = judge_crashes(said, load(args.dir, "crash-dumps.txt").splitlines(), when(args.since), args.nodes)
    line(level, "ceph-crash", text)
    return 0


def judge_ceph_sync(samples, nodes, since, until, changed):
    """(exit code, level, text). CHANGED: the cluster patch changes Rook or Ceph."""
    code, level, text = judge_ceph_hop(samples, nodes, since, until, sync=True)
    notes = []
    rows = [(when(row["at"]), row["ceph"]) for row in samples if row.get("ceph") and since <= when(row["at"]) <= until]
    for name in ("MON_DOWN", "OSD_DOWN"):
        notes += ["%s for more than %d s from %s" % (name, RESTART_LIMIT, clock(first))
                  for first, last, _, _ in spells([(at, name in ceph["checks"]) for at, ceph in rows], until)
                  if seconds(first, last) > RESTART_LIMIT]
    warned = sorted({name for _, ceph in rows for name in ceph["checks"]} - HISTORY)
    if not changed and warned:
        notes.append("the cluster patch does not change Rook or Ceph, and: %s" % ", ".join(warned))
    text = text.replace("during the hop", "during the sync")
    if code or not notes:
        return code, level, text
    return 0, "WARN", "%s%s; %s" % ("; ".join(notes), UNTESTED, text)


def rook_pins(manifest):
    """(Rook's version, Ceph's) of a ReleaseManifest, without the v"""
    comp = ((manifest.get("spec") or {}).get("components") or {}).get("rook-ceph") or {}
    return str(comp.get("version") or "").lstrip("v"), str(comp.get("image") or "").partition("@")[0].rpartition(":")[2].lstrip("v")


def cmd_ceph_sync(args):
    changed = rook_pins(load(args.dir, "releasemanifest-before.json")) != rook_pins(load(args.dir, "releasemanifest.json"))
    code, level, text = judge_ceph_sync(load_samples(args.dir), args.nodes, when(args.since), now(), changed)
    line(level, "ceph-sync", text)
    return code


def rollout_of_ceph(cluster, daemons, manifest):
    """({daemon: why Rook is not done with it}, the other reasons, how many daemons there
    are). Rook writes both versions on the Deployment of each daemon."""
    rook, ceph = rook_pins(manifest)
    behind, problems, count = {}, [], 0
    for item in daemons.get("items") or []:
        labels, name = item["metadata"].get("labels") or {}, item["metadata"]["name"]
        if "ceph-version" not in labels:
            continue
        count += 1
        old = [] if labels["ceph-version"].partition("-")[0] == ceph else ["Ceph %s" % labels["ceph-version"]]
        old += [] if str(labels.get("rook-version")).lstrip("v") == rook else ["Rook %s" % labels.get("rook-version")]
        wrong = ["has %s" % " and ".join(old)] if old else []
        wrong += [] if (item.get("status") or {}).get("availableReplicas") else ["does not run"]
        if wrong:
            behind[name] = " and ".join(wrong)
    if not count:
        problems.append("no daemon of Ceph could be read")
    status = cluster.get("status") or {}
    found = (status.get("version") or {}).get("version")
    if str(found).partition("-")[0] != ceph:
        problems.append("the CephCluster says %s" % found)
    # Ceph's own count: a daemon that runs with another version than its Deployment says.
    overall = ((status.get("ceph") or {}).get("versions") or {}).get("overall") or {}
    counted = [(name.partition(" (")[0].replace("ceph version ", ""), overall[name]) for name in sorted(overall)]
    if not counted:
        problems.append("Ceph's count of its versions could not be read")
    elif [version.partition("-")[0] for version, _ in counted] != [ceph]:
        problems.append("Ceph counts %s" % ", ".join("%s with %s" % (many, version) for version, many in counted))
    if not status.get("phase"):
        problems.append("the CephCluster says no phase")
    elif status["phase"] != "Ready":
        problems.append("the CephCluster is %s: %s" % (status["phase"], status.get("message")))
    elif status.get("observedGeneration") != cluster["metadata"].get("generation"):
        problems.append("Rook has not finished with the last change of the CephCluster")
    # A second mgr that is not there at all: Ceph is healthy without it.
    wanted = ((cluster.get("spec") or {}).get("mgr") or {}).get("count") or 0
    if sum((item["metadata"].get("labels") or {}).get("app") == "rook-ceph-mgr" for item in daemons.get("items") or []) < wanted:
        problems.append("fewer than %d mgr have a Deployment" % wanted)
    return behind, problems, count


def rook_lines(text, since):
    """[(time, who, what, level)] of the lines of Rook's operator in TEXT that say what went wrong
    or what has to wait, from SINCE on and since it began again the last time: what it said before
    that is over. Each node keeps the logs of the pods that ran there."""
    found = set()
    for match in ROOK_RE.finditer(text):
        at, what = when("%sT%sZ" % match.group(1, 2)), " ".join(match.group(5).split())
        if what.endswith("] reconciling ceph cluster"):
            since = max(since, at)
        elif match.group(4) not in NO_REASON and (match.group(3) in "WE" or " not " in what):
            found.add((at, match.group(4), what, match.group(3)))
    return sorted(one for one in found if one[0] >= since)


def said_of(name, spoken):
    """What Rook said last of the daemon NAME (rook-ceph-osd-1): it writes OSD 1, osd.1 or
    mon "a". Else its last warning or error at all, which can hold up every daemon."""
    kind, _, own = name.replace("rook-ceph-", "", 1).partition("-")
    about = re.compile(r"(%s|\b%s[ .]\"?%s)(?![\w-])" % (re.escape(name), re.escape(kind), re.escape(own or kind)), re.I)
    of_it = [one for one in spoken if about.search(one[2])]
    last = (of_it or [one for one in spoken if one[3] in "WE"])[-1:]
    if not last:
        return "Rook says nothing of it since it began again"
    [(at, who, what, _)] = last
    return "Rook said %sat %s: %s: %s" % ("" if of_it else "nothing of it, and last ", clock(at), who, what[:400])


def cmd_ceph_rollout(args):
    manifest = load(args.dir, "releasemanifest.json")
    behind, problems, count = rollout_of_ceph(load(args.dir, "cephcluster.json"), load(args.dir, "daemons.json"), manifest)
    text = "Rook %s and Ceph %s" % rook_pins(manifest)
    after = "" if args.after is None else " %d s after the end of the %s" % (args.after, args.of)
    if not behind and not problems:
        line("PASS", "ceph-rollout", "%d daemons have %s, and Rook is done%s"
             % (count, text, after and ", at most" + after))
        return 0
    if args.late:
        said = load(args.dir, "rook-said.txt")
        spoken = rook_lines(said, when(args.since))
        if not ROOK_RE.search(said):
            problems.append("Rook's log could not be read")
        else:
            behind = {name: "%s (%s)" % (why, said_of(name, spoken)) for name, why in behind.items()}
    problems = ["%s %s" % item for item in behind.items()] + problems
    # Without the seconds while it goes on: the log of the job has a line only when something changed.
    line("FAIL", "ceph-rollout", "Rook is not done%s, and all must have %s: %s"
         % (after if args.late else "", text, "; ".join(problems)))
    return NEVER if args.late else LATER


def lasted(looks, until):
    """(seconds at least, seconds at most) of the spells of LOOKS in all. The least ends with
    a look that saw it: one without an answer proves nothing."""
    found = spells(looks, until)
    return (sum(seconds(first, max(at for at, bad in looks if bad and first <= at <= last)) for first, last, _, _ in found),
            sum(most for _, _, _, most in found))


def wait_before(looks, first):
    """What k4all's operator said of its wait for Rook from the cordon before the one at FIRST
    until that one, or "". Only an operator that has this wait says it."""
    after = max((i for i, (at, said) in enumerate(looks) if said and at < first and said["cordoned"]), default=-1)
    own = [(at, said and ((said.get("upgrade") or {}).get("message") or "")) for at, said in looks[after + 1:] if at < first]
    waited = [one for one in own if one[1] and WAIT_RE.search(one[1])]
    if not waited:
        return ""
    least, most = lasted([(at, None if text is None else bool(WAIT_RE.search(text))) for at, text in own], first)
    return ", after the operator had waited for Rook for %d to %d s, and said at %s: %s" % (
        least, most, clock(waited[-1][0]), waited[-1][1])


def judge_cordons(samples, since, until):
    """(level, text), or None when no CephCluster said a phase."""
    looks = [(when(row["at"]), row["rook"]) for row in samples if "rook" in row and since <= when(row["at"]) <= until]
    answers = [said for _, said in looks if said]
    if looks and not answers:
        return "WARN", "nobody knows whether Rook was at work when a node was cordoned: no answer of the API server in %d looks" % len(looks)
    if not any(one.get("phase") for said in answers for one in said["clusters"]):
        return None

    def work(said):
        return ["%s %s: %s" % (one["name"], one["phase"], one.get("message")) for one in said["clusters"]
                if one.get("phase") == "Progressing"]
    met, later, times = [], [], [at for at, _ in looks]
    for node in sorted({name for said in answers for name in said["cordoned"]}):
        for first, last, _, _ in spells([(at, said and node in said["cordoned"]) for at, said in looks], until):
            # With the look before and the one after, which end the time that both were so.
            own = looks[max(0, times.index(first) - 1):times.index(last) + 2]
            both = [(at, said and node in said["cordoned"] and work(said)) for at, said in own]
            busy = [text for _, texts in both for text in texts or []]
            if not busy:
                continue
            told = "%s from %s, for %d to %d s (%s)" % ((node, clock(first)) + lasted(
                [(at, None if said is None else bool(texts)) for (at, said), (_, texts) in zip(own, both)], until)
                + (", then ".join(dict.fromkeys(busy)),))
            if not dict(both)[first]:
                later.append(told)
                continue
            # The look before, and no older one: Rook can have been done since, and begun again.
            before = own[0][1] if own[0][0] < first else None
            met.append(told + ("" if before and work(before) else ", and nobody saw which came first")
                       + wait_before(looks, first))
    text = ["cordoned while Rook was at work: " + one for one in met]
    if met:
        text += ["Rook began after the cordon: " + one for one in later]
    elif later:
        text = ["Rook was not at work when a node was cordoned, in %d looks" % len(answers),
                "it began after the cordon: " + ", and of ".join(later)]
    else:
        text = ["no node was cordoned while Rook was at work, in %d looks" % len(answers)]
    if len(answers) < len(looks):
        text.append("%d of %d looks had no answer of the API server" % (len(looks) - len(answers), len(looks)))
    return "WARN" if met else "PASS", "; ".join(text)


def cmd_ceph_cordon(args):
    found = judge_cordons(load_samples(args.dir), when(args.since), now())
    if found:
        line(found[0], "ceph-cordon", found[1])
    return 0


def judge_memory(samples, since, until):
    """(exit code, level, text)"""
    rows = [(row["memory_mb"], when(row.get("at"))) for row in samples if row.get("memory_mb")]
    if not rows:
        return NEVER, "FAIL", "the free memory of the nodes' machine was not recorded"
    dark, start = unseen([at for _, at in rows], since, until)
    if dark > MEMORY_UNSEEN:
        return NEVER, "FAIL", ("the free memory of the nodes' machine is not known for %d s from %s"
                               % (dark, clock(start)))
    least, at = min(rows)
    return 0, "WARN" if least < MEMORY_LOW else "PASS", (
        "at least %d MB of the nodes' machine stayed free (at %s)" % (least, clock(at)))


def cmd_memory(args):
    code, level, text = judge_memory(load_samples(args.dir), when(args.since), now())
    line(level, "memory", text)
    return code


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, run in (("setup", cmd_setup), ("ceph", cmd_ceph), ("guest-ready", cmd_guest_ready),
                      ("kubevirt", cmd_kubevirt), ("guest", cmd_guest), ("guest-log", cmd_guest_log),
                      ("ceph-hop", cmd_ceph_hop), ("memory", cmd_memory),
                      ("ceph-rollout", cmd_ceph_rollout), ("ceph-sync", cmd_ceph_sync), ("ceph-crash", cmd_ceph_crash),
                      ("ceph-cordon", cmd_ceph_cordon),
                      ("sample", cmd_sample)):
        p = sub.add_parser(name)
        p.set_defaults(run=run)
        p.add_argument("dir")
        if name in ("guest", "kubevirt"):
            p.add_argument("--sync", action="store_true")
        if name == "guest-ready":
            p.add_argument("--stays", action="store_true")
        if name in ("setup", "ceph", "ceph-hop", "ceph-sync", "guest", "ceph-crash"):
            p.add_argument("--nodes", type=int, required=True)
        if name not in ("guest-ready", "kubevirt", "guest", "guest-log", "ceph-rollout", "sample"):
            p.add_argument("--since", required=True)
        if name == "ceph-rollout":
            p.add_argument("--after", type=int)
            p.add_argument("--of", default="hop")
            p.add_argument("--late", action="store_true")
        if name in ("guest", "guest-log", "ceph-rollout"):
            p.add_argument("--since")
        if name == "ceph-hop":
            p.add_argument("--hops", type=int, default=1)
        if name == "sample":
            p.add_argument("answers")
    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
