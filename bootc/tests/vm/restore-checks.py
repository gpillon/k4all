#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""What a restore has to bring back, read from the cluster (k4all#572). Used by
restore-test.sh.

    restore-checks.py facts < objects           {fact: value}, as JSON
    restore-checks.py changed INSTALLED BEFORE [FACT ...]
    restore-checks.py compare BEFORE AFTER

facts: ``objects`` is what kubectl prints with -o json, one document after the other:
the ClusterConfig, the ReleaseManifest, the nodes, the workloads, and the object
that the test made. A fact is one line for a person: "setting nodes.kubelet.maxPods".
Exit 1 when the ClusterConfig or the ReleaseManifest is not there.

changed: exit 0 when each FACT (default: CHANGES) has another value in BEFORE than in
INSTALLED. Else the test would prove nothing, and it says which one has not.

compare: every fact that differs, with its value before the backup and after the
restore. Exit 0: none does. Exit 1: a setting, the release or an object of the user
differs, and nobody brings that back. Exit 3: only what the operator still works on can
differ: components, workloads, the node. An installation writes each setting, and a
cluster leaves out those that are not set: false, empty or not there. Such a
difference counts too, and all of them are one line, below the real ones.
"""

import argparse
import json
import sys

# What the test changes before the backup (restore-test.sh, change()).
CHANGES = ("setting features.virt.enabled", "setting nodes.kubelet.maxPods", "component kubevirt",
           "object configmap k4all-restore-test/kept")
# The facts that settle by themselves, by their first word.
SETTLES = ("component", "workload", "node")
GONE = "not there"
NOT_SET = (GONE, "false", "", "{}", "[]")
# In which order a person reads them, by their first word.
ORDER = ("setting", "release", "object", "component", "node", "workload")


def documents(text):
    """The items of all JSON documents of ``text``."""
    decoder, found, at = json.JSONDecoder(), [], 0
    text = text.strip()
    while at < len(text):
        doc, at = decoder.raw_decode(text, at)
        found += doc["items"] if doc.get("kind", "").endswith("List") else [doc]
        while at < len(text) and text[at].isspace():
            at += 1
    return found


def flat(value, name):
    """{name of each leaf below ``name``: its value}. A list is one value."""
    if not isinstance(value, dict) or not value:
        return {name: value if isinstance(value, str) else json.dumps(value, sort_keys=True)}
    found = {}
    for key, inner in value.items():
        found.update(flat(inner, "%s.%s" % (name, key) if not name.endswith(" ") else name + key))
    return found


def facts_of(items):
    """{fact: value}. ValueError without a ClusterConfig or a ReleaseManifest."""
    found, kinds = {}, set()
    for item in items:
        kind, meta = item["kind"], item["metadata"]
        kinds.add(kind)
        place = "/".join(filter(None, (meta.get("namespace"), meta["name"])))
        if kind == "ClusterConfig":
            found.update(flat(item["spec"], "setting "))
        elif kind == "ReleaseManifest":
            found.update(flat(item["spec"], "release "))
            for name, state in ((item.get("status") or {}).get("components") or {}).items():
                found["component " + name] = " ".join(
                    filter(None, (state.get("state"), state.get("installedVersion"))))
        elif kind == "Node":
            found["node maxPods"] = item["status"]["capacity"]["pods"]
            found["node kubelet"] = item["status"]["nodeInfo"]["kubeletVersion"]
        elif kind in ("Deployment", "DaemonSet", "StatefulSet"):
            found["workload %s %s" % (kind, place)] = ", ".join(
                each["image"] for each in item["spec"]["template"]["spec"]["containers"])
        else:
            found["object %s %s" % (kind.lower(), place)] = "%s, uid %s" % (
                json.dumps(item.get("data"), sort_keys=True), meta["uid"])
    gone = {"ClusterConfig", "ReleaseManifest"} - kinds
    if gone:
        raise ValueError("the cluster has no %s" % " and no ".join(sorted(gone)))
    return found


def differences(before, after):
    """[(fact, value before, value after)]"""
    return [(name, before.get(name, GONE), after.get(name, GONE))
            for name in sorted(set(before) | set(after), key=lambda name: (ORDER.index(name.split()[0]), name))
            if before.get(name) != after.get(name)]


def short(value):
    return value if len(value) <= 160 else value[:157] + "..."


def read(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def cmd_facts(_):
    try:
        print(json.dumps(facts_of(documents(sys.stdin.read())), indent=1, sort_keys=True))
    except (ValueError, KeyError, TypeError) as exc:
        print("cannot read the cluster: %s" % exc, file=sys.stderr)
        return 1
    return 0


def cmd_changed(args):
    old, new = read(args.installed), read(args.before)
    code = 0
    for name in args.facts or CHANGES:
        was, now = old.get(name, GONE), new.get(name, GONE)
        same = was == now
        print("%s %s: %s as installed, %s before the backup"
              % ("✗ not changed:" if same else "✓ changed:", name, short(was), short(now)))
        code = 1 if same else code
    return code


def cmd_compare(args):
    before = read(args.before)
    found = differences(before, read(args.after))
    unset = [name for name, was, now in found if was in NOT_SET and now in NOT_SET]
    for name, was, now in found:
        if name not in unset:
            print("✗ %s: %s before the backup, %s after the restore" % (name, short(was), short(now)))
    if unset:
        print("✗ not set, before and after, and written in another way: %s"
              % ", ".join(name.partition(" ")[2] for name in unset))
    if not found:
        print("✓ all %d facts are as before the backup" % len(before))
        return 0
    return 3 if all(name.split()[0] in SETTLES for name, _, _ in found) else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("facts").set_defaults(run=cmd_facts)
    for name, first, second, run in (("changed", "installed", "before", cmd_changed),
                                     ("compare", "before", "after", cmd_compare)):
        command = sub.add_parser(name)
        command.add_argument(first)
        command.add_argument(second)
        if name == "changed":
            command.add_argument("facts", nargs="*", metavar="fact")
        command.set_defaults(run=run)
    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
