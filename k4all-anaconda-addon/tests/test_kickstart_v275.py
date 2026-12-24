# =============================================================================
# A kickstart sets at install the ClusterConfig fields k4all-operator v0.7.3
# adds (k4all v2.7.5): features.velero, Velero backups with the Cellar
# console (k4all#231), checked as the CRD checks them. A kickstart that sets
# none of them gives the ClusterConfig it gave before.
# =============================================================================

import copy
import json
import os
import shutil
import tempfile
from unittest.mock import MagicMock, patch

import pytest
from pykickstart.errors import KickstartParseError

from com_k4all_installer.cluster_config import go_duration_seconds

try:
    import yaml
except ImportError:
    yaml = None


VELERO = {
    "features": {
        "velero": {
            "enabled": True,
            "nodeAgent": True,
            "defaults": {"volumeMethod": "SnapshotAndCopy", "backupTTL": "168h"},
        },
    },
}


def finalize(body, role="bootstrap"):
    from com_k4all_installer.service.kickstart import K4AllData
    data = K4AllData()
    data.handle_header([f"--role={role}"])
    if body is not None:
        data.handle_line(json.dumps(body) + "\n")
    data.finalize()
    return data


def with_velero(**fields):
    """VELERO with the fields of features.velero (defaults merged) set; None
    removes one."""
    body = copy.deepcopy(VELERO)
    velero = body["features"]["velero"]
    for key, value in fields.items():
        if key in ("volumeMethod", "backupTTL"):
            if value is None:
                del velero["defaults"][key]
            else:
                velero["defaults"][key] = value
        elif value is None:
            del velero[key]
        else:
            velero[key] = value
    return body


def test_velero_is_accepted_and_written():
    cfg = finalize(VELERO).cluster_config
    assert cfg["features"]["velero"] == VELERO["features"]["velero"]


def test_a_kickstart_without_velero_writes_none():
    assert "velero" not in finalize(None).cluster_config["features"]


def _written_spec(data):
    from com_k4all_installer.service.installation import K4AllInstallationTask
    sysroot = tempfile.mkdtemp(prefix="k4all-test-sysroot-")
    try:
        task = K4AllInstallationTask(sysroot=sysroot, role="bootstrap",
                                     cluster_config=data.cluster_config,
                                     install_config=data.install_config)
        with patch("subprocess.run", return_value=MagicMock(returncode=1)):
            task.run()
        with open(os.path.join(sysroot, "etc", "k4all-config.yaml")) as fh:
            return fh.read()
    finally:
        shutil.rmtree(sysroot, ignore_errors=True)


@pytest.mark.skipif(yaml is None, reason="needs PyYAML")
@pytest.mark.parametrize("writer", ["pyyaml", "fallback"])
def test_velero_lands_in_the_clusterconfig(writer):
    # backupTTL stays a string, nodeAgent a boolean, with or without PyYAML
    # in the installer.
    data = finalize(with_velero(nodeAgent=False, volumeMethod="Snapshot", backupTTL="1.5h"))
    if writer == "fallback":
        with patch("com_k4all_installer.service.installation.yaml", None):
            text = _written_spec(data)
    else:
        text = _written_spec(data)
    spec = yaml.safe_load(text)["spec"]
    assert spec == data.cluster_config
    assert spec["features"]["velero"] == {
        "enabled": True, "nodeAgent": False,
        "defaults": {"volumeMethod": "Snapshot", "backupTTL": "1.5h"}}


def test_the_kickstart_text_carries_velero_back():
    from com_k4all_installer.service.kickstart import K4AllData
    data = finalize(VELERO)
    text = str(data)
    body = text[text.index("\n", text.index("%addon")) + 1:text.index("%end")]
    again = K4AllData()
    again.handle_header(["--role=bootstrap"])
    again.handle_line(body)
    again.finalize()
    assert again.cluster_config == data.cluster_config
    assert again.cluster_config["features"]["velero"] == VELERO["features"]["velero"]


@pytest.mark.parametrize("fields", [
    {"enabled": False},
    {"nodeAgent": None, "volumeMethod": "FileCopy"},        # absent: the node agent runs
    {"nodeAgent": False, "volumeMethod": "Snapshot"},
    {"nodeAgent": False, "volumeMethod": None},              # Snapshot is then the default
    {"volumeMethod": "Snapshot"},
    {"backupTTL": "720h"},
    {"backupTTL": "1m"},
    {"backupTTL": "60s"},
    {"backupTTL": "1h30m"},
    {"backupTTL": "1.5h"},
    {"backupTTL": "+90m"},
    {"backupTTL": None},
])
def test_valid_velero_settings_are_accepted(fields):
    finalize(with_velero(**fields))


@pytest.mark.parametrize("fields, message", [
    ({"volumeMethod": "Copy"}, "features.velero.defaults.volumeMethod: Copy (one of"),
    ({"nodeAgent": False, "volumeMethod": "SnapshotAndCopy"},
     "volumeMethod SnapshotAndCopy and FileCopy need the node agent"),
    ({"nodeAgent": False, "volumeMethod": "FileCopy"},
     "volumeMethod SnapshotAndCopy and FileCopy need the node agent"),
    ({"nodeAgent": "on"}, "features.velero.nodeAgent must be a boolean"),
    ({"backupTTL": "30d"}, "backupTTL is a duration of 1m or more, e.g. 720h: 30d"),
    ({"backupTTL": "59s"}, "backupTTL is a duration of 1m or more"),
    ({"backupTTL": "0"}, "backupTTL is a duration of 1m or more"),
    ({"backupTTL": "-1h"}, "backupTTL is a duration of 1m or more"),
    ({"backupTTL": "720"}, "backupTTL is a duration of 1m or more"),
    ({"backupTTL": ""}, 'backupTTL is a duration of 1m or more, e.g. 720h: ""'),
    ({"backupTTL": " 720h"}, "backupTTL is a duration of 1m or more"),
    ({"backupTTL": 720}, "features.velero.defaults.backupTTL must be a string"),
    ({"schedule": "@daily"}, "Unknown ClusterConfig field(s) below features.velero: schedule"),
])
def test_a_velero_setting_the_crd_refuses_is_refused_at_install(fields, message):
    with pytest.raises(KickstartParseError) as err:
        finalize(with_velero(**fields))
    assert message in str(err.value)


@pytest.mark.parametrize("text, seconds", [
    ("0", 0), ("720h", 720 * 3600), ("1h30m", 5400), ("1.5h", 5400), (".5m", 30),
    ("1.m", 60), ("90s", 90), ("1500ms", 1.5), ("2h45m30.5s", 9930.5), ("-2m", -120),
    ("1µs", 1e-6), ("1μs", 1e-6),
])
def test_a_go_duration_is_read_as_go_reads_it(text, seconds):
    assert go_duration_seconds(text) == pytest.approx(seconds)


@pytest.mark.parametrize("text", [
    "", "+", "-", "00", "1", "h", "1d", "1hm", "1 h", " 1h", "1h ", "1..5h", ".h", "1H",
    "3000000h",                                              # over 2^63-1 ns
])
def test_go_refuses_these_durations(text):
    assert go_duration_seconds(text) is None
