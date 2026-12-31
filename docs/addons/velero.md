# Velero

Velero makes backups of the cluster: the objects of namespaces, the data of their volumes, and virtual machines with their
disks. It keeps them in an S3 bucket.

It is optional: **k4all → Backups** in Headlamp, or `features.velero.enabled: true` in the ClusterConfig. The console is
[Cellar](cellar.md), which comes with it. Add a storage location there first: without one there is no backup.

Whether it can back up now:

```bash
kubectl get clusterconfig k4all-cluster-config \
  -o jsonpath='{.status.conditions[?(@.type=="VeleroReady")]}'
```

[Backups with Velero](../velero.md) says which method keeps what, where backups should go, and what to know before a restore.
Its own documentation: [velero.io/docs](https://velero.io/docs/).
