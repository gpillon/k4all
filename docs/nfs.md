# NFS storage

From k4all v2.7.2 (k4all-operator v0.7.0) k4all can use NFS servers you
already run, a Linux server or a NAS, as shared storage. It installs
csi-driver-nfs and makes one StorageClass per server entry. The volumes
are shared filesystems (ReadWriteMany): several pods on several nodes use
the same files, and VMs on them can move live.

k4all does not run an NFS server. The server side is yours, and this page
says what it needs. The **probe** checks a server through its StorageClass
and says what is wrong in plain words, on the k4all addon's Storage page.

## Turn it on

On the k4all addon's Storage page (`/k4all/settings/storage#nfs`, see
[headlamp-plugin.md](headlamp-plugin.md#nfs-servers-v272)), or in the
ClusterConfig:

```yaml
spec:
  features:
    nfs:
      enabled: true
      classes:
        - name: nas                  # the StorageClass
          server: nas.example.lan    # an address, or a name the nodes resolve
          share: /srv/k4all          # the export
```

`enabled: true` installs csi-driver-nfs 4.13.6 in the namespace `csi-nfs`.
Without Virtualization or Rook, it also installs the snapshot controller.
Each entry of `classes` becomes a StorageClass named after it, at most 32.

| Field | Default | What it is |
|---|---|---|
| `name` | | the StorageClass's name: a DNS label, not `topolvm-provisioner`, `ceph-rbd` or `ceph-cephfs` |
| `server` | | the server's address, or a name every node resolves. It cannot change |
| `share` | | the export path, from `/`. It cannot change |
| `nfsVersion` | `"4.1"` | `"4.1"`, `"4.2"` or `"4.0"`; see [SELinux labels](#selinux-labels-and-nfs-42) |
| `mountOptions` | none | extra mount options, one per item; not `nfsvers=`, `vers=`, `sec=krb5*` or `context=` |
| `subDir` | the driver's: one folder per volume, named after its PersistentVolume | the folder of each volume under the share, from `${pvc.metadata.namespace}`, `${pvc.metadata.name}` and `${pv.metadata.name}`. It must hold `${pv.metadata.name}`, or both pvc fields |
| `reclaimPolicy` | `Delete` | `Delete` or `Retain` |
| `onDelete` | `delete` | what the driver does with a deleted volume's folder: `delete`, `retain`, or `archive` (renamed `archived-<folder>`) |
| `mountPermissions` | `"0"` | the mode of a new volume's folder, in octal; `"0"` leaves it as the server makes it |
| `defaultForVMs` | `false` | the default class of VM disks (KubeVirt's `storageclass.kubevirt.io/is-default-virt-class`); one entry at most |
| `cloneStrategy` | CDI's choice | CDI's clone strategy for the class: `copy` or `csi-clone` |

In YAML, quote the versions and the mode (`"4.1"`, `"0775"`): unquoted they
are numbers, and the API server refuses them.

## What k4all makes

For each entry, in `csi-nfs` and as the field manager `k4all-operator`:

- the StorageClass, on `nfs.csi.k8s.io`. Its volumes mount with
  `nfsvers=<nfsVersion>`, `hard`, then the entry's own options;
- the Secret `<name>-mount-options`, which the StorageClass names;
- once, the VolumeSnapshotClass `nfs`, when the snapshot API is served. A
  snapshot is an archive of the volume's folder that the driver keeps on the
  same server. An edit or a delete of yours stays.

k4all owns every field of these StorageClasses and Secrets: change them on
the Storage page or in the ClusterConfig, not in another console. A value
changed by hand comes back. They carry the label
`k4all.magesgate.com/component: csi-driver-nfs` and the annotation
`k4all.magesgate.com/nfs-class`. A StorageClass of `nfs.csi.k8s.io` that k4all
did not make is left alone, and an entry whose name is already a StorageClass
k4all did not make is skipped (the component's message says so).

CDI sees each class as ReadWriteMany Filesystem storage, so a VM disk on it
can move live, and Hangar offers the class as a shared datastore.

## What the server needs

- **NFSv4**, 4.1 by default. NFSv3 is not supported, and neither is
  Kerberos (`sec=krb5*`).
- **TCP port 2049 open to every node.** NFSv4 needs no other port. The
  nodes mount from their own addresses (the driver's node plugin runs on the
  host network), so an export limited by address must allow every node's.
- **Numeric owners.** Files keep the user and group numbers the apps write,
  as they are. See [Numeric owners](#numeric-owners).
- **Root not squashed** for the nodes. See [Root squash](#root-squash).
- **No SELinux labels on NFS 4.2.** See
  [SELinux labels](#selinux-labels-and-nfs-42).

### A Linux server (knfsd)

```bash
sudo dnf install nfs-utils          # Fedora; on Debian and Ubuntu: apt install nfs-kernel-server
sudo systemctl daemon-reload        # on Fedora, else rpc.mountd may stop and NFSv4 mounts hang
sudo mkdir -p /srv/k4all
echo '/srv/k4all 192.0.2.0/24(rw,sync,no_subtree_check,no_root_squash)' | sudo tee -a /etc/exports
sudo systemctl enable --now nfs-server
sudo exportfs -ra
sudo firewall-cmd --permanent --add-service=nfs && sudo firewall-cmd --reload   # with firewalld
```

`192.0.2.0/24` stands for your nodes' network. knfsd keeps numeric owners by
default: `cat /sys/module/nfsd/parameters/nfs4_disable_idmapping` says `Y`.
Leave out `security_label` from the export.

### A NAS

The names of the settings differ between versions; the probe says whether
the result is right.

- **TrueNAS**: in the NFS service, turn NFSv4 on and also *NFSv3 ownership
  model for NFSv4* (numeric owners). In the share, allow the nodes' network,
  and set *Maproot User* to root and *Maproot Group* to root (or wheel).
- **Synology**: in File Services, turn NFS on with NFSv4.1. In the shared
  folder's NFS permissions, add a rule for the nodes' network with
  read/write, *Squash: No mapping* and security `sys`.

## The probe

k4all checks each server through its own StorageClass, the way a volume
uses it:

1. a TCP connection to the server's port 2049, from the operator;
2. a small ReadWriteMany claim of the class in `csi-nfs`, given 150 seconds
   to bind;
3. a pod on one node, root without privileges, makes a file and changes its
   owner to 4242:4243; a pod on a second node, root without any capability,
   reads the owner and the SELinux context back and removes the file. On a
   single node, one pod does it all.

Then the claim is deleted, and the driver removes its folder. The result is in the ClusterConfig, and the Storage
page says it in words:

```bash
kubectl get clusterconfig k4all-cluster-config -o jsonpath='{.status.features.nfs}' | jq
```

| Result | What it means | What to do |
|---|---|---|
| `reachable: false` | the server does not answer on port 2049; no volume was made | check the address, the firewall, and that NFSv4 is on |
| `owners: numeric` | the owner came back as written, on every node | nothing: this is what k4all needs |
| `owners: names` | the server maps owners to names: the chown failed (`EINVAL`), or reads back as nobody | give the server numeric owners, [below](#numeric-owners) |
| `owners: squashed` | root is squashed: the chown failed (`EPERM`), and the file belongs to 65534 | turn root squash off for the nodes, [below](#root-squash) |
| `owners: broken` | something else failed; the message names the step and the error | read the message |
| `labeledNFS: true` | the server exports SELinux labels | use NFS 4.1, [below](#selinux-labels-and-nfs-42) |

A probe runs when an entry is added, or changed in how its volumes are made
or mounted (the reclaim policy, `onDelete`, `subDir`, the mode, the version,
the mount options). An unreachable server is not tried again by itself.
After you fixed the server, ask for a new probe: **Probe now** on the
Storage page, or

```bash
kubectl annotate clusterconfig k4all-cluster-config k4all.magesgate.com/nfs-probe=nas --overwrite   # names, comma-separated
```

The operator removes the annotation once the probes have started.

### Numeric owners

An NFSv4 client and server can send owners as numbers or as names
(`user@domain`). k4all needs numbers. Containers run as numeric users that
neither side knows by name: with names, every file reads as nobody (65534)
and every `chown` fails with `Invalid argument`. v2.7.2 has no setting for
the nodes' idmap domain, and on knfsd a shared domain fixes the reads only.

- knfsd sends numbers by default, with `sec=sys`. If
  `/sys/module/nfsd/parameters/nfs4_disable_idmapping` says `N`, set it back:
  `echo Y | sudo tee /sys/module/nfsd/parameters/nfs4_disable_idmapping`,
  and for the next boots `options nfsd nfs4_disable_idmapping=Y` in
  `/etc/modprobe.d/nfsd.conf`. Then restart the server.
- On a NAS, look for an NFSv4 setting that keeps NFSv3's ownership, or
  numeric IDs.

### Root squash

Many NAS exports squash root by default: what root writes belongs to nobody,
and root may not change owners. Apps that start as root and then hand their
files to another user (most databases, many images) fail, and owners are
lost. Turn root squash off for the nodes: `no_root_squash` on knfsd,
*Maproot* root on TrueNAS, *No mapping* on Synology.

Root on a node is then root on the export. Allow only the nodes' addresses
in the export.

### SELinux labels and NFS 4.2

k4all nodes run SELinux enforcing, and every pod gets its own categories.

- **NFS 4.1**, the default: files on NFS have the type `nfs_t`, which
  containers and KubeVirt's VMs may use (`virt_use_nfs`, on in the image).
  Nothing is relabelled, so pods of any level share a volume.
- **NFS 4.2** works the same against a server that exports no labels, most
  NAS and knfsd without `security_label`. Against a server that exports
  labels, CRI-O relabels the volume for each pod that starts, and the pods
  that use it already lose access. A volume used by one pod works, VM disks
  included, but nothing keeps a class to one pod per volume. So the probe
  flags such a server (`labeledNFS: true`), and the addon says to use 4.1.
- The server's filesystem decides, not the export: the exports of one
  filesystem share one mount on the node, and the first one mounted decides
  whether there are labels.
- `context=` is refused in `mountOptions`: csi-driver-nfs's node plugin did
  not apply it in the tests.

## The hard-mount trap

k4all mounts NFS `hard`. While the server does not answer, I/O on its
volumes waits instead of failing: the pods that use them hang, the nodes
do not. A pod on such a volume does not stop, and its node's drain waits for
it. Everything goes on by itself once the server is back.

- Do not add `soft`: a soft mount returns I/O errors to the apps when the
  server is slow, and data they wrote can be lost.
- The probe tries port 2049 before it makes a volume, so a wrong address
  leaves no mount behind.
- The kernel keeps its NFS state per server address. A server that went away
  while volumes were being made can leave hard mounts in the driver's
  controller, and new mounts to the same address then hang, even to a new
  server there. Restart the controller:
  `kubectl -n csi-nfs rollout restart deployment csi-nfs-controller`. If new
  mounts still hang, look for the old mounts on the nodes
  (`findmnt -t nfs4`) and unmount them lazily (`sudo umount -l <path>`).

## Changing and removing an entry

- `server` and `share` cannot change. To use another server or export, add a
  new entry. Moving volumes between classes comes in a later release.
- Changing `subDir`, `reclaimPolicy`, `onDelete` or `mountPermissions`
  recreates the StorageClass. Its volumes are not touched, and the class's
  CDI StorageProfile is saved and put back.
- Changing `nfsVersion` or `mountOptions` changes the StorageClass in place,
  for new volumes. Existing volumes keep their options until they are made
  again; `persistentVolumesOtherOptions` in the status counts them.
- Removing an entry deletes its StorageClass and Secret. Its volumes keep
  working, and the status keeps the entry, with `inSpec: false`, while they
  exist. New volumes can no longer use the class.
- The entry that is the default StorageClass cannot be removed: pick another
  default first.
- Turning NFS off is refused while a PersistentVolume or a
  VolumeSnapshotContent of `nfs.csi.k8s.io` exists, from k4all's classes or
  others. The message lists them.

## The default StorageClass

`spec.storage.defaultClass` names the class of the claims that name none:
`topolvm-provisioner`, `ceph-rbd`, or an NFS entry. Left out, TopoLVM stays
the default, as before v2.7.2.

```yaml
spec:
  storage:
    defaultClass: nas
```

k4all marks the new default before the old one gives it up, so the cluster
always has one. A class that does not exist yet (`ceph-rbd` before Rook
makes it, an NFS entry with NFS off) leaves the default where it is until it
does, and the `topolvm` component's message says so. Another StorageClass
marked as the default by someone else stays marked: Kubernetes then uses the
newest one, and the Storage page warns.

## Not in v2.7.2

- an ID mapping setting for servers that send names;
- NFSv3 and Kerberos;
- moving a volume from one StorageClass to another (a later release);
- an NFS server from k4all's own Ceph.
