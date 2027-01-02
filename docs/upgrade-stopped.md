# When an upgrade stops

## By the message

`sudo k4all-upgrade status` says what is the matter. The messages of a ClusterUpgrade, and what holds a node before its
drain, are in [upgrade-checks.md](upgrade-checks.md#what-holds-a-node).

| It says | It means | What to do |
|---|---|---|
| `Waiting:` | it is not the turn of this node, or the cluster is not ready. Nothing was changed | what the line names, or nothing: it is tried again, see [From the command line](upgrade-several-nodes.md#from-the-command-line) |
| `HOLD:`, and `Since: … (PREFLIGHT)` | the checks before the hop refused it. Nothing was changed | repair the cause. The hop then starts by itself: see [below](#a-hold-of-the-checks-before-a-hop) |
| `HOLD:`, and another phase | a step of the hop failed | repair the cause, then `clear-hold` and `resume` as below |
| `HOLD:      rolled back to …` | the node was not healthy on the new release, and went back | [The node went back](#the-node-went-back-to-the-release-before) |
| `HOLD:      cluster patch …` | the components of a cluster patch did not get ready | [A cluster patch sync on HOLD](upgrade-cluster-patches.md#a-cluster-patch-sync-on-hold) |
| `HOLD:      … k4all-operator … not running after … minutes` | the new k4all-operator of the release did not get Ready | [`k4all-operator … not running`](#k4all-operator--not-running) |
| `HOLD:      the node already runs …, but the hop stopped before its step with kubeadm was over` | somebody booted the new release too early | [The new release booted before kubeadm was over](#the-new-release-booted-before-kubeadm-was-over) |
| `HOLD:      … fatal error creating etcd client …` | etcd came back later than kubeadm waits | [`fatal error creating etcd client`](#fatal-error-creating-etcd-client) |
| `HOLD:      apiserver reports … after kubeadm upgrade apply …` | the tool of v2.8.4 or older asked the API address, and that is at another control plane | [`apiserver reports … after kubeadm upgrade apply`](#apiserver-reports--after-kubeadm-upgrade-apply) |
| `HOLD:      the apiserver of this node (…) … after kubeadm upgrade apply …` | from v2.8.5: the API server of this node did not come back with the new version | [the same part](#apiserver-reports--after-kubeadm-upgrade-apply) |
| `HOLD:      … Kubernetes does not go back to an older minor …` | the release is no way for this cluster | [A minor that was given up](upgrade-settings.md#a-minor-that-was-given-up) |
| `HOLD:      … It goes up one minor at a time …` | the release is two Kubernetes minors ahead of the control plane of this node | [The control plane is older than the kubelet](#the-control-plane-is-older-than-the-kubelet) |
| `Warning:   the control plane of this node runs Kubernetes …` | a restore brought an older Kubernetes than the ISO has | [the same part](#the-control-plane-is-older-than-the-kubelet) |
| `HOLD:      /boot is too full for …` | the kernel of the new release does not fit on `/boot` | [Room on /boot](upgrade-internals.md#room-on-boot) |
| `HOLD:` with the name of a thin pool | the pool under `/sysroot` or `/var` is almost full | [A thin pool that is almost full](#a-thin-pool-that-is-almost-full) |
| `HOLD:      the drain of … would never end` | a PodDisruptionBudget holds a pod | [Drains that never end](upgrade-drains.md#drains-that-never-end) |
| `HOLD:      the drain of … would refuse the pods that declare no controller` | a pod has no owner that makes it again | [Pods that declare no controller](upgrade-drains.md#pods-that-declare-no-controller) |
| `Stopped:` | the tool was stopped in the middle of a hop | [A hop that was stopped in the middle](#a-hop-that-was-stopped-in-the-middle) |
| `Failed:` | a component did not get ready. Its message says why | repair it. When there is a HOLD too, end that one after it |
| `Sync:` | a hop was given up after its reboot, so the components of the release are missing | `sudo k4all-upgrade sync-manifest`: see [below](#to-give-a-hop-up) |
| `Dropped:` | the timer or `run` had a plan that is not good any more, or the timer may not go on with it in this `mode` | nothing: see [Saved plans](upgrade-settings.md#saved-plans). The line `New:` says whether a release is there |
| `Abandoned:` | somebody gave the hop up | nothing, or start it again |
| `Rollback:` | the node runs an older release than the one it had finished, for example after a `bootc rollback` by hand | nothing. The next plan starts from the release that runs |
| `Warning:` | something to know about this hop. It goes on. Often a pod asks for more time than the reboot gives it | what the line says, and [VMs on a single node](upgrade-drains.md#vms-on-a-single-node) |
| `Warning:   the ingress-nginx of k4all 1.x …` | after a restore from 1.x, Traefik cannot be installed, and cluster patches wait for it | [Components of k4all 1.x that need a hand](upgrade-reinstall.md#components-of-k4all-1x-that-need-a-hand) |
| `Readiness:` | what the k4all-operator found when it checked the drain of this node | [Drains that never end](upgrade-drains.md#drains-that-never-end) |
| `Install:   STOPPED:` | the first boot of a new node stopped | [A node that is installed again](upgrade-reinstall.md), or for its network [networking.md](networking.md#the-first-boot-checks-it-from-v272) |
| `Install:   waits for the join:` | the node is in no cluster. Until it has joined one it takes no automatic update | [join it](add-and-remove-nodes.md#add-a-node), or update it by hand with `sudo k4all-upgrade run` |
| `bootc busy` | another bootc command runs | [below](#bootc-busy-download-in-progress) |

## After a HOLD

Repair the cause, then on that node:

```bash
sudo k4all-upgrade clear-hold
sudo k4all-upgrade resume
```

A HOLD after the reboot keeps the k4all-operator paused, so repair that one soon. After a HOLD before the reboot the
operator runs again.

### A HOLD of the checks before a hop

It needs no `clear-hold`. The checks are done again, and the hop starts when the cause is gone:

- a hop of the timer: inside the window;
- a hop of a ClusterUpgrade: every minute, as long as the operator asks for it;
- a hop of `run`: when you type `sudo k4all-upgrade resume`.

`resume` tries the other two at once as well, but a hop of the timer only inside the window. The line `Since:` says
which of them it is. Before that, a plan of the timer or of `run` is compared with the upgrade graph again: see [Saved
plans](upgrade-settings.md#saved-plans). When something else holds the hop then, the HOLD ends and `status` shows the new reason as
`Waiting:`.

### To give a hop up

```bash
sudo k4all-upgrade clear-hold --abandon
```

This also drops the hops that would come after it. Before the reboot, the node stays on its release. A node that was
cordoned stays cordoned. From a control plane:

```bash
kubectl uncordon <node>
kubectl label node <node> k4all.magesgate.com/draining-
```

**After the reboot the node stays on the new release.** When that release changes components and this node had to bring
them, they are still missing. `status` has a line `Sync:`, and no other hop and no cluster patch starts until
they are there:

```bash
sudo k4all-upgrade sync-manifest
```

When the ReleaseManifest got there in another way, `sudo k4all-upgrade clear-hold --sync-done` takes the line away.

When a ClusterUpgrade had asked for the hop, it stops too. What takes it on:
[A step that you gave up](upgrade-several-nodes.md#a-step-that-you-gave-up).

## The node went back to the release before

A node that does not get healthy on the new release within 20 minutes (`postBootTimeoutMinutes`) boots the image before,
once. Then it is on HOLD with `rolled back to …` and the reason. A control plane that got a new Kubernetes keeps it.
Kubernetes supports the older kubelet with it.

`resume` does not go on from there. Look why it was not healthy: `journalctl -b -1` has the log of the boot on the new
release. Then give the hop up, and start it again:

```bash
sudo k4all-upgrade clear-hold --abandon
sudo k4all-upgrade run
```

When a ClusterUpgrade had asked for the hop, retry that in place of `run`.

## A hop that was stopped in the middle

When the tool itself is stopped, by a `kill` or because the node has no memory left, there is no HOLD. The hop stays in
its phase, and the last line of `status` is `Stopped:`. It says what goes on with the hop. Within a minute the Node says it
too, in `upgrade-message`, and a ClusterUpgrade says `stopped on <node>`:

| The hop stopped | `status` says | What to do |
|---|---|---|
| before the reboot | `sudo k4all-upgrade resume continues it` | `sudo k4all-upgrade resume` does the step again. Each step can be done twice: a download starts again, a drain goes on, a `kubeadm` that ended is not run again |
| at the reboot, and the reboot did not come | `it REBOOTS the node into …` | the same. **`resume` then stops the pods and reboots the node, without a new drain**, also when you uncordoned it. To give up: `sudo systemctl reboot`, then `sudo k4all-upgrade clear-hold --abandon` |
| at the reboot, and somebody rebooted by hand | a `HOLD:`: the node is on the old release | the image is gone, because only the reboot of the hop applies it. `clear-hold` and `resume` download it again |
| after the reboot | `The unit k4all-upgrade-resume goes on with it` | wait. A healthy hop shows this line too, in the first moments after the boot. Do not run `resume` then. When the unit has ended: `sudo systemctl start k4all-upgrade-resume` |

When the line says that the release of the node cannot be read, repair that first. `resume` cannot know then whether the
reboot came.

A hop that starts on v2.7.8 or older has none of this before its reboot: see [The session was lost during a
hop](old-releases.md#the-session-was-lost-during-a-hop).

When bootc cannot start the reboot, the hop is on HOLD in its drain, and a reboot by hand can boot the new release
already. From v2.8.3 `clear-hold` and `resume` see that, and go on with the checks after the reboot.

## A thin pool that is almost full

`/sysroot` and `/var` of a node that k4all 1.x installed can be on a thin volume. `df`
sees only the filesystem, and not the pool under it. A full pool takes its filesystems down, so the hop stops in HOLD
before it downloads something, and names the pool. Free space in it with `sudo fstrim --all`, or make it bigger with
`lvextend`. Then:

```bash
sudo lvs -a -o vg_name,lv_name,lv_attr,pool_lv,data_percent,metadata_percent   # "t" first in the attributes: a pool
sudo k4all-upgrade clear-hold && sudo k4all-upgrade resume
```

On a node that 2.x installed, the thin pool is the one of the volumes of your cluster. The hop does not look at it: see
[topolvm.md](topolvm.md).

## `fatal error creating etcd client`

Only a hop that changes Kubernetes can stop with this message, most of all on a control plane with many PVCs. Nothing is
lost: the node runs its old release with the old Kubernetes. [etcd comes back too
late](old-releases.md#etcd-comes-back-too-late-hops-into-v278-and-older) says how to get the node back to work, and for
which hops there is a way to finish it.

From v2.8.5 the tool gives kubeadm 10 minutes for etcd instead of 2, and tries it twice, so this HOLD means more: look at
etcd itself first, with `sudo crictl ps -a --name etcd` and `sudo journalctl -u kubelet`.

## `apiserver reports … after kubeadm upgrade apply`

Only a hop that changes Kubernetes can stop with this message. Which one it is depends on the release that the hop leaves:

- **`apiserver reports …`: v2.8.4 or older**, on a cluster with several control planes. Nothing is wrong on the node: the
  tool asked the API address, and another control plane answered. [What to do](old-releases.md#another-control-plane-answers-hops-into-v278-and-older).
- **`the apiserver of this node (https://…) …`: from v2.8.5.** The tool asks the API server of its own node, at the address in
  the message, and waits for it for `apiserverReadyTimeoutMinutes`. So after this HOLD look at that API server:

  ```bash
  sudo crictl ps -a --name kube-apiserver          # does it run, or does it start again and again?
  sudo crictl logs <the ID in the first column>
  ```

  When it is back: `sudo k4all-upgrade clear-hold && sudo k4all-upgrade resume`. That asks the same API server again, and
  does not run `kubeadm` a second time.

## `k4all-operator … not running`

A release can bring a new k4all-operator. The sync starts it first, and waits until it is Ready. When it does not get
Ready, the sync stops in HOLD, and the other components of the release are not there yet. The message says how long the
sync waited, and what the operator says.

How long that is depends on the operator that runs before the update:

- **Older than v0.9.0:** 45 minutes (`componentsTimeoutMinutes`).
- **v0.9.0 or newer:** it puts its old version back and goes on with it. It tries the new version three times, in about an
  hour. From v2.8.6 the sync waits for these tries. The HOLD comes about half an hour after the last one failed, so after
  about 90 minutes. Until then `status` names the try, and says until when the sync waits.

Repair the cause first. After three tries an operator from v0.9.0 on starts another one only when you ask for it:

```bash
# a ClusterUpgrade asked for the release:
kubectl annotate clusterupgrade k4all k4all.magesgate.com/retry=now --overwrite
# the timer or a command on the node started it:
kubectl annotate releasemanifest k4all k4all.magesgate.com/retry-operator=<version>
```

- **Before the HOLD** that is all. The sync sees the new try, waits for it, and goes on by itself.
- **After the HOLD** wait until the new version runs: `kubectl -n k4all-operator-system get deployment -o wide` shows it.
  Then, on the node with the HOLD: `sudo k4all-upgrade clear-hold && sudo k4all-upgrade resume`. With an operator older
  than v0.9.0 do this as soon as the cause is gone.

## The control plane is older than the kubelet

A restore brings the control plane of the backup, with its Kubernetes. The kubelet comes with the ISO. With an ISO that has
a newer Kubernetes, the control plane is then older than the kubelet of its node. Kubernetes does not support a kubelet of a
newer minor, so do not leave it like that for long. From v2.8.5 `status`, and the login of `root` on that control plane,
say so as long as it lasts.

- **The next hop to a node release brings it up**, before its reboot and like any new Kubernetes, also when that release has the
  Kubernetes that the kubelet runs already. The bootstrap node goes first, then the other control planes. A cluster patch
  does not do it.
- **No command does it at once.** Do not run `kubeadm upgrade apply` by hand: the tool first takes settings out of the cluster
  that the new Kubernetes does not have.
- **It goes up one minor at a time.** A hop to a release that is two minors ahead of the control plane stops in HOLD before
  anything is changed. When there is a release with the minor in between, the hops go through it by themselves. Otherwise
  wait for one, or install the node once more with the backup from before, and an ISO that has the Kubernetes minor of that
  backup: v2.2.4 to v2.5.0 have Kubernetes 1.35, the releases from v2.6.0 have 1.36. Then upgrade from there. What changed in
  the cluster since that backup is lost.

The tools of v2.8.4 and older look at the kubelet only. They say nothing, and leave the control plane as it is when the
release has the Kubernetes that the kubelet runs already. Such a node first goes to v2.8.5 or later, and its next hop from there
brings the control plane up.

## `bootc busy (download in progress)`

`bootc status` waits while another bootc command runs. That is a hop that downloads its image, or a `bootc switch` or
`bootc upgrade` that somebody started. From v2.7.2 `k4all-upgrade` does not wait with it:

- `status`, the agent and the preflight give up after 30 seconds and say `bootc busy (download in progress)`. That is no
  HOLD: the agent and the preflight try again by themselves, and `status` when you call it again;
- the steps of a hop give up after 300 seconds. When that is just before kubeadm runs, kubeadm and its images come from
  the internet and not from the new image. At another step the hop stops in [HOLD](#after-a-hold). When
  the download is over: `sudo k4all-upgrade clear-hold && sudo k4all-upgrade resume`.

Wait for the download. `ps aux | grep bootc` shows which command it is.

## The new release booted before kubeadm was over

A hop runs kubeadm on the old release, before its drain and its reboot. When a person boots the new release while the hop is
on HOLD before that point, for example with `bootc switch <image> --apply`, the node has the new kubelet and the control
plane can still run the old Kubernetes. From v2.8.3 `resume` does not go on then, and the HOLD says so.

Did somebody run `kubeadm upgrade` on this node since it runs the new release?

**No.** Go back, and let the hop do its work. A control plane still has its pods, because the hop drains it only after
kubeadm. So drain it first, from a control plane. A worker, and a node of a ClusterUpgrade, are drained already. On a
single node stop the VMs instead.

```bash
kubectl drain <node> --ignore-daemonsets --delete-emptydir-data
```

Then on the node:

```bash
sudo bootc rollback
sudo systemctl reboot
# once the node is back on the old release:
sudo k4all-upgrade clear-hold
sudo k4all-upgrade resume
```

The hop downloads the image again, runs kubeadm and reboots. What kubeadm did before the HOLD is not lost: it is in `/etc`
of the old release. A worker that you drained stays cordoned until you run `kubectl uncordon <node>`.

When the old release is older than v2.8.3, its `resume` does not see that the downloaded image is gone. There, start the
hop anew: `sudo k4all-upgrade clear-hold --abandon`, then `sudo k4all-upgrade run`, or a [retry of the
ClusterUpgrade](upgrade-several-nodes.md#with-a-clusterupgrade) when that had asked for the hop.

**Yes, or you do not know.** Do not go back: an older etcd would start on the data of a newer one. A person has to look:

1. Did kubeadm end without an error? Its output says so. If it failed, or nobody knows, stop here: the control plane needs
   a repair first. The backup of the hop is in `/var/lib/k4all/upgrade/backup/<from>-<to>/`.
2. On a control plane, look at its own pods. `kubectl version` does not help: another control plane can answer it.

   ```bash
   kubectl -n kube-system get pods -l tier=control-plane \
     --field-selector spec.nodeName=<node> \
     -o 'custom-columns=NAME:.metadata.name,IMAGE:.spec.containers[0].image'
   ```

   `kube-apiserver`, `kube-controller-manager` and `kube-scheduler` have the version that `kubelet --version` prints on
   the node, and `etcd` the image of a control plane that has done the hop. If one is another, stop here too.
3. When `kubectl get nodes` shows the node Ready, give the hop up on it: `sudo k4all-upgrade clear-hold --abandon`.
4. On the bootstrap node, or without one on the first control plane that you do this for, bring the components of the new
   release, which the hop did not do:
   `sudo k4all-upgrade sync-manifest`.
5. A node that was drained stays cordoned. Uncordon it as in [To give a hop up](#to-give-a-hop-up). In a ClusterUpgrade
   retry that instead: the operator then uncordons it.
