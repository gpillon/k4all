/*
 * The Network page's read side: the interface inventory of every node (from
 * NodeConfig status.network, or derived from nmstate's NodeNetworkState when
 * the operator does not write it yet), what a phase looks like, the changes
 * that wait for a confirmation, the bridges nobody describes (adopted), the
 * rows of the tables, the colour of a network, and whether the page can
 * manage anything on this cluster.
 */

import { CAPABILITY_RELEASE, CAPABILITY_SINCE } from './capabilities';
import { Tone } from './components';
import { parseCIDR, parseIP } from './net';
import {
  BridgeNodeStatus,
  BridgeUplink,
  ClusterNetworkObject,
  ClusterNetworkSpec,
  CONFIRM_TIMEOUT_ANNOTATION,
  CONFIRMED_GENERATION_ANNOTATION,
  LAST_CONFIRMED_SPEC_ANNOTATION,
  MAIN_BRIDGE_NAME,
  NetworkBridgeObject,
  NetworkConfirmation,
  NetworkNodeStatus,
  NmstateInterface,
  NODE_REASONS,
  NodeNetworkStateObject,
  NodeReason,
} from './networkTypes';
import { isEverySelector, NodeInfo, selectedNodes, whereText } from './nodeSelection';
import { sha256Hex } from './sha256';
import { InterfaceNeighbor, NodeConfigObject, NodeInterface, NodeLike } from './types';

// ------------------------------------------------------------- inventory

export interface NodeInventory {
  node: string;
  interfaces: NodeInterface[];
  defaultRouteInterface?: string;
  defaultGateway?: string;
  dnsServers: string[];
  observedAt?: string;
  /** Where it comes from: the operator's NodeConfig, or read here from nmstate. */
  source: 'nodeconfig' | 'nmstate';
}

/** The interface types the page draws; the rest (veth, tun, dummy...) is not the node's network. */
export const INVENTORY_TYPES = [
  'ethernet',
  'bond',
  'vlan',
  'ovs-bridge',
  'ovs-interface',
  'linux-bridge',
];

/**
 * Interfaces a CNI or the container runtime makes, by name: they are not the
 * node's own network, whichever CNI the cluster runs.
 */
const CNI_INTERFACE = [
  /^cali/,
  /^vxlan\.calico$/,
  /^tunl\d+$/,
  /^cilium_/,
  /^lxc/,
  /^flannel/,
  /^cni\d*$/,
  /^veth/,
  /^kube-ipvs\d+$/,
  /^nodelocaldns$/,
  /^docker\d+$/,
  /^podman\d+$/,
  /^ovs-system$/,
  /^br-int$/,
  /^genev_sys_/,
  /^vxlan_sys_/,
  /^lo$/,
  // The temporary interfaces of a NetworkTest.
  /^k4t/,
];

export function isCniInterface(name: string): boolean {
  return CNI_INTERFACE.some(re => re.test(name));
}

/**
 * An ethernet interface the node does not have, as the operator tells it:
 * NetworkManager remembers the veth a pod had for a moment, and nmstate lists
 * it without a MAC address.
 */
function isPhantom(i: NmstateInterface): boolean {
  return i.type === 'ethernet' && i.state !== 'up' && !i['mac-address'];
}

function nodeNameOf(nc: NodeConfigObject): string {
  return nc.status?.nodeName || nc.metadata.name;
}

/** The inventories the operator wrote (NodeConfig status.network), by node. */
export function inventoryFromNodeConfigs(nodeConfigs: NodeConfigObject[]): NodeInventory[] {
  return nodeConfigs
    .filter(nc => nc.status?.network)
    .map(nc => {
      const net = nc.status!.network!;
      return {
        node: nodeNameOf(nc),
        interfaces: net.interfaces ?? [],
        defaultRouteInterface: net.defaultRouteInterface,
        defaultGateway: net.defaultGateway,
        dnsServers: net.dnsServers ?? [],
        observedAt: net.observedAt,
        source: 'nodeconfig' as const,
      };
    });
}

function isLinkLocalV6(ip: string): boolean {
  return /^fe[89ab]/i.test(ip);
}

/** nmstate's LLDP neighbours are lists of TLVs; the first neighbour counts. */
function neighborOf(iface: NmstateInterface): InterfaceNeighbor | undefined {
  const tlvs = iface.lldp?.neighbors?.[0];
  if (!tlvs || tlvs.length === 0) {
    return undefined;
  }
  const out: InterfaceNeighbor = {};
  const vlans: number[] = [];
  for (const tlv of tlvs) {
    if (typeof tlv['system-name'] === 'string') {
      out.systemName = tlv['system-name'];
    }
    if (typeof tlv['port-id'] === 'string') {
      out.portID = tlv['port-id'];
    }
    if (typeof tlv['port-description'] === 'string') {
      out.portDescription = tlv['port-description'];
    }
    const list = tlv['ieee-802-1-vlans'];
    if (Array.isArray(list)) {
      for (const v of list) {
        if (typeof v?.vid === 'number') {
          vlans.push(v.vid);
        }
      }
    }
  }
  if (vlans.length) {
    out.vlans = vlans;
  }
  return out.systemName || out.portID || out.portDescription || out.vlans ? out : undefined;
}

/**
 * One node's inventory from its NodeNetworkState, shaped like the operator's:
 * the fallback while NodeConfig status.network does not exist. The CNI's own
 * interfaces are left out. Management is the interface with the node's
 * InternalIP, or else the one of the default route. The bridge and network
 * back-references are the operator's knowledge and stay empty.
 */
export function inventoryFromNodeNetworkState(
  nns: NodeNetworkStateObject,
  internalIPs: string[] = []
): NodeInventory {
  const state = nns.status?.currentState ?? {};
  const raw = (state.interfaces ?? []).filter(
    i => INVENTORY_TYPES.includes(i.type ?? '') && !isCniInterface(i.name) && !isPhantom(i)
  );
  const defaults = (state.routes?.running ?? []).filter(
    r => r.destination === '0.0.0.0/0' || r.destination === '::/0'
  );
  const defaultRoute = defaults.find(r => r.destination === '0.0.0.0/0') ?? defaults[0];
  // The controller of a port: nmstate says it on the port, or only on the bond or bridge.
  const controllerOf = new Map<string, string>();
  const accessTag = new Map<string, number>();
  for (const i of raw) {
    for (const p of i['link-aggregation']?.port ?? []) {
      controllerOf.set(p, i.name);
    }
    for (const p of i.bridge?.port ?? []) {
      // A bridge lists a port of its own name: its internal port (an ovs-interface).
      controllerOf.set(p.name, i.name);
      if (typeof p.vlan?.tag === 'number' && p.vlan.mode !== 'trunk') {
        accessTag.set(p.name, p.vlan.tag);
      }
    }
  }
  const interfaces = raw.map((i): NodeInterface => {
    const addresses = [...(i.ipv4?.address ?? []), ...(i.ipv6?.address ?? [])]
      .filter(a => !isLinkLocalV6(a.ip))
      .map(a => `${a.ip}/${a['prefix-length']}`);
    const ports =
      i.type === 'bond'
        ? i['link-aggregation']?.port
        : i.type === 'ovs-bridge' || i.type === 'linux-bridge'
        ? i.bridge?.port?.map(p => p.name)
        : undefined;
    const vlan = i.type === 'vlan' ? i.vlan?.id : accessTag.get(i.name);
    const out: NodeInterface = { name: i.name, type: i.type ?? 'unknown' };
    const set = <K extends keyof NodeInterface>(key: K, value: NodeInterface[K] | undefined) => {
      if (value !== undefined && value !== '' && !(Array.isArray(value) && value.length === 0)) {
        out[key] = value as NodeInterface[K];
      }
    };
    const isBridge = i.type === 'ovs-bridge' || i.type === 'linux-bridge';
    const controller = isBridge ? undefined : i.controller || controllerOf.get(i.name);
    set('state', i.state === 'up' ? 'up' : 'down');
    set('mac', i['mac-address']);
    set('mtu', i.mtu);
    set('speedMbps', i.ethernet?.speed && i.ethernet.speed > 0 ? i.ethernet.speed : undefined);
    set('addresses', addresses);
    // As the operator does: a static IPv4 address stays static next to an automatic IPv6.
    const dhcp = i.ipv4?.enabled
      ? i.ipv4.dhcp === true
      : addresses.length > 0 && (i.ipv6?.dhcp === true || i.ipv6?.autoconf === true);
    set('dhcp', dhcp || undefined);
    set('controller', controller);
    set('ports', ports);
    set('bondMode', i.type === 'bond' ? i['link-aggregation']?.mode : undefined);
    set('vlan', vlan);
    set('baseInterface', i.type === 'vlan' ? i.vlan?.['base-iface'] : undefined);
    set('neighbor', neighborOf(i));
    return out;
  });
  const hasNodeIP = (i: NodeInterface) =>
    (i.addresses ?? []).some(a => internalIPs.includes(a.split('/')[0]));
  const anyNodeIP = interfaces.some(hasNodeIP);
  for (const i of interfaces) {
    // As the operator does: the default route's interface, never the ovs-bridge entry itself.
    if (
      i.type !== 'ovs-bridge' &&
      (anyNodeIP ? hasNodeIP(i) : i.name === defaultRoute?.['next-hop-interface'])
    ) {
      i.management = true;
    }
  }
  return {
    node: nns.metadata.name,
    interfaces,
    defaultRouteInterface: defaultRoute?.['next-hop-interface'],
    defaultGateway: defaultRoute?.['next-hop-address'],
    dnsServers: state['dns-resolver']?.running?.server ?? [],
    observedAt: nns.status?.lastSuccessfulUpdateTime,
    source: 'nmstate',
  };
}

function internalIPsOf(node: NodeLike | undefined): string[] {
  return (node?.status?.addresses ?? []).filter(a => a.type === 'InternalIP').map(a => a.address);
}

/**
 * The inventory of every node, sorted by node name: the operator's where it
 * exists, else nmstate's. Nodes with neither have no entry.
 */
export function buildInventory(
  nodeConfigs: NodeConfigObject[],
  nodeNetworkStates: NodeNetworkStateObject[],
  nodes: NodeLike[]
): NodeInventory[] {
  const out = new Map<string, NodeInventory>();
  for (const inv of inventoryFromNodeConfigs(nodeConfigs)) {
    out.set(inv.node, inv);
  }
  for (const nns of nodeNetworkStates) {
    if (!out.has(nns.metadata.name)) {
      const node = nodes.find(n => n.metadata.name === nns.metadata.name);
      out.set(nns.metadata.name, inventoryFromNodeNetworkState(nns, internalIPsOf(node)));
    }
  }
  return [...out.values()].sort((a, b) => a.node.localeCompare(b.node));
}

/** The bond and bridge chain above an interface, nearest first. */
export function controllersOf(inv: NodeInventory, name: string): string[] {
  const out: string[] = [];
  let cur = inv.interfaces.find(i => i.name === name);
  while (cur?.controller && cur.controller !== cur.name && !out.includes(cur.controller)) {
    const next = cur.controller;
    out.push(next);
    cur = inv.interfaces.find(i => i.name === next);
  }
  return out;
}

/**
 * The node's main interface: the inventory marks it (the main address is
 * on it), or the default route goes through it. Never the ovs-bridge entry
 * itself, whose internal port of the same name is the interface. See
 * carriesManagement for the NICs and bonds under it.
 */
export function isMainInterface(inv: NodeInventory, iface: NodeInterface): boolean {
  return (
    iface.type !== 'ovs-bridge' && (!!iface.management || iface.name === inv.defaultRouteInterface)
  );
}

/**
 * A NIC nothing uses: no bond or bridge above it, no address, no VLAN
 * interface on it, and not the main interface.
 */
export function isFreeNic(inv: NodeInventory, iface: NodeInterface): boolean {
  return (
    iface.type === 'ethernet' &&
    !iface.controller &&
    !isMainInterface(inv, iface) &&
    !iface.bridge &&
    (iface.addresses ?? []).length === 0 &&
    !inv.interfaces.some(i => i.baseInterface === iface.name)
  );
}

/**
 * Whether the node reaches the cluster through this interface: it is the
 * main interface, or under the bond or bridge that is (or holds) it.
 */
export function carriesManagement(inv: NodeInventory, name: string): boolean {
  const named = inv.interfaces.filter(i => i.name === name);
  if (named.length === 0) {
    return false;
  }
  if (named.some(i => isMainInterface(inv, i))) {
    return true;
  }
  const above = controllersOf(inv, name);
  return inv.interfaces.some(
    i =>
      isMainInterface(inv, i) &&
      (above.includes(i.name) || (!!i.controller && above.includes(i.controller)))
  );
}

/** "10 Gb/s", "1 Gb/s", "100 Mb/s"; empty when unknown. */
export function speedText(mbps: number | undefined): string {
  if (!mbps || mbps <= 0) {
    return '';
  }
  if (mbps >= 1000) {
    const g = mbps / 1000;
    return `${Number.isInteger(g) ? g : g.toFixed(1)} Gb/s`;
  }
  return `${mbps} Mb/s`;
}

/** "sw-core-1 · Gi1/0/12": the switch and its port, as LLDP tells. */
export function neighborText(n: InterfaceNeighbor | undefined): string {
  if (!n) {
    return '';
  }
  return [n.systemName, n.portID || n.portDescription].filter(Boolean).join(' · ');
}

export const INTERFACE_TYPE_LABEL: Record<string, string> = {
  ethernet: 'NIC',
  bond: 'Bond',
  vlan: 'VLAN interface',
  'ovs-bridge': 'OVS bridge',
  'ovs-interface': 'OVS port',
  'linux-bridge': 'Linux bridge',
};

// ----------------------------------------------------------------- phases

export type ElementState =
  | 'up'
  | 'down'
  | 'applying'
  | 'failed'
  | 'rolledBack'
  | 'adopted'
  | 'waiting'
  | 'reverting'
  | 'pending'
  | 'skipped'
  | 'free';

export interface PhaseView {
  state: ElementState;
  label: string;
  tone: Tone;
  icon: string;
  busy?: boolean;
}

const PHASE_VIEW: Record<ElementState, Omit<PhaseView, 'state'>> = {
  up: { label: 'Up', tone: 'success', icon: 'mdi:check-circle-outline' },
  down: { label: 'Down', tone: 'neutral', icon: 'mdi:lan-disconnect' },
  applying: { label: 'Applying', tone: 'info', icon: 'mdi:sync', busy: true },
  failed: { label: 'Failed', tone: 'error', icon: 'mdi:alert-circle-outline' },
  rolledBack: { label: 'Rolled back', tone: 'warning', icon: 'mdi:undo-variant' },
  adopted: { label: 'Adopted', tone: 'neutral', icon: 'mdi:link-variant' },
  waiting: { label: 'Waiting for confirmation', tone: 'warning', icon: 'mdi:timer-sand' },
  reverting: { label: 'Being undone', tone: 'warning', icon: 'mdi:undo-variant', busy: true },
  pending: { label: 'Pending', tone: 'neutral', icon: 'mdi:timer-outline' },
  skipped: { label: 'Not on this node', tone: 'neutral', icon: 'mdi:minus' },
  free: { label: 'Free', tone: 'neutral', icon: 'mdi:plus-circle-outline' },
};

export function phaseViewOf(state: ElementState, label?: string): PhaseView {
  const view = PHASE_VIEW[state];
  return { state, ...view, label: label ?? view.label };
}

/**
 * How a bridge's or a network's phase reads, cluster-wide or on one node,
 * with where its confirmation is (confirmStateOf): a change that waits for
 * it says so while the phase is Ready; one being undone says so until it
 * fails or is done.
 */
export function phaseView(phase: string | undefined, confirm?: ConfirmState): PhaseView {
  const waiting = confirm === 'waiting';
  switch (phase) {
    case 'Failed':
      return phaseViewOf('failed');
    case 'RolledBack':
      return phaseViewOf('rolledBack');
  }
  if (confirm === 'reverting') {
    return phaseViewOf('reverting');
  }
  switch (phase) {
    case 'Applying':
      return phaseViewOf('applying');
    case 'Adopted':
      return waiting ? phaseViewOf('waiting') : phaseViewOf('adopted');
    case 'Skipped':
      return phaseViewOf('skipped');
    case 'Ready':
      return waiting ? phaseViewOf('waiting') : phaseViewOf('up', 'Ready');
    default:
      return phaseViewOf('pending');
  }
}

// ---------------------------------------------------------------- reasons

type NodeStatus = BridgeNodeStatus | NetworkNodeStatus;

/**
 * What the operator starts a node's message with when the node left the
 * node selector (network_status.go, bridgeOn), read only when the status
 * has no reason: an operator from before status.nodes[].reason.
 */
const OUTSIDE_SELECTOR_PREFIX = 'outside the nodeSelector';

/**
 * Why a node is where it is: the operator's reason. Without one (an older
 * operator) the message is read for the one reason the page counts by, a
 * node outside the node selector; nothing else is guessed from the words.
 * A reason the page does not know is returned as it is.
 */
export function nodeReasonOf(n: NodeStatus): string | undefined {
  if (n.reason) {
    return n.reason;
  }
  return n.message?.startsWith(OUTSIDE_SELECTOR_PREFIX) ? NODE_REASONS.outsideSelector : undefined;
}

/** A node's reason as the page shows it: a few words and an icon. */
export interface ReasonView {
  /** "waits for Cilium": after the phase, "Pending · waits for Cilium". */
  label: string;
  icon: string;
}

export const REASON_VIEW: Record<NodeReason, ReasonView> = {
  OutsideSelector: { label: 'outside its nodes', icon: 'mdi:arrow-right-bold-box-outline' },
  NoAddress: { label: 'no address for the node', icon: 'mdi:ip-network-outline' },
  Removing: { label: 'being removed', icon: 'mdi:delete-outline' },
  Adopted: { label: 'there before k4all', icon: 'mdi:link-variant' },
  WaitsForTakeOver: { label: 'waits until k4all takes it over', icon: 'mdi:timer-sand' },
  Unreported: { label: 'not reported by nmstate', icon: 'mdi:help-circle-outline' },
  NoNmstate: { label: 'nmstate is not installed', icon: 'mdi:package-variant-closed-remove' },
  NotReady: { label: 'node not ready', icon: 'mdi:server-off' },
  WaitsForCilium: { label: 'waits for Cilium', icon: 'mdi:timer-sand' },
  RestartsCilium: { label: 'restarts the Cilium agent', icon: 'mdi:restart' },
  CiliumNotReady: { label: 'Cilium agent did not come back', icon: 'mdi:restart-alert' },
  WaitsForBridge: { label: 'waits for its bridge', icon: 'mdi:bridge' },
  WaitsForTurn: { label: 'waits for its turn', icon: 'mdi:format-list-numbered' },
  NodesBusy: { label: 'nodes busy', icon: 'mdi:progress-wrench' },
  StoppedByFailure: { label: 'rollout stopped', icon: 'mdi:hand-back-left-outline' },
  Applying: { label: 'being applied', icon: 'mdi:sync' },
  ApplyFailed: { label: 'nmstate could not apply it', icon: 'mdi:alert-circle-outline' },
  Lost: { label: 'node stopped answering', icon: 'mdi:lan-disconnect' },
  Timeout: { label: 'nmstate did not finish', icon: 'mdi:clock-alert-outline' },
  Unplannable: { label: 'cannot be made there', icon: 'mdi:close-circle-outline' },
  KeepsCurrent: { label: 'keeps its configuration', icon: 'mdi:pause-circle-outline' },
  NameTaken: { label: 'name taken', icon: 'mdi:tag-outline' },
  Stuck: { label: 'cannot give the address back', icon: 'mdi:lock-outline' },
  VIPRefused: { label: 'API address cannot follow', icon: 'mdi:close-circle-outline' },
  MovesVIP: { label: 'moves the API address', icon: 'mdi:swap-horizontal' },
  VIPNotMoved: { label: 'API address did not follow', icon: 'mdi:alert-octagon-outline' },
};

/** The view of a reason in a table of them; undefined for none or an unknown one. */
export function reasonView(
  reason: string | undefined,
  views: Record<string, ReasonView> = REASON_VIEW
): ReasonView | undefined {
  return reason && Object.prototype.hasOwnProperty.call(views, reason) ? views[reason] : undefined;
}

/**
 * What marks a message with its reason: the reason's view, or for a reason
 * the page does not know (a newer operator) a neutral icon and the reason
 * as it is written. Undefined without a reason.
 */
export function reasonLook(
  reason: string | undefined,
  views?: Record<string, ReasonView>
): ReasonView | undefined {
  return reason
    ? reasonView(reason, views) ?? { label: reason, icon: 'mdi:information-outline' }
    : undefined;
}

/** Why the object goes away from a node, after "Being removed from node-3: ". */
const LEAVING_WHY = new Map<string | undefined, string>([
  [NODE_REASONS.outsideSelector, 'outside its nodes now'],
  [NODE_REASONS.noAddress, 'it has no address for the node now'],
  [NODE_REASONS.removing, ''],
]);

/**
 * A node the object is being removed from (Applying): it left the object's
 * node selector, a network has no address for it any more, or the object is
 * being deleted. Not a node of the rollout; Skipped, or gone from the
 * status, once done. A removal that failed is a failure, not a node leaving.
 */
export function isLeaving(n: NodeStatus): boolean {
  return n.phase === 'Applying' && LEAVING_WHY.has(nodeReasonOf(n));
}

/** "Being removed from node-3: outside its nodes now", one line per reason. */
export function leavingLines(nodes: NodeStatus[] | undefined): string[] {
  const leaving = (nodes ?? []).filter(isLeaving);
  return [...LEAVING_WHY].flatMap(([reason, why]) => {
    const names = leaving.filter(n => nodeReasonOf(n) === reason).map(n => n.name);
    return names.length === 0
      ? []
      : [`Being removed from ${names.join(', ')}${why ? `: ${why}` : ''}`];
  });
}

/**
 * How a bridge or a network reads on one node: its phase (phaseView), and,
 * while the node is not done, why, by the operator's reason: "Pending ·
 * waits for Cilium", with the reason's icon. A node that is done, or a
 * reason the page does not know, reads as its phase; an adopted one says
 * whether k4all takes the bridge over.
 */
export function nodePhaseView(
  status: NodeStatus | undefined,
  fallbackPhase: string | undefined,
  confirm?: ConfirmState
): PhaseView {
  const view = phaseView(status?.phase ?? fallbackPhase, confirm);
  const why = status ? reasonView(nodeReasonOf(status)) : undefined;
  const takenOver = view.state === 'adopted' && why === REASON_VIEW.WaitsForTakeOver;
  // "Applying · being applied" says nothing more.
  if (
    !why ||
    why === REASON_VIEW.Applying ||
    !(takenOver || ['pending', 'applying', 'failed', 'rolledBack'].includes(view.state))
  ) {
    return view;
  }
  return { ...view, label: `${view.label} · ${why.label}`, icon: why.icon };
}

// ---------------------------------------------------------------- rollout

/** A node of a rollout, with its reason (absent when the operator gives none). */
export interface RolloutNode {
  node: string;
  message?: string;
  reason?: string;
}

export interface Rollout {
  /** Nodes the object concerns (Skipped ones, and the ones it is leaving, left out). */
  total: number;
  ready: number;
  applying: string[];
  /** Nodes the object is being removed from (isLeaving). */
  removing: string[];
  /** The same, in lines that say why (leavingLines). */
  removingLines: string[];
  /** Failed or rolled back, with nmstate's message. */
  failed: (RolloutNode & { phase: string })[];
  /**
   * Nodes not done yet that say why, as the operator words it (not ready,
   * not reported by nmstate, waits for Cilium...): shown as they are, with
   * the icon of their reason.
   */
  notes: (RolloutNode & { message: string })[];
  /** "2/3 nodes". */
  text: string;
}

const DONE_OR_FAILED = ['Ready', 'Adopted', 'Failed', 'RolledBack'];

/** Where a rollout is, from the per-node statuses. */
export function rolloutOf(nodes: NodeStatus[] | undefined): Rollout {
  const concerned = (nodes ?? []).filter(n => n.phase !== 'Skipped' && !isLeaving(n));
  const ready = concerned.filter(n => n.phase === 'Ready' || n.phase === 'Adopted').length;
  const reason = (n: NodeStatus) => {
    const r = nodeReasonOf(n);
    return r ? { reason: r } : {};
  };
  return {
    total: concerned.length,
    ready,
    applying: concerned.filter(n => n.phase === 'Applying').map(n => n.name),
    removing: (nodes ?? []).filter(isLeaving).map(n => n.name),
    removingLines: leavingLines(nodes),
    failed: concerned
      .filter(n => n.phase === 'Failed' || n.phase === 'RolledBack')
      .map(n => ({ node: n.name, phase: n.phase!, message: n.message, ...reason(n) })),
    notes: concerned
      .filter(n => !DONE_OR_FAILED.includes(n.phase ?? '') && !!n.message)
      .map(n => ({ node: n.name, message: n.message!, ...reason(n) })),
    text: `${ready}/${concerned.length} node${concerned.length === 1 ? '' : 's'}`,
  };
}

// ----------------------------------------------------------- confirmation

export type ConfirmKind = 'networkbridges' | 'clusternetworks';

export interface PendingChange {
  resource: ConfirmKind;
  what: 'Bridge' | 'Network';
  name: string;
  /**
   * Waiting: on the nodes, confirm before the deadline or it is undone.
   * Applying: still rolling out; the timer has not started, and there is
   * nothing to keep yet. Stopped: the rollout stands still before every node
   * has the change, and at the deadline it is undone. Reverting: nobody kept
   * it, or the object is being deleted, and it is being undone on the nodes;
   * nothing to answer. RevertFailed: a node could not be taken back, and
   * upgrades wait for a person.
   */
  state: 'Waiting' | 'Applying' | 'Stopped' | 'Reverting' | 'RevertFailed';
  /** The generation to confirm; RevertFailed: the one the object has now. */
  generation?: number;
  deadline?: string;
  /** ms left; only while Waiting or Stopped. Never negative. */
  remainingMs?: number;
  /** Applying, Reverting: where the rollout is, from the per-node statuses. */
  rollout?: Rollout;
  /** The object was never confirmed: undoing it deletes it. */
  neverConfirmed: boolean;
  /**
   * The object is being deleted before the operator undid the change
   * ("Undo now" deletes an object never confirmed): no deadline passed.
   */
  deleted?: boolean;
  /** Reverting: its rollout stopped, and did not go on in time. */
  stopped?: boolean;
  /** RevertFailed: a person accepted the nodes as they are, for this generation. */
  accepted?: boolean;
  message?: string;
  phase?: string;
}

type Confirmable = {
  metadata: { generation?: number; deletionTimestamp?: string };
  status?: { confirmation?: NetworkConfirmation };
};

/** When the operator undoes the change unless it is kept or its rollout goes on: the deadline of a confirmation, as ms. */
function deadlineOf(obj: Confirmable): number | null {
  const confirmation = obj.status?.confirmation;
  if (
    !confirmation ||
    obj.metadata.deletionTimestamp ||
    confirmation.state !== 'Waiting' ||
    confirmation.generation !== obj.metadata.generation ||
    !confirmation.deadline
  ) {
    return null;
  }
  const at = Date.parse(confirmation.deadline);
  return Number.isNaN(at) ? null : at;
}

/** Where a change's confirmation is, when it is more than its phase says. */
export type ConfirmState = 'waiting' | 'reverting';

/**
 * waiting: the change waits for "Keep the change" (awaitsConfirmation).
 * reverting: nobody kept it, the operator put the last confirmed spec back
 * (or deletes an object never confirmed), and the nodes do not all have it
 * yet. On one node (node, its status), a node that has it again is not
 * reverting.
 */
export function confirmStateOf(
  obj: Confirmable,
  node?: { phase?: string }
): ConfirmState | undefined {
  if (awaitsConfirmation(obj)) {
    return 'waiting';
  }
  const back = node?.phase === 'Ready' || node?.phase === 'Adopted';
  return obj.status?.confirmation?.state === 'Reverting' && !back ? 'reverting' : undefined;
}

/**
 * The change of a bridge or a network waits for "Keep the change": the
 * operator's confirmation is about the object's current generation, waits,
 * and has a deadline. Without the deadline the change is still on its way
 * to the nodes (network_confirm.go): keeping it then would keep a change
 * that may still cut a node off. With stoppedAt the deadline is of a
 * rollout that stopped before every node had the change.
 */
export function awaitsConfirmation(obj: Confirmable): boolean {
  return deadlineOf(obj) !== null && !obj.status?.confirmation?.stoppedAt;
}

/**
 * The last sentence of the operator's message of an undo that failed, with the
 * ways on (wayOut in its network_confirm.go), until it has seen an Accept.
 */
const WAITS_FOR_A_PERSON = /\s*An upgrade waits for a person: [\s\S]*$/;

function pendingOf(
  resource: ConfirmKind,
  obj: NetworkBridgeObject | ClusterNetworkObject,
  now: number
): PendingChange | null {
  const confirmation = obj.status?.confirmation;
  const base = {
    resource,
    what: resource === 'networkbridges' ? ('Bridge' as const) : ('Network' as const),
    name: obj.metadata.name,
    phase: obj.status?.phase,
    neverConfirmed: !obj.metadata.annotations?.[LAST_CONFIRMED_SPEC_ANNOTATION],
  };
  if (confirmation?.state === 'Reverting') {
    return {
      ...base,
      state: 'Reverting',
      generation: confirmation.generation,
      rollout: rolloutOf(obj.status?.nodes),
      stopped: !!confirmation.stoppedAt,
      message: confirmation.message,
    };
  }
  if (confirmation?.state === 'RevertFailed') {
    // The operator counts an Accept for the generation the object has now
    // (acceptsNodes): the undo itself made a new one.
    const generation = obj.metadata.generation;
    const accepted =
      generation !== undefined &&
      obj.metadata.annotations?.[CONFIRMED_GENERATION_ANNOTATION] === String(generation);
    return {
      ...base,
      state: 'RevertFailed',
      generation,
      deleted: !!obj.metadata.deletionTimestamp,
      accepted,
      // Read right after the Accept, the message is still the one of before it.
      message: accepted
        ? confirmation.message?.replace(WAITS_FOR_A_PERSON, '')
        : confirmation.message,
    };
  }
  const at = deadlineOf(obj);
  if (at !== null) {
    return {
      ...base,
      state: confirmation!.stoppedAt ? 'Stopped' : 'Waiting',
      generation: confirmation!.generation,
      deadline: confirmation!.deadline,
      remainingMs: Math.max(0, at - now),
      message: confirmation!.message,
    };
  }
  const timeout = obj.metadata.annotations?.[CONFIRM_TIMEOUT_ANNOTATION];
  if (obj.metadata.deletionTimestamp) {
    // Being taken back, if it was not kept; else a plain deletion.
    return timeout
      ? { ...base, state: 'Reverting', deleted: true, rollout: rolloutOf(obj.status?.nodes) }
      : null;
  }
  // The change is on its way to the nodes; its timer starts when it is there:
  // the operator waits without a deadline, or has not seen this generation yet.
  const current = confirmation !== undefined && confirmation.generation === obj.metadata.generation;
  if ((current && confirmation!.state === 'Waiting') || (timeout && !current)) {
    return {
      ...base,
      state: 'Applying',
      generation: obj.metadata.generation,
      rollout: rolloutOf(obj.status?.nodes),
      // It stopped once: what happens if it does again.
      ...(current && confirmation!.stoppedAt ? { message: confirmation!.message } : {}),
    };
  }
  return null;
}

/**
 * What a rollout does with Cilium before a node's address moves onto a
 * bridge: the nodes whose agent k4all restarts now, and what the others
 * wait for, in the operator's words, the nodes with the same message
 * together.
 */
export function ciliumProgress(rollout: Rollout): { restarting: string[]; waits: string[] } {
  const waits = new Map<string, string[]>();
  for (const n of rollout.notes) {
    if (n.reason === NODE_REASONS.waitsForCilium) {
      waits.set(n.message, [...(waits.get(n.message) ?? []), n.node]);
    }
  }
  return {
    restarting: rollout.notes
      .filter(n => n.reason === NODE_REASONS.restartsCilium)
      .map(n => n.node),
    waits: [...waits].map(([message, nodes]) => `${nodes.join(', ')}: ${message}`),
  };
}

/** The changes that wait for "Keep the change", the most urgent first. */
export function pendingChanges(
  bridges: NetworkBridgeObject[],
  networks: ClusterNetworkObject[],
  now: number
): PendingChange[] {
  const out: PendingChange[] = [];
  for (const b of bridges) {
    const p = pendingOf('networkbridges', b, now);
    if (p) {
      out.push(p);
    }
  }
  for (const n of networks) {
    const p = pendingOf('clusternetworks', n, now);
    if (p) {
      out.push(p);
    }
  }
  const rank = (p: PendingChange) =>
    p.state === 'Waiting' || p.state === 'Stopped'
      ? p.remainingMs ?? Number.MAX_SAFE_INTEGER - 2
      : p.state === 'RevertFailed' && !p.accepted
      ? Number.MAX_SAFE_INTEGER - 1
      : Number.MAX_SAFE_INTEGER;
  return out.sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name));
}

/** "1:45", "0:07": what is left on a confirmation timer. */
export function countdownText(remainingMs: number): string {
  const s = Math.max(0, Math.ceil(remainingMs / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

// ------------------------------------------------------------ bridge rows

/** The longest name a Linux interface takes. */
export const INTERFACE_NAME_MAX = 15;

/**
 * An interface name as k4all-operator makes it (shortInterfaceName,
 * network_inventory.go): the name when it fits, else its first 9
 * characters without a trailing dash or dot, a dash and 5 of its SHA-256.
 */
export function shortInterfaceName(name: string): string {
  if (name.length <= INTERFACE_NAME_MAX) {
    return name;
  }
  return `${name.slice(0, 9).replace(/[-.]+$/, '')}-${sha256Hex(name).slice(0, 5)}`;
}

/** The bond k4all makes for a bridge's uplink: the name its spec gives, else bond-<bridge>. */
export function bondNameOf(bridge: string, uplink: BridgeUplink | undefined): string {
  return uplink?.bond?.name || shortInterfaceName(`bond-${bridge}`);
}

/** The uplink a bridge has on a node: the node's entry in spec.nodes, else spec.uplink. */
export function effectiveUplink(
  bridge: { spec?: NetworkBridgeObject['spec'] },
  node: string
): BridgeUplink | undefined {
  return bridge.spec?.nodes?.find(n => n.name === node)?.uplink ?? bridge.spec?.uplink;
}

/** The mode of a bond whose spec names none, as the operator makes it (defaultBondMode). */
export const DEFAULT_BOND_MODE = 'active-backup';

export const BOND_MODE_HELP: Record<string, { label: string; short: string; help: string }> = {
  'active-backup': {
    label: 'Active-backup',
    short: 'active-backup',
    help: 'One NIC carries the traffic, the other takes over when it fails. Nothing to set on the switch.',
  },
  '802.3ad': {
    label: 'LACP (802.3ad)',
    short: 'LACP',
    help: 'Both NICs carry traffic. The switch ports must be an LACP group.',
  },
  'balance-xor': {
    label: 'Balance XOR',
    short: 'balance-xor',
    help: 'Both NICs carry traffic. The switch ports must be a static group (no LACP).',
  },
  'balance-tlb': {
    label: 'Balance TLB',
    short: 'balance-tlb',
    help: 'Outgoing traffic is spread over the NICs. Nothing to set on the switch.',
  },
  'balance-alb': {
    label: 'Balance ALB',
    short: 'balance-alb',
    help: 'Outgoing and incoming traffic are spread over the NICs. Nothing to set on the switch.',
  },
};

/** A bond mode, short: "LACP", "active-backup"; the mode itself when unknown. */
export function bondModeText(mode: string | undefined): string {
  return mode ? BOND_MODE_HELP[mode]?.short ?? mode : 'unknown mode';
}

/**
 * NICs in words, with the bond over them when there is one:
 * "eno2 + eno3 (bond-br-data, LACP)", "eno2", "no uplink". Every uplink
 * the page writes goes through here.
 */
export function nicsText(nics: string[], bond?: { name: string; mode?: string }): string {
  if (nics.length === 0) {
    return 'no uplink';
  }
  return bond ? `${nics.join(' + ')} (${bond.name}, ${bondModeText(bond.mode)})` : nics.join(' + ');
}

/** A bridge's uplink in words: "eno2 + eno3 (bond-br-data, LACP)", "the node's main interface", "no uplink". */
export function uplinkText(bridge: string, uplink: BridgeUplink | undefined): string {
  if (uplink?.defaultRoute) {
    return "the node's main interface";
  }
  const nics = uplink?.interfaces ?? [];
  return nicsText(
    nics,
    nics.length > 1
      ? {
          name: bridge ? bondNameOf(bridge, uplink) : uplink?.bond?.name || 'bond',
          mode: uplink?.bond?.mode || DEFAULT_BOND_MODE,
        }
      : undefined
  );
}

export interface BridgeRow {
  name: string;
  /** A NetworkBridge describes it; false for a bridge found on the nodes only. */
  managed: boolean;
  /** The bridge on the nodes' main interface that the installation makes (MAIN_BRIDGE_NAME). */
  main: boolean;
  /** Deleted, and not gone from the nodes yet. */
  deleting: boolean;
  object?: NetworkBridgeObject;
  description?: string;
  /** One line per distinct uplink: "eno2 + eno3 (bond-br-data, LACP)" or "node-3: eno4". */
  uplinks: string[];
  mtu?: number;
  /** The nodes on which the bridge carries the node's own address. */
  carriesNodeAddress: string[];
  /** The nodes the bridge is on. */
  nodes: string[];
  /** Where its node selector puts it, when not on every node: "node-1, node-2", "nodes with rack=a". */
  where?: string;
  networks: string[];
  view: PhaseView;
  rollout: Rollout;
  message?: string;
}

/**
 * The nodes a bridge is on, or will be: those its node selector selects
 * for a NetworkBridge; those that have it for a bridge k4all adopted.
 */
export function nodesOfBridge(
  name: string,
  bridges: NetworkBridgeObject[],
  inventory: NodeInventory[],
  nodeInfos: NodeInfo[]
): string[] {
  const obj = bridges.find(b => b.metadata.name === name);
  if (obj) {
    return selectedNodes(obj.spec?.nodeSelector, nodeInfos);
  }
  const found = inventory
    .filter(inv =>
      inv.interfaces.some(
        i => i.name === name && (i.type === 'ovs-bridge' || i.type === 'linux-bridge')
      )
    )
    .map(inv => inv.node);
  return found.length > 0 ? found : nodeInfos.map(i => i.name);
}

/** The bridge holds the interface the node reaches the cluster through. */
export function bridgeCarriesAddress(inv: NodeInventory, bridge: string): boolean {
  return inv.interfaces.some(
    i =>
      isMainInterface(inv, i) &&
      (i.name === bridge || i.controller === bridge) &&
      (i.type === 'ovs-interface' || i.type === 'ovs-bridge' || i.type === 'linux-bridge')
  );
}

/** The NICs under a bridge on a node, through a bond if there is one. */
export function bridgeUplinkOnNode(
  inv: NodeInventory,
  bridge: string
): { nics: string[]; bond?: NodeInterface } {
  const ports = inv.interfaces.filter(i => i.controller === bridge);
  const bond = ports.find(i => i.type === 'bond');
  const nics = bond
    ? inv.interfaces.filter(i => i.controller === bond.name).map(i => i.name)
    : ports.filter(i => i.type === 'ethernet').map(i => i.name);
  return { nics: nics.sort(), bond };
}

/**
 * The rows of the Bridges table: every NetworkBridge, then the bridges the
 * nodes have that no NetworkBridge describes (the one of features.ovsBridge
 * among them), which are read-only.
 */
export function bridgeRows(
  bridges: NetworkBridgeObject[],
  networks: ClusterNetworkObject[],
  inventory: NodeInventory[],
  nodeInfos: NodeInfo[] = []
): BridgeRow[] {
  const networksOn = (name: string) =>
    networks
      .filter(n => n.spec?.bridge === name)
      .map(n => n.metadata.name)
      .sort();
  const rows: BridgeRow[] = [...bridges]
    .sort((a, b) => a.metadata.name.localeCompare(b.metadata.name))
    .map(b => {
      const name = b.metadata.name;
      const statusNodes = b.status?.nodes ?? [];
      const overrides = (b.spec?.nodes ?? []).map(n => `${n.name}: ${uplinkText(name, n.uplink)}`);
      // Marked, and there: under Cilium a node is marked while the bridge
      // still waits (Pending) to take the address.
      const carries = new Set(
        statusNodes
          .filter(n => n.carriesNodeAddress && (n.phase === 'Ready' || n.phase === 'Adopted'))
          .map(n => n.name)
      );
      const onNodes = new Set(statusNodes.filter(n => n.phase !== 'Skipped').map(n => n.name));
      for (const inv of inventory) {
        if (bridgeCarriesAddress(inv, name)) {
          carries.add(inv.node);
        }
        if (inv.interfaces.some(i => i.name === name && i.type === 'ovs-bridge')) {
          onNodes.add(inv.node);
        }
      }
      return {
        name,
        managed: true,
        main: name === MAIN_BRIDGE_NAME,
        deleting: !!b.metadata.deletionTimestamp,
        object: b,
        description: b.spec?.description,
        uplinks: [uplinkText(name, b.spec?.uplink), ...overrides],
        mtu: b.spec?.mtu,
        carriesNodeAddress: [...carries].sort(),
        nodes: [...onNodes].sort(),
        where: isEverySelector(b.spec?.nodeSelector)
          ? undefined
          : whereText(b.spec?.nodeSelector, nodeInfos),
        networks: networksOn(name),
        view: phaseView(b.status?.phase, confirmStateOf(b)),
        rollout: rolloutOf(statusNodes),
        message: b.status?.message,
      };
    });
  const known = new Set(bridges.map(b => b.metadata.name));
  const found = new Map<string, BridgeRow>();
  for (const inv of inventory) {
    for (const i of inv.interfaces) {
      if (i.type !== 'ovs-bridge' || known.has(i.name)) {
        continue;
      }
      let row = found.get(i.name);
      if (!row) {
        row = {
          name: i.name,
          managed: false,
          main: i.name === MAIN_BRIDGE_NAME,
          deleting: false,
          uplinks: [],
          mtu: i.mtu,
          carriesNodeAddress: [],
          nodes: [],
          networks: networksOn(i.name),
          view: phaseViewOf('adopted'),
          rollout: rolloutOf([]),
        };
        found.set(i.name, row);
      }
      row.nodes.push(inv.node);
      const up = bridgeUplinkOnNode(inv, i.name);
      const text = nicsText(
        up.nics,
        up.bond ? { name: up.bond.name, mode: up.bond.bondMode } : undefined
      );
      if (!row.uplinks.includes(text)) {
        row.uplinks.push(text);
      }
      if (bridgeCarriesAddress(inv, i.name)) {
        row.carriesNodeAddress.push(inv.node);
      }
    }
  }
  return [...rows, ...[...found.values()].sort((a, b) => a.name.localeCompare(b.name))];
}

/**
 * "Add the bridge on the main interface" is offered: no bridge is on the
 * main interface of a node, or asks for it, and the name is free.
 */
export function canAddMainBridge(rows: BridgeRow[]): boolean {
  return !rows.some(
    r =>
      r.main ||
      r.carriesNodeAddress.length > 0 ||
      r.object?.spec?.uplink?.defaultRoute ||
      r.object?.spec?.nodes?.some(n => n.uplink?.defaultRoute)
  );
}

/**
 * The main bridge as the installation made it: with no NetworkBridge, or with
 * one that found the bridge there on a node (Adopted). k4all-operator changes
 * nothing on it there.
 */
export function isInstalledMainBridge(name: string, bridge?: NetworkBridgeObject): boolean {
  if (name !== MAIN_BRIDGE_NAME) {
    return false;
  }
  return (
    !bridge ||
    !!bridge.status?.nodes?.some(
      n => n.phase === 'Adopted' && n.reason !== NODE_REASONS.waitsForTakeOver
    )
  );
}

// ----------------------------------------------------------- network rows

export interface NetworkRow {
  name: string;
  object: ClusterNetworkObject;
  bridge: string;
  /** "VLAN 30" or "untagged". */
  vlan: string;
  cidr?: string;
  roles: string[];
  /** "3/3 nodes", "DHCP · 2/3 nodes", or "none". */
  nodeAccess: string;
  /** "default/workloads", one per attachment the operator made (or will make). */
  attachments: string[];
  workloadAccess: boolean;
  view: PhaseView;
  rollout: Rollout;
  message?: string;
}

export function vlanText(vlan: number | undefined): string {
  return vlan === undefined ? 'untagged' : `VLAN ${vlan}`;
}

/** The NetworkAttachmentDefinitions of a network: made, or as they will be named. */
export function attachmentNames(net: ClusterNetworkObject): string[] {
  if (!net.spec?.workloadAccess?.enabled) {
    return [];
  }
  const made = net.status?.attachments;
  if (made && made.length > 0) {
    return made.map(a => `${a.namespace}/${a.name}`).sort();
  }
  return wantedAttachments(net.metadata.name, net.spec);
}

/**
 * The attachments a network's spec asks for: "default/name", one per
 * namespace of its workload access (default when it names none); none
 * without workload access.
 */
export function wantedAttachments(name: string, spec: ClusterNetworkSpec | undefined): string[] {
  if (!spec?.workloadAccess?.enabled) {
    return [];
  }
  const namespaces = spec.workloadAccess.namespaces?.length
    ? spec.workloadAccess.namespaces
    : ['default'];
  return namespaces.map(ns => `${ns}/${name}`).sort();
}

export function networkRows(networks: ClusterNetworkObject[]): NetworkRow[] {
  return [...networks]
    .sort((a, b) => a.metadata.name.localeCompare(b.metadata.name))
    .map(n => {
      const access = n.spec?.nodeAccess;
      const rollout = rolloutOf(n.status?.nodes);
      const withAddress = (n.status?.nodes ?? []).filter(s => !!s.address).length;
      const total = Math.max(rollout.total, access?.addresses?.length ?? 0);
      const count = `${withAddress}/${total} node${total === 1 ? '' : 's'}`;
      return {
        name: n.metadata.name,
        object: n,
        bridge: n.spec?.bridge ?? '',
        vlan: vlanText(n.spec?.vlan),
        cidr: n.spec?.cidr,
        roles: n.spec?.roles ?? [],
        nodeAccess: !access ? 'none' : access.mode === 'DHCP' ? `DHCP · ${count}` : count,
        attachments: attachmentNames(n),
        workloadAccess: n.spec?.workloadAccess?.enabled === true,
        view: phaseView(n.status?.phase, confirmStateOf(n)),
        rollout,
        message: n.status?.message,
      };
    });
}

// ----------------------------------------------------------------- colours

/**
 * Colours of the networks in the topology: mid tones that read on Headlamp's
 * light and dark backgrounds, and that differ in hue enough to tell lines
 * apart. A network keeps its colour on every node.
 */
export const NETWORK_PALETTE = [
  '#2f7ed8',
  '#e08a1e',
  '#2fa36b',
  '#b55fd3',
  '#d9506f',
  '#1ba6a6',
  '#a3891a',
  '#6f7fe0',
  '#c9602f',
  '#6aa32d',
];

function hashOf(text: string): number {
  let h = 0;
  for (let i = 0; i < text.length; i++) {
    h = (h * 31 + text.charCodeAt(i)) >>> 0;
  }
  return h;
}

/**
 * A colour per network name. The name picks its colour by hash, so adding a
 * network does not repaint most of the others; two names that pick the same
 * colour are told apart in name order, and the palette repeats past its
 * length.
 */
export function networkColors(names: string[]): Record<string, string> {
  const out: Record<string, string> = {};
  const taken = new Set<number>();
  const n = NETWORK_PALETTE.length;
  for (const name of [...new Set(names)].sort()) {
    let index = hashOf(name) % n;
    if (taken.size < n) {
      while (taken.has(index)) {
        index = (index + 1) % n;
      }
    }
    taken.add(index);
    out[name] = NETWORK_PALETTE[index];
  }
  return out;
}

// --------------------------------------------------------------- the gate

export interface NetworkSupport {
  /** The page can create and change bridges and networks. */
  manage: boolean;
  /** NetworkTest is served. */
  tests: boolean;
  /** FirewallRule is served. */
  firewall: boolean;
  /** nmstate's API is not served: nothing can be read or applied. */
  nmstateMissing: boolean;
  /** Why manage is false, for the page; empty when it is true. */
  reason: string;
}

/**
 * What the page can do here. The CRDs being served decides: an operator
 * that serves networkbridges and clusternetworks can manage them, whatever
 * its version says (a test build of v0.7.5 is numbered lower). The version
 * only words the explanation when they are not served. true = served,
 * false = the API answered 404, null = not known yet.
 */
export function networkSupport(input: {
  bridgesServed: boolean | null;
  networksServed: boolean | null;
  testsServed: boolean | null;
  firewallServed?: boolean | null;
  nmstateServed: boolean | null;
  operatorVersion: string | null;
}): NetworkSupport {
  const manage = input.bridgesServed === true && input.networksServed === true;
  const runs = input.operatorVersion
    ? ` This cluster runs k4all-operator ${input.operatorVersion}.`
    : '';
  return {
    manage,
    tests: manage && input.testsServed === true,
    firewall: input.firewallServed === true,
    nmstateMissing: input.nmstateServed === false,
    reason: manage
      ? ''
      : `Bridges, networks and tests come with k4all-operator ${CAPABILITY_SINCE.nodeNetwork} (k4all ${CAPABILITY_RELEASE.nodeNetwork}).${runs}`,
  };
}

// ------------------------------------------------------------- small help

/** The prefix length of "192.168.7.11/24"; null when it has none. */
export function prefixOf(address: string): number | null {
  return parseCIDR(address)?.prefix ?? null;
}

/** The address without its prefix. */
export function hostOf(address: string): string {
  return address.split('/')[0];
}

export function isIPv4(text: string): boolean {
  return parseIP(text)?.length === 4;
}

/**
 * One line about a node's wiring, for the node's own page: "4 NICs, 1 free ·
 * bridges br-mgmt, br-data · networks storage, workloads". Empty without an inventory.
 */
export function nodeNetworkSummary(inv: NodeInventory | undefined): string {
  if (!inv || inv.interfaces.length === 0) {
    return '';
  }
  const nics = inv.interfaces.filter(i => i.type === 'ethernet');
  const free = nics.filter(i => isFreeNic(inv, i)).length;
  const uniq = (names: (string | undefined)[]) => [...new Set(names.filter(Boolean))] as string[];
  const bridges = uniq(
    inv.interfaces
      .filter(i => i.type === 'ovs-bridge' || i.type === 'linux-bridge')
      .map(i => i.name)
  );
  const networks = uniq(inv.interfaces.map(i => i.network));
  return [
    `${nics.length} NIC${nics.length === 1 ? '' : 's'}${free ? `, ${free} free` : ''}`,
    bridges.length ? `bridge${bridges.length === 1 ? '' : 's'} ${bridges.join(', ')}` : '',
    networks.length ? `network${networks.length === 1 ? '' : 's'} ${networks.join(', ')}` : '',
  ]
    .filter(Boolean)
    .join(' · ');
}
