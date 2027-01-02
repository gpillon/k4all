# A cluster patch is a pinned manifest that the sync node applies

[ADR-0012](0012-patches-are-cluster-or-node-patches.md) made the cluster
patch a kind of release and left open how it reaches a cluster. It is a
release with a version, notes and a ReleaseManifest, and no OS image. The
upgrade graph lists it in `clusterPatches`, a list next to `releases`, with
its image release, the URL of its manifest and the manifest's sha256. One
node, the sync node, downloads the manifest, checks it against the sha256,
and runs the manifest sync with it, operator first
([ADR-0005](0005-the-host-syncs-the-release-manifest-operator-first.md)). No
node is cordoned, drained or rebooted. The mechanism ships in v2.8.0, which
is also the oldest image release a cluster patch can have. The full design is
in [#300](https://github.com/gpillon/k4all/issues/300).

- **Two releases.** A node's committed release stays the release of its
  image. The cluster has its own: the release whose manifest it last synced,
  `spec.osImage.imageTag` of its ReleaseManifest.
- **The image release** of a cluster patch is the newest node release before
  it that is not blocked. The cluster patch is reached wherever that release
  is, and can always be skipped: no `minFrom` names it.
- **The sync node is one rule**, read from the Node list and nothing else. The
  candidates are the Nodes annotated `node-type: bootstrap`; when there is
  none, all control planes. The sync node is the first Ready candidate by
  name. With none Ready the sync waits. A bootstrap Node that exists and is
  not Ready is not passed by: the admin deletes the Node of a machine that is
  lost, and then a control plane syncs. So the loss of the node that created
  the cluster does not stop cluster patches for good. The rule is specified in
  [#313](https://github.com/gpillon/k4all/issues/313).
- **The operator only asks.** In managed mode it alone chooses the sync node,
  and writes the request on that Node, with the annotations of
  [ADR-0006](0006-operator-and-nodes-talk-through-node-annotations.md). The
  tool there takes the request on any node that has the admin kubeconfig. In
  auto and manual mode the tool applies the same rule itself.
- **A precondition is a wait, never a HOLD.** The sync starts when every node
  runs the image release and is Ready, the cluster is healthy, and no upgrade,
  node-settings rollout, change of a bridge or a cluster network, or CNI
  switch ([#311](https://github.com/gpillon/k4all/issues/311)) is in work.
  Until then nothing has changed, and the tool tries again by itself. A
  manifest that cannot be fetched or does not match its sha256 is the same wait. Only a
  failure after the sync has begun to apply the manifest is a HOLD.
- **A held sync is superseded.** A newer cluster patch of the same image
  release, or a hop to a newer node release, starts in spite of the HOLD: it
  carries the held one's pins. Otherwise one bad cluster patch would need a
  person on every cluster.
- **No rollback.** No image changed, and operator migrations only go forward.
  A bad cluster patch is blocked, and the next one fixes it. No sync applies
  a manifest older than the cluster's release.

A change of a bridge or a cluster network is in work while it is applied,
while it waits for its confirmation or is taken back, and while it is pending
with a node already changed. One that is pending only because the nodes are
busy is not: it waits for the upgrade, and each would wait for the other. Hops
follow the same rule.

## Rules for the releases that come after

The numbers are those of #300 and of the release automation (#230).

- **R-3.** The tool, the operator and the addon ignore the fields of an entry
  that they do not know, so an entry can get a new field without a new minor.
- **R-9.** A blocked cluster patch is skipped, and the next one that is not
  blocked takes its place. A cluster that already runs it stays on it until
  then.
- **R-10.** The graph does not say whether a cluster patch is promoted or
  still being tried. If it is in the graph a reader fetched, it is offered.
- **R-11.** A cluster patch ships the whole manifest of `main`. So none is cut
  while a manifest change that needs a node patch or a minor waits there.

## Considered options

- An entry in `releases`. Rejected. Run offline, the published tools planned
  a hop to it, with a drain and in some cases a HOLD. With a new `kind` they
  refused the whole graph, and without the image's versions they fell back to
  their own image's graph without a word. A blocked entry worked, but gave
  `blocked` a second meaning. All of them ignore a separate list.
- The operator applies the cluster patch itself. Rejected for the reasons of
  ADR-0005.
- The manifest inside the graph, or as an OCI artifact. Rejected: the first
  makes every reader download every manifest at each pass, the second needs
  more tools on the node. The sha256 in the graph binds a plain file as well.
- A Lease, or a field of the ClusterConfig, that names the sync node. Rejected:
  it would make a node special again, and could disagree with the published
  tools, which follow the `node-type` annotation.
- Sync as soon as the sync node runs the image release. Rejected: the new
  components would run on a mix of images that nobody tests.
- A manifest filtered of the changes that need a new image. Rejected: there
  would be two versions of one release's manifest, and the one that ships
  would not be the one `main` tests.
- Ship the mechanism in a 2.7 patch. Rejected: it changes the work before the
  reboot and gives node annotations a new use, which ADR-0012 leaves to a
  minor.

## Consequences

- One node that is off or behind holds cluster patches for the whole cluster.
  `k4all-upgrade status` and the ClusterUpgrade name it.
- kube-vip's pin cannot move in a cluster patch: the host writes kube-vip from
  its own image's manifest ([ADR-0007](0007-kube-vip-belongs-to-the-host.md)).
- A pull request that changes the host and the manifest together stops
  cluster patches until the next node patch. It is split where it can be.
- A cluster patch has no ISO. A fresh install lands on the release of its ISO
  and takes the newest cluster patch like any upgrade.
- A node that reads only its image's graph never syncs a cluster patch: the
  URL and the sha256 are only in the published graph. A cluster without
  internet needs its own copy of the graph and of the manifest.
- The graph is not signed, for cluster patches as for images.

## Amendment, 2026-12-29: two consequences that stay

- One node that is behind still holds a cluster patch for the whole cluster. It is
  the careful choice: the components do not change while the nodes are on
  different releases.
- A new installation still starts at the release of its ISO. It takes the newest
  cluster patch later, like any upgrade, and not at its first boot.

## Amendment, 2026-12-31: the operator applies it

The operator applies a cluster patch itself and asks no sync node, and one
setting of the cluster says whether it starts without a person
([ADR-0029](0029-the-operator-applies-a-release-and-one-setting-says-when.md)).
The sync node stays the rule of the tool, for `run` and for clusters with an
older operator. The graph, the image release, the waits and the rules for
releases stay.
