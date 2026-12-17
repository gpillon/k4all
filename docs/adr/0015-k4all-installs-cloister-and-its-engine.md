# k4all installs Cloister and its engine; Cloister owns the hosted clusters

With `features.cloister`, k4all installs Cloister, which runs Kubernetes
clusters inside this one, and what Cloister stands on: Cluster API's core,
its kubeadm bootstrap provider, and Kamaji. They come from two files of
Cloister's GitHub Release, and are two components of one feature gate:
`cloister-engine`, then `cloister`.

k4all owns those objects and their versions. Cloister owns everything of a
hosted cluster (the HostedCluster and its node pools, the Cluster API and
Kamaji objects it makes for them, the namespaces they live in) and its own
settings (the CloisterConfig, node providers, physical machines). The
ClusterConfig has one field for all of it: `enabled`.

k4all never deletes a hosted cluster. Nothing scales, repairs or deletes one
without Cloister and the engine, so the operator refuses to uninstall either
while a HostedCluster, a Cluster of Cluster API or a TenantControlPlane of
Kamaji exists. When they go, their CRDs stay.

## Considered options

- Cluster API and Kamaji as components of their own, from their upstream
  releases. Rejected: Cloister is tested with one version of each, and works
  with the fields of those. Two pins of k4all would have to follow a third.
- Cloister's two Helm charts. Rejected for the plain files its release
  carries next to them, as for Hangar and Cairn: k4all has no value of the
  charts to set, and for a manifest the operator's hook decides what a
  removal keeps. The operator applies a manifest server-side, which the
  engine's large CRDs need.
- Delete the CRDs with the feature, the default for a manifest. Rejected: a
  CRD takes every object of its kind with it. A HostedCluster made just
  after the operator looked would go, and so would the objects of a Cluster
  API that was there before k4all's.
- Delete the hosted clusters when the feature is turned off. Rejected: a
  switch in the ClusterConfig must not destroy other people's clusters.

## Consequences

- One Cloister version pins three things in the release manifest: the
  engine, Cloister, and the console's image in Headlamp. They are bumped
  together.
- The CRDs left behind are harmless, but `kubectl` still lists their kinds.
  An admin who wants them gone deletes them by hand.
- Cluster API's and Kamaji's CRDs belong to the whole cluster: k4all's
  Cloister does not go together with another installation of them.
- An operator that does not know the gate installs nothing, but gives the
  console to every cluster. The components ship only in a k4all release
  whose operator has `features.cloister`.
