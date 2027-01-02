# The operator applies a release, and one setting of the cluster says when

The k4all-operator takes a cluster to a cluster patch by itself: it downloads
the manifest, changes its own version first, and the new operator applies the
rest. One setting, the **upgrade level**, says what starts without a person, for
the components and for the nodes. For cluster patches this replaces the host of
[ADR-0005](0005-the-host-syncs-the-release-manifest-operator-first.md) and the
sync node of
[ADR-0016](0016-a-cluster-patch-is-a-pinned-manifest-the-sync-node-applies.md).
Their reasons ask for no host: an operator does update itself when its entry
changes, and that an older one drops unknown fields asks only for the order,
which stays ([k4all-operator#309](https://github.com/gpillon/k4all-operator/issues/309)).

## Two steps, read from the cluster

- **The cluster says which step it is:** the version of the operator that leads,
  its entry in the ReleaseManifest, and the cluster's release. So a restart goes
  on from any point. `ClusterUpgrade.status` notes the step and the sha256, the
  status of the ReleaseManifest the operator's old entry.
- **Each step downloads the manifest and checks it.** The second takes only the
  sha256 that the first noted. If the release is blocked in between, the next one
  brings the rest.
- **The tool and the operator are one writer.** Step one is a JSON patch of the
  one entry, as in ADR-0005. Step two is a forced server-side apply of the whole
  merged manifest, with the tool's field manager `k4all-upgrade` and the
  `resourceVersion` of the copy it merged. Before its first apply the operator
  gives that manager the fields of a client-side apply, as `kubectl` does. So a
  field that a release drops goes away, whoever wrote it.

## Ready, the way back, and three tries

- **A new operator is Ready when it could lead:** the CRDs are those of its
  version, it has read all objects of its own kinds, and the API server confirms
  its rights, the lease included. Only then does it ask for the lease, and it
  writes nothing before it has it. Once Ready, it stays so.
- **The deadline is the Deployment's**, 10 minutes, whatever restarts. Then the
  old operator, which still leads, puts back its entry and the pod template of
  its own ReplicaSet.
- **Three tries, then a person**, whoever started the update. The next one comes
  15 minutes after the way back, which ends when the Deployment is complete on the
  old version. So each try has the whole deadline. It checks what a start checks,
  except the window: a release that is blocked meanwhile gets no other try.
- **Between two tries the ClusterUpgrade is Progressing**, says why the last one
  failed and when the next one starts, and can be paused or stopped. After the
  third it is Failed, with the reason of each try if they differ. Only a person
  starts that release again, with Retry or a new request.
- **The count is in the status of the ReleaseManifest**, next to the old entry,
  where the release controller is the only writer. It is for one entry of the
  operator, by its sha256: that is known before the rest of the manifest is there,
  and also when a tool wrote the entry. It is written before a try changes
  anything, and the reason before the way back, so a restart goes on with the same
  try or the same pause. Another entry and a person start at zero. So does a
  status that is lost, which costs only time.
- **The newer CRDs and rights stay.** The new operator never led, so it wrote no
  new field. The old one can drop one that a person has set meanwhile, where it
  writes a whole object: accepted. But a CRD has to accept what the operator
  before it writes, and a test holds that: new fields are optional, no rule gets
  narrower, no API version goes or becomes the stored one at once.
- **Once it has led there is no way back:** migrations only go forward.

## The upgrade level

`spec.upgrades` of the ClusterConfig gets `level` and `window`.

| Level | On the page | Cluster patch | Node patch | New minor |
|---|---|---|---|---|
| `manual` | Manual | a person | a person | a person |
| `components` | Components | by itself | a person | a person |
| `patches` | Components and nodes | by itself | by itself | a person |
| `all` | Everything, new minor versions too | by itself | by itself | by itself |

- **The operator starts an update as a person does**, with `targetRelease` of the
  ClusterUpgrade: the same checks, order and drains, and a stop at the first
  failure. Only a held target gives way to a newer one.
- **A minor has two guards at `all`.** It starts only when the readiness report
  finds nothing that blocks, else it waits for a person. The report looks only at
  drains and reboots. So the page warns whoever chooses the level: a minor can
  change what applications use, and nobody reads its notes first.
- **The window says when an update starts, not when it ends:** it goes on to the
  last node. It names its time zone; without one it is UTC.
- **Git wins.** A person keeps the ClusterConfig in Git, and after the first
  start the operator never writes the level. With the ClusterUpgrade in Git too,
  the level has to be `manual`, or both write the target.
- **A new cluster is `manual`:** the installer writes it, and no level counts as
  the same. No node reboots before somebody chose that. Security updates wait too,
  so the console gets a notice of a new release, a stronger one when it repairs a
  security fault ([#656](https://github.com/gpillon/k4all/issues/656)). Without it
  only k4all's Overview and Upgrades pages show a release, and a security repair
  looks like any other.

## Nodes with a timer of their own

A published tool follows the operator in every mode, but its timer in mode `auto`
knows no level. Its sync waits while a Node shows a hop or a request, but its hop
does not look at the hops of other nodes.

So the operator writes `mode: managed` into `/etc/k4all-upgrade.yaml` of every
node, and keeps the rest of the file, with the pod that it uses for the node's
firewall: no new image is needed. It looks when a node joins, when it starts
itself and before each update, and no update starts before every node has it. The
gap is the time from a join, or a change by hand, to the next look. A node without
the file starts nothing in it when its image has `manual` as the default, which
comes with #656. With no operator, or an Unmanaged one, the file decides.

**The first start on an existing cluster** reads those files, and only what
somebody wrote is a choice. `mode: auto` in every node's file makes it `patches`,
or `all` when every file has `autoAllow: minor` too, with the nodes' window and
`graphUrl`. All else is `manual`: a node without the file, whatever its tool's
default is, one on `manual` or `managed`, and windows, time zones or graphs that
differ. The level is written once, when every node has answered. As a numbered
migration it would hold all components while a node is off.

## What stays on the node

- The OS image with `kubeadm`, reboot and rollback, the manifest sync of a hop,
  and kube-vip ([ADR-0007](0007-kube-vip-belongs-to-the-host.md)): the operator
  refuses a cluster patch that moves its pin.
- **The repair when no operator works** is `kubectl apply` of the operator's
  `install.yaml`, in the pinned version or a newer one. `k4all-upgrade
  sync-manifest` cannot do it: it only writes the ReleaseManifest, for an
  operator to apply, and refuses one older than the cluster's release.
- Without internet, or with an own graph, all is as today: `spec.graphUrl` of the
  ClusterUpgrade, and the manifest from the address in that graph. The operator's
  pod has to trust the certificate of that server.

## What later phases need

- From v2.9.0 the graph has `manifest` and `manifestSha256` for node releases
  too, for an operator that applies them after the hops. Readers ignore them.
- The two steps ask no node for anything. "Every node runs the image release"
  counts k4all nodes only, so it holds where all nodes are external
  ([k4all-operator#308](https://github.com/gpillon/k4all-operator/issues/308)).

## Considered options

All dropped:

- The step only in the status, or the manifest in a ConfigMap: a status can be
  lost, and nothing binds the copy to the graph.
- A field manager of the operator's own: a field that one writer set and a later
  release drops would stay.
- Ready with the lease, or after a first reconcile: neither can happen while the
  old operator lives.
- The old CRDs back too: that deletes fields.
- The level in the ClusterUpgrade, which is a request, or in a new object.
- A mark on the Node that stops the timer: published tools obey none that does
  not also stop the operator.
- A stop when the window ends: the nodes would stay on two releases for a week.
- One try: a registry that is down for minutes would need a person. New tries in
  every window: a release that cannot start here would fail each week, unseen.
- A switch of its own for minors: two settings for one question.

## Consequences

- The release that brings this still comes with the tool. The next one is the
  first that an operator applies.
- The rest of ADR-0016 stays, its waits and rules too. A tool can still sync a
  cluster patch with `run`.
- When a sync changes Cilium's settings, the operator restarts the agents, one
  node at a time. The tool does it on its own node.
- With `patches` and `all`, workers are drained and rebooted without a person.
- No cluster updates itself by an old default any more. The release notes of
  v2.9.0 say so to the person who starts it.
- Three tries take about an hour. Changes of the nodes' network and settings wait
  for their end, as in every update. A tool that syncs waits on while the operator
  tries, and half an hour after the last failure it goes to HOLD. An older tool is
  in HOLD after 45 minutes, before the third try, and stays there when that works.
- An operator that fails after it led has no old one next to it: a person makes
  the repair.
