# MetalLB

MetalLB gives a Service of the type `LoadBalancer` an address of your local network, and announces it there. k4all uses it
for the address of [Traefik](traefik.md), when that has one of its own.

It is always there with Calico. With Cilium it is there only when the ingress has a dedicated IP: read
[Is MetalLB there](../metallb.md#is-metallb-there) before you clear that IP. For your own Services,
make a pool with free addresses of your network:

```yaml
apiVersion: metallb.io/v1beta1
kind: IPAddressPool
metadata:
  name: my-pool
  namespace: metallb-system
spec:
  addresses: ["192.0.2.50-192.0.2.60"]
---
apiVersion: metallb.io/v1beta1
kind: L2Advertisement
metadata:
  name: my-pool
  namespace: metallb-system
spec:
  ipAddressPools: ["my-pool"]
```

The pool `k4all-ingress-pool` belongs to k4all: leave it as it is.

On a cluster of control planes only, whether they announce addresses is a setting: see
[LoadBalancer addresses from the control plane](../networking.md#loadbalancer-addresses-from-the-control-plane). Its own
documentation: [metallb.io](https://metallb.io/).
