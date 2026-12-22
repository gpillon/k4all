"""bootc/tests/lab/lab-redact.py: nothing of a lab's settings file, nor of
the lab's network, leaves the lab runner."""

import gzip
import os
import subprocess
import sys

import pytest

from conftest import REPO

SCRIPT = os.path.join(REPO, "bootc", "tests", "lab", "lab-redact.py")
SETTINGS = """\
# a comment
LAB_SIZE=lab-3node
LAB_REGISTRATION=ephemeral
LAB_ADDRESS=192.0.2.57/24
LAB_GATEWAY=192.0.2.1
LAB_VLAN=37
LAB_WORDS="hyper9.lab.example.org, S3cret%Pass https://bob:hunter22@cache.example.org:3128/x"
"""
# What a reader of the public log could learn; each must be gone.
SECRETS = ["192.0.2.57", "192.0.2.1", "hyper9", "lab.example.org", "S3cret%Pass",
           "hunter22", "cache.example.org"]
LEAKS = "".join("%s;" % s for s in SECRETS) + "HYPER9 eth0.37 vlan 37 VLAN_ID=37\n"


def redact(command, *args, settings=SETTINGS, tmp_path=None, stdin=""):
    path = tmp_path / "settings.env"
    if settings is not None:
        path.write_text(settings)
    return subprocess.run([sys.executable, SCRIPT, command, "--settings", str(path)]
                          + [str(a) for a in args],
                          input=stdin, capture_output=True, text=True, check=False)


def assert_clean(text):
    for secret in SECRETS + ["HYPER9", "eth0.37", "vlan 37", "ID=37"]:
        assert secret not in text


def test_the_log_filter_prints_nothing_of_the_settings(tmp_path):
    proc = redact("filter", tmp_path=tmp_path, stdin="node Ready\n" + LEAKS)
    assert proc.returncode == 0, proc.stderr
    assert_clean(proc.stdout)
    assert proc.stdout.startswith("node Ready\n")


def test_what_is_not_a_lab_setting_stays(tmp_path):
    text = "lab-3node ephemeral 37 pods, 137 MiB, v1.37.0, https://ghcr.io 10.213.77.11\n"
    assert redact("filter", tmp_path=tmp_path, stdin=text).stdout == text


def test_a_common_user_name_is_not_redacted(tmp_path):
    settings = SETTINGS + "LAB_LOGIN=root:Tr0ub4dor\n"
    proc = redact("filter", tmp_path=tmp_path, settings=settings,
                  stdin="root=UUID readOnlyRootFilesystem Tr0ub4dor\n")
    assert proc.stdout == "root=UUID readOnlyRootFilesystem ***\n"


def test_the_artifact_tree_is_redacted_in_place(tmp_path):
    out = tmp_path / "out"
    (out / "evidence").mkdir(parents=True)
    (out / "evidence" / "nodes.txt").write_text(LEAKS)
    (out / "raw.log").write_bytes(b"\xff\x00" + LEAKS.encode())
    (out / "hyper9.lab.example.org.log").write_text("x")
    (out / "link").symlink_to(tmp_path / "settings.env")
    with gzip.open(out / "journal.txt.gz", "wt") as fh:
        fh.write(LEAKS)
    proc = redact("tree", out, tmp_path=tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert_clean(proc.stdout + proc.stderr)
    assert not (out / "link").is_symlink()
    files = [os.path.join(d, f) for d, _, names in os.walk(out) for f in names]
    assert len(files) == 4
    for path in files:
        assert_clean(os.path.basename(path))
        with (gzip.open if path.endswith(".gz") else open)(path, "rb") as fh:
            assert_clean(fh.read().decode("latin-1"))


def test_a_file_it_cannot_read_stops_the_upload(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "journal.txt.gz").write_bytes(b"not gzip")
    assert redact("tree", out, tmp_path=tmp_path).returncode != 0


def test_the_facts_of_the_network_are_redacted_too(tmp_path):
    words = tmp_path / "words"
    words.write_text("198.51.100.9\ncorp.example.net\n")
    proc = redact("filter", "--words", words, tmp_path=tmp_path,
                  stdin="from 198.51.100.9 in corp.example.net\n")
    assert proc.stdout == "from *** in ***\n"


def test_github_masks_cover_every_later_step(tmp_path):
    lines = redact("mask", tmp_path=tmp_path).stdout.splitlines()
    assert all(line.startswith("::add-mask::") for line in lines)
    masks = [line[len("::add-mask::"):] for line in lines]
    for secret in ["192.0.2.57", "hyper9", "S3cret%25Pass", "hunter22"]:
        assert secret in masks
    assert {"LAB_VLAN=37", "vlan37", "eth0.37"} <= set(masks)
    # A mask is a plain substring: a VLAN number would eat the log.
    assert not {"37", "24", "https", "lab-3node"} & set(masks)


@pytest.mark.parametrize("settings", [
    None,                                       # no file: a lab must have one
    SETTINGS + "LAB_NAME=pv\n",                 # too short to find safely
    SETTINGS + "this is not a setting\n",
    SETTINGS.replace("lab-3node", "lab-9node"),
    SETTINGS.replace("ephemeral", "sometimes"),
    SETTINGS.replace("=37", "=forty"),
])
@pytest.mark.parametrize("command", ["check", "filter", "mask"])
def test_settings_it_cannot_redact_are_refused(tmp_path, settings, command):
    proc = redact(command, tmp_path=tmp_path, settings=settings, stdin="some output\n")
    assert proc.returncode != 0
    assert proc.stdout == ""
    assert "forty" not in proc.stderr and "not a setting" not in proc.stderr
