## K4All @@VERSION@@

A prerelease: the rehearsal of a cluster patch. It changes the components of
the cluster, not the OS image of the nodes. No node is drained or rebooted.
The nodes stay on @@IMAGE_RELEASE@@.

### Try it on a test cluster

No cluster takes a prerelease by itself: not in its window, and not with
`k4all-upgrade run`. A test cluster whose nodes all run @@IMAGE_RELEASE@@
takes it when it reads the graph of this release and is asked for it by name.

1. Set the URL of this release's graph in both places, `graphUrl` in
   `/etc/k4all-upgrade.yaml` on every node and `spec.graphUrl` of the
   ClusterUpgrade:
   ```
   https://github.com/@@REPOSITORY@@/releases/download/@@VERSION@@/upgrade-graph.json
   ```
2. On the sync node (the bootstrap node, or a control plane when the cluster
   has no bootstrap node), name the release:
   ```bash
   sudo k4all-upgrade plan --to @@VERSION@@
   sudo k4all-upgrade run --to @@VERSION@@
   ```

A cluster that runs it gets the release it rehearses like any other cluster
patch.

### New installs

This release has no ISO and no OS image, and it is not for new clusters.
