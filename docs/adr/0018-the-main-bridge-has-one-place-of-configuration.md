# The main bridge has one place of configuration, the Network page

The main bridge is the OVS bridge on a node's main interface. Up to v2.7 two
parts of k4all could make one. `features.ovsBridge`, on by default at install,
had the operator write one nmstate policy per node, once: it never updated or
removed it, and turning the feature off changed nothing. The Network page's
machinery (NetworkBridge, v2.7.7) changes one node at a time, the bootstrap
node last, and can undo a change that nobody confirms. But it left the bridge
of a default install alone, as Adopted. So on a default cluster nobody could
change or remove the main bridge.

From v2.8.0 the Network page's machinery owns the main bridge, and the Network
page is the only place to add, change or remove it.

- The bridge stays **on by default** at install.
- `features.ovsBridge.enabled` is the **start state only**: what the install
  begins with. The operator refuses an edit of it on a running cluster and
  points to the Network page. The switch in Settings goes.
- On existing clusters the machinery becomes the owner of the bridge once, in
  the **take-over**. Then the code that made the bridge from the feature is
  deleted.
- **Removing the bridge is refused while something uses it**: a cluster
  network, a NetworkAttachmentDefinition, also one made by hand, or a VM. The
  refusal lists what uses it.

This record is the decision. How the take-over runs, what a node that joins
later gets, and how the refusal finds its users are specified separately. In
the lab, on one node, a take-over by hand lost no traffic. Several nodes,
kube-vip and static addresses are still to be proven. If they are not when
v2.8.0 is ready, the take-over does not ship in it, and the edit is refused
all the same.

## Considered options

- Make the switch in Settings work, next to the Network page. Rejected: two
  controls would move the same address, and only one of them goes node by
  node and can take a change back.
- Leave the bridge of existing clusters Adopted, and own only new ones.
  Rejected: the default install is the common case, and the old code would
  have to stay for it.

## Consequences

- After install, `features.ovsBridge.enabled` does not say whether the bridge
  is there. The NetworkBridge does.
- On a control plane the API address follows the bridge only with kube-vip and
  `ha.interface: auto`. An interface set by hand stays refused
  ([ADR-0017](0017-keepalived-is-removed-in-v2-8-0.md)).
- While the main bridge changes, a cluster patch waits as for any other bridge
  ([ADR-0016](0016-a-cluster-patch-is-a-pinned-manifest-the-sync-node-applies.md)).
