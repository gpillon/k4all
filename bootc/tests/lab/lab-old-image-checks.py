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

  old-image         What one DaemonSet or Deployment has on a node is judged as one, also when
                    its pod is made again and again. It runs when it was Ready for LASTS.
                    FAIL, with the component, the pod, the node and the reason:
                      it was not Ready there for longer than LIMIT, all in all. A DaemonSet that
                      ran there before is not Ready as long as it has no pod;
                      or, since it last ran, it was not Ready for longer than ERROR, and had an
                      error at the end: a node may have less time than LIMIT.
                    RESTARTS of a container are a WARN, when it did not run for STEADY after them.
                    WARN, when nobody knows: no look at a node for longer than UNSEEN (no
                    answer, a node that is not Ready, or the one who looks is gone), or it was
                    away for longer than AWAY; the sync, a node or its reboot is in no look; the
                    cluster's warnings could not be read; something did not come to run in the
                    time that it had; or a DaemonSet has a new pod, or its first one on a node,
                    only with the new image.
                    Told, and neither: what had less than SHORT and ran on another old node; a
                    worker that kept the old pod of a DaemonSet until its reboot; RESTARTS with
                    STEADY after them; the list LATE.
  old-image-unseen  WARN: the other new pods that did not run on an old node, or had too little
                    time there, or RESTARTS before the drain took them away soon after the sync.
                    Where a pod of a Deployment runs is chance. No line without any.
  old-image-avc     the SELinux denials on the old image since the sync, but for those that
                    the old release's allow-list has, and those that the same boot had before:
                    WARN, with the node, the time and what was denied. WARN too when they
                    could not be read.

Exit 1 when one is FAIL, or when a look got no whole answer.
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
# had the old image for 10 to 26 minutes after the sync.
LIMIT = 600
# An error that a start gets over, as a mount that comes a moment too early, is gone by then.
ERROR = 150
# Ready for so long is more than a start. A good new pod had 103 at least before its node's
# reboot, and healthy ones that lost their lease ran 53 to 62 before they started again.
LASTS = 60
# About twice the slowest pod. Who takes longer is not only short of time.
SHORT = 300
RECENT = 130    # an error, before the end
KEPT = 3600     # Kubernetes forgets a warning after that
# So many in a healthy cluster too, when etcd stands still and programs lose their lease (three
# in run 51889695703, the most of all that were read). So they are only told, when it rests after
# them for STEADY. The kubelet ends topolvm-node 130 to 190 after its start when its health check
# never answers. More would be too much: that healthy program had 237 before a reboot.
RESTARTS = 3
STEADY = 200
# What is not Ready says since when. So a failed look or two hide nothing.
UNSEEN = 120
# As in lab-cni-checks.py: a reboot took 147 to 209.
AWAY = 600
# The components that may only be ready once the last node has the new image, each with the
# reason: {name in the release manifest: reason}. An entry has a price: during a hop a user does
# not have that component on those nodes either.
LATE = {}
# What a container that only starts says. Every other word is an error.
STARTS = ("ContainerCreating", "PodInitializing", "Pending", "not Ready")
# A probe that has no answer yet is part of a start too.
NO_ERROR = ("Unhealthy", "ProbeWarning")
NO_POD = "there is no pod"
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
    if status.get("phase") == "Failed":         # the kubelet refused it, or ended it
        return " ".join(("%s: %s" % (status.get("reason") or "Failed", status.get("message"))).split())[:300]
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
    # What has a controller and failed gets another pod, somewhere: that one counts, and the
    # check `pods` sees the one that stays. But a DaemonSet makes the next one on the same node,
    # and takes the old one away. And a static pod, of the owner Node, has only this node.
    if meta["namespace"].startswith("k4all-lab") or owner.get("kind") == "Job" or not node_of(spec) \
            or status.get("phase") == "Succeeded" \
            or status.get("phase") == "Failed" and owner and owner.get("kind") not in ("DaemonSet", "Node"):
        return None
    labels = meta.get("labels") or {}
    template = labels.get("pod-template-hash")
    kind, of = owner.get("kind") or "Pod", owner.get("name") or meta["name"]
    if kind == "Node":
        kind, of = "Pod", meta["name"]          # else all static pods of a node would be one
    if kind == "ReplicaSet" and template and of.endswith("-" + template):
        kind, of = "Deployment", of[:-len(template) - 1]
    what = sorted("%s=%s" % (c.get("name"), c.get("image")) for which in ("initContainers", "containers")
                  for c in spec.get(which) or [])
    what = hashlib.sha256("\n".join([meta["namespace"]] + what).encode()).hexdigest()[:12]
    ready = next((c for c in status.get("conditions") or [] if c.get("type") == "Ready"), {})
    row = {"id": meta["uid"], "name": meta["name"], "node": node_of(spec), "space": meta["namespace"],
           "of": "%s %s" % (kind, of),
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
    return int("no" in row)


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


def pods_on(look, host=None):
    """{(namespace, owner): its pods} of a look, on one node or on all of them. Not by the
    component: that goes by the images, and they may be others after the sync."""
    found = {}
    for one in look["pods"]:
        if host in (None, one["node"]) and not one.get("going"):
            found.setdefault((one["space"], one["of"]), []).append(one)
    return found


class Place:
    """What one owner, a DaemonSet or a Deployment, has on a node in a window: all its pods
    there, one after the other. So a pod that is made again and again is one that never runs.
    HERE: {number of the look: pods_on the node}. BEFORE: what the node had before the sync.
    STAYS: a DaemonSet that has a pod there after the reboot. While it has none, it is not Ready."""

    def __init__(self, looks, window, here, key, before, stays):
        self.window, self.key, self.of = window, key, key[1]
        self.bound = self.of.startswith("DaemonSet ")
        # Seconds without Ready: all of them, and those since it was Ready for LASTS.
        self.total = self.tail = 0
        self.words, self.ids, self.lasted, self.last, self.absent = [], set(), set(), [], False
        base, self.count = {one["id"]: None for one in looks[window.first - 1]["pods"]}, {}
        start = last = self.trouble = looks[window.first]["second"]
        state = None                    # Ready, not Ready, or None: it has no place there
        for i in window.good:
            now, mine = looks[i]["second"], here[i].get(key, [])
            was, state = state, all(one["ready"] for one in mine) if mine else \
                False if stays and (key in before or self.last) else None
            if state is not None:
                turned = [when(one["since"]) for one in mine if one["ready"] is state]
                turned = min(max((max if state else min)(turned, default=last), last), now)
                down = (turned if state else now) - (last if was is False else turned)
                self.total, self.tail = self.total + down, self.tail + down
                if state and now - max(start, max(when(one["since"]) for one in mine)) >= LASTS:
                    self.tail = 0
                    self.lasted |= {one["rev"] for one in mine}
                if not state:
                    self.words.append((now, next((one["why"] for one in mine if not one["ready"]), NO_POD)))
                self.last, self.absent, self.ready, self.end = mine or self.last, not mine, state, now
            for one in mine:
                self.ids.add(one["id"])
                # A pod of before the sync brings its restarts with it. Each container for itself:
                # when the API server comes back, each one of a CSI controller may start again once.
                if base.get(one["id"], one) is None:
                    base[one["id"]] = one["restarts"]
                old = base.get(one["id"], {})
                again = max([n - old.get(name, 0) for name, n in one["restarts"].items()], default=0)
                if again > self.count.get(one["id"], (0, 0))[0]:
                    # Its pod may have stayed Ready. Then it was at some time since the last look.
                    self.trouble = max(last, min(when(one["since"]), now))
                self.count[one["id"]] = again, one["rev"]
            last = now
        self.time = self.end - start

    def close(self, after, warned):
        """The place with what is known at the end. AFTER: pods_on all nodes when the hop is
        over; WARNED: what warnings_of gives."""
        # What the release has in the end. Not what an operator wrote first, and then again.
        self.wanted = {one["rev"] for one in after.get(self.key, [])}
        newest = [one for one in self.last if one["rev"] in self.wanted] or self.last or [{}]
        shown = next((one for one in newest if not one.get("ready")), newest[-1])
        self.rev, self.what = shown.get("rev"), shown.get("what")
        self.part = (after.get(self.key) or newest)[0]["part"]
        self.name = self.of if self.absent else shown["name"]
        self.ok = self.rev in self.lasted and self.tail <= ERROR
        self.restarts = max([again for again, rev in self.count.values() if rev == self.rev], default=0)
        self.rest = self.end - max([self.trouble] + [when(one["since"]) for one in self.last]) if self.ready else 0
        # The kubelet tries again at least every two minutes. So an older error is over. One
        # that began after the reboot is of the new image.
        since = self.end - RECENT
        words = [word for second, word in self.words if second > since]
        errors = [word for word in words if word not in STARTS + (NO_POD,)]
        errors += [text for first, second, text in sorted(one for uid in self.ids for one in warned.get(uid, []))
                   if first <= self.end and second > since]
        self.error, self.why = bool(errors), (errors or words or [""])[-1]
        return self


def places_of(looks, window, settled):
    """[Place] of a window. SETTLED: the last look with the window's release."""
    here = {i: pods_on(looks[i], window.host) for i in window.good}
    before = {key for look in looks[:window.first] for key in pods_on(look, window.host)}
    # The release may take a DaemonSet away from this node, or altogether: it does not come back.
    after = here[window.good[-1]] if window.end is None else pods_on(looks[settled], window.host)
    bound = {key for key in after if key[1].startswith("DaemonSet ")}
    return [Place(looks, window, here, key, before, key in bound)
            for key in sorted({key for i in here for key in here[i]} | bound & before)]


def warnings_of(events):
    """{uid of a pod: [(first, last, reason and message)]} of the warnings that are errors."""
    found = {}
    for event in events.get("items") or []:
        last = sc.seconds_of(event)
        if event.get("reason") not in NO_ERROR and last:
            try:
                first = when(event.get("firstTimestamp") or event.get("eventTime"))
            except (AttributeError, ValueError):
                first = last
            found.setdefault((event.get("involvedObject") or {}).get("uid"), []).append((first, last, " ".join(
                ("%s: %s" % (event.get("reason"), event.get("message"))).split())[:300]))
    return found


def judge(rows, names, events):
    """[(level, name of the check, text)] of what the looks show. NAMES: {node: its boot
    before the hop}, the bootstrap node first. EVENTS: the cluster's warnings, or None."""
    for row in rows:
        row["second"] = when(row["at"])
        row["changed"] = [when(t) for t in row.get("changed") or []]
    looks = [row for row in rows if "pods" in row]
    if not looks:
        return [("WARN", "old-image", "nobody looked at the new components on the old image: %s" % (
            "%d looks without an answer (%s)" % (len(rows), rows[-1]["no"]) if rows else "there is no look"))]
    windows, lost = windows_of(looks, names)
    red, told, unseen, unknown = [], [], [], ["%s is in no look" % name for name in lost]
    if not windows:
        return [("WARN", "old-image", "; ".join(unknown + [
            "nobody saw the sync, after which the nodes run the new components on the old image"]))]
    unknown += ["nobody saw %s between the sync of %s and its reboot" % one for one in unseen_nodes(windows, names, lost)]
    if events is None:
        unknown.append("the cluster's warnings could not be read, and only they tell of some errors")
    warned = warnings_of(events or {})

    def say(where, part, text):
        if part in LATE:
            told.append("%s. It may: %s" % (text, LATE[part]))
        else:
            where.append(text)

    every = []
    for new in dict.fromkeys(window.new for window in windows):
        group = [window for window in windows if window.new == new]
        settled = max(i for i, look in enumerate(looks) if look["release"] == new)
        after = pods_on(looks[settled])
        for window in group:
            unknown += holes(looks, rows, window)
        places = [place.close(after, warned) for window in group if window.good
                  for place in places_of(looks, window, settled)]
        every += places
        for place in places:
            judge_place(place, places, rows[-1]["second"], say, red, unknown, told, unseen)
        unseen += judge_new(looks, group, settled, places, say, unknown, told)

    found = []
    if red or unknown:
        text = "; ".join(red[:SHOWN] + ["%d more" % (len(red) - SHOWN)] * (len(red) > SHOWN) + unknown)
    else:
        text = "every %spod was Ready with the new components on the old image: %s" % (
            "other " if told else "", ", ".join("%s %d s with %s on %s" % (
                w.name, looks[w.good[-1]]["second"] - looks[w.first]["second"], w.new, w.release) for w in windows))
        slowest = max(every, key=lambda place: place.total, default=None)
        if slowest and slowest.total:
            text += "; the slowest was %s, %d s on %s" % (slowest.name, slowest.total, slowest.window.name)
    found.append(("FAIL" if red else "WARN" if unknown else "PASS", "old-image", "; ".join([text] + told)))
    if unseen:
        found.append(("WARN", "old-image-unseen", "nobody saw these run for good on a node with the old image: %s" % ", ".join(
            sorted(set(unseen)))))
    return found


def unseen_nodes(windows, names, lost):
    """[(node, release)] without a window. The bootstrap node, the first name, has none: it
    makes the sync with the new image."""
    had = {(window.name, window.new) for window in windows}
    return [(name, new) for new in dict.fromkeys(window.new for window in windows)
            for name in list(names)[1:] if name not in lost and (name, new) not in had]


def judge_place(place, places, asked, say, red, unknown, told, unseen):
    """One line at most about PLACE, in one of the lists. PLACES: all of this release; ASKED:
    when the cluster was asked for its warnings."""
    who = "%s: %s (%s)" % (place.window.name, place.part, place.name)
    on = "on %s with %s" % (place.window.release, place.window.new)
    if place.total > LIMIT or place.tail > ERROR and place.error and place.rev in place.wanted:
        say(red, place.part, "%s was not Ready for %d s %s: %s" % (who, place.total, on, place.why))
        return
    loops = place.restarts >= RESTARTS and place.rest < STEADY
    if place.ok and not loops:
        if place.restarts >= RESTARTS:
            told.append("%s was started again %d times %s, and ran for the last %d s" % (who, place.restarts, on, place.rest))
    elif place.wanted and (place.bound or place.rev in place.wanted):
        # That it runs elsewhere explains a slow start, and not that it ran here and stopped.
        stopped = loops or place.rev in place.lasted
        others = [] if stopped else sorted({other.window.name for other in places if other.ok and other.what == place.what})
        text = "%s was Ready for less than %d s at its end %s" % (who, LASTS, on) if place.ready else \
            "%s was not Ready for %d s at its end %s" % (who, place.tail, on)
        if loops:
            text = "%s was started again %d times %s, and %s" % (
                who, place.restarts, on, "ran for %d s only after that" % place.rest if place.ready else "was not Ready at its end")
        if others and place.tail <= SHORT and asked - place.end < KEPT:
            told.append("%s, too short to know, and it ran on %s" % (text, ", ".join(others)))
        elif loops and not place.bound and place.time < 2 * STEADY:
            # The drain takes the pods of Deployments from the first worker soon after the sync, so
            # those that lost their lease had no time to rest there.
            unseen.append("%s (%s), which was started again %d times on %s" % (
                place.part, place.of, place.restarts, place.window.name))
        elif place.bound or place.tail > SHORT or stopped:
            say(unknown, place.part, "%s, and nobody knows whether it would run%s" % (
                text, ": " + place.why if place.why else ""))
        elif not others:
            # The drain takes it to another node, and where it runs is chance.
            unseen.append("%s (%s), which had too little time on %s" % (place.part, place.of, place.window.name))


def judge_new(looks, group, settled, places, say, unknown, told):
    """What came with the release and ran on no node with the old image. A DaemonSet has its
    pod on each node by intent, so that is a question. The one pod of a Deployment is somewhere
    by chance: these are returned."""
    before = {(one["of"], one["rev"]) for look in looks[:group[0].first] for one in look["pods"]}
    chance = []
    for key, pods in sorted(pods_on(looks[settled]).items()):
        part, of = pods[0]["part"], key[1]
        fresh = {one["rev"]: one["what"] for one in pods if (one["of"], one["rev"]) not in before}
        here = [place for place in places if place.key == key]
        away = [window for window in group if window.good and window.end is not None and window not in
                [place.window for place in here] and any(one["node"] == window.host for one in pods)]
        if not of.startswith("DaemonSet "):
            if set(fresh.values()) - {place.what for place in places}:
                chance.append("%s (%s)" % (part, of))
        elif here and fresh and not any(place.rev in fresh for place in here):
            say(unknown, part, "the new %s (%s) came to no node with the old image" % (part, of))
        elif here and fresh:
            # The update goes from node to node, and nothing waits for it.
            told += ["%s: %s (%s) got its new pod only with the new image" % (place.window.name, part, of)
                     for place in here if place.rev not in fresh]
        elif fresh and not away:
            chance.append("%s (%s)" % (part, of))       # it is for the first node only
        for window in away if of.startswith("DaemonSet ") else []:
            # Since when it was elsewhere. It may be younger than this node's time with the old image.
            since = next((looks[i]["second"] for i in window.good if key in pods_on(looks[i])), None)
            lacked = 0 if since is None else looks[window.good[-1]]["second"] - since
            if lacked > SHORT or not any(place.ok for place in here):
                say(unknown, part, "%s: %s (%s) came only with the new image" % (window.name, part, of))
    return chance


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
    windows, away = windows_of(looks, names) if looks else ([], [])
    if not windows:
        return "WARN", "nobody saw the sync, so nobody knows which denials came after it"
    lost = ["%s: nobody knows when it had the old image" % name
            for name in sorted(set(away) | {name for name, _ in unseen_nodes(windows, names, away)})]
    new, allowed = [], 0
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
    events = nc.read_json(os.path.join(facts, "old-image-events.json"))
    found = judge(rows_of(text), names, events if isinstance(events, dict) and "items" in events else None)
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
