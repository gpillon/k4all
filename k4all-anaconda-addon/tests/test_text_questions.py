"""The text page asks for the values that a person has to type (#531)."""

import pytest

from pyanaconda.ui.tui.tuiobject import Dialog

FIELDS = {
    "_change_api_control_ep": ("_api_control_ep", "192.0.2.10", "192.0.2", ""),
    "_change_custom_endpoint": ("_custom_endpoint", "api.example.com", "api example", ""),
    "_change_pod_network": ("_pod_network", "10.200.0.0/16", "10.200.0.0", "10.100.0.1/18"),
    "_change_service_network": ("_service_network", "10.97.0.0/16", "10.97.0.0/40", "10.96.0.0/16"),
    "_change_cilium_devices": ("_cilium_devices", "eth1,bond0", "eth1,bond/0", ""),
    "_change_ingress_traefik_ip": ("_ingress_traefik_ip", "192.0.2.11", "traefik", ""),
    "_change_ingress_cilium_ip": ("_ingress_cilium_ip", "192.0.2.12", "192.0.2.300", ""),
}


@pytest.fixture
def spoke():
    from com_k4all_installer.tui.spokes.k4all import K4AllSpoke
    for seen in (Dialog.answers, Dialog.refusals, Dialog.titles):
        seen.clear()
    return K4AllSpoke.__new__(K4AllSpoke)


@pytest.mark.parametrize("change", sorted(FIELDS))
def test_a_field_takes_a_value_and_refuses_a_wrong_one(spoke, change):
    field, value, wrong, empty = FIELDS[change]
    Dialog.answers += [wrong, f" {value} "]
    getattr(spoke, change)(None)
    assert getattr(spoke, field) == value
    assert len(Dialog.refusals) == 1 and wrong in Dialog.refusals[0]
    Dialog.answers.append("")
    getattr(spoke, change)(None)
    assert getattr(spoke, field) == empty
    assert not empty or empty in Dialog.titles[-1]


@pytest.mark.parametrize("value, right", [
    ("k8s", True), ("API.example.com", False), ("api..example.com", False), ("api-.example.com", False),
    ("192.0.2.10", True), ("192.0.2.300", False), ("-api", False),
    ("https://api.example.com", False), ("api.example.com:6443", True),
    ("192.0.2.10:6443", True), ("api.example.com:", False), ("api.example.com:70000", False)])
def test_the_custom_endpoint_is_a_name_or_an_address(value, right):
    from com_k4all_installer.tui import questions
    assert (questions.endpoint(value) == "") is right


def test_no_field_of_the_page_can_only_be_emptied():
    """Each entry whose value a person types goes through a question."""
    import inspect
    from com_k4all_installer.tui.spokes.k4all import K4AllSpoke
    for name, function in inspect.getmembers(K4AllSpoke, inspect.isfunction):
        if name.startswith("_change_"):
            assert '= ""\n' not in inspect.getsource(function), name


@pytest.mark.parametrize("value, right", [
    ("10.96.0.0/16", True), ("10.100.0.1/18", True), ("10.96.0.0/255.255.0.0", False), ("10.96.0.0/", False)])
def test_a_network_has_the_length_of_its_prefix(value, right):
    from com_k4all_installer.tui import questions
    assert (questions.network(value) == "") is right


@pytest.mark.parametrize("value", ["eth1", "eth1 bond0", "eth1, bond0", "eth1,"])
def test_the_devices_are_taken_as_the_service_takes_them(value):
    from com_k4all_installer.tui import questions
    assert questions.devices(value) == ""


@pytest.mark.parametrize("cni, on, written", [
    ("cilium", True, "192.0.2.12"),
    ("cilium", False, ""),
    ("calico", True, ""),
])
def test_the_address_of_an_ingress_that_is_off_is_not_written(spoke, cni, on, written):
    """The address alone turns Cilium's ingress on in the ClusterConfig, and
    the operator sets MetalLB up for it."""
    class Module:
        def __init__(self):
            self.seen = {}

        def __getattr__(self, name):
            return lambda value: self.seen.__setitem__(name, value)

    spoke.__init__(None, None, None)
    spoke._k4all_module = module = Module()
    spoke._cni, spoke._ingress_cilium, spoke._ingress_cilium_ip = cni, on, "192.0.2.12"
    spoke.apply()
    assert module.seen["SetIngressCiliumDedicatedIP"] == written
    assert module.seen["SetIngressCiliumEnabled"] == (written != "")
    assert module.seen["SetIngressCiliumDefault"] is False      # the last call: nothing failed before it
