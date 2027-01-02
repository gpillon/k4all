#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Write OUT/result.json, the answer of a lab scenario with a cluster.

    lab-result.py OUT CLUSTER_DIR --scenario S --version V --size SIZE
                  --exit-code RC --seconds N [--fault F] [--start V --graph FILE]
                  [--image V [--sync-red]] [--workloads W] [--cni CNI] [--given FILE]

A job on another machine reads it from the run's artifact lab-SCENARIO, or
lab-hop-from-START for each hop of a run with several (`release-planner.py lab`
does). The fields, all always there but the last
group:

  scenario          install | hop | sync (which adds fields: lab-sync.sh)
  version           the release under test; for a hop, the candidate
  fault             what was broken on purpose, or none
  size, nodes       lab-3node | lab-3small | lab-2node | lab-3control, and how many nodes that is. A
                    cluster of lab-3control has the checks "controls-first",
                    "controls-before", "controls", "api-address", "etcd-members",
                    "ingress-nodes" and "etcd-pods" too, the last never red, and with the
                    fault etcd-stays-away "etcd-next" (lab-control-checks.py)
  cni               cilium, only when the cluster was made with it: then the cluster
                    has the checks "cni" and "cni-..." too (lab-cni-checks.py)
  passed            the verdict: true only when every step and check was good. With
                    a fault never, and the exit code is then 1. When what it must
                    turn red (MUST_BE_RED) is not, a line of failures says so: it
                    "broke nothing" when that check was good, and "proved nothing"
                    when it gave no verdict, as in a run that ended before it
  failures          why not, one line each; [] when passed
  seconds           the whole scenario
  download_seconds  the ISOs; null when it did not get there, or needed none
  install_seconds   from the first installer's start until every node is Ready;
                    null when they never were, or when nothing was installed
  install_stalls    the installs that stood still at Switch Root, and what was
                    done (one key pressed on the VM's keyboard, a new start),
                    one line each; [] when none did
  checks            [{node, name, result, text}]: node is control, worker1,
                    worker2, control2, control3 or cluster; result is PASS, WARN or FAIL. The hop
                    has the cluster checks "memory", "drain-blocked",
                    "approval-wait" (one for each time), and "old-image",
                    "old-image-unseen" and "old-image-avc" (the new components on
                    the nodes with the old image), and with workloads
                    "ceph-rollout" (Rook is done with every daemon) and
                    "ceph-settled" (the wait for Ceph before the node checks, never
                    red), "ceph", "ceph-hop" (Ceph during the hop), "ceph-cordon" (a
                    node that was cordoned while Rook was at work, never red),
                    "ceph-crash", "kubevirt", "guest", and "guest-log" when the
                    guest's console came late (what held it, never red)

  a hop and a sync:
  golden            the golden disks it looked for: {used, set, built, reason, warn}.
                    set is RELEASE/SIZE/WORKLOADS[-cilium], built a date or null, reason
                    why they were not used, warn whether they should have been: a
                    set that is there or was promised, and is no good. null when
                    it looked for none
  graph_sha256      of the upgrade graph that the run gave to the lab
  boot_seconds      from the start of the golden disks until the cluster ran;
                    null without them

  a hop only:
  start             the release or the cluster patch that the cluster hopped from
  image, sync       only when that is a cluster patch: the release whose image the
                    nodes had then, which they were installed from, and the
                    result.json of the sync that came first, with its own checks and
                    times. When that is not passed there was no hop, and the
                    failures are its own: nothing here is about the version
  digest            the image under test, the candidate's index digest
  path              the hops, ending with the candidate
  hop_seconds       from targetRelease until the ClusterUpgrade has Succeeded;
                    null when it did not
  node_hops         [{role, seconds}] in upgrade order, from the cordon until
                    the operator let the node go; of the last hop
  workloads         none | ceph-vm: Ceph, and a guest that must migrate
  workloads_seconds until Ceph and KubeVirt were healthy; null when they never
                    were, or without workloads
  least_memory_mb   the least free memory of the machine that ran the nodes,
                    looked at every 10 s; null when it was not recorded
  migrations        [{by, seconds}] of the guest, those that succeeded, without
                    those of a sync before the hop: by is drain, update (KubeVirt's
                    own) or unknown
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import sys

CHECK_RE = re.compile(r"^(PASS|WARN|FAIL) +([\w-]+) +(.*)$")
# The check that each fault of lab-inputs.sh must turn red, and where: on the cluster
# or on the last node. no-join has none: the nodes are never all Ready. The text of
# the red is not looked at: that check can be red for another reason too.
MUST_BE_RED = {
    "no-join": None,
    "stuck-pdb": ("cluster", "readiness-before"),
    "failed-unit": ("last", "systemd"),
    "ceph-unhealthy": ("cluster", "ceph"),
    "lost-vmi": ("cluster", "guest"),
    "old-image": ("cluster", "old-image"),
    "hold": ("cluster", "sync"),
    "wrong-sha256": ("cluster", "sync"),
    "cilium-agent": ("cluster", "cni"),
    "etcd-away": ("cluster", "etcd-members"),
    "address-away": ("cluster", "api-address"),
    "etcd-stays-away": ("cluster", "etcd-members"),     # and etcd-next says what the hop did
}


def lines(*path):
    try:
        with open(os.path.join(*path), encoding="utf-8", errors="replace") as fh:
            return fh.read().splitlines()
    except OSError:
        return []


def load(*path):
    try:
        with open(os.path.join(*path), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def node_hops(out):
    """How long each node was in its hop, from the ClusterUpgrade."""
    status = load(out, "evidence", "cluster", "clusterupgrade.json").get("status") or {}
    rows = []
    for node in status.get("nodes") or []:
        try:
            first, last = (datetime.datetime.fromisoformat(node[key].replace("Z", "+00:00"))
                           for key in ("startedAt", "completedAt"))
        except (KeyError, AttributeError, ValueError):
            continue
        if last >= first:
            rows.append({"role": node.get("role"), "seconds": int((last - first).total_seconds())})
    return rows


def time(text):
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))


def seconds_between(first, last):
    return int((time(last) - time(first)).total_seconds())


def migrations(out, since):
    """SINCE: when the guest was ready for the hop, or None."""
    rows = []
    for item in load(out, "evidence", "cluster", "vmims.json").get("items") or []:
        status, marks = item.get("status") or {}, item["metadata"].get("annotations") or {}
        state = status.get("migrationState") or {}
        if status.get("phase") != "Succeeded":
            continue
        try:
            seconds = seconds_between(state["startTimestamp"], state["endTimestamp"])
            if since and time(state["endTimestamp"]) <= time(since):
                continue
        except (KeyError, AttributeError, ValueError):
            seconds = None
        rows.append({"by": "drain" if marks.get("kubevirt.io/evacuationMigration") else
                     "update" if "kubevirt.io/workloadUpdateMigration" in marks else "unknown",
                     "seconds": seconds})
    return rows


def least_memory(out):
    found = []
    for text in lines(out, "evidence", "cluster", "samples.jsonl"):
        try:
            found.append(json.loads(text)["memory_mb"])
        except (KeyError, TypeError, ValueError):
            pass
    return min((mb for mb in found if mb), default=None)


def sync_before(out, patch, red):
    """The result.json of the sync that brought the cluster to PATCH. RED: it did not."""
    found = load(out, "sync", "result.json")
    if not isinstance(found.get("passed"), bool):
        found, red = {"version": patch}, True
    if red:
        found = dict(found, passed=False, failures=found.get("failures") or ["it left no reason, see the job's log"])
    return found


def not_by_the_fault(fault, nodes, times, checks, failures):
    """[] when what FAULT must turn red is red, else a line that says so. Of a check
    that ran twice (ceph) the last one counts: the fault came between."""
    if not MUST_BE_RED[fault]:
        what = "the join of the last node"
        result = "FAIL" if any(re.match(r"not \d+ Ready nodes", line) for line in failures) \
            else "PASS" if "install" in times else None
    else:
        node, what = MUST_BE_RED[fault]
        node = node if node == "cluster" else nodes[-1] if nodes else None
        result = next((check["result"] for check in reversed(checks)
                       if (check["node"], check["name"]) == (node, what)), None)
    if result == "FAIL":
        return []
    return ["the fault %s %s" % (fault, "broke nothing: %s is not red" % what if result else
                                 "proved nothing: there is no verdict of %s" % what)]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("out")
    parser.add_argument("state")
    for name in ("scenario", "version", "size"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--exit-code", type=int, required=True)
    parser.add_argument("--seconds", type=int, required=True)
    parser.add_argument("--fault", default="none")
    parser.add_argument("--start")
    parser.add_argument("--image")
    parser.add_argument("--sync-red", action="store_true")
    parser.add_argument("--graph")
    parser.add_argument("--path", default="")
    parser.add_argument("--workloads", default="none")
    parser.add_argument("--cni", default="calico")
    parser.add_argument("--given")
    args = parser.parse_args(argv)

    times = dict(line.split() for line in lines(args.state, "times"))
    nodes = lines(args.state, "nodes")
    failures, checks = lines(args.state, "failures"), []
    for node in nodes + ["cluster"]:
        for line in lines(args.out, "evidence", node, "checks.txt"):
            match = CHECK_RE.match(line)
            if not match:
                continue
            checks.append(dict(zip(("node", "result", "name", "text"), (node,) + match.groups())))
            if match.group(1) == "FAIL":
                failures.append("%s: %s" % (node, line))
    broken = args.fault != "none"
    sync = None
    if args.start and args.image not in (None, args.start):
        sync = sync_before(args.out, args.start, args.sync_red)
    if sync and not sync["passed"]:
        failures = ["the sync to %s, before the hop: %s" % (args.start, text) for text in sync["failures"]]
    elif broken:
        failures += not_by_the_fault(args.fault, nodes, times, checks, failures)
    passed = args.exit_code == 0 and not broken
    if not passed and not failures:
        failures = ["see the job's log"]
    result = {"scenario": args.scenario, "version": args.version, "fault": args.fault,
              "size": args.size,
              "nodes": len(nodes), "passed": passed, "seconds": args.seconds,
              "failures": [] if passed else failures, "checks": checks,
              "install_stalls": lines(args.state, "stalls")}
    if args.cni != "calico":
        result["cni"] = args.cni
    looks = args.start or args.scenario == "sync"       # for golden disks
    for what in ("download", "install") + (("boot",) if looks else ()) + (
            ("workloads", "hop") if args.start else ()):
        result[what + "_seconds"] = int(times[what]) if what in times else None
    if looks:
        golden = load(args.state, "golden.json")
        golden.pop("dir", None)
        result["golden"] = golden or None
    if args.given:
        with open(args.given, "rb") as fh:
            result["graph_sha256"] = hashlib.sha256(fh.read()).hexdigest()
    if args.start:
        releases = load(args.graph).get("releases") or []
        result.update(
            workloads=args.workloads,
            migrations=migrations(args.out, next(iter(lines(args.state, "watched-since")), None)),
            least_memory_mb=least_memory(args.out),
            start=args.start, path=args.path.split(), node_hops=node_hops(args.out),
            digest=next((r.get("indexDigest") for r in releases
                         if r.get("version") == args.version), None))
    if sync:
        result.update(image=args.image, sync=sync)
    with open(os.path.join(args.out, "result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2)
    return int(broken)


if __name__ == "__main__":
    sys.exit(main())
