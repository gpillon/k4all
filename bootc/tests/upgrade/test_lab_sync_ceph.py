"""Ceph and a guest during the lab's sync of a cluster patch (LAB_WORKLOADS),
offline: the verdicts on facts as kubectl gives them, and the real scripts on the
stand-ins of test_lab_sync.py and test_lab_workloads.py. No lab has run this yet:
only what is surely wrong is red, and the limits are WARNs."""

import copy
import datetime
import hashlib
import json
import re

import pytest
import yaml

import test_lab_cluster as cluster
import test_lab_sync as base
import test_lab_workloads as hop
from test_lab_sync import (CONTROL, IMAGE, PATCH, START, WORKER1, WORKER2, lab, live, manifest,  # noqa: F401
                           runs, world, write)
from test_lab_workloads import (BOOT, LATER, NEVER, NOW, OTHER_BOOT, REBOOT, WORKLOADS, ceph, console, daemons,
                                fresh_console, look, osds, rollout, samples, steady, vmi, vmim)

CHANGED = {"rook-ceph": "1.21.5", "cert-manager": "v1.22.0"}


def with_rook(version, rook, image, **more):
    doc = manifest(version, **dict({"rook-ceph": rook}, **more))
    doc["spec"]["components"]["rook-ceph"].update(image="quay.io/ceph/ceph:" + image, namespace="rook-ceph")
    return doc


OLD = with_rook(IMAGE, "1.21.4", "v20.2.5")
NEW = with_rook(PATCH, "1.21.5", "v20.2.6", **{"cert-manager": "v1.22.0"})
SAME = with_rook(PATCH, "1.21.4", "v20.2.5", **{"cert-manager": "v1.22.0"})


# ---------------------------------------------------------------------------
# The guest
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("now,moved,said,code,level,want", [
    ([vmi()], [], console(), 0, "PASS", "never moved and never stopped; up for 310 s, wrote and read back 31 times"),
    ([vmi()], [vmim(None)], console(), 0, "PASS", "KubeVirt's update"),
    # nothing drains in a sync
    ([vmi()], [vmim()], console(), 0, "WARN", "a drain"),
    ([vmi()], [vmim("")], console(), 0, "WARN", "cause unknown"),
    ([vmi()], [vmim(None, phase="Failed")], console(), 0, "WARN", "a migration failed"),
    # nor does the operator drain one too early (k4all-operator #205)
    ([vmi()], [vmim(phase="Failed", uid="refused"), vmim(None)], console(), 0, "WARN", "a migration failed"),
    ([vmi()], [vmim(None)] * 4, console(), 0, "PASS", "KubeVirt's update"),
    ([vmi()], [vmim(None)] * 5, console(), 0, "WARN", "an older one may be gone"),
    ([vmi()], [vmim(None, phase="Running")], console(), LATER, "WARN", "has not ended"),
    # how long Ceph may hold a write in a sync is not known yet
    ([vmi()], [], console(times=[300, 290, 200, *range(190, -1, -10)]), 0, "WARN", "silent for 90 s"),
    # and these are red
    ([], [], "", NEVER, "FAIL", "lost: it has no VirtualMachineInstance"),
    ([vmi(phase="Succeeded")], [], "", NEVER, "FAIL", "it was shut down"),
    ([vmi(uid="u2")], [], console(OTHER_BOOT), NEVER, "FAIL", "started again"),
    ([vmi()], [], console() + console(OTHER_BOOT, times=[0]), NEVER, "FAIL", "has booted again"),
    ([vmi()], [], console(disk="failed", bad=1), NEVER, "FAIL", "did not read back"),
    ([vmi()], [], console(times=range(300, 45, -10)), LATER, "FAIL", "says nothing on its console"),
    ([vmi(phase="Paused")], [], console(), LATER, "FAIL", "the guest is Paused"),
], ids=steady)
def test_the_guest_of_a_sync_need_not_move_and_must_not_stop(now, moved, said, code, level, want):
    got = WORKLOADS.judge_guest(vmi(), WORKLOADS.newest(WORKLOADS.spoken(console())), {"items": now},
                                {"items": moved}, WORKLOADS.spoken(said), NOW, 3, sync=True, refused={"refused"})
    assert got[:2] == (code, level) and want in got[2], got
    assert BOOT not in got[2]


# ---------------------------------------------------------------------------
# Ceph during the sync
# ---------------------------------------------------------------------------
def judged(looks, changed=True):
    since = NOW - datetime.timedelta(seconds=10 * max(0, len(looks) - 1))
    return WORKLOADS.judge_ceph_sync(samples(looks), 3, since, NOW, changed)


ONE_AWAY = look("HEALTH_WARN", mons=2, MON_DOWN="1/3 mons down, quorum a,b")


@pytest.mark.parametrize("looks,changed,level,want", [
    # the limits of a hop, in which nodes go away: a sync that breaks one is red
    ([look(), look("HEALTH_WARN", mons=1, MON_DOWN="x"), look()], True, "FAIL", "1 of 3 mons in quorum"),
    ([look(), look("HEALTH_ERR", PG_DAMAGED="x"), look()], True, "FAIL", "HEALTH_ERR (PG_DAMAGED)"),
    ([look(), look("HEALTH_ERR", PG_DAMAGED="x"), look()], False, "FAIL", "HEALTH_ERR (PG_DAMAGED)"),
    ([], True, "FAIL", "nobody saw Ceph during the sync"),
    # and what no limit is known for is told
    ([look()] * 3, True, "PASS", "no warning"),
    ([look()] * 3, False, "PASS", "no warning"),
    ([look()] + [ONE_AWAY] * 4 + [look()], True, "PASS", "MON_DOWN 40 s"),
    # Rook moves on to the next one when the last is back
    (([ONE_AWAY] * 20 + [look()]) * 3, True, "PASS", "MON_DOWN"),
    ([look()] + [ONE_AWAY] * 32 + [look()], True, "WARN", "MON_DOWN for more than 300 s from"),
    ([look()] + [REBOOT] * 32 + [look()], True, "WARN", "OSD_DOWN for more than 300 s from"),
    # nothing touches Ceph then, and no node goes away
    ([look()] + [ONE_AWAY] * 2 + [look()], False, "WARN", "the cluster patch does not change Rook or Ceph, and: MON_DOWN"),
])
def test_what_ceph_does_in_a_sync(looks, changed, level, want):
    code, got, text = judged(looks, changed)
    assert (code, got) == (NEVER if level == "FAIL" else 0, level) and want in text, text
    assert ("(untested: no verdict); " in text) is (level == "WARN")


def test_how_long_cephfs_may_be_degraded_is_a_limit_of_the_hop_only():
    looks = [look()] + [look("HEALTH_WARN", FS_DEGRADED="x")] * 20 + [look()]
    code, level, text = judged(looks)
    assert (code, level) == (0, "PASS") and "FS_DEGRADED once, for 190 to 210 s from " in text, text
    assert "FS_DEGRADED for more than" not in text


def changed(**status):
    """A CephCluster that Rook is done with, but for STATUS. None: the field is not there."""
    found = hop.rolled("20.2.6-0")
    if "versions" in status:
        found["status"]["ceph"]["versions"] = status.pop("versions")
    found["status"] = {name: value for name, value in dict(found["status"], **status).items() if value is not None}
    return found


OF_20_2_5, OF_20_2_6 = ("ceph version %s (%s) tentacle (stable - RelWithDebInfo)" % one for one in (("20.2.5", "a"), ("20.2.6", "b")))
NOT_READ = "Ceph's count of its versions could not be read"


@pytest.mark.parametrize("rook,ceph_version,found,want", [
    ("v1.21.5", "20.2.6-0", changed(), ""),
    ("v1.21.5", "20.2.5-0", changed(), "osd-0 has Ceph 20.2.5-0"),
    ("v1.21.4", "20.2.6-0", changed(), "osd-0 has Rook v1.21.4"),
    ("v1.21.4", "20.2.5-0", changed(), "osd-0 has Ceph 20.2.5-0 and Rook v1.21.4"),
    ("v1.21.5", "20.2.6-0", changed(version={"version": "20.2.5-0"}), "the CephCluster says 20.2.5-0"),
    # what runs, and not only what the Deployments say
    ("v1.21.5", "20.2.6-0", changed(versions={"overall": {OF_20_2_5: 1, OF_20_2_6: 9}}), "Ceph counts 1 with 20.2.5, 9 with 20.2.6"),
    ("v1.21.5", "20.2.6-0", changed(versions={"overall": {OF_20_2_5: 10}}), "Ceph counts 10 with 20.2.5"),
    ("v1.21.5", "20.2.6-0", changed(versions={"overall": {OF_20_2_6: 9, OF_20_2_6.replace("(b)", "(c)"): 1}}),
     "Ceph counts 9 with 20.2.6, 1 with 20.2.6"),
    # Rook drops them when its own question to Ceph fails
    ("v1.21.5", "20.2.6-0", changed(versions=None), NOT_READ),
    ("v1.21.5", "20.2.6-0", changed(versions={"overall": {}}), NOT_READ),
    ("v1.21.5", "20.2.6-0", changed(phase=None), "the CephCluster says no phase"),
    ("v1.21.5", "20.2.6-0", changed(phase="Progressing", message="Configuring Ceph Mons"),
     "the CephCluster is Progressing: Configuring Ceph Mons"),
    # the CephCluster is new, and the phase is still the old one
    ("v1.21.5", "20.2.6-0", changed(observedGeneration=1), "Rook has not finished with the last change of the CephCluster"),
    ("v1.21.5", "20.2.6-0", changed(observedGeneration=None), "Rook has not finished with the last change of the CephCluster"),
    (None, None, changed(), "no daemon of Ceph could be read"),
])
def test_rook_is_done_with_every_daemon(rook, ceph_version, found, want):
    labels = {"ceph-version": ceph_version, "rook-version": rook} if rook else {}
    daemons = {"items": [{"metadata": {"name": "osd-0", "labels": labels}, "status": {"availableReplicas": 1}}]}
    behind, problems, _ = WORKLOADS.rollout_of_ceph(found, daemons, NEW)
    assert "; ".join(["%s %s" % item for item in behind.items()] + problems) == want


@pytest.mark.parametrize("wanted,there,want", [(2, 2, []), (2, 1, ["fewer than 2 mgr have a Deployment"]), (None, 1, [])])
def test_a_mgr_whose_deployment_is_gone_is_missed(wanted, there, want):
    daemons = {"items": [{"metadata": {"name": "mgr-%d" % i, "labels": {"app": "rook-ceph-mgr", "ceph-version": "20.2.6-0", "rook-version": "v1.21.5"}},
                          "status": {"availableReplicas": 1}} for i in range(there)]}
    found = dict(changed(), spec={"mgr": {"count": wanted}} if wanted else {})
    assert WORKLOADS.rollout_of_ceph(found, daemons, NEW)[:2] == ({}, want)


# ---------------------------------------------------------------------------
# The scenario
# ---------------------------------------------------------------------------
def rook_pods(rook, version, uid):
    return [{"metadata": {"namespace": "rook-ceph", "name": name, "uid": uid + name},
             "spec": {"nodeName": "b", "containers": [{"image": image}]},
             "status": {"phase": "Running", "podIP": "10.100.0.9", "containerStatuses": [{"ready": True, "image": image}]}}
            for name, image in (("operator", "docker.io/rook/ceph:v" + rook), ("osd-0", "quay.io/ceph/ceph:v" + version))]


def ceph_world(world, new=NEW):  # noqa: F811
    """The cluster of test_lab_sync.py with a third node, Rook and a guest."""
    data = yaml.safe_dump(new).encode()
    three = {"items": base.nodes()["items"] + [json.loads(json.dumps(base.nodes()["items"][0]).replace('"b"', '"x"'))]}
    moved = new is NEW
    after, before = base.pods(), base.pods("v1.21.3")
    before["items"] += rook_pods("1.21.4", "20.2.5", "old")
    after["items"] += rook_pods("1.21.5", "20.2.6", "new") if moved else rook_pods("1.21.4", "20.2.5", "old")
    write(world, {"graph.json": base.graph(manifestSha256=hashlib.sha256(data).hexdigest()),
                  "image.json": live(OLD), "synced.json": live(new), "pods.json": after, "pods-before.json": before})
    (world / "manifest").write_bytes(data)
    for ip in (CONTROL, WORKER1, WORKER2):
        write(world / ("facts-" + ip), {"nodes.json": three, "releasemanifest.json": live(new),
                                        "image-release.yaml": yaml.safe_dump(OLD), "pods.json": after})
    ssh = world / "tests" / "vm" / "vm-ssh.sh"
    ssh.rename(ssh.with_name("vm-ssh.real"))
    text = hop.SSH.replace('"$C/hopped"', '"$C/synced"').replace(
        '*"date -u"*)', '*"date -u +%s"*) exec "$(dirname "$0")/vm-ssh.real" "$@" ;;\n*"date -u"*)')
    # these are the sync's own
    text = "\n".join(row for row in text.splitlines() if not row.startswith(('*"get pods -A', '*"get nodes -o', '*"get releasemanifest', "*boot_id*btime")))
    start = text.index("*boot_id*)")
    ssh.write_text(text[:start] + text[text.index(";;", start) + 2:])
    ssh.chmod(0o755)
    operator = world / "operator"
    operator.write_text(operator.read_text().replace('names = ["b", "w"]', 'names = ["b", "w", "x"]'))
    (world / "bin" / "qemu-img").write_text('#!/bin/bash\necho "qemu-img $*" >>"$C/calls"\n')
    (world / "bin" / "qemu-img").chmod(0o755)
    write(world, {"ceph": hop.rolled("20.2.6-0" if moved else "20.2.5-0"),
                  "ceph-warn": ceph("HEALTH_WARN", ["OSD_DOWN"]), "osds": osds(),
                  "daemons": daemons("v1.21.5", "20.2.6-0") if moved else daemons(),
                  "vmis": {"items": [vmi()]}, "vmis-lost": {"items": []}, "vmims": {"items": []},
                  "kubevirt": rollout("v1.10.0"), "kubevirt-after": rollout("v1.10.0"), "cdi": rollout("v1.67.0", "CDI"),
                  "console": fresh_console(), "look": look(), "look-after": look()})
    return world


def ceph_sync(world, start="", **env):  # noqa: F811
    if start == START:
        (world / "older").touch()
    return cluster.scenario(world, "sync", PATCH, "lab-3node", START=start, **dict({
        "LAB_WORKLOADS": "ceph-vm", "SETUP_TIMEOUT": "20", "GUEST_TIMEOUT": "20", "READINESS_TIMEOUT": "20",
        "CEPH_TIMEOUT": "2", "ROLLOUT_TIMEOUT": "2", "KUBEVIRT_TIMEOUT": "2", "FAULT_SETTLE": "0"}, **env))


def said(world):  # noqa: F811
    return {c["name"]: c for c in cluster.result(world)["checks"] if c["node"] == "cluster"}


def test_a_sync_with_ceph_and_a_guest(world):  # noqa: F811
    proc = ceph_sync(ceph_world(world))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    got, checks = cluster.result(world), said(world)
    assert (got["workloads"], got["passed"], got["failures"]) == ("ceph-vm", True, [])
    assert {name: checks[name]["result"] for name in ("guest-before", "ceph-rollout", "ceph", "kubevirt", "guest",
                                                      "ceph-sync", "memory", "no-drain")} == dict.fromkeys(
        ("guest-before", "ceph-rollout", "ceph", "kubevirt", "guest", "ceph-sync", "memory", "no-drain"), "PASS")
    assert (checks["ceph-crash"]["result"], checks["ceph-crash"]["text"]) == ("PASS", "crashes of Ceph: none, on 3 nodes")
    assert checks["ceph-settled"]["result"] == "PASS"
    assert re.match(r"at most \d+ s after the lab saw the end of the sync every daemon", checks["ceph-settled"]["text"])
    assert "rook-ceph 2" in checks["no-drain"]["text"] and "never moved" in checks["guest"]["text"]
    assert len([c for c in cluster.calls(world, "qemu-img") if c.endswith("data.qcow2 30G")]) == 3
    assert (world / "out" / "evidence" / "cluster" / "samples.jsonl").stat().st_size
    assert cluster.alive(world) == [] and "guest-log" not in checks


def test_the_time_of_rook_counts_from_the_end_of_the_sync(world):  # noqa: F811
    script = ceph_world(world) / "tests" / "lab" / "lab-cluster-sync.sh"
    text, stamp = script.read_text(), 'date +%s >"$CLUSTER_DIR/ended"'
    assert text.count(stamp) == 1
    script.write_text(text.replace(stamp, 'echo $(($(date +%s) - 500)) >"$CLUSTER_DIR/ended"'))
    proc = ceph_sync(world)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    for name in ("ceph-rollout", "ceph-settled"):
        assert 500 <= int(re.search(r"at most (\d+) s after", said(world)[name]["text"]).group(1)) < 560


def test_a_sync_says_what_held_the_log_and_is_red_for_nothing_of_it(world):  # noqa: F811
    proc = ceph_sync(write(ceph_world(world), {"console": hop.held_console()}))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    checks = said(world)
    assert (checks["guest"]["result"], checks["guest-log"]["result"]) == ("PASS", "WARN")
    assert "nobody read" in checks["guest-log"]["text"]


def test_a_sync_that_nobody_watched_is_red(world):  # noqa: F811
    assert ceph_sync(hop.nobody_looks(ceph_world(world))).returncode == 1
    checks = said(world)
    assert checks["guest-before"]["result"] == "PASS"
    assert (checks["ceph-sync"]["result"], checks["ceph-sync"]["text"]) == ("FAIL", "nobody saw Ceph during the sync")


def test_a_sync_tells_a_crash_that_ceph_does_not_know_yet(world):  # noqa: F811
    hop.ceph_crashes(ceph_world(world))
    proc = ceph_sync(world)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    row = said(world)["ceph-crash"]
    assert row["result"] == "WARN" and "1 since the guest was ready: worker1 at 2099-12-24T01:20:03Z" in row["text"], row


def test_ceph_comes_after_the_hop_and_before_the_sync(world):  # noqa: F811
    proc = ceph_sync(ceph_world(world), START)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    order = [next(w for w in ("targetRelease", "patch clusterconfig", "k4all-upgrade run") if w in c)
             for c in cluster.calls(world, "ssh")
             if any(w in c for w in ("targetRelease", "patch clusterconfig", "k4all-upgrade run"))]
    assert order == ["targetRelease", "patch clusterconfig", "k4all-upgrade run"]


@pytest.mark.parametrize("broken,red,want", [
    ({"look-after": look("HEALTH_ERR", PG_DAMAGED="x")}, "ceph-sync", "HEALTH_ERR (PG_DAMAGED)"),
    ({"daemons": daemons("v1.21.5")}, "ceph-rollout", "Ceph 20.2.5-0"),
    ({"kubevirt-after": rollout(observed="v1.9.1", Progressing="True")}, None, "KubeVirt"),
    ({"vmis": {"items": [vmi(uid="u2")]}}, "guest", "started again"),
])
def test_only_a_lost_guest_or_a_ceph_that_is_sick_or_not_done_is_red(world, broken, red, want):  # noqa: F811
    ceph_world(world)
    if red == "guest":     # another guest than before, once the cluster patch is there
        write(world, {"vmis-lost": broken["vmis"]})
        ssh = world / "tests" / "vm" / "vm-ssh.sh"
        ssh.write_text(ssh.read_text().replace("if stays && ", "if "))
    else:
        write(world, broken)
    proc = ceph_sync(world)
    got = cluster.result(world)
    assert (proc.returncode == 1) is bool(red), got["failures"]
    assert ("daemons" in broken) is (said(world)["ceph-settled"]["result"] == "WARN")
    assert any(want in c["text"] and c["result"] == ("FAIL" if red else "WARN") for c in got["checks"]), got["checks"]
    assert [f.split()[2] for f in got["failures"]] == ([red] if red else [])


def test_a_ceph_that_is_not_healthy_at_the_end_is_red(world):  # noqa: F811
    ssh = ceph_world(world) / "tests" / "vm" / "vm-ssh.sh"
    ssh.write_text(ssh.read_text().replace('[ -e "$C/osd-down" ]', '[ -e "$C/synced" ]'))
    assert ceph_sync(world).returncode == 1
    failures = cluster.result(world)["failures"]
    assert any(f.startswith("cluster: FAIL ceph ") and "OSD_DOWN" in f for f in failures), failures
    settled = said(world)["ceph-settled"]
    assert settled["result"] == "WARN" and settled["text"].startswith("not seen in the "), settled


def test_a_cluster_patch_that_leaves_ceph_alone(world):  # noqa: F811
    write(ceph_world(world, SAME), {"look-after": ONE_AWAY})
    proc = ceph_sync(world)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert said(world)["ceph-sync"]["result"] == "WARN"
    assert "does not change Rook or Ceph" in said(world)["ceph-sync"]["text"]


def test_a_ceph_that_never_comes_up_ends_before_the_sync(world):  # noqa: F811
    write(ceph_world(world), {"ceph": copy.deepcopy(ceph("HEALTH_WARN", ["OSD_DOWN"]))})
    assert ceph_sync(world, SETUP_TIMEOUT="2").returncode == 1
    assert runs(world) == []
    assert any("Ceph or KubeVirt is not ready" in f for f in cluster.result(world)["failures"])


# ---------------------------------------------------------------------------
# A real blocker
# ---------------------------------------------------------------------------
FOUND = "the k4all-operator found 1 thing that stops the sync"


@pytest.mark.parametrize("via,start,want", [("command", "", FOUND), ("command", START, FOUND), ("timer", "", FOUND),
                                            ("operator", "", "CephNotHealthy: .*held by the cluster")])
def test_a_sick_ceph_holds_the_sync_whoever_asks(world, via, start, want):  # noqa: F811
    write(ceph_world(world), {"operator-says": "unseen held", "answers": "blocked", "timer-says": "none blocked\n"})
    proc = ceph_sync(world, start, LAB_VIA=via, LAB_FAULT="hold", HOLD_WATCH="3")
    assert proc.returncode == 1
    got, checks = cluster.result(world), said(world)
    [failure] = got["failures"]
    assert failure.startswith("cluster: FAIL sync ") and "held, as it must be" in failure, got["failures"]
    assert checks["held"]["result"] == "PASS" and re.search(want, checks["held"]["text"]), checks["held"]
    assert "still runs v2.8.0" in checks["held"]["text"]
    assert got["sync_seconds"] is None and got["fault"] == "hold"
    specs = [c for c in cluster.calls(world, "ssh") if "targetRelease" in c and PATCH in c]
    # the operator checks for the cluster patch and, when it is not the one asked, asks no node
    assert len(specs) == 1 and ("paused" in specs[0]) is (via != "operator")
    assert len(runs(world)) == (via == "command")


@pytest.mark.parametrize("via,says,want", [
    ("command", {"answers": "done"}, "k4all-upgrade run ended with 0"),
    ("command", {"answers": "wait"}, "for another reason: node worker-2"),
    ("operator", {"operator-says": "held syncing"}, "the sync started"),
    ("operator", {"operator-says": "blocked"}, "for another reason: ClusterStepWaiting"),
    ("timer", {"timer-says": "none interrupted\n"}, "the sync started"),
    ("timer", {"timer-says": "none\n"}, "nobody said that it is held"),
])
def test_a_sync_that_the_blocker_does_not_hold_is_red_by_another_name(world, via, says, want):  # noqa: F811
    write(ceph_world(world), says)
    assert ceph_sync(world, LAB_VIA=via, LAB_FAULT="hold", HOLD_WATCH="3", ASKED_TIMEOUT="5").returncode == 1
    failures = cluster.result(world)["failures"]
    assert any(f.startswith("cluster: FAIL held ") and want in f for f in failures), failures
    assert not any("held, as it must be" in f for f in failures)


@pytest.mark.parametrize("via", ["command", "operator", "timer"])
@pytest.mark.parametrize("now", [live(NEW), {}])
def test_a_sync_held_in_words_only_is_red(world, via, now):  # noqa: F811
    # whoever holds it says so, and the cluster has the cluster patch's manifest, or none to read
    write(ceph_world(world), {"operator-says": "unseen held", "answers": "blocked", "timer-says": "none blocked\n",
                              "later.json": now})
    ssh = world / "tests" / "vm" / "vm-ssh.sh"
    ssh.write_text(ssh.read_text().replace('touch "$C/osd-down"', 'touch "$C/osd-down"; cp "$C/later.json" "$C/image.json"'))
    assert ceph_sync(world, LAB_VIA=via, LAB_FAULT="hold", HOLD_WATCH="1").returncode == 1
    [failure, nothing] = cluster.result(world)["failures"]
    assert failure.startswith("cluster: FAIL held ") and "the cluster does not say that it runs v2.8.0" in failure
    assert nothing == "the fault hold proved nothing: there is no verdict of sync"


def test_without_the_operator_s_verdict_nothing_is_asked(world):  # noqa: F811
    # Ceph never warns: the lab broke nothing
    ssh = ceph_world(world) / "tests" / "vm" / "vm-ssh.sh"
    ssh.write_text(ssh.read_text().replace('touch "$C/osd-down"', "true"))
    assert ceph_sync(world, LAB_FAULT="hold", HEALTH_TIMEOUT="3").returncode == 1
    assert runs(world) == []
    [failure, _] = cluster.result(world)["failures"]
    assert "FAIL held" in failure and "Ceph is still HEALTH_OK" in failure


def test_an_old_warning_of_ceph_is_not_the_osd_that_stopped(world):  # noqa: F811
    # The operator lets a sync go with it: the lab must wait for OSD_DOWN itself.
    ssh = write(ceph_world(world), {"ceph": ceph("HEALTH_WARN", ["BLUESTORE_SLOW_OP_ALERT"])}) / "tests" / "vm" / "vm-ssh.sh"
    ssh.write_text(ssh.read_text().replace('touch "$C/osd-down"', "true"))
    assert ceph_sync(world, LAB_FAULT="hold", HEALTH_TIMEOUT="3").returncode == 1
    [failure, _] = cluster.result(world)["failures"]
    assert "FAIL held" in failure and "no OSD is down yet: HEALTH_WARN (BLUESTORE_SLOW_OP_ALERT)" in failure, failure
    assert runs(world) == [] and not [c for c in cluster.calls(world, "ssh") if "paused" in c]


def test_the_report_has_ceph_and_the_guest_of_a_sync(tmp_path):
    result = {"scenario": "sync", "version": PATCH, "start": START, "image": IMAGE, "fault": "none", "via": "command",
              "size": "lab-2node", "nodes": 3, "passed": True, "seconds": 60, "failures": [], "download_seconds": 60,
              "install_seconds": 600, "sync_seconds": 300, "workloads": "ceph-vm", "checks": [
                  {"node": "cluster", "name": "ceph-settled", "result": "PASS", "text": "at most 90 s after"},
                  {"node": "cluster", "name": "guest-log", "result": "WARN", "text": "late or silent for 63 s"},
                  {"node": "cluster", "name": "ceph-sync", "result": "WARN", "text": "SLOW_OPS at 17:37:37"}]}
    assert base.report_of(tmp_path, result).returncode == 1      # none was asked for
    proc = base.report_of(tmp_path, result, workloads="ceph-vm")
    assert proc.returncode == 0 and "ceph-sync: WARN SLOW_OPS at 17:37:37" in proc.stdout, proc.stdout
    assert "ceph-settled: PASS at most 90 s after" in proc.stdout
    assert "guest-log: WARN late or silent for 63 s" in proc.stdout
