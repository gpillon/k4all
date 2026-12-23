/*
 * The risk of a bridge or network change for the nodes' own connection, the
 * moves of the main address, and the
 * plan node by node.
 */

import { networkLab, networkSingleNode } from './fixtures';
import { buildInventory } from './network';
import {
  bridgeRisk,
  networkRisk,
  RISK_LINE,
  SAFE_LINE,
  UNKNOWN_NICS_LINE,
} from './networkRisk';
import { nodeInfosOf } from './nodeSelection';

const lab = () => {
  const f = networkLab();
  return {
    ...f,
    inventory: buildInventory(f.nodeConfigs, [], f.nodes),
    infos: nodeInfosOf(f.nodes),
  };
};
const single = () => {
  const f = networkSingleNode();
  return { ...f, inventory: buildInventory(f.nodeConfigs, [], f.nodes) };
};

describe('risk', () => {
  it('is none for a new bridge on free NICs', () => {
    const l = lab();
    const risk = bridgeRisk(null, { uplink: { interfaces: ['eno4'] } }, l.inventory);
    expect(risk).toEqual({
      risky: false,
      line: SAFE_LINE,
      movesNodeAddress: false,
      addressMoves: [],
      addressBack: [],
    });
    expect(bridgeRisk(null, {}, l.inventory).risky).toBe(false);
  });

  it('is there for the main interface, by defaultRoute or by name', () => {
    const s = single();
    const byRoute = bridgeRisk(null, { uplink: { defaultRoute: true } }, s.inventory);
    expect(byRoute.risky).toBe(true);
    expect(byRoute.line).toBe(RISK_LINE);
    expect(byRoute.movesNodeAddress).toBe(true);
    expect(byRoute.detail).toContain('k4all-1: the main interface (ens18) moves onto the bridge');
    const byName = bridgeRisk(null, { uplink: { interfaces: ['ens18'] } }, s.inventory);
    expect(byName.risky).toBe(true);
    expect(byName.detail).toContain("k4all-1: ens18 carries the node's main address");
    // Without any inventory, defaultRoute is still known to be risky.
    expect(bridgeRisk(null, { uplink: { defaultRoute: true } }, []).risky).toBe(true);
  });

  it('is not "safe" on a node whose NICs are not known', () => {
    const l = lab();
    const infos = nodeInfosOf(l.nodes, ['node-4']);
    // node-4 has not reported its NICs: eno4 could be its main interface.
    const risk = bridgeRisk(null, { uplink: { interfaces: ['eno4'] } }, l.inventory, infos);
    expect(risk.risky).toBe(true);
    expect(risk.line).toBe(UNKNOWN_NICS_LINE);
    expect(risk.detail).toBe('node-4 has not reported its NICs.');
    // Not on node-4, or no NIC there: nothing unknown is touched.
    const elsewhere = {
      nodeSelector: {
        matchExpressions: [
          { key: 'kubernetes.io/hostname', operator: 'In' as const, values: ['node-1'] },
        ],
      },
      uplink: { interfaces: ['eno4'] },
    };
    expect(bridgeRisk(null, elsewhere, l.inventory, infos).risky).toBe(false);
    expect(bridgeRisk(null, {}, l.inventory, infos).risky).toBe(false);
    // With a known risk too, the line is the risk's and the unknown node is listed.
    const both = bridgeRisk(
      null,
      {
        uplink: { interfaces: ['eno4'] },
        nodes: [{ name: 'node-2', uplink: { interfaces: ['eno1'] } }],
      },
      l.inventory,
      infos
    );
    expect(both.line).toBe(RISK_LINE);
    expect(both.detail).toBe(
      "node-2: eno1 carries the node's main address; node-4 has not reported its NICs."
    );
  });

  it('names the nodes whose main address moves, onto the bridge or back off it', () => {
    const s = single();
    const onto = bridgeRisk(null, { uplink: { defaultRoute: true } }, s.inventory);
    expect([onto.addressMoves, onto.addressBack]).toEqual([['k4all-1'], []]);
    const l = lab();
    const mgmt = l.bridges[0];
    const all = ['node-1', 'node-2', 'node-3'];
    const off = bridgeRisk(mgmt, null, l.inventory, l.infos);
    expect([off.addressMoves, off.addressBack]).toEqual([all, all]);
    // An MTU change: the address stays on the bridge.
    const mtu = bridgeRisk(mgmt, { ...mgmt.spec, mtu: 9000 }, l.inventory, l.infos);
    expect([mtu.addressMoves, mtu.addressBack]).toEqual([[], []]);
  });

  it("counts the main interface of a node that has not reported its NICs, not a bridge's own", () => {
    const l = lab();
    const infos = nodeInfosOf(l.nodes, ['node-4']);
    const spec = {
      nodeSelector: {
        matchExpressions: [
          { key: 'kubernetes.io/hostname', operator: 'In' as const, values: ['node-4'] },
        ],
      },
      uplink: { defaultRoute: true },
    };
    const risk = bridgeRisk(null, spec, l.inventory, infos);
    expect(risk).toMatchObject({
      risky: true,
      line: RISK_LINE,
      movesNodeAddress: true,
      addressMoves: ['node-4'],
    });
    const there = {
      metadata: { name: 'br-x' },
      spec,
      status: { nodes: [{ name: 'node-4', phase: 'Ready', carriesNodeAddress: true }] },
    };
    expect(bridgeRisk(there, { ...spec, mtu: 9000 }, l.inventory, infos).addressMoves).toEqual([]);
  });

  it('is there for a per-node uplink on the main interface', () => {
    const l = lab();
    const risk = bridgeRisk(
      null,
      {
        uplink: { interfaces: ['eno4'] },
        nodes: [{ name: 'node-2', uplink: { interfaces: ['eno1'] } }],
      },
      l.inventory
    );
    expect(risk.risky).toBe(true);
    expect(risk.detail).toBe("node-2: eno1 carries the node's main address.");
  });

  it('counts only the nodes the bridge is on', () => {
    const l = lab();
    const onNode1 = {
      matchExpressions: [
        { key: 'kubernetes.io/hostname', operator: 'In' as const, values: ['node-1'] },
      ],
    };
    const spec = {
      nodeSelector: onNode1,
      uplink: { interfaces: ['eno4'] },
      nodes: [{ name: 'node-2', uplink: { interfaces: ['eno1'] } }],
    };
    // node-2 has an entry on its main NIC, but the bridge does not go there.
    expect(bridgeRisk(null, spec, l.inventory, l.infos).risky).toBe(false);
    expect(bridgeRisk(null, spec, l.inventory).risky).toBe(true);
    const none = { nodeSelector: { matchLabels: { rack: 'z' } }, uplink: { defaultRoute: true } };
    expect(bridgeRisk(null, none, l.inventory, l.infos).risky).toBe(false);
  });

  it("is there for any change or delete of the bridge that carries the node's main address", () => {
    const l = lab();
    const mgmt = l.bridges.find(b => b.metadata.name === 'br-mgmt')!;
    const mtu = bridgeRisk(mgmt, { ...mgmt.spec, mtu: 9000 }, l.inventory);
    expect(mtu.risky).toBe(true);
    // The address is on the bridge already: nothing moves, the CNI is not told anything.
    expect(mtu.movesNodeAddress).toBe(false);
    const del = bridgeRisk(mgmt, null, l.inventory);
    expect(del.risky).toBe(true);
    expect(del.movesNodeAddress).toBe(false);
    const data = l.bridges.find(b => b.metadata.name === 'br-data')!;
    expect(bridgeRisk(data, { ...data.spec, mtu: 1500 }, l.inventory).risky).toBe(false);
    expect(bridgeRisk(data, null, l.inventory).risky).toBe(false);
  });

  it('is none for a network on a bridge, unless its addresses share the main subnet', () => {
    const l = lab();
    const storage = l.networks.find(n => n.metadata.name === 'storage')!;
    expect(networkRisk(null, storage.spec!, l.inventory).risky).toBe(false);
    expect(networkRisk(storage, { ...storage.spec!, vlan: 21 }, l.inventory).risky).toBe(false);
    expect(networkRisk(storage, null, l.inventory).risky).toBe(false);
    const clash = networkRisk(
      null,
      {
        bridge: 'br-data',
        nodeAccess: { mode: 'Static', addresses: [{ node: 'node-1', address: '192.168.1.50/24' }] },
      },
      l.inventory
    );
    expect(clash.risky).toBe(true);
    expect(clash.detail).toBe(
      "node-1: 192.168.1.50/24 is in the subnet of the node's main address 192.168.1.11/24."
    );
  });

  it('is there for the network the node reaches the cluster through', () => {
    const l = lab();
    const storage = l.networks.find(n => n.metadata.name === 'storage')!;
    for (const inv of l.inventory) {
      inv.interfaces.find(i => i.name === 'storage')!.management = true;
    }
    expect(networkRisk(storage, { ...storage.spec!, vlan: 21 }, l.inventory).risky).toBe(true);
  });
});
