/*
 * NetworkTest on the Network page: the spec a test form makes, the matrix
 * of who reached whom, the targets, and one line that says how it went.
 */

import { splitList } from './clusterNetworkForm';
import { Tone } from './components';
import { parseCIDR, parseIP, sameIP } from './net';
import { NodeInventory, nodesOfBridge } from './network';
import { MTU_MAX, MTU_MIN } from './networkFields';
import {
  ClusterNetworkObject,
  NetworkBridgeObject,
  NetworkTestObject,
  NetworkTestResult,
  NetworkTestSpec,
} from './networkTypes';
import { natural, NodeInfo } from './nodeSelection';
import { Issue } from './validation';

export type TestMode = 'network' | 'probe';

export interface TestForm {
  mode: TestMode;
  /** mode network. */
  network: string;
  /** mode probe: on a bridge, or on a NIC or bond that is no bridge's port. */
  probeOn: 'bridge' | 'interface';
  bridge: string;
  interface: string;
  vlan: string;
  /** Temporary addresses, node → address/prefix; empty: link-local ones. */
  addresses: Record<string, string>;
  /** Empty: every node the network or the bridge is on. */
  nodes: string[];
  /** Comma or space separated. */
  targets: string;
  /** Empty: no MTU check. */
  mtu: string;
}

/** A test form, on a network (its gateway is the first target) or as a probe. */
export function newTestForm(network?: ClusterNetworkObject, bridge = ''): TestForm {
  return {
    mode: network ? 'network' : 'probe',
    network: network?.metadata.name ?? '',
    probeOn: 'bridge',
    bridge,
    interface: '',
    vlan: '',
    addresses: {},
    nodes: [],
    targets: network?.spec?.gateway ?? '',
    mtu: network?.spec?.mtu ? String(network.spec.mtu) : '',
  };
}

export interface TestNodesContext {
  networks: ClusterNetworkObject[];
  bridges: NetworkBridgeObject[];
  inventory: NodeInventory[];
  nodeInfos: NodeInfo[];
}

/**
 * The nodes a test form can run on: those of the network's bridge, of the
 * bridge probed, or those with the NIC probed (every node while no NIC is
 * named or no node has reported its NICs).
 */
export function testNodesOf(form: TestForm, ctx: TestNodesContext): string[] {
  const ofBridge = (bridge: string) =>
    bridge ? nodesOfBridge(bridge, ctx.bridges, ctx.inventory, ctx.nodeInfos) : [];
  if (form.mode === 'network') {
    const net = ctx.networks.find(n => n.metadata.name === form.network);
    return ofBridge(net?.spec?.bridge ?? '');
  }
  if (form.probeOn === 'bridge') {
    return ofBridge(form.bridge);
  }
  const nic = form.interface.trim();
  if (!nic || ctx.inventory.length === 0) {
    return ctx.nodeInfos.map(n => n.name);
  }
  return ctx.inventory
    .filter(inv => inv.interfaces.some(i => i.name === nic))
    .map(inv => inv.node)
    .filter(node => ctx.nodeInfos.length === 0 || ctx.nodeInfos.some(n => n.name === node));
}

/**
 * A test form with no node ticked and no temporary address outside the
 * nodes it can run on (of those ticked, when some are).
 */
export function fitTestForm(form: TestForm, ctx: TestNodesContext): TestForm {
  const testable = testNodesOf(form, ctx);
  const nodes = form.nodes.filter(n => testable.includes(n));
  const on = nodes.length > 0 ? nodes : testable;
  const addresses: Record<string, string> = {};
  for (const node of Object.keys(form.addresses).filter(n => on.includes(n))) {
    addresses[node] = form.addresses[node];
  }
  return { ...form, nodes, addresses };
}

function num(text: string, min: number, max: number): number | null {
  if (!/^\d+$/.test(text.trim())) {
    return null;
  }
  const n = Number(text.trim());
  return n >= min && n <= max ? n : null;
}

export function testSpecOf(form: TestForm): NetworkTestSpec {
  const spec: NetworkTestSpec = {};
  if (form.mode === 'network') {
    spec.network = form.network;
  } else {
    const vlan = num(form.vlan, 1, 4094);
    const addresses = Object.keys(form.addresses)
      .sort()
      .filter(n => form.addresses[n].trim())
      .map(node => ({ node, address: form.addresses[node].trim() }));
    spec.probe = {
      ...(form.probeOn === 'bridge' ? { bridge: form.bridge } : { interface: form.interface }),
      ...(vlan !== null ? { vlan } : {}),
      ...(addresses.length > 0 ? { addresses } : {}),
    };
  }
  if (form.nodes.length > 0) {
    spec.nodes = [...form.nodes].sort();
  }
  const targets = splitList(form.targets);
  if (targets.length > 0) {
    spec.targets = targets;
  }
  const mtu = num(form.mtu, MTU_MIN, MTU_MAX);
  if (mtu !== null) {
    spec.mtu = mtu;
  }
  return spec;
}

/** The generateName of a test: "test-storage-", "probe-vlan30-". */
export function testNamePrefix(form: TestForm): string {
  const clean = (s: string) =>
    s
      .toLowerCase()
      .replace(/[^a-z0-9-]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .slice(0, 40);
  if (form.mode === 'network') {
    return `test-${clean(form.network) || 'network'}-`;
  }
  const on = clean(form.probeOn === 'bridge' ? form.bridge : form.interface) || 'probe';
  return `probe-${on}-${form.vlan.trim() ? `vlan${form.vlan.trim()}` : 'untagged'}-`;
}

/**
 * The probe addresses the operator refuses, as it does (networktest_plan.go,
 * probeAddressesInUse): an address a node of the test is given that is a
 * node's own, a node's default gateway, or given to another node of the
 * test too. A free address in a node's own subnet is fine. Only the nodes
 * that take part count. node → why, in node order.
 */
function probeAddressesInUse(form: TestForm, inventory: NodeInventory[]): [string, string][] {
  const out: [string, string][] = [];
  const given = new Map<string, string>();
  const nodes = Object.keys(form.addresses)
    .filter(n => form.nodes.length === 0 || form.nodes.includes(n))
    .sort();
  const nobody = 'give the probe an address nobody has.';
  for (const node of nodes) {
    const cidr = parseCIDR(form.addresses[node]);
    if (!cidr) {
      continue;
    }
    const ip = form.addresses[node].trim().split('/')[0];
    const key = cidr.address.join(',');
    const other = given.get(key);
    if (other) {
      out.push([node, `${ip} is given to ${other} too: give each node its own address.`]);
      continue;
    }
    given.set(key, node);
    const why = inventory
      .map(inv => {
        if (inv.defaultGateway && sameIP(inv.defaultGateway, ip)) {
          return `${ip} is the default gateway of ${inv.node}: ${nobody}`;
        }
        const owner = inv.interfaces.find(i =>
          (i.addresses ?? []).some(a => sameIP(a.split('/')[0], ip))
        );
        return owner && `${ip} is the address of ${inv.node}'s interface ${owner.name}: ${nobody}`;
      })
      .find(Boolean);
    if (why) {
      out.push([node, why]);
    }
  }
  return out;
}

export function validateTestForm(
  form: TestForm,
  ctx: {
    networks: string[];
    bridges: string[];
    /** The nodes' networks, to refuse a probe address in use. */
    inventory?: NodeInventory[];
  }
): Issue[] {
  const issues: Issue[] = [];
  const error = (field: string, message: string) =>
    issues.push({ field, severity: 'error', message });
  if (form.mode === 'network') {
    if (!form.network) {
      error('network', 'Choose the network to test.');
    } else if (!ctx.networks.includes(form.network)) {
      error('network', `There is no network named ${form.network}.`);
    }
  } else {
    if (form.probeOn === 'bridge') {
      if (!form.bridge) {
        error('bridge', 'Choose the bridge to probe on.');
      } else if (!ctx.bridges.includes(form.bridge)) {
        error('bridge', `There is no bridge named ${form.bridge}.`);
      }
      if (form.vlan.trim() && num(form.vlan, 1, 4094) === null) {
        error('vlan', 'A VLAN id is a number from 1 to 4094. Leave it empty to probe untagged.');
      }
    } else {
      if (!form.interface.trim()) {
        error('interface', 'Name the NIC or the bond to probe on.');
      } else if (form.interface.trim().length > 15) {
        error('interface', 'An interface name has at most 15 characters.');
      }
      if (num(form.vlan, 1, 4094) === null) {
        error('vlan', 'A probe on a NIC needs a VLAN id from 1 to 4094.');
      }
    }
    for (const node of Object.keys(form.addresses).sort()) {
      const text = form.addresses[node].trim();
      if (text && !parseCIDR(text)) {
        error(
          `address:${node}`,
          `${node}: write the address with its prefix length, such as 192.168.30.11/24.`
        );
      }
    }
    for (const [node, why] of probeAddressesInUse(form, ctx.inventory ?? [])) {
      error(`address:${node}`, `${node}: ${why}`);
    }
  }
  const targets = splitList(form.targets);
  for (const t of targets) {
    if (!parseIP(t)) {
      error('targets', `"${t}" is not an IP address.`);
    }
  }
  if (targets.length > 16) {
    error('targets', 'A test takes at most 16 targets.');
  }
  if (
    targets.length > 0 &&
    form.mode === 'probe' &&
    !Object.values(form.addresses).some(a => a.trim())
  ) {
    issues.push({
      field: 'targets',
      severity: 'warning',
      message:
        'Targets answer only to an address in their subnet: give the nodes temporary addresses.',
    });
  }
  if (form.mtu.trim() && num(form.mtu, MTU_MIN, MTU_MAX) === null) {
    error('mtu', `The MTU is a number from ${MTU_MIN} to ${MTU_MAX}.`);
  }
  return issues;
}

// ----------------------------------------------------------------- result

export type CellState = 'self' | 'ok' | 'fail' | 'degraded' | 'pending';

export interface MatrixCell {
  state: CellState;
  result?: NetworkTestResult;
  /** "0.41 ms", "100% loss", "MTU too big". */
  text: string;
  /** For the tooltip and for screen readers. */
  title: string;
}

export interface TestMatrix {
  /** Rows and columns, in name order. */
  nodes: string[];
  /** cells[from][to]. */
  cells: Record<string, Record<string, MatrixCell>>;
  /** node → the address and interface it tested from, or why it could not. */
  sources: Record<string, { address?: string; interface?: string; message?: string }>;
}

function cellOf(
  from: string,
  to: string,
  r: NetworkTestResult | undefined,
  done: boolean
): MatrixCell {
  if (!r) {
    return {
      state: 'pending',
      text: done ? 'no result' : '…',
      title: done ? `${from} → ${to}: no result` : `${from} → ${to}: not tested yet`,
    };
  }
  const facts = [
    r.address ? `address ${r.address}` : '',
    r.lossPercent !== undefined ? `${r.lossPercent}% loss` : '',
    r.rtt ? `round trip ${r.rtt}` : '',
    r.mtuOK === true ? 'MTU passes' : r.mtuOK === false ? 'MTU does not pass' : '',
    r.mac ? `MAC ${r.mac}` : '',
    r.message ?? '',
  ].filter(Boolean);
  const title = `${from} → ${to}: ${r.reachable ? 'reachable' : 'not reachable'}${
    facts.length ? `, ${facts.join(', ')}` : ''
  }`;
  if (!r.reachable) {
    return {
      state: 'fail',
      result: r,
      text: r.mac
        ? 'no ping, ARP ok'
        : r.lossPercent !== undefined
        ? `${r.lossPercent}% loss`
        : 'no answer',
      title,
    };
  }
  if (r.mtuOK === false) {
    return { state: 'degraded', result: r, text: 'MTU does not pass', title };
  }
  if ((r.lossPercent ?? 0) > 0) {
    return { state: 'degraded', result: r, text: `${r.lossPercent}% loss`, title };
  }
  return { state: 'ok', result: r, text: r.rtt || 'ok', title };
}

export function isTestDone(test: NetworkTestObject): boolean {
  const phase = test.status?.phase;
  return phase === 'Succeeded' || phase === 'Failed' || phase === 'Error';
}

/** Who reached whom: one row per node that pings, one column per node pinged. */
export function testMatrix(test: NetworkTestObject): TestMatrix {
  const results = (test.status?.results ?? []).filter(r => r.kind === 'node');
  const names = new Set<string>([
    ...(test.spec?.nodes ?? []),
    ...(test.status?.nodes ?? []).map(n => n.name),
    ...results.flatMap(r => [r.from, r.to]),
  ]);
  const nodes = [...names].sort(natural);
  const done = isTestDone(test);
  const cells: TestMatrix['cells'] = {};
  for (const from of nodes) {
    cells[from] = {};
    for (const to of nodes) {
      cells[from][to] =
        from === to
          ? { state: 'self', text: '', title: from }
          : cellOf(
              from,
              to,
              results.find(r => r.from === from && r.to === to),
              done
            );
    }
  }
  const sources: TestMatrix['sources'] = {};
  for (const n of test.status?.nodes ?? []) {
    sources[n.name] = { address: n.address, interface: n.interface, message: n.message };
  }
  return { nodes, cells, sources };
}

export interface TargetRow {
  target: string;
  /** One cell per node, in the matrix's node order. */
  cells: { node: string; cell: MatrixCell }[];
}

/** The extra targets: per target, how each node reached it. */
export function testTargets(test: NetworkTestObject, nodes: string[]): TargetRow[] {
  const results = (test.status?.results ?? []).filter(r => r.kind === 'target');
  const targets = [...new Set([...(test.spec?.targets ?? []), ...results.map(r => r.to)])];
  const done = isTestDone(test);
  return targets.map(target => ({
    target,
    cells: nodes.map(node => ({
      node,
      cell: cellOf(
        node,
        target,
        results.find(r => r.from === node && r.to === target),
        done
      ),
    })),
  }));
}

export interface TestView {
  tone: Tone;
  label: string;
  busy: boolean;
  icon: string;
  /** "6/6 pings passed", "2 of 8 pings failed": a ping is one result (the API calls it a probe). */
  counts: string;
}

export function testView(test: NetworkTestObject): TestView {
  const results = test.status?.results ?? [];
  const bad = results.filter(r => !r.reachable || r.mtuOK === false).length;
  const counts =
    results.length === 0
      ? ''
      : bad === 0
      ? `${results.length}/${results.length} pings passed`
      : `${bad} of ${results.length} pings failed`;
  switch (test.status?.phase) {
    case 'Succeeded':
      return {
        tone: 'success',
        label: 'Passed',
        busy: false,
        icon: 'mdi:check-circle-outline',
        counts,
      };
    case 'Failed':
      return {
        tone: 'error',
        label: 'Failed',
        busy: false,
        icon: 'mdi:alert-circle-outline',
        counts,
      };
    case 'Error':
      return {
        tone: 'warning',
        label: 'Could not run',
        busy: false,
        icon: 'mdi:alert-outline',
        counts,
      };
    case 'Running':
      return { tone: 'info', label: 'Running', busy: true, icon: 'mdi:sync', counts };
    default:
      return { tone: 'neutral', label: 'Pending', busy: true, icon: 'mdi:timer-outline', counts };
  }
}

/** "storage" or "VLAN 30 on br-data": what a test tested. */
export function testSubject(test: NetworkTestObject): string {
  if (test.spec?.network) {
    return test.spec.network;
  }
  const probe = test.spec?.probe;
  if (!probe) {
    return '';
  }
  const vlan = probe.vlan === undefined ? 'untagged' : `VLAN ${probe.vlan}`;
  return `${vlan} on ${probe.bridge ?? probe.interface ?? '?'}`;
}

/** Tests, the newest first. */
export function sortTests(tests: NetworkTestObject[]): NetworkTestObject[] {
  const at = (t: NetworkTestObject) => Date.parse(t.metadata.creationTimestamp ?? '') || 0;
  return [...tests].sort(
    (a, b) => at(b) - at(a) || (b.metadata.name ?? '').localeCompare(a.metadata.name ?? '')
  );
}
