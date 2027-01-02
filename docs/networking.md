# Networking

For who runs a cluster: which address belongs to what, who gives it, and what k4all sets in the CNI and on the nodes. The
networks and bridges of a node, and how to change them in the console, are in
[headlamp-plugin.md](headlamp-plugin.md).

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
moves to kube-vip first: see
[keepalived-to-kube-vip.md](keepalived-to-kube-vip.md).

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
try again: once the name resolves, run it again. Only a node that joins by
itself tries again: from v2.8.6 one with a join volume (`k4all-join`), before
it a k4all 1.x install with `autoJoin` (`fck8s-auto-join`). The error stays in
`status`, the motd and the console until a join works.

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

With kube-vip one control plane holds the API address. When it stops, or
reboots by hand, the address is away for about 15 to 20 seconds: another
control plane takes it only when kube-vip's lease has run out. The other
control planes still answer on their own addresses. Before the reboot of an
upgrade the node gives the address to another control plane, and it is away
for one to five seconds: see [Before a reboot](kube-vip.md#before-a-reboot). A change of the main bridge moves the
address too: see
[The bridge on the main interface](headlamp-plugin.md#the-bridge-on-the-main-interface).

## kube-vip: what k4all writes

See [kube-vip.md](kube-vip.md#what-k4all-writes).

## The DNS servers of the pods

The kubelet gives CoreDNS, and every pod that uses the node's DNS, the file
`/run/systemd/resolve/resolv.conf` as it is when the pod starts.

This file can be without any DNS server on a node whose main bridge has a static
address, when a second network card with DHCP knows the same DNS server as the
bridge. CoreDNS then stops with `plugin/forward: no nameservers found`, mostly
after a reboot, although the node itself resolves names. It is a fault of
systemd-resolved, repaired in systemd 262.3 (`rpm -q systemd` on the node says
which one it has). On a node with an older one:

1. Take the DNS server away from the second card, on the node.
   `nmcli connection show` has the name of its profile:

   ```bash
   sudo nmcli connection modify "Wired connection 1" ipv4.ignore-auto-dns yes ipv6.ignore-auto-dns yes
   sudo nmcli connection up "Wired connection 1"
   ```

   If the profile names the server itself, empty its `ipv4.dns` instead.

2. Make the pods of CoreDNS new:

   ```bash
   kubectl -n kube-system delete pod -l k8s-app=kube-dns
   ```

## The address a node registers

At every boot `k4all-node-ip.service` gives the kubelet the node's own address
(`--node-ip`), in `KUBELET_EXTRA_ARGS` of `/etc/sysconfig/kubelet`. When that
address leaves the node, for example with a new DHCP lease, the next boot takes
the new one. Until that reboot the cluster still has the old one: with Calico,
other nodes do not reach the pods of this node (from v2.8.2). So give the nodes
a fixed lease, and reboot a node whose address has changed.

A `--node-ip` that is not k4all's stays as it is: one that you wrote in that
file, or one in `/var/lib/kubelet/kubeadm-flags.env`, also from a restore. The
one of k4all is in `/var/lib/k4all/kubelet-node-ip`.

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
| left out (Automatic in the console) | while no node outside the control plane can run pods: a first worker turns it off, and MetalLB is applied again. From v2.8.4 a worker that k4all drains, or that restarts, still counts, so MetalLB is not applied again for it. One that is not Ready for 15 minutes, or that you cordoned by hand, does not |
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
a class that has only a CiliumLoadBalancerIPPool stays `<pending>`: give it a
MetalLB pool, or create it again with the class of Cilium, as in
[old-releases.md](old-releases.md#services-without-a-class-the-hop-into-v280).

- Do not set `defaultLBServiceIPAM: lbipam` in `componentOverrides.cilium`:
  MetalLB and Cilium then rewrite the address of the same Services without end,
  and requests to them fail.
- Where Cilium is `Unmanaged`, set it yourself, with only the `helm upgrade`
  line of [Where Cilium is `Unmanaged`](#where-cilium-is-unmanaged) and
  `--set defaultLBServiceIPAM=none` in place of its other `--set`. Only
  cilium-operator has to restart for it:
  `kubectl -n kube-system delete pods -l io.cilium/app=operator`.

## Ingress: Traefik

Traefik is the ingress controller. Its settings are `spec.ingress.traefik` in
the ClusterConfig:

- `dedicatedIP`: an address of its own. MetalLB announces it, or kube-vip on a
  cluster with kube-vip;
- `isDefault`: whether the class `traefik` is the default IngressClass.

Without a dedicated IP, Traefik listens on ports 80 and 443 of all control planes
when it is the default class. When it is not, it answers only on the address of
one control plane.

Before v2.4.0 the key was `spec.ingress.nginx`. From v2.9.0 the ClusterConfig does
not have it any more:

- The upgrade moves an old key that is still there to `spec.ingress.traefik`, or only
  removes it when `spec.ingress.traefik` is set. Traefik keeps its dedicated IP.
  With kube-vip and a dedicated IP that MetalLB still announces, the upgrade stops
  before it changes the cluster, and says what to do by hand: Traefik's
  Service has to be made again, and no Ingress answers on that address until then,
  five minutes at most. You can do it before the upgrade, with your own address:

  ```bash
  kubectl patch clusterconfig k4all-cluster-config --type merge \
    -p '{"spec":{"ingress":{"traefik":{"dedicatedIP":"192.0.2.20","isDefault":true}}}}'
  kubectl -n traefik delete service -l k4all-ingress=traefik
  ```

- The upgrade also stops there when the ClusterConfig has the old key and the component
  `ingress-nginx` of the ReleaseManifest is not `Removed`: ingress-nginx then still
  serves with these settings, and Traefik has to take over first. The message has the
  command. No Ingress answers until Traefik is `Installed`.
- `kubectl` refuses a file that has the old key. When your ClusterConfig comes from a
  Git repository, change the key there before the upgrade to v2.9.0.

From v2.8.6 the Ingress page of the k4all settings in Headlamp warns as long as the
ClusterConfig has the old key.

In a kickstart they are `--ingress-traefik-ip`, `--no-ingress-traefik` and
`--ingress-default=traefik|cilium`. The ingress domain (below) has no option: it
is `ingress.domain` in the body of the section of k4all. From v2.8.0 the installer refuses the old
`--ingress-nginx*` options and `--ingress-default=nginx`, and names the option to
use.

k4all's own routes are of the class `traefik`: the Headlamp dashboard, Argo CD,
and with Virtualization CDI's upload proxy. The dashboard answers on
`dashboard.<FQDN>` and on `dashboard.<IP>.nip.io`: the IP is the dedicated IP,
or without one the address of a control plane, the bootstrap node's first.

With an ingress domain of your own (`spec.ingress.domain`, from v2.8.6; **k4all >
Settings** has it too) the dashboard is `dashboard.<ingress domain>`, and the two
other names go on answering. With kube-vip and Traefik on the control planes' own
ports, `dashboard.<API address>.nip.io` answers too.

The operator writes all these names on the Ingress `headlamp/headlamp`, and looks at
them every five minutes at the latest: they follow a new address, and come back when
somebody deletes them. `<FQDN>` is the name that the bootstrap node has in the cluster,
or without that node the first control plane's. Names that you add there stay.

The login message of every control plane shows the names on that Ingress, first the one
under the ingress domain. While the API server does not answer, it shows those of the
last login. On a new cluster they come when the operator installs Headlamp.

### An Ingress of the class `nginx`

Traefik serves the class `nginx` too, and understands a part of its
`nginx.ingress.kubernetes.io/*` annotations, ssl-passthrough included. [Traefik's
documentation](https://doc.traefik.io/traefik/v3.8/reference/routing-configuration/kubernetes/ingress-nginx/)
lists them. That class is never the default one.

> **Warning: rules that keep clients out are yours to check.** Traefik does not
> follow all of them, and nothing on the cluster says so:
>
> - `denylist-source-range`, `auth-tls-match-cn`, `auth-tls-verify-depth` and the
>   ModSecurity annotations have no effect. Use `whitelist-source-range`, your
>   firewall, or a CA that signs only the clients you want.
> - An Ingress with a snippet, a missing `auth-secret` or a wrong address range is
>   left out. Another Ingress of the same host can then answer in its place.
> - `whitelist-source-range`, `auth-type`, `auth-url` and `auth-tls-secret` work.
>   With the class `traefik` they do not: make a Traefik Middleware for each first.
>
> This lists the Ingresses to look at. No line means that there is none:
>
> ```bash
> kubectl get ingress -A -o json | jq -r '.items[]
>   | select((.spec.ingressClassName // .metadata.annotations["kubernetes.io/ingress.class"]) == "nginx")
>   | [.metadata.annotations // {} | keys[] | select(test("denylist|match-cn|verify-depth|modsecurity|owasp|snippet|auth-secret|whitelist"))] as $a
>   | select($a != []) | "\(.metadata.namespace)/\(.metadata.name): \($a | join(", "))"'
> ```

To move such an Ingress to the class `traefik`, use **Switch to traefik** in the
addon (see
[Ingresses still on the nginx class](headlamp-plugin.md#ingresses-still-on-the-nginx-class)),
or change it by hand:

| ingress-nginx | Traefik |
|---|---|
| `ingressClassName: nginx` | `ingressClassName: traefik` |
| `nginx.ingress.kubernetes.io/force-ssl-redirect: "true"` | `traefik.ingress.kubernetes.io/router.middlewares: traefik-redirect-https@kubernetescrd` |
| `nginx.ingress.kubernetes.io/backend-protocol: HTTPS` | `traefik.ingress.kubernetes.io/service.serversscheme: https` on the backend Service; Traefik verifies the backend certificate, so a self-signed one also needs a `ServersTransport` with `insecureSkipVerify` |
| `nginx.ingress.kubernetes.io/ssl-passthrough: "true"` | an `IngressRouteTCP` with `tls.passthrough: true`; the addon does not make it |

## Secondary networks: `features.ovsCni` on a running cluster

`features.ovsCni` installs Multus and the OVS CNI, which give pods and VMs
their secondary networks.

The [Network page](headlamp-plugin.md#make-a-network) makes such a network for
you. By hand it is a NetworkAttachmentDefinition. This one is VLAN 100 on the
main bridge, without addresses from Kubernetes: a VM takes its own from the
DHCP server of that VLAN.

```yaml
apiVersion: k8s.cni.cncf.io/v1
kind: NetworkAttachmentDefinition
metadata:
  name: vlan100
  namespace: default
spec:
  config: |
    {
      "cniVersion": "0.3.1",
      "type": "ovs",
      "bridge": "ovs-bridge",
      "vlan": 100
    }
```

`ovs-bridge` is there with `features.ovsBridge`. Leave `vlan` out for the
untagged network. A pod or a VM names it as `default/vlan100`.

### Turned on, with Cilium

From k4all v2.8.6 every Cilium leaves Multus's configuration alone, with this
feature or without it. A Cilium agent reads that when it starts:

- **A cluster installed with v2.8.6 or later:** there is nothing to do.
- **A cluster that comes from an older release:** each node has it once its agent
  has started again, which the update of the node to v2.8.6 brings. Until then the
  agent puts Multus's configuration aside, and a new pod on that node gets no
  secondary network, and no error says so.

When you turn the feature on and some agents have not started again yet, the
message of the component `cilium` in the ReleaseManifest names their nodes, and
has the command that restarts cilium-operator and the agents. Read [what stops
meanwhile](#what-stops-while-the-network-restarts) first. k4all restarts Multus
by itself after them. Pods and VMs that asked for a secondary network before then
must be made again.

### Turned off

From k4all v2.8.6 you can turn the feature off on a running cluster, with **OVS
secondary networks** in **k4all > Settings > Features**, or with
`features.ovsCni.enabled: false`. The operator takes Multus's configuration off
one node after the other, looks whether a new pod gets its network there, and
then removes OVS CNI and Multus. That takes about two minutes. The condition
`SecondaryNetworks` of the ClusterConfig is `Removing` meanwhile, and names the nodes
that are not done.

**Nothing is removed while something needs it.** Multus and OVS CNI then stay, and
go on as before. The condition is `Refused` then, and names what holds them:

| What holds them | What to do |
|---|---|
| a pod or a VM with a secondary network, also a VM that is stopped | take the network out of it, or delete it |
| a NetworkAttachmentDefinition that k4all did not make | save it and delete it: the kind goes with Multus, and every object of it |
| a node that is not Ready | start it, or delete the Node when the machine does not come back |

The operator looks again every minute, and begins by itself when nothing holds
them any more. To keep them, set the field back to `true`. That works at any
moment, also while they are being removed.

- **A Deployment or a CronJob that has no pod at that moment** holds nothing. Its
  next pod starts without the secondary network.
- **The networks of the Network page stay**, with their bridges and the addresses
  of the nodes. One that is for VMs and pods is `Failed` after that, because its
  attachment is gone. It comes back with the feature.
- **Do not delete `ds/kube-multus-ds` by hand**, to turn the feature off or for
  another reason: its configuration stays on the nodes, and no new pod starts.

**Was the field already `false`, and refused?** From v2.8.0 to v2.8.5 k4all kept
Multus in that case. The update to v2.8.6 then removes it, when nothing of the
table holds it. To keep it, set the field to `true` before the update.

### Turned off: no new pod starts

This is for a cluster where k4all v2.7.8 or older removed Multus and left its CNI
configuration on the nodes.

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

From v2.8.0 Multus has a memory limit of 200Mi, before it was 50Mi. When its pods
are killed at their start on an older release, that limit is why.

## Cilium: what k4all sets

k4all writes the values of Cilium's chart. `componentOverrides.cilium` wins over
each of them. Always there are `kubeProxyReplacement: true`,
`externalIPs.enabled: true` and the pod network (`ipam`). These come from a
field of the ClusterConfig, under `networking.cni.cilium`: `l2announcements`,
`gatewayAPI`, and `hubble` with its relay and its UI. The others follow the
cluster:

| Value | When | Why |
|---|---|---|
| `devices`, with `forceDeviceDetection: true` | the OVS bridge is on, or a bridge of the Network page carries a node's address | Cilium 1.20 does not find such a bridge by itself. An agent that starts without the name stops with `unable to determine direct routing device` |
| `socketLB.hostNamespaceOnly: true` | Virtualization is on | VMs on the pod network reach the Services, DNS included |
| `cni.exclusive: false` | from v2.8.6 always, before that while `features.ovsCni` is on | Multus keeps its configuration. Another CNI that somebody installed by hand keeps its own too: remove what is left of one in `/etc/cni/net.d` when you do not use it any more |
| `apiRateLimit`, for new pods | from v2.8.6 always | after a boot the pods of a node do not wait for each other to get their network |
| `k8sServiceHost`, `k8sServicePort` | from v2.7.2 always with kube-proxy replacement, and on a cluster without kube-proxy from v2.7.1 | the agents find the API server without the `kubernetes` Service. It is kubeadm's `controlPlaneEndpoint`, or the address that the only API server advertises. When k4all finds neither, with two control planes and no endpoint for example, it does not apply Cilium, and the message says so |
| `defaultLBServiceIPAM: none` | from v2.8.0, while k4all runs MetalLB | see [above](#loadbalancer-addresses-from-the-control-plane) |
| `operator.replicas: 1` | from v2.8.1, while only one node can run cilium-operator | a second pod finds no place there |

### After a change, the agents must restart

A Cilium agent reads its configuration only when it starts. What a change of
yours does depends on what it changes:

- **a value in `cilium-config`**, such as the devices, `socketLB`,
  `cni.exclusive`, `l2announcements` or `gatewayAPI`: nothing restarts. The
  agents run the old configuration until you restart them;
- **the pods themselves**, such as an own `k8sServiceHost`, `resources` or an
  image in `componentOverrides.cilium`: all agents restart by themselves, two
  nodes at a time.

While agents run the old configuration, the component `cilium` stays Installed
with the message
`waiting: N of M Cilium agents run the configuration from before <time>; …` and
the command to run, and `cilium-config` gets the Event `CiliumConfigChanged`
(from v2.7.2). That holds no hop. The command restarts cilium-operator, then the
agents. Read [what stops meanwhile](#what-stops-while-the-network-restarts)
first:

```bash
kubectl -n kube-system delete pods -l io.cilium/app=operator --timeout=2m && \
  kubectl -n kube-system wait --for=condition=Available deploy/cilium-operator --timeout=5m && \
  kubectl -n kube-system rollout restart ds/cilium && \
  kubectl -n kube-system rollout status ds/cilium --timeout=30m
```

- cilium-operator comes first: it registers the CRDs that a new setting can need
  (`gatewayAPI`, for one). Agents that start without them stop again and again
  with `Unable to find all Cilium CRDs necessary`.
- A step that times out stops the command. It is safe to run it again.
- When `features.ovsCni` is among what changed, k4all restarts Multus after the
  agents by itself (from v2.8.6): see [Turned on, with
  Cilium](#turned-on-with-cilium).
- An operator before v0.8.0 prints a command with `rollout restart` for
  cilium-operator. On a cluster of one node that never ends, and stops with
  `exceeded its progress deadline` before anything restarted. Run the command
  above: it also repairs that.

**There is nothing to run when:**

- a bridge of the Network page comes to the devices, or goes, and nothing else
  changed (from v2.7.7): k4all restarts the agent of each node that needs it,
  one at a time;
- the dedicated IP of the ingress is set or taken away: k4all replaces the pods
  of cilium-operator, and the agents need nothing;
- a node release changes the configuration: in its hop k4all restarts the agent
  of the bootstrap node, then Multus there. The other nodes read it when they
  reboot into the release;
- a release brings a new Cilium: all agents, Envoy and cilium-operator restart
  by themselves, two nodes at a time.

**After a cluster patch look at the message of `cilium`.** A cluster patch
reboots no node. When it changes the configuration and not the version of
Cilium, k4all restarts the agent of one node only, and the others need the
command.

### Where Cilium is `Unmanaged`

k4all leaves such a Cilium alone, as after a restore from 1.x, and sets none of
the values above. Set by hand what the cluster needs. This restarts all agents:
read [what stops meanwhile](#what-stops-while-the-network-restarts) first.

```bash
helm -n kube-system get metadata cilium      # note VERSION and REVISION
helm -n kube-system upgrade cilium cilium --repo https://helm.cilium.io/ --version <VERSION> \
  --reuse-values --set socketLB.hostNamespaceOnly=true && \
  kubectl -n kube-system rollout restart ds/cilium && \
  kubectl -n kube-system rollout status ds/cilium --timeout=30m
```

- `socketLB.hostNamespaceOnly` is for VMs on the pod network.
- Where Multus runs, add `--set cni.exclusive=false`.
- On Cilium 1.20 with the OVS bridge, add
  `--set devices='{ovs-bridge}' --set forceDeviceDetection=true`. Cilium 1.19
  finds that bridge by itself.

To go back: `helm -n kube-system rollback cilium <REVISION>`, then the two
`rollout` commands again.

### The kernel of the node, and the version of your Cilium

**On Linux 7.2 or later Cilium has to be 1.18.14, 1.19.8 or 1.20.2, or a later patch of these minors, or a newer
minor.** An older one does not start there: its log says `failed to probe helper`, and the node has no network for its
pods and is not Ready ([cilium#48016](https://github.com/cilium/cilium/issues/48016)).

| k4all | Linux in the image |
| --- | --- |
| v2.2.3 and older | 7.0 or older |
| v2.2.4 and every later release | 7.3 |

So a node meets it in two moments: [on the bridge into v2.2.4](old-releases.md#cilium-on-linux-73-the-bridge-into-v224),
and [after a restore of a k4all 1.x backup](upgrade-reinstall.md#components-of-k4all-1x-that-need-a-hand). A Cilium that
k4all manages is new enough from v2.4.0 on. This shows the version that runs:

```bash
kubectl -n kube-system get ds cilium -o jsonpath='{.spec.template.spec.containers[?(@.name=="cilium-agent")].image}{"\n"}'
```

**Before the update**, bring an older one to the version of its minor above. This restarts all agents: read
[what stops meanwhile](#what-stops-while-the-network-restarts) first. On a control plane, for a Cilium 1.19:

```bash
sudo -i
export KUBECONFIG=/etc/kubernetes/admin.conf
helm -n kube-system upgrade cilium cilium --repo https://helm.cilium.io/ --version 1.19.8 --reset-then-reuse-values
kubectl -n kube-system rollout status ds/cilium --timeout=30m
```

1.17 and older have no version that starts on Linux 7.2. Such a Cilium goes up to 1.18 one minor at a time, also before the
update: see [the next section](#a-cilium-older-than-118-as-k4all-14-to-17-installed-it).

**On a node that has the new kernel already**, the same commands repair a Cilium 1.18 or later. The API server and `helm`
need no Cilium. The agent then starts by itself.

Seen on one node: Cilium 1.19.1 stops on Linux 7.3.10, and 1.19.8 starts. That Linux 7.2 is the first such kernel, and
that the other versions have the repair, is what Cilium's issue and release notes say.

### A Cilium older than 1.18, as k4all 1.4 to 1.7 installed it

k4all 1.4 to 1.7 installed Cilium 1.16.1, and Cilium goes up one minor version at a time only. When you hand such a Cilium
to k4all, it stays as it is from v2.8.3 on: the component is Failed with `Cilium 1.16.1 runs, and Cilium is upgraded one
minor version at a time`. An older release would go to 1.19 in one step, so do not hand it over there. You bring it to 1.18
by hand, and k4all goes on from there.

k4all does not do these steps itself, because 1.16 and 1.17 have no version that starts on
[the Linux of its image](#the-kernel-of-the-node-and-the-version-of-your-cilium). A step to one of them would never end.
So do them **while the nodes still have an older Linux**:

- on the k4all 1.x cluster, **before the backup** for [the move to 2.x](upgrade-reinstall.md#the-settings-of-a-backup-of-k4all-1x);
- on a cluster with k4all v2.2.3 or older, before [the bridge into v2.2.4](old-releases.md#cilium-on-linux-73-the-bridge-into-v224).

**Nobody has run these commands on a k4all cluster.** They follow Cilium's upgrade guides for
[1.17](https://docs.cilium.io/en/v1.17/operations/upgrade/) and [1.18](https://docs.cilium.io/en/v1.18/operations/upgrade/).
Make a backup first. Each step restarts all agents: read [what stops meanwhile](#what-stops-while-the-network-restarts).

1. On a control plane, look at the Linux and the Kubernetes of all nodes, and save the values of your Cilium:

   ```bash
   sudo -i
   export KUBECONFIG=/etc/kubernetes/admin.conf
   kubectl get nodes -o wide        # KERNEL-VERSION has to be below 7.2 on every node
   kubectl version                  # the Server Version
   helm -n kube-system get values cilium -o yaml > /root/cilium-values.yaml
   ```

   - **Upgrade Cilium before Kubernetes.** Cilium tests [1.17](https://docs.cilium.io/en/v1.17/network/kubernetes/compatibility/)
     with Kubernetes 1.29 to 1.32, and [1.18](https://docs.cilium.io/en/v1.18/network/kubernetes/compatibility/) with 1.30
     to 1.33. k4all 1.4 to 1.6 have 1.31 or 1.32. k4all 1.7 has 1.34: Cilium tests none of these steps with it.
   - **Fedora CoreOS, under k4all 1.x, updates itself** on Saturday from 02:30, and can bring a newer Linux. Finish
     before that.
   - **Did you change Cilium yourself?** Then read the "Upgrade Notes" and "Removed Options" of both guides, and correct
     the file. k4all 1.x sets no option of its own.
2. Go to the last patch of 1.16. Then do the same with `VERSION=1.17.18`, and then with `VERSION=1.18.18` or a later
   1.18. Never leave one out. First comes Cilium's check, which also loads the images on every node:

   ```bash
   VERSION=1.16.19
   helm -n kube-system install cilium-preflight cilium --repo https://helm.cilium.io/ --version $VERSION \
     --set preflight.enabled=true --set agent=false --set operator.enabled=false
   kubectl -n kube-system rollout status ds/cilium-pre-flight-check --timeout=30m
   kubectl -n kube-system rollout status deploy/cilium-pre-flight-check --timeout=10m
   helm -n kube-system delete cilium-preflight
   ```

   Does the cluster run without kube-proxy? Then add `--set k8sServiceHost=<API address> --set k8sServicePort=6443` to
   the `helm install`. When the second `rollout status` does not end, a network policy is not valid for the new version:
   `kubectl -n kube-system logs deploy/cilium-pre-flight-check -c cnp-validator --previous`
   names it. Correct it before you go on.
3. Upgrade to that version:

   ```bash
   helm -n kube-system upgrade cilium cilium --repo https://helm.cilium.io/ --version $VERSION \
     -f /root/cilium-values.yaml --set upgradeCompatibility=1.16
   kubectl -n kube-system rollout status ds/cilium --timeout=30m
   kubectl -n kube-system rollout status ds/cilium-envoy --timeout=30m
   kubectl -n kube-system rollout status deploy/cilium-operator --timeout=10m
   ```

   `upgradeCompatibility` is the version that the cluster was installed with. When you hand Cilium to k4all later, keep it
   as `upgradeCompatibility: "1.16"`, with the quotes. Do not use `--reuse-values`: it leaves out the new values of the
   chart.
4. **Before the next version**, all of this has to be true:

   ```bash
   kubectl get nodes                              # all Ready
   kubectl -n kube-system get ds cilium -o wide   # READY is the number of nodes, IMAGES has the new version
   for pod in $(kubectl -n kube-system get pods -l k8s-app=cilium -o name); do
     kubectl -n kube-system exec "$pod" -c cilium-agent -- cilium-dbg status --brief   # OK, once for each node
   done
   ```

   Look also whether a Service of yours answers, and whether a new pod starts and finds a name in the DNS. If not, go
   back one version: `helm -n kube-system history cilium`, then `helm -n kube-system rollback cilium <REVISION>`.

With 1.18 Cilium starts on every Linux that k4all has. Now make the backup, or take the bridge. Later you can
[hand Cilium to k4all](#to-hand-cilium-to-k4all-from-v271).

- **With Cilium's Gateway API on**, 1.17 and 1.18 each name the version of the CRDs that they need:
  [1.17](https://docs.cilium.io/en/v1.17/network/servicemesh/gateway-api/gateway-api/),
  [1.18](https://docs.cilium.io/en/v1.18/network/servicemesh/gateway-api/gateway-api/). Install these before the step.
- **A node has Linux 7.2 or later already, and Cilium 1.16 or 1.17?** Its agent does not start, and the steps do not
  repair it, because 1.17 does not start either. After a restore, do the steps on the old cluster, make a new backup, and
  restore that one. When there is no old cluster, or it has such a Linux too, open an
  [issue](https://github.com/gpillon/k4all/issues).

### To hand Cilium to k4all (from v2.7.1)

**This upgrades Cilium to the version of your k4all release, and restarts it on
every node**, two nodes at a time, once for each step. From 1.18 or 1.19 there
are two steps: a 1.19 that the release names, then the version of the release.
Read [what stops meanwhile](#what-stops-while-the-network-restarts), and do it
in a quiet hour. Tested is only the hand-over of a Cilium that has the version
of the release already, on one node.

**k4all does not bring the old version back.** `Unmanaged` again only makes it
leave Cilium alone, with the version and the values that it has then.

1. Look at the version that runs: `helm -n kube-system get metadata cilium`.
   k4all goes on from 1.18 or later. First bring an older Cilium, as clusters
   that were installed with k4all 1.4 to 1.7 have it, to 1.18
   [by hand](#a-cilium-older-than-118-as-k4all-14-to-17-installed-it).
2. Set what the ClusterConfig has a field for, such as
   `networking.cni.cilium.l2announcements: true`. Put every other value of
   `helm get values cilium -n kube-system` that you keep under
   `spec.componentOverrides.cilium.values`. Leave out `k8sServiceHost` and
   `k8sServicePort`: k4all finds them itself, as in the table above.
3. Only with `networking.cni.cilium.gatewayAPI: true` and a Cilium older than
   1.19: the operator of Cilium 1.19, the first step, does not start next to the
   Gateway API of k4all. It asks for TLSRoute `v1alpha2`, which the CRD names
   but does not serve. Serve it until Cilium has the version of the release:

   ```bash
   kubectl patch crd tlsroutes.gateway.networking.k8s.io --type=json -p '[
     {"op":"test","path":"/spec/versions/1/name","value":"v1alpha2"},
     {"op":"replace","path":"/spec/versions/1/served","value":true}]'
   ```

   Afterwards run it again with `"value":false` in the last line. Without this,
   the component stays at the step 1.19 and the pods `cilium-operator` start
   again and again with `no matches for kind "TLSRoute"`. The same command helps
   then too.
4. Hand it over:

   ```bash
   kubectl patch releasemanifest k4all --type merge \
     -p '{"spec":{"components":{"cilium":{"management":"Managed"}}}}'
   kubectl get releasemanifest k4all -o jsonpath='{.status.components.cilium}' | jq .
   ```

5. When k4all's values would drop or change a value of the running release,
   nothing changes. The component is Failed with `not taking over: …` and the
   list of these values, and the ReleaseManifest has the condition
   `ValuesDropRefused`. The message names the field of the ClusterConfig for
   each value that has one. Carry the values, or accept their loss for exactly
   that revision of the Helm release. k4all then goes on with the upgrade:

   ```bash
   kubectl annotate releasemanifest k4all --overwrite \
     k4all.magesgate.com/allow-values-drop=cilium=<revision>     # all entries at once: cilium=8,headlamp=3
   ```

   The same command with `k4all.magesgate.com/allow-values-drop-` takes the
   annotation away.

   The defaults of the chart can go: `routingMode: tunnel`,
   `tunnelProtocol: vxlan`, and `k8sClientRateLimit` with 10 and 20. Never drop
   `l2announcements.enabled` while a Service uses an address that Cilium
   announces: the agents stop announcing it at their next restart.
6. Look at the message of the component `cilium`. Only when it says that agents
   run the configuration from before, run the command
   [above](#after-a-change-the-agents-must-restart).

The same refusal is there for every component whose Helm release was last
written by somebody else than k4all.

## What stops while the network restarts

Pods that run keep their network when an agent of Cilium or `calico-node`
restarts. With Cilium, Services, the ingress and VMs stop for some seconds at
most. Two things wait longer, on one or two nodes at a time:

- **traffic through Cilium's Envoy**, when a new Cilium comes, or
  `k8sServiceHost` changes: 15 seconds to two and a half minutes on each node.
  That is traffic to pods with HTTP rules in a CiliumNetworkPolicy, Cilium's
  Gateway API and its Ingress. New connections fail, and open ones are closed;
- **a new pod on that node**: up to two and a half minutes with Cilium, up to a
  minute with Calico. It can show `FailedCreatePodSandBox`, and then starts by
  itself.

With Cilium most of that time is the download of the images. With the images on
the node before, both took less than 20 seconds.

In a hop each node reboots, so its own pods move or stop, and the node is away
for two to four minutes.

These times are from tests with three nodes. A slow connection or a slow disk
makes them longer. Not measured are:

- the reboot of a node with Calico;
- Services and VMs while `calico-node` restarts;
- an address that MetalLB or Cilium announces, and DNS rules of a
  CiliumNetworkPolicy;
- the restart command alone. Envoy is not in it, so its traffic should go on.

## firewalld and the pod network

firewalld is off, unless you turned it on (`networking.firewalld.enabled`).
Without it, nothing of this section concerns you.

Where firewalld runs, `k4all-cni-firewalld` sets it up for the CNI of the node:
at every change of `/etc/cni/net.d`, in the running firewall and in the
permanent configuration, without a reload.

- It opens the ports of Calico, Cilium or Flannel. It never closes one. Only
  [`k4all-cni-switch clean`](#the-cni-on-a-node-k4all-cni-switch-from-v280)
  takes those of the old CNI away.
- It puts the interfaces of the CNI into firewalld's default zone (from v2.7.4):
  `cali+`, `vxlan.calico`, `vxlan-v6.calico`, `tunl0`, `wireguard.cali` and
  `wg-v6.cali` of Calico, `lxc+` and `cilium_+` of Cilium, `cni0` and `flannel+`
  of Flannel. What pods may reach on the host stays the same.

For pods on different nodes to talk, three things must be so:

- the node's NIC is in the default zone, as after an installation;
- that zone forwards, which is firewalld's default. k4all does not turn it on,
  because the zone then forwards everything between its interfaces, not only the
  traffic of pods;
- no interface of the CNI is in another zone. One that you put there stays
  there.

To look, and to turn forwarding on, on each node:

```bash
sudo firewall-cmd --state                                          # "not running": nothing to do
sudo journalctl -u k4all-cni-firewalld.service | grep firewalld:   # "does not forward", "is in zone ..."
zone=$(sudo firewall-cmd --get-default-zone)
sudo firewall-cmd --permanent --zone="$zone" --add-forward && sudo firewall-cmd --zone="$zone" --add-forward
```

Back: the last line with `--remove-forward`. On a release before v2.7.4, see
[old-releases.md](old-releases.md#calico-with-firewalld-the-hop-into-v274).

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
| Ingress | `headlamp/headlamp`, the dashboard route; `cdi/cdi-uploadproxy` with Virtualization (v2.7.6) |
| ClusterRoleBinding | `k4all-headlamp-admin` (v2.7.2), for the login token's ServiceAccount `headlamp/headlamp-admin` |
| APIService | `v1alpha1.subresources.hangar.magesgate.com` (v2.7.2, Hangar's guest bridge) |
| Ceph objects, created once | CephCluster `rook-ceph/rook-ceph`, CephBlockPools `vm-pool` and `builtin-mgr` (v2.7.2), CephFilesystem `cephfs` (v2.7.2), PrometheusRule `k4all-ceph-alerts` (v2.7.2), and the ConfigMaps `k4all-rook-seeds` and `k4all-cephcsi-*` (v2.7.2), all in `rook-ceph` |

Some components look before they take a name, and leave yours alone. A
CephCluster that existed before k4all turned Rook on keeps its settings and
its own Ceph image. An NFS entry whose StorageClass name
belongs to a class k4all did not make is skipped, and the component's
message says so.
