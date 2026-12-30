"""The join data: its format, the join volume, and joinNode in a kickstart.

fixtures/join-volume holds what k4all-operator writes for two requests; its
own tests have the same files.
"""

import copy
import datetime
import json
import os
import shlex
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from com_k4all_installer import join_data, join_volume, storage_layout

FIXTURES = Path(__file__).parent / "fixtures" / "join-volume"
SECRETS = ("abcdef.0123456789abcdef", "c" * 64, "$6$examplesalt")


def volume(name="worker"):
    return json.loads((FIXTURES / (name + ".json")).read_text())


def put(data, path, value):
    """Set a field below a dotted path; None deletes it."""
    *parents, last = path.split(".")
    for parent in parents:
        data = data[parent]
    if value is None:
        del data[last]
    else:
        data[last] = value


# --- the fields ---------------------------------------------------------------
@pytest.mark.parametrize("name", ["worker", "control"])
def test_what_the_operator_writes_is_taken(name):
    checked = join_data.check_volume(volume(name))
    assert checked["join"] == volume(name)["join"]


@pytest.mark.parametrize("name,path,value,said", [
    ("worker", "version", 2, "format version 2"),
    ("worker", "version", None, "format version None"),
    ("worker", "hostname", "x", "does not know: hostname"),
    ("worker", "role", "bootstrap", "role is not worker or control"),
    ("worker", "disk", None, "has no disk"),
    ("worker", "disk", "sda", "disk is not valid"),
    ("worker", "disk", "/dev/../etc/passwd", "disk is not valid"),
    ("worker", "release", None, "has no release"),
    ("worker", "name", "Worker_7", "name is not valid"),
    ("worker", "name", "a\nrootpw x", "name is not valid"),
    ("worker", "name", "localhost", "name is not valid"),
    ("worker", "join.caCertHashes", None, "no hash of the cluster's CA"),
    ("worker", "join.caCertHashes", [], "no hash of the cluster's CA"),
    ("worker", "join.caCertHashes", ["sha256:abc"], "caCertHashes is not valid"),
    ("worker", "join.token", "abcdef.0123456789abcdef; reboot", "join.token is not valid"),
    ("worker", "join.token", "abcdef.0123456789abcdef\n", "join.token is not valid"),
    ("worker", "join.endpoint", "$(reboot):6443", "not HOST:PORT"),
    ("worker", "join.endpoint", "192.0.2.10", "not HOST:PORT"),
    ("worker", "join.endpoint", "192.0.2.300:6443", "not HOST:PORT"),
    ("worker", "join.endpoint", "192.0.2.10:99999", "not HOST:PORT"),
    ("worker", "join.command", "kubeadm join", "does not know: command"),
    ("worker", "join.certificateKey", "c" * 64, "this node is a worker"),
    ("control", "join.certificateKey", None, "certificateKey, which a control plane needs"),
    ("worker", "join.expiresAt", "soon", "expiresAt is not a time"),
    ("worker", "user.sshKeys", None, "user"),
    ("worker", "user.sshKeys", [], "nobody could log in"),
    ("worker", "user.sshKeys", ['ssh-rsa AAAA"\nrootpw x'], "key in user.sshKeys is not valid"),
    ("control", "user.passwordHash", "core", "passwordHash"),
    ("control", "user.passwordHash", "$6$a b" + "x" * 40, "passwordHash"),
    ("worker", "network.interface", "ens18 --nodns", "network.interface is not valid"),
    ("worker", "network.address", "192.0.2.20", "network.address"),
    ("worker", "network.gateway", None, "needs a gateway"),
    ("worker", "network.gateway", "198.51.100.1", "not in the network"),
    ("worker", "network.dns", None, "needs a DNS server"),
    ("worker", "network.dns", ["one.one"], "IPv4 addresses"),
    ("worker", "network.address", None, "no address"),
])
def test_a_field_that_is_not_right_is_refused_and_no_secret_is_said(name, path, value, said):
    data = volume(name)
    put(data, path, value)
    with pytest.raises(ValueError) as error:
        join_data.check_volume(data)
    assert said in str(error.value)
    assert not [secret for secret in SECRETS if secret in str(error.value)]


@pytest.mark.parametrize("endpoint", ["[2001:db8::1]:6443", "api.example.org:6443"])
def test_an_endpoint_can_be_a_name_or_ipv6(endpoint):
    assert join_data.check_endpoint(endpoint) == endpoint


# --- the release ----------------------------------------------------------------
def image(tmp_path, version):
    def blob(name, data):
        path = tmp_path / "repo/blobs/sha256" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
        return "sha256:" + name
    config = blob("c0", {"config": {"Labels": {"io.k4all.version": version}}})
    manifest = blob("a0", {"config": {"digest": config}})
    (tmp_path / "repo/index.json").write_text(json.dumps(
        {"manifests": [{"digest": manifest}]}))
    return str(tmp_path / "repo")


def test_the_installer_knows_the_release_of_its_image(tmp_path):
    repo = image(tmp_path, "v2.8.6")
    ks = tmp_path / "ks.cfg"
    ks.write_text("ostreecontainer --url=/run/install/repo/container --transport=oci\n")
    assert join_data.installer_release(repo, str(ks)) == "v2.8.6"
    ks.write_text("ostreecontainer --transport=registry --url=ghcr.io/gpillon/k4all-bootc:v2.8.7-amd64\n")
    assert join_data.installer_release(repo, str(ks)) == "v2.8.7"
    assert join_data.installer_release(str(tmp_path), "/nowhere") == ""


def test_another_release_is_named():
    join_data.check_release("2.8.6", "v2.8.6")
    with pytest.raises(ValueError, match="installs k4all v2.8.4, and the cluster has v2.8.6: "
                                         "start the machine from the ISO of v2.8.6"):
        join_data.check_release("v2.8.6", "v2.8.4")
    with pytest.raises(ValueError, match="cannot tell which release"):
        join_data.check_release("v2.8.6", "")


# --- the volume -------------------------------------------------------------------
def lsblk(name, kind="disk", size=60 * 10 ** 9, parent=None, mount=None):
    return {"name": name, "kname": name, "path": "/dev/" + name, "type": kind,
            "size": size, "pkname": parent, "rm": False, "ro": False,
            "mountpoint": mount, "parttype": None}


class Stopped(Exception):
    """In place of the message that stays for ever."""


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A machine with the disk sda, the ISO on sr0 and a volume on sdb."""
    monkeypatch.setattr(join_volume, "find_volumes", lambda: ["/dev/sdb"])
    monkeypatch.setattr(join_volume, "read_volume", lambda device: machine.data)
    monkeypatch.setattr(join_data, "installer_release", lambda: "v2.8.6")
    monkeypatch.setattr(storage_layout, "_block_inventory", lambda: machine.disks)
    machine.pvs = []
    monkeypatch.setattr(storage_layout, "lvm_pvs", lambda: machine.pvs)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(os.path, "realpath", lambda path: machine.links.get(path, path))
    monkeypatch.setattr(join_volume, "NET", str(tmp_path / "net"))
    (tmp_path / "net/ens18").mkdir(parents=True)
    (tmp_path / "net/ens18/address").write_text("52:54:00:12:34:56\n")

    def stop(reason):
        raise Stopped(reason)

    monkeypatch.setattr(join_volume, "stop", stop)

    def run(*more):
        join_volume.main(["--output", str(tmp_path / "node.ks"), "--default", "user default",
                          *more])
        return (tmp_path / "node.ks").read_text()

    machine.run = run
    machine.output = tmp_path / "node.ks"
    machine.data = volume()
    machine.data["join"].pop("expiresAt")
    machine.links = {"/dev/disk/by-id/ata-EXAMPLE_1234": "/dev/sda"}
    machine.disks = [lsblk("sda"), lsblk("sdb", size=10 ** 6),
                     lsblk("sr0", "rom", mount="/run/install/repo")]
    return machine


def test_without_a_volume_there_are_only_the_isos_own_lines(machine, monkeypatch, tmp_path):
    monkeypatch.setattr(join_volume, "find_volumes", lambda: [])
    assert machine.run("--layout", str(tmp_path / "part")) == "user default\n"
    assert not (tmp_path / "part").exists(), "storage_layout.py goes on as before"


def test_a_volume_answers_everything(machine, tmp_path):
    text = machine.run("--layout", str(tmp_path / "part"))
    lines = text.splitlines()
    assert lines[0] == "text --non-interactive"
    assert "user --name=core --groups=wheel --lock" in lines
    assert "user default" not in text and "--password" not in text
    assert 'sshkey --username=core "%s"' % volume()["user"]["sshKeys"][0] in lines
    assert "network --hostname=worker-7" in lines
    assert ("network --device=52:54:00:12:34:56 --activate --onboot=on --bootproto=static "
            "--ip=192.0.2.20 --netmask=255.255.255.0 --gateway=192.0.2.1 "
            "--nameserver=192.0.2.1") in lines
    assert "ignoredisk --only-use=sda" in lines
    assert "clearpart --all --initlabel --disklabel=gpt --drives=sda" in lines
    assert "%addon com_k4all_installer --role=worker --from-join-volume" in lines
    assert "%onerror --interpreter=/bin/bash" in lines
    assert (tmp_path / "part").read_text().startswith("#")
    assert stat.S_IMODE(machine.output.stat().st_mode) == 0o600


def test_a_password_hash_and_dhcp(machine):
    machine.data = volume("control")
    machine.data["join"].pop("expiresAt")
    text = machine.run()
    assert "--iscrypted --password=$6$examplesalt$" in text
    assert "network" not in text.split("%addon")[0], "the ISO's own line: DHCP"
    assert "--role=control" in text


@pytest.mark.parametrize("change,said", [
    (lambda m: m.disks.pop(0), "is not in this machine. Its disks: none"),
    (lambda m: m.data.update(disk="/dev/sdx") or m.disks.append(lsblk("zram0")),
     "/dev/sdx of the join volume is not in this machine. Its disks: /dev/sda (60 GB)"),
    (lambda m: m.links.update({m.data["disk"]: "/dev/sdb"}), "is the join volume itself"),
    (lambda m: m.disks.append(lsblk("sda1", "part", parent="sda", mount="/run/install/repo")),
     "in use by the installer (/run/install/repo)"),
    (lambda m: m.disks[0].update(size=10 ** 9), "is not usable"),
    (lambda m: m.data["network"].update(interface="ens99"), "network card ens99"),
    (lambda m: m.data.update(release="v2.8.7"), "the cluster has v2.8.7"),
    (lambda m: m.data["join"].pop("caCertHashes"), "no hash of the cluster's CA"),
], ids=["no disk", "another disk", "the volume", "the installer's stick", "small", "no card", "release",
        "no hash"])
def test_a_volume_that_does_not_fit_stops_before_anything(machine, change, said):
    change(machine)
    with pytest.raises(Stopped) as error:
        machine.run()
    assert said in str(error.value)
    assert machine.output.read_text() == "user default\n", "no layout, no join data"


# A join of 30 minutes, made just before the installation. The hardware clock of a
# PC that ran Windows has local time, and the installer reads it as UTC.
CLOCKS = pytest.mark.parametrize("ended", [
    datetime.timedelta(minutes=30), datetime.timedelta(hours=13, minutes=30),
    datetime.timedelta(days=30)], ids=["1 h ahead", "14 h ahead", "really over"])


# --- a machine that starts from the installer again -----------------------------------
MARK = "k4all-join-abcdef"          # the public half of the examples' token


@pytest.mark.parametrize("role", ["worker", "control"])
def test_the_same_volume_never_erases_its_own_node(machine, role):
    machine.data = volume(role)
    assert "--failed --mark=%s\n" % MARK in machine.run()
    machine.output.unlink()
    machine.disks.append(lsblk("sda3", "part", parent="sda"))
    machine.pvs = [("/dev/sda3", "rootvg", ["own", MARK]), ("/dev/sda4", "vg_data", [""])]
    with pytest.raises(Stopped) as stopped:
        machine.run()
    said = str(stopped.value)
    assert "installed with this join volume already, and its system is on /dev/sda3" in said
    assert "Take the join volume and the installer's medium out" in said
    assert "make a new join volume" in said and not any(s in said for s in SECRETS)
    assert machine.output.read_text() == "user default\n", "no kickstart of the volume"


def test_the_same_volume_stops_also_when_its_node_is_on_another_disk(machine):
    machine.disks += [lsblk("sdc"), lsblk("sdc3", "part", parent="sdc")]
    machine.pvs = [("/dev/sdc3", "rootvg", [MARK])]
    with pytest.raises(Stopped, match="its system is on /dev/sdc3"):
        machine.run()


@pytest.mark.parametrize("tags", [[""], ["k4all-join-ghijkl"]], ids=["no mark", "an older one"])
def test_a_new_volume_erases_an_old_node(machine, tags):
    machine.disks.append(lsblk("sda3", "part", parent="sda"))
    machine.pvs = [("/dev/sda3", "rootvg", tags)]
    assert "clearpart --all --initlabel --disklabel=gpt --drives=sda" in machine.run()


def test_what_cannot_be_read_has_no_mark(monkeypatch):
    def broken():
        raise subprocess.CalledProcessError(5, "pvs")
    monkeypatch.setattr(storage_layout, "lvm_pvs", broken)
    join_volume.check_first_use(volume()["join"], "join volume")


def test_two_old_systems_never_meet(machine):
    machine.disks += [lsblk("sdc"), lsblk("sdc3", "part", parent="sdc")]
    machine.pvs = [("/dev/sdc3", "rootvg", [""])]
    with pytest.raises(Stopped) as stopped:
        machine.run()
    assert "the disk /dev/sdc has an old system" in str(stopped.value)
    assert "installs on /dev/sda" in str(stopped.value)
    machine.pvs = [("/dev/sdc3", "vg_data", [""]), ("/dev/sda3", "rootvg", [""])]
    machine.disks.append(lsblk("sda3", "part", parent="sda"))
    assert "ignoredisk --only-use=sda,sdc" in machine.run(), "data on another disk is no system"


def test_the_marks_are_read_from_lvm(monkeypatch):
    monkeypatch.setattr(storage_layout, "_run_json", lambda command: {"report": [{"pv": [
        {"pv_name": "/dev/sda3", "vg_name": "rootvg", "vg_tags": "own," + MARK},
        {"pv_name": "/dev/sdb1", "vg_name": "", "vg_tags": ""}]}]})
    assert storage_layout.lvm_pvs() == [("/dev/sda3", "rootvg", ["own", MARK]),
                                        ("/dev/sdb1", "", [""])]


def ended_by_the_clock(ended):
    return (datetime.datetime.now(datetime.timezone.utc) - ended).strftime("%Y-%m-%dT%H:%M:%SZ")


def both_times(text, end):
    return "the join was open until %s, and the clock of this machine says %s" % (
        end, datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT")) in text


@CLOCKS
def test_the_clock_alone_never_stops_the_installer(machine, monkeypatch, ended):
    shown = []
    monkeypatch.setattr(join_volume, "show", shown.append)
    end = machine.data["join"]["expiresAt"] = ended_by_the_clock(ended)
    assert '"expiresAt": "%s"' % end in machine.run(), "the installation goes on"
    (warning,) = shown
    assert both_times(warning, end)
    assert not [secret for secret in SECRETS if secret in warning]


def test_a_join_that_is_open_gives_no_warning(machine, monkeypatch):
    monkeypatch.setattr(join_volume, "show", lambda text: pytest.fail(text))
    machine.data["join"]["expiresAt"] = ended_by_the_clock(-datetime.timedelta(minutes=30))
    assert "%addon" in machine.run()


def test_two_volumes_stop(machine, monkeypatch):
    monkeypatch.setattr(join_volume, "find_volumes", lambda: ["/dev/sdb", "/dev/sr1"])
    with pytest.raises(Stopped, match="more than one volume"):
        machine.run()


def test_a_surprise_stops_too(machine, monkeypatch):
    def broken(device):
        raise RuntimeError("abcdef.0123456789abcdef")
    monkeypatch.setattr(join_volume, "read_volume", broken)
    with pytest.raises(Stopped) as error:
        machine.run()
    assert "RuntimeError" in str(error.value) and SECRETS[0] not in str(error.value)


@pytest.mark.parametrize("name,content,said", [
    ("NODE.JSON", b"\xef\xbb\xbf{\"version\": 1}", None),
    ("other.txt", b"{}", "has no file node.json"),
    ("node.json", b'{"token": "abcdef.0123456789abcdef", ', "is not whole"),
    ("node.json", b" " * (join_volume.MAX_BYTES + 1), "is not whole"),
])
def test_the_file_on_the_volume(monkeypatch, name, content, said):
    ran = []

    def run(command, **_):
        ran.append(command[0])
        if command[0] == "mount":
            assert command[1:3] == ["-o", "ro"]
            Path(command[-1], name).write_bytes(content)

    monkeypatch.setattr(subprocess, "run", run)
    if said is None:
        assert join_volume.read_volume("/dev/sdb") == {"version": 1}
    else:
        with pytest.raises(ValueError) as error:
            join_volume.read_volume("/dev/sdb")
        assert said in str(error.value) and SECRETS[0] not in str(error.value)
    assert ran == ["mount", "umount"]


def test_a_stop_is_shown_on_every_console_and_never_ends(tmp_path, monkeypatch):
    (tmp_path / "active").write_text("tty0 ttyS0\n")
    monkeypatch.setattr(join_volume, "CONSOLES", str(tmp_path / "active"))
    shown = []
    real_open = open

    def fake_open(path, *args, **kwargs):
        if path in ("/dev/tty0", "/dev/ttyS0"):
            shown.append(path)
            return real_open(tmp_path / os.path.basename(path), "a", encoding="utf-8")
        return real_open(path, *args, **kwargs)

    def sleep(_):
        if len(shown) >= 4:
            raise Stopped

    monkeypatch.setattr("builtins.open", fake_open)
    monkeypatch.setattr(join_volume.time, "sleep", sleep)
    with pytest.raises(Stopped):
        join_volume.stop("the disk is not there")
    assert shown == ["/dev/tty0", "/dev/ttyS0"] * 2
    text = (tmp_path / "ttyS0").read_text()
    assert "THE INSTALLATION STOPPED" in text and "The disk is not there." in text
    assert "Nothing was written to any disk." in text and "Press ENTER" not in text


def test_a_later_error_is_shown_without_secrets(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(join_volume, "_consoles", lambda: [])
    log = tmp_path / "anaconda.log"
    log.write_text("INF fine\nERR storage: no space, abcdef.0123456789abcdef\n")
    ran = []
    monkeypatch.setattr(subprocess, "run", lambda command, **k: ran.append(command))
    join_volume.failed(str(log), MARK)
    assert ran == [["vgchange", "--deltag", MARK, "rootvg"]], "the volume may be used again"
    said = capsys.readouterr().out
    assert "ERR storage: no space, (hidden)" in said and "partly written" in said
    assert "INF" not in said


def test_the_reason_of_an_error_is_shown_and_not_the_traceback(tmp_path, monkeypatch, capsys):
    """As the installer wrote it when it could not fetch the image."""
    monkeypatch.setattr(join_volume, "_consoles", lambda: [])
    log = tmp_path / "anaconda.log"
    log.write_text("""11:53:20,101 ERR storage: something before
11:53:54,633 ERR ui.tui: The following error occurred while installing the payload.

The command 'ostree container image deploy' exited with the code 1:
error: Performing deployment: manifest unknown

11:53:54,649 DBG ui.tui: The installation has finished.
11:53:54,662 CRT exception: Traceback (most recent call last):

  File "handler.py", line 133, in _signal_callback
ValueError: no more
""")
    join_volume.failed(str(log))
    said = capsys.readouterr().out
    assert "exited with the code 1:" in said and "manifest unknown" in said
    assert "something before" not in said and "Traceback" not in said and "ValueError" not in said
    log.write_text("11:53:54,662 CRT exception: Traceback (most recent call last):\n  File \"x.py\"\nValueError: no disk\n")
    join_volume.failed(str(log))
    assert "ValueError: no disk" in capsys.readouterr().out


# --- in a kickstart, and to the node ------------------------------------------------
SECTION = {"version": 1, "release": "v2.8.6", "join": {
    key: value for key, value in volume()["join"].items() if key != "expiresAt"}}


def addon(*sections, volumes=(), pvs=(), monkeypatch):
    """K4AllData after (header, body) sections."""
    from com_k4all_installer.service.kickstart import K4AllData
    monkeypatch.setattr(join_volume, "find_volumes", lambda: list(volumes))
    monkeypatch.setattr(storage_layout, "lvm_pvs", lambda: list(pvs))
    monkeypatch.setattr(join_data, "installer_release", lambda: "v2.8.6")
    data = K4AllData()
    for header, body in sections:
        data.handle_header(shlex.split(header))
        for line in json.dumps(body, indent=1).splitlines(keepends=True):
            data.handle_line(line)
    data.finalize()
    return data


def test_a_kickstart_can_hold_the_join_data(monkeypatch):
    data = addon(("--role=worker", {"joinNode": SECTION}), monkeypatch=monkeypatch)
    assert data.join_node == SECTION["join"] and data.role == "worker"
    assert "joinNode" not in data.cluster_config
    assert SECRETS[0] not in str(data), "Anaconda keeps this text on the node"


@CLOCKS
def test_the_clock_alone_never_stops_a_kickstart(monkeypatch, caplog, ended):
    end = ended_by_the_clock(ended)
    section = dict(SECTION, join=dict(SECTION["join"], expiresAt=end))
    data = addon(("--role=worker", {"joinNode": section}), monkeypatch=monkeypatch)
    assert data.join_node == section["join"], "the first boot tries it"
    assert both_times(caplog.text, end)


def test_the_same_kickstart_never_erases_its_own_node(monkeypatch):
    from pykickstart.errors import KickstartParseError
    with pytest.raises(KickstartParseError, match="installed with this kickstart already"):
        addon(("--role=worker", {"joinNode": SECTION}), pvs=[("/dev/sda3", "rootvg", [MARK])],
              monkeypatch=monkeypatch)
    addon(("--role=worker", {"joinNode": SECTION}), pvs=[("/dev/sda3", "rootvg", ["k4all-join-x"])],
          monkeypatch=monkeypatch)


def test_a_section_without_join_data_is_as_before(monkeypatch):
    assert addon(("--role=worker", {}), volumes=["/dev/sdb"],
                 monkeypatch=monkeypatch).join_node is None


@pytest.mark.parametrize("change,said", [
    ({"name": "x"}, "in a kickstart this is network --hostname"),
    ({"disk": "/dev/sda"}, "in a kickstart this is ignoredisk"),
    ({"role": "worker"}, "in a kickstart this is --role"),
    ({"network": {}}, "in a kickstart this is network"),
    ({"user": {}}, "in a kickstart this is user"),
    ({"version": 3}, "format version 3"),
    ({"release": "v2.9.0"}, "the cluster has v2.9.0"),
    ({"join": dict(SECTION["join"], caCertHashes=[])}, "no hash of the cluster's CA"),
])
def test_what_a_kickstart_says_with_its_own_commands_is_refused(monkeypatch, change, said):
    from pykickstart.errors import KickstartParseError
    with pytest.raises(KickstartParseError) as error:
        addon(("--role=worker", {"joinNode": dict(SECTION, **change)}), monkeypatch=monkeypatch)
    assert said in str(error.value) and SECRETS[0] not in str(error.value)


@pytest.mark.parametrize("role", ["--role=bootstrap", ""])
def test_only_a_worker_or_a_control_plane_joins(monkeypatch, role):
    from pykickstart.errors import KickstartParseError
    with pytest.raises(KickstartParseError, match="for a worker or a control plane"):
        addon((role, {"joinNode": SECTION}), monkeypatch=monkeypatch)


VOLUME_HEADER = "--role=control --from-join-volume"
CONTROL = dict(SECTION, join=dict(SECTION["join"], certificateKey="c" * 64))


def test_the_volumes_section_counts_whole(monkeypatch):
    # The ISO's own section is first, for another role.
    data = addon(("--role=worker --virt", {"features": {"argocd": {"enabled": True}}}),
                 (VOLUME_HEADER, {"joinNode": CONTROL}), volumes=["/dev/sdb"],
                 monkeypatch=monkeypatch)
    assert data.role == "control" and data.join_node["certificateKey"] == "c" * 64
    assert not data.cluster_config["features"]["virt"]["enabled"]
    assert not data.cluster_config["features"]["argocd"]["enabled"]


@pytest.mark.parametrize("sections", [
    [("--role=worker", {"joinNode": SECTION})],
    [("--role=worker", {"joinNode": SECTION}), (VOLUME_HEADER, {"joinNode": CONTROL})],
], ids=["a kickstart of one's own", "the ISO's, with data"])
def test_a_volume_and_join_data_in_the_kickstart_stop(monkeypatch, sections):
    from pykickstart.errors import KickstartParseError
    with pytest.raises(KickstartParseError, match="keep one of them"):
        addon(*sections, volumes=["/dev/sdb"], monkeypatch=monkeypatch)


@pytest.fixture
def login(monkeypatch):
    """The kickstart's users, and what the task sets."""
    from com_k4all_installer.service import installation
    login = SimpleNamespace(users=[], set=[], ran=[], rc=0)

    def run(command, **_):
        login.ran.append(command)
        return SimpleNamespace(returncode=login.rc, stdout="", stderr="no such group")

    monkeypatch.setattr(installation.subprocess, "run", run)
    monkeypatch.setattr(installation, "USERS", SimpleNamespace(
        get_proxy=lambda: SimpleNamespace(Users=login.users)))
    monkeypatch.setattr(installation, "set_user_password",
                        lambda *args, root: login.set.append(args))
    return login


@pytest.mark.parametrize("users,wanted", [
    ([{"name": "core", "lock": True}], ("core", "", False, True)),
    ([], ("core", "", False, True)),
    ([{"name": "other", "password": "x"}], ("core", "", False, True)),
    ([{"name": "core", "password": "$6$a", "is_crypted": True}], ("core", "$6$a", True, False)),
    ([{"name": "core", "password": "$6$a", "is_crypted": True, "lock": True}],
     ("core", "$6$a", True, True)),
], ids=["locked", "no user command", "another user", "a hash", "a hash, locked"])
def test_a_node_with_join_data_never_keeps_the_images_password(tmp_path, login, users, wanted):
    login.users += users
    install(tmp_path, SECTION["join"])
    assert login.set == [wanted]


def test_without_join_data_the_login_is_as_before(tmp_path, login):
    login.users.append({"name": "core", "password": "core"})
    install(tmp_path, None)
    assert login.set == []


def install(tmp_path, join_node):
    from com_k4all_installer.constants import DEFAULT_CLUSTER_CONFIG
    from com_k4all_installer.service.installation import K4AllInstallationTask
    K4AllInstallationTask(
        sysroot=str(tmp_path), role="worker",
        cluster_config=copy.deepcopy(DEFAULT_CLUSTER_CONFIG),
        install_config={"storage": {"vg_data": {"enabled": "false"}}},
        join_node=join_node).run()
    return tmp_path / "etc/k4all/join.json"


def test_the_node_gets_the_join_data_for_root_only(tmp_path, login):
    path = install(tmp_path, SECTION["join"])
    assert json.loads(path.read_text()) == {
        "version": 1, "role": "worker", "join": SECTION["join"]}
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert SECRETS[0] not in (tmp_path / "etc/k4all-config.yaml").read_text()


@pytest.mark.parametrize("rc", [0, 5])
def test_the_system_gets_the_mark_of_its_join_data(tmp_path, login, caplog, rc):
    login.rc = rc
    assert install(tmp_path, SECTION["join"]).exists(), "a layout without rootvg installs too"
    assert login.ran == [["vgchange", "--addtag", MARK, "rootvg"]]
    assert ("has no mark of its join data" in caplog.text) == bool(rc)


def test_a_node_without_join_data_gets_no_file(tmp_path, login):
    assert not install(tmp_path, None).exists() and not login.ran


def test_the_service_gives_the_data_to_the_task_and_not_to_dbus(monkeypatch):
    from com_k4all_installer.service.k4all import K4All
    service = K4All()
    data = addon(("--role=worker", {"joinNode": SECTION}), monkeypatch=monkeypatch)
    service.process_kickstart(SimpleNamespace(
        addons=SimpleNamespace(com_k4all_installer=data)))
    (task,) = service.install_with_tasks()
    assert task._join_node == SECTION["join"]
    assert SECRETS[0] not in json.dumps(service.config)
