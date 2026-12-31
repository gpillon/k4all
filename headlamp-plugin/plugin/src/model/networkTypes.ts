/*
 * TypeScript mirror of the node network API of k4all-operator v0.7.5
 * (api/v1alpha1/network_types.go): NetworkBridge, ClusterNetwork and
 * NetworkTest, all cluster-scoped in k4all.magesgate.com/v1alpha1. The
 * interface inventory (NodeConfig status.network) is in types.ts, with the
 * NodeConfig. The parts of nmstate's and Multus' objects the Network page
 * reads are here too.
 */

import { Condition, K4ALL_GROUP_VERSION, ObjectMeta } from './types';

export const NETWORK_BRIDGES = 'networkbridges';
export const CLUSTER_NETWORKS = 'clusternetworks';
export const NETWORK_TESTS = 'networktests';

export const FIREWALL_RULES = 'firewallrules';

export type NetworkResource =
  | typeof NETWORK_BRIDGES
  | typeof CLUSTER_NETWORKS
  | typeof NETWORK_TESTS
  | typeof FIREWALL_RULES;

export const NETWORK_KIND: Record<NetworkResource, string> = {
  networkbridges: 'NetworkBridge',
  clusternetworks: 'ClusterNetwork',
  networktests: 'NetworkTest',
  firewallrules: 'FirewallRule',
};

export const NETWORK_API_VERSION = K4ALL_GROUP_VERSION;

/** Set with a create or a spec change: confirm within this Go duration (30s to 30m), or it is undone. */
export const CONFIRM_TIMEOUT_ANNOTATION = 'network.k4all.magesgate.com/confirm-timeout';
/** Confirms a change: the metadata.generation that is kept. */
export const CONFIRMED_GENERATION_ANNOTATION = 'network.k4all.magesgate.com/confirmed-generation';
/** The operator's: the spec, as JSON, of the last confirmed generation. */
export const LAST_CONFIRMED_SPEC_ANNOTATION = 'network.k4all.magesgate.com/last-confirmed-spec';
/** On what the operator makes from bridges and networks (NNCPs, NADs, test pods). */
export const NETWORK_MANAGED_LABEL = 'network.k4all.magesgate.com/managed';

/**
 * The main bridge: the one on the nodes' main interface. The name is fixed,
 * the scripts of the nodes know it. The installation makes it with no
 * NetworkBridge; one made by hand for it is Adopted, and k4all leaves the
 * bridge as it is. On a cluster installed without it, the NetworkBridge of
 * this name makes it, and it is a bridge as any other.
 */
export const MAIN_BRIDGE_NAME = 'ovs-bridge';

// --------------------------------------------------- names the operator sets
//
// The names of k4all-operator (api/v1alpha1/network_types.go,
// firewall_types.go), here and only here. It may add reasons: a reason not
// listed here still renders (reasonLook in network.ts).

/**
 * status.nodes[].reason of a bridge or a network: why a node is where it
 * is (NetworkReason*). The page picks a node's icon and label by it; the
 * message is still shown as the operator words it.
 */
export const NODE_REASONS = {
  /** Outside the node selector (Skipped); Applying or Failed: it left it, and the object is being removed there. */
  outsideSelector: 'OutsideSelector',
  /** A network has no address for the node (Skipped); Applying: it lost it, and its interface is being removed. */
  noAddress: 'NoAddress',
  /** The object is being deleted, and removed from the node. */
  removing: 'Removing',
  /** The bridge was on the node before k4all managed it. */
  adopted: 'Adopted',
  /**
   * The node has the bridge of k4all's installation, and k4all takes it over
   * when the node's turn comes (phase Adopted, an operator that has the
   * take-over). Adopted alone is then a bridge k4all did not make there.
   */
  waitsForTakeOver: 'WaitsForTakeOver',
  /** nmstate has not reported the node's network. */
  unreported: 'Unreported',
  /** nmstate is not installed on the cluster. */
  noNmstate: 'NoNmstate',
  /** The node is not ready: it gets the change once it is back. */
  notReady: 'NotReady',
  /** The bridge waits for Cilium to name it among its devices before it takes the node's address. */
  waitsForCilium: 'WaitsForCilium',
  /** k4all restarts the node's Cilium agent, which then knows the bridge; the address moves next. */
  restartsCilium: 'RestartsCilium',
  /** The Cilium agent k4all restarted was not ready in time: the rollout stopped, no address moved there. */
  ciliumNotReady: 'CiliumNotReady',
  /** The network waits for its bridge on the node. */
  waitsForBridge: 'WaitsForBridge',
  /** Another node goes first. */
  waitsForTurn: 'WaitsForTurn',
  /** An upgrade hop or a node-settings step changes a node now. */
  nodesBusy: 'NodesBusy',
  /** The rollout stopped at another node, where the change failed. */
  stoppedByFailure: 'StoppedByFailure',
  /** nmstate applies the change now. */
  applying: 'Applying',
  /** nmstate failed the change, or rolled the node back. */
  applyFailed: 'ApplyFailed',
  /** The node stopped answering while nmstate applied its change. */
  lost: 'Lost',
  /** nmstate did not finish in time. */
  timeout: 'Timeout',
  /** The spec cannot be made on the node, which never had it. */
  unplannable: 'Unplannable',
  /** The spec cannot be made on the node, which keeps what it has. */
  keepsCurrent: 'KeepsCurrent',
  /** The node has an interface of the name that k4all did not make. */
  nameTaken: 'NameTaken',
  /** The bridge carries the node's addresses and has no single uplink to give them back to. */
  stuck: 'Stuck',
  /** The API address of this control plane cannot follow the main address: nothing changed there. */
  vipRefused: 'VIPRefused',
  /** The main address moves, and the API address with it. */
  movesVIP: 'MovesVIP',
  /** The main address moved, and the API address did not follow in time. */
  vipNotMoved: 'VIPNotMoved',
} as const;
export type NodeReason = (typeof NODE_REASONS)[keyof typeof NODE_REASONS];

/** status.nodes[].reason of a FirewallRule (FirewallReason*). */
export const FIREWALL_REASONS = {
  /** Outside the rule's node selector (Skipped). */
  outsideSelector: 'OutsideSelector',
  notReady: 'NotReady',
  /** The node's firewall has not been read yet. */
  unread: 'Unread',
  /** The node's firewall could not be read. */
  readFailed: 'ReadFailed',
  /** firewalld does not run there: every port is open. */
  notEnforced: 'NotEnforced',
  applying: 'Applying',
  /** Open now, not yet in the permanent configuration. */
  notPermanent: 'NotPermanent',
  waitsForTurn: 'WaitsForTurn',
  /** With the change the node lost the API server: it was taken back. */
  checkFailed: 'CheckFailed',
  /** The node did not reach the API server before the change: nothing changed. */
  unchecked: 'Unchecked',
  /** The running firewall has changes a reload would drop: nothing changed. */
  unsaved: 'Unsaved',
  /** Another change ran on the node: this one did not start, or is not what was asked. */
  busy: 'Busy',
  /** firewalld refused the change. */
  refused: 'Refused',
} as const;
export type FirewallReason = (typeof FIREWALL_REASONS)[keyof typeof FIREWALL_REASONS];

/**
 * On a NetworkBridge, written by the admin from the page: "Cilium names
 * this bridge among its devices, and its agents restarted since". For a
 * Cilium that k4all does not manage, where the operator cannot tell; it
 * then lets the bridge take the nodes' address.
 */
export const CILIUM_DEVICE_ADDED_ANNOTATION = 'network.k4all.magesgate.com/cilium-device-added';
/** The value the page writes in CILIUM_DEVICE_ADDED_ANNOTATION. */
export const CILIUM_DEVICE_ADDED_VALUE = 'true';

export type NetworkPhase =
  | 'Pending'
  | 'Applying'
  | 'Ready'
  | 'Failed'
  | 'RolledBack'
  | 'Skipped'
  | 'Adopted';

/** The roles consoles look networks up by. workload: VMs and pods attach to it (a workload network). */
export const KNOWN_ROLES = [
  'workload',
  'storage',
  'storage-replication',
  'migration',
  'backup',
] as const;

// ------------------------------------------------------------ node selector

/** The label every node has with its hostname: "chosen nodes" select on it. */
export const HOSTNAME_LABEL = 'kubernetes.io/hostname';

export type SelectorOperator = 'In' | 'NotIn' | 'Exists' | 'DoesNotExist';

export interface LabelSelectorRequirement {
  key: string;
  operator: SelectorOperator | string;
  values?: string[];
}

/**
 * A Kubernetes LabelSelector over the Node objects: matchLabels and
 * matchExpressions must all hold. Absent or empty: every node.
 */
export interface LabelSelector {
  matchLabels?: Record<string, string>;
  matchExpressions?: LabelSelectorRequirement[];
}

export const BOND_MODES = [
  'active-backup',
  '802.3ad',
  'balance-xor',
  'balance-tlb',
  'balance-alb',
] as const;
export type BondMode = (typeof BOND_MODES)[number];

// ---------------------------------------------------------------- bridge

export interface BridgeBond {
  mode?: BondMode | string;
  name?: string;
}

export interface BridgeUplink {
  defaultRoute?: boolean;
  interfaces?: string[];
  bond?: BridgeBond;
}

export interface BridgeNodeUplink {
  name: string;
  uplink: BridgeUplink;
}

export interface NetworkBridgeSpec {
  description?: string;
  /** The nodes that get the bridge. Absent or empty: every node. */
  nodeSelector?: LabelSelector;
  uplink?: BridgeUplink;
  nodes?: BridgeNodeUplink[];
  mtu?: number;
}

export interface NetworkConfirmation {
  generation: number;
  /**
   * Waiting (confirm before the deadline), Confirmed, Reverting (the spec
   * was put back as last confirmed, and the nodes are being taken back:
   * the message says which are not there yet), Reverted (the nodes have
   * the last confirmed configuration again) or RevertFailed (a node could
   * not be taken back, and none is at work: the message says which, why, and
   * what to do; operator v0.8.5).
   */
  state: 'Waiting' | 'Confirmed' | 'Reverting' | 'Reverted' | 'RevertFailed' | string;
  /** When the operator undoes the change; absent while it goes to the nodes. */
  deadline?: string;
  /**
   * When the rollout stopped before every node had the change. With a
   * deadline it stands still, and the deadline is the end of the time to
   * repair it; without one it goes on.
   */
  stoppedAt?: string;
  message?: string;
}

export interface BridgeNodeStatus {
  name: string;
  phase?: NetworkPhase | string;
  uplink?: string[];
  bond?: string;
  carriesNodeAddress?: boolean;
  /** Why the node is where it is (NODE_REASONS); absent with an older operator. */
  reason?: NodeReason | string;
  message?: string;
}

export interface NetworkBridgeStatus {
  observedGeneration?: number;
  phase?: NetworkPhase | string;
  message?: string;
  nodes?: BridgeNodeStatus[];
  confirmation?: NetworkConfirmation;
  conditions?: Condition[];
}

export interface NetworkBridgeObject {
  apiVersion?: string;
  kind?: string;
  metadata: ObjectMeta;
  spec?: NetworkBridgeSpec;
  status?: NetworkBridgeStatus;
}

// --------------------------------------------------------------- network

export interface NetworkNodeAddress {
  node: string;
  /** address/prefix. */
  address: string;
}

export interface NetworkNodeAccess {
  mode: 'Static' | 'DHCP' | string;
  addresses?: NetworkNodeAddress[];
}

export interface NetworkWorkloadAccess {
  enabled?: boolean;
  namespaces?: string[];
}

export interface ClusterNetworkSpec {
  description?: string;
  bridge: string;
  vlan?: number;
  mtu?: number;
  roles?: string[];
  cidr?: string;
  gateway?: string;
  nodeAccess?: NetworkNodeAccess;
  workloadAccess?: NetworkWorkloadAccess;
}

export interface NetworkNodeStatus {
  name: string;
  phase?: NetworkPhase | string;
  address?: string;
  /** Why the node is where it is (NODE_REASONS); absent with an older operator. */
  reason?: NodeReason | string;
  message?: string;
}

export interface NetworkAttachmentRef {
  namespace: string;
  name: string;
}

export interface ClusterNetworkStatus {
  observedGeneration?: number;
  phase?: NetworkPhase | string;
  message?: string;
  interfaceName?: string;
  nodes?: NetworkNodeStatus[];
  attachments?: NetworkAttachmentRef[];
  confirmation?: NetworkConfirmation;
  conditions?: Condition[];
}

export interface ClusterNetworkObject {
  apiVersion?: string;
  kind?: string;
  metadata: ObjectMeta;
  spec?: ClusterNetworkSpec;
  status?: ClusterNetworkStatus;
}

// ------------------------------------------------------------------ test

export type NetworkTestPhase = 'Pending' | 'Running' | 'Succeeded' | 'Failed' | 'Error';

export interface NetworkTestProbe {
  bridge?: string;
  interface?: string;
  vlan?: number;
  addresses?: NetworkNodeAddress[];
}

export interface NetworkTestSpec {
  network?: string;
  probe?: NetworkTestProbe;
  nodes?: string[];
  targets?: string[];
  mtu?: number;
}

export interface NetworkTestNode {
  name: string;
  interface?: string;
  address?: string;
  message?: string;
}

export interface NetworkTestResult {
  from: string;
  to: string;
  kind: 'node' | 'target' | string;
  address?: string;
  reachable: boolean;
  lossPercent?: number;
  rtt?: string;
  mtuOK?: boolean;
  mac?: string;
  message?: string;
}

export interface NetworkTestStatus {
  phase?: NetworkTestPhase | string;
  message?: string;
  startTime?: string;
  completionTime?: string;
  nodes?: NetworkTestNode[];
  results?: NetworkTestResult[];
}

export interface NetworkTestObject {
  apiVersion?: string;
  kind?: string;
  metadata: Omit<ObjectMeta, 'name'> & { name?: string; generateName?: string };
  spec?: NetworkTestSpec;
  status?: NetworkTestStatus;
}

// -------------------------------------------------------------- firewall

/** Who made a FirewallRule: a console marks its own. Rules made in the page have no such label. */
export const MANAGED_BY_LABEL = 'app.kubernetes.io/managed-by';

export type FirewallProtocol = 'TCP' | 'UDP' | 'SCTP';

export interface FirewallPort {
  port: number;
  /** A range port..endPort. */
  endPort?: number;
  /** Absent: TCP. */
  protocol?: FirewallProtocol | string;
}

export interface FirewallRuleSpec {
  description?: string;
  /** The nodes the ports open on. Absent or empty: every node. */
  nodeSelector?: LabelSelector;
  ports: FirewallPort[];
  /** CIDRs; absent: from anywhere. */
  sources?: string[];
  /** A ClusterNetwork: its cidr is added to sources. */
  network?: string;
}

export interface FirewallNodeStatus {
  name: string;
  /** Pending, Applying, Ready, Failed, Skipped or NotEnforced. */
  phase?: string;
  /** Why the node is where it is (FIREWALL_REASONS); absent with an older operator. */
  reason?: FirewallReason | string;
  message?: string;
}

export interface FirewallRuleStatus {
  observedGeneration?: number;
  phase?: string;
  message?: string;
  nodes?: FirewallNodeStatus[];
  conditions?: Condition[];
}

export interface FirewallRuleObject {
  apiVersion?: string;
  kind?: string;
  metadata: ObjectMeta;
  spec?: FirewallRuleSpec;
  status?: FirewallRuleStatus;
}

// ------------------------------------------------ nmstate and Multus objects

export interface NmstateIP {
  enabled?: boolean;
  dhcp?: boolean;
  autoconf?: boolean;
  address?: { ip: string; 'prefix-length': number }[];
}

/** One interface of nmstate's state (NodeNetworkState status.currentState.interfaces[]). */
export interface NmstateInterface {
  name: string;
  type?: string;
  state?: string;
  'mac-address'?: string;
  mtu?: number;
  controller?: string;
  ipv4?: NmstateIP;
  ipv6?: NmstateIP;
  ethernet?: { speed?: number };
  'link-aggregation'?: { mode?: string; port?: string[] };
  bridge?: { port?: { name: string; vlan?: { mode?: string; tag?: number } }[] };
  vlan?: { id?: number; 'base-iface'?: string };
  lldp?: { enabled?: boolean; neighbors?: Record<string, any>[][] };
}

export interface NodeNetworkStateObject {
  metadata: ObjectMeta;
  status?: {
    currentState?: {
      interfaces?: NmstateInterface[];
      routes?: {
        running?: {
          destination?: string;
          'next-hop-interface'?: string;
          'next-hop-address'?: string;
        }[];
      };
      'dns-resolver'?: { running?: { server?: string[] } };
    };
    lastSuccessfulUpdateTime?: string;
  };
}

/** A NodeNetworkConfigurationPolicy or one of its enactments. */
export interface NmstatePolicyObject {
  apiVersion?: string;
  kind?: string;
  metadata: ObjectMeta & { namespace?: string };
  spec?: Record<string, any>;
  status?: {
    conditions?: Condition[];
    /** Of an enactment. */
    desiredState?: unknown;
  };
}

export interface AttachmentDefinitionObject {
  apiVersion?: string;
  kind?: string;
  metadata: ObjectMeta & { namespace?: string };
  spec?: { config?: string };
}
