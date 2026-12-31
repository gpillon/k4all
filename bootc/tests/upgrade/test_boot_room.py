"""The room on /boot for the kernel, the initramfs and the device trees of the
next system. ostree copies them only while the node shuts down for the reboot of
the hop: what does not fit then is found by nobody, and the old system boots."""

import collections
import os

import pytest

from conftest import ku, release, run_cli, write_graph
from test_agent import finish
from test_download_before_drain import STATE, SWITCH, agent, answers, ask, start

MIB = 1024 ** 2
STREAM = [
    release("v2.3.0", "minor", "v2.2.4", "1.35.10", "1.35", 43),
    release("v2.3.1", "patch", "v2.3.0", "1.35.10", "1.35", 43),
    release("v2.4.0", "minor", "v2.3.0", "1.36.6", "1.36", 43),
]
KERNEL = "7.0.4-300.fc45.aarch64"


def put(path, size, letter):
    """A file of ``size`` bytes that takes no space on the disk of the test."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(letter.encode())
        fh.truncate(size)


class Boot:
    """The /boot of a FakeHost, and the systems of its ostree."""

    def __init__(self, host, size):
        self.host, self.size, self.other = host, size, 0
        host.boot_space = lambda: (self.size - self.used(), 4096)
        os.makedirs(host.path(ku.BOOT_ENTRIES))
        host.write("/boot/loader/entries/memtest.conf", "title Memtest\n")

    def used(self):
        top = self.host.path("/boot/ostree")
        return self.other + sum(os.lstat(f).st_size
                                for f in ku._files_below(top).values())

    def system(self, version, letter, dtb=0, kernel=17, initramfs=95):
        """The deployment of a release, as bootc checks it out."""
        top = self.host.path("/sysroot/ostree/deploy/default/deploy/c-%s.0"
                             "/usr/lib/modules/%s/" % (version, KERNEL))
        put(top + "vmlinuz", kernel * MIB, letter)
        put(top + "initramfs.img", initramfs * MIB, letter)
        put(top + "modules.dep", 50 * MIB, letter)      # stays in /usr
        os.makedirs(top + "dtb")                # as `rm -rf dtb/*` leaves it
        if dtb:
            put(top + "dtb/qcom/board.dtb", dtb * MIB, letter)

    def install(self, version, letter):
        """What ostree writes for it when the node shuts down."""
        host, csum = self.host, letter * 64
        entry = {"ostree": {"stateroot": "default", "checksum": "c-" + version,
                            "deploySerial": 0}}
        for name, source in ku.boot_files(host, entry).items():
            put(host.path("/boot/ostree/default-%s/%s" % (csum, name)),
                os.path.getsize(source), letter)
        link = "/ostree/boot.1/default/%s/0" % csum
        os.makedirs(os.path.dirname(host.path("/sysroot" + link)))
        os.symlink("../../../deploy/default/deploy/c-%s.0" % version,
                   host.path("/sysroot" + link))
        host.write("/boot/loader/entries/ostree-%s.conf" % letter,
                   "title k4all\noptions root=UUID=1 rw ostree=%s quiet\n"
                   "linux /ostree/default-%s/vmlinuz-%s\n" % (link, csum, KERNEL))


@pytest.fixture
def node(make_host):
    """A node on v2.3.0, with v2.2.4 for a rollback, each 112 MiB on /boot."""
    host = make_host(version="v2.3.0", kubernetes="1.35.10")
    write_graph(host, STREAM)
    host.rollback_target = {"version": "v2.2.4", "kubernetes": "1.35.6"}
    boot = Boot(host, 350 * MIB)
    for version, letter in (("v2.2.4", "a"), ("v2.3.0", "b")):
        boot.system(version, letter)
        boot.install(version, letter)
    return collections.namedtuple("Node", "host boot")(host, boot)


def called(host, *prefix):
    return [c for c in host.calls if tuple(c[:len(prefix)]) == prefix]


def test_the_system_of_the_rollback_makes_room_for_the_new_one(node):
    """126 MiB are free. With 100 fewer the hop still fits: ostree removes
    v2.2.4 before it writes."""
    node.boot.system("v2.3.1", "c")
    node.boot.other = 100 * MIB
    assert run_cli(node.host, "run", "--to", "v2.3.1", "--yes") == 0
    assert ku.load_state(node.host)["phase"] == "REBOOT"


def test_a_full_boot_stops_the_hop_in_its_preflight(node):
    node.boot.other = 120 * MIB
    node.host.rollback_target["pinned"] = True      # ostree keeps it
    assert run_cli(node.host, "run", "--to", "v2.3.1", "--yes") == 1
    hold = ku.load_state(node.host)["hold"]
    assert hold["phase"] == "PREFLIGHT" and hold["recheck"]
    assert hold["reason"] == (
        "/boot is too full for v2.3.1: its kernel and what belongs to it need "
        "about 116 MiB there, and there is room for 6 MiB (6 free, and 0 that "
        "the hop frees by itself). The node would boot v2.3.0 again. What to "
        "do: docs/upgrade-internals.md, Room on /boot")
    assert not called(node.host, "bootc", "switch"), "nothing was downloaded"

    # unpinned, it goes by itself: the hop starts with no `clear-hold`
    node.boot.system("v2.3.1", "c")
    node.host.rollback_target["pinned"] = False
    assert run_cli(node.host, "resume") == 0
    assert ku.load_state(node.host)["phase"] == "REBOOT"


@pytest.mark.parametrize("spare, starts", [(116, True), (115, False)])
def test_the_smallest_room_that_is_enough(node, spare, starts):
    """112 MiB of files, and 4 beside them."""
    node.boot.system("v2.3.1", "c")
    node.host.rollback_target["pinned"] = True
    node.boot.other = (126 - spare) * MIB
    assert run_cli(node.host, "run", "--to", "v2.3.1", "--yes") == (0 if starts else 1)


def test_an_image_with_device_trees_is_stopped_before_kubeadm_and_the_drain(node):
    """Its size is known only after the download."""
    host = node.host
    write_graph(host, [r for r in STREAM if r["version"] != "v2.3.1"])
    node.boot.system("v2.4.0", "c", dtb=106)
    node.boot.other = 60 * MIB          # 66 free, and 112 of the rollback
    assert run_cli(host, "run", "--to", "v2.4.0", "--yes") == 1
    state = ku.load_state(host)
    assert state["phase"] == "STAGE"
    assert "need 222 MiB there, and there is room for 178 MiB (66 free, and " \
        "112 that the hop frees by itself)" in state["hold"]["reason"]
    assert host.cluster_version == "1.35.10" and host.reboots == 0
    assert not called(host, "systemctl", "stop", "kubelet")
    assert host.operator_scale_history == [], "the operator was never paused"
    assert ku.ANNOTATION_IN_PROGRESS not in host.annotations

    node.boot.other = 0                 # a person made room
    run_cli(host, "clear-hold")
    assert run_cli(host, "resume") == 0
    assert ku.load_state(host)["phase"] == "REBOOT"
    assert len(called(host, "bootc", "switch")) == 1, "it is still there"


def test_a_full_boot_is_said_before_the_drain_and_the_download(node):
    """The operator drains no node whose answer is Failed."""
    node.boot.other = 120 * MIB
    node.host.rollback_target["pinned"] = True
    ask(node.host, "v2.3.1")
    agent(node.host)
    assert node.host.annotations[STATE].startswith(
        "v2.3.1 Failed: /boot is too full for v2.3.1: its kernel and what "
        "belongs to it need about 116 MiB there")
    assert not called(node.host, *SWITCH) and node.host.staged is None

    node.boot.system("v2.3.1", "c")
    node.host.rollback_target["pinned"] = False
    agent(node.host)
    assert node.host.annotations[STATE] == "v2.3.1 Done"


def test_the_real_size_is_checked_before_the_drain_too(node):
    host = node.host
    write_graph(host, [r for r in STREAM if r["version"] != "v2.3.1"])
    node.boot.system("v2.4.0", "c", dtb=106)
    node.boot.other = 60 * MIB
    ask(host, "v2.4.0")
    agent(host)
    failed = host.annotations[STATE]
    assert failed.startswith("v2.4.0 Failed: /boot is too full for v2.4.0")
    assert "need 222 MiB there, and there is room for 178 MiB" in failed
    agent(host)
    assert host.annotations[STATE] == failed
    assert "v2.4.0 Done" not in answers(host)

    # Room is made: the image is there, and the next pass says so.
    node.boot.other = 0
    agent(host)
    assert host.annotations[STATE] == "v2.4.0 Done"
    assert len(called(host, *SWITCH)) == 1
    host.boot_space = lambda: pytest.fail("asked once more, and it fits")
    agent(host)


def test_the_hop_starts_with_the_image_that_fits(node):
    host = node.host
    node.boot.system("v2.3.1", "c")
    ask(host, "v2.3.1")
    agent(host)
    start(host, "v2.3.1")
    agent(host)
    assert finish(host)["phase"] == "DONE"
    assert len(called(host, *SWITCH)) == 1


def test_the_same_kernel_needs_no_room(node):
    """ostree uses the folder that is there. Only the download tells."""
    host = node.host
    node.boot.system("v2.3.1", "b")
    status = host._status()
    staged = {"ostree": {"stateroot": "default", "checksum": "c-v2.3.1",
                         "deploySerial": 0}}
    node.boot.other = 126 * MIB
    assert ku.boot_room(host, status, staged) == (0, 0, 0)
    # one byte of the initramfs is enough to be another system
    put(host.path("/sysroot/ostree/deploy/default/deploy/c-v2.3.1.0/usr/lib/"
                  "modules/%s/initramfs.img" % KERNEL), 95 * MIB, "c")
    assert ku.boot_room(host, status, staged) == (112 * MIB, 0, 112 * MIB)


def test_what_ostree_removes_and_what_it_keeps(node):
    host = node.host
    put(host.path("/boot/ostree/default-%s/vmlinuz-1" % ("e" * 64)), 5 * MIB, "e")
    assert ku.boot_room(host, host._status()).freed == 117 * MIB, \
        "a folder that no boot entry names goes too"
    status = host._status()
    status["status"]["rollback"]["ostree"]["stateroot"] = "fedora-coreos"
    assert ku.boot_room(host, status).freed == 5 * MIB, "another stateroot stays"
    status = host._status()
    status["status"]["otherDeployments"] = [status["status"].pop("rollback")]
    assert ku.boot_room(host, status).freed == 117 * MIB


def test_the_files_that_ostree_copies(node):
    host = node.host
    node.boot.system("v2.3.1", "c", dtb=1)
    entry = {"ostree": {"stateroot": "default", "checksum": "c-v2.3.1",
                        "deploySerial": 0}}
    top = host.path("/sysroot/ostree/deploy/default/deploy/c-v2.3.1.0/usr/lib/"
                    "modules/%s/" % KERNEL)
    put(top + ".vmlinuz.hmac", 100, "c")
    names = {"vmlinuz-" + KERNEL, "initramfs-%s.img" % KERNEL,
             ".vmlinuz-%s.hmac" % KERNEL}
    assert set(ku.boot_files(host, entry)) == names | {"dtb/qcom/board.dtb"}
    put(top + "devicetree", 100, "c")       # one file: the folder is not read
    assert set(ku.boot_files(host, entry)) == names | {"devicetree-" + KERNEL}


@pytest.mark.parametrize("broken", ["entries", "deployment"])
def test_a_boot_that_cannot_be_read_stops_no_hop(node, broken):
    host = node.host
    node.boot.system("v2.3.1", "c")
    node.boot.other = 126 * MIB
    if broken == "entries":
        os.unlink(host.path("/boot/loader/entries/ostree-b.conf"))
    else:
        os.rename(host.path("/sysroot/ostree/deploy"), host.path("/sysroot/gone"))
    assert run_cli(host, "run", "--to", "v2.3.1", "--yes") == 0
    assert any("cannot check the room on /boot" in line for line in host.logs)


def test_a_boot_on_the_disk_of_the_system_has_no_check(node, tmp_path):
    """The root of this test is one filesystem, as such a node's is."""
    for path in ("/boot", ku.OSTREE_REPO):
        os.makedirs(node.host.path(path), exist_ok=True)
    assert ku.Host(str(tmp_path / "root")).boot_space() is None
