# Cluster patches

A cluster patch is a release with no OS image. It changes the cluster's ReleaseManifest and nothing on the nodes. The
components update, so their pods restart. No node drains or reboots. Why there are two kinds:
[ADR-0012](adr/0012-patches-are-cluster-or-node-patches.md).

**A cluster has two releases then:**

```text
Release:   v2.8.0
Cluster:   v2.8.1 (cluster patch, synced 2027-01-16)
```

- `Release:` is the one of the node. A cluster patch belongs to one node release, its image release, and never changes
  it: v2.8.1 is for nodes on v2.8.0.
- `Cluster:` is the one of the components (`spec.osImage.imageTag` of the ReleaseManifest). A control plane shows it. A
  worker may not read it, and its `status` says so from v2.8.3.

**Which one the cluster takes.** The newest. Each cluster patch has the whole manifest, so the ones in between are
skipped, and so is a blocked one. A cluster that runs a blocked one stays on it. When a node release is blocked, its
cluster patches are too, and a cluster on it gets none until the next node release.

**Hops come first.** When a node release is ahead that the node may take, the node hops, and takes no cluster patch of
the release that it leaves.

**With a new Rook or Ceph, storage can wait for a moment**, also after the end of the sync:

- volumes stay in use. A new volume, a snapshot or an attachment can wait 15 to 20 seconds at a time, some times in the
  first minutes;
- each node downloads the new Ceph image, 1.5 GB. On a slow disk, programs that write to it wait, and so do VMs with a
  disk on Ceph: up to about a minute in the lab, where three nodes share one disk.

## Who syncs it

One node syncs a cluster patch, the **sync node**. It is the bootstrap node. When no Node of the cluster is a bootstrap
node, because the Node of a lost machine was deleted, it is the first Ready control plane by name. While the bootstrap
node exists and is not Ready, the cluster patch waits for it.

The sync node downloads the manifest from the `https` address in the upgrade graph, and checks it before it applies it:
the sha256 is the one of the graph, it is the ReleaseManifest of that cluster patch, and it does not move kube-vip. A
node that cannot read the published graph never syncs a cluster patch: the graph in its image has no manifest.

## The three ways

| | By itself, with `mode: auto` | From the command line | With a ClusterUpgrade |
|---|---|---|---|
| Who starts it | the timer of the sync node, inside the window | `sudo k4all-upgrade run` on the sync node | you, on the Upgrades page. The operator then asks the sync node |
| What allows it | `autoAllow: patch` is enough | your command | the target of the ClusterUpgrade, and your approvals |
| When it cannot start | it waits, and tries again in the window | `run` ends with exit code 3 and "the sync cannot start yet; nothing changed" | the ClusterUpgrade waits, and its message says why |

- `run` does the hops to the newest release, then syncs the newest cluster patch of that release. `run --to v2.8.1` does
  the hops to v2.8.0, then syncs v2.8.1. `run --to v2.8.0` does only the hops. After hops the sync may have to wait for
  the other nodes: `sudo k4all-upgrade resume` on the sync node tries again.
- `plan` shows a cluster patch after the hops, as `v2.8.0 -> v2.8.1  [cluster patch] manifest sync, no reboot`. On
  another control plane the line ends with the name of the node that syncs it. A worker shows only its own hops. When
  the release of the cluster cannot be read, `plan` says `Not yet:   cannot tell whether cluster patch v2.8.1 is ahead`,
  and `run` ends with exit code 3.
- `status` on a control plane names a cluster patch that is out in its line `New:`. It does not read the upgrade graph
  itself: a timer does, every 6 hours. `sudo k4all-upgrade plan` and the Upgrades page look at once. The line `Cluster:`
  names a newer cluster patch only when the sync of it waits, runs or is on HOLD.
- During the sync the Node of the sync node has `upgrade-phase: SYNC`. Nothing is cordoned.

**A prerelease**, such as `v2.8.1-rc.1`, is for tests. No cluster takes one by itself, and `plan` does not show it. It
is synced only when somebody asks for it by name. From there the cluster goes on to v2.8.1 like any other, but only
while its upgrade graph still lists the prerelease. How a release is rehearsed:
[releasing.md](releasing.md#rehearsing-a-release).

## Why a cluster patch waits

A sync starts only when all of this is so. Until then nothing is changed, nothing is on HOLD, and it is tried again.
`status` on the sync node says why:

```text
Cluster:   v2.8.0; cluster patch v2.8.1 waits: node worker-2 reports v2.7.8, every node must run v2.8.0
```

- **Every node runs the image release, and is Ready.** One node that is behind, off, or has not reported yet holds the
  cluster patches of the whole cluster.
- **Nothing else that is large is in work**: a hop that has started or is on HOLD, a hop that the k4all-operator asked
  for, new node settings, a bridge or network of the Network page that is rolled out, waits to be confirmed or (from
  v2.8.5) could not be undone on a node and was not accepted, a change of the CNI. A hop that only waits
  before its start (`upgrade-phase: PREFLIGHT`) holds nothing.
- **The cluster is healthy.** The API server answers, and the check of the k4all-operator finds nothing that blocks,
  such as a Ceph that is not healthy.
- **The k4all-operator applies components.** With a CNI that is half removed, or with two, it does not (ReleaseManifest
  `Ready` False, reason `ComponentsHeld`). The line has its message.
- **The sync node has no open plan**, and no sync that a hop still owes.
- **The manifest can be downloaded** and passes its checks. An address that leaves `https` is not followed, and a file
  larger than 4 MiB is not read.
- **The upgrade graph lists the release of the cluster.**

A bridge or network that was rolled out without one node, because that node is not Ready or does not report its network,
waits for it with no end. The line names both. Bring the node back, or delete the Node object of a node that is gone for
good.

When it is the sync of the timer that waits, `status` also says since when, and what tries again:

```text
Waiting:   cluster patch v2.8.1, seen 2027-01-16 02:00; the timer tries again inside the window, or now: `k4all-upgrade resume`
```

**A hop waits for some of this too**, in its PREFLIGHT: for a change of the CNI, for a rollout of the node network that
did not leave out this very node, and, when it syncs the ReleaseManifest, for an operator that holds the components.

## A cluster patch sync on HOLD

Once the sync has started, a failure is a HOLD. Nothing goes back: the node did not change, and the components stay as
they are. `status` shows the reason and the components that failed.

```bash
sudo k4all-upgrade resume                 # try again
sudo k4all-upgrade clear-hold --abandon   # or give the sync up
```

- **`resume` reads the upgrade graph first.** When the manifest was written before, it only waits for the components
  again. When it was not, and the cluster patch is blocked, it drops the sync and applies nothing.
- **Given up, with a ClusterUpgrade**: the sync does not start again until the operator asks again. From v2.8.4 the whole
  upgrade stops until you act on the ClusterUpgrade: see
  [A step that you gave up](upgrade-several-nodes.md#a-step-that-you-gave-up).
- **Given up, in `mode: auto`**: the timer takes the same cluster patch again at its next look inside the window. It is
  the same with a hop. To keep it away, set `mode: manual` before you give it up.
- **What ends such a HOLD without you**: a newer cluster patch of the same image release, or a hop to a newer node
  release.

**A sync that was interrupted** goes on by itself within a minute: after a lost session, a reboot of the node, or a tool
that was killed. One case waits for you, as a HOLD: the operator had asked for the sync, the manifest was not written
yet, and the operator does not ask any more, because somebody cancelled the ClusterUpgrade.

**A sync that waits for a hop** is no failure. While a hop of another node pauses the k4all-operator, the sync waits,
and that time does not count for `componentsTimeoutMinutes`. `status` names the hop. When that hop is on HOLD, repair it
there.

**A sync whose new k4all-operator does not get Ready** has written nothing else yet. It can wait longer than
`componentsTimeoutMinutes`: see [`k4all-operator … not running`](upgrade-stopped.md#k4all-operator--not-running).

**No sync takes the cluster back to an older release**, also not `k4all-upgrade sync-manifest` or a hop after a
`bootc rollback` by hand.
