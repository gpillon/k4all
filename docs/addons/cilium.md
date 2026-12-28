# Cilium

Cilium is the other network for the pods, instead of [Calico](calico.md). It works with eBPF, takes the place of
kube-proxy, and enforces NetworkPolicies, also its own kind with names and HTTP rules. You choose it at the installation,
and the choice stays.

These options are in Headlamp under **k4all → Settings**, or in the ClusterConfig under `networking.cni.cilium`:

| Field | What it adds |
|---|---|
| `hubble` | Hubble with its web page, to see the traffic between pods |
| `gatewayAPI` | Cilium serves the [Gateway API](gateway-api.md) |
| `l2announcements` | Cilium announces addresses of Services on the local network |
| `additionalDevices` | more network cards that Cilium works on |

Other values of its chart go into `componentOverrides.cilium.values`. After a change the agents may have to restart: the
status of the component says so, with the commands.

[Networking](../networking.md) says who announces which address when MetalLB runs too. Cilium's own documentation:
[docs.cilium.io](https://docs.cilium.io/en/stable/).
