#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Ceph and the guest of the lab's cluster, read from what lab-workloads.sh
saved in DIR: kubectl's own answers.

    lab-workload-checks.py setup DIR --nodes N --since T
    lab-workload-checks.py ceph DIR --nodes N --since T
    lab-workload-checks.py guest-ready DIR
    lab-workload-checks.py guest DIR

setup: exit 0 once Ceph is healthy and KubeVirt is deployed, in emulation.
ceph: Ceph is healthy, with an OSD on each of N nodes, by what Rook saw after T
(cephcluster.json, osds.json). As the operator's readiness check, it accepts a
HEALTH_WARN that only says that something crashed or was slow before: a WARN here.

guest-ready: the guest runs, can migrate, and its console speaks.
guest: after the hop. guest-before.json and console-before.txt are from before,
vmis.json, vmims.json and console.txt from now. The guest must have moved, not
started again:
  - the same VirtualMachineInstance (a new start makes a new one), Running;
  - the same boot, which the guest says itself, on its console, just now;
  - a migration that a drain asked for (KubeVirt writes the drained node on it)
    has succeeded. One that KubeVirt's own update asked for does not count;
  - it can still write to its disk on Ceph.

Exit 0 when it is so, 10 while it may still come, 1 when it never will. The last
line is the check, as node-checks.py prints them: PASS, WARN or FAIL, name, text.
"""

import argparse
import datetime
import json
import os
import re
import sys

LATER, NEVER = 10, 1
# What the operator's gate lets go on 3 nodes: cephHealthAllowlist in its
# internal/readiness/rules/ceph.yaml. All of it is history.
HISTORY = {"RECENT_CRASH", "RECENT_MGR_MODULE_CRASH", "BLUESTORE_SLOW_OP_ALERT"}
BY_DRAIN = "kubevirt.io/evacuationMigration"
CONSOLE_RE = re.compile(r"k4all-lab-guest boot=([0-9a-f-]{36}) up=(\d+) disk=(\w+)")


def load(directory, name):
    try:
        with open(os.path.join(directory, name), encoding="utf-8", errors="replace") as fh:
            return json.load(fh) if name.endswith(".json") else fh.read()
    except (OSError, ValueError):
        return {} if name.endswith(".json") else ""


def line(level, name, text):
    print("%-4s %-18s %s" % (level, name, text))


def when(stamp):
    try:
        return datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return datetime.datetime.fromtimestamp(0, datetime.timezone.utc)


def is_true(status, kind):
    return any(c.get("type") == kind and c.get("status") == "True"
               for c in status.get("conditions") or [])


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


def last_words(text):
    """(boot, seconds up, disk) from the newest line of the guest, or None."""
    found = CONSOLE_RE.findall(text)
    return found[-1] if found else None


def the_guest(vmis):
    return next(iter(vmis.get("items") or []), None)


def cmd_guest_ready(args):
    vmi = the_guest(load(args.dir, "vmis.json"))
    status = (vmi or {}).get("status") or {}
    words = last_words(load(args.dir, "console.txt"))
    problems = []
    if status.get("phase") != "Running":
        problems.append("the guest is %s" % (status.get("phase") or "not there"))
    elif not is_true(status, "LiveMigratable"):
        why = [c.get("message") for c in status.get("conditions") or [] if c.get("type") == "LiveMigratable"]
        problems.append("the guest cannot migrate: %s" % (why[0] if why else "KubeVirt has not said"))
    if not words:
        problems.append("the guest says nothing on its console")
    elif words[2] != "ok":
        problems.append("the guest cannot write to its disk")
    if problems:
        line("FAIL", "guest-before", "; ".join(problems))
        return LATER
    line("PASS", "guest-before", "runs on %s and can migrate" % status.get("nodeName"))
    return 0


def moves(vmims, vmi_name):
    """[(drained node or "", source, target)] of the migrations that succeeded, oldest
    first, and the number of those that go on."""
    done, active = [], 0
    for item in sorted(vmims.get("items") or [], key=lambda i: i["metadata"].get("creationTimestamp") or ""):
        if (item.get("spec") or {}).get("vmiName") != vmi_name:
            continue
        status = item.get("status") or {}
        state = status.get("migrationState") or {}
        if status.get("phase") == "Succeeded":
            done.append(((item["metadata"].get("annotations") or {}).get(BY_DRAIN) or "",
                         state.get("sourceNode"), state.get("targetNode")))
        elif status.get("phase") != "Failed":
            active += 1
    return done, active


def judge_guest(before, words_before, vmis, vmims, words):
    """(exit code, level, text)"""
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
    if words and words[0] != words_before[0]:
        return NEVER, "FAIL", "the guest has booted again since before the hop"
    done, active = moves(vmims, vmi["metadata"]["name"])
    problems = []
    if phase != "Running":
        problems.append("the guest is %s" % phase)
    if active:
        problems.append("a migration has not ended")
    if "items" not in vmims:
        problems.append("the migrations could not be read")
    elif not any(drained for drained, _, _ in done):
        problems.append("no drain has migrated the guest (%d other migrations)" % len(done))
    if not words:
        problems.append("the guest says nothing on its console: it does not run")
    elif words[2] != "ok":
        problems.append("the guest cannot write to its disk on Ceph")
    if problems:
        return LATER, "FAIL", "; ".join(problems)
    path = ", ".join("%s -> %s%s" % (source, target, "" if drained else " (not by a drain)")
                     for drained, source, target in done)
    return 0, "PASS", "migrated live and never stopped: %s; up for %s s" % (path, words[1])


def cmd_guest(args):
    code, level, text = judge_guest(
        load(args.dir, "guest-before.json"), last_words(load(args.dir, "console-before.txt")),
        load(args.dir, "vmis.json"), load(args.dir, "vmims.json"),
        last_words(load(args.dir, "console.txt")))
    line(level, "guest", text)
    return code


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, run in (("setup", cmd_setup), ("ceph", cmd_ceph), ("guest-ready", cmd_guest_ready),
                      ("guest", cmd_guest)):
        p = sub.add_parser(name)
        p.set_defaults(run=run)
        p.add_argument("dir")
        if name in ("setup", "ceph"):
            p.add_argument("--nodes", type=int, required=True)
            p.add_argument("--since", required=True)
    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
