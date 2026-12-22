/*
 * The bridge form: NIC choices, same or per-node uplinks, validation node
 * by node, the spec it makes and its round trip, and the patch an edit of
 * the node selector sends.
 */

import {
  anyFreeNic,
  bridgeFormOf,
  bridgeSpecOf,
  commonFreeNics,
  copyNicsToAll,
  newBridgeForm,
  nicChoices,
  NicUse,
  nicUseSentence,
  nicUseText,
  nodeUplinkIssues,
  setNoUplink,
  setPerNode,
  toggleChosenNode,
  toggleNic,
  validateBridgeForm,
} from './bridgeForm';
import { networkLab, networkSingleNode, nodeNetworkState } from './fixtures';
import { buildInventory, inventoryFromNodeNetworkState, NodeInventory } from './network';
import { buildNetworkPatch } from './networkConfirm';
import { BridgeBond, BridgeUplink, LabelSelector, NetworkBridgeSpec } from './networkTypes';
import { nodeInfosOf } from './nodeSelection';
import { applyOps } from './patch';
import { hasErrors } from './validation';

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
const messages = (issues: { message: string }[]) => issues.map(i => i.message);

describe('the bridge form', () => {
  it('starts on free NICs when there are some, on the main interface when not', () => {
    const l = lab();
    expect(anyFreeNic(l.inventory)).toBe(true);
    expect(commonFreeNics(l.inventory)).toEqual(['eno4']);
    expect(newBridgeForm(l.inventory)).toMatchObject({
      uplinkMode: 'interfaces',
      interfaces: [],
      bondMode: 'active-backup',
      perNode: false,
    });
    expect(newBridgeForm(l.inventory, 'eno4').interfaces).toEqual(['eno4']);
    expect(newBridgeForm(single().inventory).uplinkMode).toBe('defaultRoute');
  });

  it('lists the NICs of a node with what uses them', () => {
    const l = lab();
    const choices = nicChoices(l.inventory[0]);
    expect(choices.map(c => [c.name, c.free, c.management, c.usedBy])).toEqual([
      ['eno1', false, true, { kind: 'port', of: 'br-mgmt' }],
      ['eno2', false, false, { kind: 'port', of: 'bond-br-data' }],
      ['eno3', false, false, { kind: 'port', of: 'bond-br-data' }],
      ['eno4', true, false, undefined],
    ]);
    expect(choices[3]).toMatchObject({
      up: true,
      speed: '10 Gb/s',
      neighbor: 'sw-core-1 · Te1/0/4',
    });
    // The NICs a bridge has already can be kept when it is edited.
    const mine = nicChoices(l.inventory[0], 'br-data');
    expect(mine.find(c => c.name === 'eno2')!.usedBy).toBeUndefined();
    expect(mine.find(c => c.name === 'eno1')!.usedBy).toEqual({ kind: 'port', of: 'br-mgmt' });
    // The main NIC is not picked as a NIC: the uplink "The node's main interface" is the way.
    expect(nicChoices(single().inventory[0])[0]).toMatchObject({
      name: 'ens18',
      free: false,
      management: true,
      usedBy: undefined,
      blocked: { kind: 'main' },
    });
    // NICs in use say why they cannot be picked; the bridge's own can be kept.
    expect(choices.map(c => c.blocked && nicUseText(c.blocked))).toEqual([
      'in br-mgmt',
      'in bond-br-data',
      'in bond-br-data',
      undefined,
    ]);
    expect(mine.find(c => c.name === 'eno2')).toMatchObject({ mine: true, blocked: undefined });
  });

  it('says in plain words why each NIC cannot be taken', () => {
    const inv: NodeInventory = {
      node: 'n1',
      source: 'nodeconfig',
      dnsServers: [],
      defaultRouteInterface: 'eno1',
      interfaces: [
        {
          name: 'eno1',
          type: 'ethernet',
          state: 'up',
          management: true,
          addresses: ['10.0.0.11/24'],
        },
        { name: 'eno2', type: 'ethernet', state: 'up' },
        { name: 'vlan20', type: 'vlan', baseInterface: 'eno2', vlan: 20 },
        { name: 'eno3', type: 'ethernet', state: 'up', addresses: ['10.0.5.5/24'] },
        { name: 'eno4', type: 'ethernet', state: 'up', controller: 'bond0' },
        { name: 'bond0', type: 'bond' },
      ],
    };
    const form = {
      ...newBridgeForm([inv]),
      name: 'br-x',
      uplinkMode: 'interfaces' as const,
      interfaces: ['eno1', 'eno2', 'eno3', 'eno4'],
    };
    const issues = nodeUplinkIssues(form, 'n1', inv, { anyNics: true });
    expect(issues.map(i => i.message)).toEqual([
      "n1: eno1 is the node's main interface.",
      'n1: eno2 carries vlan20.',
      'n1: eno3 has 10.0.5.5/24.',
      'n1: eno4 is in bond0.',
    ]);
    // The bridge map's row of n1 says it without the node's name.
    expect(issues.map(i => i.rowText)).toEqual([
      "eno1 is the node's main interface.",
      'eno2 carries vlan20.',
      'eno3 has 10.0.5.5/24.',
      'eno4 is in bond0.',
    ]);
    const uses: NicUse[] = [
      { kind: 'port', of: 'bond0' },
      { kind: 'vlan', vlan: 'vlan20' },
      { kind: 'address', address: '10.0.5.5/24' },
      { kind: 'main' },
    ];
    expect(uses.map(u => nicUseSentence('eno9', u))).toEqual([
      'eno9 is in bond0',
      'eno9 carries vlan20',
      'eno9 has 10.0.5.5/24',
      "eno9 is the node's main interface",
    ]);
  });

  it('makes the three kinds of uplink', () => {
    const base = newBridgeForm([]);
    expect(bridgeSpecOf({ ...base, name: 'br0', uplinkMode: 'defaultRoute' })).toEqual({
      uplink: { defaultRoute: true },
    });
    expect(bridgeSpecOf({ ...base, uplinkMode: 'none', description: ' inside ' })).toEqual({
      description: 'inside',
    });
    expect(bridgeSpecOf({ ...base, uplinkMode: 'interfaces', interfaces: ['eno4'] })).toEqual({
      uplink: { interfaces: ['eno4'] },
    });
    expect(
      bridgeSpecOf({
        ...base,
        uplinkMode: 'interfaces',
        interfaces: ['eno2', 'eno3'],
        bondMode: '802.3ad',
        mtu: '9000',
      })
    ).toEqual({ uplink: { interfaces: ['eno2', 'eno3'], bond: { mode: '802.3ad' } }, mtu: 9000 });
  });

  it('writes per-node NICs only for the nodes that differ', () => {
    const { infos } = lab();
    const spec = bridgeSpecOf(
      {
        ...newBridgeForm([]),
        uplinkMode: 'interfaces',
        interfaces: ['eno4'],
        perNode: true,
        nodeInterfaces: { 'node-1': ['eno4'], 'node-3': ['eno5', 'eno6'], 'node-2': ['eno4'] },
        bondMode: 'active-backup',
      },
      undefined,
      infos
    );
    expect(spec).toEqual({
      uplink: { interfaces: ['eno4'] },
      nodes: [
        {
          name: 'node-3',
          uplink: { interfaces: ['eno5', 'eno6'], bond: { mode: 'active-backup' } },
        },
      ],
    });
  });

  it('takes the NICs most nodes have as the common uplink, and writes "No uplink" as none', () => {
    const { infos } = lab();
    const spec = bridgeSpecOf(
      {
        ...newBridgeForm([]),
        uplinkMode: 'interfaces',
        interfaces: ['eno9'],
        perNode: true,
        nodeInterfaces: { 'node-1': ['eno5'], 'node-2': ['eno5'] },
        noUplinkNodes: ['node-3'],
      },
      undefined,
      infos
    );
    expect(spec).toEqual({
      uplink: { interfaces: ['eno5'] },
      nodes: [{ name: 'node-3', uplink: {} }],
    });
  });

  it('writes nothing for a node it knows nothing about', () => {
    const l = lab();
    // node-4 has not reported its NICs.
    const infos = nodeInfosOf(l.nodes, ['node-4']);
    const ctx = { inventory: l.inventory, nodes: infos };
    const form = setPerNode(
      { ...newBridgeForm(l.inventory), uplinkMode: 'interfaces', interfaces: ['eno4'] },
      true,
      ctx
    );
    expect(bridgeSpecOf(form, undefined, infos)).toEqual({ uplink: { interfaces: ['eno4'] } });
    // The others all move to eno5: node-4 still takes the common NICs, and gets no entry.
    const moved = ['node-1', 'node-2', 'node-3'].reduce(
      (f, n) => toggleNic(toggleNic(f, n, 'eno4'), n, 'eno5'),
      form
    );
    const spec = bridgeSpecOf(moved, undefined, infos);
    expect(spec.uplink).toEqual({ interfaces: ['eno4'] });
    expect(spec.nodes!.map(n => n.name)).toEqual(['node-1', 'node-2', 'node-3']);
  });

  it('writes the chosen nodes by hostname, and leaves the others alone', () => {
    const { infos } = lab();
    const form = {
      ...newBridgeForm([]),
      name: 'br-x',
      where: { mode: 'chosen' as const, chosen: ['node-3', 'node-1'], labels: '' },
      uplinkMode: 'interfaces' as const,
      interfaces: ['eno4'],
    };
    expect(bridgeSpecOf(form, undefined, infos)).toEqual({
      nodeSelector: {
        matchExpressions: [
          { key: 'kubernetes.io/hostname', operator: 'In', values: ['node-1', 'node-3.lab'] },
        ],
      },
      uplink: { interfaces: ['eno4'] },
    });
    // A per-node uplink of a node taken out of the bridge stays as it was.
    const base = {
      uplink: { interfaces: ['eno4'] },
      nodes: [{ name: 'node-2', uplink: { interfaces: ['eno5'] } }],
    };
    const edit = { ...bridgeFormOf({ metadata: { name: 'br-x' }, spec: base }, infos) };
    expect(edit.perNode).toBe(true);
    expect(bridgeSpecOf({ ...edit, where: form.where }, base, infos).nodes).toEqual(base.nodes);
  });

  it('round-trips a bridge, keeping what the form does not edit', () => {
    const l = lab();
    const data = l.bridges.find(b => b.metadata.name === 'br-data')!;
    data.spec!.nodeSelector = { matchLabels: { rack: 'a' } };
    data.spec!.uplink!.bond!.name = 'bond-data';
    const form = bridgeFormOf(data, l.infos);
    expect(form).toMatchObject({
      name: 'br-data',
      where: { mode: 'label', labels: 'rack=a' },
      uplinkMode: 'interfaces',
      interfaces: ['eno2', 'eno3'],
      bondMode: '802.3ad',
      mtu: '9000',
    });
    expect(bridgeSpecOf(form, data.spec, l.infos)).toEqual(data.spec);
    expect(bridgeFormOf(l.bridges[0]).uplinkMode).toBe('defaultRoute');
  });

  it('round-trips every kind of bridge spec', () => {
    const { infos } = lab();
    const hostIn = (...values: string[]) => ({
      matchExpressions: [{ key: 'kubernetes.io/hostname', operator: 'In' as const, values }],
    });
    const specs = [
      {},
      { description: 'inside' },
      { uplink: { defaultRoute: true } },
      {
        uplink: { defaultRoute: true },
        nodes: [{ name: 'node-2', uplink: { interfaces: ['eno4'] } }],
      },
      { uplink: { interfaces: ['eno4'] }, mtu: 9000 },
      { uplink: { interfaces: ['eno2', 'eno3'], bond: { name: 'bond0', mode: 'balance-xor' } } },
      // A bond of one NIC, made by hand.
      { uplink: { interfaces: ['eno4'], bond: { mode: '802.3ad' } } },
      {
        uplink: { interfaces: ['eno4'] },
        nodes: [
          { name: 'node-3', uplink: { interfaces: ['eno5', 'eno6'], bond: { mode: '802.3ad' } } },
          { name: 'node-1', uplink: {} },
        ],
      },
      // A node on its main interface, the others on a NIC.
      {
        uplink: { interfaces: ['eno4'] },
        nodes: [{ name: 'node-2', uplink: { defaultRoute: true } }],
      },
      // Nothing common: every node its own.
      {
        nodes: [
          { name: 'node-1', uplink: { interfaces: ['eno4'] } },
          { name: 'node-2', uplink: { interfaces: ['eno5'] } },
        ],
      },
      { nodeSelector: hostIn('node-3.lab', 'node-1'), uplink: { interfaces: ['eno4'] } },
      { nodeSelector: {}, uplink: { interfaces: ['eno4'] } },
      { nodeSelector: { matchLabels: { rack: 'a' } } },
      // Selectors the form cannot show, and a node no longer in the cluster.
      {
        nodeSelector: {
          matchLabels: { rack: 'a' },
          matchExpressions: [{ key: 'gpu', operator: 'DoesNotExist' as const }],
        },
      },
      { nodeSelector: hostIn('gone'), uplink: { interfaces: ['eno4'] } },
      // Per-node entries of nodes outside the selection.
      {
        nodeSelector: hostIn('node-1'),
        uplink: { interfaces: ['eno4'] },
        nodes: [{ name: 'node-2', uplink: { interfaces: ['eno5'] } }],
      },
    ];
    for (const spec of specs) {
      const bridge = { metadata: { name: 'br-x' }, spec };
      expect([spec, bridgeSpecOf(bridgeFormOf(bridge, infos), spec, infos)]).toEqual([spec, spec]);
    }
  });

  it('sends nothing for an edit that changes nothing, whatever the spec', () => {
    // Specs made at random, of every shape the API takes: a no-op edit is an empty patch.
    const { nodes } = lab();
    const infos = nodeInfosOf(nodes, ['node-4']);
    let seed = 7;
    const rand = () => {
      seed = (seed * 1103515245 + 12345) % 2147483648;
      return seed / 2147483648;
    };
    const pick = <T>(items: T[]): T => items[Math.floor(rand() * items.length)];
    const some = <T>(items: T[], max: number): T[] =>
      items.filter(() => rand() < max / items.length);
    const NICS = ['eno2', 'eno3', 'eno4', 'eno5'];
    const MODES = ['active-backup', '802.3ad', 'balance-xor'];
    const bond = (): BridgeBond => {
      const out: BridgeBond = {};
      if (rand() < 0.4) out.name = 'bond0';
      if (rand() < 0.7) out.mode = pick(MODES);
      return out;
    };
    const uplink = (common?: BridgeUplink): BridgeUplink => {
      switch (pick(['none', 'empty', 'false', 'route', 'one', 'two', 'same'])) {
        case 'none':
          return {};
        case 'empty':
          return { interfaces: [] };
        case 'false':
          return rand() < 0.5
            ? { defaultRoute: false }
            : { defaultRoute: false, interfaces: ['eno4'] };
        case 'route':
          return { defaultRoute: true };
        case 'one':
          return rand() < 0.3
            ? { interfaces: [pick(NICS)], bond: bond() }
            : { interfaces: [pick(NICS)] };
        case 'same':
          if (common) return JSON.parse(JSON.stringify(common));
        // falls through
        default: {
          const nics = some(NICS, 2.5);
          const two = nics.length > 1 ? nics : ['eno2', 'eno3'];
          return rand() < 0.6 ? { interfaces: two, bond: bond() } : { interfaces: two };
        }
      }
    };
    const selector = (): LabelSelector | undefined =>
      pick([
        undefined,
        {},
        { matchLabels: { rack: 'a' } },
        {
          matchExpressions: [
            {
              key: 'kubernetes.io/hostname',
              operator: 'In' as const,
              values: some(['node-1', 'node-2', 'node-3.lab', 'gone'], 2).concat('node-1'),
            },
          ],
        },
        { matchExpressions: [{ key: 'gpu', operator: 'DoesNotExist' as const }] },
      ]);
    const valid = (u: BridgeUplink) => !(u.defaultRoute && (u.interfaces ?? []).length > 0);
    for (let i = 0; i < 600; i++) {
      const spec: NetworkBridgeSpec = {};
      const description = pick([undefined, '', 'data', '  data  ']);
      if (description !== undefined) spec.description = description;
      const sel = selector();
      if (sel !== undefined) spec.nodeSelector = sel;
      const common = rand() < 0.8 ? uplink() : undefined;
      if (common && valid(common)) spec.uplink = common;
      if (rand() < 0.6) {
        spec.nodes = some(['node-1', 'node-2', 'node-3', 'node-4', 'gone'], 2)
          .map(name => ({ name, uplink: uplink(spec.uplink) }))
          .filter(n => valid(n.uplink));
      }
      if (rand() < 0.3) spec.mtu = pick([1500, 9000]);
      const bridge = {
        metadata: { name: 'br-x', generation: 1, resourceVersion: '1' },
        spec,
      };
      const again = bridgeSpecOf(bridgeFormOf(bridge, infos), spec, infos);
      expect([spec, buildNetworkPatch(bridge, again, null)]).toEqual([spec, []]);
    }
  });

  it('keeps a selector it cannot show, as written', () => {
    const { infos } = lab();
    const nodeSelector = {
      matchExpressions: [{ key: 'rack', operator: 'NotIn' as const, values: ['b'] }],
    };
    const form = bridgeFormOf({ metadata: { name: 'br-x' }, spec: { nodeSelector } }, infos);
    expect(form.where).toMatchObject({ mode: 'custom', custom: nodeSelector });
    expect(bridgeSpecOf({ ...form, mtu: '9000' }, { nodeSelector }, infos)).toEqual({
      nodeSelector,
      mtu: 9000,
    });
  });

  it('picks the same NIC on every node, or on one node', () => {
    const l = lab();
    const ctx = { inventory: l.inventory, nodes: l.infos };
    let form = toggleNic({ ...newBridgeForm(l.inventory), name: 'br-x' }, 'node-1', 'eno4');
    expect(form.interfaces).toEqual(['eno4']);
    form = setPerNode(form, true, ctx);
    // No node has NICs of its own until it is given some: each takes the common ones.
    expect(form.nodeInterfaces).toEqual({});
    expect(bridgeSpecOf(form, undefined, l.infos)).toEqual({ uplink: { interfaces: ['eno4'] } });
    form = toggleNic(form, 'node-3', 'eno4');
    expect(form.nodeInterfaces['node-3']).toEqual([]);
    // No NIC left is not "no uplink": the form says so, and writes nothing for it.
    expect(bridgeSpecOf(form, undefined, l.infos)).toEqual({ uplink: { interfaces: ['eno4'] } });
    expect(messages(validateBridgeForm(form, { ...ctx, existing: [] }))).toEqual([
      'node-3: no NIC picked: pick its NICs, or choose "No uplink" for it.',
    ]);
    // "No uplink" is a choice of its own, and an edit reads it back.
    form = setNoUplink(form, 'node-3', true);
    const noUplink = bridgeSpecOf(form, undefined, l.infos);
    expect(noUplink).toEqual({
      uplink: { interfaces: ['eno4'] },
      nodes: [{ name: 'node-3', uplink: {} }],
    });
    expect(messages(validateBridgeForm(form, { ...ctx, existing: [] }))).toEqual([]);
    expect(bridgeFormOf({ metadata: { name: 'br-x' }, spec: noUplink }, l.infos)).toMatchObject({
      perNode: true,
      nodeInterfaces: {},
      noUplinkNodes: ['node-3'],
    });
    // Picking a NIC there gives it an uplink again; so does taking the choice back.
    expect(toggleNic(form, 'node-3', 'eno4')).toMatchObject({
      noUplinkNodes: [],
      nodeInterfaces: { 'node-3': ['eno4'] },
    });
    expect(bridgeSpecOf(setNoUplink(form, 'node-3', false), undefined, l.infos)).toEqual({
      uplink: { interfaces: ['eno4'] },
    });
    // Copy one node's NICs to every node, then back to the same NICs everywhere.
    form = copyNicsToAll(form, 'node-2', l.infos);
    expect(form).toMatchObject({
      nodeInterfaces: { 'node-1': ['eno4'], 'node-2': ['eno4'], 'node-3': ['eno4'] },
      noUplinkNodes: [],
    });
    expect(setPerNode(form, false, ctx)).toMatchObject({ perNode: false, interfaces: ['eno4'] });
    // Chosen nodes: a node goes in and out.
    const chosen = toggleChosenNode(
      { ...form, where: { mode: 'chosen', chosen: ['node-1', 'node-2'], labels: '' } },
      'node-1'
    );
    expect(chosen.where.chosen).toEqual(['node-2']);
  });

  it('validates the name against what exists', () => {
    const l = lab();
    const ctx = { inventory: l.inventory, existing: ['br-mgmt', 'br-data'] };
    const form = { ...newBridgeForm(l.inventory, 'eno4'), name: 'br-data' };
    expect(messages(validateBridgeForm(form, ctx))).toContain(
      'There is a bridge named br-data already.'
    );
    expect(messages(validateBridgeForm({ ...form, name: 'eno1' }, ctx))).toContain(
      'node-1 has an interface named eno1 already.'
    );
    // Editing keeps its own name.
    expect(
      hasErrors(validateBridgeForm(bridgeFormOf(l.bridges[1]), { ...ctx, editing: 'br-data' }))
    ).toBe(false);
  });

  it('says an existing OVS bridge of that name is adopted', () => {
    const inventory = [inventoryFromNodeNetworkState(nodeNetworkState(), ['192.168.6.200'])];
    const issues = validateBridgeForm(
      { ...newBridgeForm(inventory), name: 'ovs-bridge', uplinkMode: 'none' },
      { inventory, existing: [] }
    );
    expect(hasErrors(issues)).toBe(false);
    expect(issues[0].message).toMatch(/k4all adopts it as it is/);
  });

  it("refuses the node's main interface as uplink where the operator would", () => {
    // The legacy ovs-bridge holds the main interface: the main address is on its inside.
    const legacy = [inventoryFromNodeNetworkState(nodeNetworkState(), ['192.168.6.200'])];
    const onMain = { ...newBridgeForm(legacy), name: 'br-x', uplinkMode: 'defaultRoute' as const };
    const issues = validateBridgeForm(onMain, { inventory: legacy, existing: [] });
    expect(issues.filter(i => i.field === 'uplink')).toMatchObject([
      {
        field: 'uplink',
        severity: 'error',
        message:
          'k4all-1: its main address is on the OVS bridge ovs-bridge already: choose NICs, or put the networks on ovs-bridge.',
      },
    ]);
    // The bridge that has it keeps it.
    expect(
      validateBridgeForm(
        { ...onMain, name: 'ovs-bridge' },
        { inventory: legacy, existing: ['ovs-bridge'], editing: 'ovs-bridge' }
      ).filter(i => i.field === 'uplink')
    ).toEqual([]);
    // The lab: br-mgmt has the main interface; a second bridge cannot take it, br-mgmt keeps it.
    const l = lab();
    const ctx = { inventory: l.inventory, existing: ['br-mgmt', 'br-data'] };
    expect(
      messages(validateBridgeForm({ ...newBridgeForm(l.inventory), ...onMain }, ctx))
    ).toContain(
      'node-2: its main address is on the OVS bridge br-mgmt already: choose NICs, or put the networks on br-mgmt.'
    );
    expect(
      hasErrors(validateBridgeForm(bridgeFormOf(l.bridges[0]), { ...ctx, editing: 'br-mgmt' }))
    ).toBe(false);
    // A main interface that is a port of something else, or no default route at all.
    const single = (patch: Partial<NodeInventory>): NodeInventory => ({
      node: 'n1',
      source: 'nodeconfig',
      dnsServers: [],
      defaultRouteInterface: 'eth0',
      interfaces: [{ name: 'eth0', type: 'ethernet', state: 'up', management: true }],
      ...patch,
    });
    const reason = (inv: NodeInventory) =>
      nodeUplinkIssues(onMain, 'n1', inv, { anyNics: false }).map(i => i.message);
    expect(reason(single({}))).toEqual([]);
    expect(reason(single({ defaultRouteInterface: undefined }))).toEqual([
      'n1 has no default route: choose NICs instead.',
    ]);
    expect(
      nodeUplinkIssues(onMain, 'n1', single({ defaultRouteInterface: undefined }), {
        anyNics: false,
      }).map(i => i.rowText)
    ).toEqual(['Has no default route: choose NICs instead.']);
    expect(
      reason(
        single({
          defaultRouteInterface: 'br0',
          interfaces: [
            { name: 'eth0', type: 'ethernet', controller: 'br0' },
            { name: 'br0', type: 'linux-bridge', management: true },
          ],
        })
      )
    ).toEqual([
      'n1: its main interface br0 is a Linux bridge: an uplink is an ethernet, bond or VLAN interface. Choose NICs.',
    ]);
    expect(
      reason(
        single({
          defaultRouteInterface: 'eth0',
          interfaces: [
            { name: 'eth0', type: 'ethernet', controller: 'br0', management: true },
            { name: 'br0', type: 'linux-bridge' },
          ],
        })
      )
    ).toEqual([
      'n1: its main interface eth0 is a port of br0: choose NICs, or put the networks on br0.',
    ]);
  });

  it('checks the NICs on every node', () => {
    const l = lab();
    const ctx = { inventory: l.inventory, existing: [] };
    const form = { ...newBridgeForm(l.inventory), name: 'br-work' };
    expect(messages(validateBridgeForm(form, ctx))).toContain(
      'Choose at least one NIC, or make the bridge internal.'
    );
    const taken = validateBridgeForm({ ...form, interfaces: ['eno2'] }, ctx);
    expect(messages(taken)).toContain('node-1: eno2 is in bond-br-data.');
    const missing = validateBridgeForm({ ...form, interfaces: ['eno9'] }, ctx);
    expect(messages(missing)).toContain(
      'node-1 has no NIC named eno9: set the NICs per node, or take node-1 out of the bridge.'
    );
    const ok = validateBridgeForm({ ...form, interfaces: ['eno4'] }, ctx);
    expect(hasErrors(ok)).toBe(false);
    // eno4 has no link on node-3: a warning, not a refusal.
    expect(messages(ok)).toEqual(['node-3: eno4 has no link.']);
    expect(
      messages(validateBridgeForm({ ...form, interfaces: ['eno4'], mtu: '90' }, ctx))
    ).toContain('The MTU is a number from 576 to 9216.');
    // The main interface is not taken as a NIC.
    expect(messages(validateBridgeForm({ ...form, interfaces: ['eno1'] }, ctx))).toContain(
      'node-1: eno1 is in br-mgmt.'
    );
  });

  it('checks only the nodes the bridge goes on', () => {
    const l = lab();
    const ctx = { inventory: l.inventory, existing: [], nodes: l.infos };
    const form = {
      ...newBridgeForm(l.inventory),
      name: 'br-work',
      interfaces: ['eno4'],
      where: { mode: 'chosen' as const, chosen: ['node-1', 'node-2'], labels: '' },
    };
    // node-3's eno4 has no link, but node-3 is not chosen.
    expect(validateBridgeForm(form, ctx)).toEqual([]);
    expect(
      messages(validateBridgeForm({ ...form, where: { ...form.where, chosen: [] } }, ctx))
    ).toEqual(['Choose at least one node, or choose All nodes.']);
    expect(
      messages(
        validateBridgeForm({ ...form, where: { mode: 'label', chosen: [], labels: 'rack=c' } }, ctx)
      )
    ).toEqual(['No node has these labels now: the bridge goes on the nodes that get them later.']);
  });
});

describe('the patch an edit of the node selector sends', () => {
  const hostIn = (...values: string[]) => ({
    matchExpressions: [{ key: 'kubernetes.io/hostname', operator: 'In' as const, values }],
  });
  const bridgeWith = (nodeSelector?: object) => ({
    apiVersion: 'k4all.magesgate.com/v1alpha1',
    kind: 'NetworkBridge',
    metadata: { name: 'br-x', generation: 4 },
    spec: { ...(nodeSelector ? { nodeSelector } : {}), uplink: { interfaces: ['eno4'] } },
  });
  // The page sends a JSON Patch (application/json-patch+json), not a merge
  // patch: what the ops do to the object is exactly the new spec, with no key
  // of the old selector left over.
  const cases: [string, object | undefined, Parameters<typeof bridgeSpecOf>[0]['where']][] = [
    [
      'chosen nodes to by label',
      hostIn('node-1', 'node-3.lab'),
      { mode: 'label', chosen: [], labels: 'rack=a' },
    ],
    [
      'by label to chosen nodes',
      { matchLabels: { rack: 'a' } },
      { mode: 'chosen', chosen: ['node-2'], labels: '' },
    ],
    ['chosen nodes to all nodes', hostIn('node-1'), { mode: 'all', chosen: [], labels: '' }],
    [
      'by label to all nodes',
      { matchLabels: { rack: 'a' } },
      { mode: 'all', chosen: [], labels: '' },
    ],
    ['all nodes to chosen nodes', undefined, { mode: 'chosen', chosen: ['node-3'], labels: '' }],
    [
      'a kept selector to by label',
      { matchLabels: { rack: 'a' }, ...hostIn('node-1') },
      { mode: 'label', chosen: [], labels: 'rack=b' },
    ],
  ];
  for (const [what, before, where] of cases) {
    it(what, () => {
      const { infos } = lab();
      const bridge = bridgeWith(before);
      const form = { ...bridgeFormOf(bridge, infos), where };
      const spec = bridgeSpecOf(form, bridge.spec, infos);
      const ops = buildNetworkPatch(bridge, spec, null);
      expect(ops[0]).toEqual({ op: 'test', path: '/metadata/generation', value: 4 });
      expect(applyOps(bridge, ops).spec).toEqual(spec);
      if (where.mode === 'all') {
        expect(spec.nodeSelector).toBeUndefined();
      } else {
        expect(Object.keys(spec.nodeSelector!)).toEqual([
          where.mode === 'chosen' ? 'matchExpressions' : 'matchLabels',
        ]);
      }
    });
  }
});
