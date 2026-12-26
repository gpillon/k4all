"""lab-upgrade-checks.py: what the lab's hop reads from the ClusterUpgrade, the
nodes and the PodDisruptionBudgets."""

import copy
import json
import os
import subprocess

import pytest

from conftest import REPO

TOOL = os.path.join(REPO, "bootc", "tests", "lab", "lab-upgrade-checks.py")
URL = "http://10.213.77.1:8099/upgrade-graph.json"
K = "k4all.magesgate.com/"


def node(name, kind):
    return {"metadata": {"name": name, "labels": {},
                         "annotations": {K + "release": "v2.7.7", K + "node-type": kind}},
            "spec": {}, "status": {"conditions": [{"type": "Ready", "status": "True"}]}}


def pdb(name, pods, needed, allowed):
    return {"metadata": {"namespace": "x", "name": name},
            "status": {"expectedPods": pods, "currentHealthy": pods, "desiredHealthy": needed,
                       "disruptionsAllowed": allowed}}


# The shapes of k4all-operator v0.7.4 (api/v1alpha1/clusterupgrade_types.go).
CLUSTER = {
    "clusterupgrade.json": {
        "metadata": {"name": "k4all", "generation": 3, "annotations": {}},
        "spec": {"targetRelease": "v2.7.7", "graphUrl": URL},
        "status": {
            "phase": "Succeeded", "currentRelease": "v2.7.7", "observedGeneration": 3,
            "graphUrl": URL, "availableReleases": [{"version": "v2.7.7"}],
            "conditions": [{"type": "GraphAvailable", "status": "True"},
                           {"type": "Blocked", "status": "False"}],
            "nodes": [{"name": "b", "phase": "Done", "release": "v2.7.7"},
                      {"name": "w", "phase": "Done", "release": "v2.7.7"}],
            "readiness": {"checkedAt": "2026-12-24T01:00:00Z", "release": "v2.7.7", "dryRun": True,
                          "summary": {"info": 2}, "message": "nothing will stop the upgrade",
                          "nodes": [{"name": "b", "summary": {}}, {"name": "w", "summary": {}}]}}},
    "nodes.json": {"items": [node("b", "bootstrap"), node("w", "worker")]},
    "pdbs.json": {"items": [pdb("fine", 2, 1, 1), pdb("no-pods", 0, 0, 0)]},
}
BLOCKER = {"severity": "Blocks", "kind": "PDBNeverAllows", "message": "allows no disruption",
           "object": {"kind": "PodDisruptionBudget", "namespace": "x", "name": "stuck"}}


def run(tmp_path, command, *args, change=lambda cu, nodes, pdbs: None):
    facts = copy.deepcopy(CLUSTER)
    change(facts["clusterupgrade.json"], facts["nodes.json"]["items"], facts["pdbs.json"]["items"])
    for name, doc in facts.items():
        (tmp_path / name).write_text(json.dumps(doc))
    proc = subprocess.run([TOOL, command, tmp_path, *args], capture_output=True, text=True,
                          check=False)
    assert proc.stderr == ""
    return proc.returncode, proc.stdout


def test_the_hop_starts_once_the_operator_offers_the_candidate(tmp_path):
    args = ("--target", "v2.7.7", "--graph-url", URL, "--nodes", "2", "--start", "v2.7.7")
    assert run(tmp_path, "can-start", *args) == (0, "")
    for change, want in (
            (lambda cu, *_: cu["status"].update(graphUrl="https://github.com/x"), "not read the graph"),
            (lambda cu, *_: cu["status"]["conditions"][0].update(status="False", message="refused"),
             "refused"),
            (lambda cu, *_: cu.pop("status"), "not read the graph"),
            (lambda cu, *_: cu["status"].update(availableReleases=[]), "not among"),
            (lambda _, nodes, __: nodes.pop(), "1 nodes of 2"),
            (lambda _, nodes, __: nodes[1]["metadata"]["annotations"].pop(K + "node-type"),
             "w has no node-type"),
            # else a hop from another release would pass as one from this
            (lambda _, nodes, __: nodes[1]["metadata"]["annotations"].update({K + "release": "v2.7.5"}),
             "w runs v2.7.5, not v2.7.7")):
        code, out = run(tmp_path, "can-start", *args, change=change)
        assert code == 10 and want in out


def test_a_report_without_blockers_passes(tmp_path):
    code, out = run(tmp_path, "readiness", "--when", "before", "--target", "v2.7.7",
                    "--nodes", "2", "--previous", "2026-12-24T00:30:00Z")
    assert code == 0 and out.startswith("PASS readiness-before ")


@pytest.mark.parametrize("change", [
    lambda cu, *_: cu["metadata"]["annotations"].update({K + "check-readiness": "now"}),
    lambda cu, *_: cu["status"].pop("readiness"),
    lambda cu, *_: cu["status"]["readiness"].update(checkedAt="2026-12-24T00:30:00Z"),
    lambda cu, *_: cu.clear(),
])
def test_an_old_or_missing_report_is_no_answer(tmp_path, change):
    code, _ = run(tmp_path, "readiness", "--when", "before", "--nodes", "2",
                  "--previous", "2026-12-24T00:30:00Z", change=change)
    assert code == 10


@pytest.mark.parametrize("change,want", [
    (lambda r: r["nodes"][1].update(findings=[BLOCKER]), "w: PDBNeverAllows x/stuck"),
    (lambda r: r.update(cluster=[dict(BLOCKER, kind="CephNotHealthy")]), "cluster: CephNotHealthy"),
    (lambda r: r.update(summary={"blocks": 2}), "2 blockers"),
    (lambda r: r.update(dryRun=False), "no eviction"),
    (lambda r: r.update(nodes=[]), "0 nodes of 2"),
    (lambda r: r["nodes"].pop(), "1 nodes of 2"),
    (lambda r: r.update(release="v2.7.8"), "is for v2.7.8"),
])
def test_a_report_with_a_blocker_or_half_a_report_fails(tmp_path, change, want):
    code, out = run(tmp_path, "readiness", "--when", "before", "--target", "v2.7.7",
                    "--nodes", "2", change=lambda cu, *_: change(cu["status"]["readiness"]))
    assert code == 1 and out.startswith("FAIL readiness-before ") and want in out


def test_the_state_of_the_hop(tmp_path):
    def state(**status):
        return run(tmp_path, "state", "--target", "v2.7.7",
                   change=lambda cu, *_: cu["status"].update(status))
    assert state()[0] == 0
    assert state(phase="Progressing", message="v2.7.7: draining w") == \
        (10, "Progressing: v2.7.7: draining w\n")
    # the status of before the target
    assert state(observedGeneration=2, phase="Failed")[0] == 10
    assert state(currentRelease="v2.7.6")[0] == 10
    assert state(phase="Failed", message="w: HOLD: x") == (12, "Failed: w: HOLD: x\n")
    code, out = state(phase="Progressing",
                      conditions=[{"type": "Blocked", "status": "True", "reason": "DrainBlocked"}],
                      nodes=[{"name": "w", "phase": "Pending", "blockers": [BLOCKER]}])
    assert code == 11 and "w: PDBNeverAllows x/stuck" in out
    # it goes on by itself
    assert state(phase="Progressing", conditions=[
        {"type": "Blocked", "status": "True", "reason": "Remediating"}])[0] == 10


def release_manifest(**components):
    """{name: (version, image, state)} as the operator has it."""
    return {"spec": {"components": {name: {"version": version, "image": image}
                                    for name, (version, image, _) in components.items()}},
            "status": {"components": {name: {"state": state} for name, (_, _, state) in components.items()}}}


OLD = release_manifest(headlamp=("v1", "", "Installed"), velero=("v1", "", "Skipped"), traefik=("v1", "", "Installed"),
                       ceph=("v1", "ceph:v20.2.5", "Installed"))
NEW = release_manifest(headlamp=("v2", "", "Installed"), velero=("v2", "", "Skipped"), traefik=("v1", "", "Installed"),
                       ceph=("v1", "ceph:v20.2.6", "Installed"), hubble=("v1", "", "Unmanaged"))
OLD_NAME, NEW_NAME = "releasemanifest-before.json", "releasemanifest.json"


def test_a_cluster_after_a_good_hop_passes(tmp_path):
    (tmp_path / OLD_NAME).write_text(json.dumps(OLD))
    (tmp_path / NEW_NAME).write_text(json.dumps(OLD))
    code, out = run(tmp_path, "cluster", "--target", "v2.7.7", "--nodes", "2")
    assert code == 0
    assert [row.split()[:2] for row in out.splitlines()] == [
        ["PASS", "cluster-upgrade"], ["PASS", "nodes"], ["PASS", "pdb"]]


def test_a_hop_says_which_new_component_this_cluster_does_not_have(tmp_path):
    # as a sync does: a green hop says nothing about them
    (tmp_path / OLD_NAME).write_text(json.dumps(OLD))
    (tmp_path / NEW_NAME).write_text(json.dumps(NEW))
    code, out = run(tmp_path, "cluster", "--target", "v2.7.7", "--nodes", "2")
    assert code == 0
    assert [" ".join(row.split()) for row in out.splitlines()[3:]] == [
        "PASS component ceph v1 -> v1: installed",
        "PASS component headlamp v1 -> v2: installed",
        "WARN component hubble none -> v1: not installed on this cluster (Unmanaged), not compared",
        "WARN component velero v1 -> v2: not installed on this cluster (Skipped), not compared"]


@pytest.mark.parametrize("name", [OLD_NAME, NEW_NAME])
@pytest.mark.parametrize("doc", [None, {}, {"spec": {"components": {}}}])
def test_a_hop_whose_changes_are_not_known_says_so(tmp_path, name, doc):
    for which, good in ((OLD_NAME, OLD), (NEW_NAME, NEW)):
        if (which, doc) != (name, None):
            (tmp_path / which).write_text(json.dumps(doc if which == name else good))
    code, out = run(tmp_path, "cluster", "--target", "v2.7.7", "--nodes", "2")
    assert code == 0
    assert [" ".join(row.split()) for row in out.splitlines()[3:]] == [
        "WARN component which components the release changes, and which of them this cluster has, could not be read"]


@pytest.mark.parametrize("change,check,want", [
    (lambda cu, *_: cu["status"].update(phase="Progressing"), "cluster-upgrade", "Progressing"),
    (lambda cu, *_: cu["status"]["nodes"][1].update(release="v2.7.6"), "cluster-upgrade", "w: Done"),
    (lambda cu, *_: cu["status"]["nodes"].pop(), "cluster-upgrade", "1 nodes of 2"),
    (lambda cu, *_: cu["status"].pop("nodes"), "cluster-upgrade", "0 nodes of 2"),
    (lambda cu, *_: cu["status"].update(remediations=[
        {"remediation": "pdb-scale-up", "target": {"name": "d"}, "phase": "Applied"}]),
     "cluster-upgrade", "pdb-scale-up on d"),
    (lambda _, nodes, __: nodes[1]["spec"].update(unschedulable=True), "nodes", "w: cordoned"),
    (lambda _, nodes, __: nodes[1]["status"]["conditions"][0].update(status="Unknown"), "nodes",
     "w: not Ready"),
    (lambda _, nodes, __: nodes[1]["metadata"]["labels"].update({K + "draining": "true"}), "nodes",
     "draining is still set"),
    (lambda _, nodes, __: nodes.pop(), "nodes", "1 nodes of 2"),
    (lambda _, __, pdbs: pdbs.append(pdb("stuck", 1, 1, 0)), "pdb", "x/stuck allows no disruption"),
])
def test_what_a_hop_must_not_leave(tmp_path, change, check, want):
    code, out = run(tmp_path, "cluster", "--target", "v2.7.7", "--nodes", "2", change=change)
    assert code == 1
    [failed] = [row for row in out.splitlines() if row.startswith("FAIL ")]
    assert failed.split()[1] == check and want in failed


def test_facts_that_could_not_be_read_fail(tmp_path):
    proc = subprocess.run([TOOL, "cluster", tmp_path, "--target", "v2.7.7", "--nodes", "2"],
                          capture_output=True, text=True, check=False)
    assert proc.returncode == 1 and proc.stdout.count("FAIL ") == 3
