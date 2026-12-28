# Cairn, the console for Ceph

Cairn is the storage console in Headlamp for a Ceph cluster that [Rook](rook-ceph.md) runs. It says in one sentence
whether your data is safe, and why. Each health check comes with what it means and what to do about it.

## What you can do

| Area | What it has |
|---|---|
| Overview | the verdict, every placement group by pool and state, and how far a recovery is |
| Health | each check in plain words, and muting one for a time; crash reports; Cairn's own warnings, for example before a disk is full |
| Hosts and OSDs | the disks of each host, how full and how fast they are; take one out and in again; guided maintenance of a host; add a disk or a node |
| Daemons | monitors, managers and the Rook operator, and how many of them run |
| Pools | make, change and delete pools, with a warning when data will move |
| Block | RBD images, with the volume, the pod or the VM behind each; snapshots, clones and the trash |
| File | CephFS file systems and what uses them |
| Object | S3 stores, users, buckets and bucket claims; an address for a store outside the cluster, with TLS |
| Kubernetes | StorageClasses and snapshot classes on Ceph, a wizard that makes them, and the state of the CSI drivers |
| Security and configuration | the keys and rights of clients, Ceph's settings, and the logs |

Every change is shown before it is made: as a YAML difference for an object of Kubernetes, as the exact command for
Ceph. **Activity** lists what was done from this browser. The bar at the top of Headlamp shows Ceph's health on every
page.

## Turn it on

Cairn comes with Rook: in Headlamp under **k4all → Storage**, or in the ClusterConfig:

```bash
kubectl patch clusterconfig k4all-cluster-config --type merge \
  -p '{"spec":{"features":{"rook":{"enabled":true}}}}'
```

Read [Which disks](../rook.md#which-disks) first: by default Ceph takes every blank disk of every node. Below three nodes
k4all makes no Ceph cluster unless you allow it: see [Small clusters](../rook.md#small-clusters).

Headlamp restarts with the console, and **Cairn** is then in its sidebar.

## What k4all owns, and what is yours

k4all makes the Ceph cluster, its pool and its StorageClasses once. From then on they are yours, in Cairn or with
`kubectl`. A few fields stay with k4all, such as the version of Ceph, which follows the release. Cairn shows them
as **Managed by k4all**. The list is in [What k4all creates](../rook.md#what-k4all-creates).

## Roles

| Role | Bind it | Can |
|---|---|---|
| `cairn-viewer` | cluster-wide | see what Kubernetes knows: the objects of Rook and their state, StorageClasses, volumes |
| `cairn-editor` | cluster-wide | also make, change and delete Rook's objects, StorageClasses and snapshots |
| `cairn-admin` | in the namespace `rook-ceph` only | also see Ceph's live state, run Ceph's operations, show the keys of S3 users, and give a store an address outside |

`cairn-admin` may run commands in the pod that holds Ceph's admin key. It is the administrator of the storage: give it to
those people only. The admin token has all of it.

```bash
kubectl create clusterrolebinding ann-ceph --clusterrole=cairn-editor --user=ann@example.com
kubectl -n rook-ceph create rolebinding ann-ceph --clusterrole=cairn-admin --user=ann@example.com
```

## Limits

- Without `cairn-admin` there is no live data of Ceph, only what Rook writes into its objects.
- The charts begin when you open Cairn, and keep one hour.
- Cairn does not restart daemons, because Rook owns them. It shows when a restart is safe.
- Mirroring, NFS exports, NVMe-oF and object stores over several sites have no pages.

## More

[Rook and Ceph](../rook.md) is about Ceph on k4all: disks, small clusters, CephFS, monitoring, turning it off.
[Cairn on GitHub](https://github.com/kalik1/cairn) has the details of the console.
