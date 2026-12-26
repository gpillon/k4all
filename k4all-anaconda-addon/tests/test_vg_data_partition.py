"""Which partition the installer takes for vg_data in a disk layout that a person
made: only one that holds nothing (it used to take the first one that is not
mounted, and pvcreate -f wrote over it, #465)."""

import subprocess
from types import SimpleNamespace

import pytest

from com_k4all_installer.service import installation

LINUX = "0fc63daf-8483-4772-8e79-3d69d8477de4"
LVM = "E6D6D379-F507-44C2-A23C-238F2A3DF928"
BIOS_BOOT = "21686148-6449-6e6f-744e-656564454649"
ESP = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"

BOOT = {"name": "sda1", "mount": "/boot", "holds": "xfs", "type": LINUX}
ROOT = {"name": "sda2", "holds": "LVM2_member", "type": LVM, "pv": True}


class Disk:
    """The commands the task runs, over a disk with these partitions."""

    def __init__(self, partitions, vg_data=False):
        self.partitions = {"/dev/" + p["name"]: p for p in partitions}
        self.vg_data, self.changes = vg_data, []

    def run(self, cmd, **_kwargs):
        def answer(rc, out=""):
            return SimpleNamespace(returncode=rc, stdout=out, stderr="")
        name, last = cmd[0], self.partitions.get(cmd[-1])
        if name == "vgdisplay":
            return answer(0 if self.vg_data else 5)
        if cmd[:3] == ["lsblk", "-no", "PKNAME"]:
            return answer(0, "sda\n")
        if cmd[:2] == ["lsblk", "-lno"]:
            return answer(0, "sda disk\n" + "".join(
                "%s part %s\n" % (p["name"], p.get("mount", ""))
                for p in self.partitions.values()))
        if cmd[:2] == ["lsblk", "-dno"]:
            return answer(0, last["type"] + "\n")
        if name == "pvs":
            return answer(0 if last.get("pv") else 5)
        if name == "blkid":
            return answer(last.get("probe", 0 if last.get("holds") else 2))
        if name in ("pvcreate", "vgcreate"):
            self.changes.append(cmd)
            return answer(0)
        raise AssertionError("unexpected: %s" % cmd)


@pytest.fixture
def setup(monkeypatch, tmp_path):
    def run(*partitions, **kwargs):
        disk = Disk([BOOT, ROOT, *partitions], **kwargs)
        monkeypatch.setattr(subprocess, "run", disk.run)
        installation.K4AllInstallationTask(str(tmp_path), "bootstrap", {})._setup_vg_data()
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
    {"type": LINUX, "probe": 8},                    # blkid: more than one answer
    {"type": LINUX, "mount": "/srv"},
    {"holds": "LVM2_member", "type": LVM, "pv": True},
], ids=["data", "encrypted", "ESP", "BIOS boot", "type unknown", "not sure", "mounted", "PV"])
def test_a_partition_with_something_on_it_is_never_taken(setup, partition):
    assert setup({"name": "sda4", **partition}) == []
    # number 5 was the last resort, whatever it held
    assert setup({"name": "sda5", **partition}) == []
    # and an empty one after it is found
    assert setup({"name": "sda4", **partition}, {"name": "sda6", "type": LINUX})[0] == \
        ["pvcreate", "/dev/sda6"]


def test_a_vg_data_of_the_disk_layout_is_left_alone(setup):
    assert setup({"name": "sda4", "type": LINUX}, vg_data=True) == []
