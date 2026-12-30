# K4All Anaconda Addon - Installation Tasks
# Copyright (C) 2024 K4All Project
# SPDX-License-Identifier: GPL-2.0-or-later

"""Installation and configuration tasks for the K4All addon."""

import json
import logging
import os
import shutil
import subprocess
from os.path import normpath, join as joinpath, dirname
from os import makedirs

try:
    import yaml
except ImportError:
    yaml = None

from pyanaconda.core.users import set_user_password
from pyanaconda.modules.common.constants.services import USERS
from pyanaconda.modules.common.errors.installation import (
    NonCriticalInstallationError,
)
from pyanaconda.modules.common.structures.user import UserData
from pyanaconda.modules.common.task import Task

from com_k4all_installer.api_endpoint import api_endpoint_warning
from com_k4all_installer import join_data
from com_k4all_installer.backup_scan import copy_whole
from com_k4all_installer.storage_layout import ROOT_VG
from com_k4all_installer.constants import (
    K4ALL_CONFIG_PATH, K4ALL_JOIN_PATH, K4ALL_NO_VG_DATA_PATH, K4ALL_NODE_TYPE_PATH,
    CR_API_VERSION, CR_KIND, CR_NAME,
    node_cluster_config,
)

log = logging.getLogger(__name__)


def _dump_yaml(data, stream):
    """Write *data* as YAML.  Falls back to a simple recursive serialiser
    when PyYAML is not available (e.g. minimal test environments)."""
    if yaml is not None:
        yaml.safe_dump(data, stream, default_flow_style=False, sort_keys=False)
        return

    def _write(obj, indent=0):
        prefix = "  " * indent
        if isinstance(obj, dict):
            for k, v in obj.items():
                if isinstance(v, (dict, list)) and v:
                    stream.write(f"{prefix}{_scalar(k)}:\n")
                    _write(v, indent + 1)
                else:
                    stream.write(f"{prefix}{_scalar(k)}: {_scalar(v)}\n")
        elif isinstance(obj, list):
            for item in obj:
                if isinstance(item, (dict, list)) and item:
                    stream.write(f"{prefix}-\n")
                    _write(item, indent + 1)
                else:
                    stream.write(f"{prefix}- {_scalar(item)}\n")
        else:
            stream.write(f"{prefix}{_scalar(obj)}\n")

    def _scalar(v):
        # JSON's scalars, {} and [] are YAML's too, and a quoted string
        # stays a string: unquoted, YAML reads off as false and 4.1 or
        # 0755 as numbers.
        return json.dumps(v, ensure_ascii=False)

    _write(data)


# The devices that LVM looks at.
LVM_DEVICES = "/etc/lvm/devices/system.devices"

# Partition types that vg_data may take: Linux data and Linux LVM (GPT, MBR).
# setup-lvm.sh has the same list for the first boot.
FREE_PARTITION_TYPES = ("0fc63daf-8483-4772-8e79-3d69d8477de4",
                        "e6d6d379-f507-44c2-a23c-238f2a3df928", "0x83", "0x8e")


class K4AllConfigurationTask(Task):
    """The K4All configuration task.

    This task runs before the installation starts.
    """

    @property
    def name(self):
        return "Configure K4All"

    def run(self):
        """Pre-installation configuration."""
        log.info("K4All configuration task: nothing to do pre-install")


class K4AllInstallationTask(Task):
    """The K4All installation task.

    Writes /etc/k4all-config.yaml (a ClusterConfig CR) and /etc/node-type
    at the end of the Anaconda installation.
    """

    def __init__(self, sysroot, role, cluster_config, install_config=None,
                 backup_archive_path="", restore_enabled=False, join_node=None):
        super().__init__()
        self._sysroot = sysroot
        self._role = role
        self._cluster_config = cluster_config
        self._install_config = install_config or {}
        self._backup_archive_path = backup_archive_path
        self._restore_enabled = restore_enabled
        self._join_node = join_node

    @property
    def name(self):
        return "Install K4All Configuration"

    def run(self):
        """Write K4All configuration files to the installed system."""
        log.info("K4All installation task: writing configuration files")

        # Build the full ClusterConfig CR
        cr = {
            "apiVersion": CR_API_VERSION,
            "kind": CR_KIND,
            "metadata": {"name": CR_NAME},
            "spec": node_cluster_config(self._role, self._cluster_config),
        }

        config_path = normpath(joinpath(self._sysroot, K4ALL_CONFIG_PATH))
        log.debug("Writing K4All config to: %s", config_path)

        makedirs(dirname(config_path), exist_ok=True)
        with open(config_path, "w") as f:
            _dump_yaml(cr, f)

        # Write /etc/node-type
        node_type_path = normpath(joinpath(self._sysroot, K4ALL_NODE_TYPE_PATH))
        log.debug("Writing node type to: %s", node_type_path)

        makedirs(dirname(node_type_path), exist_ok=True)
        with open(node_type_path, "w") as f:
            f.write(self._role)
            f.write("\n")

        # Ensure writable directories exist inside sysroot.
        for d in [
            "var/opt/k4all",
            "var/home/core/.kube",
            "var/roothome/.kube",
        ]:
            makedirs(joinpath(self._sysroot, d), exist_ok=True)

        log.info("K4All configuration written successfully (role=%s)", self._role)

        if self._join_node:
            self._set_login()
            self._write_join_node()

        # A kickstart install shows no spoke: the warning goes to the log.
        cluster = self._cluster_config.get("cluster") or {}
        warning = api_endpoint_warning(
            self._role, cluster.get("apiEndPointUseHostName", False),
            (cluster.get("ha") or {}).get("type", "none"),
            cluster.get("customApiEndPoint", ""))
        if warning:
            log.warning("K4All: %s", warning)

        self._setup_vg_data()

        if self._join_node:
            self._mark_system()

        # Last, because it can raise: the person may choose to go on.
        if self._restore_enabled:
            self._copy_backup_for_restore()

    def _set_login(self):
        """core gets the password of the kickstart's user command, or none.

        The OS image has this user already, with k4all's default password,
        and Anaconda changes nothing of a user that is there: neither its
        password nor its lock.
        """
        users = [user for user in UserData.from_structure_list(
            USERS.get_proxy().Users) if user.name == "core"]
        password = users[0].password if users else ""
        set_user_password(
            "core", password, bool(users) and users[0].is_crypted,
            not password or users[0].lock, root=self._sysroot)
        log.info("K4All: the login core has %s",
                 "its own password" if password else "no password")

    def _write_join_node(self):
        """The join data for the first boot, which deletes it after its use.

        Its k4all-join.service reads this file and nothing else, wherever the
        data came from.
        """
        path = joinpath(self._sysroot, K4ALL_JOIN_PATH.lstrip("/"))
        makedirs(dirname(path), exist_ok=True)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w") as f:
            json.dump({"version": join_data.VERSION, "role": self._role,
                       "join": self._join_node}, f)
        log.info("K4All: this node joins the cluster at its first boot")

    def _mark_system(self):
        """Mark the system as installed with this join data.

        An LVM tag, which the installer reads without a mount: with the same
        volume or kickstart it does not erase this system
        (join_volume.check_first_use).
        """
        result = subprocess.run(
            ["vgchange", "--addtag", join_data.mark(self._join_node), ROOT_VG],
            capture_output=True, text=True)
        if result.returncode != 0:
            log.warning("K4All: this system has no mark of its join data. The "
                        "same data would erase it again: %s", result.stderr)

    def _setup_vg_data(self):
        """Create vg_data volume group if enabled in install config."""
        storage_config = self._install_config.get("storage", {}).get("vg_data", {})
        if storage_config.get("enabled", "true") != "true":
            log.info("vg_data creation disabled in config")
            # The first boot takes an empty partition for it otherwise.
            path = joinpath(self._sysroot, K4ALL_NO_VG_DATA_PATH.lstrip("/"))
            makedirs(dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write("Installed with --no-vg-data: k4all makes no volume "
                        "group vg_data on this node.\n")
            return

        result = subprocess.run(
            ["vgdisplay", "vg_data"],
            capture_output=True,
            text=True
        )
        if result.returncode == 0:
            log.info("vg_data already exists, skipping creation")
            return

        disk = storage_config.get("disk", "auto")
        if disk == "auto":
            disk = self._find_root_disk()
            if not disk:
                log.warning("Could not determine root disk for vg_data")
                return

        log.info("Setting up vg_data on disk: %s", disk)

        partition = self._find_vgdata_partition(disk)
        if not partition:
            log.warning("No suitable partition found for vg_data on %s", disk)
            return

        log.info("Creating vg_data on partition: %s", partition)

        result = subprocess.run(
            ["pvcreate", partition],       # no -f: it writes over what is there
            capture_output=True,
            text=True
        )
        if result.returncode != 0:
            log.warning("Failed to create PV on %s: %s", partition, result.stderr)
            return

        result = subprocess.run(
            ["vgcreate", "vg_data", partition],
            capture_output=True,
            text=True
        )
        if result.returncode != 0:
            log.warning("Failed to create vg_data: %s", result.stderr)
            return

        log.info("vg_data created successfully on %s", partition)
        self._copy_lvm_devices()

    def _copy_lvm_devices(self):
        """Give the installed system LVM's list of devices once more.

        Anaconda copied it before vg_data was there, and LVM sees only the
        devices of its list: the first boot would not find vg_data, and would
        not take its partition either.
        """
        target = joinpath(self._sysroot, LVM_DEVICES.lstrip("/"))
        try:
            if os.path.exists(LVM_DEVICES):
                makedirs(dirname(target), exist_ok=True)
                shutil.copyfile(LVM_DEVICES, target)
        except OSError as e:
            log.warning("The installed system may not see vg_data: %s", e)

    def _find_root_disk(self):
        """Find the disk containing the root filesystem."""
        try:
            result = subprocess.run(
                ["lsblk", "-no", "PKNAME", "/dev/mapper/rootvg-rootlv"],
                capture_output=True,
                text=True
            )
            if result.returncode == 0 and result.stdout.strip():
                return f"/dev/{result.stdout.strip()}"

            result = subprocess.run(
                ["findmnt", "-no", "SOURCE", "/"],
                capture_output=True,
                text=True
            )
            if result.returncode == 0:
                root_dev = result.stdout.strip()
                result = subprocess.run(
                    ["lsblk", "-no", "PKNAME", root_dev],
                    capture_output=True,
                    text=True
                )
                if result.returncode == 0 and result.stdout.strip():
                    return f"/dev/{result.stdout.strip()}"
        except Exception as e:
            log.warning("Error finding root disk: %s", e)
        return None

    def _find_vgdata_partition(self, disk):
        """The first partition of the disk that holds nothing, for vg_data.

        A disk layout of the person's own can have partitions that are not
        mounted and hold data: another system, a data partition. They are
        never taken.
        """
        try:
            result = subprocess.run(
                ["lsblk", "-lno", "NAME,TYPE,MOUNTPOINT", disk],
                capture_output=True,
                text=True
            )
            if result.returncode != 0:
                return None

            partitions = []
            for line in result.stdout.strip().split("\n"):
                parts = line.split()
                if len(parts) >= 2 and parts[1] == "part":
                    if len(parts) == 2:
                        part_name = parts[0]
                        pvs_result = subprocess.run(
                            ["pvs", f"/dev/{part_name}"],
                            capture_output=True
                        )
                        if pvs_result.returncode != 0 \
                                and self._holds_nothing(f"/dev/{part_name}"):
                            partitions.append(f"/dev/{part_name}")

            if partitions:
                return partitions[0]

        except Exception as e:
            log.warning("Error finding vgdata partition: %s", e)
        return None

    @staticmethod
    def _holds_nothing(partition):
        """Whether a partition is a plain Linux one with nothing on it.

        setup-lvm.sh asks the same at the first boot. The type: the BIOS boot
        partition has no signature, and the boot loader is in it. The first
        MiB: a raw volume or an encrypted one can have no signature either.
        """
        def out(*cmd):
            """What a command printed; None when it failed."""
            result = subprocess.run(list(cmd), capture_output=True)
            return result.stdout if result.returncode == 0 else None

        kind = out("blkid", "-p", "-o", "value", "-s", "PART_ENTRY_TYPE", partition)
        found = out("wipefs", "-n", partition)
        start = out("head", "-c", "1048576", partition)
        if kind is None or found is None or not start:
            why = "it cannot be read, or has more than one signature"
        elif kind.decode().strip().lower() not in FREE_PARTITION_TYPES:
            why = "its type is not Linux data or Linux LVM"
        elif found.strip():
            why = "it has a file system or another signature"
        elif start.strip(b"\0"):
            why = "it holds data that k4all does not know"
        else:
            return True
        log.warning("%s is not taken for vg_data: %s", partition, why)
        return False

    def _copy_backup_for_restore(self):
        """Copy the chosen backup to where the first boot restores it from.

        Without it the node would be set up as a new one, and the disk that
        had the backup can be formatted already. Anaconda shows this error
        and asks whether to go on.
        """
        src = self._backup_archive_path
        restore_dir = joinpath(self._sysroot, "var/opt/k4all/restore")
        dst = joinpath(restore_dir, os.path.basename(src))
        try:
            if not src:
                raise OSError("no backup was chosen")
            makedirs(restore_dir, exist_ok=True)
            copy_whole(src, dst)
        except OSError as e:
            log.error("K4All: the backup %s was not copied: %s", src, e)
            message = ("The backup that you chose for the restore could not be "
                       "copied to the new system: %s." % e)
            if os.path.isfile(src):
                message += (
                    "\n\nBefore you answer, save the installer's copy. It may be "
                    "the only one, and it is gone when the machine restarts: "
                    "%s\nCopy it to a USB stick or to another machine from the "
                    "installer's shell (Ctrl+Alt+F1, then Ctrl+B and 2)." % src)
            message += ("\n\nWhatever you answer, this node has no backup, and "
                        "its first boot sets it up as a new one. Install it "
                        "again to restore the backup.")
            raise NonCriticalInstallationError(message) from e
        log.info("Backup archive copied to %s for restore at first boot", dst)
