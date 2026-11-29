# K4All Anaconda Addon - The API endpoint on the node's name
# Copyright (C) 2024 K4All Project
# SPDX-License-Identifier: GPL-2.0-or-later

"""The installer's warning about an API endpoint on the node's name (#175).

With apiEndPointUseHostName the cluster's endpoint is the bootstrap node's
name. kube-proxy, Cilium and the other nodes look it up in the nodes'
/etc/hosts and at the network's DNS servers. The installer cannot check the
name: k4all gives the node its name at the first boot (set-hostname.sh,
kube-bootstrap-<5 characters> plus the network's DNS domain), so the name
does not exist yet. It warns instead, without blocking. The first boot checks
the name before kubeadm init (`k4all-upgrade check-endpoint`) and stops with
an error if it does not resolve.
"""

API_ENDPOINT_HOSTNAME_WARNING = (
    "The API endpoint will be this node's name, which k4all gives it at its "
    "first boot: kube-bootstrap-<5 characters>, plus the network's DNS "
    "domain. Every node must resolve that name through the network's DNS "
    "(a DNS that registers the names of DHCP clients) or its /etc/hosts. "
    "Otherwise the first boot stops before kubeadm init, with an error that "
    "says what to do. If unsure, use the IP address.")

# The hub's status line of the spoke.
API_ENDPOINT_HOSTNAME_STATUS = "API endpoint: node name, must resolve in DNS"


def uses_node_name(role, api_hostname, ha_type="none", custom_endpoint=""):
    """True when the cluster's API endpoint will be this node's name: on the
    bootstrap node, which chooses it, with apiEndPointUseHostName (true or
    short), and no HA VIP or custom endpoint, which come first
    (setup-k8s-ph3.sh)."""
    if role != "bootstrap":
        return False
    if (ha_type or "none") != "none" or (custom_endpoint or "").strip():
        return False
    return str(api_hostname).strip().lower() in ("true", "short")


def api_endpoint_warning(role, api_hostname, ha_type="none", custom_endpoint=""):
    """API_ENDPOINT_HOSTNAME_WARNING when the endpoint will be this node's
    name (uses_node_name), else ""."""
    if uses_node_name(role, api_hostname, ha_type, custom_endpoint):
        return API_ENDPOINT_HOSTNAME_WARNING
    return ""
