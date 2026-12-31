"""A hop of the lab that starts from a cluster patch (lab-hop.sh with START=v2.8.1): the
sync scenario first, by the way that a user takes, and then the hop, which counts from
what the sync left. Offline: the real scripts on the stand-ins of test_lab_sync.py, with an
operator that goes on from the synced cluster to the next release."""

import json
import os
import re
import subprocess

import pytest
import yaml

import test_lab_cilium as with_cilium
import test_lab_cluster as cluster
import test_lab_sync as base
import test_lab_sync_ceph as with_ceph
import test_lab_sync_via as via
import test_lab_workloads as workloads
from conftest import REPO
from test_lab_sync import BOOT, CONTROL, IMAGE, PATCH, WORKER1, WORKER2, lab, live, manifest, world, write  # noqa: F401

LAB = os.path.join(REPO, "bootc", "tests", "lab")
NEXT = "v2.8.2"         # the node patch after PATCH in base.graph()


def replaced(path, *changes):
    text = path.read_text()
    for old, new in changes:
        assert text.count(old) == 1, (old, text.count(old))
        text = text.replace(old, new)
    path.write_text(text)


def goes_on(world):  # noqa: F811
    """The operator of a cluster on PATCH hops to NEXT, and only when the graph has it."""
    write(world, {"hopped.json": live(manifest(NEXT, **{"cert-manager": "v1.22.0", "cilium": "1.20.6", "traefik": "42.5.0"}))})
    replaced(
        world / "operator",
        ('marks = {K + "release": ', 'marks = {K + "release": "%s" if broken("hopped") else ' % NEXT),
        ('status["availableReleases"] = [{"version": "%s"}]' % IMAGE, 'served = json.load(open(os.environ["CLUSTER_DIR"] '
         '+ "/graph/www/upgrade-graph.json"))\n    status["availableReleases"] = [{"version": r["version"]} for r in served["releases"]]'),
        ('if broken("synced"):\n    status.update(', 'if broken("synced") and not broken("hopped"):\n    status.update('),
        ('"release": "v2.8.0" if broken("older")',
         '"release": "%s" if cu["spec"].get("graphUrl", "").endswith(".json") else "v2.8.0" if broken("older")' % NEXT),
        # its word on the sync, which is over when it reads the hop's graph
        ('if cu["spec"].get("targetRelease") == "v2.8.1" and',
         'if cu["spec"].get("targetRelease") == "v2.8.1" and cu["spec"]["graphUrl"].endswith("?sync") and'),
        ('currentRelease="v2.8.1" if broken("synced") else "v2.8.0"', 'currentRelease="%s"' % NEXT),
        ('"phase": "Done", "release": "v2.8.0"', '"phase": "Done", "release": "%s"' % NEXT),
        ('"synced.json" if broken("synced")', '"hopped.json" if broken("hopped") else "synced.json" if broken("synced")'))
    looks = world / "looks"
    looks.write_text(looks.read_text().replace('{"imageTag": "v2.7.7" if new else "v2.7.6"}', '{"imageTag": "%s" if new else "%s"}' % (
        NEXT, PATCH)).replace("v2.7.7", NEXT).replace("v2.7.6", IMAGE))
    ssh = world / "tests" / "vm" / "vm-ssh.sh"
    if ssh.with_name("vm-ssh.real").exists():
        ssh = ssh.with_name("vm-ssh.real")
    # each node has a boot of its own, by which the looks at the old image know it
    replaced(ssh, ("else echo %s; fi; exit ;;" % BOOT,
                   'elif [ -e "$C/hopped" ]; then cat "$C/hopped"; else echo "%s${SSH_HOST##*.}"; fi; exit ;;' % BOOT[:-2]))
    for ip in (CONTROL, WORKER1, WORKER2):
        found = {name: value for name, value in via.facts("operator", ip == CONTROL).items()
                 if name in ("state.json", "status.json", "status.txt", "plan.txt")}
        found["avc.txt"] = "## boot 0 %s%s audit-lines=9\n" % (BOOT.replace("-", "")[:-2], ip[-2:])
        write(world / ("facts-" + ip), found)
    return world


def hop(world, size="lab-2node", start=PATCH, **env):  # noqa: F811
    return cluster.scenario(world, "hop", NEXT, size, START=start, **env)


def ceph_hop(world, console=None, **env):  # noqa: F811
    """With Ceph and a guest, which the sync leaves alone and the hop's drains move."""
    goes_on(with_ceph.ceph_world(world))
    # Rook and Ceph stay what the sync made of them
    after = with_ceph.with_rook(NEXT, "1.21.5", "v20.2.6", **{"cert-manager": "v1.22.0", "traefik": "42.5.0"})
    write(world, dict({"console": console} if console else {}, **{
        "vmims-hopped": workloads.in_the_hop(workloads.vmim()), "hopped.json": live(after),
        "rook": workloads.rook(), "rook-after": workloads.rook()}))
    ssh = world / "tests" / "vm" / "vm-ssh.sh"
    replaced(ssh, ('cat "$C/vmims"', 'cat "$C/vmims$([ ! -e "$C/hopped" ] || echo -hopped)"'))
    return hop(world, "lab-3node", **dict({
        "LAB_WORKLOADS": "ceph-vm", "SETUP_TIMEOUT": "20", "GUEST_TIMEOUT": "20", "READINESS_TIMEOUT": "20",
        "CEPH_TIMEOUT": "2", "ROLLOUT_TIMEOUT": "2", "KUBEVIRT_TIMEOUT": "2"}, **env))


def order(world, *words):  # noqa: F811
    """Which of WORDS each call has, in the order of the calls."""
    return [word for call in (world / "calls").read_text().splitlines() for word in words if word in call]


def test_the_cluster_is_synced_as_a_user_does_it_and_then_hops(world):  # noqa: F811
    proc = hop(goes_on(world))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    got = cluster.result(world)
    assert (got["scenario"], got["version"], got["start"], got["image"], got["path"], got["passed"], got["failures"]) == (
        "hop", NEXT, PATCH, IMAGE, [NEXT], True, [])
    # the image release is installed, and nobody touches a node for the sync
    assert sorted(cluster.calls(world, "fetch")) == ["bootstrap " + IMAGE, "worker " + IMAGE]
    assert base.runs(world) == []
    assert order(world, '"targetRelease": "%s"' % PATCH, '"targetRelease": "%s"' % NEXT) == [
        '"targetRelease": "%s"' % PATCH, '"targetRelease": "%s"' % NEXT]
    # the first step is a whole sync, with all its checks
    first = got["sync"]
    assert (first["scenario"], first["version"], first["image"], first["via"], first["passed"]) == (
        "sync", PATCH, IMAGE, "operator", True)
    assert isinstance(first["sync_seconds"], int) and isinstance(first["seconds"], int)
    assert first == json.loads((world / "out" / "sync" / "result.json").read_text())
    assert {"sync", "components", "no-drain"} <= {c["name"] for c in first["checks"]}
    # the node checks of the hop know the image that the nodes had
    assert {line.split()[2] for line in (world / "jobs").read_text().splitlines()} == {IMAGE}
    texts = {c["name"]: c["text"] for c in got["checks"] if c["node"] == "cluster"}
    assert texts["start"] == "2 nodes, each on %s, in a cluster on %s" % (IMAGE, PATCH)
    # what changes counts from the cluster patch: cert-manager had moved in the sync
    assert [c["text"] for c in got["checks"] if c["name"] == "component"] == ["traefik 42.4.3 -> 42.5.0: installed"]
    # and until the hop nobody could take the candidate for the cluster patch
    assert json.loads((world / "out" / "sync" / "sync-graph.json").read_text())["releases"][-1]["version"] == IMAGE
    assert cluster.alive(world) == []


def test_a_first_step_that_is_red_ends_the_run_and_is_no_word_about_the_candidate(world):  # noqa: F811
    (goes_on(world) / "operator-says").write_text("unseen asked hold")
    proc = hop(world)
    assert proc.returncode == 1
    got = cluster.result(world)
    assert (got["passed"], got["sync"]["passed"], got["hop_seconds"], got["checks"]) == (False, False, None, [])
    assert got["failures"] and all(text.startswith("the sync to %s, before the hop: " % PATCH) for text in got["failures"])
    assert any("traefik" in text for text in got["failures"])
    assert order(world, NEXT) == []
    # what there is to look at is the sync's
    assert (world / "out" / "sync" / "evidence" / "control").is_dir()
    assert cluster.alive(world) == []


def test_a_sync_that_leaves_no_result_is_red_too(world):  # noqa: F811
    (goes_on(world) / "bin" / "curl").write_text("#!/bin/bash\nexit 22\n")       # no manifest
    assert hop(world).returncode == 1
    got = cluster.result(world)
    assert got["sync"] == {"version": PATCH, "passed": False, "failures": ["it left no reason, see the job's log"]}
    assert cluster.calls(world, "install") == []


def test_a_cluster_that_lost_the_cluster_patch_does_not_hop(world):  # noqa: F811
    replaced(goes_on(world) / "operator", (
        '"hopped.json" if broken("hopped")',
        '"image.json" if cu["spec"].get("graphUrl", "").endswith(".json") else "hopped.json" if broken("hopped")'))
    assert hop(world, START_TIMEOUT="3").returncode == 1
    got = cluster.result(world)
    [failure] = got["failures"]
    assert "can-start" in failure and "the cluster has the manifest of %s, not of %s" % (IMAGE, PATCH) in failure
    assert order(world, '"targetRelease": "%s"' % NEXT) == [] and got["sync"]["passed"] is True


def test_ceph_and_the_guest_go_through_both_steps(world):  # noqa: F811
    proc = ceph_hop(world)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    got = cluster.result(world)
    assert (got["workloads"], got["sync"]["workloads"], got["passed"]) == ("ceph-vm", "ceph-vm", True)
    now, first = ({c["name"]: c["result"] for c in checks if c["node"] == "cluster"}
                  for checks in (got["checks"], got["sync"]["checks"]))
    assert {"ceph-rollout", "ceph", "kubevirt", "guest", "ceph-sync", "ceph-crash", "memory"} <= set(first)
    assert {name: now[name] for name in ("guest-before", "ceph-rollout", "ceph", "ceph-hop", "ceph-cordon", "ceph-crash", "kubevirt",
                                         "guest", "old-image", "old-image-avc", "memory")} == dict.fromkeys(
        ("guest-before", "ceph-rollout", "ceph", "ceph-hop", "ceph-cordon", "ceph-crash", "kubevirt", "guest", "old-image",
         "old-image-avc", "memory"), "PASS")
    assert got["migrations"] == [{"by": "drain", "seconds": 42}]
    # k4all sets both up once, and each step has samples of its own
    assert len([c for c in cluster.calls(world, "ssh") if "patch clusterconfig" in c]) == 1
    samples = [(world / "out" / part / "evidence" / "cluster" / "samples.jsonl").read_text().splitlines()
               for part in ("sync", "")]
    assert max(json.loads(row)["at"] for row in samples[0]) <= min(json.loads(row)["at"] for row in samples[1])
    # and a place of its own, where no late answer of the other one comes in
    assert len(list((world / "out.work").glob("answers.*"))) == 2
    assert cluster.alive(world) == []


def test_cilium_is_looked_at_in_each_of_the_two_steps(world):  # noqa: F811
    goes_on(with_cilium.recorded(world))
    proc = hop(world, LAB_CNI="cilium")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert [step for step in with_cilium.order(world) if step.startswith("cni")] == [
        "cni first", "cni before", "cni break", "cni after", "cni before", "cni after --hop"]
    got = cluster.result(world)
    assert (got["cni"], got["sync"]["cni"]) == ("cilium", "cilium")
    for checks in (got["checks"], got["sync"]["checks"]):
        assert ("cni", "PASS") in {(check["name"], check["result"]) for check in checks}


def test_the_scripts_ask_for_the_guest_since_the_step_began(world):  # noqa: F811
    # it stood still for 80 s ten minutes before, which no line of either step may count
    times = [*range(1500, 670, -10), *range(590, -10800, -10)]
    proc = ceph_hop(world, console=workloads.console(times=times))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    got = cluster.result(world)
    for checks in (got["checks"], got["sync"]["checks"]):
        rows = {c["name"]: c["result"] for c in checks}
        assert rows["guest"] == "PASS" and "guest-log" not in rows


@pytest.mark.parametrize("fault,fine", [("none", True), ("stuck-pdb", True), ("failed-unit", True),
                                        ("ceph-unhealthy", True), ("no-join", False), ("lost-vmi", False),
                                        ("old-image", False)])
def test_what_breaks_the_first_step_is_refused(fault, fine):
    proc = subprocess.run([os.path.join(LAB, "lab-inputs.sh"), "hop", "lab-3node", "ceph-vm", fault, "command", "calico", PATCH],
                          capture_output=True, text=True, check=False)
    assert (proc.returncode == 0) is fine
    assert fine or re.search(r"%s .*%s is a cluster patch" % (fault, PATCH), proc.stderr)


def test_a_fault_of_the_hop_breaks_the_hop(world):  # noqa: F811
    assert hop(goes_on(world), LAB_FAULT="stuck-pdb").returncode == 1       # the stand-in has no drain
    got = cluster.result(world)
    assert got["sync"]["passed"] is True and got["sync"]["fault"] == "none"
    assert got["failures"] == ["the fault stuck-pdb broke nothing: readiness-before is not red"]


# ---------------------------------------------------------------------------
# The workflow
# ---------------------------------------------------------------------------
def graph_step(tmp_path, **args):
    return base.graph_step(tmp_path, version=NEXT, scenario="hop", **args)


@pytest.mark.parametrize("start,hops", [
    ("both", [{"name": "hop-from-" + PATCH, "start": PATCH, "image": IMAGE}, {"name": "hop-from-" + IMAGE, "start": IMAGE}]),
    (PATCH, [{"name": "hop", "start": PATCH, "image": IMAGE}]), ("", [{"name": "hop", "start": IMAGE}])])
def test_the_workflow_gives_the_cluster_patch_a_hop_of_its_own(tmp_path, start, hops):
    proc, output = graph_step(tmp_path, start=start)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert json.loads(output[1].removeprefix("hops=")) == hops


@pytest.mark.parametrize("args,text", [
    ({"fault": "old-image"}, "is a cluster patch"), ({"doc": base.graph(manifestSha256=64 * "a")}, "manifestSha256"),
    ({"doc": base.graph(blocked=True), "start": PATCH}, "blocked"), ({"doc": base.graph(manifest="http://x.invalid/x")}, "https")])
def test_a_sync_that_no_lab_can_do_is_refused_before_a_lab_waits(tmp_path, args, text):
    proc, output = graph_step(tmp_path, **dict({"start": "both"}, **args))
    assert proc.returncode != 0 and output == [] and text in proc.stderr, proc.stderr


def test_the_isos_are_those_of_the_image_release(tmp_path):
    [step] = [step for step in workflow_steps() if step["name"] == "The release to install has the ISOs"]
    base.workflow.script(tmp_path / "gh", """echo "${@: -1}" >>asked
echo '{"assets": [{"name": "k4all-bootstrap-%s-x86_64.iso.zst"}, {"name": "k4all-worker-%s-x86_64.iso.zst"}]}'
""" % (IMAGE, IMAGE))
    hops = [{"name": "a", "start": PATCH, "image": IMAGE}, {"name": "b", "start": IMAGE}]
    subprocess.run(["bash", "-c", step["run"]], cwd=tmp_path, check=True, env=dict(
        os.environ, PATH="%s:%s" % (tmp_path, os.environ["PATH"]), HOPS=json.dumps(hops), VERSION=NEXT, OTHERS="worker",
        GITHUB_REPOSITORY="o/r"))
    assert (tmp_path / "asked").read_text().split() == [IMAGE]


def workflow_steps():
    return yaml.safe_load(base.workflow.WORKFLOWS["lab.yaml"])["jobs"]["release"]["steps"]


# ---------------------------------------------------------------------------
# The guest, which has the sync behind it
# ---------------------------------------------------------------------------
CHECKS = workloads.WORKLOADS
STOOD_STILL = workloads.console(times=[*range(900, 700, -10), *range(500, -1, -10)])       # 200 s, long before the hop


def ago(seconds):
    return workloads.at(seconds)


@pytest.mark.parametrize("since,level,text", [
    (None, "FAIL", "stood still"), (300, "PASS", "silent for 10 s at most"),
    # a silence that goes on into the hop is the hop's
    (600, "FAIL", "stood still")])
def test_a_silence_that_was_over_before_the_hop_is_not_the_hop_s(since, level, text):
    said = CHECKS.spoken(STOOD_STILL)
    before = [line for line in said if line["at"] <= CHECKS.when(ago(since or 300))]
    got = CHECKS.judge_guest(workloads.vmi(), CHECKS.newest(before), {"items": [workloads.vmi()]},
                             workloads.in_the_hop(workloads.vmim()), said, workloads.NOW, 3, since=since and ago(since))
    assert got[1] == level and text in got[2], got


def ended(item, seconds, **more):
    item["metadata"]["creationTimestamp"] = ago(seconds + 40)
    item["status"]["migrationState"] = dict(item["status"].get("migrationState") or {}, endTimestamp=ago(seconds), **more)
    return item


@pytest.mark.parametrize("moved,since,level,text", [
    # KubeVirt's update in the sync, and one that failed there
    ([(None, "Failed", 500), (None, "Succeeded", 450), ("b", "Succeeded", 60)], None, "WARN", "a migration failed"),
    ([(None, "Failed", 500), (None, "Succeeded", 450), ("b", "Succeeded", 60)], 300, "PASS", "a drain"),
    # none of the hop
    ([(None, "Succeeded", 450)], 300, "FAIL", "nothing has migrated the guest"),
    # five that KubeVirt keeps, and only the older ones are of the sync
    ([(None, "Succeeded", 500)] * 3 + [("b", "Succeeded", 60)] * 2, 300, "PASS", "a drain"),
    ([("b", "Succeeded", 60)] * 5, 300, "WARN", "an older one may be gone")])
def test_a_migration_that_was_over_before_the_hop_is_not_the_hop_s(moved, since, level, text):
    items = [ended(workloads.vmim(drained, phase=phase, uid=str(number)), seconds)
             for number, (drained, phase, seconds) in enumerate(moved)]
    said = CHECKS.spoken(workloads.console())
    got = CHECKS.judge_guest(workloads.vmi(), CHECKS.newest(said), {"items": [workloads.vmi()]}, {"items": items},
                             said, workloads.NOW, 3, since=since and ago(since))
    assert got[1] == level and text in got[2], got


def test_the_result_has_the_migrations_of_the_hop_only(world):  # noqa: F811
    goes_on(with_ceph.ceph_world(world))
    old = ended(workloads.vmim(None, uid="old"), 3600, startTimestamp=ago(3642))
    write(world / "out" / "evidence" / "cluster", {"vmims.json": {"items": [old, *workloads.in_the_hop(workloads.vmim())["items"]]}})
    state = write(world / "state", {"watched-since": ago(1800) + "\n"})
    subprocess.run([os.path.join(LAB, "lab-result.py"), world / "out", state, "--scenario", "hop", "--version", NEXT,
                    "--size", "lab-3node", "--exit-code", "0", "--seconds", "1", "--start", IMAGE, "--image", IMAGE,
                    "--graph", world / "graph.json"], check=True)
    got = cluster.result(world)
    assert [move["by"] for move in got["migrations"]] == ["drain"] and "sync" not in got and "image" not in got
