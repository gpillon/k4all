# Networking

## The API server's endpoint

The cluster's API endpoint, kubeadm's `controlPlaneEndpoint`, is the address
that every kubeconfig, kube-proxy, Cilium's agents and the join command
name. The bootstrap node sets it at its first boot, from `spec.cluster` of
`/etc/k4all-config.yaml` (the installer's K4All screen, or the kickstart),
in this order:

| Setting | Endpoint |
|---|---|
| `ha.type: kubevip` | the VIP, `ha.apiControlEndpoint` |
| `customApiEndPoint` (`--custom-api-endpoint`) | that name or address |
| `apiEndPointUseHostName: true` (`--api-hostname=true`) | the bootstrap node's name, `hostname -f` |
| `apiEndPointUseHostName: short` (the installer's *Use short hostname*) | `hostname` |
| none of these (the default) | none: the bootstrap node's address |

From v2.8.0 `ha.type: keepalived` is not supported: a cluster that has it
moves to kube-vip first, as in [Keepalived to kube-vip](https://github.com/gpillon/k4all/wiki/Keepalived-to-kube-vip).

The endpoint goes into the API server's certificates and every kubeconfig
at the installation, so it does not change later.

### A name must resolve on every node

kube-proxy, Cilium's agents, and kubeadm and the kubelet on the other nodes
look the name up as the cluster's pods do: in the node's `/etc/hosts`, then
at the network's DNS servers, the ones in kubelet's resolv.conf
(`/run/systemd/resolve/resolv.conf`). The name must resolve there on every
node, to the bootstrap node's address (or to the VIP, or to a load balancer
in front of the control planes).

The node's own resolver does not tell. On the bootstrap node,
systemd-resolved and nss-myhostname answer the node's own name with its
addresses whatever the DNS has, so `getent hosts $(hostname -f)` there
always works. When the DNS does not have the name, kube-proxy cannot reach
the API server, the `kubernetes` Service gets no rule, and the k4all-operator
cannot start the components.

With `apiEndPointUseHostName` the name is the one k4all gives the bootstrap
node at its first boot: `kube-bootstrap-<5 characters>`, plus the DNS domain
the network gives by DHCP. It cannot be in a DNS before the install. It
resolves only through a DNS that registers the names of DHCP clients, or
through `/etc/hosts`. If your DNS does not do that, keep the default (the
node's address), or set a `customApiEndPoint` that you add to the DNS. The
installer says so when you choose the node's name.

### The first boot checks it (from v2.7.2)

- **On the bootstrap node, before kubeadm init**, `k4all-upgrade
  check-endpoint` looks the endpoint up as the pods do. The node's own name
  must resolve to one of the node's own addresses (not CRI-O's bridge, not
  loopback). Another name may resolve to any address.
- **On the other nodes, before kubeadm join**, `join_cluster.sh` checks the
  join command's endpoint: it must resolve, and the API server must answer on
  its port at one of the addresses.
- An address needs no check.

When the check fails, the first boot stops at that step, with the error in
these places:
- the output of the step: `journalctl -u fck8s-k8s-setup-init` on the
  bootstrap node, and the output of `join_cluster.sh` on the other nodes;
- `k4all-upgrade status`, as `Install:   STOPPED: …`;
- SSH logins (the motd), and the console above the login prompt.

The error names the endpoint, says where it was looked up and what that
said, and says what to do. On the bootstrap node k4all checks again by
itself: the step waits a minute, then systemd starts it again 30 seconds
later, and the first boot goes on once the name resolves, with nothing left
to restart. On the other nodes, on a 2.x install, the join is run with
`join_cluster.sh`, by hand or by the tool that installs the node, and does not
try again: once the name resolves, run it again. Only the automatic join
(`fck8s-auto-join`) tries again by itself, and it exists only where
`/etc/k4all-config.json` carries `autoJoin` (k4all 1.x installs). The error
stays in `status`, the motd and the console until a join works.

### What to do

- **Add the name to the network's DNS**, with the bootstrap node's address
  (or the VIP).
- **Or add it to `/etc/hosts` on every node**, the bootstrap node included,
  before each node joins:

  ```bash
  echo "<the bootstrap node's address> <the name>" | sudo tee -a /etc/hosts
  ```

  A pod in the host's network copies `/etc/hosts` when it starts.
- **Or turn the option off**, on the bootstrap node before kubeadm init.
  The endpoint is then the node's address:

  ```bash
  sudo yq -i '.spec.cluster.apiEndPointUseHostName = false' /etc/k4all-config.yaml
  sudo yq -i 'del(select(.kind == "ClusterConfiguration").controlPlaneEndpoint)' /etc/k8s-config.yaml
  ```

A cluster that already runs with a name as its endpoint is not checked
again at an upgrade. A node that joins it later checks the name before its
join.

### When the control plane that holds the API address goes away

With kube-vip one control plane holds the API address. When it reboots or
stops, the address is away for about 15 to 20 seconds: another control plane
takes it only when kube-vip's lease has run out. The other control planes
still answer on their own addresses. A change of the main bridge moves the
address too: see
[The bridge on the main interface](headlamp-plugin.md#the-bridge-on-the-main-interface).

## kube-vip: what k4all writes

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
  API address, and once more after them.

What it takes from where:

- the HA settings from the ClusterConfig when the API answers, else from the
  node's `/etc/k4all-config.yaml`. The installer asks for them on the bootstrap
  node only, so a control plane that joins gets them into that file
  (`--save-ha`, from v2.7.7). One that joined earlier gets them at its next hop
  from v2.8.0 on, or with
  `sudo k4all-upgrade kube-vip-manifest --write --save-ha`;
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

### The API address fixed on the bootstrap node's bridge

On a cluster with kube-vip whose bootstrap node has a static address, that
node also holds the API address as a fixed address of its bridge
(`features.ovsBridge`). While the node is up and its API server is not (a
restart, an upgrade, a fault), the API address answers only part of the time,
even though the other control planes work. Before v2.8.0 that lasts as long as
its API server is away; from v2.8.0 it is limited to some seconds at each boot
of that node. A cluster installed from v2.8.0 on does not have this fixed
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

## LoadBalancer addresses from the control plane

kubeadm labels every control-plane node
`node.kubernetes.io/exclude-from-external-load-balancers`, and MetalLB
announces no address from a node with that label. On a cluster made of
control planes only, k4all of one node included, MetalLB would give a
LoadBalancer Service its address and never announce it: the address answers
on the node and from pods, not from the network. A dedicated ingress IP
(`spec.ingress.traefik.dedicatedIP`) is such an address.

From k4all-operator v0.7.4 (k4all v2.7.6) MetalLB's speaker runs with
`--ignore-exclude-lb` when it has to:

| `spec.networking.loadBalancer.announceFromControlPlane` | MetalLB announces from control-plane nodes |
|---|---|
| left out (Automatic in the console) | while no node outside the control plane can run pods: a first worker turns it off, and MetalLB is applied again |
| `true` | always |
| `false` | never, as kubeadm means it |

The node labels are not changed. Only MetalLB is concerned: Cilium's L2
announcements (`spec.networking.cni.cilium.l2announcements`) are not. The
setting is in the console under Settings, Networking, "Load balancer
(MetalLB)".

MetalLB answers ARP for the address; the router of the network must then
use that answer. A router that only trusts addresses it gave by DHCP (on
MikroTik, an interface with `arp=reply-only`) needs a static ARP entry for
each address of MetalLB's pools, or ARP turned back on.

With Cilium, a Service without a class is MetalLB's while k4all runs MetalLB,
that is, while the ingress has a dedicated IP (from v2.8.0). Cilium's LB IPAM
then serves only the Services with one of its classes, such as
`io.cilium/l2-announcer`. This also holds on kube-vip clusters, where Traefik's
address is kube-vip's but MetalLB is installed all the same. A Service without
a class that has only a CiliumLoadBalancerIPPool stays `<pending>`. See
[Ingress: Traefik](#ingress-traefik).

## Secondary networks: `features.ovsCni` on a running cluster

`features.ovsCni` installs Multus and the OVS CNI, which give pods and VMs
their secondary networks.

### Turned on, with Cilium

The Cilium agents that run still put Multus's configuration aside, so a new
pod gets no secondary network, and no error says so. The agents must restart
first, then Multus. The status of the component `cilium` in the ReleaseManifest
has the commands, for cilium-operator and the agents. From k4all-operator
v0.8.0 they end with the restart of Multus. With an older operator, run this
after them:

```bash
kubectl -n kube-system rollout restart ds/kube-multus-ds
```

Until Multus has restarted after the agents (the last two commands), pods and
VMs get no secondary network; those that asked for one before then must be
made again.

### Turned off: no new pod starts

From v0.8.0 the operator refuses to turn `features.ovsCni` off on a cluster
where Multus is installed. Multus and OVS CNI stay installed and managed, the
ClusterConfig gets the condition `SecondaryNetworks` with reason `Refused`, and
setting the field back to `true` clears it. An earlier operator removed Multus
and left its CNI configuration on every node, where no new pod could start
afterwards. While the change is refused:

- **Do not delete `ds/kube-multus-ds` by hand.** The operator then uninstalls
  the rest, with the attachment CRD and every attachment. Set the field back to
  `true` first.
- **Set the field back to `true` before you go back to operator v0.7.5.** The
  ClusterConfig keeps `false` while the change is refused, and v0.7.5 would
  uninstall Multus.

The rest of this part is for a cluster where an earlier operator removed Multus.

In that state the pods that run go on, the node is Ready and the
ReleaseManifest too. New pods stay in `ContainerCreating`, with `plugin
type="multus" failed (add)` and `error waiting for pod: Unauthorized` in their
events. **Do not reboot or upgrade such a node before the repair:** after a
reboot most pods do not start, CoreDNS, Traefik and the k4all-operator among
them.

A node is in this state when the first command finds the file and the second,
on a control plane, says `NotFound`:

```bash
ls /etc/cni/net.d/00-multus.conflist
kubectl -n kube-system get ds kube-multus-ds
```

The repair, on each such node, before or after a reboot:

```bash
sudo rm /etc/cni/net.d/00-multus.conflist
```

The pods start by themselves within a minute, with no other reboot. If you
want the secondary networks back, and the node has not rebooted, set
`features.ovsCni` to `true` again instead: Multus writes its files again and
the pods start. After the `rm`, a pod that had a secondary network comes back
with `eth0` only, while its annotation `network-status` can still list `net1`.
When Multus is there again, delete such a pod so that it is made again.

### Multus's memory

From k4all v2.8.0 Multus has a memory limit of 200Mi. With the 50Mi of before,
its pods could be killed at their start. The upgrade restarts them once, one
node at a time. Pods and VMs that run keep their secondary network.

## Pods that start late after a boot, with Cilium

After a cold start of a node, Cilium can refuse some pods for a moment. Their
events show `unable to create endpoint` and
`[429] putEndpointIdTooManyRequests`: Cilium limits how many pods it connects at a
time. The kubelet tries again, and the pods come up by themselves, in a
minute or two. There is nothing to do.

## The CNI on a node: `k4all-cni-switch` (from v2.8.0)

The CNI is chosen at install. To change it on a running cluster is a cold
CNI switch ([#311](https://github.com/gpillon/k4all/issues/311)): the
cluster stops, the old CNI is removed from the cluster, every node is
cleaned and rebooted, one at a time, and only then the new CNI is
installed. A k4all-operator that has the switch carries it out. One that has
not refuses a change of `spec.networking.cni.type` and removes nothing.

`/usr/local/bin/k4all-cni-switch` is the step on each node, in every image
from v2.8.0. **It is the operator's tool.** The operator runs it as root on
the node, also on a node with no pod network. Each verb prints one line,
`K4ALL-RESULT` and a JSON object with `"version": 1`, and exits 0. A verb
that refuses prints the same line with `"error"` (one word) and `"message"`
(why, and what to do), and exits 1.

| Verb | What it does |
|---|---|
| `check` | Changes nothing. `cni`: the CNIs whose configuration is in `/etc/cni/net.d`. `leftovers`: what a CNI that is not there left on the node. `switch`: the switch the node is in, whether it was cleaned and whether it booted since |
| `clean --from calico\|cilium --id ID` | Removes the old CNI from the node (below) and notes it in `/var/lib/k4all/cni-switch.json`. No reboot. Safe to run again |
| `reboot --id ID` | Only after a clean with the same id. Reboots the node 10 seconds later. On a node that booted since its clean it does nothing and says `"rebooted": true` |
| `done --id ID` | Removes `/var/lib/k4all/cni-switch.json` |

What `clean` removes, and nothing else:

| | Calico | Cilium |
|---|---|---|
| In `/etc/cni/net.d` | its configuration (`10-calico.conflist`), `calico-kubeconfig` | its configuration (`05-cilium.conflist`), the files it renamed to `*.cilium_bak` |
| Multus | the generated `00-multus.conf*` that names the old CNI: Multus writes it again from the new one | the same |
| Binaries and state | `/opt/cni/bin/calico`, `/opt/cni/bin/calico-ipam`, `/var/lib/calico`, `/var/log/calico` | `/opt/cni/bin/cilium-cni`, `/var/opt/k4all/bin/cilium` (the CLI, which is only on the node where the operator installed it) |
| firewalld, when it runs | the CNI's ports and interfaces that `k4all-cni-firewalld` opened, from the same tables, in the running firewall and in the permanent configuration, without a reload | the same |

It never touches the other CNI, the bridge `ovs-bridge`, Multus's own files
(`multus.d`), kube-vip, or CRI-O's bridge. A port inside a range you opened,
and an interface you put in another zone, stay. The reboot removes the
rest: the CNI's interfaces, its iptables rules, ipsets and BPF maps. Until
then `check` lists the interfaces as `interface:<name>`.

`clean` and `reboot` refuse, and change nothing:

| `error` | When |
|---|---|
| `CNIRunning` | The old CNI's pod still runs on the node (`calico-node`, or Cilium's agent). It would write its configuration again. The CNI is removed from the cluster first |
| `WrongCNI` | The node has another CNI's configuration and none of `--from` |
| `UpgradeInWork` | A hop of `k4all-upgrade` that started, or one on hold, or a cluster patch sync, is in work on the node. A hop that has not started does not count: it waits for the switch |
| `NotCleaned`, `WrongID` | `reboot` or `done` without a clean, or with the id of another switch |
| `PodsUnknown` | CRI-O does not answer, so nobody can tell whether the old CNI runs |
| `BadID`, `NotRoot`, `Usage`, `Failed` | A missing id, not root, a wrong command line, a command of the host that failed |

### When to run it by hand

Do not run it on a cluster that works: without its CNI's files a node
starts no pod.

Run it by hand on a node that was away while the cluster changed its CNI
and that comes back, for example a node whose Node object was deleted
during a switch that stood still. It still has the old CNI's files, and
Cilium's configuration would stay first. `check` on that node names the old
CNI in `cni`, or lists its files in `leftovers`. Then:

```bash
sudo k4all-cni-switch clean --from calico --id manual   # the CNI the cluster left
sudo k4all-cni-switch reboot --id manual                # reboots 10 s later
# after the boot
sudo k4all-cni-switch check     # "cni" names only the cluster's CNI, "leftovers" is empty
sudo k4all-cni-switch done --id manual
```

`clean --lend-bridge` also lends CRI-O's bridge, as a new bootstrap node
does until its CNI is installed. The operator's switch does not use it: on
the bridge no NetworkPolicy holds, and every node has the same subnet. It is
there for a cluster of one node, on a node that has the admin kubeconfig.
Where the interface of the default route has an MTU below 1500, the lent
bridge gets that MTU too, but never less than 1280 (from v2.8.0).

### A CNI change that stopped half way on v2.7.x

On k4all v2.7.x a change of `networking.cni.type` from `calico` to `cilium` on
a running cluster is not refused. The operator begins to remove Calico and
cannot finish. The pods that run go on, but cluster DNS and the way out of the
cluster are dead and no new pod starts. **Do not reboot, do not upgrade and do
not install another operator first:** the operator's own new pod cannot start
either, and the old one goes on acting.

The signs, on a control plane: the first command prints a date and finalizers,
the second says `NotFound` for `tigera-operator` alone.

```bash
kubectl get installations.operator.tigera.io default -o jsonpath='{.metadata.deletionTimestamp} {.metadata.finalizers}'
kubectl get ns calico-system tigera-operator
ls /etc/cni/net.d
```

The last command tells which of two forms you have:

- **Form A:** it shows `10-calico.conflist`. Calico's file is still there.
- **Form B:** it shows `05-cilium.conflist` and `10-calico.conflist.cilium_bak`.
  Cilium got in before the network went.

These steps are for a **cluster of one node**. They were run on one node only,
never on a cluster of several nodes: there, open an
[issue](https://github.com/gpillon/k4all/issues) first. The whole cluster stops
for some minutes. On a release before v2.8.2, MetalLB is gone already, with its
pools. From v2.8.2 it stays while you have pools of your own. Have the files of
your own `IPAddressPool` and `L2Advertisement` ready in both cases.

You choose which CNI the cluster gets: `calico`, the way back, or `cilium`.
Both ways are open in both forms. Run all commands on the node, as `core`.

1. Stop the operator. It prints `scaled`, then `condition met`.

   ```bash
   kubectl -n k4all-operator-system scale deploy k4all-operator-controller-manager --replicas=0
   kubectl -n k4all-operator-system wait --for=delete pod -l control-plane=controller-manager --timeout=60s
   ```

2. Set the CNI, `calico` or `cilium`. It prints `patched`, or `patched (no
   change)`.

   ```bash
   kubectl patch clusterconfig k4all-cluster-config --type merge -p '{"spec":{"networking":{"cni":{"type":"calico"}}}}'
   ```

3. Finish the removal of Calico, also when you chose `calico`: it is installed
   again afterwards.

   ```bash
   kubectl patch installations.operator.tigera.io default --type merge -p '{"metadata":{"finalizers":null}}'
   kubectl delete ns calico-system tigera-operator --ignore-not-found --timeout=60s
   ```

   The second command ends with `error: timed out waiting for the condition`.
   That is expected: a finalizer holds the namespace. Take it off, there and on
   the cluster roles:

   ```bash
   for o in $(kubectl -n calico-system get sa,role,rolebinding -o json | jq -r '.items[]|select((.metadata.finalizers//[])|index("tigera.io/cni-protector"))|"\(.kind)/\(.metadata.name)"'); do kubectl -n calico-system patch $o --type merge -p '{"metadata":{"finalizers":null}}'; done
   for o in $(kubectl get clusterrole,clusterrolebinding -o json | jq -r '.items[]|select((.metadata.finalizers//[])|index("tigera.io/cni-protector"))|"\(.kind)/\(.metadata.name)"'); do kubectl patch $o --type merge -p '{"metadata":{"finalizers":null}}'; done
   kubectl wait --for=delete ns/calico-system --timeout=60s
   kubectl get ns calico-system tigera-operator
   ```

   This prints six lines `patched`, `condition met`, and `NotFound` twice.

4. **Only for form B, when you chose `calico`:** remove Cilium. It prints
   `release "cilium" uninstalled`.

   ```bash
   sudo KUBECONFIG=/etc/kubernetes/admin.conf helm -n kube-system uninstall cilium --wait
   sudo rm -f /etc/cni/net.d/05-cilium.conflist
   ```

5. Remove the old files, and lend CRI-O's bridge so that the operator's pod can
   start:

   ```bash
   sudo rm -f /etc/cni/net.d/10-calico.conflist /etc/cni/net.d/calico-kubeconfig /etc/cni/net.d/00-multus.conflist /etc/cni/net.d/*.cilium_bak
   sudo bash -c 'source /usr/local/bin/k4all-utils; lend_crio_bridge_cni'
   ls /etc/cni/net.d /var/lib/k4all/crio-bridge-lent
   ```

   The second command prints `Lent CRI-O's bridge CNI
   (100-crio-bridge.conflist) until the cluster's CNI is installed`, and the
   last one lists the marker `crio-bridge-lent`. If the second prints nothing, a
   CNI file is still there. That is right only for form B when you chose
   `cilium`: `05-cilium.conflist` stays, and there is no marker. Else look at
   what `ls` shows and repeat this step.

6. Start the operator again, and reboot. The reboot removes the interfaces and
   rules of the old CNI.

   ```bash
   kubectl -n k4all-operator-system scale deploy k4all-operator-controller-manager --replicas=1
   sudo systemctl reboot
   ```

7. When the API answers again, clear the mark that Calico leaves on the node.
   Without this the operator's pod stays `Pending`.

   ```bash
   for n in $(kubectl get nodes -o name); do kubectl patch $n --subresource=status -p '{"status":{"conditions":[{"type":"NetworkUnavailable","status":"False","reason":"ClearedByHand","message":"the old CNI is gone"}]}}'; done
   kubectl get nodes -o custom-columns=NAME:.metadata.name,TAINTS:.spec.taints[*].key
   ```

   It prints `patched`. The taint `node.kubernetes.io/network-unavailable` may
   still be listed right after it: look again some seconds later.

   **Only for form B, when you chose `calico`:** when the operator's pod is
   Running and Ready, ask for Calico and then for MetalLB again. The operator
   still has both recorded as installed. Without this it says `10/10 components
   installed` and installs nothing, and the pods stay on the lent bridge, where
   no NetworkPolicy holds.

   ```bash
   kubectl annotate releasemanifest k4all k4all.magesgate.com/force-resync=calico --overwrite
   kubectl -n calico-system rollout status ds/calico-node --timeout=180s      # NotFound at first: repeat
   kubectl annotate releasemanifest k4all k4all.magesgate.com/force-resync=metallb --overwrite
   ```

8. Wait about two minutes. The operator installs the CNI, and the pods are then
   moved off the lent bridge. Look at all of these. **`Ready True` alone is no
   proof:** the marker must be gone, and no pod may have an address `10.85.x.x`.

   ```bash
   kubectl get clusterconfig k4all-cluster-config -o jsonpath='{.spec.networking.cni.type} {.status.activeCNI}{"\n"}'     # NEW NEW
   kubectl get releasemanifest k4all -o json | jq -r '.status.conditions[]|"\(.type) \(.status) \(.message)"'    # Ready True 10/10 components installed
   ls /var/lib/k4all/crio-bridge-lent                                  # No such file or directory
   journalctl -b -u k4all-crio-bridge-handover --no-pager | tail -4    # "No pod is left on CRI-O's bridge: the handover is done"
   kubectl get pods -A -o wide | grep ' 10\.85\.'                      # nothing
   kubectl get pods -A | grep -vE 'Running|Completed'                  # on Cilium with one node: one cilium-operator Pending, expected
   ```

   `NEW` is the CNI you chose. For form B with `cilium` the bridge was not lent:
   the journal then says `skipped, unmet condition check`.

9. With `calico`, apply your MetalLB pools again. With `cilium`, MetalLB is
   installed only when the ingress has a dedicated IP: without it, LoadBalancer
   Services keep their old address in the status and nothing answers.

While the pods are on the lent bridge, no NetworkPolicy holds.

## The address a node registers

- From v2.6.4 every node pins the kubelet's `--node-ip` in
  `/etc/sysconfig/kubelet` (`KUBELET_EXTRA_ARGS`), from
  `k4all-node-ip.service` at every boot. A `--node-ip` you or a restore set
  (in that file or in `/var/lib/kubelet/kubeadm-flags.env`) stays; the one
  k4all wrote (`/var/lib/k4all/kubelet-node-ip`) follows the node when its
  address changes.

## Cilium: what k4all sets

- From v2.6.4 (k4all-operator v0.5.3) Cilium gets, from the ClusterConfig:
  `devices: [ovs-bridge, ...]` with `forceDeviceDetection: true` when the OVS
  bridge is on (Cilium 1.20 skips the OVS bridge in its device detection, and
  without it an agent that starts on such a node stops with "unable to
  determine direct routing device"), `socketLB.hostNamespaceOnly: true` with
  KubeVirt (VMs on the pod network reach ClusterIPs, DNS included), and
  `cni.exclusive: false` with Multus (`features.ovsCni`). The operator does not
  restart the agents: during the v2.6.4 hop the bootstrap names ovs-bridge in
  `cilium-config` after its reboot, restarts its own agent, and after the sync
  restarts its agent and Multus again; the other nodes read the configuration
  when they reboot into the release.
- A cluster whose Cilium is `Unmanaged` (one restored from 1.x) gets none of
  this. Cilium 1.19 still detects ovs-bridge by itself; for VMs on the pod
  network it needs `socketLB.hostNamespaceOnly`, and with Multus
  `cni.exclusive=false`. Set them by hand, then restart the agents once:

  ```bash
  helm -n kube-system upgrade cilium oci://quay.io/cilium/charts/cilium \
    --version "$(helm -n kube-system get metadata cilium | awk '/^VERSION:/ {print $2}')" \
    --reuse-values --set socketLB.hostNamespaceOnly=true --set cni.exclusive=false
  kubectl -n kube-system rollout restart ds/cilium
  ```

  (`cni.exclusive=false` only where Multus runs; on Cilium 1.20 with the OVS
  bridge add `--set devices='{ovs-bridge}' --set forceDeviceDetection=true`.)
- From v2.7.1 (k4all-operator v0.6.1) such a cluster can hand Cilium to k4all
  with `spec.components.cilium.management: Managed`, without losing the
  values set by hand (#114):
  - First set what k4all has a setting for in the ClusterConfig
    (`networking.cni.cilium.l2announcements: true` for L2 announcements).
    Carry every other value of `helm get values cilium -n kube-system` you
    keep under `spec.componentOverrides.cilium.values`. Leave out
    `k8sServiceHost` and `k8sServicePort`. Without kube-proxy, k4all sets them
    from kubeadm's `controlPlaneEndpoint`, otherwise from the API server's
    advertise address. If it finds neither, Cilium is not applied and the
    message says so.
  - While k4all's values would drop or change any of the release's values,
    the release keeps running untouched. The component is Failed with `not
    taking over: revision N of the Helm release cilium was written by Helm,
    not by k4all-operator, …` and the list of those values, and the
    ReleaseManifest has the condition `ValuesDropRefused`.
  - Carry the listed values, or accept the drop of exactly revision N with
    `kubectl annotate releasemanifest k4all
    k4all.magesgate.com/allow-values-drop=cilium=N`. The chart defaults
    `routingMode: tunnel`, `tunnelProtocol: vxlan` and `k8sClientRateLimit`
    10/20 can be dropped. Never drop `l2announcements.enabled` while
    Services use L2-announced IPs: the agents stop announcing them at their
    next restart.
  - The agents read the new `cilium-config` when they start. Restart
    cilium-operator and then the agents once, with the command of the next
    point, so a missing value shows now and not at the next reboot.
  - The same hold applies to every Helm component whose release was last
    written outside k4all-operator.
  - From v2.7.2 (k4all-operator v0.7.0) the message names the ClusterConfig
    field of each value that has one, for example `l2announcements.enabled
    (the ClusterConfig's networking.cni.cilium.l2announcements)`.
- From v2.7.2 (k4all-operator v0.7.0) a Cilium value that changes through
  k4all says when the agents still run the configuration from before. k4all
  rewrites `cilium-config` and restarts no agent; each agent reads it when
  it starts. Until every agent has restarted, the component stays Installed,
  with the message `waiting: N of M Cilium agents run the configuration from
  before <time>; …` and the command that restarts them, and `cilium-config`
  gets the Event `CiliumConfigChanged`. The command restarts cilium-operator
  first, waits for one pod of it, then the agents (k4all-operator#97). Use this form,
  also where an operator before v0.8.0 prints another one:

  ```bash
  kubectl -n kube-system delete pods -l io.cilium/app=operator --timeout=2m && \
    kubectl -n kube-system wait --for=condition=Available deploy/cilium-operator --timeout=5m && \
    kubectl -n kube-system rollout restart ds/cilium && \
    kubectl -n kube-system rollout status ds/cilium --timeout=30m
  ```

  The second command waits for at least one pod of cilium-operator, not for
  all: on a cluster of one node, one of its two pods is always Pending.

  The older form restarts cilium-operator with `rollout restart` and waits
  with `rollout status`. On a cluster of one node that rollout never ends,
  because the old pod is never stopped. After ten minutes the command stops
  with `error: deployment "cilium-operator" exceeded its progress deadline`,
  and nothing has restarted: not cilium-operator, not the agents, not Multus.
  If you ran it, run the command above: it is also the repair, and it clears
  the Pending pods that the older form left.
  Where `features.ovsCni` was turned on since the agents started, restart
  Multus after them:

  ```bash
  kubectl -n kube-system rollout restart ds/kube-multus-ds && \
    kubectl -n kube-system rollout status ds/kube-multus-ds --timeout=10m
  ```

  Restarting only the agents is not enough after a setting cilium-operator
  reads too (`gatewayAPI`, for one): they wait for CRDs the old operator
  never registered (`Unable to find all Cilium CRDs necessary`) and
  crash-loop until it restarts. The message goes once the agents run the new
  configuration. It does not hold a hop.
  When all that changed is the bridges of the Network page among Cilium's
  devices, there is no message and nothing to run: k4all restarts the agent
  of a node itself, before a bridge takes the node's address.

## firewalld and the pod network

- From v2.6.5 `k4all-cni-firewalld.path` watches `/etc/cni/net.d`. When
  firewalld runs, it opens the missing ports of the CNI that runs on the node
  (Cilium, Calico or Flannel), runtime and permanent; it never closes a port
  and never reloads firewalld. Without firewalld it only logs. Existing nodes
  get their CNI's missing ports when the CNI rewrites its configuration, at
  the hop's reboot (for example 8472/udp on a Cilium node installed before
  v2.6.4).
- From v2.7.4 `k4all-cni-firewalld` also puts the CNI's interfaces in
  firewalld's default zone, runtime and permanent: Calico's `cali+`,
  `vxlan.calico`, `vxlan-v6.calico`, `tunl0`, `wireguard.cali` and
  `wg-v6.cali`, Cilium's `lxc+` and `cilium_+`, Flannel's `cni0` and
  `flannel+`. Up to v2.7.3, with firewalld on, firewalld rejected every new
  connection to a pod that was not DNATed on the pod's node (#224). On a
  cluster of several nodes, pods on different nodes could not talk, by pod
  IP or through a Service; the pods of a node without coredns had no DNS;
  Rook stayed at "Configuring Ceph Mons". A single node was not hit. This
  was seen with Calico, k4all's default CNI, and not confirmed with Cilium.
  The default zone is where firewalld already put these interfaces, so what pods
  may reach on the host does not change. The zone's forwarding
  (`forward: yes`, firewalld's default) now accepts the traffic between the
  pods, the CNI's tunnels and the node's NIC, so the node's NIC must be in
  that zone, as it is after an install. An interface you put in another zone
  stays there. A default zone without forwarding is reported in the unit's
  log, not changed. Existing nodes get the interfaces at the hop's reboot. To
  fix a Calico node of an earlier release by hand:

  ```bash
  zone=$(sudo firewall-cmd --get-default-zone)
  for i in cali+ vxlan.calico; do
    sudo firewall-cmd --permanent --zone="$zone" --add-interface="$i"
    sudo firewall-cmd --zone="$zone" --add-interface="$i"
  done
  ```

## Ingress: Traefik

The settings are `spec.ingress.traefik` (`dedicatedIP`, `isDefault`) in the ClusterConfig.

- k4all's own routes, the Headlamp dashboard and Argo CD, use the `traefik`
  class. Where ingress-nginx had `force-ssl-redirect`, they name the
  Middleware `traefik/redirect-https` that comes with Traefik
  (`traefik.ingress.kubernetes.io/router.middlewares:
  traefik-redirect-https@kubernetescrd`). The dashboard route has a rule for
  `dashboard.<FQDN>` and one for `dashboard.<IP>.nip.io`: the IP is Traefik's
  dedicated IP, or the node's address when there is none.
- Your own Ingresses with `ingressClassName: nginx` and
  `nginx.ingress.kubernetes.io/*` annotations keep working: Traefik serves
  them through its Ingress-NGINX provider, ssl-passthrough included. The
  `nginx` IngressClass stays for them, never as the default class. Move them
  to the `traefik` class (the Headlamp plugin will have a button for that):

  | ingress-nginx | Traefik |
  |---|---|
  | `ingressClassName: nginx` | `ingressClassName: traefik` |
  | `nginx.ingress.kubernetes.io/force-ssl-redirect: "true"` | `traefik.ingress.kubernetes.io/router.middlewares: traefik-redirect-https@kubernetescrd` |
  | `nginx.ingress.kubernetes.io/backend-protocol: HTTPS` | `traefik.ingress.kubernetes.io/service.serversscheme: https` on the backend Service; Traefik verifies the backend certificate, so a self-signed one also needs a `ServersTransport` with `insecureSkipVerify` |
  | `nginx.ingress.kubernetes.io/ssl-passthrough: "true"` | an `IngressRouteTCP` with `tls.passthrough: true` |

- Kickstart: `--ingress-traefik-ip`, `--no-ingress-traefik` and
  `--ingress-default=traefik|cilium`. From v2.8.0 the old
  `--ingress-nginx*` options and `--ingress-default=nginx` are refused, with
  the option to use instead.
- **With Cilium and MetalLB, a Service without a class is MetalLB's** (#176,
  from v2.8.0). While k4all runs MetalLB (the ingress has a dedicated IP),
  Cilium's LB IPAM serves only the LoadBalancer Services with one of its
  classes, such as `io.cilium/l2-announcer`. This also holds on kube-vip
  clusters, where Traefik's address is kube-vip's but MetalLB is installed all
  the same. Without a dedicated IP nothing changes.
  - Before, any CiliumLoadBalancerIPPool made MetalLB and Cilium rewrite the
    address of the same Services more than a hundred times a second, and
    requests to them failed: your Services without a class, and Traefik's on a
    cluster without kube-vip. Now such a pool does no harm.
  - Do not set `defaultLBServiceIPAM: lbipam` in `componentOverrides.cilium`
    to get the old way back: the two then rewrite the Services again.
  - The pods of cilium-operator are replaced once.
  - Where Cilium is `Unmanaged`, set `defaultLBServiceIPAM: none` yourself and
    restart cilium-operator
    (`kubectl -n kube-system delete pods -l io.cilium/app=operator`).

## Names and ports the components take

A manifest sync creates objects with fixed names, and a few fixed ports.
An object of yours in the way stops that component. Helm refuses to install
over an object of the same name that it did not create (`… exists and
cannot be imported into the current release`), and the API server refuses a
port that is already allocated. The sync then waits for the component until
`componentsTimeoutMinutes`; from v2.7.2 `k4all-upgrade status` shows it at
once, as `Failed:` with the operator's message. Delete or rename your
object, and the operator tries again.

| Port | Taken by | From |
|---|---|---|
| NodePort 32323 | Headlamp's Service `headlamp/headlamp`. A Service of yours on that NodePort, left from 1.x for example, stops Headlamp's Helm step: `provided port is already allocated` | v2.4.0 |
| host ports 80 and 443 of the control planes | Traefik, when it is the default IngressClass and has no dedicated IP | v2.4.0 |
| the ingress's dedicated IP (`spec.ingress.traefik.dedicatedIP`) | Traefik's Service, from MetalLB's pool `metallb-system/k4all-ingress-pool`. From v2.7.2 the pool does not auto-assign: only a Service that asks for the address by name gets it | v2.4.0 |

| Kind | Names |
|---|---|
| Namespace | the namespace of each component, as the ReleaseManifest lists it: `traefik`, `headlamp`, `hangar-system`, `rook-ceph`, `csi-nfs` (v2.7.2) and the others |
| StorageClass | `topolvm-provisioner`; with Rook `ceph-rbd`, and `ceph-cephfs` (v2.7.2); one per NFS entry, named after it (v2.7.2) |
| VolumeSnapshotClass | `ceph-rbd-snapshot`, `ceph-cephfs-snapshot` (v2.7.2), `nfs` (v2.7.2) |
| IngressClass | `traefik`, and `nginx` for your Ingresses still on that class |
| Ingress | `headlamp/headlamp`, the dashboard route |
| ClusterRoleBinding | `k4all-headlamp-admin` (v2.7.2), for the login token's ServiceAccount `headlamp/headlamp-admin` |
| APIService | `v1alpha1.subresources.hangar.magesgate.com` (v2.7.2, Hangar's guest bridge) |
| Ceph objects, created once | CephCluster `rook-ceph/rook-ceph`, CephBlockPools `vm-pool` and `builtin-mgr` (v2.7.2), CephFilesystem `cephfs` (v2.7.2), PrometheusRule `k4all-ceph-alerts` (v2.7.2), and the ConfigMaps `k4all-rook-seeds` and `k4all-cephcsi-*` (v2.7.2), all in `rook-ceph` |

Some components look before they take a name, and leave yours alone. A
CephCluster that existed before k4all turned Rook on keeps its settings and
its own Ceph image. An NFS entry whose StorageClass name
belongs to a class k4all did not make is skipped, and the component's
message says so.
