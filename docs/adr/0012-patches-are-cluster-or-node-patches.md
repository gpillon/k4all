# A patch is a cluster patch or a node patch, and each change is tested where it runs

Until v2.7.3 every release was a new OS image. So every patch drained and
rebooted every node, and every release waited for a VM round of several
hours. To pay that cost less often, fixes were bundled into a few releases.
A patch that needed the work of the patch before it raised its `minFrom`
(v2.7.2, v2.7.3), so in practice no patch of the 2.7 stream could be
skipped. From now on a patch is one of two kinds, and the line between a
patch and a minor is sharper:

- A **cluster patch** keeps the OS image of its image release, the newest node
  patch or minor before it that is not blocked, and changes only the
  ReleaseManifest: the operator, the k4all addon and the components. The cluster reaches it with a manifest sync alone: no drain, no
  reboot. A cluster patch can always be skipped. The operator runs its
  migrations in order from its own list
  ([ADR-0010](0010-releases-come-from-main-in-version-order.md)), and
  component upgrade paths cover the versions in between.
- A **node patch** ships a new OS image: Kubernetes and CRI-O patches,
  Fedora package updates, and fixes to the host that change no contract
  between releases. Each node hops to it. It can be skipped, unless it changes
  the work that the upgrade tool does before the reboot
  ([ADR-0004](0004-one-upgrade-tool-in-every-release.md)). Then the next
  release's `minFrom` names it, as today.
- A **minor** stays as [ADR-0001](0001-minor-releases-are-mandatory-stops.md)
  and ADR-0010 say. It also takes every k4all change to the host that changes
  a contract hops rely on: the hop's phases, the upgrade state file, the node
  annotations, the disk layout, the kubelet and kubeadm flow, or node state
  that no check on the new image can bring back to the right value.

A release has one kind. A change that needs a node patch does not ride a
cluster patch: it waits for the next node patch. Releases stay small, and
there can be as many as needed.

## What each change is tested on

- Every change: static checks and unit tests, then kind and the addon's
  tests against fixture objects, in CI on every pull request.
- A change to the host or to the hop (a node patch or a minor) also gets one
  amd64 node in a VM on a hosted runner: installed from the ISO, then hopped
  from golden disks of earlier releases. The release that `minFrom` names is
  one of them, so "can be skipped" is tested, not assumed.
- A change to how a real cluster upgrades (drains, readiness, remediations,
  hops of several nodes, Ceph, KubeVirt) also goes to the lab's test
  cluster. It starts from a snapshot of the earlier release: upgrade, check,
  then restore the snapshot.
- A change to installing a whole cluster (the installer, the first boot, a
  join) gets a fresh install of several nodes in the lab, and only then.
- A change that touches no cluster, such as a page of the addon or of Hangar
  that calls no new API, gets the CI tests and a look on the lab cluster, and
  no cluster round. A page that adds an API call, a permission or a cluster
  object touches the cluster.
- arm64 images are built and unit-tested in CI. Hosted runners give arm64 no
  KVM, and the lab has no arm64 hardware, so arm64 gets no VM test. Release
  notes say so, and arm64 relies on its users' reports.

## Considered options

- Every change to the OS, or every change that needs a reboot, is a minor.
  Rejected. Replayed on v2.6.1 to v2.7.3, that rule turns 9 of 10 patches
  into mandatory stops, or 4 of 10 if fixes to the upgrade tool do not count.
  Auto mode does not run minors by default, so Fedora and Kubernetes security
  patches would wait for a person.
- One kind of patch, as before. Rejected. Every fix would keep paying a
  drain, a reboot and a VM round, and fixes would keep being bundled.

## Consequences

- Until the cluster patch ships, in v2.8.0, every patch is a node patch. This
  record left the points below to its spec.
  [ADR-0016](0016-a-cluster-patch-is-a-pinned-manifest-the-sync-node-applies.md)
  settles them (amended on 2026-12-24):
  - how the manifest reaches the cluster without a new image;
  - what a node's committed release says afterwards;
  - how the upgrade tools already on nodes read a graph entry without a new
    image, without breaking, since they read the latest graph (ADR-0004);
  - installs from an older ISO;
  - rollback.
- Replayed on v2.6.1 to v2.7.3, 2 or 3 of 10 patches could have been cluster
  patches (v2.7.1, v2.7.3, and the operator fix of v2.6.6). Each would have
  had to move one small fix of the upgrade tool to the next node patch.
- Every image build picks up Fedora's updates, so node patches are also how
  security updates reach the nodes. Auto mode runs them in the maintenance
  window.
- The lab's VM round stays for cluster patches until the rounds stop finding
  what CI misses.

## Amendment, 2026-12-25: the lab test in CI is the lab round

The lab is a runner of our CI now ([lab-runner.md](../lab-runner.md)), so for every
release that waits as a candidate the lab test in CI replaces the round by hand
([#259](https://github.com/gpillon/k4all/issues/259)):

- Each candidate is tested in the lab on its published files, by itself, on three nodes
  with Ceph and a guest that must stay alive. A cluster patch is synced through the
  operator on its image release. A node patch and a minor are hopped to from the newest
  release before them and from their `minFrom`.
- The promotion waits for that test and reads its result. A release that no lab has tested
  is not promoted, however long that takes.
- Every class needs the lab today. A cluster patch that changes only cert-manager, MetalLB
  or Traefik may go without once the maintainer says so. This is the end that the last
  point above speaks of, component by component. The rule is there, and switched off.
- A round by hand stays for what this test does not see: a fresh install of several nodes
  when the installer changes, components that the lab's cluster does not have (Multus,
  Argo CD), and a hop that starts from a cluster patch. It is a decision for each release,
  and no gate.
- A release that moves `cilium` or `cilium-cli`, or brings a k4all-operator or an image with
  changes about Cilium, needs a second green lab test, on a cluster with Cilium
  ([#408](https://github.com/gpillon/k4all/issues/408)). It starts by itself after the first
  one, and no person is needed.
- Nobody reads the report of a green lab test any more. So what a person had to read there
  until now stops the release: an update of Ceph or KubeVirt that did not finish, a guest
  that stood still.
- arm64 gets no lab test, as before.

## Amendment, 2026-12-26: who cuts a patch

The release automation can cut a cluster patch by itself, when every gate is green:
[ADR-0020](0020-ci-cuts-patch-releases-when-every-gate-is-green.md).

## Amendment, 2026-12-27: the lab hops from a cluster patch too

When a node patch or a minor comes, most clusters have the newest cluster patch, and
no test takes the way that they take: a cluster patch has no image to install. So the
lab hops to such a release from the newest release or cluster patch before it and from
its `minFrom`. For the first one it installs the image release, syncs the cluster patch
through the operator, and hops from what that leaves. This takes the hop from a cluster
patch off the list of what a round by hand is for.

- The hop from `minFrom` stays, also when that is the image release of the cluster patch.
  A cluster can skip every cluster patch, and then gets all their changes with the hop.
- That is up to two hops for each network, four when the release changes something about
  Cilium: about four hours of the lab, for a class of release that comes once in some weeks.
- A red sync before the hop says nothing about the release that is tested. It counts as
  a lab that gave no answer.

## Amendment, 2026-12-27: three control planes are a test of their own

With one control plane no lab test sees the address of the API move, etcd lose one of three
members, or the next control plane wait for the one before it. So the lab can build a cluster of
three control planes behind kube-vip ([#437](https://github.com/gpillon/k4all/issues/437)), and
that is a separate test and no change of the others: a cluster of three nodes has either three
control planes or the workers that most tests are about.

- **It is for every release with an image, and for no cluster patch.** The rule could look for a
  new Kubernetes, etcd or kube-vip only. But what this test is about is the reboot of one control
  plane after the other, and every image does that. A cluster patch reboots nothing, and
  `k4all-upgrade` refuses one that moves kube-vip or Kubernetes.
- It is one hop, from the newest release with an image before the candidate, and the last test: it
  takes about two hours of the lab, because there are no golden disks of this layout. A set takes
  about 40 GiB and more than an hour of the lab for each image, and one hop would use it.
- A minor always needs it. No patch waits for it until the switch in `lab_gate.py` is turned on. A test that was never
  green says more about itself than about a release.
