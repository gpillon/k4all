# Hosted clusters with Cloister

k4all can run Kubernetes clusters inside this one, with
[Cloister](https://github.com/kalik1/cloister): each **hosted cluster** has a
control plane and an etcd of its own, which run here as pods, and nodes that
are virtual machines or pods. It is optional:
`features.cloister.enabled: true` installs

- the engine: [Cluster API](https://cluster-api.sigs.k8s.io) with its kubeadm
  bootstrap provider (namespaces `capi-system` and
  `capi-kubeadm-bootstrap-system`) and [Kamaji](https://kamaji.clastix.io)
  (`kamaji-system`), which runs the control planes;
- Cloister, in the namespace `cloister-system`: its controller, and the
  gateway through which the console reaches the hosted clusters;
- the Cloister console in Headlamp, and its roles.

No hosted cluster exists until you make one, in **Cloister → New cluster**.

It needs the k4all-operator that brings `features.cloister`. v0.7.3 and older
do not know the feature, and install nothing.

## Turn it on

In the ClusterConfig:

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

Cloister can also use physical machines as nodes. On k4all that does not
work yet: they start from Cloister's boot server, which is not in the file
k4all installs.

A node that is a pod has no controller that would make it again elsewhere,
so a ClusterUpgrade does not drain the k4all node it runs on: the node waits,
and the upgrade names the pod (see
[upgrades.md](upgrades.md#pods-that-declare-no-controller)). Scale such pools
to 0, or delete their machines in Cloister, before you upgrade.

## Roles

| Role | Can |
|---|---|
| `cloister-viewer` | see the clusters, pools and machines, and look inside a hosted cluster; never a Secret |
| `cloister-operator` | also make, change, scale and delete node pools, take snapshots, get a read-only kubeconfig. It decides what runs as root on the nodes: give it only to people you trust with them |
| `cloister-admin` | also make, change and delete clusters, work inside them as administrator, restore a snapshot, get an administrator kubeconfig or a join token |

Nobody has one until you bind it. The admin token can do everything.
[Cloister's page on access](https://github.com/kalik1/cloister/blob/main/docs/access.md)
has the details, and how to give rights on one hosted cluster only.

## What k4all owns, and what Cloister owns

k4all owns the installation: the engine and Cloister, at the versions its
release pins. Cloister owns every hosted cluster and what it makes for it,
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

The CRDs of both stay, with Cloister's settings and node providers. The
namespace `cloister-system` stays while a registered physical machine or a
boot medium is in it. Turned on again, Cloister finds them.
