## K4All @@VERSION@@

A cluster patch: it changes the components of the cluster, not the OS image
of the nodes. No node is drained or rebooted. The nodes stay on
[@@IMAGE_RELEASE@@](https://github.com/@@REPOSITORY@@/releases/tag/@@IMAGE_RELEASE@@).

### Update existing systems

A cluster whose nodes all run @@IMAGE_RELEASE@@ takes it as it takes any
patch: from the Upgrades page of the console, on command on the sync node
(the bootstrap node, or a control plane when the cluster has no bootstrap
node), or with `mode: auto` by itself in the Saturday 02:30 window (before
v2.8.6 that is the default):
```bash
sudo k4all-upgrade plan
sudo k4all-upgrade run
```

A cluster on an older release first upgrades its nodes to @@IMAGE_RELEASE@@.

Nodes on v2.0 – v2.2.3 first move to the v2.2.4 bridge, one node
at a time, control planes first:
```bash
curl -fsSL https://github.com/@@REPOSITORY@@/releases/download/@@VERSION@@/k4all-bridge.sh | sudo bash -s -- --now
```

### New installs

This release has no ISO and no OS image. Install from the ISOs of
[@@IMAGE_RELEASE@@](https://github.com/@@REPOSITORY@@/releases/tag/@@IMAGE_RELEASE@@):
the new cluster then takes this cluster patch like any upgrade.
