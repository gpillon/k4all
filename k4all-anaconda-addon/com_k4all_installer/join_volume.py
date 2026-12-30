# K4All Anaconda Addon - the join volume
# Copyright (C) 2024 K4All Project
# SPDX-License-Identifier: GPL-2.0-or-later

"""Turn a join volume into the kickstart of an installation without questions.

The ISOs' kickstarts run this in ``%pre`` and include what it writes. Without
a volume with the label K4ALLNODE that is only the lines given with
``--default``. With one, everything is checked here, before Anaconda starts:
a volume that cannot be used ends in ``stop``, and no disk was written to.
docs/join-volume.md of gpillon/k4all describes the volume.
"""

import argparse
import ipaddress
import json
import os
import re
import subprocess
import sys
import tempfile
import time

if __package__ in (None, ""):       # run as a script by %pre
    sys.path.insert(0, os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))

from com_k4all_installer import join_data, storage_layout  # noqa: E402

LABEL = "K4ALLNODE"
FILE = "node.json"
MAX_BYTES = 256 * 1024
NET = "/sys/class/net"
CONSOLES = "/sys/class/tty/console/active"
SECRET = re.compile(r"[a-z0-9]{6}\.[a-z0-9]{16}|[0-9a-f]{64}|\$(?:y|6|5|2.)\$\S+")


def find_volumes():
    """The devices with the label K4ALLNODE."""
    subprocess.run(["udevadm", "settle", "--timeout=30"], check=False,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    result = subprocess.run(
        ["blkid", "-c", "/dev/null", "-t", "LABEL=" + LABEL, "-o", "device"],
        check=False, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True)
    return sorted(set(result.stdout.split()))


def read_volume(device):
    """The content of node.json on the device, not checked yet."""
    with tempfile.TemporaryDirectory() as directory:
        subprocess.run(["mount", "-o", "ro", device, directory], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            names = [name for name in os.listdir(directory)
                     if name.lower() == FILE]
            if not names:
                raise ValueError("the volume %s has no file %s"
                                 % (LABEL, FILE))
            with open(os.path.join(directory, names[0]), "rb") as stream:
                raw = stream.read(MAX_BYTES + 1)
        finally:
            subprocess.run(["umount", directory], check=False)
    try:
        if len(raw) > MAX_BYTES:
            raise ValueError
        # utf-8-sig: Windows' editor can put a mark in front.
        return json.loads(raw.decode("utf-8-sig"))
    except ValueError:
        # Without the parser's words: they can repeat a part of the file.
        raise ValueError("%s on the volume %s is not whole: it is not JSON"
                         % (FILE, LABEL)) from None


def _disk_of(inventory, node):
    """The disk below a device of lsblk's list."""
    name = storage_layout._root_disk_name(inventory, node.get("kname"))
    return storage_layout._device_name(name)


def check_disk(wanted, volume):
    """The disk to install on, as /dev/NAME; ValueError unless it is right."""
    inventory = storage_layout._block_inventory()
    disks = [node for node in inventory if node.get("type") == "disk"]
    there = ", ".join("/dev/%s (%d GB)" % (
        node.get("kname"), int(node.get("size") or 0) // 10 ** 9)
        for node in disks
        if int(node.get("size") or 0) >= storage_layout.MIN_DISK_MIB << 20
        and not str(node.get("kname")).startswith("zram")) or "none"
    found = storage_layout._find_node(disks, os.path.realpath(wanted))
    if not found:
        raise ValueError("the disk %s of the join volume is not in this "
                         "machine. Its disks: %s" % (wanted, there))
    name = found.get("kname")
    source = storage_layout._find_node(inventory, os.path.realpath(volume))
    if source and _disk_of(inventory, source) == name:
        raise ValueError("the disk %s is the join volume itself. The disks of "
                         "this machine: %s" % (wanted, there))
    for node in inventory:
        if node.get("mountpoint") and _disk_of(inventory, node) == name:
            raise ValueError("the disk %s is in use by the installer (%s). The "
                             "disks of this machine: %s"
                             % (wanted, node["mountpoint"], there))
    return "/dev/" + name


def check_first_use(join, source):
    """A join volume or a kickstart installs a machine once.

    A machine that starts from the installer again, because the stick is still
    in or because it starts from the network, would lose its node without a
    question. The installed system has a mark of the join data
    (service/installation.py). One that cannot be read has none.
    """
    try:
        pvs = storage_layout.lvm_pvs()
    except (OSError, ValueError, subprocess.CalledProcessError):
        return
    for device, _group, tags in pvs:
        if join_data.mark(join) in tags:
            raise ValueError(
                "this machine was installed with this %s already, and its "
                "system is on %s. Take the %s and the installer's medium out, "
                "or put the disk before them in the boot order, and start the "
                "machine again. To erase the system and install the machine "
                "again, make a new %s with a new join"
                % (source, device, source, source))


def check_other_disks(disk):
    """No old system beside the new one: LVM starts no group of two rootvg."""
    inventory = storage_layout._block_inventory()
    for device, group, _tags in storage_layout.lvm_pvs():
        if group != storage_layout.ROOT_VG:
            continue
        name = storage_layout._root_disk_name(inventory, device)
        other = "/dev/" + name if name else device
        if other != disk:
            raise ValueError(
                "the disk %s has an old system (the volume group %s), and the "
                "join volume installs on %s: with both disks in the machine "
                "the new system may not start. Erase %s, or take it out"
                % (other, group, disk, other))


def check_interface(wanted):
    """A network card by its name or its MAC address must be there."""
    for name in os.listdir(NET):
        if name == wanted:
            return
        try:
            with open(os.path.join(NET, name, "address"),
                      encoding="ascii") as stream:
                if stream.read().strip().lower() == wanted.lower():
                    return
        except OSError:
            continue
    raise ValueError("the network card %s of the join volume is not in this "
                     "machine" % wanted)


def kickstart(data, layout):
    """The kickstart of a node from checked data and its disk layout."""
    lines = ["text --non-interactive"]
    user = data["user"]
    password = user.get("passwordHash")
    lines.append("user --name=core --groups=wheel " + (
        "--iscrypted --password=" + password if password else "--lock"))
    lines += ['sshkey --username=core "%s"' % key
              for key in user.get("sshKeys", [])]

    if data.get("name"):
        lines.append("network --hostname=" + data["name"])
    network = data["network"]
    if network:
        line = "network --device=%s --activate --onboot=on" \
            % network.get("interface", "link")
        if "address" in network:
            address = ipaddress.IPv4Interface(network["address"])
            line += " --bootproto=static --ip=%s --netmask=%s --gateway=%s" \
                " --nameserver=%s" % (address.ip, address.netmask,
                                      network["gateway"],
                                      ",".join(network["dns"]))
        else:
            line += " --bootproto=dhcp"
        lines.append(line)

    section = {
        "networking": {"firewalld": {"enabled": False}},
        "joinNode": {"version": data["version"], "release": data["release"],
                     "join": data["join"]},
    }
    lines += [
        layout.rstrip("\n"),
        "%%addon com_k4all_installer --role=%s --from-join-volume"
        % data["role"],
        json.dumps(section, indent=2),
        "%end",
        "%onerror --interpreter=/bin/bash",
        "python3 %s --failed --mark=%s" % (os.path.abspath(__file__),
                                           join_data.mark(data["join"])),
        "%end",
    ]
    return "\n".join(lines) + "\n"


def write(path, text):
    """Only root reads it: it can hold the join data."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write(text)


def prepare(output, layout_path, defaults, os_percent):
    """Write the include; False when there is no join volume."""
    # First, so that the installer of a machine without a volume has them
    # whatever happens below.
    write(output, "".join(line + "\n" for line in defaults))
    volumes = find_volumes()
    if not volumes:
        return False
    if len(volumes) > 1:
        raise ValueError("this machine has more than one volume %s (%s): leave "
                         "one" % (LABEL, ", ".join(volumes)))
    data = join_data.check_volume(read_volume(volumes[0]))
    # Before the release: a machine that is done needs no other ISO.
    check_first_use(data["join"], "join volume")
    join_data.check_release(data["release"], join_data.installer_release())
    if data["network"].get("interface"):
        check_interface(data["network"]["interface"])
    disk = check_disk(data["disk"], volumes[0])
    check_other_disks(disk)
    with tempfile.NamedTemporaryFile() as scratch:
        layout = storage_layout.write_unattended_layout(
            scratch.name, disk_name=disk, os_percent=os_percent)
    if layout_path:
        write(layout_path, "# the join volume's, in %s\n" % output)
    write(output, kickstart(data, layout))
    print("k4all: installing a %s on %s from the join volume %s"
          % (data["role"], disk, volumes[0]))
    warning = join_data.clock_warning(data["join"])
    if warning:
        show("\nK4ALL WARNING: %s.\n\n" % warning)
    return True


def _consoles():
    try:
        with open(CONSOLES, encoding="ascii") as stream:
            return ["/dev/" + name for name in stream.read().split()]
    except OSError:
        return ["/dev/console"]


def show(text):
    """On every console of the machine, and in the log."""
    print(text, flush=True)
    for console in _consoles():
        try:
            with open(console, "w", encoding="utf-8") as stream:
                stream.write(text.replace("\n", "\r\n"))
        except OSError:
            continue


def banner(reason, disks):
    return ("\n\n"
            "=====================================================\n"
            " K4ALL: THE INSTALLATION STOPPED\n"
            "=====================================================\n"
            "%s\n\n%s\n"
            "Turn the machine off when you have read this.\n"
            "=====================================================\n"
            % (reason, disks))


def stop(reason, again=30):
    """Say why, again and again, and never go on to the installer."""
    text = banner(reason[:1].upper() + reason[1:] + ".",
                  "Nothing was written to any disk.")
    while True:
        show(text)
        time.sleep(again)


def failed(log="/tmp/anaconda.log", mark=""):
    """For %onerror: the installer's own last error, with all its lines.

    The reason is in the later ones. Without an error: the end of the last
    traceback.

    The mark goes: this system is not whole, and the same volume may install
    the machine again.
    """
    if mark:
        subprocess.run(["vgchange", "--deltag", mark, storage_layout.ROOT_VG],
                       check=False, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
    error, last, level = [], "", ""
    try:
        with open(log, encoding="utf-8", errors="replace") as stream:
            for line in stream:
                record = re.match(r"(?:[0-9][0-9:,]* )?([A-Z]{3}) ", line)
                if record:
                    level = record.group(1)
                    if level == "ERR":
                        error = []
                line = line.strip()[:500]
                if level == "ERR" and line:
                    error.append(line)
                elif level == "CRT" and line:
                    last = line
    except OSError:
        pass
    reason = "\n".join(error[:8]) or last or "The reason is above and in " + log + "."
    show(banner(SECRET.sub("(hidden)", reason),
                "The disk can be partly written: install the machine again."))


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Generate the kickstart of a join volume")
    parser.add_argument("--output")
    parser.add_argument("--layout", default="",
                        help="the include that storage_layout.py writes "
                             "without a join volume")
    parser.add_argument("--default", action="append", default=[],
                        help="a kickstart line for an install without a volume")
    parser.add_argument("--os-percent", type=int,
                        default=storage_layout.DEFAULT_OS_PERCENT)
    parser.add_argument("--failed", action="store_true")
    parser.add_argument("--mark", default="")
    args = parser.parse_args(argv)
    if args.failed:
        failed(mark=args.mark)
        return 0
    try:
        prepare(args.output, args.layout, args.default, args.os_percent)
    except subprocess.CalledProcessError as error:
        stop("%s failed on the join volume or the disks" % error.cmd[0])
    except (ValueError, storage_layout.StorageLayoutError) as error:
        stop(str(error))
    except Exception as error:  # pylint: disable=broad-except
        stop("the join volume cannot be used (%s)" % type(error).__name__)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
