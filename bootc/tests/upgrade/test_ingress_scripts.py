"""k4all-migrate-config.sh on a fake root.

The script runs for real, with the yq the image ships (mikefarah v4). The
tests are skipped where no such yq is found: set K4ALL_TEST_YQ to its path,
or put it first in PATH (GitHub's runners have it).

The same script ships from the v2.2.4 bridge on. What it does with Traefik
depends on the image's release manifest (Traefik from v2.4.0), so the tests
write that manifest themselves instead of reading the repository's.
"""

import os
import re
import shutil
import stat
import subprocess

import pytest
import yaml

from conftest import REPO, ku

BIN = os.path.join(REPO, "bootc", "overlay", "usr", "local", "bin")
MIGRATE = os.path.join(BIN, "k4all-migrate-config.sh")


def _mikefarah_yq():
    for candidate in (os.environ.get("K4ALL_TEST_YQ"), shutil.which("yq")):
        if not candidate:
            continue
        try:
            out = subprocess.run([candidate, "--version"], capture_output=True,
                                 text=True, timeout=10, check=False).stdout
        except OSError:
            continue
        if "mikefarah" in out and re.search(r"version v?4\.", out):
            return candidate
    return None


YQ = _mikefarah_yq()
pytestmark = pytest.mark.skipif(
    YQ is None, reason="needs mikefarah yq v4 (K4ALL_TEST_YQ or PATH)")


def _exe(path, body):
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def _bin_dir(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    link = bin_dir / "yq"
    if not link.exists():
        link.symlink_to(YQ)
    return bin_dir


def _run(script, root, bin_dir, extra_env=None):
    env = dict(os.environ, PATH="%s:%s" % (bin_dir, os.environ["PATH"]),
               K4ALL_ROOT=str(root))
    env.update(extra_env or {})
    return subprocess.run(["bash", script], env=env, capture_output=True,
                          text=True, check=False)


def _release_manifest(traefik="Managed"):
    """An image's manifest, with traefik Managed, Removed or absent. Absent
    is a release before v2.4.0, which runs ingress-nginx; from v2.4.0
    ingress-nginx is Removed (v2.4.0) or gone (v2.6.0)."""
    components = {"ingress-nginx": {"type": "helm", "version": "4.14.3"}}
    if traefik is not None:
        components["ingress-nginx"]["management"] = "Removed"
        components["traefik"] = {"type": "helm", "version": "42.4.0",
                                 "management": traefik}
    return yaml.safe_dump({
        "apiVersion": "k4all.magesgate.com/v1alpha1", "kind": "ReleaseManifest",
        "metadata": {"name": "k4all"}, "spec": {"components": components}})


# --- k4all-migrate-config.sh ------------------------------------------------
# /etc/k4all-config.yaml as a v2.3.0 install leaves it, with a user's comments.
V230_CONFIG = """\
apiVersion: k4all.magesgate.com/v1alpha1
kind: ClusterConfig
metadata:
  name: k4all-cluster-config
spec:
  networking:
    cni:
      type: calico
  # Ingress settings, edited by hand
  ingress:
    # the LoadBalancer IP of the ingress controller
    nginx:
      dedicatedIP: "198.51.100.201" # from the lab range
      isDefault: false
    cilium:
      dedicatedIP: ""
  proxy:
    httpProxy: ""
    httpsProxy: ""
    noProxy: ""
  componentOverrides: {}
"""


@pytest.fixture
def migrate(tmp_path):
    root = tmp_path / "root"
    (root / "etc").mkdir(parents=True)
    (root / "usr/local/bin").mkdir(parents=True)
    (root / "usr/local/share").mkdir(parents=True)
    shutil.copy(os.path.join(BIN, "k4all-utils"), root / "usr/local/bin")
    bin_dir = _bin_dir(tmp_path)
    config = root / "etc/k4all-config.yaml"
    backup = root / "etc/k4all-config.yaml.ingress-nginx.migrated"

    def run(text=None, traefik="Managed"):
        if text is not None:
            config.write_text(text)
        (root / "usr/local/share/k4all-release.yaml").write_text(
            _release_manifest(traefik))
        proc = _run(MIGRATE, root, bin_dir)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return proc

    return run, config, backup


def test_nginx_settings_move_to_the_traefik_key(migrate):
    run, config, backup = migrate
    proc = run(V230_CONFIG)

    assert "Moved spec.ingress.nginx to spec.ingress.traefik" in proc.stdout
    text = config.read_text()
    doc = yaml.safe_load(text)
    assert doc["spec"]["ingress"] == {
        "traefik": {"dedicatedIP": "198.51.100.201", "isDefault": False},
        "cilium": {"dedicatedIP": ""}}
    # same place, comments kept
    assert list(doc["spec"]) == ["networking", "ingress", "proxy",
                                 "componentOverrides"]
    assert list(doc["spec"]["ingress"]) == ["traefik", "cilium"]
    for comment in ("# Ingress settings, edited by hand",
                    "# the LoadBalancer IP of the ingress controller",
                    "# from the lab range"):
        assert comment in text
    assert "nginx" not in text
    assert backup.read_text() == V230_CONFIG


def test_migration_runs_once(migrate):
    run, config, backup = migrate
    run(V230_CONFIG)
    first = config.read_text()

    proc = run()
    assert config.read_text() == first
    assert backup.read_text() == V230_CONFIG
    assert "spec.ingress.nginx" not in proc.stdout


@pytest.mark.parametrize("nginx, traefik", [
    ("    nginx:\n      dedicatedIP: \"\"\n",
     {"dedicatedIP": "", "isDefault": True}),
    ("    nginx:\n      isDefault: true\n",
     {"dedicatedIP": "", "isDefault": True}),
    ("    nginx: {}\n", {"dedicatedIP": "", "isDefault": True}),
    ("    nginx:\n", {"dedicatedIP": "", "isDefault": True}),
    ("    nginx:\n      dedicatedIP: 10.0.0.9\n      isDefault: false\n",
     {"dedicatedIP": "10.0.0.9", "isDefault": False}),
])
def test_left_out_fields_take_the_crd_defaults(migrate, nginx, traefik):
    run, config, _ = migrate
    run("apiVersion: k4all.magesgate.com/v1alpha1\nkind: ClusterConfig\n"
        "spec:\n  ingress:\n" + nginx)
    assert yaml.safe_load(config.read_text())["spec"]["ingress"] == {
        "traefik": traefik}


@pytest.mark.parametrize("ingress", [
    {"nginx": {"dedicatedIP": "198.51.100.201", "isDefault": False}},
    {"nginx": {"dedicatedIP": "198.51.100.201", "isDefault": True},
     "cilium": {"dedicatedIP": "198.51.100.202"}},
    {"nginx": {"dedicatedIP": "198.51.100.201"}},
    {"nginx": {"isDefault": False}}, {"nginx": {}}, {"nginx": None},
    # What traefik has stays as it is: no field of it comes from the old key.
    {"nginx": {"dedicatedIP": "198.51.100.201"}, "traefik": {"isDefault": False}},
    {"nginx": {"dedicatedIP": "198.51.100.201"}, "traefik": {}},
    {"traefik": {"dedicatedIP": "198.51.100.202", "isDefault": True}},
])
def test_the_upgrade_does_the_same_in_the_cluster(migrate, make_host, ingress):
    """k4all-upgrade moves the settings in the ClusterConfig of the cluster
    before the CRD without ingress.nginx comes (test_ingress_settings.py)."""
    run, config, _ = migrate
    doc = {"apiVersion": "k4all.magesgate.com/v1alpha1", "kind": "ClusterConfig",
           "metadata": {"name": "k4all-cluster-config"},
           "spec": {"ingress": ingress}}
    host = make_host()
    host.k4all_config = doc
    ku.Upgrader(host, ku.load_config(host)).move_ingress_settings(
        ku.ADMIN_KUBECONFIG,
        {"spec": {"components": {"k4all-operator": {"version": "v0.10.0"}}}})
    run(yaml.safe_dump(doc))
    assert host.k4all_config["spec"]["ingress"] == \
        yaml.safe_load(config.read_text())["spec"]["ingress"]


def test_the_image_of_this_release_still_reads_the_old_key(migrate):
    """The ClusterConfig has no ingress.nginx from k4all v2.9.0, but a backup
    of an old release brings a file that has it."""
    run, config, _ = migrate
    with open(os.path.join(REPO, "bootc", "overlay", "usr", "local", "share",
                           "k4all-release.yaml"), encoding="utf-8") as fh:
        traefik = yaml.safe_load(fh)["spec"]["components"]["traefik"]
    run(V230_CONFIG, traefik=traefik.get("management", "Managed"))
    assert yaml.safe_load(config.read_text())["spec"]["ingress"]["traefik"] == {
        "dedicatedIP": "198.51.100.201", "isDefault": False}


def test_an_existing_traefik_key_wins(migrate):
    run, config, backup = migrate
    text = V230_CONFIG.replace(
        "    cilium:\n",
        "    traefik:\n      dedicatedIP: \"198.51.100.202\"\n"
        "      isDefault: true\n    cilium:\n")
    proc = run(text)

    assert "spec.ingress.traefik already set" in proc.stdout
    ingress = yaml.safe_load(config.read_text())["spec"]["ingress"]
    assert ingress == {"traefik": {"dedicatedIP": "198.51.100.202", "isDefault": True},
                       "cilium": {"dedicatedIP": ""}}
    assert backup.read_text() == text


@pytest.mark.parametrize("traefik", ["Removed", None])
def test_nothing_moves_while_the_image_runs_no_traefik(migrate, traefik):
    run, config, backup = migrate
    run(V230_CONFIG, traefik=traefik)
    assert config.read_text() == V230_CONFIG
    assert not backup.exists()


def test_a_config_without_nginx_is_left_alone(migrate):
    run, config, backup = migrate
    text = V230_CONFIG.replace("    nginx:\n", "    traefik:\n")
    run(text)
    assert config.read_text() == text
    assert not backup.exists()


def test_the_default_config_of_this_release_is_left_alone(migrate):
    # The installer's default config and the image's manifest agree: the
    # nginx key while ingress-nginx runs, the traefik key from v2.4.0.
    run, config, backup = migrate
    with open(os.path.join(REPO, "bootc", "overlay", "etc",
                           "k4all-config.yaml.default"), encoding="utf-8") as fh:
        default = fh.read()
    with open(os.path.join(REPO, "bootc", "overlay", "usr", "local", "share",
                           "k4all-release.yaml"), encoding="utf-8") as fh:
        components = yaml.safe_load(fh)["spec"]["components"]
    traefik = components.get("traefik")
    run(default, traefik=None if traefik is None else
        traefik.get("management", "Managed"))
    assert config.read_text() == default
    assert not backup.exists()


def test_a_legacy_json_config_gets_none_of_the_new_install_defaults(migrate, tmp_path):
    # A pre-operator node's /etc/k4all-config.json becomes the YAML config
    # on top of the image's default. The settings a new v2.7.0 install gets
    # (maxPods, the metadata service, rook) are not that cluster's: absent,
    # k4all owns none of them (spec §3), and nothing changes on it.
    run, config, _ = migrate
    root = config.parent.parent
    (root / "usr/local/share/k4all-config.yaml.default").write_text(
        open(os.path.join(REPO, "bootc", "overlay", "etc", "k4all-config.yaml.default"),
             encoding="utf-8").read())
    (root / "etc/k4all-config.json").write_text(
        '{"features": {"virt": {"enabled": "true"}}, "networking": {"cni": {"type": "cilium"}}}')

    run()

    spec = yaml.safe_load(config.read_text())["spec"]
    assert spec["features"]["virt"] == {"enabled": True, "emulation": "auto"}
    assert spec["networking"]["cni"]["type"] == "cilium"
    assert "nodes" not in spec
    assert "rook" not in spec["features"]


@pytest.mark.parametrize("traefik,key", [(None, "nginx"), ("Managed", "traefik")])
def test_a_missing_ingress_section_is_the_one_of_the_image(migrate, traefik, key):
    # The bridge's script on an ingress-nginx image (v2.2.4, v2.3.0) adds
    # spec.ingress.nginx; on a Traefik image, spec.ingress.traefik.
    run, config, _ = migrate
    proc = run(V230_CONFIG.replace(V230_CONFIG[V230_CONFIG.index("  # Ingress"):
                                              V230_CONFIG.index("  proxy:")], ""),
               traefik=traefik)
    ingress = yaml.safe_load(config.read_text())["spec"]["ingress"]
    assert ingress == {key: {"isDefault": True, "dedicatedIP": ""},
                       "cilium": {"dedicatedIP": ""}}
    assert "spec.ingress.%s" % key in proc.stdout
