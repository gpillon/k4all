---
versions: ">=2.8.0 <2.8.5"
page: upgrade-stopped
section: "#fatal-error-creating-etcd-client"
action: notice
title: "With many volumes on a control plane, an upgrade from v2.7.6 or older can stop before the reboot"
---
This is only about an upgrade that changes the version of Kubernetes: from v2.7.6 or older to v2.7.7 or v2.7.8. No
upgrade from v2.7.7 or later does that: all releases from there to this one have Kubernetes 1.36.8.

`kubeadm` restarts etcd and waits two minutes for it. On a node whose pods use many PVCs, etcd can come back later. The
upgrade then stops, although etcd is healthy:

```text
HOLD: upgrade apply failed (rc 1, ...): ... fatal error creating etcd client: error syncing endpoints with etcd: context deadline exceeded
```

Nothing is lost, and the node runs its old release. After a ClusterUpgrade it is still cordoned:
[Back to normal work first](https://github.com/gpillon/k4all/blob/main/docs/old-releases.md#back-to-normal-work-first) has the steps, and after them
two commands that finish the upgrade. They were tried only from v2.7.6 to v2.7.8.
