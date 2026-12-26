#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The rules of the golden disks (lab-golden.sh): which set may be used, and
when a cluster that started from one is really up.

    lab-golden.py key SET < ASSETS          print the key of SET
    lab-golden.py find ROOT SET KEY_FILE    is there a set that may be used
    lab-golden.py seal DIR KEY_FILE         DIR is complete: write golden.json
    lab-golden.py booted DIR                the nodes run since they were started

SET is RELEASE/SIZE/WORKLOADS, as v2.7.7/lab-3node/ceph-vm, and with -cilium after it
for a cluster with Cilium in place of Calico. It is the disks of one whole cluster,
joined and settled, that was shut down cleanly.

key: everything the disks depend on. ASSETS: "NAME DIGEST" of each file of the
release, a line each. Exit 1 when the ISOs or their digests are not there.

find: print a JSON object, {"used", "set", "built", "reason", "warn", "dir"}. Exit 0
when ROOT has the set, whole, with this key and not too old; else 1, and reason says
why not. warn: the set is there and is refused, so somebody must repair it. Without
such a set there is nothing to repair.

seal: writes golden.json, last and in one step: a set without it is half-written.
Exit 1 when DIR has not the disks of every node.

booted: DIR has boots.txt (a line per node: NAME BOOT_ID BOOT_TIME, the time in
seconds), nodes.json and pods.json. The API still has the state from before the
shutdown, where all was Ready. Exit 0 when every node is Ready in its boot of
now, and no running container is older than that boot.
"""

import argparse
import datetime
import json
import os
import re
import sys
import time

# Raise it when lab-cluster.sh up, lab-workloads.sh setup or lab-golden.sh leave
# something else on the disks: every older set is then stale.
FORMAT = 1
# The certificates of a cluster last a year, and one that is off renews none.
MAX_DAYS = 180
SET_RE = re.compile(r"^(v\d+\.\d+\.\d+)/(lab-[23]node)/(none|ceph-vm)(?:-(cilium))?$")
SEAL = "golden.json"


def load(*path):
    try:
        with open(os.path.join(*path), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def make_key(name, assets):
    """Raises ValueError without a digest for every part of both ISOs."""
    match = SET_RE.match(name)
    if not match:
        raise ValueError("not a set of golden disks: %s" % name)
    release, size, workloads, cni = match.groups()
    isos = {}
    for line in assets:
        asset, _, digest = line.strip().partition(" ")
        if re.match(r"k4all-(bootstrap|worker)-%s-x86_64\.iso\.zst" % re.escape(release), asset):
            if not re.match(r"^sha256:[0-9a-f]{64}$", digest):
                raise ValueError("%s has no digest" % asset)
            isos[asset] = digest
    for kind in ("bootstrap", "worker"):
        if not any(asset.startswith("k4all-%s-" % kind) for asset in isos):
            raise ValueError("%s has no %s ISO" % (release, kind))
    # With Calico there is no "cni": the sets from before Cilium have none.
    return {"format": FORMAT, "release": release, "size": size, "workloads": workloads,
            "isos": isos, **({"cni": cni} if cni else {})}


def files(directory):
    return {name: os.path.getsize(os.path.join(directory, name))
            for name in sorted(os.listdir(directory)) if not name.startswith(SEAL)}


def expected(key):
    """The disks of a whole set."""
    nodes = ("control", "worker1", "worker2")[:3 if key["size"] == "lab-3node" else 2]
    disks = ("disk", "data") if key["workloads"] == "ceph-vm" else ("disk",)
    return {"%s.%s.qcow2" % (node, disk) for node in nodes for disk in disks}


def refusal(directory, name, key, now):
    """Why the set in this directory may not be used; "" when it may."""
    if not os.path.isdir(directory):
        return "there are no golden disks of %s" % name
    seal = load(directory, SEAL)
    if not seal.get("files"):
        return "the golden disks of %s are half-written" % name
    if seal["key"] != key:
        parts = [part for part in key if seal["key"].get(part) != key[part]]
        return "the golden disks of %s are stale: other %s" % (name, ", ".join(parts) or "key")
    if seal["files"] != files(directory):
        return "the golden disks of %s are damaged: a file is missing or has another size" % name
    days = (now - seal["builtAt"]) / 86400
    if days > MAX_DAYS:
        return "the golden disks of %s are too old: %d days" % (name, days)
    return ""


def cmd_key(args):
    try:
        print(json.dumps(make_key(args.set, sys.stdin)))
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


def cmd_find(args):
    directory = os.path.join(args.root, args.set)
    reason = refusal(directory, args.set, load(args.key), time.time())
    built = load(directory, SEAL).get("builtAt")
    print(json.dumps({
        "used": not reason, "set": args.set, "reason": reason, "dir": directory,
        "warn": bool(reason) and os.path.isdir(directory),
        "built": None if built is None else
        datetime.datetime.fromtimestamp(built, datetime.timezone.utc).strftime("%Y-%m-%d")}))
    return 1 if reason else 0


def cmd_seal(args):
    path = os.path.join(args.dir, SEAL)
    seal = {"key": load(args.key), "builtAt": int(time.time()), "files": files(args.dir)}
    if set(seal["files"]) != expected(seal["key"]):
        print("not the disks of every node: %s" % ", ".join(seal["files"]), file=sys.stderr)
        return 1
    with open(path + ".new", "w", encoding="utf-8") as fh:
        json.dump(seal, fh, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    os.rename(path + ".new", path)
    return 0


def seconds(stamp):
    return datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def boot_waits(boots, nodes, pods):
    """What still has the state from before the start. boots: {node: (id, time)}"""
    waits, there = [], set()
    for node in nodes:
        name, status = node["metadata"]["name"], node.get("status") or {}
        there.add(name)
        ready = any(c["type"] == "Ready" and c["status"] == "True"
                    for c in status.get("conditions") or [])
        if name not in boots:
            waits.append("%s: not started" % name)
        elif (status.get("nodeInfo") or {}).get("bootID") != boots[name][0]:
            waits.append("%s: its kubelet has not reported since the start" % name)
        elif not ready:
            waits.append("%s: not Ready" % name)
    waits += ["%s: not in the cluster" % name for name in boots if name not in there]
    if not pods:
        waits.append("no pods")
    old = 0
    for pod in pods:
        since = boots.get((pod.get("spec") or {}).get("nodeName"), ("", 0))[1]
        old += any(seconds(c["state"]["running"]["startedAt"]) < since
                   for c in (pod.get("status") or {}).get("containerStatuses") or []
                   if (c.get("state") or {}).get("running"))
    if old:
        waits.append("%d pods still as before the start" % old)
    return waits


def cmd_booted(args):
    with open(os.path.join(args.dir, "boots.txt"), encoding="utf-8") as fh:
        boots = {name: (boot, int(since)) for name, boot, since in map(str.split, fh)}
    waits = boot_waits(boots, load(args.dir, "nodes.json").get("items") or [],
                       load(args.dir, "pods.json").get("items") or [])
    if waits:
        print("waiting for: " + "; ".join(waits))
    return 1 if waits else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, run, arguments in (("key", cmd_key, ("set",)), ("find", cmd_find, ("root", "set", "key")),
                                 ("seal", cmd_seal, ("dir", "key")), ("booted", cmd_booted, ("dir",))):
        p = sub.add_parser(name)
        p.set_defaults(run=run)
        for argument in arguments:
            p.add_argument(argument)
    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
