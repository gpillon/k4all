"""bootc/scripts/remaster-iso.sh: what the boot menu of the installer ISO gets. The ISO is a
directory here, and a stand-in for xorriso takes it apart and puts it together."""

import os
import shutil
import subprocess

import pytest

from conftest import REPO

# -extract / DIR unpacks the ISO, -as mkisofs packs the current directory.
XORRISO = r"""#!/bin/bash
case "$*" in
*-report_el_torito*) echo "-V 'K4all'" ;;
*-pvd_info*) echo "Volume Id    : K4all" ;;
*-extract*) cp -r "$C/iso" "${@: -1}" ;;
*mkisofs\ -o*) cp -r . "$C/out" ;;
esac
"""
GRUB = """set timeout=60
menuentry 'Install Fedora 45' --class fedora {
\tlinux /images/pxeboot/vmlinuz inst.stage2=hd:LABEL=K4all inst.ks=hd:LABEL=K4all:/osbuild.ks quiet
\tinitrd /images/pxeboot/initrd.img
}
menuentry 'Test this media & install Fedora 45' --class fedora {
\tlinuxefi /images/pxeboot/vmlinuz inst.stage2=hd:LABEL=K4all rd.live.check quiet
\tinitrdefi /images/pxeboot/initrd.img
}
"""
ISOLINUX = """timeout 600
label linux
  menu label ^Install Fedora 45
  kernel vmlinuz
  append initrd=initrd.img inst.stage2=hd:LABEL=K4all quiet
"""
ALWAYS = ["plymouth.enable=0", "systemd.show_status=1"]
ADDON = "inst.updates=hd:LABEL=K4all:/images/k4all_updates.img"


@pytest.fixture
def host(tmp_path):
    """The script in a tree of its own, an ISO, and the stand-in."""
    scripts = tmp_path / "bootc" / "scripts"
    scripts.mkdir(parents=True)
    shutil.copy(os.path.join(REPO, "bootc", "scripts", "remaster-iso.sh"), scripts)
    for path, text in (("EFI/BOOT/grub.cfg", GRUB), ("boot/grub2/grub.cfg", GRUB), ("isolinux/isolinux.cfg", ISOLINUX)):
        file = tmp_path / "iso" / path
        file.parent.mkdir(parents=True)
        file.write_text(text)
    (tmp_path / "in.iso").write_text("an ISO")
    (tmp_path / "bin").mkdir()
    xorriso = tmp_path / "bin" / "xorriso"
    xorriso.write_text(XORRISO)
    xorriso.chmod(0o755)
    return tmp_path


def remaster(host):
    """The kernel lines of the three boot menus after the script: {file: [arguments]}."""
    shutil.rmtree(host / "out", ignore_errors=True)
    env = dict(os.environ, C=str(host), PATH="%s:%s" % (host / "bin", os.environ["PATH"]))
    done = subprocess.run([str(host / "bootc/scripts/remaster-iso.sh"), str(host / "in.iso"), str(host / "out.iso")],
                          env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stdout + done.stderr
    return {name: [line.split() for line in (host / "out" / name).read_text().splitlines()
                   if line.split()[:1] in (["linux"], ["linuxefi"], ["append"])]
            for name in ("EFI/BOOT/grub.cfg", "boot/grub2/grub.cfg", "isolinux/isolinux.cfg")}


@pytest.mark.parametrize("addon", [True, False])
def test_every_entry_starts_the_installer_without_plymouth(host, addon):
    # k4all#363: with plymouth the installer could stand still until somebody pressed a key
    if addon:
        (host / "bootc/iso/images").mkdir(parents=True)
        (host / "bootc/iso/images/k4all_updates.img").write_text("the addon")
    menus = remaster(host)
    assert [len(lines) for lines in menus.values()] == [2, 2, 1]
    for name, lines in menus.items():
        for line in lines:
            assert line[-len(ALWAYS + [ADDON] * addon):] == ALWAYS + [ADDON] * addon, name
            assert "quiet" in line and "inst.stage2=hd:LABEL=K4all" in line, name


def test_an_iso_that_has_the_arguments_keeps_them_once(host):
    first = remaster(host)
    shutil.rmtree(host / "iso")
    shutil.copytree(host / "out", host / "iso")
    assert remaster(host) == first
