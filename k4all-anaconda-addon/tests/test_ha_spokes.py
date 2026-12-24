"""keepalived is not offered (k4all v2.8.0): the HA choices of the spokes."""

import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from types import ModuleType

import pytest

from com_k4all_installer.constants import KEEPALIVED_GONE, VALID_HA_TYPES

ADDON = Path(__file__).resolve().parents[1] / "com_k4all_installer"
UTILS = ADDON.parents[1] / "bootc/overlay/usr/local/bin/k4all-utils"


def test_the_combo_has_one_row_per_ha_type_in_the_order_of_the_spoke():
    from com_k4all_installer.gui.spokes.k4all import K4AllSpoke
    tree = ET.parse(ADDON / "gui/spokes/k4all.glade")
    (combo,) = [o for o in tree.iter("object") if o.get("id") == "haComboBox"]
    rows = [item.text.lower() for item in combo.iter("item")]
    assert len(rows) == len(VALID_HA_TYPES)
    for index, row in enumerate(rows):
        assert row.startswith(K4AllSpoke._IDX_HA[index])
    assert tuple(K4AllSpoke._IDX_HA.values()) == VALID_HA_TYPES
    assert K4AllSpoke._HA_IDX == {v: k for k, v in K4AllSpoke._IDX_HA.items()}


def test_the_text_spoke_never_turns_to_keepalived():
    from com_k4all_installer.tui.spokes.k4all import K4AllSpoke
    spoke = K4AllSpoke.__new__(K4AllSpoke)
    spoke._ha = "none"
    seen = []
    for _ in range(3):
        spoke._change_ha(None)
        seen.append(spoke._ha)
    assert seen == ["kubevip", "none", "kubevip"]


@pytest.fixture
def text_storage(monkeypatch):
    """The text Storage & Backup spoke, without Anaconda's storage module."""
    for name in ("pyanaconda.modules.common.constants.services",
                 "pyanaconda.modules.common.constants.objects"):
        module = ModuleType(name)
        module.STORAGE = module.DEVICE_TREE = module.DISK_SELECTION = None
        monkeypatch.setitem(sys.modules, name, module)
    from com_k4all_installer.tui.spokes import k4all_storage
    spoke = k4all_storage.K4AllStorageSpoke.__new__(k4all_storage.K4AllStorageSpoke)
    spoke._safe_backup_path = ""
    return spoke


def test_a_refused_backup_is_never_sent_to_the_installation(text_storage):
    calls = {}

    class Module:
        def SetRestoreEnabled(self, value):
            calls["enabled"] = value

        def SetBackupArchivePath(self, value):
            calls["path"] = value

    text_storage._k4all_module = Module()
    text_storage._found_backups = [
        {"path": "/x/a", "info": {"refused": ""}, "source": "sda"},
        {"path": "/x/b", "info": {"refused": KEEPALIVED_GONE}, "source": "sdb"}]
    text_storage._selected_backup_idx = 0
    text_storage._restore_enabled = True
    text_storage.apply()
    assert calls == {"enabled": True, "path": "/x/a"}
    calls.clear()
    text_storage._cycle_backup(None)
    assert text_storage._selected_refusal() == KEEPALIVED_GONE
    text_storage._restore_enabled = True
    text_storage.apply()
    assert calls == {"enabled": False}


def test_the_first_boot_and_the_restore_say_it_in_the_same_words():
    assert f'KEEPALIVED_GONE="{KEEPALIVED_GONE}"\n' in UTILS.read_text()
