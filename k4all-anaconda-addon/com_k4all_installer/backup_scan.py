# K4All Anaconda Addon - backup archive discovery
# Copyright (C) 2024 K4All Project
# SPDX-License-Identifier: GPL-2.0-or-later

"""Find K4All backup archives on the disks the installer sees.

The graphical and text Storage & Backup spokes share this module. Every
device is mounted read-only: the scan runs before the user chose what to
keep, so it must not change any filesystem (an xfs log replay included).
"""

import glob
import json
import logging
import os
import shutil
import subprocess
import tarfile

try:
    import yaml
except ImportError:
    yaml = None

from com_k4all_installer.constants import KEEPALIVED_GONE

log = logging.getLogger(__name__)

ARCHIVE_PREFIX = "k4all-backup-"
ARCHIVE_SUFFIX = ".tar.gz"
BACKUP_MARKER = "K4ALL_BACKUP_V2"
MAX_DEPTH = 5

# Where k4all-backup.sh writes by default, below /var. On an ostree root
# (FCOS for v1.x, bootc for v2.x) /var is ostree/deploy/<stateroot>/var,
# deeper than MAX_DEPTH, so these are looked up explicitly.
KNOWN_VAR_DIRS = ("opt/k4all/backups", "opt/k4all/restore")

LV_TYPES = ("lvmlv", "lvmthinlv")

# The installer's /tmp is in memory, and Anaconda writes there too.
KEEP_FREE = 64 * 1024 * 1024


def unpack(val):
    """Unpack a GLib/dasbus Variant to a plain Python value."""
    if hasattr(val, "unpack"):
        return val.unpack()
    return val


def _refusal(read):
    """Why k4all-restore.sh would refuse the backup, "" when it would not.

    It keys on the HA type of the saved node config, and not on
    network/keepalived.conf, which a cluster moved to kube-vip still has.
    The first boot checks it again; here the disks are not touched yet.
    """
    try:
        text = read("config/k4all-config.yaml")
        if text is not None:
            if yaml is None:
                return ""
            ha_type = yaml.safe_load(text)["spec"]["cluster"]["ha"]["type"]
        else:       # k4all 1.x
            ha_type = json.loads(
                read("config/k4all-config.json"))["cluster"]["ha"]["type"]
    except Exception:
        return ""
    if ha_type == "keepalived":
        return "This backup cannot be restored: " + KEEPALIVED_GONE
    return ""


def validate_backup(archive_path):
    """Return the backup's metadata, or None if it is not a K4All backup.

    "refused" in it says why this k4all cannot restore it ("": it can).
    """
    try:
        with tarfile.open(archive_path, "r:gz") as tf:
            members = {m.name.removeprefix("./"): m for m in tf.getmembers()}

            def read(name):
                member = members.get(name)
                fh = tf.extractfile(member) if member else None
                return fh.read() if fh else None

            info = read("metadata/backup-info.json")
            if info is None:
                return None
            data = json.loads(info)
            if data.get("marker") == BACKUP_MARKER:
                data["refused"] = _refusal(read)
                return data
    except Exception:
        pass
    return None


def _is_archive(name):
    return name.startswith(ARCHIVE_PREFIX) and name.endswith(ARCHIVE_SUFFIX)


def find_archives(base_dir):
    """Paths of backup archives below base_dir.

    Walks MAX_DEPTH levels, then the default backup directories of an
    ostree /var, which sit deeper.
    """
    found = []
    for root, dirs, files in os.walk(base_dir):
        depth = root.count(os.sep) - base_dir.count(os.sep)
        if depth > MAX_DEPTH:
            dirs.clear()
            continue
        found.extend(os.path.join(root, f) for f in sorted(files)
                     if _is_archive(f))
    var_dirs = [os.path.join(base_dir, "var")]
    var_dirs += sorted(glob.glob(os.path.join(base_dir, "ostree", "deploy",
                                              "*", "var")))
    for var in var_dirs:
        for sub in KNOWN_VAR_DIRS:
            for f in sorted(glob.glob(os.path.join(var, sub, "*"))):
                if _is_archive(os.path.basename(f)) and os.path.isfile(f):
                    found.append(f)
    unique = []
    for f in found:
        if f not in unique:
            unique.append(f)
    return unique


def volume_groups(dt_proxy, dev_name):
    """Names of the LVM volume groups an LV sits on.

    The parents in the device tree are device ids ("LVM-vg_data"), and a
    thin LV's parent is its pool: walk up to the lvmvg devices and use
    their names, which are what vgchange takes.
    """
    names = []
    pending = list(unpack(dt_proxy.GetDeviceData(dev_name).get("parents", [])))
    seen = set()
    while pending:
        dev = pending.pop(0)
        if dev in seen:
            continue
        seen.add(dev)
        data = dt_proxy.GetDeviceData(dev)
        if unpack(data.get("type", "")) == "lvmvg":
            name = unpack(data.get("name", ""))
            if name and name not in names:
                names.append(name)
        else:
            pending.extend(unpack(data.get("parents", [])))
    return names


def mountable_devices(dt_proxy):
    """Device ids worth scanning: mountable filesystems and optical media."""
    devices = []
    try:
        for dev_name in dt_proxy.GetDevices():
            try:
                fdata = dt_proxy.GetFormatData(dev_name)
                mountable = unpack(fdata.get("mountable", False))
                ftype = unpack(fdata.get("type", ""))
                if mountable and ftype not in ("", "biosboot", "lvmpv",
                                               "swap"):
                    devices.append(dev_name)
            except Exception:
                pass
    except Exception:
        pass
    try:
        for dev in dt_proxy.FindOpticalMedia():
            if dev not in devices:
                devices.append(dev)
    except Exception:
        pass
    return devices


def mount_read_only(dt_proxy, dev_name, mount_point, activated,
                    run=subprocess.run):
    """Mount dev_name read-only on mount_point.

    Volume groups activated on the way are added to ``activated``.
    Returns a function that unmounts it, or None if nothing was mounted.
    """
    data = dt_proxy.GetDeviceData(dev_name)
    dtype = unpack(data.get("type", ""))
    path = unpack(data.get("path", ""))

    if dtype in LV_TYPES:
        for vg in volume_groups(dt_proxy, dev_name):
            if vg in activated:
                continue
            r = run(["vgchange", "-ay", vg], capture_output=True, timeout=30)
            if r.returncode == 0:
                activated.append(vg)

    try:
        dt_proxy.MountDevice(dev_name, mount_point, "ro")
        return lambda: dt_proxy.UnmountDevice(dev_name, mount_point)
    except Exception:
        pass

    if not path:
        return None
    # norecovery: a read-only xfs with a dirty log refuses to mount
    # otherwise, and replaying the log would write to the disk.
    for opts in ("ro", "ro,norecovery"):
        r = run(["mount", "-o", opts, path, mount_point],
                capture_output=True, timeout=30)
        if r.returncode == 0:
            return lambda: run(["umount", mount_point],
                               capture_output=True, timeout=30)
    return None


def copy_whole(src, dst):
    """Copy src to dst whole, or raise and leave nothing behind.

    dst never has a cut copy: it would look like the backup (k4all#427).
    """
    part = dst + ".part"
    try:
        shutil.copy2(src, part)
        copied, size = os.path.getsize(part), os.path.getsize(src)
        if copied != size:
            raise OSError("only %d of %d bytes were copied" % (copied, size))
        os.replace(part, dst)
    except BaseException:
        try:
            os.remove(part)
        except OSError:
            pass
        raise


def keep(archive, safe_dir):
    """Copy archive below safe_dir, where it survives partitioning.

    Returns the path of the copy, also when an earlier scan made it. Raises
    OSError with the reason when there is no whole copy.
    """
    if archive.startswith(safe_dir + os.sep):
        return archive
    st = os.stat(archive)
    number = 0
    while True:
        # Another backup can have the same name: it gets a folder of its own.
        folder = os.path.join(safe_dir, str(number)) if number else safe_dir
        dst = os.path.join(folder, os.path.basename(archive))
        if not os.path.exists(dst):
            break
        have = os.stat(dst)
        if (have.st_size, int(have.st_mtime)) == (st.st_size, int(st.st_mtime)):
            return dst
        number += 1
    os.makedirs(folder, exist_ok=True)
    free = shutil.disk_usage(folder).free
    if free < st.st_size + KEEP_FREE:
        raise OSError("it has %d MB, and the installer has only %d MB free in "
                      "memory" % (st.st_size >> 20, free >> 20))
    copy_whole(archive, dst)
    return dst


def index_of(found, path):
    """Where the backup with this path is in a scan's result, -1 if nowhere."""
    for i, backup in enumerate(found):
        if path and backup["path"] == path:
            return i
    return -1


def scan(dt_proxy, mount_base, persist,
         static_dirs=("/mnt/sysimage", "/run/media", "/mnt", "/tmp"),
         run=subprocess.run):
    """Look for backups on every device and in static_dirs.

    persist(path) copies an archive somewhere that survives partitioning
    and returns the copy's path, or raises OSError. Returns [{"path", "info",
    "source"}]. A backup without a copy has the path "" and says why in
    info["refused"]: its disk may be formatted before it is read again.
    """
    found = []

    def collect(base, source):
        backups = [(archive, validate_backup(archive))
                   for archive in find_archives(base)]
        # The newest first: there may be no room for all of them.
        for archive, info in sorted(
                (b for b in backups if b[1]), reverse=True,
                key=lambda b: str(b[1].get("timestamp", ""))):
            path = ""
            if not info["refused"]:
                try:
                    path = persist(archive)
                except OSError as e:
                    log.warning("No copy of the backup %s: %s", archive, e)
                    info["refused"] = (
                        "This backup cannot be restored: the installer could "
                        "not copy it before the disks are formatted (%s)." % e)
            found.append({"path": path, "info": info, "source": source,
                          "name": os.path.basename(archive)})

    activated = []
    os.makedirs(mount_base, exist_ok=True)
    if dt_proxy is not None:
        for dev_name in mountable_devices(dt_proxy):
            mount_point = os.path.join(mount_base, dev_name.replace("/", "_"))
            os.makedirs(mount_point, exist_ok=True)
            try:
                unmount = mount_read_only(dt_proxy, dev_name, mount_point,
                                          activated, run=run)
            except Exception:
                unmount = None
            if not unmount:
                continue
            try:
                collect(mount_point, dev_name)
            finally:
                try:
                    unmount()
                except Exception:
                    pass
    # Leave the volume groups as the installer found them.
    for vg in activated:
        try:
            run(["vgchange", "-an", vg], capture_output=True, timeout=30)
        except Exception:
            pass

    for static_dir in static_dirs:
        if os.path.isdir(static_dir):
            collect(static_dir, static_dir)

    unique = []
    seen = set()
    for b in found:
        key = b["path"] or b["name"]
        if key not in seen:
            seen.add(key)
            unique.append(b)
    return unique
