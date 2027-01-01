#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""What only a cluster with three control planes has in the lab (the size lab-3control),
read from what lab-control.sh saved in DIR.

    lab-control-checks.py kickstart ADDRESS/BITS < KICKSTART
                                                the same one, with kube-vip and ADDRESS for
                                                the API, in a network of that size
    lab-control-checks.py cluster DIR --api ADDRESS [--name CHECK]
                                                three control planes behind kube-vip, and an
                                                etcd with three healthy members?
    lab-control-checks.py answers DIR           exit 0 once every look has an answer, else 10
    lab-control-checks.py looks DIR --api ADDRESS --now T [--hop]
                                                what those who looked saw. T: when the rows
                                                were asked for
    lab-control-checks.py next DIR              with LAB_FAULT=etcd-stays-away: did the hop go on
                                                to the next control plane, or did it hold?

kickstart: the bootstrap ISO's own (/osbuild.ks), with the other words where an admin writes
them: --ha, --api-control-endpoint and --api-control-endpoint-subnet of the %addon line, and
cluster.ha.type below it. Exit 1 when the place is not there exactly once: a cluster without
kube-vip must not come out of it in silence. And one more section: an installer that gives up writes
the end of its log to the serial console.

cluster: the check `controls`, or `controls-first` right after the install. By
control-nodes.json, control-pods.json, control-config.json, control-manifest.json, and what
etcd's own tool says: etcd-members.json, etcd-health.json. What has no answer there is "not known",
and as red as what is wrong. Exit 10 while it may still come.

looks: three checks, from the rows of lab-control-look.py (control-looks.txt), from
control-began.txt on. That script says what each look is. And a line that is never red.

  api-address    the API at the address that kube-vip gives to one of the nodes. Red: no
                 answer there, or an API server that is not ready, for longer than API_LIMIT
                 at a time
  etcd-members   Red: two of the three members away at the same time, for longer than BLIP.
                 Or one goes while another one that came back has not been up to date with a
                 majority since ("whole"): then the next node did not wait for etcd. A WARN
                 when one goes without a hop: nothing asked it to. And when nobody saw one go in
                 a hop, which reboots each node: then nobody saw what etcd did. A member that runs is not
                 away: with the other two away it has no quorum, else it is slow. Both are only
                 told, and red when its API server is not ready at the end
  ingress-nodes  Traefik at the address of each node. Red: longer than the limit at one node,
                 without the time in which that node was off. Or two nodes at the same time for
                 longer than TWO_LIMIT. In a hop a node may be off for HOP_OFF

  etcd-pods      when the API called the pod of each member not Ready, by control-ready.txt. The
                 operator sees the members like this, and the kubelet asks etcd itself. A WARN
                 when two were not Ready at the same time, or when the API was never asked

A stop is the time from the first look without an answer to the next one with one, so a few
seconds too long. The three checks are red when something has not come back at the end, and when
nobody looked for longer than UNSEEN, from the first moment to T: the one who looks is on no
node, so no reboot takes it away. Exit 10 while something may still come back.

next: the line `etcd-next`, for a hop in which the etcd of the first node does not come back after
its reboot, and the node does. FAIL: the hop went on, and the next control plane went too. PASS: it
held, by the operator's finding EtcdMemberAway. WARN: it stopped for something else, or the fault did
not take hold, so it says nothing about that. The run is red in each case: it was broken on purpose.

Every line is a check, as node-checks.py prints them: PASS, WARN or FAIL, name, text.
"""

import argparse
import datetime
import importlib.machinery
import importlib.util
import itertools
import os
import re
import sys


def sibling(name):
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), name + ".py")
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), path)
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


CNI = sibling("lab-cni-checks")     # how rows become stops, and how a check is printed
away, clock, images, line, load, looked, seconds, stops, when = (
    CNI.away, CNI.clock, CNI.images, CNI.line, CNI.load, CNI.looked, CNI.seconds, CNI.stops, CNI.when)
LATER, NEVER, UNSEEN = CNI.LATER, CNI.NEVER, CNI.UNSEEN

NODES = 3
# Seconds. kube-vip's lease lasts 15, and the others try every 2 to get it (k4all-upgrade
# writes both), so the address is elsewhere after 18 at most: that is what was seen by hand.
# etcd, whose leader may be on the same node, needs 1 or 2 more. This is twice that, and less
# than the 50 after which Kubernetes calls a node that cannot reach the API NotReady.
API_LIMIT = 40
# One look at a port may fail on a machine that is busy. That is no member that went away.
BLIP = 3
# At one node, as with Cilium: 30, and 300 in a hop or while a node pulls a new Traefik.
INGRESS_LIMIT, MOVED_LIMIT = 30, 300
# A hop and a roll-out of Traefik both take one node at a time, so no time is normal here. This
# is for a Traefik that is Ready and has not read its routes yet.
TWO_LIMIT = 60
HOP_OFF = 600           # a node reboots in 2 to 4 minutes in this lab
ROW_RE = re.compile(r"^(\S+Z) (\S+) (\w+) (ok|no)$", re.M)
READY_RE = re.compile(r"^(\S+Z) (node|etcd|-) (\S+) (\S+)$", re.M)
# The operator's own word for it (k4all-operator, internal/readiness): "etcd" alone is also in the
# name of a pod, which it may name for something else.
FINDING = "EtcdMemberAway"
NO_ANSWER = ("-", "-")      # a row of control-ready.txt for a question that the API did not answer
# The installers up to v2.8.3 install nothing without the size too, and nothing else reads it.
KS_WORDS = ((r"^(%addon com_k4all_installer .*)--ha=none\b",
             r"\1--ha=kubevip --api-control-endpoint=@API@ --api-control-endpoint-subnet=@BITS@", "--ha=none of the %addon line"),
            (r'^(\s*"ha": *\{ *"type": *)"none"', r'\1"kubevip"', "cluster.ha.type"))
# An installer that gives up says why on its own screen, waits 180 s and restarts.
KS_ONERROR = """
%onerror
{
    echo "k4all-lab: the installer gives up"
    tail -n 120 /tmp/anaconda.log
    echo "k4all-lab: that is all it says"
} >/dev/ttyS0 2>&1
%end
"""


def cmd_kickstart(args):
    address, _, bits = args.address.partition("/")
    if not bits:
        print("the address needs the size of its network: %s/24" % address, file=sys.stderr)
        return 2
    text = sys.stdin.read()
    for pattern, new, what in KS_WORDS:
        text, count = re.subn(pattern, new.replace("@API@", address).replace("@BITS@", bits), text, flags=re.M)
        if count != 1:
            print("the kickstart of the ISO has %s %d times, not once" % (what, count), file=sys.stderr)
            return 1
    sys.stdout.write(text.rstrip("\n") + "\n" + KS_ONERROR)
    return 0


# ---------------------------------------------------------------------------
# The cluster
# ---------------------------------------------------------------------------
def is_ready(item):
    return any(c.get("type") == "Ready" and c.get("status") == "True"
               for c in (item.get("status") or {}).get("conditions") or [])


def judge_cluster(nodes, pods, config, manifest, members, health, lease, address):
    """(exit code, level, text). Each of the seven is empty when nobody answered: then it says nothing of the cluster"""
    unknown = [what for facts, what in (
        (nodes, "the control planes"), (config, "the ClusterConfig"), (pods, "kube-vip on the nodes"),
        (manifest, "the version of kube-vip in the release"), (members, "the members of etcd"), (health, "the health of etcd"),
        (lease, "who has the address %s" % address)) if not facts]
    problems = []
    controls = sorted(node["metadata"]["name"] for node in nodes.get("items") or []
                      if "node-role.kubernetes.io/control-plane" in (node["metadata"].get("labels") or {}) and is_ready(node))
    if nodes and len(controls) != NODES:
        problems.append("%d Ready control planes, not %d" % (len(controls), NODES))
    ha = ((config.get("spec") or {}).get("cluster") or {}).get("ha") or {}
    if config and (ha.get("type"), ha.get("apiControlEndpoint")) != ("kubevip", address):
        problems.append("the ClusterConfig says %s with the address %s, not kubevip with %s" % (
            ha.get("type") or "no HA", ha.get("apiControlEndpoint") or "none", address))
    want = (((manifest.get("spec") or {}).get("components") or {}).get("kube-vip") or {}).get("version")
    run = {}
    for pod in pods.get("items") or []:
        if pod["metadata"].get("namespace") == "kube-system" and pod["metadata"]["name"].startswith("kube-vip-"):
            tag = "/".join(image.partition("@")[0].rpartition(":")[2] for image in images(pod))
            run[(pod.get("spec") or {}).get("nodeName")] = tag if is_ready(pod) else "%s, not ready" % tag
    for node in controls if pods and manifest else ():
        if not want or run.get(node) != want:
            problems.append("kube-vip on %s: %s, not %s" % (node, run.get(node, "none"), want or "one that the release names"))
    voting = [member.get("name") for member in members.get("members") or []
              if member.get("name") and not member.get("isLearner")]
    if members and (len(voting) != NODES or nodes and sorted(voting) != controls):
        problems.append("the voting members of etcd: %s" % (", ".join(sorted(voting)) or "none"))
    well = [one for one in health if one.get("health") is True]
    if health and (len(well) != NODES or len(health) != NODES):
        problems.append("%d healthy members of etcd, not %d" % (len(well), NODES))
    holder = (lease.get("spec") or {}).get("holderIdentity")
    if lease and (not holder or nodes and holder not in controls):
        problems.append("no node has the address %s: its lease says %s" % (address, holder or "nothing"))
    if unknown:
        problems.append("not known (no answer): " + ", ".join(unknown))
    if problems:
        return LATER, "FAIL", "; ".join(problems)
    return 0, "PASS", "three control planes, each a healthy voting member of etcd, kube-vip %s on each. %s is at %s" % (
        want, address, holder)


def cmd_cluster(args):
    health = load(args.dir, "etcd-health.json")
    code, level, text = judge_cluster(*(load(args.dir, name + ".json") for name in (
        "control-nodes", "control-pods", "control-config", "control-manifest", "etcd-members")),
        health if isinstance(health, list) else [], load(args.dir, "control-lease.json"), args.api)
    line(level, args.name, text)
    return code


# ---------------------------------------------------------------------------
# What was seen from outside
# ---------------------------------------------------------------------------
def rows_of(directory, began=None):
    """{(who, what): [(time, whether it was ok)]}, oldest first, from BEGAN on"""
    found = {}
    for at, who, what, word in ROW_RE.findall(load(directory, "control-looks.txt")):
        if began is None or when(at) >= began:
            found.setdefault((who, what), []).append((when(at), word == "ok"))
    return {key: sorted(rows) for key, rows in found.items()}


def names_of(directory):
    return [text.split()[0] for text in load(directory, "control-hosts.txt").splitlines() if text.strip()]


def ready_of(directory, began):
    """({(node or etcd, NAME): [(time, whether the API called it Ready)]}, [(time, whether the API
    answered)]), oldest first, from BEGAN on. A pod that the API does not have is not Ready"""
    hosts = [text.split() for text in load(directory, "control-hosts.txt").splitlines() if len(text.split()) == 2]
    looks = {}
    for at, what, host, word in READY_RE.findall(load(directory, "control-ready.txt")):
        if when(at) >= began:
            looks.setdefault(when(at), {})[(what, host)] = word
    looks = sorted(looks.items())
    return {(what, name): [(at, said.get((what, host)) == "True") for at, said in looks if NO_ANSWER not in said]
            for what in ("node", "etcd") for name, host in hosts}, [(at, NO_ANSWER not in said) for at, said in looks]


def unseen(what, rows, began, now):
    """([why it is red], [why it is not over yet]): whether somebody looked all the time"""
    if not rows:
        return ["nobody looked at %s" % what], []
    gaps = away([(began, True)] + rows)
    return (["nobody looked at %s for %d s from %s" % (what, max(gaps)[0], clock(max(gaps)[1]))] if gaps else [],
            ["nobody looks at %s since %s" % (what, clock(rows[-1][0]))] if seconds(rows[-1][0], now) > UNSEEN else [])


def spells(rows, least=0):
    """[(from, to)] of the stops that lasted longer than LEAST"""
    return [(first, first + datetime.timedelta(seconds=long)) for long, first, _ in stops(rows) if long > least]


def overlaps(first, second):
    """[(from, to)] in which both were away, each of them spells()"""
    both = ((max(a[0], b[0]), min(a[1], b[1])) for a, b in itertools.product(first, second))
    return [(begin, end) for begin, end in both if end > begin]


def together(found):
    """(seconds, from, names) of the longest time in which two of FOUND, {name: spells()},
    were away at the same time"""
    best = (0, None, ())
    for (one, first), (two, second) in itertools.combinations(sorted(found.items()), 2):
        for begin, end in overlaps(first, second):
            if seconds(begin, end) > best[0]:
                best = (seconds(begin, end), begin, (one, two))
    return best


def verdict(never, later, told, warn=""):
    if never or later:
        return NEVER if never else LATER, "FAIL", "; ".join(never + later + [told])
    return 0, "WARN" if warn else "PASS", "%s; %s" % (warn, told) if warn else told


def longest(rows):
    return max(stops(rows), default=(0, None, True))


def judge_api(rows, address, began, now):
    never, later, told = [], [], []
    for what, bad, text in (("answers", "gave no answer", "did not answer"), ("ready", "was not ready", "was not ready")):
        seen = rows.get(("api", what), [])
        red, wait = unseen("the API's address", seen, began, now)
        never, later = never + red, later + wait
        long, first, _ = longest(seen)
        if long > API_LIMIT:
            never.append("the API at %s %s for %d s from %s, more than %d" % (address, bad, long, clock(first), API_LIMIT))
        if seen and not seen[-1][1]:
            later.append("it %s since %s" % (bad, clock(stops(seen)[-1][1])))
        told.append("%s for at most %d s at a time%s, in %d stops" % (
            text, long, " from %s" % clock(first) if first else "", len(stops(seen))))
    return verdict(list(dict.fromkeys(never)), list(dict.fromkeys(later)), "the API at %s %s; and %s (limit: %d s)" % (
        address, *told, API_LIMIT))


def judge_etcd(rows, names, began, now, hop):
    never, later, told = [], [], []
    seen = {name: rows.get((name, "etcd"), []) for name in names}
    whole = {name: rows.get((name, "whole"), []) for name in names}
    if len(names) != NODES:
        never.append("%d nodes are known, not %d" % (len(names), NODES))
    for name in names:
        for part in (seen, whole):
            red, wait = unseen("etcd on %s" % name, part[name], began, now)
            never, later = never + red, later + wait
    gone = {name: spells(seen[name], BLIP) for name in names}
    long, first, both = together(gone)
    if long > BLIP:
        never.append("two of three members were away at the same time, %s and %s, for %d s from %s" % (
            *both, long, clock(first)))
    for one, two in itertools.permutations(names, 2):
        for begin, _ in gone[one]:
            back = max((end for _, end in gone[two] if end <= begin), default=None)
            if back and not any(good for at, good in whole[two] if back <= at <= begin):
                never.append("the member of %s went away at %s, and that of %s, back since %s, was not up to date yet" % (
                    one, clock(begin), two, clock(back)))
    for name in names:
        others = [other for other in names if other != name]
        if seen[name] and whole[name] and not seen[name][-1][1]:
            later.append("the member of %s is not back" % name)
        elif seen[name] and whole[name] and not whole[name][-1][1]:
            alone = all(seen[other] and not seen[other][-1][1] for other in others)
            later.append("the member of %s runs, and %sthe API server of its node is not ready since %s" % (
                name, "has no quorum: " if alone else "", clock(stops(whole[name])[-1][1])))
        off = max(((seconds(*spell), spell[0]) for spell in gone[name]), default=(0, None))
        # While the member ran. With a reboot around it it is neither of the two. Without a quorum
        # no disk helps, and else it is what a slow disk does.
        no_quorum = [spell for one, two in itertools.combinations(others, 2) for spell in overlaps(gone[one], gone[two])]
        ran = [(seconds(*spell), spell[0], bool(overlaps([spell], no_quorum))) for spell in spells(whole[name])
               if not overlaps([spell], gone[name])]
        cut = max(((long, first) for long, first, alone in ran if alone), default=(0, None))
        told.append("%s away for at most %d s%s,%s slow for at most %d s" % (
            name, off[0], " from %s" % clock(off[1]) if off[1] else "",
            " without a quorum for at most %d s from %s," % (cut[0], clock(cut[1])) if cut[1] else "",
            max((long for long, _, alone in ran if not alone), default=0)))
    stayed = [name for name in names if not gone[name]]
    lost, warn = sorted(set(names) - set(stayed)), ""
    if hop and stayed:
        warn = "a hop reboots every node, and nobody saw the member go away of: %s" % ", ".join(stayed)
    elif lost and not hop:
        warn = "a member went away and nothing asked it to: %s" % ", ".join(lost)
    return verdict(list(dict.fromkeys(never)), list(dict.fromkeys(later)),
                   "never two members at the same time: " * (not never) + ", ".join(told), warn)


def judge_pods(ready, answers, names):
    """(level, text). It is for a person: etcd-members has the verdict"""
    seen = {name: ready.get(("etcd", name)) or [] for name in names}
    if not any(seen.values()):
        return "WARN", "the API was never asked for the pods of etcd, or never answered"
    told = []
    for name in names:
        times = ["from %s %s" % (clock(first), "to %s" % clock(first + datetime.timedelta(seconds=long)) if back else "on")
                 for long, first, back in stops(seen[name])]
        told.append("%s not Ready %s" % (name, ", ".join(times)) if times else "%s always Ready" % name)
    long, first, both = together({name: spells(seen[name]) for name in names})
    silent, since, _ = longest(answers)
    return "WARN" if both else "PASS", "by the API the pods of etcd were: %s. %s. Asked %d times%s" % (
        "; ".join(told), "Two at the same time, %s and %s, for %d s from %s" % (*both, long, clock(first))
        if both else "Never two at the same time", len(answers),
        ", no answer for at most %d s from %s" % (silent, clock(since)) if since else "")


def operator_says(upgrade):
    """The phase and the message of the ClusterUpgrade, what blocks it, and what it says of a node.
    Empty when nobody could ask"""
    if not upgrade:
        return ""
    status = upgrade.get("status") or {}
    told = ["%s: %s" % (status.get("phase") or "nothing", status.get("message") or "")]
    told += ["%s: %s" % (one.get("reason"), one.get("message") or "") for one in status.get("conditions") or []
             if (one.get("type"), one.get("status")) == ("Blocked", "True")]
    told += ["%s: %s" % (node.get("name"), node["message"]) for node in status.get("nodes") or [] if node.get("message")]
    return "; ".join(told)


def judge_next(rows, names, ready, upgrade, kubelets):
    """(level, text)"""
    first = names[0]
    gone = stops(rows.get((first, "etcd"), []))
    if not gone or gone[-1][2]:
        return "WARN", "the fault did not take hold, so this says nothing: the etcd of %s %s" % (
            first, "came back after %d s" % gone[-1][0] if gone else "never went away")
    since, turns = gone[-1][1], sorted((spell[0], name) for name in names[1:] for spell in spells(rows.get((name, "etcd"), []), BLIP))
    if turns and turns[0][0] < since:
        return "WARN", "this says nothing: the etcd of %s went away at %s, before that of %s at %s" % (
            turns[0][1], clock(turns[0][0]), first, clock(since))
    says = operator_says(upgrade)
    until = turns[0][0] if turns else None
    known = [good for at, good in ready.get(("node", first)) or [] if until is None or at <= until]
    node = "nobody knows whether the node was Ready" if not known else "the API called the node %s" % (
        "Ready" if known[-1] else "not Ready")
    node += "".join(" (its kubelet asks %s)" % url for name, url in kubelets if name == first)
    away_since = "the etcd of %s is away since %s, and %s" % (first, clock(since), node)
    if turns:
        return "FAIL", "the hop WENT ON: %s. The etcd of %s went away all the same, %d s later, at %s" % (
            away_since, turns[0][1], seconds(since, until), clock(until))
    if not known or not known[-1]:
        return "WARN", "the hop stopped, and not for etcd: %s. %s" % (
            away_since, "The operator says: " + says if says else "Nobody could ask the operator")
    if not says:
        return "WARN", "the hop stopped, and nobody could ask the operator why: %s" % away_since
    if FINDING not in says:
        return "WARN", "the hop stopped, and the operator does not say that it is for etcd (%s): %s. It says: %s" % (
            FINDING, away_since, says)
    return "PASS", "the hop HELD, by the finding %s: %s. No other control plane went in the %d s until the end. The operator says: %s" % (
        FINDING, away_since, gone[-1][0], says)


def cmd_next(args):
    names, began = names_of(args.dir), load(args.dir, "control-began.txt").strip()
    if not names or not began:
        line("WARN", "etcd-next", "nobody looked, so this says nothing")
        return 0
    began = when(began)
    kubelets = [text.split() for text in load(args.dir, "control-kubelets.txt").splitlines() if len(text.split()) == 2]
    level, text = judge_next(rows_of(args.dir, began), names, ready_of(args.dir, began)[0],
                             load(args.dir, "clusterupgrade.json"), kubelets)
    line(level, "etcd-next", text)
    return 0


def moved_traefik(directory):
    old, new = (sorted({image for pod in load(directory, name).get("items") or []
                        if pod["metadata"].get("namespace") == "traefik" for image in images(pod)})
                for name in ("control-pods-before.json", "control-pods.json"))
    return bool(old and new and old != new)


def judge_ingress(rows, names, began, now, hop, moved):
    never, later, told = [], [], []
    limit = MOVED_LIMIT if hop or moved else INGRESS_LIMIT
    seen = {name: rows.get((name, "ingress"), []) for name in names}
    if len(names) != NODES:
        never.append("%d nodes are known, not %d" % (len(names), NODES))
    for name in names:
        ports = rows.get((name, "on"), [])
        for what, part in (("the ingress of %s" % name, seen[name]), (name, ports)):
            red, wait = unseen(what, part, began, now)
            never, later = never + red, later + wait
        off = [(seconds(*spell), spell[0]) for spell in spells(ports, BLIP)] if hop else []
        if off and max(off)[0] > HOP_OFF:
            never.append("%s was off for %d s from %s, more than %d" % (name, max(off)[0], clock(max(off)[1]), HOP_OFF))
        counted = max([looked(stop, off) for stop in stops(seen[name])], default=0)
        if counted > limit:
            never.append("the ingress of %s gave no answer for %d s, more than %d" % (name, counted, limit))
        if seen[name] and not seen[name][-1][1]:
            later.append("the ingress of %s is not back" % name)
        told.append("%s %d s%s" % (name, counted, ", and the node was off for %d s" % max(off)[0] if off else ""))
    long, first, both = together({name: spells(seen[name]) for name in names})
    if long > TWO_LIMIT:
        never.append("the ingress of two nodes, %s and %s, gave no answer at the same time for %d s from %s, more than %d" % (
            *both, long, clock(first), TWO_LIMIT))
    return verdict(never, later, "no answer for at most: %s (limit: %d s%s). At two nodes at the same time: %d s" % (
        ", ".join(told), limit, ", without the time in which the node was off" if hop else "", long))


def cmd_looks(args):
    names, began, now = names_of(args.dir), load(args.dir, "control-began.txt").strip(), when(args.now)
    if not began:
        line("FAIL", "api-address", "the beginning is not known, so nobody looked")
        return NEVER
    began = when(began)
    rows, codes = rows_of(args.dir, began), []
    for name, (code, level, text) in (
            ("api-address", judge_api(rows, args.api, began, now)),
            ("etcd-members", judge_etcd(rows, names, began, now, args.hop)),
            ("ingress-nodes", judge_ingress(rows, names, began, now, args.hop, moved_traefik(args.dir)))):
        line(level, name, text)
        codes.append(code)
    level, text = judge_pods(*ready_of(args.dir, began), names)
    line(level, "etcd-pods", text)
    return NEVER if NEVER in codes else max(codes)


def cmd_answers(args):
    rows, names = rows_of(args.dir), names_of(args.dir)
    want = [("api", what) for what in ("answers", "ready")] + [
        (name, what) for name in names for what in ("on", "etcd", "whole", "ingress")]
    waits = ["%s %s" % key for key in want if not (rows.get(key) or [(None, False)])[-1][1]]
    if len(names) != NODES:
        waits.append("%d nodes are known, not %d" % (len(names), NODES))
    if waits:
        line("FAIL", "controls-before", "no answer yet: %s" % ", ".join(waits))
        return LATER
    line("PASS", "controls-before", "the API answers at its address, and every node has its etcd member, an API "
         "server that is ready and an ingress that answers")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, run in (("kickstart", cmd_kickstart), ("cluster", cmd_cluster), ("answers", cmd_answers), ("looks", cmd_looks),
                      ("next", cmd_next)):
        p = sub.add_parser(name)
        p.set_defaults(run=run)
        p.add_argument("address" if name == "kickstart" else "dir")
        if name in ("cluster", "looks"):
            p.add_argument("--api", required=True)
        if name == "cluster":
            p.add_argument("--name", default="controls")
        if name == "looks":
            p.add_argument("--now", required=True)
            p.add_argument("--hop", action="store_true")
    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
