/*
 * How risky a bridge or network change is for the nodes' own connection
 * (the risk line, the moves of the main address, the API address of the
 * control planes), and what a bridge change does on each node.
 */

import { sameNics } from './bridgeForm';
import { cidrContains, parseCIDR } from './net';
import {
  bridgeCarriesAddress,
  carriesManagement,
  effectiveUplink,
  isMainInterface,
  NodeInventory,
  uplinkText,
} from './network';
import {
  BridgeUplink,
  ClusterNetworkObject,
  ClusterNetworkSpec,
  NetworkBridgeObject,
  NetworkBridgeSpec,
} from './networkTypes';
import { labelsFor, natural, NodeInfo, selectorMatches } from './nodeSelection';

// ------------------------------------------------------------------- risk

export interface Risk {
  risky: boolean;
  /** The line of the review. */
  line: string;
  /** What exactly is touched, when risky. */
  detail?: string;
  /** The node's address moves onto a bridge (the CNI must follow it). */
  movesNodeAddress: boolean;
  /** The nodes whose main address changes interface: onto a bridge, or off one. */
  addressMoves: string[];
}

export const RISK_LINE = 'This changes the interface the nodes use to reach the cluster.';
export const SAFE_LINE = "This does not touch the nodes' main interface.";
export const UNKNOWN_NICS_LINE =
  "Whether this touches the nodes' main interface is not known: a node has not reported its NICs.";

function safe(): Risk {
  return { risky: false, line: SAFE_LINE, movesNodeAddress: false, addressMoves: [] };
}

function uplinkTouchesManagement(
  uplink: BridgeUplink | undefined,
  inv: NodeInventory
): string | null {
  if (!uplink) {
    return null;
  }
  if (uplink.defaultRoute) {
    return `${inv.node}: the main interface${
      inv.defaultRouteInterface ? ` (${inv.defaultRouteInterface})` : ''
    } moves onto the bridge`;
  }
  const nic = (uplink.interfaces ?? []).find(n => carriesManagement(inv, n));
  return nic ? `${inv.node}: ${nic} carries the node's main address` : null;
}

/**
 * Whether creating, changing or deleting a bridge can cut nodes off: its
 * uplink is the main interface (defaultRoute), or a NIC the node reaches
 * the cluster through, now or after the change, or the bridge carries the
 * node's main address already. Only the nodes the bridge is on, before or
 * after, count (all of them when nodes is not given).
 */
export function bridgeRisk(
  before: NetworkBridgeObject | null,
  after: NetworkBridgeSpec | null,
  inventory: NodeInventory[],
  nodes?: NodeInfo[]
): Risk {
  const reasons: string[] = [];
  const add = (r: string | null) => {
    if (r && !reasons.includes(r)) {
      reasons.push(r);
    }
  };
  const on = (spec: NetworkBridgeSpec | undefined, node: string) =>
    !nodes || selectorMatches(spec?.nodeSelector, labelsFor(node, nodes));
  // The node address moves onto the bridge: on a node where the bridge takes
  // the management interface and does not carry the address already.
  let moves = false;
  const addressMoves: string[] = [];
  const takesAll =
    !!after &&
    !!(after.uplink?.defaultRoute || after.nodes?.some(n => n.uplink.defaultRoute)) &&
    (inventory.length === 0 || inventory.some(inv => on(after, inv.node)));
  if (takesAll) {
    add("the bridge takes the nodes' main interface");
  }
  for (const inv of inventory) {
    const wasOn = !!before && on(before.spec, inv.node);
    const isOn = !!after && on(after, inv.node);
    const carries =
      wasOn &&
      (!!before!.status?.nodes?.find(n => n.name === inv.node)?.carriesNodeAddress ||
        bridgeCarriesAddress(inv, before!.metadata.name));
    if (isOn) {
      const takes = uplinkTouchesManagement(effectiveUplink({ spec: after! }, inv.node), inv);
      add(takes);
      const viaDefaultRoute = !!effectiveUplink({ spec: after! }, inv.node)?.defaultRoute;
      if ((takes || viaDefaultRoute) && !carries) {
        moves = true;
        addressMoves.push(inv.node);
      }
    } else if (carries) {
      addressMoves.push(inv.node);
    }
    if (wasOn) {
      if (carries) {
        add(
          isOn
            ? `${inv.node}: the bridge carries the node's main address`
            : `${inv.node}: the bridge leaves the node, and it carries the node's main address`
        );
      } else {
        add(uplinkTouchesManagement(effectiveUplink(before!, inv.node), inv));
      }
    }
  }
  if (before?.status?.nodes?.some(n => n.carriesNodeAddress)) {
    add("the bridge carries a node's main address");
  }
  // A node whose NICs are not known: the NICs the bridge takes or gives back
  // there may be the ones it reaches the cluster through.
  const unknown = (nodes ?? [])
    .map(n => n.name)
    .filter(node => !inventory.some(inv => inv.node === node))
    .filter(node => {
      const nicsOf = (spec: NetworkBridgeSpec | undefined) =>
        effectiveUplink({ spec }, node)?.interfaces ?? [];
      const isOn = !!after && on(after, node);
      const wasOn = !!before && on(before.spec, node);
      const now = isOn ? nicsOf(after!) : [];
      const was = wasOn ? nicsOf(before!.spec) : [];
      return (now.length > 0 || was.length > 0) && !(isOn && wasOn && sameNics(now, was));
    });
  if (reasons.length === 0 && unknown.length === 0) {
    return safe();
  }
  const details = [
    ...reasons.slice(0, 4),
    ...(reasons.length > 4 ? ['…'] : []),
    ...(unknown.length > 0
      ? [
          `${unknown.join(', ')} ${unknown.length === 1 ? 'has' : 'have'} not reported ${
            unknown.length === 1 ? 'its' : 'their'
          } NICs`,
        ]
      : []),
  ];
  return {
    risky: true,
    line: reasons.length > 0 ? RISK_LINE : UNKNOWN_NICS_LINE,
    detail: details.join('; ') + '.',
    movesNodeAddress: moves || (takesAll && inventory.length === 0),
    addressMoves: addressMoves.sort(natural),
  };
}

// ------------------------------------------------------- node by node

export type NodeStepKind = 'new' | 'change' | 'same' | 'remove' | 'untouched';

/** What a bridge change does on one node, for the review. */
export interface BridgeNodeStep {
  node: string;
  kind: NodeStepKind;
  /** The uplink there before and after, in words; absent where the bridge is not. */
  before?: string;
  after?: string;
  /** What happens, in words. */
  text: string;
  /** The node addresses the node loses with the bridge: "storage 192.168.20.13/24". */
  lost: string[];
}

/** The node addresses the networks of a bridge give a node, as "network address". */
export function nodeAddressesOn(
  bridge: string,
  node: string,
  networks: ClusterNetworkObject[]
): string[] {
  const out: string[] = [];
  for (const net of networks) {
    if (net.spec?.bridge !== bridge || !net.spec.nodeAccess) {
      continue;
    }
    const address =
      net.status?.nodes?.find(n => n.name === node)?.address ||
      net.spec.nodeAccess.addresses?.find(a => a.node === node)?.address ||
      (net.spec.nodeAccess.mode === 'DHCP' ? 'by DHCP' : '');
    if (address) {
      out.push(`${net.metadata.name} ${address}`);
    }
  }
  return out;
}

/**
 * What a bridge create, change or delete (after null) does on each node:
 * made, rebuilt on another uplink, unchanged, removed, or not touched
 * because the bridge is not there before or after.
 */
export function bridgeNodePlan(
  before: NetworkBridgeObject | null,
  after: NetworkBridgeSpec | null,
  ctx: {
    nodes: NodeInfo[];
    networks: ClusterNetworkObject[];
    /** The bridge's name, for a new one (it names the bond). */
    name?: string;
  }
): BridgeNodeStep[] {
  const name = before?.metadata.name ?? ctx.name ?? '';
  return ctx.nodes.map(info => {
    const node = info.name;
    const wasOn = !!before && selectorMatches(before.spec?.nodeSelector, info.labels);
    const isOn = !!after && selectorMatches(after.nodeSelector, info.labels);
    const was = wasOn ? uplinkText(name, effectiveUplink(before!, node)) : undefined;
    const will = isOn ? uplinkText(name, effectiveUplink({ spec: after! }, node)) : undefined;
    if (!wasOn && !isOn) {
      return {
        node,
        kind: 'untouched',
        text: 'Not touched: the bridge is not on this node.',
        lost: [],
      };
    }
    if (!wasOn) {
      return { node, kind: 'new', after: will, text: `The bridge is made, on ${will}.`, lost: [] };
    }
    if (!isOn) {
      const lost = nodeAddressesOn(name, node, ctx.networks);
      const uplink = effectiveUplink(before!, node);
      const nics = uplink?.defaultRoute ? [] : uplink?.interfaces ?? [];
      const freed =
        nics.length === 0
          ? ''
          : `: ${nics.join(' and ')} ${nics.length === 1 ? 'becomes' : 'become'} free`;
      return {
        node,
        kind: 'remove',
        before: was,
        text:
          `The bridge is removed from the node${freed}.` +
          (lost.length > 0 ? ` Its networks go with it: the node loses ${lost.join(', ')}.` : ''),
        lost,
      };
    }
    if (was !== will) {
      return {
        node,
        kind: 'change',
        before: was,
        after: will,
        text: `The bridge is rebuilt on ${will}: traffic on its networks stops on the node while it changes.`,
        lost: [],
      };
    }
    return {
      node,
      kind: 'same',
      before: was,
      after: will,
      text: 'The uplink stays as it is.',
      lost: [],
    };
  });
}

/**
 * Whether a network change can cut nodes off. A network adds its own port
 * to a bridge and leaves the others alone, so it is risky only when its
 * node interface is the one a node reaches the cluster through, or when its
 * node addresses are in the subnet of a node's main address (two interfaces
 * in one subnet).
 */
export function networkRisk(
  before: ClusterNetworkObject | null,
  after: ClusterNetworkSpec | null,
  inventory: NodeInventory[]
): Risk {
  const reasons: string[] = [];
  const port = before?.status?.interfaceName;
  for (const inv of inventory) {
    const mgmt = inv.interfaces.filter(i => isMainInterface(inv, i));
    if (
      before &&
      mgmt.some(i => i.network === before.metadata.name || (!!port && i.name === port))
    ) {
      reasons.push(`${inv.node}: the node reaches the cluster through this network`);
      continue;
    }
    const mine = after?.nodeAccess?.addresses?.find(a => a.node === inv.node)?.address;
    const candidate = mine ? parseCIDR(mine) : null;
    if (!candidate) {
      continue;
    }
    for (const i of mgmt) {
      if (before && i.network === before.metadata.name) {
        continue;
      }
      for (const a of i.addresses ?? []) {
        const main = parseCIDR(a);
        if (
          main &&
          (cidrContains(main, candidate.address) || cidrContains(candidate, main.address))
        ) {
          reasons.push(`${inv.node}: ${mine} is in the subnet of the node's main address ${a}`);
        }
      }
    }
  }
  if (reasons.length === 0) {
    return safe();
  }
  return {
    risky: true,
    line: RISK_LINE,
    detail: reasons.slice(0, 4).join('; ') + (reasons.length > 4 ? '; …' : '') + '.',
    movesNodeAddress: false,
    addressMoves: [],
  };
}

/**
 * The review's line when the main address moves onto a bridge under
 * Cilium: the operator has cilium-config name the bridge, and moves a
 * node's address only once that node's agent started after it (the bridge
 * is Pending on the node meanwhile, "waits for Cilium: ...").
 */
export const CILIUM_DEVICE_LINE =
  "Cilium is told to use the bridge as its device, and its agents restart once. A node's address moves onto the bridge only after its Cilium agent has restarted: until then the bridge waits there (Pending).";

/**
 * The same line where k4all does not manage Cilium: nobody tells Cilium,
 * so the bridge waits until the admin does it and says so on the page
 * (networkCilium.ts).
 */
export const CILIUM_UNMANAGED_LINE =
  "k4all does not manage Cilium on this cluster, so it cannot add the bridge to Cilium's devices. The bridge waits on each node (Pending), the node keeping its address, until you add it there, restart the Cilium agents, and say so on this page: it then shows how.";

/**
 * The review's line for the control planes whose main address moves while
 * kube-vip or keepalived holds the API address on the interface it was on:
 * the host writes kube-vip's manifest at install, after a join and at each
 * hop (ADR 0007), keepalived's configuration at install only; neither
 * follows the address. Undefined when no control plane is concerned.
 */
export function vipLine(
  risk: Risk,
  ha: { type?: string; interface?: string } | undefined,
  nodeKinds: Record<string, string>
): string | undefined {
  const planes = risk.addressMoves.filter(
    n => nodeKinds[n] === 'bootstrap' || nodeKinds[n] === 'control'
  );
  if (planes.length === 0 || (ha?.type !== 'kubevip' && ha?.type !== 'keepalived')) {
    return undefined;
  }
  const one = planes.length === 1;
  const who = one
    ? `${planes[0]} is a control-plane node`
    : `${planes.slice(0, -1).join(', ')} and ${planes[planes.length - 1]} are control-plane nodes`;
  const there = one ? 'it' : 'each of them';
  if (ha.type === 'keepalived') {
    return `${who}: keepalived there holds the cluster's API address on the interface of the main address, and this change moves that address. Its configuration is written once, at install: after the change, set "interface" in /etc/keepalived/keepalived.conf to the new one on ${there} and restart keepalived.`;
  }
  const named =
    ha.interface && ha.interface !== 'auto'
      ? ` ha.interface in the ClusterConfig names ${ha.interface}: the manifest keeps it while the node has it; set it to auto first.`
      : '';
  return `${who}: kube-vip there announces the cluster's API address on the interface of the main address (vip_interface in its manifest), and this change moves that address. Only the host rewrites the manifest, at the next upgrade hop; until then the API address may stop answering from ${
    one ? 'it' : 'them'
  }. After the change, run "sudo k4all-upgrade kube-vip-manifest --write" on ${there}.${named}`;
}

export const PROTECTIONS: { title: string; text: string }[] = [
  {
    title: 'Each node checks itself',
    text: 'nmstate rolls a node back by itself when the node loses its gateway or the API server after the change.',
  },
  {
    title: 'One node at a time',
    text: 'The change goes to one node, then the next, the bootstrap node last. The first failure stops it; the other nodes are not touched.',
  },
  {
    title: 'Confirm or it is undone',
    text: 'When the change is on the nodes, this page asks you to keep it. If you cannot answer, because the change cut you off, it is undone.',
  },
];
