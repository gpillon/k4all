# Add and remove nodes

A cluster starts with its bootstrap node. Others join it by hand: a command on a control plane makes a code, and a
command on the new node takes it.

## Before the first one joins

**More control planes need an API address that belongs to no single node.** That is kube-vip, or a load balancer of your
own, and it is chosen when the first node is installed. A cluster from the `k4all-bootstrap` ISO has neither. It takes
workers, and kubeadm refuses a second control plane. See [kube-vip.md](kube-vip.md).

**Have one control plane or three, not two.** etcd, the database of the cluster, works while more than half of its
members are there. With two it needs both, so the API is away each time one of them restarts.

**Set how the nodes upgrade.** By default each node upgrades itself, and a worker waits until you drain it. On a cluster
with more than one node, let the operator take them in order and drain them. On each node:

```bash
printf 'mode: managed\n' | sudo tee /etc/k4all-upgrade.yaml     # replaces the file
```

You then start an upgrade in Headlamp: see [upgrades.md](upgrades.md).

**Look at what a new node gets by itself:**

- With Rook, by default every blank disk of a node becomes a disk of Ceph: see [Which disks](rook.md#which-disks).
- A bridge of the Network page that is for all nodes comes to the new one too.
- On a cluster of control planes only, MetalLB announces from them. With the first worker it announces from the workers:
  see [LoadBalancer addresses from the control plane](networking.md#loadbalancer-addresses-from-the-control-plane).

## Add a node

**1. Take the ISO of the release that your nodes run.** On a node, the line `Release:` says it, not the line `Cluster:`:

```bash
sudo k4all-upgrade status
```

**2. Install the machine** with `k4all-worker` or `k4all-control`, or with `k4all-attended` and that role. The first two
ask nothing and erase the disk. The settings of the cluster, such as the CNI and kube-vip, are not asked again: the node
takes them from the cluster. See [install.md](install.md) for the ISO and the first login.

The node restarts once more after the installation, and then waits. Its name is `kube-worker-` or `kube-control-` with
five characters. From v2.8.5 it takes no automatic update while it waits, so it does not get ahead of the cluster:
`k4all-upgrade status` says `Install:   waits for the join`. `sudo k4all-upgrade run` still updates it.

**3. Make the code**, on a control plane that works. Give the full path, and `sudo`: without it the script shows an
error and prints a code that does not work.

```bash
sudo /var/opt/k4all/bin/generate_join.sh worker      # or: control
```

For a worker the command goes on running: it waits for the node, gives it the role `worker`, and deletes the token. Leave
it open until it ends.

**4. Join**, on the new node:

- from v2.8.3, run this, and paste the code on one line when it asks:

  ```bash
  sudo /var/opt/k4all/bin/join_cluster.sh
  ```

- up to v2.8.2, give the code as the argument:

  ```bash
  sudo /var/opt/k4all/bin/join_cluster.sh '<code>'
  ```

**The code is a secret.** It lets a node into the cluster, and for a control plane it opens the certificates. As an
argument it stays in the journal of the new node. The token works for a day, the key for a control plane for two hours.

**5. Look**, on a control plane:

```bash
kubectl get nodes -o wide
```

The new node is `Ready` after some minutes, when its network pods run. A control plane also has a pod of etcd, and with
kube-vip one of kube-vip:

```bash
kubectl -n kube-system get pods -o wide | grep -e etcd -e kube-vip
```

A control plane takes your workloads as well: k4all removes the taint that would keep them away.

## When the join fails

| What you see | What to do |
|---|---|
| `Not joining: see the error above about the API endpoint` | The node does not find the API address. A name has to resolve on each node: see [What to do](networking.md#what-to-do) |
| five minutes without a word after `Running pre-flight checks`, then an error | The code has expired. Make a new one. The node did not change, so it does not have to be installed again |
| a control plane whose join stopped halfway | Do not try again on top of it. The login prompt of the node says so: see [upgrades.md](upgrades.md) |

## Remove a node

This is for a node that goes for good. For one that comes back, `kubectl drain` is enough, and `kubectl uncordon`
afterwards.

> **The volumes on the node go with it.** A volume of the class `topolvm-provisioner` is on the disk of one node. When
> you delete the Node, TopoLVM deletes the claims that have their volume there. Back up what you want to keep first.

Think of these before you begin:

- **The bootstrap node** has jobs in an upgrade that no other node does. Another control plane has to take them over:
  see [When the bootstrap node is lost](upgrade-several-nodes.md#when-the-bootstrap-node-is-lost), steps 2 and 3.
- **From three control planes to two** the cluster has no control plane to spare. Add the new one soon.
- **Disks of Ceph** on the node have to leave Ceph first. Rook's guide for it is
  [Ceph OSD Management](https://rook.io/docs/rook/latest-release/Storage-Configuration/Advanced/ceph-osd-mgmt/).

**1. Empty the node**, from a control plane that stays:

```bash
kubectl drain <node> --ignore-daemonsets --delete-emptydir-data
```

It ends with `drained`. A pod that may not be moved holds it, and the message names the pod.

**2. Only for a control plane: take it out of etcd.** `<etcd-pod>` is the etcd pod of a control plane that stays:

```bash
kubectl -n kube-system get pods -l component=etcd -o wide
kubectl -n kube-system exec <etcd-pod> -- etcdctl \
  --cacert /etc/kubernetes/pki/etcd/ca.crt --cert /etc/kubernetes/pki/etcd/peer.crt \
  --key /etc/kubernetes/pki/etcd/peer.key member list
```

The first column of the line with the name of the node is the ID of the member:

```bash
kubectl -n kube-system exec <etcd-pod> -- etcdctl \
  --cacert /etc/kubernetes/pki/etcd/ca.crt --cert /etc/kubernetes/pki/etcd/peer.crt \
  --key /etc/kubernetes/pki/etcd/peer.key member remove <member-id>
```

`member list` then has one line for each control plane that stays, all `started`.

**3. Switch the machine off**, so that it does not go on with its old pods. With kube-vip it could otherwise still answer
for the API address.

**4. Delete the Node:**

```bash
kubectl delete node <node>
kubectl get nodes
```

The command can print `deleted` and then wait, because TopoLVM's controller removes the finalizer `topolvm.io/node` of the Node. When its one pod was on the node that you remove, this takes about six minutes, until Kubernetes has started the pod on another node. Do not interrupt it.

**Do not start the machine again as it is.** To use it again, install it, and join it as a new node.
