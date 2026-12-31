# snapshot-controller

The snapshot-controller makes snapshots of volumes work: you make a VolumeSnapshot, and the driver of the storage takes it.
Snapshots of VMs in [Hangar](hangar.md) and backups with [Velero](velero.md) go through it.

There is no switch for it. It is installed when Virtualization, Rook, NFS or Velero is on, and stays as long as one of them
is, or while there is a VolumeSnapshot. k4all makes a VolumeSnapshotClass for each of its storages:

```bash
kubectl get volumesnapshotclasses
kubectl get volumesnapshots -A
```

A snapshot lies in the same storage as its volume, so it is not a backup: see
[Snapshots per storage](../velero.md#snapshots-per-storage). Its own documentation:
[Kubernetes on volume snapshots](https://kubernetes.io/docs/concepts/storage/volume-snapshots/) and
[external-snapshotter](https://github.com/kubernetes-csi/external-snapshotter).
