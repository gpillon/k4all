# Add and remove nodes

A cluster starts with its bootstrap node. The console adds others: with a file, from which the new machine installs
itself and joins, or with a code, which you type on it. With the boot server of Cloister, a machine that started from
its boot media also becomes a node with a few clicks. Without the console, a command on a control plane makes the
code.

## Before the first one joins

**More control planes need an API address that belongs to no single node.** That is kube-vip, or a load balancer of your
own, and it is chosen when the first node is installed. A cluster from the `k4all-bootstrap` ISO has neither. It takes
workers, and kubeadm refuses a second control plane. See [kube-vip.md](kube-vip.md).

**Have one control plane or three, not two.** etcd, the database of the cluster, works while more than half of its
members are there. With two it needs both, so the API is away each time one of them restarts.

**A new node upgrades with the others.** You start an upgrade in Headlamp, and the operator takes the nodes in order and
drains them: see [upgrades.md](upgrades.md). When the other nodes have an `/etc/k4all-upgrade.yaml`, write the same one
on the new node.

**Look at what a new node gets by itself:**

- With Rook, by default every blank disk of a node becomes a disk of Ceph: see [Which disks](rook.md#which-disks).
- A bridge of the Network page that is for all nodes comes to the new one too.
- On a cluster of control planes only, MetalLB announces from them. With the first worker it announces from the workers:
  see [LoadBalancer addresses from the control plane](networking.md#loadbalancer-addresses-from-the-control-plane).

## Add a node

From k4all v2.8.6 the console does it: open **k4all > Add node** in Headlamp, as an administrator of the cluster. Choose
what the node is for, a worker or a control plane. When the cluster cannot take a second control plane, the page says
so. Then there are two ways, and a third one for a [machine that waits in Cloister](#machines-that-wait-in-cloister).

**What the new node needs:**

| Way | A worker | A control plane needs also |
| --- | --- | --- |
| Every way | The machine reaches the API address of the cluster | An API address that the control planes share; no upgrade of the cluster under way or paused; each member of etcd Ready; no other request for a control plane open |
| [With a file](#with-a-file-nothing-to-type-on-the-new-machine) | Every node runs k4all v2.8.6 or later; the ISO `k4all-attended` of that release | Nothing more |
| [With a code](#with-a-code-on-a-machine-that-is-installed) | The machine is installed, with the ISO `k4all-worker` | The ISO `k4all-control` instead |
| [A machine that waits in Cloister](#make-a-machine-that-waits-a-node-of-this-cluster) | Every node runs k4all v2.8.6 or later; Cloister's boot server; 4 GiB of memory | A start from a boot media that you made, downloaded and wrote yourself, not from the network |
| [Without the console](#add-a-node-without-the-console) | A login on a control plane | Nothing more, but nothing looks at the upgrade and at etcd for you |

Without a shared API address a request for a control plane is `Failed` at once. For the other three it waits: the message
has the reason, and it goes on by itself. No code and no file exists until then. A code or a file that is there already
goes on working.

### With a file: nothing to type on the new machine

The page offers it when every node runs k4all v2.8.6 or later, because the ISO of that release reads the file. **It
erases the disk that you name, without a question.**

1. **Fill in the form:** a name if you want one, the disk that is erased, the network (DHCP, or a fixed IPv4 address
   with its gateway and DNS servers), and your public SSH key, with which you log in as the user `core`. The page says
   at the field what is not right. [What is erased](join-volume.md#what-is-erased) tells how to find the name of the
   disk.
2. **Make the file and download it.** It is a disk image of 64 KiB, `join-NAME.iso`. A machine can join for one hour, if
   you do not choose another time, and the installation has to fit into it. For a control plane the page asks once more.
3. **Attach it to the new machine**, in a virtual machine as a second CD drive or disk. For a real machine, write it to
   a USB stick of its own: [how to do it](join-volume.md#make-the-volume).
4. **Start the machine from the ISO that the page names,** `k4all-attended` of exactly the release of your nodes. It
   installs itself, restarts and joins. When it asks something, it did not find the file, and nothing is erased yet.
   When it stops with a message, see [Install](join-volume.md#install).
5. **Wait on the page** until it says that the node is `Ready`. Then delete the file, and erase the stick.

The file is as secret as a code: who has it can put a machine into the cluster while the join is open, and the file of a
control plane opens the certificates of the cluster.

A network card of your choice, or a password in place of the SSH key, are not on the page: make the
`NodeJoinRequest` [yourself](join-volume.md#make-the-volume) for them.

### With a code: on a machine that is installed

1. **Install the machine** with the ISO that the page names: `k4all-worker` or `k4all-control`, of the release that your
   nodes run. They ask nothing and erase the disk. `k4all-attended` with that role does the same and asks. The node
   restarts once more after the installation, and then waits. See [install.md](install.md) for the ISO and the first
   login.
2. **Make the code.** A machine can join for 30 minutes, if you do not choose another time. For a control plane the page
   asks once more, because that code opens the certificates of the cluster.
3. **Log in to the machine and type what the page shows.** From v2.8.3 that is a command that asks for the code, and
   then the code: so it does not stay in the logs of the machine. For an older ISO it is one line with the code in it.
   The page goes by the release of your nodes. For an ISO of another release press **My ISO has another release**. The
   page asks by itself when it does not know the release of your nodes, or when some are older than v2.8.3 and others
   are not.
4. **Wait on the page.** It shows the node some seconds after it has joined, and says when it is `Ready`, which takes
   some minutes.

### The requests

A file or a code is for one machine. It ends when a node has joined, when the time is over, and when you close the join
on the page.

**When the page says that more than one machine joined with the same file or code,** look at the nodes that it names.
One that you do not know is a machine of somebody else: [remove it](#remove-a-node). The one of a control plane also
gave it the certificates of the cluster, and they still work when the node is gone.

The page lists the open and the closed requests. They are objects of the kind `NodeJoinRequest`, so `kubectl get
nodejoinrequests` shows them too.

### Machines that wait in Cloister

Below the two ways, the page shows the machines that started from a boot media of [Cloister](cloister.md) and that
nobody has approved: the serial number, the network cards, the disks, and when the machine was last seen. Nothing is
installed on a machine, and nothing on it is erased, before somebody approves it. A machine has one destination:

- **this cluster**, as a worker or a control plane:
  [Make it a node of this cluster](#make-a-machine-that-waits-a-node-of-this-cluster);
- **a hosted cluster:** **Review in Cloister** opens the page where you approve it for that.

The machines need Cloister's boot server. It runs with hosted clusters or without them, and hosted clusters alone do not
start it. To turn it on, press **Turn on the boot server** on the page, or:

```bash
kubectl patch clusterconfig k4all-cluster-config --type merge \
  -p '{"spec":{"features":{"cloister":{"bootServer":{"enabled":true}}}}}'
```

With `false` it goes, and the machines and the boot media stay in the list of Cloister. The boot server keeps system
images on a volume of 5 GiB, so the cluster needs a default StorageClass. When the page says that it needs a newer
k4all, [upgrade the cluster](upgrades.md).

**A new machine must reach the nodes of the cluster at these ports:**

| Port | For |
| --- | --- |
| 30443 | every machine |
| 30080 | also a machine that starts from the network |

It needs 4 GiB of memory. Make the boot media in Cloister, under **Hosts**: the page has the link. Start the machine from
its ISO or [from the network](#start-machines-from-the-network), and it appears on the page by itself.

When the page says that your user may not see the machines, it does not know whether one waits: ask an administrator.

#### Start machines from the network

Set your DHCP server by hand. k4all and Cloister run none. Open the boot media in Cloister and press **Show the PXE address
and settings**: the page has the values for each kind of firmware, a command that fills your TFTP server, and a whole
configuration for dnsmasq, with the address of your boot server. When the Cloister of the cluster has these values, the
page **Add node** has a link to them.

| Firmware | Boot file |
| --- | --- |
| BIOS | `undionly.kpxe` from your TFTP server |
| UEFI, with or without Secure Boot | `ipxe-shim.efi` from your TFTP server |
| iPXE, once it is loaded | `cloister.ipxe` from your TFTP server |
| UEFI HTTP Boot | the address of `ipxe-shim.efi` on the boot server, as the page shows it |

**The machine does not start?** The page of the boot media says what a machine asked the boot server for last. Nothing
there means that the DHCP server, the TFTP server or a firewall is the reason. UEFI then often says `PXE-E16: No valid
offer received`: the DHCP server gave an address and no boot file. `Access Denied` means a boot file without a signature.
The [guide of Cloister](https://github.com/kalik1/cloister/blob/main/docs/bare-metal.md#from-the-network-pxe) has the
whole table.

The files at the start cross the network unchecked. So a machine that started this way becomes a worker only when you tick
the box in the form, and never a control plane. This way was tried on virtual machines only.

### Make a machine that waits a node of this cluster

Nobody types anything on the machine, and there is no file. It becomes a worker, or a
[control plane](#a-control-plane-from-a-machine-that-waits). Every node of the cluster has to run k4all v2.8.6 or later.

**Start the machine from a boot media that you made, downloaded and wrote yourself.** What runs on it gets the join data
of this cluster, so whoever had the media in their hands can read them. Cloister refuses a boot media that was changed
after it was made, and one with SSH keys.

**The machine needs a direct way to the registry of k4all's image:** to `ghcr.io` and to
`pkg-containers.githubusercontent.com`, both at port 443. It gets no proxy, also when the [cluster has one](proxy.md). The
installer asks `ghcr.io` before it writes to the disk, and stops when it gets no answer. It does not ask the second one:
behind a firewall that lets only the first one through, the installation fails after the disk was erased.

1. **Press Make it a node of this cluster** at the machine. Compare the serial number at the top of the form with the
   one on the machine.
2. **Choose the disk.** The form shows each disk with its model, size and serial number. With one disk it is chosen
   already. When two disks look the same, the form names them by their place in the machine.
3. **Fill in the rest:** a name if you want one, the network (DHCP, or a fixed IPv4 address for one of the network
   cards), and your public SSH key, with which you log in as the user `core`. The join is open for three hours, if you do
   not choose another time. The last hour and a half of it is for the installation: the machine has to begin before.
4. **Press Add the machine**, look at the machine and the disk in the question once more, and press **Erase the disk and
   add the machine**.
5. **Follow it under Requests.** The machine gets the installer, restarts from its disk and joins. The request is done
   when it says `Joined, Ready`.

**What is erased:** the whole disk that you chose, and no other one. One thing stays on it: a volume group `vg_data` of an
earlier k4all. The installer looks at the size and the serial number of the disk again before it writes, and stops when
they are others.

**A machine that started over the network,** or through its baseboard controller, has a warning, and the form asks you to
tick a box. Nobody can tell whether somebody on the way changed what such a machine runs. Tick it only when you trust that
network. For a control plane there is no such box: it has to start from a boot media.

**When the machine starts again** while the form is open, the form says so and sends nothing: its disks can be others.
Press **Look at it again**, and choose the disk again.

**To take a request back, press Take back.** That works until the machine has its data, and nothing is erased until then.
After that the page says that it cannot be taken back any more. To stop the installation, switch the machine off.

What the request says, beside the message of the operator:

| It says | It means |
| --- | --- |
| Getting ready | The operator checks the request, or waits for something, such as the end of an upgrade of the nodes. Nothing is erased |
| Waits for Cloister | Cloister has not looked at it yet |
| Refused for now | Cloister does not give the machine yet, and the message has the reason. It looks again until the machine cannot begin any more. Nothing is erased |
| Accepted | The machine is kept for this cluster and fetches the installer |
| Installing | The machine has its data, and the disk is being erased and written |
| Installed, not joined yet | The disk is written. The machine starts from it and joins by itself. After ten minutes without a node the message says where to look |
| Joined | The node is in the cluster. It is Ready some minutes later |
| Time is over | The machine did not begin in time, or no node joined in time |
| Failed | The message has the reason, and the page says what to do with the machine |

After `Failed` or `Time is over`:

- **Nothing was erased:** make a new request when the machine waits on the page again.
- **The installation had begun:** the disk can be partly written. Start the machine from its boot media again, and make
  a new request when it waits.
- **The disk was written, and no node joined:** look at the screen of the machine first. To install it again, delete it in
  Cloister with `kubectl -n cloister-system delete host NAME`, and then start it from its boot media.

When a message says that a node used the join data and that somebody else had them, take that machine off the network and
[remove its node](#remove-a-node).

The machine stays in the list of Cloister as long as its node is in the cluster. An hour after you
[remove the node](#remove-a-node) for good, it goes from that list, and it waits for a decision again when it starts from
a boot media.

**Within that hour it still counts as installed.** Started from its boot media, it starts the old system from its disk, and
the node that you removed comes back, without the role `worker`. To use the machine again at once, delete it in Cloister
before you start it. That takes an administrator of this cluster:

```bash
kubectl -n cloister-system delete host NAME
```

Without the console, make a `NodeJoinRequest` with `form: machine`:
[the fields](https://github.com/gpillon/k4all-operator/blob/main/docs/node-join-request.md#a-machine-that-waits-in-cloister).

#### A control plane from a machine that waits

In the form, choose **Control plane** under **What it is for**. The rest of the form is the same. Two things are different:

- **There are two questions.** The first one says what a control plane can reach: the certificates and the database of the
  cluster, so all Secrets, all applications and all nodes, also after you removed the node. The second one is about the
  disk. Each needs its own answer.
- **The join is open for two hours**, no more and no less, and the machine has to begin in the first half hour.

**When the cluster cannot take one, the page says why and the button is off.** With more than one reason it says them all.
Nothing is erased, and you can always add the machine as a worker:

| Why | What to do |
| --- | --- |
| The API address belongs to one node | Control planes need an address that they share: see [Before the first one joins](#before-the-first-one-joins) |
| The machine started over the network, or through its baseboard controller | Start it from a boot media that you made, downloaded and wrote yourself. No setting allows another start, because a control plane gets the certificates of the cluster |
| Another request for a control plane is open, of any kind | One joins at a time. Wait until it ends, or close it |
| An upgrade of the cluster is under way or paused | Wait until it is over |
| A member of etcd is not Ready | etcd takes a new member only when all the others are there. Repair that node, or [remove it](#remove-a-node) with its member of etcd |

The operator looks at the same things again, and once more until the machine has its data. When one of them changed, the
request waits as `Getting ready`, or it is `Failed` when the machine was approved already. Nothing is erased in both cases.

The page also says how many control planes the cluster has with the new one, and refuses no number:
[have one or three, not two](#before-the-first-one-joins).

When the message says that the machine joined **but did not become a control plane**, its join stopped halfway: look at
[When the join fails](#when-the-join-fails).

## Add a node without the console

For a cluster before v2.8.6, or one without Headlamp.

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

For a worker the command goes on running: it waits for the node, gives it the role `worker`, and deletes the token.
Leave it open until it ends.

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
| the page says `Not used` | No machine used the code or the file in time. Make another one. A machine that is installed does not have to be installed again: a code is enough for it, also when a file installed it |
| the installer stops with `K4ALL: THE INSTALLATION STOPPED` | It cannot use the file, and says why. Nothing is erased: see [Install](join-volume.md#install) |
| half a minute (five minutes on a node before v2.8.6) without a word after `Running pre-flight checks`, then an error | The code has expired. Make a new one. The node did not change, so it does not have to be installed again |
| `this node is in another cluster already` (a worker), `this node is in a cluster already` (a control plane) | Nothing was done, and the node stays where it is. To move it, [remove it](#remove-a-node) from its cluster, install it again, and join it as a new node |
| a control plane whose join stopped halfway | Do not try again on top of it. The login prompt of the node says so: see [upgrades.md](upgrades.md) |

## Remove a node

This is for a node that goes for good. For one that comes back, `kubectl drain` is enough, and `kubectl uncordon`
afterwards.

> **The volumes on the node go with it.** A volume of the class `topolvm-provisioner` is on the disk of one node. When
> you delete the Node, TopoLVM deletes the claims that have their volume there. Back up what you want to keep first.

Think of these before you begin:

- **The bootstrap node** runs `kubeadm upgrade apply` in an upgrade, which no other node does. Another control plane has to
  take that over: see [When the bootstrap node is lost](upgrade-several-nodes.md#when-the-bootstrap-node-is-lost), steps 2 and 3.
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

**3. Switch the machine off**, so that it does not go on with its old pods. With kube-vip it could otherwise still
answer for the API address.

**4. Delete the Node:**

```bash
kubectl delete node <node>
kubectl get nodes
```

The command can print `deleted` and then wait, because TopoLVM's controller removes the finalizer `topolvm.io/node` of the Node. When its one pod was on the node that you remove, this takes about six minutes, until Kubernetes has started the pod on another node. Do not interrupt it.

**Do not start the machine again as it is:** its node comes back. To use it again, install it, and join it as a new node.
A machine that was added from Cloister counts as installed there
[for one hour more](#make-a-machine-that-waits-a-node-of-this-cluster).
