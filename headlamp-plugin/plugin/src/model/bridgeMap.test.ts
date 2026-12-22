/*
 * The bridge dialog's map: a row per node with its NICs as ports, what is
 * picked and why a NIC cannot be, the problems of each node, and where the
 * ports, boxes and wires go.
 */

import { bridgeMapRows, filterMapRows, foldableRows, MAP_LAYOUT, mapRowLayout } from './bridgeMap';
import { networkLab, networkSingleNode } from './fixtures';
import { buildInventory, INTERFACE_NAME_MAX } from './network';
import { bridgeFormOf, newBridgeForm, setNoUplink, setPerNode, toggleNic } from './networkForms';
import { nodeInfosOf } from './nodeSelection';

const lab = () => {
  const f = networkLab();
  const inventory = buildInventory(f.nodeConfigs, [], f.nodes);
  const nodes = nodeInfosOf(f.nodes);
  return { ...f, inventory, nodes, ctx: { inventory, nodes } };
};

describe('rows', () => {
  it('shows every node with its NICs, the free one pickable', () => {
    const l = lab();
    const rows = bridgeMapRows({ ...newBridgeForm(l.inventory), name: 'br-x' }, l.ctx);
    expect(rows.map(r => [r.node, r.included, r.toggle, r.editable])).toEqual([
      ['node-1', true, false, true],
      ['node-2', true, false, true],
      ['node-3', true, false, true],
    ]);
    expect(rows[0].ports.map(p => [p.nic, p.clickable, p.tone, p.detail])).toEqual([
      ['eno1', false, 'blocked', 'in br-mgmt'],
      ['eno2', false, 'blocked', 'in bond-br-data'],
      ['eno3', false, 'blocked', 'in bond-br-data'],
      ['eno4', true, 'idle', '10 Gb/s'],
    ]);
    expect(rows[0].ports[0]).toMatchObject({ management: true, blocked: 'in br-mgmt' });
    expect(rows[0].ports[0].title).toMatch(/eno1 is in br-mgmt\. Free it first/);
    expect(rows[0].ports[1].label).toBe(
      'eno2 on node-1, cannot be picked: it is in bond-br-data, 10 Gb/s'
    );
    expect(rows[0].uplink).toBe('no NIC picked');
  });

  it('marks the picked NIC, a NIC without link, and a bond of two', () => {
    const l = lab();
    const form = toggleNic({ ...newBridgeForm(l.inventory), name: 'br-x' }, 'node-1', 'eno4');
    const rows = bridgeMapRows(form, l.ctx);
    expect(rows.map(r => r.uplink)).toEqual(['eno4', 'eno4', 'eno4']);
    expect(rows[0].ports[3]).toMatchObject({ picked: true, tone: 'picked' });
    // eno4 has no link on node-3: picked, with a warning.
    expect(rows[2].ports[3]).toMatchObject({ picked: true, up: false, tone: 'warning' });
    expect(rows[2].worst).toBe('warning');
    expect(rows[2].issues[0].message).toBe('node-3: eno4 has no link.');
    const bond = bridgeMapRows({ ...form, interfaces: ['eno4', 'eno5'] }, l.ctx)[0];
    expect(bond.bond).toBe(true);
    // node-1 has no eno5: a ghost port, flagged.
    expect(bond.ports.map(p => p.nic)).toEqual(['eno1', 'eno2', 'eno3', 'eno4', 'eno5']);
    expect(bond.ports[4]).toMatchObject({ missing: true, tone: 'error', clickable: true });
    expect(bond.worst).toBe('error');
  });

  it('names the bond and its mode as the operator makes them', () => {
    const l = lab();
    const pair = (name: string) =>
      bridgeMapRows(
        {
          ...newBridgeForm(l.inventory),
          name,
          uplinkMode: 'interfaces',
          interfaces: ['eno4', 'eno5'],
        },
        l.ctx
      )[0];
    expect(pair('br-x')).toMatchObject({ bondName: 'bond-br-x', bondMode: 'active-backup' });
    // Past 15 characters: 9 of them, a dash and 5 of the name's hash.
    expect(pair('br-replication').bondName).toBe('bond-br-r-54a9a');
    expect(pair('').bondName).toBe('bond');
    // An edit: the bond the node reports, its mode; a name the spec gives wins.
    const data = l.bridges.find(b => b.metadata.name === 'br-data')!;
    const ctx = { ...l.ctx, editing: 'br-data', bridge: data };
    const row = bridgeMapRows(bridgeFormOf(data, l.nodes), ctx)[0];
    expect(row).toMatchObject({ bond: true, bondName: 'bond-br-data', bondMode: '802.3ad' });
    expect(row.uplink).toBe('eno2 + eno3 (bond-br-data, LACP)');
    const named = {
      ...data,
      spec: {
        ...data.spec,
        uplink: { ...data.spec!.uplink, bond: { name: 'uplink0', mode: 'balance-xor' } },
      },
    };
    expect(bridgeMapRows(bridgeFormOf(named, l.nodes), { ...ctx, bridge: named })[0]).toMatchObject(
      {
        bondName: 'uplink0',
        bondMode: 'balance-xor',
      }
    );
  });

  it('marks the main interface as the uplink of a bridge on it', () => {
    const s = networkSingleNode();
    const inventory = buildInventory(s.nodeConfigs, [], s.nodes);
    const nodes = nodeInfosOf(s.nodes);
    const form = { ...newBridgeForm(inventory), name: 'br0' };
    expect(form.uplinkMode).toBe('defaultRoute');
    const [row] = bridgeMapRows(form, { inventory, nodes });
    expect(row).toMatchObject({ mode: 'defaultRoute', editable: false, picked: ['ens18'] });
    expect(row.ports[0]).toMatchObject({ tone: 'main', clickable: false });
    // Among NICs, the main interface is not offered.
    const [nics] = bridgeMapRows({ ...form, uplinkMode: 'interfaces' }, { inventory, nodes });
    expect(nics.ports[0]).toMatchObject({ clickable: false, blocked: "the node's main interface" });
    expect(nics.ports[0].title).toMatch(/choose "The node's main interface" as the uplink/);
  });

  it('gives chosen nodes a switch, and leaves the others out', () => {
    const l = lab();
    const form = {
      ...newBridgeForm(l.inventory),
      name: 'br-x',
      interfaces: ['eno4'],
      where: { mode: 'chosen' as const, chosen: ['node-1'], labels: '' },
    };
    const rows = bridgeMapRows(form, l.ctx);
    expect(rows.map(r => [r.node, r.included, r.toggle, r.picked])).toEqual([
      ['node-1', true, true, ['eno4']],
      ['node-2', false, true, []],
      ['node-3', false, true, []],
    ]);
    expect(rows[2].issues).toEqual([]);
  });

  it("marks a node's own NICs, and a per-node uplink set in YAML", () => {
    const l = lab();
    let form = toggleNic({ ...newBridgeForm(l.inventory), name: 'br-x' }, 'node-1', 'eno4');
    form = setPerNode(form, true, l.ctx);
    form = toggleNic(form, 'node-3', 'eno4');
    const rows = bridgeMapRows(form, l.ctx);
    expect(rows.map(r => r.own)).toEqual([false, false, true]);
    expect(rows[2].uplink).toBe('no NIC picked');
    expect(rows[2].noUplink).toBe(false);
    const none = bridgeMapRows(setNoUplink(form, 'node-3', true), l.ctx)[2];
    expect(none).toMatchObject({ noUplink: true, uplink: 'no uplink', own: true, issues: [] });
    const kept = bridgeFormOf(
      {
        metadata: { name: 'br-x' },
        spec: {
          uplink: { interfaces: ['eno4'] },
          nodes: [{ name: 'node-2', uplink: { defaultRoute: true } }],
        },
      },
      l.nodes
    );
    const row = bridgeMapRows(kept, l.ctx)[1];
    expect(row).toMatchObject({ mode: 'defaultRoute', editable: false });
    expect(row.kept).toBe("the node's main interface, set in the bridge's YAML");
  });

  it('filters by name and by problem', () => {
    const l = lab();
    const form = toggleNic({ ...newBridgeForm(l.inventory), name: 'br-x' }, 'node-1', 'eno4');
    const rows = bridgeMapRows(form, l.ctx);
    expect(filterMapRows(rows, 'NODE-2', false).map(r => r.node)).toEqual(['node-2']);
    expect(filterMapRows(rows, '', true).map(r => r.node)).toEqual(['node-3']);
  });
});

describe('compact', () => {
  it('folds the rows with nothing to say, keeping the first open', () => {
    const l = lab();
    const form = toggleNic({ ...newBridgeForm(l.inventory), name: 'br-x' }, 'node-1', 'eno4');
    // node-3's eno4 has no link: it stays open.
    expect(foldableRows(bridgeMapRows(form, l.ctx))).toEqual(['node-2']);
    const own = toggleNic(setPerNode(form, true, l.ctx), 'node-2', 'eno4');
    expect(foldableRows(bridgeMapRows(own, l.ctx))).toEqual([]);
  });
});

describe('layout', () => {
  it('stands the ports in a line, the bond and the bridge after them', () => {
    const l = lab();
    const form = toggleNic({ ...newBridgeForm(l.inventory), name: 'br-x' }, 'node-1', 'eno4');
    const one = mapRowLayout(bridgeMapRows(form, l.ctx)[0]);
    const L = MAP_LAYOUT;
    expect(one.ports.map(p => p.x)).toEqual([0, 1, 2, 3].map(i => i * (L.portW + L.gap)));
    expect(one.bond).toBeUndefined();
    expect(one.bridge.x).toBe(4 * L.portW + 3 * L.gap + L.link);
    // One wire, from the middle of eno4 down to the line and into the bridge.
    expect(one.wires).toHaveLength(1);
    const cx = 3 * (L.portW + L.gap) + L.portW / 2;
    expect(one.wires[0].d).toBe(
      `M ${cx} ${L.portH} L ${cx} ${one.busY - L.r} Q ${cx} ${one.busY} ${cx + L.r} ${one.busY} L ${
        one.bridge.x
      } ${one.busY}`
    );
    expect(one.width).toBe(one.bridge.x + L.boxW + 2);

    const two = mapRowLayout(bridgeMapRows({ ...form, interfaces: ['eno4', 'eno5'] }, l.ctx)[0]);
    expect(two.bond!.x).toBe(5 * L.portW + 4 * L.gap + L.link);
    expect(two.bridge.x).toBe(two.bond!.x + L.boxW + L.link);
    // eno4 and the missing eno5 into the bond (eno5 dashed), the bond into the bridge.
    expect(two.wires.map(w => [w.from, w.tone, !!w.dashed])).toEqual([
      ['eno4', 'picked', false],
      ['eno5', 'error', true],
      [undefined, 'error', false],
    ]);
  });

  it('has room for a whole interface name in a port and in a box', () => {
    const L = MAP_LAYOUT;
    expect(L.portW - L.portChrome).toBeGreaterThanOrEqual(INTERFACE_NAME_MAX * L.charW);
    expect(L.boxW - L.boxChrome).toBeGreaterThanOrEqual(INTERFACE_NAME_MAX * L.charW);
  });

  it('draws a bridge alone when nothing is picked', () => {
    const layout = mapRowLayout({ ports: [], bond: false });
    expect(layout.bridge.x).toBe(0);
    expect(layout.wires).toEqual([]);
  });
});
