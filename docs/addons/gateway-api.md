# Gateway API

The Gateway API is the newer way of Kubernetes to bring traffic from outside to a Service, next to Ingress. k4all installs
its kinds (Gateway, HTTPRoute and the others of the standard channel) on every cluster.

The kinds alone do nothing. On k4all [Cilium](cilium.md) serves them, when it is the network of the cluster and
`networking.cni.cilium.gatewayAPI` is `true`. [Traefik](traefik.md) serves Ingresses here, and not the Gateway API. With
Calico, install a controller of your own if you want to use it.

Its own documentation: [gateway-api.sigs.k8s.io](https://gateway-api.sigs.k8s.io/).
