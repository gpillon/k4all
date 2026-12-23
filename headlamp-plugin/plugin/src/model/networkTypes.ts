/*
 * TypeScript mirror of the node network API of k4all-operator v0.8.0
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

/** The bridge features.ovsBridge makes on every node. */
export const LEGACY_BRIDGE_NAME = 'ovs-bridge';

// ------------------------------------------- names the operator settles
//
// The operator's names below are not final yet (k4all-operator's
// fix/network-followups): adjust them here, and only here.

/**
 * status.nodes[].reason of a bridge or a network: why a node is where it
 * is. The page picks a node's icon and label by it; the message is still
 * shown as the operator words it.
 */
export const NODE_REASONS = {
  /** The node left the node selector: the object is being removed from it. */
  outsideSelector: 'OutsideSelector',
  /** The node is not ready: it gets the change once it is back. */
  notReady: 'NotReady',
  /** nmstate has not reported the node's network. */
  unreported: 'Unreported',
  /** The bridge waits for Cilium to name it among its devices before it takes the node's address. */
  waitsForCilium: 'WaitsForCilium',
  /** The spec cannot be planned on the node: it keeps its current configuration. */
  keepsCurrent: 'KeepsCurrent',
  /** nmstate did not finish in time, or the node stopped answering: the rollout stopped there. */
  timeout: 'Timeout',
} as const;
export type NodeReason = (typeof NODE_REASONS)[keyof typeof NODE_REASONS];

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
   * the message says which are not there yet) or Reverted (the nodes have
   * the last confirmed configuration again).
   */
  state: 'Waiting' | 'Confirmed' | 'Reverting' | 'Reverted' | string;
  deadline?: string;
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
