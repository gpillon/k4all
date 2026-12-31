# How an upgrade works

Nobody needs this page to upgrade a cluster. It says what `k4all-upgrade` and the k4all-operator do, step by step.

## What a hop does

The tool of the release that the node **leaves** makes the hop up to the reboot, and the one of the new release goes on after
it ([ADR-0004](adr/0004-one-upgrade-tool-in-every-release.md)). In a hop that leaves v2.8.7 or a later release, the new tool
also does the work on Kubernetes before the reboot ([ADR-0030](adr/0030-the-new-tool-does-the-kubernetes-work-before-the-reboot.md)):
step 4 below.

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
   - no other image is staged, and there is enough space;
   - the API server answers and all nodes are Ready. After a boot that can take a minute, so a control plane waits up to 5;
   - it is this node's turn: see [Hops from the command line](upgrade-several-nodes.md#from-the-command-line);
   - on a control plane, no bridge or network of the Network page is in work. From v2.8.5 the hop also waits for a change
     that nobody confirmed and that could not be undone on a node, until that is repaired or accepted.
     `k4all-upgrade status` has the network, the node and the command that accepts it;
   - the drain of this node can end: see [Drains that never end](upgrade-drains.md#drains-that-never-end);
   - from v2.8.3, the release has no older Kubernetes minor. Only a [given-up minor](upgrade-settings.md#a-minor-that-was-given-up) can meet one;
   - from v2.8.5, the release is at most one Kubernetes minor ahead of the control plane of this node. Only a control plane that
     [a restore left behind](upgrade-stopped.md#the-control-plane-is-older-than-the-kubelet) can meet one.
2. **Backup**, to `/var/lib/k4all/upgrade/backup/<from>-<to>/`. On a control plane that is etcd, the certificates and the
   settings, on a worker the settings of the kubelet.
3. **Stage.** The node downloads the image, or finds the one that it downloaded before its drain. It gets the annotation `k4all.magesgate.com/upgrade-in-progress`, which pauses
   the k4all-operator. From v2.8.3 the tool then [reads the graph again](upgrade-settings.md#saved-plans).
4. **Pre-reboot**, only with a new Kubernetes. `kubeadm upgrade apply` runs on the bootstrap node, `kubeadm upgrade node` on
   the others, with the kubeadm of the new image. The kubelet stays on the old version until the reboot. Kubernetes
   supports that. After a HOLD here, `kubeadm` runs again, unless it had ended well.
   - From v2.8.7 the tool of the **new** release does this step. The old one takes it from the staged image, asks it whether
     it can, starts it and waits. So a new release can repair a fault in this step for the nodes that go to it. When the new
     tool cannot, for example because its release is older than v2.8.7, the old one does the step itself. The log and
     `k4all-upgrade status` say which one it was: `Kubernetes: 1.37.1, by the k4all-upgrade of v2.9.0`.
   - When the new tool fails, the node stops in HOLD, and no other tool goes on by itself: see
     [the message](upgrade-stopped.md#the-k4all-upgrade-of--before-the-reboot).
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
   - A component with `uninstall refused:` holds nothing. It waits for you, and `status` shows it: see
     [virtualization.md](virtualization.md#turn-it-off).
   - After a new operator, and with a Cilium that k4all manages, the node waits until that operator has checked Cilium, 5
     minutes at most. It restarts its own Cilium agent when the settings changed.
   - The operator comes with the release. If you install another one by hand, the sync waits 45 minutes for the one that the
     release has, and then stops with `k4all-operator <version> not running after 45 minutes`.
8. **Commit.** A control plane that drained itself takes its cordon away. The annotation goes away too, and the next hop
   starts.

The state is in `/var/lib/k4all/upgrade/state.json`. After a reboot `k4all-upgrade-resume.service` goes on.

## What a node says

What a node says is in its annotations. `k4all-upgrade-agent.timer` runs the agent on each node every minute:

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
| `upgrade-cordoned` | operator | who cordoned the node: the operator uncordons only what it cordoned |
| `draining` (a label) | operator, node | `true` from the cordon to the uncordon. The operator's own pod prefers other nodes |
| `upgrade-in-progress` | node | the operator changes no component while a node has it |
| `upgrade-phase` | node | the step of the hop, from `PREFLIGHT` to `COMMIT`, or `HOLD` or `ABANDONED`. Not there when nothing is in work |
| `upgrade-message` | node | why it waits, is on HOLD, has stopped or was abandoned |
| `upgrade-reason` | node | next to `HOLD`: `TargetRejected`, or `RollbackRebooted` when the node went back to the image before. Next to `SYNC`: `ApplyingManifest` while the node applies a release manifest. Next to any step: `Stopped` when no `k4all-upgrade` works on the hop, and `upgrade-message` has the command that goes on with it. Not there for another reason |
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
