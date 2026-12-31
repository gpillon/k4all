# TopoLVM

TopoLVM makes volumes on the disk of the node where a pod runs, with LVM. It is always installed. Its class
`topolvm-provisioner` is the default StorageClass until you choose another one with `storage.defaultClass` in the
ClusterConfig.

It is fast and needs nothing but the disk that the installer prepared, the volume group `vg_data`. But a volume lives on
one node: its pod cannot run on another one, a VM on it cannot move live, and it is lost with that disk. For more, see
[Ceph](rook-ceph.md) or [NFS](csi-driver-nfs.md).

A volume takes room only as something is written to it, so the volumes of a node can promise more than the disk has. Look
at the real use on the node, under `Data%`:

```bash
sudo lvs vg_data
```

[TopoLVM and its thin pool](../topolvm.md) says what fills the pool and how to make room. Its own documentation:
[github.com/topolvm/topolvm](https://github.com/topolvm/topolvm).
