# Rook and Ceph

From k4all v2.7.0 Rook/Ceph is optional: `features.rook.enabled: true`
installs Rook (`rook-ceph`), the Ceph CSI drivers (`ceph-csi-drivers`) and
the [Cairn](https://github.com/kalik1/cairn) console. The k4all addon turns
it on and sets its options on the Storage page (`/k4all/settings/storage`,
see [headlamp-plugin.md](headlamp-plugin.md#storage-v270)).

k4all then creates, once, the Ceph cluster and what uses it. From then on
the Ceph cluster is its admins', in Cairn or with kubectl: k4all keeps only
a few fields of it, named below. This page is about what k4all creates, and
the options of v2.7.2 (k4all-operator v0.7.0).

## What k4all creates

Once, when Rook is on and the nodes allow it (3 nodes by default, see
[Small clusters](#small-clusters)):

| Object (namespace `rook-ceph`) | What it is | From |
|---|---|---|
| CephCluster `rook-ceph` | the Ceph cluster, on the disks of [Which disks](#which-disks) | v2.7.0 |
| CephBlockPool `vm-pool`, StorageClass `ceph-rbd`, VolumeSnapshotClass `ceph-rbd-snapshot` | shared block volumes (RWX Block): VM disks that move live | v2.7.0 |
| CephFilesystem `cephfs`, StorageClass `ceph-cephfs`, VolumeSnapshotClass `ceph-cephfs-snapshot` | shared files (RWX Filesystem), see [CephFS](#cephfs) | v2.7.2 |
| CephBlockPool `builtin-mgr` | Ceph's `.mgr` pool, below 3 replicas only | v2.7.2 |
| the crash collector, on | see [The crash collector](#the-crash-collector) | v2.7.2 |

The ConfigMap `rook-ceph/k4all-rook-seeds` lists each object with
`created`, `found` (it was there already, and k4all left it as it was) or
`skipped`. An object an admin deleted is not created again. Deleting its
entry from the ConfigMap lets k4all create it again.

What k4all keeps of a CephCluster it created:

- its Ceph image (`spec.cephVersion.image`), so Ceph follows the release;
- with monitoring on, `spec.monitoring.enabled` and `spec.labels.monitoring`;
- from v2.7.4 (k4all-operator v0.7.2), when every pool has one copy,
  `spec.continueUpgradeAfterChecksEvenIfNotHealthy: true`: see
  [Pools of one copy](#pools-of-one-copy).

Cairn shows these as k4all's. A CephCluster that existed before keeps its
own image and settings.

## Which disks

By default an OSD goes on every blank disk of every node. A disk with a
filesystem or an LVM signature is skipped, so the OS disk and TopoLVM's
volume group are safe. Two settings narrow it, and they exclude each other:

- `features.rook.storage.deviceFilter`, a regular expression of disk names
  such as `^sdb$`;
- from v2.7.2, `features.rook.storage.nodes`: the nodes that get OSDs, and
  their devices.

Both are read once, when k4all creates the CephCluster. Afterwards they do
nothing: add or remove OSDs in the CephCluster (below).

### Named devices, logical volumes included

```yaml
spec:
  features:
    rook:
      enabled: true
      storage:
        nodes:                                  # at most 64
          - name: node-a.example.lan            # a Node's name
            devices:                            # 1 to 32
              - name: /dev/vg_data/ceph0        # a logical volume
          - name: node-b.example.lan
            devices:
              - name: /dev/disk/by-id/ata-EXAMPLE_SERIAL
```

A device is `/dev/<vg>/<lv>`, `/dev/disk/by-id/<id>` or `/dev/<name>`. Each
becomes one OSD, and only the named nodes get OSDs: `vm-pool`'s size and the
3-node rule count them, while the mons and mgrs still use every node.

Named devices are the only way to give Ceph a **logical volume**: Rook never
takes one through `deviceFilter` or by default. The logical volume must be:

- **thick**, not a thin LV of TopoLVM's thin pool;
- **without any signature**, which `--wipesignatures y --zero y` makes sure
  of;
- not encrypted, one OSD per device. k4all sets neither, so Rook's limits
  for logical volumes hold.

```bash
sudo vgs                                     # VFree: room for the LV
sudo lvcreate -L 100G -n ceph0 --wipesignatures y --zero y vg_data
```

On a node k4all installed, TopoLVM's thin pool `vg_data/thin-pool` takes
all of `vg_data` at the first boot, and a thin pool cannot shrink. Give the
volume group more room first (`sudo vgextend vg_data /dev/<disk>`), or use a
volume group of its own. A node installed by 1.x, or with volume groups of
yours, may have room already.

Before it creates anything, the operator checks what it can see: every named
node is in the cluster, without a taint that keeps Rook's pods away, and no
device is named twice. Otherwise nothing is created and the ClusterConfig's
condition `RookReady` says why (reason `StorageNodesUnusable`). The operator
cannot see the disks: a device that is missing or carries a signature is
refused by Rook's OSD prepare job. Once the CephCluster is Ready, `RookReady`
compares each named node's devices with its OSDs, and says for example
`node X: 0 of 1 named devices turned into an OSD; see the
rook-ceph-osd-prepare-X log` (reason `NamedDevicesWithoutOSD`):

```bash
kubectl -n rook-ceph logs -l app=rook-ceph-osd-prepare --tail=50
```

### On a CephCluster that exists

`storage.nodes` does nothing on a CephCluster k4all already created, as on
clusters that v2.7.0 or v2.7.1 set up. Name the device in the CephCluster
itself. Its `storage` then lists the nodes and devices that get OSDs; name
the devices that are OSDs today too, so the list says what the cluster has:

```bash
kubectl -n rook-ceph patch cephcluster rook-ceph --type merge -p '{"spec":{"storage":{
  "useAllNodes": false, "useAllDevices": false, "deviceFilter": null,
  "config": {"osdsPerDevice": "1"},
  "nodes": [{"name": "node-a.example.lan", "devices": [{"name": "/dev/vg_data/ceph0"}, {"name": "/dev/sdb"}]}]}}}'
```

The same edit was the way on v2.7.0 and v2.7.1 to start with a logical
volume: turn Rook on with a `deviceFilter` that matches no disk, then edit
the CephCluster as above.

## Small clusters

Below 3 schedulable nodes (3 named nodes with `storage.nodes`) k4all creates
nothing, and `RookReady` says `NotEnoughNodes`.
`features.rook.smallCluster: Allow` creates the cluster anyway, with one mon
and a pool size equal to the node count. That means no redundancy: a failed
disk loses data.

- **`.mgr`** (v2.7.2). Ceph makes its `.mgr` pool with size 3, and below 3
  hosts that pool never becomes active: the mgr modules cannot write, and
  `PG_AVAILABILITY` and `PG_DEGRADED` stay. When the pool size is below 3,
  k4all creates the CephBlockPool `builtin-mgr` (`.mgr` with the pool's
  size). It also comes on small clusters that existed before v2.7.2, at their
  first reconcile by k4all-operator v0.7.0. A `builtin-mgr` that exists is
  kept as it is. From 3 replicas up it is recorded `skipped`, and never
  made later.
- From v2.7.0, a Ceph cluster that `features.rook.smallCluster: Allow`
  creates on 2 nodes, with one disk each, stays in HEALTH_WARN
  `TOO_FEW_OSDS` for good. Ceph warns while it has fewer OSDs than its
  `osd_pool_default_size`, 3 by default, although k4all's pool `vm-pool` has
  size 2 and is clean. The pool works, and `RookReady` stays True
  (`CephHealthWarn`, with the check in its message). To clear the warning,
  give the default the pool's size in the CephCluster, which k4all leaves to
  you once it is created. Pools created later then default to 2 copies too:

  ```bash
  kubectl -n rook-ceph patch cephcluster rook-ceph --type merge \
    -p '{"spec":{"cephConfig":{"global":{"osd_pool_default_size":"2"}}}}'
  ```
- **`POOL_NO_REDUNDANCY`** stays on a pool of size 1. Both warnings let
  upgrades through on a cluster k4all created with `smallCluster: Allow`
  (see [The checks before an upgrade](upgrade-checks.md#ceph)).

### Pools of one copy

Before Rook updates an OSD (a Rook or a Ceph upgrade changes its
Deployment), it asks Ceph whether the OSD is ok-to-stop, from 3 OSDs up, at
every reconcile of the CephCluster. On pools of one copy, a single node with
`smallCluster: Allow`, no OSD ever is: each holds the only copy of its PGs.
The CephCluster then stays Progressing ("Configuring Ceph OSDs"),
`RookReady` stays False, and later changes to the CephCluster are not
applied (k4all-operator#125).

From v2.7.4 (k4all-operator v0.7.2), when every pool in `rook-ceph` has one
copy, k4all sets `spec.continueUpgradeAfterChecksEvenIfNotHealthy: true` on
a CephCluster it created:

- It is applied as `k4all-operator`, as the Ceph image is, at every
  reconcile: a CephCluster created before v2.7.4 gets it at its next sync.
- Every pool counts: the CephBlockPools, the CephFilesystems' metadata and
  data pools, and the pools of CephObjectStores and CephObjectZones, as they
  are now. Pools made with the `ceph` CLI are not seen.
- Once a pool has more than one copy, or is erasure-coded, or no pool is
  left, k4all leaves the field out, and it goes back to `false`. A `true` you
  set by hand before k4all set it stays.
- A CephCluster k4all found (`found` in `k4all-rook-seeds`) is never
  touched.

With it, Rook updates an OSD that is not ok-to-stop anyway, one at a time,
and only when its Deployment changes: while it restarts, the volumes with
data on it wait, as at a reboot of the node. Rook also no longer stops at a
failed ok-to-stop of a mgr, an MDS or an RGW, or at an unhealthy
filesystem.

**Set it by hand** when pools of one copy sit beside pools of more copies
(or erasure-coded ones): k4all then sets nothing, and the OSDs stall as
above. Rook's operator log says "OSD N is not ok-to-stop. will try updating
it again later".

```sh
kubectl -n rook-ceph patch cephcluster rook-ceph --type merge \
  -p '{"spec":{"continueUpgradeAfterChecksEvenIfNotHealthy":true}}'
```

## The Ceph CSI image for older CPUs

cephcsi v3.18 and later are built on Rocky Linux 10, which needs an
x86-64-v3 CPU (AVX2) on amd64. On an older CPU, Intel before Haswell or
older AMD, glibc stops them at once (`Fatal glibc error: CPU does not
support x86-64-v3`): the RBD plugins crash-loop, and `ceph-rbd` can neither
make nor attach a volume. Upstream builds the same version on Rocky Linux 9
too, with the suffix `-rocky9`.

From v2.7.2 k4all picks the build for the whole cluster
(`features.rook.csi.imageVariant`):

| Value | Build |
|---|---|
| absent, `Auto` | the `-rocky9` build when an amd64 node is below x86-64-v3, or cannot tell; else the standard build |
| `Standard` | the standard build, `quay.io/cephcsi/cephcsi:v3.18.2` |
| `OlderCPUs` | the build for older CPUs, `quay.io/cephcsi/cephcsi:v3.18.2-rocky9` |

**How Auto knows.** From v2.7.2 each x86_64 node publishes its CPU's level
in its annotation `k4all.magesgate.com/x86-64-level` (`v1` to `v4`, see
[the Node annotations](upgrades.md#operator-driven-upgrades-from-v240)). A
node without one, such as a node still on v2.7.1, counts as v3 when a
standard cephcsi container has been Ready on it for 2 minutes in its current
boot, and as unknown otherwise; a node that turned Ready less than 5 minutes
ago is waited for. arm64 nodes take no part.

- A move to the older-CPU build happens at once: a plugin may be
  crash-looping. A move back to the standard build waits 10 minutes, so a
  node that reboots does not flip the cluster.
- The plugins roll once, without a restart of `ceph-csi-controller-manager`.
  k4all writes the image into the ConfigMap `rook-ceph/k4all-cephcsi-<tag>`
  and names it in the CSI Drivers (`spec.imageSet`). Cairn's CSI tab shows
  it as chosen by k4all.
- The ClusterConfig's condition `RookCSIImage` says which build runs and
  why: `StandardImage`, `OlderCPUNode`, `NodeLevelUnknown`,
  `NodeLevelPending`, `Override` (a value set; False when `Standard` is
  forced while a node reports below v3), or `ComponentOverride`.

```bash
kubectl get nodes -o custom-columns='NAME:.metadata.name,ARCH:.status.nodeInfo.architecture,LEVEL:.metadata.annotations.k4all\.magesgate\.com/x86-64-level'
kubectl get clusterconfig k4all-cluster-config -o jsonpath='{.status.conditions[?(@.type=="RookCSIImage")].message}'
```

**A workaround of v2.7.0 or v2.7.1** set the image through a component
override of `rook-ceph` (`csi.cephcsi`) or of `ceph-csi-drivers`. While it is
there k4all sets no image (`ComponentOverride`), and the condition says when
Auto would pick the same image: then the override can go.

```bash
kubectl patch clusterconfig k4all-cluster-config --type merge \
  -p '{"spec":{"componentOverrides":{"rook-ceph":{"values":{"csi":{"cephcsi":null}}}}}}'
```

From v2.7.2 the Ceph CSI plugins also log to their container's output
(`kubectl logs`), not to files under `/var/lib/cephcsi`: on SELinux nodes the
unprivileged controller plugins could not create those files, and exited at
their first error line (#122). The release manifest turns the chart's log
rotation off: `log.rotation.enabled: false` in
`operatorConfig.driverSpecDefaults` and in each driver of `ceph-csi-drivers`.
A component override that turns it back on brings the exits back on SELinux
nodes, unless it also makes the controller plugins privileged.

## The crash collector

The crash collector posts the crash dumps of Ceph's daemons to Ceph, so
`ceph crash ls` and Cairn's crash view list them, Ceph raises `RECENT_CRASH`,
and old dumps are pruned after `daysToRetain`. Before v2.7.2 k4all created
the CephCluster with it off.

- A CephCluster created from v2.7.2 has it on, for 30 days.
- On a CephCluster k4all created before, k4all-operator v0.7.0 turns it on
  once, only if `spec.crashCollector.disable` is still the `true` k4all wrote
  and nobody changed it. A value an admin set stays. k4all never touches it
  again.
- Turned on, it posts the dumps already on the nodes, so `RECENT_CRASH` may
  show at once. Archive them in Cairn (or `ceph crash archive-all`). It does
  not hold upgrades.

Turn it off or on in the CephCluster (`spec.crashCollector.disable`), in
Cairn, or with **Turn off** on the Storage page, which patches the
CephCluster and needs `patch` on it.

## Monitoring

Ceph's metrics are always there: the mgr's prometheus module on
`rook-ceph-mgr:9283` and `ceph-exporter` on 9926. From v2.7.2 k4all can hand
them to a Prometheus Operator that runs in the cluster. k4all ships no
Prometheus.

```yaml
spec:
  features:
    rook:
      monitoring:
        enabled: true
        labels:                        # at most 8: what your Prometheus selects by
          release: kube-prometheus-stack
```

Turned on, k4all owns:

- the `rook-ceph` value `monitoring.enabled: true`, which gives Rook the
  rights for its ServiceMonitors;
- in the CephCluster it created, `spec.monitoring.enabled` and
  `spec.labels.monitoring`: Rook then makes ServiceMonitors for the mgr and
  `ceph-exporter`, with those labels;
- the PrometheusRule `rook-ceph/k4all-ceph-alerts`: Rook's own alert rules,
  with the same labels.

A kube-prometheus-stack Prometheus selects only the objects labelled
`release: <its release name>`: without that label it ignores them.

The ClusterConfig's condition `RookMonitoring` says `Enabled`, `Disabled`,
or `PrometheusOperatorMissing` (`monitoring.coreos.com ServiceMonitor and
PrometheusRule are not served: install a Prometheus Operator (k4all ships
none)`), and then k4all creates nothing. Installing a Prometheus Operator
later is enough: k4all applies Rook again. On a CephCluster k4all did not
create, its admins set `spec.monitoring` there.

Turned off, k4all deletes its PrometheusRule, puts the chart value back, and
drops the two CephCluster fields.

## CephFS

From v2.7.2 k4all can create a shared filesystem next to `ceph-rbd`: the
StorageClass `ceph-cephfs`, ReadWriteMany **Filesystem** volumes for apps
that share files. `ceph-rbd` gives block volumes (RWX Block), the kind VM
disks use.

`features.rook.filesystem.enabled`:

| Value | CephFS |
|---|---|
| absent | created with a CephCluster k4all creates from v2.7.2. **Not created on a cluster made before v2.7.2** |
| `true` | created now if it is missing |
| `false` | never created; nothing is deleted |

To turn it on, on a cluster from before v2.7.2 for example:

```bash
kubectl patch clusterconfig k4all-cluster-config --type merge \
  -p '{"spec":{"features":{"rook":{"filesystem":{"enabled":true}}}}}'
```

or **CephFS: On** on the Storage page. k4all creates, once:

- the CephFilesystem `cephfs`: a metadata pool and a data pool on the OSDs
  of `vm-pool`, with its replicas, and two MDS, one active and one on
  standby-replay, each requesting 512 MiB with a 1 GiB limit;
- the StorageClass `ceph-cephfs` (Immediate binding, expansion on) and the
  VolumeSnapshotClass `ceph-cephfs-snapshot`;
- the CephFS CSI driver, which runs while CephFS is wanted or a CephFS
  volume exists, and is never removed while one exists.

**Pods that share a CephFS volume need the same SELinux level.** k4all
nodes run SELinux enforcing, and every pod gets its own categories. When a
pod with another level mounts the volume, the kubelet relabels the whole
volume to that pod's level: the new pod reads and writes, and every pod
already using the volume, on any node, gets `Permission denied`. A
`context=` mount option does not help. Keep every pod that shares a volume
on the same level:

```yaml
spec:
  securityContext:
    seLinuxOptions:
      level: "s0:c123,c456"    # the same in every pod that shares the volume, unique to them
```

The StorageClass's description and the Storage page say so. A volume used
by one pod, or by pods of one level, needs nothing.

## `aws s3 rm` through the Ingress

When you reach a Ceph object store through the cluster's Ingress, `aws s3 rm`
can fail:

```
An error occurred (SignatureDoesNotMatch) when calling the DeleteObject operation
```

`aws s3 rb` then fails too, because the bucket is not empty. The AWS CLI signs
the header `Content-Length: 0` of its delete. A delete signed with that header
works on the store's own Service in the cluster and fails through the Ingress;
one without it works through the Ingress too. Probably Traefik drops the
header; that is not proven. Seen with aws-cli 2.43.7 and Traefik v3.7.20, on
k4all v2.7.4. It was not tried again with Traefik v3.8.2, the one of k4all
v2.8.0.

Two ways work through the Ingress:

- Tell the AWS CLI to use its classic transfer client. This writes it into
  `~/.aws/config`, for the default profile:

  ```bash
  aws configure set default.s3.preferred_transfer_client classic
  ```

- Delete one object with the other command, which does not sign that header:

  ```bash
  aws s3api delete-object --endpoint-url https://<address> --bucket <bucket> --key <key>
  ```

## `MON_DISK_LOW`

Ceph warns when the filesystem of a mon has less than 30 % available. The mon's
data is in `/var/lib/rook`, on the node's root filesystem, next to the container
images. The warning holds the next upgrade (`CephNotHealthy`). Old images are
the usual cause: from v2.8.0 k4all removes them once, a few days after a hop, and
[Disk space and old images](upgrades.md#disk-space-and-old-images) says how to
free the space at once, on older releases too. The warning goes by itself when
there is room.

## Turning Rook off

Turning Rook off is refused while a CephCluster exists; the Storage page
shows the reason and the steps (move or delete what lives on Ceph, in
Cairn, then delete the CephCluster). k4all never wipes disks: before turning
Rook on again, wipe `/var/lib/rook` on every node and the disks the OSDs
used.
