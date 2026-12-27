"""The lab on a cluster with three control planes behind kube-vip (k4all#437), offline: the
kickstart, the one who looks (lab-control-look.py), the judge of what was seen
(lab-control-checks.py), the script between them (lab-control.sh), and the scenarios."""

import base64
import datetime
import json
import os
import re
import shutil
import socket
import subprocess
import sys

import pytest
import yaml

import test_lab_cilium as cilium
import test_lab_cluster as cluster
import test_lab_sync as base
import test_lab_workflow as workflow
from conftest import HANG, REPO, wait_until
from test_lab_cilium import bootstrap_kickstart, recorded, said
from test_lab_sync import lab, world  # noqa: F401
from test_lab_workloads import world as ceph_world  # noqa: F401

LAB = os.path.join(REPO, "bootc", "tests", "lab")
CHECKS = os.path.join(LAB, "lab-control-checks.py")
LOOK = os.path.join(LAB, "lab-control-look.py")
SIZE = "lab-3control"
API = "10.213.77.10"
NAMES = ("control", "control2", "control3")
AT = {"control": "10.213.77.11", "control2": "10.213.77.12", "control3": "10.213.77.13"}
# In the years to come: lab-control.sh counts nothing from before it began.
BEGIN = datetime.datetime(2099, 12, 25, 23, 0, 0, tzinfo=datetime.timezone.utc)
SERIES = [("api", "answers"), ("api", "ready")] + [
    (name, what) for name in NAMES for what in ("on", "etcd", "whole", "ingress")]


def checks(*args, stdin="", limits=None):
    """lab-control-checks.py ARGS. ``limits``: other values of its constants"""
    program = [CHECKS] if limits is None else ["-c", (
        "import runpy, sys; names = runpy.run_path(%r); names['main'].__globals__.update(%r); "
        "sys.exit(names['main'](sys.argv[1:]))" % (CHECKS, limits))]
    return subprocess.run([sys.executable, *program, *map(str, args)], input=stdin, capture_output=True,
                          text=True, check=False, timeout=HANG)


# ---------------------------------------------------------------------------
# The choice, as an admin makes it
# ---------------------------------------------------------------------------
def test_the_kickstart_of_the_bootstrap_iso_asks_for_kube_vip_and_for_nothing_else():
    ours = bootstrap_kickstart()
    proc = checks("kickstart", API + "/24", stdin=ours)
    assert proc.returncode == 0, proc.stderr
    new, onerror = proc.stdout.split("\n\n%onerror\n")
    changed = [(old, new) for old, new in zip(ours.rstrip().splitlines(), new.splitlines()) if old != new]
    assert len(changed) == 2 and len(ours.rstrip().splitlines()) == len(new.splitlines())
    # both: the installer installs nothing with one alone (k4all-anaconda-addon/tests/test_iso_kickstarts.py)
    assert changed[0][1] == changed[0][0].replace(
        "--ha=none", "--ha=kubevip --api-control-endpoint=%s --api-control-endpoint-subnet=24" % API)
    assert "/tmp/anaconda.log" in onerror and "} >/dev/ttyS0 2>&1\n%end\n" in onerror
    assert changed[1][1] == changed[1][0].replace('"none"', '"kubevip"') and '"ha"' in changed[1][0]
    body = re.search(r"%addon com_k4all_installer [^\n]*\n(.*?)\n%end", proc.stdout, re.S)[1]
    assert json.loads(body)["cluster"]["ha"] == {"type": "kubevip"}


def test_the_two_choices_go_together():
    first = cilium.checks("kickstart", stdin=bootstrap_kickstart()).stdout
    proc = checks("kickstart", API + "/24", stdin=first)
    assert proc.returncode == 0 and "--cni=cilium --ha=kubevip --api-control-endpoint=%s " % API in proc.stdout


def test_an_address_without_its_network_gives_no_kickstart():
    proc = checks("kickstart", API, stdin=bootstrap_kickstart())
    assert proc.returncode == 2 and proc.stdout == "" and "%s/24" % API in proc.stderr


@pytest.mark.parametrize("change", [
    lambda text: text.replace("--ha=none", ""), lambda text: text.replace("--ha=none", "--ha=kubevip"),
    lambda text: text.replace('"ha": { "type": "none" }', '"ha": {}'), lambda text: text + text, lambda text: ""])
def test_a_kickstart_that_is_another_one_gives_no_cluster_without_kube_vip_in_silence(change):
    proc = checks("kickstart", API + "/24", stdin=change(bootstrap_kickstart()))
    assert proc.returncode == 1 and proc.stdout == "" and "not once" in proc.stderr


# ---------------------------------------------------------------------------
# Is it that cluster?
# ---------------------------------------------------------------------------
def ready(kind, name, good=True, **metadata):
    return {"kind": kind, "metadata": dict(metadata, name=name),
            "status": {"conditions": [{"type": "Ready", "status": str(good)}]}}


def kube_vip(host, tag="v1.3.3", good=True):
    return dict(ready("Pod", "kube-vip-" + host, good, namespace="kube-system"),
                spec={"nodeName": host, "containers": [{"image": "ghcr.io/kube-vip/kube-vip:" + tag}]})


def whole_cluster():
    hosts = ["kube-" + name for name in NAMES]
    return {"control-nodes.json": {"items": [
        ready("Node", host, labels={"node-role.kubernetes.io/control-plane": ""}) for host in hosts]},
        "control-pods.json": {"items": [kube_vip(host) for host in hosts]},
        "control-config.json": {"spec": {"cluster": {"ha": {"type": "kubevip", "apiControlEndpoint": API}}}},
        "control-manifest.json": {"spec": {"components": {"kube-vip": {"version": "v1.3.3"}}}},
        "etcd-members.json": {"members": [{"ID": n, "name": host} for n, host in enumerate(hosts)]},
        "etcd-health.json": [{"endpoint": "https://%s:2379" % AT[name], "health": True} for name in NAMES],
        "control-lease.json": {"spec": {"holderIdentity": "kube-control2"}}}


def judged(tmp_path, change=lambda facts: None):
    facts = whole_cluster()
    change(facts)
    base.write(tmp_path, facts)
    proc = checks("cluster", tmp_path, "--api", API)
    return proc.returncode, said(proc)["controls"]


def test_a_whole_cluster_with_three_control_planes(tmp_path):
    code, (level, text) = judged(tmp_path)
    assert (code, level) == (0, "PASS"), text
    assert "kube-vip v1.3.3 on each" in text and "%s is at kube-control2" % API in text


@pytest.mark.parametrize("change, why", [
    (lambda facts: facts["control-nodes.json"]["items"].pop(), "2 Ready control planes, not 3"),
    (lambda facts: facts["control-nodes.json"]["items"][1]["metadata"]["labels"].clear(), "2 Ready control planes"),
    (lambda facts: facts["control-nodes.json"]["items"][1].pop("status"), "2 Ready control planes"),
    (lambda facts: facts["control-config.json"]["spec"]["cluster"]["ha"].update(type="none"), "says none"),
    (lambda facts: facts["control-config.json"]["spec"]["cluster"]["ha"].update(apiControlEndpoint="10.0.0.1"), "10.0.0.1"),
    (lambda facts: facts["control-pods.json"]["items"].pop(), "kube-vip on kube-control3: none, not v1.3.3"),
    (lambda facts: facts["control-pods.json"].update(items=[kube_vip("kube-" + name, "v1.3.2") for name in NAMES]),
     "kube-vip on kube-control: v1.3.2, not v1.3.3"),
    (lambda facts: facts["control-pods.json"]["items"].__setitem__(0, kube_vip("kube-control", good=False)), "not ready"),
    (lambda facts: facts["etcd-members.json"]["members"].pop(), "the voting members of etcd: kube-control, kube-control2"),
    (lambda facts: facts["etcd-members.json"]["members"][2].update(isLearner=True), "the voting members of etcd"),
    (lambda facts: facts["etcd-members.json"]["members"][2].update(name=""), "the voting members of etcd"),
    (lambda facts: facts["etcd-members.json"]["members"].append({"name": "kube-old"}), "kube-old"),
    (lambda facts: facts["etcd-health.json"][1].update(health=False), "2 healthy members of etcd, not 3"),
    (lambda facts: facts["etcd-health.json"].pop(), "2 healthy members of etcd"),
    (lambda facts: facts["control-lease.json"]["spec"].update(holderIdentity=""), "no node has the address")] + [
    (lambda facts, name=name: facts.update({name: ""}), "") for name in whole_cluster()])
def test_what_is_not_whole_is_waited_for_and_named(tmp_path, change, why):
    code, (level, text) = judged(tmp_path, change)
    assert (code, level) == (10, "FAIL") and why in text, text


# ---------------------------------------------------------------------------
# What was seen from outside
# ---------------------------------------------------------------------------
def at(second):
    return (BEGIN + datetime.timedelta(seconds=second)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def clock(second):
    return at(second)[11:19]


def reboot(name, first, last, port=None):
    """The stops of a node that is off from FIRST to LAST. PORT: when etcd runs again"""
    return {(name, "on"): [(first, last)], (name, "etcd"): [(first, port or last + 5)],
            (name, "whole"): [(first, (port or last + 5) + 20)], (name, "ingress"): [(first, last + 40)]}


GOOD_HOP = {("api", "answers"): [(100, 118)], ("api", "ready"): [(100, 120)],
            **reboot("control", 100, 220), **reboot("control2", 400, 520), **reboot("control3", 700, 820)}


def seen(directory, stops=None, args=("--hop",), length=1000, gone=(), late=None, limits=None, facts=None, names=NAMES):
    """The checks after LENGTH seconds with a look each second. STOPS: {(who, what): [(first, last)]}.
    GONE: seconds without a row. LATE: {(who, what): the second of its first row}"""
    rows = []
    for key in SERIES:
        no = {second for first, last in (stops or {}).get(key, ()) for second in range(first, last)}
        rows += ["%s %s %s %s\n" % (at(second), *key, "no" if second in no else "ok")
                 for second in range((late or {}).get(key, 0), length) if second not in gone]
    base.write(directory, dict({"control-looks.txt": "".join(rows), "control-began.txt": at(0) + "\n",
                                "control-hosts.txt": "".join("%s kube-%s\n" % (name, name) for name in names)}, **(facts or {})))
    proc = checks("looks", directory, "--api", API, "--now", at(length), *args, limits=limits)
    found = said(proc)
    assert list(found) == ["api-address", "etcd-members", "ingress-nodes"]
    return proc.returncode, found


def only(found, name, *words):
    """That check alone is red, with these words"""
    assert {each for each, (level, _) in found.items() if level == "FAIL"} == {name}, found
    for word in words:
        assert word in found[name][1], found[name][1]


@pytest.mark.parametrize("args", [(), ("--hop",)])
def test_what_never_stops(tmp_path, args):
    code, found = seen(tmp_path, args=args)
    assert code == 0 and {level for level, _ in found.values()} == {"PASS"}, found
    assert "did not answer for at most 0 s at a time, in 0 stops" in found["api-address"][1]


def test_a_good_hop_says_how_long_each_thing_was_away(tmp_path):
    code, found = seen(tmp_path, GOOD_HOP)
    assert code == 0 and {level for level, _ in found.values()} == {"PASS"}, found
    assert found["api-address"][1] == (
        "the API at %s did not answer for at most 18 s at a time from %s, in 1 stops; and was not ready for at most "
        "20 s at a time from %s, in 1 stops (limit: 40 s)" % (API, clock(100), clock(100)))
    assert "never two members at the same time: control away for at most 125 s from %s, slow for at most 0 s, control2" % (
        clock(100)) in found["etcd-members"][1]
    assert found["ingress-nodes"][1].startswith(
        "no answer for at most: control 40 s, and the node was off for 120 s, control2 40 s, and")


@pytest.mark.parametrize("what, words", [("answers", "gave no answer for 41 s"), ("ready", "was not ready for 41 s")])
def test_an_address_that_is_away_for_too_long_is_red(tmp_path, what, words):
    code, found = seen(tmp_path, {("api", what): [(300, 341)]})
    assert code == 1
    only(found, "api-address", words, "more than 40")
    assert seen(tmp_path, {("api", what): [(300, 340), (400, 440)]})[0] == 0      # each at a time


@pytest.mark.parametrize("first, code", [(970, 10), (900, 1)])
def test_an_address_that_does_not_come_back_is_red_and_waited_for_only_while_it_may(tmp_path, first, code):
    got, found = seen(tmp_path, {("api", "answers"): [(first, 1000)]}, args=())
    assert got == code
    only(found, "api-address", "it gave no answer since " + clock(first))


def test_two_members_away_at_the_same_time_are_red(tmp_path):
    away = {("control2", "etcd"): [(300, 330)], ("control2", "whole"): [(300, 340)],
            ("control3", "etcd"): [(320, 350)], ("control3", "whole"): [(320, 360)]}
    code, found = seen(tmp_path, away)
    assert code == 1
    only(found, "etcd-members", "two of three members were away at the same time, control2 and control3, for 10 s from " + clock(320))
    assert "never two members" not in found["etcd-members"][1]


def test_two_looks_that_failed_are_no_two_members(tmp_path):
    stops = {("control2", "etcd"): [(300, 302)], ("control3", "etcd"): [(300, 302)]}
    code, found = seen(tmp_path, stops)
    assert code == 0 and "control2 away for at most 0 s" in found["etcd-members"][1]


def test_the_next_node_has_to_wait_until_the_last_member_is_up_to_date(tmp_path):
    # its port is open again, and it answers nobody yet
    stops = {**GOOD_HOP, ("control", "whole"): [(100, 401)]}
    code, found = seen(tmp_path, stops)
    assert code == 1
    only(found, "etcd-members", "the member of control2 went away at %s, and that of control, back since %s, was not up to date yet" % (
        clock(400), clock(225)))
    # one good look is enough: then it was up to date
    stops[("control", "whole")] = [(100, 399)]
    assert seen(tmp_path, stops)[0] == 0


@pytest.mark.parametrize("what", ["etcd", "whole"])
def test_a_member_that_does_not_come_back_is_red(tmp_path, what):
    code, found = seen(tmp_path, {("control3", what): [(700, 1000)]})
    assert code == 10
    only(found, "etcd-members", "the member of control3 is not back")


def test_a_member_that_goes_without_a_hop_is_told(tmp_path):
    stops = {("control2", "etcd"): [(300, 330)], ("control2", "whole"): [(300, 340)]}
    code, found = seen(tmp_path, stops, args=())
    assert code == 0 and found["etcd-members"][0] == "WARN"
    assert "a member went away and nothing asked it to: control2" in found["etcd-members"][1]
    assert seen(tmp_path, stops)[1]["etcd-members"][0] == "PASS"


def test_a_slow_etcd_is_told_and_not_red(tmp_path):
    # what one control plane shows as a stop of the API (#401)
    code, found = seen(tmp_path, {**GOOD_HOP, ("control3", "whole"): [(300, 312), (700, 845)]})
    assert code == 0 and "control3 away for at most 125 s from %s, slow for at most 12 s" % clock(700) in found["etcd-members"][1]


@pytest.mark.parametrize("args, stop, code", [((), 30, 0), ((), 31, 1), (("--hop",), 300, 0), (("--hop",), 301, 1)])
def test_the_ingress_of_a_node_that_is_on_has_a_limit(tmp_path, args, stop, code):
    got, found = seen(tmp_path, {("control2", "ingress"): [(100, 100 + stop)]}, args=args)
    assert got == code
    if code:
        only(found, "ingress-nodes", "the ingress of control2 gave no answer for %d s, more than %d" % (stop, stop - 1))


def test_the_time_in_which_a_node_is_off_counts_only_without_a_hop(tmp_path):
    stops = {("control2", "on"): [(100, 300)], ("control2", "ingress"): [(100, 500)]}
    assert seen(tmp_path, stops)[0] == 0
    code, found = seen(tmp_path, stops, args=())
    assert code == 1
    only(found, "ingress-nodes", "for 400 s, more than 30")


def test_a_node_that_is_off_for_long_in_a_hop_is_red(tmp_path):
    code, found = seen(tmp_path, {("control2", "on"): [(100, 701)], ("control2", "ingress"): [(100, 710)]})
    assert code == 1
    only(found, "ingress-nodes", "control2 was off for 601 s from %s, more than 600" % clock(100))


def test_two_nodes_without_an_ingress_at_the_same_time_are_red(tmp_path):
    def both(last):
        return {("control", "ingress"): [(100, 200)], ("control2", "ingress"): [(139, last)]}
    assert seen(tmp_path, both(199))[0] == 0
    code, found = seen(tmp_path, both(300))
    assert code == 1
    only(found, "ingress-nodes", "the ingress of two nodes, control and control2, gave no answer at the same time for 61 s", "more than 60")


def test_an_ingress_that_does_not_come_back_is_red(tmp_path):
    code, found = seen(tmp_path, {("control3", "ingress"): [(980, 1000)]}, args=())
    assert code == 10
    only(found, "ingress-nodes", "the ingress of control3 is not back")


def test_a_new_image_of_traefik_has_the_time_of_a_download(tmp_path):
    def pods(tag):
        return {"items": [{"metadata": {"namespace": "traefik", "name": "traefik-x"}, "spec": {"containers": [{"image": "traefik:" + tag}]}}]}
    stops = {("control", "ingress"): [(100, 300)], ("control2", "ingress"): [(300, 500)]}
    for new, code in (("v3.6", 0), ("v3.5", 1)):
        assert seen(tmp_path, stops, args=(), facts={"control-pods-before.json": pods("v3.5"), "control-pods.json": pods(new)})[0] == code


@pytest.mark.parametrize("key, name", [(key, {
    "answers": "api-address", "ready": "api-address", "etcd": "etcd-members", "whole": "etcd-members",
    "ingress": "ingress-nodes", "on": "ingress-nodes"}[key[1]]) for key in SERIES])
def test_each_look_that_nobody_made_is_red(tmp_path, key, name):
    # never, and late
    for late, words in ((1000, "nobody looked at"), (31, "for 31 s from " + clock(0))):
        code, found = seen(tmp_path, late={key: late})
        assert code == 1
        only(found, name, words)
    assert seen(tmp_path, late={key: 30})[0] == 0


@pytest.mark.parametrize("args", [(), ("--hop",)])
def test_a_time_in_which_nobody_looked_is_red_in_a_hop_too(tmp_path, args):
    # the one who looks is on no node
    code, found = seen(tmp_path, args=args, gone=range(500, 531))
    assert code == 1 and {level for level, _ in found.values()} == {"FAIL"}
    assert all("nobody looked at" in text and "for 32 s from " + clock(499) in text for _, text in found.values())
    assert seen(tmp_path, args=args, gone=range(500, 529))[0] == 0


def test_the_one_who_looks_and_ends_early_is_red(tmp_path):
    code, found = seen(tmp_path, gone=range(960, 1000))
    assert code == 10 and all("nobody looks at" in text for _, text in found.values())


@pytest.mark.parametrize("facts", [{"control-began.txt": ""}, {"control-hosts.txt": ""}, {"control-looks.txt": ""}])
def test_a_missing_fact_is_no_good_one(tmp_path, facts):
    seen(tmp_path)
    base.write(tmp_path, facts)
    proc = checks("looks", tmp_path, "--api", API, "--now", at(1000), "--hop")
    assert proc.returncode == 1 and "FAIL" in proc.stdout and "Traceback" not in proc.stderr


def test_what_came_before_the_beginning_does_not_count(tmp_path):
    seen(tmp_path, {("api", "answers"): [(0, 200)], ("control2", "etcd"): [(0, 200)], ("control3", "etcd"): [(0, 200)]})
    base.write(tmp_path, {"control-began.txt": at(200)})
    assert checks("looks", tmp_path, "--api", API, "--now", at(1000)).returncode == 0


def test_the_limits_are_on_purpose():
    # The reasons are beside them.
    with open(CHECKS, encoding="utf-8") as fh:
        text = fh.read()
    for limit in ("API_LIMIT = 40\n", "BLIP = 3\n", "INGRESS_LIMIT, MOVED_LIMIT = 30, 300\n", "TWO_LIMIT = 60\n", "HOP_OFF = 600 "):
        assert "\n" + limit in text
    # kube-vip's own times, from which the first one comes
    with open(os.path.join(REPO, "bootc", "overlay", "usr", "local", "bin", "k4all-upgrade"), encoding="utf-8") as fh:
        tool = fh.read()
    assert '"vip_leaseduration", "value": "15"' in tool and '"vip_retryperiod", "value": "2"' in tool


def test_every_look_has_to_answer_before_the_test_begins(tmp_path):
    for key in SERIES:
        seen(tmp_path, {key: [(990, 1000)]})
        proc = checks("answers", tmp_path)
        assert proc.returncode == 10 and said(proc)["controls-before"] == ("FAIL", "no answer yet: %s %s" % key)
        seen(tmp_path, {key: [(0, 990)]})       # it came
        assert checks("answers", tmp_path).returncode == 0
    base.write(tmp_path, {"control-hosts.txt": "control kube-control\n"})
    assert checks("answers", tmp_path).returncode == 10


# ---------------------------------------------------------------------------
# The one who looks
# ---------------------------------------------------------------------------
PING = r"""#!/bin/bash
[ ! -e "$C/off-${@: -1}" ]
"""
# An API server and Traefik. $C/no-PATH-ADDRESS: what has no answer; not-ready-ADDRESS
CURL = r"""#!/bin/bash
echo "$*" >>"$C/curls"
case "$*" in
*/hostname*) all="$*"; at=${all#*:80:}; at=${at%% *}
    [ ! -e "$C/no-ingress-$at" ] || { printf '\n000'; exit 28; }
    [ ! -e "$C/other-ingress-$at" ] || { printf '404 page not found\n404'; exit 0; }
    printf 'web-7c9-x\n200' ;;
*/version | */readyz) url="${@: -1}"; at=${url#https://}; at=${at%%:*}
    [ ! -e "$C/no-api-$at" ] || { printf '\n000'; exit 7; }
    [ ! -e "$C/not-ready-$at" ] || [ "${url##*/}" = version ] || { printf 'etcd failed\n500'; exit 0; }
    [ ! -e "$C/closed-$at" ] || { printf 'Unauthorized\n401'; exit 0; }
    printf 'ok\n200' ;;
esac
"""


@pytest.fixture
def outside(tmp_path):
    """Three nodes on this machine's own loopback, with real ports"""
    (tmp_path / "bin").mkdir()
    for name, text in (("curl", CURL), ("ping", PING)):
        workflow.script(tmp_path / "bin" / name, text.split("\n", 1)[1])
    port, servers = cluster.free_port(), {}
    for number, name in enumerate(NAMES, 11):
        servers[name] = sock = socket.socket()
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.%d" % number, int(port)))
        sock.listen(64)
    yield tmp_path, port + " 6443", servers
    for sock in servers.values():
        sock.close()
    cluster.end_children(tmp_path)


def looks_for(outside, times=2):  # noqa: F811
    """{(who, what): [words]} of some seconds: until each was looked at so many TIMES"""
    directory, ports, _ = outside
    path = directory / "looks.txt"
    path.unlink(missing_ok=True)
    proc = subprocess.Popen([LOOK, path, "127.0.0.10", *("%s=127.0.0.%d" % (name, number) for number, name in enumerate(NAMES, 11))],
                            env=dict(os.environ, C=str(directory), LOOK_PORTS=ports,
                                     PATH="%s:%s" % (directory / "bin", os.environ["PATH"])))
    try:
        wait_until(lambda: path.exists() and all(path.read_text().count(" %s %s " % key) >= times for key in SERIES))
        assert proc.poll() is None      # it goes on until somebody ends it
    finally:
        proc.kill()
        proc.wait()
    found, last = {}, {}
    for row in path.read_text().splitlines():
        stamp, who, what, word = row.split()
        now = datetime.datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S.%fZ")
        # once a second, and never more often
        assert (now - last.get((who, what), datetime.datetime.min)).total_seconds() > 0.9
        last[(who, what)] = now
        found.setdefault((who, what), []).append(word)
    return found


def test_the_one_who_looks_sees_each_thing_by_itself(outside):
    directory, _, servers = outside
    good = looks_for(outside)
    assert set(good) == set(SERIES) and {word for words in good.values() for word in words} == {"ok"}
    for name in ("no-api-127.0.0.10", "not-ready-127.0.0.12", "no-ingress-127.0.0.13", "other-ingress-127.0.0.11",
                 "off-127.0.0.12"):
        (directory / name).touch()
    servers["control3"].close()
    found = looks_for(outside)
    assert {key for key, words in found.items() if "no" in words} == {
        ("api", "answers"), ("api", "ready"), ("control2", "whole"), ("control3", "ingress"), ("control", "ingress"),
        ("control3", "etcd"), ("control2", "on")}
    asked = (directory / "curls").read_text()
    # both ports of the ingress: Traefik may send the first to the second
    assert "--resolve control.k4all.lab:80:127.0.0.13 --resolve control.k4all.lab:443:127.0.0.13" in asked


def test_nobody_knocks_at_the_ssh_port_of_a_node(outside):
    # sshd shuts out who does that every second, and then the lab cannot log in either
    looks_for(outside)
    with open(LOOK, encoding="utf-8") as fh:
        text = fh.read()
    assert re.findall(r'"LOOK_PORTS", "(.*?)"', text) == ["2379 6443"] and "is_open(ip, ETCD)" in text
    assert text.count("is_open(") == 2      # its definition, and etcd


def test_an_api_that_answers_no_stranger_is_there_and_not_ready(outside):
    (outside[0] / "closed-127.0.0.10").touch()
    found = looks_for(outside)
    assert set(found[("api", "answers")]) == {"ok"} and set(found[("api", "ready")]) == {"no"}


def test_the_probes_are_what_the_one_who_looks_asks_for():
    with open(os.path.join(LAB, "control-probes.yaml"), encoding="utf-8") as fh:
        found = {item["kind"]: item for item in yaml.safe_load_all(fh)}
    with open(LOOK, encoding="utf-8") as fh:
        [host] = re.findall(r'^HOST = "(.*)"$', fh.read(), re.M)
    assert set(found) == {"Namespace", "Deployment", "Service", "Ingress"}
    assert found["Ingress"]["spec"]["rules"][0]["host"] == host
    assert found["Deployment"]["metadata"]["name"] == "web" and found["Deployment"]["spec"]["replicas"] == 2
    labels = found["Deployment"]["spec"]["template"]["metadata"]["labels"]
    assert found["Service"]["spec"]["selector"] == found["Deployment"]["spec"]["selector"]["matchLabels"] == labels
    assert {item["metadata"].get("namespace", item["metadata"]["name"]) for item in found.values()} == {"k4all-lab-control"}


# ---------------------------------------------------------------------------
# lab-control.sh
# ---------------------------------------------------------------------------
NODES_SSH = r"""#!/bin/bash
[ "$1" = ssh ] || exit 2
name=$2; shift 2
echo "$name $*" >>"$C/calls"
case "$*" in
hostname) echo "kube-$name" ;;
*"apply -f -"*) cat >"$C/applied" ;;
*"member list"*) cat "$C/facts/etcd-members.json" ;;
*"endpoint health --cluster"*) cat "$C/facts/etcd-health.json"; exit 1 ;;
*"get nodes -o json"*) cat "$C/facts/control-nodes.json" ;;
*"get pods -A -o json"*) cat "$C/facts/control-pods.json" ;;
*"get clusterconfig "*) cat "$C/facts/control-config.json" ;;
*"get releasemanifest "*) cat "$C/facts/control-manifest.json" ;;
*"get lease plndr-cp-lock -o json"*) cat "$C/facts/control-lease.json" ;;
*"mv /etc/kubernetes/manifests/"* | *"for one in "*) ;;
*"sudo sh -s"*) cat >"$C/script-$name" ;;
*) echo "unexpected: $*" >&2; exit 1 ;;
esac
"""
# In place of lab-control-look.py: the rows are there, and it goes on.
STANDS = r"""#!/bin/bash
echo "$*" >>"$C/looker"
cat "$C/rows" >>"$1"
exec sleep 600
"""
DATE = r"""#!/bin/bash
exec %s -d "@$((%d + $(cat "$C/clock")))" "$@"
""" % (shutil.which("date"), BEGIN.timestamp())


@pytest.fixture
def three(tmp_path):
    """The real lab-control.sh on three nodes that a stand-in for lab-cluster.sh answers for."""
    there = tmp_path / "lab"
    there.mkdir()
    for name in ("lab-control.sh", "lab-control-checks.py", "lab-cni-checks.py", "control-probes.yaml", "cluster-facts.sh",
                 "lab-network.sh", "network.env"):
        shutil.copy(os.path.join(LAB, name), there)
    (tmp_path / "bin").mkdir()
    for path, text in ((there / "lab-cluster.sh", NODES_SSH), (there / "lab-control-look.py", STANDS), (tmp_path / "bin" / "date", DATE)):
        path.write_text(text)
        path.chmod(0o755)
    (tmp_path / "clock").write_text("0")
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "nodes").write_text("".join(name + "\n" for name in NAMES))
    base.write(tmp_path / "facts", whole_cluster())
    (tmp_path / "rows").write_text(rows())
    yield tmp_path
    cluster.end_children(tmp_path)


def rows(stops=(), length=100):
    return "".join("%s %s %s %s\n" % (at(second), *key, "no" if key in stops and 20 <= second < 90 else "ok")
                   for key in SERIES for second in range(length))


def control(there, *args, **env):
    return subprocess.run([there / "lab" / "lab-control.sh", args[0], there / "out", *args[1:]], capture_output=True, text=True,
                          check=False, timeout=HANG, env=dict(os.environ, **dict(
                              {"ANSWER_TIMEOUT": "20", "WHOLE_TIMEOUT": "2", "FIRST_TIMEOUT": "2", "BACK_TIMEOUT": "2", "QUIET": "0", "HOLD": "0"}, **env),
                              C=str(there), CLUSTER_DIR=str(there / "state"), POLL="0.1",
                              PATH="%s:%s" % (there / "bin", os.environ["PATH"])))


def of_cluster(there):
    return said(cilium.SimpleProc((there / "out" / "evidence" / "cluster" / "checks.txt").read_text()))


def test_what_looks_is_there_before_the_test_and_ends_after_it(three):
    assert control(three, "first").returncode == 0
    proc = control(three, "before")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (three / "looker").read_text().split() == [
        str(three / "out/evidence/cluster/control-looks.txt"), API, *("%s=%s" % item for item in AT.items())]
    with open(os.path.join(LAB, "control-probes.yaml"), encoding="utf-8") as fh:
        assert (three / "applied").read_text() == fh.read()
    pid = int((three / "state" / "control-watch" / "pid").read_text())
    os.killpg(pid, 0)
    assert control(three, "break").returncode == 0
    (three / "clock").write_text("99")
    proc = control(three, "after")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert {name: level for name, (level, _) in of_cluster(three).items()} == dict.fromkeys(
        ("controls-first", "controls-before", "controls", "api-address", "etcd-members", "ingress-nodes"), "PASS")
    wait_until(lambda: not cluster.children(three))
    # a run without a fault never takes anything away, and has nothing to put back
    assert "manifests" not in (three / "calls").read_text() and not list(three.glob("script-*"))


@pytest.mark.parametrize("command", ["first", "after"])
def test_a_cluster_that_is_not_whole_is_red(three, command):
    assert control(three, "before").returncode == 0
    (three / "clock").write_text("99")
    base.write(three / "facts", {"etcd-health.json": [{"health": False}] * 3})
    assert control(three, command).returncode == 1
    found = of_cluster(three)
    assert found["controls-first" if command == "first" else "controls"][0] == "FAIL"
    # and what was seen is told all the same
    assert (command == "first") is ("api-address" not in found)


@pytest.mark.parametrize("name", whole_cluster())
def test_what_cannot_be_read_any_more_is_not_the_old_one(three, name):
    assert control(three, "first").returncode == 0
    (three / "facts" / name).unlink()
    assert control(three, "first", FIRST_TIMEOUT="1").returncode == 1


def test_a_look_without_an_answer_before_the_test_ends_it(three):
    (three / "rows").write_text(rows() + "%s control2 etcd no\n" % at(100))
    assert control(three, "before", ANSWER_TIMEOUT="1").returncode == 1
    assert of_cluster(three)["controls-before"] == ("FAIL", "no answer yet: control2 etcd")


@pytest.mark.parametrize("stopped, name", [
    ([("api", "answers")], "api-address"), ([("control2", "etcd"), ("control3", "etcd")], "etcd-members"),
    ([("control", "ingress"), ("control2", "ingress")], "ingress-nodes")])
@pytest.mark.parametrize("args", [(), ("--hop",)])
def test_what_was_away_for_long_is_red(three, args, stopped, name):
    (three / "rows").write_text(rows(stopped))
    assert control(three, "before").returncode == 0
    (three / "clock").write_text("99")
    assert control(three, "after", *args).returncode == 1
    assert {each for each, (level, _) in of_cluster(three).items() if level == "FAIL"} == {name}


@pytest.mark.parametrize("args, level", [((), "WARN"), (("--hop",), "PASS")])
def test_the_script_says_whether_it_was_a_hop(three, args, level):
    (three / "rows").write_text(rows([("control2", "etcd"), ("control2", "whole")]))
    assert control(three, "before").returncode == 0
    (three / "clock").write_text("99")
    assert control(three, "after", *args).returncode == 0
    assert of_cluster(three)["etcd-members"][0] == level


@pytest.mark.parametrize("fault, away", [
    ("etcd-away", {"control2": "etcd", "control3": "etcd"}), ("address-away", dict.fromkeys(NAMES, "kube-vip"))])
def test_a_fault_takes_away_what_it_says_and_puts_it_back(three, fault, away):
    assert control(three, "before").returncode == 0
    (three / "calls").write_text("")
    proc = control(three, "break", LAB_FAULT=fault)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    taken = dict(re.findall(r"^(\w+) sudo sh -c '.*&& mv /etc/kubernetes/manifests/([\w-]+)\.yaml", (three / "calls").read_text(), re.M))
    assert taken == away and proc.stdout.count("on purpose (LAB_FAULT)") == len(away)
    # the address goes too, on whichever node has it
    assert {path.name for path in three.glob("script-*")} == ({"script-" + name for name in NAMES} if fault == "address-away" else set())
    (three / "calls").write_text("")
    (three / "clock").write_text("99")
    control(three, "after", LAB_FAULT=fault)
    back = [line.split()[0] for line in (three / "calls").read_text().splitlines() if '"$one" /etc/kubernetes/manifests/' in line]
    assert back == list(NAMES)


def test_the_address_goes_from_the_interface_that_has_it(tmp_path):
    with open(os.path.join(LAB, "lab-control.sh"), encoding="utf-8") as fh:
        [script] = re.findall(r"<<'SH'\n(.*?)\nSH\n", fh.read(), re.S)
    for name, text in {"crictl": 'n=$(cat "$C/left"); echo $((n - 1)) >"$C/left"; [ "$n" -le 0 ] || echo 0123',
                       "sleep": ":", "ip": '[ "$1" = -o ] || { echo "$*" >>"$C/deleted"; exit; }\n'
                       'echo "1: lo    inet 127.0.0.1/8 scope host lo"\n'
                       'echo "7: ovs-bridge    inet 10.213.77.12/24 brd 10.213.77.255 scope global ovs-bridge"\n'
                       'echo "7: ovs-bridge    inet %s/32 scope global ovs-bridge"' % API}.items():
        workflow.script(tmp_path / name, text + "\n")
    (tmp_path / "left").write_text("3")
    subprocess.run(["sh", "-s", API], input=script, text=True, check=True, timeout=HANG,
                   env=dict(os.environ, C=str(tmp_path), PATH="%s:%s" % (tmp_path, os.environ["PATH"])))
    assert (tmp_path / "deleted").read_text() == "addr del %s/32 dev ovs-bridge\n" % API
    assert int((tmp_path / "left").read_text()) < 0      # not before kube-vip is gone, which would set it again


@pytest.mark.parametrize("args", [("before", "x"), ("after", "--hops"), ("nonsense",)])
def test_a_wrong_call_is_refused(three, args):
    assert control(three, *args).returncode == 2


# ---------------------------------------------------------------------------
# The scenarios
# ---------------------------------------------------------------------------
# In place of lab-control.sh: that it was asked. What it says is of the tests above.
RECORD = r"""#!/bin/bash
echo "control-step $1${3:+ $3}" >>"$C/calls"
mkdir -p "$2/evidence/cluster"
[ ! -e "$C/control-$1-fails" ] || { printf 'FAIL %-18s broken\n' "$(cat "$C/control-$1-fails")" >>"$2/evidence/cluster/checks.txt"; exit 1; }
[ "$1" != after ] || printf 'PASS %-18s whole\n' api-address >>"$2/evidence/cluster/checks.txt"
[ "$1" = before ] || exit 0
mkdir -p "$CLUSTER_DIR/control-watch"
setsid sleep 600 >/dev/null 2>&1 &
echo $! | tee "$C/control-watch" >"$CLUSTER_DIR/control-watch/pid"
"""
JOIN = cluster.JOIN.replace("10.213.77.11", API) + " --control-plane --certificate-key " + "cd" * 32


def ours(there):
    """The world of the scenario tests, with this layout: its nodes, and what the step records"""
    recorded(there)
    path = there / "tests" / "lab" / "lab-control.sh"
    path.write_text(RECORD)
    path.chmod(0o755)
    for name in ("operator", "looks"):
        if (there / name).exists():
            text = (there / name).read_text()
            (there / name).write_text(text.replace('{"b": 11, "w": 21, "x": 22}', '{"b": 11, "w": 12, "x": 13}'))
    return there


def steps(there):
    words = {"control-step ": lambda line: line[len("control-step "):], "cni ": lambda line: line, "check ": lambda line: "check",
             "ssh": lambda line: next((word for word in ("targetRelease", "k4all-upgrade run") if word in line), None)}
    found = [name(line) for line in (there / "calls").read_text().splitlines()
             for word, name in words.items() if line.startswith(word)]
    return [name for number, name in enumerate(found) if name and (not number or found[number - 1] != name)]


def test_three_control_planes_are_installed_and_joined_as_an_admin_does_it(lab):  # noqa: F811
    (ours(lab) / "join").write_text(JOIN + " \n")
    proc = cluster.install(lab, SIZE)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert sorted(cluster.calls(lab, "fetch")) == ["bootstrap v2.7.6", "control v2.7.6"]
    assert sorted(cluster.calls(lab, "install")) == [
        "bootstrap lab-control %s bootstrap.iso" % AT["control"], "control lab-control2 %s control.iso" % AT["control2"],
        "control lab-control3 %s control.iso" % AT["control3"]]
    # only the first one is told of kube-vip, by its own kickstart. The others have theirs
    given = {line.split()[0]: line.split()[1:] for line in cluster.calls(lab, "ks")}
    assert given[AT["control"]][0].endswith("/kube-vip.ks") and given[AT["control"]][1] == "8098"
    assert given[AT["control2"]] == given[AT["control3"]] == ["its", "own", "any"]
    assert (lab / ("ks-" + AT["control"])).read_text() == checks("kickstart", API + "/24", stdin=bootstrap_kickstart()).stdout
    # one after the other, with the code of a control plane, and none is called a worker
    assert (lab / "joined").read_text().split() == [AT["control2"], AT["control3"]]
    asked = [line for line in cluster.calls(lab, "ssh") if "generate_join.sh" in line]
    assert len(asked) == 2 and all("generate_join.sh control --unattended" in line for line in asked)
    assert not [line for line in cluster.calls(lab, "ssh") if "label node" in line]
    assert [base64.b64decode(code).decode().strip() for code in (lab / "codes").read_text().split()] == [JOIN] * 2
    assert steps(lab) == ["first", "check", "before", "break", "after"]
    got = cluster.result(lab)
    assert (got["size"], got["nodes"], got["passed"], got["failures"]) == (SIZE, 3, True, [])
    assert ("cluster", "api-address") in {(check["node"], check["name"]) for check in got["checks"]}
    # and no VM and nobody who looks stays behind
    assert cluster.alive(lab) == [] and not os.path.exists("/proc/%s/exe" % (lab / "control-watch").read_text().strip())


def test_an_installer_that_gives_up_says_why_in_the_log_of_the_job(lab):  # noqa: F811
    # what the section %onerror of the kickstart writes, between what the console says besides
    [script] = re.findall(r"^%onerror\n(.*?)^%end$", checks("kickstart", API + "/24", stdin=bootstrap_kickstart()).stdout, re.S | re.M)
    (lab / "anaconda.log").write_text("early\n" * 200 + "ERR ui: CmdlineError: The following mandatory spokes are not completed:\nK4All\n")
    script = script.replace("/tmp/anaconda.log", str(lab / "anaconda.log")).replace("/dev/ttyS0", str(lab / "tty"))
    subprocess.run(["sh"], input=script, text=True, check=True, timeout=HANG)
    ours(lab)
    (lab / ("console-" + AT["control"])).write_bytes(
        b"Starting Switch Root...\r\n" + (lab / "tty").read_bytes().replace(b"\n", b"\r\n") + b"reboot: Restarting system\r\n")
    (lab / ("install-fails-" + AT["control"])).touch()
    proc = cluster.install(lab, SIZE)
    assert proc.returncode == 1 and cluster.result(lab)["failures"] == ["control: the install or the first boot failed"]
    assert "    [control] ERR ui: CmdlineError: The following mandatory spokes are not completed:\n    [control] K4All\n" in proc.stdout
    assert "[control] k4all-lab: that is all it says\n" in proc.stdout and "Restarting system" not in proc.stdout
    assert 100 < proc.stdout.count("] early\n") < 120


@pytest.mark.parametrize("size, kept", [(SIZE, True), ("lab-2node", False)])
def test_the_whole_log_of_an_installer_is_kept_when_it_fails(lab, size, kept):  # noqa: F811
    path = ours(lab) / "tests" / "test-iso-install.sh"
    text = path.read_text()
    path.write_text(text.replace("\n", '\n[ -z "${INSTALLER_LOG:-}" ] || { echo "$SSH_HOST" >"$INSTALLER_LOG"; echo 1 >>"$C/asked"; }\n', 1))
    last = AT["control3"] if kept else cluster.WORKER1
    (lab / ("install-fails-" + last)).touch()
    assert cluster.install(lab, size).returncode == 1
    assert (lab / "asked").exists() is kept
    found = sorted(path.parent.name for path in (lab / "out" / "nodes").glob("*/installer.log"))
    assert ("control3" in found) is kept
    if kept:
        (lab / ("install-fails-" + last)).unlink()
        shutil.rmtree(lab / "out")
        shutil.rmtree(lab / "out.work")
        assert cluster.install(lab, size).returncode == 0
        assert not list((lab / "out" / "nodes").glob("*/installer.log"))


def test_the_key_of_the_certificates_is_in_no_log(lab):  # noqa: F811
    (ours(lab) / "join").write_text(JOIN + " \n")
    proc = cluster.install(lab, SIZE)
    logs = proc.stdout + proc.stderr + (lab / "calls").read_text() + "".join(
        path.read_text() for path in (lab / "out").rglob("*") if path.is_file())
    for secret in ("cd" * 32, "abcdef.0123456789abcdef", *(lab / "codes").read_text().split()):
        assert secret not in logs


def test_the_logs_of_etcd_and_kube_vip_are_those_of_every_control_plane(lab):  # noqa: F811
    assert cluster.install(ours(lab), SIZE).returncode == 0
    for name, ip in AT.items():
        assert (lab / "out" / "evidence" / name / "etcd.log").exists()
        assert (lab / "out" / "evidence" / name / "kube-vip.log").exists()
        assert "%s sudo sh -s collect etcd" % ip in cluster.calls(lab, "ssh")


def test_with_cilium_the_first_node_has_both_words(lab):  # noqa: F811
    proc = cluster.install(ours(lab), SIZE, LAB_CNI="cilium")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    text = (lab / ("ks-" + AT["control"])).read_text()
    assert "--cni=cilium --ha=kubevip" in text
    assert steps(lab) == ["cni first", "first", "check", "cni before", "cni after", "before", "break", "after"]


def test_an_iso_with_another_kickstart_installs_nothing(lab):  # noqa: F811
    (ours(lab) / "iso-kickstart").write_text("%addon com_k4all_installer --role=bootstrap\n%end\n")
    assert cluster.install(lab, SIZE).returncode == 1 and cluster.calls(lab, "install") == []
    assert any("no kickstart that could ask for kube-vip" in why for why in cluster.result(lab)["failures"])


@pytest.mark.parametrize("env", [{}, {"LAB_CNI": "cilium"}])
@pytest.mark.parametrize("scenario, size", [("install", "lab-3node"), ("install", "lab-2node"), ("hop", "lab-2node")])
def test_the_other_sizes_see_nothing_of_all_this(lab, scenario, size, env):  # noqa: F811
    proc = getattr(cluster, scenario)(ours(lab), size, **env)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not cluster.calls(lab, "control-step") and "kube-vip" not in (lab / "calls").read_text() + proc.stdout
    assert not (lab / "out" / "evidence" / "control" / "kube-vip.log").exists()


@pytest.mark.parametrize("step, before", [
    ("first", ["first"]), ("before", ["first", "check", "before"]), ("after", ["first", "check", "before", "break", "after"])])
def test_an_install_whose_control_planes_are_not_well_is_red(lab, step, before):  # noqa: F811
    (ours(lab) / ("control-%s-fails" % step)).write_text("api-address")
    assert cluster.install(lab, SIZE).returncode == 1
    assert steps(lab) == before
    assert cluster.result(lab)["failures"] == ["cluster: FAIL api-address        broken"]


@pytest.mark.parametrize("fault, name", [("etcd-away", "etcd-members"), ("address-away", "api-address")])
def test_a_fault_that_did_its_work_is_red_and_one_that_did_not_is_too(lab, fault, name):  # noqa: F811
    (ours(lab) / "control-after-fails").write_text(name)
    assert cluster.install(lab, SIZE, LAB_FAULT=fault).returncode == 1
    assert cluster.result(lab)["failures"] == ["cluster: FAIL %-18s broken" % name]
    (lab / "control-after-fails").write_text("controls")
    shutil.rmtree(lab / "out")
    shutil.rmtree(lab / "out.work")
    (lab / "joined").write_text("")
    assert cluster.install(lab, SIZE, LAB_FAULT=fault).returncode == 1
    assert any(why.startswith("the fault %s proved nothing" % fault) for why in cluster.result(lab)["failures"])


def three_nodes(there):
    """The cluster behind the stand-ins has a third one too."""
    text = (there / "operator").read_text()
    assert text.count('names = ["b", "w"]') == 1
    (there / "operator").write_text(text.replace('names = ["b", "w"]', 'names = ["b", "w", "x"]'))


def test_a_hop_of_three_control_planes(lab):  # noqa: F811
    three_nodes(ours(lab))
    proc = cluster.hop(lab, SIZE)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    # around the hop, and before the checks of the nodes
    assert steps(lab) == ["first", "before", "targetRelease", "after --hop", "check"]
    got = cluster.result(lab)
    assert (got["size"], got["nodes"], got["golden"]) == (SIZE, 3, None)       # it asks for no golden disks
    assert not os.path.exists("/proc/%s/exe" % (lab / "control-watch").read_text().strip())
    # etcd's logs from before the reboot, of every node
    assert cluster.calls(lab, "ssh").count("%s sudo sh -s" % AT["control3"]) == 1


def test_a_sync_of_three_control_planes(world):  # noqa: F811
    three_nodes(ours(world))
    nodes = base.nodes()["items"]
    three = {"items": nodes + [json.loads(json.dumps(nodes[1]).replace('"w"', '"x"'))]}
    for name, ip in AT.items():
        if name != "control":       # the one where the sync ran has more to say
            shutil.copytree(world / ("facts-" + base.WORKER1), world / ("facts-" + ip))
        base.write(world / ("facts-" + ip), {"nodes.json": three})
    proc = cluster.scenario(world, "sync", "v2.8.1", SIZE)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert steps(world) == ["first", "before", "k4all-upgrade run", "after"]
    got = cluster.result(world)
    assert (got["size"], got["nodes"], got["golden"], got["passed"]) == (SIZE, 3, None, True)


def test_the_steps_take_no_time_that_a_scenario_has_not():
    text = {}
    for name in ("install", "hop", "sync"):
        with open(os.path.join(LAB, "lab-%s.sh" % name), encoding="utf-8") as fh:
            text[name] = fh.read()
    for step, name in (("before", "BEFORE_HOP"), ("after", "AFTER_HOP")):
        assert re.search(r"SCENARIO_TIMEOUT=\$%s with_controls within \d+ control %s" % (name, step), text["hop"])
    [given] = re.findall(r"^controls\(\) \{\n.*\n +local SCENARIO_TIMEOUT=\$\(\((.*)\)\)$", text["install"], re.M)
    assert set(given.split(" + ")) == set(re.findall(r'limited "\$(\w+)"', text["install"])) - {"LOGS_TIMEOUT"}
    with open(os.path.join(LAB, "lab-control.sh"), encoding="utf-8") as fh:
        inside = {name: int(limit) for name, limit in re.findall(r"^([A-Z]+(?:_TIMEOUT)?)=\"\$\{\w+:-(\d+)\}", fh.read(), re.M)}
    for name, script in text.items():
        limits = {step: int(limit) for limit, step in re.findall(r"within (\d+) control (first|before|break|after)", script)}
        assert limits["first"] > inside["FIRST_TIMEOUT"] + 60 and limits["before"] > inside["ANSWER_TIMEOUT"] + 60
        assert limits["after"] > sum(inside[each] for each in ("WHOLE_TIMEOUT", "BACK_TIMEOUT", "QUIET")) + 300
        # nothing is broken in a hop or a sync
        assert ("break" in limits) is (name == "install")
        assert name != "install" or limits["break"] > inside["HOLD"] + 3 * 90


# ---------------------------------------------------------------------------
# The inputs, the machine and the network
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("args, fine", [
    ("install lab-3control none none", True), ("hop lab-3control ceph-vm none", True), ("sync lab-3control ceph-vm none operator", True),
    ("hop lab-3control ceph-vm none command cilium", True), ("install lab-3control none etcd-away", True),
    ("install lab-3control none address-away", True), ("install lab-3control none no-join", True),
    ("install lab-3node none etcd-away", False), ("install lab-2node none address-away", False),
    ("hop lab-3control none etcd-away", False), ("sync lab-3control ceph-vm address-away operator", False),
    ("smoke lab-3control none etcd-away", False), ("hop lab-2node ceph-vm none", False)])
def test_what_fits_together(args, fine):
    proc = subprocess.run([os.path.join(LAB, "lab-inputs.sh"), *args.split()], capture_output=True, text=True, check=False)
    assert (proc.returncode == 0) is fine, proc.stderr


def test_the_two_faults_are_on_no_way_of_a_normal_run():
    """Only the input `fault` starts them, and a run with one never passes and never counts."""
    texts = {name: path for name, path in workflow.WORKFLOWS.items() if "etcd-away" in path or "address-away" in path}
    assert set(texts) == {"lab.yaml"}
    given = yaml.safe_load(texts["lab.yaml"])
    assert given[True]["workflow_dispatch"]["inputs"]["fault"]["default"] == "none"
    # the only thing that lab.yaml does with them is to refuse what does not fit
    assert re.findall(r'"(\w+) (?:etcd|address)-away"', texts["lab.yaml"]) == ["install", "install"]


def test_it_needs_the_machine_of_three_nodes(tmp_path):
    for less, bad in (((12, 47, 360), 0), ((11, 47, 360), 1), ((12, 46, 360), 1), ((12, 47, 359), 1)):
        assert len(workflow.preflight(tmp_path, SIZE, *less)[1]) == bad
    assert workflow.preflight(tmp_path, SIZE, 12, 48, 400, NODE_MEM_MB="8192")[1]
    # and one more tool
    (tmp_path / "no-ping").write_text('command() { [ "$2" != ping ] && builtin command "$@"; }\n')
    for size in (SIZE, "lab-3node"):
        proc = subprocess.run([os.path.join(LAB, "lab-preflight.sh"), size], capture_output=True, text=True, check=False,
                              env=dict(os.environ, BASH_ENV=str(tmp_path / "no-ping")))
        assert ("FAIL no ping" in proc.stdout) is (size == SIZE)
    # and asks for its label, so no lab has to offer another one
    assert workflow.runs_on("hop", SIZE) == workflow.runs_on("hop", "lab-3node")


def network(tmp_path, *args):
    """The devices and the addresses that lab-network.sh ARGS made"""
    workflow.script(tmp_path / "ip", 'echo "ip $*" >>"%s/made"\ncase "$*" in\n"-j route get "*) echo \'[{"dst":"1.1.1.1","dev":"up0"}]\' ;;\n'
                    '"-j link show dev up0") echo \'[{"ifname":"up0","mtu":1500}]\' ;;\n-j*) echo "[]" ;;\nesac\n' % tmp_path)
    for name in ("iptables", "sysctl"):
        workflow.script(tmp_path / name, "")
    workflow.script(tmp_path / "dnsmasq", 'echo "dnsmasq $*" >>"%s/made"\n' % tmp_path)
    (tmp_path / "made").write_text("")
    proc = subprocess.run([os.path.join(LAB, "lab-network.sh"), *args], check=True, timeout=HANG, capture_output=True, text=True,
                          env=dict(os.environ, LAB_RUN=str(tmp_path / "run"), PATH="%s:%s" % (tmp_path, os.environ["PATH"])))
    return (tmp_path / "made").read_text(), proc.stdout


def test_only_this_size_has_the_devices_of_the_other_control_planes(tmp_path):
    plain, said_plain = network(tmp_path, "up")
    assert "control2" not in "".join(line for line in plain.splitlines() if "link del" not in line)
    for size in ("lab-3node", "lab-2node", "smoke"):
        assert network(tmp_path, "up", size) == (plain, said_plain)
    made, _ = network(tmp_path, "up", SIZE)
    for name, ip in AT.items():
        assert "ip tuntap add dev lab-%s mode tap" % name in made and "," + ip in made
    assert "ip link del lab-control3" in network(tmp_path, "down")[0]
    # the job says which size it is
    [step] = [step["run"] for step in yaml.safe_load(workflow.WORKFLOWS["lab.yaml"])["jobs"]["scenario"]["steps"]
              if "lab-network.sh" in step.get("run", "")]
    assert "NEEDS=$SIZE" in step and '"$LAB/lab-network.sh" up "$NEEDS";' in step


def test_every_address_is_free_and_known():
    text = subprocess.run(["bash", "-c", '. "$1"; echo "$LAB_API_IP"; echo "$LAB_NODES"; echo "$LAB_CONTROLS"', "-",
                           os.path.join(LAB, "network.env")], capture_output=True, text=True, check=True).stdout.splitlines()
    nodes = [line.split("=") for line in text[1:]]
    assert text[0] == API and API not in [ip for _, _, ip in nodes]
    assert len({mac for _, mac, _ in nodes}) == len({ip for _, _, ip in nodes}) == len(nodes) == 5
    for name, ip in AT.items():
        proc = subprocess.run([os.path.join(LAB, "lab-network.sh"), "node", name], capture_output=True, text=True, check=True)
        assert proc.stdout.split()[::2] == ["lab-" + name, ip] and len("lab-" + name) <= 15


def test_the_release_must_have_the_iso_for_a_control_plane():
    [step] = [step for step in yaml.safe_load(workflow.WORKFLOWS["lab.yaml"])["jobs"]["release"]["steps"]
              if step["name"] == "The release to install has the ISOs"]
    assert step["env"]["OTHERS"] == "${{ inputs.size == 'lab-3control' && 'control' || 'worker' }}"
    assert 'for kind in bootstrap "$OTHERS"; do' in step["run"]


# ---------------------------------------------------------------------------
# The guest, and the node that hops last
# ---------------------------------------------------------------------------
def test_the_guest_starts_on_the_node_that_is_drained_first(ceph_world):  # noqa: F811
    with open(os.path.join(LAB, "lab-workloads.sh"), encoding="utf-8") as fh:
        script = fh.read()
    assert 'grep -qx control2 "$CLUSTER_DIR/nodes"' in script
    for names, want in ((NAMES, {"key": "kubernetes.io/hostname", "operator": "In", "values": ["kube-b"]}),
                        (("control", "worker1"), {"key": "node-role.kubernetes.io/control-plane", "operator": "Exists"})):
        body = script[script.index("guest() {"):script.index('| kc "apply -f -"\n    touch')].replace("guest() {", "f() {", 1) + "\n}\nf\n"
        (ceph_world / "nodes").write_text("".join(name + "\n" for name in names))
        proc = subprocess.run(["bash", "-euc", "on() { echo kube-b; }\nHERE=%s CLUSTER_DIR=%s\n%s" % (LAB, ceph_world, body)],
                              capture_output=True, text=True, check=False)
        assert proc.returncode == 0, proc.stderr
        [guest] = [item for item in yaml.safe_load_all(proc.stdout) if item["kind"] == "VirtualMachine"]
        prefers = guest["spec"]["template"]["spec"]["affinity"]["nodeAffinity"]["preferredDuringSchedulingIgnoredDuringExecution"]
        assert prefers[0]["preference"]["matchExpressions"] == [want]
