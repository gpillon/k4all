/*
 * The form of a NetworkBridge: where it goes, its uplink (NICs, a bond,
 * the node's main interface, per node), the spec it makes and keeps as
 * written when nothing changed, the NICs a node offers, and its
 * validation, node by node as the operator decides.
 */

import {
  carriesManagement,
  DEFAULT_BOND_MODE,
  INTERFACE_TYPE_LABEL,
  isFreeNic,
  neighborText,
  NodeInventory,
  speedText,
} from './network';
import { bridgeNameError, intIn, MTU_MAX, MTU_MIN } from './networkFields';
import {
  BOND_MODES,
  BridgeNodeUplink,
  BridgeUplink,
  MAIN_BRIDGE_NAME,
  NetworkBridgeObject,
  NetworkBridgeSpec,
} from './networkTypes';
import {
  allNodesTarget,
  natural,
  NodeInfo,
  nodeInfosOf,
  NodeTarget,
  nodeTargetOf,
  selectorOf,
  targetNodes,
  validateNodeTarget,
} from './nodeSelection';
import { clone } from './objects';
import { Issue } from './validation';

// ----------------------------------------------------------------- bridge

export type UplinkMode = 'interfaces' | 'defaultRoute' | 'none';

export interface BridgeForm {
  name: string;
  description: string;
  /** Which nodes get the bridge. */
  where: NodeTarget;
  uplinkMode: UplinkMode;
  /** The NICs of every node, in the order picked. With perNode: of the nodes without their own. */
  interfaces: string[];
  bondMode: string;
  /**
   * The bond mode was chosen in the form: every bond takes it. Until then
   * each bond the bridge has keeps its own mode (an edit does not change a
   * mode nobody touched).
   */
  bondModeSet: boolean;
  /** Different NICs per node. */
  perNode: boolean;
  /**
   * With perNode: each node's own NICs. A node without an entry, or one the
   * form knows nothing about, takes the common ones and gets no entry in the
   * spec. An empty list is "no NIC picked yet", not "no uplink".
   */
  nodeInterfaces: Record<string, string[]>;
  /**
   * With perNode: the nodes chosen to get the bridge with no uplink
   * (an entry with an empty uplink in the spec).
   */
  noUplinkNodes: string[];
  /**
   * Per-node uplinks the form does not edit (the node's main interface on
   * one node, or any per-node uplink of a bridge whose common uplink is not
   * a NIC list): written back as they are.
   */
  keptNodes: BridgeNodeUplink[];
  mtu: string;
}

/**
 * What else uses a NIC, so that a bridge cannot take it: a port of a bond or
 * of another bridge, the base of a VLAN interface, an address on it, or the
 * node's main interface itself.
 */
export type NicUse =
  | { kind: 'port'; of: string }
  | { kind: 'vlan'; vlan: string }
  | { kind: 'address'; address: string }
  | { kind: 'main' };

/** A NIC's use, short, for a port's second line: "in bond-br-data", "carries vlan20". */
export function nicUseText(use: NicUse): string {
  switch (use.kind) {
    case 'port':
      return `in ${use.of}`;
    case 'vlan':
      return `carries ${use.vlan}`;
    case 'address':
      return `has ${use.address}`;
    case 'main':
      return "the node's main interface";
  }
}

/** A NIC's use as a sentence about it: "eno2 is in bond-br-data", "eno2 carries vlan20". */
export function nicUseSentence(nic: string, use: NicUse): string {
  return use.kind === 'port' || use.kind === 'main'
    ? `${nic} is ${nicUseText(use)}`
    : `${nic} ${nicUseText(use)}`;
}

export interface NicChoice {
  name: string;
  /** Nothing uses it. */
  free: boolean;
  /** The node reaches the cluster through it. */
  management: boolean;
  /** What else uses it. */
  usedBy?: NicUse;
  /** Why the form cannot take it (what uses it, or the main interface); absent when it can. */
  blocked?: NicUse;
  /** This bridge has it already. */
  mine: boolean;
  up: boolean;
  speed: string;
  mac?: string;
  neighbor: string;
}

/** What to do instead of picking the main interface as a NIC. */
export const MAIN_INTERFACE_HINT =
  'The node reaches the cluster through it. To put the bridge on it, choose "The node\'s main interface" as the uplink.';

/**
 * The NICs of a node and whether a bridge can take them: free ones, and the
 * ones this bridge has already. NICs of another bridge or bond, or with an
 * address or a VLAN, are listed with what uses them and cannot be picked.
 * The node's main interface cannot be picked as a NIC either: the uplink
 * "The node's main interface" is the way to put a bridge on it.
 */
export function nicChoices(inv: NodeInventory, bridge?: string): NicChoice[] {
  return inv.interfaces
    .filter(i => i.type === 'ethernet')
    .map(i => {
      const management = carriesManagement(inv, i.name);
      const mine =
        !!bridge &&
        (i.bridge === bridge ||
          i.controller === bridge ||
          inv.interfaces.some(
            c => c.name === i.controller && (c.controller === bridge || c.bridge === bridge)
          ));
      const free = isFreeNic(inv, i);
      const vlanOn = inv.interfaces.find(v => v.baseInterface === i.name);
      const usedBy: NicUse | undefined =
        free || mine || (management && !i.controller)
          ? undefined
          : i.controller
          ? { kind: 'port', of: i.controller }
          : vlanOn
          ? { kind: 'vlan', vlan: vlanOn.name }
          : (i.addresses ?? []).length
          ? { kind: 'address', address: i.addresses![0] }
          : undefined;
      return {
        name: i.name,
        free,
        management,
        usedBy,
        blocked: usedBy ?? (management && !mine ? { kind: 'main' } : undefined),
        mine,
        up: i.state === 'up',
        speed: speedText(i.speedMbps),
        mac: i.mac,
        neighbor: neighborText(i.neighbor),
      };
    })
    .sort((a, b) => natural(a.name, b.name));
}

/** The NIC names every node has and can give to a bridge, in name order. */
export function commonFreeNics(inventory: NodeInventory[], bridge?: string): string[] {
  if (inventory.length === 0) {
    return [];
  }
  const sets = inventory.map(
    inv =>
      new Set(
        nicChoices(inv, bridge)
          .filter(c => c.free)
          .map(c => c.name)
      )
  );
  return [...sets[0]].filter(name => sets.every(s => s.has(name))).sort(natural);
}

/** At least one node has a NIC nothing uses. */
export function anyFreeNic(inventory: NodeInventory[]): boolean {
  return inventory.some(inv => inv.interfaces.some(i => isFreeNic(inv, i)));
}

/**
 * A new bridge's form, on every node. Free NICs are the recommended start:
 * a bridge on them does not touch the nodes' main interface. Without any,
 * the form starts on the main interface, the choice for nodes with one NIC.
 */
export function newBridgeForm(inventory: NodeInventory[], nic?: string): BridgeForm {
  const free = anyFreeNic(inventory);
  const common = commonFreeNics(inventory);
  return {
    name: '',
    description: '',
    where: allNodesTarget(),
    uplinkMode: free || nic ? 'interfaces' : 'defaultRoute',
    interfaces: nic ? [nic] : [],
    bondMode: DEFAULT_BOND_MODE,
    bondModeSet: false,
    perNode: !nic && free && common.length === 0 && inventory.length > 1,
    nodeInterfaces: {},
    noUplinkNodes: [],
    keptNodes: [],
    mtu: '',
  };
}

/** The form of the main bridge: its fixed name, on the main interface of every node. */
export function mainBridgeForm(inventory: NodeInventory[]): BridgeForm {
  return {
    ...newBridgeForm(inventory),
    name: MAIN_BRIDGE_NAME,
    uplinkMode: 'defaultRoute',
    perNode: false,
  };
}

function uplinkModeOf(spec: NetworkBridgeSpec): UplinkMode {
  if (spec.uplink?.defaultRoute) {
    return 'defaultRoute';
  }
  const nicLists = [spec.uplink, ...(spec.nodes ?? []).map(n => n.uplink)];
  return nicLists.some(u => (u?.interfaces ?? []).length > 0 && !u?.defaultRoute)
    ? 'interfaces'
    : 'none';
}

/** The form of a bridge, for an edit: bridgeSpecOf(bridgeFormOf(b), b.spec) is b.spec. */
export function bridgeFormOf(bridge: NetworkBridgeObject, nodes: NodeInfo[] = []): BridgeForm {
  const spec = bridge.spec ?? {};
  const uplink = spec.uplink;
  const uplinkMode = uplinkModeOf(spec);
  // With NICs as the common uplink the form edits per-node NIC lists; any
  // other per-node uplink is kept as it is.
  const editable = (n: BridgeNodeUplink) => uplinkMode === 'interfaces' && !n.uplink.defaultRoute;
  const nodeInterfaces: Record<string, string[]> = {};
  const noUplinkNodes: string[] = [];
  for (const n of (spec.nodes ?? []).filter(editable)) {
    if ((n.uplink.interfaces ?? []).length > 0) {
      nodeInterfaces[n.name] = [...n.uplink.interfaces!];
    } else {
      noUplinkNodes.push(n.name);
    }
  }
  const firstBond = [uplink, ...(spec.nodes ?? []).map(n => n.uplink)].find(u => u?.bond?.mode);
  return {
    name: bridge.metadata.name,
    description: spec.description ?? '',
    where: nodeTargetOf(spec.nodeSelector, nodes),
    uplinkMode,
    interfaces: uplink?.defaultRoute ? [] : [...(uplink?.interfaces ?? [])],
    bondMode: firstBond?.bond?.mode || DEFAULT_BOND_MODE,
    bondModeSet: false,
    perNode: Object.keys(nodeInterfaces).length > 0 || noUplinkNodes.length > 0,
    nodeInterfaces,
    noUplinkNodes,
    keptNodes: (spec.nodes ?? []).filter(n => !editable(n)).map(n => clone(n)),
    mtu: spec.mtu === undefined ? '' : String(spec.mtu),
  };
}

/** The same NICs, in any order (a NIC list is a set to the API). */
export function sameNics(a: string[], b: string[]): boolean {
  return a.length === b.length && a.every(n => b.includes(n));
}

/**
 * What an uplink makes on a node, to tell two uplinks written differently
 * apart: `{}`, `{interfaces: []}` and `{defaultRoute: false}` are all no
 * uplink; NICs are a set; two or more NICs, or a bond, are a bond whose
 * name and mode default as the operator defaults them.
 */
function uplinkMeaning(u: BridgeUplink | undefined): string {
  if (u?.defaultRoute) {
    return 'defaultRoute';
  }
  const nics = [...(u?.interfaces ?? [])].sort();
  const bonded = nics.length > 1 || !!u?.bond;
  return JSON.stringify(
    bonded
      ? { nics, bond: u?.bond?.name ?? '', mode: u?.bond?.mode || DEFAULT_BOND_MODE }
      : { nics }
  );
}

/** The uplink to write: what was written, while it means the same. */
function asWritten(made: BridgeUplink | undefined, was: BridgeUplink | undefined) {
  return was !== undefined && uplinkMeaning(made) === uplinkMeaning(was) ? clone(was) : made;
}

function uplinkOf(nics: string[], form: BridgeForm, keep?: BridgeUplink): BridgeUplink {
  const out: BridgeUplink = { interfaces: [...nics] };
  const kept = keep && !keep.defaultRoute ? keep : undefined;
  const keptBonded = !!kept && ((kept.interfaces ?? []).length > 1 || !!kept.bond);
  if (nics.length > 1) {
    if (keptBonded && !form.bondModeSet) {
      // A bond keeps its name and mode (none written: the default) until a mode is chosen.
      if (kept!.bond) {
        out.bond = clone(kept!.bond);
      }
    } else {
      out.bond = {
        ...(kept?.bond?.name ? { name: kept.bond.name } : {}),
        mode: form.bondMode,
      };
    }
  } else if (nics.length === 1 && kept?.bond && sameNics(kept.interfaces ?? [], nics)) {
    // A bond of one NIC: the form does not make one, and keeps it.
    out.bond = clone(kept.bond);
  }
  return out;
}

/** The nodes a form's bridge is on: its selection, among the nodes known. */
export function formNodes(form: BridgeForm, nodes: NodeInfo[]): string[] {
  return targetNodes(form.where, nodes);
}

/** The NICs a bridge form gives a node: its own with perNode, else the common ones. */
export function formNicsOn(form: BridgeForm, node: string): string[] {
  if (form.uplinkMode !== 'interfaces') {
    return [];
  }
  const kept = form.keptNodes.find(k => k.name === node);
  if (kept) {
    return kept.uplink.interfaces ?? [];
  }
  if (form.perNode && form.noUplinkNodes.includes(node)) {
    return [];
  }
  if (form.perNode && Object.prototype.hasOwnProperty.call(form.nodeInterfaces, node)) {
    return form.nodeInterfaces[node];
  }
  return form.interfaces;
}

/** Per node, the node has an uplink of its own in the form: its own NICs, or "No uplink". */
function hasOwnUplink(form: BridgeForm, node: string): boolean {
  return (
    form.perNode &&
    (form.noUplinkNodes.includes(node) ||
      Object.prototype.hasOwnProperty.call(form.nodeInterfaces, node))
  );
}

/**
 * The common uplink of a per-node form. A new bridge takes the NICs most
 * selected nodes have, so that spec.nodes lists as few nodes as it can (a
 * tie keeps the form's, else the first node's). An edit keeps the bridge's
 * own (form.interfaces): no node moves to other NICs by a vote, and an
 * edit that changes nothing writes nothing. While a node has no uplink of
 * its own it takes the form's common NICs, and they stay the common uplink:
 * a node is never written with NICs it was not given.
 */
export function commonNics(form: BridgeForm, selected: string[], editing = false): string[] {
  return editing ? form.interfaces : mostCommonNics(form, selected);
}

function mostCommonNics(form: BridgeForm, selected: string[]): string[] {
  if (!form.perNode || selected.length === 0) {
    return form.interfaces;
  }
  const kept = new Set(form.keptNodes.map(k => k.name));
  const own = selected.filter(n => !kept.has(n));
  if (own.length === 0 || own.some(n => !hasOwnUplink(form, n))) {
    return form.interfaces;
  }
  const lists = own.map(n => formNicsOn(form, n));
  const votes: { nics: string[]; count: number }[] = [];
  for (const nics of lists) {
    const vote = votes.find(v => sameNics(v.nics, nics));
    if (vote) {
      vote.count += 1;
    } else {
      votes.push({ nics, count: 1 });
    }
  }
  const best = Math.max(...votes.map(v => v.count));
  const top = votes.filter(v => v.count === best);
  return top.find(v => sameNics(v.nics, form.interfaces))?.nics ?? top[0].nics;
}

/**
 * The spec a bridge form makes, as small as it can be: per-node uplinks
 * only for the nodes that differ from the common one. What the form does
 * not edit is kept from base: a selector it cannot show, a bond's name or
 * mode nobody changed, per-node uplinks that are not NIC lists, and the
 * entries of nodes outside the selection. What it edits but did not change
 * is written as base wrote it (a description with spaces around it, an
 * uplink written another way, a node's entry that repeats the common
 * uplink), so an edit that changes nothing sends nothing.
 */
export function bridgeSpecOf(
  form: BridgeForm,
  base?: NetworkBridgeSpec,
  nodes: NodeInfo[] = []
): NetworkBridgeSpec {
  const spec: NetworkBridgeSpec = {};
  if (base?.description !== undefined && base.description.trim() === form.description.trim()) {
    spec.description = base.description;
  } else if (form.description.trim()) {
    spec.description = form.description.trim();
  }
  const selector = selectorOf(form.where, nodes, base?.nodeSelector);
  if (selector !== undefined) {
    spec.nodeSelector = clone(selector);
  }
  const known = (node: string) => nodes.some(i => i.name === node);
  const entries: BridgeNodeUplink[] = [];
  if (form.uplinkMode === 'defaultRoute') {
    spec.uplink = { defaultRoute: true };
  } else if (form.uplinkMode === 'interfaces') {
    const selected = formNodes(form, nodes);
    const keptNames = new Set(form.keptNodes.map(k => k.name));
    const common = commonNics(form, selected, !!base);
    if (common.length > 0) {
      spec.uplink = uplinkOf(common, form, base?.uplink);
    }
    const baseEntry = (node: string) => base?.nodes?.find(n => n.name === node);
    if (form.perNode) {
      const names = new Set([
        ...Object.keys(form.nodeInterfaces),
        ...form.noUplinkNodes,
        ...selected,
      ]);
      for (const node of names) {
        if (keptNames.has(node)) {
          continue;
        }
        const own = baseEntry(node);
        if (known(node) && !selected.includes(node)) {
          // Outside the selection: its entry stays only as it was.
          if (own) {
            entries.push(clone(own));
          }
          continue;
        }
        if (!hasOwnUplink(form, node)) {
          // It takes the common uplink.
          continue;
        }
        const nics = formNicsOn(form, node);
        const noUplink = form.noUplinkNodes.includes(node);
        if (nics.length === 0 && !noUplink) {
          // No NIC picked yet is not "no uplink": the form says so, and writes nothing.
          continue;
        }
        const uplink = noUplink
          ? {}
          : uplinkOf(nics, form, own && !own.uplink.defaultRoute ? own.uplink : base?.uplink);
        if (own && uplinkMeaning(uplink) === uplinkMeaning(own.uplink)) {
          entries.push(clone(own));
        } else if (uplinkMeaning(uplink) !== uplinkMeaning(spec.uplink)) {
          entries.push({ name: node, uplink });
        }
      }
    } else {
      for (const own of base?.nodes ?? []) {
        if (!keptNames.has(own.name) && known(own.name) && !selected.includes(own.name)) {
          entries.push(clone(own));
        }
      }
    }
  }
  const uplink = asWritten(spec.uplink, base?.uplink);
  if (uplink !== undefined) {
    spec.uplink = uplink;
  }
  entries.push(...form.keptNodes.map(clone));
  if (entries.length === 0 && base?.nodes?.length === 0) {
    spec.nodes = [];
  } else if (entries.length > 0) {
    // In the bridge's own order, then new ones by name: an edit does not reorder.
    const order = (name: string) => {
      const i = (base?.nodes ?? []).findIndex(n => n.name === name);
      return i < 0 ? Number.MAX_SAFE_INTEGER : i;
    };
    spec.nodes = entries.sort((a, b) => order(a.name) - order(b.name) || natural(a.name, b.name));
  }
  const mtu = intIn(form.mtu, MTU_MIN, MTU_MAX);
  if (mtu !== null) {
    spec.mtu = mtu;
  }
  return spec;
}

/** Toggle a NIC: on every node (same NICs) or on one node (per node). */
export function toggleNic(form: BridgeForm, node: string, nic: string): BridgeForm {
  const flip = (list: string[]) =>
    list.includes(nic) ? list.filter(n => n !== nic) : [...list, nic];
  if (!form.perNode) {
    return { ...form, interfaces: flip(form.interfaces) };
  }
  return {
    ...form,
    nodeInterfaces: { ...form.nodeInterfaces, [node]: flip(formNicsOn(form, node)) },
    noUplinkNodes: form.noUplinkNodes.filter(n => n !== node),
  };
}

/**
 * Per node: give a node the bridge with no uplink, or take that back (the
 * node then takes the common NICs).
 */
export function setNoUplink(form: BridgeForm, node: string, noUplink: boolean): BridgeForm {
  const nodeInterfaces = { ...form.nodeInterfaces };
  delete nodeInterfaces[node];
  const others = form.noUplinkNodes.filter(n => n !== node);
  return { ...form, nodeInterfaces, noUplinkNodes: noUplink ? [...others, node] : others };
}

/**
 * Turn "different NICs per node" on or off. On: every node keeps the common
 * NICs until it is given its own. Off: every node takes the NICs most nodes
 * have.
 */
export function setPerNode(
  form: BridgeForm,
  perNode: boolean,
  ctx: { inventory: NodeInventory[]; nodes: NodeInfo[]; editing?: string }
): BridgeForm {
  if (perNode === form.perNode) {
    return form;
  }
  if (!perNode) {
    const selected = formNodes(form, ctx.nodes);
    return { ...form, perNode: false, interfaces: [...commonNics(form, selected)] };
  }
  return { ...form, perNode: true };
}

/** Give every selected node the NICs of one node. */
export function copyNicsToAll(form: BridgeForm, from: string, nodes: NodeInfo[]): BridgeForm {
  const nics = formNicsOn(form, from);
  const nodeInterfaces = { ...form.nodeInterfaces };
  const given = formNodes(form, nodes).filter(n => !form.keptNodes.some(k => k.name === n));
  for (const node of given) {
    nodeInterfaces[node] = [...nics];
  }
  const noUplinkNodes = form.noUplinkNodes.filter(n => !given.includes(n));
  return { ...form, interfaces: [...nics], nodeInterfaces, noUplinkNodes };
}

/** Put a node in or out of a "Chosen nodes" selection. */
export function toggleChosenNode(form: BridgeForm, node: string): BridgeForm {
  const chosen = form.where.chosen.includes(node)
    ? form.where.chosen.filter(n => n !== node)
    : [...form.where.chosen, node];
  return { ...form, where: { ...form.where, mode: 'chosen', chosen } };
}

export interface BridgeFormContext {
  inventory: NodeInventory[];
  /** Names of the NetworkBridges that exist. */
  existing: string[];
  /** Editing: the bridge's name. */
  editing?: string;
  /** The nodes and their labels; absent: the nodes of the inventory. */
  nodes?: NodeInfo[];
}

function contextNodes(ctx: { inventory: NodeInventory[]; nodes?: NodeInfo[] }): NodeInfo[] {
  return (
    ctx.nodes ??
    nodeInfosOf(
      [],
      ctx.inventory.map(i => i.node)
    )
  );
}

export function validateBridgeForm(form: BridgeForm, ctx: BridgeFormContext): Issue[] {
  const issues: Issue[] = [];
  const error = (field: string, message: string) =>
    issues.push({ field, severity: 'error', message });
  const nodes = contextNodes(ctx);
  const nameErr = bridgeNameError(form.name);
  if (nameErr) {
    error('name', nameErr);
  } else if (!ctx.editing) {
    if (ctx.existing.includes(form.name)) {
      error('name', `There is a bridge named ${form.name} already.`);
    } else {
      const clash = ctx.inventory
        .map(inv => ({ inv, iface: inv.interfaces.find(i => i.name === form.name) }))
        .find(x => x.iface);
      if (clash?.iface?.type === 'ovs-bridge') {
        issues.push({
          field: 'name',
          severity: 'info',
          message: `The nodes have an OVS bridge named ${form.name} already. k4all adopts it as it is and does not change its uplink.`,
        });
      } else if (clash?.iface) {
        error('name', `${clash.inv.node} has an interface named ${form.name} already.`);
      }
    }
  }
  if (form.description.length > 256) {
    error('description', 'A description has at most 256 characters.');
  }
  if (form.mtu.trim() && intIn(form.mtu, MTU_MIN, MTU_MAX) === null) {
    error('mtu', `The MTU is a number from ${MTU_MIN} to ${MTU_MAX}.`);
  }
  issues.push(...validateNodeTarget(form.where, nodes, 'bridge'));
  const selected = formNodes(form, nodes);
  const kept = new Set(form.keptNodes.map(k => k.name));
  const own = selected.filter(n => !kept.has(n));
  const anyNics = own.some(n => formNicsOn(form, n).length > 0);
  if (form.uplinkMode === 'interfaces') {
    if (!BOND_MODES.includes(form.bondMode as (typeof BOND_MODES)[number])) {
      error('bondMode', 'Choose a bond mode.');
    }
    if (!anyNics && own.length > 0) {
      error('interfaces', 'Choose at least one NIC, or make the bridge internal.');
    }
  }
  for (const node of selected) {
    const inv = ctx.inventory.find(i => i.node === node);
    issues.push(...nodeUplinkIssues(form, node, inv, { anyNics, editing: ctx.editing }));
  }
  return issues;
}

/** The interface types a bridge's uplink can be, as the operator has them (uplinkTypes). */
const UPLINK_TYPES = ['ethernet', 'bond', 'vlan'];

/**
 * An issue of one node of a bridge form. Its message names the node
 * ("node-2: eno3 has no link."); rowText says the same without it, for
 * the node's row of the bridge map, which shows the node already.
 */
export interface NodeIssue extends Issue {
  rowText: string;
}

/**
 * What is said of a node: "node-2: rest", or with subject "node-2 rest"
 * (rest then starts the row's text, capitalised).
 */
interface NodeText {
  rest: string;
  subject?: boolean;
}

function nodeIssue(
  field: string,
  severity: Issue['severity'],
  node: string,
  text: NodeText
): NodeIssue {
  return text.subject
    ? {
        field,
        severity,
        message: `${node} ${text.rest}`,
        rowText: text.rest.charAt(0).toUpperCase() + text.rest.slice(1),
      }
    : { field, severity, message: `${node}: ${text.rest}`, rowText: text.rest };
}

/**
 * Why the node's main interface cannot be the uplink of the bridge there,
 * as the operator decides it (network_plan.go, the defaultRoute uplink, and
 * uplink() in nodeconfig_ovs.go); undefined when it can, or when the
 * inventory does not say. A bridge that has its uplink already keeps it
 * while the default route goes through the bridge.
 */
export function mainInterfaceProblem(inv: NodeInventory, bridge: string): NodeText | undefined {
  const route = inv.defaultRouteInterface;
  const ports = inv.interfaces.filter(
    i => i.controller === bridge && UPLINK_TYPES.includes(i.type)
  );
  if (ports.length > 0) {
    const inside = inv.interfaces.some(i => i.name === bridge && i.type === 'ovs-interface');
    return ports.length === 1 && inside && (!route || route === bridge)
      ? undefined
      : {
          rest: `the bridge has an uplink already (${ports
            .map(p => p.name)
            .join(', ')}), and the default route does not go through it: choose its NICs.`,
        };
  }
  if (!route) {
    return { rest: 'has no default route: choose NICs instead.', subject: true };
  }
  const named = inv.interfaces.filter(i => i.name === route);
  for (const i of named) {
    if (i.type === 'ovs-interface' || i.type === 'ovs-bridge') {
      const owner = i.type === 'ovs-bridge' ? i.name : i.controller ?? i.name;
      return {
        rest: `its main address is on the OVS bridge ${owner} already: choose NICs, or put the networks on ${owner}.`,
      };
    }
    if (!UPLINK_TYPES.includes(i.type)) {
      return {
        rest: `its main interface ${route} is a ${
          INTERFACE_TYPE_LABEL[i.type] ?? i.type
        }: an uplink is an ethernet, bond or VLAN interface. Choose NICs.`,
      };
    }
  }
  const controller = named.find(i => i.controller)?.controller;
  if (controller && controller !== bridge) {
    return {
      rest: `its main interface ${route} is a port of ${controller}: choose NICs, or put the networks on ${controller}.`,
    };
  }
  return undefined;
}

/**
 * What is wrong with the NICs a form gives one node of its selection
 * (field "interfaces"): none while others have some, a NIC it does not
 * have, one it cannot take, one without link.
 */
export function nodeUplinkIssues(
  form: BridgeForm,
  node: string,
  inv: NodeInventory | undefined,
  opts: { anyNics: boolean; editing?: string }
): NodeIssue[] {
  const issues: NodeIssue[] = [];
  const error = (rest: string, subject = false) =>
    issues.push(nodeIssue('interfaces', 'error', node, { rest, subject }));
  const warn = (rest: string, subject = false) =>
    issues.push(nodeIssue('interfaces', 'warning', node, { rest, subject }));
  const kept = form.keptNodes.find(k => k.name === node);
  if (kept ? kept.uplink.defaultRoute : form.uplinkMode === 'defaultRoute') {
    const why = inv && mainInterfaceProblem(inv, form.name);
    if (why) {
      issues.push(nodeIssue('uplink', 'error', node, why));
    }
    return issues;
  }
  if (form.uplinkMode !== 'interfaces' || kept) {
    return issues;
  }
  const nics = formNicsOn(form, node);
  const noUplink = form.perNode && form.noUplinkNodes.includes(node);
  if (hasOwnUplink(form, node) && nics.length === 0 && !noUplink) {
    error('no NIC picked: pick its NICs, or choose "No uplink" for it.');
    return issues;
  }
  if (!inv) {
    if (!noUplink) {
      warn('has not reported its NICs yet.', true);
    }
    return issues;
  }
  if (nics.length > 8) {
    error('a bridge takes at most 8 NICs.');
  }
  if (opts.anyNics && nics.length === 0 && !noUplink) {
    warn('gets the bridge with no uplink: pick its NICs, or take it out of the bridge.', true);
  }
  const choices = nicChoices(inv, opts.editing);
  for (const nic of nics) {
    const choice = choices.find(c => c.name === nic);
    if (!choice) {
      error(
        form.perNode
          ? `has no NIC named ${nic}.`
          : `has no NIC named ${nic}: set the NICs per node, or take ${node} out of the bridge.`,
        true
      );
    } else if (choice.blocked) {
      error(`${nicUseSentence(nic, choice.blocked)}.`);
    } else if (!choice.up) {
      warn(`${nic} has no link.`);
    }
  }
  return issues;
}

/** The bond modes the bridge's bonds have, when they differ (the form shows one). */
export function bondModesOf(spec: NetworkBridgeSpec | undefined): string[] {
  const modes = [spec?.uplink, ...(spec?.nodes ?? []).map(n => n.uplink)]
    .filter(u => (u?.interfaces ?? []).length > 1)
    .map(u => u?.bond?.mode || DEFAULT_BOND_MODE);
  return [...new Set(modes)];
}
