# Install k4all

A k4all node is installed from an ISO. The first node, the **bootstrap node**, makes the cluster. A cluster of one node
is complete: it runs your workloads too. More nodes join it later: see
[add-and-remove-nodes.md](add-and-remove-nodes.md).

> **The unattended ISOs ask nothing and erase the disk they install on.** That is the first fixed disk of at least
> 10 GiB. Copy your data to another machine first.

## What you need

- A machine or a VM, x86_64 or aarch64, with at least 2 CPU cores and 4 GB of memory. k4all itself takes about 2 GB of
  it. Virtual machines, Ceph and hosted clusters need more. An aarch64 machine needs UEFI firmware that describes its
  hardware, with ACPI or with a device tree of its own, as servers and VMs have. From v2.8.5 k4all has no device trees
  for single boards.
- A disk of at least 12 GB. Take a larger one: the disk holds two releases during an upgrade, the container images, and
  the volumes of your workloads.
- A network with DHCP, and access to the internet: the components of the cluster are downloaded at the first boot. When
  the way out is a proxy, read [proxy.md](proxy.md) first.
- An address that does not change. Give the node a fixed lease in your DHCP server, or set a static address in the
  attended installer. The address of the first node goes into the certificates of the cluster.

**Decide before you install the first node**, because these do not change on a running cluster:

| Question | Without an answer |
|---|---|
| Will the cluster have more than one control plane? Then it needs an API address of its own: see [kube-vip.md](kube-vip.md) | one control plane, and workers |
| Calico or Cilium as the network of the pods (CNI)? | Calico |
| Do the networks of the pods and the Services overlap with yours? | pods `10.100.0.1/18`, Services `10.96.0.0/16` |

## Which ISO

Each [release](https://github.com/gpillon/k4all/releases) with an OS image has four ISOs, for x86_64 and for aarch64. A
cluster patch, such as v2.8.1, has none, also when GitHub marks it as Latest: its page, under "New installs", names the
release whose ISOs to use. The new cluster then takes the cluster patch like any upgrade.

**To begin, take `k4all-attended`.** Its graphical installer shows every choice before it writes to the disk.

The other three are the unattended ISOs. They are meant as templates for installations from a
[kickstart](#with-a-kickstart), the file that answers the questions of the installer: each one has such a file inside,
with the default settings of k4all.

| ISO | For |
|---|---|
| `k4all-attended` (recommended) | any node. The graphical installer asks for the disk, the network and the settings of k4all. For a cluster with three control planes, set [High Availability](kube-vip.md) on the first node: it cannot be added later |
| `k4all-bootstrap` | the first node, with the default settings and no questions. For a cluster with one control plane; workers can join later |
| `k4all-control` | one more control plane, with no questions |
| `k4all-worker` | a worker, with no questions |

The files are compressed, and the large ones are in parts. On Linux or macOS, with the version and the architecture of
your files:

```bash
cat k4all-attended-<version>-x86_64.iso.zst.part-* > k4all-attended.iso.zst   # when there are parts
unzstd k4all-attended.iso.zst
```

On Windows, join the parts with `copy /b` and unpack the result with WinRAR 6.10 or newer.

For a VM, attach the ISO. For a real machine, write it to a USB stick. On Linux, where `/dev/sdX` is the stick, which
this erases:

```bash
sudo dd if=k4all-attended.iso of=/dev/sdX bs=4M status=progress oflag=sync
```

On Windows use [Rufus](https://rufus.ie/), and select the **DD mode**.

## Install the first node

**With `k4all-attended`:** boot it, and fill in the pages of the installer. Two of them are k4all's:

- **K4All Kubernetes**: the role of the node (`bootstrap` for the first one), the CNI, High Availability with the
  Control Plane VIP, the networks, the ingress, and what is optional: KubeVirt, Argo CD, firewalld. KubeVirt and Argo CD
  can also be turned on later, in Headlamp;
- **K4All Storage & Backup**: choose the disk and press **Apply K4All Layout to Storage**. Here you can also restore a
  backup that `k4all-backup.sh` made of this node.

**With `k4all-bootstrap`:** boot it, and wait. The machine restarts by itself.

### The disk

k4all's layout gives 80% of the disk to the system and the rest to the LVM volume group `vg_data`, where TopoLVM makes
the volumes of your workloads. There is no swap. A `vg_data` of an earlier k4all stays as it is. **Everything else on
the disk is erased**, with the attended installer too.

If you make a layout of your own, give `/boot` 1 GiB, as k4all's layout does: during an upgrade it holds
[two systems](upgrade-internals.md#room-on-boot). Make the volume group `vg_data` in it too. Without it the node has no TopoLVM volumes,
unless k4all finds an empty Linux partition for it (number 5, 6, 7 or 4 of the first disk).

**A node without `vg_data`:** the option `--no-vg-data` in a kickstart gives all of the disk to the system. In a layout of
your own, k4all then takes no partition for `vg_data` either, also not at the first boot. TopoLVM makes no volumes on
such a node: a pod with a volume of the class `topolvm-provisioner` cannot run there. TopoLVM's own two pods on that
node, `topolvm-lvmd` and `topolvm-node`, never become Ready: k4all allows that, and TopoLVM stays `Installed`. The node
works with volumes of another storage, such as NFS or Rook. A `vg_data` of an earlier k4all stays, and is used, with this
option too.

### With a kickstart

The settings of k4all are the section `%addon com_k4all_installer` of a kickstart. Its options, and the fields that it
takes, are in the [README of the installer addon](../k4all-anaconda-addon/README.md).

## The first boot

After the installation the node sets itself up. It restarts once more on its own, starts Kubernetes, and then the
k4all-operator installs the components. That takes 5 to 15 minutes, and longer with a slow connection.

Log in with the user `core` and the password `core`, and **change the password at once**:

```bash
ssh core@<address of the node>
passwd
sudo -i
```

- `install-status.sh` shows the steps while they run. Some errors in its log are normal, as long as the steps go on.
- `k4all-upgrade status` says `Install:   STOPPED: …` with the reason when the first boot cannot go on. The login prompt
  and the SSH login say the same.

It is done when the node is `Ready` and the pods run:

```bash
kubectl get nodes
kubectl get pods -A
```

## Open Headlamp

Headlamp is the web console of the cluster, on port 32323 of the node: `http://<address of the node>:32323/`. This port
has no TLS: `https` does not work there, and the token goes through the network as plain text. The addresses with
`https` go through the ingress. `sudo -i` shows them on a control plane, with the token to log in, and so does:

```bash
sudo k4all-login-info
```

The section **k4all** shows the state of the cluster and changes its settings: see
[headlamp-plugin.md](headlamp-plugin.md).

### virtctl

With Virtualization on, `virtctl` is on one control plane only, the one where the k4all-operator installed it:
`/var/opt/k4all/bin/virtctl`. The shell of `core` and `sudo -i` find it there, `sudo virtctl` does not. With more than
one control plane, look for the file on each. An update can put the new version on another one, and leaves the old file
where it was.

## When the first boot stops

```bash
sudo k4all-upgrade status
systemctl list-units --failed
journalctl -xu <the unit that failed>
```

| What you see | Where to go on |
|---|---|
| the name of the API endpoint does not resolve | [What to do](networking.md#what-to-do), in the page about the network |
| a restore failed, or the operator is not set up | [upgrades.md](upgrades.md) |
| images or charts cannot be downloaded | the DNS and the way to the internet of the node, or [proxy.md](proxy.md) |

When nothing helps, open an [issue](https://github.com/gpillon/k4all/issues) with the output of the three commands.

## What comes next

- Upgrades: you start each one, in Headlamp or on the node. To have patches by themselves, see
  [upgrades.md](upgrades.md#how-an-upgrade-starts). Do not run `bootc upgrade` by hand: it leaves out the step for Kubernetes.
- Backups: make one of the node with `sudo k4all-backup.sh`, and [copy the
  file](upgrade-reinstall.md#the-backup-during-the-installation-from-v283) from `/var/opt/k4all/backups/` to another
  machine. A restore with the ISO of v2.8.5 or later keeps the settings that you changed after the installation. With an
  older one, first
  [write them into the backup](upgrade-reinstall.md#the-settings-of-the-cluster-after-a-restore). For the workloads there
  is [Velero](velero.md).
- Addresses for your Services: [metallb.md](metallb.md).
