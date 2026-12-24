# =============================================================================
# Tests for com_k4all_installer.service.kickstart
# =============================================================================

import json
import pytest
from pykickstart.errors import KickstartParseError


class TestK4AllData:
    """Test the K4AllData kickstart parsing class."""

    def _make_data(self):
        from com_k4all_installer.service.kickstart import K4AllData
        return K4AllData()

    def test_defaults(self):
        data = self._make_data()
        assert data.role == ""
        assert data.cluster_config["networking"]["cni"]["type"] == "calico"
        assert data.cluster_config["cluster"]["ha"]["type"] == "none"
        assert data.cluster_config["features"]["virt"]["enabled"] is False
        assert data.cluster_config["features"]["argocd"]["enabled"] is False
        assert data.cluster_config["features"]["ovsBridge"]["enabled"] is True
        assert data.cluster_config["networking"]["firewalld"]["enabled"] is False

    def test_install_defaults(self):
        data = self._make_data()
        assert data.install_config["storage"]["vg_data"]["enabled"] == "true"

    # -------------------------------------------------------------------------
    # handle_header tests
    # -------------------------------------------------------------------------
    def test_parse_role_bootstrap(self):
        data = self._make_data()
        data.handle_header(["--role=bootstrap"])
        assert data.role == "bootstrap"

    def test_parse_role_control(self):
        data = self._make_data()
        data.handle_header(["--role=control"])
        assert data.role == "control"

    def test_parse_role_worker(self):
        data = self._make_data()
        data.handle_header(["--role=worker"])
        assert data.role == "worker"

    def test_parse_cni_cilium(self):
        data = self._make_data()
        data.handle_header(["--cni=cilium"])
        assert data.cluster_config["networking"]["cni"]["type"] == "cilium"

    # -------------------------------------------------------------------------
    # refused values: kickstart errors, with the line of the section (#269)
    # -------------------------------------------------------------------------
    @pytest.mark.parametrize("args", [["--ha=keepalived"], ["--ha", "keepalived"]])
    def test_keepalived_option_is_refused_with_the_way_to_kube_vip(self, args):
        from com_k4all_installer.constants import KEEPALIVED_GONE
        with pytest.raises(KickstartParseError) as err:
            self._make_data().handle_header(args, line_number=12)
        assert KEEPALIVED_GONE in err.value.message
        assert err.value.lineno == 12

    @pytest.mark.parametrize("role", ["bootstrap", "control", "worker"])
    def test_keepalived_in_the_body_is_refused_with_the_way_to_kube_vip(self, role):
        from com_k4all_installer.constants import KEEPALIVED_GONE
        data = self._make_data()
        data.handle_header([f"--role={role}"], line_number=12)
        data.handle_line('{"cluster": {"ha": {"type": "keepalived"}}}\n', line_number=13)
        with pytest.raises(KickstartParseError) as err:
            data.finalize()
        assert err.value.message == "ClusterConfig cluster.ha.type: " + KEEPALIVED_GONE
        assert err.value.lineno == 12

    @pytest.mark.parametrize("body,message", [
        ('{"networking": {"cni": {"type": "flannel"}}}', "CNI type: flannel"),
        ('{"cluster": {"ha": {"type": "vrrp"}}}', "HA type: vrrp"),
        ('{"features": {"virt": {"emulation": "maybe"}}}', "emulation value: maybe"),
        ('{"features": {"velero": {"enabled": true, "nodeAgent": false, '
         '"defaults": {"volumeMethod": "FileCopy"}}}}', "need the node agent"),
        ('{"cluster": null}', "cluster must be a mapping"),
        ('not a mapping', "valid JSON mapping"),
    ])
    def test_a_refused_body_is_a_kickstart_error_with_its_line(self, body, message):
        data = self._make_data()
        data.handle_header(["--role=bootstrap"], line_number=7)
        data.handle_line(body + "\n", line_number=8)
        with pytest.raises(KickstartParseError) as err:
            data.finalize()
        assert message in err.value.message
        assert err.value.lineno == 7

    def test_unknown_yaml_keys_of_any_type_are_a_kickstart_error(self):
        pytest.importorskip("yaml")
        data = self._make_data()
        data.handle_header([])
        data.handle_line("1: a\nfoo: b\nnull: c\n")
        with pytest.raises(KickstartParseError, match="below spec: 1, None, foo"):
            data.finalize()

    def test_the_service_lets_the_kickstart_error_through(self):
        # Anaconda's read_kickstart catches KickstartError around it.
        from types import SimpleNamespace
        from com_k4all_installer.service.k4all import K4All
        data = self._make_data()
        data.handle_header([], line_number=3)
        data.handle_line('{"cluster": {"ha": {"type": "keepalived"}}}\n')
        with pytest.raises(KickstartParseError):
            K4All().process_kickstart(
                SimpleNamespace(addons=SimpleNamespace(com_k4all_installer=data)))

    def test_parse_ha_kubevip(self):
        data = self._make_data()
        data.handle_header(["--ha=kubevip"])
        assert data.cluster_config["cluster"]["ha"]["type"] == "kubevip"

    def test_parse_virt_flag(self):
        data = self._make_data()
        data.handle_header(["--virt"])
        assert data.cluster_config["features"]["virt"]["enabled"] is True

    def test_parse_argocd_flag(self):
        data = self._make_data()
        data.handle_header(["--argocd"])
        assert data.cluster_config["features"]["argocd"]["enabled"] is True

    def test_parse_firewalld_flag(self):
        data = self._make_data()
        data.handle_header(["--firewalld"])
        assert data.cluster_config["networking"]["firewalld"]["enabled"] is True

    def test_parse_no_vg_data(self):
        data = self._make_data()
        data.handle_header(["--no-vg-data"])
        assert data.install_config["storage"]["vg_data"]["enabled"] == "false"

    def test_parse_vg_data_disk(self):
        data = self._make_data()
        data.handle_header(["--vg-data-disk=sdb"])
        assert data.install_config["storage"]["vg_data"]["disk"] == "sdb"

    def test_parse_combined_args(self):
        data = self._make_data()
        data.handle_header([
            "--role=worker", "--cni=cilium", "--ha=kubevip",
            "--virt", "--argocd", "--firewalld",
            "--vg-data-disk=nvme0n1"
        ])
        assert data.role == "worker"
        assert data.cluster_config["networking"]["cni"]["type"] == "cilium"
        assert data.cluster_config["cluster"]["ha"]["type"] == "kubevip"
        assert data.cluster_config["features"]["virt"]["enabled"] is True
        assert data.cluster_config["features"]["argocd"]["enabled"] is True
        assert data.cluster_config["networking"]["firewalld"]["enabled"] is True
        assert data.install_config["storage"]["vg_data"]["disk"] == "nvme0n1"

    def test_parse_empty_args(self):
        data = self._make_data()
        data.handle_header([])
        assert data.role == ""
        assert data.cluster_config["networking"]["cni"]["type"] == "calico"
        assert data.cluster_config["cluster"]["ha"]["type"] == "none"

    # -------------------------------------------------------------------------
    # handle_line + finalize tests
    # -------------------------------------------------------------------------
    def test_json_body_merge(self):
        data = self._make_data()
        data.handle_header(["--role=bootstrap"])
        data.handle_line('{\n')
        data.handle_line('  "cluster": { "ha": { "type": "kubevip" } }\n')
        data.handle_line('}\n')
        data.finalize()
        assert data.cluster_config["cluster"]["ha"]["type"] == "kubevip"

    def test_yaml_body_merge(self):
        pytest.importorskip("yaml")
        data = self._make_data()
        data.handle_header(["--role=bootstrap"])
        data.handle_line("cluster:\n")
        data.handle_line("  ha:\n")
        data.handle_line("    type: kubevip\n")
        data.finalize()
        assert data.cluster_config["cluster"]["ha"]["type"] == "kubevip"

    def test_body_deep_merge(self):
        data = self._make_data()
        data.handle_header([])
        data.handle_line('{"features": {"virt": {"enabled": true}}}\n')
        data.finalize()
        assert data.cluster_config["features"]["virt"]["enabled"] is True
        assert data.cluster_config["features"]["argocd"]["enabled"] is False

    def test_body_turns_rook_on(self):
        # features.rook is in the defaults (enabled false), so a kickstart
        # can turn Rook on at install, with its creation inputs.
        data = self._make_data()
        data.handle_header(["--role=bootstrap"])
        data.handle_line('{"features": {"rook": {"enabled": true, "smallCluster": "Allow", '
                         '"storage": {"deviceFilter": "^sdb$"}}}}\n')
        data.finalize()
        assert data.cluster_config["features"]["rook"] == {
            "enabled": True, "smallCluster": "Allow", "storage": {"deviceFilter": "^sdb$"}}

    def test_body_sets_the_v270_settings(self):
        data = self._make_data()
        data.handle_header(["--role=bootstrap", "--virt"])
        data.handle_line('{"nodes": {"kubelet": {"maxPods": 300}}, '
                         '"features": {"virt": {"hangar": {"nodeAgent": false}, '
                         '"metadata": {"enabled": false}}}}\n')
        data.finalize()
        assert data.cluster_config["nodes"]["kubelet"]["maxPods"] == 300
        assert data.cluster_config["features"]["virt"]["hangar"] == {"nodeAgent": False}
        assert data.cluster_config["features"]["virt"]["metadata"] == {
            "enabled": False, "scope": "Labelled"}

    def test_max_pods_must_be_a_number(self):
        data = self._make_data()
        data.handle_header([])
        data.handle_line('{"nodes": {"kubelet": {"maxPods": "250"}}}\n')
        with pytest.raises(KickstartParseError, match="nodes.kubelet.maxPods must be an integer"):
            data.finalize()

    def test_rook_small_cluster_takes_refuse_or_allow(self):
        data = self._make_data()
        data.handle_header([])
        data.handle_line('{"features": {"rook": {"enabled": true, "smallCluster": "Maybe"}}}\n')
        with pytest.raises(KickstartParseError, match="smallCluster"):
            data.finalize()

    def test_body_extra_fields_rejected(self):
        data = self._make_data()
        data.handle_header([])
        data.handle_line('{"custom_field": "custom_value"}\n')
        with pytest.raises(KickstartParseError, match="Unknown ClusterConfig field"):
            data.finalize()

    def test_legacy_string_booleans_are_normalized(self):
        data = self._make_data()
        data.handle_header([])
        data.handle_line('{"features": {"virt": {"enabled": "true"}}, ')
        data.handle_line('"networking": {"firewalld": {"enabled": "false"}}}\n')
        data.finalize()
        assert data.cluster_config["features"]["virt"]["enabled"] is True
        assert data.cluster_config["networking"]["firewalld"]["enabled"] is False

    def test_invalid_boolean_string_rejected(self):
        data = self._make_data()
        data.handle_header([])
        data.handle_line('{"features": {"virt": {"enabled": "yes"}}}\n')
        with pytest.raises(KickstartParseError, match="must be a boolean"):
            data.finalize()

    def test_empty_body(self):
        data = self._make_data()
        data.handle_header(["--role=worker", "--cni=cilium"])
        data.finalize()
        assert data.role == "worker"
        assert data.cluster_config["networking"]["cni"]["type"] == "cilium"

    def test_invalid_body_rejected(self):
        data = self._make_data()
        data.handle_header(["--role=bootstrap"])
        data.handle_line("this is not valid yaml or json\n")
        with pytest.raises(KickstartParseError, match="valid JSON mapping"):
            data.finalize()

    # -------------------------------------------------------------------------
    # ingress: Traefik; the ingress-nginx options are gone (v2.8.0)
    # -------------------------------------------------------------------------
    def _ingress(self, args):
        data = self._make_data()
        data.handle_header(args)
        return data.cluster_config["ingress"]

    def test_ingress_defaults_to_traefik(self):
        ingress = self._ingress([])
        assert ingress["traefik"] == {"isDefault": True, "dedicatedIP": ""}
        assert "nginx" not in ingress

    def test_ingress_traefik_ip(self):
        assert self._ingress(["--ingress-traefik-ip=10.0.0.5"])["traefik"]["dedicatedIP"] == "10.0.0.5"

    @pytest.mark.parametrize("args,use", [
        (["--ingress-nginx"], "--ingress-nginx is not accepted from k4all v2.8.0: use --ingress-traefik"),
        (["--no-ingress-nginx"], "use --no-ingress-traefik"),
        (["--ingress-nginx-ip=10.0.0.6"], "use --ingress-traefik-ip"),
        (["--ingress-nginx-ip", "10.0.0.6"], "use --ingress-traefik-ip"),
        (["--ingress-default=nginx"], "nginx is not accepted from k4all v2.8.0: use traefik"),
    ])
    def test_the_nginx_options_are_refused_and_name_the_new_ones(self, args, use):
        with pytest.raises(KickstartParseError) as err:
            self._make_data().handle_header(args, line_number=5)
        assert use in err.value.message
        assert err.value.lineno == 5

    @pytest.mark.parametrize("args", [
        ["--ingress-default=cilium"],
        ["--no-ingress-traefik"],
        ["--no-ingress-traefik", "--ingress-cilium", "--ingress-default=cilium"],
    ])
    def test_cilium_can_be_the_default_ingress(self, args):
        assert self._ingress(args)["traefik"]["isDefault"] is False

    def test_str_roundtrips_the_ingress_options(self):
        data = self._make_data()
        data.handle_header(["--ingress-traefik-ip=10.0.0.5", "--ingress-cilium-ip=10.0.0.7",
                            "--ingress-default=cilium"])
        data.finalize()
        s = str(data)
        assert "--ingress-traefik-ip=10.0.0.5" in s
        assert "--ingress-default=cilium" in s
        assert "nginx" not in s
        header = s.split("%addon com_k4all_installer", 1)[1].splitlines()[0].split()
        again = self._make_data()
        again.handle_header(header)
        assert again.cluster_config["ingress"] == data.cluster_config["ingress"]

    # -------------------------------------------------------------------------
    # __str__ roundtrip tests
    # -------------------------------------------------------------------------
    def test_str_contains_addon_directive(self):
        data = self._make_data()
        data.handle_header(["--role=bootstrap", "--cni=calico", "--ha=none"])
        data.finalize()
        s = str(data)
        assert "%addon com_k4all_installer" in s
        assert "--role=bootstrap" in s
        assert "--cni=calico" in s
        assert "--ha=none" in s
        assert "%end" in s

    def test_str_of_a_joining_node_has_no_cni(self):
        # Issue #63: a worker or control plane does not choose the CNI.
        data = self._make_data()
        data.handle_header(["--role=worker", "--ha=none"])
        data.finalize()
        s = str(data)
        assert "--role=worker" in s
        assert "--cni" not in s
        assert "cni" not in s.split("\n", 2)[2], "nor in the body"

    def test_str_includes_flags(self):
        data = self._make_data()
        data.handle_header(["--virt", "--argocd", "--firewalld"])
        data.finalize()
        s = str(data)
        assert "--virt" in s
        assert "--argocd" in s
        assert "--firewalld" in s

    def test_str_no_vg_data(self):
        data = self._make_data()
        data.handle_header(["--no-vg-data"])
        data.finalize()
        s = str(data)
        assert "--no-vg-data" in s

    def test_str_vg_data_disk(self):
        data = self._make_data()
        data.handle_header(["--vg-data-disk=sdb"])
        data.finalize()
        s = str(data)
        assert "--vg-data-disk=sdb" in s

    def test_str_body_is_parseable(self):
        """The body between header and %end should be valid YAML or JSON."""
        data = self._make_data()
        data.handle_header(["--role=bootstrap"])
        data.finalize()
        s = str(data)
        lines = s.split("\n")
        body_lines = []
        in_body = False
        for line in lines:
            if line.startswith("%addon"):
                in_body = True
                continue
            if line.startswith("%end"):
                break
            if in_body:
                body_lines.append(line)
        body_text = "\n".join(body_lines).strip()
        if body_text:
            try:
                import yaml as _yaml
                parsed = _yaml.safe_load(body_text)
            except ImportError:
                parsed = json.loads(body_text)
            assert isinstance(parsed, dict)

    # -------------------------------------------------------------------------
    # Deep merge helper
    # -------------------------------------------------------------------------
    def test_deep_merge_preserves_siblings(self):
        data = self._make_data()
        base = {"a": {"x": 1, "y": 2}, "b": 3}
        data._deep_merge(base, {"a": {"x": 99}})
        assert base == {"a": {"x": 99, "y": 2}, "b": 3}

    def test_deep_merge_adds_keys(self):
        data = self._make_data()
        base = {"a": 1}
        data._deep_merge(base, {"b": 2})
        assert base == {"a": 1, "b": 2}

    def test_deep_merge_replaces_non_dict(self):
        data = self._make_data()
        base = {"a": "string"}
        data._deep_merge(base, {"a": {"nested": True}})
        assert base == {"a": {"nested": True}}


class TestK4AllKickstartSpecification:
    def test_addons_registered(self):
        from com_k4all_installer.service.kickstart import K4AllKickstartSpecification
        assert "com_k4all_installer" in K4AllKickstartSpecification.addons

    def test_addons_class(self):
        from com_k4all_installer.service.kickstart import (
            K4AllKickstartSpecification, K4AllData
        )
        assert K4AllKickstartSpecification.addons["com_k4all_installer"] is K4AllData
