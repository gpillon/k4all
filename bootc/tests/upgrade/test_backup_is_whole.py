# SPDX-License-Identifier: GPL-3.0-or-later
"""k4all-backup.sh gives an archive its name when it is whole (#428).

A cut one with a backup's name would be the newest in its folder: the one that
the first boot takes, and stops at. The script runs for real, on a made-up node.
"""

import json
import os
import resource
import shutil
import signal
import subprocess
import sys
import tarfile
import time

import pytest

from test_no_keepalived import BIN, RESTORE, YQ, Node
from test_restore_scripts import fake

BACKUP = os.path.join(BIN, "k4all-backup.sh")
MIB = 2**20

pytestmark = pytest.mark.skipif(
    YQ is None, reason="needs mikefarah yq v4 (K4ALL_TEST_YQ or PATH)")


@pytest.fixture
def node(tmp_path):
    """A worker with 4 MiB to pack, in files of 512 KiB."""
    node = Node(tmp_path)
    (node.root / "etc/node-type").write_text("worker\n")
    (node.root / "etc/sysctl.d").mkdir()
    for n in range(8):
        (node.root / "etc/sysctl.d" / ("%d.conf" % n)).write_bytes(os.urandom(MIB // 2))
    fake(node.bin, "ostree", "exit 1")
    node.backups = node.root / "var/opt/k4all/backups"
    return node


def start(node, *args, **options):
    env = dict(os.environ, PATH="%s:%s" % (node.bin, os.environ["PATH"]))
    return subprocess.Popen(["bash", str(node.install(BACKUP, "tmp/backup.sh")), *map(str, args)],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            start_new_session=True, **options)


def backup(node, *args, **options):
    proc = start(node, *args, **options)
    proc.said, proc.errors = proc.communicate(timeout=30)
    return proc


def names(folder):
    return sorted(p.name for p in folder.iterdir())


def packs_with(node, script):
    """gzip as `script` when it packs; "$GZIP_" is the real one, which unpacks."""
    fake(node.bin, "gzip", 'GZIP_=%s\ncase " $* " in *" -d "*) exec "$GZIP_" "$@" ;; esac\n%s'
         % (shutil.which("gzip"), script))


def no_backup(proc, folder, reason):
    """The script failed, left nothing, and its last line says why: k4all-upgrade
    puts the end of it into the HOLD, as it is."""
    assert proc.returncode != 0, proc.said
    assert names(folder) == []
    last = proc.errors.splitlines()[-1]
    assert last.startswith("[k4all-backup ERROR] No backup was made: %s/k4all-backup-worker-" % folder)
    assert last.endswith(".tar.gz: " + reason), proc.errors


def test_a_whole_backup_has_its_name_alone(node):
    proc = backup(node)
    assert proc.returncode == 0, proc.errors
    (name,) = names(node.backups)
    assert name.startswith("k4all-backup-worker-node-1-") and name.endswith(".tar.gz")
    with tarfile.open(node.backups / name) as tar:
        assert "./node/etc/sysctl.d/7.conf" in tar.getnames()


# --- readable by root only -----------------------------------------------------
def mode(path):
    return path.stat().st_mode & 0o7777


def test_only_root_can_read_a_backup(node, tmp_path):
    """With every door open: the umask, the folder, and an older file with that name."""
    path = tmp_path / "disk/k4all-backup-mine.tar.gz"
    path.parent.mkdir()
    path.parent.chmod(0o777)
    path.write_text("older")
    path.chmod(0o666)
    seen = tmp_path / "seen"        # the .part file, while tar packs
    packs_with(node, 'stat -c %%a "%s"/*.part > "%s"; exec "$GZIP_" "$@"' % (path.parent, seen))
    conf = node.root / "etc/sysctl.d/7.conf"
    conf.chmod(0o644)
    proc = backup(node, path, preexec_fn=lambda: os.umask(0))
    assert proc.returncode == 0, proc.errors
    assert seen.read_text() == "600\n"
    assert names(path.parent) == [path.name] and mode(path) == 0o600
    with tarfile.open(path) as tar:     # what the restore puts back is as it was
        assert tar.getmember("./node/etc/sysctl.d/7.conf").mode == 0o644
    assert "Only root can read it" in proc.said


def older(folder):
    """What can be in a folder with an older backup, all of it open to everybody.
    Returns the backup, and what is not k4all's to change."""
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o777)
    backup, target = folder / "k4all-backup-worker-n-1.tar.gz", folder.parent / "elsewhere.tar.gz"
    others = [target] + [folder / n for n in (
        "photos.tar.gz", "k4all-backup-notes.txt", "my-k4all-backup-1.tar.gz")]
    for path in [backup, *others]:
        path.write_text("content")
        path.chmod(0o644)
        if os.geteuid() == 0:
            os.chown(path, 1000, 1000)
    link, inside = folder / "k4all-backup-link.tar.gz", folder / "k4all-backup-dir.tar.gz"
    link.symlink_to(target)
    inside.mkdir()
    inside.chmod(0o755)
    return backup, [folder, link, inside, *others]


def owned(paths):
    return {p: (p.lstat().st_mode, p.lstat().st_uid, p.lstat().st_ctime_ns) for p in paths}


@pytest.fixture
def chowned(node):
    """chown says what it was asked for: the tests may not run as root."""
    calls = node.root.parent / "chowned"
    fake(node.bin, "chown", 'echo "$*" >> "%s"; exit 1' % calls)
    return lambda: calls.read_text().splitlines() if calls.exists() else []


@pytest.mark.parametrize("folder", [
    "var/opt/k4all/backups", "var/opt/k4all/restore",
    "var/lib/k4all/upgrade/backup/v2.8.3-v2.8.4"])
def test_the_boot_closes_the_older_backups_of_the_node(node, chowned, folder):
    """Before the configuration, which can end the script; a chown that fails
    does not keep the mode."""
    backup, others = older(node.root / folder)
    before = owned(others)
    (node.root / "etc/k4all-config.json").write_text("no JSON")
    proc = node.run(os.path.join(BIN, "k4all-migrate-config.sh"))
    assert "Readable by root only: %s\n" % backup in proc.stdout, proc.stderr
    assert proc.stdout.count("Readable by root only") == 1
    assert mode(backup) == 0o600 and backup.read_text() == "content"
    assert chowned() == ["-h root:root %s" % backup]
    assert owned(others) == before


def test_the_boot_follows_no_link_to_a_folder(node, chowned):
    backup, _ = older(node.root.parent / "disk")
    node.backups.symlink_to(backup.parent)
    node.run(os.path.join(BIN, "k4all-migrate-config.sh"))
    assert mode(backup) == 0o644 and chowned() == []


def test_the_boot_leaves_a_closed_backup_alone(node):
    """For find the user of the test is root here: the tests may not run as root."""
    fake(node.bin, "find", '''last=""
for arg; do
    shift
    case "$last $arg" in "-uid 0") arg=%d ;; "-gid 0") arg=%d ;; esac
    set -- "$@" "$arg"
    last=$arg
done
exec %s "$@"''' % (os.geteuid(), os.getegid(), shutil.which("find")))
    node.backups.mkdir()
    path = node.backups / "k4all-backup-worker-n-1.tar.gz"
    path.write_text("content")
    path.chmod(0o600)
    before = owned([path])
    proc = node.run(os.path.join(BIN, "k4all-migrate-config.sh"))
    assert "Readable by root only" not in proc.stdout and owned([path]) == before


def test_a_backup_closes_the_older_ones_in_its_folder(node, chowned, tmp_path):
    path, others = older(tmp_path / "disk")
    before = owned(others[1:])      # not the folder: it gets a file
    proc = backup(node, path.parent)
    assert proc.returncode == 0, proc.errors
    assert mode(path) == 0o600 and path.read_text() == "content"
    assert chowned() == ["-h root:root %s" % path] and mode(path.parent) == 0o777
    assert owned(others[1:]) == before
    assert proc.errors == ""


# --- a disk that is full -------------------------------------------------------
def test_no_file_stays_when_the_disk_is_full(node):
    packs_with(node, 'head -c 100000 /dev/zero; exec "$GZIP_" > /dev/full')
    no_backup(backup(node), node.backups, "gzip: stdout: No space left on device")


def test_no_file_stays_when_it_gets_too_large(node):
    # No stand-in: the archive is over the limit, no file in it is.
    proc = backup(node, restore_signals=False,      # SIGXFSZ stays ignored: an error of write()
                  preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_FSIZE, (MIB, MIB)))
    no_backup(proc, node.backups, "gzip: stdout: File too large")


def test_an_earlier_backup_with_the_same_name_stays(node, tmp_path):
    path = tmp_path / "disk/k4all-backup-mine.tar.gz"
    assert backup(node, path).returncode == 0
    before = path.read_bytes()
    packs_with(node, 'exec "$GZIP_" > /dev/full')
    assert backup(node, path).returncode != 0
    assert path.read_bytes() == before and names(path.parent) == [path.name]


# --- the archive is read, and on the disk, before it gets its name ---------------
def test_a_cut_archive_without_an_error_is_no_backup(node):
    packs_with(node, '"$GZIP_" "$@" | head -c -200')
    no_backup(backup(node), node.backups, "gzip: stdin: unexpected end of file")


def test_an_archive_that_does_not_reach_the_disk_is_no_backup(node):
    fake(node.bin, "sync", 'ls "%s" >&2; exit 1' % node.backups)
    proc = backup(node)
    assert proc.returncode != 0 and names(node.backups) == []
    assert ".tar.gz: k4all-backup.node-1-" in proc.errors, "under its other name until then"


# --- stopped half way ------------------------------------------------------------
@pytest.fixture
def half_way(node):
    """A backup that is packing, and does not end. The program that waits makes the
    mark: a bash between the two forgets a SIGINT, which the real gzip does not."""
    started = node.root / "tmp/started"
    packs_with(node, """head -c 100000 /dev/zero
exec "%s" -c 'import signal, sys, time
signal.signal(signal.SIGINT, signal.SIG_DFL)
open(sys.argv[1], "w").close()
time.sleep(60)' "%s"
""" % (sys.executable, started))
    proc = start(node)
    try:
        for _ in range(200):
            if started.exists():
                break
            time.sleep(0.05)
        (part,) = node.backups.iterdir()
        proc.part = part
        yield proc
    finally:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.communicate(timeout=10)


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGINT, signal.SIGHUP])
def test_no_file_stays_after_a_signal(node, half_way, number):
    os.killpg(half_way.pid, number)     # Ctrl-C, a lost session, a unit that is stopped
    half_way.said, half_way.errors = half_way.communicate(timeout=10)
    no_backup(half_way, node.backups, "stopped before it was whole")


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGINT, signal.SIGHUP])
def test_a_second_signal_does_not_stop_the_cleaning(node, half_way, number):
    cleaning = node.root / "tmp/cleaning"
    fake(node.bin, "rm", 'touch "%s"; sleep 0.5; exec %s "$@"' % (cleaning, shutil.which("rm")))
    os.killpg(half_way.pid, number)
    for _ in range(200):
        if cleaning.exists():
            break
        time.sleep(0.05)
    os.killpg(half_way.pid, number)
    half_way.said, half_way.errors = half_way.communicate(timeout=10)
    no_backup(half_way, node.backups, "stopped before it was whole")


def test_no_file_stays_when_the_script_alone_is_stopped(node, half_way):
    half_way.terminate()
    assert half_way.wait(timeout=10) != 0
    assert names(node.backups) == []


def test_what_a_power_loss_leaves_is_no_backup(node, half_way):
    os.killpg(half_way.pid, signal.SIGKILL)
    half_way.wait(timeout=10)
    assert names(node.backups) == [half_way.part.name]
    # neither for the installer (its prefix and suffix) nor for the first boot
    assert not half_way.part.name.startswith("k4all-backup-")
    assert not half_way.part.name.endswith(".tar.gz")
    proc = node.run(RESTORE)
    assert proc.returncode == 0, proc.stderr
    assert "fresh installation" in proc.stdout


def test_the_next_backup_removes_what_a_power_loss_left(node, half_way):
    os.killpg(half_way.pid, signal.SIGKILL)
    half_way.wait(timeout=10)
    (node.bin / "gzip").unlink()
    link = node.root / "mnt-data"       # find does not follow a link that it starts at
    link.symlink_to(node.backups)
    assert backup(node, link).returncode == 0
    assert half_way.part.exists(), "it may be of a backup that runs now"
    two_hours_ago = time.time() - 7200
    os.utime(half_way.part, (two_hours_ago, two_hours_ago))
    time.sleep(1.1)     # the name has the second
    assert backup(node, link).returncode == 0
    assert not half_way.part.exists()
    assert len(names(node.backups)) == 2


# --- the version (#428) and the places (#429) that it names ------------------------
@pytest.mark.parametrize("files,version", [
    ({"k4all-release.yaml": "spec: {osImage: {imageTag: v2.8.5}}\n"}, "v2.8.5"),
    # 2.x on a node that was restored from 1.x
    ({"k4all-release.yaml": "spec: {osImage: {imageTag: v2.8.5}}\n",
      "k4all-config.json": '{"version": "1.8.2"}'}, "v2.8.5"),
    ({"k4all-config.json": '{"version": "1.8.2"}'}, "1.8.2"),
    ({"k4all-config.json": "{}"}, "unknown"),       # up to 1.3
    ({"k4all-release.yaml": "spec: {}\n"}, "unknown"),
], ids=["2.x", "2.x, once 1.x", "1.x", "1.3", "no release"])
def test_the_backup_says_which_k4all_it_is_from(node, files, version):
    for name, text in files.items():
        (node.root / "etc" / name).write_text(text)
    assert backup(node).returncode == 0
    (path,) = node.backups.iterdir()
    with tarfile.open(path) as tar:
        info = json.load(tar.extractfile("./metadata/backup-info.json"))
    assert info["k4all_version"] == version


def test_it_names_only_places_where_a_backup_is_found(node):
    said = backup(node).said.replace(str(node.root), "")
    assert "K4All Storage & Backup" in said and "/var/opt/k4all/restore/ before the first boot" in said
    assert "mounted" not in said
