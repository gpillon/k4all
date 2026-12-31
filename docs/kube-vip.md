# The API address and kube-vip

Every kubeconfig and every node of the cluster names one address for the Kubernetes API. With one control plane that is
the address of the node. With more of them it has to be an address that moves when a node goes away. kube-vip holds such
an address, the VIP: one control plane has it, and another one takes it over.

## Choose it before the first installation

The address goes into the certificates and into each kubeconfig. It does not change later, so decide when you install the
first node:

| Your cluster | Setting |
|---|---|
| one control plane, with or without workers, and it stays so | none. The API has the address of the node |
| three control planes | kube-vip |
| three control planes, and a load balancer of your own in front of port 6443 | `customApiEndPoint`, with its name or address, and no HA type |

With the first setting, a second control plane cannot join later. Two control planes are worse than one: etcd then needs
both of them.

The VIP is a free address of the nodes' network, outside the range of the DHCP server. No machine has it.

**With the attended ISO**, on the page **K4All Kubernetes** of the first node: set **High Availability** to KubeVIP, and
fill in **Control Plane VIP**. Up to v2.8.4 the page also asks for **VIP Subnet Size**. Nothing uses
it: type 32.

**With a kickstart:**

```
%addon com_k4all_installer --role=bootstrap --ha=kubevip --api-control-endpoint=192.0.2.10
%end
```

Up to v2.8.4, add `--api-control-endpoint-subnet=24`: without it the installer stops.

The other control planes need no setting: they get kube-vip when they join, see
[add-and-remove-nodes.md](add-and-remove-nodes.md). The other ways to set the endpoint, and what a name needs, are in
[The API server's endpoint](networking.md#the-api-servers-endpoint).

## Look who has it

On a control plane:

```bash
kubectl -n kube-system get pods -o wide | grep kube-vip     # one for each control plane, Running
kubectl -n kube-system get lease plndr-cp-lock              # HOLDER is the node that has the address
curl -k https://192.0.2.10:6443/readyz; echo                # ok
```

On the node that has it, `ip -4 -o addr show | grep 192.0.2.10/` shows the address.

## When the address does not answer

**For one to five seconds** that is normal in an upgrade: before the control plane that has the address reboots, it gives it
to another one, see [Before a reboot](#before-a-reboot).

**For 15 to 20 seconds** that is normal, when the control plane that had it stops in another way: a reboot by hand, a
fault. The lease has to run out before another one takes the address.

**For longer:** each control plane still answers on its own address. On one of them:

```bash
sudo kubectl --kubeconfig /etc/kubernetes/admin.conf --server https://<address of this node>:6443 get nodes
sudo crictl ps -a --name kube-vip
sudo k4all-upgrade kube-vip-manifest --write
```

- The first command fails too: the API server of this node does not run, or etcd has lost more than half of its members.
  Start the other control planes first.
- The second shows whether kube-vip runs on the node. `sudo crictl logs <container>` says why not.
- The third writes the pod of kube-vip again when it is not as it should be, and says `up to date` when it is.

On such a cluster kube-vip also announces the dedicated address of the ingress. The addresses of your own Services stay
with MetalLB: see [metallb.md](metallb.md).

## What k4all writes

On a cluster with `spec.cluster.ha.type: kubevip`, kube-vip is a static pod on
every control plane, `/etc/kubernetes/manifests/kube-vip.yaml`. That file
belongs to the host: the ReleaseManifest has kube-vip `Unmanaged`, and the
operator leaves it alone. It holds the API address and the LoadBalancer
Services of the class `kube-vip.io/kube-vip-class`. MetalLB takes the Services
without a class, so no address has two announcers.

`k4all-upgrade` writes the file:

```bash
sudo k4all-upgrade kube-vip-manifest            # prints what it should be
sudo k4all-upgrade kube-vip-manifest --write    # writes it when it differs
```

It does so by itself:

- on the bootstrap node at the installation, and on a control plane right after
  its join;
- after the reboot of each hop, before the health checks that go through the
  API address, and once more after them;
- when the address of the node is on another interface than the one in the file:
  see [The interface of the API address](#the-interface-of-the-api-address).

What it takes from where:

- the HA settings from the ClusterConfig when the API answers, else from the
  node's `/etc/k4all-config.yaml`. The installer asks for them on the bootstrap
  node only, so a control plane that joins gets them into that file
  (`--save-ha`, from v2.7.7). One that joined earlier gets them at its next hop
  from v2.8.0 on, or with
  `sudo k4all-upgrade kube-vip-manifest --write --save-ha`. On v2.7.7 and v2.7.8
  that command writes nothing on a node that was installed from an ISO, and says
  `its spec.cluster.ha is not as k4all writes it`;
- the version from `/etc/k4all-release.yaml`, else from the image's release
  manifest, or from `--version <tag>`;
- the kubeconfig that the pod mounts: `super-admin.conf` on the bootstrap node
  where it is there, else `admin.conf`.

Without a version or a kubeconfig it writes nothing, says why and exits with 2.
At the installation that stops the bootstrap node.

What it changes:

- a file that is missing, or has the image alone, is written new;
- a file of k4all's keeps its settings. It gets `cp_enable`, `svc_enable` and
  `lb_class_only`, the kube-vip version of the release (never an older one), the
  kubeconfig, and with `interface: auto` the device of the default route of that
  moment;
- a file that cannot be read stays as it is. The hop goes on and says so in
  `upgrade-message`;
- the old file goes to `/var/lib/k4all/upgrade/backup/`.

### Before a reboot

`k4all-upgrade` of v2.8.6 or later gives the API address to another control plane before it reboots the one that has it:
in a hop, in the rollback of a hop, and for the kernel arguments of the [node settings](node-settings.md). It moves
`kube-vip.yaml` to `/etc/kubernetes/kube-vip.yaml.k4all-aside`, waits until another node answers at the address, stops the
kubelet, and moves the file back for the next boot. A hop is done by the release that the node leaves, so a hop **from** a
release before v2.8.6 does not do it.

The address is away for one to five seconds: the others look at the lease every two to four seconds.

The reboot goes on without it, and the address is away for 15 to 20 seconds, when

- there is no other control plane, or none that is Ready and runs kube-vip;
- no other node answers at the address within 15 seconds.

The log of the hop says which, in the line `before the reboot: the API address is not given to another control plane`.
After a power loss in that moment the file is moved back after the next boot, within about a minute.

### The interface of the API address

With `interface: auto` the API address is on the interface that has the address
of the node: the main bridge, `ovs-bridge`, or the NIC on a node without it. An
interface that you set by hand always stays.

The installation writes the file before the main bridge is there, so it first
names the NIC. `k4all-upgrade-agent.timer` looks at it every minute and writes
it again:

- **at the end of the first boot**, when the k4all-operator is installed and the
  main bridge has the address of the node;
- **at a boot**, when another interface has the address of the node;
- **at once**, when the node does not have the interface in the file, as after a
  restore on a machine whose NIC has another name.

kube-vip starts again then. With one control plane the API address is away until
it is back, usually for some seconds. The pods of the cluster and the
applications go on; `kubectl` through the API address does not answer meanwhile.

With several control planes they do it one after the other, only while all of them
and their kube-vip are Ready. The one that holds the API address is the last, and
another one takes the address. A control plane whose address stays on its NIC,
while the others have the main bridge, keeps those after it waiting: they get the
right interface at their next update, or with
`sudo k4all-upgrade kube-vip-manifest --write`, on one node at a time.

Once the interface is right, k4all looks again only after the next boot. It
changes nothing during an upgrade, or while the first boot of the node is
stopped. What it did and why, or what it waits for:

```bash
journalctl -u k4all-upgrade-agent | grep kube-vip:
```

### The API address fixed on the bootstrap node's bridge

On a cluster with kube-vip whose bootstrap node has a static address, that
node also holds the API address as a fixed address of its bridge
(`features.ovsBridge`). While the node is up and its API server is not (a
restart, an upgrade, a fault), the API address answers only part of the time,
even though the other control planes work. Before v2.8.0 that lasts as long as
its API server is away; from v2.8.0 it is limited to about half a minute at each
boot of that node. A cluster installed from v2.8.0 on does not have this fixed
address (k4all-operator v0.8.0). An upgrade does not remove it.

Nodes that got their address by DHCP do not have it. To see it, on the
bootstrap node:

```bash
nmcli -g ipv4.addresses con show ovs-bridge-if
```

Two addresses, the node's and the API address: the node has it. The policy
`ovs-bridge-<bootstrap node>` then has the API address in its list too.

To remove it, on a control plane, best before the upgrade to v2.8.0, put in the
name of the bootstrap node (once) and the API address (twice):

```bash
P=ovs-bridge-<bootstrap node>
i=$(kubectl get nncp $P -o json | jq '[.spec.desiredState.interfaces|to_entries[]|select(.value.name=="ovs-bridge" and .value.type=="ovs-interface")|.key][0]')
j=$(kubectl get nncp $P -o json | jq --arg v <API address> --argjson i "$i" '[.spec.desiredState.interfaces[$i].ipv4.address|to_entries[]|select(.value.ip==$v)|.key][0]')
kubectl patch nncp $P --type=json -p '[{"op":"test","path":"/spec/desiredState/interfaces/'$i'/ipv4/address/'$j'/ip","value":"<API address>"},{"op":"remove","path":"/spec/desiredState/interfaces/'$i'/ipv4/address/'$j'"}]'
```

The patch first tests that the item it removes is the API address. If it is
not, the patch fails and changes nothing. Then look with `nmcli` again: one
address. If the bootstrap node holds the API address at that moment, the
address is away for a few seconds (1 to 3 in lab runs). The change stays after a restart of the
operator and after a reboot.

## A cluster with keepalived

Before v2.8.0 the VIP could also be held by keepalived. Such a cluster moves to kube-vip before it goes to v2.8.0:
[keepalived-to-kube-vip.md](keepalived-to-kube-vip.md) has the steps.
