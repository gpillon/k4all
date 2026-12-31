# NFS CSI driver

The NFS CSI driver keeps volumes on an NFS server that you already have, such as a NAS. Pods on several nodes can use the
same volume, and a VM with its disk there can move live. k4all does not run an NFS server.

It is optional: **k4all → Storage** in Headlamp, or `features.nfs` in the ClusterConfig. Each server that you name becomes
a StorageClass:

```yaml
spec:
  features:
    nfs:
      enabled: true
      classes:
        - name: nas
          server: nas.example.lan
          share: /srv/k4all
```

[NFS storage](../nfs.md) says what the server needs, how to find out what is wrong with it, and how to make it the default
class. Its own documentation:
[github.com/kubernetes-csi/csi-driver-nfs](https://github.com/kubernetes-csi/csi-driver-nfs).
