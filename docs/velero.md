# Backups with Velero

k4all can back up the cluster with [Velero](https://velero.io): namespaces
with their objects, the data of their volumes, and virtual machines with
their disks. It is optional: `features.velero.enabled: true` installs

- Velero, in the namespace `velero`, with the plugin for S3 storage (Ceph's
  object store, MinIO, AWS and other S3 services) and, with Virtualization,
  KubeVirt's plugin for VMs;
- the CSI snapshot controller, if Virtualization, Rook or NFS have not
  installed it already;
- [Cellar](https://github.com/kalik1/cellar), the backup console in
  Headlamp, and its roles.

Velero then waits for a place to keep backups, a **storage location**, that
you add in Cellar. k4all creates none; see [Where backups go](#where-backups-go).

## Turn it on

On the k4all addon's **Backups** page (`/k4all/settings/backup`, see
[headlamp-plugin.md](headlamp-plugin.md#backups)), or in the ClusterConfig:

```yaml
spec:
  features:
    velero:
      enabled: true
      nodeAgent: true                 # the default
      defaults:
        volumeMethod: SnapshotAndCopy # the default with the node agent
        backupTTL: 720h               # Velero's default: 30 days
```

| Field | Default | What it is |
|---|---|---|
| `enabled` | off | install Velero and Cellar |
| `nodeAgent` | `true` | Velero's node agent on every node, which copies the data of volumes to the storage location. Without it a backup keeps volumes only as snapshots |
| `defaults.volumeMethod` | `SnapshotAndCopy` with the node agent, `Snapshot` without it | what a backup does with its volumes, unless the backup or its schedule says otherwise ([below](#volume-methods)) |
| `defaults.backupTTL` | Velero's 30 days | how long a backup that sets no lifetime is kept, as hours and minutes: `720h` is 30 days, `168h` a week. There is no unit for days |

`SnapshotAndCopy` and `FileCopy` need the node agent: the API server refuses
them with `nodeAgent: false`. A change of `defaults` restarts the Velero
server, and Velero marks a backup or a restore running at that moment as
failed: change them when nothing runs.

Everything else is done in Cellar: where backups go, what to back up and how
often, restores.

## Volume methods

A backup always saves the Kubernetes objects of what it backs up, in the
storage location. For the data of each volume it does one of three things:

| Method | In the addon | What it keeps |
|---|---|---|
| `SnapshotAndCopy` | Snapshot, then copy out of the cluster | A CSI snapshot of the volume, then the node agent copies the snapshot's data to the storage location and deletes the snapshot. A real backup: consistent at the moment of the snapshot, and it outlives the cluster. The default |
| `Snapshot` | Snapshot only | A CSI snapshot, kept in the volume's own storage. Fast to take and to restore, but only the objects go to the storage location: the data stays where the volume is ([below](#snapshots-per-storage)) |
| `FileCopy` | File copy | The node agent reads the files of the volume through the pod that mounts it, and copies them to the storage location, without a snapshot. For storage without snapshots. The files are read while the apps write, so not at one point in time; volumes that no running pod mounts are skipped, and block volumes (VM disks) cannot be copied this way |

Cellar can choose the method per backup, per schedule and per volume, for
example hourly snapshots kept a day next to a nightly snapshot and copy kept
30 days.

## Snapshots per storage

A snapshot needs a VolumeSnapshotClass of the volume's CSI driver. k4all
makes one for each of its storages, once, and then leaves it to you:

| StorageClass | VolumeSnapshotClass | Where a snapshot lives |
|---|---|---|
| `topolvm-provisioner` (the default) | `topolvm-provisioner-snapshot` | a thin snapshot in the same volume group of the same node |
| `ceph-rbd` | `ceph-rbd-snapshot` | in the same Ceph pool |
| `ceph-cephfs` | `ceph-cephfs-snapshot` | in the same CephFS |
| an NFS server | `nfs` | an archive of the volume's folder, on the same server |

So a snapshot alone is not a backup: a TopoLVM snapshot is lost with its
node's disk, a Ceph snapshot with the Ceph cluster, an NFS one with the
server. It protects from mistakes, such as a deleted namespace or a bad
upgrade of an app, not from losing the storage. `SnapshotAndCopy` starts
from the same snapshot and copies it out.

By default Velero picks, for each driver, the VolumeSnapshotClass with the
label `velero.io/csi-volumesnapshot-class`. k4all makes its classes with that
label. For one without it, such as one of your own or one that a release
before v2.7.5 made, use **Mark for Velero** in Cellar.

## Where backups go

A storage location is an S3 bucket. Add it in Cellar, with its credentials,
which Cellar writes into a Secret and never shows again. Where it is decides
what a backup survives:

- **Outside the cluster** (MinIO on another machine, a NAS with S3, AWS or
  another S3 service): the backups outlive the cluster. This is the one to
  have.
- **On the cluster's own Ceph** (Rook's object store): fine for restoring a
  namespace or going back after a mistake, but lost with the cluster.

Cellar says which kind each location is. For Ceph's object store and MinIO
it also sets what the S3 plugin needs there: a `region`, and
`checksumAlgorithm: ""`.

## Virtual machines

With Virtualization on, Velero also runs KubeVirt's plugin. A backup of a VM
then takes the VM with its disks, its DataVolumes and its running pod
together, and KubeVirt freezes the guest's filesystems around the snapshot
(its own backup hook on the VM's pod). VM disks on `ceph-rbd` are block
volumes: back them up with snapshots (`SnapshotAndCopy` or `Snapshot`), not
with file copy.

### Restoring a stopped VM, or a volume that nothing uses

`topolvm-provisioner` gives a volume its node only when a pod uses it. With
`SnapshotAndCopy`, Velero waits for that pod before it writes the data back.
The pod of a running VM uses its disks, so they are restored by themselves.
The disk of a VM that was stopped at the backup, and a volume that no pod
uses, wait: the restore stays in `WaitingForPluginOperations`, and Velero's
node agent logs `Waiting for target PVC to be consumed`.

While it waits, the node agent that took that disk does no other work. Other
volumes of the same restore whose data goes to that node wait too, also the
disk of a running VM. Which node agent takes a disk is chance.

To go on, start the stopped VM while the restore runs, and give a volume
that nothing uses a pod that mounts it. The restore then ends by itself, and
you can stop the VM again.

Velero waits 30 minutes for each volume that nothing uses, and those that
the same node agent takes wait one after the other: two of them on one node
are an hour. Then the restore ends `PartiallyFailed`, without the data of
these volumes (`error to wait target PVC consumed`), and only then the
volumes that waited behind them are written. More copies at once
(`loadConcurrency` in the node agent settings) do not shorten this.
Starting the VM after that does not help: its disk is empty and its claim
stays Pending. Delete what that restore made and restore again; the backup
is not harmed. Backups are not affected, and a restore from a
`Snapshot` only backup does not wait.

Do not use **Ignore delayed binding** (`restorePVC.ignoreDelayBinding`, in
Cellar's node agent settings) for this on TopoLVM. Velero then chooses a
node for each disk on its own, and the disks of one VM can land on different
nodes: the restore says Completed with no error, and the VM cannot start
(`didn't match PersistentVolume's node affinity`). With one disk per VM it
works.

This is Velero's behaviour with a storage class that binds at first use.

KubeVirt's plugin image is published for amd64 only. Velero loads it only
with Virtualization on; then the k4all-operator runs Velero's server on
amd64 nodes, and on a cluster with no amd64 node leaves the plugin out (no
VM backups there). The operator looks at the nodes when it applies
Velero: an amd64 node that joins a cluster of arm64 nodes brings the plugin
back only at the next apply of the component (a change of the ClusterConfig
or of the release manifest).

The chart gives the same node selector to Velero's server and to the job
that applies Velero's CRDs before each install or upgrade. With
Virtualization on and every amd64 node tainted or unschedulable (an amd64
control plane with NoSchedule and arm64 workers), that job stays Pending:
Velero's apply fails after 10 minutes, then retries. To lift the pin, set
the component override `nodeSelector: null` (the plugin stays);
`{"nodeSelector": {"kubernetes.io/arch": null}}` does not remove it, because
Helm keeps the key.

## What k4all owns, and what Cellar owns

k4all owns Velero's installation: the chart, its version, the node agent,
the plugins, and the server's defaults above. Cellar owns every Velero object
(storage locations, schedules, backups, restores) and the ConfigMaps Velero
reads; on a k4all cluster it shows k4all's settings read-only, with a link to
the addon ([ADR-0014](adr/0014-k4all-installs-velero-cellar-owns-its-objects.md)).

Velero does not start without some of those ConfigMaps, so k4all creates four
of them in the namespace `velero`:

| ConfigMap | It starts with |
|---|---|
| `velero-node-agent` | file copy runs privileged, and `ceph-cephfs` snapshots are read as they are ([below](#selinux)) |
| `velero-repo-maintenance` | the last 3 maintenance jobs are kept |
| `velero-backup-repository` | Velero's defaults |
| `velero-global-volume-policies` | no policy |

k4all never changes one that exists: they are Cellar's. When one is deleted,
k4all makes it again as it was at the start, and your settings in it are gone.

Velero needs one minor at a time to upgrade; k4all's releases pin its
version and follow that.

## SELinux

k4all nodes run SELinux enforcing. What Velero needs for it, k4all sets:

- The node agent is privileged. It reads the volumes of the node's pods
  under `/var/lib/kubelet/pods`, which a container may not otherwise read.
- File copy runs each volume's copy in a pod of its own, privileged too
  (`privilegedFsBackup` in the node agent's ConfigMap).
- The namespace `velero` allows privileged pods (Pod Security
  `privileged`).

A snapshot copy runs in a pod of its own that mounts a volume made from the
snapshot; it runs as root, and is not privileged. For `ceph-cephfs` that
volume is read-only (`backupPVC` in the node agent's ConfigMap): ceph-csi
then serves the snapshot as it is instead of cloning the whole volume, and
the pod, which cannot relabel a read-only volume, runs as `spc_t`.

## Cellar

Cellar is the console of Velero in Headlamp (`/backup`), from the same
release as its roles:

| Role | Can |
|---|---|
| `cellar-viewer` | see backups, schedules, restores and locations; never a Secret |
| `cellar-operator` | also back up now |
| `cellar-admin` | also restore, delete a backup, add and change storage locations and their credentials, schedules, policies, the node agent's settings, and mark snapshot classes for Velero |

Bind `cellar-viewer` and `cellar-operator` with a ClusterRoleBinding, and
also bind `cellar-viewer-velero-ns` with a RoleBinding in the namespace
`velero`: it reads the ConfigMaps Velero uses there (volume policies,
resource modifiers, node agent settings). Bind `cellar-admin` with a
RoleBinding in `velero` only, never cluster-wide (it reads the location
Secrets there), together with a ClusterRoleBinding of `cellar-operator` and
`cellar-admin-cluster`. `cellar-cluster.yaml` ends with examples.

**Give `cellar-admin` only to people who may administer the whole cluster.**
Velero's server is a cluster administrator, and it does what this role asks:
a restore can make any object in any namespace, and hooks run commands in the
pods.

The admin token can do everything. Cellar works without k4all too.

## How it is doing

The ClusterConfig's condition `VeleroReady` says whether Velero can back up:

| Reason | Status | Meaning |
|---|---|---|
| `Ready` | True | the server runs, the node agents are ready, every storage location is available |
| `SomeStorageLocationsUnavailable` | True | backups go to the locations that are available; the message names the others |
| `NoStorageLocation` | False | Velero runs, with no storage location yet: add one in Cellar |
| `StorageLocationsUnavailable` | False | no location is available; the message has Velero's reason for each |
| `NodeAgentsNotReady` | False | the node agent runs on fewer nodes than it should |
| `ServerUnavailable` | False | the Velero server is not available |
| `VeleroInstalling` | False | Velero is not installed yet |
| `InstallFailed` | False | Velero's install or upgrade failed; the message says why. k4all-operator tries again, waiting longer each time |
| `NotManaged` | False | the release's `velero` component is `Unmanaged` or `Removed`: k4all neither installs nor checks it |
| `NotInRelease` | False | the cluster's release does not list Velero: upgrade the cluster |
| `UninstallRefused` | False | Velero is turned off but stays installed while a backup or a restore runs; the message says what runs |
| `VeleroUninstalling` | False | Velero is turned off and is being uninstalled, or its uninstall waits for another component, or failed and is tried again |
| `CheckFailed` | Unknown | k4all could not read Velero's objects |

```bash
kubectl get clusterconfig k4all-cluster-config \
  -o jsonpath='{.status.conditions[?(@.type=="VeleroReady")]}'
```

## Turning it off

Turning Velero off is refused while a backup, a restore or a copy of volume
data runs, and while a backup is being deleted. The switch on the Backups page
says so, and Velero goes once that has ended. When something is stuck, the
message says how to go on. Cellar goes
with it. The namespace `velero` stays, with Velero's CRDs, what Cellar made
there (storage locations, schedules, backups), the storage locations'
credentials Secrets and Velero's ConfigMaps; every backup in the storage
locations stays too. Turned on again, Velero finds them.

The refusal shows on the Backups page and in `VeleroReady` about a minute
after the switch: the operator first applies the other components again.

## Good to know

- **A snapshot is crash-consistent**: it holds what the disk held at that
  moment, as after a power cut. Data an app had not written to disk yet is
  missing. For databases, use their own dumps or Velero hooks that flush
  first (Cellar sets them); for VMs, the guest agent freezes the file
  systems.
- **A restore writes as fast as the disk allows.** On a small host where
  etcd shares the disk with the volumes, a big restore can slow etcd down
  enough for the controllers to restart. Restore outside busy hours, or
  limit the data mover pods in Cellar (Data movement, Node agent settings,
  `podResources`).
- **A TopoLVM snapshot restores only on its node.** Snapshot only keeps the
  data in the node's volume group, so the restored volume is made there,
  and a pod that cannot run on that node stays Pending. Snapshot and copy
  restores anywhere.
- **With CloudNativePG installed, `kubectl get backup` lists CNPG's
  backups.** Write `kubectl get backups.velero.io -n velero`.
- **`kubectl exec deploy/velero` may land in a node agent pod** (the chart's
  selector matches both). Pick the server by its label:
  `kubectl -n velero exec $(kubectl -n velero get pod -l name=velero -o name) -c velero -- /velero backup get`.
- **The data mover's cache** lives under the node's `/var` and is given
  back to thin or copy-on-write disks only by the weekly fstrim.
