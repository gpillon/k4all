# SPDX-License-Identifier: GPL-3.0-or-later
"""deploy-operator.sh, the first boot's last step: a config with keepalived
never gets to the ClusterConfig's create, a step that fails says why at the
login prompt, and a cluster that came back from a backup keeps its settings and
its release (#562).

The script runs for real below a temporary root (the Node of
test_no_keepalived.py), with a kubectl that refuses what a test tells it to.
"""

import os
import re

import pytest

from conftest import REPO
from test_no_keepalived import GUIDE, Node, config
from test_restore_scripts import BIN, BOOTC, YQ, fake, read

DEPLOY = os.path.join(BIN, "deploy-operator.sh")
REFUSED = ('The ClusterConfig "k4all" is invalid: spec.cluster.ha.type: '
           'Unsupported value: "other": supported values: "none", "kubevip"')

pytestmark = pytest.mark.skipif(
    YQ is None, reason="needs mikefarah yq v4 (K4ALL_TEST_YQ or PATH)")


@pytest.fixture
def node(tmp_path):
    node = Node(tmp_path)
    (node.root / "etc/k4all-config.yaml").write_text(config("kubevip"))
    (node.root / "etc/k4all-release.yaml").write_text(
        "spec:\n  components:\n    k4all-operator:\n"
        "      version: v0.8.0\n      source: https://example.com/install.yaml\n")
    (node.root / "usr/local/share").mkdir()
    (node.root / "usr/local/share/k4all-operator-install.yaml").write_text("kind: List\n")
    fake(node.bin, "curl", "exit 22")       # no network: the manifest of the image
    fake(node.bin, "sleep", "exit 0")
    kubectl(node)
    return node


def kubectl(node, refuse="nothing", ready=True):
    """An API server that refuses the file named ``refuse``."""
    fake(node.bin, "kubectl", """\
        echo "kubectl $*" >> "%s"
        case "$*" in
            *readyz*) exit %d ;;
            *%s*) echo '%s' >&2; exit 1 ;;
        esac
        echo applied
        """ % (node.calls, 0 if ready else 1, refuse, REFUSED))


def applied(node):
    return [os.path.basename(c.split()[-1]) for c in node.ran()
            if c.startswith("kubectl apply")]


def done(node):
    return (node.root / "opt/k4all/operator-deployed.done").exists()


def test_a_good_config_is_applied_and_says_nothing(node):
    proc = node.run(DEPLOY)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert applied(node) == ["k4all-operator-install.yaml", "k4all-config.yaml",
                             "k4all-release.yaml"]
    assert done(node) and node.stopped() is None


def test_keepalived_stops_before_anything_is_applied(node):
    # Phase 3 refuses it too, but runs once: the file may change after it.
    (node.root / "etc/k4all-config.yaml").write_text(config("keepalived"))
    proc = node.run(DEPLOY)
    assert proc.returncode == 1
    said = node.stopped()
    assert "/etc/k4all-config.yaml has ha.type keepalived" in said and GUIDE in said
    assert "systemctl restart fck8s-operator-deploy" in said
    assert not [c for c in node.ran() if c.startswith("kubectl")]
    assert not done(node)


@pytest.mark.parametrize("name", ["k4all-operator-install.yaml", "k4all-config.yaml",
                                  "k4all-release.yaml"])
def test_what_the_api_server_refuses_is_said_at_the_login_prompt(node, name):
    kubectl(node, refuse=name)
    proc = node.run(DEPLOY)
    assert proc.returncode == 1
    assert REFUSED in proc.stderr, "the journal has it too"
    said = node.stopped()
    assert "the cluster did not accept" in said and name in said and REFUSED in said
    assert "systemctl restart fck8s-operator-deploy" in said
    assert applied(node)[-1] == name and not done(node)

    kubectl(node)
    assert node.run(DEPLOY).returncode == 0
    assert done(node) and node.stopped() is None, "the message goes once it works"


def test_an_api_server_that_does_not_answer_is_said_too(node):
    kubectl(node, ready=False)
    assert node.run(DEPLOY).returncode == 1
    assert "the API server is not ready after 300s" in node.stopped()


def test_a_timeout_of_the_unit_is_said_too(node):
    # systemd sends SIGTERM to the script and to what it runs.
    fake(node.bin, "curl", 'kill -TERM "$PPID"; exit 0')
    assert "TimeoutStartSec=600" in unit("fck8s-operator-deploy")
    assert node.run(DEPLOY).returncode == 1
    assert "stopped before it was done" in node.stopped()
    assert not done(node)


def test_a_command_that_fails_is_named(node):
    (node.root / "etc/k4all-release.yaml").write_text("spec: [\n")
    assert node.run(DEPLOY).returncode != 0
    assert "this command failed:" in node.stopped()


# --- a cluster that came back from a backup (#562) ---------------------------------
NEW_CLUSTER = ["k4all-operator-install.yaml", "k4all-config.yaml", "k4all-release.yaml"]
CRD = "customresourcedefinition.apiextensions.k8s.io/releasemanifests.k4all.magesgate.com"


def cluster(node, release=None, backup="unknown", image="v2.8.0", crd=True, broken="nothing"):
    """The API server of a cluster whose ReleaseManifest is of ``release`` (None:
    it has none), on a node with the release ``image`` that was restored from a
    backup of ``backup`` (None: a new installation)."""
    if backup:
        (node.root / "opt/k4all/restored-from-version").write_text(backup + "\n")
    path = node.root / "etc/k4all-release.yaml"
    path.write_text("spec:\n  osImage:\n    imageTag: %s\n%s" % (
        image, path.read_text().split("spec:\n", 1)[1]))
    fake(node.bin, "kubectl", """\
        echo "kubectl $*" >> "%s"
        case "$*" in
            *"%s"*) echo "the server is gone" >&2; exit 1 ;;
            "get crd releasemanifests.k4all.magesgate.com "*) echo "%s" ;;
            "get releasemanifest k4all "*) printf '%%s' "%s" ;;
            get*) ;;
            *) echo applied ;;
        esac
        """ % (node.calls, broken, CRD if crd else "",
               "" if release is None else "k4all " + release))
    tool(node, 0)


def tool(node, rc):
    fake(node.root / "usr/local/bin", "k4all-upgrade",
         'echo "k4all-upgrade $*" >> "%s"; exit %d' % (node.calls, rc))


def synced(node):
    return [c for c in node.ran() if c.startswith("k4all-upgrade")]


# The version in the backup says nothing: 2.x backups mostly have "unknown", and
# a cluster that was moved from 1.x can still have the old one.
@pytest.mark.parametrize("backup", ["unknown", "2.8.0", "1.8.0"])
@pytest.mark.parametrize("release,image", [
    ("v2.8.2", "v2.8.0"),           # a cluster patch
    ("v2.8.0", "v2.8.0"),
    ("v2.8.10", "v2.8.9"), ("v2.8.0", "v2.8.0-rc.2"), ("v2.8.0-rc.10", "v2.8.0-rc.9")])
def test_a_restored_cluster_keeps_its_settings_and_its_release(node, release, image, backup):
    cluster(node, release, backup, image)
    before = (node.root / "etc/k4all-config.yaml").read_text()
    proc = node.run(DEPLOY)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert applied(node) == [] and synced(node) == []
    assert done(node) and node.stopped() is None
    assert "k4all-config.yaml is not applied" in proc.stdout
    assert "It keeps its release: %s (this node: %s)" % (release, image) in proc.stdout
    assert "WARNING" not in proc.stdout
    assert (node.root / "etc/k4all-config.yaml").read_text() == before


@pytest.mark.parametrize("release,image", [
    ("v2.7.8", "v2.8.0"), ("v2.8.9", "v2.8.10"), ("v2.8.0-rc.2", "v2.8.0"),
    ("v2.8.0-rc.9", "v2.8.0-rc.10")])
def test_an_older_restored_cluster_goes_forward_and_keeps_its_settings(node, release, image):
    cluster(node, release, image=image)
    proc = node.run(DEPLOY)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    # The CRDs come with the operator, before the objects of the new release.
    changes = [c for c in node.ran() if c.startswith(("kubectl apply", "k4all-upgrade"))]
    # The settings that the new CRDs do not have move before them.
    assert len(changes) == 3 and changes[1].endswith("k4all-operator-install.yaml")
    assert changes[0] == "k4all-upgrade sync-manifest --settings-only"
    assert changes[2] == "k4all-upgrade sync-manifest --no-wait"
    assert "goes forward: %s -> %s" % (release, image) in proc.stdout
    assert done(node) and node.stopped() is None


def test_the_new_crds_wait_for_the_settings_that_they_drop(node):
    """The CRD of k4all v2.9.0 has no spec.ingress.nginx (k4all-operator#267)."""
    cluster(node, "v2.8.5", image="v2.9.0")
    tool(node, 2)
    assert node.run(DEPLOY).returncode == 1
    assert "spec.ingress.nginx of its ClusterConfig did not move" in node.stopped()
    assert applied(node) == [] and not done(node)
    assert synced(node) == ["k4all-upgrade sync-manifest --settings-only"]


@pytest.mark.parametrize("address", ["198.51.100.40", ""])
def test_a_cluster_from_before_traefik_gets_its_dedicated_ip_in_the_log(node, address):
    """Its CRD has no spec.ingress.traefik: a copy there would be dropped."""
    cluster(node, "v2.3.1", image="v2.9.0")
    path = node.bin / "kubectl"
    path.write_text(path.read_text().replace('case "$*" in', """case "$*" in
            "get clusterconfigs "*dedicatedIP*) printf '%%s' "%s" ;;""" % address, 1))
    proc = node.run(DEPLOY)
    assert proc.returncode == 0 and done(node), proc.stdout + proc.stderr
    assert synced(node) == ["k4all-upgrade sync-manifest --no-wait"]
    assert ("WARNING: the ingress controller of this cluster had the dedicated IP "
            "198.51.100.40." in proc.stdout) is bool(address)


def test_a_restored_cluster_that_does_not_go_forward_says_so_and_tries_again(node):
    cluster(node, "v2.7.8")
    tool(node, 2)
    assert node.run(DEPLOY).returncode == 1
    said = node.stopped()
    assert "The cluster is restored, but the last step after it failed" in said
    assert "did not go forward from v2.7.8 to v2.8.0" in said
    assert "nothing is installed" not in said and not done(node)
    tool(node, 0)
    assert node.run(DEPLOY).returncode == 0
    assert done(node) and node.stopped() is None


@pytest.mark.parametrize("release,image", [("latest", "v2.8.0"), ("v2.8.2", "main-abc"),
                                           ("", "v2.8.0")])
def test_a_release_that_cannot_be_compared_stays_and_the_log_says_so(node, release, image):
    cluster(node, release, image=image)
    proc = node.run(DEPLOY)
    assert proc.returncode == 0 and done(node), proc.stdout + proc.stderr
    assert applied(node) == [] and synced(node) == []
    assert "cannot be compared" in proc.stdout and "sync-manifest" in proc.stdout


@pytest.mark.parametrize("backup", ["1.8.0", "1.x"])
@pytest.mark.parametrize("crd", [False, True])
def test_a_restored_cluster_without_a_release_manifest_gets_all_of_it(node, crd, backup):
    # k4all 1.x had none.
    cluster(node, None, backup, crd=crd)
    proc = node.run(DEPLOY)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert applied(node) == NEW_CLUSTER and synced(node) == [] and done(node)
    assert "Cluster restored from a k4all %s backup" % backup in proc.stdout


@pytest.mark.parametrize("backup,there,said", [("1.8.2", True, True), ("1.x", True, True),
                                               ("1.8.2", False, False), ("unknown", True, False)])
def test_the_log_says_that_the_ingress_nginx_of_1x_is_in_the_way_of_traefik(
        node, backup, there, said):
    # k4all does not uninstall it: the Ingresses of the cluster are served by it (#581).
    cluster(node, None, backup)
    fake(node.bin, "helm", """\
        echo "helm $*" >> "%s"
        [ "$*" = "status ingress-nginx -n ingress-nginx" ] && exit %d
        exit 1
        """ % (node.calls, 0 if there else 1))
    proc = node.run(DEPLOY)
    assert proc.returncode == 0 and done(node), proc.stdout + proc.stderr
    assert ("WARNING: the ingress-nginx of k4all 1.x" in proc.stdout) is said
    assert ("helm -n ingress-nginx uninstall ingress-nginx" in proc.stdout) is said
    assert ("no Ingress answers" in proc.stdout) is said
    assert not [c for c in node.ran() if c.startswith("helm") and "uninstall" in c]
    assert node.stopped() is None, "the first boot is not stopped by it"


def test_a_new_installation_that_was_interrupted_is_not_a_restore(node):
    # Its ReleaseManifest is there, and what came before it may be only in part.
    cluster(node, "v2.8.0", backup=None)
    assert node.run(DEPLOY).returncode == 0
    assert applied(node) == NEW_CLUSTER and done(node)
    assert not [c for c in node.ran() if c.startswith("kubectl get rel")]


@pytest.mark.parametrize("broken", ["crd", "releasemanifest"])
def test_a_cluster_that_does_not_answer_is_not_a_cluster_without_a_release(node, broken):
    cluster(node, "v2.8.2", broken="get %s " % broken)
    proc = node.run(DEPLOY)
    assert proc.returncode == 1 and "the server is gone" in proc.stderr
    assert applied(node) == [] and not done(node)
    assert "The cluster is restored, but" in node.stopped()
    cluster(node, "v2.8.2")
    assert node.run(DEPLOY).returncode == 0
    assert applied(node) == [] and done(node) and node.stopped() is None


@pytest.mark.parametrize("release", ["v2.8.2", "v2.8.0", "v2.7.8", None])
def test_after_a_restore_the_disk_layout_and_the_network_are_handled_as_before(node, release):
    """setup-lvm.sh renamed the thin pool of a kept vg_data, and pods run on the
    bridge that the first node was lent."""
    cluster(node, release)
    (node.root / "opt/k4all/thin-pool-renamed-from").write_text("old-pool\n")
    (node.root / "var/lib/k4all").mkdir()
    (node.root / "var/lib/k4all/crio-bridge-lent").touch()
    fake(node.bin, "systemctl", 'echo "systemctl $*" >> "%s"' % node.calls)
    proc = node.run(DEPLOY)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (node.root / "opt/k4all/thin-pool-renamed-from.done").exists()
    assert [c for c in node.ran() if c.startswith("kubectl get cm -A")]
    assert "systemctl start --no-block k4all-crio-bridge-handover.service" in node.ran()


# --- every path to the create passes the restore and phase 3 first ----------------
def unit(name):
    return read(BOOTC, "systemd", name + ".service").splitlines()


@pytest.mark.parametrize("later,earlier", [
    ("fck8s-operator-deploy", "fck8s-node-ready-and-schedulable"),
    ("fck8s-node-ready-and-schedulable", "fck8s-k8s-setup-init"),
    ("fck8s-k8s-setup-init", "fck8s-k8s-setup-ph3"),
    ("fck8s-k8s-setup-ph3", "fck8s-restore"),
])
def test_the_step_needs_the_ones_that_refuse_keepalived(later, earlier):
    for key in ("Requires", "After"):
        assert [line for line in unit(later) if line.startswith(key + "=")
                and earlier + ".service" in line.split("=", 1)[1].split()], key


def test_the_1x_config_is_yaml_before_phase_3_reads_it():
    assert "Before=fck8s-k8s-setup-ph3.service" in unit("fck8s-migrate")
    assert "After=fck8s-restore.service" in unit("fck8s-migrate")


def test_only_the_unit_of_the_bootstrap_node_runs_the_script():
    dispatcher = read(BIN, "k4all-role-dispatcher.sh")
    enabled = "systemctl enable fck8s-operator-deploy.service"
    cases = dict(re.findall(r"^    (bootstrap|control|worker)\)\n(.*?);;",
                            dispatcher, re.M | re.S))
    # A worker has no unit of its own, so it can be missing here.
    assert {"bootstrap", "control"} <= set(cases)
    assert [role for role, lines in cases.items() if enabled in lines] == ["bootstrap"]
    runs = set()
    for top in ("overlay", "systemd"):
        for root, dirs, files in os.walk(os.path.join(REPO, "bootc", top)):
            # the other tests import the upgrade tool, and Python caches it
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for name in files:
                with open(os.path.join(root, name), encoding="utf-8",
                          errors="replace") as fh:
                    if any("deploy-operator.sh" in line.split("#", 1)[0] for line in fh):
                        runs.add(name)
    # the upgrade tool only names it, in a docstring
    assert runs - {"k4all-upgrade"} == {"fck8s-operator-deploy.service"}
