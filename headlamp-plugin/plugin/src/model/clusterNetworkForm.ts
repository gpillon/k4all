/*
 * The form of a ClusterNetwork: its presets, the spec it makes, the node
 * addresses filled in from a start address, its validation, and how to use
 * a network from a VM or a pod.
 */

import { addTo, bytesToIP, cidrContains, isNetworkOrBroadcast, parseCIDR, parseIP } from './net';
import { vlanText } from './network';
import { DNS_LABEL, intIn, MTU_MAX, MTU_MIN, networkNameError } from './networkFields';
import { ClusterNetworkObject, ClusterNetworkSpec } from './networkTypes';
import { Issue } from './validation';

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
