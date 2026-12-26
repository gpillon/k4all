# TopoLVM and its thin pool

TopoLVM makes the volumes of the default StorageClass, `topolvm-provisioner`.
A volume is a thin logical volume in `vg_data/thin-pool`, on one node. This
page is about the room in that pool: what takes it, how to see it, and what to
do before it is full. When it is full, the volumes on that node get I/O errors.

## Two numbers for free space

- **What TopoLVM hands out.** The sizes of the volumes on a node can add up to
  4 times the size of its pool (`overprovision-ratio: 4.0` in the release
  manifest). The scheduler looks at what is left of this number.
- **What is in the pool.** A volume takes room when something writes to it, not
  when it is made. Only this number says whether the pool is full.

So TopoLVM can still make volumes on a node whose pool is almost full. `df`
does not show it either. k4all does not warn: the preflight of a hop looks only
at the pool under `/sysroot` and `/var` (`maxThinPoolPercent`), which on a node
installed with 2.x is not this one.

Do not raise the ratio (in `componentOverrides.topolvm`) to get more room. It
changes only the first number: in the lab, with a ratio of 50, a node with a
pool of 12 GiB offered more than 500 GiB.

## See the real use

On the node:

```bash
sudo lvs -o lv_name,lv_size,data_percent,metadata_percent vg_data
```

In the line of `thin-pool`, `Data%` and `Meta%` are the use of the pool. In the
line of a volume, `Data%` is how much of its own size the volume takes. To see
which volume it is, and on which node:

```bash
kubectl get logicalvolumes.topolvm.io \
  -o custom-columns=PV:.spec.name,NODE:.spec.nodeName,LV:.status.volumeID,SIZE:.spec.size
```

## A cloned or uploaded disk takes its full size

When CDI copies a VM disk to a TopoLVM volume, it writes every block of it, also
the empty ones. A disk of 10 GiB then takes 10 GiB of the pool, even when the
guest uses 1 GiB. By default CDI makes a block volume on TopoLVM, and clones
with such a copy.

Seen in the lab on k4all v2.7.2 (CDI v1.66.1): a clone of a 10 GiB disk filled a
pool of 12 GiB, and failed with an I/O error. CDI tries to leave the empty
blocks out, but a thin volume does not support how it asks, so CDI writes zeros
(`Error zeroing range in destination file` in its log). CDI v1.67.0, the one of
k4all v2.8.0, has the same code. An upload (`virtctl image-upload`) was not
measured. A raw image goes through that same code: count the full size for every
upload.

What did not take the full size, in the same lab:

- a clone to `ceph-rbd`;
- a copy with `dd conv=sparse`, in a pod with both volumes, to a new TopoLVM
  volume. A 10 GiB disk took 10% of its size.

## What to do

**Before a clone or an upload**, look at `Data%` of the pool on the node that
gets the disk. The free part must be larger than the full size of the disk.
Else use another node or another StorageClass, or make room first.

**To make room:**

- Delete the volumes you do not need. With the reclaim policy `Delete` (the
  default), the room comes back at once. The lab's full pool went back to 17%
  when the failed clone was deleted.
- Trim a VM's disk from inside the guest: `sudo fstrim -av` on Linux. This gives
  back the empty blocks that a clone wrote. KubeVirt passes the trim on, unless
  the disk was preallocated. This follows from the code of KubeVirt; it was not
  tried after a clone.
- The filesystems that pods use are trimmed once a week, from v2.7.2.
  `sudo systemctl start fstrim.service` on the node does it now. It does not
  reach into a VM's block volume.

**To make the pool larger**, give the volume group another disk. This is LVM's
own way; it was not tried in the lab. A thin pool cannot shrink again, and
`pvcreate` erases the disk: check its name first.

```bash
sudo pvcreate /dev/<disk>
sudo vgextend vg_data /dev/<disk>
sudo lvextend -l +100%FREE vg_data/thin-pool
```

## What k4all does with its class and its pods

- From v2.6.5 TopoLVM's `topolvm-node` waits for lvmd's socket (init
  container `wait-for-lvmd`) instead of crash-looping on a node that joins or
  boots. The v2.6.5 manifest sync re-applies TopoLVM with the same chart:
  `topolvm-node` restarts once on every node, one node at a time; lvmd does
  not restart. A `componentOverrides.topolvm` that sets
  `node.lvmdEmbedded: true` must also set `node.initContainers: []`.
- From v2.6.6 (k4all-operator v0.5.6), when the operator recreates the
  `topolvm-provisioner` StorageClass for a new `volumeBindingMode` (a
  `componentOverrides.topolvm`, or TopoLVM switched from Unmanaged to
  Managed), it saves the spec of the class's CDI StorageProfile
  (`cloneStrategy`, `claimPropertySets`, ...) in the ConfigMap
  `topolvm-system/topolvm-storageprofile-saved` and puts it back on the
  profile CDI creates for the new class. Recreations done by older
  operators are not covered: see the next item.
