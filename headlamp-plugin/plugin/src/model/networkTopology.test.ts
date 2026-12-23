/*
 * The topology of the Network page as data: the elements and lines of a
 * node, what a hover lights up, identical nodes, and the layout (boxes in
 * their columns, no two on one spot, lines from right edge to left edge).
 */

import {
  networkLab,
  networkNodeConfig,
  networkSingleNode,
  nic,
  nodeNetworkState,
} from './fixtures';
import { buildInventory, INTERFACE_NAME_MAX, inventoryFromNodeNetworkState } from './network';
import {
  buildNodeTopology,
  buildTopology,
  COLUMN_OF,
  highlightOf,
  LAYOUT,
  layoutNode,
  NodeTopology,
  pathOf,
  sameAs,
} from './networkTopology';
import { nodeInfosOf } from './nodeSelection';

const labTopology = () => {
  const lab = networkLab();
  return buildTopology(buildInventory(lab.nodeConfigs, [], lab.nodes), lab.bridges, lab.networks);
};
const ids = (t: NodeTopology, kind?: string) =>
  t.elements.filter(e => !kind || e.kind === kind).map(e => e.id);
const el = (t: NodeTopology, id: string) => t.elements.find(e => e.id === id)!;
const edges = (t: NodeTopology) => t.edges.map(e => `${e.from} > ${e.to}`).sort();

describe('one node with one NIC', () => {
  const single = networkSingleNode();
  const t = buildNodeTopology(buildInventory(single.nodeConfigs, [], single.nodes)[0], [], []);

  it('draws the NIC and the node address it carries', () => {
    expect(ids(t)).toEqual(['nic:ens18', 'use:nic:ens18']);
    expect(el(t, 'nic:ens18')).toMatchObject({ management: true, free: false });
    expect(el(t, 'use:nic:ens18')).toMatchObject({
      name: 'Main address',
      detail: '192.168.6.200/24',
      management: true,
    });
    expect(edges(t)).toEqual(['nic:ens18 > use:nic:ens18']);
    expect(t.summary).toBe('1 NIC · 0 bridges · 0 networks');
    expect(t.worst).toBe('up');
  });

  it('calls an address on another NIC a node address, as the glossary does', () => {
    const inv = buildInventory(single.nodeConfigs, [], single.nodes)[0];
    const second = {
      ...inv,
      interfaces: [
        ...inv.interfaces,
        { name: 'ens19', type: 'ethernet', state: 'up', addresses: ['10.0.9.5/24'] },
      ],
    };
    expect(el(buildNodeTopology(second, [], []), 'use:nic:ens19')).toMatchObject({
      name: 'Node address',
      detail: '10.0.9.5/24',
    });
  });

  it('lays it out on one row', () => {
    const layout = layoutNode(t);
    expect(layout.boxes['nic:ens18'].y).toBe(layout.boxes['use:nic:ens18'].y);
    expect(layout.height).toBe(LAYOUT.pad * 2 + LAYOUT.normal.rowH);
    expect(layout.edges).toHaveLength(1);
  });
});

describe('the legacy bridge, read from nmstate', () => {
  const inv = inventoryFromNodeNetworkState(nodeNetworkState(), ['192.168.6.200']);
  const t = buildNodeTopology(inv, [], []);

  it('draws NIC, adopted bridge, its node port and the node address', () => {
    expect(ids(t)).toEqual([
      'nic:ens18',
      'nic:ens19',
      'bridge:ovs-bridge',
      'network:port:ovs-bridge',
      'use:network:port:ovs-bridge',
    ]);
    expect(el(t, 'bridge:ovs-bridge')).toMatchObject({ managed: false, management: true });
    expect(el(t, 'bridge:ovs-bridge').view.label).toBe('Adopted (legacy)');
    expect(el(t, 'nic:ens18').management).toBe(true);
    expect(el(t, 'nic:ens19')).toMatchObject({ free: true });
    expect(el(t, 'nic:ens19').view.label).toBe('Free, no link');
    expect(edges(t)).toEqual([
      'bridge:ovs-bridge > network:port:ovs-bridge',
      'network:port:ovs-bridge > use:network:port:ovs-bridge',
      'nic:ens18 > bridge:ovs-bridge',
    ]);
  });
});

describe('three nodes with a bond, two bridges and three networks', () => {
  const topologies = labTopology();
  const t = topologies[0];

  it('draws every element once', () => {
    expect(ids(t, 'nic')).toEqual(['nic:eno1', 'nic:eno2', 'nic:eno3', 'nic:eno4']);
    expect(ids(t, 'bond')).toEqual(['bond:bond-br-data']);
    expect(ids(t, 'bridge')).toEqual(['bridge:br-data', 'bridge:br-mgmt']);
    expect(ids(t, 'network')).toEqual([
      'network:storage',
      'network:workloads',
      'network:migration',
      'network:port:br-mgmt',
    ]);
    expect(ids(t, 'use')).toEqual([
      'use:network:storage:node',
      'use:network:workloads:workloads',
      'use:network:migration:node',
      'use:network:port:br-mgmt',
    ]);
    expect(new Set(ids(t)).size).toBe(ids(t).length);
    expect(t.summary).toBe('4 NICs, 1 free · 2 bridges · 3 networks');
  });

  it('joins ports to their controllers and networks to who uses them', () => {
    expect(edges(t)).toEqual([
      'bond:bond-br-data > bridge:br-data',
      'bridge:br-data > network:migration',
      'bridge:br-data > network:storage',
      'bridge:br-data > network:workloads',
      'bridge:br-mgmt > network:port:br-mgmt',
      'network:migration > use:network:migration:node',
      'network:port:br-mgmt > use:network:port:br-mgmt',
      'network:storage > use:network:storage:node',
      'network:workloads > use:network:workloads:workloads',
      'nic:eno1 > bridge:br-mgmt',
      'nic:eno2 > bond:bond-br-data',
      'nic:eno3 > bond:bond-br-data',
    ]);
  });

  it('says what each element is and how it is', () => {
    expect(el(t, 'nic:eno2').detail).toBe('10 Gb/s · sw-core-1 · Te1/0/2');
    expect(el(t, 'bond:bond-br-data').detail).toBe('LACP');
    expect(el(t, 'bridge:br-mgmt')).toMatchObject({ managed: true, management: true });
    expect(el(t, 'network:storage')).toMatchObject({
      detail: 'VLAN 20 · 192.168.20.0/24',
      network: 'storage',
      bridge: 'br-data',
    });
    expect(el(t, 'use:network:storage:node').detail).toBe('192.168.20.11/24');
    expect(el(t, 'use:network:workloads:workloads')).toMatchObject({
      name: 'VMs and pods',
      detail: 'default/workloads',
    });
    expect(el(t, 'network:workloads').view.state).toBe('waiting');
    expect(el(t, 'use:network:port:br-mgmt')).toMatchObject({
      name: 'Main address',
      detail: '192.168.1.11/24',
      management: true,
    });
  });

  it('shows the failed node, with the message of nmstate, and the node not reached', () => {
    const [n1, n2, n3] = topologies;
    expect(el(n1, 'network:migration').view.state).toBe('up');
    expect(el(n2, 'network:migration').view.state).toBe('failed');
    expect(el(n2, 'network:migration').message).toMatch(/nmstate rolled the node back/);
    expect(el(n3, 'network:migration').view.state).toBe('pending');
    expect(el(n3, 'use:network:migration:node').detail).toBe('192.168.40.13/24 (not set yet)');
    expect(n1.worst).toBe('waiting');
    expect(n2.worst).toBe('failed');
    expect(el(n3, 'nic:eno4').view.label).toBe('Free, no link');
  });

  it('lights up the path of an element, and the same network on the other nodes', () => {
    expect([...pathOf(t, 'nic:eno2')].sort()).toEqual([
      'bond:bond-br-data',
      'bridge:br-data',
      'network:migration',
      'network:storage',
      'network:workloads',
      'nic:eno2',
      'use:network:migration:node',
      'use:network:storage:node',
      'use:network:workloads:workloads',
    ]);
    const h = highlightOf(topologies, 'node-1', 'network:storage');
    expect(Object.keys(h).sort()).toEqual(['node-1', 'node-2', 'node-3']);
    expect([...h['node-2']].sort()).toEqual([
      'bond:bond-br-data',
      'bridge:br-data',
      'network:storage',
      'nic:eno2',
      'nic:eno3',
      'use:network:storage:node',
    ]);
    // A NIC is the node's own: nothing lights up elsewhere.
    expect(Object.keys(highlightOf(topologies, 'node-1', 'nic:eno4'))).toEqual(['node-1']);
    expect(highlightOf(topologies, 'node-9', 'nic:eno4')).toEqual({});
  });

  it('knows nodes that are drawn the same', () => {
    const lab = networkLab();
    for (const net of lab.networks) {
      net.status!.nodes = net.status!.nodes!.map(n => ({
        ...n,
        phase: 'Ready',
        message: undefined,
      }));
    }
    const same = buildTopology(
      buildInventory(lab.nodeConfigs, [], lab.nodes),
      lab.bridges,
      lab.networks
    );
    // node-3's eno4 has no link: it differs.
    expect(sameAs(same)).toEqual({ 'node-1': null, 'node-2': 'node-1', 'node-3': null });
    expect(sameAs(topologies)).toEqual({ 'node-1': null, 'node-2': null, 'node-3': null });
  });

  describe('layout', () => {
    const layout = layoutNode(t);

    it('puts every box in the column of its kind', () => {
      for (const e of t.elements) {
        const box = layout.boxes[e.id];
        expect([e.id, box.x]).toEqual([e.id, LAYOUT.pad + LAYOUT.columnX[COLUMN_OF[e.kind]]]);
        expect(box.w).toBe(LAYOUT.columnW[COLUMN_OF[e.kind]]);
        expect(box.h).toBe(LAYOUT.normal.boxH);
      }
    });

    it('never puts two boxes on one spot, and keeps columns apart', () => {
      const boxes = Object.entries(layout.boxes);
      for (const [a, x] of boxes) {
        for (const [b, y] of boxes) {
          if (a < b && x.x === y.x) {
            expect([a, b, Math.abs(x.y - y.y) >= x.h]).toEqual([a, b, true]);
          }
        }
      }
      for (let i = 1; i < LAYOUT.columnX.length; i++) {
        expect(LAYOUT.columnX[i]).toBeGreaterThan(LAYOUT.columnX[i - 1] + LAYOUT.columnW[i - 1]);
      }
    });

    it("has room for a NIC's whole name, up to 15 characters", () => {
      expect(LAYOUT.columnW[COLUMN_OF.nic] - LAYOUT.boxChrome).toBeGreaterThanOrEqual(
        INTERFACE_NAME_MAX * LAYOUT.nameCharW
      );
    });

    it('fits everything in its width and height', () => {
      for (const box of Object.values(layout.boxes)) {
        expect(box.x + box.w).toBeLessThanOrEqual(layout.width - LAYOUT.pad);
        expect(box.y).toBeGreaterThanOrEqual(LAYOUT.pad);
        expect(box.y + box.h).toBeLessThanOrEqual(layout.height - LAYOUT.pad + 0.01);
      }
    });

    it('draws the node connection first and free NICs last', () => {
      const y = (id: string) => layout.boxes[id].y;
      expect(y('bridge:br-mgmt')).toBeLessThan(y('bridge:br-data'));
      expect(y('nic:eno4')).toBeGreaterThan(y('nic:eno3'));
      expect(y('nic:eno4')).toBeGreaterThan(y('use:network:migration:node'));
    });

    it('centres a bond on its NICs and a network on who uses it', () => {
      const mid = (id: string) => layout.boxes[id].y + layout.boxes[id].h / 2;
      expect(mid('bond:bond-br-data')).toBe((mid('nic:eno2') + mid('nic:eno3')) / 2);
      expect(mid('network:storage')).toBe(mid('use:network:storage:node'));
      expect(mid('use:network:port:br-mgmt')).toBe(mid('nic:eno1'));
    });

    it('draws each line from the right edge of one box to the left edge of the next', () => {
      expect(layout.edges).toHaveLength(t.edges.length);
      const e = layout.edges.find(x => x.from === 'nic:eno2' && x.to === 'bond:bond-br-data')!;
      const a = layout.boxes['nic:eno2'];
      const b = layout.boxes['bond:bond-br-data'];
      const mid = (a.x + a.w + b.x) / 2;
      expect(e.d).toBe(
        `M ${a.x + a.w} ${a.y + a.h / 2} C ${mid} ${a.y + a.h / 2}, ${mid} ${b.y + b.h / 2}, ${
          b.x
        } ${b.y + b.h / 2}`
      );
      expect(layout.edges.find(x => x.to === 'network:storage')!.network).toBe('storage');
    });

    it('is the same on every call, and smaller when compact', () => {
      expect(layoutNode(t)).toEqual(layout);
      const compact = layoutNode(t, { compact: true });
      expect(compact.height).toBeLessThan(layout.height);
      expect(compact.width).toBe(layout.width);
      expect(compact.boxes['nic:eno1'].h).toBe(LAYOUT.compact.boxH);
    });
  });
});

describe('a bridge that is not on the node yet', () => {
  it('is drawn as planned, with a line from the NIC it will take', () => {
    const lab = networkLab();
    const inv = buildInventory(lab.nodeConfigs, [], lab.nodes)[0];
    const t = buildNodeTopology(
      inv,
      [
        ...lab.bridges,
        {
          metadata: { name: 'br-work', generation: 1 },
          spec: { uplink: { interfaces: ['eno4'] } },
          status: { phase: 'Applying', nodes: [{ name: 'node-1', phase: 'Applying' }] },
        },
      ],
      lab.networks
    );
    expect(el(t, 'bridge:br-work')).toMatchObject({ planned: true, detail: 'not on the node yet' });
    expect(el(t, 'bridge:br-work').view.state).toBe('applying');
    expect(t.edges).toContainEqual({ from: 'nic:eno4', to: 'bridge:br-work', planned: true });
    expect(t.worst).toBe('waiting');
  });

  it("says why it waits, by the operator's reason, with the message as it is", () => {
    const lab = networkLab();
    const inv = buildInventory(lab.nodeConfigs, [], lab.nodes)[0];
    const message =
      'waits for Cilium: kube-system/cilium-config does not name the bridge among its devices yet';
    const t = buildNodeTopology(
      inv,
      [
        {
          metadata: { name: 'br-work', generation: 1 },
          spec: { uplink: { defaultRoute: true } },
          status: {
            phase: 'Pending',
            nodes: [{ name: 'node-1', phase: 'Pending', reason: 'WaitsForCilium', message }],
          },
        },
      ],
      []
    );
    expect(el(t, 'bridge:br-work').view).toMatchObject({
      state: 'pending',
      label: 'Pending · waits for Cilium',
      icon: 'mdi:timer-sand',
    });
    expect(el(t, 'bridge:br-work').message).toBe(message);
  });

  it('is left out on a node its selector skips', () => {
    const lab = networkLab();
    const inv = buildInventory(lab.nodeConfigs, [], lab.nodes)[2];
    const t = buildNodeTopology(
      inv,
      [
        {
          metadata: { name: 'br-work' },
          spec: { nodeSelector: { matchLabels: { rack: 'a' } } },
          status: { nodes: [{ name: 'node-3', phase: 'Skipped' }] },
        },
      ],
      []
    );
    expect(ids(t, 'bridge')).toEqual(['bridge:br-data', 'bridge:br-mgmt']);
  });

  it('is left out by its selector before the operator says so', () => {
    const lab = networkLab();
    const inventory = buildInventory(lab.nodeConfigs, [], lab.nodes);
    const planned = {
      metadata: { name: 'br-work', generation: 1 },
      spec: {
        nodeSelector: {
          matchExpressions: [
            { key: 'kubernetes.io/hostname', operator: 'In' as const, values: ['node-3.lab'] },
          ],
        },
        uplink: { interfaces: ['eno4'] },
      },
    };
    const all = buildTopology(inventory, [planned], [], nodeInfosOf(lab.nodes));
    expect(all.map(t => ids(t, 'bridge').includes('bridge:br-work'))).toEqual([false, false, true]);
    // Without the nodes' labels every planned bridge is drawn on every node.
    expect(
      buildTopology(inventory, [planned], []).map(t => ids(t, 'bridge').includes('bridge:br-work'))
    ).toEqual([true, true, true]);
  });
});

describe('a big node', () => {
  it('lays out six NICs, a VLAN interface and many networks without overlap', () => {
    const interfaces = [
      nic('eno1', { addresses: ['10.0.0.11/24'], management: true }),
      nic('eno2', { controller: 'bond0' }),
      nic('eno3', { controller: 'bond0' }),
      nic('eno4', { controller: 'br1' }),
      nic('eno5'),
      nic('eno6', { state: 'down' }),
      { name: 'bond0', type: 'bond', state: 'up', bondMode: 'active-backup', controller: 'br0' },
      { name: 'br0', type: 'ovs-bridge', state: 'up' },
      { name: 'br1', type: 'ovs-bridge', state: 'up' },
      {
        name: 'eno5.99',
        type: 'vlan',
        state: 'up',
        vlan: 99,
        baseInterface: 'eno5',
        addresses: ['10.99.0.11/24'],
      },
    ];
    const inv = buildInventory(
      [networkNodeConfig('big', 'worker', interfaces, { defaultRouteInterface: 'eno1' })],
      [],
      []
    )[0];
    const networks = Array.from({ length: 7 }, (_, i) => ({
      metadata: { name: `net-${i}` },
      spec: {
        bridge: i < 5 ? 'br0' : 'br1',
        vlan: 100 + i,
        workloadAccess: { enabled: true },
        ...(i % 2 ? { nodeAccess: { mode: 'DHCP' } } : {}),
      },
    }));
    const t = buildNodeTopology(inv, [], networks);
    expect(ids(t, 'network')).toContain('network:if:eno5.99');
    expect(t.edges).toContainEqual({ from: 'nic:eno5', to: 'network:if:eno5.99' });
    const layout = layoutNode(t, { compact: true });
    const boxes = Object.entries(layout.boxes);
    expect(boxes).toHaveLength(t.elements.length);
    for (const [a, x] of boxes) {
      for (const [b, y] of boxes) {
        if (a < b && x.x === y.x) {
          expect([a, b, Math.abs(x.y - y.y) >= x.h]).toEqual([a, b, true]);
        }
      }
      expect(Number.isFinite(x.y)).toBe(true);
    }
  });
});
