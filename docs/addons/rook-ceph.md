# Rook and Ceph

Ceph makes one storage out of the disks of several nodes, with copies of the data on more than one of them. Rook runs Ceph
in Kubernetes, and the Ceph CSI drivers give its volumes to the pods. When a node goes away, its data is still there, and
a VM can move live.

It is optional: **k4all → Storage** in Headlamp, or `features.rook.enabled: true` in the ClusterConfig. By default it takes
**every blank disk of every node**, and it wants three nodes. The console is [Cairn](cairn.md), which comes with it.

| StorageClass | For |
|---|---|
| `ceph-rbd` | disks of VMs, and volumes for one pod |
| `ceph-cephfs` | files that several pods share |

[Rook and Ceph](../rook.md) on k4all: which disks, small clusters, CephFS, monitoring, and turning it off. Their own
documentation: [Rook](https://rook.io/docs/rook/latest-release/Getting-Started/intro/),
[Ceph](https://docs.ceph.com/en/latest/) and [Ceph CSI](https://github.com/ceph/ceph-csi).
