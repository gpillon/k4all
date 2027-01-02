# Hosted clusters with Cloister

k4all can run Kubernetes clusters inside this one, with
[Cloister](https://github.com/kalik1/cloister): each **hosted cluster** has a
control plane and an etcd of its own, which run here as pods, and nodes that
are virtual machines, pods or physical machines. It is optional:
`features.cloister.enabled: true` installs

- the engine: [Cluster API](https://cluster-api.sigs.k8s.io) with its kubeadm
  bootstrap provider (namespaces `capi-system` and
  `capi-kubeadm-bootstrap-system`) and [Kamaji](https://kamaji.clastix.io)
  (`kamaji-system`), which runs the control planes;
- Cloister, in the namespace `cloister-system`: its controller, and the
  gateway through which the console reaches the hosted clusters;
- the Cloister console in Headlamp, and its roles.

No hosted cluster exists until you make one, in **Cloister → New cluster**.

Cloister's **boot server**, from which physical machines start, has a switch of
its own, and runs with hosted clusters or without them: see
[Physical machines](#physical-machines).

## Turn it on

In the console: **Settings → Features**, turn on **Hosted clusters
(Cloister)**, then review and apply. The card shows Cloister
and its engine as they install, and, when it is turned off, what
k4all-operator keeps while hosted clusters exist.

Or in the ClusterConfig:

```yaml
spec:
  features:
    cloister:
      enabled: true
```

```bash
kubectl patch clusterconfig k4all-cluster-config --type merge \
  -p '{"spec":{"features":{"cloister":{"enabled":true}}}}'
```

Everything else is done in Cloister: the clusters, their node pools, and
Cloister's own settings.

A cluster that already runs Cluster API or Kamaji: do not turn Cloister on
there. k4all applies its own versions of their CRDs, which the whole cluster
shares, and of everything in the namespaces above.

## Nodes

| Nodes as | Needs | Good for |
|---|---|---|
| Virtual machines | Virtualization (`features.virt`) | teams, production, people you do not know: each node has a kernel of its own |
| Pods | `isolation.allowSharedKernel: true` in the hosted cluster | tests, CI, people you trust: a node starts in under a minute, but shares the kernel of the k4all node it runs on |
| Physical machines | the [boot server](#physical-machines) | databases, GPUs |

A node that is a pod is Cloister's to make again: when a ClusterUpgrade
drains the k4all node it runs on, the pod is evicted and Cloister brings a
new node up on another k4all node. On a cluster of one node, that is after the
upgrade. What ran on that hosted node is stopped meanwhile, so give such pools
more than one k4all node, or expect the pause.

## Physical machines

A physical machine starts from Cloister's boot server, and then waits in the
list of hosts until somebody approves it. It becomes a node of a hosted cluster,
or [a node of this k4all cluster](add-and-remove-nodes.md#machines-that-wait-in-cloister).

From v2.8.6 k4all installs the boot server. Turn it on with **Turn on the boot
server** on the page **k4all > Add node** in Headlamp, or in the ClusterConfig:

```bash
kubectl patch clusterconfig k4all-cluster-config --type merge \
  -p '{"spec":{"features":{"cloister":{"bootServer":{"enabled":true}}}}}'
```

| `cloister.enabled` | `cloister.bootServer.enabled` | What k4all installs |
|---|---|---|
| `true` | `false`, or left out | hosted clusters, with virtual machines and pods as nodes |
| `false` | `true` | the boot server, the list of hosts and the console. No hosted clusters, no Cluster API and no Kamaji |
| `true` | `true` | all of it |

- **It needs** a volume of 5 GiB, so a default StorageClass, and a way to the
  internet: it downloads the system that the machines start, about 1 GB for each
  architecture. It does not use the proxy of the ClusterConfig, and has
  [a setting of its own](https://github.com/kalik1/cloister/blob/main/docs/bare-metal.md#room-and-downloads).
- **The machines need** 4 GiB of memory, and a way to the nodes at port 30443,
  and at port 30080 when they start from the network.
- **k4all turns the machines on in Cloister's settings** (`spec.metal.enabled`),
  and off again with the boot server.
- **The condition `CloisterBootServerReady`** of the ClusterConfig says whether
  the boot server runs, or what it waits for.

How to make a boot media, and how to start a machine from it or from the network:
[Cloister's guide](https://github.com/kalik1/cloister/blob/main/docs/bare-metal.md).

**Did you add the boot server yourself, from the file `cloister-boot.yaml`?** Up
to v2.8.5 that was the way. Turn the setting on after the upgrade to v2.8.6: k4all
then updates that boot server and looks after it, with the volume, the hosts, the
boot media and the certificate that are there. While the setting is off, k4all
leaves the boot server alone, and it stays at its old version beside the new
Cloister.

Turning hosted clusters on or off changes nothing for the hosts and the boot
media. Turning the boot server off: see [Turning it off](#turning-it-off).

## Roles

| Role | Can |
|---|---|
| `cloister-viewer` | see the clusters, pools and machines, and look inside a hosted cluster; never a Secret |
| `cloister-operator` | also make, change, scale and delete node pools, take snapshots, get a read-only kubeconfig. It decides what runs as root on the nodes: give it only to people you trust with them |
| `cloister-admin` | also make, change and delete clusters, work inside them as administrator, restore a snapshot, get an administrator kubeconfig or a join token |

Nobody has one until you bind it. The admin token can do everything.
[Cloister's page on access](https://github.com/kalik1/cloister/blob/main/docs/access.md)
has the details, and how to give rights on one hosted cluster only.

## A hosted cluster in Headlamp's own list

Cloister's pages show what runs in a hosted cluster. Headlamp can also have
the cluster in its own list of clusters, next to this one (`main`), with
every page it has: turn on **List it in Headlamp** for the cluster, in
**People** when you make or edit it or in its **Access** tab
(`spec.access.listInHeadlamp`).

Headlamp gets no credential for it. Cloister writes the list, a kubeconfig
without credentials, to the ConfigMap `cloister-clusters` of the namespace
`headlamp`, which k4all has Headlamp read; each cluster in it leads to
Cloister's gateway at this cluster's own API server. So:

- open the cluster in Headlamp and sign in with the token you use for
  `main`, once for each hosted cluster. Until then Headlamp's home page says
  "Insufficient permissions" beside it;
- you do in it what your role here allows: `cloister-viewer` and
  `cloister-operator` look, `cloister-admin` works as administrator;
- everybody who can open Headlamp sees the names of the listed clusters.

The cluster shows up within a minute, without a restart of Headlamp. A hosted
cluster named `main` cannot be listed.

If `componentOverrides.headlamp` sets `config.extraArgs`, your list takes the
place of k4all's, as with Helm: keep `-kubeconfig=/headlamp/cloister/config`
in it.

## What k4all owns, and what Cloister owns

k4all owns the installation: the engine, Cloister and its boot server, at the
version its release pins. Cloister owns every hosted cluster and what it makes for it,
and its settings ([ADR-0015](adr/0015-k4all-installs-cloister-and-its-engine.md)).

## Turning it off

Turning Cloister off never deletes a hosted cluster. It is refused while one
exists, or while a Cluster of Cluster API or a TenantControlPlane of Kamaji
does, whoever made it: the engine, Cloister and the console all stay. The
message of the components `cloister` and `cloister-engine` in the
ReleaseManifest's status says which:

```bash
kubectl get releasemanifest k4all \
  -o jsonpath='{.status.components.cloister.message}'
```

Turn Cloister back on, or delete the clusters in Cloister. That destroys
them, with their data. Once none is left, Cloister goes first, then the
engine.

The boot server goes with its own setting, `bootServer.enabled: false`. That
waits while a machine installs itself as a node of this cluster, because its disk
is erased by then: the message of the component `cloister-boot` names it. The
machines that are nodes already go on. With the boot server goes its volume, so it
downloads the systems again when it comes back.

The CRDs stay, with Cloister's settings and node providers. The namespace
`cloister-system` stays while a registered physical machine or a boot medium is in
it, with the certificate that the boot media trust. Turned on again, Cloister
finds them.
