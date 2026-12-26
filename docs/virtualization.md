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
| Hangar's guest bridge | the Guest and Files tabs, and the remote desktop: see [guest-bridge.md](guest-bridge.md) | `features.virt.hangar.guestBridge: false` |
| the snapshot controller | snapshots of disks | |
| the metadata service, only with `features.virt.metadata.enabled: true` | cloud-init data, SSH keys and tokens for a VM on `169.254.169.254`: see [Virtualization settings](headlamp-plugin.md#virtualization-settings-v270) | leave it `false` |

The installer sets the metadata service to `true`. A cluster from before v2.7.0 has it off until somebody turns it on.

`virtctl` is on one control plane: see [Post-install](../README.md#post-install).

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
| `vmStateStorageClass`, for the EFI variables and the TPM of VMs | `features.virt.kubevirt.vmStateStorageClass` when it is set, else the CR |
| `useEmulation` | k4all, as above |
| `workloadUpdateStrategy` | k4all: `LiveMigrate`, see [VMs in an upgrade](#vms-in-an-upgrade) |
| `evictionStrategy`, `vmRolloutStrategy`, `cpuModel` | Hangar, or you |
| what the manifest of KubeVirt does not set, such as `permittedHostDevices` | you. k4all does not touch it |

A gate that you take away from the CR stays away, unless KubeVirt's own manifest asks for it. CDI's gates work in the
same way: `HonorWaitForFirstConsumer` always comes back. The addon shows each gate and who set it.

Before v2.6.6 each apply of KubeVirt removed the gates of others. A gate that was lost there does not come back: set it
again.

## Where the disks are

A disk of a VM is a PVC. Which StorageClass it uses decides whether the VM can move:

| StorageClass | Where the disk is | Can the VM move live |
|---|---|---|
| `topolvm-provisioner` | on one node: see [topolvm.md](topolvm.md) | no. When that node reboots, the VM is down until it is back |
| `ceph-rbd` | on the Ceph cluster: see [rook.md](rook.md) | yes |
| a class of [nfs.md](nfs.md) | on your NFS server | yes |

A VM can have other reasons why it cannot move, such as a device of its node.

**Uploads** go to CDI's upload proxy. k4all publishes it from v2.7.6 as `cdi-uploadproxy.<ingress domain>`, over HTTPS.
It does not when you set `uploadProxyURLOverride` in the CDIConfig, or have an Ingress for it. With `virtctl`:

```bash
virtctl image-upload dv my-disk --size=10Gi --image-path=disk.img --insecure
```

`--insecure` is needed as long as Traefik has no certificate that your computer trusts. Which domain it is:

```bash
kubectl get cdiconfig config -o jsonpath='{.status.uploadProxyURL}'
```

## VMs in an upgrade

- **With more nodes**, the node drains first. A VM that can move live moves. Another one shuts down. It starts again by
  itself only when its `runStrategy` says so, such as `Always`, and on its own node when its disk is there. A VM that
  must move live and cannot holds the node. The check before the upgrade lists each of them, and offers what can be
  done: see [upgrade-checks.md](upgrade-checks.md).
- **On a single node** nothing drains. The VMs shut down at the reboot, each with its own grace period: see [VMs on a
  single node](upgrades.md#vms-on-a-single-node).
- **After a release with a new KubeVirt**, each VM that can move live moves once more, to run with the new one (from
  v2.7.0). Another VM keeps the old one until it stops and starts. The same goes for the metadata service of a VM, which
  runs in the pod of the VM.

VMs with CPUs of their own need the static CPU manager: see [Dedicated CPUs for
VMs](node-settings.md#dedicated-cpus-for-vms).

## Turn it off

`features.virt.enabled: false` uninstalls all of it, but not while something would be lost:

- **It is refused while there is a VM, a DataVolume, or a PVC that CDI made.** All components stay, `Installed`, with
  `uninstall refused: <reason>` in their status and in the addon. Delete these objects, or turn Virtualization on again.
  A PVC that CDI made is a disk with your data: k4all does not delete it.
- Else the operator deletes the CRs of KubeVirt and CDI first, waits up to 15 minutes until their operators have cleaned
  up, and only then deletes the operators.

Up to v2.6.5 k4all deleted the operators first, also under running VMs. What stays there blocks changes of VMs, drains,
and the deletion of each namespace. [Issue 94](https://github.com/gpillon/k4all/issues/94) has the way out that keeps
the disks. Take that one: to clear the finalizers by hand deletes them.
