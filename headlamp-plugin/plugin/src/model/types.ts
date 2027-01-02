/*
 * TypeScript mirror of the k4all-operator API (group k4all.magesgate.com,
 * version v1alpha1), as of k4all-operator v0.7.0 (api/v1alpha1/*.go, branch
 * release-v0.7.0): the v2.7.0 settings (features.virt.kubevirt, .hangar,
 * .metadata, features.rook, nodes) and status.nodes; from v0.7.0 upgrade
 * readiness and remediations (ClusterConfig spec.upgrades, the rollout's
 * approvals, blockers and records; ClusterUpgrade spec.approvals,
 * status.readiness, status.nodes[].blockers, status.remediations), and
 * features.rook's storage.nodes, csi, monitoring and filesystem,
 * features.virt.hangar.guestBridge, and NFS StorageClasses
 * (features.nfs, storage.defaultClass, status.features.nfs; nfs_types.go);
 * and Velero backups (features.velero and the VeleroReady condition;
 * velero_types.go of the operator that brings them).
 *
 * Every field is optional: the operator's Go types use omitempty, so a field
 * the user never set is simply missing from the object the API server returns.
 */

export const K4ALL_GROUP = 'k4all.magesgate.com';
export const K4ALL_API_VERSION = 'v1alpha1';
export const K4ALL_GROUP_VERSION = `${K4ALL_GROUP}/${K4ALL_API_VERSION}`;

/** Set by k4all-upgrade on its Node while an OS/Kubernetes hop runs ("<from>-><to>"). */
export const UPGRADE_IN_PROGRESS_ANNOTATION = 'k4all.magesgate.com/upgrade-in-progress';
/** On the ReleaseManifest: component name, or "all", to re-apply. Removed by the operator. */
export const FORCE_RESYNC_ANNOTATION = 'k4all.magesgate.com/force-resync';
/** fieldManager used for every write, so managedFields show who changed what. */
export const FIELD_MANAGER = 'k4all-headlamp';

/** The names the k4all installer and the release use. */
export const DEFAULT_CLUSTER_CONFIG_NAME = 'k4all-cluster-config';
export const DEFAULT_RELEASE_MANIFEST_NAME = 'k4all';

export interface ObjectMeta {
  name: string;
  uid?: string;
  resourceVersion?: string;
  generation?: number;
  creationTimestamp?: string;
  /** Set while the object is being deleted. */
  deletionTimestamp?: string;
  labels?: Record<string, string>;
  annotations?: Record<string, string>;
}

export interface Condition {
  type: string;
  status: 'True' | 'False' | 'Unknown' | string;
  reason?: string;
  message?: string;
  lastTransitionTime?: string;
  observedGeneration?: number;
}

// ---------------------------------------------------------------- ClusterConfig

export type CNIType = 'calico' | 'cilium';
export type HAType = 'none' | 'kubevip';
export type EmulationMode = 'true' | 'false' | 'auto';

export interface CiliumConfig {
  additionalDevices?: string[];
  l2announcements?: boolean;
  hubble?: boolean;
  gatewayAPI?: boolean;
}

export interface IngressControllerConfig {
  dedicatedIP?: string;
  isDefault?: boolean;
}

export interface ComponentOverride {
  /** Arbitrary Helm values, deep-merged over the ReleaseManifest values. */
  values?: Record<string, unknown>;
  /** "--set key=value" style arguments, applied after values. */
  helmArgs?: string[];
}

/**
 * KubeVirt settings k4all owns in the KubeVirt CR (operator v0.6.0). A field
 * left out is not owned: k4all writes nothing for it.
 */
export interface KubeVirtSettings {
  /** Gates k4all turns on, added to the ones others set (union). */
  featureGates?: string[];
  /** Gates k4all turns off: removed from featureGates, and on KubeVirt 1.8+ written to disabledFeatureGates. */
  disabledFeatureGates?: string[];
  /** StorageClass of the persistent VM state (EFI variables, TPM). */
  vmStateStorageClass?: string;
}

export interface HangarSettings {
  /** Hangar's privileged node agent; absent: the release default (installed with virt). */
  nodeAgent?: boolean;
  /**
   * Hangar's guest bridge, the aggregated API behind Hangar's Guest and
   * Files tabs (operator v0.7.0); absent: the release default (installed
   * with virt), false uninstalls it.
   */
  guestBridge?: boolean;
}

export type MetadataScope = 'Labelled' | 'All';

export interface MetadataSettings {
  enabled?: boolean;
  /** "" means Labelled. */
  scope?: MetadataScope | string;
  tokens?: {
    audiences?: string[];
    /** At least 600 (kubelet's minimum for a projected token). */
    expirationSeconds?: number;
  };
  /** A ConfigMap in each VM's namespace with cloud-init vendor-data. */
  vendorDataConfigMap?: string;
}

export interface VirtConfig {
  enabled?: boolean;
  emulation?: EmulationMode | string;
  kubevirt?: KubeVirtSettings;
  hangar?: HangarSettings;
  metadata?: MetadataSettings;
}

export type RookSmallCluster = 'Refuse' | 'Allow';

/** A node of features.rook.storage.nodes and the devices that become its OSDs (operator v0.7.0). */
export interface RookStorageNode {
  name: string;
  /** /dev/<vg>/<lv>, /dev/disk/by-id/<id> or /dev/<name>; 1 to 32. */
  devices: { name: string }[];
}

/** The cephcsi build of the Ceph CSI drivers (operator v0.7.0); absent means Auto. */
export type RookCSIImageVariant = 'Auto' | 'Standard' | 'OlderCPUs';

export interface RookConfig {
  enabled?: boolean;
  /**
   * Creation input: read once, when k4all creates the CephCluster.
   * deviceFilter and nodes (operator v0.7.0) are exclusive.
   */
  storage?: { deviceFilter?: string; nodes?: RookStorageNode[] };
  /** "" means Refuse. */
  smallCluster?: RookSmallCluster | string;
  /** The Ceph CSI drivers (operator v0.7.0). */
  csi?: { imageVariant?: RookCSIImageVariant | string };
  /** Ceph metrics for a Prometheus Operator the cluster runs (operator v0.7.0); absent: off. */
  monitoring?: { enabled?: boolean; labels?: Record<string, string> };
  /**
   * CephFS rook-ceph/cephfs and its StorageClass ceph-cephfs (operator
   * v0.7.0). Absent: created with a CephCluster k4all creates (v2.7.2 on),
   * not on an older one; true: created now if missing; false: never created
   * (nor deleted).
   */
  filesystem?: { enabled?: boolean };
}

/** The NFS version of an entry's mounts (operator v0.7.0); absent means 4.1. */
export type NFSVersion = '4.1' | '4.2' | '4.0';

/**
 * One entry of features.nfs.classes (operator v0.7.0): a StorageClass of
 * nfs.csi.k8s.io on one export, named after the entry. server and share
 * cannot change. Every optional field has no CRD default: absent means the
 * operator's default (4.1, Delete, delete, "0"; subDir: one folder per
 * volume named after its PersistentVolume).
 */
export interface NFSClass {
  name: string;
  server: string;
  share: string;
  nfsVersion?: NFSVersion | string;
  /** One option per item, after nfsvers= and hard. */
  mountOptions?: string[];
  subDir?: string;
  reclaimPolicy?: 'Delete' | 'Retain' | string;
  onDelete?: 'delete' | 'retain' | 'archive' | string;
  /** Octal, "0" leaves the folder as the server creates it. */
  mountPermissions?: string;
  defaultForVMs?: boolean;
  /** "" (CDI's choice), copy or csi-clone. */
  cloneStrategy?: '' | 'copy' | 'csi-clone' | string;
}

/** features.nfs (operator v0.7.0): csi-driver-nfs and one StorageClass per entry. */
export interface NFSConfig {
  enabled?: boolean;
  classes?: NFSClass[];
}

/** features.velero.defaults.volumeMethod: how a backup keeps the data of its volumes. */
export type VeleroVolumeMethod = 'SnapshotAndCopy' | 'Snapshot' | 'FileCopy';

/**
 * features.velero.defaults: the Velero server's defaults, for the backups
 * that do not set these themselves (Cellar's backups and schedules can).
 */
export interface VeleroDefaults {
  /** Absent: SnapshotAndCopy with the node agent, Snapshot without it. */
  volumeMethod?: VeleroVolumeMethod | string;
  /** A Go duration of 1m or more ("720h"); absent: Velero's 30 days. */
  backupTTL?: string;
}

/**
 * features.velero: Velero and its Cellar console (feature gate velero). k4all
 * owns the install; every Velero object and the ConfigMaps Velero reads are
 * Cellar's.
 */
export interface VeleroConfig {
  enabled?: boolean;
  /** Velero's node agent on every node; absent: true. */
  nodeAgent?: boolean;
  defaults?: VeleroDefaults;
}

/** spec.storage (operator v0.7.0). */
export interface StorageConfig {
  /** topolvm-provisioner, ceph-rbd or an NFS entry's name; absent or "": TopoLVM. */
  defaultClass?: string;
}

/** status.features.nfs.classes[].probe.owners. */
export type NFSOwners = 'numeric' | 'names' | 'squashed' | 'broken';

/**
 * The last probe of an NFS class (operator v0.7.0). While it runs, owners
 * is empty, at is when it started and message starts with "probe running: ".
 */
export interface NFSProbeStatus {
  reachable?: boolean;
  owners?: NFSOwners | string;
  labeledNFS?: boolean;
  at?: string;
  message?: string;
}

export interface NFSClassStatus {
  name: string;
  /** "" while there is none (not made yet, or skipped: a class of that name k4all did not make). */
  storageClass?: string;
  /** false: removed from spec, and its PersistentVolumes still exist. */
  inSpec?: boolean;
  persistentVolumes?: number;
  /** Of those, the ones made with other mount options than the class has now. */
  persistentVolumesOtherOptions?: number;
  probe?: NFSProbeStatus;
}

export type CPUManagerPolicy = 'none' | 'static';
export type TopologyManagerPolicy = 'none' | 'best-effort' | 'restricted' | 'single-numa-node';
export type TopologyManagerScope = 'container' | 'pod';

export interface KubeletSettings {
  /** 10 to 1000. */
  maxPods?: number;
  cpuManagerPolicy?: CPUManagerPolicy | string;
  /** A cpuset ("0-1"); required with the static CPU manager. */
  reservedSystemCPUs?: string;
  topologyManagerPolicy?: TopologyManagerPolicy | string;
  topologyManagerScope?: TopologyManagerScope | string;
}

/** Page sizes the operator accepts in nodes.hugepages. */
export const HUGEPAGE_SIZES = ['1Gi', '2Mi'] as const;
export type HugepageSize = (typeof HUGEPAGE_SIZES)[number];

export interface NodesConfig {
  kubelet?: KubeletSettings;
  /** Page size ("1Gi", "2Mi") to pages per node; a size left out is not owned. */
  hugepages?: Partial<Record<HugepageSize | string, number>>;
  iommu?: boolean;
  rollout?: {
    paused?: boolean;
    /**
     * Answers to the remediations the rollout's drains wait for (operator
     * v0.7.0). One for another settingsHash than status.nodes.settingsHash
     * is ignored.
     */
    approvals?: NodeRolloutApproval[];
  };
}

/**
 * How the operator's drains (ClusterUpgrade, node-settings rollout) treat
 * what the readiness check finds (operator v0.7.0).
 */
export interface UpgradesConfig {
  /** Mode of each remediation of the catalog, by id; left out: the catalog default (ask). */
  remediations?: Record<string, RemediationMode | string>;
}

export interface ClusterConfigSpec {
  networking?: {
    cni?: { type?: CNIType | string; cilium?: CiliumConfig };
    firewalld?: { enabled?: boolean };
    /** A pointer in Go: absent unless set (operator v0.7.4). */
    loadBalancer?: { announceFromControlPlane?: boolean };
  };
  features?: {
    virt?: VirtConfig;
    /** A pointer in Go: absent on clusters without Rook. */
    rook?: RookConfig;
    argocd?: { enabled?: boolean };
    ovsCni?: { enabled?: boolean };
    ovsBridge?: { enabled?: boolean };
    /** A pointer in Go: absent on clusters without NFS (operator v0.7.0). */
    nfs?: NFSConfig;
    /** A pointer in Go: absent on clusters without Velero. */
    velero?: VeleroConfig;
    /**
     * Cloister, its engine (Cluster API, Kamaji) and its console (operator
     * v0.7.4). A pointer in Go: absent on clusters without Cloister.
     * bootServer: its boot server, with or without hosted clusters.
     */
    cloister?: { enabled?: boolean; bootServer?: { enabled?: boolean } };
    /**
     * Galleria's plugin in Headlamp (operator v0.7.4); no component of its
     * own. A pointer in Go: absent on clusters without Galleria.
     */
    galleria?: { enabled?: boolean };
  };
  cluster?: {
    apiEndPointUseHostName?: boolean;
    customApiEndPoint?: string;
    podNetwork?: string;
    serviceNetwork?: string;
    ha?: {
      interface?: string;
      type?: HAType | string;
      apiControlEndpoint?: string;
      apiControlEndpointSubnetSize?: string;
    };
  };
  ingress?: {
    /** Gone from k4all v2.9.0 (operator v0.10.0): read only, for older operators. */
    nginx?: IngressControllerConfig;
    traefik?: IngressControllerConfig;
    cilium?: { dedicatedIP?: string };
    /** The admin's ingress domain (operator v0.9.0); without it, <ingress IP>.nip.io. */
    domain?: string;
  };
  proxy?: { httpProxy?: string; httpsProxy?: string; noProxy?: string };
  componentOverrides?: Record<string, ComponentOverride>;
  /** Node settings k4all owns, the same on every node (operator v0.6.0). */
  nodes?: NodesConfig;
  /** Remediation modes of the drains (operator v0.7.0). */
  upgrades?: UpgradesConfig;
  /** The default StorageClass (operator v0.7.0); absent: TopoLVM stays the default. */
  storage?: StorageConfig;
}

/** status.nodes.rollout.phase values. */
export type NodeRolloutPhase = 'Idle' | 'Rolling' | 'Paused' | 'Blocked';

export interface NodesStatus {
  /** Hash of the node settings the nodes must have (spec.nodes and its action class). */
  settingsHash?: string;
  rollout?: { phase?: NodeRolloutPhase | string; currentNode?: string; message?: string };
  perNode?: {
    name: string;
    appliedHash?: string;
    phase?: string;
    message?: string;
    /** What holds this node's drain now (operator v0.7.0). */
    blockers?: Finding[];
  }[];
  /** What the rollout changed on other objects for a drain and must put back (operator v0.7.0). */
  remediations?: RemediationRecordStatus[];
}

/** ClusterConfig condition types besides Reconciled and Degraded (operator v0.6.0). */
export const CONDITION_POD_NETWORK_OVERLAP = 'PodNetworkOverlap';
/**
 * A change of the spec that k4all-operator (v0.8.0) does not carry out, each
 * False with reason Refused while the spec asks for it: the CNI
 * (networking.cni.type), the bridge on the main interface
 * (features.ovsBridge.enabled), and turning secondary networks off
 * (features.ovsCni.enabled).
 */
export const CONDITION_CNI_SWITCH = 'CNISwitch';
export const CONDITION_MAIN_BRIDGE = 'MainBridge';
/** On the ClusterConfig, from operator v0.8.0: features.ovsBridge.enabled as it was installed. */
export const OVS_BRIDGE_INSTALLED_ANNOTATION = 'k4all.magesgate.com/ovs-bridge-installed';
export const CONDITION_SECONDARY_NETWORKS = 'SecondaryNetworks';
export const REASON_REFUSED = 'Refused';
/** SecondaryNetworks, from operator v0.9.0: Multus is being removed, and the message names the nodes that are not done. */
export const REASON_REMOVING = 'Removing';
export const CONDITION_KUBEVIRT_SETTINGS = 'KubeVirtSettings';
export const CONDITION_NODE_SETTINGS_ROLLOUT = 'NodeSettingsRollout';
export const CONDITION_ROOK_READY = 'RookReady';
export const CONDITION_METADATA_SERVICE = 'MetadataService';
/** The cephcsi build the Ceph CSI drivers run, and why (operator v0.7.0, k4all#121). */
export const CONDITION_ROOK_CSI_IMAGE = 'RookCSIImage';
/** features.rook.monitoring and the Prometheus Operator check (operator v0.7.0, k4all#122). */
export const CONDITION_ROOK_MONITORING = 'RookMonitoring';
/**
 * The Velero of features.velero: its server, its node agents and the backup
 * storage locations Cellar made. Absent while Velero is off.
 */
export const CONDITION_VELERO_READY = 'VeleroReady';

/**
 * On a Node: the x86-64 level its CPU supports ("v1" to "v4"), which
 * k4all-upgrade publishes on x86_64 nodes from k4all v2.7.2 (ADR-0006).
 */
export const NODE_X86_LEVEL_ANNOTATION = 'k4all.magesgate.com/x86-64-level';
/**
 * True while an entry of spec.upgrades.remediations is ignored (operator
 * v0.7.0): reason UnknownId or AutoNotAllowed, the message names the entries.
 */
export const CONDITION_UNKNOWN_REMEDIATION = 'UnknownRemediation';
export const REASON_UNKNOWN_REMEDIATION_ID = 'UnknownId';
export const REASON_AUTO_NOT_ALLOWED = 'AutoNotAllowed';

/** On the KubeVirt CR: the gates k4all added last time (comma-separated), R6 of the v2.7.0 spec. */
export const KUBEVIRT_GATES_ANNOTATION = 'k4all.magesgate.com/feature-gates';
export const KUBEVIRT_DISABLED_GATES_ANNOTATION = 'k4all.magesgate.com/disabled-feature-gates';

/** Node annotations of the node-settings rollout (operator and host agent). */
export const NODE_SETTINGS_TARGET_ANNOTATION = 'k4all.magesgate.com/node-settings-target';
export const NODE_SETTINGS_APPLIED_ANNOTATION = 'k4all.magesgate.com/node-settings-applied';
export const NODE_SETTINGS_MESSAGE_ANNOTATION = 'k4all.magesgate.com/node-settings-message';

/**
 * On kube-system/kubelet-config: k4all-operator's record of the node
 * settings, with what each kubelet field had before k4all first wrote it
 * ("prior": the value's text, null when the field was not there).
 */
export const NODE_SETTINGS_RECORD_ANNOTATION = 'k4all.magesgate.com/node-settings';

/**
 * On the ClusterConfig: NFS entry names, comma-separated, to probe again
 * (operator v0.7.0). The operator removes it once those probes started.
 */
export const NFS_PROBE_ANNOTATION = 'k4all.magesgate.com/nfs-probe';
/**
 * On the ClusterConfig: the admin's approval of a CNI switch, JSON
 * {"to": "cilium", "accept": ["ClusterStops"]}. to is the spec's type, accept
 * every finding kind of severity Disrupts in the report. The operator removes
 * it when the switch ends.
 */
export const CNI_SWITCH_APPROVED_ANNOTATION = 'k4all.magesgate.com/cni-switch-approved';
/**
 * On the StorageClass and the Secret csi-nfs/<entry>-mount-options k4all
 * makes for an entry: the entry's name. With COMPONENT_LABEL set to
 * csi-driver-nfs it marks them as k4all's (consoles show them read-only).
 */
export const NFS_CLASS_ANNOTATION = 'k4all.magesgate.com/nfs-class';
export const COMPONENT_LABEL = 'k4all.magesgate.com/component';
/** Kubernetes' default StorageClass annotation, and KubeVirt's for VM disks. */
export const DEFAULT_CLASS_ANNOTATION = 'storageclass.kubernetes.io/is-default-class';
export const DEFAULT_VIRT_CLASS_ANNOTATION = 'storageclass.kubevirt.io/is-default-virt-class';

/** The VM template labels of the metadata service opt-in. */
export const METADATA_OPT_IN_LABEL = 'k4all.magesgate.com/metadata';
export const METADATA_SERVICE_ACCOUNT_LABEL = 'k4all.magesgate.com/service-account';

/** A node of a CNI switch: Pending, Cleaned, Rebooting, Rebooted or Ready. */
export interface CNISwitchNode {
  name: string;
  step?: string;
  message?: string;
}

/**
 * The cold switch of the CNI. Phases Refused and WaitingForApproval are not
 * in work; Preparing, RemovingOld, CleaningNodes, InstallingNew and Finishing
 * are; Done stays as the record of the last switch.
 */
export interface CNISwitchStatus {
  from?: string;
  to?: string;
  phase?: string;
  reason?: string;
  message?: string;
  stalled?: boolean;
  startedAt?: string | null;
  finishedAt?: string | null;
  findings?: Finding[];
  nodes?: CNISwitchNode[];
}

export interface ClusterConfigStatus {
  conditions?: Condition[];
  observedGeneration?: number;
  /**
   * calico, cilium, none or mixed: what runs, from operator v0.8.0. An older
   * operator copies the spec's type here.
   */
  activeCNI?: string;
  /** Only on an operator that can switch the CNI of a running cluster. */
  cniSwitch?: CNISwitchStatus;
  features?: {
    virtReady?: boolean;
    argocdReady?: boolean;
    ovsCniReady?: boolean;
    ovsBridgeReady?: boolean;
    /** The NFS classes (operator v0.7.0); absent without NFS. */
    nfs?: { classes?: NFSClassStatus[] };
  };
  lastReconcileTime?: string;
  /** Rollout of spec.nodes; absent until spec.nodes sets something. */
  nodes?: NodesStatus;
}

export interface ClusterConfigObject {
  apiVersion?: string;
  kind?: string;
  metadata: ObjectMeta;
  spec?: ClusterConfigSpec;
  status?: ClusterConfigStatus;
}

// -------------------------------------------------------------- ReleaseManifest

export type ComponentType = 'helm' | 'helm-oci' | 'manifest' | 'binary' | 'static-pod';
export type ComponentManagement = 'Managed' | 'Removed' | 'Unmanaged';
export type ComponentState =
  | 'Pending'
  | 'Installing'
  | 'Installed'
  | 'Upgrading'
  | 'Failed'
  | 'Uninstalling'
  | 'Skipped'
  | 'Removed'
  | 'Unmanaged';

export interface UpgradeStep {
  version: string;
  helmArgs?: string[];
  values?: Record<string, unknown>;
}

export interface ComponentSpec {
  type: ComponentType | string;
  management?: ComponentManagement | string;
  version: string;
  versionUrl?: string;
  repo?: string;
  chart?: string;
  source?: string;
  sources?: string[];
  namespace?: string;
  values?: Record<string, unknown>;
  valuesFrom?: { kind: string; name: string; namespace?: string; valuesKey?: string }[];
  helmArgs?: string[];
  installPath?: string;
  image?: string;
  dependsOn?: string[];
  patches?: unknown[];
  inlineManifests?: string[];
  custom?: Record<string, string>;
  upgradePath?: UpgradeStep[];
  featureGate?: string;
}

export interface ComponentStatus {
  state?: ComponentState | string;
  installedVersion?: string;
  appliedHash?: string;
  message?: string;
  lastTransitionTime?: string;
}

export interface ReleaseManifestObject {
  apiVersion?: string;
  kind?: string;
  metadata: ObjectMeta;
  spec?: {
    osImage?: { name?: string; repository?: string; imageTag?: string };
    components?: Record<string, ComponentSpec>;
  };
  status?: {
    components?: Record<string, ComponentStatus>;
    conditions?: Condition[];
    resolvedOSImageTag?: string;
  };
}

// ------------------------------------------------------------------- NodeConfig

export interface NodeConfigObject {
  metadata: ObjectMeta;
  status?: {
    nodeName?: string;
    nodeType?: 'bootstrap' | 'control' | 'worker' | string;
    availableInterfaces?: { name: string; mac: string }[];
    networkInterface?: {
      state?: string;
      phase?: string;
      message?: string;
      lastUpdateTime?: string;
    };
    /** The node's interfaces as nmstate reports them (k4all-operator v0.7.5). */
    network?: NodeNetworkStatus;
    /** The node's firewall as last read (k4all-operator v0.7.5). */
    firewall?: NodeFirewallStatus;
  };
}

/** An active firewalld zone of a node. */
export interface FirewallZone {
  name: string;
  interfaces?: string[];
  services?: string[];
  /** "6443/tcp". */
  ports?: string[];
}

export interface NodeFirewallStatus {
  /** firewalld is active. */
  running?: boolean;
  defaultZone?: string;
  /** Hash of the k4all policy the node has. */
  appliedHash?: string;
  observedAt?: string;
  zones?: FirewallZone[];
  /** What the k4all policy opens, as text ("6789-6790/tcp from 192.168.7.0/24"). */
  k4allPorts?: string[];
}

/** What LLDP says of the other end of a link. */
export interface InterfaceNeighbor {
  systemName?: string;
  portID?: string;
  portDescription?: string;
  /** The VLANs the switch port announces. */
  vlans?: number[];
}

/** One interface of a node (NodeConfig status.network.interfaces[]). */
export interface NodeInterface {
  name: string;
  /** ethernet, bond, vlan, ovs-bridge, ovs-interface or linux-bridge. */
  type: string;
  /** up or down. */
  state?: string;
  mac?: string;
  mtu?: number;
  /** Mb/s; 0 or absent when the link is down or the NIC does not say. */
  speedMbps?: number;
  /** address/prefix; IPv6 link-local ones left out. */
  addresses?: string[];
  dhcp?: boolean;
  /** The bond or the bridge the interface is a port of. */
  controller?: string;
  ports?: string[];
  bondMode?: string;
  /** Of a vlan interface, or the access tag of an OVS port. */
  vlan?: number;
  baseInterface?: string;
  neighbor?: InterfaceNeighbor;
  /** The NetworkBridge the interface belongs to (the bridge, its uplink, its bond). */
  bridge?: string;
  /** The ClusterNetwork whose node interface this is. */
  network?: string;
  /** The node reaches the cluster through it. */
  management?: boolean;
}

export interface NodeNetworkStatus {
  interfaces?: NodeInterface[];
  defaultRouteInterface?: string;
  defaultGateway?: string;
  dnsServers?: string[];
  observedAt?: string;
}

// ------------------------------------------------------------------------ Nodes

/** The part of a core/v1 Node the plugin reads. */
export interface NodeLike {
  metadata: ObjectMeta;
  spec?: { unschedulable?: boolean; taints?: { key: string; value?: string; effect?: string }[] };
  status?: {
    addresses?: { type: string; address: string }[];
    conditions?: Condition[];
    /** cpu, memory, hugepages-1Gi, hugepages-2Mi, pods as quantities ("8", "16303412Ki"). */
    capacity?: Record<string, string>;
    allocatable?: Record<string, string>;
    nodeInfo?: {
      kubeletVersion?: string;
      osImage?: string;
      containerRuntimeVersion?: string;
      kernelVersion?: string;
      architecture?: string;
    };
  };
}

// --------------------------------------------------------------- ClusterUpgrade

/** The only ClusterUpgrade; k4all-operator (v0.4.0+) creates it with an empty spec. */
export const CLUSTER_UPGRADE_NAME = 'k4all';
/** On the ClusterUpgrade: retry the nodes whose hop failed. The operator removes it. */
export const RETRY_ANNOTATION = 'k4all.magesgate.com/retry';
/**
 * On the ClusterUpgrade, the ids of remediation records (status.remediations
 * [].id), comma-separated: retry those records only (operator v0.7.1,
 * gpillon/k4all-operator#100). The operator removes it after the reconcile
 * that read it; an older one ignores it and never removes it.
 */
export const RETRY_REMEDIATION_ANNOTATION = 'k4all.magesgate.com/retry-remediation';
/**
 * On the ClusterUpgrade, any value: check the readiness again now, with
 * dry-run evictions (operator v0.7.0). The operator removes it after the check.
 */
export const CHECK_READINESS_ANNOTATION = 'k4all.magesgate.com/check-readiness';
/**
 * On the ClusterUpgrade, a remediation record id or "all": restore those
 * records now, for a node that will not come back (operator v0.7.0). The
 * operator removes it.
 */
export const RESTORE_ANNOTATION = 'k4all.magesgate.com/restore';
export const RESTORE_ALL = 'all';
/** The graph k4all-upgrade reads on the nodes, used when spec.graphUrl is empty. */
export const DEFAULT_UPGRADE_GRAPH_URL =
  'https://github.com/gpillon/k4all/releases/latest/download/upgrade-graph.json';

/** Node annotations of the protocol between k4all-operator and k4all-upgrade. */
export const NODE_RELEASE_ANNOTATION = 'k4all.magesgate.com/release';
export const NODE_TYPE_ANNOTATION = 'k4all.magesgate.com/node-type';
export const NODE_UPGRADE_PHASE_ANNOTATION = 'k4all.magesgate.com/upgrade-phase';
export const NODE_UPGRADE_MESSAGE_ANNOTATION = 'k4all.magesgate.com/upgrade-message';
export const NODE_UPGRADE_TARGET_ANNOTATION = 'k4all.magesgate.com/upgrade-target';
export const NODE_UPGRADE_REASON_ANNOTATION = 'k4all.magesgate.com/upgrade-reason';

export type ClusterUpgradePhase = 'Idle' | 'Paused' | 'Progressing' | 'Succeeded' | 'Failed';
export type HopPhase = 'Done' | 'InProgress' | 'Pending';
export type NodeUpgradePhase = 'Pending' | 'Draining' | 'Upgrading' | 'Done' | 'Failed';

/**
 * Why a node failed, or what the upgrade waits for on it. Retry (the retry
 * annotation) acts on DrainTimeout and Abandoned only; a HOLD (HostHold,
 * TargetRejected, RollbackRebooted) goes on once resumed on the node;
 * NodeNotReady is not a failure.
 */
export type NodeUpgradeReason =
  | 'DrainTimeout'
  | 'HostHold'
  | 'Abandoned'
  | 'TargetRejected'
  | 'RollbackRebooted'
  | 'NodeNotReady'
  // operator v0.7.0
  | 'DrainBlocked'
  | 'WaitingForApproval'
  | 'Remediating'
  | 'Restoring'
  | 'RestoreFailed';

/** ClusterUpgrade condition types (k4all-operator v0.4.0). */
export const CONDITION_GRAPH_AVAILABLE = 'GraphAvailable';
export const CONDITION_PROGRESSING = 'Progressing';
export const CONDITION_SUCCEEDED = 'Succeeded';
export const CONDITION_FAILED = 'Failed';
/**
 * True while the next node waits on a blocker or an answer (operator
 * v0.7.0); reason DrainBlocked, WaitingForApproval, Remediating, Restoring,
 * RestoreFailed or CephNotHealthy.
 */
export const CONDITION_BLOCKED = 'Blocked';
/** True while an embedded readiness rule does not compile or fails (operator v0.7.0). */
export const CONDITION_RULES_INVALID = 'RulesInvalid';

export interface DrainSpec {
  /** Minutes to wait for the evictions (default 30). */
  timeoutMinutes?: number;
  /** Run the hop anyway when the drain times out. */
  continueOnTimeout?: boolean;
  /** Wait for an answer (an approval) also for findings that only disrupt (operator v0.7.0). */
  confirmDisruptions?: boolean;
}

export interface ClusterUpgradeSpec {
  /** Release to bring every node to; empty means none. Lowering or clearing stops after the current node. */
  targetRelease?: string;
  /** Upgrade graph; empty means the k4all release graph on GitHub. */
  graphUrl?: string;
  /** Stops the upgrade before the next node. */
  paused?: boolean;
  drain?: DrainSpec;
  /**
   * Answers to the remediations of the readiness report (operator v0.7.0).
   * One for another release than targetRelease is ignored.
   */
  approvals?: RemediationApproval[];
}

// ------------------------------------------- Readiness and remediations (v0.7.0)

/** Names an object of any kind; group "" is the core group, namespace "" a cluster-scoped object. */
export interface ObjectRef {
  group?: string;
  kind: string;
  namespace?: string;
  name: string;
}

/** auto: applied without asking (autoAllowed entries only); ask: once approved; off: report only. */
export type RemediationMode = 'auto' | 'ask' | 'off';
export type FindingSeverity = 'Blocks' | 'Disrupts' | 'Info';
export type RemediationRisk = 'None' | 'Downtime';
/** Apply runs the remediation; Accept goes on without it. Left out: Apply. */
export type ApprovalDecision = 'Apply' | 'Accept';
export type RemediationTrigger = 'approval' | 'auto';
export type RemediationPhase =
  | 'Applying'
  | 'Applied'
  | 'Restoring'
  | 'Restored'
  | 'Superseded'
  | 'Failed';

/** A remediation a finding offers, for one object. */
export interface RemediationOption {
  remediation: string;
  target: ObjectRef;
  /** The mode in effect: ClusterConfig spec.upgrades.remediations, else the catalog default. */
  mode: RemediationMode | string;
  risk: RemediationRisk | string;
  summary?: string;
}

/** One thing the readiness check found. */
export interface Finding {
  severity: FindingSeverity | string;
  /** PDBNeverAllows, CNPGSingleInstance, VMShutdown, ...: no enum, kinds come with rules. */
  kind: string;
  object: ObjectRef;
  /** The object's uid, when its drain loses it for good (operator v0.9.0): for the uid of its Accept. */
  uid?: string;
  message?: string;
  remediations?: RemediationOption[];
  /** Objects folded into an aggregated finding (Info). */
  count?: number;
}

export interface ReadinessSummary {
  blocks?: number;
  disrupts?: number;
  info?: number;
  /** VMs that shut down at least once in a hop. */
  vmShutdowns?: number;
  /** Of those, the VMs that start again only when their node is back. */
  vmsDownUntilNodeBack?: number;
}

export interface NodeReadiness {
  name: string;
  summary?: ReadinessSummary;
  /** What this node's drain and reboot would do, Blocks first. */
  findings?: Finding[];
  /** Findings left out over the cap (Info first). */
  truncated?: number;
}

/** What each node's drain and reboot would do now. */
export interface ReadinessReport {
  checkedAt?: string;
  /** targetRelease, else the newest of availableReleases. */
  release?: string;
  /** Hops of the path to release: every hop drains and reboots every node. */
  hops?: number;
  /** This check sent dry-run evictions. */
  dryRun?: boolean;
  summary?: ReadinessSummary;
  /** The report in one sentence. */
  message?: string;
  /** Findings about the whole cluster (Ceph health, nodes not Ready). */
  cluster?: Finding[];
  /** One entry per node, in upgrade order. */
  nodes?: NodeReadiness[];
}

/** A person's answer to one remediation of one object, for one upgrade. */
export interface RemediationApproval {
  remediation: string;
  target: ObjectRef;
  /** Only for this node's drain; empty: every node of the upgrade. */
  node?: string;
  decision?: ApprovalDecision | string;
  /** The object that an Accept is for, and no other one of its name (operator v0.9.0). */
  uid?: string;
  /** The targetRelease it was given for. */
  release: string;
}

/** The same answer for the node-settings rollout, bound to status.nodes.settingsHash. */
export interface NodeRolloutApproval {
  remediation: string;
  target: ObjectRef;
  node?: string;
  decision?: ApprovalDecision | string;
  uid?: string;
  /** 16 hex digits: the status.nodes.settingsHash it was given for. */
  settingsHash: string;
}

/** What k4all changed on an object for a drain and must put back (a view of the target's annotation). */
export interface RemediationRecordStatus {
  /** rm- and a short hash of remediation, target, node and hop. */
  id: string;
  remediation: string;
  target: ObjectRef;
  /** The node whose drain it was applied for. */
  node: string;
  /** The hop's release, or the node-settings rollout's change. */
  hop: string;
  by: RemediationTrigger | string;
  phase: RemediationPhase | string;
  appliedAt?: string;
  /** What k4all changed, or why it failed. */
  message?: string;
}

export interface Hop {
  release: string;
  kind?: 'minor' | 'patch' | string;
  /**
   * The cluster step of a path, always its last one (operator v0.8.0): the
   * bootstrap node applies the release's manifest, no node reboots. Its kind
   * is patch.
   */
  clusterPatch?: boolean;
  phase: HopPhase | string;
  /** When the hop became InProgress. */
  startedAt?: string;
  /** When every node had run it. */
  completedAt?: string;
}

export interface ReleaseInfo {
  version: string;
  kind?: 'minor' | 'patch' | string;
  /** kubelet version in the image, e.g. "1.36.4". */
  kubernetes?: string;
  fedora?: number;
  notes?: string;
  /** The oldest release that may switch straight to this one. */
  minFrom?: string;
  /** CRI-O minor of the image. */
  crio?: string;
  /**
   * A cluster patch (operator v0.8.0): it changes the cluster's components
   * and has no OS image, so no node drains or reboots for it. Its kind is patch.
   */
  clusterPatch?: boolean;
  /**
   * Only in availableReleases: the hops from the nodes' release to this
   * release, as the operator plans them, then the cluster patch itself when
   * the release is one; empty when the graph has no way there.
   */
  path?: string[];
}

export interface NodeUpgradeStatus {
  name: string;
  /** bootstrap, control or worker: the upgrade order. */
  role?: string;
  /** Release the node runs (its last committed release). */
  release?: string;
  phase: NodeUpgradePhase | string;
  /** k4all-upgrade's phase on the node: PREFLIGHT ... COMMIT, HOLD, ABANDONED. */
  hostPhase?: string;
  message?: string;
  reason?: NodeUpgradeReason | string;
  /** When the operator cordoned the node for the current hop; a retry starts it over. */
  drainStartedAt?: string;
  /** When the operator started the node's latest hop (its cordon). */
  startedAt?: string;
  /** When the node finished its latest hop. */
  completedAt?: string;
  /** What holds this node now: findings that block, or that wait for an answer (operator v0.7.0). */
  blockers?: Finding[];
}

export interface ClusterUpgradeStatus {
  phase?: ClusterUpgradePhase | string;
  message?: string;
  /**
   * The cluster's release: the one whose manifest it last synced, a cluster
   * patch included. Before operator v0.8.0, the oldest release among the nodes.
   */
  currentRelease?: string;
  /** The oldest release among the nodes, their OS image; hops start from it (operator v0.8.0). */
  nodeRelease?: string;
  /** The graph's entry for currentRelease (Kubernetes, CRI-O, Fedora). */
  currentReleaseInfo?: ReleaseInfo;
  /** Release of the hop in progress. */
  currentHop?: string;
  path?: Hop[];
  /** Releases newer than currentRelease that targetRelease can name, oldest first. */
  availableReleases?: ReleaseInfo[];
  nodes?: NodeUpgradeStatus[];
  graphUrl?: string;
  observedGeneration?: number;
  conditions?: Condition[];
  /** What each node's drain and reboot would do now (operator v0.7.0). */
  readiness?: ReadinessReport;
  /** What k4all changed on other objects for a drain and must put back (operator v0.7.0). */
  remediations?: RemediationRecordStatus[];
}

export interface ClusterUpgradeObject {
  apiVersion?: string;
  kind?: string;
  metadata: ObjectMeta;
  spec?: ClusterUpgradeSpec;
  status?: ClusterUpgradeStatus;
}

// ------------------------------------------------- Other APIs the pages read

/** The part of a KubeVirt CR (kubevirt.io/v1) the virtualization page reads. */
export interface KubeVirtLike {
  metadata: ObjectMeta & { namespace?: string };
  spec?: {
    configuration?: {
      developerConfiguration?: {
        featureGates?: string[];
        disabledFeatureGates?: string[];
        useEmulation?: boolean;
      };
      vmStateStorageClass?: string;
    };
  };
  status?: {
    observedKubeVirtVersion?: string;
    targetKubeVirtVersion?: string;
    phase?: string;
  };
}

/** The part of a StorageClass (storage.k8s.io/v1) the pages read. */
export interface StorageClassLike {
  metadata: ObjectMeta;
  provisioner?: string;
  volumeBindingMode?: string;
  parameters?: Record<string, string>;
  reclaimPolicy?: string;
  mountOptions?: string[];
}

/** The part of a CDI StorageProfile (cdi.kubevirt.io/v1beta1): the access modes a StorageClass offers. */
export interface StorageProfileLike {
  metadata: ObjectMeta;
  status?: {
    claimPropertySets?: { accessModes?: string[]; volumeMode?: string }[];
  };
}

/** One entry of metadata.managedFields: who owns which fields. */
export interface ManagedFieldsEntry {
  manager?: string;
  operation?: string;
  subresource?: string;
  time?: string;
  fieldsV1?: Record<string, unknown>;
}

/** The part of a CephCluster (ceph.rook.io/v1) the storage page reads. */
export interface CephClusterLike {
  apiVersion?: string;
  kind?: string;
  metadata: ObjectMeta & { namespace?: string; managedFields?: ManagedFieldsEntry[] };
  spec?: {
    /** Day-2, the admins' (Cairn): k4all seeds it once and never owns it. */
    crashCollector?: { disable?: boolean; daysToRetain?: number };
    monitoring?: { enabled?: boolean };
    labels?: Record<string, Record<string, string>>;
    storage?: {
      useAllNodes?: boolean;
      useAllDevices?: boolean;
      deviceFilter?: string;
      nodes?: { name: string; devices?: { name: string }[] }[];
    };
  };
  status?: { phase?: string; message?: string; state?: string; ceph?: { health?: string } };
}
