# OVS CNI

OVS CNI connects pods and virtual machines to a bridge of [Open vSwitch](https://www.openvswitch.org/) on the node, with a
VLAN if you want one. So a VM can be in the same network as the machines outside the cluster.

It is optional and comes with [Multus](multus-cni.md), with `features.ovsCni.enabled: true`. The bridges come from
the installation or from the page **k4all → Network**, which also makes the networks on them. It runs on amd64 nodes only.

[Network](../headlamp-plugin.md#network-v277) shows how to make a bridge and a network. Its own documentation:
[github.com/k8snetworkplumbingwg/ovs-cni](https://github.com/k8snetworkplumbingwg/ovs-cni).
