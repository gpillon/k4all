# Multus

Multus gives a pod or a virtual machine more than one network. The first one stays the network of the cluster. Each other
one is described by a NetworkAttachmentDefinition, for example a VLAN through [OVS CNI](ovs-cni.md).

It is optional and comes together with OVS CNI: **OVS secondary networks** in **k4all → Settings → Features**, or
`features.ovsCni.enabled: true` in the ClusterConfig. Once it is installed it cannot be turned off on a running cluster:
k4all refuses that, because no new pod would start.

You rarely write the definitions by hand: the page **k4all → Network** makes a network for VMs and pods, and
[Hangar](hangar.md) attaches a VM to it.

[Network](../headlamp-plugin.md#network-v277) explains that page, and
[Secondary networks](../networking.md#secondary-networks-featuresovscni-on-a-running-cluster) what to do on a cluster with
Cilium. Its own documentation:
[github.com/k8snetworkplumbingwg/multus-cni](https://github.com/k8snetworkplumbingwg/multus-cni).
