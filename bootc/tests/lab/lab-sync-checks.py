#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The sync of a cluster patch in the lab: its plan, and what it left, read from
what lab-cluster-sync.sh saved. A cluster patch is a release with a new release
manifest and no OS image (docs/upgrades.md).

    lab-sync-checks.py plan GRAPH PATCH [--from START] -o OUT.json [--hop-graph FILE]
    lab-sync-checks.py manifest FILE GRAPH PATCH
    lab-sync-checks.py can-start DIR --image R --nodes N --graph-url URL
    lab-sync-checks.py sync-state PATCH < state.json
    lab-sync-checks.py node DIR --patch P --image R --nodes N --graph GRAPH
                       --graph-url URL --graph-reads COUNT [--sync-node]
                       [--allow FILE] [--known-units FILE]
    lab-sync-checks.py cluster DIR --patch P --image R --nodes N
                       --manifest FILE --sync-node-evidence DIR
    lab-sync-checks.py result OUT --graph GRAPH --patch P --start S
                       [--seconds N] [--hop]

plan: refuse what the lab cannot test: PATCH is in clusterPatches of GRAPH, not
blocked, with an https manifest and its sha256, and START (default: its image
release) is that image release or reaches it by hops. OUT.json is GRAPH without
what is newer than PATCH, so nothing else is ahead of the nodes. The hop graph
ends at the image release and has no cluster patch: else a node that has hopped
would have the cluster patch ahead, and the hop's checks want nothing ahead.
Prints {"version", "start", "image", "digest", "hops", "manifest", "sha256"}.

manifest: FILE is what GRAPH says of PATCH: the sha256, the kind, the stamp.

can-start: exit 0 once every node and the cluster run R and the operator has
read the graph; else 10, and what is missing.

sync-state: k4all-upgrade's state.json in one line. Exit 0 when PATCH is synced,
10 while it goes on, 12 on HOLD, 13 when it knows no sync of PATCH.

node, cluster: the checks, printed as node-checks.py does. Exit 1 when one
fails. A fact that could not be read fails: it is never "nothing wrong".
A component that this cluster does not have is WARN, "not compared".

result: add to OUT/result.json what only a sync has (lab-sync.sh lists it).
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

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
GOING, HELD, NONE = 10, 12, 13
PREFIX = "k4all.magesgate.com/"
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
# What the node checks read. A command that failed leaves NAME.err (collect.sh).
NODE_FACTS = ("status.json", "status.txt", "plan.txt", "upgrade-config.yaml", "image-release.yaml",
              "bootc-status.json", "selinux.txt", "failed-units.txt", "boots.txt", "avc.txt",
              "nodes.json", "version.json", "pods.json", "node-user.txt",
              "clusterconfig.json", "bootc-before.json", "boot-before.txt", "boot-after.txt",
              "sync-start.txt")
MAY_BE_EMPTY = ("failed-units.txt",)
CLUSTER_FACTS = ("releasemanifest-before.json", "releasemanifest.json", "clusterconfig.json",
                 "nodes.json", "pods.json", "pdbs.json")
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


def make_plan(graph, patch, start):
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
    image = next(p for p in patches if p.version == version).image_release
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
    plan, out, hop_graph = make_plan(graph, args.patch, args.start)
    for path, doc in ((args.output, out), (args.hop_graph, hop_graph)):
        if path and doc:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(doc, indent=2) + "\n")
    print(json.dumps(plan))
    return 0


def cmd_manifest(args):
    tool = load("vm_graph", "..", "vm", "vm-graph.py").load_tool()
    with open(args.graph, encoding="utf-8") as fh:
        version, entry = patch_entry(tool, json.load(fh), args.patch)
    with open(args.file, "rb") as fh:
        data = fh.read()
    found = hashlib.sha256(data).hexdigest()
    if found != entry.get("manifestSha256"):
        raise ValueError("the manifest of %s has the sha256 %s, the graph says %s"
                         % (version, found, entry.get("manifestSha256")))
    doc = yaml.safe_load(data.decode("utf-8"))
    if not isinstance(doc, dict) or doc.get("kind") != "ReleaseManifest" \
            or not nc.same_version(stamp(doc), version) or not components(doc):
        raise ValueError("the file is not the ReleaseManifest of %s" % version)
    return 0


# ---------------------------------------------------------------------------
# before and during the sync
# ---------------------------------------------------------------------------
def stamp(manifest):
    """The release a ReleaseManifest is of."""
    return (((manifest or {}).get("spec") or {}).get("osImage") or {}).get("imageTag")


def components(manifest):
    return ((manifest or {}).get("spec") or {}).get("components") or {}


def nodes_not_on(nodes, image, count):
    problems = uc.missing(nodes, count)
    for node in nodes:
        found = (node["metadata"].get("annotations") or {}).get(PREFIX + "release")
        if not nc.same_version(found, image):
            problems.append("%s runs %s, not %s" % (node["metadata"]["name"], found, image))
    return problems


def cmd_can_start(args):
    waits = nodes_not_on(uc.items(args.dir, "nodes.json"), args.image, args.nodes)
    waits += [p for node in uc.items(args.dir, "nodes.json") for p in uc.node_problems(node)]
    cluster = stamp(facts(args.dir, "releasemanifest.json"))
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
    sync = state.get("clusterSync") if isinstance(state, dict) else None
    if not isinstance(sync, dict) or not nc.same_version(sync.get("release"), patch):
        return NONE, "no sync of %s (clusterSync: %s)" % (patch, json.dumps(sync, sort_keys=True))
    # A sync on HOLD keeps the phase SYNC.
    if sync.get("hold"):
        hold = sync["hold"]
        return HELD, "HOLD: %s" % (hold.get("reason") if isinstance(hold, dict) else hold)
    if sync.get("phase") == "DONE":
        return 0, "%s is synced" % patch
    return GOING, "clusterSync %s, applied %s%s" % (
        sync.get("phase"), sync.get("applied"),
        ", waits: %s" % sync["waiting"] if sync.get("waiting") else "")


def cmd_sync_state(args):
    try:
        code, text = sync_state(json.load(sys.stdin), args.patch)
    except ValueError:
        code, text = GOING, "state.json cannot be read"
    print(text)
    return code


# ---------------------------------------------------------------------------
# node
# ---------------------------------------------------------------------------
def check_boots(rep, d):
    before, after = (text_of(d, "boot-%s.txt" % when) for when in ("before", "after"))
    ids = [b[1] for b in nc.parse_avc(nc.read(os.path.join(d, "avc.txt")))]
    since = None
    if before.replace("-", "") in ids:
        since = ids[ids.index(before.replace("-", "")) + 1:]
    problems = []
    if not before or since is None:
        problems.append("the boot to count from (%s) is not in the journal" % (before or "unknown"))
    elif since:
        problems.append("%d boot%s since the sync started: %s" % (
            len(since), "s"[:len(since) != 1], ", ".join(x[:12] for x in since)))
    if not after:
        problems.append("the boot after the sync could not be read")
    elif before and after != before:
        problems.append("the node runs the boot %s, before the sync %s" % (after[:13], before[:13]))
    verdict(rep, "boots", problems, "0 boots since the sync started (%s)" % before[:13])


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
    problems, boots = [], nc.parse_avc(nc.read(os.path.join(d, "avc.txt")))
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
    denials = [row for boot in boots for row in boot[3] if not any(r.search(row) for r in rules)]
    # A row without a time counts as one of the sync.
    since = [row for row in denials if (denied_at(row) or start) >= start]
    if since:
        problems.append("%d denials since the sync started" % len(since))
    verdict(rep, "avc", problems, "no denial since the sync started, %d audit/kernel lines in this boot"
            % (boots[-1][2] if boots else 0))
    rep.detail(since)
    if len(denials) > len(since):
        rep.warn("avc", "%d denials before the sync, not on the allow-list" % (len(denials) - len(since)))


def check_sync_status(rep, d, patch, image, sync_node):
    """What k4all-upgrade says on the node: no sync in progress, no HOLD, and on
    the sync node that this one is done."""
    status, shown = facts(d, "status.json"), text_of(d, "status.txt")
    problems = []
    if "state" not in status or not shown:
        problems.append("k4all-upgrade status could not be read")
    state = status.get("state") or {}
    if re.search(r"^HOLD:|cluster patch \S+ (is on hold|is being synced|waits)", shown, re.M):
        problems.append("k4all-upgrade status: %s" % " | ".join(
            line for line in shown.splitlines() if line.startswith(("HOLD:", "Cluster:"))))
    if sync_node:
        code, text = sync_state(state, patch)
        sync = state.get("clusterSync") or {}
        if code:
            problems.append(text)
        elif sync.get("applied") is not True or not nc.same_version(sync.get("imageRelease"), image):
            problems.append("done, but clusterSync is %s" % json.dumps(sync, sort_keys=True))
        last = (state.get("history") or [{}])[-1]
        if last.get("result") != "synced" or not nc.same_version(last.get("to"), patch):
            problems.append("the last entry of the history is %s" % json.dumps(last, sort_keys=True))
        plan = text_of(d, "plan.txt")
        if not re.search(r"; the cluster runs %s$" % re.escape(patch), plan, re.M):
            problems.append("k4all-upgrade plan does not say that the cluster runs %s: %s"
                            % (patch, plan or "no output"))
        fine = "%s is synced and applied, no HOLD, nothing in progress" % patch
    else:
        if state.get("clusterSync"):
            problems.append("this is not the sync node, and it has clusterSync %s"
                            % json.dumps(state["clusterSync"], sort_keys=True))
        fine = "no sync of its own, no HOLD"
    verdict(rep, "sync-status", problems, fine)


def cmd_node(args):
    d, rep = args.dir, nc.Report()
    entry = nc.graph_entry(args.graph, args.image) or {}
    check_read(rep, d, NODE_FACTS + (("state.json", "static-images.txt") if args.sync_node else ()))
    nc.check_status(rep, d, args.image, "")
    check_sync_status(rep, d, args.patch, args.image, args.sync_node)
    nc.check_config(rep, d, args.graph_url)
    verdict(rep, "graph", [] if args.graph_reads > 0 else ["the node did not read the lab's graph"],
            "the node read the lab's graph after the sync")
    if not entry.get("kubernetes"):
        rep.fail("node", "the graph does not say the Kubernetes version of %s" % args.image)
    nc.check_node(rep, d, args.image, args.graph, args.nodes)
    nc.check_pods(rep, d)
    check_boots(rep, d)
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
        found = [image for image in sorted(running, key=str) if split_image(image)[0] == wanted
                 or wanted.endswith(("/", "-")) and split_image(image)[0].startswith(wanted)]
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
    same, absent, problems, changed = 0, [], [], 0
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
        rep.warn("components", "not changed and not installed, not compared: %s" % ", ".join(absent))
    if want and not changed:
        rep.warn("components", "the cluster patch changes no component: this run says little")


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
    said = facts(args.sync_node_evidence, "status.json").get("cluster") or {}
    problems = ["%s says %s" % (who, found) for who, found in (
        ("the ReleaseManifest", stamp(cluster)),
        ("k4all-upgrade status on the sync node", said.get("release")))
        if not nc.same_version(found, args.patch)]
    nodes = uc.items(d, "nodes.json")
    verdict(rep, "cluster-release", problems, "the cluster runs %s, its nodes %s" % (args.patch, args.image))
    problems = nodes_not_on(nodes, args.image, args.nodes) \
        + [p for node in nodes for p in uc.node_problems(node)]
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
                  manifest_sha256=plan["sha256"], sync_seconds=args.seconds, hop=hop)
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
    p = command("node", cmd_node, "dir")
    for name in ("graph", "graph-url"):
        p.add_argument("--" + name, required=True)
    p.add_argument("--graph-reads", type=int, required=True)
    p.add_argument("--sync-node", action="store_true")
    p.add_argument("--allow", default="")
    p.add_argument("--known-units", default="")
    p = command("cluster", cmd_cluster, "dir")
    p.add_argument("--manifest", required=True)
    p.add_argument("--sync-node-evidence", required=True)
    for name in ("can-start", "node", "cluster"):
        sub.choices[name].add_argument("--image", required=True)
        sub.choices[name].add_argument("--nodes", type=int, required=True)
    p = command("result", cmd_result, "out")
    p.add_argument("--graph", required=True)
    p.add_argument("--start", required=True)
    p.add_argument("--seconds", type=int)
    p.add_argument("--hop", action="store_true")
    for name in ("node", "cluster", "result"):
        sub.choices[name].add_argument("--patch", required=True)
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
