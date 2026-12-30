# K4All Anaconda Addon - Kickstart Support
# Copyright (C) 2024 K4All Project
# SPDX-License-Identifier: GPL-2.0-or-later

"""This module defines the parts needed for handling Kickstart data in the service."""

import argparse
import json
import logging
import copy

try:
    import yaml
except ImportError:
    yaml = None

from pykickstart.errors import KickstartParseError
from pykickstart.options import KSOptionParser

from pyanaconda.core.kickstart import VERSION, KickstartSpecification
from pyanaconda.core.kickstart.addon import AddonData

from com_k4all_installer.constants import (
    VALID_ROLES, VALID_CNI_TYPES, VALID_HA_TYPES,
    VALID_EMULATION_VALUES, ANY_KEY, REFUSED_AT_INSTALL, KEEPALIVED_GONE,
    DEFAULT_CLUSTER_CONFIG, DEFAULT_INSTALL_CONFIG,
    JOINING_ROLES, node_cluster_config, cluster_config_schema,
)
from com_k4all_installer.cluster_config import check_crd_rules
from com_k4all_installer import join_data, join_volume

log = logging.getLogger(__name__)

# Options gone from k4all v2.8.0 and what replaces them. Traefik replaced
# ingress-nginx in v2.4.0; these were aliases since.
REMOVED_OPTIONS = {
    "--ingress-nginx": "--ingress-traefik",
    "--no-ingress-nginx": "--no-ingress-traefik",
    "--ingress-nginx-ip": "--ingress-traefik-ip",
}


def _ha_type(value):
    """--ha: keepalived gets its own message, not "invalid choice"."""
    if value == "keepalived":
        raise argparse.ArgumentTypeError(KEEPALIVED_GONE)
    return value


def _ingress_default(value):
    """--ingress-default: nginx was an alias of traefik."""
    if value == "nginx":
        raise argparse.ArgumentTypeError(
            "nginx is not accepted from k4all v2.8.0: use traefik")
    return value


class K4AllData(AddonData):
    """The kickstart data for the K4All addon.

    Example kickstart syntax (JSON is always available; YAML requires PyYAML):

    %addon com_k4all_installer --role=bootstrap --cni=calico
    {
      "networking": {"cni": {"type": "calico"}},
      "features": {"virt": {"enabled": true}}
    }
    %end

    The key joinNode of the body is not of the ClusterConfig: it is the join
    data of a node that joins by itself (join_data.py). __str__ leaves it out,
    because Anaconda keeps that text on the node.
    """

    def __init__(self):
        super().__init__()
        self._join_in_earlier = False
        self._from_volume = False
        self._reset()

    def _reset(self):
        self.role = ""
        self.cluster_config = copy.deepcopy(DEFAULT_CLUSTER_CONFIG)
        self.install_config = copy.deepcopy(DEFAULT_INSTALL_CONFIG)
        self.join_node = None
        self._body_lines = []
        self._line_number = None

    # ------------------------------------------------------------------
    # Backward compat: keep .config as an alias for .cluster_config
    # ------------------------------------------------------------------
    @property
    def config(self):
        return self.cluster_config

    @config.setter
    def config(self, value):
        self.cluster_config = value

    def handle_header(self, args, line_number=None):
        """Parse arguments from the %addon line.

        The last section of a kickstart counts, whole: the one of a join
        volume comes after the ISO's own.
        """
        if "joinNode" in "".join(self._body_lines):
            self._join_in_earlier = True
        self._reset()
        self._line_number = line_number
        for arg in args:
            option = arg.split("=", 1)[0]
            if option in REMOVED_OPTIONS:
                raise KickstartParseError(
                    f"{option} is not accepted from k4all v2.8.0: use "
                    f"{REMOVED_OPTIONS[option]}", lineno=line_number)

        op = KSOptionParser(
            prog="%addon com_k4all_installer",
            version=VERSION,
            description="Configure K4All Kubernetes cluster"
        )

        op.add_argument("--role", choices=list(VALID_ROLES), default="",
                         dest="role", version=VERSION, help="")
        op.add_argument("--cni", choices=VALID_CNI_TYPES, default="calico",
                         dest="cni", version=VERSION, help="")
        op.add_argument("--ha", type=_ha_type, choices=VALID_HA_TYPES, default="none",
                         dest="ha", version=VERSION, help="")
        op.add_argument("--virt", action="store_true", default=False,
                         dest="virt", version=VERSION, help="")
        op.add_argument("--argocd", action="store_true", default=False,
                         dest="argocd", version=VERSION, help="")
        op.add_argument("--firewalld", action="store_true", default=False,
                         dest="firewalld", version=VERSION, help="")
        op.add_argument("--vg-data-disk", default="auto",
                         dest="vg_data_disk", version=VERSION, help="")
        op.add_argument("--no-vg-data", action="store_true", default=False,
                         dest="no_vg_data", version=VERSION, help="")
        op.add_argument("--api-hostname", choices=["false", "true", "short"],
                         default="false", dest="api_hostname", version=VERSION, help="")
        op.add_argument("--custom-api-endpoint", default="",
                         dest="custom_api_endpoint", version=VERSION, help="")
        op.add_argument("--pod-network", default="10.100.0.1/18",
                         dest="pod_network", version=VERSION, help="")
        op.add_argument("--service-network", default="10.96.0.0/16",
                         dest="service_network", version=VERSION, help="")
        op.add_argument("--ingress-traefik", action="store_true",
                         default=True, dest="ingress_traefik", version=VERSION, help="")
        op.add_argument("--no-ingress-traefik", action="store_true",
                         default=False, dest="no_ingress_traefik", version=VERSION, help="")
        op.add_argument("--ingress-cilium", action="store_true", default=False,
                         dest="ingress_cilium", version=VERSION, help="")
        op.add_argument("--ingress-default", type=_ingress_default,
                         choices=["traefik", "cilium"],
                         default="traefik", dest="ingress_default", version=VERSION, help="")
        op.add_argument("--ingress-traefik-ip", default="",
                         dest="ingress_traefik_ip", version=VERSION, help="")
        op.add_argument("--ingress-cilium-ip", default="",
                         dest="ingress_cilium_ip", version=VERSION, help="")
        op.add_argument("--api-control-endpoint", default="",
                         dest="api_control_endpoint", version=VERSION, help="")
        op.add_argument("--api-control-endpoint-subnet", default="",
                         dest="api_control_endpoint_subnet", version=VERSION, help="")

        op.add_argument("--from-join-volume", action="store_true", default=False,
                         dest="from_join_volume", version=VERSION, help="")

        ns = op.parse_args(args=args, lineno=line_number)

        self.role = ns.role
        self._from_volume = ns.from_join_volume

        # Cluster config (CRD spec fields)
        cfg = self.cluster_config
        cfg["networking"]["cni"]["type"] = ns.cni
        cfg["networking"]["firewalld"]["enabled"] = ns.firewalld
        cfg["cluster"]["ha"]["type"] = ns.ha
        cfg["features"]["virt"]["enabled"] = ns.virt
        cfg["features"]["argocd"]["enabled"] = ns.argocd
        cfg["cluster"]["apiEndPointUseHostName"] = ns.api_hostname != "false"
        cfg["cluster"]["customApiEndPoint"] = ns.custom_api_endpoint
        cfg["cluster"]["podNetwork"] = ns.pod_network
        cfg["cluster"]["serviceNetwork"] = ns.service_network

        # Ingress
        cfg["ingress"]["traefik"]["isDefault"] = (
            ns.ingress_default == "traefik" and not ns.no_ingress_traefik)
        cfg["ingress"]["traefik"]["dedicatedIP"] = ns.ingress_traefik_ip
        cfg["ingress"]["cilium"]["dedicatedIP"] = ns.ingress_cilium_ip

        # HA
        cfg["cluster"]["ha"]["apiControlEndpoint"] = ns.api_control_endpoint
        cfg["cluster"]["ha"]["apiControlEndpointSubnetSize"] = ns.api_control_endpoint_subnet

        # Install config (not in CR)
        icfg = self.install_config
        icfg["storage"]["vg_data"]["enabled"] = "false" if ns.no_vg_data else "true"
        icfg["storage"]["vg_data"]["disk"] = ns.vg_data_disk

    def handle_line(self, line, line_number=None):
        """Collect body lines (YAML or JSON to merge into the cluster config)."""
        self._body_lines.append(line)

    def finalize(self):
        """Parse, merge, normalize, and validate the ClusterConfig body.

        A refused value is a KickstartParseError with the line of the
        %addon section: Anaconda shows it on its kickstart error screen,
        and reports any other exception as a crash (#269).
        """
        try:
            self._finalize()
        except ValueError as e:
            raise KickstartParseError(str(e), lineno=self._line_number) from e

    def _finalize(self):
        """finalize; ValueError at the first refused value."""
        if self._body_lines:
            body_text = "".join(self._body_lines)
            user_config = None
            parse_error = None

            # Try YAML first, then JSON.
            if yaml is not None:
                try:
                    user_config = yaml.safe_load(body_text)
                except Exception as e:
                    parse_error = e

            if user_config is None:
                try:
                    user_config = json.loads(body_text)
                except (json.JSONDecodeError, ValueError) as e:
                    parse_error = e

            if not isinstance(user_config, dict):
                raise ValueError(
                    "K4All kickstart body must be a valid JSON mapping "
                    "(YAML also works when PyYAML is installed)"
                ) from parse_error

            join_node = user_config.pop("joinNode", None)
            if join_node is not None:
                self._check_join_node(join_node)

            self._deep_merge(self.cluster_config, user_config)
            log.debug("Merged user config from kickstart body")

        self._normalize_and_validate_cluster_config(
            self.cluster_config, cluster_config_schema()
        )

        cni_type = self.cluster_config["networking"]["cni"]["type"]
        if cni_type not in VALID_CNI_TYPES:
            raise ValueError(f"Invalid ClusterConfig CNI type: {cni_type}")

        ha_type = self.cluster_config["cluster"]["ha"]["type"]
        if ha_type == "keepalived":
            raise ValueError(f"ClusterConfig cluster.ha.type: {KEEPALIVED_GONE}")
        if ha_type not in VALID_HA_TYPES:
            raise ValueError(f"Invalid ClusterConfig HA type: {ha_type}")

        emulation = self.cluster_config["features"]["virt"]["emulation"]
        if emulation not in VALID_EMULATION_VALUES:
            raise ValueError(
                f"Invalid ClusterConfig virtualization emulation value: {emulation}"
            )

        # The CRD refuses these too, but only when the node applies its
        # ClusterConfig at first boot: refuse them at install instead.
        check_crd_rules(self.cluster_config)

    def _check_join_node(self, join_node):
        """The join data, from the kickstart or from the volume, never both."""
        if self._join_in_earlier or (
                not self._from_volume and join_volume.find_volumes()):
            raise ValueError(
                "the join data is in the kickstart (joinNode) and on a volume "
                f"{join_volume.LABEL}: keep one of them")
        checked = join_data.check_kickstart(join_node, self.role)
        if not self._from_volume:       # join_volume.py did it for a volume
            join_volume.check_first_use(checked["join"], "kickstart")
        if "release" in checked and not self._from_volume:
            join_data.check_release(checked["release"],
                                    join_data.installer_release())
        self.join_node = checked["join"]
        warning = join_data.clock_warning(self.join_node)
        if warning:
            log.warning("K4All: %s", warning)

    def _normalize_and_validate_cluster_config(self, config, schema, path=()):
        """Validate against the built-in CRD shape and normalize legacy booleans.

        Older kickstarts represented booleans as the strings ``"true"`` and
        ``"false"``.  Accept those exact values for backward compatibility,
        but reject other type mismatches and fields unknown to the CRD.  The
        componentOverrides map is intentionally open-ended.
        """
        if not isinstance(config, dict):
            dotted = ".".join(path) or "spec"
            raise ValueError(f"ClusterConfig field {dotted} must be a mapping")

        if path == ("componentOverrides",):
            return
        if set(schema) == {ANY_KEY}:
            # Free keys (nodes.hugepages): each value of the one type.
            for key in config:
                if not isinstance(key, str):
                    raise ValueError(
                        f"ClusterConfig field {'.'.join(path)}: the key {key!r} "
                        "must be a string: quote it")
            schema = {key: schema[ANY_KEY] for key in config}

        for key in config:
            dotted = ".".join((*path, str(key)))
            if dotted in REFUSED_AT_INSTALL:
                raise ValueError(
                    f"ClusterConfig field {dotted} cannot be set at install: "
                    + REFUSED_AT_INSTALL[dotted])

        # str: a YAML key may be a number, a boolean or null.
        unknown = sorted(str(key) for key in set(config) - set(schema))
        if unknown:
            dotted = ".".join(path) or "spec"
            raise ValueError(
                f"Unknown ClusterConfig field(s) below {dotted}: "
                + ", ".join(unknown)
            )

        for key, value in config.items():
            expected = schema[key]
            field_path = (*path, key)
            dotted = ".".join(field_path)

            if isinstance(expected, bool):
                if isinstance(value, str) and value.lower() in ("true", "false"):
                    config[key] = value.lower() == "true"
                elif not isinstance(value, bool):
                    raise ValueError(
                        f"ClusterConfig field {dotted} must be a boolean"
                    )
            elif isinstance(expected, dict):
                self._normalize_and_validate_cluster_config(
                    value, expected, field_path
                )
            elif isinstance(expected, int) and (
                    isinstance(value, bool) or not isinstance(value, int)):
                raise ValueError(
                    f"ClusterConfig field {dotted} must be an integer"
                )
            elif isinstance(expected, list):
                if not isinstance(value, list):
                    raise ValueError(
                        f"ClusterConfig field {dotted} must be a list"
                    )
                if isinstance(expected[0], dict):
                    # A list of mappings of one shape (features.nfs.classes).
                    for index, item in enumerate(value):
                        self._normalize_and_validate_cluster_config(
                            item, expected[0], (*path, f"{key}[{index}]")
                        )
                elif not all(isinstance(item, str) for item in value):
                    raise ValueError(
                        f"ClusterConfig field {dotted} must be a list of strings"
                    )
            elif isinstance(expected, str) and not isinstance(value, str):
                hint = ""
                if isinstance(value, bool):
                    # YAML 1.1 (PyYAML): an unquoted off is false, as in
                    # upgrades.remediations.
                    hint = " (YAML reads an unquoted on, off, yes or no as a boolean: quote it)"
                elif isinstance(value, (int, float)):
                    hint = " (unquoted, it is a number: quote it)"
                raise ValueError(
                    f"ClusterConfig field {dotted} must be a string{hint}"
                )

    def _deep_merge(self, base, override):
        """Deep merge override into base dict."""
        for key, value in override.items():
            if key in base and isinstance(base[key], dict) and isinstance(value, dict):
                self._deep_merge(base[key], value)
            else:
                base[key] = value

    def __str__(self):
        """Generate kickstart representation."""
        section = "\n%addon com_k4all_installer"
        if self.role:
            section += f" --role={self.role}"

        cfg = self.cluster_config
        # A node that joins does not choose the cluster's CNI (issue #63).
        if self.role not in JOINING_ROLES:
            section += f" --cni={cfg['networking']['cni']['type']}"
        section += f" --ha={cfg['cluster']['ha']['type']}"

        if cfg["features"]["virt"]["enabled"]:
            section += " --virt"
        if cfg["features"]["argocd"]["enabled"]:
            section += " --argocd"
        if cfg["networking"]["firewalld"]["enabled"]:
            section += " --firewalld"

        # Install-only settings
        icfg = self.install_config
        if icfg.get("storage", {}).get("vg_data", {}).get("enabled") == "false":
            section += " --no-vg-data"
        elif icfg.get("storage", {}).get("vg_data", {}).get("disk", "auto") != "auto":
            section += f" --vg-data-disk={icfg['storage']['vg_data']['disk']}"

        api_host = cfg["cluster"].get("apiEndPointUseHostName", False)
        if api_host and api_host is not False:
            section += f" --api-hostname={'true' if api_host is True else api_host}"

        custom_ep = cfg["cluster"].get("customApiEndPoint", "")
        if custom_ep:
            section += f" --custom-api-endpoint={custom_ep}"

        pod_net = cfg["cluster"].get("podNetwork", "10.100.0.1/18")
        if pod_net != "10.100.0.1/18":
            section += f" --pod-network={pod_net}"

        svc_net = cfg["cluster"].get("serviceNetwork", "10.96.0.0/16")
        if svc_net != "10.96.0.0/16":
            section += f" --service-network={svc_net}"

        # Ingress flags
        traefik = cfg.get("ingress", {}).get("traefik", {})
        if not traefik.get("isDefault", True):
            section += " --no-ingress-traefik"
        if cfg.get("ingress", {}).get("cilium", {}).get("dedicatedIP"):
            section += " --ingress-cilium"
        if not traefik.get("isDefault", True):
            section += " --ingress-default=cilium"
        traefik_ip = traefik.get("dedicatedIP", "")
        if traefik_ip:
            section += f" --ingress-traefik-ip={traefik_ip}"
        cilium_ip = cfg.get("ingress", {}).get("cilium", {}).get("dedicatedIP", "")
        if cilium_ip:
            section += f" --ingress-cilium-ip={cilium_ip}"

        ha_vip = cfg["cluster"]["ha"].get("apiControlEndpoint", "")
        if ha_vip:
            section += f" --api-control-endpoint={ha_vip}"
        ha_subnet = cfg["cluster"]["ha"].get("apiControlEndpointSubnetSize", "")
        if ha_subnet:
            section += f" --api-control-endpoint-subnet={ha_subnet}"

        # Body: dump the cluster config as YAML
        section += "\n"
        body = node_cluster_config(self.role, cfg)
        if yaml is not None:
            section += yaml.safe_dump(body, default_flow_style=False, sort_keys=False)
        else:
            section += json.dumps(body, indent=2)
            section += "\n"
        section += "%end\n"

        return section


class K4AllKickstartSpecification(KickstartSpecification):
    """Kickstart specification of the K4All addon."""

    addons = {
        "com_k4all_installer": K4AllData
    }
