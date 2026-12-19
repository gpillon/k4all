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
  effectiveUplink,
  isFreeNic,
  neighborText,
  NodeInventory,
  speedText,
  uplinkText,
  vlanText,
} from './network';
import {
  BOND_MODES,
  BridgeUplink,
  ClusterNetworkObject,
  ClusterNetworkSpec,
  CONFIRM_TIMEOUT_ANNOTATION,
  CONFIRMED_GENERATION_ANNOTATION,
  LAST_CONFIRMED_SPEC_ANNOTATION,
  NetworkBridgeObject,
  NetworkBridgeSpec,
} from './networkTypes';
import { escapePointerToken, jsonEqual } from './objects';
import { diffToOps, JsonPatchOp, precondition } from './patch';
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
  uplinkMode: UplinkMode;
  /** The NICs on every node. */
  interfaces: string[];
  bondMode: string;
  /** Different NICs per node. */
  perNode: boolean;
  /** With perNode: the NICs of each node that differs from interfaces. */
  nodeInterfaces: Record<string, string[]>;
  mtu: string;
}

export const BOND_MODE_HELP: Record<string, { label: string; help: string }> = {
  'active-backup': {
    label: 'Active-backup',
    help: 'One NIC carries the traffic, the other takes over when it fails. Nothing to set on the switch.',
  },
  '802.3ad': {
    label: 'LACP (802.3ad)',
    help: 'Both NICs carry traffic. The switch ports must be an LACP group.',
  },
  'balance-xor': {
    label: 'Balance XOR',
    help: 'Both NICs carry traffic. The switch ports must be a static group (no LACP).',
  },
  'balance-tlb': {
    label: 'Balance TLB',
    help: 'Outgoing traffic is spread over the NICs. Nothing to set on the switch.',
  },
  'balance-alb': {
    label: 'Balance ALB',
    help: 'Outgoing and incoming traffic are spread over the NICs. Nothing to set on the switch.',
  },
};

export interface NicChoice {
  name: string;
  /** Nothing uses it. */
  free: boolean;
  /** The node reaches the cluster through it. */
  management: boolean;
  /** Why it cannot be picked; absent when it can. */
  usedBy?: string;
  up: boolean;
  speed: string;
  mac?: string;
  neighbor: string;
}

/**
 * The NICs of a node a bridge can take: free ones, the node's main one
 * (risky), and the ones this bridge has already. NICs of another bridge or
 * bond are listed with what uses them, and cannot be picked.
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
      const usedBy =
        free || mine || (management && !i.controller)
          ? undefined
          : i.controller
          ? `in ${i.controller}`
          : vlanOn
          ? `carries ${vlanOn.name}`
          : (i.addresses ?? []).length
          ? `has ${i.addresses![0]}`
          : undefined;
      return {
        name: i.name,
        free,
        management,
        usedBy,
        up: i.state === 'up',
        speed: speedText(i.speedMbps),
        mac: i.mac,
        neighbor: neighborText(i.neighbor),
      };
    })
    .sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));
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
  return [...sets[0]]
    .filter(name => sets.every(s => s.has(name)))
    .sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));
}

/** At least one node has a NIC nothing uses. */
export function anyFreeNic(inventory: NodeInventory[]): boolean {
  return inventory.some(inv => inv.interfaces.some(i => isFreeNic(inv, i)));
}

/**
 * A new bridge's form. Free NICs are the recommended start: a bridge on
 * them does not touch the nodes' main interface. Without any, the form
 * starts on the main interface, the choice for nodes with one NIC.
 */
export function newBridgeForm(inventory: NodeInventory[], nic?: string): BridgeForm {
  const free = anyFreeNic(inventory);
  const common = commonFreeNics(inventory);
  return {
    name: '',
    description: '',
    uplinkMode: free || nic ? 'interfaces' : 'defaultRoute',
    interfaces: nic ? [nic] : [],
    bondMode: 'active-backup',
    perNode: !nic && free && common.length === 0 && inventory.length > 1,
    nodeInterfaces: {},
    mtu: '',
  };
}

export function bridgeFormOf(bridge: NetworkBridgeObject): BridgeForm {
  const spec = bridge.spec ?? {};
  const uplink = spec.uplink;
  const nodeInterfaces: Record<string, string[]> = {};
  for (const n of spec.nodes ?? []) {
    nodeInterfaces[n.name] = [...(n.uplink.interfaces ?? [])];
  }
  return {
    name: bridge.metadata.name,
    description: spec.description ?? '',
    uplinkMode: uplink?.defaultRoute
      ? 'defaultRoute'
      : (uplink?.interfaces ?? []).length > 0 || (spec.nodes ?? []).length > 0
      ? 'interfaces'
      : 'none',
    interfaces: [...(uplink?.interfaces ?? [])],
    bondMode: uplink?.bond?.mode || spec.nodes?.[0]?.uplink.bond?.mode || 'active-backup',
    perNode: (spec.nodes ?? []).length > 0,
    nodeInterfaces,
    mtu: spec.mtu === undefined ? '' : String(spec.mtu),
  };
}

function uplinkOf(interfaces: string[], bondMode: string, keep?: BridgeUplink): BridgeUplink {
  const out: BridgeUplink = { interfaces: [...interfaces] };
  if (interfaces.length > 1) {
    out.bond = { ...(keep?.bond?.name ? { name: keep.bond.name } : {}), mode: bondMode };
  }
  return out;
}

/**
 * The spec a bridge form makes. What the form does not edit (nodeSelector,
 * a bond's own name, per-node uplinks that are not NIC lists) is kept from
 * base.
 */
export function bridgeSpecOf(form: BridgeForm, base?: NetworkBridgeSpec): NetworkBridgeSpec {
  const spec: NetworkBridgeSpec = {};
  if (form.description.trim()) {
    spec.description = form.description.trim();
  }
  if (base?.nodeSelector && Object.keys(base.nodeSelector).length > 0) {
    spec.nodeSelector = { ...base.nodeSelector };
  }
  if (form.uplinkMode === 'defaultRoute') {
    spec.uplink = { defaultRoute: true };
  } else if (form.uplinkMode === 'interfaces') {
    if (form.interfaces.length > 0) {
      spec.uplink = uplinkOf(form.interfaces, form.bondMode, base?.uplink);
    }
    if (form.perNode) {
      const nodes = Object.keys(form.nodeInterfaces)
        .sort()
        .filter(
          node =>
            form.nodeInterfaces[node].length > 0 &&
            !jsonEqual([...form.nodeInterfaces[node]].sort(), [...form.interfaces].sort())
        )
        .map(node => ({
          name: node,
          uplink: uplinkOf(
            form.nodeInterfaces[node],
            form.bondMode,
            base?.nodes?.find(n => n.name === node)?.uplink
          ),
        }));
      if (nodes.length > 0) {
        spec.nodes = nodes;
      }
    }
  }
  const mtu = intIn(form.mtu, MTU_MIN, MTU_MAX);
  if (mtu !== null) {
    spec.mtu = mtu;
  }
  return spec;
}

export interface BridgeFormContext {
  inventory: NodeInventory[];
  /** Names of the NetworkBridges that exist. */
  existing: string[];
  /** Editing: the bridge's name. */
  editing?: string;
}

/** The NICs a bridge form gives a node. */
export function formNicsOn(form: BridgeForm, node: string): string[] {
  if (form.uplinkMode !== 'interfaces') {
    return [];
  }
  const own = form.perNode ? form.nodeInterfaces[node] : undefined;
  return own && own.length > 0 ? own : form.interfaces;
}

export function validateBridgeForm(form: BridgeForm, ctx: BridgeFormContext): Issue[] {
  const issues: Issue[] = [];
  const error = (field: string, message: string) =>
    issues.push({ field, severity: 'error', message });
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
  if (form.uplinkMode === 'interfaces') {
    if (!BOND_MODES.includes(form.bondMode as (typeof BOND_MODES)[number])) {
      error('bondMode', 'Choose a bond mode.');
    }
    const nodes = ctx.inventory;
    const anyNics =
      form.interfaces.length > 0 ||
      (form.perNode && Object.values(form.nodeInterfaces).some(l => l.length > 0));
    if (!anyNics) {
      error('interfaces', 'Choose at least one NIC, or make the bridge internal.');
    }
    for (const inv of nodes) {
      const nics = formNicsOn(form, inv.node);
      if (nics.length > 8) {
        error('interfaces', `${inv.node}: a bridge takes at most 8 NICs.`);
      }
      if (anyNics && nics.length === 0) {
        issues.push({
          field: 'interfaces',
          severity: 'warning',
          message: `${inv.node} gets the bridge with no uplink: choose its NICs.`,
        });
      }
      const choices = nicChoices(inv, ctx.editing);
      for (const nic of nics) {
        const choice = choices.find(c => c.name === nic);
        if (!choice) {
          error(
            'interfaces',
            `${inv.node} has no NIC named ${nic}: choose different NICs for this node.`
          );
        } else if (choice.usedBy) {
          error('interfaces', `${inv.node}: ${nic} is ${choice.usedBy}.`);
        } else if (!choice.up) {
          issues.push({
            field: 'interfaces',
            severity: 'warning',
            message: `${inv.node}: ${nic} has no link.`,
          });
        }
      }
    }
  }
  return issues;
}

// ---------------------------------------------------------------- network

export type NetworkPreset = 'vm' | 'storage' | 'storage-replication' | 'migration' | 'custom';

export const NETWORK_PRESETS: {
  id: NetworkPreset;
  label: string;
  icon: string;
  help: string;
}[] = [
  {
    id: 'vm',
    label: 'VM network',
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
    case 'vm':
      return { ...base, name: 'vm', roles: ['vm'], workloadAccess: true };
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
}

export const RISK_LINE = 'This changes the interface the nodes use to reach the cluster.';
export const SAFE_LINE = "This does not touch the nodes' main interface.";

function safe(): Risk {
  return { risky: false, line: SAFE_LINE, movesNodeAddress: false };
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
  return nic ? `${inv.node}: ${nic} carries the node's address` : null;
}

/**
 * Whether creating, changing or deleting a bridge can cut nodes off: its
 * uplink is the main interface (defaultRoute), or a NIC the node reaches
 * the cluster through, now or after the change, or the bridge carries the
 * node's address already.
 */
export function bridgeRisk(
  before: NetworkBridgeObject | null,
  after: NetworkBridgeSpec | null,
  inventory: NodeInventory[]
): Risk {
  const reasons: string[] = [];
  const add = (r: string | null) => {
    if (r && !reasons.includes(r)) {
      reasons.push(r);
    }
  };
  // The node address moves onto the bridge: on a node where the bridge takes
  // the management interface and does not carry the address already.
  let moves = false;
  const takesAll =
    !!after && !!(after.uplink?.defaultRoute || after.nodes?.some(n => n.uplink.defaultRoute));
  if (takesAll) {
    add("the bridge takes the nodes' main interface");
  }
  for (const inv of inventory) {
    const carries =
      !!before &&
      (!!before.status?.nodes?.find(n => n.name === inv.node)?.carriesNodeAddress ||
        bridgeCarriesAddress(inv, before.metadata.name));
    if (after) {
      const takes = uplinkTouchesManagement(effectiveUplink({ spec: after }, inv.node), inv);
      add(takes);
      const viaDefaultRoute = !!effectiveUplink({ spec: after }, inv.node)?.defaultRoute;
      if ((takes || viaDefaultRoute) && !carries) {
        moves = true;
      }
    }
    if (before) {
      if (carries) {
        add(`${inv.node}: the bridge carries the node's address`);
      } else {
        add(uplinkTouchesManagement(effectiveUplink(before, inv.node), inv));
      }
    }
  }
  if (before?.status?.nodes?.some(n => n.carriesNodeAddress)) {
    add("the bridge carries a node's address");
  }
  if (reasons.length === 0) {
    return safe();
  }
  return {
    risky: true,
    line: RISK_LINE,
    detail: reasons.slice(0, 4).join('; ') + (reasons.length > 4 ? '; …' : '') + '.',
    movesNodeAddress: moves || (takesAll && inventory.length === 0),
  };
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
    const mgmt = inv.interfaces.filter(i => i.management || i.name === inv.defaultRouteInterface);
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
  };
}

/** The review's line for a Cilium cluster when a node's address moves onto a bridge. */
export const CILIUM_DEVICE_LINE =
  'Cilium is told to use the bridge as its device; its agents restart once.';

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

export const CONFIRM_TIMEOUTS = [
  { value: '1m', label: '1 min' },
  { value: '2m', label: '2 min' },
  { value: '5m', label: '5 min' },
  { value: '10m', label: '10 min' },
];
export const DEFAULT_CONFIRM_TIMEOUT = '2m';

type Annotated = { metadata: { annotations?: Record<string, string> } };

function annotationPath(key: string): string {
  return `/metadata/annotations/${escapePointerToken(key)}`;
}

/** The operations that set (or, with null, remove) the confirm timeout on an object. */
export function timeoutOps(obj: Annotated, timeout: string | null): JsonPatchOp[] {
  const annotations = obj.metadata.annotations;
  if (timeout === null) {
    return annotations && CONFIRM_TIMEOUT_ANNOTATION in annotations
      ? [{ op: 'remove', path: annotationPath(CONFIRM_TIMEOUT_ANNOTATION) }]
      : [];
  }
  if (!annotations) {
    return [
      {
        op: 'add',
        path: '/metadata/annotations',
        value: { [CONFIRM_TIMEOUT_ANNOTATION]: timeout },
      },
    ];
  }
  return [{ op: 'add', path: annotationPath(CONFIRM_TIMEOUT_ANNOTATION), value: timeout }];
}

/**
 * The JSON Patch of a spec change, with the confirm timeout written in the
 * same request (null: no timeout, the change is confirmed at once). Empty
 * when the spec does not change.
 */
export function buildNetworkPatch(
  obj: Annotated & { metadata: { generation?: number; resourceVersion?: string }; spec?: unknown },
  desiredSpec: unknown,
  timeout: string | null
): JsonPatchOp[] {
  const changes =
    obj.spec === undefined
      ? [{ op: 'add' as const, path: '/spec', value: desiredSpec }]
      : diffToOps(obj.spec, desiredSpec, ['spec']);
  if (changes.length === 0) {
    return [];
  }
  return [precondition(obj), ...changes, ...timeoutOps(obj, timeout)];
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
 * "Keep the change": the generation is confirmed and the timeout goes, in
 * one merge patch.
 */
export function confirmPatch(generation: number): Record<string, unknown> {
  return {
    metadata: {
      annotations: {
        [CONFIRMED_GENERATION_ANNOTATION]: String(generation),
        [CONFIRM_TIMEOUT_ANNOTATION]: null,
      },
    },
  };
}

export type UndoPlan =
  | { kind: 'delete' }
  | { kind: 'patch'; ops: JsonPatchOp[] }
  | { kind: 'none'; reason: string };

/**
 * "Undo now": what the operator does at the deadline, done at once. The
 * last confirmed spec (the operator keeps it in an annotation) is written
 * back without a timeout, which the operator takes as confirmed; an object
 * that was never confirmed is deleted.
 */
export function undoPlan(
  obj: Annotated & { metadata: { generation?: number; resourceVersion?: string }; spec?: unknown }
): UndoPlan {
  const last = obj.metadata.annotations?.[LAST_CONFIRMED_SPEC_ANNOTATION];
  if (!last) {
    return { kind: 'delete' };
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

function uplinksText(spec: NetworkBridgeSpec | undefined): string | undefined {
  if (!spec) {
    return undefined;
  }
  return [
    uplinkText(spec.uplink),
    ...(spec.nodes ?? []).map(n => `${n.name}: ${uplinkText(n.uplink)}`),
  ].join('; ');
}

/** What a bridge create or change does, for the review. */
export function describeBridgeChange(
  name: string,
  before: NetworkBridgeSpec | undefined,
  after: NetworkBridgeSpec,
  risk: Risk
): ChangeItem[] {
  const out: (ChangeItem | null)[] = [];
  const severity: ChangeItem['severity'] = risk.risky ? 'warning' : 'info';
  if (!before) {
    out.push({
      key: 'bridge',
      label: `New bridge ${name}`,
      from: 'none',
      to: uplinksText(after)!,
      severity,
      consequence: after.uplink?.defaultRoute
        ? "An OVS bridge is made on every node. The node's address, routes and DNS move from its main interface onto the bridge; the node keeps its address."
        : (after.uplink?.interfaces ?? []).length > 1 ||
          after.nodes?.some(n => (n.uplink.interfaces ?? []).length > 1)
        ? 'An OVS bridge is made on every node, with a bond of the chosen NICs as its uplink.'
        : after.uplink || after.nodes
        ? 'An OVS bridge is made on every node, with the chosen NIC as its uplink.'
        : 'An OVS bridge with no uplink is made on every node: a network inside each node.',
    });
  } else {
    out.push(
      item(
        'uplink',
        'Uplink',
        uplinksText(before),
        uplinksText(after),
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
  if (!spec?.workloadAccess?.enabled) {
    return undefined;
  }
  const namespaces = spec.workloadAccess.namespaces?.length
    ? spec.workloadAccess.namespaces
    : ['default'];
  return namespaces.map(ns => `${ns}/${name}`).join(', ');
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
