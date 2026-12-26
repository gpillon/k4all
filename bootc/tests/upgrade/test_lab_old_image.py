"""The components of a new release on the nodes that still have the old image, during a
hop in the lab: what lab-old-image.sh writes down, and what lab-old-image-checks.py says
of it."""

import datetime
import importlib.machinery
import importlib.util
import json
import os
import re
import subprocess
import time

import pytest

from conftest import HANG, REPO, wait_until

LAB = os.path.join(REPO, "bootc", "tests", "lab")
TOOL = os.path.join(LAB, "lab-old-image-checks.py")
K = "k4all.magesgate.com/"
OLD, NEW = "v2.7.8", "v2.8.0"
SYNC = datetime.datetime(2026, 12, 26, 9, 50, 0, tzinfo=datetime.timezone.utc)
NAMES = {"b": "control", "w1": "worker1", "w2": "worker2"}
BOOT = {"b": -300, "w1": 600, "w2": 1400}       # when each node boots the new image
END = 1650


def module():
    loader = importlib.machinery.SourceFileLoader("lab_old_image_checks", TOOL)
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("lab_old_image_checks", loader))
    loader.exec_module(mod)
    return mod


OLD_IMAGE = module()


def at(second):
    return (SYNC + datetime.timedelta(seconds=second)).strftime("%Y-%m-%dT%H:%M:%SZ")


def when_(look):
    return (datetime.datetime.fromisoformat(look["at"].replace("Z", "+00:00")) - SYNC).total_seconds()


def boot_id(node, number):
    return "%s0000000-0000-4000-8000-00000000000%d" % ({"b": "a", "w1": "b", "w2": "c"}[node], number)


def node(name, now, boots):
    """It shuts down 90 s before the new boot, the API says so 40 s later, and it is Ready
    20 s after the boot. Its release changes when its hop is committed, 150 s after it."""
    boot = boots[name]
    return {"kind": "Node",
            "metadata": {"name": name, "annotations": {K + "release": NEW if now >= boot + 420 * (name == "b")
                                                       + 150 * (name != "b") else OLD}},
            "status": {"nodeInfo": {"bootID": boot_id(name, int(now >= boot))},
                       "conditions": [{"type": "Ready",
                                       "status": "Unknown" if boot - 50 <= now < boot + 20 else "True"}]}}


def pod(name, on, owner=None, rev="1", made=-4000, ready=None, now=0, space="kubevirt", image="", why=None,
        restarts=0, **meta):
    """Ready from second READY on, never with None."""
    is_ready = ready is not None and now >= ready
    kind, _, of = (owner or "").partition("/")
    return {"kind": "Pod",
            "metadata": dict({"name": name, "namespace": space, "uid": "uid-" + name, "creationTimestamp": at(made),
                              "labels": {"controller-revision-hash" if kind == "DaemonSet" else "pod-template-hash": rev},
                              "ownerReferences": [{"kind": kind, "name": of, "controller": True}] if owner else []}, **meta),
            "spec": {"nodeName": on, "containers": [{"name": "main", "image": image or "example.org/x:" + rev}]},
            "status": {"phase": "Running" if is_ready else "Pending",
                       "conditions": [{"type": "Ready", "status": str(is_ready),
                                       "lastTransitionTime": at(ready if is_ready else made)}],
                       "containerStatuses": [{"name": "main", "ready": is_ready, "restartCount": restarts,
                                              "state": {"running": {}} if is_ready else {
                                                  "waiting": why or {"reason": "ContainerCreating"}}}]}}


# When each node gets the new virt-handler, and when that is Ready.
HANDLERS = {"b": (30, 40), "w1": (60, 160), "w2": (170, 325)}


def handler(on, now, **more):
    made, ready = HANDLERS[on]
    new = now >= made
    values = dict(rev=("v1.10.0" if new else "v1.9.1"), made=made if new else -4000, ready=ready if new else -3900)
    values.update(more if new else {})
    return pod("virt-handler-%s-%s" % (on, values["rev"]), on, "DaemonSet/virt-handler", now=now,
               image="quay.io/kubevirt/virt-handler:" + values["rev"], **values)


def cluster(now, boots=BOOT):
    """What kubectl says of the cluster at second NOW after the sync; None: no answer."""
    if boots["b"] - 80 <= now < boots["b"] + 60:
        return None                 # the only API server reboots
    new = now >= 0
    parts = {"kubevirt": "v1.10.0" if new else "v1.9.1", "headlamp": "0.47" if new else "0.46"}
    changed = {"kubevirt": 45, "headlamp": 20}
    return {"kind": "List", "items": [node(name, now, boots) for name in boots] + [
        {"kind": "ReleaseManifest", "metadata": {"name": "k4all"},
         "spec": {"osImage": {"imageTag": NEW if new else OLD},
                  "components": {name: {"version": version, "namespace": name} for name, version in parts.items()}},
         "status": {"components": {name: {"state": "Installed", "lastTransitionTime": at(
             changed[name] if now >= changed[name] else -4000)} for name in parts}}}] + [
        handler(name, now) for name in boots] + [
        pod("nmstate-handler-" + name, name, "DaemonSet/nmstate-handler", now=now, ready=-3900, space="nmstate")
        for name in boots] + [
        pod("headlamp-%d" % new, "b", "ReplicaSet/headlamp-%d" % new, rev=str(int(new)), now=now, space="headlamp",
            made=15 if new else -4000, ready=18 if new else -3900),
        # neither is a component: the lab's own, and one that is done
        pod("web", "w2", "ReplicaSet/web-1", now=now, space="k4all-lab-cni"),
        pod("helm", "w2", "Job/helm", now=now, space="kubevirt")]}


def rows(change=None, start=-600, end=END, every=15, boots=BOOT):
    """The looks. CHANGE(now, doc) returns another answer, None for no answer, or False:
    nobody looked."""
    found = []
    for now in range(start, end, every):
        doc = cluster(now, boots)
        if change and doc:
            doc = change(now, doc)
        if doc is not False:
            found.append(OLD_IMAGE.row_of(doc, at(now)) if doc else {"at": at(now), "no": "no answer"})
    return found


def names(boots=BOOT):
    return {NAMES[host]: boot_id(host, 0) for host in boots}


def judge(looks, events=None, boots=BOOT):
    """{check: (level, text)}"""
    return {name: (level, text) for level, name, text in
            OLD_IMAGE.judge(json.loads(json.dumps(looks)), names(boots), events or {})}


def without(name):
    return lambda now, doc: dict(doc, items=[i for i in doc["items"] if not i["metadata"]["name"].startswith(name)])


def instead(on, **more):
    """The new virt-handler of the node ON is another one."""
    def change(now, doc):
        name = "virt-handler-%s-" % on
        return dict(doc, items=[handler(on, now, **more) if i["metadata"]["name"].startswith(name) else i
                                for i in doc["items"]])
    return change


# ---------------------------------------------------------------------------
# a good hop
# ---------------------------------------------------------------------------
def test_a_good_hop_passes_and_says_what_was_seen():
    level, text = judge(rows())["old-image"]
    assert level == "PASS", text
    # how long each node was in that state, and what took the longest
    assert "worker1 540 s" in text and "worker2 1335 s" in text and "control" not in text
    assert "virt-handler" in text and "155 s on worker2" in text
    assert "too short" not in text


def test_a_hop_with_two_nodes_passes():
    boots = {name: BOOT[name] for name in ("b", "w1")}
    level, text = judge(rows(boots=boots, end=850), boots=boots)["old-image"]
    assert level == "PASS" and "worker1 540 s" in text, text


def set_ready(item, is_ready, since, why=None):
    """Another state for a pod of kubectl's answer."""
    item["status"].update(phase="Running" if is_ready else "Pending", conditions=[
        {"type": "Ready", "status": str(is_ready), "lastTransitionTime": at(since)}])
    item["status"]["containerStatuses"][0].update(
        ready=is_ready, state={"running": {}} if is_ready else {"waiting": why or {"reason": "ContainerCreating"}})
    return item


def runs(item, now, spells, why=None):
    """A pod that was Ready in SPELLS, [(from, to)], and not in between."""
    start, end = max((one for one in spells if one[0] <= now), default=(None, None))
    if start is not None and now < end:
        return set_ready(item, True, start)
    return set_ready(item, False, max([one[1] for one in spells if one[1] <= now], default=-3900), why)


def named(doc, name):
    return [item for item in doc["items"] if item["metadata"]["name"].startswith(name)]


def next_hop(looks, seconds):
    """The same looks, so much later: from NEW to v2.9.0, and each node's next boot."""
    text = json.dumps(looks).replace(NEW, "v2.9.0").replace(OLD, NEW)
    text = re.sub(r'(0{11})(\d)"', lambda m: '%s%d"' % (m.group(1), int(m.group(2)) + 1), text)
    return json.loads(re.sub(r"\d{4}-\d\d-\d\dT[\d:]+Z", lambda m: at(
        (datetime.datetime.fromisoformat(m.group(0).replace("Z", "+00:00")) - SYNC).total_seconds() + seconds), text))


def test_a_hop_over_two_releases_has_the_state_twice():
    level, text = judge(rows() + next_hop(rows(start=END - 3000), 3000))["old-image"]
    assert level == "PASS", text
    assert "worker2 1335 s with v2.8.0 on v2.7.8" in text and "worker2 1335 s with v2.9.0 on v2.8.0" in text
    level, text = judge(rows() + next_hop(rows(instead("w2", ready=None), start=END - 3000), 3000))["old-image"]
    assert level == "FAIL" and "worker2: kubevirt" in text and "on v2.8.0 with v2.9.0" in text


# ---------------------------------------------------------------------------
# what does not start
# ---------------------------------------------------------------------------
ERROR = {"reason": "CreateContainerError", "message": "failed to resolve symlink \"/var/run/x\""}


def test_a_component_that_does_not_start_on_the_old_image_is_red_and_named_with_its_node():
    level, text = judge(rows(instead("w2", ready=None, why=ERROR)))["old-image"]
    assert level == "FAIL"
    assert text.startswith("worker2: kubevirt (virt-handler-w2-v1.10.0) was not Ready for ")
    assert "failed to resolve symlink" in text and "worker1" not in text.split(";")[0]


def test_an_error_that_the_reboot_ends_before_the_limit_is_red_too():
    # worker1 has nine minutes only: less than the limit, but no slow start either
    level, text = judge(rows(instead("w1", ready=None, why=ERROR)))["old-image"]
    assert level == "FAIL" and text.startswith("worker1: kubevirt (virt-handler-w1-v1.10.0)"), text


def test_a_pod_that_was_well_before_and_no_longer_is_red():
    # not a new pod: what is new around it broke it
    def change(now, doc):
        for item in doc["items"]:
            if item["metadata"]["name"] == "nmstate-handler-w2" and now >= 300:
                item["status"]["conditions"][0].update(status=str(now >= 1000), lastTransitionTime=at(
                    1000 if now >= 1000 else 300))
        return doc
    level, text = judge(rows(change))["old-image"]
    assert level == "FAIL" and "worker2: nmstate (nmstate-handler-w2) was not Ready for 700 s" in text


def test_the_times_that_a_pod_was_not_ready_add_up():
    def change(now, doc, until=900):
        for item in doc["items"]:
            if item["metadata"]["name"] == "nmstate-handler-w2" and now >= 100:
                turned = max(t for t in (100, 450, 550, until) if t <= now)
                item["status"]["conditions"][0].update(status=str(turned in (450, until)), lastTransitionTime=at(turned))
        return doc
    level, text = judge(rows(change))["old-image"]
    assert level == "FAIL" and "(nmstate-handler-w2) was not Ready for 700 s" in text, text
    assert judge(rows(lambda now, doc: change(now, doc, 700)))["old-image"][0] == "PASS"


def test_a_pod_that_was_ill_before_the_sync_has_its_time_from_the_sync_on():
    def change(now, doc, until=400):
        for item in doc["items"]:
            if item["metadata"]["name"] == "nmstate-handler-w2" and now < until:
                item["status"]["conditions"][0].update(status="False", lastTransitionTime=at(-900))
            elif item["metadata"]["name"] == "nmstate-handler-w2":
                item["status"]["conditions"][0].update(lastTransitionTime=at(until))
        return doc
    assert judge(rows(change))["old-image"][0] == "PASS"
    assert judge(rows(lambda now, doc: change(now, doc, 700)))["old-image"][0] == "FAIL"


@pytest.mark.parametrize("ready,level", [(170 + 590, "PASS"), (170 + 620, "FAIL")])
def test_a_slow_start_has_its_time_and_no_more(ready, level):
    found, text = judge(rows(instead("w2", ready=ready)))["old-image"]
    assert found == level and "%d s" % (ready - 170) in text, text


def lost_leases(now, doc, times=(43, 105, 158), on="w2"):
    """snapshot-controller of run 51889695703: while the first node pulled the new Ceph image
    etcd stood still, and the program lost its lease three times. After that it ran for good."""
    item = pod("snapshot-controller-x", on, "ReplicaSet/snapshot-controller-1", now=now, space="kube-system",
               ready=max([t + 1 for t in times if t <= now], default=-3900), restarts=2 + sum(t <= now for t in times))
    return dict(doc, items=doc["items"] + [item])


def test_restarts_of_a_healthy_cluster_are_told_and_not_red():
    level, text = judge(rows(lost_leases))["old-image"]
    assert level == "PASS", text
    assert re.search(r"worker2: \S+ \(snapshot-controller-x\) was started again 3 times on v2.7.8 with v2.8.0, "
                     r"and ran for the last 1176 s", text), text
    # what it did before the sync is not counted, and two are not worth a word
    level, text = judge(rows(lambda now, doc: lost_leases(now, doc, (43, 105))))["old-image"]
    assert level == "PASS" and "started again" not in text

    # nor that each container of one pod does it: topolvm-controller in run 51784554115
    def each(now, doc):
        doc = lost_leases(now, doc, (43, 105))
        [item] = named(doc, "snapshot-controller")
        [one] = item["status"]["containerStatuses"]
        item["status"]["containerStatuses"] = [dict(one, name="c%d" % n) for n in range(5)]
        return doc
    assert "started again" not in judge(rows(each))["old-image"][1]


def test_restarts_need_a_time_of_rest_after_them():
    # the last look at worker2 is at 1335
    assert judge(rows(lambda now, doc: lost_leases(now, doc, (1015, 1077, 1130))))["old-image"][0] == "PASS"
    level, text = judge(rows(lambda now, doc: lost_leases(now, doc, (1025, 1087, 1140))))["old-image"]
    assert level == "WARN", text
    assert "(snapshot-controller-x) was started again 3 times on v2.7.8 with v2.8.0, and ran for 194 s only after that" in text
    # two are no loop yet
    assert judge(rows(lambda now, doc: lost_leases(now, doc, (1087, 1140))))["old-image"][0] == "PASS"


def leaves(now, doc, until, times=(43, 105, 158)):
    """The drain takes snapshot-controller away from worker2 at second UNTIL."""
    if now < until:
        return lost_leases(now, doc, times)
    return dict(doc, items=doc["items"] + [pod("snapshot-controller-y", "b", "ReplicaSet/snapshot-controller-1", now=now,
                                               space="kube-system", made=until, ready=until + 5)])


def test_restarts_of_a_pod_that_the_drain_takes_away_soon_are_told_only():
    # in run 51969415562 the pods of Deployments left the first worker 89 s after the sync, and
    # its reboot came 10 minutes later. So nobody can ask for a time of rest there
    found = judge(rows(lambda now, doc: leaves(now, doc, 250)))
    assert found["old-image"][0] == "PASS", found
    assert "(Deployment snapshot-controller), which was started again 3 times on worker2" in found["old-image-unseen"][1]
    # the drain of the last worker comes late: who still does it then is no healthy program
    level, text = judge(rows(lambda now, doc: leaves(now, doc, 981, (700, 800, 900))))["old-image"]
    assert level == "WARN" and "worker2: kube-system (snapshot-controller-x) was started again 3 times" in text, text


def dies_after(life, on, seen=True):
    """nmstate-handler runs for LIFE seconds each time, on the nodes ON. What the kubelet waits
    is twice as long each time. SEEN: it tells that the pod was not Ready."""
    spells, start, wait = [], 60, 10
    while start < END:
        spells.append((start, start + life))
        start, wait = start + life + wait, min(2 * wait, 300)

    def change(now, doc):
        for item in [one for name in on for one in named(doc, "nmstate-handler-" + name) if 60 <= now < BOOT[name]]:
            if seen:
                runs(item, now, spells, {"reason": "CrashLoopBackOff"})
            item["status"]["containerStatuses"][0]["restartCount"] = sum(one[0] <= now for one in spells) - 1
        return doc
    return change


# topolvm-node has no readiness probe, and the kubelet ends it 130 to 190 s after its start when
# its health check never answers
@pytest.mark.parametrize("life", [30, 55, 70, 80, 100, 120, 130, 150, 170, 190])
def test_a_crash_loop_with_long_lives_is_no_pass(life):
    level, text = judge(rows(dies_after(life, ("w1", "w2"))))["old-image"]
    assert level != "PASS" and "worker2: nmstate (nmstate-handler-w2) was " in text, text
    assert "ran for the last" not in text


@pytest.mark.parametrize("life,level", [(30, "FAIL"), (70, "WARN"), (80, "WARN"), (100, "WARN"), (120, "WARN"),
                                        # fewer than three restarts in the nine minutes of worker1.
                                        # docs/lab-runner.md says so
                                        (150, "PASS"), (190, "PASS")])
def test_a_crash_loop_on_the_first_worker_only(life, level):
    found, text = judge(rows(dies_after(life, ("w1",))))["old-image"]
    assert found == level, text
    if level == "WARN":
        assert re.search(r"worker1: nmstate \(nmstate-handler-w1\) was started again \d times .*nobody knows", text), text


def test_a_crash_loop_that_another_node_does_not_have_is_no_pass():
    # a reboot after five minutes. The pod runs on worker2, and that explains no restarts here
    boots = dict(BOOT, w1=350)
    level, text = judge(rows(dies_after(40, ("w1",)), boots=boots), boots=boots)["old-image"]
    assert level == "WARN" and "(nmstate-handler-w1) was started again 3 times" in text and "s only after that" in text, text


def test_a_pod_that_is_gone_after_its_restarts_is_no_pass():
    # it was away for less than ERROR when the node went down
    def change(now, doc):
        for item in named(doc, "nmstate-handler-w2") if now < BOOT["w2"] else []:
            item["status"]["containerStatuses"][0]["restartCount"] = max(0, min(3, now // 50))
        return without("nmstate-handler-w2")(now, doc) if 1250 <= now < BOOT["w2"] else doc
    level, text = judge(rows(change))["old-image"]
    assert level == "WARN" and "was started again 3 times" in text and "was not Ready at its end" in text, text


def test_a_restart_counts_also_when_the_pod_stayed_ready():
    # the new container runs before the kubelet looks again
    level, text = judge(rows(dies_after(100, ("w2",), seen=False)))["old-image"]
    assert level == "WARN" and "(nmstate-handler-w2) was started again" in text, text


def test_the_restarts_of_the_old_pod_are_not_those_of_the_new_one():
    late = instead("w2", made=1200, ready=1290)

    def change(now, doc):
        if now >= 1200:
            return late(now, doc)
        old = handler("w2", 0)
        old["status"]["containerStatuses"][0]["restartCount"] = max(0, min(3, now // 100))
        return dict(doc, items=without("virt-handler-w2")(now, doc)["items"] + [old])
    level, text = judge(rows(change))["old-image"]
    assert level == "PASS" and "started again" not in text, text


# A container that ends after 3 s: what the kubelet waits is twice as long each time.
LOOP = [(60, 63), (73, 76), (96, 99), (139, 142), (222, 225), (385, 388), (688, 691), (991, 994), (1294, 1297)]


@pytest.mark.parametrize("on,name", [("w1", "worker1"), ("w2", "worker2")])
def test_a_crash_loop_is_red_also_when_it_is_ready_in_between(on, name):
    # without a readiness probe a container is Ready as soon as it runs
    def change(now, doc):
        for item in named(doc, "nmstate-handler-" + on):
            if 60 <= now < BOOT[on]:
                runs(item, now, LOOP, {"reason": "CrashLoopBackOff"})
        return doc
    # a look may meet it while it runs
    level, text = judge(rows(change, start=-599))["old-image"]
    assert level == "FAIL" and "%s: nmstate (nmstate-handler-%s) was not Ready for " % (name, on) in text, text
    assert "CrashLoopBackOff" in text


def made_again(on, first, every=100, why=None):
    """The virt-handler of ON is deleted and made again EVERY so many seconds until the reboot."""
    def change(now, doc):
        if not first <= now < BOOT[on]:
            return doc
        number = (now - first) // every
        doc = without("virt-handler-%s-" % on)(now, doc)
        doc["items"].append(pod("virt-handler-%s-%d" % (on, number), on, "DaemonSet/virt-handler", rev="v1.10.0", now=now,
                                image="quay.io/kubevirt/virt-handler:v1.10.0", made=first + number * every,
                                why=why or {"reason": "ContainerCreating"}))
        return doc
    return change


@pytest.mark.parametrize("on,first", [("w1", 60), ("w2", 170)])
def test_a_pod_that_is_made_again_and_again_is_one_that_does_not_run(on, first):
    # each of them had only 100 s, and on the other worker it runs
    level, text = judge(rows(made_again(on, first, why=ERROR)))["old-image"]
    assert level == "FAIL" and "%s: kubevirt (virt-handler-%s-" % (NAMES[on], on) in text and "resolve symlink" in text, text


def test_a_place_that_no_pod_error_explains_is_a_question_until_the_limit():
    # the same without an error: red on worker2, which had 20 minutes, and no PASS on worker1
    assert judge(rows(made_again("w2", 170)))["old-image"][0] == "FAIL"
    level, text = judge(rows(made_again("w1", 60)))["old-image"]
    assert level == "WARN" and "worker1: kubevirt (virt-handler-w1-4) was not Ready for " in text and "nobody knows" in text, text


@pytest.mark.parametrize("until,level", [(170 + 580, "PASS"), (170 + 660, "FAIL"), (1400, "FAIL")])
def test_a_pod_that_does_not_come_is_red_after_the_limit(until, level):
    # an admission rule refuses it, say: the old one is gone, and there is no pod to look at
    def change(now, doc):
        if not 170 <= now < until:
            return instead("w2", made=until, ready=until + 5)(now, doc) if until <= now < 1400 else doc
        return without("virt-handler-w2")(now, doc)
    found, text = judge(rows(change))["old-image"]
    assert found == level, text
    if level == "FAIL":
        assert "worker2: kubevirt (" in text and ("there is no pod" in text) is (until == 1400)


@pytest.mark.parametrize("pods,name", [
    ("virt-handler-w1", "kubevirt (DaemonSet virt-handler)"),               # the new one never comes
    ("nmstate-handler-w1", "nmstate (DaemonSet nmstate-handler)")])         # nothing about it is new
def test_a_node_without_the_pod_for_a_shorter_time_is_no_pass(pods, name):
    # worker1 has nine minutes only. It is on the other worker, but that explains no such time
    def change(now, doc):
        return without(pods)(now, doc) if 60 <= now < BOOT["w1"] else doc
    level, text = judge(rows(change))["old-image"]
    assert level == "WARN" and "worker1: %s was not Ready for " % name in text and "no pod" in text, text


@pytest.mark.parametrize("gone", ["w2", ""])
def test_a_pod_that_the_release_takes_away_is_not_missed(gone):
    # from one node, or the whole DaemonSet: it does not come back after the reboot either
    def change(now, doc):
        return without("nmstate-handler-" + gone)(now, doc) if now >= 30 else doc
    assert judge(rows(change))["old-image"][0] == "PASS"


def test_an_old_pod_that_does_not_end_keeps_the_new_one_away():
    def change(now, doc):
        if not 170 <= now < 1400:
            return doc
        doc = without("virt-handler-w2")(now, doc)
        doc["items"].append(pod("virt-handler-w2-v1.9.1", "w2", "DaemonSet/virt-handler", rev="v1.9.1", now=now, ready=-3900,
                                deletionTimestamp=at(500)))
        return doc
    level, text = judge(rows(change))["old-image"]
    assert level == "FAIL" and "(DaemonSet virt-handler) was not Ready for 1" in text and "there is no pod" in text


def test_an_old_pod_that_takes_long_to_end_is_not_a_new_one_that_does_not_start():
    def change(now, doc):
        if 0 <= now < 1300:
            doc["items"].append(pod("virt-api-old", "w2", "ReplicaSet/virt-api-old", rev="old", now=now,
                                    deletionTimestamp=at(30)))
        return doc
    level, text = judge(rows(change))["old-image"]
    assert level == "PASS" and "virt-api-old" not in text, text


def comes(**when_):
    """A DaemonSet that the release brings, with its pod from second WHEN_[node] on."""
    def change(now, doc):
        return dict(doc, items=doc["items"] + [
            pod("agent-" + name, name, "DaemonSet/agent", now=now, space="nmstate", made=made, ready=made + 10,
                image="example.org/agent") for name, made in when_.items() if now >= made])
    return change


AFTER = {name: BOOT[name] + 60 for name in ("w1", "w2")}


def test_a_daemonset_that_comes_only_with_the_new_image_is_no_pass(monkeypatch):
    # a new one, or one with another name: a user's node has no such component until its reboot
    found = judge(rows(comes(b=30, **AFTER)))
    level, text = found["old-image"]
    assert level == "WARN", text
    for name in ("worker1", "worker2"):
        assert "%s: nmstate (DaemonSet agent) came only with the new image" % name in text
    assert "agent" not in found["old-image-unseen"][1]
    # when it is meant so, it stands on the list
    monkeypatch.setitem(OLD_IMAGE.LATE, "nmstate", "its kernel module is new")
    level, text = judge(rows(comes(b=30, **AFTER)))["old-image"]
    assert level == "PASS" and "It may: its kernel module is new" in text


@pytest.mark.parametrize("w1,w2,level", [
    (90, 90, "PASS"), (AFTER["w1"], 90, "WARN"),    # one worker had it, the other one lacked it for eight minutes
    (AFTER["w1"], 700, "PASS"),                     # it came when worker1 had done its hop
    (AFTER["w1"], 300, "PASS")])                    # and shortly before: no node is as fast as the other
def test_a_daemonset_may_be_younger_than_the_time_of_one_node(w1, w2, level):
    first = {90: 30, 700: 700, 300: 270}[w2]
    found, text = judge(rows(comes(b=first, w1=w1, w2=w2)))["old-image"]
    assert found == level and ("worker1: nmstate (DaemonSet agent) came only" in text) is (level == "WARN"), text


def test_a_daemonset_that_no_node_had_long_enough_is_a_question():
    # it came 100 s before the reboot of the last node, and to that node after it
    level, text = judge(rows(comes(b=1290, w1=1295, w2=AFTER["w2"])))["old-image"]
    assert level == "WARN" and "worker2: nmstate (DaemonSet agent) came only with the new image" in text, text


def test_a_daemonset_that_came_and_went_is_red():
    def change(now, doc):
        doc = comes(b=30, w1=90, w2=90)(now, doc)
        return without("agent-w2")(now, doc) if 300 <= now < BOOT["w2"] else doc
    level, text = judge(rows(change))["old-image"]
    assert level == "FAIL" and "worker2: nmstate (DaemonSet agent) was not Ready for 1" in text and "no pod" in text, text


def test_a_daemonset_is_the_same_one_when_the_release_calls_its_component_otherwise():
    def change(now, doc):
        for item in doc["items"]:
            if item["kind"] == "ReleaseManifest" and now >= 0:
                item["spec"]["components"]["agent"] = {"namespace": "agents"}
        # on worker2 it is away as soon as the release is there
        on = [name for name in BOOT if name != "w2" or not 0 <= now < BOOT["w2"]]
        return dict(doc, items=doc["items"] + [
            pod("agent-" + name, name, "DaemonSet/agent", now=now, ready=-3900, space="agents") for name in on])
    level, text = judge(rows(change))["old-image"]
    assert level == "FAIL" and "worker2: agent (DaemonSet agent) was not Ready for 1" in text, text


def test_a_deployment_that_comes_to_a_worker_after_its_reboot_is_chance():
    found = judge(rows(operator(AFTER["w1"], 9999, ready=AFTER["w1"] + 5)))
    assert found["old-image"][0] == "PASS"
    assert "cdi (Deployment cdi-operator)" in found["old-image-unseen"][1]


def test_a_daemonset_of_the_first_node_only_is_told():
    # traefik: it has no pod on a worker, whatever the image
    found = judge(rows(comes(b=30)))
    assert found["old-image"][0] == "PASS"
    assert "nmstate (DaemonSet agent)" in found["old-image-unseen"][1]


def refused(on, first, until, kind="DaemonSet"):
    """The kubelet refuses the pod: it is Failed, and no container ever began."""
    def change(now, doc):
        if not first <= now < until:
            return doc
        if kind == "DaemonSet":
            doc = without("virt-handler-%s-" % on)(now, doc)
        item = pod("refused", on, kind + "/virt-handler", rev="v1.10.0", now=now, made=first,
                   image="quay.io/kubevirt/virt-handler:v1.10.0")
        item["status"] = {"phase": "Failed", "reason": "UnexpectedAdmissionError", "message": "no such device"}
        return dict(doc, items=doc["items"] + [item])
    return change


def test_a_pod_that_the_kubelet_refuses_is_red():
    level, text = judge(rows(refused("w1", 60, BOOT["w1"])))["old-image"]
    assert level == "FAIL" and "worker1: kubevirt (refused)" in text and "UnexpectedAdmissionError: no such device" in text, text


def test_a_pod_of_a_deployment_that_failed_is_another_check_s():
    # there is a new one somewhere, and the check `pods` is red as long as the old one stays
    assert judge(rows(refused("w1", 60, END, kind="ReplicaSet")))["old-image"][0] == "PASS"


def test_a_pod_without_a_node_is_its_daemonset_s_node_s():
    def change(now, doc):
        doc = instead("w2", ready=None)(now, doc)
        for item in doc["items"]:
            if item["metadata"]["name"] == "virt-handler-w2-v1.10.0":
                del item["spec"]["nodeName"]
                item["status"].pop("containerStatuses")
                item["spec"]["affinity"] = {"nodeAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": {
                    "nodeSelectorTerms": [{"matchFields": [{"key": "metadata.name", "operator": "In", "values": ["w2"]}]}]}}}
        return doc
    level, text = judge(rows(change))["old-image"]
    assert level == "FAIL" and "worker2: kubevirt" in text and "Pending" in text


# ---------------------------------------------------------------------------
# too short to know, and nobody looked
# ---------------------------------------------------------------------------
def late_handler(on, before=60):
    """The new virt-handler comes to ON so shortly before the reboot that nobody can tell."""
    def change(now, doc):
        made = BOOT[on] - 90 - before
        doc = without("virt-handler-%s-" % on)(now, doc)
        new = now >= made
        doc["items"].append(pod("virt-handler-%s-%s" % (on, "late" if new and now < BOOT[on] else "x"), on,
                                "DaemonSet/virt-handler", rev="v1.10.0" if new else "v1.9.1", now=now,
                                image="quay.io/kubevirt/virt-handler:" + ("v1.10.0" if new else "v1.9.1"),
                                made=made if new else -4000, ready=BOOT[on] + 60 if new else -3900))
        return doc
    return change


def test_a_pod_that_the_reboot_cut_short_is_no_verdict_unless_another_old_node_had_it():
    level, text = judge(rows(late_handler("w1")))["old-image"]
    assert level == "PASS" and "worker1: kubevirt" in text and "too short to know, and it ran on worker2" in text, text
    # with two nodes there is no other one
    boots = {name: BOOT[name] for name in ("b", "w1")}
    level, text = judge(rows(late_handler("w1"), boots=boots, end=850), boots=boots)["old-image"]
    assert level == "WARN" and "worker1: kubevirt" in text and "nobody knows whether it would run" in text, text


@pytest.mark.parametrize("two", [False, True])
def test_ready_for_a_moment_is_not_a_pod_that_runs(two):
    # a readiness probe that fails has no word for an error
    def change(now, doc, until=175, on="w1"):
        for item in named(doc, "virt-handler-%s-v1.10.0" % on):
            if now < BOOT[on]:
                runs(item, now, [(160, until)], {"reason": "ContainerCreating"})
        return doc
    boots = {name: BOOT[name] for name in ("b", "w1", "w2")[:2 + (not two)]}
    level, text = judge(rows(change, boots=boots, end=850 if two else END), boots=boots)["old-image"]
    # that it ran on another node does not explain more than twice what the slowest one took
    assert level == "WARN" and "worker1: kubevirt (virt-handler-w1-v1.10.0) was not Ready for 4" in text, text

    # it also has to be Ready in the end, but for the moment in which the node goes down
    level, text = judge(rows(lambda now, doc: change(now, doc, 480), boots=boots, end=850 if two else END), boots=boots)["old-image"]
    assert level == "PASS", text


@pytest.mark.parametrize("two", [True, False])
def test_what_ran_and_then_no_longer_does_is_a_question(two):
    # Ready for three minutes, and then not for 200 s, up to the reboot. It runs on worker2, and
    # that does not say why it stopped here
    def change(now, doc):
        for item in named(doc, "virt-handler-w1-v1.10.0"):
            if now < BOOT["w1"]:
                runs(item, now, [(160, 340)])
        return doc
    boots = {name: BOOT[name] for name in ("b", "w1", "w2")[:2 + (not two)]}
    level, text = judge(rows(change, boots=boots, end=850 if two else END), boots=boots)["old-image"]
    assert level == "WARN" and "worker1: kubevirt (virt-handler-w1-v1.10.0) was not Ready for 2" in text, text

    # nor when it came back a moment before
    def back(now, doc):
        for item in named(doc, "virt-handler-w1-v1.10.0"):
            if now < BOOT["w1"]:
                runs(item, now, [(160, 300), (505, 9999)])
        return doc
    level, text = judge(rows(back, boots=boots, end=850 if two else END), boots=boots)["old-image"]
    assert level == "WARN" and "worker1: kubevirt (virt-handler-w1-v1.10.0) was Ready for less than 60 s" in text, text

    # the only pod of a Deployment too: here it was seen to run
    def one(now, doc):
        doc = operator(100, 9999, ready=105)(now, doc)
        for item in named(doc, "cdi-operator"):
            runs(item, now, [(105, 340), (700, 9999)])
        return doc
    level, text = judge(rows(one, boots=boots, end=850 if two else END), boots=boots)["old-image"]
    assert level == "WARN" and "worker1: cdi (cdi-operator-a) was not Ready for 2" in text, text


def test_each_static_pod_of_a_node_is_one_for_itself():
    # their owner is the Node. One runs, the other one is refused by the kubelet, and gets no
    # other node
    def change(now, doc):
        more = [pod("%s-w1" % name, "w1", "Node/w1", now=now, ready=-3900, space="kube-system") for name in ("k4all-firewall", "proxy")]
        if 60 <= now < BOOT["w1"]:
            more[1]["status"] = {"phase": "Failed", "reason": "OutOfcpu", "message": "no cpu"}
        return dict(doc, items=doc["items"] + more)
    level, text = judge(rows(change))["old-image"]
    assert level == "FAIL" and "worker1: kube-system (proxy-w1)" in text and "OutOfcpu" in text, text

    # each is away for a while, one after the other: neither for too long
    def turns(now, doc):
        return dict(doc, items=doc["items"] + [
            runs(pod(name + "-w2", "w2", "Node/w2", now=now, space="kube-system"), now, [(-3900, down), (down + 320, 9999)])
            for name, down in (("k4all-firewall", 100), ("proxy", 500))])
    level, text = judge(rows(turns))["old-image"]
    assert level == "PASS" and re.search(r"slowest was (proxy|k4all-firewall)-w2, 3\d\d s", text), text


def test_an_error_that_the_reboot_ends_early_is_no_verdict():
    # 100 s with an error: a start may get over it
    late = instead("w1", made=440, ready=None, why=ERROR)

    def change(now, doc):
        return dict(doc, items=[handler("w1", 0) if i["metadata"]["name"].startswith("virt-handler-w1") else i
                                for i in doc["items"]]) if 60 <= now < 440 else late(now, doc) if now < BOOT["w1"] else doc
    level, text = judge(rows(change))["old-image"]
    assert level == "PASS" and "too short to know, and it ran on worker2" in text, text
    # that it had just as little on another node explains nothing
    def both(now, doc):
        doc = change(now, doc)
        for item in named(doc, "virt-handler-w2-v1.10.0"):
            if now < BOOT["w2"]:
                runs(item, now, [(1350, 1500)])
        return doc
    level, text = judge(rows(both))["old-image"]
    assert level != "PASS" and "worker1: kubevirt" in text and "it ran on" not in text, text


def test_each_of_two_pods_on_a_node_has_to_run():
    def change(now, doc):
        if not 60 <= now < BOOT["w2"]:
            return doc
        return dict(doc, items=doc["items"] + [pod(
            "virt-api-%d" % n, "w2", "ReplicaSet/virt-api-7", rev="7", now=now, made=60, ready=(70 if n else None)) for n in (1, 0)])
    level, text = judge(rows(change))["old-image"]
    assert level == "FAIL" and "worker2: kubevirt (virt-api-0) was not Ready for 1" in text, text


def test_ready_shortly_before_the_reboot_is_too_short():
    boots = {name: BOOT[name] for name in ("b", "w1")}

    def ready(second):
        return judge(rows(instead("w1", ready=second), boots=boots, end=850), boots=boots)["old-image"]
    # the node is seen for the last time at 540
    assert ready(470)[0] == "PASS"
    level, text = ready(490)
    assert level == "WARN" and "worker1: kubevirt (virt-handler-w1-v1.10.0) was Ready for less than 60 s at its end" in text, text


def operator(first, until, ready=None, why=None, on="w1"):
    """A pod of a Deployment that is on ON from FIRST to UNTIL, and then on the first node."""
    def change(now, doc):
        if now < first:
            return doc
        here = now < until
        return dict(doc, items=doc["items"] + [pod(
            "cdi-operator-" + ("a" if here else "b"), on if here else "b", "ReplicaSet/cdi-operator-7", rev="7", now=now,
            space="cdi", image="example.org/cdi", why=why, made=first if here else until,
            ready=(ready if here else until + 8))])
    return change


def test_a_pod_that_the_drain_takes_away_soon_is_told_only():
    # cdi-operator in run 51893845161: 55 s on the first worker, and that hop was good
    found = judge(rows(operator(107, 165, ready=110)))
    assert found["old-image"][0] == "PASS", found
    assert "cdi (Deployment cdi-operator), which had too little time on worker1" in found["old-image-unseen"][1]
    # one that had its time there is no news
    assert "cdi" not in judge(rows(operator(107, 300, ready=110)))["old-image-unseen"][1]


def test_a_deployment_that_does_not_come_to_run_there_is_no_pass():
    level, text = judge(rows(operator(107, 580, ready=None)))["old-image"]
    assert level == "WARN" and "worker1: cdi (cdi-operator-a) was not Ready for 4" in text, text
    # Ready for a moment, on the node that has longer
    def change(now, doc):
        doc = operator(900, 1400, on="w2")(now, doc)
        for item in named(doc, "cdi-operator-a"):
            runs(item, now, [(905, 920)])
        return doc
    level, text = judge(rows(change))["old-image"]
    assert level == "WARN" and "worker2: cdi (cdi-operator-a) was not Ready for " in text, text
    # and with an error it is red as every other one
    assert judge(rows(operator(107, 580, why=ERROR)))["old-image"][0] == "FAIL"


def test_a_pod_that_is_replaced_by_a_newer_one_is_no_question():
    # an operator that writes its DaemonSet twice: the first pod is never Ready
    def change(now, doc):
        if 100 <= now < 170:
            doc = without("virt-handler-w2")(now, doc)
            doc["items"].append(pod("virt-handler-w2-half", "w2", "DaemonSet/virt-handler", rev="half", now=now, made=100))
        return doc
    level, text = judge(rows(change))["old-image"]
    assert level == "PASS" and "half" not in text


def test_an_error_of_what_the_release_does_not_have_in_the_end_is_not_red():
    # the first try of an operator that writes its DaemonSet twice. The reboot ends it, so
    # nobody knows of the second one on this node
    def change(now, doc):
        if 60 <= now < BOOT["w1"]:
            doc = without("virt-handler-w1")(now, doc)
            doc["items"].append(pod("virt-handler-w1-half", "w1", "DaemonSet/virt-handler", rev="half", now=now, made=60, why=ERROR))
        return doc
    level, text = judge(rows(change))["old-image"]
    assert level == "WARN" and "virt-handler-w1-half" in text and "nobody knows" in text, text


@pytest.mark.parametrize("image", ["another", "the same"])     # a release may change only the arguments
def test_a_daemonset_whose_new_pod_came_to_no_old_node_is_no_pass(image):
    def change(now, doc):
        for name in ("w1", "w2"):
            if now < BOOT[name]:
                doc = without("virt-handler-%s-" % name)(now, doc)
                doc["items"].append(handler(name, -100))
        for item in doc["items"]:
            if image == "the same" and item["metadata"]["name"].startswith("virt-handler"):
                item["spec"]["containers"][0]["image"] = "quay.io/kubevirt/virt-handler:x"
        return doc
    level, text = judge(rows(change))["old-image"]
    assert level == "WARN" and "kubevirt (DaemonSet virt-handler) came to no node with the old image" in text


def test_a_worker_that_kept_the_old_pod_until_its_reboot_is_told():
    # the update went from node to node, and worker1 was no longer there when it was its turn
    def change(now, doc):
        return dict(doc, items=[handler("w1", 0) if item["metadata"]["name"].startswith("virt-handler-w1") else item
                                for item in doc["items"]]) if now < BOOT["w1"] else doc
    level, text = judge(rows(change))["old-image"]
    assert level == "PASS" and text.startswith("every other pod was Ready"), text
    assert "worker1: kubevirt (DaemonSet virt-handler) got its new pod only with the new image" in text
    assert "got its new pod" not in judge(rows())["old-image"][1]


def test_what_ran_on_no_old_node_is_told_in_a_line_of_its_own():
    # where one pod of a Deployment runs is chance: nothing went wrong, and nothing was seen
    level, text = judge(rows())["old-image-unseen"]
    assert level == "WARN" and "headlamp" in text and "kubevirt" not in text and "nmstate" not in text

    def change(now, doc):
        for item in doc["items"]:
            if item["metadata"]["name"] == "headlamp-1":
                item["spec"]["nodeName"] = "w2"
        return doc
    assert "old-image-unseen" not in judge(rows(change))


@pytest.mark.parametrize("first,last,node_", [(200, 400, "worker1"), (700, 900, "worker2"), (0, 200, "worker1"),
                                             (450, 700, "worker1")])
@pytest.mark.parametrize("answer", [None, False])
def test_a_time_without_a_look_is_no_pass(first, last, node_, answer):
    # no answer from the API, or the one who looks was away: in the middle, right after the
    # sync, and before the reboot
    level, text = judge(rows(lambda now, doc: answer if first <= now < last else doc))["old-image"]
    assert level == "WARN" and "nobody looked at %s for " % node_ in text, text


def test_one_look_that_fails_does_not_matter():
    assert judge(rows(lambda now, doc: None if now % 60 == 0 else doc))["old-image"][0] == "PASS"


@pytest.mark.parametrize("back", [60, 15])      # after the first component was changed, and before
def test_the_reboot_of_the_first_node_hides_no_sync(back):
    # the API server comes back, and the first look after it already has the new manifest
    def change(now, doc):
        return None if -400 <= now < back else doc
    level, text = judge(rows(change))["old-image"]
    assert level == "PASS", text


@pytest.mark.parametrize("on,until", [("w2", 1000), ("w1", 500)])
def test_a_node_that_is_away_is_not_looked_at(on, until):
    # what the API says of its pods then is what the node said last
    def change(now, doc):
        for item in doc["items"]:
            if item["kind"] == "Node" and item["metadata"]["name"] == on and 250 <= now < until:
                item["status"]["conditions"][0]["status"] = "Unknown"
        return doc
    level, text = judge(rows(change))["old-image"]
    assert level == "WARN" and "nobody looked at %s for " % NAMES[on] in text


def test_a_node_that_takes_too_long_to_come_back_is_no_pass():
    boots = dict(BOOT, w2=2200)

    def change(now, doc):
        for item in doc["items"]:
            if item["kind"] == "Node" and item["metadata"]["name"] == "w2" and 1310 <= now < 2220:
                item["status"]["conditions"][0]["status"] = "Unknown"
        return doc
    level, text = judge(rows(change, boots=boots, end=2500), boots=boots)["old-image"]
    assert level == "WARN" and "worker2 was away for " in text, text


@pytest.mark.parametrize("looks,want", [
    ([], "nobody looked"),
    ([{"at": at(0), "no": "no answer"}], "nobody looked"),
    (rows(end=-15), "nobody saw the sync"),             # the hop ended before it
    (rows(end=1000), "worker2 was not seen to leave the old image"),
    (rows(start=100), "nobody saw the sync"),           # it began too late
])
def test_what_nobody_saw_is_no_pass(looks, want):
    found = judge(looks)
    assert found["old-image"][0] == "WARN" and want in found["old-image"][1], found


def test_a_worker_whose_time_with_the_old_image_nobody_saw_is_named():
    # it hopped while the API was away, and nothing said that a time was missing
    def change(now, doc):
        for item in doc["items"]:
            if item["kind"] == "ReleaseManifest":
                item["status"] = {}
            if item["metadata"]["name"] == "w1" and now >= 0:
                item["status"]["nodeInfo"]["bootID"] = boot_id("w1", 1)
                item["metadata"]["annotations"][K + "release"] = NEW
        return doc
    found = judge(rows(change))["old-image"]
    assert found[0] == "WARN" and "nobody saw worker1 between the sync of v2.8.0 and its reboot" in found[1], found


def test_a_node_that_no_look_has_is_named():
    def change(now, doc):
        return dict(doc, items=[i for i in doc["items"] if i["metadata"]["name"] != "w2"])
    level, text = judge(rows(change))["old-image"]
    assert level == "WARN" and "worker2 is in no look" in text


def test_what_is_red_stays_red_when_somebody_also_looked_away():
    def change(now, doc):
        return None if 700 <= now < 900 else instead("w2", ready=None, why=ERROR)(now, doc)
    level, text = judge(rows(change))["old-image"]
    assert level == "FAIL" and "nobody looked at worker2" in text


# ---------------------------------------------------------------------------
# the list
# ---------------------------------------------------------------------------
def test_a_component_on_the_list_may_wait_for_the_last_node_and_its_reason_is_told(monkeypatch):
    monkeypatch.setitem(OLD_IMAGE.LATE, "kubevirt", "it needs a module of the new kernel")
    # with two nodes there is no other one that had it Ready
    two = {name: BOOT[name] for name in ("b", "w1")}
    for looks, boots in ((rows(instead("w2", ready=None, why=ERROR)), BOOT),
                         (rows(instead("w1", ready=None), boots=two, end=850), two)):
        level, text = judge(looks, boots=boots)["old-image"]
        assert level == "PASS" and "it needs a module of the new kernel" in text and "virt-handler" in text
        assert "every other pod was Ready" in text
    # and no other one
    assert judge(rows(lambda now, doc: dict(doc, items=[
        dict(i, status=dict(i["status"], conditions=[{"type": "Ready", "status": "False", "lastTransitionTime": at(0)}]))
        if i["metadata"]["name"] == "nmstate-handler-w2" else i for i in doc["items"]])))["old-image"][0] == "FAIL"


def test_the_list_is_short_and_each_entry_has_a_reason():
    assert len(OLD_IMAGE.LATE) <= 2 and all(len(reason) > 20 for reason in OLD_IMAGE.LATE.values())


# ---------------------------------------------------------------------------
# the events say why
# ---------------------------------------------------------------------------
def event(second, reason, uid="uid-virt-handler-w1-v1.10.0", message="hostPath type check failed: /x is not a directory"):
    return {"involvedObject": {"kind": "Pod", "uid": uid}, "reason": reason, "message": message,
            "lastTimestamp": at(second)}


def mount(made=60):
    """A mount that fails says nothing in the new pod of worker1: it only starts."""
    def change(now, doc):
        if 60 <= now < made:
            return dict(doc, items=[handler("w1", 0) if i["metadata"]["name"].startswith("virt-handler-w1") else i
                                    for i in doc["items"]])
        return instead("w1", made=made, ready=None)(now, doc)
    return rows(change)


def test_a_mount_that_fails_is_no_slow_start():
    found = {"items": [event(500, "FailedMount"), event(80, "Unhealthy", message="old")]}
    level, text = judge(mount(), found)["old-image"]
    assert level == "FAIL" and "FailedMount: hostPath type check failed: /x is not a directory" in text
    # one at the very start, and a probe that does not answer yet, are part of a start
    for items in ([event(65, "FailedMount")], [event(500, "Unhealthy")]):
        assert judge(mount(), {"items": items})["old-image"][0] == "WARN"


def test_a_warning_from_after_the_reboot_is_of_the_new_image():
    # 200 s without Ready, and then the node boots
    looks = mount(made=340)
    assert judge(looks, {"items": [event(620, "FailedCreatePodSandBox")]})["old-image"][0] == "PASS"
    assert judge(looks, {"items": [event(530, "FailedMount")]})["old-image"][0] == "FAIL"
    # and one of after the reboot does not hide the one before it
    both = [event(530, "FailedMount"), event(620, "FailedCreatePodSandBox")]
    level, text = judge(looks, {"items": both})["old-image"]
    assert level == "FAIL" and "FailedMount" in text and "SandBox" not in text, text
    # the same warning again and again is one event, with its first and its last time
    assert judge(looks, {"items": [dict(event(620, "FailedMount"), firstTimestamp=at(400))]})["old-image"][0] == "FAIL"


@pytest.mark.parametrize("text", [None, "", "{", "[]", "{}"])
def test_warnings_that_nobody_could_read_are_no_pass(tmp_path, text):
    out = evidence(tmp_path)
    path = out / "evidence" / "cluster" / "old-image-events.json"
    path.unlink()
    if text is not None:
        path.write_text(text)
    level, said = check(out)[1]["old-image"]
    assert level == "WARN" and "the cluster's warnings could not be read" in said


def test_kubernetes_forgets_a_warning_after_an_hour():
    # too short to know, and it ran on worker2: that holds only while an error could be seen
    looks = rows(late_handler("w1"))
    assert judge(looks)["old-image"][0] == "PASS"
    looks.append(dict(looks[-1], at=at(540 + 3700)))
    level, text = judge(looks)["old-image"]
    assert level == "WARN" and "worker1: kubevirt" in text


# ---------------------------------------------------------------------------
# SELinux
# ---------------------------------------------------------------------------
def denial(second, comm="virt-handler", target="old_t", perm="mount"):
    text = ('avc:  denied  { %s } for  pid=%d comm="%s" name="x" scontext=system_u:system_r:container_t:s0:c1,c2 '
            "tcontext=system_u:object_r:%s:s0 tclass=dir permissive=0" % (perm, 1000 + second % 1000, comm, target))
    stamp = at(second).replace("Z", "+00:00")
    return "%s node audit[1]: AVC %s\n%s node kernel: audit: type=1400 audit(1.1:1): %s\n" % (stamp, text, stamp, text)


def evidence(tmp_path, looks=None, denials="", on="worker2", lines=900, names_=None):
    """OUT, as the scenario leaves it."""
    facts = tmp_path / "evidence" / "cluster"
    facts.mkdir(parents=True)
    (facts / "old-image.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows() if looks is None or r in looks))
    (facts / "old-image-events.json").write_text('{"items": []}')
    (facts / "old-image-nodes.txt").write_text("".join("%s %s\n" % item for item in (names_ or names()).items()))
    for host, name in NAMES.items():
        (tmp_path / "evidence" / name).mkdir()
        (tmp_path / "evidence" / name / "avc.txt").write_text("".join(
            "## boot %d %s audit-lines=%d\n%s" % (number - 1, boot_id(host, number).replace("-", ""), lines,
                                                  denials if name == on and number == 0 else "") for number in (0, 1)))
    return tmp_path


def check(out):
    proc = subprocess.run([TOOL, "check", out], capture_output=True, text=True, check=False, timeout=HANG)
    assert proc.stderr == ""
    found = {}
    for line in proc.stdout.splitlines():
        level, name, text = re.fullmatch(r"(PASS|WARN|FAIL) +([\w-]+) +(.*)", line).groups()
        assert name not in found, "a check has one line"
        found[name] = (level, text)
    return proc.returncode, found


def test_a_good_hop_has_no_denial(tmp_path):
    code, found = check(evidence(tmp_path))
    assert code == 0 and {name: level for name, (level, _) in found.items()} == {
        "old-image": "PASS", "old-image-unseen": "WARN", "old-image-avc": "PASS"}


def test_a_new_denial_on_the_old_image_is_told_with_its_node_and_time(tmp_path):
    code, found = check(evidence(tmp_path, denials=denial(100) + denial(130)))
    level, text = found["old-image-avc"]
    assert code == 0 and level == "WARN"
    assert "worker2 (v2.7.8)" in text and "2 since 2026-12-26 09:51:40" in text
    assert 'denied { mount } comm="virt-handler"' in " ".join(text.split()) and "old_t" in text


@pytest.mark.parametrize("denials", [
    denial(-300),                                       # before the sync
    denial(-300) + denial(100),                         # the old release has the same one alone
    denial(-300) + denial(100).replace("s0:c1,c2", "s0:c7,c1023"),     # of another container
    denial(100, comm="qemu-kvm").replace("{ mount }", "{ create }").replace(
        'name="x"', "anonclass=[io_uring]").replace("old_t", "io_uring_t").replace(
        "tclass=dir", "tclass=anon_inode"),             # on the allow-list
])
def test_a_denial_that_the_old_release_has_by_itself_is_not_the_new_one_s(tmp_path, denials):
    assert check(evidence(tmp_path, denials=denials))[1]["old-image-avc"][0] == "PASS"


def test_another_denial_of_the_same_program_is_a_new_one(tmp_path):
    level, text = check(evidence(tmp_path, denials=denial(-300) + denial(100, perm="open")))[1]["old-image-avc"]
    assert level == "WARN" and "{ open }" in text and "{ mount }" not in text


def test_a_denial_between_the_last_look_and_the_sync_counts(tmp_path):
    # nobody knows which came first
    assert check(evidence(tmp_path, denials=denial(-5)))[1]["old-image-avc"][0] == "WARN"


def test_the_denials_of_the_new_image_are_another_check_s(tmp_path):
    out = evidence(tmp_path)
    path = out / "evidence" / "worker2" / "avc.txt"
    path.write_text(path.read_text() + denial(1500))
    assert check(out)[1]["old-image-avc"][0] == "PASS"


def test_denials_of_a_worker_whose_time_nobody_saw_are_no_pass(tmp_path):
    out = evidence(tmp_path)
    path = out / "evidence" / "cluster" / "old-image.jsonl"
    path.write_text("".join(json.dumps(look) + "\n" for look in (
        json.loads(line) for line in path.read_text().splitlines()) if not -20 < when_(look) < 750))
    level, text = check(out)[1]["old-image-avc"]
    assert level == "WARN" and "worker1: nobody knows when it had the old image" in text, text


@pytest.mark.parametrize("how", ["no file", "an error", "another boot", "no audit lines"])
def test_denials_that_nobody_could_read_are_no_pass(tmp_path, how):
    out = evidence(tmp_path, lines=0 if how == "no audit lines" else 900)
    path = out / "evidence" / "worker2" / "avc.txt"
    if how == "no file":
        path.unlink()
    elif how == "an error":
        (out / "evidence" / "worker2" / "avc.txt.err").write_text("no journal")
    elif how == "another boot":
        path.write_text("## boot 0 1234 audit-lines=7\n")
    level, text = check(out)[1]["old-image-avc"]
    assert level == "WARN" and "worker2" in text and "could not be read" in text


def test_the_rules_are_the_old_release_s(tmp_path, monkeypatch, capsys):
    # "before v2.8.0:" is a bug of the image that is still there
    allow = tmp_path / "allow.txt"
    allow.write_text("before %s: comm=\"virt-handler\"\n" % NEW)
    out = evidence(tmp_path / "out", denials=denial(100))
    monkeypatch.setattr(OLD_IMAGE, "ALLOW", str(allow))
    OLD_IMAGE.main(["check", str(out)])
    assert re.search(r"^PASS old-image-avc", capsys.readouterr().out, re.M)


# ---------------------------------------------------------------------------
# the files
# ---------------------------------------------------------------------------
def test_a_red_check_ends_the_judge_red_and_half_a_line_does_not_stop_it(tmp_path):
    out = evidence(tmp_path)
    path = out / "evidence" / "cluster" / "old-image.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows(instead("w2", ready=None, why=ERROR))) + '{"at": "2026-')
    code, found = check(out)
    assert code == 1 and found["old-image"][0] == "FAIL"


def test_a_scenario_that_never_came_to_the_hop_has_a_line_too(tmp_path):
    code, found = check(tmp_path)
    assert code == 0 and {name: level for name, (level, _) in found.items()} == {
        "old-image": "WARN", "old-image-avc": "WARN"}


@pytest.mark.parametrize("answer", ["", "{", '{"kind": "List", "items": []}', json.dumps(
    dict(cluster(0), items=[i for i in cluster(0)["items"] if i["kind"] != "ReleaseManifest"])), json.dumps(
    dict(cluster(0), items=[i for i in cluster(0)["items"] if i["kind"] != "Pod"]))])
def test_half_an_answer_is_no_look(tmp_path, answer):
    (tmp_path / "answer").write_text(answer)
    # its caller may ask again
    assert subprocess.run([TOOL, "look", tmp_path, tmp_path / "answer", at(7)], check=False, timeout=HANG).returncode == 1
    [row] = [json.loads(line) for line in (tmp_path / "old-image.jsonl").read_text().splitlines()]
    assert row == {"at": at(7), "no": row["no"]}
    assert (row["no"] == "no answer from the API server") is (answer == "")


def test_a_look_has_the_time_before_the_question(looker):
    # else a denial right after the sync could count as one from before it
    (looker / "state").mkdir()
    ssh = looker / "tests" / "lab" / "lab-cluster.sh"
    ssh.write_text(ssh.read_text().replace("#!/bin/bash\n", "#!/bin/bash\nsleep 1.2; date -u +%FT%TZ >>$C/answered\n"))
    assert run_looker(looker, "last").wait(timeout=HANG) == 0
    assert seen(looker)[0]["at"] < (looker / "answered").read_text().splitlines()[0]


# ---------------------------------------------------------------------------
# lab-old-image.sh
# ---------------------------------------------------------------------------
SSH = r"""#!/bin/bash
echo "$*" >>"$C/calls"
[ ! -e "$C/hangs" ] || exec sleep 60
[ ! -e "$C/silent" ] || exit 1
case "$*" in *"get events"*) kind=events ;; *) kind=nodes ;; esac
if [ -e "$C/first" ] && [ ! -e "$C/first-$kind" ]; then     # only the first question of each kind
    touch "$C/first-$kind"
    [ "$(cat "$C/first")" != hangs ] || exec sleep 60
    exit 1
fi
case "$*" in
*"get nodes,releasemanifests,pods"*) cat "$C/answer"; [ ! -e "$C/half" ] ;;
*"get events"*) echo '{"items": []}' ;;
esac
"""


@pytest.fixture
def looker(tmp_path):
    lab = tmp_path / "tests" / "lab"
    lab.mkdir(parents=True)
    for name in ("lab-old-image.sh", "lab-old-image-checks.py", "lab-sync-checks.py", "lab-upgrade-checks.py"):
        (lab / name).symlink_to(os.path.join(LAB, name))
    (tmp_path / "tests" / "vm").symlink_to(os.path.join(REPO, "bootc", "tests", "vm"))
    (lab / "lab-cluster.sh").write_text(SSH)
    (lab / "lab-cluster.sh").chmod(0o755)
    (tmp_path / "answer").write_text(json.dumps(cluster(0)))
    return tmp_path


def run_looker(world, *args, **env):
    return subprocess.Popen([world / "tests" / "lab" / "lab-old-image.sh", world / "facts", *args],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                            env=dict(os.environ, C=str(world), CLUSTER_DIR=str(world / "state"), LOOK_EVERY="0.05", **env))


def seen(world):
    try:
        text = (world / "facts" / "old-image.jsonl").read_text()
    except OSError:
        return []
    return [json.loads(line) for line in text.splitlines() if line.endswith("}")]


def test_it_looks_until_it_is_stopped_and_only_reads(looker):
    (looker / "state").mkdir()
    proc = run_looker(looker)
    try:
        wait_until(lambda: len(seen(looker)) >= 3)
    finally:
        os.killpg(proc.pid, 9)
        proc.wait()
    assert all(row["release"] == NEW and len(row["nodes"]) == 3 for row in seen(looker))
    calls = (looker / "calls").read_text().splitlines()
    assert calls and all(re.fullmatch(r"ssh control sudo KUBECONFIG=\S+ kubectl get \S+ -A -o json --request-timeout=20s", c)
                         for c in calls)


@pytest.mark.parametrize("how", ["hangs", "silent", "half"])
def test_a_look_without_an_answer_is_written_down_as_one_and_ends(looker, how):
    (looker / "state").mkdir()
    (looker / how).touch()
    began = time.monotonic()
    proc = run_looker(looker, "last", LAST_FOR="8")
    assert proc.wait(timeout=HANG) == 0 and time.monotonic() - began < 30
    # it asked again, and not for ever
    assert len(seen(looker)) >= 2 and all("no" in row for row in seen(looker))
    assert (looker / "facts" / "old-image-events.json").exists() is (how == "half")


def test_the_last_look_does_not_wait_longer_than_the_hop_did(looker):
    # scenario.sh ends lab-cluster-upgrade.sh for good 30 s after its time is up
    with open(os.path.join(LAB, "scenario.sh"), encoding="utf-8") as fh:
        [ends] = re.findall(r"timeout -k (\d+) ", fh.read())
    with open(os.path.join(LAB, "lab-old-image.sh"), encoding="utf-8") as fh:
        text = fh.read()
    [[kill, _]] = re.findall(r"timeout -k (\d+) (\S+)", text)
    assert {int(n) for n in re.findall(r"LAST_FOR:-(\d+)", text)} == {20}
    # two tries, each with the seconds until it is killed
    assert 20 + 2 * int(kill) < int(ends)


@pytest.mark.parametrize("how", ["fails", "hangs"])
def test_the_last_look_asks_again(looker, how):
    # it alone may have the last node's new release: without it nobody knows how the hop ended
    (looker / "state").mkdir()
    (looker / "first").write_text(how)
    assert run_looker(looker, "last", LAST_FOR="8").wait(timeout=HANG) == 0
    rows_ = seen(looker)
    assert "no" in rows_[0] and rows_[-1]["release"] == NEW and len(rows_) == 2
    assert json.loads((looker / "facts" / "old-image-events.json").read_text()) == {"items": []}


def test_the_last_look_brings_the_warnings_of_the_cluster(looker):
    (looker / "state").mkdir()
    assert run_looker(looker, "last").wait(timeout=HANG) == 0
    assert len(seen(looker)) == 1
    assert json.loads((looker / "facts" / "old-image-events.json").read_text()) == {"items": []}
    assert os.listdir(looker / "state") == []           # nothing of it stays
