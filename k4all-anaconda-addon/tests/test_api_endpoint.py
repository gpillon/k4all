"""The installer's warning about an API endpoint on the node's name (#175).

The installer cannot check the name, which k4all gives the node at its first
boot. It warns, without blocking, where the endpoint will be the bootstrap
node's name; the first boot checks the name before kubeadm init.
"""

import copy
import logging
import shutil
import tempfile
from unittest.mock import MagicMock, patch

import pytest

from com_k4all_installer.api_endpoint import (
    API_ENDPOINT_HOSTNAME_WARNING, api_endpoint_warning, uses_node_name,
)


@pytest.mark.parametrize("api_hostname", ["true", "short", True, "TRUE"])
def test_the_node_name_as_endpoint_warns(api_hostname):
    assert uses_node_name("bootstrap", api_hostname)
    assert api_endpoint_warning("bootstrap", api_hostname) == API_ENDPOINT_HOSTNAME_WARNING


@pytest.mark.parametrize("role, api_hostname, ha, custom", [
    ("bootstrap", "false", "none", ""),
    ("bootstrap", False, "none", ""),
    # the join command gives the other nodes their endpoint
    ("control", "true", "none", ""),
    ("worker", "true", "none", ""),
    # setup-k8s-ph3.sh: the HA VIP and a custom endpoint come first
    ("bootstrap", "true", "kubevip", ""),
    ("bootstrap", "true", "keepalived", ""),
    ("bootstrap", "true", "none", "api.example.net"),
])
def test_no_warning_where_the_endpoint_is_not_the_node_name(role, api_hostname, ha, custom):
    assert not uses_node_name(role, api_hostname, ha, custom)
    assert api_endpoint_warning(role, api_hostname, ha, custom) == ""


def test_the_warning_says_what_the_name_is_and_where_it_must_resolve():
    text = API_ENDPOINT_HOSTNAME_WARNING
    assert "kube-bootstrap-<5 characters>, plus the network's DNS domain" in text
    assert "Every node must resolve that name through the network's DNS" in text
    assert "/etc/hosts" in text
    assert "the first boot stops before kubeadm init" in text


class TestKickstartInstall:
    """A kickstart install shows no spoke: the warning goes to the log."""

    def setup_method(self):
        self.sysroot = tempfile.mkdtemp(prefix="k4all-test-sysroot-")

    def teardown_method(self):
        shutil.rmtree(self.sysroot, ignore_errors=True)

    def _run(self, api_hostname, role="bootstrap"):
        from com_k4all_installer.constants import DEFAULT_CLUSTER_CONFIG, DEFAULT_INSTALL_CONFIG
        from com_k4all_installer.service.installation import K4AllInstallationTask
        config = copy.deepcopy(DEFAULT_CLUSTER_CONFIG)
        config["cluster"]["apiEndPointUseHostName"] = api_hostname
        task = K4AllInstallationTask(sysroot=self.sysroot, role=role,
                                     cluster_config=config,
                                     install_config=copy.deepcopy(DEFAULT_INSTALL_CONFIG))
        with patch("subprocess.run", return_value=MagicMock(returncode=1)):
            task.run()

    def test_the_log_warns_and_the_install_goes_on(self, caplog):
        with caplog.at_level(logging.WARNING):
            self._run(True)
        assert "K4All: " + API_ENDPOINT_HOSTNAME_WARNING in caplog.text

    def test_no_warning_with_the_ip(self, caplog):
        with caplog.at_level(logging.WARNING):
            self._run(False)
        assert "API endpoint" not in caplog.text


# --- the spokes ---------------------------------------------------------------
def module(role="bootstrap", api_hostname="true", ha="none", custom=""):
    m = MagicMock()
    m.Role = role
    m.CniType = "calico"
    m.HaType = ha
    m.ApiEndPointUseHostName = api_hostname
    m.CustomApiEndPoint = custom
    m.IngressTraefikEnabled = True
    m.IngressCiliumEnabled = False
    m.VirtEnabled = False
    m.ArgocdEnabled = False
    return m


def gui_spoke(role_idx, api_idx, ha_idx=0, custom=""):
    from com_k4all_installer.gui.spokes.k4all import K4AllSpoke
    spoke = K4AllSpoke()
    spoke._k4all_module = module()
    spoke._role_combo = MagicMock(**{"get_active.return_value": role_idx})
    spoke._ha_combo = MagicMock(**{"get_active.return_value": ha_idx})
    spoke._api_hostname_combo = MagicMock(**{"get_active.return_value": api_idx})
    spoke._custom_endpoint_entry = MagicMock(**{"get_text.return_value": custom})
    spoke.set_warning = MagicMock()
    spoke.clear_info = MagicMock()
    return spoke


def test_the_gui_spoke_warns_while_the_node_name_is_chosen():
    spoke = gui_spoke(role_idx=1, api_idx=1)        # bootstrap, FQDN
    spoke._update_api_endpoint_warning()
    spoke.set_warning.assert_called_once_with(API_ENDPOINT_HOSTNAME_WARNING)
    spoke._api_hostname_combo.get_active.return_value = 0   # the IP again
    spoke._update_api_endpoint_warning()
    spoke.clear_info.assert_called_once_with()
    spoke = gui_spoke(role_idx=1, api_idx=2, custom="api.example.net")
    spoke._update_api_endpoint_warning()
    spoke.set_warning.assert_not_called()


def test_the_gui_status_says_the_name_must_resolve():
    from com_k4all_installer.api_endpoint import API_ENDPOINT_HOSTNAME_STATUS
    spoke = gui_spoke(role_idx=1, api_idx=1)
    assert spoke.status.endswith(" | " + API_ENDPOINT_HOSTNAME_STATUS)
    spoke._k4all_module.ApiEndPointUseHostName = "false"
    assert API_ENDPOINT_HOSTNAME_STATUS not in spoke.status


def test_the_tui_spoke_warns_and_its_status_says_so():
    from com_k4all_installer.api_endpoint import API_ENDPOINT_HOSTNAME_STATUS
    from com_k4all_installer.tui.spokes.k4all import K4AllSpoke
    spoke = K4AllSpoke()
    spoke._k4all_module = module()
    assert spoke.status.endswith(", " + API_ENDPOINT_HOSTNAME_STATUS)
    spoke.window = MagicMock()
    spoke._role, spoke._api_hostname = "bootstrap", "short"
    with patch("com_k4all_installer.tui.spokes.k4all.TextWidget") as text:
        spoke.refresh()
    text.assert_called_once_with("Warning: " + API_ENDPOINT_HOSTNAME_WARNING)
    spoke._api_hostname = "false"
    with patch("com_k4all_installer.tui.spokes.k4all.TextWidget") as text:
        spoke.refresh()
    text.assert_not_called()
