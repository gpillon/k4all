#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The components of a new release on the nodes that still have the old image.

    lab-old-image-checks.py look FACTS ANSWER TIME
                                        one look: what kubectl said of the nodes, the pods and
                                        the release manifest when it was asked at TIME, as a
                                        row of FACTS/old-image.jsonl
    lab-old-image-checks.py check OUT   judge the rows, after the hop

In a hop the bootstrap node goes first, and then syncs the release manifest: from then on
the other nodes run the new components on the old image, each until its own reboot. Nothing
waits for them: the operator may cordon the next node two seconds after the sync, and does
not ask whether every pod runs. So lab-old-image.sh looks during the whole hop, and holds
nothing up. This judges its rows, for each node from the sync until its reboot. Every pod
counts but the lab's own (k4all-lab-*) and those of Jobs. The checks, as node-checks.py
prints them:

  old-image         FAIL, with the component, the pod, the node and the reason:
                      a pod was not Ready there for longer than LIMIT, all in all;
                      or it had an error, and was not Ready for longer than ERROR, when the
                      node went down: a node may have less time than LIMIT;
                      or one of its containers was started again RESTARTS times;
                      or a DaemonSet that ran there had no pod there for longer than LIMIT.
                    WARN, when nobody knows: no look at a node for longer than UNSEEN (no
                    answer, a node that is not Ready, or the one who looks is gone), or it was
                    away for longer than AWAY; the sync, a node or its reboot is in no look; a
                    pod had too little time, and no other old node had the same one Ready; or
                    a DaemonSet has a new pod, and none came to an old node.
                    What is on the list LATE is told, and is neither.
  old-image-unseen  WARN: the other new pods that ran on no old node, so nobody saw them
                    there. Where a pod of a Deployment runs is chance. No line without any.
  old-image-avc     the SELinux denials on the old image since the sync, but for those that
                    the old release's allow-list has, and those that the same boot had before:
                    WARN, with the node, the time and what was denied. WARN too when they
                    could not be read.

Exit 1 when one is FAIL.
"""

import argparse
import datetime
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ALLOW = os.path.join(HERE, "..", "vm", "avc-allow.txt")
# Seconds. In the first three hops that were read, v2.7.2 to v2.8.0, the slowest pod took 164,
# nearly all of it the download of its image, and a node pulls one image after the other. A node
# had the old image for 10 to 25 minutes after the sync.
LIMIT = 600
# An error that a start gets over, as a mount that comes a moment too early, is gone by then.
ERROR = 150
RESTARTS = 3
# What is not Ready says since when. So a failed look or two hide nothing.
UNSEEN = 120
# As in lab-cni-checks.py: a reboot took 147 to 209.
AWAY = 600
# The components that may only be ready once the last node has the new image, each with the
# reason: {name in the release manifest: reason}. None needed it so far, and an entry has a
# price: during a hop a user does not have that component on those nodes either.
LATE = {}
# What a container that only starts says. Every other word is an error.
STARTS = ("ContainerCreating", "PodInitializing", "Pending", "not Ready")
# A probe that has no answer yet is part of a start too.
NO_ERROR = ("Unhealthy", "ProbeWarning")
SHOWN = 8       # pods in one line


def load(name, *path):
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(HERE, *path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    dont, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = dont
    return module


sc = load("lab_sync_checks", "lab-sync-checks.py")
nc = sc.nc


def when(stamp):
    return datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def clock(second):
    return datetime.datetime.fromtimestamp(second, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------------------
# look
# ---------------------------------------------------------------------------
def node_of(spec):
    """Where a pod runs, or must run: a DaemonSet names the node of each of its pods."""
    if spec.get("nodeName"):
        return spec["nodeName"]
    wanted = ((spec.get("affinity") or {}).get("nodeAffinity") or {}).get(
        "requiredDuringSchedulingIgnoredDuringExecution") or {}
    return next((field["values"][0] for term in wanted.get("nodeSelectorTerms") or []
                 for field in term.get("matchFields") or [] if field.get("key") == "metadata.name"), None)


def why_not(status):
    """Why a pod is not Ready, in its containers' own words."""
    last = "Pending" if not status.get("containerStatuses") else "not Ready"
    for one in (status.get("initContainerStatuses") or []) + (status.get("containerStatuses") or []):
        state = one.get("state") or {}
        waiting, ended = state.get("waiting") or {}, state.get("terminated") or {}
        if waiting.get("reason") and waiting["reason"] not in STARTS:
            return " ".join(("%s: %s" % (waiting["reason"], waiting.get("message") or one.get("name"))).split())[:300]
        if ended.get("exitCode"):
            return "%s ended with exit code %s" % (one.get("name"), ended["exitCode"])
        if waiting.get("reason"):
            last = waiting["reason"]
    return last


def pod_row(pod, parts):
    """What a look keeps of a pod; None for one that is no component's, or is done."""
    meta, spec, status = pod["metadata"], pod.get("spec") or {}, pod.get("status") or {}
    owner = next((o for o in meta.get("ownerReferences") or [] if o.get("controller")), {})
    # What has a controller and failed gets another pod: that one counts.
    if meta["namespace"].startswith("k4all-lab") or owner.get("kind") == "Job" or not node_of(spec) \
            or status.get("phase") == "Succeeded" or status.get("phase") == "Failed" and owner:
        return None
    labels = meta.get("labels") or {}
    template = labels.get("pod-template-hash")
    kind, of = owner.get("kind") or "Pod", owner.get("name") or meta["name"]
    if kind == "ReplicaSet" and template and of.endswith("-" + template):
        kind, of = "Deployment", of[:-len(template) - 1]
    what = sorted("%s=%s" % (c.get("name"), c.get("image")) for which in ("initContainers", "containers")
                  for c in spec.get(which) or [])
    what = hashlib.sha256("\n".join([meta["namespace"]] + what).encode()).hexdigest()[:12]
    ready = next((c for c in status.get("conditions") or [] if c.get("type") == "Ready"), {})
    row = {"id": meta["uid"], "name": meta["name"], "node": node_of(spec), "of": "%s %s" % (kind, of),
           "part": "/".join(sc.owner_of(pod, parts)) or meta["namespace"],
           "rev": labels.get("controller-revision-hash") or template or what, "what": what,
           "ready": ready.get("status") == "True",
           "since": ready.get("lastTransitionTime") or meta["creationTimestamp"],
           "restarts": {c["name"]: c.get("restartCount") or 0 for c in status.get("containerStatuses") or []}}
    if not row["ready"]:
        row["why"] = why_not(status)
    if meta.get("deletionTimestamp"):
        row["going"] = True
    return row


def row_of(doc, at):
    """One look. Raises for an answer that has not all of it."""
    kinds = {}
    for item in doc["items"]:
        kinds.setdefault(item["kind"], []).append(item)
    [manifest] = kinds["ReleaseManifest"]
    parts = manifest["spec"]["components"]
    changed = {(one or {}).get("lastTransitionTime")
               for one in ((manifest.get("status") or {}).get("components") or {}).values()}
    row = {"at": at, "release": manifest["spec"]["osImage"]["imageTag"], "changed": sorted(filter(None, changed)),
           "nodes": {}, "pods": [found for pod in kinds["Pod"] for found in [pod_row(pod, parts)] if found]}
    for node in kinds["Node"]:
        status = node["status"]
        row["nodes"][node["metadata"]["name"]] = {
            "boot": status["nodeInfo"]["bootID"],
            "ready": any(c["type"] == "Ready" and c["status"] == "True" for c in status["conditions"]),
            "release": (node["metadata"].get("annotations") or {}).get(sc.PREFIX + "release")}
    return row


def cmd_look(args):
    text = nc.read(args.answer, "")
    try:
        row = row_of(json.loads(text), args.time)
    except (ValueError, KeyError, TypeError, AttributeError) as err:
        row = {"at": args.time, "no": "no answer from the API server" if not text else
               "not a whole answer (%s)" % type(err).__name__}
    with open(os.path.join(args.dir, "old-image.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")
    return 0


# ---------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------
class Window:
    """The time of a node between a sync and its reboot into the image of that release.
    FIRST: the first look after the sync; END: the first one after the reboot, or None."""

    def __init__(self, looks, host, name, first, end):
        self.host, self.name, self.first, self.end = host, name, first, end
        here = [look["nodes"].get(host) or {} for look in looks]
        self.release = here[first].get("release") or "the old release"
        self.new = looks[first]["release"]
        self.before = looks[first - 1]["second"]
        self.looks = range(first, len(looks) if end is None else end)
        # What the API says of the pods of a node that is not Ready is old.
        self.good = [i for i in self.looks if here[i].get("ready")]
        self.boots = {here[i]["boot"] for i in self.looks if here[i].get("boot")}


def windows_of(looks, names):
    """([Window], the names that are in no look). A node's own release changes at the end of
    its hop, after the reboot, and the bootstrap node's only after its sync. So one that did
    not reboot between the sync and that change had the new image already."""
    hosts = {node["boot"]: host for look in looks for host, node in look["nodes"].items()}
    known = {hosts[boot]: name for name, boot in names.items() if boot in hosts}
    found = []
    for first in range(1, len(looks)):
        if looks[first]["release"] == looks[first - 1]["release"]:
            continue
        for host, name in known.items():
            boots = [(look["nodes"].get(host) or {}).get("boot") for look in looks]
            done = next((i for i in range(first, len(looks)) if nc.same_version(
                (looks[i]["nodes"].get(host) or {}).get("release"), looks[first]["release"])), None)
            last = len(looks) - 1 if done is None else done
            boot = [i for i in range(first + 1, last + 1) if boots[i] and boots[i] not in (boots[i - 1], None)]
            if done is None or boot:
                found.append(Window(looks, host, name, first, boot[-1] if done is not None else None))
    return found, sorted(set(names) - set(known.values()))


def holes(looks, rows, window):
    """What nobody saw of a node in its WINDOW."""
    said = []
    # The components say when they were changed. The first of them after the last look at the
    # old manifest is just after the sync. Nobody can sync while the API server is away.
    first = looks[window.first]["second"]
    begun = min([t for t in looks[window.first]["changed"] if window.before < t < first], default=first)
    if not window.good:
        return ["%s was never seen Ready after the sync" % window.name]
    points = [begun] + [looks[i]["second"] for i in window.good]
    after = window.good[-1] + 1
    points.append(looks[after]["second"] if after < len(looks) else rows[-1]["second"])
    longest, start = max((b - a, a) for a, b in zip(points, points[1:]))
    if longest > UNSEEN:
        failed = [row["no"] for row in rows if "no" in row and start < row["second"] < start + longest]
        said.append("nobody looked at %s for %d s from %s%s" % (
            window.name, longest, clock(start), " (%s)" % failed[-1] if failed else ""))
    if window.end is None:
        said.append("%s was not seen to leave the old image" % window.name)
    else:
        back = next((i for i in range(window.end, len(looks))
                     if looks[i]["nodes"].get(window.host, {}).get("ready")), None)
        away = (looks[back]["second"] if back else rows[-1]["second"]) - looks[window.good[-1]]["second"]
        if away > AWAY:
            said.append("%s was away for %d s" % (window.name, away))
    return said


class Pod:
    """One pod in a window, by the looks at its node."""

    def __init__(self, looks, window, seen):
        self.last = last = seen[-1][1]
        self.window, self.name, self.part, self.of = window, last["name"], last["part"], last["of"]
        self.was_ready = any(one["ready"] for _, one in seen)
        sync, self.total, since = looks[window.first]["second"], 0, None
        for i, one in seen:
            turned = max(sync, when(one["since"]))
            if not one["ready"] and since is None:
                since = min(turned, looks[i]["second"])
            elif one["ready"] and since is not None:
                self.total += max(0, turned - since)
                since = None
        self.end = looks[seen[-1][0]]["second"]
        self.spell = 0 if since is None else self.end - since       # the one that did not end
        self.total += self.spell
        # A pod of before the sync brings its restarts with it. Each container for itself: when
        # the API server comes back, each one of a CSI controller may start again once.
        old = any(one["id"] == last["id"] for one in looks[window.first - 1]["pods"])
        self.restarts = max([count - (seen[0][1]["restarts"].get(name, 0) if old else 0)
                             for name, count in last["restarts"].items()], default=0)


def pods_of(looks, window):
    found = {}
    for i in window.good:
        for one in looks[i]["pods"]:
            if one["node"] == window.host and not one.get("going"):
                found.setdefault(one["id"], []).append((i, one))
    return [Pod(looks, window, seen) for seen in found.values()]


def missing(looks, window):
    """[(component, DaemonSet, seconds)] of those that ran on the node and did not for so long."""
    def there(i, host=None):
        return {(one["part"], one["of"]) for one in looks[i]["pods"] if one["of"].startswith("DaemonSet ")
                and not one.get("going") and host in (None, one["node"])}
    had = set().union(*(there(i, window.host) for i in range(window.first)))
    # The release may take one away from this node, or altogether: it does not come back.
    still = there(window.good[-1]) if window.end is None else there(len(looks) - 1, window.host)
    found = []
    for part, of in sorted(had & still):
        since, longest = looks[window.first]["second"], 0
        for i in window.good:
            if (part, of) in there(i, window.host):
                since = looks[i]["second"]
            longest = max(longest, looks[i]["second"] - since)
        if longest > LIMIT:
            found.append((part, of, longest))
    return found


def warnings_of(events):
    """{uid of a pod: (when, reason and message)} of the last warning that is an error."""
    found = {}
    for event in sorted(events.get("items") or [], key=lambda e: sc.seconds_of(e) or 0):
        if event.get("reason") not in NO_ERROR and sc.seconds_of(event):
            found[(event.get("involvedObject") or {}).get("uid")] = (sc.seconds_of(event), " ".join(
                ("%s: %s" % (event.get("reason"), event.get("message"))).split())[:300])
    return found


def fresh_pods(looks, windows):
    """(the pods of the last look that came with a sync, {what of those that an old node
    had}, {the DaemonSets that ran on an old node})"""
    before = {(one["of"], one["rev"]) for look in looks[:windows[0].first] for one in look["pods"]}
    seen, there = set(), set()
    for window in windows:
        for i in window.good:
            for one in looks[i]["pods"]:
                if one["node"] == window.host:
                    there.add(one["of"])
                    if (one["of"], one["rev"]) not in before:
                        seen.add(one["what"])
    return [one for one in looks[-1]["pods"] if (one["of"], one["rev"]) not in before], seen, there


def judge(rows, names, events):
    """[(level, name of the check, text)] of what the looks show. NAMES: {node: its boot
    before the hop}."""
    for row in rows:
        row["second"] = when(row["at"])
        row["changed"] = [when(t) for t in row.get("changed") or []]
    looks = [row for row in rows if "pods" in row]
    if not looks:
        return [("WARN", "old-image", "nobody looked at the new components on the old image: %s" % (
            "%d looks without an answer (%s)" % (len(rows), rows[-1]["no"]) if rows else "there is no look"))]
    windows, lost = windows_of(looks, names)
    unknown = ["%s is in no look" % name for name in lost]
    if not windows:
        return [("WARN", "old-image", "; ".join(unknown + [
            "nobody saw the sync, after which the nodes run the new components on the old image"]))]
    red, told, warned = [], [], warnings_of(events)
    last = {(one["of"], one["rev"]) for one in looks[-1]["pods"]}
    pods = [pod for window in windows for pod in pods_of(looks, window)]

    def say(where, part, text):
        if part in LATE:
            told.append("%s. It may: %s" % (text, LATE[part]))
        else:
            where.append(text)

    for window in windows:
        unknown += holes(looks, rows, window)
    for pod in pods:
        who = "%s: %s (%s)" % (pod.window.name, pod.part, pod.name)
        on = "on %s with %s" % (pod.window.release, pod.window.new)
        second, event = warned.get(pod.last["id"]) or (0, "")
        # The kubelet tries again at least every two minutes. An older event is over.
        event = event if pod.end - second < 130 else ""
        why = pod.last.get("why") or "not Ready"
        error = why not in STARTS or bool(event)
        why = event if event and why in STARTS else why
        if pod.total > LIMIT or pod.spell > ERROR and error and (pod.of, pod.last["rev"]) in last:
            say(red, pod.part, "%s was not Ready for %d s %s: %s" % (who, pod.total, on, why))
        elif pod.restarts >= RESTARTS:
            say(red, pod.part, "%s was started again %d times %s: %s" % (
                who, pod.restarts, on, "it is Ready at times" if pod.last["ready"] else why))
        elif not pod.was_ready and (pod.of, pod.last["rev"]) in last:
            others = sorted({other.window.name for other in pods
                             if other.last["what"] == pod.last["what"] and other.was_ready})
            text = "%s had only %d s %s, too short to know" % (who, pod.spell, on)
            if others:
                told.append("%s, and it was Ready on %s" % (text, ", ".join(others)))
            else:
                say(unknown, pod.part, "%s: %s" % (text, why))
    for window in windows:
        for part, of, seconds in missing(looks, window) if window.good else []:
            say(red, part, "%s: %s (%s) had no pod there for %d s" % (window.name, part, of, seconds))
    new, seen, there = fresh_pods(looks, windows)
    unseen = {(one["part"], one["of"]) for one in new if one["what"] not in seen}
    for part, of in sorted(unseen):
        if of.startswith("DaemonSet ") and of in there:
            unseen.discard((part, of))
            say(unknown, part, "the new %s (%s) came to no node with the old image" % (part, of))

    found = []
    if red or unknown:
        text = "; ".join(red[:SHOWN] + ["%d more" % (len(red) - SHOWN)] * (len(red) > SHOWN) + unknown)
    else:
        slowest = max(pods, key=lambda pod: pod.total, default=None)
        text = "every %spod was Ready with the new components on the old image: %s" % (
            "other " if told else "", ", ".join("%s %d s with %s on %s" % (
                w.name, looks[w.good[-1]]["second"] - looks[w.first]["second"], w.new, w.release) for w in windows))
        if slowest and slowest.total:
            text += "; the slowest was %s, %d s on %s" % (slowest.name, slowest.total, slowest.window.name)
    found.append(("FAIL" if red else "WARN" if unknown else "PASS", "old-image", "; ".join([text] + told)))
    if unseen:
        found.append(("WARN", "old-image-unseen", "new, and seen on no node with the old image: %s" % ", ".join(
            "%s (%s)" % one for one in sorted(unseen))))
    return found


def signature(row):
    """What a denial is about, without its time, its process and the name of the file."""
    perm = re.search(r"denied +(\{[^}]*\})", row)
    fields = [re.search(r'\b%s=("[^"]*"|\S+)' % name, row) for name in ("comm", "scontext", "tcontext", "tclass")]
    # The categories of a context are of one container.
    return " ".join(["denied", perm.group(1) if perm else "{ ? }"] + [
        re.sub(r"(:s\d+)[-:,.\w]*$", r"\1", field.group(0)) for field in fields if field])


def judge_avc(out, rows, names):
    """The line old-image-avc."""
    looks = [row for row in rows if "pods" in row]
    windows = windows_of(looks, names)[0] if looks else []
    if not windows:
        return "WARN", "nobody saw the sync, so nobody knows which denials came after it"
    lost, new, allowed = [], [], 0
    for window in windows:
        d = os.path.join(out, "evidence", window.name)
        records = nc.read(os.path.join(d, "avc.txt"), "")
        labels = {boot: rows for _, boot, _, rows in nc.parse_avc(records, nc.LABEL_RE)}
        boots = [boot for boot in nc.parse_avc(records) if boot[1] in {b.replace("-", "") for b in window.boots}]
        if os.path.exists(os.path.join(d, "avc.txt.err")) or len(boots) < len(window.boots) \
                or not all(boot[2] for boot in boots):
            lost.append("%s: the denials of its time with the old image could not be read" % window.name)
        rules = nc.load_allow(ALLOW, window.release)
        for _, boot, _, denials in boots:
            fine = nc.allowed_denials(denials, labels[boot], rules)[0]
            since = [row for row in denials if (sc.denied_at(row) or window.before) >= window.before]
            before = {signature(row) for row in denials if row not in since}
            allowed += sum(row in fine for row in since)
            kinds = {}
            for row in since:
                if row not in fine and signature(row) not in before:
                    kinds.setdefault(signature(row), []).append(row)
            for kind, those in kinds.items():
                new.append("%s (%s): %d since %s: %s" % (window.name, window.release, nc.events(those), clock(
                    sc.denied_at(those[0]) or window.before), kind))
    if lost or new:
        return "WARN", "; ".join(new + lost)
    return "PASS", "no new denial on the old image after the sync: %s%s" % (
        ", ".join(sorted({w.name for w in windows})), "; %d records on the allow-list" % allowed if allowed else "")


def rows_of(text):
    rows = []
    for line in (text or "").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass        # it was stopped at its last line
    return rows


def cmd_check(args):
    facts = os.path.join(args.dir, "evidence", "cluster")
    text = nc.read(os.path.join(facts, "old-image.jsonl"))
    names = dict(line.split() for line in (nc.read(os.path.join(facts, "old-image-nodes.txt")) or "").splitlines())
    found = judge(rows_of(text), names, nc.read_json(os.path.join(facts, "old-image-events.json")) or {})
    level, said = judge_avc(args.dir, [dict(row, second=when(row["at"])) for row in rows_of(text)], names)
    for one in found + [(level, "old-image-avc", said)]:
        print("%-4s %-18s %s" % one)
    return int(any(one[0] == "FAIL" for one in found))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, run in (("look", cmd_look), ("check", cmd_check)):
        p = sub.add_parser(name)
        p.set_defaults(run=run)
        p.add_argument("dir")
        if name == "look":
            p.add_argument("answer")
            p.add_argument("time")
    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
