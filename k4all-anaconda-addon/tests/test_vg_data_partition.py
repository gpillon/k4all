"""Which partition the installer takes for vg_data in a disk layout that a person
made: only one that holds nothing (with --vg-data-disk it used to take the first
one that is not mounted, and pvcreate -f wrote over it, #465)."""

import subprocess
from types import SimpleNamespace

import pytest

from com_k4all_installer.service import installation

LINUX = "0fc63daf-8483-4772-8e79-3d69d8477de4"
LVM = "E6D6D379-F507-44C2-A23C-238F2A3DF928"
BIOS_BOOT = "21686148-6449-6e6f-744e-656564454649"
NTFS = "0x7"
ESP = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"

BOOT = {"name": "sda1", "mount": "/boot", "holds": "xfs", "type": LINUX}
ROOT = {"name": "sda2", "holds": "LVM2_member", "type": LVM, "pv": True}


class Disk:
    """The commands the task runs, over a disk with these partitions."""

    devices = None                     # LVM's list, which pvcreate adds to

    def __init__(self, partitions, vg_data=False):
        self.partitions = {"/dev/" + p["name"]: p for p in partitions}
        self.vg_data, self.changes = vg_data, []

    def run(self, cmd, **_kwargs):
        def answer(rc, out=""):
            return SimpleNamespace(returncode=rc, stdout=out, stderr="")
        name, last = cmd[0], self.partitions.get(cmd[-1])
        if name == "vgdisplay":
            return answer(0 if self.vg_data else 5)
        if cmd[:2] == ["lsblk", "-lno"]:
            return answer(0, "sda disk\n" + "".join(
                "%s part %s\n" % (p["name"], p.get("mount", ""))
                for p in self.partitions.values()))
        if name == "pvs":
            return answer(0 if last.get("pv") else 5)
        # As a real partition answers (util-linux, on loop devices): blkid -p
        # exits 0 for an empty one too, and 2 for one that cannot be read.
        if name in ("blkid", "wipefs", "head") and last.get("broken") == name:
            return answer(2 if name == "blkid" else 1, b"")
        if name == "blkid":
            assert cmd[1:-1] == ["-p", "-o", "value", "-s", "PART_ENTRY_TYPE"]
            return answer(0, last["type"].encode() + b"\n")
        if name == "wipefs":
            assert cmd[1:-1] == ["-n"], "only looks"
            return answer(0, b"DEVICE OFFSET TYPE\nsda4 0x438 %s\n"
                          % last["holds"].encode() if last.get("holds") else b"")
        if name == "head":
            return answer(0, last.get("start", b"") + bytes(4096))
        if name in ("pvcreate", "vgcreate"):
            self.changes.append(cmd)
            if name == "pvcreate" and self.devices:
                with open(self.devices, "a") as f:
                    f.write("DEVNAME=%s\n" % cmd[-1])
            return answer(0)
        raise AssertionError("unexpected: %s" % cmd)


@pytest.fixture
def setup(monkeypatch, tmp_path):
    def run(*partitions, **kwargs):
        disk = Disk([BOOT, ROOT, *partitions], **kwargs)
        monkeypatch.setattr(subprocess, "run", disk.run)
        installation.K4AllInstallationTask(
            str(tmp_path), "bootstrap", {},
            {"storage": {"vg_data": {"disk": "/dev/sda"}}})._setup_vg_data()
        return disk.changes
    return run


@pytest.mark.parametrize("kind", [LINUX, LVM, "0x83", "0x8e"])
def test_an_empty_linux_partition_becomes_vg_data(setup, kind):
    assert setup({"name": "sda4", "type": kind}) == [
        ["pvcreate", "/dev/sda4"], ["vgcreate", "vg_data", "/dev/sda4"]], "and never with -f"


@pytest.mark.parametrize("partition", [
    {"holds": "ext4", "type": LINUX},
    {"holds": "crypto_LUKS", "type": LINUX},
    {"holds": "vfat", "type": ESP},
    {"type": BIOS_BOOT},
    {"type": ""},
    {"type": NTFS},
    {"type": LINUX, "start": b"rows of a database"},
    {"type": LINUX, "broken": "blkid"},
    {"type": LINUX, "broken": "wipefs"},
    {"type": LINUX, "broken": "head"},
    {"type": LINUX, "mount": "/srv"},
    {"holds": "LVM2_member", "type": LVM, "pv": True},
], ids=["data", "encrypted", "ESP", "BIOS boot", "type unknown", "other type", "no signature",
        "no type read", "no signature read", "no data read", "mounted", "PV"])
def test_a_partition_with_something_on_it_is_never_taken(setup, partition):
    assert setup({"name": "sda4", **partition}) == []
    # number 5 was the last resort, whatever it held
    assert setup({"name": "sda5", **partition}) == []
    # and an empty one after it is found
    assert setup({"name": "sda4", **partition}, {"name": "sda6", "type": LINUX})[0] == \
        ["pvcreate", "/dev/sda6"]


@pytest.mark.parametrize("there", [True, False], ids=["a list", "no list"])
def test_the_installed_system_gets_the_new_partition_in_its_list(
        setup, monkeypatch, tmp_path, there):
    """Anaconda copied the list before vg_data was there."""
    devices = tmp_path / "installer.devices"
    installed = tmp_path / str(devices).lstrip("/")
    monkeypatch.setattr(installation, "LVM_DEVICES", str(devices))
    if there:
        monkeypatch.setattr(Disk, "devices", devices)
        devices.write_text("DEVNAME=/dev/sda2\n")
        installed.parent.mkdir(parents=True)
        installed.write_text("DEVNAME=/dev/sda2\n")
    assert len(setup({"name": "sda6", "type": LINUX})) == 2
    assert installed.exists() == there
    if there:
        assert installed.read_text() == "DEVNAME=/dev/sda2\nDEVNAME=/dev/sda6\n"


def test_a_vg_data_of_the_disk_layout_is_left_alone(setup):
    assert setup({"name": "sda4", "type": LINUX}, vg_data=True) == []
