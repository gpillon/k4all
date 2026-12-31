---
versions: ">=2.8.0 <2.8.5"
page: upgrade-stopped
section: "#apiserver-reports--after-kubeadm-upgrade-apply"
action: notice
title: "With several control planes, an upgrade from v2.7.6 or older can stop at the first one"
---
This is about clusters with more than one control plane, and only about an upgrade that changes the version of
Kubernetes: from v2.7.6 or older to v2.7.7 or v2.7.8. No upgrade from v2.7.7 or later does that: all releases from there
to this one have Kubernetes 1.36.8.

After `kubeadm upgrade apply` the upgrade tool asks the API address of the cluster for its version. That address can
have moved to another control plane, which still has the old version. The upgrade then stops before the reboot, although
nothing is wrong on the node:

```text
HOLD: apiserver reports 1.36.7 after kubeadm upgrade apply v1.36.8
```

The other nodes are not touched. The upgrade goes on once the address is on the node that stopped. With kube-vip, this shows
which node has it:

```bash
kubectl -n kube-system get lease plndr-cp-lock -o jsonpath='{.spec.holderIdentity}{"\n"}'
```

When it is the node with the HOLD, go on, on that node. **This reboots the node:**

```bash
sudo k4all-upgrade clear-hold
sudo systemd-run --unit k4all-upgrade-run --collect /usr/local/bin/k4all-upgrade resume
```

When it is another node, the upgrade would stop again at the same place, and k4all has no command that moves the address:
[Back to normal work first](https://github.com/gpillon/k4all/blob/main/docs/old-releases.md#back-to-normal-work-first) has the
steps. With a load balancer of your own in front of the control planes each try can reach another one: go on as above, again.
