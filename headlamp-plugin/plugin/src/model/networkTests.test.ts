/*
 * NetworkTest: the spec a test form makes, its validation, the node × node
 * matrix, the targets, and how a test reads.
 */

import { networkLab } from './fixtures';
import { buildInventory } from './network';
import {
  fitTestForm,
  newTestForm,
  sortTests,
  testMatrix,
  testNamePrefix,
  testNodesOf,
  testSpecOf,
  testSubject,
  testTargets,
  testView,
  validateTestForm,
} from './networkTests';
import { nodeInfosOf } from './nodeSelection';

const lab = networkLab();
const storage = lab.networks.find(n => n.metadata.name === 'storage')!;
const [storageTest, probeTest] = lab.tests;
const ctx = { networks: ['storage', 'workloads'], bridges: ['br-data', 'br-mgmt'] };
const messages = (issues: { message: string }[]) => issues.map(i => i.message);

describe('the test form', () => {
  it('starts on a network with its gateway as a target and its MTU', () => {
    const form = newTestForm(storage);
    expect(form).toMatchObject({
      mode: 'network',
      network: 'storage',
      targets: '192.168.20.1',
      mtu: '9000',
    });
    expect(testSpecOf(form)).toEqual({ network: 'storage', targets: ['192.168.20.1'], mtu: 9000 });
    expect(testNamePrefix(form)).toBe('test-storage-');
    expect(validateTestForm(form, ctx)).toEqual([]);
  });

  it('probes a VLAN on a bridge, with nodes and temporary addresses', () => {
    const form = {
      ...newTestForm(undefined, 'br-data'),
      vlan: '50',
      nodes: ['node-2', 'node-1'],
      addresses: { 'node-1': '192.168.50.11/24', 'node-2': ' ' },
      targets: '192.168.50.1, 192.168.50.2',
    };
    expect(testSpecOf(form)).toEqual({
      probe: {
        bridge: 'br-data',
        vlan: 50,
        addresses: [{ node: 'node-1', address: '192.168.50.11/24' }],
      },
      nodes: ['node-1', 'node-2'],
      targets: ['192.168.50.1', '192.168.50.2'],
    });
    expect(testNamePrefix(form)).toBe('probe-br-data-vlan50-');
    expect(validateTestForm(form, ctx)).toEqual([]);
  });

  it('probes untagged on a bridge, and a VLAN on a raw interface', () => {
    const untagged = newTestForm(undefined, 'br-data');
    expect(testSpecOf(untagged)).toEqual({ probe: { bridge: 'br-data' } });
    expect(testNamePrefix(untagged)).toBe('probe-br-data-untagged-');
    const raw = { ...untagged, probeOn: 'interface' as const, interface: 'eno4', vlan: '30' };
    expect(testSpecOf(raw)).toEqual({ probe: { interface: 'eno4', vlan: 30 } });
    expect(validateTestForm(raw, ctx)).toEqual([]);
    expect(messages(validateTestForm({ ...raw, vlan: '' }, ctx))).toEqual([
      'A probe on a NIC needs a VLAN id from 1 to 4094.',
    ]);
  });

  it('refuses what cannot be tested', () => {
    expect(messages(validateTestForm({ ...newTestForm(storage), network: '' }, ctx))).toEqual([
      'Choose the network to test.',
    ]);
    expect(
      messages(
        validateTestForm(
          {
            ...newTestForm(undefined, 'br-nope'),
            vlan: '5000',
            targets: 'gateway',
            mtu: '90000',
            addresses: { 'node-1': '10.0.0.1' },
          },
          ctx
        )
      )
    ).toEqual([
      'There is no bridge named br-nope.',
      'A VLAN id is a number from 1 to 4094. Leave it empty to probe untagged.',
      'node-1: write the address with its prefix length, such as 192.168.30.11/24.',
      '"gateway" is not an IP address.',
      'The MTU is a number from 576 to 9216.',
    ]);
  });

  it('refuses a probe address in use, as the operator does', () => {
    const inv = (node: string, address: string, gateway: string) => ({
      node,
      interfaces: [{ name: 'ens18', type: 'ethernet', state: 'up', addresses: [address] }],
      defaultRouteInterface: 'ens18',
      defaultGateway: gateway,
      dnsServers: [],
      source: 'nodeconfig' as const,
    });
    const inventory = [
      inv('n1', '192.168.6.200/24', '192.168.6.1'),
      inv('n2', '192.168.6.201/24', '192.168.6.254'),
    ];
    const probe = (addresses: Record<string, string>, nodes: string[] = []) =>
      validateTestForm(
        { ...newTestForm(undefined, 'br-data'), addresses, nodes },
        { ...ctx, inventory }
      ).filter(i => i.severity === 'error');
    // A free address in the node's own subnet is fine: the probe adds no route.
    expect(probe({ n1: '192.168.6.204/24' })).toEqual([]);
    expect(messages(probe({ n1: '192.168.6.200/24' }))).toEqual([
      "n1: 192.168.6.200 is the address of n1's interface ens18: give the probe an address nobody has.",
    ]);
    expect(messages(probe({ n1: '192.168.6.201/24' }))).toEqual([
      "n1: 192.168.6.201 is the address of n2's interface ens18: give the probe an address nobody has.",
    ]);
    expect(messages(probe({ n1: '192.168.6.1/24' }))).toEqual([
      'n1: 192.168.6.1 is the default gateway of n1: give the probe an address nobody has.',
    ]);
    expect(messages(probe({ n1: '192.168.6.254/24' }))).toEqual([
      'n1: 192.168.6.254 is the default gateway of n2: give the probe an address nobody has.',
    ]);
    expect(probe({ n1: '192.168.6.204/24', n2: '192.168.6.204/24' })).toMatchObject([
      {
        field: 'address:n2',
        message: 'n2: 192.168.6.204 is given to n1 too: give each node its own address.',
      },
    ]);
    // Only the nodes that take part count.
    expect(probe({ n1: '192.168.6.204/24', n2: '192.168.6.204/24' }, ['n1'])).toEqual([]);
  });

  it('warns that targets need addresses in their subnet', () => {
    const issues = validateTestForm(
      { ...newTestForm(undefined, 'br-data'), vlan: '50', targets: '192.168.50.1' },
      ctx
    );
    expect(issues).toHaveLength(1);
    expect(issues[0].severity).toBe('warning');
  });
});

describe('the nodes of a test', () => {
  const fx = networkLab();
  // br-data on node-1 and node-2 only; storage and migration are on it.
  fx.bridges.find(b => b.metadata.name === 'br-data')!.spec!.nodeSelector = {
    matchExpressions: [
      { key: 'kubernetes.io/hostname', operator: 'In', values: ['node-1', 'node-2'] },
    ],
  };
  const data = {
    networks: fx.networks,
    bridges: fx.bridges,
    inventory: buildInventory(fx.nodeConfigs, [], fx.nodes),
    nodeInfos: nodeInfosOf(fx.nodes),
  };

  it('are those of the network, of the bridge, or with the NIC', () => {
    expect(testNodesOf(newTestForm(storage), data)).toEqual(['node-1', 'node-2']);
    expect(testNodesOf(newTestForm(undefined, 'br-data'), data)).toEqual(['node-1', 'node-2']);
    expect(testNodesOf(newTestForm(undefined, 'br-mgmt'), data)).toEqual([
      'node-1',
      'node-2',
      'node-3',
    ]);
    const onNic = { ...newTestForm(), probeOn: 'interface' as const, interface: 'eno4' };
    expect(testNodesOf(onNic, data)).toEqual(['node-1', 'node-2', 'node-3']);
    expect(testNodesOf({ ...onNic, interface: 'eno9' }, data)).toEqual([]);
    expect(testNodesOf({ ...newTestForm(), mode: 'network', network: 'gone' }, data)).toEqual([]);
  });

  it('keep no node or address outside them', () => {
    const form = {
      ...newTestForm(undefined, 'br-mgmt'),
      nodes: ['node-1', 'node-3'],
      addresses: { 'node-1': '10.0.50.1/24', 'node-2': '10.0.50.2/24', 'node-3': '10.0.50.3/24' },
    };
    expect(fitTestForm({ ...form, bridge: 'br-data' }, data)).toMatchObject({
      nodes: ['node-1'],
      addresses: { 'node-1': '10.0.50.1/24' },
    });
    // No node ticked: the addresses of every node it can run on stay.
    expect(fitTestForm({ ...form, nodes: [], bridge: 'br-data' }, data).addresses).toEqual({
      'node-1': '10.0.50.1/24',
      'node-2': '10.0.50.2/24',
    });
  });
});

describe('the result', () => {
  it('shapes the node × node matrix', () => {
    const m = testMatrix(storageTest);
    expect(m.nodes).toEqual(['node-1', 'node-2', 'node-3']);
    expect(m.cells['node-1']['node-1'].state).toBe('self');
    expect(m.cells['node-1']['node-2']).toMatchObject({ state: 'ok', text: '0.31 ms' });
    expect(m.cells['node-3']['node-1']).toMatchObject({
      state: 'degraded',
      text: 'MTU does not pass',
    });
    expect(m.cells['node-3']['node-1'].title).toBe(
      'node-3 → node-1: reachable, address 192.168.20.11, 0% loss, round trip 0.51 ms, MTU does not pass, MAC 3C:EC:EF:00:01:02'
    );
    expect(m.sources['node-2']).toEqual({
      address: '192.168.20.12',
      interface: 'storage',
      message: undefined,
    });
  });

  it('lists the targets per node', () => {
    const m = testMatrix(storageTest);
    const targets = testTargets(storageTest, m.nodes);
    expect(targets).toHaveLength(1);
    expect(targets[0].target).toBe('192.168.20.1');
    expect(targets[0].cells.map(c => [c.node, c.cell.state, c.cell.text])).toEqual([
      ['node-1', 'ok', '0.62 ms'],
      ['node-2', 'fail', '100% loss'],
      ['node-3', 'ok', '0.62 ms'],
    ]);
  });

  it('shows a running test as far as it got', () => {
    const m = testMatrix(probeTest);
    expect(m.nodes).toEqual(['node-1', 'node-2']);
    expect(m.cells['node-1']['node-2'].state).toBe('ok');
    expect(m.cells['node-2']['node-1']).toMatchObject({ state: 'pending', text: '…' });
    expect(testView(probeTest)).toMatchObject({ label: 'Running', busy: true });
  });

  it('tells a peer that answers ARP but drops pings, and a finished test with holes', () => {
    const m = testMatrix({
      metadata: { name: 't' },
      spec: { nodes: ['a', 'b'] },
      status: {
        phase: 'Failed',
        results: [{ from: 'a', to: 'b', kind: 'node', reachable: false, mac: 'AA:BB:CC:00:00:01' }],
      },
    });
    expect(m.cells.a.b).toMatchObject({ state: 'fail', text: 'no ping, ARP ok' });
    expect(m.cells.b.a).toMatchObject({ state: 'pending', text: 'no result' });
  });

  it('reads a test in one line', () => {
    expect(testView(storageTest)).toMatchObject({
      tone: 'error',
      label: 'Failed',
      counts: '2 of 9 pings failed',
    });
    expect(
      testView({
        metadata: {},
        status: {
          phase: 'Succeeded',
          results: [{ from: 'a', to: 'b', kind: 'node', reachable: true }],
        },
      })
    ).toMatchObject({ tone: 'success', label: 'Passed', counts: '1/1 pings passed' });
    expect(testView({ metadata: {}, status: { phase: 'Error' } }).label).toBe('Could not run');
    expect(testView({ metadata: {} }).label).toBe('Pending');
    expect(testSubject(storageTest)).toBe('storage');
    expect(testSubject(probeTest)).toBe('VLAN 50 on br-data');
    expect(testSubject({ metadata: {}, spec: { probe: { interface: 'eno4' } } })).toBe(
      'untagged on eno4'
    );
  });

  it('sorts the newest first', () => {
    expect(sortTests(lab.tests).map(t => t.metadata.name)).toEqual([
      'probe-br-data-vlan50-q9m4t',
      'test-storage-x7k2p',
    ]);
  });
});
