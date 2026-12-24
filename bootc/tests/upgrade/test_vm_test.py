"""The VM test's own logic, offline: its test graph (bootc/tests/vm/
vm-graph.py) and its checks of a node (bootc/tests/vm/node-checks.py) on
evidence written here, as collect.sh saves it from a VM."""

import copy
import importlib.machinery
import importlib.util
import io
import json
import os

import pytest
import yaml

from conftest import REPO, ku

VM = os.path.join(REPO, "bootc", "tests", "vm")
RELEASES_YAML = os.path.join(REPO, "bootc", "upgrade", "releases.yaml")
DIGEST = "sha256:" + "ab" * 32


def _load(name, filename):
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(VM, filename))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


vm_graph = _load("vm_graph", "vm-graph.py")
node_checks = _load("node_checks", "node-checks.py")


def releases_yaml():
    with open(RELEASES_YAML, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def published_graph(data, upto=None):
    """The graph build-graph.py would publish from ``data``, up to ``upto``."""
    entries = []
    for rel in ku.load_graph(data):
        if upto and rel.key > ku.parse_version(upto):
            continue
        entry = rel.to_dict()
        entry["indexDigest"] = "sha256:" + ("%064x" % len(entries))
        entries.append(entry)
    return {"schema": 1, "image": "ghcr.io/gpillon/k4all-bootc", "releases": entries}


def with_candidate(data, version, min_from, **extra):
    """releases.yaml with one more patch after its last release."""
    data = copy.deepcopy(data)
    last = data["releases"][-1]
    entry = dict(last, version=version, kind="patch", minFrom=min_from,
                 notes="candidate")
    entry.update(extra)
    data["releases"].append(entry)
    return data


# ---------------------------------------------------------------------------
# vm-graph.py
# ---------------------------------------------------------------------------
def test_graph_adds_the_candidate_with_its_index_digest():
    data = releases_yaml()
    last = data["releases"][-1]["version"]
    published = published_graph(data)
    candidate = next_patch(last)
    data = with_candidate(data, candidate, last)
    graph, plans = vm_graph.test_graph(ku, published, data, candidate, DIGEST,
                                       starts=[last])
    entry = graph["releases"][-1]
    assert entry["version"] == candidate and entry["indexDigest"] == DIGEST
    assert graph["releases"][:-1] == published["releases"]
    assert not [e for e in graph["releases"] if "digest" in e]
    assert plans == {last: [candidate]}
    assert ku.validate_graph(ku.load_graph(graph)) == []


def test_graph_replaces_a_published_entry_of_the_candidate():
    data = releases_yaml()
    last = data["releases"][-1]["version"]
    published = published_graph(data)
    graph, _ = vm_graph.test_graph(ku, published, data, last, DIGEST)
    assert [e["version"] for e in graph["releases"]] == \
        [e["version"] for e in published["releases"]]
    assert graph["releases"][-1]["indexDigest"] == DIGEST


def test_graph_with_the_published_digest_is_the_published_graph():
    data = releases_yaml()
    last = data["releases"][-1]["version"]
    published = published_graph(data)
    digest = published["releases"][-1]["indexDigest"]
    graph, _ = vm_graph.test_graph(ku, published, data, last, digest)
    assert graph == published


def test_graph_plans_every_hop_of_a_start_release():
    data = releases_yaml()
    published = published_graph(data, upto="v2.7.2")
    graph, plans = vm_graph.test_graph(ku, published, data, "v2.7.3", DIGEST,
                                       starts=["v2.7.2", "v2.7.0"])
    assert plans == {"v2.7.2": ["v2.7.3"], "v2.7.0": ["v2.7.2", "v2.7.3"]}


@pytest.mark.parametrize("change,error", [
    (lambda pub, data: ("v9.9.9", DIGEST), "no entry in releases.yaml"),
    (lambda pub, data: ("v2.7.3", "sha256:abc"), "not an index digest"),
    (lambda pub, data: (pub["releases"][0].update(digest=DIGEST), ("v2.7.3", DIGEST))[1],
     "ADR-0009"),
    (lambda pub, data: (data["releases"][-1].update(blocked=True),
                        (data["releases"][-1]["version"], DIGEST))[1], "blocked"),
])
def test_graph_refuses(change, error):
    data = releases_yaml()
    published = published_graph(data, upto="v2.7.2")
    version, digest = change(published, data)
    with pytest.raises(ValueError, match=error):
        vm_graph.test_graph(ku, published, data, version, digest)


def test_graph_refuses_a_start_that_does_not_reach_the_candidate():
    data = releases_yaml()
    published = published_graph(data, upto="v2.7.2")
    with pytest.raises(ValueError, match="v2.8.0"):
        vm_graph.test_graph(ku, published, data, "v2.7.3", DIGEST, starts=["v2.8.0"])


def next_patch(version):
    major, minor, patch = ku.parse_version(version)[:3]
    return "v%d.%d.%d" % (major, minor, patch + 1)


def test_starts_are_the_previous_release_and_min_from():
    data = releases_yaml()
    published = published_graph(data, upto="v2.7.2")
    assert vm_graph.start_releases(ku, published, data, "v2.7.3") == ["v2.7.2"]
    # a candidate after the last release, whose minFrom is the release
    # before that one: two start releases
    last, before = data["releases"][-1]["version"], data["releases"][-2]["version"]
    candidate = next_patch(last)
    later = with_candidate(data, candidate, before)
    published = published_graph(data)
    assert vm_graph.start_releases(ku, published, later, candidate) == [before, last]


def test_the_lab_hops_from_the_newest_release_and_from_min_from():
    data = releases_yaml()
    last, before = data["releases"][-1]["version"], data["releases"][-2]["version"]
    candidate = next_patch(last)
    graph = published_graph(with_candidate(data, candidate, before))
    assert vm_graph.lab_hops(ku, graph, candidate, "both") == [
        {"name": "hop-from-" + last, "start": last}, {"name": "hop-from-" + before, "start": before}]
    # one job, and the artifact name that everybody knows
    assert vm_graph.lab_hops(ku, graph, candidate) == [{"name": "hop", "start": last}]
    assert vm_graph.lab_hops(ku, graph, candidate, before) == [{"name": "hop", "start": before}]
    # minFrom is the newest one before it: one hop, not two equal ones
    same = published_graph(with_candidate(data, candidate, last))
    assert vm_graph.lab_hops(ku, same, candidate, "both") == [{"name": "hop", "start": last}]


def test_graph_script_writes_the_graph(tmp_path):
    data = releases_yaml()
    pub = tmp_path / "published.json"
    pub.write_text(json.dumps(published_graph(data, upto="v2.7.2")))
    out = tmp_path / "graph.json"
    assert vm_graph.main(["graph", str(pub), RELEASES_YAML, "v2.7.3", DIGEST,
                          "--from", "v2.7.2", "-o", str(out)]) == 0
    assert json.loads(out.read_text())["releases"][-1]["indexDigest"] == DIGEST
    assert vm_graph.main(["graph", str(pub), RELEASES_YAML, "v2.7.3", "sha256:x"]) == 1


def test_graph_upto_ends_at_the_candidate(tmp_path, capsys):
    # what a lab serves for a candidate that has its own published graph
    data = releases_yaml()
    published = published_graph(data)
    pub, out = tmp_path / "published.json", tmp_path / "graph.json"
    pub.write_text(json.dumps(published))
    assert vm_graph.main(["upto", str(pub), "v2.7.6", "-o", str(out)]) == 0
    # the start: the newest release before it
    assert json.loads(capsys.readouterr().out) == {
        "start": "v2.7.5", "path": ["v2.7.6"], "digest":
        [e["indexDigest"] for e in published["releases"] if e["version"] == "v2.7.6"][0]}
    versions = [e["version"] for e in json.loads(out.read_text())["releases"]]
    assert versions[-1] == "v2.7.6" and "v2.7.5" in versions
    assert vm_graph.main(["upto", str(pub), "v2.7.7", "--from", "v2.7.0", "-o", str(out)]) == 0
    assert json.loads(capsys.readouterr().out)["path"] == ["v2.7.2", "v2.7.7"]


def test_graph_upto_writes_each_version_with_its_v(tmp_path, capsys):
    # The lab finds the candidate's digest by its name, and a check without a
    # digest compares no image.
    published = published_graph(releases_yaml())
    for entry in published["releases"]:
        entry["version"] = entry["version"].lstrip("v")
    pub, out = tmp_path / "published.json", tmp_path / "graph.json"
    pub.write_text(json.dumps(published))
    assert vm_graph.main(["upto", str(pub), "2.7.6", "-o", str(out)]) == 0
    assert json.loads(capsys.readouterr().out)["path"] == ["v2.7.6"]
    assert json.loads(out.read_text())["releases"][-1]["version"] == "v2.7.6"


@pytest.mark.parametrize("candidate,start,change,error", [
    ("v9.9.9", "", lambda entry: None, "v9.9.9 is not in the graph"),
    ("v2.7.6", "", lambda entry: entry.pop("indexDigest"), "not an index digest"),
    ("v2.7.6", "", lambda entry: entry.update(blocked=True), "blocked"),
    ("v2.7.6", "v2.7.7", lambda entry: None, "not older"),
    ("v2.7.6", "v2.7.6", lambda entry: None, "not older"),
])
def test_graph_upto_refuses(tmp_path, capsys, candidate, start, change, error):
    published = published_graph(releases_yaml())
    change([e for e in published["releases"] if e["version"] == "v2.7.6"][0])
    pub = tmp_path / "published.json"
    pub.write_text(json.dumps(published))
    out = tmp_path / "graph.json"
    assert vm_graph.main(["upto", str(pub), candidate, "--from", start, "-o", str(out)]) == 1
    assert error in capsys.readouterr().err and not out.exists()


# ---------------------------------------------------------------------------
# node-checks.py
# ---------------------------------------------------------------------------
IMAGE_MANIFEST = {
    "spec": {
        "osImage": {"imageTag": "v2.7.3"},
        "components": {
            "calico": {"version": "v3.33.1"},
            "cilium": {"version": "1.20.5"},
            "kube-vip": {"version": "v1.3.1", "management": "Unmanaged"},
            "k4all-operator": {"version": "v0.7.1", "management": "Managed"},
        },
    },
}

AVC_ALLOWED = ('2026-12-09T10:00:00+00:00 node audit[812]: AVC avc:  denied  { create } '
               'for  pid=812 comm="qemu-kvm" anonclass=[io_uring] '
               'scontext=system_u:system_r:container_t:s0:c1,c2 '
               'tcontext=system_u:object_r:io_uring_t:s0:c1,c2 tclass=anon_inode permissive=0')
AVC_OTHER = ('2026-12-09T10:00:00+00:00 node audit[90]: AVC avc:  denied  { read } for  '
             'pid=90 comm="cat" name="x" scontext=system_u:system_r:container_t:s0 '
             'tcontext=system_u:object_r:etc_t:s0 tclass=file permissive=0')


def pod(name, ip, phase="Running", ready=True, host_network=False):
    return {"metadata": {"namespace": "ns", "name": name},
            "spec": {"hostNetwork": host_network},
            "status": {"phase": phase, "podIP": ip, "podIPs": [{"ip": ip}],
                       "containerStatuses": [{"ready": ready}]}}


def evidence(tmp_path, version="v2.7.3", hop=False):
    """The files collect.sh saves, for a healthy node on ``version``."""
    d = tmp_path / "evidence"
    d.mkdir()
    state = None
    if hop:
        state = {"phase": "IDLE", "current": version, "hop": None, "pending": [],
                 "hold": None, "history": [{"from": "v2.7.2", "to": version,
                                            "result": "ok"}]}
    files = {
        "status.json": {"version": version, "mode": "manual", "state": state},
        "releasemanifest.json": {
            "spec": {"osImage": {"imageTag": version},
                     "components": copy.deepcopy(IMAGE_MANIFEST["spec"]["components"])},
            "status": {"components": {
                "calico": {"state": "Installed", "installedVersion": "v3.33.1"},
                "cilium": {"state": "Skipped",
                           "message": "disabled by ClusterConfig feature gate"},
                "kube-vip": {"state": "Unmanaged"},
                "k4all-operator": {"state": "Installed", "installedVersion": "v0.7.1"},
            }},
        },
        "clusterconfig.json": {"status": {"conditions": [
            {"type": "Reconciled", "status": "True"}]}},
        "operator-deploy.json": {"spec": {"template": {"spec": {"containers": [
            {"image": "ghcr.io/gpillon/k4all-operator:v0.7.1"}]}}}},
        "nodes.json": {"items": [{
            "metadata": {"name": "node", "annotations": {
                "k4all.magesgate.com/release": version}},
            "spec": {},
            "status": {"conditions": [{"type": "Ready", "status": "True"}],
                       "nodeInfo": {"kubeletVersion": "v1.36.7"}}}]},
        "version.json": {"serverVersion": {"gitVersion": "v1.36.7"}},
        "pods.json": {"items": [pod("a", "10.100.0.5"),
                                pod("b", "10.0.2.15", host_network=True),
                                pod("c", "10.100.0.6", phase="Succeeded", ready=False)]},
        "bootc-status.json": {"status": {"staged": None, "booted": {"image": {"image": {
            "image": "ghcr.io/gpillon/k4all-bootc@" + DIGEST}}}}},
    }
    for name, value in files.items():
        (d / name).write_text(json.dumps(value))
    (d / "image-release.yaml").write_text(yaml.safe_dump(IMAGE_MANIFEST))
    (d / "plan.txt").write_text("%s is already the latest reachable release\n" % version)
    (d / "upgrade-config.yaml").write_text("mode: manual\ngraphUrl: %s\n" % GRAPH_URL)
    (d / "selinux.txt").write_text("Enforcing\n")
    (d / "failed-units.txt").write_text("")
    (d / "avc.txt").write_text(
        "## boot -1 %s audit-lines=120\n%s\n## boot 0 %s audit-lines=80\n%s\n"
        % ("1" * 32, AVC_OTHER if hop else AVC_ALLOWED, "2" * 32, AVC_ALLOWED))
    graph = tmp_path / "graph.json"
    graph.write_text(json.dumps({"releases": [
        {"version": version, "kubernetes": "1.36.7"}]}))
    return d, graph


GRAPH_URL = "http://10.0.2.2:8099/upgrade-graph.json"


def run_check(d, graph, *extra):
    return node_checks.main(["check", str(d), "--version", "v2.7.3", "--graph", str(graph),
                             "--graph-url", GRAPH_URL,
                             "--allow", os.path.join(VM, "avc-allow.txt"),
                             "--known-units", os.path.join(VM, "known-failed-units.txt"),
                             *extra])


def run_hop_check(d, graph, before="1" * 32, start="v2.7.2"):
    return run_check(d, graph, "--start", start, "--digest", DIGEST, "--boot-before", before)


def boots(*rows):
    """avc.txt of these boots, (digit of the id, denials), the last one runs."""
    return "".join("## boot %d %s audit-lines=9\n%s" % (
        n - len(rows) + 1, digit * 32, "".join(x + "\n" for x in denials))
        for n, (digit, denials) in enumerate(rows))


def test_the_boot_before_the_hop_is_the_boot_id_of_proc(tmp_path, capsys):
    """/proc/sys/kernel/random/boot_id has dashes, journalctl none."""
    d, graph = evidence(tmp_path, hop=True)
    assert run_hop_check(d, graph, "11111111-1111-1111-1111-111111111111\n") == 0
    assert "PASS boots              1 hop (v2.7.2 -> v2.7.3), 1 boot since %s: %s" % (
        "1" * 12, "2" * 12) in capsys.readouterr().out


@pytest.mark.parametrize("rows,want", [
    # a crash after the hop; what the candidate's first boot denied counts
    ([("1", []), ("2", [AVC_OTHER]), ("3", [])], ["FAIL boots", "3" * 12, "FAIL avc"]),
    ([("1", []), ("2", []), ("3", [])], ["FAIL boots", "2 boots", "3" * 12]),
    ([("0", []), ("1", [])], ["FAIL boots", "0 boots"]),
    # nothing to count from
    ([("2", []), ("3", [])], ["FAIL boots", "not in the journal"]),
])
def test_a_hop_has_one_boot(tmp_path, capsys, rows, want):
    d, graph = evidence(tmp_path, hop=True)
    (d / "avc.txt").write_text(boots(*rows))
    assert run_hop_check(d, graph) == 1
    out = capsys.readouterr().out
    assert [x for x in want if x not in out] == [], out


def test_a_hop_without_the_boot_before_it_fails(tmp_path, capsys):
    d, graph = evidence(tmp_path, hop=True)
    assert run_hop_check(d, graph, "") == 1
    assert "FAIL boots" in capsys.readouterr().out


@pytest.mark.parametrize("before,rows,want", [
    ("2", [("1", []), ("2", [])], "PASS boots              no hop, 0 boots since " + "2" * 12),
    ("1", [("1", []), ("2", [])], "FAIL boots              no hop, 1 boot since " + "1" * 12),
    ("9", [("1", []), ("2", [])], "FAIL boots"),
    ("", [("1", []), ("2", [])], "FAIL boots"),
])
def test_an_install_has_no_boot_after_its_own(tmp_path, capsys, before, rows, want):
    d, graph = evidence(tmp_path)
    (d / "avc.txt").write_text(boots(*rows))
    assert run_check(d, graph, "--boot-before", before * 32) == int(want.startswith("FAIL"))
    assert want in capsys.readouterr().out


TWO_HOPS = [{"from": "v2.7.1", "to": "v2.7.2", "result": "ok"},
            {"from": "v2.7.2", "to": "v2.7.3", "result": "replanned"},
            {"from": "v2.7.2", "to": "v2.7.3", "result": "ok"}]


@pytest.mark.parametrize("rows,result", [
    # the release between is not the candidate: its denials only warn
    ([("1", []), ("2", [AVC_OTHER]), ("3", [])], 0),
    ([("1", []), ("2", []), ("3", [AVC_OTHER])], 1),
    ([("1", []), ("2", [])], 1),
    ([("1", []), ("2", []), ("3", []), ("4", [])], 1),
])
def test_a_path_has_one_boot_per_hop(tmp_path, capsys, rows, result):
    d, graph = evidence(tmp_path, hop=True)
    edit(d, "status.json", lambda s: s["state"].update(history=TWO_HOPS))
    (d / "avc.txt").write_text(boots(*rows))
    assert run_hop_check(d, graph, start="v2.7.1") == result, capsys.readouterr().out


@pytest.mark.parametrize("start,history,rows", [
    # the two hops of one lab run, each from golden disks: the boot of the
    # install, the cold start, and then one boot per hop
    ("v2.7.2", TWO_HOPS[2:], [("0", []), ("1", []), ("2", [])]),
    ("v2.7.1", TWO_HOPS, [("0", []), ("1", []), ("2", []), ("3", [])]),
])
def test_each_hop_from_golden_disks_is_counted_from_its_cold_start(tmp_path, capsys, start, history, rows):
    d, graph = evidence(tmp_path, hop=True)
    edit(d, "status.json", lambda s: s["state"].update(history=history))
    (d / "avc.txt").write_text(boots(*rows))
    assert run_hop_check(d, graph, before="1" * 32, start=start) == 0, capsys.readouterr().out
    assert run_hop_check(d, graph, before="0" * 32, start=start) == 1
    (d / "avc.txt").write_text(boots(*rows, ("4", [])))         # a crash after it
    assert run_hop_check(d, graph, before="1" * 32, start=start) == 1


@pytest.mark.parametrize("start,history", [
    ("v2.7.2", []),
    ("v2.7.0", TWO_HOPS),                   # it did not start there
    ("v2.7.1", [TWO_HOPS[0], dict(TWO_HOPS[2], **{"from": "v2.7.0"})]),
])
def test_the_hops_go_from_the_start_to_the_candidate(tmp_path, capsys, start, history):
    d, graph = evidence(tmp_path, hop=True)
    edit(d, "status.json", lambda s: s["state"].update(history=history))
    assert run_hop_check(d, graph, start=start) == 1
    assert "FAIL boots" in capsys.readouterr().out


def test_denials_that_could_not_be_read_fail(tmp_path, capsys):
    d, graph = evidence(tmp_path)
    (d / "avc.txt.err").write_text("boot 0: exit 255\n")
    assert run_check(d, graph) == 1
    assert "FAIL avc" in capsys.readouterr().out


@pytest.mark.parametrize("units,result,label", [
    ("k4all-cni-firewalld.path    loaded failed failed K4All - Watch\n"
     "k4all-cni-firewalld.service loaded failed failed K4All - Open\n", 0, "WARN systemd"),
    ("k4all-cni-firewalld.service loaded failed failed K4All - Open\n"
     "kubelet.service loaded failed failed kubelet\n", 1, "FAIL systemd"),
])
def test_known_failed_units_only_warn(tmp_path, capsys, units, result, label):
    d, graph = evidence(tmp_path)
    (d / "failed-units.txt").write_text(units)
    assert run_check(d, graph) == result
    assert label in capsys.readouterr().out


@pytest.mark.parametrize("lost", [
    lambda d: (d / "failed-units.txt").unlink(),
    lambda d: (d / "failed-units.txt.err").write_text("exit 255\n"),   # collect.sh: ssh failed
])
def test_failed_units_that_could_not_be_read_fail(tmp_path, capsys, lost):
    d, graph = evidence(tmp_path)
    lost(d)
    assert run_check(d, graph) == 1
    assert "FAIL systemd" in capsys.readouterr().out


def test_a_known_failure_fixed_in_a_release_fails_from_that_release(tmp_path, capsys):
    """#212 is fixed in v2.7.4: its failed units are known only before it."""
    d, graph = evidence(tmp_path, version="v2.7.4")
    (d / "failed-units.txt").write_text(
        "k4all-cni-firewalld.path    loaded failed failed K4All - Watch\n")
    assert node_checks.main(["check", str(d), "--version", "v2.7.4", "--graph", str(graph),
                             "--graph-url", GRAPH_URL,
                             "--allow", os.path.join(VM, "avc-allow.txt"),
                             "--known-units", os.path.join(VM, "known-failed-units.txt")]) == 1
    assert "FAIL systemd" in capsys.readouterr().out


@pytest.mark.parametrize("version,applies", [
    ("v2.7.3", True), ("v2.6.7", True), ("v2.7.4", False), ("v2.8.0", False),
    ("v2.7.4-rc.1", False), ("main", True), ("", True),
])
def test_before_rules_apply_to_older_releases(tmp_path, version, applies):
    path = tmp_path / "known.txt"
    path.write_text("# a comment\nbefore v2.7.4: ^fixed\\.service\n^always\\.service\n")
    rules = node_checks.load_allow(str(path), version)
    assert any(r.search("fixed.service") for r in rules) is applies
    assert any(r.search("always.service") for r in rules)


UNITS_V273 = ("k4all-cni-firewalld.path    loaded failed failed K4All - Watch\n"
              "kubelet.service loaded failed failed kubelet\n")


@pytest.mark.parametrize("version,out,err", [
    # The start release of a hop installs with its own known bug (#212).
    ("v2.7.3", ["kubelet.service"], ["k4all-cni-firewalld.path"]),
    # From the release of the fix it is no longer known.
    ("v2.7.4", ["k4all-cni-firewalld.path", "kubelet.service"], []),
])
def test_units_splits_known_failed_units_by_release(capsys, monkeypatch, version, out, err):
    monkeypatch.setattr("sys.stdin", io.StringIO(UNITS_V273))
    assert node_checks.main(["units", os.path.join(VM, "known-failed-units.txt"),
                             "--version", version]) == 0
    got = capsys.readouterr()
    assert [x.split()[0] for x in got.out.splitlines()] == out
    assert [x.split()[1] for x in got.err.splitlines()] == err


def edit(d, name, change):
    path = d / name
    data = json.loads(path.read_text())
    change(data)
    path.write_text(json.dumps(data))


def test_checks_pass_on_a_healthy_node(tmp_path, capsys):
    d, graph = evidence(tmp_path)
    assert run_check(d, graph) == 0, capsys.readouterr().out


def test_checks_pass_after_a_hop(tmp_path, capsys):
    d, graph = evidence(tmp_path, hop=True)
    assert run_hop_check(d, graph) == 0, capsys.readouterr().out


@pytest.mark.parametrize("count,result", [("1", 0), ("3", 1)])
def test_checks_count_the_nodes_of_the_cluster(tmp_path, capsys, count, result):
    d, graph = evidence(tmp_path)
    assert run_check(d, graph, "--nodes", count) == result
    assert ("1 nodes in the cluster, expected 3" in capsys.readouterr().out) == bool(result)


def test_avc_of_a_gated_boot_fails(tmp_path, capsys):
    d, graph = evidence(tmp_path)
    (d / "avc.txt").write_text(boots(("1", [AVC_OTHER]), ("2", [])))
    assert node_checks.main(["check", str(d), "--version", "v2.7.3", "--graph",
                             str(graph), "--allow",
                             os.path.join(VM, "avc-allow.txt")]) == 1
    out = capsys.readouterr().out
    assert "FAIL avc" in out and 'comm="cat"' in out


# The denials avc-allow.txt accepts, as the journal of a node has them.
AVC_HOSTNAMED = ('2026-12-09T01:16:37+00:00 kube-bootstrap-x audit[2475]: AVC avc:  denied  '
                 '{ unlink } for  pid=2475 comm="systemd-hostnam" name="default-hostname" '
                 'dev="tmpfs" ino=777 scontext=system_u:system_r:systemd_hostnamed_t:s0 '
                 'tcontext=system_u:object_r:init_var_run_t:s0 tclass=file permissive=0')


@pytest.mark.parametrize("line,allowed", [
    (AVC_ALLOWED, True),
    (AVC_ALLOWED.replace("qemu-kvm", "qemu-img"), True),
    (AVC_HOSTNAMED, True),
    (AVC_HOSTNAMED.replace("{ unlink }", "{ write }"), False),
    (AVC_OTHER, False),
])
def test_allow_list(line, allowed):
    rules = node_checks.load_allow(os.path.join(VM, "avc-allow.txt"))
    assert any(r.search(line) for r in rules) is allowed


def test_avc_check_needs_audit_records(tmp_path, capsys):
    d, graph = evidence(tmp_path)
    (d / "avc.txt").write_text("## boot 0 %s audit-lines=0\n" % ("2" * 32))
    assert run_check(d, graph) == 1
    assert "no audit records" in capsys.readouterr().out


@pytest.mark.parametrize("name,change,label", [
    ("pods.json", lambda p: p["items"].append(pod("early", "10.85.0.4")), "FAIL crio-bridge"),
    ("pods.json", lambda p: p["items"].append(pod("slow", "10.100.0.9", ready=False)),
     "FAIL pods"),
    ("releasemanifest.json",
     lambda rm: rm["status"]["components"]["calico"].update(state="Failed"), "FAIL components"),
    ("releasemanifest.json",
     lambda rm: rm["status"]["components"]["calico"].update(installedVersion="v3.32.4"),
     "FAIL components"),
    ("releasemanifest.json",
     lambda rm: rm["status"]["components"]["kube-vip"].update(state="Installed"),
     "FAIL components"),
    ("releasemanifest.json",
     lambda rm: rm["spec"]["components"]["calico"].update(version="v3.32.4"), "FAIL manifest"),
    ("releasemanifest.json",
     lambda rm: rm["status"].update(conditions=[{"type": "DowngradeRefused",
                                                  "status": "True"}]), "FAIL conditions"),
    ("status.json", lambda s: s.update(version="v2.7.2"), "FAIL release"),
    ("status.json", lambda s: s.update(state={"phase": "SYNC", "hold": {"reason": "x"}}),
     "FAIL upgrade-status"),
    ("nodes.json", lambda n: n["items"][0]["status"]["nodeInfo"].update(
        kubeletVersion="v1.36.6"), "FAIL node"),
    ("operator-deploy.json", lambda o: o["spec"]["template"]["spec"]["containers"][0].update(
        image="ghcr.io/gpillon/k4all-operator:v0.7.0"), "FAIL manifest"),
])
def test_checks_fail(tmp_path, capsys, name, change, label):
    d, graph = evidence(tmp_path)
    edit(d, name, change)
    assert run_check(d, graph) == 1
    assert label in capsys.readouterr().out


@pytest.mark.parametrize("config", [
    "mode: manual\n",
    "mode: auto\ngraphUrl: %s\n" % GRAPH_URL,
    "mode: manual\ngraphUrl: https://github.com/gpillon/k4all/releases/latest/download/x\n",
])
def test_checks_need_the_test_graph_in_mode_manual(tmp_path, capsys, config):
    d, graph = evidence(tmp_path)
    (d / "upgrade-config.yaml").write_text(config)
    assert run_check(d, graph) == 1
    assert "FAIL upgrade-config" in capsys.readouterr().out


def test_hop_check_needs_the_candidate_image_and_commit(tmp_path, capsys):
    d, graph = evidence(tmp_path)
    assert run_check(d, graph, "--start", "v2.7.2", "--digest", "sha256:" + "cd" * 32) == 1
    out = capsys.readouterr().out
    assert "FAIL image" in out and "FAIL upgrade-status" in out


def test_settled_waits_for_components_and_pods(tmp_path, capsys):
    d, _ = evidence(tmp_path)
    assert node_checks.main(["settled", str(d)]) == 0
    edit(d, "releasemanifest.json",
         lambda rm: rm["status"]["components"]["calico"].update(state="Upgrading"))
    assert node_checks.main(["settled", str(d)]) == 1
    assert "calico=Upgrading" in capsys.readouterr().out


def test_settled_waits_until_no_pod_is_on_the_crio_bridge(tmp_path, capsys):
    # Every pod can run and be ready before the handover
    # (k4all-crio-bridge-handover.service) moves the early ones. A slow lab
    # showed it.
    d, _ = evidence(tmp_path)
    edit(d, "pods.json", lambda p: p["items"].append(pod("early", "10.85.0.4")))
    assert node_checks.main(["settled", str(d)]) == 1
    assert "10.85.0.4" in capsys.readouterr().out


PRUNE = {
    "image-prune-timer.txt": "enabled\n",
    "image-prune-unit.txt": "Result=success\nExecMainStatus=0\n"
                            "idle: no hop has finished on this node\n",
    "image-prune.txt": "90 images, 1 unused, 1 of them due (asked for now); ...\n"
                       "would remove quay.io/x/old:v1, quay.io/x/old@sha256:aa "
                       "[0ld1d] (12 MiB)\n",
    "static-images.txt": "    image: registry.k8s.io/etcd:3.7.0-0\n",
    "pods.json": json.dumps({"items": [{
        "spec": {"nodeName": "n1", "containers": [{"image": "quay.io/x/new:v2"}]}}]}),
    "nodes.json": json.dumps({"items": [{}]}),
}


def prune_check(tmp_path, version="v2.8.0", **changes):
    files = dict(PRUNE, **{k.replace("__", ".").replace("_", "-"): v
                           for k, v in changes.items()})
    for name, text in files.items():
        if text is not None:
            (tmp_path / name).write_text(text)
    rep = node_checks.Report()
    node_checks.check_image_prune(rep, str(tmp_path), version)
    return rep.failed


def test_image_prune_is_checked_from_v280(tmp_path):
    empty = dict.fromkeys(("image_prune_timer__txt", "image_prune_unit__txt",
                           "image_prune__txt"))
    assert prune_check(tmp_path, "v2.7.8", **empty) == 0    # does not have it
    assert prune_check(tmp_path, "v2.8.0-rc.1", **empty) == 1
    assert prune_check(tmp_path, "v2.8.0-rc.1") == 0


@pytest.mark.parametrize("changes", [
    {"image_prune_timer__txt": "disabled\n"},
    {"image_prune_unit__txt": "Result=exit-code\nExecMainStatus=1\n"},
    {"image_prune_unit__txt": "Result=success\nExecMainStatus=0\n"
                              "skipped, nothing removed: crictl: rc 1\n"},
    {"image_prune__txt": "REFUSED, nothing removed: crictl: rc 1\n"},
    {"pods__json": None},
])
def test_image_prune_check_fails_when_it_does_not_run(tmp_path, changes):
    assert prune_check(tmp_path, **dict({"static_images__txt": None}, **changes)) == 1


@pytest.mark.parametrize("line, pod", [
    ("quay.io/x/new:v2 [1d]", {}),
    ("quay.io/x/new:v2, quay.io/x/new@sha256:bb [1d]", {}),
    ("registry.k8s.io/etcd:3.7.0-0 [1d]", {}),
    ("docker.io/library/nginx:latest [1d]", {"spec": {"containers": [{"image": "nginx"}]}}),
    ("docker.io/x/y@sha256:cc [1d]", {"spec": {"initContainers": [{"image": "x/y:1@sha256:cc"}]}}),
    ("no name [abc123]", {"status": {"containerStatuses": [{"imageID": "abc123"}]}}),
])
def test_image_prune_check_fails_on_an_image_a_pod_names(tmp_path, line, pod):
    text = "9 images, 1 unused, ...\nwould remove %s (1 MiB)\n" % line
    pods = json.loads(PRUNE["pods.json"])
    pods["items"].append(pod)
    assert prune_check(tmp_path, image_prune__txt=text, pods__json=json.dumps(pods)) == 1


def test_image_prune_check_reads_the_pods_of_its_own_node(tmp_path):
    pods = json.loads(PRUNE["pods.json"])
    pods["items"].append({"spec": {"nodeName": "n2",
                                   "containers": [{"image": "quay.io/x/old:v1"}]}})
    files = {"pods__json": json.dumps(pods), "nodes__json": json.dumps({"items": [{}, {}]})}
    assert prune_check(tmp_path, node_user__txt="system:node:n1", **files) == 0
    assert prune_check(tmp_path, node_user__txt="system:node:n2", **files) == 1


# --- k4all-cni-switch check, from v2.8.0 (k4all#311) --------------------------

CNI_CHECK = {"version": 1, "cni": ["calico"], "leftovers": [],
             "bootID": "5b0f3a52-9d0c-4d1e-8a35-0c8f5d3a1e11", "firewalld": "off",
             "switch": {"id": "", "from": "", "cleaned": False, "rebooted": False}}


def cni_evidence(tmp_path, release="v2.8.0", result=CNI_CHECK, **change):
    """A healthy node on ``release`` with what `k4all-cni-switch check`
    printed there (collect.sh: cni-switch.txt)."""
    d, graph = evidence(tmp_path, version=release)
    manifest = copy.deepcopy(IMAGE_MANIFEST)
    manifest["spec"]["osImage"]["imageTag"] = release
    (d / "image-release.yaml").write_text(yaml.safe_dump(manifest))
    edit(d, "clusterconfig.json",
         lambda cc: cc.update(spec={"networking": {"cni": {"type": "calico"}}}))
    # what the other check from v2.8.0 reads (the image prune)
    for name, text in PRUNE.items():
        if not name.endswith(".json"):
            (d / name).write_text(text)
    edit(d, "pods.json", lambda p: p["items"][0]["spec"].update(
        nodeName="node", containers=[{"image": "quay.io/x/new:v2"}]))
    if result is not None:
        (d / "cni-switch.txt").write_text(
            "K4ALL-RESULT %s\n" % json.dumps(dict(result, **change)))
    return d, graph


def run_check_of(d, graph, version):
    return node_checks.main(["check", str(d), "--version", version, "--graph", str(graph),
                             "--graph-url", GRAPH_URL,
                             "--allow", os.path.join(VM, "avc-allow.txt"),
                             "--known-units", os.path.join(VM, "known-failed-units.txt"),
                             "--boot-before", "2" * 32])


@pytest.mark.parametrize("version", ["v2.8.0", "v2.8.0-rc.1", "v2.9.0"])
def test_a_fresh_node_runs_its_cni_and_has_nothing_of_another(tmp_path, capsys, version):
    d, graph = cni_evidence(tmp_path, release=version)
    out = (run_check_of(d, graph, version), capsys.readouterr().out)
    assert out[0] == 0 and "PASS cni-switch" in out[1], out[1]


@pytest.mark.parametrize("change,word", [
    ({"leftovers": ["/opt/cni/bin/cilium-cni"]}, "/opt/cni/bin/cilium-cni"),
    ({"cni": ["cilium"]}, "the ClusterConfig says calico"),
    ({"cni": ["calico", "cilium"]}, "calico and cilium"),
    ({"cni": []}, "no CNI"),
    ({"switch": {"id": "1a2b3c4d", "from": "calico", "cleaned": True,
                 "rebooted": True}}, "1a2b3c4d"),
    ({"version": 2}, "no result of version 1"),
    ({"error": "NotRoot", "message": "must run as root"}, "NotRoot"),
])
def test_the_cni_switch_check_fails(tmp_path, capsys, change, word):
    d, graph = cni_evidence(tmp_path, **change)
    assert run_check_of(d, graph, "v2.8.0") == 1
    out = capsys.readouterr().out
    assert "FAIL cni-switch" in out and word in out


def test_a_v2_8_0_node_without_the_tool_fails(tmp_path, capsys):
    d, graph = cni_evidence(tmp_path, result=None)
    (d / "cni-switch.txt").write_text("")
    (d / "cni-switch.txt.err").write_text("sudo: k4all-cni-switch: command not found\nexit 1\n")
    assert run_check_of(d, graph, "v2.8.0") == 1
    out = capsys.readouterr().out
    assert "FAIL cni-switch" in out and "command not found" in out


@pytest.mark.parametrize("version", ["v2.7.8", "v2.7.3"])
def test_older_releases_have_no_cni_switch_check(tmp_path, capsys, version):
    """The tool is in the image from v2.8.0: a hop's start or an older
    release under test is not asked for it."""
    d, graph = cni_evidence(tmp_path, release=version, result=None)
    out = (run_check_of(d, graph, version), capsys.readouterr().out)
    assert out[0] == 0 and "cni-switch" not in out[1], out[1]


def test_collect_saves_the_cni_switch_check():
    with open(os.path.join(VM, "collect.sh"), encoding="utf-8") as fh:
        assert "grab cni-switch.txt sudo k4all-cni-switch check\n" in fh.read()
