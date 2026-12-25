# The main bridge has one place of configuration, the Network page

The main bridge is the OVS bridge on a node's main interface. Up to v2.7 two
parts of k4all could make one. `features.ovsBridge`, on by default at install,
had the operator write one nmstate policy per node, once: it never updated or
removed it, and turning the feature off changed nothing. The Network page's
machinery (NetworkBridge, v2.7.7) changes one node at a time, the bootstrap
node last, and can undo a change that nobody confirms. But it left the bridge
of a default install alone, as Adopted. So on a default cluster nobody could
change or remove the main bridge.

The Network page's machinery is to own the main bridge, and the Network page is
to be the only place to add, change or remove it. v2.8.0 (k4all-operator v0.8.0)
does not go that far: the main bridge the installation made is shown as Adopted
and cannot be changed or removed. The take-over is planned for a later operator
release. The design is in [#312](https://github.com/gpillon/k4all/issues/312).

- The bridge stays **on by default** at install.
- `features.ovsBridge.enabled` is the **start state only**: what the install
  begins with. The operator refuses an edit of it on a running cluster and
  points to the Network page. The switch in Settings goes.
- **Not in v2.8.0**, planned for a later operator release: the operator creates one
  NetworkBridge, `ovs-bridge`, once: at a fresh install, and on an existing
  cluster that has the bridge. There the machinery then becomes the owner of
  each node's bridge, one node at a time and by itself, in the **take-over**.
  The code that made the bridge from the feature is deleted in the same change.
- **Removing the bridge is refused while something uses it**: a cluster
  network, a NetworkAttachmentDefinition made by hand, a pod attached through
  one, or a VM, running or not. The refusal lists what uses it, and holds for
  every network bridge.
- A node that joins later gets what the cluster has: the bridge, or none if
  the admin removed it.

In the lab, on one node, a take-over by hand lost no traffic. Several nodes
with kube-vip are still to be proven, so the take-over does not ship in v2.8.0:
the old code stays, and the bridge of a default install stays Adopted. The edit
of the feature, and the removal of a bridge in use, are refused all the same.

## Considered options

- Make the switch in Settings work, next to the Network page. Rejected: two
  controls would move the same address, and only one of them goes node by
  node and can take a change back.
- Keep the old code next to the machinery after the take-over. Rejected: in
  the lab it built the bridge again three seconds after the machinery had
  removed it.
- A take-over that the admin must confirm in time, like a new bridge.
  Rejected: undoing a new bridge deletes it, so a take-over nobody confirmed
  would remove the bridge from the nodes.
- Create the NetworkBridge in an operator migration. Rejected: a migration
  counts as done even when its act failed, and this one must be tried until
  the object exists.

## Consequences

- After install, `features.ovsBridge.enabled` does not say whether the bridge
  is there. The NetworkBridge does.
- On a control plane the API address follows the bridge only with kube-vip and
  `ha.interface: auto`. An interface set by hand stays refused
  ([ADR-0017](0017-keepalived-is-removed-in-v2-8-0.md)).
- While the main bridge changes, a cluster patch waits as for any other bridge
  ([ADR-0016](0016-a-cluster-patch-is-a-pinned-manifest-the-sync-node-applies.md)).
