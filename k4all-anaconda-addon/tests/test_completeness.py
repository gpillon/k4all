"""What the K4All page still needs, and who hears of it (#530)."""

import shlex
from types import SimpleNamespace

import pytest

from com_k4all_installer import completeness


def _module(options, body=""):
    """The settings as both pages read them, from a kickstart's line."""
    from com_k4all_installer.service.k4all import K4All
    from com_k4all_installer.service.kickstart import K4AllData
    data = K4AllData()
    data.handle_header(shlex.split(options))
    if body:
        data.handle_line(body)
    data.finalize()
    service = K4All.__new__(K4All)
    service._config = data.cluster_config
    return SimpleNamespace(
        Role=data.role, HaType=service.ha_type,
        CniType=service.cni_type, VirtEnabled=False, ArgocdEnabled=False,
        ApiEndPointUseHostName="false", CustomApiEndPoint="",
        ApiControlEndpoint=service.api_control_endpoint,
        ApiControlEndpointSubnetSize=service.api_control_endpoint_subnet_size,
        IngressTraefikEnabled=service.ingress_traefik_enabled,
        IngressCiliumEnabled=service.ingress_cilium_enabled,
        IngressTraefikDedicatedIP=service.ingress_traefik_dedicated_ip,
        IngressCiliumDedicatedIP=service.ingress_cilium_dedicated_ip)


@pytest.fixture
def consoles(tmp_path, monkeypatch):
    """A machine with a screen and a serial console, nobody at it."""
    (tmp_path / "active").write_text("ttyS0 tty0\n")
    for name in ("tty0", "ttyS0"):
        (tmp_path / name).write_text("")
    monkeypatch.setattr(completeness, "ACTIVE_CONSOLES", str(tmp_path / "active"))
    monkeypatch.setattr(completeness, "CONSOLE_DIR", str(tmp_path))
    monkeypatch.setattr(completeness, "_reported", set())
    monkeypatch.setattr(completeness, "flags", SimpleNamespace(automatedInstall=True, ksprompt=False))
    return tmp_path


@pytest.fixture(params=["gui", "tui"])
def page(request):
    from com_k4all_installer.gui.spokes.k4all import K4AllSpoke as Graphical
    from com_k4all_installer.tui.spokes.k4all import K4AllSpoke as Text
    cls = {"gui": Graphical, "tui": Text}[request.param]
    spoke = cls.__new__(cls)

    def with_settings(options, body=""):
        spoke._k4all_module = _module(options, body)
        return spoke
    return with_settings


@pytest.mark.parametrize("options", [
    "--role=bootstrap",
    "--role=worker",
    "--role=bootstrap --ha=kubevip --api-control-endpoint=192.0.2.10",
    "--role=control --ha=kubevip --api-control-endpoint=192.0.2.10",
    # A kickstart written for an older k4all still has the size.
    "--role=bootstrap --ha=kubevip --api-control-endpoint=192.0.2.10 --api-control-endpoint-subnet=24",
    "--role=bootstrap --cni=cilium --no-ingress-traefik --ingress-cilium-ip=192.0.2.11",
])
def test_a_complete_page_says_nothing(page, consoles, caplog, options):
    assert page(options).completed is True
    assert caplog.records == []
    assert (consoles / "ttyS0").read_text() == ""


@pytest.mark.parametrize("options, option", [
    ("--cni=calico", "--role=bootstrap"),
    ("--role=bootstrap --ha=kubevip", "--api-control-endpoint=<address>"),
    ("--role=control --ha=kubevip", "--api-control-endpoint=<address>"),
    ("--role=bootstrap --no-ingress-traefik", "--ingress-cilium-ip=<address>"),
    ("--role=bootstrap --cni=cilium --ingress-traefik-ip=192.0.2.11 --ingress-cilium-ip=192.0.2.11",
     "--ingress-traefik-ip=<address>"),
])
def test_with_nobody_there_the_missing_option_is_named_once(page, consoles, caplog, options, option):
    spoke = page(options)
    assert spoke.completed is False
    assert spoke.completed is False
    # "anaconda...": only these loggers write in Anaconda's log.
    (record,) = [r for r in caplog.records if r.levelname == "ERROR"]
    assert record.name.startswith("anaconda.") and option in record.getMessage()
    assert (consoles / "ttyS0").read_text().strip() == record.getMessage()
    # Anaconda is on the last console, and prints the page's title there.
    assert (consoles / "tty0").read_text() == ""
    if "tui" in type(spoke).__module__:
        assert spoke.title.startswith("K4All Kubernetes: ") and spoke.title.count(option) == 1


def test_a_person_at_the_installer_gets_no_message(page, consoles, monkeypatch, caplog):
    monkeypatch.setattr(completeness, "flags", SimpleNamespace(automatedInstall=False, ksprompt=True))
    spoke = page("--cni=calico")
    assert spoke.completed is False
    assert caplog.records == [] and "--role" not in str(getattr(spoke, "title", ""))
    assert (consoles / "ttyS0").read_text() == ""


def test_the_console_where_anaconda_runs_is_left_alone(page, consoles):
    (consoles / "active").write_text("tty0 ttyS0\n")
    assert page("--role=bootstrap --ha=kubevip").completed is False
    assert (consoles / "ttyS0").read_text() == ""


def test_a_console_that_cannot_be_written_stops_nothing(page, consoles, caplog):
    (consoles / "ttyS0").unlink()
    (consoles / "ttyS0").mkdir()
    assert page("--role=bootstrap --ha=kubevip").completed is False
    assert "--api-control-endpoint" in caplog.text and "cannot write to the console ttyS0" in caplog.text


def test_no_page_without_the_service_is_complete():
    from com_k4all_installer.tui.spokes.k4all import K4AllSpoke
    spoke = K4AllSpoke.__new__(K4AllSpoke)
    spoke._k4all_module = None
    assert spoke.completed is False


def test_the_status_line_has_the_address_without_a_size(page):
    status = page("--role=control --ha=kubevip --api-control-endpoint=192.0.2.10").status
    assert "192.0.2.10" in status and "192.0.2.10/" not in status and "required" not in status
