# From keepalived to kube-vip

From v2.8.0 k4all has no keepalived: an upgrade to v2.8.0 does not start while the cluster still has it. This page is
for such a cluster, on k4all **v2.7.7 or v2.7.8**, that was installed with the HA type `keepalived`. It moves the API
address (the virtual IP, `spec.cluster.ha.apiControlEndpoint`) to kube-vip, by hand, while the cluster runs. The
address stays the same. A cluster with kube-vip, or without HA, has nothing to do: see [kube-vip.md](kube-vip.md).

## What changes

- kube-vip holds the API address: a static pod on every control plane, in place of the node's keepalived service. One of them, the leader, has the address. When that node goes away, another control plane takes it.
- The address does not change. The API server certificates and every kubeconfig name the address, not the program that holds it, so no certificate and no kubeconfig is made again. Workers are not touched.
- If Traefik has a dedicated IP, kube-vip announces that address too, in place of MetalLB: see [metallb.md](metallb.md). The ingress does not answer on it for some minutes during the move ([step 3](#3-traefik-with-a-dedicated-ip-make-its-service-again)).
- A bridge on the main interface of the control planes, which the [Network page](headlamp-plugin.md#network-v277) refuses with keepalived, is no longer refused once the HA type is kube-vip with `interface: auto`. If such a NetworkBridge waits (`kubectl get networkbridges`), k4all applies it after the move: delete it first if you do not want that now.

The examples use these addresses:

| | |
|---|---|
| API address | `192.0.2.10` |
| `node-1`, the bootstrap node | `192.0.2.11` |
| `node-2`, `node-3`, the other control planes | `192.0.2.12`, `192.0.2.13` |
| Traefik's dedicated IP, if there is one | `192.0.2.20` |

## Before you start

**Which HA type the cluster has.** On a control plane:

```bash
kubectl get clusterconfig k4all-cluster-config -o jsonpath='{.spec.cluster.ha}{"\n"}'
```

```
{"apiControlEndpoint":"192.0.2.10","apiControlEndpointSubnetSize":"24","interface":"auto","type":"keepalived"}
```

With `"type":"kubevip"` or `"type":"none"` this page is not for you.

**Every node on v2.7.7 or later.** `sudo k4all-upgrade status` says it in its first line (`Release:   v2.7.7`). Bring older nodes there first.

**What to have at hand:**

- a root shell on every control plane, and the address of each of them;
- a backup of every control plane, made with k4all's own tool. It also saves keepalived's configuration and the node's settings:
  ```bash
  sudo k4all-backup.sh
  ```
- a copy of the node's settings, on every control plane. It is the way back:
  ```bash
  sudo cp -a /etc/k4all-config.yaml /etc/k4all-config.yaml.keepalived
  ```

**kube-vip belongs to the nodes.** The cluster's release manifest must say so, or the k4all-operator would write kube-vip itself, without its settings:

```bash
kubectl get releasemanifest k4all -o jsonpath='{.spec.components.kube-vip.management}{"\n"}'
```

```
Unmanaged
```

If it prints anything else, set it:

```bash
kubectl patch releasemanifest k4all --type merge \
  -p '{"spec":{"components":{"kube-vip":{"management":"Unmanaged"}}}}'
```

**Where keepalived runs, and which node holds the address.** On every control plane:

```bash
systemctl is-enabled keepalived; systemctl is-active keepalived
ip -4 -o addr show | grep -F ' 192.0.2.10/'
```

Write down what each node says. The installer asks for the HA settings on the bootstrap node only, so on many clusters keepalived runs on the bootstrap node alone, and the other control planes answer `disabled` and `inactive`. One node prints a line with the address: it holds it now.

```
2: ovs-bridge    inet 192.0.2.10/24 scope global secondary ovs-bridge\       valid_lft forever preferred_lft forever
```

**Whether Traefik has a dedicated IP:**

```bash
kubectl get clusterconfig k4all-cluster-config -o jsonpath='{.spec.ingress.traefik.dedicatedIP}{"\n"}'
```

An empty line: skip step 3. An address: the ingress does not answer on it from step 1 until the end of step 3, and Headlamp, which is behind the ingress, is away too. Do steps 1 to 3 from the command line, without a pause.

**If the API address stops answering** at any point, `kubectl` on a control plane still reaches that node's own API server. Add the node's own address:

```bash
kubectl --server https://192.0.2.11:6443 get nodes
```

Do the move while no node is in the middle of an upgrade.

## What happens to the API address

| Step | Who holds the address | What you may notice |
|---|---|---|
| 1. The ClusterConfig says kube-vip | keepalived | nothing |
| 2. kube-vip starts on the node that holds the address | keepalived and kube-vip, on the same node | nothing |
| 2. kube-vip starts on the other control planes | the same | nothing: they stand by |
| 4. keepalived stops on the other control planes | the same | nothing |
| 4. keepalived stops on the node that holds the address | kube-vip | nothing, or a few seconds without the address |

keepalived and kube-vip can hold the address at the same time. On one node they are two entries of the same interface (keepalived's with the subnet size of the install, kube-vip's with `/32`), and each program removes only its own entry. On two different nodes, both nodes answer for the address for a while. Each of them runs an API server of this cluster, with a certificate that names the address, so requests are served either way; a connection that was open may break once and is made again. That is why step 2 starts on the node that holds the address: the address then never leaves that node.

kube-vip does not need the API address to start: it talks to the API server of its own node.

## The steps

### 1. Set the HA type to kube-vip in the ClusterConfig

`k4all-upgrade` writes kube-vip only on a cluster whose ClusterConfig says `kubevip`. On a control plane:

```bash
kubectl patch clusterconfig k4all-cluster-config --type merge \
  -p '{"spec":{"cluster":{"ha":{"type":"kubevip"}}}}'
```

```
clusterconfig.k4all.magesgate.com/k4all-cluster-config patched
```

Nothing happens to the API address: keepalived still holds it. The k4all-operator reads the change and applies its components again.

### 2. Start kube-vip on every control plane

One control plane at a time. **Start with the one that holds the address** (see [Before you start](#before-you-start)), then the others.

On the node, look first at what would be written:

```bash
sudo k4all-upgrade kube-vip-manifest | grep -A1 -e 'name: vip_interface' -e 'name: address'
```

```
    - name: vip_interface
      value: ovs-bridge
--
    - name: address
      value: 192.0.2.10
```

- `address` is the API address.
- `vip_interface` must be the interface that has this node's own address (`ip -4 -br addr`). With `interface: auto` it is the interface of the default route. On the node that holds the address it is the interface you saw in [Before you start](#before-you-start). If it is another one, stop here: set `spec.cluster.ha.interface` in the ClusterConfig to the right name, the same on every control plane, and look again.
- If it prints `kube-vip: nothing to write: HA is not kube-vip (...)`, the brackets say where it read that: `the ClusterConfig` (do step 1), or `/etc/k4all-config.yaml` when the API does not answer from this node. Then look at the API address first: `curl -k https://192.0.2.10:6443/readyz` answers `ok`.

Then write it:

```bash
sudo k4all-upgrade kube-vip-manifest --write
```

```
[k4all-upgrade] kube-vip: wrote /etc/kubernetes/manifests/kube-vip.yaml (<version>, interface ovs-bridge)
```

This writes kube-vip's pod only. The node's own `/etc/k4all-config.yaml` is for step 5.

The kubelet starts the pod by itself, within a minute. kube-vip's image ships with the node image. Wait for it:

```bash
kubectl -n kube-system get pods -o wide | grep kube-vip
```

```
kube-vip-node-1   1/1   Running   0   45s   192.0.2.11   node-1   <none>   <none>
```

After the first node, kube-vip has a leader, and that node has the address twice:

```bash
kubectl -n kube-system get lease plndr-cp-lock
ip -4 -o addr show | grep -F ' 192.0.2.10/'      # on the node
```

```
NAME            HOLDER   AGE
plndr-cp-lock   node-1   1m

2: ovs-bridge    inet 192.0.2.10/24 scope global secondary ovs-bridge\       valid_lft forever preferred_lft forever
2: ovs-bridge    inet 192.0.2.10/32 scope global ovs-bridge\       valid_lft forever preferred_lft forever
```

The `/32` entry is kube-vip's. (If keepalived was installed with the subnet size 32, there is one entry for both.)

Go to the next control plane only when the pod of this one is `Running`. If it is not after two minutes, look at `kubectl -n kube-system describe pod kube-vip-node-1` and `kubectl -n kube-system logs kube-vip-node-1`. keepalived still holds the address meanwhile: nothing is lost, and you can [go back](#going-back).

At the end there is one `kube-vip-<node>` pod per control plane, all `Running`, and the lease still names the first node.

### 3. Traefik with a dedicated IP: make its Service again

Only if Traefik has a dedicated IP (see [Before you start](#before-you-start)). Otherwise go to step 4.

From step 1 the k4all-operator wants Traefik's Service to have kube-vip's class, `kube-vip.io/kube-vip-class`, and takes the address out of MetalLB's pool. Kubernetes does not let the class of an existing LoadBalancer Service change, so the Service is still the old one, without a class:

```bash
kubectl -n traefik get service -l k4all-ingress=traefik -o jsonpath='{.items[0].spec.loadBalancerClass}{"\n"}'
kubectl get releasemanifest k4all \
  -o jsonpath='{.status.components.traefik.state}{": "}{.status.components.traefik.message}{"\n"}'
```

The first command prints an empty line. The second says `Failed`, and its message names `spec.loadBalancerClass`:

```

Failed: ... Service "traefik" is invalid: spec.loadBalancerClass: ... may not change once set
```

If the first command already prints `kube-vip.io/kube-vip-class`, there is nothing to delete: go to the two commands at the end of this step.

Delete the Service. The operator makes it again, with the class, at its next try: at most five minutes later. The second command asks it to try now:

```bash
kubectl -n traefik delete service -l k4all-ingress=traefik
kubectl annotate releasemanifest k4all k4all.magesgate.com/force-resync=traefik
kubectl -n traefik get service -l k4all-ingress=traefik -w
```

```
NAME      TYPE           CLUSTER-IP     EXTERNAL-IP   PORT(S)                      AGE
traefik   LoadBalancer   10.96.143.27   <pending>     80:31080/TCP,443:31443/TCP   2s
traefik   LoadBalancer   10.96.143.27   192.0.2.20    80:31080/TCP,443:31443/TCP   5s
```

Stop the watch with Ctrl-C once `EXTERNAL-IP` shows the dedicated IP: kube-vip announces it now. Then:

```bash
kubectl -n traefik get service -l k4all-ingress=traefik -o jsonpath='{.items[0].spec.loadBalancerClass}{"\n"}'
curl -k -s -o /dev/null -w '%{http_code}\n' https://192.0.2.20/
```

```
kube-vip.io/kube-vip-class
404
```

Any HTTP code means the ingress answers again on its address (`404` is Traefik's answer for a host it has no route for).

### 4. Stop keepalived

On every node where keepalived was `enabled` or `active`. **The node that holds the address goes last.**

```bash
sudo systemctl disable --now keepalived
systemctl is-enabled keepalived; systemctl is-active keepalived
```

```
disabled
inactive
```

The service is off, now and at the next boots.

`/etc/keepalived/keepalived.conf` stays where it is. Nothing reads it while the service is off, and it is the way back.

On the node that holds the address, look at it right after:

```bash
ip -4 -o addr show | grep -F ' 192.0.2.10/'
```

```
2: ovs-bridge    inet 192.0.2.10/32 scope global ovs-bridge\       valid_lft forever preferred_lft forever
```

Only kube-vip's entry is left. If the line is missing, look again after a few seconds: kube-vip puts its entry back when it is gone (that happens when keepalived was installed with the subnet size 32, and took the one entry with it). If it is still not there after half a minute, restart kube-vip on this node; the kubelet starts it again, and the address comes back here or on another control plane:

```bash
sudo crictl ps -q --name kube-vip | xargs -r sudo crictl stop
```

### 5. The node's own settings, on every control plane

Every node has its own copy of the HA settings, in `/etc/k4all-config.yaml`. `k4all-upgrade` reads it when the API does not answer. The installer asks for these settings on the bootstrap node only: there the file still says `keepalived`, and on a control plane that joined it usually says `none`, with no address.

On **every control plane**, also where keepalived never ran, write the three settings as the ClusterConfig has them (the address and the interface you saw in [Before you start](#before-you-start)):

```bash
sudo yq -i '.spec.cluster.ha.type = "kubevip" | .spec.cluster.ha.apiControlEndpoint = "192.0.2.10" | .spec.cluster.ha.interface = "auto"' /etc/k4all-config.yaml
sudo yq '.spec.cluster.ha.type, .spec.cluster.ha.apiControlEndpoint, .spec.cluster.ha.interface' /etc/k4all-config.yaml
```

```
kubevip
192.0.2.10
auto
```

## Check

On a control plane:

```bash
kubectl get clusterconfig k4all-cluster-config -o jsonpath='{.spec.cluster.ha.type}{"\n"}'
kubectl -n kube-system get pods -o wide | grep kube-vip
kubectl -n kube-system get lease plndr-cp-lock
curl -k https://192.0.2.10:6443/readyz; echo
kubectl get nodes
```

- the type is `kubevip`;
- one `kube-vip-<node>` pod per control plane, `Running`;
- the lease names a control plane, and on that node `ip -4 -o addr show | grep -F ' 192.0.2.10/'` shows the address with `/32`; on the other nodes it shows nothing;
- `readyz` answers `ok` through the API address;
- every node is `Ready`.

On every control plane:

```bash
systemctl is-enabled keepalived; systemctl is-active keepalived
sudo k4all-upgrade kube-vip-manifest --write
```

```
disabled
inactive
[k4all-upgrade] kube-vip: /etc/kubernetes/manifests/kube-vip.yaml is up to date
```

On every node, workers too:

```bash
sudo yq '.spec.cluster.ha.type' /etc/k4all-config.yaml
```

No node may print `keepalived`. The control planes print `kubevip`: where one does not, do step 5 there. A worker usually prints `none`, and that is fine; if a worker prints `keepalived`, set the type there:

```bash
sudo yq -i '.spec.cluster.ha.type = "kubevip"' /etc/k4all-config.yaml
```

With a dedicated IP, also the two commands at the end of step 3.

Then make a new backup of every control plane (`sudo k4all-backup.sh`): a backup made before the move still has keepalived's settings.

From now on k4all keeps kube-vip itself. A control plane that joins gets it from `join_cluster.sh`, and every upgrade writes it again where it has to change.

## Going back

keepalived as it was, from the files the install wrote. Do the parts that apply to where you stopped, in this order. The address is held all the way: keepalived takes it before kube-vip lets go.

1. **keepalived on again**, on every node where it ran before:
   ```bash
   sudo systemctl enable --now keepalived
   systemctl is-active keepalived
   ```
   ```
   active
   ```
2. **The ClusterConfig**, on a control plane:
   ```bash
   kubectl patch clusterconfig k4all-cluster-config --type merge \
     -p '{"spec":{"cluster":{"ha":{"type":"keepalived"}}}}'
   ```
3. **Traefik's Service**, only with a dedicated IP and only if the Service has kube-vip's class (the first command prints it). MetalLB announces the address again once the operator has made the Service without the class:
   ```bash
   kubectl -n traefik get service -l k4all-ingress=traefik -o jsonpath='{.items[0].spec.loadBalancerClass}{"\n"}'
   kubectl -n traefik delete service -l k4all-ingress=traefik
   kubectl annotate releasemanifest k4all k4all.magesgate.com/force-resync=traefik
   kubectl -n traefik get service -l k4all-ingress=traefik -w
   ```
   Go on once `EXTERNAL-IP` shows the dedicated IP again.
4. **kube-vip off, and the node's settings back**, on every control plane:
   ```bash
   sudo rm -f /etc/kubernetes/manifests/kube-vip.yaml
   sudo cp -a /etc/k4all-config.yaml.keepalived /etc/k4all-config.yaml
   ```
   The kubelet stops the pod within a minute, and kube-vip takes its `/32` entry away.
5. **Look**, on every control plane:
   ```bash
   ip -4 -o addr show | grep -F ' 192.0.2.10/'
   ```
   One node shows the address, once, with the subnet size of the install; the others show nothing. A second entry on that node, with `/32`, or an entry on another node, is a leftover of kube-vip: remove it, with the interface its line names. If no node shows the address, restart keepalived where it runs:
   ```bash
   sudo ip addr del 192.0.2.10/32 dev ovs-bridge     # a leftover of kube-vip
   sudo systemctl restart keepalived                 # no node has the address
   ```
   Then `curl -k https://192.0.2.10:6443/readyz` answers `ok`, and `kubectl -n kube-system get pods | grep kube-vip` shows nothing.

## Then upgrade

No node finds keepalived any more: not in the ClusterConfig, not in its own `/etc/k4all-config.yaml`, not as a service that is on. An upgrade to v2.8.0 that waited because of keepalived goes on at its next try. For the rest, see [old-releases.md](old-releases.md) and [upgrades.md](upgrades.md).

Once you no longer need the way back, you can delete `/etc/keepalived/keepalived.conf` and `/etc/k4all-config.yaml.keepalived` on the nodes.
