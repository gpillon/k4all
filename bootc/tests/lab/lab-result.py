#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Write OUT/result.json, the answer of a lab scenario with a cluster.

    lab-result.py OUT CLUSTER_DIR --scenario S --version V --size SIZE
                  --exit-code RC --seconds N [--fault F] [--start V --graph FILE]

A job on another machine reads it from the run's artifact lab-SCENARIO
(`release-planner.py lab` does). The fields, all always there but the last
group:

  scenario          install | hop | sync (which adds fields: lab-sync.sh)
  version           the release under test; for a hop, the candidate
  fault             what was broken on purpose, or none
  size, nodes       lab-3node | lab-2node, and how many nodes that is
  passed            the verdict: true only when every step and check was good
  failures          why not, one line each; [] when passed
  seconds           the whole scenario
  download_seconds  the ISOs; null when it did not get there
  install_seconds   from the first installer's start until every node is Ready;
                    null when they never were
  checks            [{node, name, result, text}]: node is control, worker1,
                    worker2 or cluster; result is PASS, WARN or FAIL

  a hop only:
  start             the release the nodes were installed from
  digest            the image under test, the candidate's index digest
  path              the hops, ending with the candidate
  hop_seconds       from targetRelease until the ClusterUpgrade has Succeeded;
                    null when it did not
  node_hops         [{role, seconds}] in upgrade order, from the cordon until
                    the operator let the node go; of the last hop
"""

import argparse
import datetime
import json
import os
import re
import sys

CHECK_RE = re.compile(r"^(PASS|WARN|FAIL) +([\w-]+) +(.*)$")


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
    parser.add_argument("--graph")
    parser.add_argument("--path", default="")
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
    passed = args.exit_code == 0
    if not passed and not failures:
        failures = ["see the job's log"]
    result = {"scenario": args.scenario, "version": args.version, "fault": args.fault,
              "size": args.size,
              "nodes": len(nodes), "passed": passed, "seconds": args.seconds,
              "failures": [] if passed else failures, "checks": checks}
    for what in ("download", "install") + (("hop",) if args.start else ()):
        result[what + "_seconds"] = int(times[what]) if what in times else None
    if args.start:
        releases = load(args.graph).get("releases") or []
        result.update(
            start=args.start, path=args.path.split(), node_hops=node_hops(args.out),
            digest=next((r.get("indexDigest") for r in releases
                         if r.get("version") == args.version), None))
    with open(os.path.join(args.out, "result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2)


if __name__ == "__main__":
    sys.exit(main())
