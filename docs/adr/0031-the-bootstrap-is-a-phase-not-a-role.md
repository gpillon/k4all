# The bootstrap is a phase, not a role

One node runs `kubeadm init` and creates the cluster. After that it is a
control plane like the others: kubeadm and etcd know no difference. In k4all
the difference stayed. The node with `node-type: bootstrap` had to go first in
every hop, and no other one ran `kubeadm upgrade apply`. When that machine was
lost, no upgrade of Kubernetes could start before a person had written its type
onto another node.

So, from v2.9.0 on:

- **The order of an upgrade does not read the node type.** The control planes
  go before the workers, and any of them can be the first.
- **The state of the cluster says who does the first step.** The control plane
  that finds the cluster on an older Kubernetes than its hop brings runs
  `kubeadm upgrade apply`, and is the one that edits `kubeadm-config` before it.
  Every control plane after it finds the cluster there and runs `kubeadm
  upgrade node`.
- **One control plane at a time is in a hop. It has the turn**: the annotation
  `k4all.magesgate.com/upgrade-turn` on its own Node, with the release of its
  hop. It takes it as the last act of its PREFLIGHT, and it goes with the hop's
  end.
- **`node-type: bootstrap` stays a fact about the installation.** The value and
  its meaning do not change. Published tools read it, and so do the rules that
  need one fixed control plane and no order: the sync node of a cluster patch
  ([ADR-0016](0016-a-cluster-patch-is-a-pinned-manifest-the-sync-node-applies.md))
  and the ingress IP.

## The turn

- **The nodes settle it, not the operator.** A node that wants the turn looks
  whether another one has it, writes its own annotation, and looks again. Of two
  nodes that ask in the same moment, both have written before either looks for
  the second time, so at least one sees the other and steps back. The first by
  name waits some seconds for that. It holds for a ClusterUpgrade, for `run` by
  hand, for the timer, and for an operator that is cut off. A node that cannot
  reach the API gets no turn.
- **It covers the whole hop**, from the PREFLIGHT to the COMMIT, also a hop that
  keeps Kubernetes: two control planes that reboot together stop etcd.
- **A hop that stops keeps it, once something changed.** After a HOLD in the
  middle of kubeadm, or when the node went back to the image before, the other
  control planes wait, and say for whom. A person goes on with the hop, gives it
  up, or deletes the Node of a machine that is lost. Each of the three ends the
  turn. A HOLD before anything changed gives the turn back at once, and the hop
  asks for it again when it goes on.
- **The control planes stay at most one hop apart.** None starts a hop while
  another one reports a release older than its own.

## Half a first step

kubeadm writes the new version into `kubeadm-config` before its last steps, the
DNS and kube-proxy. So the version there does not say that the first step is
over. After `kubeadm upgrade apply` ended well, the node writes
`k4all.magesgate.com/kubeadm-applied: <version>` on that ConfigMap. A control
plane that finds the new version without it, or with kube-proxy on the old one,
runs `kubeadm upgrade apply` itself. That is safe when it was not needed: the
command does on this node all that `kubeadm upgrade node` does.

## Considered options

- Go on with one special node and move the role by itself when it is lost.
  Rejected: somebody has to decide that a node is lost and not only off, and two
  nodes with the role are worse than none.
- A Lease, or a field of the ClusterConfig, that names the first node. Rejected,
  as for the sync node: it outlives the work that it is for, and it makes a node
  special again. The turn belongs to a hop and is gone with it, or with the Node.
- A Lease that runs out by itself. Rejected: the time after which it is safe to
  start is not known. A `kubeadm` that waits for etcd can take hours, and a node
  that stopped halfway is a reason to look, not to go on.
- The first control plane by name. Rejected: one that is off, or on HOLD before
  it changed anything, would hold all others. The names decide only between two
  that ask at once.
- The operator alone keeps the order. Rejected: hops also run by hand and by the
  timer, and a second operator can start while the first one is cut off.
- `kubeadm upgrade apply` on every control plane. It works, and is what happens
  in doubt. As the rule it would write the settings of the cluster again on
  every node, and edit them in the hooks each time.

## Consequences

- An upgrade of Kubernetes needs no node that created the cluster. A cluster that
  lost it needs its Node deleted, and nothing else.
- The PREFLIGHT, which says who may start, is the one of the release that a node
  leaves ([ADR-0004](0004-one-upgrade-tool-in-every-release.md)). So the hop
  **into** v2.9.0, which brings a new Kubernetes minor, still needs the bootstrap
  node. The operator keeps it first as long as a control plane runs an older
  release.
- A control plane that is off, or that stopped in its hop, holds the hops of all
  others until a person decides. That is wanted: with three control planes, the
  second one that breaks takes etcd with it.
- A tool of a release before v2.9.0 sees no turn. In a cluster with both, the
  control planes with the older release go first, one at a time, as that tool and
  the operator order them.
- A single control plane takes its turn as well, and nobody is there to see it.
