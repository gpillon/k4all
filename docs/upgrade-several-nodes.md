# An upgrade of several nodes

The nodes go one after the other: the bootstrap node first, then the other control planes, then the workers. The normal
way, in Headlamp, is in [Upgrade a cluster](upgrades.md#in-headlamp).

## The three ways

| Way | What you do | What k4all does |
|---|---|---|
| **A ClusterUpgrade** | `mode: managed` on every node, then start it on the Upgrades page or with `kubectl` | the order, the drain, the hop and the uncordon of each node. It checks each drain first, and can [apply fixes](upgrade-checks.md) |
| **From the command line** | `sudo k4all-upgrade run` on each node, in the order above, and the drain of each worker | the hop and, on a control plane, its drain |
| **The timer** (`mode: auto`) | the drain of each worker | the same, in the window. The nodes do not know of each other's window: a node whose turn has not come waits, and tries again every 15 minutes while the window is open |

Use a ClusterUpgrade. To set the mode, on every node:

```bash
printf 'mode: managed\n' | sudo tee /etc/k4all-upgrade.yaml     # this replaces the file
```

## With a ClusterUpgrade

Set the release on the `ClusterUpgrade` with the name `k4all`, there is only this one, or on the Upgrades page of the
[k4all addon](headlamp-plugin.md):

```bash
kubectl patch clusterupgrade k4all --type merge -p '{"spec":{"targetRelease":"v2.8.2"}}'
kubectl get clusterupgrade k4all -w                                        # follow it
kubectl patch clusterupgrade k4all --type merge -p '{"spec":{"paused":true}}'    # no further node starts; false goes on
```

The k4all-operator goes hop by hop, and in each hop node by node. It lets the node
[download the image](upgrade-internals.md#what-a-hop-does) (from v2.8.6), cordons and drains it, asks it for the hop with an
annotation, and uncordons it when it is back. The first node starts when the check of its drain finds nothing that blocks:
see [Before you upgrade](upgrade-checks.md).

- **It works in every mode of the nodes**, also outside the window and for a minor. `managed` only keeps the timer from
  starting a hop next to it.
- **A node takes only the hop that `k4all-upgrade plan` shows next.** For another target it is on HOLD with
  `upgrade-reason: TargetRejected`, and nothing starts. Set a right one, and the node goes on within a minute.
- **A HOLD in a hop** is repaired on the node: see [When an upgrade stops](upgrade-stopped.md). Then the ClusterUpgrade goes on
  by itself. After `clear-hold --abandon` it does not: retry it, on the page or with

  ```bash
  kubectl annotate clusterupgrade k4all k4all.magesgate.com/retry=now --overwrite
  ```

- **New [node settings](node-settings.md) and an upgrade never change a node at the same time.** The one that starts later
  waits.

What each node says about its hop is in [its annotations](upgrade-internals.md#what-a-node-says).

### The node that runs the operator

The node with the operator's pod goes last among the nodes of its type. When every other pod has left it, the operator evicts its own
pod, once. The new one starts on another node, and goes on with the upgrade. That needs another node that is Ready and
schedulable. On the only control plane it stays, and goes on when the node is back.

### The only control plane

While the only control plane reboots, the cluster has no API: the pods on the other nodes run on, and nothing new starts.
From vNEXT its drain moves only what another node can take:

| On the node | What happens |
|---|---|
| a pod that another node can take | it is evicted and starts there, as in every drain |
| a pod that no other node can take: its volume is on this node, its node selector or affinity admits no other, the others have a taint that it does not tolerate, or a required anti-affinity keeps it off them | it runs until the reboot, and starts again when the node is back |
| the cluster's DNS (`k8s-app=kube-dns` in `kube-system`) | one Ready pod stays, also when another node could take it |
| a pod that declares no controller | it stays, and starts again after the reboot. With `restartPolicy` `Never` or `OnFailure` it [holds the node](upgrade-drains.md#pods-that-declare-no-controller) |

- **A full node counts as one that can take the pod.** The pod is evicted, and waits for room. `NoRoomElsewhere` and `Capacity`
  in [the check](upgrade-checks.md) say so before. A pod that asks for more than a node has in all, or for a device that it
  does not have, stays.
- **A node that is not Ready for 2 minutes takes nothing.** When every other node is lost, the drain ends with what is
  left on the control plane, and the hop goes on. No budget is waited for then.
- **A budget still asks before the node is cordoned**, when it allows fewer pods away than stay. A database with one
  instance is the usual case. Its pod is not evicted, but the reboot stops it all the same:
  [your answer](upgrade-checks.md#your-answers) lets the node go on.
- **What stays gets its time to stop.** Before the reboot `k4all-upgrade` stops kubelet and then each pod, with the pod's own
  `terminationGracePeriodSeconds`, up to `podStopMaxSeconds`. It runs no `preStop` hook,
  and the pod has no network any more while it stops.

The check lists what stays under `StopsAtReboot`. `DNSElsewhere` says that no Ready DNS pod is on the node: then its pods
find no name after the reboot until another node answers. To have one there, keep the other nodes closed while a DNS pod
is made again:

```bash
kubectl -n kube-system get pods -l k8s-app=kube-dns -o wide
kubectl cordon <each other node>
kubectl -n kube-system delete pod <one of the DNS pods>
kubectl uncordon <each other node>      # when the new one is Running
```

Every other node is drained whole. So is a control plane when there are several, and the only one when
`k4all-upgrade run` drains it from the command line. The reasons are in
[ADR-0032](adr/0032-the-only-control-plane-keeps-what-no-other-node-can-take.md).

## From the command line

Run `sudo k4all-upgrade run` on the bootstrap node. When it is Ready on the new release, go to the next control plane, and then
to the workers, one at a time. A hop goes on when your session is lost: its lines are in the journal
(`journalctl -t k4all-upgrade`), and `sudo k4all-upgrade status` shows where it is.

**A worker needs a drain from you.** It has no rights to evict pods. The same is true for a control plane without
`/etc/kubernetes/admin.conf`. From a control plane, before the hop:

```bash
kubectl label node <node> k4all.magesgate.com/draining=true      # keeps the k4all-operator away from it
kubectl drain <node> --ignore-daemonsets --delete-emptydir-data
# the hop of the node; when it is back:
kubectl uncordon <node>
kubectl label node <node> k4all.magesgate.com/draining-
```

The tool leaves a cordon that is yours, also after the reboot. When the drain does not end, see
[Drains that never end](upgrade-drains.md#drains-that-never-end).

| `k4all-upgrade` checks | It does not check |
|---|---|
| a control plane does not go before the bootstrap node | that a worker goes after the control planes. It sees only that no worker gets a newer Kubernetes than the API server has |
| a control plane does not get a newer Kubernetes than the cluster has | that only one node goes at a time |
| all nodes are Ready, on a control plane | that the pods of the node before are back |

**A hop whose turn has not come waits.** That is no HOLD, and nothing is downloaded. `status` has the reason as `Waiting:`,
and so has the annotation `upgrade-message`:

- `run` ends with exit code 3 and leaves no plan. Run it again later.
- The hop of the timer is tried again while the window is open, and that of a ClusterUpgrade every minute.
  `sudo k4all-upgrade resume` tries at once, for the timer also only inside the window.

A reboot for another reason never starts a hop that waits.

When the bootstrap node is gone for good, any control plane finishes an upgrade that keeps the Kubernetes version. For one
that changes it, another control plane has to take its place, by hand: see
[When the bootstrap node is lost](#when-the-bootstrap-node-is-lost).

## Two control planes

Use one control plane, or three. etcd needs more than half of its members, so with two control planes it needs both. Each
time one of them reboots, the API is away until it is back, 35 to 80 seconds, also with a virtual IP. The workloads go on, but
nothing can change them.

## When the bootstrap node is lost

The bootstrap node created the cluster. In an upgrade it goes first and runs `kubeadm upgrade apply`. As the first node, it
also brings the components of the release at its end. These steps are for a cluster with three or more control planes whose bootstrap node
is gone for good. A node that is only off comes back: wait for it.

It assumes that the API endpoint still answers: a VIP (kube-vip), or a custom
endpoint that reaches the other control planes. When the lost node held the
VIP, the API is away for about 15 to 20 seconds, until another control plane takes
it. When the endpoint is the bootstrap node's own name
(`apiEndPointUseHostName`, [networking.md](networking.md)), every kubeconfig
names the lost node, and this section does not cover it.

**What goes on:** etcd has two of its three members, so the API and the workloads go on. Nodes can still join: each control
plane makes a join command, with `sudo /var/opt/k4all/bin/generate_join.sh control`. Do not use the one that it prints
without `sudo`.

For about 6 minutes after the loss, the pods of the lost node still show
`Running`. Then they start on other nodes. The k4all-operator can be one of
them, and so can TopoLVM's controller, CoreDNS and cert-manager.

**What stops, and when:**

| When | What happens |
|---|---|
| While the lost Node object exists | A ClusterUpgrade stands still with `waiting for <node> to be Ready`. When the k4all-operator ran on the lost node, it first shows `Idle` with no message for about 6 minutes, until the operator runs on another node. A hop from the command line waits 5 minutes (`apiserverReadyTimeoutMinutes`) and stops with `nodes not Ready: <node>`. Without a dedicated ingress IP, the ingress IP stays the lost node's address, where nothing answers |
| After the Node is deleted, a hop to v2.8.6 or later that keeps the Kubernetes version | Nothing stops. The first control plane that ends its hop runs the manifest sync, and the others find it done |
| After the Node is deleted, a hop to a release before v2.8.6 that keeps the Kubernetes version | The hop goes through on every node, and **no node runs the manifest sync**. The nodes run the new release and the cluster keeps the old components and the old operator. The tool only writes `no bootstrap Node found` in its log. With the k4all-operator v0.9.0 or later the ClusterUpgrade is Failed, `NotSynced`, and names the command of step 4. Before v0.9.0 it ends Succeeded |
| After the Node is deleted, a hop that changes Kubernetes | Every control plane waits with `the cluster is at <version>; run the upgrade on the bootstrap node first`, and every worker with `the apiserver is at <version>; upgrade the control plane to <version> first`. Nothing changes on any node |
| After the Node is deleted, without a dedicated ingress IP | The ingress IP moves to the first control plane by name. The ingress domain `<ip>.nip.io` changes with it, and so do the names of k4all's own routes. Your own Ingresses keep the old `<ip>.nip.io` name, where nothing answers: change them by hand |

**Who runs the manifest sync.** At the end of its hop, a control plane on v2.8.6 or later compares the release of the cluster
with its own. When the cluster's is older, it applies the ReleaseManifest. It does nothing when the cluster has that release or
a newer one, so an older manifest never comes back. That is true also with a bootstrap node:

- When two control planes come to it at the same time, the second one waits for the first. Its `upgrade-message` says
  `waiting: node <name> applies a release manifest first`.
- A cluster whose upgrades to releases before v2.8.6 left the old components there gets the new ones with its next hop, to
  v2.8.6 or later.
- When the API server does not answer at that moment, the hop does not fail. The node runs the new release already, waits
  with no time limit, and goes on when the API server is back. `sudo k4all-upgrade status` on the node says so as `Waiting:`.

Step 1 is always necessary. Steps 2 and 3 make another control plane the bootstrap node, by hand, which an upgrade needs
before it changes the Kubernetes version.

**1. Delete the Node and its etcd member.** From a control plane:

```bash
kubectl get nodes -o custom-columns='NODE:.metadata.name,TYPE:.metadata.annotations.k4all\.magesgate\.com/node-type'
kubectl delete node <lost-node>
kubectl -n kube-system get pods -l component=etcd
kubectl -n kube-system exec <etcd-pod> -- etcdctl \
  --cacert /etc/kubernetes/pki/etcd/ca.crt --cert /etc/kubernetes/pki/etcd/peer.crt \
  --key /etc/kubernetes/pki/etcd/peer.key member list
kubectl -n kube-system exec <etcd-pod> -- etcdctl \
  --cacert /etc/kubernetes/pki/etcd/ca.crt --cert /etc/kubernetes/pki/etcd/peer.crt \
  --key /etc/kubernetes/pki/etcd/peer.key member remove <member-id>
```

The first command shows which Node has the type `bootstrap`. In the first
minutes after the loss, `kubectl delete node` prints `deleted` and then waits
for about 5 minutes: the Node has the finalizer `topolvm.io/node`, and
TopoLVM's controller has to start on another node first. Do not interrupt it.

`<etcd-pod>` is the etcd pod of a control plane that runs; `<member-id>` is
the first column of the lost node's line in `member list`. After it,
`kubectl get nodes` no longer lists the lost node, and `member list` shows one
line for each control plane that is left, all `started`. Remove the member
also when no upgrade is near: with one member dead, etcd cannot lose another.

Two control planes have no member to spare. When one of them reboots, etcd has
no quorum and the API is away: 50 to 56 seconds for each control plane in a
hop. Join a third control plane soon.

A machine that comes back after this step must not start as it is: its etcd
member is gone. Install it again and join it as a new control plane. In its
hops it finds that the cluster has the manifest, and applies none.

**2. Choose the control plane that takes over.** Without a dedicated ingress
IP, the ingress IP follows the bootstrap node. Within half a minute after
step 1 it is on the first control plane by name: take that node, and it does
not move again.

```bash
kubectl get clusterconfig k4all-cluster-config -o jsonpath='{.status.ingress.ip}{"\n"}'
kubectl get nodes -o wide
```

**3. Write the node type.** On the chosen node:

```bash
cat /etc/node-type                     # control
ls /opt/k4all/k8s-setup-init.done      # must exist
echo bootstrap | sudo tee /etc/node-type
```

The file `k8s-setup-init.done` is what keeps the bootstrap node's first-boot
step, `kubeadm init`, from ever running on this node. Every control plane
that joined has it; if it is missing, stop here.

`k4all-upgrade` reads the file each time it runs, so the node goes first and
runs `kubeadm upgrade apply` from now on. Within about a
minute the node says so in the cluster, and the operator's upgrade order and
the ingress IP follow that annotation:

```bash
kubectl get node <node> -o jsonpath='{.metadata.annotations.k4all\.magesgate\.com/node-type}{"\n"}'   # bootstrap
```

Change nothing else. The node keeps its name `kube-control-…`, which is
harmless. Do not enable the bootstrap node's units by hand:
`fck8s-operator-deploy.service` would apply this node's own
`/etc/k4all-config.yaml` as the ClusterConfig. A k4all backup carries the
node type, so a backup of this node taken before the change still restores it
as a control plane.

**4. If a hop went through without its sync.** Compare the cluster's release
with the nodes':

```bash
kubectl get releasemanifest k4all -o jsonpath='{.spec.osImage.imageTag}{"\n"}'
kubectl get nodes -o custom-columns='NODE:.metadata.name,RELEASE:.metadata.annotations.k4all\.magesgate\.com/release'
```

When every node reports one release and the first command prints an older
one, the manifest sync of that release did not run (every 2.7 release syncs
its manifest). Run it on a control plane that runs that release, the new
bootstrap node or another one:

```bash
sudo k4all-upgrade sync-manifest
```

It applies the ReleaseManifest of the release the node runs: the operator
first, then every component, and it waits for them. So do not run it on a
node that is behind the others. When it ends, the first command prints the
nodes' release.

**5. The next hop** starts on the new bootstrap node, as on any cluster: see
[Hops from the command line](#from-the-command-line), or start a
ClusterUpgrade.
