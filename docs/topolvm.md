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

Do not raise the ratio (in `componentOverrides.topolvm.values`) to get more room. It
changes only the first number: with a ratio of 50, a node with a pool of 12 GiB
offers about 600 GiB, and still has 12.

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

CDI tries to leave the empty blocks out, but a thin volume does not support how it
asks, so CDI writes zeros (`Error zeroing range in destination file` in its log).
When the pool fills up meanwhile, the clone fails with an I/O error. Count the full
size for an upload (`virtctl image-upload`) too.

These take only what the disk really uses:

- a clone to `ceph-rbd`;
- a copy with `dd conv=sparse`, in a pod with both volumes, to a new TopoLVM
  volume.

## What to do

**Before a clone or an upload**, look at `Data%` of the pool on the node that
gets the disk. The free part must be larger than the full size of the disk.
Else use another node or another StorageClass, or make room first.

**To make room:**

- Delete the volumes you do not need. With the reclaim policy `Delete` (the
  default), the room comes back at once. A clone that failed keeps its room until
  you delete it.
- Trim a VM's disk from inside the guest: `sudo fstrim -av` on Linux. This gives
  back the empty blocks that a clone wrote. KubeVirt passes the trim on, unless
  the disk was preallocated.
- The filesystems that pods use are trimmed once a week.
  `sudo systemctl start fstrim.service` on the node does it at once. It does not
  reach into a VM's block volume.

**To make the pool larger**, give the volume group another disk. This is LVM's
own way, and no test of k4all covers it. A thin pool cannot shrink again, and
`pvcreate` erases the disk: check its name first.

```bash
sudo pvcreate /dev/<disk>
sudo vgextend vg_data /dev/<disk>
sudo lvextend -l +100%FREE vg_data/thin-pool
```

## When you change the class or the chart

`componentOverrides.topolvm.values` in the ClusterConfig changes the values of TopoLVM's chart. A list in it takes the
place of the whole list of the release.

- **The class is made again when its `volumeBindingMode` changes**, also when TopoLVM goes from `Unmanaged` to
  `Managed`. Volumes stay. CDI makes a new StorageProfile for the class, and k4all puts the `spec` of the old one back
  (`cloneStrategy`, `claimPropertySets` and the others). Until then it is in the ConfigMap
  `topolvm-system/topolvm-storageprofile-saved`.
- **With an embedded lvmd, take the init container away too.** `topolvm-node` waits for the socket of lvmd at its start,
  and with an embedded lvmd that socket never comes:

  ```yaml
  spec:
    componentOverrides:
      topolvm:
        values:
          node:
            lvmdEmbedded: true
            initContainers: []
  ```
