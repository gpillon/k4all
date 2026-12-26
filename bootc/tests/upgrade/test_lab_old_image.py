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


def test_a_pod_that_starts_again_and_again_is_red_also_when_it_is_ready_in_between():
    # without a readiness probe a container is Ready as soon as it runs
    def change(now, doc, times=3):
        for item in doc["items"]:
            if item["metadata"]["name"] == "nmstate-handler-w1":
                item["status"]["containerStatuses"][0]["restartCount"] = 7 + (min(now // 60, times) if now > 0 else 0)
        return doc
    level, text = judge(rows(change))["old-image"]
    assert level == "FAIL" and "worker1: nmstate (nmstate-handler-w1) was started again 3 times" in text
    # what it did before the sync, or once or twice as the API server comes back, is no loop
    assert judge(rows(lambda now, doc: change(now, doc, 2)))["old-image"][0] == "PASS"

    # nor that each container of one pod does it: topolvm-controller in run 51784554115
    def each(now, doc):
        for item in change(now, doc, 2)["items"]:
            for one in item.get("status", {}).get("containerStatuses") or []:
                if one["restartCount"]:
                    item["status"]["containerStatuses"] = [dict(one, name="c%d" % n) for n in range(5)]
        return doc
    assert judge(rows(each))["old-image"][0] == "PASS"


def test_a_pod_that_never_comes_is_red():
    # refused by an admission rule, say: the old one is gone, and there is no pod to look at
    def change(now, doc):
        return without("virt-handler-w2")(now, doc) if 170 <= now < 1400 else doc
    level, text = judge(rows(change))["old-image"]
    assert level == "FAIL" and "worker2: kubevirt (DaemonSet virt-handler) had no pod there for 1" in text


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
    assert level == "FAIL" and "(DaemonSet virt-handler) had no pod there" in text


def test_an_old_pod_that_takes_long_to_end_is_not_a_new_one_that_does_not_start():
    def change(now, doc):
        if 0 <= now < 1300:
            doc["items"].append(pod("virt-api-old", "w2", "ReplicaSet/virt-api-old", rev="old", now=now,
                                    deletionTimestamp=at(30)))
        return doc
    level, text = judge(rows(change))["old-image"]
    assert level == "PASS" and "virt-api-old" not in text, text


def test_a_daemonset_that_is_only_for_the_new_image_is_told_and_not_missed():
    # the release brings it, and its nodeSelector wants what only the new image has
    def change(now, doc):
        for name in BOOT:
            if now >= max(BOOT[name] + 60, 30):
                doc["items"].append(pod("fresh-" + name, name, "DaemonSet/fresh", now=now, space="nmstate",
                                        made=max(BOOT[name] + 60, 30), ready=max(BOOT[name] + 70, 40), image="example.org/fresh"))
        return doc
    found = judge(rows(change))
    assert found["old-image"][0] == "PASS", found
    assert found["old-image-unseen"][0] == "WARN" and "nmstate (DaemonSet fresh)" in found["old-image-unseen"][1]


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
    assert level == "PASS" and "worker1: kubevirt" in text and "it was Ready on worker2" in text, text
    # with two nodes there is no other one
    boots = {name: BOOT[name] for name in ("b", "w1")}
    level, text = judge(rows(late_handler("w1"), boots=boots, end=850), boots=boots)["old-image"]
    assert level == "WARN" and "worker1: kubevirt" in text and "too short to know" in text, text


def test_a_pod_that_is_replaced_by_a_newer_one_is_no_question():
    # an operator that writes its DaemonSet twice: the first pod is never Ready
    def change(now, doc):
        if 100 <= now < 170:
            doc = without("virt-handler-w2")(now, doc)
            doc["items"].append(pod("virt-handler-w2-half", "w2", "DaemonSet/virt-handler", rev="half", now=now, made=100))
        return doc
    level, text = judge(rows(change))["old-image"]
    assert level == "PASS" and "half" not in text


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


def test_a_mount_that_fails_is_no_slow_start():
    # the pod itself only says ContainerCreating, as one does that waits for its image
    looks = rows(instead("w1", ready=None))
    assert judge(looks)["old-image"][0] == "PASS"       # it was Ready on worker2
    found = {"items": [event(500, "FailedMount"), event(80, "Unhealthy", message="old")]}
    level, text = judge(looks, found)["old-image"]
    assert level == "FAIL" and "FailedMount: hostPath type check failed: /x is not a directory" in text
    # one at the very start, and a probe that does not answer yet, are part of a start
    for items in ([event(65, "FailedMount")], [event(500, "Unhealthy")]):
        assert judge(looks, {"items": items})["old-image"][0] == "PASS"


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
    subprocess.run([TOOL, "look", tmp_path, tmp_path / "answer", at(7)], check=True, timeout=HANG)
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
    assert calls and all(re.fullmatch(r"ssh control sudo KUBECONFIG=\S+ kubectl get \S+ -A -o json", c) for c in calls)


@pytest.mark.parametrize("how", ["hangs", "silent", "half"])
def test_a_look_without_an_answer_is_written_down_as_one_and_ends(looker, how):
    (looker / "state").mkdir()
    (looker / how).touch()
    began = time.monotonic()
    proc = run_looker(looker, "last", LOOK_TIMEOUT="1")
    assert proc.wait(timeout=HANG) == 0 and time.monotonic() - began < 30
    [row] = seen(looker)
    assert "no" in row


def test_the_last_look_brings_the_warnings_of_the_cluster(looker):
    (looker / "state").mkdir()
    assert run_looker(looker, "last").wait(timeout=HANG) == 0
    assert len(seen(looker)) == 1
    assert json.loads((looker / "facts" / "old-image-events.json").read_text()) == {"items": []}
    assert os.listdir(looker / "state") == []           # nothing of it stays
