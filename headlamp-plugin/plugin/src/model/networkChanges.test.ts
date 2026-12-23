/*
 * The review's change list of a bridge or a network change.
 */

import { networkLab } from './fixtures';
import { buildInventory } from './network';
import { describeBridgeChange, describeNetworkChange } from './networkChanges';
import { bridgeNodePlan, bridgeRisk, RISK_LINE, SAFE_LINE } from './networkRisk';
import { nodeInfosOf } from './nodeSelection';

const lab = () => {
  const f = networkLab();
  return {
    ...f,
    inventory: buildInventory(f.nodeConfigs, [], f.nodes),
    infos: nodeInfosOf(f.nodes),
  };
};

describe('the review', () => {
  it('describes a new bridge by its uplink', () => {
    const safe = { risky: false, line: SAFE_LINE, movesNodeAddress: false, addressMoves: [], addressBack: [] };
    const items = describeBridgeChange(
      'br-work',
      undefined,
      { uplink: { interfaces: ['eno4'] }, mtu: 9000 },
      safe
    );
    expect(items.map(i => [i.label, i.from, i.to, i.severity])).toEqual([
      ['New bridge br-work', 'none', 'eno4', 'info'],
      ['MTU', 'not set', '9000', 'info'],
    ]);
    const risky = {
      risky: true,
      line: RISK_LINE,
      movesNodeAddress: true,
      addressMoves: ['k4all-1'], addressBack: [],
    };
    const main = describeBridgeChange('br0', undefined, { uplink: { defaultRoute: true } }, risky);
    expect(main[0].severity).toBe('warning');
    expect(main[0].consequence).toMatch(/the node keeps its address/);
  });

  it('describes an uplink change', () => {
    const data = lab().bridges.find(b => b.metadata.name === 'br-data')!;
    const items = describeBridgeChange(
      'br-data',
      data.spec,
      { ...data.spec, uplink: { interfaces: ['eno2', 'eno3'], bond: { mode: 'active-backup' } } },
      { risky: false, line: SAFE_LINE, movesNodeAddress: false, addressMoves: [], addressBack: [] }
    );
    expect(items).toHaveLength(1);
    expect(items[0]).toMatchObject({
      label: 'Uplink',
      from: 'eno2 + eno3 (bond-br-data, LACP)',
      to: 'eno2 + eno3 (bond-br-data, active-backup)',
      severity: 'warning',
    });
  });

  it('says, node by node, where a new bridge goes and which nodes it leaves alone', () => {
    const l = lab();
    const spec = {
      nodeSelector: {
        matchExpressions: [
          { key: 'kubernetes.io/hostname', operator: 'In' as const, values: ['node-1', 'node-2'] },
        ],
      },
      uplink: { interfaces: ['eno4'] },
    };
    const plan = bridgeNodePlan(null, spec, { nodes: l.infos, networks: l.networks });
    expect(plan.map(p => [p.node, p.kind, p.after])).toEqual([
      ['node-1', 'new', 'eno4'],
      ['node-2', 'new', 'eno4'],
      ['node-3', 'untouched', undefined],
    ]);
    const safe = { risky: false, line: SAFE_LINE, movesNodeAddress: false, addressMoves: [], addressBack: [] };
    const items = describeBridgeChange('br-work', undefined, spec, safe, { nodes: l.infos, plan });
    expect(items[0].consequence).toBe(
      'An OVS bridge is made on node-1, node-2, with the chosen NIC as its uplink.'
    );
    expect(items[1]).toMatchObject({
      label: 'Nodes',
      to: 'node-1, node-2 (2 of 3 nodes)',
      consequence: 'node-3 is not touched.',
    });
  });

  it('warns when an edit takes the bridge off a node that has addresses on it', () => {
    const l = lab();
    const data = l.bridges.find(b => b.metadata.name === 'br-data')!;
    const after = {
      ...data.spec!,
      nodeSelector: { matchLabels: { rack: 'a' } },
    };
    const plan = bridgeNodePlan(data, after, { nodes: l.infos, networks: l.networks });
    expect(plan.map(p => [p.node, p.kind])).toEqual([
      ['node-1', 'same'],
      ['node-2', 'same'],
      ['node-3', 'remove'],
    ]);
    // migration never reached node-3: the address it is to have counts too.
    expect(plan[2].lost).toEqual(['storage 192.168.20.13/24', 'migration 192.168.40.13/24']);
    expect(plan[2].text).toBe(
      'The bridge is removed from the node: eno2 and eno3 become free. Its networks go with it: the node loses storage 192.168.20.13/24, migration 192.168.40.13/24.'
    );
    const risk = bridgeRisk(data, after, l.inventory, l.infos);
    const items = describeBridgeChange('br-data', data.spec, after, risk, { nodes: l.infos, plan });
    expect(items.map(i => [i.key, i.from, i.to, i.severity])).toEqual([
      ['nodes', 'every node (3)', 'node-1, node-2 (2 of 3 nodes)', 'warning'],
      ['lost:node-3', 'storage 192.168.20.13/24, migration 192.168.40.13/24', 'none', 'warning'],
    ]);
  });

  it('describes a network, new and changed', () => {
    const safe = { risky: false, line: SAFE_LINE, movesNodeAddress: false, addressMoves: [], addressBack: [] };
    const storage = lab().networks.find(n => n.metadata.name === 'storage')!;
    const created = describeNetworkChange('storage', undefined, storage.spec!, safe);
    expect(created[0]).toMatchObject({ label: 'New network storage', to: 'VLAN 20 on br-data' });
    expect(created.map(i => i.label)).toEqual([
      'New network storage',
      'Subnet',
      'Gateway',
      'MTU',
      'Roles',
      'Node access',
    ]);
    const changed = describeNetworkChange(
      'storage',
      storage.spec,
      { ...storage.spec!, vlan: 21, nodeAccess: undefined, workloadAccess: { enabled: true } },
      safe
    );
    expect(changed.map(i => [i.label, i.from, i.to, i.severity])).toEqual([
      ['VLAN', 'VLAN 20', 'VLAN 21', 'warning'],
      [
        'Node access',
        'node-1 192.168.20.11/24, node-2 192.168.20.12/24, node-3 192.168.20.13/24',
        'none',
        'warning',
      ],
      ['VMs and pods', 'no access', 'default/storage', 'info'],
    ]);
  });
});
