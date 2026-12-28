# kube-vip

With several control planes, kube-vip holds the one address of the cluster's API. When the control plane that has the
address goes away, another one takes it over.

It is there only on a cluster that was installed for it: high availability with kube-vip in the installer, or `--ha=kubevip`
in a kickstart (`cluster.ha.type: kubevip` in the ClusterConfig). The address goes into the certificates of the cluster at
the installation, so it does not change later.

kube-vip runs as a static pod on each control plane. k4all writes its file on the node, so do not change it by hand. It
also announces the address of [Traefik](traefik.md) on such a cluster.

```bash
kubectl -n kube-system get pods -o wide | grep kube-vip
```

[Networking](../networking.md#the-api-servers-endpoint) says how the address of the API is chosen. Its own documentation:
[kube-vip.io/docs](https://kube-vip.io/docs/).
