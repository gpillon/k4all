# The operator and the nodes coordinate upgrades through Node annotations

In a ClusterUpgrade the operator plans the path and takes one node at a
time: the bootstrap node, then the other control planes, then the workers.
It cordons and drains the node through the eviction API, then asks for one
hop by writing `k4all.magesgate.com/upgrade-target` on that Node. On the
node, the `k4all-upgrade` agent runs the hop and reports through
annotations on its own Node (`release`, `node-type`, `upgrade-phase`,
`upgrade-message`, `upgrade-reason`, `upgrade-done`). The operator drains,
because a worker has only `kubelet.conf`, which may not evict pods. The
node runs the hop, because only the host can switch the image, run kubeadm
and reboot. Annotations on the node's own Node need no credentials beyond
the ones every node already has.

## Requests for a cluster patch

Amended on 2026-12-24. The operator asks for a cluster patch with the same
annotations, and there is no new one
([ADR-0016](0016-a-cluster-patch-is-a-pinned-manifest-the-sync-node-applies.md)). On the
sync node, `upgrade-target` and `upgrade-done` may name a cluster patch, and
`upgrade-phase` may report its sync. The operator alone chooses that node. The
agent does not check the choice: it takes the request on any node that has the
admin kubeconfig, and answers `TargetRejected` on one that has not. So a
better choice later needs no change on the host. `release` never
names one: it stays the release of the node's image. The operator neither
cordons nor drains the node for it. It asks only a node whose image release is
v2.8.0 or later. An older tool would refuse the request with `TargetRejected`,
and change nothing.

## The image before the drain

Amended on 2026-12-30. A node that is drained first and downloads its image
after that is away for the download too: up to 451 s in the lab, long enough
for Rook to replace a mon. So the operator first writes `upgrade-download:
<release>`, the node downloads that image and answers in
`upgrade-download-state`, and only then comes the cordon. `upgrade-target`
keeps its meaning: the node is drained, run the hop.

- The download is no phase of a hop. No state, no `upgrade-phase` and no
  pause gate come with it, so an old operator, an old tool and a person who
  runs the hop by hand meet nothing new: the hop finds the image staged, or
  downloads it.
- The operator asks only a node whose image release is v2.8.6 or later, and
  goes on without the image after 5 minutes without an answer. So a tool that
  does not know the request cannot hold an upgrade.
- One node at a time, and none while another is in its hop: a download loads
  the disk that etcd is on.

## The turn of the control planes

From v2.9.0 on. The nodes also talk to each other: a control plane that is in a
hop says so in `upgrade-turn`, and no other one starts
([ADR-0031](0031-the-bootstrap-is-a-phase-not-a-role.md)). The operator writes
nothing there. It reads it, and drains no node while another one has the turn
for a hop that it did not ask for. The bootstrap node is the first in its order
only while a control plane runs a release before v2.9.0.

## Considered options

- `NodeConfig.spec.upgrade.desired` and `NodeConfig.status.upgrade`, with a
  ServiceAccount token per worker, limited by `resourceNames`, that the
  operator would hand out. Dropped for the annotations, which need no token.

## Consequences

- A hop request names one legal hop: the release the node's own planner
  would visit next. Anything else (older, skips a minor or a stream's latest
  patch, blocked, not in the graph) is a HOLD with
  `upgrade-reason: TargetRejected`, and nothing starts. The operator's
  planner follows the same rules.
- The node runs an operator-driven hop in any upgrade mode, outside the
  maintenance window and also for a minor. It neither drains nor uncordons
  itself, and does not scale the operator down.
- Pause gate: from STAGE until COMMIT, and in a HOLD after the reboot, the
  node carries `upgrade-in-progress`, and while any node does, the operator
  reconciles no component. Operators older than the gate, on clusters
  before v2.4.0's sync, are scaled to zero instead by the node's tool,
  during hops that change Kubernetes.
- The agent never interrupts a hop in progress.
- The annotation names are constants on both sides: `k4all-upgrade` and the
  operator's `api/v1alpha1`. Every published tool keeps speaking the
  protocol it shipped with
  ([ADR-0004](0004-one-upgrade-tool-in-every-release.md)), so a change has to
  stay compatible with all of them.
