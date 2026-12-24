# =============================================================================
# A kickstart sets at install the ClusterConfig fields k4all-operator v0.7.4
# adds (k4all v2.7.6): features.cloister (hosted Kubernetes clusters),
# features.galleria (Galleria's plugin in Headlamp) and
# networking.loadBalancer.announceFromControlPlane (MetalLB on clusters of
# control planes only), checked as the CRD checks them. A kickstart that sets
# none of them gives the ClusterConfig it gave before.
# =============================================================================

import json
import os
import shutil
import tempfile
from unittest.mock import MagicMock, patch

import pytest
from pykickstart.errors import KickstartParseError

try:
    import yaml
except ImportError:
    yaml = None


BODY = {
    "features": {
        "cloister": {"enabled": True},
        "galleria": {"enabled": True},
    },
    "networking": {"loadBalancer": {"announceFromControlPlane": True}},
}


def finalize(body, role="bootstrap"):
    from com_k4all_installer.service.kickstart import K4AllData
    data = K4AllData()
    data.handle_header([f"--role={role}"])
    if body is not None:
        data.handle_line(json.dumps(body) + "\n")
    data.finalize()
    return data


def test_the_new_fields_are_accepted_and_written():
    cfg = finalize(BODY).cluster_config
    assert cfg["features"]["cloister"] == {"enabled": True}
    assert cfg["features"]["galleria"] == {"enabled": True}
    assert cfg["networking"]["loadBalancer"] == {"announceFromControlPlane": True}


def test_a_kickstart_without_them_writes_none():
    cfg = finalize(None).cluster_config
    assert "cloister" not in cfg["features"]
    assert "galleria" not in cfg["features"]
    assert "loadBalancer" not in cfg.get("networking", {})


@pytest.mark.parametrize("body", [
    {"features": {"cloister": {"enabled": False}}},
    {"features": {"cloister": {}}},
    {"features": {"galleria": {"enabled": False}}},
    {"networking": {"loadBalancer": {"announceFromControlPlane": False}}},
    {"networking": {"loadBalancer": {}}},
])
def test_valid_settings_are_accepted(body):
    finalize(body)


@pytest.mark.parametrize("body, message", [
    ({"features": {"cloister": {"enabled": "yes"}}},
     "features.cloister.enabled must be a boolean"),
    ({"features": {"galleria": {"enabled": 1}}},
     "features.galleria.enabled must be a boolean"),
    ({"features": {"cloister": {"enabled": True, "engine": "kamaji"}}},
     "Unknown ClusterConfig field(s) below features.cloister: engine"),
    ({"networking": {"loadBalancer": {"announceFromControlPlane": "auto"}}},
     "networking.loadBalancer.announceFromControlPlane must be a boolean"),
    ({"networking": {"loadBalancer": {"pool": "192.168.1.0/24"}}},
     "Unknown ClusterConfig field(s) below networking.loadBalancer: pool"),
])
def test_a_setting_the_crd_refuses_is_refused_at_install(body, message):
    with pytest.raises(KickstartParseError) as err:
        finalize(body)
    assert message in str(err.value)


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
def test_the_new_fields_land_in_the_clusterconfig(writer):
    # The booleans stay booleans, with or without PyYAML in the installer.
    data = finalize(BODY)
    if writer == "fallback":
        with patch("com_k4all_installer.service.installation.yaml", None):
            text = _written_spec(data)
    else:
        text = _written_spec(data)
    spec = yaml.safe_load(text)["spec"]
    assert spec == data.cluster_config
    assert spec["features"]["cloister"] == {"enabled": True}
    assert spec["features"]["galleria"] == {"enabled": True}
    assert spec["networking"]["loadBalancer"] == {"announceFromControlPlane": True}


def test_the_kickstart_text_carries_them_back():
    from com_k4all_installer.service.kickstart import K4AllData
    data = finalize(BODY)
    text = str(data)
    body = text[text.index("\n", text.index("%addon")) + 1:text.index("%end")]
    again = K4AllData()
    again.handle_header(["--role=bootstrap"])
    again.handle_line(body)
    again.finalize()
    assert again.cluster_config == data.cluster_config
