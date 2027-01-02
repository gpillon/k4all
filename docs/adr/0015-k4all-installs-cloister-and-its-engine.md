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
ClusterConfig has one field for all of it, `enabled`, and one for the boot
server (below).

k4all never deletes a hosted cluster. Nothing scales, repairs or deletes one
without Cloister and the engine, so the operator refuses to uninstall either
while a HostedCluster, a Cluster of Cluster API or a TenantControlPlane of
Kamaji exists. When they go, their CRDs stay.

## The boot server for physical machines

Amended on 2027-01-02. From k4all v2.8.6 the boot server is k4all's too, as a
third component, `cloister-boot`, with a gate and a field of its own:
`features.cloister.bootServer.enabled`. `features.cloister.enabled` keeps its
meaning, hosted clusters. A physical machine can become a node of the k4all
cluster itself, and a cluster that wants only that needs no hosted clusters, no
Cluster API and no Kamaji.

- The component has one file for both cases, `cloister-boot-alone.yaml`: all
  that the boot server needs without hosted clusters. A part of it is in
  Cloister's own file too, with the same names. While Cloister is installed,
  the operator applies and removes only the objects that are the boot server's
  alone.
- The hosts, the boot media and the certificate that the media trust are in no
  file. They stay when hosted clusters or the boot server are turned on or off:
  the namespace goes only when no host and no boot media is in it.
- The boot server is not uninstalled while a machine installs itself from it as
  a node of this cluster: the disk of that machine is erased by then.
- k4all sets one field of Cloister's settings, `spec.metal.enabled`, with the
  boot server. Without it Cloister takes no machine. The rest stays the
  admin's.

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
- The boot server as a part of the component `cloister`. Rejected: Cluster API
  and Kamaji would come with it, and every cluster with hosted clusters would
  get a server that strangers can reach, and a volume, for machines that it
  may not have.

## Consequences

- One Cloister version pins four things in the release manifest: the
  engine, Cloister, the boot server, and the console's image in Headlamp. They
  are bumped together.
- A boot server that an admin added by hand, as k4all up to v2.8.5 asked for,
  has the same objects. k4all takes it over when its field is turned on, and
  leaves it alone before.
- The CRDs left behind are harmless, but `kubectl` still lists their kinds.
  An admin who wants them gone deletes them by hand.
- Cluster API's and Kamaji's CRDs belong to the whole cluster: k4all's
  Cloister does not go together with another installation of them.
- An operator that does not know the gate installs nothing, but gives the
  console to every cluster. The components ship only in a k4all release
  whose operator has `features.cloister`, and `cloister-boot` only in one whose
  operator has `features.cloister.bootServer`.
