---
versions: ">=2.8.0"
page: upgrade-stopped
section: "#apiserver-reports--after-kubeadm-upgrade-apply"
action: notice
title: "With several control planes, an upgrade to a new Kubernetes version can stop at the first one"
---
This is about clusters with kube-vip and more than one control plane, and only about an upgrade that
changes the version of Kubernetes. No upgrade from v2.7.7 or later to v2.8.0, v2.8.1 or v2.8.2 does
that: all of them have Kubernetes 1.36.8.

After `kubeadm upgrade apply` the upgrade tool asks the API address of the cluster for its version.
kube-vip can have moved that address to another control plane, which still has the old version. The
upgrade then stops before the reboot, although nothing is wrong on the node:

```text
HOLD: apiserver reports 1.36.7 after kubeadm upgrade apply v1.36.8
```

The other nodes are not touched. The upgrade goes on once the address is on the node that stopped.
This shows whether it is there:

```bash
ip -brief address | grep -F '<the API address>'
```

When it is, run this on the same node. While it is not, the upgrade would stop again at the same place:

```bash
sudo k4all-upgrade clear-hold && sudo k4all-upgrade resume
```

The state of the repair is in [#535](https://github.com/gpillon/k4all/issues/535).
