"""k4all-join-config: kubeadm's configuration from a join code or from the
installer's join data. Nothing of the data is run (docs/join-volume.md)."""

import base64
import datetime
import json
import os
import subprocess
import sys

import pytest

from conftest import REPO

BOOTC = os.path.join(REPO, "bootc")
TOOL = os.path.join(BOOTC, "overlay", "usr", "local", "bin", "k4all-join-config")
FIXTURES = os.path.join(REPO, "k4all-anaconda-addon", "tests", "fixtures", "join-volume")
TOKEN = "abcdef.0123456789abcdef"
HASH = "sha256:" + "a" * 64
KEY = "c" * 64
WORKER = "kubeadm join 192.0.2.10:6443 --token %s --discovery-token-ca-cert-hash %s" % (TOKEN, HASH)
CONTROL = WORKER + " --control-plane --certificate-key " + KEY


def config(control=False):
    made = {"apiVersion": "kubeadm.k8s.io/v1beta4", "kind": "JoinConfiguration",
            "discovery": {"bootstrapToken": {"apiServerEndpoint": "192.0.2.10:6443",
                                             "token": TOKEN, "caCertHashes": [HASH]}},
            # kubeadm waits five minutes for a token that is over.
            "timeouts": {"discovery": "30s"}}
    if control:
        made["controlPlane"] = {"certificateKey": KEY}
    return made


def run(tmp_path, text="", *more):
    output = tmp_path / "out" / "join.yaml"
    proc = subprocess.run([sys.executable, TOOL, str(output), *more], input=text,
                          capture_output=True, text=True, check=False)
    assert TOKEN not in proc.stdout + proc.stderr and KEY not in proc.stdout + proc.stderr
    return proc, output


def code(command):
    return base64.b64encode(command.encode()).decode()


@pytest.mark.parametrize("command,control", [
    (WORKER + " ", False),
    (WORKER.replace(" --", " \\\n    --") + "\n", False),
    (WORKER.replace(" --", " \\\r\n    --") + "\r\n", False),
    ("sudo kubeadm join --token=%s --discovery-token-ca-cert-hash=%s 192.0.2.10:6443"
     % (TOKEN, HASH.upper()), False),
    ("kubeadm join 192.0.2.10:6443 --discovery-token %s --tls-bootstrap-token %s "
     "--discovery-token-ca-cert-hash %s" % (TOKEN, TOKEN, HASH), False),
    (CONTROL, True),
], ids=["print-join-command", "over lines", "CRLF", "flag=value", "the token's other names",
        "control"])
def test_the_code_of_generate_join_is_read(tmp_path, command, control):
    proc, output = run(tmp_path, code(command))
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "192.0.2.10:6443\n"
    assert json.loads(output.read_text()) == config(control)
    assert output.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("command,said", [
    ("x; " + WORKER, "not the code of a kubeadm join"),
    ("kubeadm init --config x", "not the code of a kubeadm join"),
    (WORKER + "; touch /tmp/x", "an option|more than one address|hash"),
    (WORKER + " && reboot", "more than one address"),
    (WORKER + "\nreboot", "more than one address"),
    (WORKER.replace("192.0.2.10", "$(reboot)"), "HOST:PORT"),
    (WORKER.replace("192.0.2.10:6443", ""), "HOST:PORT"),
    (WORKER.replace(TOKEN, "abcdef"), "token is missing or not valid"),
    (WORKER.replace("--discovery-token-ca-cert-hash " + HASH, ""), "hash of the cluster's CA is missing"),
    (WORKER.replace("--discovery-token-ca-cert-hash " + HASH,
                    "--discovery-token-unsafe-skip-ca-verification"), "an option that k4all does not use"),
    (WORKER.replace("a" * 64, "a" * 63), "hash of the cluster's CA is not valid"),
    (WORKER + " --config /tmp/x", "an option that k4all does not use: --config"),
    (WORKER + " --token abcdef.aaaaaaaaaaaaaaaa", "two values for --token"),
    (CONTROL.replace(KEY, "c"), "certificate key"),
    (WORKER + " --certificate-key " + KEY, "a worker's join has no certificate key"),
])
def test_another_command_is_refused_and_not_run(tmp_path, command, said):
    proc, output = run(tmp_path, code(command))
    assert proc.returncode == 1 and not output.exists()
    assert [word for word in said.split("|") if word in proc.stderr], proc.stderr
    assert "nothing was done" in proc.stderr


def test_what_is_no_base64_is_refused(tmp_path):
    assert "not a whole join code" in run(tmp_path, "kubeadm join")[0].stderr


def data(name="worker", **fields):
    """The node's file, from what the operator writes on a volume."""
    with open(os.path.join(FIXTURES, name + ".json"), encoding="utf-8") as fh:
        volume = json.load(fh)
    return {"version": 1, "role": volume["role"], "join": dict(volume["join"], **fields)}


@pytest.mark.parametrize("name", ["worker", "control"])
def test_the_installers_file_is_read(tmp_path, name):
    path = tmp_path / "join.json"
    path.write_text(json.dumps(data(name)))
    proc, output = run(tmp_path, "", "--file", str(path))
    assert proc.returncode == 0, proc.stderr
    assert json.loads(output.read_text()) == config(name == "control")


@pytest.mark.parametrize("made,rc,said", [
    (data(expiresAt="soon"), 1, "expiresAt is not a time"),
    (data(caCertHashes=[]), 1, "hash of the cluster's CA is missing"),
    (data(command="reboot"), 1, "does not know"),
    (dict(data(), version=2), 1, "another format"),
    (dict(data(), role="bootstrap"), 1, "does not know"),
    ([], 1, "another format"),
], ids=["no time", "no hash", "a field", "version", "role", "a list"])
def test_a_file_that_is_not_right_is_refused(tmp_path, made, rc, said):
    path = tmp_path / "join.json"
    path.write_text(json.dumps(made))
    proc, output = run(tmp_path, "", "--file", str(path))
    assert proc.returncode == rc and said in proc.stderr and not output.exists()


@pytest.mark.parametrize("ended", [
    datetime.timedelta(minutes=30), datetime.timedelta(hours=13, minutes=30),
    datetime.timedelta(days=30)], ids=["1 h ahead", "14 h ahead", "really over"])
def test_the_clock_of_the_node_stops_no_join(tmp_path, ended):
    """The API server decides whether the token is good."""
    end = (datetime.datetime.now(datetime.timezone.utc) - ended).strftime("%Y-%m-%dT%H:%M:%SZ")
    path = tmp_path / "join.json"
    path.write_text(json.dumps(data(expiresAt=end)))
    proc, output = run(tmp_path, "", "--file", str(path))
    assert proc.returncode == 0, proc.stderr
    assert json.loads(output.read_text()) == config()
    assert "open until %s, and the clock of this node says " % end in proc.stderr


def read(*parts):
    with open(os.path.join(BOOTC, *parts), encoding="utf-8") as fh:
        return fh.read()


def test_the_unit_runs_only_with_join_data_after_the_first_boots():
    unit = read("systemd", "k4all-join.service")
    assert "\nConditionPathExists=/etc/k4all/join.json\n" in unit
    assert "\nConditionPathExists=/opt/k4all/setup-ph3.done\n" in unit
    assert "\nExecStart=/usr/local/bin/k4all-join.sh\n" in unit
    assert "\n    systemctl enable k4all-join.service && \\\n" in read("Containerfile")


def test_nothing_of_k4all_1_is_left_of_the_automatic_join():
    for folder, _, names in os.walk(os.path.join(BOOTC, "overlay")):
        for name in names:
            with open(os.path.join(folder, name), "rb") as fh:
                text = fh.read()
            if name == "k4all-role-dispatcher.sh":
                # It takes the link of the old unit away from a node that is upgraded.
                old = b"/etc/systemd/system/multi-user.target.wants/fck8s-auto-join.service"
                assert text.count(old) == 1
                text = text.replace(old, b"")
            assert b"autoJoin" not in text and b"fck8s-auto-join" not in text, name
    assert not os.path.exists(os.path.join(BOOTC, "systemd", "fck8s-auto-join.service"))
