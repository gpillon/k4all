/*
 * What the installed k4all-operator can do, from its version in the
 * ReleaseManifest (status.components["k4all-operator"].installedVersion, or
 * the release's spec version before the first install).
 *
 * The plugin is pinned per k4all release, but the operator moves with the
 * ReleaseManifest sync and can be newer than the plugin expects. Every
 * behaviour that depends on the operator is gated here, so supporting a new
 * operator feature is one entry in CAPABILITY_SINCE plus the control that
 * uses it. An unknown version has no optional capability. A pre-release has
 * the capabilities of its release: v0.6.0-rc.1, the operator of a v2.7.0 test
 * build, has v0.6.0's.
 */

import { compareSemver, parseSemver } from './semver';
import { ReleaseManifestObject } from './types';

export const OPERATOR_COMPONENT = 'k4all-operator';

/** The first operator release with each capability. */
export const CAPABILITY_SINCE = {
  /** ClusterUpgrade: node upgrades driven from the cluster (k4all v2.4.0). */
  clusterUpgrade: 'v0.4.0',
  /**
   * status.activeCNI is what the cluster runs; before, a copy of the spec.
   * This does not say that the operator can change the CNI: no version does.
   * The switch shows itself by its view, status.cniSwitch (model/cni.ts).
   */
  activeCNI: 'v0.8.0',
  /**
   * Turning virt off keeps KubeVirt, CDI and kubevirt-manager while VMs and
   * their disks exist ("uninstall refused: ..."); before, they were deleted
   * from under the running VMs (v0.5.6 too: it was published without this).
   */
  virtUninstallGuard: 'v0.5.7',
  /**
   * features.virt.kubevirt (gates, vmStateStorageClass), .hangar.nodeAgent
   * and .metadata (k4all v2.7.0). Older CRDs do not have the fields.
   */
  virtSettings: 'v0.6.0',
  /** spec.nodes (kubelet settings, hugepages, IOMMU) and its rollout in status.nodes. */
  nodeSettings: 'v0.6.0',
  /** features.rook: Rook/Ceph with the Cairn console. */
  rookStorage: 'v0.6.0',
  /**
   * Upgrade readiness and remediations (k4all v2.7.2): ClusterUpgrade
   * status.readiness, nodes[].blockers, remediations and spec.approvals,
   * drain.confirmDisruptions, the check-readiness and restore annotations;
   * ClusterConfig spec.upgrades.remediations, the rollout's approvals,
   * blockers and records. Older CRDs do not have the fields, and a strict
   * write with them would be refused.
   */
  upgradeReadiness: 'v0.7.0',
  /**
   * features.rook.storage.nodes (named OSD devices, logical volumes
   * included), .csi.imageVariant, .monitoring and .filesystem, with the
   * RookCSIImage and RookMonitoring conditions (k4all v2.7.2).
   */
  rookOptions: 'v0.7.0',
  /** features.virt.hangar.guestBridge: Hangar's guest bridge (k4all v2.7.2). */
  guestBridge: 'v0.7.0',
  /**
   * NFS StorageClasses (k4all v2.7.2): features.nfs (csi-driver-nfs, one
   * class per entry, the probe and its nfs-probe annotation),
   * spec.storage.defaultClass and status.features.nfs. Older CRDs prune the
   * fields, and a strict write with them would be refused.
   */
  nfs: 'v0.7.0',
  /**
   * A NetworkBridge that is deleted stays while something uses it, with the
   * condition InUse (k4all v2.8.0). Before, only its networks held it.
   */
  bridgeInUse: 'v0.8.0',
  /**
   * Turning features.ovsCni off on a running cluster is refused (condition
   * SecondaryNetworks). Before, Multus was removed and its CNI configuration
   * stayed on every node: no new pod started.
   */
  ovsCniOffGuard: 'v0.8.0',
  /**
   * features.ovsCni can be turned off on a running cluster
   * (gpillon/k4all-operator#181): Multus's CNI configuration goes from every
   * node first. The condition SecondaryNetworks is Refused only while
   * something needs Multus, and Removing while the nodes are worked on.
   */
  ovsCniOff: 'v0.9.0',
  /**
   * Retry of one failed fix: the ClusterUpgrade annotation
   * k4all.magesgate.com/retry-remediation with the record's id (k4all v2.7.3,
   * gpillon/k4all-operator#100). Without it a failed fix's Retry is the wide
   * retry annotation, which applies every failed fix of the node again.
   */
  retryRemediation: 'v0.7.1',
  /**
   * features.velero (enabled, nodeAgent, defaults.volumeMethod and
   * .backupTTL) and the VeleroReady condition: Velero and its Cellar
   * console (k4all v2.7.5).
   */
  velero: 'v0.7.3',
  /**
   * networking.loadBalancer.announceFromControlPlane: MetalLB's speaker
   * announces from control-plane nodes (--ignore-exclude-lb), automatic on a
   * cluster of control planes only. Older CRDs prune the field.
   */
  lbControlPlane: 'v0.7.4',
  /**
   * features.cloister: Cloister, its engine (Cluster API and Kamaji) and its
   * console; the cloister-plugin entry of Headlamp follows it. Older
   * operators prune the field and give the plugin to every cluster.
   */
  cloister: 'v0.7.4',
  /**
   * features.galleria: Galleria's plugin in Headlamp. Older operators prune
   * the field and give the plugin to every cluster.
   */
  galleria: 'v0.7.4',
  /**
   * The node network (k4all v2.7.7): NetworkBridge, ClusterNetwork,
   * NetworkTest, FirewallRule and the inventories in NodeConfig
   * status.network and status.firewall. The Network page asks the API
   * server whether the kinds are served and uses this only to say when
   * they come.
   */
  nodeNetwork: 'v0.7.5',
  /**
   * Cluster patches (k4all v2.8.0, gpillon/k4all#300): releases that change
   * the cluster's components with no new OS image. ClusterUpgrade
   * status.nodeRelease, clusterPatch on a release and on a hop, and
   * status.currentRelease as the cluster's release. The page reads the
   * fields themselves; the gate is for what it says before there is one.
   */
  clusterPatches: 'v0.8.0',
  /**
   * An Accept of a finding keeps its fixes in mode auto from being applied
   * (gpillon/k4all-operator#231). Before, k4all applied them all the same.
   */
  acceptStopsAuto: 'v0.8.3',
  /**
   * NodeJoinRequest (k4all v2.8.6): one new node joins with a code that the
   * operator makes. The Add node page asks the API server whether the kind
   * is served and uses this only to say when it comes.
   */
  nodeJoin: 'v0.9.0',
  /**
   * NodeJoinRequest with the form machine (k4all v2.8.6): a machine that
   * waits in Cloister becomes a node. The Add node page looks for the field
   * in the served kind, and for the rule that such a machine is a worker,
   * which only an operator without the control plane has. CAPABILITY_RELEASE is also the release that
   * every node has to run: the machine is installed with the nodes' own.
   */
  machineJoin: 'v0.9.0',
  /**
   * ingress.domain: the domain of the dashboard and of the routes the consoles
   * propose (gpillon/k4all-operator#131). Older CRDs do not have the field.
   */
  ingressDomain: 'v0.9.0',
  /**
   * The retry annotation on the ClusterConfig: a failed fix of the rollout of
   * spec.nodes is applied again, and a node that was rolled back gets its
   * settings again (gpillon/k4all-operator#286, #287). Older ones ignore it.
   */
  rolloutRetry: 'v0.9.0',
} as const;

export type CapabilityId = keyof typeof CAPABILITY_SINCE;

/** The k4all release that first pins an operator with the capability, for the UI. */
export const CAPABILITY_RELEASE: Partial<Record<CapabilityId, string>> = {
  clusterUpgrade: 'v2.4.0',
  activeCNI: 'v2.8.0',
  virtUninstallGuard: 'v2.6.6',
  virtSettings: 'v2.7.0',
  nodeSettings: 'v2.7.0',
  rookStorage: 'v2.7.0',
  upgradeReadiness: 'v2.7.2',
  rookOptions: 'v2.7.2',
  guestBridge: 'v2.7.2',
  nfs: 'v2.7.2',
  bridgeInUse: 'v2.8.0',
  ovsCniOffGuard: 'v2.8.0',
  ovsCniOff: 'v2.8.6',
  retryRemediation: 'v2.7.3',
  velero: 'v2.7.5',
  lbControlPlane: 'v2.7.6',
  cloister: 'v2.7.6',
  galleria: 'v2.7.6',
  nodeNetwork: 'v2.7.7',
  clusterPatches: 'v2.8.0',
  nodeJoin: 'v2.8.6',
  machineJoin: 'v2.8.6',
  ingressDomain: 'v2.8.6',
  rolloutRetry: 'v2.8.6',
};

export type Capabilities = Record<CapabilityId, boolean> & {
  /** The operator version the capabilities were read from, if known. */
  operatorVersion: string | null;
};

/** The installed operator version, falling back to the version the release asks for. */
export function operatorVersion(rm: ReleaseManifestObject | null | undefined): string | null {
  const installed = rm?.status?.components?.[OPERATOR_COMPONENT]?.installedVersion;
  if (installed && parseSemver(installed)) {
    return installed;
  }
  const wanted = rm?.spec?.components?.[OPERATOR_COMPONENT]?.version;
  return wanted && parseSemver(wanted) ? wanted : null;
}

/**
 * True when version is at least since; false for unknown or unparsable
 * versions. Only the core version (X.Y.Z) counts: -rc.N and any other
 * pre-release or build suffix are ignored.
 */
export function atLeast(version: string | null | undefined, since: string): boolean {
  const v = parseSemver(version);
  const s = parseSemver(since);
  return !!v && !!s && compareSemver({ ...v, prerelease: [] }, { ...s, prerelease: [] }) >= 0;
}

export function capabilitiesOf(version: string | null): Capabilities {
  const caps = { operatorVersion: version } as Capabilities;
  for (const id of Object.keys(CAPABILITY_SINCE) as CapabilityId[]) {
    caps[id] = atLeast(version, CAPABILITY_SINCE[id]);
  }
  return caps;
}

export function capabilities(rm: ReleaseManifestObject | null | undefined): Capabilities {
  return capabilitiesOf(operatorVersion(rm));
}

/** "coming with k4all-operator v0.6.0" style note for a missing capability. */
export function capabilityNote(id: CapabilityId): string {
  const release = CAPABILITY_RELEASE[id];
  return `coming with k4all-operator ${CAPABILITY_SINCE[id]}${
    release ? ` (k4all ${release})` : ''
  }`;
}
