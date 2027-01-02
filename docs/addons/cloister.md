# Cloister, clusters inside the cluster

Cloister runs whole Kubernetes clusters inside your k4all cluster. Each of these **hosted clusters** has a control plane
and an etcd of its own, which run here as pods, and nodes of its own. One for each team, one for each test, or one with
another version of Kubernetes: you make it in Headlamp, and delete it when nobody needs it.

## What you can do

| Area | What it has |
|---|---|
| Clusters | make a cluster with a version of Kubernetes of your choice, upgrade it, delete it, and see what runs in it |
| Node pools | groups of equal nodes; make them larger or smaller |
| Access | who may see or manage a cluster, with the sign-in that they have here; a kubeconfig that ends on a date |
| Headlamp | a hosted cluster in Headlamp's own list of clusters, with all of its pages |
| Snapshots | copies of a cluster's etcd, by a schedule or at once, and the way back to one |
| Hosts and providers | physical machines as nodes, and other providers through Cluster API |

Nodes are of three kinds, and one cluster can have all of them:

| Nodes as | Good for | They need |
|---|---|---|
| virtual machines | teams, production, people you do not know: each node has a kernel of its own | Virtualization, `features.virt` |
| pods | tests, CI, people you trust: ready in under a minute, but they share the kernel of the k4all node | `isolation.allowSharedKernel: true` in the hosted cluster |
| physical machines | databases, GPUs | Cloister's boot server, `features.cloister.bootServer` |

## Turn it on

In Headlamp under **k4all → Settings → Features**, turn on **Hosted clusters (Cloister)**, or in the ClusterConfig:

```bash
kubectl patch clusterconfig k4all-cluster-config --type merge \
  -p '{"spec":{"features":{"cloister":{"enabled":true}}}}'
```

This installs Cloister and what it is built on, [Cluster API](https://cluster-api.sigs.k8s.io) and
[Kamaji](https://kamaji.clastix.io). Do not turn it on in a cluster that runs one of these two already.

**The boot server for physical machines** has a setting of its own, `features.cloister.bootServer.enabled`, from v2.8.6. It
also runs without hosted clusters, and then without Cluster API and Kamaji. A machine that starts from it becomes a node of
a hosted cluster, or [of this k4all cluster](../add-and-remove-nodes.md#machines-that-wait-in-cloister). See
[Physical machines](../cloister.md#physical-machines).

When the card says that all is installed, **Cloister** is in Headlamp's sidebar. **Cloister → New cluster** makes the
first one. The same with `kubectl`, here with two virtual machines as nodes:

```yaml
apiVersion: cloister.magesgate.com/v1alpha1
kind: HostedCluster
metadata:
  name: demo
spec:
  kubernetesVersion: v1.36.8
---
apiVersion: cloister.magesgate.com/v1alpha1
kind: NodePool
metadata:
  name: workers
  namespace: cloister-demo
spec:
  clusterName: demo
  provider: vm
  replicas: 2
  parameters: {cores: 2, memory: 4Gi, diskSize: 20Gi}
```

```bash
kubectl get hostedclusters
```

## Roles

| Role | Can |
|---|---|
| `cloister-viewer` | see clusters, pools and machines, and look inside a hosted cluster. Never a Secret |
| `cloister-operator` | also make, change and delete node pools, take snapshots, get a kubeconfig that only reads |
| `cloister-admin` | also make, change and delete clusters, work in them as administrator, restore a snapshot |

An operator decides what runs as root on the nodes of the pools: give this role to people you trust with them. Rights on
one hosted cluster only are set in that cluster, under **Access**.

## Limits

- The version of a hosted cluster goes up one minor at a time, and never down.
- A snapshot holds the objects of a hosted cluster, not the data in its volumes. It lies on a volume of this cluster, so
  it does not help when that storage is lost.
- Turning Cloister off is refused while a hosted cluster exists. Turning the boot server off waits while a machine installs
  itself as a node of this cluster.

## More

[Hosted clusters with Cloister](../cloister.md) goes deeper: nodes in an upgrade of k4all, Headlamp's list of clusters,
physical machines, turning it off. [Cloister on GitHub](https://github.com/kalik1/cloister) has the guides on access,
isolation and restores.
