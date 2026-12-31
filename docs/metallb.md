# Load balancer addresses with MetalLB

A Service of the type `LoadBalancer` gets an address of its own in your network. In a cloud the provider gives it. In
k4all MetalLB does, from addresses that you name.

## Is MetalLB there

- With Calico: always.
- With Cilium: only while the ingress has a dedicated address. Else Cilium can do the same work itself: see
  [With Cilium](#with-cilium).

> **With Cilium, up to v2.8.1: when you clear the dedicated address of the ingress, k4all removes MetalLB, and your own
> pools with it.** Your Services lose their addresses. Keep the files of your pools. From v2.8.2 MetalLB stays while you
> have pools of your own, its message starts with `uninstall refused:`, and the ReleaseManifest is not Ready meanwhile.

```bash
kubectl -n metallb-system get pods
```

There is one `controller`, and one `speaker` on each node.

## Give it addresses

MetalLB needs two objects: the addresses, and the order to announce them. Take addresses of the nodes' network that
nobody else uses, outside the range of your DHCP server.

```yaml
apiVersion: metallb.io/v1beta1
kind: IPAddressPool
metadata:
  name: my-pool
  namespace: metallb-system
spec:
  addresses:
    - 192.0.2.40-192.0.2.59
---
apiVersion: metallb.io/v1beta1
kind: L2Advertisement
metadata:
  name: my-pool
  namespace: metallb-system
spec:
  ipAddressPools:
    - my-pool
```

**Without the L2Advertisement a Service gets its address, and nothing in the network answers on it.** The one that k4all
makes is for the ingress only.

Each Service of the type `LoadBalancer` now takes the next free address:

```yaml
apiVersion: v1
kind: Service
metadata:
  name: web
spec:
  type: LoadBalancer
  selector:
    app: web
  ports:
    - port: 80
```

```bash
kubectl get service web
```

`EXTERNAL-IP` shows the address, and it answers from another machine of the network.

## The address of the ingress

The ingress can have an address of its own, `spec.ingress.traefik.dedicatedIP`, in Headlamp under **k4all > Settings**.
k4all makes the pool `k4all-ingress-pool` for it. That pool gives nothing to other Services: use one of your own for
them, as above, and do not put the address of the ingress into it.

**On a cluster with kube-vip**, kube-vip announces the address of the ingress, not MetalLB. The Service of the ingress
has the class `kube-vip.io/kube-vip-class`. Services without a class stay with MetalLB. See [kube-vip.md](kube-vip.md).

## With Cilium

While k4all runs MetalLB, a Service without a class is MetalLB's. For an address from Cilium give the Service the class
`io.cilium/l2-announcer`, set `spec.networking.cni.cilium.l2announcements: true`, and make a CiliumLoadBalancerIPPool and
a CiliumL2AnnouncementPolicy, as in
[Cilium's guide](https://docs.cilium.io/en/stable/network/l2-announcements/). k4all makes neither of the two. After the
change of the setting the agents of Cilium have to restart: the message of the component `cilium` in Headlamp has the
command.

The class of a Service cannot change later. Delete the Service and make it again.

## When an address does not answer

| What you see | Why, and what to do |
|---|---|
| `EXTERNAL-IP` stays `<pending>` | No pool has a free address: `kubectl -n metallb-system get ipaddresspools`. Or the Service has a class, and MetalLB leaves it alone |
| The address answers on the node, and not from the network | There is no L2Advertisement for the pool. Or the node is a control plane and may not announce: see [LoadBalancer addresses from the control plane](networking.md#loadbalancer-addresses-from-the-control-plane) |
| It answers from some machines, and not through the router | The router only trusts addresses that it gave itself. Give it a static ARP entry for the address |
