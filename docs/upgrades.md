# Upgrade a cluster

For a cluster on v2.8.0 or later. A node on an older release first needs [old-releases.md](old-releases.md).

There are two kinds of releases:

- **A node release** is a new image of the node, with Fedora, CRI-O and Kubernetes in it. Each node downloads it and
  reboots into it once. That is a **hop**.
- **A cluster patch** changes only the components in the cluster. [No node reboots](upgrade-cluster-patches.md).

## How an upgrade starts

**With the default settings a person starts each upgrade**, [in Headlamp](#in-headlamp) or [from the command
line](#from-the-command-line). No node takes a release by itself. Headlamp names a new one [on every
page](headlamp-plugin.md#when-a-new-release-is-there). That one is there, and how this node gets its updates, is also in
`sudo k4all-upgrade status`, and in the message that `root` sees at the login on a control plane:

```text
Updates:   started by a person
New:       v2.8.9 is there. To start it: k4all > Upgrades in Headlamp, or `sudo k4all-upgrade run`
```

**To have patches by themselves**, run this on **each** node:

```bash
printf 'mode: auto\n' | sudo tee /etc/k4all-upgrade.yaml     # this replaces the file
```

The nodes then take each patch on Saturday between 02:30 and 04:30, in their own time. A minor, such as v2.9.0, still waits
for a person. A worker cannot drain itself, so its hop waits until somebody drains it. Another day or hour, and minors
too: [the settings](upgrade-settings.md).

**Before v2.8.6 the default was `auto`.** Nodes without the file take v2.8.6 by themselves, and no release after it. All
nodes of the cluster stop there, also when a newer release is out.

## Before the upgrade

1. Read the [notes](https://github.com/gpillon/k4all/releases) of each release on the way. They say when something has to
   be done first. A component that is `Unmanaged` is yours: look whether its version supports the Kubernetes and the kernel
   of the release. For Cilium: [its versions and the
   kernel](networking.md#the-kernel-of-the-node-and-the-version-of-your-cilium).
2. Look whether the cluster is well. Every node has to be `Ready`, and `status` has no line `HOLD:`:

   ```bash
   kubectl get nodes
   sudo k4all-upgrade status
   ```

   Is `/boot` of a node smaller than the 1 GiB of k4all's installer (`df -h /boot`)? Then look first whether the next
   system [fits there](upgrade-internals.md#room-on-boot). Before v2.8.5 the tool does not look at it.

3. Make a backup on a control plane, and [copy the
   file](upgrade-reinstall.md#the-backup-during-the-installation-from-v283) from `/var/opt/k4all/backups/` to another machine. **There is no
   way back to an older release**: `k4all-upgrade` only goes forward.

   ```bash
   sudo k4all-backup.sh
   ```

4. Look what the reboots do to the workloads: databases with one instance, VMs, budgets. In Headlamp that is **Before you
   upgrade** on the Upgrades page: see [The checks before an upgrade](upgrade-checks.md).

## In Headlamp

The way for every cluster, and the best one for more than one node:

1. Open **k4all > Upgrades**, and choose a release. The page shows the hops up to it.
2. Read the review: the order of the nodes, the drains, the reboots. Tick the box, and start.
3. Follow it on the same page. **Pause** stops before the next node. **Stop** ends the upgrade after the node that is in
   work.

The nodes go one after the other: the bootstrap node, the other control planes, the workers. While the node that runs
Headlamp reboots, the page loses its connection, and comes back. On a single node, everything is down until it is back.
More about the page: [headlamp-plugin.md](headlamp-plugin.md#upgrading-the-cluster).

## From the command line

**One node:**

```bash
sudo k4all-upgrade status      # which release runs, what is in work, and what waits
sudo k4all-upgrade plan        # which releases it would go through
sudo k4all-upgrade run         # do it now, minors too: it asks once, then reboots once for each release
```

`sudo k4all-upgrade run --to v2.8.2` goes to that release and not further. A hop goes on when the SSH session is lost.

**Several nodes**, from a control plane. It is the same as in Headlamp:

```bash
kubectl patch clusterupgrade k4all --type merge -p '{"spec":{"targetRelease":"v2.8.2"}}'
kubectl get clusterupgrade k4all -w
```

The order, the drains, and the way without a ClusterUpgrade: [An upgrade of several nodes](upgrade-several-nodes.md).

## While it runs

A hop downloads the image, drains the node, reboots it, and then brings the components of the release. On the node:

```bash
sudo k4all-upgrade status
journalctl -fu k4all-upgrade-resume      # after the reboot, up to "upgrade finished:"
```

`Waiting:` is no fault: the line says what it waits for, and it is tried again. Do not reboot the node by hand, and do not
use `bootc upgrade`: with a new Kubernetes the node needs `kubeadm` before the reboot, and only `k4all-upgrade` runs it.

## When it is over

```bash
sudo k4all-upgrade status      # "Release:" is the new one, and there is no HOLD
kubectl get nodes              # Ready, and no SchedulingDisabled
kubectl get releasemanifest k4all
```

After a cluster patch, `Release:` stays, and `Cluster:` on a control plane is the new one.

Some days later each node removes the images that nothing uses any more:
[Disk space and old images](upgrade-internals.md#disk-space-and-old-images).

## When it does not go on

`sudo k4all-upgrade status` has a line `HOLD:`, or `Waiting:` with the same reason for a long time. Look for it in [When an
upgrade stops](upgrade-stopped.md). A node that does not get healthy on the new release goes back to the one before by
itself, once, and waits.

## Versions: minor and patch

| | Changes | How it is reached |
|---|---|---|
| **minor** (`v2.Y.0`) | the Kubernetes minor, the Fedora major or the CRI-O minor; or it replaces a platform component; or it brings a change that `bootc rollback` cannot take back | no upgrade skips one |
| **patch** (`v2.Y.z`) | fixes, tools, Kubernetes patches, component patches inside the same lines, new optional fields in CRDs | an upgrade can skip patches |

No release brings more than one Kubernetes minor, or a new Kubernetes minor and a new Fedora major together. Before a
node goes to the next minor it always takes the last patch of its own. When no path reaches that patch, the plan stops
there.

**Once a minor is out, the one before gets no more patches.** A node then stays where it is, without repairs, until you
start the hop to the new minor. With `mode: auto` that is so too.

What changes in each release, in a few words. The [notes](https://github.com/gpillon/k4all/releases) have the rest:

| Release | What changes |
|---|---|
| v2.2.4 | the bridge from v2.0 to v2.2.3: `k4all-upgrade` comes to the node |
| v2.3.0 | CRI-O 1.35; image names without a registry are looked up on docker.io only |
| v2.4.0 | all components are pinned; Traefik in place of ingress-nginx; the k4all pages in Headlamp |
| v2.5.0 | Fedora 45 |
| v2.6.0 | Kubernetes 1.36 |
| v2.6.1 | patch: cleanup of ingress-nginx |
| v2.6.2 | patch: a 1.x node is installed again with its backup |
| v2.6.3 | patch: the installer and RAID controllers |
| v2.6.4 | patch: node addresses, Cilium on the OVS bridge, KubeVirt with one control plane |
| v2.6.5 | patch: KVM for VMs, TopoLVM, firewalld, 250 pods for each node |
| v2.6.6 | patch: budgets that would hold a drain for ever; Virtualization is turned off safely |
| v2.6.7 | patch: each pod gets its own time to stop; pods without a controller hold a drain |
| v2.7.0 | node settings, Rook and Ceph, Hangar, Cairn |
| v2.7.1 | patch: KubeVirt, Cilium without kube-proxy, your own values of a Helm release |
| v2.7.2 | patch: Kubernetes 1.36.7, the checks before an upgrade, NFS, the guest bridge |
| v2.7.3 | patch: fixes for drains, the remote desktop in Hangar |
| v2.7.4 | patch: Fedora packages, firewalld with the CNI, fixes for drains |
| v2.7.5 | patch: Velero and Cellar |
| v2.7.6 | patch: Cloister, Galleria, MetalLB on control planes |
| v2.7.7 | patch: Kubernetes 1.36.8, the Network page, security fixes |
| v2.7.8 | patch: the last one of v2.7. Each later release takes nodes only from here |
| v2.8.0 | no keepalived any more; KubeVirt 1.10; the first release with cluster patches |
| v2.8.1 | the first cluster patch: Cilium, Rook and Ceph, cert-manager, Headlamp, metrics-server |
| v2.8.2 | cluster patch: fixes for Calico, MetalLB, network changes and upgrades |
| v2.8.3 | patch: Fedora packages, fixes for restores, joins and disks; an upgrade waits for Ceph |
| v2.8.4 | cluster patch: fixes for upgrades, etcd, networks and uninstalls; Galleria 0.1.3 |
| v2.8.5 | patch: Fedora packages, fixes for restores, backups and the installer; security fixes in Traefik |
| v2.8.6 | patch: a rehearsal, not a release |
| v2.8.7 | patch: a rehearsal, not a release |
| v2.9.0 (planned) | Kubernetes 1.37 and CRI-O 1.37, once Cilium and TopoLVM support them |

## Moved

These parts have a page of their own. Their headings stay here, because releases and tools name them.

#### Multi-node clusters

See [An upgrade of several nodes](upgrade-several-nodes.md).

#### Operator-driven upgrades (from v2.4.0)

See [With a ClusterUpgrade](upgrade-several-nodes.md#with-a-clusterupgrade).

#### Hops from the command line

See [From the command line](upgrade-several-nodes.md#from-the-command-line).

#### When the bootstrap node is lost

See [When the bootstrap node is lost](upgrade-several-nodes.md#when-the-bootstrap-node-is-lost).

#### When something goes wrong (HOLD)

See [When an upgrade stops](upgrade-stopped.md).

#### The new release booted before kubeadm was over

See [its steps](upgrade-stopped.md#the-new-release-booted-before-kubeadm-was-over).

#### Giving up a minor

See [A minor that was given up](upgrade-settings.md#a-minor-that-was-given-up).

#### The session was lost during a hop

On v2.7.8 or older: see [old-releases.md](old-releases.md#the-session-was-lost-during-a-hop). From v2.8.0 the hop goes on.

#### Drains that never end

See [the page about drains](upgrade-drains.md#drains-that-never-end).

#### Pods that declare no controller

See [the page about drains](upgrade-drains.md#pods-that-declare-no-controller).

#### Before you upgrade (from v2.7.2)

See [The checks before an upgrade](upgrade-checks.md).

#### Fixes and their modes

See [The fixes](upgrade-checks.md#the-fixes) and [their modes](upgrade-checks.md#what-runs-without-asking-the-modes).

#### Automatic or on command

See [The settings of an upgrade](upgrade-settings.md).

#### Saved plans

See [Saved plans](upgrade-settings.md#saved-plans).

#### What a hop does

See [What a hop does](upgrade-internals.md#what-a-hop-does).

#### The components: what a sync keeps, and what it refuses

See [its rules](upgrade-internals.md#the-components-what-a-sync-keeps-and-what-it-refuses).

#### Disk space and old images

See [Disk space and old images](upgrade-internals.md#disk-space-and-old-images).

#### Cluster patches (from v2.8.0)

See [Cluster patches](upgrade-cluster-patches.md).

#### A restore that fails (from v2.8.0)

See [A restore that fails](upgrade-reinstall.md#a-restore-that-fails-from-v280).

#### A control plane whose join stopped halfway

See [its steps](upgrade-reinstall.md#a-control-plane-whose-join-stopped-halfway).

#### Node settings (from v2.7.0)

See [Node settings](node-settings.md).

#### kube-vip on HA clusters

**The bridge stopped, or the API address is gone?** See [old-releases.md](old-releases.md#kube-vip-on-ha-clusters). What k4all writes for kube-vip: [networking.md](networking.md#kube-vip-what-k4all-writes).

#### The API address fixed on the bootstrap node's bridge

See [networking.md](kube-vip.md#the-api-address-fixed-on-the-bootstrap-nodes-bridge).

#### kubelet's CRI endpoint: the hop into v2.7.2

See [old-releases.md](old-releases.md#kubelets-cri-endpoint-the-hop-into-v272).

#### Cilium with one control plane: before the hop into v2.7.2

See [old-releases.md](old-releases.md#cilium-with-one-control-plane-the-hop-into-v272).

#### keepalived: not supported from v2.8.0

See [old-releases.md](old-releases.md#keepalived-not-supported-from-v280).

#### Ingress: Traefik (v2.4.0)

See [networking.md](networking.md#ingress-traefik), and for the hop [old-releases.md](old-releases.md#traefik-takes-over-the-hop-into-v240).

#### Things to know

See [networking.md](networking.md), [virtualization.md](virtualization.md), [rook.md](rook.md#small-clusters), [topolvm.md](topolvm.md#when-you-change-the-class-or-the-chart) and, for the login token, [headlamp-plugin.md](headlamp-plugin.md#the-login-token).
