"""The installer keeps a whole copy of the chosen backup, or says why not (#427).

The disk that has the backup can be formatted by the same installation. A cut
copy, or none, would then be found out when the good one is gone.
"""

import functools
import inspect
import io
import json
import os
import shutil
import sys
import tarfile
import threading
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from com_k4all_installer import backup_scan

NAME = "k4all-backup-bootstrap-n-1.tar.gz"


def make_backup(path, timestamp="20260101-000000", size=4096):
    path.parent.mkdir(parents=True, exist_ok=True)
    info = json.dumps({"marker": backup_scan.BACKUP_MARKER, "hostname": "n",
                       "timestamp": timestamp}).encode()
    with tarfile.open(path, "w:gz") as tf:
        for name, data in (("./metadata/backup-info.json", info),
                           ("./etcd/snapshot.db", os.urandom(size))):
            member = tarfile.TarInfo(name)
            member.size = len(data)
            tf.addfile(member, io.BytesIO(data))
    return path


@pytest.fixture
def full_disk(monkeypatch):
    """While .on is set, a copy ends half way, as on a full /tmp."""
    state = SimpleNamespace(on=True)
    real = shutil.copy2

    def copy2(src, dst, **kwargs):
        if not state.on:
            return real(src, dst, **kwargs)
        with open(src, "rb") as fin, open(dst, "wb") as fout:
            fout.write(fin.read()[:os.path.getsize(src) // 2])
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(shutil, "copy2", copy2)
    return state


def files(folder):
    return sorted(os.path.relpath(os.path.join(root, f), folder)
                  for root, _, names in os.walk(folder) for f in names)


def scan(disk, safe):
    return backup_scan.scan(
        None, str(safe) + "-mounts",
        lambda path: backup_scan.keep(path, str(safe)), static_dirs=(str(disk),))


# --- the copy ------------------------------------------------------------------

def test_a_copy_is_whole_and_found_again(tmp_path):
    src = make_backup(tmp_path / "disk" / NAME)
    safe = str(tmp_path / "safe")
    dst = backup_scan.keep(str(src), safe)
    assert dst == os.path.join(safe, NAME)
    assert open(dst, "rb").read() == src.read_bytes()
    assert backup_scan.keep(str(src), safe) == dst      # the next scan
    assert backup_scan.keep(dst, safe) == dst           # a scan of /tmp
    assert files(safe) == [NAME]


def test_a_copy_that_fails_leaves_nothing_behind(tmp_path, full_disk):
    src = make_backup(tmp_path / "disk" / NAME)
    with pytest.raises(OSError, match="No space left"):
        backup_scan.keep(str(src), str(tmp_path / "safe"))
    assert files(tmp_path / "safe") == []
    assert backup_scan.validate_backup(str(src))        # the source is as it was


def test_a_copy_that_is_shorter_without_an_error_is_no_copy(tmp_path, monkeypatch):
    src = make_backup(tmp_path / "disk" / NAME)
    monkeypatch.setattr(shutil, "copy2", lambda s, d: open(d, "wb").close())
    with pytest.raises(OSError, match="only 0 of"):
        backup_scan.keep(str(src), str(tmp_path / "safe"))
    assert files(tmp_path / "safe") == []


def test_the_same_backup_with_another_time_is_kept_once(tmp_path):
    one = make_backup(tmp_path / "sda" / NAME)
    two = tmp_path / "sdb" / NAME
    two.parent.mkdir()
    shutil.copyfile(one, two)
    os.utime(two, (1, 1))
    safe = str(tmp_path / "safe")
    assert backup_scan.keep(str(one), safe) == backup_scan.keep(str(two), safe)
    assert files(safe) == [NAME]


def test_two_backups_with_the_same_name_are_both_kept(tmp_path):
    one = make_backup(tmp_path / "sda" / NAME, size=4096)
    two = make_backup(tmp_path / "sdb" / NAME, size=9000)
    safe = str(tmp_path / "safe")
    kept = [backup_scan.keep(str(p), safe) for p in (one, two)]
    assert [open(k, "rb").read() for k in kept] == [one.read_bytes(),
                                                    two.read_bytes()]
    # the name stays: the first boot looks for k4all-backup-*.tar.gz
    assert [os.path.basename(k) for k in kept] == [NAME, NAME]
    assert [backup_scan.keep(str(p), safe) for p in (one, two)] == kept


def test_the_content_tells_two_backups_of_the_same_size_apart(tmp_path):
    for disk, text in (("sda", b"one"), ("sdb", b"two")):
        (tmp_path / disk).mkdir()
        (tmp_path / disk / NAME).write_bytes(text)
    os.utime(tmp_path / "sda" / NAME, (1, 1))
    kept = [backup_scan.keep(str(tmp_path / d / NAME), str(tmp_path / "safe"))
            for d in ("sda", "sdb")]
    assert [open(k, "rb").read() for k in kept] == [b"one", b"two"]


@pytest.mark.parametrize("mode", [0o644, 0o755, 0o400])
def test_a_copy_can_be_read_by_root_only(tmp_path, mode):
    src = make_backup(tmp_path / "disk" / NAME)
    src.chmod(mode)                 # 0755: a FAT stick
    os.utime(src, (1, 1))
    in_memory = backup_scan.keep(str(src), str(tmp_path / "safe"))
    on_the_node = str(tmp_path / NAME)
    backup_scan.copy_whole(in_memory, on_the_node)
    for copy in (in_memory, on_the_node):
        assert os.stat(copy).st_mode & 0o7777 == 0o600
        assert os.stat(copy).st_mtime == 1
    assert src.stat().st_mode & 0o7777 == mode      # the source is as it was


def test_the_memory_of_the_installer_is_not_filled(tmp_path, monkeypatch):
    src = make_backup(tmp_path / "disk" / NAME)
    free = backup_scan.KEEP_FREE + src.stat().st_size
    usage = SimpleNamespace(free=free - 1)
    monkeypatch.setattr(shutil, "disk_usage", lambda path: usage)
    with pytest.raises(OSError, match="needs 1 MB .* room for 0 MB"):
        backup_scan.keep(str(src), str(tmp_path / "safe"))
    usage.free = free
    assert backup_scan.keep(str(src), str(tmp_path / "safe"))


# --- the scan ------------------------------------------------------------------

def test_a_backup_without_a_copy_is_shown_with_the_reason(tmp_path, full_disk):
    make_backup(tmp_path / "disk" / NAME)
    for _ in range(2):      # the second scan used to take the cut copy
        (backup,) = scan(tmp_path / "disk", tmp_path / "safe")
        assert backup["path"] == ""
        assert "No space left on device" in backup["info"]["refused"]
    full_disk.on = False
    (backup,) = scan(tmp_path / "disk", tmp_path / "safe")
    assert backup["info"]["refused"] == ""
    assert backup_scan.validate_backup(backup["path"])


def test_the_newest_backup_gets_the_room_first(tmp_path, monkeypatch):
    for day in (1, 3, 2):
        make_backup(tmp_path / "disk" / ("k4all-backup-n-%d.tar.gz" % day),
                    "2026010%d-000000" % day)
    asked = []

    def persist(path):
        asked.append(os.path.basename(path))
        if len(asked) > 1:
            raise OSError("full")
        return path

    found = backup_scan.scan(None, str(tmp_path / "m"), persist,
                             static_dirs=(str(tmp_path / "disk"),))
    assert asked == ["k4all-backup-n-%d.tar.gz" % d for d in (3, 2, 1)]
    assert [bool(b["path"]) for b in found] == [True, False, False]


def test_the_newest_of_all_disks_is_first(tmp_path):
    make_backup(tmp_path / "sda" / "k4all-backup-n-1.tar.gz", "20260101-000000")
    make_backup(tmp_path / "sdb" / "k4all-backup-n-2.tar.gz", "20260102-000000")
    asked = []
    found = backup_scan.scan(
        None, str(tmp_path / "m"), lambda path: asked.append(path) or path,
        static_dirs=(str(tmp_path / "sda"), str(tmp_path / "sdb")))
    names = ["k4all-backup-n-2.tar.gz", "k4all-backup-n-1.tar.gz"]
    assert [os.path.basename(a) for a in asked] == names
    assert [os.path.basename(b["path"]) for b in found] == names


def test_two_backups_without_a_copy_are_two_lines(tmp_path, full_disk):
    for disk, day in (("sda", 1), ("sdb", 2)):
        make_backup(tmp_path / disk / NAME, "2026010%d-000000" % day)
    make_backup(tmp_path / "sdc" / NAME, "20260101-000000")     # as on sda
    found = backup_scan.scan(
        None, str(tmp_path / "m"),
        lambda path: backup_scan.keep(path, str(tmp_path / "safe")),
        static_dirs=tuple(str(tmp_path / d) for d in ("sda", "sdb", "sdc")))
    assert [b["info"]["timestamp"][:8] for b in found] == ["20260102", "20260101"]


class Devices:
    """Two disks. Each has a backup while it is mounted."""

    def __init__(self, bad=(), once=()):
        self.bad, self.once, self.mounts, self.now = bad, once, [], []

    def GetDevices(self):
        return ["sda", "sdb"]

    def FindOpticalMedia(self):
        return []

    def GetFormatData(self, dev):
        return {"mountable": True, "type": "xfs"}

    def GetDeviceData(self, dev):
        return {"type": "partition", "path": ""}

    def MountDevice(self, dev, mount_point, options):
        if dev in self.bad or (dev in self.once and dev in self.mounts):
            raise RuntimeError("cannot mount")
        assert dev not in self.now
        self.now.append(dev)
        self.mounts.append(dev)
        day = 1 + self.GetDevices().index(dev)
        make_backup(Path(mount_point) / ("k4all-backup-%s.tar.gz" % dev),
                    "2026010%d-000000" % day)

    def UnmountDevice(self, dev, mount_point):
        self.now.remove(dev)
        shutil.rmtree(mount_point)


def scan_devices(tmp_path, tree):
    return backup_scan.scan(
        tree, str(tmp_path / "m"),
        lambda path: backup_scan.keep(path, str(tmp_path / "safe")), static_dirs=())


def test_a_disk_that_cannot_be_mounted_does_not_end_the_scan(tmp_path):
    (backup,) = scan_devices(tmp_path, Devices(bad=("sda",)))
    assert backup["source"] == "sdb" and os.path.isfile(backup["path"])


def test_no_disk_stays_mounted(tmp_path, full_disk):
    for full_disk.on in (True, False):
        tree = Devices()
        assert len(scan_devices(tmp_path, tree)) == 2
        assert tree.now == [] and sorted(tree.mounts) == ["sda", "sda", "sdb", "sdb"]


def test_a_mount_that_raises_does_not_end_the_scan(tmp_path, monkeypatch):
    real = backup_scan.mount_read_only

    def mount(proxy, dev, *args, **kwargs):
        if dev == "sda":
            raise RuntimeError("no such device")
        return real(proxy, dev, *args, **kwargs)

    monkeypatch.setattr(backup_scan, "mount_read_only", mount)
    (backup,) = scan_devices(tmp_path, Devices())
    assert backup["source"] == "sdb" and os.path.isfile(backup["path"])


def test_a_disk_that_the_first_pass_left_mounted_is_read(tmp_path, monkeypatch):
    base = tmp_path / "m" / "sda"
    calls, state = [], SimpleNamespace(left=False)

    def mount(proxy, dev, mount_point, activated, run):
        if dev != "sda":
            return None
        assert not state.left, "it is mounted already"
        make_backup(base / NAME)
        state.left = True
        return lambda: None         # the unmount that did not work

    monkeypatch.setattr(backup_scan, "mount_read_only", mount)
    monkeypatch.setattr(os.path, "ismount",
                        lambda path: state.left and path == str(base))
    (backup,) = backup_scan.scan(
        Devices(), str(tmp_path / "m"),
        lambda path: backup_scan.keep(path, str(tmp_path / "safe")),
        static_dirs=(), run=lambda cmd, **kwargs: calls.append(cmd))
    assert os.path.isfile(backup["path"])
    assert calls == [["umount", str(base)]]


def test_the_volume_groups_stay_on_until_the_copies_are_made(tmp_path, monkeypatch):
    steps = []

    def mount(proxy, dev, mount_point, activated, run):
        if "vg_data" not in activated:
            activated.append("vg_data")
        make_backup(Path(mount_point) / NAME)
        return lambda: shutil.rmtree(mount_point)

    monkeypatch.setattr(backup_scan, "mount_read_only", mount)
    backup_scan.scan(
        Devices(), str(tmp_path / "m"), lambda path: steps.append("copy") or path,
        static_dirs=(), run=lambda cmd, **kwargs: steps.append(" ".join(cmd)))
    assert steps == ["copy", "copy", "vgchange -an vg_data"]


def test_a_backup_that_is_refused_uses_no_memory(tmp_path, monkeypatch):
    make_backup(tmp_path / "disk" / NAME)
    monkeypatch.setattr(backup_scan, "_refusal", lambda read: "keepalived")
    (backup,) = scan(tmp_path / "disk", tmp_path / "safe")
    assert backup["info"]["refused"] == "keepalived" and backup["path"] == ""
    assert files(tmp_path / "safe") == []


def test_a_disk_that_cannot_be_read_again_is_said(tmp_path):
    new, old = scan_devices(tmp_path, Devices(once=("sdb",)))
    assert "could not be read again" in new["info"]["refused"]
    assert new["path"] == "" and os.path.isfile(old["path"])


def test_two_scans_do_not_run_at_the_same_time(tmp_path, monkeypatch):
    # A click on "Scan All Disks" while the first scan still copies.
    src = make_backup(tmp_path / "disk" / NAME)
    copying, go_on, inside = threading.Event(), threading.Event(), []
    real = shutil.copy2

    def copy2(source, dst, **kwargs):
        inside.append(source)
        copying.set()
        assert go_on.wait(10)
        return real(source, dst, **kwargs)

    monkeypatch.setattr(shutil, "copy2", copy2)
    results = []
    scans = [threading.Thread(target=lambda: results.append(
        scan(tmp_path / "disk", tmp_path / "safe"))) for _ in range(2)]
    scans[0].start()
    assert copying.wait(10)
    scans[1].start()
    scans[1].join(0.3)
    assert scans[1].is_alive() and len(inside) == 1
    go_on.set()
    for thread in scans:
        thread.join(10)
    assert len(inside) == 1                 # the second one found the copy
    assert [b[0]["info"]["refused"] for b in results] == ["", ""]
    assert Path(results[1][0]["path"]).read_bytes() == src.read_bytes()


def test_two_copies_to_one_place_do_not_share_a_file(tmp_path, monkeypatch):
    src = make_backup(tmp_path / "disk" / NAME)
    parts = []
    real = shutil.copy2

    def copy2(source, dst, **kwargs):
        parts.append(dst)
        if len(parts) == 1:
            backup_scan.copy_whole(source, str(tmp_path / "copy"))
        return real(source, dst, **kwargs)

    monkeypatch.setattr(shutil, "copy2", copy2)
    backup_scan.copy_whole(str(src), str(tmp_path / "copy"))
    assert len(set(parts)) == 2
    assert (tmp_path / "copy").read_bytes() == src.read_bytes()


# --- the pages -----------------------------------------------------------------

class Module:
    """What the page sends to the installation."""

    def __init__(self):
        self.RestoreEnabled = False
        self.path = ""
        self.fails = False

    def SetRestoreEnabled(self, value):
        self.RestoreEnabled = value

    def SetBackupArchivePath(self, value):
        if self.fails:
            raise RuntimeError("no answer")
        self.path = value


class Combo:
    def __init__(self):
        self.idx = -1

    def get_active(self):
        return self.idx

    def set_active(self, idx):
        self.idx = idx

    def remove_all(self):
        self.idx = -1

    def append_text(self, text):
        pass


class Check:
    def __init__(self):
        self.on, self.sensitive = False, False

    def get_active(self):
        return self.on

    def set_active(self, on):
        self.on = on

    def set_sensitive(self, on):
        self.sensitive = on


class Label:
    text = ""

    def set_text(self, text):
        self.text = text


class TextPage:
    def __init__(self, module, spoke):
        self.module, self.spoke = module, spoke
        spoke._selected_backup_idx = -1
        spoke._restore_enabled = False

    def scan(self):
        self.spoke._scan_for_backups()

    def choose(self, idx):
        while self.spoke._selected_backup_idx != idx:
            self.spoke._cycle_backup(None)

    def restore(self):
        assert not self.spoke._selected_refusal()   # else there is no box
        self.spoke._toggle_restore(None)

    def restore_is_on(self):
        return self.spoke._restore_enabled

    def reason(self):
        """What the page shows."""
        shown = []
        self.spoke._existing_vgs, self.spoke._get_disk_list = [], lambda: []
        self.spoke._os_pct, self.spoke.window = 20, MagicMock()
        self.spoke._disk_layout_applied, self.spoke._layout_error = False, ""
        with patch.object(self.module, "TextWidget", shown.append):
            self.spoke.refresh()
        return "".join(t for t in shown if t.startswith("  ["))


class GraphicalPage:
    def __init__(self, module, spoke):
        self.module, self.spoke = module, spoke
        spoke._scan_spinner = spoke._scan_button = None
        spoke._backup_combo, spoke._restore_check = Combo(), Check()
        spoke._backup_details = Label()

    def scan(self):
        self.module.GLib.idle_add = lambda call, *args: call(*args)
        self.spoke._scan_worker()

    def choose(self, idx):
        self.spoke._backup_combo.set_active(idx)
        self.spoke._on_backup_selected(None)

    def restore(self):
        assert self.spoke._restore_check.sensitive
        self.spoke._restore_check.set_active(True)

    def restore_is_on(self):
        return self.spoke._restore_check.on

    def reason(self):
        return "" if self.spoke._restore_check.sensitive \
            else self.spoke._backup_details.text


@pytest.fixture(params=["tui", "gui"])
def page(request, monkeypatch, tmp_path):
    for name in ("pyanaconda.modules.common.constants.services",
                 "pyanaconda.modules.common.constants.objects"):
        module = ModuleType(name)
        module.STORAGE = module.DEVICE_TREE = module.DISK_SELECTION = None
        monkeypatch.setitem(sys.modules, name, module)
    gi, repository = ModuleType("gi"), ModuleType("gi.repository")
    repository.GLib, repository.Gtk = SimpleNamespace(), SimpleNamespace()
    monkeypatch.setitem(sys.modules, "gi", gi)
    monkeypatch.setitem(sys.modules, "gi.repository", repository)
    if request.param == "tui":
        from com_k4all_installer.tui.spokes import k4all_storage as module
        kind = TextPage
    else:
        from com_k4all_installer.gui.spokes import k4all_storage as module
        kind = GraphicalPage
    monkeypatch.setattr(module, "SAFE_BACKUP_DIR", str(tmp_path / "safe"))
    monkeypatch.setattr(module, "SCAN_MOUNT_BASE", str(tmp_path / "mounts"))
    real = backup_scan.scan

    @functools.wraps(real)
    def scan_the_disk(proxy, base, persist):
        return real(None, base, persist, static_dirs=(str(tmp_path / "disk"),))

    monkeypatch.setattr(module.backup_scan, "scan", scan_the_disk)
    spoke = module.K4AllStorageSpoke.__new__(module.K4AllStorageSpoke)
    spoke._k4all_module, spoke._dt_proxy = Module(), None
    spoke._found_backups = []
    return kind(module, spoke)


def test_the_page_sends_the_copy_of_the_chosen_backup(page, tmp_path):
    for day in (1, 2):
        make_backup(tmp_path / "disk" / ("k4all-backup-n-%d.tar.gz" % day),
                    "2026010%d-000000" % day)
    page.scan()
    page.choose(1)
    page.restore()
    page.spoke.apply()
    sent = page.spoke._k4all_module
    assert sent.RestoreEnabled is True
    assert sent.path == str(tmp_path / "safe" / "k4all-backup-n-1.tar.gz")

    # a new scan finds a newer backup: the chosen one stays chosen
    make_backup(tmp_path / "disk" / "k4all-backup-n-3.tar.gz", "20260103-000000")
    page.scan()
    page.spoke.apply()
    assert sent.RestoreEnabled is True
    assert sent.path == str(tmp_path / "safe" / "k4all-backup-n-1.tar.gz")

    # and when it is gone, no other one is restored in its place
    shutil.rmtree(tmp_path / "safe")
    os.remove(tmp_path / "disk" / "k4all-backup-n-1.tar.gz")
    page.scan()
    page.spoke.apply()
    assert sent.RestoreEnabled is False


def test_the_page_offers_no_restore_without_a_copy(page, tmp_path, full_disk):
    make_backup(tmp_path / "disk" / NAME)
    for _ in range(2):
        page.scan()
        assert "No space left on device" in page.reason()
        page.spoke.apply()
        assert page.spoke._k4all_module.RestoreEnabled is False
    full_disk.on = False
    page.scan()
    assert page.reason() == ""
    page.restore()
    page.spoke.apply()
    assert page.spoke._k4all_module.path == str(tmp_path / "safe" / NAME)


def test_a_choice_that_is_not_sent_leaves_no_earlier_one(page, tmp_path):
    for day in (1, 2):
        make_backup(tmp_path / "disk" / ("k4all-backup-n-%d.tar.gz" % day),
                    "2026010%d-000000" % day)
    page.scan()
    page.restore()
    page.spoke.apply()
    assert page.spoke._k4all_module.RestoreEnabled is True
    page.choose(1)
    page.spoke._k4all_module.fails = True
    page.spoke.apply()
    assert page.spoke._k4all_module.RestoreEnabled is False
    assert page.restore_is_on() is False    # and the page does not say it is


def test_the_copies_are_in_a_folder_that_is_scanned_too(page):
    # So a copy is found again when its disk is formatted or gone.
    default = inspect.signature(backup_scan.scan.__wrapped__).parameters[
        "static_dirs"].default
    assert "/tmp" in default
    source = Path(page.module.__file__).read_text()
    assert 'SAFE_BACKUP_DIR = "/tmp/k4all-safe-backup"\n' in source


def test_the_text_page_opened_again_restores_no_other_backup(page, tmp_path):
    if not isinstance(page, TextPage):
        pytest.skip("only the text page scans each time it is opened")
    for day in (1, 2):
        make_backup(tmp_path / "disk" / ("k4all-backup-n-%d.tar.gz" % day),
                    "2026010%d-000000" % day)
    page.spoke._detect_existing_vgs = lambda: None
    page.spoke.setup()
    page.choose(1)
    page.restore()
    page.spoke.apply()
    page.spoke.setup()
    assert page.spoke._selected_backup_idx == 1
    assert page.spoke._restore_enabled is True
    shutil.rmtree(tmp_path / "safe")
    os.remove(tmp_path / "disk" / "k4all-backup-n-1.tar.gz")
    page.spoke.setup()
    assert page.spoke._restore_enabled is False


def test_the_first_scan_of_the_graphical_page_looks_as_a_later_one(page, monkeypatch):
    if not isinstance(page, GraphicalPage):
        pytest.skip("the text page scans before it shows anything")
    started = []
    monkeypatch.setattr(page.module.threading, "Thread", lambda **kwargs:
                        SimpleNamespace(start=lambda: started.append(kwargs)))
    for start in (page.spoke._auto_scan_backups,
                  lambda: page.spoke._on_scan_clicked(None)):
        page.spoke._scan_button = Check()
        page.spoke._scan_button.sensitive = True
        start()
        assert page.spoke._scan_button.sensitive is False
        assert "Searching" in page.spoke._backup_details.text
        page.scan()
        assert page.spoke._scan_button.sensitive is True
        assert "No backups found" in page.spoke._backup_details.text
    assert len(started) == 2


# --- the last copy, to the new system --------------------------------------------

def test_the_service_gives_the_choice_to_the_installation(tmp_path):
    from com_k4all_installer.service.k4all import K4All
    service = K4All()
    service.set_backup_archive_path("/x/" + NAME)
    service.set_restore_enabled(True)
    (task,) = [t for t in service.install_with_tasks()
               if hasattr(t, "_backup_archive_path")]
    assert (task._backup_archive_path, task._restore_enabled) == ("/x/" + NAME, True)


def install(tmp_path, path):
    from com_k4all_installer.service.installation import K4AllInstallationTask
    task = K4AllInstallationTask(
        sysroot=str(tmp_path / "root"), role="bootstrap", cluster_config={},
        backup_archive_path=str(path), restore_enabled=True)
    steps = []
    task._setup_vg_data = lambda: steps.append("vg_data")
    try:
        task.run()
    finally:
        assert steps == ["vg_data"]     # also when the person goes on after it


def test_the_backup_is_on_the_new_system(tmp_path):
    src = make_backup(tmp_path / "safe" / NAME)
    install(tmp_path, src)
    restore = tmp_path / "root/var/opt/k4all/restore"
    assert files(restore) == [NAME]
    assert (restore / NAME).read_bytes() == src.read_bytes()


def test_a_failed_last_copy_is_an_error_that_says_where_the_backup_is(
        tmp_path, full_disk):
    from pyanaconda.modules.common.errors.installation import (
        NonCriticalInstallationError)
    src = make_backup(tmp_path / "safe" / NAME)
    with pytest.raises(NonCriticalInstallationError) as error:
        install(tmp_path, src)
    text = str(error.value)
    assert "No space left on device" in text and str(src) in text
    assert "sets it up as a new one" in text
    assert files(tmp_path / "root/var/opt/k4all/restore") == []


@pytest.mark.parametrize("path", ["", "/nowhere/" + NAME])
def test_a_restore_without_a_backup_is_an_error(tmp_path, path):
    from pyanaconda.modules.common.errors.installation import (
        NonCriticalInstallationError)
    with pytest.raises(NonCriticalInstallationError) as error:
        install(tmp_path, path)
    assert "in memory" not in str(error.value)
