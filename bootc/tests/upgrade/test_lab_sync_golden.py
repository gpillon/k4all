"""The lab's sync scenario from golden disks (bootc/tests/lab/lab-golden.sh), as a hop
does it, offline: the cluster of test_lab_sync.py, and with Ceph the one of
test_lab_sync_ceph.py, whose nodes start from disks in place of an install."""

import pytest

import test_lab_cluster as cluster
import test_lab_sync as base
import test_lab_sync_ceph as sick
import test_lab_workloads as hop
from test_lab_sync import CONTROL, IMAGE, START, WORKER1, lab, report, runs, world, write  # noqa: F401
from test_lab_sync_via import asked

# In front of the stand-in: a node that was started from its disks.
SSH = r"""#!/bin/bash
inner=$(dirname "$0")/vm-ssh.inner
case "$*" in
*btime*) case "$SSH_HOST" in *.11) n=b ;; *.21) n=w ;; *) n=x ;; esac; echo "$n boot-now 1000" ;;
*"get nodes -o json"*) "$inner" "$@" | sed 's/"status": {"conditions"/"status": {"nodeInfo": {"bootID": "boot-now"}, "conditions"/g' ;;
*) exec "$inner" "$@" ;;
esac
"""


@pytest.fixture
def golden(world, monkeypatch):  # noqa: F811
    """golden(SET) puts a whole set of that name in the lab, last of all."""
    monkeypatch.setenv("GH_TOKEN", "t")
    monkeypatch.setenv("LAB_GOLDEN", str(world / "golden"))
    monkeypatch.setenv("LAB_GOLDEN_DEVICE", str(world / "no-device"))
    monkeypatch.setenv("LAB_GOLDEN_NOTES", str(world / "virtio-golden-"))

    def make(name):
        assets = hop.ASSETS.replace("v2.7.6", name.split("/")[0])
        (world / "assets").write_text(assets)
        ssh = world / "tests" / "vm" / "vm-ssh.sh"
        ssh.rename(ssh.with_name("vm-ssh.inner"))
        ssh.write_text(SSH)
        ssh.chmod(0o755)
        for tool, text in hop.TOOLS.items():
            (world / "bin" / tool).write_text("#!/bin/bash\n" + text)
            (world / "bin" / tool).chmod(0o755)
        return hop.golden_set(world, name, assets)[0]
    return make


def steps(world):  # noqa: F811
    words = ("targetRelease", "patch clusterconfig", "k4all-upgrade run")
    return [next(w for w in words if w in c) for c in cluster.calls(world, "ssh") if any(w in c for w in words)]


def installed(world):  # noqa: F811
    return cluster.calls(world, "fetch") + cluster.calls(world, "install") + (world / "joined").read_text().split()


@pytest.mark.parametrize("via", ["command", "operator", "timer"])
def test_a_sync_starts_from_golden_disks_of_the_image_release(golden, world, via):  # noqa: F811
    name = IMAGE + "/lab-2node/none"
    directory = golden(name)
    proc = asked(world, via)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert installed(world) == [] and len(cluster.calls(world, "qemu")) == 2
    copies = cluster.calls(world, "qemu-img")
    assert len(copies) == 2 and all("-b %s/" % directory in c for c in copies)
    got = cluster.result(world)
    assert (got["golden"]["used"], got["golden"]["set"], got["golden"]["warn"]) == (True, name, False)
    assert isinstance(got["boot_seconds"], int) and isinstance(got["sync_seconds"], int)
    assert got["install_seconds"] is None and got["hop"] is None and got["passed"] is True
    # the disks have an old graph address and mode: this job writes its own
    for ip in (CONTROL, WORKER1):
        config = (world / ("config-" + ip)).read_text()
        assert "graphUrl: http://10.213.77.1:" in config
        assert config.startswith("mode: %s\n" % ("auto" if via == "timer" else "manual"))
    assert cluster.alive(world) == []


def test_a_sync_from_golden_disks_of_an_older_release_hops_first(golden, world):  # noqa: F811
    golden(START + "/lab-2node/none")
    proc = base.sync(world, START)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert installed(world) == [] and steps(world) == ["targetRelease", "k4all-upgrade run"]
    got = cluster.result(world)
    assert got["golden"]["used"] is True and got["golden"]["set"] == START + "/lab-2node/none"
    assert (got["start"], got["hop"]["start"], got["hop"]["workloads"]) == (START, START, "none")


def test_ceph_of_the_golden_disks_is_used_and_not_made_again(golden, world):  # noqa: F811
    sick.ceph_world(world)
    directory = golden(IMAGE + "/lab-3node/ceph-vm")
    proc = sick.ceph_sync(world)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert installed(world) == [] and steps(world) == ["patch clusterconfig", "k4all-upgrade run"]
    copies = cluster.calls(world, "qemu-img")
    # no blank data disk: each is a copy of the set's
    assert len(copies) == 6 and all("-b %s/" % directory in c for c in copies)
    checks = sick.said(world)
    assert {checks[n]["result"] for n in ("guest-before", "ceph", "guest", "ceph-sync", "no-drain")} == {"PASS"}


def test_a_hop_of_golden_disks_with_ceph_waits_for_ceph_before_and_after(golden, world):  # noqa: F811
    sick.ceph_world(world)
    golden(START + "/lab-3node/ceph-vm")
    proc = sick.ceph_sync(world, START)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert installed(world) == []
    assert steps(world) == ["patch clusterconfig", "targetRelease", "patch clusterconfig", "k4all-upgrade run"]
    got = cluster.result(world)
    first = got["hop"]
    assert (first["passed"], first["workloads"], got["passed"]) == (True, "ceph-vm", True)
    names = [c["name"] for c in first["checks"] if c["node"] == "cluster"]
    # the operator's report has an unhealthy Ceph as a blocker
    assert names.index("hop") < names.index("ceph-rollout") < names.index("ceph-settled") < names.index("ceph") \
        < names.index("readiness-after")
    # the guest and the sampler are the sync's
    assert "guest-before" not in names and sick.said(world)["guest-before"]["result"] == "PASS"


@pytest.mark.parametrize("looks,failures,settled", [
    (3, [], "PASS"), (0, ["hop: control", "hop: worker1", "hop: worker2", "cluster"], "WARN")])
def test_the_node_checks_of_that_hop_wait_until_rook_has_moved_every_daemon(golden, world, looks, failures, settled):  # noqa: F811
    sick.ceph_world(world, sick.SAME)
    golden(START + "/lab-3node/ceph-vm")
    hop.rook_is_late(world, looks, ssh="vm-ssh.inner")
    proc = sick.ceph_sync(world, START, ROLLOUT_TIMEOUT="20" if looks else "2")
    got = cluster.result(world)
    # a daemon that Rook leaves behind is red for the sync, not for the hop before it
    assert [f.split(": FAIL ", 1)[0] for f in got["failures"]] == failures, got["failures"]
    assert all(": FAIL ceph-rollout " in f and " the end of the sync" in f for f in got["failures"][3:])
    assert proc.returncode == bool(failures) and got["sync_seconds"] is not None
    for name in ("ceph-rollout", "ceph-settled"):
        [row] = [c for c in got["hop"]["checks"] if c["name"] == name]
        assert row["result"] == settled and " the end of the hop" in row["text"], row


def test_a_ceph_of_golden_disks_that_does_not_come_back_ends_before_the_hop(golden, world):  # noqa: F811
    write(sick.ceph_world(world), {"ceph": sick.ceph("HEALTH_WARN", ["MON_DOWN"])})
    golden(START + "/lab-3node/ceph-vm")
    assert sick.ceph_sync(world, START, SETUP_TIMEOUT="2").returncode == 1
    assert "targetRelease" not in steps(world) and runs(world) == []
    assert any("Ceph or KubeVirt is not ready" in f for f in cluster.result(world)["failures"])


def test_a_ceph_that_the_hop_leaves_sick_is_red_and_the_sync_still_runs(golden, world):  # noqa: F811
    sick.ceph_world(world)
    golden(START + "/lab-3node/ceph-vm")
    # sick from the end of the hop until its node checks: it has had its time then
    ssh = world / "tests" / "vm" / "vm-ssh.inner"
    text = ssh.read_text()
    assert text.count('[ -e "$C/osd-down" ]') == 1
    ssh.write_text(text.replace('[ -e "$C/osd-down" ]',
                                '[ -e "$C/hopped" ] && [ ! -s "$C/jobs" ]'))
    assert sick.ceph_sync(world, START).returncode == 1
    got = cluster.result(world)
    assert got["hop"]["passed"] is False and got["sync_seconds"] is not None
    [failure] = got["failures"]
    assert failure.startswith("hop: cluster: FAIL ceph ") and "OSD_DOWN" in failure


def test_an_installed_cluster_hops_without_ceph_as_before(golden, world):  # noqa: F811
    sick.ceph_world(world)
    proc = sick.ceph_sync(world, START)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert steps(world) == ["targetRelease", "patch clusterconfig", "k4all-upgrade run"]
    got = cluster.result(world)
    assert got["hop"]["workloads"] == "none" and got["golden"]["used"] is False


@pytest.mark.parametrize("change,warn,why", [
    (lambda d: d.rename(d.parent / "x"), False, "there are no golden disks of v2.8.0/lab-2node/none"),
    (lambda d: (d / "golden.json").unlink(), True, "half-written")])
def test_a_sync_without_a_good_set_installs_and_says_why(golden, world, change, warn, why):  # noqa: F811
    change(golden(IMAGE + "/lab-2node/none"))
    proc = base.sync(world)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    got = cluster.result(world)
    assert why in got["golden"]["reason"] and len(cluster.calls(world, "install")) == 2
    assert hop.warned(got, proc) is warn and got["boot_seconds"] is None


@pytest.mark.parametrize("env", [{"LAB_FRESH": "true"}, {"LAB_FAULT": "no-join"}])
def test_a_sync_leaves_golden_disks_aside_when_it_must(golden, world, env):  # noqa: F811
    golden(IMAGE + "/lab-2node/none")
    proc = base.sync(world, **env)
    assert len(cluster.calls(world, "install")) == 2 and cluster.result(world)["golden"] is None
    assert "golden" not in proc.stdout


def test_the_report_of_a_sync_names_its_golden_disks(tmp_path):
    used = {"used": True, "set": "v2.8.0/lab-3node/ceph-vm", "built": "2026-12-24", "reason": "", "warn": False}
    proc = report(tmp_path, golden=used, boot_seconds=180, install_seconds=None, download_seconds=None)
    assert "started from the golden disks of v2.8.0/lab-3node/ceph-vm, built 2026-12-24, in 3 minutes" in proc.stdout
    proc = report(tmp_path, golden=dict(used, used=False, reason="they are damaged", warn=True))
    assert proc.returncode == 0
    assert "WARN, the golden disks should have worked and did not: they are damaged" in proc.stdout
