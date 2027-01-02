"""The login message of a control plane: k4all-login-info (#130, #54).

The script runs for real in bash against a fake root, with a fake kubectl
that answers from a directory of Secrets and an Ingress.
"""

import os
import re
import stat
import subprocess
import textwrap
import time

import pytest

from conftest import REPO

BOOTC = os.path.join(REPO, "bootc")
BIN = os.path.join(BOOTC, "overlay", "usr", "local", "bin")
SCRIPT = os.path.join(BIN, "k4all-login-info")
PH3 = os.path.join(BIN, "overrides", "bootstrap-control", "setup-k8s-ph3.sh")

BEGIN = "#### K4ALL HELPER ####"
END = "#### END K4ALL HELPER ####"
CALL = ("if [ -x /usr/local/bin/k4all-login-info ]; then "
        "/usr/local/bin/k4all-login-info; fi")

# The block setup-k8s-ph3.sh wrote up to v2.7.1, as a node has it.
OLD_BLOCK = textwrap.dedent("""\
    #### K4ALL HELPER ####
    #### pls, DO NOT REMOVE "K4ALL HELPER" tags, or you could mess up updates :) ###

    HOST_IP=$(hostname -I | awk '{print $1}')
    echo ""
    echo "Welcome! Connect to the dashboard using those addresses: "
    if [ -f /etc/login_data ]; then
        cat /etc/login_data
    fi
    echo " - Nodeport Fallback Route: http://$HOST_IP:32323"
    echo ""
    echo "Using this token"
    echo "$(kubectl get secret headlamp-admin-token -n headlamp -o jsonpath={".data.token"} | base64 -d)"
    echo ""
    #### END K4ALL HELPER ####
    """)

ADVERTISE = textwrap.dedent("""\
    #### K4ALL ADVERTISE CHECK ####
    #### pls, DO NOT REMOVE "K4ALL HELPER" tags, or you could mess up updates :) ###
    sh /var/opt/k4all/bin/check-advertise-address.sh
    #### END K4ALL ADVERTISE CHECK ####
    """)

FAKE_KUBECTL = textwrap.dedent("""\
    #!/bin/bash
    # Fake kubectl: get secret NAME answers from $FAKE_SECRETS/NAME, get
    # ingress from the files host (the annotation) and hosts (the rules).
    echo "$*" >> "$FAKE_SECRETS/../kubectl.log"
    if [ -f "$FAKE_SECRETS/../api-silent" ]; then
      exec sleep 25
    fi
    if [ -f "$FAKE_SECRETS/../api-away" ]; then
      echo "Unable to connect to the server" >&2
      exit 1
    fi
    if [[ "$*" == *"get ingress headlamp --ignore-not-found"* ]]; then
      if [ -f "$FAKE_SECRETS/../hosts" ]; then
        cat "$FAKE_SECRETS/../host" "$FAKE_SECRETS/../hosts"
      fi
      exit 0
    fi
    set -- $*
    while [ $# -gt 0 ]; do
      if [ "$1" = secret ]; then name=$2; break; fi
      shift
    done
    if [ -n "$name" ] && [ -f "$FAKE_SECRETS/$name" ]; then
      printf '%s' "$(base64 -w0 < "$FAKE_SECRETS/$name")"
      exit 0
    fi
    echo "Error from server (NotFound): secrets \\"$name\\" not found" >&2
    exit 1
    """)


def read(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as fh:
        return fh.read()


def block(text):
    """The K4ALL HELPER block of a .bash_profile, tags included."""
    start = text.index(BEGIN + "\n")
    return text[start:text.index(END, start) + len(END)]


@pytest.fixture
def node(tmp_path):
    root = tmp_path / "root"
    (root / "root").mkdir(parents=True)
    (root / "etc").mkdir()
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    kubectl = bin_dir / "kubectl"
    kubectl.write_text(FAKE_KUBECTL)
    kubectl.chmod(kubectl.stat().st_mode | stat.S_IEXEC)

    class Node:
        profile = root / "root" / ".bash_profile"
        login_data = root / "etc" / "login_data"

        @staticmethod
        def tool(script):
            (bin_dir / "k4all-upgrade").write_text("#!/bin/bash\n%s\n" % script)
            (bin_dir / "k4all-upgrade").chmod(0o755)

        @staticmethod
        def secret(name, token):
            (secrets / name).write_text(token)

        @staticmethod
        def ingress(host, *hosts):
            (tmp_path / "host").write_text(host + "\n")
            (tmp_path / "hosts").write_text("".join(h + "\n" for h in hosts))

        @staticmethod
        def api_away():
            (tmp_path / "api-away").touch()

        @staticmethod
        def api_silent():
            (tmp_path / "api-silent").touch()

        @staticmethod
        def run(*args):
            env = dict(os.environ, K4ALL_ROOT=str(root), FAKE_SECRETS=str(secrets),
                       PATH="%s:%s" % (bin_dir, os.environ["PATH"]))
            proc = subprocess.run(["bash", SCRIPT, *args], env=env,
                                  capture_output=True, text=True, check=False)
            assert proc.returncode == 0, proc.stdout + proc.stderr
            return proc

    return Node


# --- the message ------------------------------------------------------------
def test_a_2x_cluster_shows_the_operators_token(node):
    node.ingress("dashboard.example.test", "dashboard.example.test")
    node.secret("headlamp-admin-token", "token-of-2x")
    node.secret("admin-user", "token-of-1x")
    out = node.run().stdout
    assert " - https://dashboard.example.test" in out
    assert re.search(r"Nodeport Fallback Route: http://\S*:32323", out)
    assert "Using this token\ntoken-of-2x\n" in out
    assert "token-of-1x" not in out


def test_a_cluster_restored_from_1x_shows_admin_user(node):
    node.secret("admin-user", "token-of-1x")
    out = node.run().stdout
    assert "Using this token\ntoken-of-1x\n" in out


def test_without_a_token_it_says_how_to_get_one(node):
    out = node.run().stdout
    assert "Using this token" not in out
    assert "kubectl -n headlamp create token headlamp-admin" in out
    assert "NotFound" not in out, "kubectl's errors stay out of the login"


def test_the_api_server_cannot_hold_up_the_login(node):
    node.run()
    log = (node.profile.parent.parent.parent / "kubectl.log").read_text()
    assert all("--request-timeout=5s" in line for line in log.splitlines())


# --- the dashboard's names ----------------------------------------------------
DOMAIN, NIP, FQDN = ("dashboard.apps.example.com", "dashboard.192.0.2.10.nip.io",
                     "dashboard.kube-bootstrap-6hcib.example.lan")
# What update-routes.sh of an image up to v2.8.5 left.
OLD_LOGIN_DATA = (" - FQDN Route: https://%s/\n - nip.io Route: https://%s/\n" % (FQDN, NIP))


def names(proc):
    text = proc.stdout.split("using those addresses: \n", 1)[1]
    return text.split(" - Nodeport Fallback Route", 1)[0]


def lines(*hosts):
    return "".join(" - https://%s/\n" % h for h in hosts)


def test_the_names_are_those_of_the_ingress_the_domain_first(node):
    node.login_data.write_text(OLD_LOGIN_DATA)
    node.ingress(DOMAIN, FQDN, NIP, DOMAIN, NIP)
    assert names(node.run()) == lines(DOMAIN, FQDN, NIP)
    # The domain is taken back: the next login has it, with no timer.
    node.ingress(NIP, FQDN, NIP)
    assert names(node.run()) == lines(NIP, FQDN)


def test_an_operator_before_v090_has_the_names_the_node_wrote(node):
    node.ingress("", NIP, FQDN)
    assert names(node.run()) == lines(NIP, FQDN)


def test_the_last_names_stay_while_the_api_is_away(node):
    node.secret("headlamp-admin-token", "token-of-2x")
    node.login_data.write_text(OLD_LOGIN_DATA)
    node.api_away()
    assert names(node.run()) == OLD_LOGIN_DATA


def test_a_login_keeps_its_names_for_when_the_api_is_away(node):
    node.ingress(DOMAIN, NIP, DOMAIN)
    node.run()
    node.api_away()
    log = node.profile.parent.parent.parent / "kubectl.log"
    log.unlink()
    proc = node.run()
    assert names(proc) == lines(DOMAIN, NIP)
    assert "Using this token" not in proc.stdout and proc.stderr == ""
    assert len(log.read_text().splitlines()) == 1, "one wait for an API server that is away"


def test_a_silent_api_server_does_not_hold_up_the_login(node):
    """kubectl v1.32 against a port that takes the connection and says nothing:
    25 s with --request-timeout=5s, five looks for the kinds."""
    node.login_data.write_text(OLD_LOGIN_DATA)
    node.api_silent()
    began = time.monotonic()
    proc = node.run()
    assert time.monotonic() - began < 15
    assert names(proc) == OLD_LOGIN_DATA and proc.stderr == ""


def test_a_new_cluster_says_that_the_names_come(node):
    assert names(node.run()) == (
        " - No name yet: the operator writes them when it installs Headlamp\n")
    assert not node.login_data.exists()


def test_a_first_login_with_the_api_away_has_no_names(node):
    node.api_away()
    proc = node.run()
    assert names(proc) == "" and proc.stderr == ""


# --- the K4ALL HELPER block -------------------------------------------------
def profile_with(helper):
    return ("# .bash_profile\n\n" + ADVERTISE + "\n" + helper +
            "\n# kubectl shell completion\nsource <(kubectl completion bash)\n")


def test_the_old_block_is_rewritten_once_and_stays(node):
    node.profile.write_text(profile_with(OLD_BLOCK))
    node.profile.chmod(0o600)
    proc = node.run("--update-profile")
    assert "now calls k4all-login-info" in proc.stdout
    text = node.profile.read_text()
    assert block(text) == "\n".join(
        [BEGIN, '#### pls, DO NOT REMOVE "K4ALL HELPER" tags, or you could '
         'mess up updates :) ###', CALL, END])
    assert text == profile_with(block(text) + "\n"), "nothing else changes"
    assert stat.S_IMODE(node.profile.stat().st_mode) == 0o600
    before = node.profile.stat()
    proc = node.run("--update-profile")
    assert proc.stdout == "" and proc.stderr == ""
    after = node.profile.stat()
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns), \
        "not written again"


def test_a_new_control_plane_gets_the_same_block_from_ph3(node):
    script = read(PH3)
    start = script.index("\n" + BEGIN + "\n") + 1
    ph3_block = script[start:script.index(END, start) + len(END)]
    node.profile.write_text(profile_with(ph3_block + "\n"))
    before = node.profile.stat()
    assert node.run("--update-profile").stdout == ""
    assert node.profile.stat().st_mtime_ns == before.st_mtime_ns
    assert CALL in ph3_block
    assert "kubectl get secret" not in ph3_block


@pytest.mark.parametrize("text", [
    "# no helper here\n",
    "# .bash_profile\n" + BEGIN + "\necho half a block\n",
])
def test_a_profile_without_a_whole_block_is_left_alone(node, text):
    node.profile.write_text(text)
    before = node.profile.stat()
    node.run("--update-profile")
    assert node.profile.read_text() == text
    assert node.profile.stat().st_mtime_ns == before.st_mtime_ns


def test_no_profile_no_change(node):
    node.run("--update-profile")
    assert not node.profile.exists()


def test_the_block_runs_the_script_where_it_is_installed(tmp_path):
    profile = tmp_path / "profile"
    profile.write_text("\n".join([BEGIN, CALL, END, "echo after"]) + "\n")
    proc = subprocess.run(["bash", "-c", 'source "$1"', "bash", str(profile)],
                          capture_output=True, text=True, check=False)
    if not os.path.exists("/usr/local/bin/k4all-login-info"):
        assert proc.returncode == 0 and proc.stdout == "after\n" and proc.stderr == "", \
            "after a rollback to an image without the script: quiet"


# --- where it runs ----------------------------------------------------------
def test_the_unit_rewrites_the_block_at_every_boot_after_a_restore():
    unit = read(BOOTC, "systemd", "k4all-login-info.service")
    assert re.search(r"^After=.*\bfck8s-restore\.service\b", unit, re.M), \
        "a restore brings back the .bash_profile of the backup"
    assert re.search(r"^After=.*\bfck8s-k8s-setup-ph3\.service\b", unit, re.M)
    assert ("ExecStart=/usr/local/bin/k4all-login-info --update-profile "
            "/root/.bash_profile") in unit
    assert "WantedBy=multi-user.target" in unit
    assert "systemctl enable k4all-login-info.service" in read(BOOTC, "Containerfile")
    assert os.access(SCRIPT, os.X_OK)


# --- a control plane that is older than its kubelet ---------------------------------------
@pytest.mark.parametrize("control_plane, kubelet, warns", [
    ("1.35.12", "1.36.8", True), ("1.36.6", "1.36.10", True), ("1.36.8", "1.36.8", False),
    ("1.36.9", "1.36.8", False),        # kubeadm is through, the reboot comes
    ("", "1.36.8", False), ("1.35.12", "", False)])
def test_the_login_warns_of_a_control_plane_that_is_older_than_the_kubelet(
        node, tmp_path, control_plane, kubelet, warns):
    program = tmp_path / "bin" / "kubelet"
    program.write_text("#!/bin/bash\necho 'Kubernetes v%s'\n" % kubelet)
    program.chmod(0o755)
    manifests = tmp_path / "root" / "etc" / "kubernetes" / "manifests"
    manifests.mkdir(parents=True)
    if control_plane:
        for name in ("kube-apiserver", "kube-controller-manager", "kube-scheduler"):
            (manifests / (name + ".yaml")).write_text(
                "spec:\n  containers:\n  - name: %s\n    image: registry.k8s.io/%s:v%s\n"
                % (name, name, control_plane))
    out = node.run().stdout
    assert ("WARNING: the control plane of this node runs Kubernetes %s, older than its kubelet (%s)."
            % (control_plane, kubelet) in out) is warns
    assert ("sudo k4all-upgrade status" in out) is warns and "Welcome!" in out


# --- how the node gets its updates ----------------------------------------------
def test_the_login_says_how_updates_start_and_what_is_new(node):
    lines = "Updates:   started by a person\nNew:       v2.8.9 is there."
    node.tool('[ "$*" = "status --updates" ] && echo "%s"' % lines)
    assert node.run().stdout.endswith("\n\n%s\n\n" % lines)


@pytest.mark.parametrize("script", ["exit 2", "exec sleep 25"])
def test_a_tool_that_does_not_answer_does_not_hold_up_the_login(node, script):
    node.tool("echo 'Updates:   started by a person'\n" + script)
    started = time.monotonic()
    assert node.run().stdout.endswith("\n\nUpdates:   started by a person\n\n")
    assert time.monotonic() - started < 12
