"""The sync scenario of the lab runner (lab-sync.sh, lab-cluster-sync.sh,
lab-sync-graph.sh, lab-sync-checks.py), offline: the real scripts between the
stand-ins of test_lab_cluster.py. What k4all-upgrade answers there is what the
real tool of this tree says on the fake host of its own tests (TOOL)."""

import contextlib
import copy
import datetime
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile

import pytest
import yaml

import test_cluster_sync as host_sync
import test_lab_cluster as cluster
import test_lab_workflow as workflow
from conftest import HANG, REPO, FakeHost, ku, publish_graph, run_cli, write_graph
from planner import run as planner

LAB = os.path.join(REPO, "bootc", "tests", "lab")
CHECKS = os.path.join(LAB, "lab-sync-checks.py")
CONTROL, WORKER1, WORKER2 = cluster.CONTROL, cluster.WORKER1, cluster.WORKER2
START, IMAGE, PATCH = "v2.7.8", "v2.8.0", "v2.8.1"
GRAPH_URL = "http://10.213.77.1:8099/upgrade-graph.json"
MANIFEST_URL = "https://example.invalid/v2.8.1/k4all-release.yaml"
K = "k4all.magesgate.com/"
BOOT = "01234567-89ab-cdef-0123-456789abcdef"
DIGEST = "sha256:" + 64 * "8"
SINCE = 1798077600      # 2026-12-24T02:00:00Z
lab = cluster.lab       # the fixture


class Tool(dict):
    """{case: what k4all-upgrade says there}: the answer of `run --yes --to PATCH`
    with its exit code, then state.json, `status` and `plan`. "agent CASE": the same
    of the agent, which the operator has asked; "auto CASE": of the timer's pass."""

    def __missing__(self, case):
        with tempfile.TemporaryDirectory() as root:
            self[case] = self.ask(case, os.path.join(root, "root"))
        return self[case]

    def ask(self, case, root, patch=PATCH):
        way, _, case = case.rpartition(" ")
        command = [way] if way else ["run", "--yes", "--to", patch]
        role = "worker" if case == "worker" else "bootstrap"
        host = FakeHost(root, version=IMAGE, kubernetes="1.36.8", role=role)
        write_graph(host, host_sync.GRAPH)
        host.write(ku.CONFIG_FILE, "mode: %s\n" % ("auto" if way == "auto" else "manual"))
        host.write(ku.IMAGE_RELEASE_MANIFEST, yaml.safe_dump(host_sync.manifest(IMAGE)))
        host.release_manifest = host_sync.manifest(IMAGE)
        host._refresh_status()
        host.annotations.update({ku.ANNOTATION_RELEASE: IMAGE, ku.ANNOTATION_NODE_TYPE: role})
        if role != "worker":
            host.labels[ku.LABEL_CONTROL_PLANE] = ""
        if case == "blocked":       # what the operator writes for the sync node
            host.annotations[ku.ANNOTATION_DRAIN_READINESS] = host_sync.verdict(host, patch)
        if way == "agent":
            host.annotations[ku.ANNOTATION_TARGET] = patch
        publish_graph(host, host_sync.GRAPH, [host_sync.patch(host, patch)])
        if case == "wait":
            host.extra_nodes = [host_sync.other("worker-2", START)]
        if case == "sha":
            host.urls[host_sync.URL % patch] = b"other"
        if case in ("hold", "held_again"):
            host.component_status = {"traefik": {"state": "Failed", "message": "helm upgrade failed"}}
        said = {}
        with contextlib.redirect_stdout(io.StringIO()):
            if case.startswith("interrupted"):
                self.interrupt(host, command)
            if case == "held_again":
                run_cli(host, *command)
            if case not in ("before", "interrupted"):
                start = len(host.logs)
                code = run_cli(host, *command)
                said["run"] = {"rc": code, "log": host.logs[start:]}
        said.update({"state.json": ku.load_state(host),
                     "status.json": json.loads(host_sync.printed(host, "status", "--json")[1]),
                     "status.txt": host_sync.printed(host, "status")[1],
                     "plan.txt": host_sync.printed(host, "plan")[1]})
        return json.loads(json.dumps(said))

    @staticmethod
    def interrupt(host, command):
        """The tool dies while it waits for the components."""
        with pytest.MonkeyPatch.context() as change:
            def die(*_args, **_kwargs):
                raise KeyboardInterrupt
            change.setattr(ku.Upgrader, "_wait_components", die)
            with pytest.raises(KeyboardInterrupt):
                run_cli(host, *command)


TOOL = Tool()
# Every case that a stand-in of the node plays, with the tool's exit code.
CODES = {"done": 0, "hold": 1, "held_again": 1, "interrupted_again": 2, "wait": 3, "sha": 3}


def manifest(version, **components):
    versions = dict({"calico": "v3.33.1", "cert-manager": "v1.21.3", "cilium": "1.20.5",
                     "k4all-operator": "v0.8.0", "traefik": "42.4.3"}, **components)
    return {"kind": "ReleaseManifest", "spec": {
        "osImage": {"imageTag": version},
        "components": {name: {"version": v} for name, v in versions.items()}}}


OLD = manifest(IMAGE)
NEW = manifest(PATCH, **{"cert-manager": "v1.22.0", "cilium": "1.20.6"})
MANIFEST = yaml.safe_dump(NEW).encode()


def entry(version, min_from, digit):
    return {"version": version, "kind": "minor" if version == IMAGE else "patch",
            "minFrom": min_from, "kubernetes": "1.36.7", "crio": "1.36", "fedora": 45,
            "syncManifest": True, "blocked": False, "notes": "", "indexDigest": "sha256:" + 64 * digit}


def graph(**patch):
    return {"schema": 1, "image": "ghcr.io/gpillon/k4all-bootc",
            "releases": [entry(START, "v2.7.5", "7"), entry(IMAGE, START, "8"),
                         entry("v2.8.2", IMAGE, "9")],
            "clusterPatches": [dict({
                "version": PATCH, "imageRelease": IMAGE, "notes": "", "blocked": False,
                "manifest": MANIFEST_URL, "manifestSha256": hashlib.sha256(MANIFEST).hexdigest()},
                **patch)]}


def live(spec):
    """The cluster's ReleaseManifest: cilium is not for this cluster."""
    return dict(spec, status={
        "conditions": [{"type": "Ready", "status": "True"}],
        "components": {name: {"state": "Skipped", "message": "disabled by ClusterConfig feature gate"}
                       if name == "cilium" else {"state": "Installed", "installedVersion": c["version"]}
                       for name, c in spec["spec"]["components"].items()}})


def pods(cert_manager="v1.22.0"):
    images = {"a": "quay.io/calico/node:v3.33.1", "o": "ghcr.io/gpillon/k4all-operator:v0.8.0",
              "c": "quay.io/jetstack/cert-manager-controller:" + cert_manager,
              "t": "docker.io/traefik:v3.9.0"}
    # a new version is a new pod, under a new name
    return {"items": [{"metadata": {"namespace": "x", "name": name + "-" + version, "uid": name + version},
                       "spec": {"nodeName": "b", "containers": [{"image": image}]},
                       "status": {"phase": "Running", "podIP": "10.100.0.9",
                                  "containerStatuses": [{"ready": True, "image": image, "restartCount": 1}]}}
                      for name, image in images.items()
                      for version in [cert_manager if name == "c" else "1"]]}


def nodes(release=IMAGE):
    return {"items": [{"metadata": {"name": name, "annotations": {K + "release": release}},
                       "status": {"conditions": [{"type": "Ready", "status": "True"}],
                                  "nodeInfo": {"kubeletVersion": "v1.36.7"}}} for name in "bw"]}


def bootc(ref="ghcr.io/gpillon/k4all-bootc@" + DIGEST, digest=DIGEST, checksum="c1", staged=None):
    return {"status": {"staged": staged, "booted": {
        "image": {"image": {"image": ref}, "imageDigest": digest}, "ostree": {"checksum": checksum}}}}


def node_facts(sync_node=True, tool="done"):
    """What collect.sh and lab-cluster-sync.sh save of a node after a sync."""
    said = TOOL[tool if sync_node else "worker"]
    facts = {
        "status.json": said["status.json"], "status.txt": said["status.txt"],
        "plan.txt": said["plan.txt"], "image-release.yaml": yaml.safe_dump(OLD),
        "upgrade-config.yaml": "mode: manual\ngraphUrl: %s\n" % GRAPH_URL,
        "bootc-status.json": bootc(), "bootc-before.json": bootc(),
        "selinux.txt": "Enforcing\n", "failed-units.txt": "", "boots.txt": " 0 x\n",
        "avc.txt": "## boot 0 %s audit-lines=9\n" % BOOT.replace("-", ""),
        "nodes.json": nodes(), "version.json": {"serverVersion": {"gitVersion": "v1.36.7"}},
        "pods.json": pods(), "node-user.txt": "system:node:%s" % ("b" if sync_node else "w"),
        "clusterconfig.json": {"spec": {"networking": {"cni": {"type": "calico"}}}},
        "cni-switch.txt": 'K4ALL-RESULT {"version": 1, "cni": ["calico"], "bootID": "x"}\n',
        "image-prune-timer.txt": "enabled\n",
        "image-prune-unit.txt": "Result=success\nExecMainStatus=0\nidle: x\n",
        "image-prune.txt": "9 images, 0 unused, 0 B\n", "static-images.txt": "image: x\n",
        "releasemanifest.json": live(NEW), "operator-deploy.json": {"spec": {"template": {"spec": {
            "containers": [{"image": "ghcr.io/gpillon/k4all-operator:v0.8.0"}]}}}},
        "boot-before-sync.txt": BOOT + "\n", "boot-after-sync.txt": BOOT + "\n", "sync-start.txt": "%d\n" % SINCE}
    if said["state.json"]:
        facts["state.json"] = said["state.json"]
    return facts


def write(directory, facts):
    directory.mkdir(parents=True, exist_ok=True)
    for name, value in facts.items():
        (directory / name).write_text(value if isinstance(value, str) else json.dumps(value))
    return directory


def tool(*args, stdin=""):
    return subprocess.run([sys.executable, CHECKS, *map(str, args)], input=stdin,
                          capture_output=True, text=True, check=False, timeout=HANG)


def results(proc):
    """{name: the worst result of the lines with that name}"""
    found = {}
    for level, name in re.findall(r"^(PASS|WARN|FAIL) +([\w-]+) ", proc.stdout, re.M):
        found[name] = max(found.get(name, ""), level, key=["", "PASS", "WARN", "FAIL"].index)
    return found


# ---------------------------------------------------------------------------
# The node's checks
# ---------------------------------------------------------------------------
def check_node(tmp_path, facts, sync_node=True, reads=1):
    (tmp_path / "graph.json").write_text(json.dumps(graph()))
    (tmp_path / "patch.yaml").write_bytes(MANIFEST)
    return tool("node", write(tmp_path / "e", facts), "--patch", PATCH, "--image", IMAGE, "--nodes", 2,
                "--graph", tmp_path / "graph.json", "--graph-url", GRAPH_URL, "--graph-reads", reads,
                "--manifest", tmp_path / "patch.yaml",
                "--allow", os.path.join(REPO, "bootc", "tests", "vm", "avc-allow.txt"),
                *(["--sync-node"] if sync_node else []))


@pytest.mark.parametrize("sync_node", [True, False])
def test_a_node_after_a_good_sync(tmp_path, sync_node):
    proc = check_node(tmp_path, node_facts(sync_node), sync_node)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert set(results(proc).values()) == {"PASS"}, proc.stdout


def without(name):
    return lambda facts: facts.pop(name)


def put(name, value):
    return lambda facts: facts.update({name: value})


def edit(name, function):
    def change(facts):
        facts[name] = copy.deepcopy(facts[name])
        function(facts[name])
    return change


def avc(*rows, more=""):
    return put("avc.txt", "## boot 0 %s audit-lines=9\n%s\n%s" % (
        BOOT.replace("-", ""), "\n".join("%s h audit[1]: AVC avc:  denied  { x }" % r for r in rows), more))


def state_with(**sync):
    def change(facts):
        facts["state.json"] = copy.deepcopy(facts["state.json"])
        facts["state.json"]["clusterSync"].update(sync)
    return change


@pytest.mark.parametrize("change,name,text", [
    (avc(more="## boot 1 %s audit-lines=3\n" % (32 * "f")), "boots", "1 boot since 0123456789ab: ffffffffffff"),
    (put("boot-after-sync.txt", "f" + BOOT[1:]), "no-reboot", "the node rebooted"),
    (put("boot-before-sync.txt", ""), "boots", "not in the journal"),
    (without("boot-after-sync.txt"), "no-reboot", "no boot id"),
    (put("bootc-status.json", bootc(checksum="c2")), "image", "the booted image changed"),
    (put("bootc-status.json", bootc(staged={"x": 1})), "image", "a deployment is staged"),
    (put("bootc-status.json", ""), "image", "could not be read"),
    (put("image-release.yaml", yaml.safe_dump(NEW)), "image", "the image's own manifest is of v2.8.1"),
    (avc("2026-12-24T02:00:01+00:00"), "avc", "1 denials since the sync started"),
    (avc("x"), "avc", "1 denials since the sync started"),
    (put("avc.txt.err", "exit 255"), "avc", "could not be read"),
    (put("avc.txt", "## boot 0 %s audit-lines=0\n" % BOOT.replace("-", "")), "avc", "no audit records"),
    (put("sync-start.txt", ""), "avc", "nobody knows when"),
    (put("selinux.txt", "Permissive"), "selinux", "Permissive"),
    (put("failed-units.txt", "x.service loaded failed"), "systemd", "x.service"),
    (put("failed-units.txt.err", "exit 255"), "systemd", "could not be read"),
    (state_with(phase="SYNC"), "cluster-sync", "phase=SYNC"),
    (state_with(hold={"reason": "no answer"}), "cluster-sync", "HOLD: no answer"),
    (state_with(applied=False), "cluster-sync", "applied=False"),
    (state_with(release="v2.8.3"), "cluster-sync", "NOSYNC"),
    (state_with(mode="auto"), "sync-asked", "mode auto"),
    (state_with(mode=None), "sync-asked", "mode unknown"),
    (put("releasemanifest.json", live(OLD)), "manifest", "imageTag v2.8.0"),
    (put("operator-deploy.json", {}), "manifest", "k4all-operator runs []"),
    (edit("status.json", lambda s: s["cluster"].update(release=IMAGE)), "cluster-release", "does not say"),
    (put("plan.txt", "v2.8.0 is already the latest reachable release\n"), "up-to-date",
     "is already the latest"),
    (without("status.txt"), "sync-status", "could not be read"),
    (lambda facts: facts.update({"status.txt": TOOL["hold"]["status.txt"]}), "sync-status", "k4all-upgrade status: Cluster: "),
    (edit("state.json", lambda s: s.update(history=[])), "cluster-sync", "last entry of the history"),
    (put("status.json", ""), "release", None),
    (put("upgrade-config.yaml", "mode: auto\n"), "upgrade-config", "mode auto"),
    (put("nodes.json", nodes(PATCH)), "node", "annotation release=v2.8.1"),
    (put("pods.json", {"items": [{"metadata": {"name": "p"}, "status": {"phase": "Pending"}}]}), "pods", "Pending"),
    (put("cni-switch.txt", ""), "cni-switch", "no result"),
    (put("image-prune-timer.txt", "disabled"), "image-prune", "disabled"),
    (without("clusterconfig.json"), "evidence", "clusterconfig.json"),
    (without("state.json"), "evidence", "state.json"),
    (put("boots.txt.err", "exit 255"), "evidence", "boots.txt"),
    (put("version.json", "not json"), "evidence", "version.json"),
])
def test_what_is_wrong_on_a_node_is_red_and_named(tmp_path, change, name, text):
    facts = node_facts()
    change(facts)
    proc = check_node(tmp_path, facts)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    if text is None:
        assert "FAIL" in results(proc).values()
        return
    assert results(proc)[name] == "FAIL", proc.stdout
    assert any(text in line for line in proc.stdout.splitlines() if line.startswith("FAIL %-18s" % name)
               ), proc.stdout


@pytest.mark.parametrize("said,text", [("hold", "HOLD: components failed"), ("interrupted", "phase=SYNC")])
def test_a_sync_that_did_not_end_is_red_as_the_tool_shows_it(tmp_path, said, text):
    proc = check_node(tmp_path, node_facts(tool=said))
    assert results(proc)["sync-status"] == results(proc)["cluster-sync"] == "FAIL" and text in proc.stdout


def test_a_worker_with_a_sync_of_its_own_is_red(tmp_path):
    facts = dict(node_facts(False), **{"status.json": TOOL["done"]["status.json"]})
    assert results(check_node(tmp_path, facts, sync_node=False))["sync-status"] == "FAIL"


def test_a_worker_that_rebooted_after_its_evidence_is_red(tmp_path):
    facts = dict(node_facts(False), **{"boot-after-sync.txt": "f" + BOOT[1:]})
    assert results(check_node(tmp_path, facts, sync_node=False))["no-reboot"] == "FAIL"


def test_the_boots_of_a_hop_before_the_sync_do_not_count(tmp_path):
    # START's boot, the hop's, and then the sync's, which must be the last
    facts = node_facts()
    facts["avc.txt"] = "".join("## boot %d %s audit-lines=9\n" % (i, x) for i, x in (
        (-1, 32 * "e"), (0, BOOT.replace("-", ""))))
    state = copy.deepcopy(facts["state.json"])
    state["history"].insert(0, {"from": START, "to": IMAGE, "result": "ok"})
    proc = check_node(tmp_path, dict(facts, **{"state.json": state}))
    assert proc.returncode == 0 and results(proc)["boots"] == "PASS", proc.stdout


def test_a_node_that_did_not_read_the_graph_is_red(tmp_path):
    assert results(check_node(tmp_path, node_facts(), reads=0))["graph"] == "FAIL"


def test_a_denial_before_the_sync_is_shown_and_not_counted(tmp_path):
    facts = node_facts()
    avc("2026-12-24T01:59:59+00:00")(facts)
    proc = check_node(tmp_path, facts)
    assert proc.returncode == 0 and results(proc)["avc"] == "WARN"


@pytest.mark.parametrize("label,result", [("invalid_bootcinstall_testlabel_t", "PASS"), ("x_t", "FAIL"), (None, "FAIL")])
def test_a_denied_label_is_allowed_when_it_is_bootc_s(tmp_path, label, result):
    facts, at = node_facts(), "2026-12-24T02:00:01+00:00 h audit"
    who = "system_u:system_r:unconfined_service_t:s0"
    facts["avc.txt"] += ('%s[7]: AVC avc:  denied  { mac_admin } for  pid=7 comm="chcon" capability=33  scontext=%s '
                         'tcontext=%s tclass=capability2 permissive=0\n' % (at, who, who))
    if label:
        facts["avc.txt"] += '%s: SELINUX_ERR op=setxattr invalid_context="system_u:object_r:%s:s0"\n' % (at, label)
    assert results(check_node(tmp_path, facts))["avc"] == result


def test_a_label_the_policy_does_not_know_is_a_warning_as_after_a_hop(tmp_path):
    facts = node_facts()
    facts["avc.txt"] += '2026-12-24T02:00:01+00:00 h audit: SELINUX_ERR op=setxattr invalid_context="a:b:x_t:s0"\n'
    proc = check_node(tmp_path, facts)
    assert proc.returncode == 0 and results(proc)["avc"] == "PASS"
    assert results(proc)["selinux-label"] == "WARN" and "not know: a:b:x_t:s0" in proc.stdout


@pytest.mark.parametrize("ref,fine", [
    (":v2.8.0-amd64", True), (":v2.8.0", True), (":v2.7.8-amd64", False), ("@sha256:" + 64 * "7", False)])
def test_the_image_of_an_iso_is_known_by_its_tag(tmp_path, ref, fine):
    # an ISO leaves the tag of one architecture, not the index digest
    image = bootc("ghcr.io/gpillon/k4all-bootc" + ref, "sha256:" + 64 * "a")
    facts = dict(node_facts(), **{"bootc-status.json": image, "bootc-before.json": image})
    proc = check_node(tmp_path, facts)
    assert results(proc)["image"] == ("PASS" if fine else "FAIL"), proc.stdout


# ---------------------------------------------------------------------------
# The cluster's checks
# ---------------------------------------------------------------------------
def events(*rows):
    """[(seconds after the sync started, reason, kind, name)]"""
    return {"items": [{"reason": reason, "lastTimestamp": when(seconds), "message": "m",
                       "involvedObject": {"kind": kind, "namespace": "x", "name": name}}
                      for seconds, reason, kind, name in rows]}


def when(seconds):
    return datetime.datetime.fromtimestamp(SINCE + seconds, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def clusterupgrade(current=PATCH, node=IMAGE):
    return {"metadata": {"generation": 1}, "spec": {"targetRelease": IMAGE}, "status": {
        "phase": "Succeeded", "observedGeneration": 1, "currentRelease": current, "nodeRelease": node}}


def cluster_facts():
    return {"pods-before.json": pods("v1.21.3"), "events.json": events((60, "Pulled", "Pod", "c")),
            "clusterupgrade.json": clusterupgrade(), "releasemanifest-before.json": live(OLD), "releasemanifest.json": live(NEW),
            "clusterconfig.json": {"status": {}}, "nodes.json": nodes(), "pods.json": pods(),
            "pdbs.json": {"items": []}}


def check_cluster(tmp_path, facts):
    (tmp_path / "patch.yaml").write_bytes(MANIFEST)
    return tool("cluster", write(tmp_path / "c", facts), "--patch", PATCH, "--image", IMAGE, "--nodes", 2,
                "--manifest", tmp_path / "patch.yaml", "--since", SINCE)


def test_a_cluster_after_a_good_sync(tmp_path):
    proc = check_cluster(tmp_path, cluster_facts())
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert re.search(r"^PASS component +cert-manager v1.21.3 -> v1.22.0: installed, images "
                     r"quay.io/jetstack/cert-manager-controller:v1.22.0$", proc.stdout, re.M)
    # what this cluster does not have is never a PASS
    [cilium] = [line for line in proc.stdout.splitlines() if "cilium 1.20.5" in line]
    assert cilium.startswith("WARN") and "not installed on this cluster" in cilium \
        and "not compared" in cilium


def component(name, **status):
    return edit("releasemanifest.json", lambda rm: rm["status"]["components"][name].update(status))


@pytest.mark.parametrize("change,name,text", [
    (put("pods.json", pods("v1.21.3")), "components", "cert-manager-controller:v1.21.3, not v1.22.0"),
    (put("pods.json", {"items": []}), "components", "no pod runs quay.io/jetstack/cert-manager-"),
    (component("cert-manager", installedVersion="v1.21.3"), "components", "installed v1.21.3"),
    (component("cert-manager", state="Failed", message="helm"), "components", "cert-manager: Failed: helm"),
    (component("cilium", message="something else"), "components", "cilium: Skipped: something else"),
    (component("calico", state="Failed", message="x"), "components", "calico: Failed: x"),
    (put("releasemanifest.json", live(OLD)), "components", "the cluster's manifest says v1.21.3"),
    (put("releasemanifest.json", live(OLD)), "cluster-release", "the ReleaseManifest says v2.8.0"),
    (edit("releasemanifest.json", lambda rm: rm["spec"]["components"].update(x={"version": "1"})),
     "components", "x: not in the cluster patch's manifest"),
    (edit("releasemanifest.json", lambda rm: rm["status"].update(conditions=[])), "conditions", "Ready is missing"),
    (without("clusterconfig.json"), "conditions", "ClusterConfig could not be read"),
    (put("nodes.json", nodes(START)), "nodes", "b runs v2.7.8, not v2.8.0"),
    (edit("nodes.json", lambda n: n["items"][0]["metadata"]["annotations"].update(
        {K + "upgrade-phase": "SYNC"})), "nodes", "upgrade-phase is still set"),
    (edit("nodes.json", lambda n: n["items"].pop()), "nodes", "1 nodes of 2"),
    (without("pdbs.json"), "pdb", "could not be read"),
    (put("pdbs.json", {"items": [{"metadata": {"namespace": "x", "name": "p"},
                                  "status": {"expectedPods": 1, "disruptionsAllowed": 0}}]}), "pdb", "x/p allows no"),
    (without("releasemanifest-before.json"), "evidence", "releasemanifest-before.json"),
])
def test_what_is_wrong_in_the_cluster_is_red_and_named(tmp_path, change, name, text):
    facts = cluster_facts()
    change(facts)
    proc = check_cluster(tmp_path, facts)
    assert proc.returncode == 1 and results(proc)[name] == "FAIL", proc.stdout + proc.stderr
    assert text in proc.stdout


@pytest.mark.parametrize("phase,fine", [
    ("SYNC", False), ("REBOOT", False), ("HOLD", False),
    ("PREFLIGHT", True), ("IDLE", True), ("ABANDONED", True)])
def test_a_phase_in_work_is_the_one_of_a_hop_or_a_sync_that_started(tmp_path, phase, fine):
    facts = cluster_facts()
    facts["nodes.json"]["items"][1]["metadata"]["annotations"][K + "upgrade-phase"] = phase
    assert results(check_cluster(tmp_path, facts))["nodes"] == ("PASS" if fine else "FAIL")


@pytest.mark.parametrize("url,release,stamped,want", [
    (GRAPH_URL, IMAGE, OLD, 0),
    ("https://example.invalid/before.json", IMAGE, OLD, "has not read the graph"),
    (GRAPH_URL, START, OLD, "b runs v2.7.8, not v2.8.0"),
    (GRAPH_URL, IMAGE, manifest("v2.8.2"), "the cluster runs v2.8.2, not v2.8.0"),
    # no wait helps: it does not go back
    (GRAPH_URL, IMAGE, NEW, "the cluster synced before the scenario asked")])
def test_the_sync_waits_for_the_graph_and_the_image_release(tmp_path, url, release, stamped, want):
    proc = tool("can-start", write(tmp_path / "c", {
        "nodes.json": nodes(release), "releasemanifest.json": live(stamped),
        "clusterupgrade.json": {"status": {"graphUrl": url, "conditions": [
            {"type": "GraphAvailable", "status": "True"}]}}}),
        "--patch", PATCH, "--image", IMAGE, "--nodes", 2, "--graph-url", GRAPH_URL)
    assert proc.returncode == (want and (12 if stamped is NEW else 10)), proc.stdout + proc.stderr
    assert not want or want in proc.stdout


# ---------------------------------------------------------------------------
# The plan
# ---------------------------------------------------------------------------
def plan(tmp_path, doc, *args, patch=PATCH):
    (tmp_path / "g.json").write_text(json.dumps(doc))
    return tool("plan", tmp_path / "g.json", patch, "-o", tmp_path / "sync.json",
                "--hop-graph", tmp_path / "hop.json", *args)


def test_from_the_image_release_there_is_only_a_sync(tmp_path):
    proc = plan(tmp_path, graph())
    assert proc.returncode == 0, proc.stderr
    got = json.loads(proc.stdout)
    assert (got["start"], got["image"], got["digest"], got["hops"]) == (IMAGE, IMAGE, DIGEST, [])
    # v2.8.2 is newer: the nodes would have a hop ahead
    served = json.loads((tmp_path / "sync.json").read_text())
    assert [r["version"] for r in served["releases"]] == [START, IMAGE]
    assert [p["version"] for p in served["clusterPatches"]] == [PATCH]
    assert not (tmp_path / "hop.json").exists()


def test_from_an_older_release_the_hop_comes_first(tmp_path):
    proc = plan(tmp_path, graph(), "--from", START)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["hops"] == [IMAGE]
    hop = json.loads((tmp_path / "hop.json").read_text())
    assert [r["version"] for r in hop["releases"]] == [START, IMAGE] and hop["clusterPatches"] == []


def test_a_prerelease_can_be_rehearsed(tmp_path):
    # it is not published as the Latest, and is synced by its name
    proc = plan(tmp_path, graph(version="v2.8.1-rc.1"), "--from", START, patch="v2.8.1-rc.1")
    assert proc.returncode == 0, proc.stderr
    got = json.loads(proc.stdout)
    assert (got["version"], got["image"], got["hops"]) == ("v2.8.1-rc.1", IMAGE, [IMAGE])


@pytest.mark.parametrize("change,args,text", [
    ({"blocked": True}, [], "v2.8.1 is blocked"),
    ({"manifest": "http://example.invalid/x"}, [], "no https URL"),
    ({"manifestSha256": "abc"}, [], "not a sha256"),
    ({"imageRelease": "v2.8.3"}, [], "invalid"),
    ({"imageRelease": START}, [], "must be v2.8.0, the newest release before it"),
    ({}, ["--from", "v2.8.2"], "not older than v2.8.0"),
    ({}, ["--from", PATCH], "not older than v2.8.0"),
    ({}, ["--from", "nonsense"], "nonsense"),
    ({}, ["--from", "v2.6.0"], "no path"),
])
def test_a_plan_the_lab_cannot_test_is_refused(tmp_path, change, args, text):
    proc = plan(tmp_path, graph(**change), *args)
    assert proc.returncode == 1 and proc.stdout == "" and text in proc.stderr
    assert "Traceback" not in proc.stderr


def test_a_release_is_no_cluster_patch(tmp_path):
    proc = plan(tmp_path, graph(), patch=IMAGE)
    assert proc.returncode == 1 and "not a cluster patch of the graph (clusterPatches: v2.8.1)" in proc.stderr


@pytest.mark.parametrize("data,text", [
    (MANIFEST, ""), (MANIFEST + b"#", "the manifest has"), (yaml.safe_dump(OLD).encode(), "the manifest has")])
def test_the_manifest_is_the_one_the_graph_names(tmp_path, data, text):
    assert plan(tmp_path, graph()).returncode == 0
    (tmp_path / "m.yaml").write_bytes(data)
    proc = tool("manifest", tmp_path / "m.yaml", tmp_path / "sync.json", PATCH)
    assert (proc.returncode == 0) is (not text) and text in proc.stderr


def test_the_manifest_of_a_rehearsal_is_accepted(tmp_path):
    rc = "v2.8.1-rc.1"
    data = yaml.safe_dump(manifest(rc)).encode()
    assert plan(tmp_path, graph(version=rc, manifestSha256=hashlib.sha256(data).hexdigest()),
                patch=rc).returncode == 0
    for text, code in ((data, 0), (data + b"#", 1)):
        (tmp_path / "m.yaml").write_bytes(text)
        proc = tool("manifest", tmp_path / "m.yaml", tmp_path / "sync.json", rc)
        assert proc.returncode == code, proc.stderr


def test_a_manifest_of_another_release_is_refused(tmp_path):
    data = yaml.safe_dump(OLD).encode()
    assert plan(tmp_path, graph(manifestSha256=hashlib.sha256(data).hexdigest())).returncode == 0
    (tmp_path / "m.yaml").write_bytes(data)
    proc = tool("manifest", tmp_path / "m.yaml", tmp_path / "sync.json", PATCH)
    assert proc.returncode == 1 and "the manifest is not the ReleaseManifest of v2.8.1" in proc.stderr


@pytest.mark.parametrize("case,code", list(CODES.items()))
def test_the_exit_codes_of_the_real_tool(case, code):
    assert TOOL[case]["run"]["rc"] == code, TOOL[case]["run"]["log"]


def test_the_real_tool_syncs_a_prerelease_that_is_named(tmp_path):
    said = TOOL.ask("done", str(tmp_path / "root"), "v2.8.1-rc.1")
    assert said["run"]["rc"] == 0 and said["state.json"]["clusterSync"]["mode"] == "run"
    assert said["plan.txt"].rstrip().endswith("; the cluster runs v2.8.1-rc.1")


def test_the_real_tool_sees_a_wrong_sha256_only_when_it_syncs():
    # so the fault cannot end red before a hop (docs/lab-tests.md)
    assert "v2.8.0 -> v2.8.1  [cluster patch]" in TOOL["sha"]["plan.txt"]
    assert "not applied" in "".join(TOOL["sha"]["run"]["log"]) and TOOL["sha"]["state.json"] is None


@pytest.mark.parametrize("said,code", [("done", 0), ("hold", 12), ("interrupted", 10), ("before", 13)])
def test_the_state_of_a_sync(said, code):
    assert tool("sync-state", PATCH, stdin=json.dumps(TOOL[said]["state.json"])).returncode == code


# ---------------------------------------------------------------------------
# The scenario
# ---------------------------------------------------------------------------
OPERATOR = cluster.OPERATOR.replace("v2.7.7", IMAGE).replace(
    '"v2.7.5" if broken("other-release") else "v2.7.6"',
    '"v2.7.8" if broken("other-release") or broken("older") and not broken("hopped") else "v2.8.0"').replace(
    # on the image release the newest that is available is the cluster patch
    '"release": "%s", "nodes"' % IMAGE, '"summary": {"blocks": int(broken("osd-down"))}, '
    '"release": "v2.8.0" if broken("older") and not broken("hopped") or '
    'broken("no-check") else "v2.8.1", "nodes"')
assert 'broken("no-check")' in OPERATOR
OPERATOR = OPERATOR.replace('currentRelease="%s", message=""' % IMAGE,
                            'currentRelease="v2.8.1" if broken("synced") else "v2.8.0", message=""')
assert 'if broken("synced") else "v2.8.0", message' in OPERATOR
for _what, _file in (("releasemanifest", '"synced.json" if broken("synced") else "image.json"'),
                     ("clusterconfig", '"config.json"'), ("events", '"events.json"'),
                     ("pods", '"pods.json" if broken("synced") else "pods-before.json"')):
    OPERATOR = OPERATOR.replace("answer = None\n", 'answer = None\nif "get %s" in args:\n'
                                "    print(open(os.path.join(C, %s)).read()); sys.exit()\n" % (_what, _file), 1)

# With targetRelease PATCH the operator says the next of $C/operator-says at each
# look, and the last one stays: the words are k4all-operator v0.8.0's
# (internal/clusterupgrade/clusterstep.go). What the sync node's agent has done by
# then is the real tool's state.
OPERATOR = OPERATOR.replace("answer = None\n", r'''answer = None
if broken("synced"):
    status.update(currentRelease="v2.8.1", nodeRelease="v2.8.0")
if cu["spec"].get("paused") and "get clusterupgrade" in args:
    status.update(phase="Paused", observedGeneration=cu["metadata"]["generation"])
    json.dump(cu, open(path, "w"))
    print(json.dumps(cu)); sys.exit()
if cu["spec"].get("targetRelease") == "v2.8.1" and "get clusterupgrade" in args:
    said = open(C + "/operator-says").read().split()
    if len(said) > 1:
        open(C + "/operator-says", "w").write(" ".join(said[1:]))
    waits = {"held": ("CephNotHealthy", "held by the cluster: CephNotHealthy rook-ceph/rook-ceph: HEALTH_WARN: OSD_DOWN"),
             "blocked": ("ClusterStepWaiting", "waiting for the upgrade that w runs on its own (DOWNLOAD)")}
    message = {"asked": "b has not started the sync of the cluster patch: waiting: cluster patch v2.8.1 waits",
               "silent": "waiting for b to start the sync of the cluster patch; asked 3 minutes ago "
                         "(emptying spec.targetRelease takes the request back)",
               "sha": "b has not started the sync of the cluster patch: waiting: cluster patch v2.8.1 waits: the "
                      "manifest has the sha256 x, the upgrade graph says y: not applied; asked 3 minutes ago "
                      "(emptying spec.targetRelease takes the request back)",
               "syncing": "b syncs the cluster patch (SYNC)"}.get(said[0], waits.get(said[0], ("", ""))[1])
    status.update(observedGeneration=cu["metadata"]["generation"] - (said[0] == "unseen"), phase="Progressing",
                  currentRelease="v2.8.0", message="v2.8.1: " + message, nodes=[{"name": "b", "phase": "Upgrading"}],
                  conditions=[{"type": "Blocked", "status": str(said[0] in waits), "message": "v2.8.1: " + message,
                               "reason": waits.get(said[0], ["Progressing"])[0]}])
    if said[0] in ("asked", "syncing", "done") and not broken("no-check") and not status.get("seen"):
        status["seen"] = True
        status["readiness"] = {"checkedAt": "2026-12-24T02:01:00Z", "release": "v2.8.1", "hops": 0, "summary": {}}
    if said[0] in ("hold", "lost"):
        status.update(phase="Failed", message="b: HOLD: cluster patch v2.8.1: components failed after the sync: traefik")
    if said[0] in ("done", "liar"):
        status.update(phase="Succeeded", currentRelease="v2.8.1", message="")
    state = {"syncing": "agent interrupted", "done": "agent done", "hold": "agent hold", "sha": "agent sha"}.get(said[0])
    if state:
        json.dump(json.load(open(C + "/tool.json"))[state]["state.json"], open(C + "/state.json", "w"))
    if said[0] == "done":
        open(C + "/synced", "w")
    json.dump(cu, open(path, "w"))
    print(json.dumps(cu)); sys.exit()
''', 1)

# In mode auto each look at state.json finds what the next of $C/timer-says left.
TIMER = r"""
if grep -qs "mode: auto" "$C/config-$SSH_HOST" && [[ "$*" = *state.json* ]]; then
    read -r now next <"$C/timer-says"
    [ -z "$next" ] || echo "$next" >"$C/timer-says"
    [ "$now" = none ] || jq -e --arg case "auto $now" '.[$case]["state.json"]' "$C/tool.json" >"$C/state.json"
    [ "$now" != done ] || touch "$C/synced"
fi
case "$*" in
*"systemctl show k4all-upgrade.timer"*)
    [ ! -e "$C/no-timer" ] || { echo ActiveState=inactive; exit; }
    echo ActiveState=active
    echo "LastTriggerUSec=@$([ -e "$C/timer-old" ] && echo 1798077540 || echo 1798078200)"
    exit ;;
esac
"""

SSH = TIMER + r"""
case "$*" in
*"k4all-upgrade run"*) echo "ssh $SSH_HOST $*" >>"$C/calls"; exec "$C/tool" ;;
*state.json*)
    [ ! -e "$C/no-state" ] || exit 255
    cat "$C/state.json" 2>/dev/null || echo null
    [ ! -e "$C/state.next" ] || { mv "$C/state.next" "$C/state.json"; touch "$C/synced"; }
    exit ;;
*boot_id*) [ ! -e "$C/no-boot-$SSH_HOST" ] || exit 255; [ ! -e "$C/empty-boot-$SSH_HOST" ] || exit 0
    # before the hop each node has its own: the looks at the old image tell the nodes by it
    if [ -e "$C/older" ] && [ ! -e "$C/hopped" ]; then echo "boot-0-${SSH_HOST##*.}"; else echo %s; fi; exit ;;
*"bootc status"*) cat "$C/facts-$SSH_HOST/bootc-before.json"; exit ;;
*"date -u"*) echo %d; exit ;;
esac
""" % (BOOT, SINCE)

# Each run answers as the next of $C/answers does; the last one stays.
RUN = r"""#!/usr/bin/env python3
import hashlib, json, os, sys
C = os.environ["C"]
answers = open(C + "/answers").read().split()
name = answers[0]
if len(answers) > 1:
    open(C + "/answers", "w").write(" ".join(answers[1:]))
tool = json.load(open(C + "/tool.json"))
served = json.load(open(os.environ["CLUSTER_DIR"] + "/graph/www/upgrade-graph.json"))
if served["clusterPatches"][0]["manifestSha256"] != hashlib.sha256(open(C + "/manifest", "rb").read()).hexdigest():
    name = "sha"
state = tool.get(name, {}).get("state.json")
if state:
    json.dump(state, open(C + "/state.json", "w"))
if name == "done":
    open(C + "/synced", "w")
if name == "interrupted":
    json.dump(tool["done"]["state.json"], open(C + "/state.next", "w"))
    sys.exit(255)
if name == "lost":
    sys.exit(255)
if name == "liar":
    sys.exit(0)
for line in tool[name]["run"]["log"]:
    print("[k4all-upgrade] " + line)
sys.exit(tool[name]["run"]["rc"])
"""

COLLECT = r"""
mkdir -p "$1"; cp "$C/facts-$SSH_HOST"/* "$1/"
[ ! -e "$C/config-$SSH_HOST" ] || cp "$C/config-$SSH_HOST" "$1/upgrade-config.yaml"
[ -e "$C/no-read-$SSH_HOST" ] || echo "$SSH_HOST - - [x] \"GET /upgrade-graph.json HTTP/1.1\" 200 -" \
    >>"$CLUSTER_DIR/graph/server.log"
"""
CURL = r"""#!/bin/bash
case "${@: -1}" in https://*) ;; *) exec /usr/bin/curl "$@" ;; esac
# Only the manifest is fetched into a file. Anything else is no call of this world.
url=${@: -1}
while [ $# -gt 0 ] && [ "$1" != -o ]; do shift; done
[ $# -gt 1 ] || { echo "the stand-in for curl does not know $url" >&2; exit 22; }
cp "$C/manifest" "$2"
"""


@pytest.fixture
def world(lab):
    def script(path, text):
        path.write_text(text)
        path.chmod(0o755)
    script(lab / "operator", OPERATOR)
    script(lab / "tool", RUN)
    script(lab / "bin" / "curl", CURL)
    script(lab / "tests" / "vm" / "vm-ssh.sh", "#!/bin/bash\n" + SSH + cluster.FAKES["vm/vm-ssh.sh"])
    script(lab / "tests" / "vm" / "collect.sh", "#!/bin/bash\n" + COLLECT)
    after = ("boot-before-sync.txt", "boot-after-sync.txt", "sync-start.txt", "bootc-before.json")
    for ip in (CONTROL, WORKER1, WORKER2):
        facts = node_facts(ip == CONTROL)
        write(lab / ("facts-" + ip), {k: v for k, v in facts.items()
                                     if k not in after or k == "bootc-before.json"})
    write(lab, {"graph.json": graph(), "image.json": live(OLD), "synced.json": live(NEW),
                "config.json": {"spec": {"networking": {"cni": {"type": "calico"}}}},
                "pods.json": pods(), "pods-before.json": pods("v1.21.3"),
                "events.json": events((60, "Pulled", "Pod", "c")), "answers": "done", "operator-says": "unseen asked syncing done", "timer-says": "none none interrupted done",
                "tool.json": {case: TOOL[case] for case in [*CODES, "interrupted"] + [
                    "%s %s" % (way, case) for way in ("agent", "auto")
                    for case in ("done", "hold", "wait", "sha", "interrupted")] + ["blocked", "auto blocked"]}})
    (lab / "manifest").write_bytes(MANIFEST)
    return lab


def sync(world, start="", **env):
    if start == START:
        (world / "older").touch()
    return cluster.scenario(world, "sync", PATCH, "lab-2node", START=start, **env)


def runs(world):
    return [c for c in cluster.calls(world, "ssh") if "k4all-upgrade run" in c]


def test_an_unknown_call_of_curl_ends_at_once(world):
    proc = subprocess.run([world / "bin" / "curl", "-fsSL", "https://api.github.com/x"], capture_output=True,
                          text=True, check=False, timeout=30, env=dict(os.environ, C=str(world)))
    assert proc.returncode == 22 and "does not know https://api.github.com/x" in proc.stderr


def test_a_cluster_is_synced_on_its_image_release(world):
    proc = sync(world)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert sorted(cluster.calls(world, "fetch")) == ["bootstrap v2.8.0", "worker v2.8.0"]
    assert runs(world) == ["%s sudo k4all-upgrade run --yes --to v2.8.1" % CONTROL]
    assert not [c for c in cluster.calls(world, "ssh") if "targetRelease" in c]
    got = cluster.result(world)
    assert (got["scenario"], got["version"], got["start"], got["image"], got["digest"], got["hop"],
            got["passed"], got["failures"]) == ("sync", PATCH, IMAGE, IMAGE, DIGEST, None, True, [])
    assert got["manifest_sha256"] == hashlib.sha256(MANIFEST).hexdigest()
    assert isinstance(got["sync_seconds"], int)
    names = {(c["node"], c["name"]) for c in got["checks"]}
    assert {("cluster", n) for n in ("start", "sync", "readiness-after", "evidence", "cluster-release",
                                     "nodes", "pdb", "component", "components", "conditions", "no-drain", "operator-release", "images")} <= names
    for node in ("control", "worker1"):
        assert {(node, n) for n in ("boots", "no-reboot", "image", "release", "sync-status", "manifest", "avc", "systemd",
                                    "pods", "graph", "evidence")} <= names
    # a reader can check each of them again
    out = world / "out"
    assert "exit 0" in (out / "evidence" / "cluster" / "run.txt").read_text()
    for name in ("sync-graph.json", "k4all-release.yaml", "evidence/control/boot-before-sync.txt",
                 "evidence/control/boot-after-sync.txt", "evidence/worker1/sync-start.txt",
                 "evidence/worker1/bootc-before.json", "evidence/cluster/releasemanifest-before.json",
                 "evidence/cluster/pods-before.json", "evidence/cluster/events.json"):
        assert (out / name).stat().st_size, name
    assert cluster.alive(world) == []


def test_from_an_older_release_the_cluster_hops_with_its_checks_and_then_syncs(world):
    proc = sync(world, START)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert sorted(cluster.calls(world, "fetch")) == ["bootstrap v2.7.8", "worker v2.7.8"]
    order = [c for c in cluster.calls(world, "ssh") if "targetRelease" in c or "k4all-upgrade run" in c]
    assert len(order) == 2 and "targetRelease" in order[0]
    assert (world / "jobs").read_text().splitlines() == [
        "hopped v2.8.0 v2.7.8 %s boot-0-%d" % (DIGEST, ip) for ip in (11, 21)]
    got = cluster.result(world)
    assert (got["start"], got["image"], got["passed"]) == (START, IMAGE, True)
    assert (got["hop"]["scenario"], got["hop"]["path"], got["hop"]["passed"]) == ("hop", [IMAGE], True)
    assert json.loads((world / "out" / "hop" / "result.json").read_text()) == got["hop"]
    # somebody looked at the new components on the old image, as in the scenario hop
    seen = {c["name"]: c["result"] for c in got["hop"]["checks"] if c["node"] == "cluster"}
    assert (seen["old-image"], seen["old-image-avc"]) == ("PASS", "PASS")


def test_a_component_that_does_not_run_on_the_old_image_makes_the_hop_before_a_sync_red(world):
    (world / ("fault-" + WORKER1)).touch()
    assert sync(world, START).returncode == 1
    got = cluster.result(world)
    assert len(runs(world)) == 1 and got["hop"]["passed"] is False
    [failure] = got["failures"]
    assert failure.startswith("hop: cluster: FAIL old-image ") and "worker1: nmstate" in failure


def test_a_red_check_of_the_hop_makes_the_run_red_and_the_sync_still_runs(world):
    (world / ("red-" + WORKER1)).touch()
    assert sync(world, START).returncode == 1
    got = cluster.result(world)
    assert len(runs(world)) == 1 and got["sync_seconds"] is not None and got["passed"] is False
    assert got["failures"] == ["hop: worker1: FAIL pods               x/y Pending"]


def test_after_a_hop_that_failed_nothing_is_synced(world):
    (world / "hold").touch()
    assert sync(world, START).returncode == 1
    got = cluster.result(world)
    assert runs(world) == [] and got["sync_seconds"] is None
    assert any("HOLD: no space" in line for line in got["failures"])


@pytest.mark.parametrize("answers,tries", [("wait done", 2), ("interrupted", 1), ("lost done", 2)])
def test_the_sync_is_waited_for_as_the_tool_reports_it(world, answers, tries):
    (world / "answers").write_text(answers)
    proc = sync(world)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(runs(world)) == tries


@pytest.mark.parametrize("answers,env,want", [
    ("hold", {}, "ended with 1: HOLD: components failed after the sync: traefik"),
    ("held_again", {}, "ended with 1: HOLD: components failed after the sync: traefik"),
    ("interrupted_again", {}, "ended with 2: .*has started on this node and has not ended"),
    ("liar", {}, "ended with 0, and its state says: no sync of v2.8.1"),
    ("wait", {"SYNC_TIMEOUT": "3"}, "not over after 3s: node worker-2 reports v2.7.8"),
])
def test_a_sync_that_goes_wrong_is_red_and_says_why(world, answers, env, want):
    (world / "answers").write_text(answers)
    assert sync(world, **env).returncode == 1
    got = cluster.result(world)
    assert any(re.search("cluster: FAIL sync .*" + want, line) for line in got["failures"]), got
    assert got["sync_seconds"] is None and cluster.alive(world) == []


def test_a_wrong_sha256_is_refused_by_the_tool_and_ends_red(world):
    assert sync(world, LAB_FAULT="wrong-sha256").returncode == 1
    got = cluster.result(world)
    [failure] = got["failures"]
    assert "refused: " in failure and "has the sha256" in failure and "not applied" in failure
    assert got["fault"] == "wrong-sha256" and got["manifest_sha256"] == 64 * "0" and len(runs(world)) == 1
    # the graph that it was given, and not the one that the nodes read
    assert got["graph_sha256"] == hashlib.sha256((world / "graph.json").read_bytes()).hexdigest()


def test_a_sync_whose_fault_broke_nothing_is_red(world):
    script = world / "tests" / "lab" / "lab-sync.sh"
    text = script.read_text()
    assert text.count('manifestSha256 = "0" * 64') == 1
    script.write_text(text.replace('manifestSha256 = "0" * 64', "manifestSha256 |= ."))
    proc = sync(world, LAB_FAULT="wrong-sha256")
    assert proc.returncode == 1, proc.stdout
    got = cluster.result(world)
    assert got["passed"] is False and got["sync_seconds"] is not None
    assert got["failures"] == ["the fault wrong-sha256 broke nothing: sync is not red"]


@pytest.mark.parametrize("broken,env,want", [
    ("other-release", {"START_TIMEOUT": "2"}, "cluster: FAIL can-start .*b runs v2.7.8, not v2.8.0"),
    ("no-boot-" + WORKER1, {}, "cluster: FAIL start .*worker1: its boot"),
    ("empty-boot-" + WORKER1, {}, "cluster: FAIL start .*worker1: its boot"),
    ("synced", {}, "cluster: FAIL can-start .*the cluster synced before the scenario asked"),
    ("blocker", {}, "cluster: FAIL readiness-after .*PDBNeverAllows"),
    ("no-read-" + WORKER1, {}, "worker1: FAIL graph "),
])
def test_what_else_goes_wrong_is_named(world, broken, env, want):
    (world / broken).touch()
    assert sync(world, **env).returncode == 1
    got = cluster.result(world)
    assert any(re.search(want, line) for line in got["failures"]), got
    # without the facts from before, or with another's sync, nothing is synced
    assert len(runs(world)) == ("FAIL start" not in want and "can-start" not in want)


def test_a_node_that_rebooted_is_named(world):
    path = world / ("facts-" + WORKER1) / "avc.txt"
    path.write_text(path.read_text() + "## boot 1 %s audit-lines=3\n" % (32 * "f"))
    assert sync(world).returncode == 1
    [failure] = cluster.result(world)["failures"]
    assert re.search("^worker1: FAIL boots .*1 boot since", failure)


def test_checks_that_break_off_are_red(world):
    (world / ("facts-" + WORKER1) / "nodes.json").write_text('{"items": [{}]}')
    assert sync(world).returncode == 1
    assert any("worker1: FAIL checks" in line for line in cluster.result(world)["failures"])


def test_nothing_is_installed_for_a_plan_that_cannot_be(world):
    write(world, {"graph.json": graph(blocked=True)})
    proc = sync(world)
    assert proc.returncode != 0 and "blocked" in proc.stderr and cluster.calls(world, "install") == []


# ---------------------------------------------------------------------------
# The workflow and the report
# ---------------------------------------------------------------------------
def test_the_scenario_ends_before_github_ends_the_job():
    with open(os.path.join(LAB, "lab-sync.sh"), encoding="utf-8") as fh:
        limits = dict(re.findall(r"\b([A-Z_]+_TIMEOUT):-(\d+)", fh.read()))
    job = yaml.safe_load(workflow.WORKFLOWS["lab.yaml"])["jobs"]["scenario"]
    # every step but the logs is cut at SCENARIO_TIMEOUT
    assert (int(limits["SCENARIO_TIMEOUT"]) + int(limits["LOGS_TIMEOUT"])) / 60 + 30 <= job["timeout-minutes"]


def test_no_step_starts_after_the_scenario_s_time(world):
    assert sync(world, SCENARIO_TIMEOUT="0").returncode == 1
    assert cluster.calls(world, "install") == []
    assert any("no time left" in line for line in cluster.result(world)["failures"])


RAW = "https://raw.githubusercontent.com/x/y/test/upgrade-graph.json"


def graph_step(tmp_path, version=PATCH, start="", doc=None, fault="none", asked=None, via="command", scenario="sync"):
    [step] = [s for s in yaml.safe_load(workflow.WORKFLOWS["lab.yaml"])["jobs"]["release"]["steps"]
              if s.get("id") == "graph"]
    for path in ("bootc", ".github"):
        (tmp_path / path).symlink_to(os.path.join(REPO, path))
    write(tmp_path / "web", {"graph": doc or graph(), "manifest": MANIFEST.decode()})
    workflow.script(tmp_path / "curl", 'url="${@: -1}"\nwhile [ $# -gt 1 ] && [ "$1" != -o ]; do shift; done\n'
                    'case "$url" in %s) cp web/graph "$2" ;; %s) cp web/manifest "$2" ;; *) exit 22 ;; esac\n'
                    % (RAW, MANIFEST_URL))
    proc = subprocess.run(
        ["bash", "-c", step["run"]], cwd=tmp_path, capture_output=True, text=True, check=False, timeout=HANG,
        env=dict(os.environ, PATH="%s:%s" % (tmp_path, os.environ["PATH"]), SCENARIO=scenario,
                 SIZE="lab-3node", WORKLOADS="ceph-vm", CNI="calico", VERSION=version, VERSION_ASKED=version if asked is None else asked, START=start,
                 GRAPH_URL=RAW, FAULT=fault, LAB_VIA=via, RELEASES="https://none.invalid", IMAGE="i",
                 RUNNER_TEMP=str(tmp_path / "temp"), GITHUB_OUTPUT=str(tmp_path / "output")))
    output = tmp_path / "output"
    return proc, output.read_text().split() if output.exists() else []


@pytest.mark.parametrize("start,want,fault", [("", IMAGE, "none"), (START, START, "wrong-sha256"),
                                              (IMAGE, IMAGE, "no-join")])
def test_the_workflow_finds_what_to_install(tmp_path, start, want, fault):
    proc, output = graph_step(tmp_path, start=start, fault=fault)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    given = hashlib.sha256((tmp_path / "graph" / "upgrade-graph.json").read_bytes()).hexdigest()
    assert output[:2] == ["version=" + PATCH, 'hops=[{"name":"sync","start":"%s"}]' % want]
    # as it is published, and the lab gets it as it is
    assert [json.loads(line.removeprefix("files=")) for line in output[2:]] == [
        {"graph": given, "given": given, "manifest": hashlib.sha256(MANIFEST).hexdigest()}]
    # whole: the lab plans again from it
    assert json.loads((tmp_path / "graph" / "upgrade-graph.json").read_text()) == graph()


@pytest.mark.parametrize("args", [
    {"version": IMAGE}, {"version": "nonsense"}, {"start": "v2.8.2"}, {"start": "nonsense"}, {"start": "both"},
    {"doc": graph(blocked=True)}, {"doc": graph(manifestSha256=64 * "a")}, {"asked": ""},
    {"fault": "stuck-pdb"}, {"fault": "failed-unit"},
])
def test_nonsense_is_refused_before_a_lab_is_used(tmp_path, args):
    proc, output = graph_step(tmp_path, **args)
    assert proc.returncode != 0 and output == [], proc.stdout


@pytest.mark.parametrize("scenario", ["smoke", "install", "hop"])
def test_only_a_sync_has_the_fault_of_the_manifest(tmp_path, scenario):
    proc, output, _ = workflow.graph_step(tmp_path, scenario=scenario, fault="wrong-sha256",
                                          assets={workflow.OWN: "v2.7.7"})
    assert proc.returncode != 0 and output == [] and "wrong-sha256" in proc.stdout


def test_a_fault_in_the_manifest_is_judged_as_one(tmp_path):
    # the lab then says another sha256 than the run gave it, on purpose
    write(tmp_path, {"result.json": {
        "scenario": "sync", "version": PATCH, "start": IMAGE, "fault": "wrong-sha256", "via": "command",
        "size": "lab-2node", "passed": False, "seconds": 1, "failures": ["x"], "workloads": "none",
        "graph_sha256": "1" * 64, "manifest_sha256": "0" * 64}, "jobs.json": {"jobs": [
            {"name": "sync", "conclusion": "failure", "runner_name": "x"}]}})
    args = ["lab", "--jobs", tmp_path / "jobs.json", "--scenario", "sync", "--job", "sync", "--result",
            tmp_path / "result.json", "--version", PATCH, "--start", IMAGE, "--image", "", "--size", "lab-2node",
            "--workloads", "none", "--files", json.dumps(dict.fromkeys(("graph", "given", "manifest"), "2" * 64))]
    proc = planner(*args, "--fault", "wrong-sha256")
    assert "## Lab test: failed" in proc.stdout and "Broken on purpose" in proc.stdout
    assert "## Lab test: error" in planner(*args, "--fault", "none").stdout


def report(tmp_path, start=START, via="command", **fields):
    return report_of(tmp_path, dict({
        "scenario": "sync", "version": PATCH, "start": START, "image": IMAGE, "fault": "none", "via": "command",
        "size": "lab-2node", "nodes": 2, "passed": True, "seconds": 6000, "failures": [],
        "download_seconds": 60, "install_seconds": 600, "sync_seconds": 300, "workloads": "none"}, **fields), start, via)


def report_of(tmp_path, result, start=START, via="command", workloads="none"):
    write(tmp_path, {"result.json": result, "jobs.json": {"jobs": [
        {"name": "sync", "conclusion": "success" if result["passed"] else "failure", "runner_name": "x"}]}})
    return planner("lab", "--jobs", tmp_path / "jobs.json", "--scenario", "sync", "--job", "sync", "--result",
                   tmp_path / "result.json", "--version", PATCH, "--start", start, "--image", "", "--fault", "none",
                   "--size", "lab-2node", "--workloads", workloads, "--via", via)


def test_the_report_says_what_was_synced(tmp_path):
    proc = report(tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert "v2.8.1 synced on image release v2.8.0 in 5 minutes" in proc.stdout
    proc = report(tmp_path, passed=False, failures=["x"], sync_seconds=None)
    assert proc.returncode == 1 and "The sync to v2.8.1 did not end" in proc.stdout


def test_the_report_of_a_sync_has_the_hop_before_it(tmp_path):
    hop = {"start": START, "path": [IMAGE], "hop_seconds": 1500, "checks": [
        {"node": "cluster", "name": "drain-blocked", "result": "PASS", "text": "12 s"},
        {"node": "cluster", "name": "ceph-rollout", "result": "WARN", "text": "osd-0 has Rook v1"},
        {"node": "cluster", "name": "ceph", "result": "PASS", "text": "HEALTH_OK"}]}
    proc = report(tmp_path, hop=hop)
    assert proc.returncode == 0, proc.stderr
    assert "First %s -> %s through the ClusterUpgrade in 25 minutes" % (START, IMAGE) in proc.stdout
    assert proc.stdout.count("- Drain blocked: 12 s\n") == 1
    assert "- In that hop, ceph-rollout: WARN osd-0 has Rook v1\n" in proc.stdout and "HEALTH_OK" not in proc.stdout
    assert "First" not in report(tmp_path, hop=None).stdout


def test_the_report_of_a_green_sync_names_what_it_did_not_compare(tmp_path):
    left = "cilium 1.20.5 -> 1.20.6: not installed on this cluster (Skipped), not compared"
    proc = report(tmp_path, checks=[
        {"node": "cluster", "name": "component", "result": "PASS", "text": "headlamp 0.46.0 -> 0.47.0: installed"},
        {"node": "cluster", "name": "component", "result": "WARN", "text": left}])
    assert proc.returncode == 0, proc.stderr
    assert "NOT TESTED: " + left in proc.stdout and "NOT TESTED: headlamp" not in proc.stdout
    assert "Compared: headlamp 0.46.0 -> 0.47.0: installed" in proc.stdout
    # nothing compared is said too, not only seen by who looks for it
    assert "NOT TESTED: the sync compared no component" in report(tmp_path, checks=[]).stdout


def test_the_tool_of_this_tree_still_says_what_the_scenario_reads():
    """The words that lab-cluster-sync.sh and lab-sync-checks.py look for."""
    with open(os.path.join(REPO, "bootc/overlay/usr/local/bin/k4all-upgrade"), encoding="utf-8") as fh:
        text = fh.read()
    for said in (" cannot be synced yet: ", ": not applied", " is on hold", " is being synced",
                 " waits: ", "; the cluster runs %s", 'step["patch"], "run"'):
        assert said in text, said


@pytest.mark.parametrize("fields", [{"start": IMAGE}, {"version": "v2.8.2"}, {"scenario": "hop"},
                                    {"size": "lab-3node"}, {"fault": "wrong-sha256"}])
def test_the_result_of_another_sync_is_no_answer(tmp_path, fields):
    proc = report(tmp_path, **fields)
    assert proc.returncode == 1 and "of another test" in proc.stdout
