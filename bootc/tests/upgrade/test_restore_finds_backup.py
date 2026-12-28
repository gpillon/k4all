# SPDX-License-Identifier: GPL-3.0-or-later
"""The first boot takes a file k4all-backup-*.tar.gz for what it is (#423).

A good backup is found whatever the order in its archive, and a file that is
no good backup stops the first boot. Either one counted as "no backup" before,
and the node was set up as a new one.
"""

import io
import json
import os
import tarfile

import pytest

from conftest import REPO
from test_no_keepalived import BIN, RESTORE, YQ, Node, config
from test_restore_scripts import fake, read

RESTORE_DIR = "var/opt/k4all/restore"
BACKUPS = "var/opt/k4all/backups"
MARKER = "metadata/backup-info.json"

pytestmark = pytest.mark.skipif(
    YQ is None, reason="needs mikefarah yq v4 (K4ALL_TEST_YQ or PATH)")


@pytest.fixture
def node(tmp_path):
    return Node(tmp_path)


def archive(before=(), after=(), marker=MARKER, top="./"):
    """The bytes of a worker's backup: what is before and after the marker
    file, as (name, size) of files of zeros. top: what is before each name."""
    info = json.dumps({"marker": "K4ALL_BACKUP_V2", "hostname": "old-1",
                       "node_type": "worker", "k4all_version": "2.7.7"}).encode()
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz", compresslevel=1) as tar:
        for name, data in [(n, bytes(size)) for n, size in before] + [(marker, info)] \
                + [(n, bytes(size)) for n, size in after]:
            member = tarfile.TarInfo(top + name)
            member.size = len(data)
            tar.addfile(member, io.BytesIO(data))
    return out.getvalue()


GOOD = archive()
BAD = {
    "cut": (archive(after=[("etcd/snapshot.db", 2**20)])[:-200], "gzip: stdin: unexpected end of file"),
    "empty": (b"", "gzip: stdin: unexpected end of file"),
    "no archive": (b"<html>404</html>\n", "gzip: stdin: not in gzip format"),
    "no marker": (archive(marker="metadata/other.json"), "it has no " + MARKER),
}


def put(node, data, folder=RESTORE_DIR, name="k4all-backup-worker-old-1-20261201.tar.gz"):
    path = node.root / folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def restored_from(node):
    """The archive that was restored, None when none was."""
    source = node.root / "opt/k4all/restore-source.txt"
    assert not source.exists() or (node.root / "opt/k4all/restore.done").exists()
    return source.read_text().strip() if source.exists() else None


# What tar still has to read and to list after the marker file decides whether a
# reader that stops there breaks it: with small files and few names it does not.
REST = [("etcd/snapshot.db", 4 * 2**20)] + [("kubernetes/pki/%d" % n, 1) for n in range(3)]


@pytest.mark.parametrize("before,after", [
    ([], REST), (REST, []), ([], [("node/%0100d" % n, 0) for n in range(2000)]),
], ids=["marker first", "marker last", "many names after it"])
def test_a_good_backup_is_found_whatever_the_order_in_it(node, before, after):
    path = put(node, archive(before, after))
    proc = node.run(RESTORE)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert restored_from(node) == str(path)
    assert node.stopped() is None


def test_a_backup_that_this_release_makes_is_found(node):
    (node.root / "etc/node-type").write_text("worker\n")
    proc = node.run(os.path.join(BIN, "k4all-backup.sh"))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    (made,) = (node.root / BACKUPS).iterdir()
    proc = node.run(RESTORE)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert restored_from(node) == str(made)


def test_a_backup_packed_by_hand_is_found(node):
    path = put(node, archive(top=""))       # `tar -czf FILE *`: no ./ before the names
    assert node.run(RESTORE).returncode == 0
    assert restored_from(node) == str(path)


def test_a_path_with_spaces_and_a_folder_with_a_backups_name(node):
    path = put(node, GOOD, RESTORE_DIR + "/my copy", "k4all-backup-old 1.tar.gz")
    (path.parent / "k4all-backup-z.tar.gz").mkdir()     # sorted last, and no file
    proc = node.run(RESTORE)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert restored_from(node) == str(path)


# A backup there is chosen on the installer's Restore page. Who installs a new
# node next to a disk with old backups does not get the old node back (#429).
@pytest.mark.parametrize("data", [archive(), b""], ids=["good", "empty"])
def test_a_backup_on_another_disk_is_not_taken_by_itself(node, data):
    for folder in ("run/media/core/stick", "mnt/data", "var/mnt/data"):
        put(node, data, folder)
    proc = node.run(RESTORE)
    assert proc.returncode == 0, proc.stderr
    assert "fresh installation" in proc.stdout
    assert restored_from(node) is None and node.stopped() is None


@pytest.mark.parametrize("folder", [RESTORE_DIR, BACKUPS])
@pytest.mark.parametrize("bad", BAD)
def test_a_file_that_is_no_good_backup_stops_the_first_boot(node, bad, folder):
    data, reason = BAD[bad]
    path = put(node, data, folder)
    before = node.files()
    proc = node.run(RESTORE)
    assert proc.returncode == 1
    assert "fresh installation" not in proc.stdout
    assert str(path) in proc.stderr and reason in proc.stderr, "the journal"
    said = node.stopped()
    assert "/%s/%s" % (folder, path.name) in said and reason in said
    assert "Nothing was restored." in said
    assert "remove /%s/%s and reboot" % (folder, path.name) in said
    assert "put a good copy of the backup in the place of the file, and reboot" in said
    assert "install the node again with a good copy" in said
    assert node.files() == before, "no restore.done: the next boot tries again"


def test_a_file_that_cannot_be_opened_is_named_with_the_reason(node):
    # The tests run as root, who can open every file: tar's own words.
    put(node, GOOD)
    fake(node.bin, "tar", """\
        echo "tar (child): $2: Cannot open: Input/output error" >&2
        echo "tar (child): Error is not recoverable: exiting now" >&2
        echo "tar: Child returned status 2" >&2
        exit 2
    """)
    assert node.run(RESTORE).returncode == 1
    assert ".tar.gz: Cannot open: Input/output error" in node.stopped()


# --- the only copy: a new installation clears the disk ---------------------------
ONLY_COPY = "If the backup on this node is the only copy, first copy it to another place."


@pytest.mark.parametrize("case,advice", [
    ("bad file", "install the node again"), ("good file", "install the node again"),
    ("halfway", "install the node again"), ("keepalived", "v2.7.8 ISO")])
def test_the_message_saves_the_only_copy_before_a_new_installation(node, case, advice):
    data = BAD["cut"][0] if case == "bad file" else GOOD
    if case == "good file":                 # /tmp is too small to unpack it
        fake(node.bin, "tar", 'case "$1" in -x*) echo "tar: No space left on device" >&2; exit 2 ;; esac\n'
             'exec /usr/bin/env PATH="%s" tar "$@"' % os.environ["PATH"])
    if case == "halfway":
        data = archive(after=[("network/nm-connections/x", 1)])
        (node.root / "etc/NetworkManager").write_text("a file, not a directory\n")
    if case == "keepalived":
        node.backup({"config/k4all-config.yaml": config("keepalived")})
        (path,) = (node.root / RESTORE_DIR).iterdir()
    else:
        path = put(node, data)
    assert node.run(RESTORE).returncode != 0
    said = node.stopped()
    assert ("A part of the backup" in said) == (case == "halfway")
    assert "%s The file: /%s/%s\n" % (ONLY_COPY, RESTORE_DIR, path.name) in said
    assert said.index(ONLY_COPY) < said.index(advice)


@pytest.mark.parametrize("page,start,end,advice", [
    ("upgrade-reinstall.md", "## A restore that fails", "\n## ", ("install the node again", "Delete the archive")),
    ("old-releases.md", "- **A backup of a cluster with keepalived is not restored.**", "\n## ",
     ("v2.7.8 ISO",)),
])
def test_the_docs_save_the_only_copy_before_a_new_installation(page, start, end, advice):
    text = read(REPO, "docs", page).split(start, 1)[1].split(end, 1)[0]
    text = " ".join(text.split())
    said = text.index(ONLY_COPY.rstrip("."))
    assert all(said < text.index(words) for words in advice)


def test_a_failure_without_a_backup_does_not_speak_of_one(node):
    fake(node.bin, "touch", "exit 1")       # restore.done cannot be written
    assert node.run(RESTORE).returncode == 1
    said = node.stopped()
    assert said.startswith("There is no backup to restore, but this step failed: "
                           "this command failed: touch ")
    assert "Fix the cause and reboot" in said and "remove" not in said and ONLY_COPY not in said


def test_an_older_backup_is_not_taken_instead(node):
    older = put(node, GOOD, name="k4all-backup-worker-old-1-20261130.tar.gz")
    newer = put(node, BAD["cut"][0])
    assert node.run(RESTORE).returncode == 1
    assert newer.name in node.stopped() and restored_from(node) is None
    # What the message promises when the file is removed.
    assert "restores the next backup that it finds" in node.stopped()
    newer.unlink()
    assert node.run(RESTORE).returncode == 0
    assert restored_from(node) == str(older) and node.stopped() is None


def test_a_good_copy_in_the_place_of_the_bad_file_is_restored(node):
    path = put(node, BAD["cut"][0])
    assert node.run(RESTORE).returncode == 1
    put(node, GOOD)
    assert node.run(RESTORE).returncode == 0
    assert restored_from(node) == str(path) and node.stopped() is None


def test_a_bad_file_stops_also_when_a_later_folder_has_a_good_one(node):
    put(node, GOOD, BACKUPS)
    put(node, BAD["cut"][0])
    assert node.run(RESTORE).returncode == 1
    assert restored_from(node) is None and "/%s/" % RESTORE_DIR in node.stopped()


def test_a_bad_file_in_a_later_folder_is_not_looked_at(node):
    good = put(node, GOOD)
    put(node, BAD["cut"][0], BACKUPS)
    assert node.run(RESTORE).returncode == 0
    assert restored_from(node) == str(good)


def test_a_node_in_a_cluster_is_told_to_end_the_restore(node):
    put(node, BAD["cut"][0], BACKUPS)
    (node.root / "opt/k4all/k8s-setup-init.done").touch()
    assert node.run(RESTORE).returncode == 1
    said = node.stopped()
    assert "touch /opt/k4all/restore.done" in said and "remove" not in said


def test_without_a_backups_name_there_is_no_backup(node):
    put(node, GOOD, name="backup.tar.gz")
    put(node, BAD["cut"][0], name="k4all-backup-x.tar.gz.part")
    proc = node.run(RESTORE)
    assert proc.returncode == 0, proc.stderr
    assert "fresh installation" in proc.stdout
    assert (node.root / "opt/k4all/restore.done").exists()
    assert restored_from(node) is None and node.stopped() is None
