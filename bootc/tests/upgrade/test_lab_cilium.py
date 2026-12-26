"""The lab on a cluster with Cilium (k4all#408), offline: the judge of what a user
notices (lab-cni-checks.py), the script that looks (lab-cni.sh), the one that makes a pod
when an agent goes away (lab-cni-agents.sh), and the scenarios around them."""

import datetime
import itertools
import json
import os
import re
import subprocess
import sys
import tomllib

import pytest
import yaml

import test_lab_cluster as cluster
import test_lab_sync as base
import test_lab_workloads as workloads
from conftest import HANG, REPO, wait_until
from test_lab_sync import CONTROL, IMAGE, START, WORKER1, lab, world  # noqa: F401
from test_lab_sync_golden import golden, installed  # noqa: F401
from test_lab_workloads import world as ceph_world  # noqa: F401

LAB = os.path.join(REPO, "bootc", "tests", "lab")
CHECKS = os.path.join(LAB, "lab-cni-checks.py")
ALL = "service,policy,ingress,guest"
# In the years to come: lab-cni.sh counts nothing from before it began.
BEGIN = datetime.datetime(2099, 12, 25, 23, 0, 0, tzinfo=datetime.timezone.utc)
NODES = {"control": "kube-b", "worker1": "kube-w1", "worker2": "kube-w2"}


def checks(*args, stdin="", limits=None):
    """lab-cni-checks.py ARGS. ``limits``: other LIMITS."""
    program = [CHECKS] if limits is None else ["-c", (
        "import runpy, sys; names = runpy.run_path(%r); names['LIMITS'].update(%r); "
        "names['judge_probe'].__globals__['LIMITS'].update(%r); sys.exit(names['main'](sys.argv[1:]))"
        % (CHECKS, limits, limits))]
    return subprocess.run([sys.executable, *program, *map(str, args)], input=stdin, capture_output=True,
                          text=True, check=False, timeout=HANG)


def said(proc):
    """{name: (level, text)}"""
    assert "Traceback" not in proc.stderr, proc.stderr
    return {name: (level, text) for level, name, text in
            re.findall(r"^(PASS|WARN|FAIL) +([\w-]+) +(.*)$", proc.stdout, re.M)}


# ---------------------------------------------------------------------------
# The choice, as an admin makes it
# ---------------------------------------------------------------------------
def bootstrap_kickstart():
    with open(os.path.join(REPO, "bootc", "iso", "config", "unattended-bootstrap.toml"), "rb") as fh:
        return tomllib.load(fh)["customizations"]["installer"]["kickstart"]["contents"]


def test_the_kickstart_of_the_bootstrap_iso_asks_for_cilium_and_for_nothing_else():
    ours = bootstrap_kickstart()
    proc = checks("kickstart", stdin=ours)
    assert proc.returncode == 0, proc.stderr
    changed = [(old, new) for old, new in zip(ours.splitlines(), proc.stdout.splitlines()) if old != new]
    assert len(changed) == 2 and len(ours.splitlines()) == len(proc.stdout.splitlines())
    assert all(new == old.replace("calico", "cilium") for old, new in changed)
    assert "--role=bootstrap --cni=cilium" in changed[0][1] and '"type": "cilium"' in changed[1][1]
    # both places: the one below the line wins (kickstart.py of the add-on)
    body = re.search(r"%addon com_k4all_installer [^\n]*\n(.*?)\n%end", proc.stdout, re.S)[1]
    assert json.loads(body)["networking"]["cni"]["type"] == "cilium"


@pytest.mark.parametrize("change", [
    lambda text: text.replace("--cni=calico ", ""), lambda text: text.replace("--cni=calico", "--name=calico"),
    lambda text: text.replace('"type": "calico"', '"type": "x"'),
    lambda text: text.replace("calico", "cilium"), lambda text: text + text, lambda text: ""])
def test_a_kickstart_that_is_another_one_gives_no_cluster_with_calico_in_silence(change):
    proc = checks("kickstart", stdin=change(bootstrap_kickstart()))
    assert proc.returncode == 1 and proc.stdout == "" and "not once" in proc.stderr


# ---------------------------------------------------------------------------
# Is it a cluster with Cilium?
# ---------------------------------------------------------------------------
def daemonset(name, ready=3, new=3, seen=1, namespace="kube-system"):
    return {"metadata": {"namespace": namespace, "name": name, "generation": 1},
            "status": {"observedGeneration": seen, "numberAvailable": ready, "updatedNumberScheduled": new}}


def pod(name, *images, namespace="kube-system"):
    return {"metadata": {"namespace": namespace, "name": name},
            "spec": {"containers": [{"image": image} for image in images]}}


def operator(name, ready=True):
    return dict(pod(name, "quay.io/cilium/operator-generic:v1.20.6"),
                metadata={"namespace": "kube-system", "name": name, "labels": {"io.cilium/app": "operator"}},
                status={"containerStatuses": [{"ready": True}] if ready else []})


def cilium_cluster():
    return {"daemonsets.json": {"items": [daemonset(n) for n in ("cilium", "cilium-envoy", "kube-proxy")]},
            "pods.json": {"items": [pod("cilium-a", "quay.io/cilium/cilium:v1.20.6@sha256:1"),
                                    pod("x", "docker.io/traefik:v3"), operator("op-1"), operator("op-2")]},
            "clusterconfig.json": {"spec": {"networking": {"cni": {"type": "cilium"}}}},
            "releasemanifest.json": {"status": {"components": {
                "cilium": {"state": "Installed"}, "calico": {"state": "Skipped"}}}},
            "cilium-status.txt": "kube-b OK\nkube-w1 OK\nkube-w2 OK\n"}


def judged(tmp_path, change=lambda facts: None):
    facts = cilium_cluster()
    change(facts)
    base.write(tmp_path, facts)
    proc = checks("cluster", tmp_path, "--nodes", 3)
    return proc.returncode, *said(proc)["cni"]


def test_a_whole_cluster_with_cilium(tmp_path):
    code, level, text = judged(tmp_path)
    assert (code, level) == (0, "PASS")
    assert "Cilium v1.20.6: 3 agents and 3 Envoys run" in text and "kube-proxy runs beside them" in text
    code, _, text = judged(tmp_path, lambda facts: facts["daemonsets.json"]["items"].pop())
    assert code == 0 and "kube-proxy is not there" in text


@pytest.mark.parametrize("change, why", [
    (lambda f: f["daemonsets.json"]["items"].pop(0), "no DaemonSet cilium"),
    (lambda f: f["daemonsets.json"]["items"].pop(1), "no DaemonSet cilium-envoy"),
    (lambda f: f["daemonsets.json"]["items"].__setitem__(0, daemonset("cilium", ready=2)),
     "cilium: 2 of 3 run, 3 of them of the newest version"),
    (lambda f: f["daemonsets.json"]["items"].__setitem__(0, daemonset("cilium", new=1)),
     "cilium: 3 of 3 run, 1 of them of the newest version"),
    (lambda f: f["daemonsets.json"]["items"].__setitem__(0, daemonset("cilium", seen=0)), "has not seen"),
    (lambda f: f["clusterconfig.json"]["spec"]["networking"]["cni"].update(type="calico"), "says calico, not cilium"),
    (lambda f: f.pop("clusterconfig.json"), "says no CNI, not cilium"),
    (lambda f: f["releasemanifest.json"]["status"]["components"]["cilium"].update(state="Failed"),
     "the component cilium is Failed, not Installed"),
    (lambda f: f["releasemanifest.json"]["status"]["components"]["calico"].update(state="Installed"),
     "the component calico is Installed, not Skipped"),
    (lambda f: f.pop("releasemanifest.json"), "the component cilium is not known"),
    (lambda f: f.update({"cilium-status.txt": "kube-b OK\nkube-w1 error: no answer\nkube-w2 OK\n"}),
     "the agent of kube-w1 says: error: no answer"),
    (lambda f: f.update({"cilium-status.txt": "kube-b OK\nkube-w1 OK\n"}), "2 of 3 agents said how they are"),
    # the second one had no place while there was one node
    (lambda f: f["pods.json"]["items"].__setitem__(-1, operator("op-2", ready=False)),
     "cilium-operator: 1 of 2 run"),
    (lambda f: f["pods.json"]["items"].pop(), "cilium-operator: 1 of 2 run"),
    # what is left of the other one
    (lambda f: f["pods.json"]["items"].append(pod("node-1", "quay.io/calico/node:v3", namespace="old")),
     "there is something of Calico: old/node-1"),
    (lambda f: f["daemonsets.json"]["items"].append(daemonset("calico-node", namespace="calico-system")),
     "there is something of Calico: DaemonSet calico-system/calico-node"),
])
def test_what_is_not_whole_is_waited_for_and_named(tmp_path, change, why):
    code, level, text = judged(tmp_path, change)
    assert (code, level) == (10, "FAIL") and why in text


# ---------------------------------------------------------------------------
# What a user notices
# ---------------------------------------------------------------------------
def at(second):
    return (BEGIN + datetime.timedelta(seconds=second)).strftime("%Y-%m-%dT%H:%M:%S")


def looks(probe, stop=(), length=100, gap=(), log=True):
    """A look each second. ``stop``: the seconds without an answer; ``gap``: without a look."""
    return "".join("%s.123456789Z%s %s %s\n" % (at(n), " stdout F" if log else "", probe,
                                                "no" if n in stop else "ok")
                   for n in range(length) if n not in gap)


def traffic(directory, change=None, agents="", args=(), probes=ALL, **kwargs):
    names = {"cni-nodes.txt": "".join("%s %s\n" % item for item in NODES.items()), "cni-agents.txt": agents,
             "cni-traefik.txt": "".join(host + "\n" for host in NODES.values())}
    for node in NODES:
        names["cni-probe-%s.txt" % node] = "".join(looks(probe) for probe in ("service", "policy", "guest"))
        names["cni-ingress-%s.txt" % node] = looks("ingress", log=False)
    names.update(change or {})
    base.write(directory, names)
    proc = checks("traffic", directory, "--probes", probes, *args, **kwargs)
    return proc.returncode, said(proc)


def agent(node, second, wait=30):
    """An agent that went away, and the pod that was made then. ``wait``: None = not seen yet."""
    row = "agent uid-%s %s %sZ\n" % (node, NODES[node], at(second))
    return row if wait is None else row + "new-pod uid-%s %s %sZ %s\n" % (
        node, NODES[node], at(second), wait if wait == "never" else at(second + wait) + "Z")


def test_traffic_that_never_stops(tmp_path):
    code, found = traffic(tmp_path, agents="".join(agent(node, 10 * n) for n, node in enumerate(NODES)))
    assert code == 0 and {level for level, _ in found.values()} == {"PASS"}, found
    assert set(found) == {"cni-service", "cni-policy", "cni-ingress", "cni-guest", "cni-new-pod"}
    assert "control 0 s, worker1 0 s, worker2 0 s" in found["cni-policy"][1]
    assert "control 30 s from 23:00:00, worker1 30 s from 23:00:10" in found["cni-new-pod"][1]


def test_each_node_has_its_longest_stop_and_when_it_began(tmp_path):
    seen = looks("service") + looks("policy", stop={5, *range(20, 37)}) + looks("guest")
    code, found = traffic(tmp_path, {"cni-probe-worker1.txt": seen,
                                     "cni-ingress-control.txt": looks("ingress", stop={1, 2}, log=False)})
    assert code == 0
    # until the next look that had an answer
    assert "control 0 s, worker1 17 s from 23:00:20, worker2 0 s" in found["cni-policy"][1]
    assert "worker1 0 s" in found["cni-service"][1] and "control 2 s from 23:00:01" in found["cni-ingress"][1]
    assert found["cni-policy"][1].endswith("worker2 0 s (limit: 300 s)")
    # a node that reboots takes its own traffic with it
    _, found = traffic(tmp_path, args=["--hop"])
    assert found["cni-policy"][1].endswith("worker2 0 s (no limit: only told)")


@pytest.mark.parametrize("probe, file", [("service", "probe"), ("policy", "probe"), ("guest", "probe"),
                                         ("ingress", "ingress")])
def test_a_limit_makes_a_long_stop_red_and_a_hop_has_none(tmp_path, probe, file):
    good = {"probe": ("service", "policy", "guest"), "ingress": ("ingress",)}[file]
    change = {"cni-%s-worker2.txt" % file: "".join(
        looks(name, stop=range(30, 50) if name == probe else ()) for name in good)}
    limits = {probe: 19}
    code, found = traffic(tmp_path, change, limits=limits)
    assert code == 1 and found["cni-" + probe][0] == "FAIL"
    assert "20 s on worker2 is more than 19" in found["cni-" + probe][1]
    assert [name for name, (level, _) in found.items() if level == "FAIL"] == ["cni-" + probe]
    assert traffic(tmp_path, change, limits={probe: 20})[0] == 0
    code, found = traffic(tmp_path, change, limits=limits, args=["--hop"])
    assert code == 0 and "worker2 20 s" in found["cni-" + probe][1]


def test_the_limits_have_room_for_what_the_good_runs_had(tmp_path):
    """The longest of the runs 51877290798 and 51884264761, by node."""
    policy = dict(zip(NODES, (37, 136, 55)))
    change = {"cni-probe-%s.txt" % node: looks("service") + looks("policy", stop=range(10, 10 + wait), length=300) + looks("guest")
              for node, wait in policy.items()}
    agents = "".join(agent(node, 10, wait) for node, wait in zip(NODES, (113, 139, 87)))
    code, found = traffic(tmp_path, change, agents=agents)
    assert code == 0 and {level for level, _ in found.values()} == {"PASS"}, found
    assert {name[4:]: int(text.split("(limit: ")[1].split()[0]) for name, (_, text) in found.items()} == {
        "service": 30, "policy": 300, "ingress": 30, "guest": 30, "new-pod": 300}
    # twice as long, as with a slower line for the images
    change = {"cni-probe-worker1.txt": looks("service") + looks("policy", stop=range(10, 282), length=400) + looks("guest")}
    assert traffic(tmp_path, change, agents=agent("worker1", 10, 278))[0] == 0
    # and none for one that stays away for long
    change = {"cni-probe-worker1.txt": looks("service", stop=range(10, 45)) + looks("policy") + looks("guest")}
    code, found = traffic(tmp_path, change)
    assert code == 1 and "35 s on worker1 is more than 30" in found["cni-service"][1]
    change = {"cni-probe-worker1.txt": looks("service") + looks("policy", stop=range(10, 311), length=400) + looks("guest")}
    code, found = traffic(tmp_path, change, agents=agent("worker1", 10, 301))
    assert code == 1 and "301 s on worker1 is more than 300" in found["cni-policy"][1]
    assert "301 s on worker1 is more than 300" in found["cni-new-pod"][1]


def traefik(*images, namespace="traefik"):
    return json.dumps({"items": [{"metadata": {"namespace": namespace}, "spec": {"containers": [{"image": image}]}}
                                 for image in images] + [pod("other", "quay.io/x:v%d" % len(images))]})


@pytest.mark.parametrize("stop, before, after, code, level, warns", [
    (30, traefik("t:v1"), traefik("t:v2"), 0, "PASS", False),
    (31, traefik("t:v1"), traefik("t:v2"), 0, "PASS", True),
    (300, traefik("t:v1"), traefik("t:v2"), 0, "PASS", True),
    (301, traefik("t:v1"), traefik("t:v2"), 1, "FAIL", False),
    (30, traefik("t:v1"), traefik("t:v1"), 0, "PASS", False),
    (31, traefik("t:v1"), traefik("t:v1"), 1, "FAIL", False),
    # another pod with a new image says nothing
    (31, traefik("t:v1", namespace="x"), traefik("t:v2", namespace="x"), 1, "FAIL", False),
    # not known is not changed
    (31, "", traefik("t:v2"), 1, "FAIL", False), (31, traefik(), traefik("t:v2"), 1, "FAIL", False),
    (31, traefik("t:v1"), "", 1, "FAIL", False), (31, traefik("t:v1"), traefik(), 1, "FAIL", False),
])
def test_the_ingress_may_wait_for_a_new_image_of_traefik(tmp_path, stop, before, after, code, level, warns):
    change = {"cni-ingress-control.txt": looks("ingress", stop=range(10, 10 + stop), length=400, log=False),
              "pods-before.json": before, "pods.json": after}
    rc, found = traffic(tmp_path, change)
    assert (rc, found["cni-ingress"][0]) == (code, level) and "control %d s" % stop in found["cni-ingress"][1]
    assert ("cni-traefik" in found) is warns
    if warns:
        said_level, text = found["cni-traefik"]
        assert said_level == "WARN" and "for %d s, more than the 30 s" % stop in text
        assert text.endswith("Traefik's image changed: t:v1 -> t:v2")
    # for no other probe, and a hop has no limit to go over
    change["cni-probe-control.txt"] = looks("service", stop=range(10, 41)) + looks("policy") + looks("guest")
    assert traffic(tmp_path, change)[1]["cni-service"][0] == "FAIL"
    rc, found = traffic(tmp_path, change, args=["--hop"])
    assert rc == 0 and "cni-traefik" not in found


@pytest.mark.parametrize("args", [(), ("--hop",)])
def test_what_does_not_come_back_is_red_in_a_hop_too(tmp_path, args):
    seen = looks("service", stop=range(80, 100)) + looks("policy") + looks("guest")
    code, found = traffic(tmp_path, {"cni-probe-control.txt": seen}, args=args)
    # it may still come
    assert code == 10 and found["cni-service"][0] == "FAIL"
    assert "it has not come back on control since 23:01:20" in found["cni-service"][1]


@pytest.mark.parametrize("args", [(), ("--hop",)])
def test_what_a_probe_waited_for_at_its_own_start_is_no_stop(tmp_path, args):
    change = {"cni-probe-worker1.txt": looks("service", stop=range(21)) + looks("policy", stop=range(40, 45)) + looks("guest"),
              "cni-ingress-control.txt": looks("ingress", stop=range(21), log=False), "cni-began.txt": at(21) + ".000Z\n"}
    _, found = traffic(tmp_path, change, args=args)
    assert "worker1 0 s" in found["cni-service"][1] and "control 0 s" in found["cni-ingress"][1]
    assert "worker1 5 s from 23:00:40" in found["cni-policy"][1]


def test_the_ingress_is_asked_where_traefik_runs(tmp_path):
    change = {"cni-traefik.txt": NODES["control"] + "\n", "cni-ingress-worker1.txt": "", "cni-ingress-worker2.txt": ""}
    code, found = traffic(tmp_path, change)
    assert (code, found["cni-ingress"][0]) == (0, "PASS")
    assert "for at most: control 0 s (limit: 30 s)" in found["cni-ingress"][1]
    proc = checks("answers", tmp_path, "--probes", ALL)
    assert proc.returncode == 0 and said(proc)["cni-before"][1].endswith("Traefik runs on: control")
    code, found = traffic(tmp_path, {"cni-traefik.txt": ""})
    assert code == 1 and found["cni-ingress"][0] == "FAIL" and "no node to ask" in found["cni-ingress"][1]
    proc = checks("answers", tmp_path, "--probes", ALL)
    assert proc.returncode == 10 and said(proc)["cni-before"] == ("FAIL", "no answer yet: ingress: Traefik runs on no node")


@pytest.mark.parametrize("args, code", [((), 1), (("--hop",), 0)])
def test_a_time_in_which_nobody_looked_is_no_time_without_a_stop(tmp_path, args, code):
    seen = "".join(looks(name, gap=range(20, 60)) for name in ("service", "policy", "guest"))
    got, found = traffic(tmp_path, {"cni-probe-worker1.txt": seen}, args=args)
    assert got == code and found["cni-guest"][0] == ("FAIL" if code else "PASS")
    assert "for 41 s from 23:00:19" in found["cni-guest"][1]
    # one slow look is none of that
    seen = "".join(looks(name, gap=range(20, 45)) for name in ("service", "policy", "guest"))
    assert traffic(tmp_path, {"cni-probe-worker1.txt": seen})[0] == 0


def test_a_node_from_which_nobody_asked_is_red(tmp_path):
    code, found = traffic(tmp_path, {"cni-probe-worker2.txt": ""}, args=["--hop"])
    assert code == 1 and "nobody asked from worker2" in found["cni-policy"][1]
    code, found = traffic(tmp_path, {"cni-nodes.txt": ""})
    assert code == 1 and found["cni-probes"][0] == "FAIL"
    # what cannot get well any more is not waited for, whatever else may still come
    code, _ = traffic(tmp_path, {"cni-probe-worker2.txt": "", "cni-ingress-control.txt": looks(
        "ingress", stop=range(80, 100), log=False)})
    assert code == 1


def test_what_this_run_does_not_have_is_said_and_is_no_pass(tmp_path):
    code, found = traffic(tmp_path, probes="service,policy,ingress")
    assert code == 0
    assert found["cni-guest"] == ("WARN", "not measured: this run has no guest")
    assert found["cni-new-pod"] == ("WARN", "not measured: no agent of Cilium went away")


def test_how_long_a_new_pod_waits(tmp_path):
    three = [agent(node, 10, wait) for node, wait in zip(NODES, (30, 64, 78))]
    code, found = traffic(tmp_path, agents="".join(three))
    level, text = found["cni-new-pod"]
    assert (code, level) == (0, "PASS")
    assert "control 30 s from 23:00:10, worker1 64 s from 23:00:10, worker2 78 s from 23:00:10" in text
    code, found = traffic(tmp_path, agents="".join(three), limits={"new-pod": 70})
    assert code == 1 and "78 s on worker2 is more than 70" in found["cni-new-pod"][1]
    assert traffic(tmp_path, agents="".join(three), limits={"new-pod": 70}, args=["--hop"])[0] == 0
    # of two on one node, the longer one: agents may go away twice
    again = agent("control", 60, 5).replace("uid-", "uid-2-")
    for rows in (three[0] + again, again + three[0]):
        assert "control 30 s from 23:00:10" in traffic(tmp_path, agents=rows)[1]["cni-new-pod"][1]
    # an agent that stayed is said
    _, found = traffic(tmp_path, agents=three[0])
    assert found["cni-new-pod"][1].endswith("The agent did not go away on worker1, worker2")


def test_a_new_pod_that_waits_for_ever_is_red(tmp_path):
    good = agent("control", 10)
    code, found = traffic(tmp_path, agents=good + agent("worker2", 20, "never"))
    assert code == 1 and "made on worker2 at 23:00:20 never got Ready" in found["cni-new-pod"][1]
    assert traffic(tmp_path, agents=good + agent("worker2", 20, "never"), args=["--hop"])[0] == 1
    # while it waits, so does this
    code, found = traffic(tmp_path, agents=good + agent("worker2", 20, None))
    assert code == 10 and "has not been seen Ready" in found["cni-new-pod"][1]
    # in a hop the node that looks may have rebooted in between
    code, found = traffic(tmp_path, agents=good + agent("worker2", 20, None), args=["--hop"])
    assert code == 0 and "Not seen to its end on worker2" in found["cni-new-pod"][1]
    code, found = traffic(tmp_path, agents=agent("worker2", 20, None), args=["--hop"])
    assert (code, found["cni-new-pod"][0]) == (0, "WARN")


def test_every_probe_has_to_answer_before_the_test_begins(tmp_path):
    traffic(tmp_path)
    good = checks("answers", tmp_path, "--probes", ALL)
    assert good.returncode == 0 and said(good)["cni-before"][0] == "PASS"
    (tmp_path / "cni-ingress-worker2.txt").write_text(looks("ingress", stop={99}, log=False))
    proc = checks("answers", tmp_path, "--probes", ALL)
    assert proc.returncode == 10 and said(proc)["cni-before"] == ("FAIL", "no answer yet: ingress from worker2")
    (tmp_path / "cni-probe-control.txt").unlink()
    assert "guest from control" in said(checks("answers", tmp_path, "--probes", ALL))["cni-before"][1]
    (tmp_path / "cni-nodes.txt").unlink()
    assert checks("answers", tmp_path, "--probes", ALL).returncode == 10


# ---------------------------------------------------------------------------
# What is put into the cluster
# ---------------------------------------------------------------------------
def probes(text=None):
    if text is None:
        with open(os.path.join(LAB, "cni-probes.yaml"), encoding="utf-8") as fh:
            text = fh.read()
    return {(doc["kind"], doc["metadata"]["name"]): doc for doc in yaml.safe_load_all(text) if doc}


def test_the_probes_ask_what_is_there():
    found = probes()
    [script] = found["DaemonSet", "probe"]["spec"]["template"]["spec"]["containers"][0]["args"]
    asked = dict(re.findall(r"^look (\w+) .*?(10\.96\.0\.\d+)", script, re.M))
    services = {name: doc["spec"]["clusterIP"] for (kind, name), doc in found.items() if kind == "Service"}
    assert asked == {"service": services["web"], "policy": services["guarded"], "guest": services["guest"]}
    # below 10.96.1.16 Kubernetes gives none by itself; .1 is the API server, .10 the DNS
    assert all(10 < int(ip.rpartition(".")[2]) < 256 for ip in asked.values())
    assert found["Service", "guarded"]["spec"]["internalTrafficPolicy"] == "Local"
    # through Envoy only with an HTTP rule, and only what the probe asks is allowed
    [rule] = found["CiliumNetworkPolicy", "guarded"]["spec"]["ingress"]
    assert rule["fromEndpoints"] == [{"matchLabels": found["DaemonSet", "probe"]["spec"]["selector"]["matchLabels"]}]
    [port] = rule["toPorts"]
    assert port["rules"]["http"] == [{"method": "GET", "path": "/hostname"}]
    [ingress] = found["Ingress", "web"]["spec"]["rules"]
    with open(os.path.join(LAB, "lab-cni.sh"), encoding="utf-8") as fh:
        assert "\nHOST=%s\n" % ingress["host"] in fh.read()


def test_no_pod_of_the_probes_stops_a_drain():
    # a pod without a controller, or with an emptyDir that holds data, does
    assert {kind for kind, _ in probes()} <= {
        "Namespace", "Deployment", "DaemonSet", "Service", "Ingress", "CiliumNetworkPolicy"}
    with open(os.path.join(LAB, "lab-cni-agents.sh"), encoding="utf-8") as fh:
        text = fh.read()
    assert re.findall(r"^kind: (\w+)", text, re.M) == ["ReplicaSet"]


# ---------------------------------------------------------------------------
# lab-cni.sh
# ---------------------------------------------------------------------------
# The three nodes. $C/ok: what the probes find; $C/agents: what the watcher says.
NODES_SSH = r"""#!/bin/bash
[ "$1" = ssh ] || exit 2
name=$2; shift 2
echo "$name $*" >>"$C/calls"
case "$*" in
hostname) echo "kube-$name" ;;
*"-n traefik get pods"*) echo '{"items": [{"spec": {"nodeName": "kube-control"}}]}' ;;
*"get vmi guest"*) [ -e "$C/guest" ] ;;
*"apply -f -"*) cat >>"$C/applied"; echo --- >>"$C/applied" ;;
*"sudo sh -s"*) cat >/dev/null; echo alive; cat "$C/agents" 2>/dev/null; while echo alive; do sleep 0.1; done ;;
*/var/log/pods/*) [ ! -e "$C/gone-$name" ] || exit 255
    cat "$C/log-$name" ;;
*"get daemonsets -A"*) cat "$C/facts/daemonsets.json" ;;
*"get pods -A"*) cat "$C/facts/pods.json" ;;
*"get clusterconfig "*) cat "$C/facts/clusterconfig.json" ;;
*"get releasemanifest "*) cat "$C/facts/releasemanifest.json" ;;
*"cilium-dbg status --brief"*) cat "$C/brief" 2>/dev/null || echo OK ;;
*"logs cilium-bad --previous"*) echo "invalid routing mode" ;;
*"logs cilium-new --previous"*) exit 1 ;;
*"logs cilium-new "*) echo "it starts" ;;
*) echo "unexpected: $*" >&2; exit 1 ;;
esac
"""
CURL = r"""#!/bin/bash
echo "curl $*" >>"$C/curls"
[ ! -e "$C/no-ingress" ] || exit 28
echo web-7c9-x
"""


@pytest.fixture
def three(tmp_path):
    """The real lab-cni.sh on three nodes that a stand-in for lab-cluster.sh answers for."""
    there = tmp_path / "lab"
    there.mkdir()
    for name in ("lab-cni.sh", "lab-cni-checks.py", "lab-cni-agents.sh", "cni-probes.yaml", "cluster-facts.sh",
                 "lab-network.sh", "network.env"):
        (there / name).symlink_to(os.path.join(LAB, name))
    (tmp_path / "bin").mkdir()
    for path, text in ((there / "lab-cluster.sh", NODES_SSH), (tmp_path / "bin" / "curl", CURL)):
        path.write_text(text)
        path.chmod(0o755)
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "nodes").write_text("control\nworker1\nworker2\n")
    facts = cilium_cluster()
    for number, name in enumerate(("control", "worker1", "worker2")):
        (tmp_path / ("log-" + name)).write_text("".join(looks(p) for p in ("service", "policy", "guest")))
        facts["pods.json"]["items"].append(dict(
            pod("cilium-%d" % number, "quay.io/cilium/cilium:v1.20.6"),
            metadata={"namespace": "kube-system", "name": "cilium-%d" % number, "labels": {"k8s-app": "cilium"}},
            spec={"nodeName": "kube-" + name, "containers": [{"image": "quay.io/cilium/cilium:v1.20.6"}]}))
    base.write(tmp_path / "facts", facts)
    yield tmp_path
    cluster.end_children(tmp_path)


def cni(lab, *args, **env):  # noqa: F811
    return subprocess.run([lab / "lab" / "lab-cni.sh", args[0], lab / "out", *args[1:]], capture_output=True, text=True,
                          check=False, timeout=HANG, env=dict(os.environ, **dict(
                              {"ANSWER_TIMEOUT": "30", "CILIUM_TIMEOUT": "30", "BACK_TIMEOUT": "30", "QUIET": "1.5"}, **env),
                              C=str(lab), CLUSTER_DIR=str(lab / "state"), POLL="0.1",
                              PATH="%s:%s" % (lab / "bin", os.environ["PATH"])))


def of_cluster(lab):  # noqa: F811
    return said(SimpleProc((lab / "out" / "evidence" / "cluster" / "checks.txt").read_text()))


class SimpleProc:
    stderr = ""

    def __init__(self, stdout):
        self.stdout = stdout


def test_what_looks_is_there_before_the_test_and_ends_after_it(three):
    (three / "guest").touch()
    (three / "agents").write_text(agent("control", 5).replace("kube-b", "kube-control"))
    proc = cni(three, "before")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert of_cluster(three)["cni-before"] == (
        "PASS", "every node gets an answer from: service, policy, ingress, guest. Traefik runs on: control")
    assert probes((three / "applied").read_text()) == probes()
    # the ingress where Traefik runs, for both of its ports: Traefik may send the first to the second
    asked = (three / "curls").read_text()
    assert "--resolve web.k4all.lab:80:%s --resolve web.k4all.lab:443:%s" % ((cluster.CONTROL,) * 2) in asked
    assert cluster.WORKER1 not in asked and cluster.WORKER2 not in asked
    # what the probes waited for until now is no stop
    began = (three / "out/evidence/cluster/cni-began.txt").read_text()
    assert abs((datetime.datetime.now(datetime.timezone.utc) - datetime.datetime.fromisoformat(
        began.strip().replace("Z", "+00:00"))).total_seconds()) < 60
    assert "alive" not in (three / "out/evidence/cluster/cni-agents.txt").read_text()
    pid = int((three / "state" / "watch" / "pid").read_text())
    os.killpg(pid, 0)
    proc = cni(three, "after")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    found = of_cluster(three)
    assert {name: level for name, (level, _) in found.items()} == dict.fromkeys(
        ("cni-before", "cni", "cni-service", "cni-policy", "cni-ingress", "cni-guest", "cni-new-pod"), "PASS")
    assert "control 30 s" in found["cni-new-pod"][1]
    wait_until(lambda: not [p for p in cluster.children(three) if os.path.exists("/proc/%d/exe" % p)])


def test_a_first_look_right_after_the_install_asks_cilium_only(three):
    proc = cni(three, "first")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    [(name, (level, text))] = of_cluster(three).items()
    assert (name, level) == ("cni-first", "PASS") and "each agent says OK" in text
    assert not (three / "applied").exists() and not (three / "state" / "watch").exists()


def test_a_first_look_at_a_cilium_that_does_not_run_is_red(three):
    (three / "facts" / "daemonsets.json").unlink()
    proc = cni(three, "first", FIRST_TIMEOUT="1")
    assert proc.returncode == 1 and "waiting: cni-first: " in proc.stdout
    level, text = of_cluster(three)["cni-first"]
    assert level == "FAIL" and "no DaemonSet cilium" in text


@pytest.mark.parametrize("command", ["first", "after"])
def test_the_last_words_of_an_agent_that_does_not_run_are_kept(three, command):
    assert cni(three, "before").returncode == 0
    kept = three / "out/evidence/cluster/cilium-agents.log"
    # not when all is well
    assert cni(three, command).returncode == 0 and not kept.exists()
    path = three / "facts" / "pods.json"
    pods = json.loads(path.read_text())
    for name, ready in (("cilium-bad", [False]), ("cilium-new", [False]), ("cilium-fine", [True]), ("cilium-late", [])):
        pods["items"].append(dict(pod(name, "x"), metadata={
            "namespace": "kube-system", "name": name, "labels": {"k8s-app": "cilium"}}, status={
                "containerStatuses": [{"ready": word} for word in ready]}))
    pods["items"].append(dict(pod("web", "x"), status={"containerStatuses": [{"ready": False}]}))
    path.write_text(json.dumps(pods))
    (three / "facts" / "daemonsets.json").write_text('{"items": []}')
    assert cni(three, command, FIRST_TIMEOUT="1", CILIUM_TIMEOUT="1").returncode == 1
    assert kept.read_text() == "## cilium-bad\ninvalid routing mode\n## cilium-new\nit starts\n"


def test_a_cluster_without_a_guest_has_no_probe_of_it(three):
    proc = cni(three, "before")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    applied = probes((three / "applied").read_text())
    assert ("Service", "guest") not in applied and set(applied) | {("Service", "guest")} == set(probes())
    [script] = applied["DaemonSet", "probe"]["spec"]["template"]["spec"]["containers"][0]["args"]
    assert re.findall(r"^look (\w+)", script, re.M) == ["service", "policy"] and script.rstrip().endswith("wait")
    assert cni(three, "after").returncode == 0
    assert of_cluster(three)["cni-guest"][0] == "WARN"


def test_a_user_who_gets_no_answer_before_the_test_ends_it(three):
    (three / "no-ingress").touch()
    proc = cni(three, "before", ANSWER_TIMEOUT="2")
    assert proc.returncode == 1
    level, text = of_cluster(three)["cni-before"]
    assert level == "FAIL" and "ingress from control" in text and "service" not in text


@pytest.mark.parametrize("args", [(), ("--hop",)])
def test_a_cluster_that_is_not_whole_is_red_and_the_traffic_is_told_all_the_same(three, args):
    assert cni(three, "before").returncode == 0
    (three / "brief").write_text("error: cannot reach the agent\n")
    # a node that does not answer keeps the log that it had
    (three / "gone-worker2").touch()
    proc = cni(three, "after", *args, CILIUM_TIMEOUT="2")
    assert proc.returncode == 1
    found = of_cluster(three)
    assert found["cni"][0] == "FAIL" and "the agent of kube-worker1 says: error: cannot reach the agent" in found["cni"][1]
    assert found["cni-policy"][0] == "PASS" and "worker2 0 s" in found["cni-policy"][1]


@pytest.mark.parametrize("args, level", [((), "FAIL"), (("--hop",), "PASS")])
def test_only_a_hop_may_take_the_one_who_looks_with_it(three, args, level):
    assert cni(three, "before").returncode == 0
    (three / "log-worker1").write_text("".join(looks(p, gap=range(20, 60)) for p in ("service", "policy")))
    assert cni(three, "after", *args).returncode == (level == "FAIL")
    assert of_cluster(three)["cni-service"][0] == level


def test_a_fact_that_cannot_be_read_any_more_is_not_the_old_one(three):
    assert cni(three, "before").returncode == cni(three, "after").returncode == 0
    (three / "facts" / "daemonsets.json").unlink()
    assert cni(three, "after", CILIUM_TIMEOUT="1").returncode == 1
    assert "no DaemonSet cilium" in of_cluster(three)["cni"][1]


def test_traffic_that_stays_away_is_red(three):
    assert cni(three, "before").returncode == 0
    (three / "log-worker1").write_text(looks("service") + looks("policy", stop=range(50, 100)))
    proc = cni(three, "after", BACK_TIMEOUT="2")
    assert proc.returncode == 1 and of_cluster(three)["cni-policy"][0] == "FAIL"


def test_traffic_that_stops_when_all_seems_well_is_seen(three):
    assert cni(three, "before").returncode == 0
    (three / "later").write_text(looks("service", stop=range(50, 100)) + looks("policy"))
    # half a second after the last look at the cluster
    ssh = three / "lab" / "lab-cluster.sh"
    ssh.write_text(ssh.read_text().replace(
        '*"cilium-dbg status --brief"*) ', '*"cilium-dbg status --brief"*)\n'
        '    (sleep 0.5; cp "$C/later" "$C/log-worker1") >/dev/null 2>&1 &\n    '))
    assert cni(three, "after", QUIET="2", BACK_TIMEOUT="1").returncode == 1
    assert of_cluster(three)["cni-service"][0] == "FAIL"


def test_the_break_is_one_agent_that_cannot_start_again(three):
    assert cni(three, "break").returncode == 0 and not (three / "applied").exists()
    proc = cni(three, "break", LAB_FAULT="cilium-agent")
    assert proc.returncode == 0 and "worker2" in proc.stdout
    [doc] = [doc for doc in yaml.safe_load_all((three / "applied").read_text()) if doc]
    assert (doc["kind"], doc["metadata"]["namespace"]) == ("CiliumNodeConfig", "kube-system")
    assert doc["spec"]["nodeSelector"] == {"matchLabels": {"kubernetes.io/hostname": "kube-worker2"}}
    assert doc["spec"]["defaults"]["routing-mode"] not in ("native", "tunnel")


@pytest.mark.parametrize("args", [("before", "x"), ("after", "--hops"), ("nonsense",)])
def test_a_wrong_call_is_refused(three, args):
    assert cni(three, *args).returncode == 2 and not (three / "calls").exists()


# ---------------------------------------------------------------------------
# lab-cni-agents.sh
# ---------------------------------------------------------------------------
KUBECTL = r"""#!/bin/bash
echo "kubectl $*" >>"$C/calls"
case "$*" in
*"get pods -l k8s-app=cilium"*) cat "$C/agents" ;;      # not there: no API
"apply -f -") [ ! -e "$C/no-api" ] || { rm "$C/no-api"; exit 1; }
    cat >>"$C/applied"; echo --- >>"$C/applied" ;;
*"get replicaset new-"*) [ ! -s "$C/applied" ] || printf 2026-12-25T23:00:00Z ;;
*"get pods -l new=new-"*) cat "$C/pod" ;;
*"delete replicaset "*) touch "$C/deleted" ;;
*) exit 1 ;;
esac
"""


@pytest.fixture
def control(tmp_path):
    (tmp_path / "kubectl").write_text(KUBECTL)
    (tmp_path / "kubectl").chmod(0o755)
    (tmp_path / "agents").write_text("11111111-a=kube-b= 22222222-b=kube-w1= ")
    (tmp_path / "pod").write_text("False 2026-12-25T23:00:01Z\n")
    with subprocess.Popen(["sh", os.path.join(LAB, "lab-cni-agents.sh")], stdout=subprocess.PIPE, text=True,
                          env=dict(os.environ, C=str(tmp_path), WAIT="5",
                                   PATH="%s:%s" % (tmp_path, os.environ["PATH"]))) as proc:
        yield tmp_path, proc
        proc.stdout.close()     # as a connection that ends
        assert proc.wait(timeout=HANG) != 0
    cluster.end_children(tmp_path)


def row(proc, what):
    # one "alive" a second: a row that does not come is red and not endless
    return next(line for line in itertools.islice(proc.stdout, 40) if line.startswith(what)).split()


def test_a_pod_is_made_where_an_agent_goes_away_and_only_there(control):
    there, proc = control
    assert next(proc.stdout) == next(proc.stdout) == "alive\n" and not (there / "applied").exists()
    (there / "no-api").touch()          # once: it asks again
    (there / "agents").write_text("11111111-a=kube-b= 22222222-b=kube-w1=2026-12-25T23:00:00Z ")
    assert row(proc, "agent")[1:3] == ["22222222-b", "kube-w1"]
    wait_until(lambda: (there / "applied").exists())
    (there / "pod").write_text("True 2026-12-25T23:01:18Z\n")
    assert row(proc, "new-pod") == ["new-pod", "22222222-b", "kube-w1", "2026-12-25T23:00:00Z", "2026-12-25T23:01:18Z"]
    wait_until(lambda: (there / "deleted").exists())
    # once for each agent, however long it takes to go
    [doc] = [doc for doc in yaml.safe_load_all((there / "applied").read_text()) if doc]
    spec = doc["spec"]["template"]["spec"]
    assert spec["nodeSelector"] == {"kubernetes.io/hostname": "kube-w1"} and doc["kind"] == "ReplicaSet"
    assert doc["spec"]["selector"]["matchLabels"] == doc["spec"]["template"]["metadata"]["labels"]
    assert (there / "calls").read_text().count("delete replicaset new-22222222") == 1


def test_an_agent_that_went_between_two_looks_is_seen_too(control):
    there, proc = control       # it has one second to end
    assert next(proc.stdout) == next(proc.stdout) == "alive\n"       # it has looked once
    (there / "agents").rename(there / "away")
    for _ in range(3):          # nobody knows: the control plane does not answer
        assert next(proc.stdout) == "alive\n"
    (there / "away").write_text("11111111-a=kube-b= 33333333-c=kube-w1= ")
    (there / "away").rename(there / "agents")
    assert row(proc, "agent")[1:3] == ["22222222-b", "kube-w1"]
    assert row(proc, "new-pod")[1:3] == ["22222222-b", "kube-w1"]
    assert (there / "calls").read_text().count("get replicaset new-") == (there / "calls").read_text().count(
        "get replicaset new-22222222")


def test_a_pod_that_never_gets_ready_stays_for_its_events(control):
    there, proc = control
    (there / "agents").write_text("11111111-a=kube-b=2026-12-25T23:00:00Z ")
    assert row(proc, "new-pod") == ["new-pod", "11111111-a", "kube-b", "2026-12-25T23:00:00Z", "never"]
    assert row(proc, "alive") == row(proc, "alive") and not (there / "deleted").exists()


def test_the_pod_of_one_node_does_not_wait_for_the_one_of_another(control):
    there, proc = control
    (there / "agents").write_text("11111111-a=kube-b=2026-12-25T23:00:00Z 22222222-b=kube-w1=2026-12-25T23:00:00Z ")
    rows = [next(line for line in proc.stdout if line != "alive\n").split()[:2] for _ in range(4)]
    assert sorted(rows[:2]) == [["agent", "11111111-a"], ["agent", "22222222-b"]]
    assert sorted(rows[2:]) == [["new-pod", "11111111-a"], ["new-pod", "22222222-b"]]


# ---------------------------------------------------------------------------
# The scenarios
# ---------------------------------------------------------------------------
# In place of lab-cni.sh: that it was asked, and by whom. What it says is of the tests above.
RECORD = r"""#!/bin/bash
echo "cni $1${3:+ $3}" >>"$C/calls"
echo "$LAB_CNI" >>"$C/cni"
mkdir -p "$2/evidence/cluster"
[ ! -e "$C/cni-$1-fails" ] || { printf 'FAIL %-18s broken\n' cni >>"$2/evidence/cluster/checks.txt"; exit 1; }
[ ! -e "$C/cni-$1-dies" ] || exit 1
[ "$1" != after ] || printf 'PASS %-18s whole\n' cni >>"$2/evidence/cluster/checks.txt"
[ "$1" = before ] || exit 0
mkdir -p "$CLUSTER_DIR/watch"
setsid sleep 600 >/dev/null 2>&1 &
echo $! | tee "$C/watch" >"$CLUSTER_DIR/watch/pid"
"""
XORRISO = r"""#!/bin/bash
echo "xorriso $*" >>"$C/calls"
cp "$C/iso-kickstart" "${@: -1}"
"""


def recorded(lab):  # noqa: F811
    for path, text in ((lab / "tests" / "lab" / "lab-cni.sh", RECORD), (lab / "bin" / "xorriso", XORRISO),
                       (lab / "bin" / "qemu-system-x86_64", "#!/bin/bash\n")):       # as on a runner
        path.write_text(text)
        path.chmod(0o755)
    # what the install of a node was given
    fake = lab / "tests" / "test-iso-install.sh"
    fake.write_text(fake.read_text().replace("#!/bin/bash\n", "#!/bin/bash\necho \"ks $SSH_HOST ${KS_FILE:-its own} "
                                             "${HTTP_PORT:-any}\" >>\"$C/calls\"\n[ -z \"${KS_FILE:-}\" ] || "
                                             "cp \"$KS_FILE\" \"$C/ks-$SSH_HOST\"\n", 1))
    (lab / "iso-kickstart").write_text(bootstrap_kickstart())
    return lab


def order(lab):  # noqa: F811
    """The steps, as they came."""
    words = {"cni ": lambda line: line, "check ": lambda line: "check", "ssh": lambda line: next(
        (word for word in ("targetRelease", "k4all-upgrade run") if word in line), None)}
    found = [name(line) for line in (lab / "calls").read_text().splitlines()
             for word, name in words.items() if line.startswith(word)]
    return [name for number, name in enumerate(found) if name and (not number or found[number - 1] != name)]


def test_only_the_first_node_is_installed_with_the_word_cilium(lab):  # noqa: F811
    proc = cluster.install(recorded(lab), LAB_CNI="cilium")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    given = {line.split()[0]: line.split()[1:] for line in cluster.calls(lab, "ks")}
    assert given[CONTROL][0].endswith("/cilium.ks") and given[CONTROL][1] == "8098"
    assert given[WORKER1] == given[cluster.WORKER2] == ["its", "own", "any"]
    assert (lab / ("ks-" + CONTROL)).read_text() == checks("kickstart", stdin=bootstrap_kickstart()).stdout
    [asked] = cluster.calls(lab, "xorriso")
    assert "/iso/bootstrap.iso -extract /osbuild.ks " in asked
    assert order(lab) == ["cni first", "check", "cni before", "cni after"]
    got = cluster.result(lab)
    assert (got["cni"], got["passed"]) == ("cilium", True)
    assert ("cluster", "cni") in {(check["node"], check["name"]) for check in got["checks"]}


@pytest.mark.parametrize("env", [{}, {"LAB_CNI": "calico"}])
@pytest.mark.parametrize("scenario", ["install", "hop"])
def test_a_cluster_with_calico_sees_nothing_of_all_this(lab, scenario, env):  # noqa: F811
    proc = getattr(cluster, scenario)(recorded(lab), **env)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert {line.split(" ", 1)[1] for line in cluster.calls(lab, "ks")} == {"its own any"}
    assert not cluster.calls(lab, "cni") and not cluster.calls(lab, "xorriso")
    assert "cni" not in cluster.result(lab) and "ilium" not in proc.stdout


def test_a_sync_with_calico_sees_nothing_of_it_either(world):  # noqa: F811
    proc = base.sync(recorded(world), LAB_CNI="calico")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not cluster.calls(world, "cni") and "cni" not in cluster.result(world)


def test_an_iso_with_another_kickstart_installs_nothing(lab):  # noqa: F811
    recorded(lab)
    (lab / "iso-kickstart").write_text("%addon com_k4all_installer --role=bootstrap\n%end\n")
    assert cluster.install(lab, LAB_CNI="cilium").returncode == 1
    assert cluster.calls(lab, "install") == []
    assert any("no kickstart that could ask for Cilium" in why for why in cluster.result(lab)["failures"])


@pytest.mark.parametrize("step, steps", [
    ("first", ["cni first"]),            # at once, not after the long waits of the node checks
    ("before", ["cni first", "check", "cni before"]),
    ("after", ["cni first", "check", "cni before", "cni after"])])
def test_an_install_whose_cilium_is_not_well_is_red(lab, step, steps):  # noqa: F811
    recorded(lab)
    (lab / ("cni-%s-fails" % step)).touch()
    assert cluster.install(lab, LAB_CNI="cilium").returncode == 1
    assert order(lab) == steps and cluster.result(lab)["failures"] == ["cluster: FAIL cni                broken"]


def test_a_hop_with_cilium(lab):  # noqa: F811
    proc = cluster.hop(recorded(lab), LAB_CNI="cilium")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    # around the hop, and before the checks of the nodes
    assert order(lab) == ["cni first", "cni before", "targetRelease", "cni after --hop", "check"]
    assert cluster.result(lab)["cni"] == "cilium" and set((lab / "cni").read_text().split()) == {"cilium"}
    # and nothing that looked stays behind, whatever ended the run
    assert not os.path.exists("/proc/%s/exe" % (lab / "watch").read_text().strip())


def test_the_log_says_when_each_step_began_and_how_long_it_may_take(lab):  # noqa: F811
    (recorded(lab) / "cni-before-fails").touch()
    proc = cluster.install(lab, LAB_CNI="cilium")
    clock = r"^\d\d:\d\d:\d\d "
    began = re.findall(clock + r"== (.*): begins, at most (\d+) s$", proc.stdout, re.M)
    assert [name for name, _ in began] == ["cluster up", "cni first", "cluster check", "cni before", "cluster logs"]
    assert dict(began)["cni before"] == "900"
    ended = dict(re.findall(clock + r"== (.*): ended after \d+ s, exit code (\d+)$", proc.stdout, re.M))
    assert ended == dict({name: "0" for name, _ in began}, **{"cni before": "1"})


@pytest.mark.parametrize("run", [cluster.install, cluster.hop])
def test_a_step_that_says_nothing_is_no_good_one(lab, run):  # noqa: F811
    (recorded(lab) / "cni-after-dies").touch()
    assert run(lab, LAB_CNI="cilium").returncode == 1 and cluster.result(lab)["passed"] is False


def test_the_steps_with_cilium_take_no_time_that_a_hop_has_not():
    with open(os.path.join(LAB, "lab-hop.sh"), encoding="utf-8") as fh:
        text = fh.read()
    sums = dict(re.findall(r"^(BEFORE_HOP|AFTER_HOP)=\$\(\((.*)\)\)$", text, re.M))
    begin = text.index("\nif limited")
    for step, name in (("cni before", "BEFORE_HOP"), ("cni after", "AFTER_HOP")):
        # each ends when the steps before it had to
        given = set(re.findall(r'limited "\$(\w+)"', text[begin:text.index(step + " ", begin)]))
        whole = sums[name].replace("BEFORE_HOP", sums["BEFORE_HOP"])
        assert given == set(whole.split(" + "))
        assert re.search(r"SCENARIO_TIMEOUT=\$%s with_cilium within \d+ %s" % (name, step), text)


@pytest.mark.parametrize("script", ["lab-install.sh", "lab-hop.sh", "lab-sync.sh"])
def test_the_limits_of_the_steps_leave_time_for_what_they_wait_for(script):
    with open(os.path.join(LAB, "lab-cni.sh"), encoding="utf-8") as fh:
        inside = {name: int(limit) for name, limit in re.findall(r"^([A-Z]+(?:_TIMEOUT)?)=\"\$\{\w+:-(\d+)\}", fh.read(), re.M)}
    with open(os.path.join(LAB, script), encoding="utf-8") as fh:
        text = fh.read()
    names = dict(re.findall(r"(CNI_\w*TIMEOUT)=\"\$\{\w+:-(\d+)", text))
    limits = {step: int(names.get(limit, limit)) for limit, step in re.findall(
        r'(?:within|limited) "?\$?(\w+)"? cni (first|before|after)', text)}
    # the first look takes its time from the install
    assert re.search(r'^if (?:limited|within) "\$UP_TIMEOUT" cluster up .*\\\n'
                     r' +&& SCENARIO_TIMEOUT=\$UP_TIMEOUT with_cilium within \d+ cni first "\$OUT"', text, re.M)
    assert limits["first"] > inside["FIRST_TIMEOUT"] + 60
    assert limits["before"] > inside["ANSWER_TIMEOUT"] + 60
    assert limits["after"] > sum(inside[name] for name in ("CILIUM_TIMEOUT", "BACK_TIMEOUT", "QUIET")) + 300


def test_a_sync_with_cilium(world):  # noqa: F811
    recorded(world)
    proc = base.sync(world, LAB_CNI="cilium")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert order(world) == ["cni first", "cni before", "cni break", "k4all-upgrade run", "cni after"]
    assert cluster.result(world)["cni"] == "cilium"


def test_a_sync_that_goes_wrong_says_what_it_did_to_cilium(world):  # noqa: F811
    recorded(world)
    (world / "answers").write_text("hold")
    assert base.sync(world, LAB_CNI="cilium").returncode == 1
    assert order(world)[-1] == "cni after"
    assert any(check["name"] == "cni" for check in cluster.result(world)["checks"])


def test_a_sync_that_breaks_cilium_is_red(world):  # noqa: F811
    recorded(world)
    (world / "cni-after-fails").touch()
    assert base.sync(world, LAB_CNI="cilium").returncode == 1
    got = cluster.result(world)
    # the sync was good, and all its checks ran
    assert got["failures"] == ["cluster: FAIL cni                broken"] and got["sync_seconds"] is not None


def test_the_hop_before_a_sync_has_its_cni_too(world):  # noqa: F811
    recorded(world)
    proc = base.sync(world, START, LAB_CNI="cilium")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    got = cluster.result(world)
    assert (got["cni"], got["hop"]["cni"]) == ("cilium", "cilium")


def test_a_cluster_with_cilium_starts_from_golden_disks_of_its_own(golden, world):  # noqa: F811
    recorded(world)
    # those with Calico are there too, and are not these
    workloads.golden_set(world, IMAGE + "/lab-2node/none", workloads.ASSETS.replace("v2.7.6", IMAGE))
    directory = golden(IMAGE + "/lab-2node/none-cilium")
    proc = base.sync(world, LAB_CNI="cilium")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert installed(world) == []
    assert all("-b %s/" % directory in call for call in cluster.calls(world, "qemu-img"))
    assert cluster.result(world)["golden"]["set"] == IMAGE + "/lab-2node/none-cilium"


def test_the_key_of_a_set_says_its_network():
    """Its disks are of a cluster with that one, whatever the folder is called."""
    keys = [workloads.GOLDEN.make_key(workloads.SET + end, workloads.ASSETS.splitlines()) for end in ("", "-cilium")]
    # the sets of labs from before Cilium stay good
    assert set(keys[0]) == {"format", "release", "size", "workloads", "isos"}
    assert keys[1] == {**keys[0], "cni": "cilium"}


@pytest.mark.parametrize("end, given", [("", "its own any"), ("-cilium", "cilium.ks 8098")])
def test_a_set_is_made_of_a_cluster_with_its_network(ceph_world, end, given):  # noqa: F811
    name = workloads.SET + end
    # whatever the lab's owner has in the environment
    proc = workloads.make(recorded(ceph_world), name, LAB_CNI="calico" if end else "cilium")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    [control] = [call for call in cluster.calls(ceph_world, "ks") if call.startswith(CONTROL)]
    assert control.endswith(given)
    disks = {path.name for path in (ceph_world / "golden-new" / name).iterdir()}
    assert {"golden.json", "control.disk.qcow2", "worker2.data.qcow2"} <= disks       # with Ceph too
    assert not cluster.calls(ceph_world, "cni")          # no probe stays in a cluster that waits for weeks


def test_golden_disks_of_the_other_network_are_not_used(golden, world):  # noqa: F811
    recorded(world)
    golden(IMAGE + "/lab-2node/none")
    proc = base.sync(world, LAB_CNI="cilium")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(cluster.calls(world, "install")) == 2
    assert "there are no golden disks of v2.8.0/lab-2node/none-cilium" in cluster.result(world)["golden"]["reason"]
