# Virtualization

For who runs virtual machines on k4all: how to turn it on, whether the VMs use the CPU's own virtualization or run in
software, who sets KubeVirt's settings, what happens to VMs in an upgrade, and what turning it off does.

## Turn it on

- at the installation: **Enable KubeVirt (virtualization)** on the K4All screen, or `--virt` in a kickstart;
- later: the **Virtualization** page of the k4all addon;
- or in the ClusterConfig:

  ```yaml
  spec:
    features:
      virt:
        enabled: true
  ```

The operator then installs:

| What | For | To leave it out |
|---|---|---|
| KubeVirt, CDI and `virtctl` | the VMs, and their disks | |
| Hangar | the console for VMs, in Headlamp | |
| Hangar's node agent | the Hardware tab, and PCI passthrough. It is a privileged pod on each node | `features.virt.hangar.nodeAgent: false` |
| Hangar's guest bridge | the Files tab, the remote desktop, and most of the Guest tab: see [guest-bridge.md](guest-bridge.md) | `features.virt.hangar.guestBridge: false` |
| the snapshot controller | snapshots of disks | |
| the metadata service, only with `features.virt.metadata.enabled: true` | cloud-init data, SSH keys and tokens for a VM on `169.254.169.254`: see [Virtualization settings](headlamp-plugin.md#virtualization-settings-v270) | `features.virt.metadata.enabled: false` |

The installer sets the metadata service to `true`. A cluster from before v2.7.0 has it off until somebody turns it on.
Not every VM gets it: with the scope `Labelled` only one with the label `k4all.magesgate.com/metadata: enabled`, and none
in a namespace that enforces PodSecurity `baseline` or `restricted`.

`virtctl` is on one control plane: see [virtctl](install.md#virtctl).

## KVM or emulation

A VM is fast when the node gives it KVM, the virtualization of the CPU. Without KVM it runs in software, which is much
slower. `features.virt.emulation` decides for the whole cluster:

| Value | What it does |
|---|---|
| `auto` (the default) | the nodes decide. When a node offers KVM, emulation is off. When no node does, emulation is on |
| `"true"` | emulation is on for all VMs, also on nodes with KVM |
| `"false"` | emulation is off: a VM starts only on a node with KVM |

- **With some nodes that have KVM and some that have not, `auto` starts VMs only on those that have it.** To use the
  others too, set `"true"`: then no VM uses KVM.
- `auto` waits before it changes: 30 seconds once a node offers KVM, 10 minutes once no node does. So on a new cluster
  without KVM, a VM that you start in the first 10 minutes stays Pending, with `devices.kubevirt.io/kvm` in its events.
  Restart it after that.
- A change is for VMs that start after it. A running VM stays as it is.
- k4all owns the field `useEmulation` of the KubeVirt CR, and puts back a change made there.

Which nodes offer KVM:

```bash
kubectl get nodes -o custom-columns='NAME:.metadata.name,KVM:.status.allocatable.devices\.kubevirt\.io/kvm'
```

A node with KVM shows a number, such as `1k`. One without shows `0`, or `<none>` while KubeVirt does not run there. On a
real machine, look for the virtualization setting (VT-x, AMD-V) in its firmware. When the node is a VM itself, its host
must allow nested virtualization.

## Who sets KubeVirt's settings

| Setting of the KubeVirt CR | Who |
|---|---|
| feature gates | you, Hangar and k4all together. k4all adds `features.virt.kubevirt.featureGates` and takes away `disabledFeatureGates`. It keeps every other gate that it finds |
| `vmStateStorageClass`, for the EFI variables and the TPM of VMs | `features.virt.kubevirt.vmStateStorageClass` when it is set, else the CR, else the default StorageClass |
| `useEmulation` | k4all, as above |
| `workloadUpdateStrategy` | k4all: `LiveMigrate`, see [VMs in an upgrade](#vms-in-an-upgrade) |
| `uninstallStrategy`, and `infra.nodePlacement`, which prefers control planes | k4all |
| `cpuModel` | Hangar, or you |
| `permittedHostDevices` | Hangar, when you map a device there, or you |
| `evictionStrategy`, `vmRolloutStrategy` | you. Without a value KubeVirt takes `None` and `LiveUpdate` |
| every other field that KubeVirt's own CR does not set | you. k4all does not touch it |

A gate that you take away from the CR stays away, unless `features.virt.kubevirt.featureGates` names it: then take it
away there. One in `disabledFeatureGates` is taken away again when somebody adds it to the CR. Of CDI's gates,
`HonorWaitForFirstConsumer` always comes back. The addon shows each gate and who set it.

Before v2.6.6 each apply of KubeVirt removed the gates of others. A gate that was lost there does not come back: set it
again.

## Where the disks are

A disk of a VM is a PVC. Its StorageClass decides whether the VM **can** move live. Whether it does so in a drain is its
[`evictionStrategy`](#vms-in-an-upgrade).

| StorageClass | Where the disk is | Can the VM move live |
|---|---|---|
| `topolvm-provisioner`, the default | on one node: see [topolvm.md](topolvm.md) | no. When that node reboots, the VM is down until it is back |
| `ceph-rbd` | on the Ceph cluster: see [rook.md](rook.md) | yes, when the PVC is ReadWriteMany. CDI makes it so |
| `ceph-cephfs` | the same, as a file. `ceph-rbd` is the one for VM disks: see [CephFS](rook.md#cephfs) | yes |
| a class of [nfs.md](nfs.md) | on your NFS server | yes |

A VM can have other reasons why it cannot move, such as a device of its node.

**Uploads** go to CDI's upload proxy. k4all publishes it from v2.7.6 as `cdi-uploadproxy.<ingress domain>`, over HTTPS,
when Traefik serves the cluster and has an address. It does not when you set `spec.config.uploadProxyURLOverride` in the
CDI CR `cdi`, or have an Ingress for the proxy. With `virtctl`:

```bash
virtctl image-upload dv my-disk --size=10Gi --image-path=disk.img --insecure --force-bind
```

`--force-bind` is for a class that waits for the first pod of a volume, such as `topolvm-provisioner`. Without it
`virtctl` stops there with `cannot upload to DataVolume in PendingPopulation phase`. The disk then lies on the node
that the upload got, and the VM runs only there. For another class add `--storage-class ceph-rbd`. A try that failed
leaves its DataVolume: `kubectl delete dv my-disk` deletes it, and the disk with it.

`--insecure` is needed as long as Traefik has no certificate that your computer trusts. Which domain it is:

```bash
kubectl get cdiconfig config -o jsonpath='{.status.uploadProxyURL}'
```

## VMs in an upgrade

**With more nodes**, the node drains first. What a VM does then is its `evictionStrategy`. In Hangar that is "On host
maintenance".

| `evictionStrategy` | In the drain |
|---|---|
| none, or `None`: the default | the VM shuts down, **also when it could move live** |
| `LiveMigrateIfPossible` | it moves live when it can. Else it shuts down |
| `LiveMigrate` | it moves live. When it cannot, it holds the node |
| `External` | it waits for a controller of yours, which has to move it. When it cannot move live, it holds the node |

A VM without a value of its own takes the one of the KubeVirt CR. A VM that shut down starts again by itself only when
its `runStrategy` says so, such as `Always`, and only on its own node when its disk is there.

The check before the upgrade lists each VM and what will happen to it. To move a VM live before the drain, approve the
fix `vm-migrate-first` for it, or set that fix to `auto`. **An upgrade does not wait for your answer**: without one the
VM shuts down. Only a VirtualMachineInstance that nothing would make again holds its node until you answer (from v2.8.6):
see [A VM without a VirtualMachine](upgrade-drains.md#a-vm-without-a-virtualmachine).
For a VM that holds its node there is `vm-stop-start`. See
[upgrade-checks.md](upgrade-checks.md#the-fixes).

**On a single node** nothing drains. The VMs shut down at the reboot. Each has its own grace period, but at most
`podStopMaxSeconds`, which is 300 seconds by default: see [VMs on a single node](upgrade-drains.md#vms-on-a-single-node).

**After a release with a new KubeVirt**, each VM that can move live moves again, to run with the new one (from v2.7.0).
This move does not ask the `evictionStrategy`. A VM that cannot move keeps the old one until it stops and starts. A VM
keeps its metadata server in the same way, because that runs in the pod of the VM. A new metadata service alone moves no
VM.

VMs with CPUs of their own need the static CPU manager: see [Dedicated CPUs for
VMs](node-settings.md#dedicated-cpus-for-vms).

## Turn it off

`features.virt.enabled: false` uninstalls what k4all installed for it, but not while something would be lost:

- **It is refused while there is a VM, a running instance of one (VirtualMachineInstance), a DataVolume, or a PVC that
  CDI made.** The components stay, `Installed`, with `uninstall refused: <reason>` in their status and in the addon. The
  ReleaseManifest is not Ready for that time, but an upgrade goes on. Delete these objects, or turn Virtualization on
  again. A PVC that CDI made is a disk with your data: k4all does not delete it.
- Else the operator deletes the CRs of KubeVirt and CDI first, waits until their operators have cleaned up, and only
  then deletes these operators. **After 15 minutes without an end** the component is `Failed` with
  `uninstall stuck: <reason>`. Its operator stays, and the message names [issue
  94](https://github.com/gpillon/k4all/issues/94), which has the way out.
- The snapshot controller stays while Rook or Velero needs it.

Up to v2.6.5 k4all deleted the operators first, also under running VMs. What stays there blocks changes of VMs, drains,
and the deletion of each namespace. [Issue 94](https://github.com/gpillon/k4all/issues/94) has the way out that keeps
the disks. Take that one: to clear the finalizers by hand deletes them.
