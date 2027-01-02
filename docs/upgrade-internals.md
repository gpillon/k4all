# How an upgrade works

Nobody needs this page to upgrade a cluster. It says what `k4all-upgrade` and the k4all-operator do, step by step.

## What a hop does

The tool of the release that the node **leaves** makes the hop up to the reboot, and the one of the new release goes on after
it ([ADR-0004](adr/0004-one-upgrade-tool-in-every-release.md)).

**In a ClusterUpgrade a node that runs v2.8.6 or later downloads the image before the operator cordons and drains it**, so that
it is away for the reboot only. The k4all-operator (v0.9.0 or later) asks one node at a time, once nothing of the node before
it is waited for. The node makes the checks that the hop makes before its own download, of the space too, and answers.

- The downloaded image waits as a staged deployment that only the hop's own reboot boots. Any other reboot drops it, and the
  node downloads again only what misses.
- A download that fails stops the upgrade before the drain. The reason is in the status of the ClusterUpgrade
  (`DownloadFailed`) and in `k4all-upgrade status`, and the node tries again every 10 minutes. bootc keeps the layers that it
  has.
- When the upgrade is cancelled or gets another target, the node takes the staged image away within a minute, or right after a
  download that still runs. Its layers stay until bootc deploys the next image.
- An older node is drained first and downloads in its hop. So is a node that gives no answer for 5 minutes.

1. **Preflight.** Nothing is changed yet. The hop waits, or stops in HOLD, unless:
   - no other image is staged, and there is enough space, from v2.8.5 also [on `/boot`](#room-on-boot);
   - the API server answers and all nodes are Ready. After a boot that can take a minute, so a control plane waits up to 5;
   - it is this node's turn: see [Hops from the command line](upgrade-several-nodes.md#from-the-command-line);
   - on a control plane, no bridge or network of the Network page is in work. From v2.8.5 the hop also waits for a change
     that nobody confirmed and that could not be undone on a node, until that is repaired or accepted.
     `k4all-upgrade status` has the network, the node and the command that accepts it. The tool of an older release does
     not wait for that. So with several control planes, make no network change with a time to confirm until every control
     plane runs v2.8.5;
   - the drain of this node can end: see [Drains that never end](upgrade-drains.md#drains-that-never-end);
   - from v2.8.3, the release has no older Kubernetes minor. Only a [given-up minor](upgrade-settings.md#a-minor-that-was-given-up) can meet one;
   - from v2.8.5, the release is at most one Kubernetes minor ahead of the control plane of this node. Only a control plane that
     [a restore left behind](upgrade-stopped.md#the-control-plane-is-older-than-the-kubelet) can meet one.
2. **Backup**, to `/var/lib/k4all/upgrade/backup/<from>-<to>/`. On a control plane that is etcd, the certificates and the
   settings, on a worker the settings of the kubelet.
3. **Stage.** The node downloads the image, or finds the one that it downloaded before its drain. It gets the annotation
   `k4all.magesgate.com/upgrade-in-progress`, which pauses the k4all-operator. From v2.8.3 the tool then
   [reads the graph again](upgrade-settings.md#saved-plans). From v2.8.5 it checks `/boot` again before that annotation, with
   the real size of the new system.
4. **Pre-reboot**, only with a new Kubernetes. `kubeadm upgrade apply` runs on the bootstrap node, `kubeadm upgrade node` on
   the others, with the kubeadm of the new image. The kubelet stays on the old version until the reboot. Kubernetes
   supports that. After a HOLD here, `kubeadm` runs again, unless it had ended well.
   - `kubeadm` restarts etcd. From v2.8.5 it waits 10 minutes for it, not 2: with many PVCs on the node etcd comes back late.
     The tool writes this into `/var/lib/k4all/upgrade/kubeadm-upgrade.yaml`, and tries a `kubeadm` that failed once more.
   - From v2.8.5 the tool then asks the API server of this node for its version, not the API address of the cluster, where
     another control plane can answer. It waits for it up to `apiserverReadyTimeoutMinutes`.
   - From v2.8.5 "new" is judged by the older of the kubelet and the control plane of this node, which is read from its static
     pods. A control plane that [a restore left behind](upgrade-stopped.md#the-control-plane-is-older-than-the-kubelet) comes up in
     the next hop.
5. **Drain and reboot.** A control plane drains itself. A worker waits until [somebody drains it](upgrade-several-nodes.md). A
   single node is not drained.
   - While it drains, the node has the label `k4all.magesgate.com/draining=true`, so that the k4all-operator goes to another
     node.
   - A control plane that has the API address [gives it to another one](kube-vip.md#before-a-reboot).
   - Then the kubelet stops, and the pods that are left: DaemonSets, or on a single node all of them,
     [VMs too](upgrade-drains.md#vms-on-a-single-node). Each pod gets its own `terminationGracePeriodSeconds`, at least 30 seconds and at most
     `podStopMaxSeconds`. The pods on the pod network stop first, then those on the host network. So the reboot waits at most
     two times `podStopMaxSeconds`.
   - A node that runs v2.8.6 or later, and is not alone, takes these pods out of their Services between the two: it writes in
     the API that they are not ready, and waits 5 seconds, so that the other nodes send no more requests to its Traefik or its
     other DaemonSet pods. The kubelet writes how the pods really are when it starts again.
   - The log can say `kube-apiserver-<node> did not stop within 30 s: CRI-O killed it`. That does no harm.
6. **Post-boot.** The kubelet has to run the new version, the node to be Ready, and the API server to answer. If not, the node
   goes back to the image before, once, and stops in HOLD.
7. **Sync**, only for a release that changes components, and only on a control plane that finds an older release in the
   cluster. That is the bootstrap node, which goes first, or without one the first control plane that comes here. The tool
   writes the new ReleaseManifest and waits for the operator, then for the components. What fails here is a HOLD, and the node
   stays on the new release.
   - An API server that does not answer is no failure: the node waits for it, and `status` says so as `Waiting:`.
   - To a release before v2.8.6 only the bootstrap node syncs: see [When the bootstrap node is
     lost](upgrade-several-nodes.md#when-the-bootstrap-node-is-lost).
   - A component with `uninstall refused:` holds nothing, and from v2.8.5 neither does one that waits behind it
     (`uninstall queued:`). It waits for you, and `status` shows it: see
     [Components that are turned off](#components-that-are-turned-off).
   - After a new operator, and with a Cilium that k4all manages, the node waits until that operator has checked Cilium, 5
     minutes at most. It restarts its own Cilium agent when the settings changed.
   - The operator comes with the release. If you install another one by hand, the sync waits 45 minutes for the one that the
     release has, and then stops with `k4all-operator <version> not running after 45 minutes`.
   - From v2.8.6 the sync waits longer while the operator tries its new version again: about 90 minutes when no try works.
     See [`k4all-operator … not running`](upgrade-stopped.md#k4all-operator--not-running).
8. **Commit.** A control plane that drained itself takes its cordon away. The annotation goes away too, and the next hop
   starts.

The state is in `/var/lib/k4all/upgrade/state.json`. After a reboot `k4all-upgrade-resume.service` goes on.

## What a node says

**On the node**, `sudo k4all-upgrade status`. Its line `Updates:` says how an upgrade starts there, and `New:` which release
is there. `k4all-upgrade.timer` looks for that in the upgrade graph every 6 hours, in every `mode`, and keeps the answer in
`/var/lib/k4all/upgrade/new-releases.json`. Without an answer from the internet the last one stays. `status --updates`
prints only these lines, and `status --json` has them as `updates`.

**In the cluster**, its annotations. `k4all-upgrade-agent.timer` runs the agent on each node every minute:

```bash
kubectl get node <name> -o jsonpath='{.metadata.annotations}'
sudo journalctl -u k4all-upgrade-agent -u k4all-upgrade-resume      # on the node
```

| Annotation (`k4all.magesgate.com/…`) | Written by | Meaning |
|---|---|---|
| `release` | node | the release that the node runs |
| `node-type` | node | `bootstrap`, `control` or `worker`, from `/etc/node-type` |
| `upgrade-target` | operator | the release that this node has to go to now |
| `upgrade-download` | operator | the release whose image this node downloads now, before its drain. It starts no hop, and goes when `upgrade-target` comes |
| `upgrade-download-state` | node | the answer: `<release> Downloading`, `<release> Done` or `<release> Failed: <why>` |
| `upgrade-asked` (from v2.8.4) | operator | the step that it asked this node for, and the target of that upgrade. It stays when you [give the step up](upgrade-several-nodes.md#a-step-that-you-gave-up), so the operator knows that. It goes when the step is done, with a retry, a Stop or another target |
| `upgrade-cordoned` | operator | who cordoned the node: the operator uncordons only what it cordoned |
| `draining` (a label) | operator, node | `true` from the cordon to the uncordon. The operator's own pod prefers other nodes |
| `upgrade-in-progress` | node | the operator changes no component while a node has it |
| `upgrade-phase` | node | the step of the hop, from `PREFLIGHT` to `COMMIT`, or `HOLD` or `ABANDONED`. Not there when nothing is in work |
| `upgrade-message` | node | why it waits, is on HOLD, has stopped or was abandoned |
| `upgrade-reason` | node | next to `HOLD`: `TargetRejected`, `RollbackRebooted` when the node went back to the image before, or from v2.8.6 `OperatorNotRunning` when the new k4all-operator did not come up. Next to `SYNC`: `ApplyingManifest` while the node applies a release manifest. Next to any step: `Stopped` when no `k4all-upgrade` works on the hop, and `upgrade-message` has the command that goes on with it. Not there for another reason |
| `upgrade-done` | node | the target, when its hop is over |
| `drain-readiness` | operator | what the check of this node found, as JSON: see [Drains that never end](upgrade-drains.md#drains-that-never-end) |
| `x86-64-level` | node | `v1` to `v4`, what the CPU of an x86_64 node can do. [Ceph's CSI driver](rook.md) needs `v3`, or its own build below that |

## The components: what a sync keeps, and what it refuses

The sync of a release writes the ReleaseManifest, and the operator moves the components to it.

- **It keeps** `custom` and `management: Unmanaged` of each component. Any other change that you made in the
  ReleaseManifest is overwritten. Put your values into `spec.componentOverrides` of the ClusterConfig.
- **The operator comes with the release.** Each release pins one k4all-operator. A newer one that is published changes
  no cluster.
- **No component goes back.** When a release pins a lower version than the one that is installed, the component stays as
  it runs. It is Failed with `not downgrading: …`, and the ReleaseManifest has the condition `DowngradeRefused`, which
  names it. The ReleaseManifest is not Ready then, and after 45 minutes a hop stops in
  [HOLD](upgrade-stopped.md) on the bootstrap node. To allow it, for exactly that version:

  ```bash
  kubectl annotate --overwrite releasemanifest k4all k4all.magesgate.com/allow-downgrade="<component>=<version>"
  ```

  The annotation is one value for all components: write every entry that you still want, with commas between them. After
  a HOLD go on with `sudo k4all-upgrade clear-hold && sudo k4all-upgrade resume` on the bootstrap node.

  A pin that is no version, such as `latest`, is never refused.
- **An older operator does nothing.** When the cluster has seen a newer operator, whose migrations it does not know, it
  leaves every component as it is, itself too. The ClusterConfig and the ReleaseManifest have the condition
  `MigrationsAhead`, and the ReleaseManifest is not Ready. In a hop that ends in HOLD on the bootstrap node. The newer
  operator has to come back, and there is no tried way to do that by hand: open an
  [issue](https://github.com/gpillon/k4all/issues). A change of the ReleaseManifest does not help, because nobody acts on
  it.
- **A Helm step that was cut off is done again.** When the operator stops in the middle of an installation or an
  upgrade, the next one waits a minute, then goes on: a first installation takes over what is there, and an upgrade goes
  back to the last good revision and starts again. Nothing is uninstalled.

### Components that are turned off

The status of each component is in the ReleaseManifest:

```bash
kubectl get releasemanifest k4all -o json | jq '.status.components | map_values({state, message})'
```

| `message` has | What it means, and what to do |
|---|---|
| `uninstall refused: <reason>` | something would be lost, such as [your VMs](virtualization.md#turn-it-off), or (from v2.8.4) a manifest that says what to delete cannot be read. The component stays as it is, and is uninstalled when the reason is gone. When the manifest does not come back: delete the objects of the component by hand, or keep them, and set the component `Unmanaged` |
| `its install had failed half way, and this stays in the cluster: …` (from v2.8.4) | the feature was turned off after an install that failed. The message names what is there. k4all does not delete it, because some of it can be yours. Turn the feature on again, or delete by hand what nothing uses: the message goes within an hour after that. An Event `LeftInCluster` says the same |

Neither holds an upgrade.

## Disk space and old images

The OS images, the container images, etcd and Rook's mon (`/var/lib/rook`) share the root filesystem.

- **The OS images** are in `/sysroot/ostree`. bootc keeps the one that runs, the one that a rollback boots and a staged
  one, and removes older ones by itself.
- **The container images** are in `/var/lib/containers`. Every hop brings those of the new components and leaves the old
  ones. The kubelet removes unused ones only when the filesystem is 85 % used. Ceph warns from 70 % (`MON_DISK_LOW`),
  and that warning holds the next ClusterUpgrade (`CephNotHealthy`).

**Every node cleans up once after each hop.** `k4all-image-prune.timer` looks every day around noon which images are
used. After 3 looks on 3 days in a row it makes one pass, and then rests until the next hop has finished. A day without
a look, a look that could not tell, and another hop start the 3 days again.

The pass removes the images that all 3 looks found unused, and only when the filesystem is at least 60 % used. It keeps:

- the image of every container, stopped ones too, and of every pod of the node, also of a pod that has not started yet;
- the images of the static pods, and those that a release ships in `/usr/local/share/k4all-images`, for the OS image
  that runs and for the one that a rollback boots;
- the images that CRI-O pins, and those with a name in `localhost/`;
- every `docker.io/library/busybox` image: the k4all-operator starts short pods with it, also when the node reaches no
  registry. When your operator runs with another `--node-runner-image`, pin that one.

**It counts on it that an image can be pulled again.** Know these cases:

- "Unused" means that none of the 3 looks saw a pod or a container with the image. The image of a Job that ends quickly,
  of a workload scaled to zero or of a stopped VM's containerDisk can go, and is pulled again at its next use.
- An image that you loaded by hand (`podman load`) under the name of a registry can go too. If that registry does not
  have it, name it `localhost/...`, or pin it in CRI-O (`pinned_images` in a file of `/etc/crio/crio.conf.d/`).
- On a cluster that reaches no registry turn the timer off. That stays so after a hop:
  `sudo systemctl disable --now k4all-image-prune.timer`.

It removes nothing while the API does not answer, while the node is not Ready or is cordoned, and while a hop is past
its preflight. When CRI-O cannot read the name of an image in a pod, the log has a `WARNING`, and every image with the
same last name stays.

```bash
journalctl -u k4all-image-prune.service  # what it did
sudo k4all-image-prune --dry-run         # what the timer would do today
sudo k4all-image-prune --now --dry-run   # everything that nothing uses at this moment
```

### Free space now

For example between two hops on the same day, while all workloads run:

```bash
sudo k4all-image-prune --now   # every image that nothing uses at this moment, however full the disk is
df -h /var
```

It keeps what the pass keeps, but does not wait for 3 looks. When it cannot tell what is used, for example on a cordoned
node or in a hop on HOLD past its preflight, it prints `REFUSED` with the reason and exits with 1. Then uncordon the
node, or finish the hop: see [HOLD](upgrade-stopped.md). If the hop itself needs the space, remove single
images that you know with `sudo crictl rmi <image>`.

### Room on /boot

`/boot` is a small filesystem of its own. It holds the kernel, the initramfs and, on arm64, the device trees of each OS
image that the node can boot: the one that runs, and the one of a rollback. k4all's installer makes it 1 GiB. It is
smaller on a node with a layout of your own, or on one that began as Fedora CoreOS (350 MB).

The files of a new system come to `/boot` only while the node shuts down for the reboot of the hop. When the space is
short, ostree first removes the system of the rollback. When that is not enough either, **the node boots the old release
again**, after its drain, and with a new Kubernetes after `kubeadm`. The hop is then on HOLD with `the node rebooted but
is still on …`, and `journalctl -b -u ostree-boot-complete` has the reason.

From v2.8.5 the tool counts first, and stops in HOLD with `/boot is too full for …`:

- **before the download**, with the size of the system that runs. The size of the new one is not known yet;
- **after the download**, with the real size, before `kubeadm` and the drain of the tool. A new system with the same
  kernel, initramfs and device trees as one that is there needs no room.

From v2.8.6 the image is downloaded before the k4all-operator drains the node. Both checks are then made before that drain
too: the download fails with the same words, and the node keeps its pods. Once there is room, the upgrade goes on.

It counts what is free, and what ostree removes by itself: every system except the one that runs and pinned ones. 4 MiB
have to stay free. There is no setting for it.

```bash
df -h /boot
sudo du -sh /boot/ostree/*     # one folder for each system
sudo ostree admin status       # "Pinned: yes": ostree never removes this one
```

- Is a system pinned that you do not need? `sudo ostree admin pin --unpin <number>`, where the first line of `ostree admin
  status` is number 0.
- Are there files of your own in `/boot`? Move them away.
- Otherwise `/boot` is too small. [Install the node again](upgrade-reinstall.md), with k4all's layout. For an arm64 node on
  its way to v2.8.5 there is [a way without a new
  installation](#a-small-boot-on-arm64-on-the-way-to-v285).

Do not delete anything under `/boot/ostree` by hand. The boot entries need these files, and ostree copies missing device
trees again at the next hop. The only exception is step 3 [below](#a-small-boot-on-arm64-on-the-way-to-v285).

**On arm64**, an image before v2.8.5 has 106 MB of device trees, and needs 218 MB on `/boot`. From v2.8.5 the images have
none, as Fedora CoreOS from Fedora 45, and need about 112 MB. The tool of a release before v2.8.5 does not look at `/boot`,
so check it yourself before a hop from there: two systems have to fit.

#### A small /boot on arm64, on the way to v2.8.5

An arm64 node on v2.8.0 reaches v2.8.5 through v2.8.3, whose image has the device trees. With a `/boot` of 350 MB, v2.8.3
does not fit beside v2.8.0. It fits when the device trees stay away from `/boot`: ostree copies none, for any system, when it
finds `OSTREE_SYSROOT_DEBUG=no-dtb` in its environment.

> **Know what this is before you use it.** The switch is an aid for testing in ostree's source, not a setting that ostree
> documents or promises to keep. It is tried on one arm64 node (UEFI, ACPI) with a `/boot` of 350 MB, which the
> k4all-operator updated from v2.8.0 to v2.8.3, and on a test VM (x86_64 with the device trees of v2.8.3, ostree 2026.4).
> The way back is tried only on the VM. Have a [backup](upgrade-reinstall.md) on another machine and a console at the node.
> The other way is to install the node again.

1. Look whether the node can do without the files, and which ostree it has:

   ```bash
   ls -d /sys/firmware/acpi/tables                       # is there: the firmware describes the hardware itself
   sudo grep -r '^devicetree ' /boot/loader/entries/     # prints nothing: no boot entry loads a device tree
   ostree --version | head -2                            # 2026.4 is the one of the test VM
   ```

   Is one of the first two different? Then stop here: this node may need a device tree to boot.

2. Turn the switch on for systemd and all that it starts. That covers the step in the shutdown, which writes to `/boot`,
   and `k4all-upgrade`, with its own way back too. The file goes along into the new system:

   ```bash
   sudo mkdir -p /etc/systemd/system.conf.d
   printf '[Manager]\nDefaultEnvironment=OSTREE_SYSROOT_DEBUG=no-dtb\n' |
     sudo tee /etc/systemd/system.conf.d/50-ostree-no-dtb.conf
   sudo restorecon -R /etc/systemd/system.conf.d
   sudo systemctl daemon-reload
   sudo systemd-run -q --wait --pipe env | grep OSTREE   # OSTREE_SYSROOT_DEBUG=no-dtb
   ```

   **When the last command prints nothing, stop here**: the switch is not on, and the device trees would be copied.

3. Take the device trees away that are on `/boot` already. Do this only with the switch on: without it ostree copies them
   again at the next hop.

   ```bash
   sudo unshare -m sh -c "mount -o remount,rw /boot; find /boot/ostree/*/dtb -mindepth 1 -delete"
   df -BM /boot                                          # about 112 MB used by one system
   ```

4. Make the hop to v2.8.3 as [always](upgrades.md). After the reboot `sudo bootc status` has the new release and the old
   one as the rollback, and `df -BM /boot` says about 224 MB used.
5. Go on to v2.8.5, whose image has no device trees. Remove the switch when no system in `sudo bootc status` is older than
   v2.8.5:

   ```bash
   sudo rm /etc/systemd/system.conf.d/50-ostree-no-dtb.conf
   sudo systemctl daemon-reload
   ```

**The way back** to the release before needs the switch too:

```bash
sudo systemd-run --wait --pipe bootc rollback && sudo systemctl reboot
```

**Do not type `sudo bootc rollback` alone.** A shell does not have the switch, so that command copies the device trees and
ends with `No space left on device`. `/boot` is then full, and the boot entries are as before. To clean up, run
`sudo ostree admin cleanup` and the first command of step 3.
