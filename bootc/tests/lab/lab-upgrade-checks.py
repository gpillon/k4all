#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""What a hop through the operator's ClusterUpgrade looks like, read from what
lab-cluster-upgrade.sh saved in DIR (clusterupgrade.json, nodes.json,
pdbs.json: kubectl's own answers).

    lab-upgrade-checks.py can-start DIR --target V --graph-url URL --nodes N
                          --start V [--cluster-release P]
    lab-upgrade-checks.py readiness DIR --when before|after --nodes N
                          [--target V] [--previous CHECKED_AT]
    lab-upgrade-checks.py state DIR --target V
    lab-upgrade-checks.py cluster DIR --target V --nodes N

can-start: exit 0 once the operator has read the graph at URL, offers V, and
every node has said its type and that it runs START; and with P, the cluster patch that
the cluster was synced to, that its manifest (releasemanifest.json) is the one of P. Else
exit 10 and what is missing.

readiness: the report that the check-readiness annotation asked for. Exit 10
while there is no answer newer than CHECKED_AT; 0 when nothing would stop the
drain of any of the N nodes; 1 with every finding that would.

state: the upgrade in one line. Exit 0 when it is over and the cluster runs V,
10 while it goes on, 11 while a node waits for an answer nobody will give, 12
when it has failed.

cluster: the end of the hop: the ClusterUpgrade, the nodes, and that no
PodDisruptionBudget would hold the next drain. Exit 1 when a check fails. Then one line
`component` for each component that the release changes (releasemanifest-before.json
and releasemanifest.json), as after a sync: a WARN when this cluster does not have it,
because then a green hop says nothing about it.

Checks are printed as node-checks.py does: PASS, WARN or FAIL, name, text.
"""

import argparse
import json
import os
import sys

GOING, BLOCKED, FAILED = 10, 11, 12
PREFIX = "k4all.magesgate.com/"
CHECK_READINESS = PREFIX + "check-readiness"
# What the operator and k4all-upgrade take away when a hop ends.
LEFTOVERS = [PREFIX + name for name in
             ("upgrade-target", "upgrade-cordoned", "upgrade-phase", "upgrade-in-progress",
              "draining")]


def read(directory, name):
    try:
        with open(os.path.join(directory, name), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def upgrade(directory):
    """The ClusterUpgrade: its metadata, spec and status."""
    cu = read(directory, "clusterupgrade.json")
    return cu.get("metadata") or {}, cu.get("spec") or {}, cu.get("status") or {}


def condition(status, kind):
    return next((c for c in status.get("conditions") or [] if c.get("type") == kind), {})


def items(directory, name):
    return read(directory, name).get("items") or []


def line(level, name, text):
    print("%-4s %-18s %s" % (level, name, text))
    return level != "FAIL"


def verdict(name, problems, fine):
    return line("FAIL", name, "; ".join(problems)) if problems else line("PASS", name, fine)


def missing(found, wanted):
    return [] if len(found) == wanted else ["%d nodes of %d" % (len(found), wanted)]


def cmd_can_start(args):
    _, _, status = upgrade(args.dir)
    waits = []
    if condition(status, "GraphAvailable").get("status") != "True" \
            or status.get("graphUrl") != args.graph_url:
        waits.append("the operator has not read the graph: %s"
                     % (condition(status, "GraphAvailable").get("message") or "no answer"))
    elif args.target not in [r.get("version") for r in status.get("availableReleases") or []]:
        waits.append("%s is not among the available releases" % args.target)
    nodes = items(args.dir, "nodes.json")
    waits += missing(nodes, args.nodes)
    for node in nodes:
        annotations = node["metadata"].get("annotations") or {}
        waits += ["%s has no %s annotation" % (node["metadata"]["name"], key)
                  for key in ("release", "node-type") if not annotations.get(PREFIX + key)]
        if annotations.get(PREFIX + "release", args.start) != args.start:
            waits.append("%s runs %s, not %s" % (node["metadata"]["name"],
                                                 annotations[PREFIX + "release"], args.start))
    if args.cluster_release:
        tag = ((read(args.dir, "releasemanifest.json").get("spec") or {}).get("osImage") or {}).get("imageTag")
        if tag != args.cluster_release:
            waits.append("the cluster has the manifest of %s, not of %s" % (tag, args.cluster_release))
    if waits:
        print("; ".join(waits))
        return GOING
    return 0


def finding(where, item):
    obj = item.get("object") or {}
    name = "/".join(x for x in (obj.get("namespace"), obj.get("name")) if x)
    return "%s: %s %s: %s" % (where, item.get("kind"), name, item.get("message"))


def cmd_readiness(args):
    meta, _, status = upgrade(args.dir)
    report = status.get("readiness") or {}
    if not meta or CHECK_READINESS in (meta.get("annotations") or {}) \
            or not report.get("checkedAt") or report["checkedAt"] == args.previous:
        print("no answer yet")
        return GOING
    places = [("cluster", report.get("cluster"))] + [
        (node.get("name"), node.get("findings")) for node in report.get("nodes") or []]
    problems = [finding(where, item) for where, found in places for item in found or []
                if item.get("severity") == "Blocks"]
    blocks = (report.get("summary") or {}).get("blocks") or 0
    if blocks and not problems:
        problems.append("%d blockers" % blocks)
    if not report.get("dryRun"):
        problems.append("the check tried no eviction")
    problems += ["the report has " + text for text in missing(report.get("nodes") or [], args.nodes)]
    if args.target and report.get("release") != args.target:
        problems.append("the report is for %s, not %s" % (report.get("release"), args.target))
    rules = condition(status, "RulesInvalid")
    if rules.get("status") == "True":
        problems.append("rules that did not run: %s" % rules.get("message"))
    ok = verdict("readiness-" + args.when, problems, "nothing stops a drain on %d nodes: %s"
                 % (len(report.get("nodes") or []), report.get("message") or "no finding"))
    return 0 if ok else 1


def cmd_state(args):
    meta, spec, status = upgrade(args.dir)
    if spec.get("targetRelease") != args.target \
            or status.get("observedGeneration") != meta.get("generation"):
        print("the operator has not seen the target yet")
        return GOING
    phase = status.get("phase")
    text = "%s: %s" % (phase, status.get("message") or "")
    if phase == "Failed":
        print(text)
        return FAILED
    if phase == "Succeeded" and status.get("currentRelease") == args.target:
        print(text)
        return 0
    blocked = condition(status, "Blocked")
    if blocked.get("status") == "True" \
            and blocked.get("reason") in ("DrainBlocked", "WaitingForApproval"):
        print("%s: %s" % (blocked["reason"], "; ".join(
            finding(node.get("name"), item) for node in status.get("nodes") or []
            for item in node.get("blockers") or []) or blocked.get("message")))
        return BLOCKED
    print(text)
    return GOING


def cluster_upgrade_problems(meta, status, target, nodes):
    problems = missing(status.get("nodes") or [], nodes)
    if status.get("phase") != "Succeeded":
        problems.append("phase %s: %s" % (status.get("phase"), status.get("message")))
    if status.get("currentRelease") != target:
        problems.append("current release %s" % status.get("currentRelease"))
    if status.get("observedGeneration") != meta.get("generation"):
        problems.append("the status is older than the spec")
    problems += ["%s: %s on %s %s" % (n.get("name"), n.get("phase"), n.get("release"),
                                      n.get("message") or "")
                 for n in status.get("nodes") or []
                 if n.get("phase") != "Done" or n.get("release") != target]
    if condition(status, "Blocked").get("status") == "True":
        problems.append("still Blocked: %s" % condition(status, "Blocked").get("message"))
    problems += ["%s on %s: %s" % (r.get("remediation"), (r.get("target") or {}).get("name"),
                                   r.get("phase"))
                 for r in status.get("remediations") or []
                 if r.get("phase") in ("Applying", "Applied", "Restoring", "Failed")]
    return problems


def node_problems(node):
    meta = node["metadata"]
    ready = condition(node.get("status") or {}, "Ready").get("status")
    problems = [] if ready == "True" else ["not Ready"]
    if (node.get("spec") or {}).get("unschedulable"):
        problems.append("cordoned")
    marks = dict(meta.get("labels") or {}, **(meta.get("annotations") or {}))
    problems += [key + " is still set" for key in LEFTOVERS if key in marks]
    return ["%s: %s" % (meta["name"], ", ".join(problems))] if problems else []


def pdb_problems(pdb):
    """A budget with pods that lets none go: the next drain would never end."""
    status = pdb.get("status") or {}
    if not status.get("expectedPods") or status.get("disruptionsAllowed"):
        return []
    return ["%s/%s allows no disruption (%s healthy, %s needed, %s pods)"
            % (pdb["metadata"]["namespace"], pdb["metadata"]["name"], status.get("currentHealthy"),
               status.get("desiredHealthy"), status["expectedPods"])]


def pins(manifest):
    return {name: (str((comp or {}).get("version") or ""), str((comp or {}).get("image") or ""))
            for name, comp in ((manifest.get("spec") or {}).get("components") or {}).items()}


def say_components(directory):
    """Whether each one runs in its new version is the check `components` of a node."""
    now = read(directory, "releasemanifest.json")
    old, new = pins(read(directory, "releasemanifest-before.json")), pins(now)
    if not old or not new:
        line("WARN", "component", "which components the release changes, and which of them this cluster has, "
             "could not be read")
        return
    states = (now.get("status") or {}).get("components") or {}
    for name in sorted(name for name in new if new[name] != old.get(name)):
        state = (states.get(name) or {}).get("state")
        what = "%s %s -> %s: " % (name, old.get(name, ("none",))[0], new[name][0])
        if state == "Installed":
            line("PASS", "component", what + "installed")
        else:
            line("WARN", "component", what + "not installed on this cluster (%s), not compared" % state)


def cmd_cluster(args):
    meta, _, status = upgrade(args.dir)
    ok = verdict("cluster-upgrade", cluster_upgrade_problems(meta, status, args.target, args.nodes),
                 "Succeeded, %d nodes, each Done on %s" % (args.nodes, args.target))
    nodes = items(args.dir, "nodes.json")
    problems = [p for node in nodes for p in node_problems(node)] + missing(nodes, args.nodes)
    ok &= verdict("nodes", problems, "%d nodes, each Ready and not cordoned" % len(nodes))
    pdbs = read(args.dir, "pdbs.json")
    problems = [p for pdb in pdbs.get("items") or [] for p in pdb_problems(pdb)]
    if "items" not in pdbs:
        problems.append("the budgets could not be read")
    ok &= verdict("pdb", problems, "%d PodDisruptionBudgets, none would hold a drain"
                  % len(pdbs.get("items") or []))
    say_components(args.dir)
    return 0 if ok else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, run in (("can-start", cmd_can_start), ("readiness", cmd_readiness),
                      ("state", cmd_state), ("cluster", cmd_cluster)):
        p = sub.add_parser(name)
        p.set_defaults(run=run)
        p.add_argument("dir")
        p.add_argument("--target", default="", required=name != "readiness")
        if name != "state":
            p.add_argument("--nodes", type=int, required=True)
        if name == "can-start":
            p.add_argument("--start", required=True)
            p.add_argument("--graph-url", required=True)
            p.add_argument("--cluster-release", default="")
        if name == "readiness":
            p.add_argument("--when", choices=("before", "after"), required=True)
            p.add_argument("--previous", default="")
    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
