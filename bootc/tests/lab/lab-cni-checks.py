#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""What only a cluster with Cilium has in the lab, read from what lab-cni.sh saved
in DIR.

    lab-cni-checks.py kickstart < KICKSTART     the same one, with Cilium
    lab-cni-checks.py answers DIR --probes P,.. exit 0 once every probe had an answer
                                                on every node, else 10
    lab-cni-checks.py cluster DIR --nodes N [--name CHECK]
                                                is this a cluster with Cilium, whole,
                                                and nothing of Calico in it?
    lab-cni-checks.py traffic DIR --probes P,.. --now T [--hop]
                                                how long what a user has stood still.
                                                T: when the logs were asked for

kickstart: the bootstrap ISO's own (/osbuild.ks), with the other word where an admin
writes it: --cni of the %addon line and networking.cni.type below it. Exit 1 when it
is not there exactly once: a cluster with Calico must not come out of it in silence.

cluster: the check `cni`, or `cni-first` right after the install. By daemonsets.json, pods.json, clusterconfig.json,
releasemanifest.json and cilium-status.txt ("NODE WORD" of each agent's own
`cilium-dbg status --brief`). Exit 10 while it may still come.

traffic: a check for each probe, from the looks of a pod on each node once a second
(cni-probe-NODE.txt, a container's log) and of the runner (cni-ingress-NODE.txt):

  cni-service    a Service with two pods somewhere, asked from each node
  cni-policy     the pod of that node behind an HTTP rule of a CiliumNetworkPolicy:
                 that is the traffic that goes through Cilium's own Envoy. And a path
                 that the rule forbids ("forbidden" in the log): only Envoy answers 403,
                 so that is the proof that the rule holds. No answer proves nothing, and
                 counts as a stop. Any other answer came from the pod: red at once
  cni-ingress    Traefik, asked from outside at the address of each node where it runs
                 (cni-traefik.txt, the names of the hosts)
  cni-guest      the guest, asked from each node
  cni-traefik    a WARN, only when the ingress stood still for longer than its limit, and
                 not longer than DOWNLOAD, in a sync that gives Traefik a new image
                 (pods-before.json, pods.json)
  cni-new-pod    how long a pod waited that was made on a node when its Cilium agent
                 went away (cni-agents.txt, by lab-cni-agents.sh), from then on
  cni-agents     whether each agent that is gone (cni-agents-before.json, pods.json) was
                 seen going, and its new pod until the end. A WARN when not: that can be
                 the lab's own fault, and cni-new-pod says nothing about that node then

A stop is the time from the first look without an answer to the next one with one, so
up to two seconds too long. What came before every probe had its first answer
(cni-began.txt) does not count. The longest of each node is told. Red: it has not come
back at the end, it lasted longer than LIMITS, or nobody looked, from the first moment
to T. With --hop a node that reboots takes its own traffic and its probe with it: the
limit is HOP_LIMIT, and the time in which nobody looked there does not count, but that may
not be longer than HOP_AWAY. What this run does not have is a WARN, "not measured". Exit
10 while something may still come back.

Every line is a check, as node-checks.py prints them: PASS, WARN or FAIL, name, text.
"""

import argparse
import datetime
import json
import os
import re
import sys

LATER, NEVER = 10, 1
PROBES = {
    "service": "a Service",
    "policy": "a pod behind an HTTP rule, through Cilium's Envoy,",
    "forbidden": "Envoy's refusal of a path that this rule forbids",
    "ingress": "the ingress, at the nodes where Traefik runs,",
    "guest": "the guest",
}
# Seconds. Twice and more what the first two good runs had, v2.8.0 to v2.8.1: 136 for policy,
# 139 for a new pod, 3 for the others. Nearly all of the long ones is the download of the new
# images: a node gets one after the other, and Envoy's can come after the agent's.
DOWNLOAD = 300
LIMITS = {"service": 30, "policy": DOWNLOAD, "ingress": 30, "guest": 30, "new-pod": DOWNLOAD}
# In a hop, for each of the four. The first two had 28 to 58, without the time in which the
# node was away. A new pod has the ten minutes of lab-cni-agents.sh.
HOP_LIMIT = 300
# So long a node may be away. No pod starts there before its agent of Cilium is back, so that
# is not the reboot alone. The first two hops had 147 to 209.
HOP_AWAY = 600
# A look comes every second, and one without an answer takes one more. After so many
# seconds without any the looker itself was away: its node, in a hop.
UNSEEN = 30
# The words of a log line of a container, after the time that CRI-O wrote.
LOOK_RE = re.compile(r"^(\S+) (?:std\w+ \w )?(\w+) (ok|no|open)$", re.M)
AGENTS = {"cilium": "agents", "cilium-envoy": "Envoys"}
OPERATORS = 2         # pods of cilium-operator, on two nodes or more
CALICO = re.compile(r"calico|tigera")
KS_WORDS = ((r"^(%addon com_k4all_installer .*--cni=)calico\b", "--cni=calico of the %addon line"),
            (r'^(\s*"cni": *\{ *"type": *")calico"', "networking.cni.type"))


def load(directory, name):
    try:
        with open(os.path.join(directory, name), encoding="utf-8", errors="replace") as fh:
            return json.load(fh) if name.endswith(".json") else fh.read()
    except (OSError, ValueError):
        return {} if name.endswith(".json") else ""


def line(level, name, text):
    print("%-4s %-18s %s" % (level, name, text))


def when(stamp):
    # CRI-O writes nanoseconds
    return datetime.datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", stamp.replace("Z", "+00:00")))


def seconds(first, last):
    return round((last - first).total_seconds())


def clock(moment):
    return moment.astimezone(datetime.timezone.utc).strftime("%H:%M:%S")


def cmd_kickstart(_args):
    text = sys.stdin.read()
    for pattern, what in KS_WORDS:
        text, count = re.subn(pattern, lambda found: found.group(0).replace("calico", "cilium"),
                              text, flags=re.M)
        if count != 1:
            print("the kickstart of the ISO has %s %d times, not once" % (what, count), file=sys.stderr)
            return 1
    sys.stdout.write(text)
    return 0


# ---------------------------------------------------------------------------
# The cluster
# ---------------------------------------------------------------------------
def images(pod):
    return [str(c.get("image")) for kind in ("initContainers", "containers")
            for c in (pod.get("spec") or {}).get(kind) or []]


def rollout_problems(item, name, nodes):
    """Why the DaemonSet does not run, with its newest template, on every node."""
    if item is None:
        return "no DaemonSet %s" % name
    status = item.get("status") or {}
    if status.get("observedGeneration") != item["metadata"].get("generation"):
        return "%s: its controller has not seen the last change" % name
    ready, new = (status.get(key) or 0 for key in ("numberAvailable", "updatedNumberScheduled"))
    if (ready, new) != (nodes, nodes):
        return "%s: %d of %d run, %d of them of the newest version" % (name, ready, nodes, new)
    return ""


def judge_cluster(sets, pods, config, manifest, own, nodes):
    """(exit code, level, text). SETS: every DaemonSet. OWN: {node: the agent's word}"""
    sets = {(item["metadata"].get("namespace"), item["metadata"]["name"]): item for item in sets.get("items") or []}
    pods = pods.get("items") or []
    state = ((manifest.get("status") or {}).get("components")) or {}
    problems = [text for text in (rollout_problems(sets.get(("kube-system", name)), name, nodes)
                                  for name in AGENTS) if text]
    # Two that never share a node: on the first node alone the second one has to wait.
    run = sum(1 for pod in pods if (pod["metadata"].get("labels") or {}).get("io.cilium/app") == "operator"
              and all(c.get("ready") for c in (pod.get("status") or {}).get("containerStatuses") or [{}]))
    if run != OPERATORS:
        problems.append("cilium-operator: %d of %d run" % (run, OPERATORS))
    wanted = (((config.get("spec") or {}).get("networking") or {}).get("cni") or {}).get("type")
    if wanted != "cilium":
        problems.append("the ClusterConfig says %s, not cilium" % (wanted or "no CNI"))
    for name, word in (("cilium", "Installed"), ("calico", "Skipped")):
        found = (state.get(name) or {}).get("state")
        if found != word:
            problems.append("the component %s is %s, not %s" % (name, found or "not known", word))
    problems += ["the agent of %s says: %s" % (node, word or "nothing")
                 for node, word in sorted(own.items()) if word != "OK"]
    if len(own) != nodes:
        problems.append("%d of %d agents said how they are" % (len(own), nodes))
    left = sorted({"%s/%s" % (pod["metadata"].get("namespace"), pod["metadata"]["name"]) for pod in pods
                   if any(map(CALICO.search, images(pod)))}
                  | {"DaemonSet %s/%s" % key for key in sets if any(map(CALICO.search, map(str, key)))})
    if left:
        problems.append("there is something of Calico: %s" % ", ".join(left))
    if problems:
        return LATER, "FAIL", "; ".join(problems)
    tags = sorted({image.partition("@")[0].rpartition(":")[2] for pod in pods for image in images(pod)
                   if image.partition("@")[0].rpartition(":")[0] == "quay.io/cilium/cilium"})
    beside = "runs beside them" if ("kube-system", "kube-proxy") in sets else "is not there"
    return 0, "PASS", "Cilium %s: %d agents and %d Envoys run, and each agent says OK. Nothing of Calico. kube-proxy %s" % (
        " and ".join(tags), nodes, nodes, beside)


def cmd_cluster(args):
    own = dict((text.split(" ", 1) + [""])[:2] for text in load(args.dir, "cilium-status.txt").splitlines() if text)
    code, level, text = judge_cluster(*(load(args.dir, name + ".json") for name in (
        "daemonsets", "pods", "clusterconfig", "releasemanifest")), own, args.nodes)
    line(level, args.name, text)
    return code


# ---------------------------------------------------------------------------
# The traffic
# ---------------------------------------------------------------------------
def looks(directory, node, probe, began=None, word="ok"):
    """[(time, whether it said WORD)] of a probe on a node, oldest first, from BEGAN on"""
    name = "cni-%s-%s.txt" % ("ingress" if probe == "ingress" else "probe", node)
    return sorted((when(at), found == word) for at, said, found in LOOK_RE.findall(load(directory, name))
                  if said == probe and (began is None or when(at) >= began))


def stops(seen):
    """[(seconds, first look without an answer, whether it came back)]"""
    found, first, last = [], None, None
    for at, good in seen:
        if good and first:
            found.append((seconds(first, at), first, True))
            first = None
        elif not good:
            first = first or at
        last = at
    if first:
        found.append((seconds(first, last), first, False))
    return found


def away(seen):
    """[(seconds, from)] in which nobody looked, between two looks"""
    return [(seconds(one, two), one) for (one, _), (two, _) in zip(seen, seen[1:]) if seconds(one, two) > UNSEEN]


def looked(stop, gaps):
    """The seconds of a stop without the GAPS, those in which the node was away"""
    first = stop[1]
    last = first + datetime.timedelta(seconds=stop[0])
    return stop[0] - sum(max(0, seconds(max(first, at), min(last, at + datetime.timedelta(seconds=long))))
                         for long, at in gaps)


def said_limit(limit, hop=False):
    return " (no limit: only told)" if limit is None else " (limit: %d s%s)" % (
        limit, ", without the time in which nobody looked" if hop else "")


def judge_probe(probe, seen, limit, began, now, down=None):
    """(exit code, level, text). SEEN: {node: looks() from BEGAN on}. NOW: when they were
    asked for. DOWN, in a hop: {node: away() of what runs on the node itself}"""
    later, never, told = [], [], []
    if not seen:
        never.append("there is no node to ask")
    for node, rows in seen.items():
        if not rows:
            never.append("nobody asked from %s" % node)
            continue
        found, gaps, gone = stops(rows), away(rows), (down or {}).get(node, [])
        longest, first, _ = max(found, default=(0, None, True))
        if found and not found[-1][2]:
            later.append("it has not come back on %s since %s" % (node, clock(found[-1][1])))
        counted = max([looked(stop, gone) for stop in found], default=0)
        if counted > limit:
            never.append("%d s on %s is more than %d" % (counted, node, limit))
        # A log that begins late, or that ends early, says nothing of the rest: in a hop too,
        # where only a node that is away may leave a gap, and not for ever.
        missing = away([(began, True), rows[0]]) + [
            gap for gap in gaps if looked(gap, gone) > UNSEEN or gap[0] > HOP_AWAY]
        if missing:
            never.append("nobody asked from %s for %d s from %s" % (node, max(missing)[0], clock(max(missing)[1])))
        if seconds(rows[-1][0], now) > UNSEEN:
            later.append("nobody asks from %s since %s" % (node, clock(rows[-1][0])))
        told.append("%s %d s%s%s" % (
            node, longest, " from %s" % clock(first) if first else "",
            ", and nobody looked there for %d s from %s" % (max(gaps)[0], clock(max(gaps)[1])) if gaps else ""))
    text = "%s stood still at a time for at most: %s%s" % (
        PROBES[probe], ", ".join(told) or "not known", said_limit(limit, down is not None))
    if later or never:
        return NEVER if never else LATER, "FAIL", "; ".join(never + later + [text])
    return 0, "PASS", text


def agents_of(pods):
    """{uid: (host, when it was made)} of Cilium's agents"""
    return {pod["metadata"].get("uid"): ((pod.get("spec") or {}).get("nodeName"), pod["metadata"].get("creationTimestamp"))
            for pod in pods.get("items") or []
            if (pod["metadata"].get("labels") or {}).get("k8s-app") == "cilium"}


def whole(stamp):
    """Whether it is a time as lab-cni-agents.sh writes it. Not when the connection ended in the
    middle of a row: what is left may be no time, or another one."""
    return re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", stamp) is not None


def rows_of(text):
    """({uid: (host, time)} of the agents that somebody saw go, {uid: (when its new pod was
    made or None, when it was Ready)}, {uid: when somebody last saw it wait}, {uid: when
    somebody last looked, with an answer or without}). A row that was cut is no word of
    anybody. TEXT: cni-agents.txt"""
    gone, made, waited, tried = {}, {}, {}, {}
    for row in map(str.split, text.splitlines()):
        if not row or not whole(row[-1]) and row[-1] != "never":
            continue
        # The first word counts: who looks may begin again, and see the same one go once more.
        if len(row) == 4 and row[0] == "agent":             # agent UID HOST TIME
            gone.setdefault(row[1], (row[2], when(row[3])))
            waited.setdefault(row[1], when(row[3]))
            tried.setdefault(row[1], when(row[3]))
        elif len(row) == 4 and row[0] == "waits":           # waits UID HOST TIME
            waited[row[1]] = tried[row[1]] = when(row[3])
        elif len(row) == 4 and row[0] == "no-answer":       # no-answer UID HOST TIME
            tried[row[1]] = when(row[3])
        elif len(row) == 5 and row[0] == "new-pod":         # new-pod UID HOST MADE READY
            made.setdefault(row[1], (row[3] if whole(row[3]) else None, row[4]))     # or "not-made"
    return gone, made, waited, tried


def judge_agents(rows, names, before, after, now):
    """(level, text). ROWS: rows_of(). NAMES: {host: the lab's name}. BEFORE and AFTER:
    agents_of() then and now. NOW: when the rows were asked for"""
    if not before or not after:
        return "WARN", "it is not known which agents of Cilium there were"
    gone, made, waited, tried = rows
    replaced = {uid: names.get(host, host) for uid, (host, _) in before.items() if uid not in after}
    missed = sorted(node for uid, node in replaced.items() if uid not in gone)
    said = ["nobody saw the agent go away on %s, so nobody made a pod there" % ", ".join(missed)] if missed else []
    said += ["nobody looks at the new pod on %s since %s, and %s then" % (
        names.get(host, host), clock(tried[uid]),
        "it still waited" if waited[uid] == tried[uid] else "the cluster did not answer")
        for uid, (host, _) in gone.items() if uid not in made and seconds(tried[uid], now) > UNSEEN]
    if said:
        return "WARN", "; ".join(said)
    return "PASS", "each agent of Cilium that was replaced was seen going away: %s" % ", ".join(
        sorted(replaced.values())) if replaced else "no agent of Cilium was replaced"


def judge_new_pods(rows, names, hop, before, after, now):
    """(exit code, level, text). The same as in judge_agents(), which says what is missing"""
    limit = None if hop else LIMITS["new-pod"]
    gone, made, waited, tried = rows
    seen, missing = judge_agents(rows, names, before, after, now)
    if not gone:
        return 0, "WARN", "not measured: %s" % (
            missing if seen == "WARN" else "no agent of Cilium went away")
    later, never, waits, unseen = [], [], {}, set()
    for uid, (host, at) in gone.items():
        node = names.get(host, host)
        first, last = made.get(uid, (None, None))
        # A user's wait begins when the agent goes, and not when the pod could be made. Who
        # looks may see it late, but the next agent is only made when the old one is gone.
        first = min([at] + ([when(first)] if first else []) + [
            when(born) for next_host, born in after.values() if born and next_host == host and uid not in after])
        if last == "never":
            never.append("the pod that was made on %s at %s never got Ready" % (node, clock(at)))
        elif last:
            waits[node] = max(waits.get(node, (0, None)), (seconds(first, when(last)), first))
        elif limit is not None and seconds(first, waited[uid]) > limit:
            never.append("the pod that was made on %s at %s was seen waiting for %d s, more than %d" % (
                node, clock(at), seconds(first, waited[uid]), limit))
        elif seconds(tried[uid], now) > UNSEEN:
            unseen.add(node)        # who looks lost its connection, or rebooted, in a hop
        else:
            later.append("the pod that was made on %s at %s has not been seen Ready" % (node, clock(at)))
    if limit is not None:
        never += ["%d s on %s is more than %d" % (wait, node, limit)
                  for node, (wait, _) in waits.items() if wait > limit]
    said = "a pod that was made on a node when its Cilium agent went away waited: %s%s" % (
        ", ".join("%s %d s from %s" % (node, wait, clock(at)) for node, (wait, at) in sorted(waits.items())) or "not known",
        said_limit(limit))
    if unseen:
        said += ". Not seen to its end on %s" % ", ".join(sorted(unseen))
    stayed = sorted(names.get(host, host) for uid, (host, _) in before.items() if uid in after and uid not in gone)
    if stayed:
        said += ". The agent did not go away on %s" % ", ".join(stayed)
    if seen == "WARN":
        said += ". But " + missing
    if later or never:
        return NEVER if never else LATER, "FAIL", "; ".join(never + later + [said])
    return 0, "PASS" if waits and seen == "PASS" else "WARN", said


def names_of(directory):
    """{host name: the lab's name of the node}, in the lab's order"""
    return {host: node for node, host in map(str.split, load(directory, "cni-nodes.txt").splitlines())}


def nodes_of(directory, probe):
    """The nodes from which the probe is asked, or, for the ingress, at which"""
    hosts = load(directory, "cni-traefik.txt").split()
    return [node for host, node in names_of(directory).items() if probe != "ingress" or host in hosts]


def asked(probe):
    """What the check of PROBE asks for"""
    return ("policy", "forbidden") if probe == "policy" else (probe,)


def cmd_answers(args):
    waits = ["%s from %s" % (what, node) for probe in args.probes for what in asked(probe)
             for node in nodes_of(args.dir, probe) if not (looks(args.dir, node, what) or [(0, False)])[-1][1]]
    if "ingress" in args.probes and not nodes_of(args.dir, "ingress"):
        waits.append("ingress: Traefik runs on no node")
    known = {host for host, _ in agents_of(load(args.dir, "cni-agents-before.json")).values()}
    waits += ["the agent of %s is not known" % node for host, node in names_of(args.dir).items() if host not in known]
    if waits:
        line("FAIL", "cni-before", "no answer yet: %s" % ", ".join(waits))
        return LATER
    line("PASS", "cni-before", "every node gets an answer from: %s. Envoy refuses a path that the rule forbids. "
         "Traefik runs on: %s" % (", ".join(args.probes), ", ".join(nodes_of(args.dir, "ingress"))))
    return 0


def new_traefik(directory):
    """"OLD -> NEW", the images of Traefik before the sync and now. None when they are the
    same, or when one of them is not known."""
    old, new = (sorted({image for pod in load(directory, name).get("items") or []
                        if pod["metadata"].get("namespace") == "traefik" for image in images(pod)})
                for name in ("pods-before.json", "pods.json"))
    return "%s -> %s" % (", ".join(old), ", ".join(new)) if old and new and old != new else None


def came_through(directory, nodes, began):
    """Which node got an answer from the path that the rule forbids, how often, and when first"""
    found = {node: [at for at, came in looks(directory, node, "forbidden", began, "open") if came] for node in nodes}
    return ["the HTTP rule does not hold on %s: a path that it forbids was answered %d times, first at %s" % (
        node, len(times), clock(times[0])) for node, times in found.items() if times]


def cmd_traffic(args):
    names, codes, now = names_of(args.dir), [], when(args.now)
    began = load(args.dir, "cni-began.txt").strip()
    if not names or not began:
        line("FAIL", "cni-probes", "the nodes or the beginning are not known, so nobody looked")
        return NEVER
    began = when(began)
    # A node is away when none of its loops looked. One that stood still alone is no reboot.
    down = {node: away(sorted(look for what in PROBES if what != "ingress" for look in looks(args.dir, node, what, began)))
            for node in names.values()} if args.hop else None
    for probe in ("service", "policy", "ingress", "guest"):
        limit = HOP_LIMIT if args.hop else LIMITS[probe]
        # Its old pod is gone before the new image is there, as with Envoy.
        moved = new_traefik(args.dir) if probe == "ingress" and not args.hop else None
        if probe in args.probes:
            nodes, found = nodes_of(args.dir, probe), []
            for what in asked(probe):
                seen = {node: looks(args.dir, node, what, began) for node in nodes}
                found.append(judge_probe(what, seen, DOWNLOAD if moved else limit, began, now, down))
            if probe == "policy":
                found += [(NEVER, "FAIL", text) for text in came_through(args.dir, nodes, began)]
            bad = [one for one in found if one[0]]
            code = NEVER if NEVER in [one[0] for one in bad] else LATER if bad else 0
            level, text = "FAIL" if bad else "PASS", "; ".join(one[2] for one in bad or found)
            longest = max((stop[0] for rows in seen.values() for stop in stops(rows)), default=0)
            if moved and level == "PASS" and longest > limit:
                line("WARN", "cni-traefik", "the ingress stood still for %d s, more than the %d s that it may "
                     "without a new image. Traefik's image changed: %s" % (longest, limit, moved))
        else:
            code, level, text = 0, "WARN", "not measured: this run has no guest"
        line(level, "cni-" + probe, text)
        codes.append(code)
    rows = rows_of(load(args.dir, "cni-agents.txt"))
    before, after = (agents_of(load(args.dir, name)) for name in ("cni-agents-before.json", "pods.json"))
    level, text = judge_agents(rows, names, before, after, now)
    line(level, "cni-agents", text)
    code, level, text = judge_new_pods(rows, names, args.hop, before, after, now)
    line(level, "cni-new-pod", text)
    codes.append(code)
    return NEVER if NEVER in codes else max(codes)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, run in (("kickstart", cmd_kickstart), ("answers", cmd_answers), ("cluster", cmd_cluster),
                      ("traffic", cmd_traffic)):
        p = sub.add_parser(name)
        p.set_defaults(run=run)
        if name != "kickstart":
            p.add_argument("dir")
        if name in ("answers", "traffic"):
            p.add_argument("--probes", required=True, type=lambda text: text.split(","))
        if name == "cluster":
            p.add_argument("--nodes", type=int, required=True)
            p.add_argument("--name", default="cni")
        if name == "traffic":
            p.add_argument("--now", required=True)
            p.add_argument("--hop", action="store_true")
    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
