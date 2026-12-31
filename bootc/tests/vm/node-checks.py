#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The checks of the VM test on a node, read from what collect.sh saved.

    node-checks.py settled DIR
    node-checks.py starting DIR SETTLED
    node-checks.py units FILE --version V < failed-units
    node-checks.py one-node < nodes-and-pods.json
    node-checks.py check DIR --version V [--start S] [--graph G]
                   [--graph-url URL] [--digest D] [--allow FILE]
                   [--known-units FILE] [--boot-before BOOT_ID]
                   [--nodes N]
                   [--cluster-patch P --patch-manifest FILE]
    node-checks.py sync-state P < state.json

settled: exit 0 once the cluster in DIR (releasemanifest.json, pods.json)
has settled: the operator has seen the last change of the ReleaseManifest
(unseen_change), every component is in a final state, every pod Running and
ready, or Succeeded, and none goes on with an address of CRI-O's bridge. A pod
of a live migration that a node refused does not count (refused_launchers). Else
exit 1 and say what it waits for; or exit 3 and say why it is no use to wait: all
that is left are pods that failed for good (dead_pods), 300 seconds ago or more.

starting: exit 0 and name them when pods in DIR are not ready and each of them was made after
the cluster had settled: it is not in SETTLED, the pods.json of that time, it has not failed,
and no container of it has ended and started again. Whoever waits for such a pod reads the pods again into DIR/pods-again.json, which
`check` then goes by for its line `pods`. Else exit 1: no more waiting, `check` says it.

units: the failed units of `systemctl --failed --plain --no-legend` on
stdin, as test-iso-install.sh sees them right after the install: print the
ones FILE (known-failed-units.txt) does not know for release V on stdout,
the known ones on stderr. Exit 0.

one-node: exit 0 when the cluster (`kubectl get nodes,pods -A -o json`) has one node and
every pod runs but the second one of cilium-operator, which has no place there. Else 1.

check: every check, each printed with PASS, WARN or FAIL and what it saw;
exit 1 when one fails. --start S: the node hopped from S (the hop job).
--graph G: the test graph (the Kubernetes version of the release); its
URL: the node's graphUrl must be it.
--nodes N: the cluster has N nodes, no fewer and no more.
--boot-before: the boot the node ran before its first hop, or, without --start,
at the end of its install or before its sync. Since then it must have booted
once per hop of its history from S to V, no more: one more is a crash, or a
reboot nobody asked for. Only the AVC denials of V's first boot and the later
ones fail the check; the others are printed.
--cluster-patch P: the cluster synced the cluster patch P (the sync job,
k4all#300). V is then its image release, which the node still runs: the
node did not reboot (boot-before-sync.txt and boot-after-sync.txt in DIR are
the same boot) and is not cordoned, the cluster's ReleaseManifest has P as
its imageTag and the versions of --patch-manifest, the manifest of P, and
k4all-upgrade says the sync of P is done.
--allow: the AVC denials accepted; --known-units: the failed units only
reported (WARN), each with its reason in the file. A line "before vX.Y.Z:
REGEX" of either file applies only when --version is older than vX.Y.Z.

sync-state: the state of the sync of the cluster patch P in k4all-upgrade's
state.json (stdin), in one line: SYNCED, HOLD: why, WAITING: why, NOSYNC
when the file knows no sync of P, or its phase.

The sync is ticket M3 of k4all#300: `plan` and `status --json` as the tool
prints them after a sync, and `clusterSync` and the history of state.json.
"""

import argparse
import datetime
import ipaddress
import json
import os
import re
import sys
import time

import yaml

# CRI-O's own bridge (/etc/cni/net.d/*crio*): a pod there was created before
# the cluster's CNI took over and never got the cluster network (#117).
CRIO_BRIDGE = ipaddress.ip_network("10.85.0.0/16")
FINAL_STATES = ("Installed", "Skipped", "Unmanaged", "Removed")
# The operator's message of a component its feature gate or the CNI leaves
# out (k4all-operator, reconcileInactiveComponents).
SKIPPED_MESSAGE = "disabled by ClusterConfig feature gate"
# Seconds from when a pod failed until nobody waits for it any more (dead_pods): time for
# whoever may still take the pod away. And short beside the hour of the whole wait.
FAILED_FOR = 300
NEVER = 3     # the exit code of settled then
# Conditions that say something is wrong while True.
BAD_CONDITIONS = ("DowngradeRefused", "ValuesDropRefused", "MigrationsAhead",
                  "PodNetworkOverlap")
AVC_RE = re.compile(r"avc: +denied")
# The record of a label that the policy does not know (it can be empty).
LABEL_RE = re.compile(r'invalid_context="?([^"\s]*)')
# False: such a label is a WARN on every boot. Make it True (a FAIL) once v2.8.0 is
# tagged and no run of a healthy node has shown the WARN.
UNKNOWN_LABEL_FAILS = False
# The per-node step of a CNI switch is in every image from v2.8.0
# (k4all#311); its result is one line that starts with the marker.
CNI_SWITCH_FROM = (2, 8, 0)
CNI_SWITCH_MARKER = "K4ALL-RESULT "


class Report:
    def __init__(self):
        self.failed = 0

    def line(self, level, name, text):
        if level == "FAIL":
            self.failed += 1
        print("%-4s %-18s %s" % (level, name, text))

    def ok(self, name, text):
        self.line("PASS", name, text)

    def warn(self, name, text):
        self.line("WARN", name, text)

    def fail(self, name, text):
        self.line("FAIL", name, text)

    def detail(self, lines):
        for item in lines:
            print("       %s" % item)


def read(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read()


def read_json(path):
    text = read(path)
    if not text or not text.strip():
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def parse_version(text):
    match = re.match(r"^v?(\d+)\.(\d+)\.(\d+)(?:-(.+))?$", str(text or ""))
    if not match:
        return None
    major, minor, patch, pre = match.groups()
    return (int(major), int(minor), int(patch), pre or "~")


def same_version(a, b):
    return parse_version(a) is not None and parse_version(a) == parse_version(b)


# ---------------------------------------------------------------------------
# settled
# ---------------------------------------------------------------------------
def component_waits(rm):
    """The components not in a final state yet."""
    status = ((rm or {}).get("status") or {}).get("components") or {}
    waits = []
    for name in sorted(((rm or {}).get("spec") or {}).get("components") or {}):
        state = (status.get(name) or {}).get("state") or "no status"
        if state not in FINAL_STATES:
            waits.append("%s=%s" % (name, state))
    return waits


def unseen_change(rm):
    """What to wait for while the operator has not looked at the ReleaseManifest since its last
    change. Until then it tells the states of before: a component that keeps its version, and
    gets other values, is still Installed. The sync to v2.8.4 was red by that: Headlamp began
    to restart one second after the cluster had "settled"."""
    generation = ((rm or {}).get("metadata") or {}).get("generation")
    for cond in ((rm or {}).get("status") or {}).get("conditions") or []:
        seen = cond.get("observedGeneration")
        if cond.get("type") == "Ready" and generation and seen and seen < generation:
            return ["the operator to see the last change of the ReleaseManifest"]
    return []


def refused_launchers(pods):
    """{NAMESPACE/NAME: uid of the migration} of the pods that their node refused before they
    ran, each made for a live migration, while the guest runs in another pod. KubeVirt tries
    again with a new pod, and the refused one stays as it is, Failed, until the guest goes. A
    node refuses one while KubeVirt replaces its virt-handler there (lab run 51893845161):
    k4all-operator #205, after which this can go."""
    guests, refused = set(), {}
    for pod in (pods or {}).get("items") or []:
        meta, status = pod.get("metadata") or {}, pod.get("status") or {}
        labels, statuses = meta.get("labels") or {}, status.get("containerStatuses") or []
        # The uid of the VirtualMachineInstance: vm.kubevirt.io/name is its host name, and two
        # of them can have the same one.
        guest = meta.get("namespace"), labels.get("kubevirt.io/created-by")
        if labels.get("kubevirt.io") != "virt-launcher" or not all(guest):
            continue
        if status.get("phase") == "Running" and statuses and all(c.get("ready") for c in statuses):
            guests.add(guest)
        elif (status.get("phase"), status.get("reason")) == ("Failed", "UnexpectedAdmissionError") \
                and not statuses and labels.get("kubevirt.io/migrationJobUID"):
            refused["%s/%s" % (meta.get("namespace"), meta.get("name"))] = (
                guest, labels["kubevirt.io/migrationJobUID"])
    return {name: migration for name, (guest, migration) in refused.items() if guest in guests}


def pod_problems(pods):
    """The pods that are not Running and ready, nor Succeeded, nor of refused_launchers()."""
    problems, refused = [], refused_launchers(pods)
    for pod in (pods or {}).get("items") or []:
        meta, status = pod.get("metadata") or {}, pod.get("status") or {}
        if "%s/%s" % (meta.get("namespace"), meta.get("name")) in refused:
            continue
        phase = status.get("phase")
        if phase == "Succeeded":
            continue
        statuses = status.get("containerStatuses") or []
        ready = sum(1 for c in statuses if c.get("ready"))
        if phase != "Running" or not statuses or ready != len(statuses):
            problems.append("%s/%s %s %d/%d" % (meta.get("namespace"),
                                                meta.get("name"), phase,
                                                ready, len(statuses)))
    return problems


def name_of(pod):
    meta = pod.get("metadata") or {}
    return "%s/%s" % (meta.get("namespace"), meta.get("name"))


def guest_of(pod):
    """The uid of the VirtualMachineInstance that the pod belongs to, None when it is of none."""
    owners = (pod.get("metadata") or {}).get("ownerReferences") or []
    return next((o.get("uid") for o in owners if o.get("kind") == "VirtualMachineInstance"), None)


def failure_of(status):
    """(when, whether it ever ran, why) of a pod in the phase Failed. When: the last time that
    the pod knows of, None when it knows none."""
    ran = (status.get("initContainerStatuses") or []) + (status.get("containerStatuses") or [])
    ends = [(c.get("name"), end) for c in ran for end in [(c.get("state") or {}).get("terminated")] if end]
    times = []
    for text in [end.get("finishedAt") for _, end in ends] + [status.get("startTime")] + [
            c.get("lastTransitionTime") for c in status.get("conditions") or []]:
        try:
            times.append(datetime.datetime.fromisoformat(str(text).replace("Z", "+00:00")))
        except ValueError:
            pass
    why = [status[key] for key in ("reason", "message") if status.get(key)] or [
        "%s ended with %s, exit code %s" % (name, end.get("reason"), end.get("exitCode"))
        for name, end in ends if end.get("exitCode")]
    why = " ".join(", ".join(why).split()) or "none"
    return max(times, default=None), bool(ran), why if len(why) <= 300 else why[:300] + "..."


def dead_pods(pods):
    """{NAMESPACE/NAME: (when it failed, a sentence)} of the pods that failed for good. A pod in
    the phase Failed never runs again, and of two kinds it is sure that nobody takes it away or
    puts another one in its place either. A pod that nothing owns. And a pod of a virtual
    machine that runs in another one: KubeVirt leaves the failed one there while the guest
    lives. Not when that other one is being deleted: the guest is being stopped, and the failed
    pod goes with it. And not one that was evicted: that is the node's trouble, and the guest
    is well.

    Any other owner may still replace its pod, or did (Deployment, DaemonSet, StatefulSet, Job),
    and a guest that runs nowhere may be started again: whoever waits for these goes on as ever.
    The pods of refused_launchers() are not here: nobody waits for them, and they are not red."""
    items, refused, dead = (pods or {}).get("items") or [], refused_launchers(pods), {}
    alive = {guest_of(pod) for pod in items if (pod.get("status") or {}).get("phase") == "Running"
             and not (pod.get("metadata") or {}).get("deletionTimestamp")
             and not pod_problems({"items": [pod]})} - {None}
    for pod in items:
        meta, status, name = pod.get("metadata") or {}, pod.get("status") or {}, name_of(pod)
        if status.get("phase") != "Failed" or meta.get("deletionTimestamp") or name in refused:
            continue
        if not meta.get("ownerReferences"):
            because = "nothing owns it, so nothing makes another one"
        elif guest_of(pod) in alive and status.get("reason") != "Evicted":
            because = "its virtual machine runs in another pod, and nothing starts this one again"
        else:
            continue
        when, ran, why = failure_of(status)
        if when:
            dead[name] = when, "the pod %s failed on %s UTC on the node %s, %s: %s. The reason it gives: %s" % (
                name, when.strftime("%Y-%m-%d at %H:%M:%S"), (pod.get("spec") or {}).get("nodeName"),
                "and will never run again" if ran else "before it ran, and will never run", because, why)
    return dead


def pods_on_bridge(pods):
    """The pods with an address of CRI-O's bridge: those that go on, those
    that have finished."""
    on_bridge, finished = [], []
    for pod in (pods or {}).get("items") or []:
        meta, status = pod.get("metadata") or {}, pod.get("status") or {}
        if (pod.get("spec") or {}).get("hostNetwork"):
            continue
        ips = [p.get("ip") for p in status.get("podIPs") or []] or [status.get("podIP")]
        for ip in ips:
            try:
                inside = ip and ipaddress.ip_address(ip) in CRIO_BRIDGE
            except ValueError:
                inside = False
            if inside:
                row = "%s/%s %s %s" % (meta.get("namespace"), meta.get("name"),
                                       status.get("phase"), ip)
                (finished if status.get("phase") == "Succeeded" else on_bridge).append(row)
    return on_bridge, finished


def second_cilium_operator_waits(items):
    """Whether the only pod that does not run is the second one of cilium-operator on a cluster
    of one node. They never share a node, so it runs as soon as there is another one. Both are
    of the same template, else it is a roll-out that stands still. The scheduler's message is
    not looked at: it names the port that both want, or their affinity."""
    pods = [item for item in items if item.get("kind") == "Pod"]
    waiting = [pod for pod in pods if pod_problems({"items": [pod]})]
    operators = [pod for pod in pods if pod["metadata"].get("namespace") == "kube-system"
                 and (pod["metadata"].get("labels") or {}).get("io.cilium/app") == "operator"]
    if (len(items) - len(pods), len(operators), len(waiting)) != (1, 2, 1) or waiting[0] not in operators:
        return False
    first, second = (pod["metadata"]["labels"].get("pod-template-hash") for pod in operators)
    if not first or first != second:
        return False
    return any((c.get("type"), c.get("status"), c.get("reason")) == ("PodScheduled", "False", "Unschedulable")
               for c in (waiting[0].get("status") or {}).get("conditions") or [])


def cmd_one_node():
    """`kubectl get nodes,pods -A -o json` on stdin"""
    try:
        items = json.load(sys.stdin)["items"]
    except (ValueError, KeyError, TypeError):
        return 1
    return 0 if second_cilium_operator_waits(items) else 1


def cmd_settled(args):
    rm = read_json(os.path.join(args.dir, "releasemanifest.json"))
    pods = read_json(os.path.join(args.dir, "pods.json"))
    if rm is None or pods is None:
        print("no ReleaseManifest or pods yet")
        return 1

    def waits(items):
        found = {"items": items}
        return unseen_change(rm) + component_waits(rm) + pod_problems(found) + pods_on_bridge(found)[0]
    items = pods.get("items") or []
    left = waits(items)
    if not left:
        return 0
    dead = {name: said for name, (when, said) in dead_pods(pods).items()
            if time.time() - when.timestamp() >= FAILED_FOR}
    # The others get their time: the checks would call red what is only not ready yet.
    if not waits([pod for pod in items if name_of(pod) not in dead]):
        print("not waiting any longer: %s" % "; ".join(dead.values()))
        return NEVER
    print("waiting for: %s" % ", ".join(left))
    return 1


def last_pods(d):
    """The pods in DIR as they were read last."""
    again = read_json(os.path.join(d, "pods-again.json"))
    return read_json(os.path.join(d, "pods.json")) if again is None else again


def the_pod(pod):
    """A new pod can have an old name."""
    return name_of(pod), (pod.get("metadata") or {}).get("uid")


def not_ready(pods):
    """The pods that pod_problems() names."""
    refused = refused_launchers(pods)
    return [pod for pod in pods.get("items") or [] if name_of(pod) not in refused and pod_problems({"items": [pod]})]


def has_restarted(pod):
    status = pod.get("status") or {}
    return any(c.get("restartCount") for key in ("containerStatuses", "initContainerStatuses")
               for c in status.get(key) or [])


def cmd_starting(args):
    pods, settled_pods = last_pods(args.dir), read_json(args.settled)
    if pods is None or settled_pods is None:
        return 1

    known, left = {the_pod(pod) for pod in settled_pods.get("items") or []}, not_ready(pods)
    if not left or any(the_pod(pod) in known or (pod.get("status") or {}).get("phase") == "Failed"
                       or has_restarted(pod) for pod in left):
        return 1
    print(", ".join(name_of(pod) for pod in left))
    return 0


# ---------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------
def sync_state(state, patch):
    """The state of the sync of the cluster patch ``patch`` in ``state``
    (k4all-upgrade's state.json), in one line."""
    # state.json has "clusterSync": {"release", "imageRelease", "from",
    # "mode", "phase" (PREFLIGHT, SYNC or DONE), "applied", "waiting",
    # "hold", "at"}, next to syncPending (k4all#300, the state of a sync).
    sync = (state or {}).get("clusterSync") or {}
    if not same_version(sync.get("release"), patch):
        return "NOSYNC"
    if sync.get("hold"):
        hold = sync["hold"]
        return "HOLD: %s" % ((hold.get("reason") if isinstance(hold, dict) else None) or hold)
    if sync.get("phase") == "DONE":
        return "SYNCED"
    if sync.get("waiting"):
        return "WAITING: %s" % sync["waiting"]
    return "phase=%s applied=%s" % (sync.get("phase"), sync.get("applied"))


def cmd_sync_state(args):
    try:
        state = json.loads(sys.stdin.read())
    except ValueError:
        print("UNREADABLE")
        return 0
    print(sync_state(state if isinstance(state, dict) else {}, args.patch))
    return 0


def plan_is_done(plan, patch=""):
    """True when `k4all-upgrade plan` has nothing left to do. After the sync
    of the cluster patch ``patch`` the sync node says so in one line:
    "v2.8.0 is already the latest reachable release; the cluster runs
    v2.8.1"."""
    lines = [line for line in plan.splitlines()
             if "is already the latest reachable release" in line]
    if not lines:
        return False
    return not patch or any(line.rstrip().endswith("; the cluster runs %s" % patch)
                            for line in lines)


def check_status(rep, d, version, start, patch=""):
    status = read_json(os.path.join(d, "status.json"))
    if status is None:
        rep.fail("upgrade-status", "no k4all-upgrade status --json")
        return
    booted = status.get("version")
    if same_version(booted, version):
        rep.ok("release", "the node runs %s" % booted)
    else:
        rep.fail("release", "the node runs %s, expected %s" % (booted, version))
    state = status.get("state") or {}
    problems = []
    if status.get("firstBootError"):
        problems.append("first boot stopped: %s" % status["firstBootError"])
    if state.get("hold"):
        problems.append("HOLD: %s" % (state["hold"].get("reason") or state["hold"]))
    if state.get("syncPending"):
        problems.append("sync pending: %s" % state["syncPending"])
    if state.get("abandoned"):
        problems.append("abandoned: %s" % state["abandoned"])
    active = state.get("phase") not in (None, "DONE", "IDLE") or \
        state.get("hop") or state.get("pending")
    if active:
        problems.append("a plan is in progress: phase %s, hop %s"
                        % (state.get("phase"), state.get("hop")))
    if start:
        last = (state.get("history") or [{}])[-1]
        if not same_version(state.get("current"), version):
            problems.append("committed release %s, expected %s"
                            % (state.get("current"), version))
        if not (same_version(last.get("to"), version) and last.get("result") == "ok"):
            problems.append("last hop in the history: %s" % last)
    if problems:
        rep.fail("upgrade-status", "; ".join(problems))
    else:
        what = "no upgrade state" if not state else \
            "committed %s, last hop %s" % (state.get("current"),
                                           (state.get("history") or [{}])[-1])
        rep.ok("upgrade-status", "no HOLD, no first-boot error, no pending "
               "sync, no plan in progress (%s)" % what)
    readiness = status.get("readiness")
    if readiness is not None:
        rep.detail(["readiness: %s" % json.dumps(readiness, sort_keys=True)])

    plan = read(os.path.join(d, "plan.txt"), "")
    if plan_is_done(plan, patch):
        rep.ok("up-to-date", plan.strip().splitlines()[0])
    else:
        rep.fail("up-to-date", "k4all-upgrade plan: %s" % (plan.strip() or "no output"))


def check_config(rep, d, graph_url):
    """The node plans with the test graph, in mode manual."""
    try:
        config = yaml.safe_load(read(os.path.join(d, "upgrade-config.yaml"), "") or "") or {}
    except yaml.YAMLError as exc:
        rep.fail("upgrade-config", "/etc/k4all-upgrade.yaml: %s" % exc)
        return
    problems = []
    if graph_url and config.get("graphUrl") != graph_url:
        problems.append("graphUrl %s, not the test graph %s" % (config.get("graphUrl"), graph_url))
    if config.get("mode") != "manual":
        problems.append("mode %s, not manual" % config.get("mode"))
    if problems:
        rep.fail("upgrade-config", "; ".join(problems))
    else:
        rep.ok("upgrade-config", "mode manual, graphUrl %s" % config.get("graphUrl"))


def graph_entry(graph_path, version):
    if not graph_path:
        return None
    graph = read_json(graph_path) or {}
    for entry in graph.get("releases") or []:
        if same_version(entry.get("version"), version):
            return entry
    return None


def check_node(rep, d, version, graph_path, count=0):
    nodes = (read_json(os.path.join(d, "nodes.json")) or {}).get("items") or []
    if not nodes:
        rep.fail("node", "no nodes")
        return
    if count and len(nodes) != count:
        rep.fail("node", "%d nodes in the cluster, expected %d" % (len(nodes), count))
    entry = graph_entry(graph_path, version)
    want_k8s = (entry or {}).get("kubernetes")
    for node in nodes:
        name = node["metadata"]["name"]
        conds = {c["type"]: c for c in (node.get("status") or {}).get("conditions") or []}
        ready = (conds.get("Ready") or {}).get("status") == "True"
        kubelet = ((node.get("status") or {}).get("nodeInfo") or {}).get("kubeletVersion", "")
        annotations = (node.get("metadata") or {}).get("annotations") or {}
        release = annotations.get("k4all.magesgate.com/release")
        problems = []
        if not ready:
            problems.append("not Ready")
        if node.get("spec", {}).get("unschedulable"):
            problems.append("cordoned")
        if want_k8s and kubelet.lstrip("v") != str(want_k8s).lstrip("v"):
            problems.append("kubelet %s, the graph says %s" % (kubelet, want_k8s))
        if release is not None and not same_version(release, version):
            problems.append("annotation release=%s" % release)
        leftover = sorted(k for k in annotations if k.startswith(
            "k4all.magesgate.com/upgrade-in-progress"))
        if leftover:
            problems.append("annotations %s still set" % ", ".join(leftover))
        text = "%s Ready, kubelet %s, release annotation %s" % (name, kubelet, release)
        if problems:
            rep.fail("node", "%s: %s" % (text, "; ".join(problems)))
        else:
            rep.ok("node", text)
        if release is None:
            rep.warn("node", "%s has no k4all.magesgate.com/release annotation" % name)
    server = ((read_json(os.path.join(d, "version.json")) or {})
              .get("serverVersion") or {}).get("gitVersion", "")
    if want_k8s and server.lstrip("v") != str(want_k8s).lstrip("v"):
        rep.fail("apiserver", "%s, the graph says %s" % (server or "unknown", want_k8s))
    else:
        rep.ok("apiserver", server or "unknown (no graph entry to compare)")


def check_components(rep, d, version):
    rm = read_json(os.path.join(d, "releasemanifest.json"))
    if rm is None:
        rep.fail("components", "no ReleaseManifest k4all")
        return
    spec = (rm.get("spec") or {}).get("components") or {}
    status = (rm.get("status") or {}).get("components") or {}
    bad, rows = [], []
    for name in sorted(spec):
        comp = spec[name] or {}
        mgmt = comp.get("management") or "Managed"
        st = status.get(name) or {}
        state, installed = st.get("state"), st.get("installedVersion", "")
        want = str(comp.get("version") or "")
        rows.append("%-24s %-9s %-10s spec %-12s installed %-12s %s"
                    % (name, mgmt, state, want, installed, (st.get("message") or "")[:120]))
        if mgmt in ("Unmanaged", "Removed"):
            if state != mgmt:
                bad.append("%s: management %s, state %s" % (name, mgmt, state))
        elif state == "Installed":
            if want and installed != want:
                bad.append("%s: Installed %s, the manifest says %s" % (name, installed, want))
        elif state == "Skipped":
            if st.get("message") != SKIPPED_MESSAGE:
                bad.append("%s: Skipped: %s" % (name, st.get("message")))
        else:
            bad.append("%s: %s: %s" % (name, state or "no status", st.get("message")))
    extra = sorted(set(status) - set(spec))
    if bad:
        rep.fail("components", "; ".join(bad))
    else:
        rep.ok("components", "%d components, each Installed at its version, or "
               "Skipped, Unmanaged or Removed as the manifest says" % len(spec))
    if extra:
        rep.warn("components", "status of components not in the spec: %s" % ", ".join(extra))
    rep.detail(rows)

    conds = []
    cc = read_json(os.path.join(d, "clusterconfig.json")) or {}
    for kind, obj in (("ReleaseManifest", rm), ("ClusterConfig", cc)):
        for cond in (obj.get("status") or {}).get("conditions") or []:
            if cond.get("type") in BAD_CONDITIONS and cond.get("status") == "True":
                conds.append("%s %s: %s" % (kind, cond["type"], cond.get("message")))
    if conds:
        rep.fail("conditions", "; ".join(conds))
    else:
        rep.ok("conditions", "none of %s is True" % ", ".join(BAD_CONDITIONS))


def check_manifest(rep, d, version, patch="", patch_manifest=""):
    """The cluster's ReleaseManifest is the image's (the booted release's).
    After the sync of the cluster patch ``patch`` it is ``patch_manifest``,
    the manifest of the cluster patch; the image's stays ``version``'s."""
    rm = read_json(os.path.join(d, "releasemanifest.json")) or {}
    text = read(os.path.join(d, "image-release.yaml"))
    if not text:
        rep.fail("manifest", "no /usr/local/share/k4all-release.yaml from the image")
        return
    image = yaml.safe_load(text) or {}
    image_spec = image.get("spec") or {}
    spec = rm.get("spec") or {}
    bad = []
    tag = (spec.get("osImage") or {}).get("imageTag")
    if not same_version(tag, patch or version):
        bad.append("spec.osImage.imageTag %s" % tag)
    if not same_version((image_spec.get("osImage") or {}).get("imageTag"), version):
        bad.append("the image's own imageTag is %s"
                   % (image_spec.get("osImage") or {}).get("imageTag"))
    source = "image"
    if patch:
        # From the sync on the cluster follows the cluster patch's manifest.
        source = "cluster patch"
        text = read(patch_manifest) if patch_manifest else None
        if not text:
            rep.fail("manifest", "no manifest of the cluster patch %s (%s)"
                     % (patch, patch_manifest or "no --patch-manifest"))
            return
        image_spec = (yaml.safe_load(text) or {}).get("spec") or {}
        if not same_version((image_spec.get("osImage") or {}).get("imageTag"), patch):
            bad.append("the cluster patch's manifest is stamped %s"
                       % (image_spec.get("osImage") or {}).get("imageTag"))
    comps = spec.get("components") or {}
    image_comps = image_spec.get("components") or {}
    for name in sorted(image_comps):
        want = str((image_comps[name] or {}).get("version") or "")
        have = str((comps.get(name) or {}).get("version") or "")
        if name not in comps:
            bad.append("%s: not in the cluster's manifest" % name)
        elif want != have:
            bad.append("%s: %s, the %s says %s" % (name, have, source, want))
    for name in sorted(set(comps) - set(image_comps)):
        mgmt = (comps[name] or {}).get("management")
        if mgmt not in ("Removed", "Unmanaged"):
            bad.append("%s: not in the %s's manifest, management %s" % (name, source, mgmt))
    operator = read_json(os.path.join(d, "operator-deploy.json")) or {}
    images = [c.get("image", "") for c in ((((operator.get("spec") or {})
              .get("template") or {}).get("spec") or {}).get("containers") or [])]
    want_op = str((image_comps.get("k4all-operator") or {}).get("version") or "")
    if want_op and not any(i.split("@")[0].endswith(":" + want_op) for i in images):
        bad.append("k4all-operator runs %s, the manifest says %s" % (images, want_op))
    if bad:
        rep.fail("manifest", "; ".join(bad))
    else:
        rep.ok("manifest", "the cluster's ReleaseManifest has the versions of "
               "the %s's (%d components, osImage %s, operator %s)"
               % (source, len(image_comps), tag, want_op))


def check_sync(rep, d, patch):
    """The cluster synced the cluster patch ``patch`` and no node paid for
    it: the same boot, and k4all-upgrade says the sync is done."""
    before = (read(os.path.join(d, "boot-before-sync.txt"), "") or "").strip()
    after = (read(os.path.join(d, "boot-after-sync.txt"), "") or "").strip()
    if not before or not after:
        rep.fail("no-reboot", "no boot id from before the sync (%s) or after it (%s)"
                 % (before or "missing", after or "missing"))
    elif before != after:
        rep.fail("no-reboot", "the node rebooted: boot %s before the sync, %s after"
                 % (before, after))
    else:
        rep.ok("no-reboot", "the same boot before and after the sync (%s)" % before)

    state = read_json(os.path.join(d, "state.json")) or {}
    found = sync_state(state, patch)
    sync = state.get("clusterSync") or {}
    problems = []
    if found != "SYNCED":
        problems.append("clusterSync of %s: %s" % (patch, found))
    # `applied` turns true when the sync wrote the manifest.
    elif sync.get("applied") is not True:
        problems.append("clusterSync is DONE with applied=%s" % sync.get("applied"))
    # The sync adds a history entry with result "synced".
    last = (state.get("history") or [{}])[-1]
    if last.get("result") != "synced":
        problems.append("last entry of the history: %s" % last)
    for key in ("hop", "pending"):
        if state.get(key):
            problems.append("%s is set: %s" % (key, state[key]))
    for key in ("current", "target"):
        # For the tools that read these after a rollback by hand a release
        # is an image (ADR-0004): they never name a cluster patch.
        if same_version(state.get(key), patch):
            problems.append("%s names the cluster patch" % key)
    if problems:
        rep.fail("cluster-sync", "; ".join(problems))
    else:
        rep.ok("cluster-sync", "the sync of %s is done (%s)"
               % (patch, json.dumps(sync, sort_keys=True)))

    # `status --json` has "cluster": {"release", "syncNode"}: the release
    # the cluster runs, which is the cluster patch from the sync on.
    cluster = (read_json(os.path.join(d, "status.json")) or {}).get("cluster")
    release = cluster.get("release") if isinstance(cluster, dict) else None
    if same_version(release, patch):
        rep.ok("cluster-release", "k4all-upgrade status: the cluster runs %s (sync node %s)"
               % (release, cluster.get("syncNode")))
    else:
        rep.fail("cluster-release", "k4all-upgrade status --json does not say the "
                 "cluster runs %s: cluster=%s" % (patch, json.dumps(cluster, sort_keys=True)))


def check_pods(rep, d):
    first, pods = read_json(os.path.join(d, "pods.json")), last_pods(d)
    if first is None:
        rep.fail("pods", "no pods")
        return
    problems, refused = pod_problems(pods), refused_launchers(pods)
    on_bridge, finished = pods_on_bridge(pods)
    if problems:
        rep.fail("pods", "; ".join(["not Running and ready: %s" % ", ".join(problems)]
                                   + [said for _, said in dead_pods(pods).values()]))
    else:
        here, text = {the_pod(pod) for pod in pods.get("items") or []}, ""
        new = [] if pods == first else not_ready(first)
        for there, one, more in (
                (True, "did not run yet when they were read first, and it was made after the cluster had settled",
                 "did not run yet when they were read first, and they were made after the cluster had settled"),
                (False, "was not ready when they were read first, and gone at the last look",
                 "were not ready when they were read first, and gone at the last look")):
            names = [name_of(pod) for pod in new if (the_pod(pod) in here) is there]
            text += "; %s %s" % (", ".join(names), one if len(names) == 1 else more) if names else ""
        rep.ok("pods", "%d pods, each Running and ready, or Succeeded%s%s"
               % (len(pods.get("items") or []), ", but for the next line" if refused else "", text))
    if refused:
        rep.warn("pods", "a node refused a live migration (k4all-operator #205), and the guest runs "
                 "elsewhere: %s" % ", ".join(refused))
    if on_bridge:
        rep.fail("crio-bridge", "pods on CRI-O's bridge %s: %s"
                 % (CRIO_BRIDGE, ", ".join(on_bridge)))
    else:
        rep.ok("crio-bridge", "no pod on CRI-O's bridge %s" % CRIO_BRIDGE)
    if finished:
        rep.warn("crio-bridge", "finished pods that ran on it: %s" % ", ".join(finished))


def version_key(version):
    """(X, Y, Z) of vX.Y.Z, None for anything else."""
    match = re.match(r"^v(\d+)\.(\d+)\.(\d+)", version or "")
    return tuple(int(x) for x in match.groups()) if match else None


def load_allow(path, version=""):
    """The rules of an allow-list or known list for the release under test.

    A line "before vX.Y.Z: REGEX" is a bug fixed in vX.Y.Z: its rule applies
    only to an older release under test (or one that is not vX.Y.Z at all).
    """
    rules = []
    tested = version_key(version)
    for raw in (read(path, "") or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = re.match(r"^before (v\d+\.\d+\.\d+): *(.*)$", line)
        if match:
            line = match.group(2)
            if tested is not None and tested >= version_key(match.group(1)):
                continue
        rules.append(re.compile(line))
    return rules


def parse_avc(text, what=AVC_RE):
    """[(boot index, boot id, audit lines, [denials])] of avc.txt."""
    boots = []
    for line in (text or "").splitlines():
        match = re.match(r"^## boot (\S+) (\S+) audit-lines=(\d+)", line)
        if match:
            boots.append((match.group(1), match.group(2), int(match.group(3)), []))
        elif boots and what.search(line):
            boots[-1][3].append(line)
    return boots


def hops_done(d, start, version):
    """The releases the node went through, [start, ..., version], from its own
    history; None when that does not go from the one to the other."""
    state = (read_json(os.path.join(d, "status.json")) or {}).get("state") or {}
    path = [start]
    for hop in state.get("history") or []:
        if hop.get("result") != "ok":
            continue
        if not same_version(hop.get("from"), path[-1]):
            return None
        path.append(hop.get("to"))
    return path if len(path) > 1 and same_version(path[-1], version) else None


def check_boots(rep, d, start, version, before):
    """One boot per hop since BEFORE; none without START. Returns the candidate's first boot, or
    "" when it cannot be told: then every boot is gated."""
    ids = [b[1] for b in parse_avc(read(os.path.join(d, "avc.txt"), ""))]
    # boot_id of /proc is a UUID with dashes; journalctl lists it without.
    before = before.strip().replace("-", "").lower()
    path = hops_done(d, start, version) if start else [version]
    if path is None:
        rep.fail("boots", "the node's history has no hops from %s to %s" % (start, version))
        return ""
    if before not in ids:
        rep.fail("boots", "the boot to count from (%s) is not in the journal"
                 % (before or "unknown"))
        return ""
    since, hops = ids[ids.index(before) + 1:], len(path) - 1
    text = "%s, %d boot%s since %s: %s" % (
        "%d hop%s (%s)" % (hops, "s"[:hops != 1], " -> ".join(path)) if hops else "no hop", len(since), "s"[:len(since) != 1],
        before[:12], ", ".join(x[:12] for x in since) or "none")
    if len(since) == hops:
        rep.ok("boots", text)
    else:
        rep.fail("boots", text + ": not one boot per hop")
    return since[hops - 1] if 0 < hops <= len(since) else ""


def events(rows):
    """How many events these records are. The journal has each one from the audit
    system, and most again from the kernel, which drops some when there are many."""
    kernel = sum(" kernel: " in x for x in rows)
    return max(kernel, len(rows) - kernel)


def allowed_denials(denials, labels, rules):
    """(the DENIALS of a boot that the allow-list has, why it does not count for some).
    A mac_admin denial does not say which label was refused: it is allowed only when
    LABELS, the boot's records of unknown labels, are all on the list and enough."""
    allowed = [x for x in denials if any(r.search(x) for r in rules)]
    nameless = [x for x in allowed if "{ mac_admin }" in x]
    if not nameless:
        return allowed, ""
    if not labels:
        why = "no record names the label"
    elif not all(any(r.search(x) for r in rules) for x in labels):
        why = "the boot has a label that is not on it"
    elif events(nameless) > events(labels):
        why = "more denials than records that name the label"
    else:
        return allowed, ""
    return [x for x in allowed if x not in nameless], " (%s)" % why


def check_avc(rep, d, allow_path, gate_from, version=""):
    mode = (read(os.path.join(d, "selinux.txt"), "") or "").strip()
    if mode == "Enforcing":
        rep.ok("selinux", "Enforcing")
    else:
        rep.fail("selinux", "getenforce: %s" % (mode or "no answer"))
    lost = read(os.path.join(d, "avc.txt.err"))
    if lost is not None:
        rep.fail("avc", "the audit records could not be read: %s" % "; ".join(lost.split("\n")).strip("; "))
    records = read(os.path.join(d, "avc.txt"), "")
    boots, labels = parse_avc(records), parse_avc(records, LABEL_RE)
    if not boots:
        rep.fail("avc", "no boot in avc.txt")
        return
    rules = load_allow(allow_path, version) if allow_path else []
    first_gated = [b[1] for b in boots].index(gate_from) if gate_from else 0
    for pos, (index, boot_id, count, denials) in enumerate(boots):
        gated = pos >= first_gated
        allowed, why = allowed_denials(denials, labels[pos][3], rules)
        other = [x for x in denials if x not in allowed]
        text = "boot %s (%s)%s: %d audit/kernel lines, %d denials, %d allowed" % (
            index, boot_id[:12], "" if gated else ", before the candidate, not gated",
            count, len(denials), len(allowed))
        if gated and count == 0:
            rep.fail("avc", text + ": no audit records at all, the check sees nothing")
        elif gated and other:
            rep.fail("avc", text + ", %d not on the allow-list%s" % (len(other), why))
        elif other:
            rep.warn("avc", text + ", %d not on the allow-list%s" % (len(other), why))
        else:
            rep.ok("avc", text)
        rep.detail(denials)
    check_labels(rep, d, rules)


def check_labels(rep, d, rules):
    """The labels that something used and the policy does not know, but for the ones
    on the allow-list. Says nothing when there are none."""
    for index, boot_id, _, rows in parse_avc(read(os.path.join(d, "avc.txt"), ""), LABEL_RE):
        rows = [x for x in rows if not any(r.search(x) for r in rules)]
        if rows:
            (rep.fail if UNKNOWN_LABEL_FAILS else rep.warn)(
                "selinux-label", "boot %s (%s): %d records of labels that the policy does not know: %s"
                % (index, boot_id[:12], len(rows), ", ".join(sorted({LABEL_RE.search(x).group(1) or '""' for x in rows}))))
            rep.detail(rows)


def check_units(rep, d, known_path, version=""):
    text = read(os.path.join(d, "failed-units.txt"))
    # An empty file is also what collect.sh leaves when the command failed.
    if text is None or os.path.exists(os.path.join(d, "failed-units.txt.err")):
        rep.fail("systemd", "the failed units could not be read")
        return
    failed = [x.strip() for x in text.splitlines() if x.strip()]
    rules = load_allow(known_path, version) if known_path else []
    known = [x for x in failed if any(r.search(x) for r in rules)]
    other = [x for x in failed if x not in known]
    if other:
        rep.fail("systemd", "failed units: %s" % " | ".join(other))
    elif not known:
        rep.ok("systemd", "no failed unit")
    if known:
        rep.warn("systemd", "known failed units (%s): %s"
                 % (os.path.basename(known_path), " | ".join(known)))


def cmd_units(args):
    rules = load_allow(args.file, args.version)
    for line in sys.stdin.read().splitlines():
        line = line.strip()
        if not line:
            continue
        known = any(r.search(line) for r in rules)
        print(("known: " if known else "") + line, file=sys.stderr if known else sys.stdout)
    return 0


def check_cni_switch(rep, d, version):
    """`k4all-cni-switch check` on a node nobody switched: it answers, it
    names the CNI of the ClusterConfig and no other, nothing of another CNI
    is left on the node, and no switch is noted there. From v2.8.0: older
    images do not have the tool."""
    tested = version_key(version)
    if tested is None or tested < CNI_SWITCH_FROM:
        return
    result = None
    for line in (read(os.path.join(d, "cni-switch.txt"), "") or "").splitlines():
        if CNI_SWITCH_MARKER in line:
            try:
                result = json.loads(line.split(CNI_SWITCH_MARKER, 1)[1])
            except ValueError:
                result = None
    if not isinstance(result, dict) or result.get("version") != 1:
        why = " ".join((read(os.path.join(d, "cni-switch.txt.err"), "") or "").split())
        rep.fail("cni-switch", "`k4all-cni-switch check` gave no result of version 1%s"
                 % (": " + why[-300:] if why else ""))
        return
    if result.get("error"):
        rep.fail("cni-switch", "`k4all-cni-switch check` refused: %s: %s"
                 % (result["error"], result.get("message")))
        return
    cc = read_json(os.path.join(d, "clusterconfig.json")) or {}
    want = ((((cc.get("spec") or {}).get("networking") or {}).get("cni") or {})
            .get("type")) or (cc.get("status") or {}).get("activeCNI")
    found = result.get("cni") or []
    problems = []
    if len(found) != 1:
        problems.append("the node has the CNI configuration of %s"
                        % (" and ".join(found) or "no CNI"))
    elif want and found != [want]:
        problems.append("the node runs %s, the ClusterConfig says %s" % (found[0], want))
    if result.get("leftovers"):
        problems.append("left of another CNI: %s" % ", ".join(result["leftovers"]))
    if (result.get("switch") or {}).get("id"):
        problems.append("a CNI switch is noted on the node (%s)" % result["switch"]["id"])
    if not result.get("bootID"):
        problems.append("no boot id")
    if problems:
        rep.fail("cni-switch", "; ".join(problems))
    else:
        rep.ok("cni-switch", "the node runs %s, nothing of another CNI is left" % found[0])


def check_image(rep, d, version, digest):
    status = read_json(os.path.join(d, "bootc-status.json")) or {}
    booted = (status.get("status") or {}).get("booted") or {}
    ref = (((booted.get("image") or {}).get("image") or {}).get("image")) or ""
    staged = (status.get("status") or {}).get("staged")
    problems = []
    if not ref:
        problems.append("no booted image in bootc status")
    elif digest and not ref.endswith("@" + digest):
        problems.append("booted %s, not the candidate's index digest %s" % (ref, digest))
    if staged:
        problems.append("a deployment is staged")
    if problems:
        rep.fail("image", "; ".join(problems))
    else:
        rep.ok("image", "booted %s" % ref)


def image_forms(ref):
    """The names CRI-O may list the image under that a pod calls ``ref``."""
    ref = str(ref or "").strip().strip("\"'")
    name, _, digest = ref.partition("@")
    host, slash, rest = name.partition("/")
    if not slash or not ("." in host or ":" in host or host == "localhost"):
        host, rest = "docker.io", name
    if host == "docker.io" and "/" not in rest:
        rest = "library/" + rest
    if digest:
        full = "%s/%s@%s" % (host, rest.partition(":")[0], digest)
    else:
        full = "%s/%s%s" % (host, rest, "" if ":" in rest else ":latest")
    return {ref, full}


def images_in_use(d):
    """What the pods of the node and the static pods of its deployments name."""
    pods = (read_json(os.path.join(d, "pods.json")) or {}).get("items") or []
    nodes = (read_json(os.path.join(d, "nodes.json")) or {}).get("items") or []
    if len(nodes) > 1:
        user = (read(os.path.join(d, "node-user.txt"), "") or "").strip()
        pods = [p for p in pods if user.endswith(":" + str((p.get("spec") or {}).get("nodeName")))]
    refs = set()
    for pod in pods:
        spec, status = pod.get("spec") or {}, pod.get("status") or {}
        for kind in ("initContainers", "containers", "ephemeralContainers"):
            refs.update(c.get("image") for c in spec.get(kind) or [])
        for kind in ("initContainerStatuses", "containerStatuses", "ephemeralContainerStatuses"):
            for c in status.get(kind) or []:
                refs.update((c.get("image"), c.get("imageID")))
    refs.update(re.findall(r"image:[ \t]*(\S+)", read(os.path.join(d, "static-images.txt"), "") or ""))
    return set().union(*(image_forms(r) for r in refs if r)) if refs else set()


def check_image_prune(rep, d, version):
    """k4all-image-prune against the real crictl, CRI-O and kubelet.conf
    (v2.8.0): the timer is on, its service runs, and what it would remove is
    nothing that a pod or a static pod names."""
    if (parse_version(version) or (9,)) < parse_version("v2.8.0-0"):
        return
    problems = []
    timer = (read(os.path.join(d, "image-prune-timer.txt"), "") or "").strip()
    if timer != "enabled":
        problems.append("the timer is %s" % (timer or "unknown"))
    unit = read(os.path.join(d, "image-prune-unit.txt"), "") or ""
    if "Result=success" not in unit or "ExecMainStatus=0" not in unit \
            or not re.search(r"^(idle: |\d+ images, )", unit, re.M):
        problems.append("its service: %s" % (" | ".join(unit.split("\n"))[:300] or "no output"))
    text = read(os.path.join(d, "image-prune.txt"), "") or ""
    if not re.search(r"^\d+ images, \d+ unused, ", text, re.M):
        problems.append("no count of the images: %s" % (text.strip()[:300] or "no output"))
    used = images_in_use(d)
    if not used:
        problems.append("no image in pods.json to compare with")
    for names, image_id in re.findall(r"^would remove (.*) \[(\S+)\] \(", text, re.M):
        if used & ({image_id} | set(names.split(", "))):
            problems.append("it would remove %s, which a pod names" % names)
    if problems:
        rep.fail("image-prune", "; ".join(problems))
    else:
        rep.ok("image-prune", next(x for x in text.splitlines() if " unused, " in x))


def cmd_check(args):
    d, rep = args.dir, Report()
    if args.cluster_patch and args.start:
        print("--cluster-patch and --start do not go together")
        return 2
    check_status(rep, d, args.version, args.start, args.cluster_patch)
    check_config(rep, d, args.graph_url)
    check_node(rep, d, args.version, args.graph, args.nodes)
    check_components(rep, d, args.version)
    check_manifest(rep, d, args.version, args.cluster_patch, args.patch_manifest)
    if args.cluster_patch:
        check_sync(rep, d, args.cluster_patch)
    check_pods(rep, d)
    gate_from = check_boots(rep, d, args.start, args.version, args.boot_before or "") \
        if args.start or args.boot_before is not None else ""
    check_avc(rep, d, args.allow, gate_from, args.version)
    check_units(rep, d, args.known_units, args.version)
    check_cni_switch(rep, d, args.version)
    check_image(rep, d, args.version, args.digest)
    check_image_prune(rep, d, args.version)
    print("%s: %d check(s) failed" % ("FAIL" if rep.failed else "PASS", rep.failed))
    return 1 if rep.failed else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("settled")
    p.add_argument("dir")
    p = sub.add_parser("starting")
    p.add_argument("dir")
    p.add_argument("settled")
    sub.add_parser("one-node")
    p = sub.add_parser("units")
    p.add_argument("file")
    p.add_argument("--version", default="")
    p = sub.add_parser("check")
    p.add_argument("dir")
    p.add_argument("--version", required=True)
    p.add_argument("--start", default="")
    p.add_argument("--graph", default="")
    p.add_argument("--graph-url", default="")
    p.add_argument("--digest", default="")
    p.add_argument("--allow", default="")
    p.add_argument("--known-units", default="")
    p.add_argument("--boot-before")
    p.add_argument("--nodes", type=int, default=0)
    p.add_argument("--cluster-patch", default="")
    p.add_argument("--patch-manifest", default="")
    p = sub.add_parser("sync-state")
    p.add_argument("patch")
    args = parser.parse_args(argv)
    if args.command == "one-node":
        return cmd_one_node()
    if args.command == "starting":
        return cmd_starting(args)
    if args.command == "units":
        return cmd_units(args)
    if args.command == "sync-state":
        return cmd_sync_state(args)
    return cmd_settled(args) if args.command == "settled" else cmd_check(args)


if __name__ == "__main__":
    sys.exit(main())
