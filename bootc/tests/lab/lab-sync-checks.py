#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The sync of a cluster patch in the lab: its plan, and what it left, read from
what lab-cluster-sync.sh saved. A cluster patch is a release with a new release
manifest and no OS image (docs/upgrades.md).

    lab-sync-checks.py plan GRAPH PATCH [--from START] [--via WAY] -o OUT.json
                       [--hop-graph FILE]
    lab-sync-checks.py manifest FILE GRAPH PATCH
    lab-sync-checks.py can-start DIR --patch P --image R --nodes N
                       --graph-url URL
    lab-sync-checks.py sync-state PATCH < state.json
    lab-sync-checks.py operator-state DIR --patch P
    lab-sync-checks.py node DIR --patch P --image R --nodes N --graph GRAPH
                       --graph-url URL --graph-reads COUNT [--sync-node]
                       --manifest FILE [--allow FILE] [--known-units FILE]
                       [--via WAY]
    lab-sync-checks.py cluster DIR --patch P --image R --nodes N --manifest FILE
                       --since T
    lab-sync-checks.py result OUT --graph GRAPH --patch P --start S
                       [--seconds N] [--hop] [--via WAY] [--workloads W]

WAY is who asks for the sync: command (default), operator or timer
(lab-cluster-sync.sh).

plan: refuse what the lab cannot test: PATCH is in clusterPatches of GRAPH, not
blocked, with an https manifest and its sha256, and START (default: its image
release) is that image release or reaches it by hops. Nor does it plan the timer's
sync of a prerelease: the tool takes one only by its name. OUT.json is GRAPH without
what is newer than PATCH, so nothing else is ahead of the nodes. The hop graph
ends at the image release and has no cluster patch: else a node that has hopped
would have the cluster patch ahead, and the hop's checks want nothing ahead.
Prints {"version", "start", "image", "digest", "hops", "manifest", "sha256"}.

manifest: a cluster on the image release that reads GRAPH syncs PATCH with FILE
(sync_graph of vm-graph.py, as in the VM test).

can-start: exit 0 once every node and the cluster run R and the operator has
read the graph; else 10, and what is missing. 12 when the cluster runs PATCH
already: nobody asked for it yet, and it does not go back.

sync-state: k4all-upgrade's state.json in one line. Exit 0 when PATCH is synced,
10 while it goes on, 12 on HOLD, 13 when it knows no sync of PATCH.

node, cluster: the checks, printed as node-checks.py does; most are its own, with
its check_sync on the sync node. Exit 1 when one fails. A fact that could not be read fails: it is never "nothing wrong".
A component that this cluster does not have is WARN, "not compared".

result: add to OUT/result.json what only a sync has (lab-sync.sh lists it).
"""

import argparse
import datetime
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
GOING, WAITS, HELD, NONE, REFUSED = 10, 11, 12, 13, 14
# Who asks for a sync: the mode that k4all-upgrade notes for it, and its name here.
WAYS = {"command": ("run", "k4all-upgrade run"), "operator": ("operator", "the operator's request"),
        "timer": ("auto", "the node's own timer")}
PREFIX = "k4all.magesgate.com/"
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
# What the node checks read. A command that failed leaves NAME.err (collect.sh).
NODE_FACTS = ("status.json", "status.txt", "plan.txt", "upgrade-config.yaml", "image-release.yaml",
              "bootc-status.json", "releasemanifest.json", "operator-deploy.json", "selinux.txt", "failed-units.txt", "boots.txt", "avc.txt",
              "nodes.json", "version.json", "pods.json", "node-user.txt",
              "clusterconfig.json", "bootc-before.json", "boot-before-sync.txt",
              "boot-after-sync.txt", "sync-start.txt")
MAY_BE_EMPTY = ("failed-units.txt",)
# The phases of a hop or a sync that is not in work on a node (k4all#300).
NOT_IN_WORK = ("PREFLIGHT", "IDLE", "ABANDONED")
CLUSTER_FACTS = ("releasemanifest-before.json", "releasemanifest.json", "clusterconfig.json",
                 "nodes.json", "pods.json", "pdbs.json", "pods-before.json", "events.json",
                 "clusterupgrade.json")
# The images whose tag is the component's version (seen in a lab's pods.json of
# v2.7.8, but for cilium and rook-ceph, which that cluster did not have). A name
# that ends with / or - is a prefix. The version of the other charts is not the
# version of what they run.
IMAGES = {
    "calico": ("quay.io/calico/",),
    "cert-manager": ("quay.io/jetstack/cert-manager-",),
    "cilium": ("quay.io/cilium/cilium", "quay.io/cilium/operator-generic"),
    "headlamp": ("ghcr.io/headlamp-k8s/headlamp",),
    "k4all-operator": ("ghcr.io/gpillon/k4all-operator",),
    "metallb": ("quay.io/metallb/",),
    "metrics-server": ("registry.k8s.io/metrics-server/metrics-server",),
    "nmstate": ("quay.io/nmstate/kubernetes-nmstate-",),
    "rook-ceph": ("docker.io/rook/ceph",),
}
# Whose pod it is, when neither the image above nor the namespace says it: the
# guests' virt-launcher, what kubeadm runs, which comes with the OS image, and
# Cilium's Envoy, whose tag is a version of its own.
POD_IMAGES = {
    "cilium": ("quay.io/cilium/cilium-envoy",),
    "kubevirt": ("quay.io/kubevirt/virt-",),
    "cdi": ("quay.io/kubevirt/cdi-",),
    "kubernetes": ("registry.k8s.io/etcd", "registry.k8s.io/coredns/", "registry.k8s.io/kube-"),
}
# What a cordon, and a pod that is thrown out, leave in the cluster's events.
DRAIN_EVENTS = ("NodeNotSchedulable", "Evicted", "TaintManagerEviction")
# and what a pod says of itself, in its condition DisruptionTarget
EVICTIONS = ("EvictionByEvictionAPI", "DeletionByTaintManager", "TerminationByKubelet")
EVENTS_LIVE = 3600      # seconds: the API server's --event-ttl


def load(name, *path):
    """A script beside this one, as a module."""
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(HERE, *path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    dont, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = dont
    return module


nc = load("node_checks", "..", "vm", "node-checks.py")
uc = load("lab_upgrade_checks", "lab-upgrade-checks.py")


def text_of(d, name):
    return (nc.read(os.path.join(d, name)) or "").strip()


def facts(d, name):
    """A JSON object that was saved, {} when it was not."""
    doc = nc.read_json(os.path.join(d, name))
    return doc if isinstance(doc, dict) else {}


def verdict(rep, name, problems, fine):
    if problems:
        rep.fail(name, "; ".join(problems))
    else:
        rep.ok(name, fine)


def check_read(rep, d, names):
    lost = [name for name in names
            if os.path.exists(os.path.join(d, name + ".err"))
            or not os.path.exists(os.path.join(d, name))
            or name not in MAY_BE_EMPTY and not text_of(d, name)
            or name.endswith(".json") and nc.read_json(os.path.join(d, name)) is None]
    verdict(rep, "evidence", ["could not be read: %s" % ", ".join(lost)] if lost else [],
            "all %d facts were read" % len(names))


# ---------------------------------------------------------------------------
# plan
# ---------------------------------------------------------------------------
def patch_entry(tool, graph, patch):
    version = tool.normalize_version(patch)
    found = [e for e in graph.get("clusterPatches") or [] if isinstance(e, dict)
             and tool.normalize_version(str(e.get("version") or "v0.0.0")) == version]
    if len(found) != 1:
        raise ValueError("%s is not a cluster patch of the graph (clusterPatches: %s)" % (
            version, ", ".join(str(e.get("version")) for e in graph.get("clusterPatches") or []
                               if isinstance(e, dict)) or "none"))
    return version, found[0]


def make_plan(graph, patch, start, via="command"):
    """(the plan, the graph of the sync, the graph of the hop or None)"""
    vg = load("vm_graph", "..", "vm", "vm-graph.py")
    tool = vg.load_tool()
    version, entry = patch_entry(tool, graph, patch)
    if entry.get("blocked"):
        raise ValueError("%s is blocked in the graph" % version)
    if not str(entry.get("manifest") or "").startswith("https://"):
        raise ValueError("%s: its manifest has no https URL: %r" % (version, entry.get("manifest")))
    if not SHA_RE.match(str(entry.get("manifestSha256") or "")):
        raise ValueError("%s: not a sha256: %r" % (version, entry.get("manifestSha256")))
    key = tool.parse_version(version)

    def upto(listed):
        return [e for e in listed if isinstance(e, dict)
                and tool.parse_version(str(e.get("version") or "v0.0.0")) <= key]
    out = dict(graph, releases=upto(graph.get("releases") or []),
               clusterPatches=upto(graph["clusterPatches"]))
    releases = tool.load_graph(out)
    problems = []
    patches = tool.load_cluster_patches(out, releases, warn=problems.append, need_manifest=True)
    # Its image release is the newest one before it that is not blocked, says the
    # tool: so no node on it has a hop ahead.
    problems += tool.validate_graph(releases) + tool.validate_cluster_patches(releases, patches)
    if problems:
        raise ValueError("the graph is invalid: %s" % "; ".join(problems))
    chosen = next(p for p in patches if p.version == version)
    if via == "timer" and chosen.prerelease:
        raise ValueError("%s is a prerelease: k4all-upgrade takes it only by its name (run --to, or the "
                         "operator's targetRelease), so no timer ever syncs it" % version)
    image = chosen.image_release
    start = tool.normalize_version(start) if start else image
    if start == image:
        hop_graph, hops = None, []
        [digest] = [e.get("indexDigest") for e in out["releases"]
                    if tool.normalize_version(e["version"]) == image]
        if not vg.DIGEST_RE.match(digest or ""):
            raise ValueError("%s: not an index digest: %r" % (image, digest))
    else:
        # the hop's own rules: START is older and reaches the image release
        hop_graph, start, hops, digest = vg.graph_upto(tool, out, image, start)
        hop_graph["clusterPatches"] = []
    return {"version": version, "start": start, "image": image, "digest": digest, "hops": hops,
            "manifest": entry["manifest"], "sha256": entry["manifestSha256"]}, out, hop_graph


def cmd_plan(args):
    with open(args.graph, encoding="utf-8") as fh:
        graph = json.load(fh)
    plan, out, hop_graph = make_plan(graph, args.patch, args.start, args.via)
    for path, doc in ((args.output, out), (args.hop_graph, hop_graph)):
        if path and doc:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(doc, indent=2) + "\n")
    print(json.dumps(plan))
    return 0


def cmd_manifest(args):
    vg = load("vm_graph", "..", "vm", "vm-graph.py")
    tool = vg.load_tool()
    with open(args.graph, encoding="utf-8") as fh:
        graph = json.load(fh)
    version, entry = patch_entry(tool, graph, args.patch)
    with open(args.file, "rb") as fh:
        data = fh.read()
    vg.sync_graph(tool, graph, version, entry.get("imageRelease"), data)
    if not components(yaml.safe_load(io.BytesIO(data))):
        raise ValueError("the manifest of %s has no components" % version)
    return 0


# ---------------------------------------------------------------------------
# before and during the sync
# ---------------------------------------------------------------------------
def stamp(manifest):
    """The release a ReleaseManifest is of."""
    return (((manifest or {}).get("spec") or {}).get("osImage") or {}).get("imageTag")


def components(manifest):
    return ((manifest or {}).get("spec") or {}).get("components") or {}


def node_problems(node):
    """As after a hop, but a phase that is not in work is no leftover."""
    meta = node["metadata"]
    marks = meta.get("annotations") or {}
    if marks.get(PREFIX + "upgrade-phase") in NOT_IN_WORK:
        marks = {k: v for k, v in marks.items() if k != PREFIX + "upgrade-phase"}
    return uc.node_problems(dict(node, metadata=dict(meta, annotations=marks)))


def nodes_not_on(nodes, image, count):
    problems = uc.missing(nodes, count)
    for node in nodes:
        found = (node["metadata"].get("annotations") or {}).get(PREFIX + "release")
        if not nc.same_version(found, image):
            problems.append("%s runs %s, not %s" % (node["metadata"]["name"], found, image))
    return problems


def cmd_can_start(args):
    waits = nodes_not_on(uc.items(args.dir, "nodes.json"), args.image, args.nodes)
    waits += [p for node in uc.items(args.dir, "nodes.json") for p in node_problems(node)]
    cluster = stamp(facts(args.dir, "releasemanifest.json"))
    if nc.same_version(cluster, args.patch):
        print("the cluster synced before the scenario asked: it runs %s already" % cluster)
        return HELD
    if not nc.same_version(cluster, args.image):
        waits.append("the cluster runs %s, not %s" % (cluster, args.image))
    _, _, status = uc.upgrade(args.dir)
    available = uc.condition(status, "GraphAvailable")
    if available.get("status") != "True" or status.get("graphUrl") != args.graph_url:
        waits.append("the operator has not read the graph: %s"
                     % (available.get("message") or "no answer"))
    if waits:
        print("; ".join(waits))
        return GOING
    return 0


def sync_state(state, patch):
    """(exit code, one line) for clusterSync of k4all-upgrade's state.json."""
    text = nc.sync_state(state if isinstance(state, dict) else {}, patch)
    if text == "NOSYNC":
        return NONE, "no sync of %s" % patch
    return 0 if text == "SYNCED" else HELD if text.startswith("HOLD: ") else GOING, text


def cmd_sync_state(args):
    try:
        code, text = sync_state(json.load(sys.stdin), args.patch)
    except ValueError:
        code, text = GOING, "state.json cannot be read"
    print(text)
    return code


def cmd_operator_state(args):
    """The operator's own word on targetRelease PATCH, by clusterupgrade.json. 0: it
    is over; 10: it goes on; 11: it waits, and why; 12: it failed; 14: the tool
    refuses the manifest, at each try."""
    meta, spec, status = uc.upgrade(args.dir)
    if not nc.same_version(spec.get("targetRelease"), args.patch) \
            or status.get("observedGeneration") != meta.get("generation"):
        print("the operator has not seen the target yet")
        return GOING
    text = "%s: %s" % (status.get("phase"), status.get("message") or "")
    if status.get("phase") == "Failed":
        code = HELD
    elif status.get("phase") == "Succeeded" and nc.same_version(status.get("currentRelease"), args.patch):
        code = 0
    elif ": not applied" in text:
        code = REFUSED
    elif uc.condition(status, "Blocked").get("status") == "True":
        blocked = uc.condition(status, "Blocked")
        code, text = WAITS, "%s: %s" % (blocked.get("reason"), blocked.get("message"))
    else:
        code = GOING
    print(text)
    return code


# ---------------------------------------------------------------------------
# node
# ---------------------------------------------------------------------------
def check_same_boot(rep, d):
    """no-reboot of check_sync, for a node that is not the sync node."""
    before, after = (text_of(d, "boot-%s-sync.txt" % when) for when in ("before", "after"))
    verdict(rep, "no-reboot", [] if before and before == after else
            ["boot %s before the sync, %s after" % (before or "unknown", after or "unknown")],
            "the same boot before and after the sync (%s)" % before)


def booted(d, name):
    """(ref, its digest, the deployment, staged) of `bootc status --json`"""
    status = facts(d, name).get("status") or {}
    entry = status.get("booted") or {}
    image = entry.get("image") or {}
    return ((image.get("image") or {}).get("image") or "", image.get("imageDigest") or "",
            (entry.get("ostree") or {}).get("checksum") or "", status.get("staged"))


def check_image(rep, d, image, digest):
    before, after = booted(d, "bootc-before.json"), booted(d, "bootc-status.json")
    ref, own, deployment, staged = after
    problems = []
    if not all(before[:3]) or not all(after[:3]):
        problems.append("the booted image could not be read: before %s, after %s"
                        % (before[:3], after[:3]))
    else:
        if before[:3] != after[:3]:
            problems.append("the booted image changed: %s, then %s" % (before[:3], after[:3]))
        if "@" in ref:
            how = "the graph's digest of %s" % image
            if not ref.endswith("@" + digest):
                problems.append("booted %s, not %s's digest %s" % (ref, image, digest))
        else:
            # An ISO leaves the tag of one architecture, whose digest is not
            # the index digest of the graph.
            how = "by its tag, digest %s" % own
            if ref.rpartition(":")[2] not in (image, image + "-amd64", image + "-arm64"):
                problems.append("booted %s, not the image of %s" % (ref, image))
    if staged:
        problems.append("a deployment is staged")
    own_release = nc.read(os.path.join(d, "image-release.yaml"))
    try:
        own_release = stamp(yaml.safe_load(own_release or ""))
    except (yaml.YAMLError, AttributeError):
        own_release = None
    if not nc.same_version(own_release, image):
        problems.append("the image's own manifest is of %s, not %s" % (own_release, image))
    verdict(rep, "image", problems, "" if problems else
            "as before the sync: %s (%s), nothing staged" % (ref, how))


def denied_at(row):
    try:
        return datetime.datetime.strptime(row.split()[0], "%Y-%m-%dT%H:%M:%S%z").timestamp()
    except (IndexError, ValueError):
        return None


def check_avc(rep, d, allow, image):
    """No denial since the sync started; the ones before are only shown."""
    mode = text_of(d, "selinux.txt")
    verdict(rep, "selinux", [] if mode == "Enforcing" else ["getenforce: %s" % (mode or "no answer")],
            "Enforcing")
    records = nc.read(os.path.join(d, "avc.txt"))
    problems, boots, labels = [], nc.parse_avc(records), nc.parse_avc(records, nc.LABEL_RE)
    if os.path.exists(os.path.join(d, "avc.txt.err")):
        problems.append("the audit records could not be read")
    if not boots or not boots[-1][2]:
        problems.append("no audit records of the running boot")
    try:
        start = int(text_of(d, "sync-start.txt"))
    except ValueError:
        problems.append("nobody knows when the sync started")
        start = 0
    rules = nc.load_allow(allow, image) if allow else []
    denials = [row for boot, named in zip(boots, labels) for row in boot[3]
               if row not in nc.allowed_denials(boot[3], named[3], rules)[0]]
    # A row without a time counts as one of the sync.
    since = [row for row in denials if (denied_at(row) or start) >= start]
    if since:
        problems.append("%d denials since the sync started" % len(since))
    verdict(rep, "avc", problems, "no denial since the sync started, %d audit/kernel lines in this boot"
            % (boots[-1][2] if boots else 0))
    rep.detail(since)
    if len(denials) > len(since):
        rep.warn("avc", "%d denials before the sync, not on the allow-list" % (len(denials) - len(since)))
    nc.check_labels(rep, d, rules)


def check_no_sync_open(rep, d, sync_node):
    """What `k4all-upgrade status` tells a person: nothing in progress, no HOLD.
    Only the sync node has a sync of its own (check_sync looks at that one)."""
    status, shown = facts(d, "status.json"), text_of(d, "status.txt")
    problems = []
    if "state" not in status or not shown:
        problems.append("k4all-upgrade status could not be read")
    if re.search(r"^HOLD:|cluster patch \S+ (is on hold|is being synced|waits)", shown, re.M):
        problems.append("k4all-upgrade status: %s" % " | ".join(
            line for line in shown.splitlines() if line.startswith(("HOLD:", "Cluster:"))))
    own = (status.get("state") or {}).get("clusterSync")
    if own and not sync_node:
        problems.append("this is not the sync node, and it has clusterSync %s"
                        % json.dumps(own, sort_keys=True))
    verdict(rep, "sync-status", problems, "no HOLD, no sync in progress")


def check_asked(rep, d, via):
    """The sync is the one that the scenario asked for: no other way did it before."""
    mode = (facts(d, "state.json").get("clusterSync") or {}).get("mode")
    wanted, who = WAYS[via]
    verdict(rep, "sync-asked", [] if mode == wanted else
            ["the sync was started by another than %s: mode %s" % (who, mode or "unknown")],
            "%s started the sync, as the scenario asked" % who)


def check_config(rep, d, graph_url, via):
    """nc.check_config, whose mode is manual. Before the timer's sync the lab wrote
    mode auto."""
    if via != "timer":
        nc.check_config(rep, d, graph_url)
        return
    try:
        config = yaml.safe_load(text_of(d, "upgrade-config.yaml")) or {}
        found = (config.get("mode"), config.get("graphUrl"))
    except (yaml.YAMLError, AttributeError):
        found = ("unreadable", None)
    verdict(rep, "upgrade-config", [] if found == ("auto", graph_url) else
            ["mode %s, graphUrl %s, not mode auto with the test graph %s" % (found + (graph_url,))],
            "mode auto, graphUrl %s" % graph_url)


class NodeReport(nc.Report):
    """The words of node-checks.py are a hop's. After a sync the node runs an older
    release than the cluster, which is right, and its history ends with a sync."""

    def __init__(self, image, last):
        super().__init__()
        self.image, self.synced = image, last == "synced"

    def ok(self, name, text):
        if name == "release":
            text = "the node runs the image of %s, the image release, as it should: a cluster patch " \
                "changes no image" % self.image
        if name == "upgrade-status" and self.synced:
            text = text.replace(", last hop {", ", last entry of the history, a sync: {")
        super().ok(name, text)


def cmd_node(args):
    d = args.dir
    history = (facts(d, "status.json").get("state") or {}).get("history") or [{}]
    rep = NodeReport(args.image, history[-1].get("result"))
    entry = nc.graph_entry(args.graph, args.image) or {}
    check_read(rep, d, NODE_FACTS + (("state.json", "static-images.txt") if args.sync_node else ()))
    nc.check_status(rep, d, args.image, "", args.patch if args.sync_node else "")
    if args.sync_node:
        nc.check_sync(rep, d, args.patch)
        check_asked(rep, d, args.via)
    else:
        check_same_boot(rep, d)
    check_no_sync_open(rep, d, args.sync_node)
    check_config(rep, d, args.graph_url, args.via)
    verdict(rep, "graph", [] if args.graph_reads > 0 else ["the node did not read the lab's graph"],
            "the node read the lab's graph after the sync")
    if not entry.get("kubernetes"):
        rep.fail("node", "the graph does not say the Kubernetes version of %s" % args.image)
    nc.check_node(rep, d, args.image, args.graph, args.nodes)
    nc.check_manifest(rep, d, args.image, args.patch, args.manifest)
    nc.check_pods(rep, d)
    # No start: the boots of a hop before the sync are not since this one.
    nc.check_boots(rep, d, "", args.image, text_of(d, "boot-before-sync.txt"))
    check_image(rep, d, args.image, entry.get("indexDigest") or "")
    check_avc(rep, d, args.allow, args.image)
    nc.check_units(rep, d, args.known_units, args.image)
    nc.check_cni_switch(rep, d, args.image)
    nc.check_image_prune(rep, d, args.image)
    print("%s: %d check(s) failed" % ("FAIL" if rep.failed else "PASS", rep.failed))
    return 1 if rep.failed else 0


# ---------------------------------------------------------------------------
# cluster
# ---------------------------------------------------------------------------
def bare(version):
    return str(version or "").lstrip("v")


def split_image(ref):
    """(repository, tag) of an image reference"""
    name = str(ref or "").partition("@")[0]
    repo, colon, tag = name.rpartition(":")
    return (repo, tag) if colon and "/" not in tag else (name, "")


def is_image(image, wanted):
    """WANTED is a repository, or its beginning when it ends with / or -."""
    repo = split_image(image)[0]
    return repo == wanted or wanted.endswith(("/", "-")) and repo.startswith(wanted)


def images_of(pods):
    """The images the pods that run ask for: {image: how many containers}"""
    found = {}
    for pod in pods:
        if (pod.get("status") or {}).get("phase") == "Succeeded":
            continue
        for container in (pod.get("spec") or {}).get("containers") or []:
            image = container.get("image")
            found[image] = found.get(image, 0) + 1
    return found


def compare_images(name, comp, running):
    """(problems, the images compared, the ones that no pod runs) of an
    installed component."""
    problems, compared, idle = [], [], []
    rules = [(repo, comp.get("version"), True) for repo in IMAGES.get(name, ())]
    # What the component starts later, for a CephCluster for example.
    own = str(comp.get("image") or "").replace("{{ version }}", str(comp.get("version")))
    if own:
        rules.append(split_image(own) + (False,))
    for wanted, tag, always in rules:
        found = [image for image in sorted(running, key=str) if is_image(image, wanted)]
        problems += ["a pod asks for %s, not %s" % (image, tag) for image in found
                     if bare(split_image(image)[1]) != bare(tag)]
        compared += found
        if not found and always:
            problems.append("no pod runs %s" % wanted)
        elif not found:
            idle.append(own)
    return problems, compared, idle


def pins(comp):
    return (str((comp or {}).get("version") or ""), str((comp or {}).get("image") or ""))


def check_components(rep, before, cluster, patch, pods):
    """Every component of the cluster patch's manifest PATCH against the
    cluster. One line for each that the cluster patch changes."""
    status = ((cluster.get("status") or {}).get("components")) or {}
    old, have, want = components(before), components(cluster), components(patch)
    running = images_of(pods)
    same, absent, problems, changed, looked = 0, [], [], 0, set()
    for name in sorted(want):
        moved = pins(old.get(name)) != pins(want[name])
        changed += moved
        seen = status.get(name) or {}
        state = seen.get("state")
        bad = []
        if pins(have.get(name)) != pins(want[name]):
            bad.append("the cluster's manifest says %s, the cluster patch %s"
                       % (" ".join(pins(have.get(name))).strip() or "nothing",
                          " ".join(pins(want[name])).strip()))
        management = (want[name] or {}).get("management") or "Managed"
        left_out = state == "Skipped" and seen.get("message") == nc.SKIPPED_MESSAGE \
            or state == management != "Managed"
        images, idle = [], []
        if state == "Installed":
            if seen.get("installedVersion") != pins(want[name])[0]:
                bad.append("installed %s, the cluster patch says %s"
                           % (seen.get("installedVersion"), pins(want[name])[0]))
            found, images, idle = compare_images(name, want[name], running)
            bad += found
            looked.update(images)
        elif not left_out:
            bad.append("%s: %s" % (state or "no status", seen.get("message")))
        what = "%s %s -> %s" % (name, pins(old.get(name))[0] or "none", pins(want[name])[0])
        if bad:
            problems.append("%s: %s" % (name, ", ".join(bad)))
        elif moved and left_out:
            rep.warn("component", "%s: not installed on this cluster (%s), not compared"
                     % (what, state))
        elif left_out:
            absent.append(name)
        elif moved:
            rep.ok("component", "%s: installed, %s" % (
                what, "images %s" % ", ".join(images) if images
                else "its images are not compared: their tags are not its version"))
            if idle:
                rep.warn("component", "%s: no pod runs %s, not compared" % (what, ", ".join(idle)))
        else:
            same += 1
    gone = [name for name in sorted(set(have) - set(want))
            if (have[name] or {}).get("management") not in ("Removed", "Unmanaged")]
    problems += ["%s: not in the cluster patch's manifest" % name for name in gone]
    if not want:
        problems.append("the cluster patch's manifest has no components")
    verdict(rep, "components", problems, "%d changed (one line each), %d not changed and installed at "
            "their version" % (changed, same))
    if absent:
        rep.warn("components", "not changed, and not installed or not managed by k4all, not compared: %s"
                 % ", ".join(absent))
    if want and not changed:
        rep.warn("components", "the cluster patch changes no component: this run says little")
    left = {str(c.get("image")).partition("@")[0] for pod in pods for kind in ("containers", "initContainers")
            for c in (pod.get("spec") or {}).get(kind) or [] if c.get("image") not in looked}
    if left:
        rep.warn("images", "not compared: their tag is not the version of a component, or only an init "
                 "container runs them: %s" % ", ".join(sorted(left)))


def owner_of(pod, manifest):
    """The components that a pod may be of, by its image, else by its namespace, else by the
    name that the component's own files give it: the manifest has no namespace for
    snapshot-controller, hangar-node-agent and hangar-guest-bridge."""
    images = [str(c.get("image")) for c in (pod.get("spec") or {}).get("containers") or []]
    own = {name: (split_image(str(comp.get("image")).replace("{{ version }}", "x"))[0],)
           for name, comp in manifest.items() if (comp or {}).get("image")}
    for known in (IMAGES, own, POD_IMAGES):
        for name, repos in known.items():
            if any(is_image(image, repo) for image in images for repo in repos):
                return [name]
    space = pod["metadata"].get("namespace")
    found = [name for name, comp in manifest.items()
             if space != "kube-system" and (comp or {}).get("namespace") == space]
    own_name = (pod["metadata"].get("labels") or {}).get("app.kubernetes.io/name")
    return found or ([own_name] if own_name in manifest else [])


def seconds_of(event):
    """When an event was seen last; None when it does not say it."""
    text = (event.get("series") or {}).get("lastObservedTime") or event.get("lastTimestamp") \
        or event.get("eventTime") or (event.get("metadata") or {}).get("creationTimestamp")
    try:
        return datetime.datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def restarts(pod):
    return sum(c.get("restartCount") or 0 for c in (pod.get("status") or {}).get("containerStatuses") or [])


def evicted(d, name):
    """The pods that say they were evicted: {(namespace, name, uid): why}"""
    found = {}
    for pod in uc.items(d, name):
        meta, status = pod["metadata"], pod.get("status") or {}
        why = [c["reason"] for c in status.get("conditions") or []
               if c.get("type") == "DisruptionTarget" and c.get("status") == "True" and c.get("reason") in EVICTIONS]
        if status.get("reason") == "Evicted" or why:
            found[(meta.get("namespace"), meta["name"], meta.get("uid"))] = why[0] if why else "Evicted"
    return found


def check_no_drain(rep, d, before, cluster, since):
    """A sync drains nothing. Red is only what a drain leaves: a node that is cordoned,
    a cordon or an eviction in the events since the sync started, a pod that says it was
    evicted. An eviction that somebody asks the API for leaves no event, and its pod is
    soon gone. So a pod that the cluster patch does not change and that was replaced or
    restarted is told, a WARN: it may do so by itself, or a new operator rolls it, and
    lab runs must first show what is normal. When the cluster patch brings a new
    k4all-operator, the line says that it can have replaced the pod."""
    def alive(name):
        return {(p["metadata"].get("namespace"), p["metadata"]["name"], p["metadata"].get("uid")): p
                for p in uc.items(d, name) if (p.get("status") or {}).get("phase") not in ("Succeeded", "Failed")
                and "Job" not in [o.get("kind") for o in p["metadata"].get("ownerReferences") or []]}
    old, new = alive("pods-before.json"), alive("pods.json")
    problems, notes = [], []
    if not old or not new:
        problems.append("the pods from before the sync or after it could not be read")
    seen = [(seconds_of(e), e) for e in uc.items(d, "events.json")]
    times = [t for t, _ in seen if t is not None]
    if not times:
        problems.append("the events could not be read")
    elif max(times) - since > EVENTS_LIVE:
        notes.append("the sync started %d s before the last event, and an event lives one hour: a cordon at its "
                     "start may be gone" % (max(times) - since))
    for when, event in seen:
        # Without a time it counts as one of the sync.
        if event.get("reason") in DRAIN_EVENTS and (when is None or when >= since):
            problems.append("%s of %s: %s" % (event["reason"], (event.get("involvedObject") or {}).get("name"),
                                              event.get("message")))
    problems += ["%s is cordoned" % node["metadata"]["name"] for node in uc.items(d, "nodes.json")
                 if (node.get("spec") or {}).get("unschedulable")]
    earlier = evicted(d, "pods-before.json")
    problems += ["%s was evicted: %s" % ("/".join(map(str, key[:2])), why)
                 for key, why in sorted(evicted(d, "pods.json").items(), key=str) if key not in earlier]
    was, now = components(before), components(cluster)
    changed = {name for name in set(was) | set(now) if was.get(name) != now.get(name)}
    spaces = {(now.get(name) or was.get(name) or {}).get("namespace") for name in changed} - {None, "kube-system"}
    operator = pins(was.get("k4all-operator")) != pins(now.get("k4all-operator"))
    replaced, same, away = {}, 0, False
    for key, pod in sorted(old.items(), key=str):
        owners, where = owner_of(pod, dict(was, **now)), "/".join(key[:2])
        name = " or ".join(owners)
        # Beside a component that changed: an operator there makes the pods of others.
        may = changed & set(owners) or key[0] in spaces
        if key not in new:
            replaced[name or "unknown"] = replaced.get(name or "unknown", 0) + 1
            away = away or not may
            if not owners and not may:
                notes.append("%s was replaced, and is of no component that is known here" % where)
            elif not may:
                notes.append("%s, which the cluster patch does not change: %s was replaced%s" % (
                    name, where, " (the new k4all-operator can have done it)" if operator else ""))
            continue
        again = restarts(new[key]) - restarts(pod)
        same += not again
        if again and not owners and not may:
            notes.append("%s restarted %d times, and is of no component that is known here" % (where, again))
        elif again and not may:
            notes.append("%s, which the cluster patch does not change: %s restarted %d times" % (name, where, again))
        elif again:
            replaced[name + " (restarted)"] = replaced.get(name + " (restarted)", 0) + 1
    if away:
        notes.append("an eviction by the API leaves no event: a pod that was replaced may have been drained")
    text = "%d of %d pods are the same, with the same restarts; replaced: %s" % (
        same, len(old), ", ".join("%s %d" % row for row in sorted(replaced.items())) or "none")
    if problems:
        verdict(rep, "no-drain", problems + [text] + notes, "")
        return
    text = "the events show no cordon and no eviction; " + text
    if notes:
        rep.warn("no-drain", "; ".join([text] + notes))
    else:
        verdict(rep, "no-drain", [], text)


def check_operator(rep, d, patch, image):
    _, _, status = uc.upgrade(d)
    found = "currentRelease %s, nodeRelease %s" % (status.get("currentRelease"), status.get("nodeRelease"))
    fine = nc.same_version(status.get("currentRelease"), patch) and nc.same_version(status.get("nodeRelease"), image)
    verdict(rep, "operator-release", [] if fine else ["the ClusterUpgrade says %s, not %s and %s" % (found, patch, image)],
            "the ClusterUpgrade says %s: the cluster runs the cluster patch, its nodes the image release" % found)


def check_conditions(rep, d, cluster):
    problems = []
    ready = uc.condition(cluster.get("status") or {}, "Ready")
    if ready.get("status") != "True":
        problems.append("ReleaseManifest Ready is %s: %s %s" % (
            ready.get("status") or "missing", ready.get("reason"), ready.get("message")))
    for kind, doc in (("ReleaseManifest", cluster), ("ClusterConfig", facts(d, "clusterconfig.json"))):
        if not doc:
            problems.append("the %s could not be read" % kind)
        problems += ["%s %s: %s" % (kind, c["type"], c.get("message"))
                     for c in (doc.get("status") or {}).get("conditions") or []
                     if c.get("type") in nc.BAD_CONDITIONS and c.get("status") == "True"]
    verdict(rep, "conditions", problems, "the ReleaseManifest is Ready, none of %s is True"
            % ", ".join(nc.BAD_CONDITIONS))


def cmd_cluster(args):
    d, rep = args.dir, nc.Report()
    check_read(rep, d, CLUSTER_FACTS)
    cluster = facts(d, "releasemanifest.json")
    found = stamp(cluster)
    problems = [] if nc.same_version(found, args.patch) else ["the ReleaseManifest says %s" % found]
    nodes = uc.items(d, "nodes.json")
    verdict(rep, "cluster-release", problems, "the cluster runs %s, its nodes %s" % (args.patch, args.image))
    problems = nodes_not_on(nodes, args.image, args.nodes) \
        + [p for node in nodes for p in node_problems(node)]
    verdict(rep, "nodes", problems, "%d nodes, each on %s, Ready, not cordoned, no upgrade-phase"
            % (len(nodes), args.image))
    pdbs = facts(d, "pdbs.json")
    problems = [p for pdb in pdbs.get("items") or [] for p in uc.pdb_problems(pdb)]
    if "items" not in pdbs:
        problems.append("the budgets could not be read")
    verdict(rep, "pdb", problems, "%d PodDisruptionBudgets, none would hold a drain"
            % len(pdbs.get("items") or []))
    with open(args.manifest, encoding="utf-8") as fh:
        patch = yaml.safe_load(fh)
    check_components(rep, facts(d, "releasemanifest-before.json"), cluster, patch,
                     uc.items(d, "pods.json"))
    check_conditions(rep, d, cluster)
    check_operator(rep, d, args.patch, args.image)
    check_no_drain(rep, d, facts(d, "releasemanifest-before.json"), cluster, args.since)
    return 1 if rep.failed else 0


# ---------------------------------------------------------------------------
# result
# ---------------------------------------------------------------------------
def cmd_result(args):
    path = os.path.join(args.out, "result.json")
    result = facts(args.out, "result.json")
    with open(args.graph, encoding="utf-8") as fh:
        plan, _, _ = make_plan(json.load(fh), args.patch, args.start)
    hop = facts(os.path.join(args.out, "hop"), "result.json") if args.hop else None
    result.update(start=plan["start"], image=plan["image"], digest=plan["digest"],
                  manifest_sha256=plan["sha256"], via=args.via, workloads=args.workloads, sync_seconds=args.seconds, hop=hop)
    if not result["passed"] and hop:
        # its checks are in its own directory
        listed = [text for text in hop.get("failures") or [] if text not in result["failures"]
                  and text != "see the job's log"]
        result["failures"] = ["hop: " + text for text in listed] + [
            text for text in result["failures"] if not listed or text != "see the job's log"]
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    def command(name, run, *positional):
        p = sub.add_parser(name)
        p.set_defaults(run=run)
        for argument in positional:
            p.add_argument(argument)
        return p
    p = command("plan", cmd_plan, "graph", "patch")
    p.add_argument("--from", dest="start", default="")
    p.add_argument("-o", "--output", required=True)
    p.add_argument("--hop-graph")
    command("manifest", cmd_manifest, "file", "graph", "patch")
    p = command("can-start", cmd_can_start, "dir")
    p.add_argument("--graph-url", required=True)
    command("sync-state", cmd_sync_state, "patch")
    command("operator-state", cmd_operator_state, "dir")
    p = command("node", cmd_node, "dir")
    for name in ("graph", "graph-url"):
        p.add_argument("--" + name, required=True)
    p.add_argument("--graph-reads", type=int, required=True)
    p.add_argument("--sync-node", action="store_true")
    p.add_argument("--allow", default="")
    p.add_argument("--known-units", default="")
    p = command("cluster", cmd_cluster, "dir")
    p.add_argument("--since", type=int, required=True, help="when the sync started, in seconds of UNIX time")
    for name in ("node", "cluster"):
        sub.choices[name].add_argument("--manifest", required=True)
    for name in ("can-start", "node", "cluster"):
        sub.choices[name].add_argument("--image", required=True)
        sub.choices[name].add_argument("--nodes", type=int, required=True)
    p = command("result", cmd_result, "out")
    p.add_argument("--graph", required=True)
    p.add_argument("--start", required=True)
    p.add_argument("--seconds", type=int)
    p.add_argument("--hop", action="store_true")
    p.add_argument("--workloads", default="none")
    for name in ("can-start", "operator-state", "node", "cluster", "result"):
        sub.choices[name].add_argument("--patch", required=True)
    for name in ("plan", "node", "result"):
        sub.choices[name].add_argument("--via", choices=tuple(WAYS), default="command")
    args = parser.parse_args(argv)
    if args.command not in ("plan", "manifest"):
        return args.run(args)
    try:
        return args.run(args)
    except (OSError, ValueError, LookupError, yaml.YAMLError) as exc:
        print("lab-sync: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
