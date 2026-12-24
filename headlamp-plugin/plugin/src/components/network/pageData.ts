/*
 * Everything the Network page shows, in one value: the lists, the
 * inventory, what the cluster supports and what the user may do. The page
 * builds it from its hooks (useNetworkPage); tests build it from fixtures.
 */

import type { NetworkPermissions } from '../../api/networkApi';
import { capabilities, operatorVersion } from '../../model/capabilities';
import { secondaryNetworksOn } from '../../model/cni';
import { buildInventory, NetworkSupport, networkSupport, NodeInventory } from '../../model/network';
import { CiliumInfo, ciliumOf } from '../../model/networkCilium';
import { isTestDone } from '../../model/networkTests';
import {
  ClusterNetworkObject,
  FirewallRuleObject,
  NetworkBridgeObject,
  NetworkTestObject,
  NodeNetworkStateObject,
} from '../../model/networkTypes';
import { natural, NodeInfo, nodeInfosOf } from '../../model/nodeSelection';
import {
  ClusterConfigObject,
  NodeConfigObject,
  NodeLike,
  ReleaseManifestObject,
} from '../../model/types';

export interface NetworkPageData {
  cc: ClusterConfigObject | null;
  /** The CNI the cluster runs, for the header. */
  cni?: string;
  /** Cilium, when it is the CNI: whether k4all manages it, and its namespace. */
  cilium?: CiliumInfo;
  /** The operator itself keeps a deleted bridge that something uses. */
  holdsBridgeInUse: boolean;
  /** Node names, in name order. */
  nodes: string[];
  /** The nodes with their labels, in name order: what node selectors match. */
  nodeInfos: NodeInfo[];
  /** node → its kind: bootstrap, control or worker (NodeConfig status.nodeType). */
  nodeKinds: Record<string, string>;
  nodeConfigs: NodeConfigObject[];
  bridges: NetworkBridgeObject[];
  networks: ClusterNetworkObject[];
  tests: NetworkTestObject[];
  firewallRules: FirewallRuleObject[];
  inventory: NodeInventory[];
  /** The inventory was read from nmstate by the page, not written by the operator. */
  fromNmstate: boolean;
  support: NetworkSupport;
  /** The lists have not answered yet. */
  loading: boolean;
  /** Secondary networks are on: NetworkAttachmentDefinitions can be made. */
  attachmentsAvailable: boolean;
  /** Bridges and networks can be changed: the kinds are served and the user may. */
  canEdit: boolean;
  canTest: boolean;
  canFirewall: boolean;
  perms: NetworkPermissions;
  /** Asks the lists again now. */
  refresh: () => void;
}

export interface NetworkPageInput {
  cc: ClusterConfigObject | null;
  rm: ReleaseManifestObject | null;
  nodes: NodeLike[];
  nodeConfigs: NodeConfigObject[];
  bridges: NetworkBridgeObject[] | null;
  networks: ClusterNetworkObject[] | null;
  tests: NetworkTestObject[] | null;
  firewallRules: FirewallRuleObject[] | null;
  /** true served, false 404, null not known yet. */
  served: {
    bridges: boolean | null;
    networks: boolean | null;
    tests: boolean | null;
    firewall: boolean | null;
    nmstate: boolean | null;
  };
  nodeNetworkStates: NodeNetworkStateObject[];
  perms: NetworkPermissions;
  refresh?: () => void;
}

/** Whether nmstate must be asked: a node has no inventory from the operator. */
export function needsNodeNetworkStates(
  nodes: NodeLike[],
  nodeConfigs: NodeConfigObject[]
): boolean {
  const have = new Set(
    nodeConfigs.filter(nc => nc.status?.network).map(nc => nc.status?.nodeName || nc.metadata.name)
  );
  return nodes.length === 0 ? have.size === 0 : nodes.some(n => !have.has(n.metadata.name));
}

/** Whether the lists should be asked more often: a change or a test is under way. */
export function isBusy(
  bridges: NetworkBridgeObject[],
  networks: ClusterNetworkObject[],
  tests: NetworkTestObject[],
  firewallRules: FirewallRuleObject[] = []
): boolean {
  const moving = (o: { status?: { phase?: string; confirmation?: { state?: string } } }) =>
    o.status?.phase === 'Applying' ||
    o.status?.phase === 'Pending' ||
    o.status?.phase === undefined ||
    o.status?.confirmation?.state === 'Waiting' ||
    o.status?.confirmation?.state === 'Reverting';
  return (
    bridges.some(moving) ||
    networks.some(moving) ||
    tests.some(t => !isTestDone(t)) ||
    firewallRules.some(r => r.status?.phase === 'Applying' || r.status?.phase === undefined)
  );
}

export function buildPageData(input: NetworkPageInput): NetworkPageData {
  const inventory = buildInventory(input.nodeConfigs, input.nodeNetworkStates, input.nodes);
  const support = networkSupport({
    bridgesServed: input.served.bridges,
    networksServed: input.served.networks,
    testsServed: input.served.tests,
    firewallServed: input.served.firewall,
    nmstateServed: input.served.nmstate,
    operatorVersion: operatorVersion(input.rm),
  });
  const names = new Set<string>([
    ...input.nodes.map(n => n.metadata.name),
    ...inventory.map(i => i.node),
  ]);
  const nodeKinds: Record<string, string> = {};
  for (const nc of input.nodeConfigs) {
    if (nc.status?.nodeType) {
      nodeKinds[nc.status.nodeName || nc.metadata.name] = nc.status.nodeType;
    }
  }
  const nodes = [...names].sort(natural);
  const cni = input.cc?.status?.activeCNI || input.cc?.spec?.networking?.cni?.type;
  return {
    cc: input.cc,
    cni,
    cilium: ciliumOf(cni, input.rm),
    holdsBridgeInUse: capabilities(input.rm).bridgeInUse,
    nodes,
    nodeInfos: nodeInfosOf(input.nodes, nodes),
    nodeKinds,
    nodeConfigs: input.nodeConfigs,
    bridges: input.bridges ?? [],
    networks: input.networks ?? [],
    tests: input.tests ?? [],
    firewallRules: input.firewallRules ?? [],
    inventory,
    fromNmstate: inventory.some(i => i.source === 'nmstate'),
    support,
    loading: input.served.bridges === null || input.served.networks === null,
    attachmentsAvailable: secondaryNetworksOn(input.cc),
    canEdit: support.manage && input.perms.edit,
    canTest: support.tests && input.perms.test,
    canFirewall: support.firewall && input.perms.firewall,
    perms: input.perms,
    refresh: input.refresh ?? (() => undefined),
  };
}

/** What the tabs can ask the page to open. */
export interface NetworkActions {
  newBridge: (nic?: string) => void;
  /** The bridge on the main interface, by its fixed name. */
  addMainBridge: () => void;
  editBridge: (name: string) => void;
  deleteBridge: (name: string) => void;
  newNetwork: (bridge?: string) => void;
  editNetwork: (name: string) => void;
  deleteNetwork: (name: string) => void;
  /** How to attach a VM or a pod to the network. */
  useNetwork: (name: string) => void;
  newTest: (on?: { network?: string; bridge?: string; iface?: string }) => void;
  openTab: (tab: string) => void;
}
