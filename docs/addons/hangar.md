# Hangar, the console for virtual machines

Hangar is where you make and run virtual machines on k4all. It is a part of Headlamp, and gives the cluster the console
of a classic virtualizer: folders, hosts and VMs on one side, and the front panel of a VM with its live screen on the
other. Below it are [KubeVirt and CDI](kubevirt.md), so everything that Hangar makes is also there for `kubectl`.

## What you can do

| Area | What it has |
|---|---|
| Create | a wizard that starts from an image of the library, an ISO, a URL, a container registry or an empty disk, with CPU, memory, firmware, disks, networks and cloud-init |
| Run | start, shut down, restart, suspend and reset, also for many VMs at once |
| Console | the screen (VNC) and the serial console in the browser, and a remote desktop (RDP) for guests that have it on |
| Change | CPU, memory, disks, CDs, network adapters, boot order and devices, some of them while the VM runs |
| Copy and go back | clones, templates and snapshots |
| Move | live migration to another host, with the reason when a VM cannot move; maintenance mode, which empties a host |
| Storage and library | datastores with their free space, every disk with its VM, and disk images and ISOs that you import or upload |
| Networks | the pod network, and bridged and VLAN networks |
| Published ports | a port of a VM inside the cluster, on every host, on an address of its own, or at a web address with TLS |
| Inside the guest | what the guest agent reports, and the files in the VM next to those of your computer |
| Host devices | the PCI and USB devices and disks of each host, and which VM gets them |
| Protection | a VM and its disks that nobody can delete until you turn the protection off |

## Turn it on

Hangar comes with Virtualization: in Headlamp under **k4all → Virtualization**, or in the ClusterConfig:

```bash
kubectl patch clusterconfig k4all-cluster-config --type merge \
  -p '{"spec":{"features":{"virt":{"enabled":true}}}}'
```

Headlamp restarts with it, and **Hangar** is then in its sidebar. Two parts run on every node, and each can be left out:

| Part | For | To leave it out |
|---|---|---|
| node agent, a privileged pod | the list of a host's hardware, and giving PCI devices to VMs | `features.virt.hangar.nodeAgent: false` |
| guest bridge | the Files tab, the remote desktop and most of the Guest tab: see [Hangar's guest bridge](../guest-bridge.md) | `features.virt.hangar.guestBridge: false` |

[Virtualization](../virtualization.md) says what else is installed, and what an upgrade does with running VMs.

## What some functions need

- **Bridged and VLAN networks:** the OVS secondary networks, `features.ovsCni`. See [Multus](multus-cni.md).
- **Live migration:** a disk that several nodes can reach, on [Ceph](rook-ceph.md) or [NFS](csi-driver-nfs.md). A disk on
  TopoLVM stays on its node.
- **PCI devices:** the IOMMU of the hosts, in the firmware and in the
  [node settings](../headlamp-plugin.md#node-settings-v270).
- **Files, guest details and Windows' remote desktop switch:** the QEMU guest agent in the VM.
- **An address of its own for a VM:** a pool of addresses that you make in [MetalLB](metallb.md) or Cilium.

Where a function of KubeVirt is off that Hangar needs, the control is disabled and says so. **Hangar → Settings** turns it
on.

## Roles

The admin token can do everything. For other users, bind one of these for one namespace with a RoleBinding, or for the
whole cluster with a ClusterRoleBinding:

| Role | Can |
|---|---|
| `hangar-viewer` | see VMs, hosts, storage and networks, and what the guest agent reports |
| `hangar-vm-operator` | also start and stop VMs, open consoles, take and restore snapshots, migrate, publish ports |
| `hangar-vm-admin` | also make, change and delete VMs, disks and networks |
| `hangar-guest-admin` | the files inside VMs, and Remote Desktop in Windows. No other role has this in it: bind it by itself, next to `hangar-viewer` |
| `hangar-hardware-admin` | host devices |

```bash
kubectl -n team-a create rolebinding ann-vms --clusterrole=hangar-vm-operator --user=ann@example.com
```

## Good to know

- The Files tab is for files, not for disk images: it writes slowly.
- The Guest and Files tabs were not tested with Windows guests.
- Turning Virtualization off is refused while there are VMs or their disks.

## More

[Hangar on GitHub](https://github.com/kalik1/hangar) has the details of each function, the remote desktop above all.
