# Virtualization

- From v2.6.5 (k4all-operator v0.5.4) the KubeVirt CR's `useEmulation`
  follows `features.virt.emulation`. `auto` (the default) decides from the
  nodes where virt-handler runs: `false` once a node offers KVM
  (`devices.kubevirt.io/kvm` allocatable) for 30 seconds, `true` once no node
  has offered KVM for 10 minutes. `"true"` and `"false"` apply at once. A
  manual edit of `useEmulation` in the KubeVirt CR is reverted at the next
  reconcile: change `features.virt.emulation` in the ClusterConfig instead.
  Up to v2.6.4 `auto` always turned emulation on, because the operator looked
  for `/dev/kvm` in its own pod. Running VMs keep running as they are; VMs
  started or restarted after the change use KVM, so they run only on nodes
  with KVM. To run VMs on the nodes without KVM too (software emulation), set
  `features.virt.emulation: "true"`.
- On a cluster with no KVM node, emulation turns on 10 minutes after
  virt-handler starts. A VM started in those minutes stays Pending on
  `devices.kubevirt.io/kvm` until it is restarted.
- From v2.6.6 (k4all-operator v0.5.5 and later) an apply of KubeVirt or CDI
  keeps the feature gates set on the cluster
  (`spec.configuration.developerConfiguration.featureGates` of the KubeVirt
  CR, `spec.config.featureGates` of the CDI CR): the operator applies the
  cluster's gates plus the ones upstream's CR requires. Before, every apply
  (an upgrade step, a new spec, a hop with a component change) replaced them
  with upstream's list, empty for KubeVirt. After the first apply by v0.5.5
  the operator owns the list (`managedFields`): a gate removed by hand stays
  removed, unless upstream requires it (CDI's `HonorWaitForFirstConsumer`).
  A gate lost to an apply of v0.5.4 or earlier does not come back: set it
  again. Fields upstream's CR does not set, such as `permittedHostDevices`,
  were never touched.
- From v2.6.6 (k4all-operator v0.5.7) turning Virtualization off
  (`features.virt.enabled: false`) is refused while VMs, VMIs, DataVolumes or
  PVCs made by CDI exist: KubeVirt, CDI and kubevirt-manager stay
  `Installed`, with "uninstall refused: <reason>" in their status and in the
  k4all addon. Without them, the operator deletes the KubeVirt and CDI CRs
  first (both carry `uninstallStrategy: BlockUninstallIfWorkloadsExist`),
  waits up to 15 minutes for their operators to remove their webhooks,
  APIServices and CRDs, and only then deletes the operators. Up to v2.6.5
  it deleted the operators first, from under running VMs; the webhooks and
  APIServices left behind blocked VM changes, the eviction of VMs during a
  drain and every namespace deletion, and the ReleaseManifest still said
  Ready. A cluster already hit: see issue #94 for the recovery, which keeps
  the VM disks.
