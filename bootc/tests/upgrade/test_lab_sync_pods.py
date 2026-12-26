"""What a sync must not do to the pods and nodes of the lab's cluster, what the
operator says of it, and the images that nobody compared (lab-sync-checks.py),
offline: on facts as kubectl gives them."""

import copy
import re

import pytest

from test_lab_sync import (IMAGE, PATCH, START, TOOL, check_cluster, check_node, cluster_facts, clusterupgrade, edit,
                           events, node_facts, pods, put, report, results, without)


def lines(proc, name):
    return [row for row in proc.stdout.splitlines() if re.match(r"(PASS|WARN|FAIL) +%s " % name, row)]


def pod(name, image, uid="u", namespace="x", restarts=0, owner="ReplicaSet", phase="Running", init=()):
    return {"metadata": {"namespace": namespace, "name": name, "uid": uid, "ownerReferences": [{"kind": owner}]},
            "spec": {"nodeName": "b", "containers": [{"image": image}],
                     "initContainers": [{"image": i} for i in init]},
            "status": {"phase": phase, "containerStatuses": [
                {"ready": True, "image": image, "restartCount": restarts}]}}


def both(*added, before=None):
    """The same more pods before and after the sync, or others before."""
    def change(facts):
        facts["pods.json"]["items"] += copy.deepcopy(list(added))
        facts["pods-before.json"]["items"] += copy.deepcopy(list(added if before is None else before))
    return change


def judged(tmp_path, *changes):
    facts = cluster_facts()
    for change in changes:
        change(facts)
    return check_cluster(tmp_path, facts)


# ---------------------------------------------------------------------------
# no-drain
# ---------------------------------------------------------------------------
def test_what_was_replaced_is_counted_by_component(tmp_path):
    [said] = lines(judged(tmp_path), "no-drain")
    assert said.startswith("PASS") and "the events show no cordon and no eviction" in said
    assert "3 of 4 pods are the same, with the same restarts; replaced: cert-manager 1" in said


OPERATOR = "ghcr.io/gpillon/k4all-operator:v0.8.0"


def gone(status=None, reason=None):
    found = pod("p", "example.org/odd:1")
    found["status"].update(status or {})
    if reason:
        found["status"]["conditions"] = [{"type": "DisruptionTarget", "status": "True", "reason": reason}]
    return found


@pytest.mark.parametrize("change,text", [
    (put("events.json", events((5, "NodeNotSchedulable", "Node", "w"))), "NodeNotSchedulable of w"),
    (put("events.json", events((5, "Evicted", "Pod", "p"))), "Evicted of p"),
    # without a time nobody can say that it is the hop's
    (put("events.json", {"items": events((5, "Pulled", "Pod", "p"))["items"] + [
        {"reason": "NodeNotSchedulable", "involvedObject": {"name": "w"}, "message": "m"}]}), "NodeNotSchedulable of w"),
    (put("events.json", events((5, "TaintManagerEviction", "Pod", "p"))), "TaintManagerEviction of p"),
    # the kubelet leaves the pod that it evicted, the API marks the one that ends
    (both(gone(status={"phase": "Failed", "reason": "Evicted"}), before=[]), "x/p was evicted: Evicted"),
    (both(gone(reason="EvictionByEvictionAPI"), before=[gone()]), "x/p was evicted: EvictionByEvictionAPI"),
    (both(gone(reason="DeletionByTaintManager"), before=[gone()]), "x/p was evicted: DeletionByTaintManager"),
    (lambda facts: facts["nodes.json"]["items"][1].update(spec={"unschedulable": True}), "w is cordoned"),
])
def test_what_a_drain_would_leave_is_red(tmp_path, change, text):
    proc = judged(tmp_path, change)
    assert proc.returncode == 1 and results(proc)["no-drain"] == "FAIL", proc.stdout
    assert text in lines(proc, "no-drain")[0] and "pods are the same" in lines(proc, "no-drain")[0]


CALICO, ETCD = "quay.io/calico/node:v3.33.1", "registry.k8s.io/etcd:3.6.8-0"


@pytest.mark.parametrize("change,text", [
    (both(pod("t", "docker.io/traefik:v3.9.0", "new", "traefik"), before=[pod("t", "docker.io/traefik:v3.9.0", "old", "traefik")]),
     "traefik/t was replaced, and is of no component that is known here"),   # its namespace is not in this manifest
    (both(pod("calico-node", CALICO, "new"), before=[pod("calico-node", CALICO, "old")]),
     "calico, which the cluster patch does not change: x/calico-node was replaced"),
    (both(before=[pod("gone", OPERATOR)]), "k4all-operator, which the cluster patch does not change: x/gone was replaced"),
    (both(pod("s", OPERATOR, restarts=3), before=[pod("s", OPERATOR, restarts=1)]),
     "k4all-operator, which the cluster patch does not change: x/s restarted 2 times"),
    (both(pod("etcd-b", ETCD, restarts=1, owner="Node"), before=[pod("etcd-b", ETCD, owner="Node")]),
     "kubernetes, which the cluster patch does not change: x/etcd-b restarted 1 times"),
])
def test_a_pod_that_should_have_been_left_alone_is_told_and_is_no_drain(tmp_path, change, text):
    # a pod may restart by itself, and a new operator may roll what it runs: red
    # once clean lab runs have shown what is normal
    proc = judged(tmp_path, change)
    assert proc.returncode == 0, proc.stdout
    [said] = lines(proc, "no-drain")
    assert said.startswith("WARN") and text in said and re.search(r"3 of [45] pods are the same", said), said
    # a drain whose events were lost looks like this too: the line says so
    assert ("an eviction by the API leaves no event" in said) is ("was replaced" in text), said


def test_cilium_s_envoy_is_of_cilium(tmp_path):
    # its tag is a version of its own. The cluster patch of these facts moves Cilium.
    envoy = "quay.io/cilium/cilium-envoy:v1.39.6-1797429936-be3ad306"
    [said] = lines(judged(tmp_path, both(pod("cilium-envoy", envoy, "new"), before=[pod("cilium-envoy", envoy, "old")])),
                   "no-drain")
    assert said.startswith("PASS") and said.endswith("replaced: cert-manager 1, cilium 1"), said


# As in the lab run 51958997066: these components have no namespace in the manifest, and the
# image of hangar's node agent is only a shell.
@pytest.mark.parametrize("name, space, image", [
    ("snapshot-controller", "kube-system", "registry.k8s.io/sig-storage/snapshot-controller:v8.7.1"),
    ("hangar-node-agent", "hangar-system", "docker.io/library/busybox:1.37.0-musl"),
    ("hangar-guest-bridge", "hangar-system", "ghcr.io/kalik1/hangar-guest-bridge:0.3.1"),
])
def test_a_pod_with_the_name_of_a_component_is_of_it(tmp_path, name, space, image):
    def named(uid, restarts=0):
        made = pod(name + "-1", image, uid, space, restarts=restarts)
        made["metadata"]["labels"] = {"app.kubernetes.io/name": name}
        return made

    def known(facts):
        for manifest in ("releasemanifest.json", "releasemanifest-before.json"):
            facts[manifest] = copy.deepcopy(facts[manifest])
            facts[manifest]["spec"]["components"][name] = {"version": "v1"}
    [said] = lines(judged(tmp_path, known, both(named("u", 3), before=[named("u")])), "no-drain")
    assert "%s, which the cluster patch does not change: %s/%s-1 restarted 3 times" % (name, space, name) in said
    [said] = lines(judged(tmp_path, known, both(named("new"), before=[named("old")])), "no-drain")
    assert "%s, which the cluster patch does not change: %s/%s-1 was replaced" % (name, space, name) in said
    # one that the manifest does not have stays unknown
    [said] = lines(judged(tmp_path, both(named("new"), before=[named("old")])), "no-drain")
    assert "%s/%s-1 was replaced, and is of no component that is known here" % (space, name) in said


def test_the_image_says_more_than_the_name(tmp_path):
    made = [pod("p", CALICO, uid) for uid in ("new", "old")]
    for each in made:
        each["metadata"]["labels"] = {"app.kubernetes.io/name": "cert-manager"}
    [said] = lines(judged(tmp_path, both(made[0], before=[made[1]])), "no-drain")
    assert "calico, which the cluster patch does not change: x/p was replaced" in said


def test_the_namespace_says_more_than_the_name(tmp_path):
    made = [pod("p", "example.org/odd:1", uid, "traefik") for uid in ("new", "old")]
    for each in made:
        each["metadata"]["labels"] = {"app.kubernetes.io/name": "cert-manager"}
    [said] = lines(judged(tmp_path, namespaces(traefik={"namespace": "traefik"}), both(made[0], before=[made[1]])), "no-drain")
    assert "traefik, which the cluster patch does not change: traefik/p was replaced" in said


@pytest.mark.parametrize("change", [
    put("events.json", events((-5, "NodeNotSchedulable", "Node", "w"), (9, "Pulled", "Pod", "p"))),  # the hop's
    both(pod("job", OPERATOR, "new", owner="Job", phase="Succeeded"), before=[pod("job", OPERATOR, "old", owner="Job")]),
    both(pod("c2", "quay.io/jetstack/cert-manager-webhook:v1.22.0", restarts=1),
         before=[pod("c2", "quay.io/jetstack/cert-manager-webhook:v1.22.0")]),
    lambda facts: facts["pods.json"]["items"][0]["status"].update(
        conditions=[{"type": "DisruptionTarget", "status": "False", "reason": "EvictionByEvictionAPI"}]),
    # evicted before the sync, as after a hop
    both(gone(status={"phase": "Failed", "reason": "Evicted"})),
])
def test_what_is_no_drain_is_not_red(tmp_path, change):
    proc = judged(tmp_path, change)
    assert results(proc)["no-drain"] == "PASS", proc.stdout


def test_a_restart_of_a_pod_that_nobody_knows_is_told_and_not_red(tmp_path):
    # like the same pod replaced: nobody can say that the cluster patch does not change it
    proc = judged(tmp_path, both(pod("odd", "example.org/odd:1", restarts=1), before=[pod("odd", "example.org/odd:1")]))
    [said] = lines(proc, "no-drain")
    assert said.startswith("WARN") and "x/odd restarted 1 times, and is of no component that is known here" in said


def namespaces(**components):
    def change(facts):
        for name in ("releasemanifest.json", "releasemanifest-before.json"):
            facts[name] = copy.deepcopy(facts[name])
            for component, more in components.items():
                facts[name]["spec"]["components"][component.replace("_", "-")].update(more)
    return change


def test_a_pod_whose_image_is_not_known_is_its_namespace_s(tmp_path):
    moved = both(pod("t", "docker.io/traefik:v3.9.0", "new", "traefik"),
                 before=[pod("t", "docker.io/traefik:v3.9.0", "old", "traefik")])
    proc = judged(tmp_path, moved, namespaces(traefik={"namespace": "traefik"}))
    assert "traefik, which the cluster patch does not change: traefik/t was replaced" in lines(proc, "no-drain")[0]
    assert results(proc)["no-drain"] == "WARN"
    # beside a component that changed: Rook makes the pods of others too
    proc = judged(tmp_path, moved, namespaces(traefik={"namespace": "traefik"}, cert_manager={"namespace": "traefik"}))
    assert results(proc)["no-drain"] == "PASS", proc.stdout


def test_a_component_whose_values_change_may_replace_its_pods(tmp_path):
    def values(facts):
        facts["releasemanifest.json"] = copy.deepcopy(facts["releasemanifest.json"])
        facts["releasemanifest.json"]["spec"]["components"]["k4all-operator"]["values"] = {"x": 1}
    proc = judged(tmp_path, values, both(pod("s", OPERATOR, "new"), before=[pod("s", OPERATOR, "old")]))
    assert "k4all-operator 1" in lines(proc, "no-drain")[0] and results(proc)["no-drain"] == "PASS"


def operator(version):
    def change(facts):
        facts["releasemanifest.json"] = copy.deepcopy(facts["releasemanifest.json"])
        facts["releasemanifest.json"]["spec"]["components"]["k4all-operator"]["version"] = version
    return change


@pytest.mark.parametrize("new, told", [("v9.9.9", True), (None, False)])
def test_a_new_operator_can_have_replaced_what_keeps_its_version(tmp_path, new, told):
    """Its own manifests of a component can differ from those of the one before. It is told
    with the pod, and stays a WARN: nobody knows that it was the operator."""
    kept = [pod("t", "docker.io/traefik:v3.9.0", "old", "traefik"), pod("odd", "example.org/odd:1", "old"),
            pod("r", "docker.io/traefik:v3.9.0", "same", "traefik")]
    now = [pod("t", "docker.io/traefik:v3.9.0", "new", "traefik"), pod("odd", "example.org/odd:1", "new"),
           pod("r", "docker.io/traefik:v3.9.0", "same", "traefik", restarts=1)]
    proc = judged(tmp_path, both(*now, before=kept), namespaces(traefik={"namespace": "traefik"}),
                  *([operator(new)] if new else []))
    [said] = lines(proc, "no-drain")
    assert said.startswith("WARN") and "traefik/t was replaced" in said, said
    assert ("traefik/t was replaced (the new k4all-operator can have done it);" in said) is told, said
    # not a pod that no component has, and not a container that started again in its pod
    assert said.count("can have done it") == told and "x/odd was replaced, and is of no component" in said, said
    assert "traefik/r restarted 1 times;" in said, said


def test_events_that_are_gone_prove_nothing(tmp_path):
    # the API server keeps an event for an hour
    proc = judged(tmp_path, put("events.json", events((3700, "Pulled", "Pod", "p"))))
    assert results(proc)["no-drain"] == "WARN" and "an event lives one hour" in proc.stdout


@pytest.mark.parametrize("name", ["pods-before.json", "events.json", "clusterupgrade.json"])
def test_what_could_not_be_read_is_red(tmp_path, name):
    proc = judged(tmp_path, without(name))
    assert proc.returncode == 1 and results(proc)["evidence"] == "FAIL" and "FAIL" in \
        results(proc)["operator-release" if "upgrade" in name else "no-drain"]


# ---------------------------------------------------------------------------
# operator-release, images
# ---------------------------------------------------------------------------
def test_the_operator_names_the_cluster_patch_and_the_image_release(tmp_path):
    [said] = lines(judged(tmp_path), "operator-release")
    assert said.startswith("PASS") and "currentRelease v2.8.1, nodeRelease v2.8.0" in said


@pytest.mark.parametrize("current,node", [(IMAGE, IMAGE), (PATCH, PATCH), (PATCH, START), (None, IMAGE)])
def test_an_operator_that_says_another_release_is_red(tmp_path, current, node):
    proc = judged(tmp_path, put("clusterupgrade.json", clusterupgrade(current, node)))
    assert proc.returncode == 1 and results(proc)["operator-release"] == "FAIL"


def test_the_images_that_nobody_compared_are_named(tmp_path):
    more = both(pod("h", OPERATOR, init=["ghcr.io/x/plugin:0.7.1"]), pod("e", "registry.k8s.io/etcd:3.6.8-0@sha256:ab"))
    [said] = lines(judged(tmp_path, more), "images")
    assert said.startswith("WARN") and "docker.io/traefik:v3.9.0" in said and "ghcr.io/x/plugin:0.7.1" in said
    assert "registry.k8s.io/etcd:3.6.8-0" in said and "sha256" not in said and "calico" not in said
    assert "their tag is not the version of a component" in said


# ---------------------------------------------------------------------------
# The words
# ---------------------------------------------------------------------------
def test_the_release_of_a_node_is_not_taken_for_a_sync_that_did_not_happen(tmp_path):
    proc = check_node(tmp_path, node_facts())
    [said] = lines(proc, "release")
    assert said.startswith("PASS") and said.endswith(
        "the node runs the image of v2.8.0, the image release, as it should: a cluster patch changes no image")
    [said] = lines(proc, "upgrade-status")
    assert "last hop" not in said and "last entry of the history, a sync: {" in said


def test_a_hop_is_still_called_one(tmp_path):
    facts = node_facts(False)
    entry = {"from": START, "to": IMAGE, "result": "ok"}
    edit("status.json", lambda s: s.update(state={"phase": "DONE", "current": IMAGE, "history": [entry]}))(facts)
    assert "last hop {" in lines(check_node(tmp_path, facts, sync_node=False), "upgrade-status")[0]
    assert TOOL["done"]["status.json"]["state"]["history"][-1]["result"] == "synced"


def test_a_node_on_another_image_is_red_in_plain_words(tmp_path):
    facts = node_facts()
    edit("status.json", lambda s: s.update(version=START))(facts)
    [said] = lines(check_node(tmp_path, facts), "release")
    assert said.startswith("FAIL") and "the node runs v2.7.8, expected v2.8.0" in said


def test_the_report_names_the_pods_and_the_images(tmp_path):
    proc = report(tmp_path, checks=[
        {"node": "cluster", "name": "no-drain", "result": "PASS", "text": "3 of 4 pods are the same"},
        {"node": "cluster", "name": "images", "result": "WARN", "text": "not compared: docker.io/traefik:v3.9.0"}])
    assert "- No drain: PASS 3 of 4 pods are the same" in proc.stdout
    assert "NOT TESTED: images not compared: docker.io/traefik:v3.9.0" in proc.stdout


def test_a_pod_of_a_new_version_has_a_new_name():
    # the fixtures: else no test would see a replaced pod
    assert {p["metadata"]["uid"] for p in pods()["items"]} != {p["metadata"]["uid"] for p in pods("v1.21.3")["items"]}
