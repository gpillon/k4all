---
versions: ">=2.8.0 <2.8.5"
page: networking
section: "Where Cilium is `Unmanaged`"
action: notice
title: "A Cilium of your own has to be new enough for the kernel of the node"
---
Every release from v2.2.4 on has Linux 7.3. A Cilium older than 1.18.14, 1.19.8 or 1.20.2 does not start there
([cilium#48016](https://github.com/cilium/cilium/issues/48016)): its log says `failed to probe helper`, and the node has no
network for its pods. This shows the version that runs:

```bash
kubectl -n kube-system get ds cilium -o jsonpath='{.spec.template.spec.containers[?(@.name=="cilium-agent")].image}{"\n"}'
```

Upgrade an older one before the update from v2.2.3 or older. The same repairs a node that has the new kernel already. On a
control plane, as root, for a Cilium 1.19; it restarts all agents:

```bash
export KUBECONFIG=/etc/kubernetes/admin.conf
helm -n kube-system upgrade cilium cilium --repo https://helm.cilium.io/ --version 1.19.8 --reset-then-reuse-values
```
