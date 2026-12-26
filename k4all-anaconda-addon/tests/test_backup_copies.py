"""The installer keeps a whole copy of the chosen backup, or says why not (#427).

The disk that has the backup can be formatted by the same installation. A cut
copy, or none, would then be found out when the good one is gone.
"""

import io
import json
import os
import shutil
import sys
import tarfile
from types import ModuleType, SimpleNamespace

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


def test_the_memory_of_the_installer_is_not_filled(tmp_path, monkeypatch):
    src = make_backup(tmp_path / "disk" / NAME)
    free = backup_scan.KEEP_FREE + src.stat().st_size
    usage = SimpleNamespace(free=free - 1)
    monkeypatch.setattr(shutil, "disk_usage", lambda path: usage)
    with pytest.raises(OSError, match="only 64 MB free"):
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


# --- the pages -----------------------------------------------------------------

class Module:
    """What the page sends to the installation."""

    def __init__(self):
        self.RestoreEnabled = False
        self.path = ""

    def SetRestoreEnabled(self, value):
        self.RestoreEnabled = value

    def SetBackupArchivePath(self, value):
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

    def reason(self):
        return self.spoke._selected_refusal()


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
    monkeypatch.setattr(
        module.backup_scan, "scan",
        lambda proxy, base, persist: real(None, base, persist,
                                          static_dirs=(str(tmp_path / "disk"),)))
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


# --- the last copy, to the new system --------------------------------------------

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
    assert "set up as a new one" in text
    assert files(tmp_path / "root/var/opt/k4all/restore") == []


@pytest.mark.parametrize("path", ["", "/nowhere/" + NAME])
def test_a_restore_without_a_backup_is_an_error(tmp_path, path):
    from pyanaconda.modules.common.errors.installation import (
        NonCriticalInstallationError)
    with pytest.raises(NonCriticalInstallationError) as error:
        install(tmp_path, path)
    assert "in memory" not in str(error.value)
