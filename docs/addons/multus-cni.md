# Multus

Multus gives a pod or a virtual machine more than one network. The first one stays the network of the cluster. Each other
one is described by a NetworkAttachmentDefinition, for example a VLAN through [OVS CNI](ovs-cni.md).

It is optional and comes together with OVS CNI: **OVS secondary networks** in **k4all → Settings → Features**, or
`features.ovsCni.enabled: true` in the ClusterConfig. From k4all v2.8.6 it can be turned off again: k4all takes it off one
node after the other, and keeps it while a pod or a virtual machine has a secondary network. See
[Turned off](../networking.md#turned-off).

You rarely write the definitions by hand: the page **k4all → Network** makes a network for VMs and pods, and
[Hangar](hangar.md) attaches a VM to it.

[Network](../headlamp-plugin.md#network) explains that page, and
[Secondary networks](../networking.md#secondary-networks-featuresovscni-on-a-running-cluster) what to do on a cluster with
Cilium. Its own documentation:
[github.com/k8snetworkplumbingwg/multus-cni](https://github.com/k8snetworkplumbingwg/multus-cni).
