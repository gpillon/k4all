/*
 * The Network page's write side: the forms of a bridge and of a network and
 * the specs they make, their validation, the addresses filled in from a
 * start address, how risky a change is for the nodes' own connection, the
 * confirm-or-undo annotations, the change list of the review, and how to
 * use a network from a VM or a pod.
 */

import { ChangeItem, formatValue } from './changes';
import { CIDR, cidrContains, IPBytes, parseCIDR, parseIP } from './net';
import {
  bridgeCarriesAddress,
  carriesManagement,
  DEFAULT_BOND_MODE,
  effectiveUplink,
  INTERFACE_TYPE_LABEL,
  isFreeNic,
  isMainInterface,
  neighborText,
  NodeInventory,
  speedText,
  uplinkText,
  vlanText,
  wantedAttachments,
} from './network';
import {
  BOND_MODES,
  BridgeNodeUplink,
  BridgeUplink,
  ClusterNetworkObject,
  ClusterNetworkSpec,
  CONFIRM_TIMEOUT_ANNOTATION,
  CONFIRMED_GENERATION_ANNOTATION,
  LAST_CONFIRMED_SPEC_ANNOTATION,
  NetworkBridgeObject,
  NetworkBridgeSpec,
} from './networkTypes';
import {
  allNodesTarget,
  labelsFor,
  natural,
  NodeInfo,
  nodeInfosOf,
  NodeTarget,
  nodeTargetOf,
  selectorMatches,
  selectorOf,
  targetNodes,
  validateNodeTarget,
} from './nodeSelection';
import { clone, jsonEqual } from './objects';
import {
  Annotatable,
  annotationMergePatch,
  annotationOps,
  diffToOps,
  JsonPatchOp,
  precondition,
} from './patch';
import { Issue } from './validation';

// ------------------------------------------------------------------ names

const DNS_LABEL = /^[a-z0-9]([-a-z0-9]*[a-z0-9])?$/;
/** Lowercase, starts with a letter: valid as a Kubernetes name and as a Linux interface. */
const BRIDGE_NAME = /^[a-z]([-a-z0-9]*[a-z0-9])?$/;

export const BRIDGE_NAME_MAX = 15;

/** Why a bridge name cannot be used; null when it can. */
export function bridgeNameError(name: string): string | null {
  if (!name) {
    return 'Give the bridge a name.';
  }
  if (name.length > BRIDGE_NAME_MAX) {
    return `A bridge name has at most ${BRIDGE_NAME_MAX} characters: it is also the interface name on the nodes.`;
  }
  if (!BRIDGE_NAME.test(name)) {
    return 'Use lowercase letters, digits and "-"; start with a letter and end with a letter or a digit.';
  }
  return null;
}

/** Why a network name cannot be used; null when it can. */
export function networkNameError(name: string): string | null {
  if (!name) {
    return 'Give the network a name.';
  }
  if (name.length > 63) {
    return 'A network name has at most 63 characters.';
  }
  if (!DNS_LABEL.test(name)) {
    return 'Use lowercase letters, digits and "-"; start and end with a letter or a digit.';
  }
  return null;
}

function intIn(text: string, min: number, max: number): number | null {
  if (!/^\d+$/.test(text.trim())) {
    return null;
  }
  const n = Number(text.trim());
  return n >= min && n <= max ? n : null;
}

export const MTU_MIN = 576;
export const MTU_MAX = 9216;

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

// ---------------------------------------------------------------- network

export type NetworkPreset = 'workload' | 'storage' | 'storage-replication' | 'migration' | 'custom';

export const NETWORK_PRESETS: {
  id: NetworkPreset;
  label: string;
  icon: string;
  help: string;
}[] = [
  {
    id: 'workload',
    label: 'Workload network',
    icon: 'mdi:monitor-multiple',
    help: 'VMs and pods attach to it. The nodes need no address on it.',
  },
  {
    id: 'storage',
    label: 'Storage network',
    icon: 'mdi:database-outline',
    help: 'The nodes get an address on it, for Ceph clients, NFS or iSCSI.',
  },
  {
    id: 'storage-replication',
    label: 'Storage replication',
    icon: 'mdi:sync',
    help: 'The nodes get an address on it, for the traffic between the storage daemons.',
  },
  {
    id: 'migration',
    label: 'Live migration',
    icon: 'mdi:swap-horizontal',
    help: 'The nodes get an address on it, for moving running VMs between nodes.',
  },
  {
    id: 'custom',
    label: 'Custom',
    icon: 'mdi:tune-variant',
    help: 'Start empty and set everything yourself.',
  },
];

export type NodeAccessMode = 'none' | 'Static' | 'DHCP';

export interface NetworkForm {
  name: string;
  description: string;
  bridge: string;
  /** Empty: untagged. */
  vlan: string;
  mtu: string;
  cidr: string;
  gateway: string;
  roles: string[];
  nodeAccess: NodeAccessMode;
  /** node → address/prefix (Static). */
  addresses: Record<string, string>;
  workloadAccess: boolean;
  /** Comma or space separated; empty: default. */
  namespaces: string;
}

/** The form a purpose preset starts from. */
export function presetForm(preset: NetworkPreset, bridge = ''): NetworkForm {
  const base: NetworkForm = {
    name: '',
    description: '',
    bridge,
    vlan: '',
    mtu: '',
    cidr: '',
    gateway: '',
    roles: [],
    nodeAccess: 'none',
    addresses: {},
    workloadAccess: false,
    namespaces: '',
  };
  switch (preset) {
    case 'workload':
      return { ...base, name: 'workloads', roles: ['workload'], workloadAccess: true };
    case 'storage':
      return { ...base, name: 'storage', roles: ['storage'], nodeAccess: 'Static' };
    case 'storage-replication':
      return {
        ...base,
        name: 'replication',
        roles: ['storage-replication'],
        nodeAccess: 'Static',
      };
    case 'migration':
      return { ...base, name: 'migration', roles: ['migration'], nodeAccess: 'Static' };
    default:
      return base;
  }
}

export function splitList(text: string): string[] {
  return [
    ...new Set(
      text
        .split(/[\s,]+/)
        .map(s => s.trim())
        .filter(Boolean)
    ),
  ];
}

export function networkFormOf(net: ClusterNetworkObject): NetworkForm {
  const spec = net.spec ?? { bridge: '' };
  const addresses: Record<string, string> = {};
  for (const a of spec.nodeAccess?.addresses ?? []) {
    addresses[a.node] = a.address;
  }
  return {
    name: net.metadata.name,
    description: spec.description ?? '',
    bridge: spec.bridge ?? '',
    vlan: spec.vlan === undefined ? '' : String(spec.vlan),
    mtu: spec.mtu === undefined ? '' : String(spec.mtu),
    cidr: spec.cidr ?? '',
    gateway: spec.gateway ?? '',
    roles: [...(spec.roles ?? [])],
    nodeAccess: !spec.nodeAccess ? 'none' : spec.nodeAccess.mode === 'DHCP' ? 'DHCP' : 'Static',
    addresses,
    workloadAccess: spec.workloadAccess?.enabled === true,
    namespaces: (spec.workloadAccess?.namespaces ?? []).join(', '),
  };
}

export function networkSpecOf(form: NetworkForm): ClusterNetworkSpec {
  const spec: ClusterNetworkSpec = { bridge: form.bridge };
  if (form.description.trim()) {
    spec.description = form.description.trim();
  }
  const vlan = intIn(form.vlan, 1, 4094);
  if (vlan !== null) {
    spec.vlan = vlan;
  }
  const mtu = intIn(form.mtu, MTU_MIN, MTU_MAX);
  if (mtu !== null) {
    spec.mtu = mtu;
  }
  if (form.roles.length > 0) {
    spec.roles = [...form.roles];
  }
  if (form.cidr.trim()) {
    spec.cidr = form.cidr.trim();
  }
  if (form.gateway.trim()) {
    spec.gateway = form.gateway.trim();
  }
  if (form.nodeAccess === 'DHCP') {
    spec.nodeAccess = { mode: 'DHCP' };
  } else if (form.nodeAccess === 'Static') {
    spec.nodeAccess = {
      mode: 'Static',
      addresses: Object.keys(form.addresses)
        .sort()
        .filter(node => form.addresses[node].trim())
        .map(node => ({ node, address: form.addresses[node].trim() })),
    };
  }
  if (form.workloadAccess) {
    const namespaces = splitList(form.namespaces);
    spec.workloadAccess = { enabled: true, ...(namespaces.length > 0 ? { namespaces } : {}) };
  }
  return spec;
}

function bytesToIP(bytes: IPBytes): string {
  if (bytes.length === 4) {
    return bytes.join('.');
  }
  const groups: string[] = [];
  for (let i = 0; i < 16; i += 2) {
    groups.push(((bytes[i] << 8) | bytes[i + 1]).toString(16));
  }
  // Compress the longest run of zero groups, as addresses are usually written.
  let best = -1;
  let bestLen = 0;
  for (let i = 0; i < 8; ) {
    if (groups[i] !== '0') {
      i++;
      continue;
    }
    let j = i;
    while (j < 8 && groups[j] === '0') {
      j++;
    }
    if (j - i > bestLen) {
      best = i;
      bestLen = j - i;
    }
    i = j;
  }
  if (bestLen < 2) {
    return groups.join(':');
  }
  return `${groups.slice(0, best).join(':')}::${groups.slice(best + bestLen).join(':')}`;
}

function addTo(bytes: IPBytes, n: number): IPBytes | null {
  const out = [...bytes];
  let carry = n;
  for (let i = out.length - 1; i >= 0 && carry > 0; i--) {
    const sum = out[i] + carry;
    out[i] = sum & 0xff;
    carry = sum >> 8;
  }
  return carry > 0 ? null : out;
}

function isNetworkOrBroadcast(cidr: CIDR, ip: IPBytes): boolean {
  if (ip.length !== 4 || cidr.prefix >= 31) {
    return false;
  }
  let allZero = true;
  let allOne = true;
  for (let bit = cidr.prefix; bit < 32; bit++) {
    const set = (ip[bit >> 3] >> (7 - (bit & 7))) & 1;
    if (set) {
      allZero = false;
    } else {
      allOne = false;
    }
  }
  return allZero || allOne;
}

export interface AutoFill {
  addresses: Record<string, string>;
  error?: string;
}

/**
 * One address per node, counting up from start in the order of nodes.
 * start is "192.168.7.11" or "192.168.7.11/24"; without a prefix the
 * network's CIDR gives it. Refused when an address would leave the CIDR.
 */
export function autoFillAddresses(start: string, nodes: string[], cidr?: string): AutoFill {
  const [host, prefixText] = start.trim().split('/');
  const first = parseIP(host ?? '');
  if (!first) {
    return { addresses: {}, error: 'The start address is not an IP address.' };
  }
  const net = cidr?.trim() ? parseCIDR(cidr) : null;
  const prefix =
    prefixText !== undefined && /^\d{1,3}$/.test(prefixText) ? Number(prefixText) : net?.prefix;
  if (prefix === undefined || prefix > first.length * 8) {
    return {
      addresses: {},
      error: 'Give the prefix length with the start address (192.168.7.11/24), or set the CIDR.',
    };
  }
  const addresses: Record<string, string> = {};
  for (let i = 0; i < nodes.length; i++) {
    const ip = addTo(first, i);
    if (!ip) {
      return { addresses: {}, error: 'The addresses run past the end of the address space.' };
    }
    if (net && (!cidrContains(net, ip) || isNetworkOrBroadcast(net, ip))) {
      return {
        addresses: {},
        error: `${bytesToIP(ip)} for ${
          nodes[i]
        } is outside ${cidr!.trim()}: start lower, or use a wider CIDR.`,
      };
    }
    addresses[nodes[i]] = `${bytesToIP(ip)}/${prefix}`;
  }
  return { addresses };
}

export interface NetworkFormContext {
  /** Names of the bridges a network can go on (NetworkBridges and adopted ones). */
  bridges: string[];
  networks: ClusterNetworkObject[];
  /** Node names. */
  nodes: string[];
  editing?: string;
  /** features.ovsCni is on (the NetworkAttachmentDefinition CRD exists). */
  attachmentsAvailable: boolean;
}

export function validateNetworkForm(form: NetworkForm, ctx: NetworkFormContext): Issue[] {
  const issues: Issue[] = [];
  const error = (field: string, message: string) =>
    issues.push({ field, severity: 'error', message });
  const warn = (field: string, message: string) =>
    issues.push({ field, severity: 'warning', message });

  const nameErr = networkNameError(form.name);
  if (nameErr) {
    error('name', nameErr);
  } else if (!ctx.editing && ctx.networks.some(n => n.metadata.name === form.name)) {
    error('name', `There is a network named ${form.name} already.`);
  }
  if (form.description.length > 256) {
    error('description', 'A description has at most 256 characters.');
  }
  if (!form.bridge) {
    error('bridge', 'Choose the bridge the network is on.');
  } else if (!ctx.bridges.includes(form.bridge)) {
    error('bridge', `There is no bridge named ${form.bridge}.`);
  }
  const vlan = form.vlan.trim() ? intIn(form.vlan, 1, 4094) : undefined;
  if (vlan === null) {
    error('vlan', 'A VLAN id is a number from 1 to 4094. Leave it empty for the untagged network.');
  } else if (form.bridge) {
    const twin = ctx.networks.find(
      n =>
        n.metadata.name !== (ctx.editing ?? '') &&
        n.metadata.name !== form.name &&
        n.spec?.bridge === form.bridge &&
        n.spec?.vlan === vlan
    );
    if (twin) {
      warn(
        'vlan',
        `${twin.metadata.name} is ${vlanText(vlan)} on ${
          form.bridge
        } too: the two are the same network on the wire.`
      );
    }
  }
  if (form.mtu.trim() && intIn(form.mtu, MTU_MIN, MTU_MAX) === null) {
    error('mtu', `The MTU is a number from ${MTU_MIN} to ${MTU_MAX}.`);
  }
  for (const role of form.roles) {
    if (role.length > 63 || !DNS_LABEL.test(role)) {
      error('roles', `"${role}" is not a role name: use lowercase letters, digits and "-".`);
    }
  }
  if (form.roles.length > 8) {
    error('roles', 'A network has at most 8 roles.');
  }
  const cidr = form.cidr.trim() ? parseCIDR(form.cidr) : null;
  if (form.cidr.trim() && !cidr) {
    error('cidr', 'The CIDR is a subnet such as 192.168.7.0/24.');
  }
  if (form.gateway.trim()) {
    const gw = parseIP(form.gateway);
    if (!gw) {
      error('gateway', 'The gateway is an IP address, without a prefix.');
    } else if (cidr && !cidrContains(cidr, gw)) {
      error('gateway', `The gateway is outside ${form.cidr.trim()}.`);
    }
  }
  if (form.nodeAccess === 'Static') {
    const seen = new Map<string, string>();
    let any = false;
    for (const node of Object.keys(form.addresses).sort()) {
      const text = form.addresses[node].trim();
      if (!text) {
        continue;
      }
      any = true;
      const field = `address:${node}`;
      const parsed = parseCIDR(text);
      if (!parsed) {
        error(field, `${node}: write the address with its prefix length, such as 192.168.7.11/24.`);
        continue;
      }
      if (cidr) {
        if (!cidrContains(cidr, parsed.address)) {
          error(field, `${node}: ${text} is outside ${form.cidr.trim()}.`);
        } else if (isNetworkOrBroadcast(cidr, parsed.address)) {
          error(field, `${node}: ${text} is the network or the broadcast address.`);
        } else if (parsed.prefix !== cidr.prefix) {
          warn(
            field,
            `${node}: the prefix /${parsed.prefix} differs from the CIDR's /${cidr.prefix}.`
          );
        }
      }
      const key = bytesToIP(parsed.address);
      if (seen.has(key)) {
        error(field, `${node} and ${seen.get(key)} have the same address.`);
      } else {
        seen.set(key, node);
      }
      if (
        form.gateway.trim() &&
        parseIP(form.gateway) &&
        bytesToIP(parseIP(form.gateway)!) === key
      ) {
        error(field, `${node}: this is the gateway's address.`);
      }
    }
    if (!any) {
      error('addresses', 'Give at least one node an address, or choose DHCP or no node access.');
    } else {
      const missing = ctx.nodes.filter(n => !form.addresses[n]?.trim());
      if (missing.length > 0) {
        warn(
          'addresses',
          `${missing.join(', ')} ${
            missing.length === 1 ? 'has' : 'have'
          } no address and will not be on this network.`
        );
      }
    }
  }
  if (form.workloadAccess) {
    const namespaces = splitList(form.namespaces);
    for (const ns of namespaces) {
      if (ns.length > 63 || !DNS_LABEL.test(ns)) {
        error('namespaces', `"${ns}" is not a namespace name.`);
      }
    }
    if (namespaces.length > 64) {
      error('namespaces', 'A network has at most 64 namespaces.');
    }
    if (!ctx.attachmentsAvailable) {
      warn(
        'workloadAccess',
        'VMs and pods cannot attach until OVS secondary networks is turned on in Settings → Features.'
      );
    }
  }
  if (form.nodeAccess === 'none' && !form.workloadAccess) {
    warn('access', 'Nothing uses this network yet: neither the nodes nor VMs and pods.');
  }
  return issues;
}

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

/** The review's line for a Cilium cluster when a node's address moves onto a bridge. */
/**
 * The review's line when the main address moves onto a bridge under
 * Cilium: the operator has cilium-config name the bridge, and moves a
 * node's address only once that node's agent started after it (the bridge
 * is Pending on the node meanwhile, "waits for Cilium: ...").
 */
export const CILIUM_DEVICE_LINE =
  "Cilium is told to use the bridge as its device, and its agents restart once. A node's address moves onto the bridge only after its Cilium agent has restarted: until then the bridge waits there (Pending).";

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

// ---------------------------------------------------------- confirm, undo

/**
 * The confirm timeouts the page writes: Go durations inside the operator's
 * bounds (30s to 30m, network_confirm.go). Nothing else is ever written:
 * the operator fails a change whose timeout is no duration.
 */
export const CONFIRM_TIMEOUTS = [
  { value: '1m', label: '1 min' },
  { value: '2m', label: '2 min' },
  { value: '5m', label: '5 min' },
  { value: '10m', label: '10 min' },
] as const;
export type ConfirmTimeout = (typeof CONFIRM_TIMEOUTS)[number]['value'];
export const DEFAULT_CONFIRM_TIMEOUT: ConfirmTimeout = '2m';

export function isConfirmTimeout(value: string): value is ConfirmTimeout {
  return CONFIRM_TIMEOUTS.some(t => t.value === value);
}

type Stored = Annotatable & {
  metadata: { generation?: number; resourceVersion?: string; uid?: string };
  spec?: unknown;
};

/**
 * The operations that set (or, with null, remove) the confirm timeout on an
 * object, that key only (annotationOps): obj is the object as just read.
 */
export function timeoutOps(obj: Annotatable, timeout: string | null): JsonPatchOp[] {
  return annotationOps(obj, { [CONFIRM_TIMEOUT_ANNOTATION]: timeout });
}

/**
 * The JSON Patch of a spec change, with the confirm timeout written in the
 * same request (null: no timeout, the change is confirmed at once). Empty
 * when the spec does not change. The spec change and its generation test
 * come from base, the object the user edited; the annotation from current,
 * the object as read just before sending (by default base), so that the
 * annotations written since (the operator's last-confirmed-spec) are kept.
 */
export function buildNetworkPatch(
  base: Stored,
  desiredSpec: unknown,
  timeout: string | null,
  current: Stored = base
): JsonPatchOp[] {
  const changes =
    base.spec === undefined
      ? [{ op: 'add' as const, path: '/spec', value: desiredSpec }]
      : diffToOps(base.spec, desiredSpec, ['spec']);
  if (changes.length === 0) {
    return [];
  }
  return [precondition(base), ...changes, ...timeoutOps(current, timeout)];
}

/** The object a create sends. */
export function newNetworkObject<S>(
  apiVersion: string,
  kind: string,
  name: string,
  spec: S,
  timeout: string | null
): { apiVersion: string; kind: string; metadata: Record<string, unknown>; spec: S } {
  return {
    apiVersion,
    kind,
    metadata: {
      name,
      ...(timeout ? { annotations: { [CONFIRM_TIMEOUT_ANNOTATION]: timeout } } : {}),
    },
    spec,
  };
}

/**
 * "Keep the change": the generation is confirmed, in a merge patch on that
 * one annotation. The operator then drops the timeout itself
 * (network_confirm.go). The timeout is not removed here: without one the
 * operator confirms whatever generation is current, which may be a newer
 * change than the one the user kept.
 */
export function confirmPatch(generation: number): Record<string, unknown> {
  return annotationMergePatch(CONFIRMED_GENERATION_ANNOTATION, String(generation));
}

export type UndoPlan =
  | { kind: 'delete'; preconditions: { uid?: string; resourceVersion?: string } }
  | { kind: 'patch'; ops: JsonPatchOp[] }
  | { kind: 'none'; reason: string };

/**
 * "Undo now": what the operator does at the deadline, done at once. obj is
 * the object as just read: whether it goes back or goes away is decided on
 * it, never on an older copy. The last confirmed spec (the operator keeps it
 * in an annotation) is written back without a timeout, which the operator
 * takes as confirmed; an object that was never confirmed is deleted, on
 * condition that it is still the object read (a confirmation recorded
 * since makes the delete fail instead). Without a timeout there is nothing
 * to undo: the change was kept or undone already.
 */
export function undoPlan(obj: Stored): UndoPlan {
  const annotations = obj.metadata.annotations ?? {};
  if (!(CONFIRM_TIMEOUT_ANNOTATION in annotations)) {
    return { kind: 'none', reason: 'The change was kept or undone already.' };
  }
  const last = annotations[LAST_CONFIRMED_SPEC_ANNOTATION];
  if (!last) {
    return {
      kind: 'delete',
      preconditions: { uid: obj.metadata.uid, resourceVersion: obj.metadata.resourceVersion },
    };
  }
  let spec: unknown;
  try {
    spec = JSON.parse(last);
  } catch {
    return { kind: 'none', reason: 'The last confirmed settings cannot be read.' };
  }
  if (spec === null || typeof spec !== 'object') {
    return { kind: 'none', reason: 'The last confirmed settings cannot be read.' };
  }
  const changes = obj.spec === undefined ? [] : diffToOps(obj.spec, spec, ['spec']);
  const ops = [...changes, ...timeoutOps(obj, null)];
  if (ops.length === 0) {
    return { kind: 'none', reason: 'The settings are the last confirmed ones already.' };
  }
  return { kind: 'patch', ops: [precondition(obj), ...ops] };
}

// ---------------------------------------------------------------- changes

function item(
  key: string,
  label: string,
  from: unknown,
  to: unknown,
  consequence?: string,
  severity: ChangeItem['severity'] = 'info'
): ChangeItem | null {
  if (jsonEqual(from, to)) {
    return null;
  }
  return {
    key,
    label,
    from: formatValue(from),
    to: formatValue(to),
    severity,
    consequence,
  };
}

function uplinksText(name: string, spec: NetworkBridgeSpec | undefined): string | undefined {
  if (!spec) {
    return undefined;
  }
  return [
    uplinkText(name, spec.uplink),
    ...(spec.nodes ?? []).map(n => `${n.name}: ${uplinkText(name, n.uplink)}`),
  ].join('; ');
}

/** "every node", or "node-1, node-2 (2 of 3 nodes)". */
function nodesCountText(on: string[], total: number): string {
  if (on.length === total && total > 0) {
    return total === 1 ? 'the node' : `every node (${total})`;
  }
  if (on.length === 0) {
    return 'no node';
  }
  return `${on.join(', ')} (${on.length} of ${total} nodes)`;
}

/**
 * What a bridge create or change does, for the review. With the nodes, it
 * says where the bridge goes and which nodes it leaves; the node by node
 * plan (bridgeNodePlan) is shown next to it.
 */
export function describeBridgeChange(
  name: string,
  before: NetworkBridgeSpec | undefined,
  after: NetworkBridgeSpec,
  risk: Risk,
  ctx?: { nodes: NodeInfo[]; plan: BridgeNodeStep[] }
): ChangeItem[] {
  const out: (ChangeItem | null)[] = [];
  const severity: ChangeItem['severity'] = risk.risky ? 'warning' : 'info';
  const plan = ctx?.plan ?? [];
  const on = (kinds: NodeStepKind[]) => plan.filter(p => kinds.includes(p.kind)).map(p => p.node);
  const total = ctx?.nodes.length ?? 0;
  const where =
    !ctx || on(['new']).length === total
      ? 'on every node'
      : `on ${on(['new']).join(', ') || 'no node'}`;
  if (!before) {
    out.push({
      key: 'bridge',
      label: `New bridge ${name}`,
      from: 'none',
      to: uplinksText(name, after)!,
      severity,
      consequence: after.uplink?.defaultRoute
        ? `An OVS bridge is made ${where}. The node's main address, routes and DNS move from its main interface onto the bridge; the node keeps its address.`
        : (after.uplink?.interfaces ?? []).length > 1 ||
          after.nodes?.some(n => (n.uplink.interfaces ?? []).length > 1)
        ? `An OVS bridge is made ${where}, with a bond of the chosen NICs as its uplink.`
        : after.uplink || after.nodes
        ? `An OVS bridge is made ${where}, with the chosen NIC as its uplink.`
        : `An OVS bridge with no uplink is made ${where}: a network inside each node.`,
    });
    if (ctx) {
      const untouched = on(['untouched']);
      out.push({
        key: 'nodes',
        label: 'Nodes',
        from: 'none',
        to: nodesCountText(on(['new']), total),
        severity: 'info',
        consequence:
          untouched.length > 0
            ? `${untouched.join(', ')} ${untouched.length === 1 ? 'is' : 'are'} not touched.`
            : undefined,
      });
    }
  } else {
    if (ctx && !jsonEqual(before.nodeSelector ?? null, after.nodeSelector ?? null)) {
      const added = on(['new']);
      const removed = on(['remove']);
      const was = plan.filter(p => p.kind !== 'new' && p.kind !== 'untouched').map(p => p.node);
      const now = plan.filter(p => p.kind !== 'remove' && p.kind !== 'untouched').map(p => p.node);
      out.push({
        key: 'nodes',
        label: 'Nodes',
        from: nodesCountText(was, total),
        to: nodesCountText(now, total),
        severity: removed.length > 0 ? 'warning' : 'info',
        consequence:
          [
            added.length > 0 ? `The bridge is made on ${added.join(', ')}.` : '',
            removed.length > 0
              ? `It is removed from ${removed.join(', ')}, and the networks on it leave ${
                  removed.length === 1 ? 'that node' : 'those nodes'
                }.`
              : '',
          ]
            .filter(Boolean)
            .join(' ') || 'The same nodes, selected another way.',
      });
    }
    for (const step of plan.filter(p => p.kind === 'remove' && p.lost.length > 0)) {
      out.push({
        key: `lost:${step.node}`,
        label: `${step.node} loses node addresses`,
        from: step.lost.join(', '),
        to: 'none',
        severity: 'warning',
        consequence: `The networks of the bridge leave ${step.node} with it. Whatever uses these addresses there (storage, migrations) stops on that node.`,
      });
    }
    out.push(
      item(
        'uplink',
        'Uplink',
        uplinksText(name, before),
        uplinksText(name, after),
        'The bridge is rebuilt on its new uplink, one node at a time. Traffic on its networks stops on a node while it changes.',
        'warning'
      )
    );
  }
  out.push(
    item(
      'mtu',
      'MTU',
      before?.mtu,
      after.mtu,
      before ? 'Set on the bridge and on its uplink.' : undefined
    )
  );
  out.push(item('description', 'Description', before?.description, after.description));
  return out.filter((i): i is ChangeItem => i !== null);
}

function nodeAccessText(spec: ClusterNetworkSpec | undefined): string | undefined {
  const access = spec?.nodeAccess;
  if (!access) {
    return undefined;
  }
  if (access.mode === 'DHCP') {
    return 'DHCP';
  }
  return (access.addresses ?? []).map(a => `${a.node} ${a.address}`).join(', ') || 'static';
}

function workloadText(name: string, spec: ClusterNetworkSpec | undefined): string | undefined {
  return wantedAttachments(name, spec).join(', ') || undefined;
}

/** What a network create or change does, for the review. */
export function describeNetworkChange(
  name: string,
  before: ClusterNetworkSpec | undefined,
  after: ClusterNetworkSpec,
  risk: Risk
): ChangeItem[] {
  const out: (ChangeItem | null)[] = [];
  if (!before) {
    out.push({
      key: 'network',
      label: `New network ${name}`,
      from: 'none',
      to: `${vlanText(after.vlan)} on ${after.bridge}`,
      severity: risk.risky ? 'warning' : 'info',
      consequence: 'The bridge and its other networks are not changed.',
    });
  } else {
    out.push(
      item(
        'vlan',
        'VLAN',
        vlanText(before.vlan),
        vlanText(after.vlan),
        'The node interfaces and the attachments move to the other VLAN. VMs and pods on the network keep their old VLAN until they restart.',
        'warning'
      )
    );
  }
  out.push(item('cidr', 'Subnet', before?.cidr, after.cidr));
  out.push(
    item(
      'gateway',
      'Gateway',
      before?.gateway,
      after.gateway,
      "Used by tests and attachments. It never becomes a node's default route."
    )
  );
  out.push(item('mtu', 'MTU', before?.mtu, after.mtu));
  out.push(
    item('roles', 'Roles', before?.roles, after.roles, 'Consoles look a network up by its role.')
  );
  out.push(
    item(
      'nodeAccess',
      'Node access',
      nodeAccessText(before) ?? 'none',
      nodeAccessText(after) ?? 'none',
      after.nodeAccess
        ? 'Each node gets an interface on the network with this address. It carries no default route and no DNS.'
        : "The nodes' interfaces on the network are removed.",
      before?.nodeAccess && !after.nodeAccess ? 'warning' : 'info'
    )
  );
  out.push(
    item(
      'workloadAccess',
      'VMs and pods',
      workloadText(name, before) ?? 'no access',
      workloadText(name, after) ?? 'no access',
      after.workloadAccess?.enabled
        ? 'A NetworkAttachmentDefinition is made in each namespace.'
        : 'The NetworkAttachmentDefinitions are deleted. VMs and pods that use them keep running, and cannot start again.',
      before?.workloadAccess?.enabled && !after.workloadAccess?.enabled ? 'warning' : 'info'
    )
  );
  out.push(item('description', 'Description', before?.description, after.description));
  return out.filter((i): i is ChangeItem => i !== null);
}

// ------------------------------------------------------------------ usage

/** The interfaces and networks stanza of a KubeVirt VM on the network. */
export function vmSnippet(attachment: string): string {
  const name = attachment.split('/').pop() || 'net1';
  return [
    'spec:',
    '  template:',
    '    spec:',
    '      domain:',
    '        devices:',
    '          interfaces:',
    `            - name: ${name}`,
    '              bridge: {}',
    '      networks:',
    `        - name: ${name}`,
    '          multus:',
    `            networkName: ${attachment}`,
    '',
  ].join('\n');
}

/** The annotation of a pod on the network. */
export function podSnippet(attachment: string): string {
  return ['metadata:', '  annotations:', `    k8s.v1.cni.cncf.io/networks: ${attachment}`, ''].join(
    '\n'
  );
}
