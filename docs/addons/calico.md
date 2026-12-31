# Calico

Calico is the network of the pods: it gives each pod an address and enforces NetworkPolicies. k4all runs either Calico, the
default, or [Cilium](cilium.md). You choose at the installation, and the choice stays: a later change of
`networking.cni.type` in the ClusterConfig is refused.

The pods get their addresses from `cluster.podNetwork`, also set at the installation. Between nodes of different subnets
the traffic goes through VXLAN.

With k4all-operator v0.8.2 and older, do not add a second pool to `spec.calicoNetwork.ipPools` of Calico's Installation:
k4all writes that list again with its own pool only, and Calico then deletes yours.

[Networking](../networking.md) says what k4all sets on the nodes. Calico's own documentation:
[docs.tigera.io/calico](https://docs.tigera.io/calico/latest/about/).
