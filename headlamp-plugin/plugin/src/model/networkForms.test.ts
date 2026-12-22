/*
 * The Network page's write side: names, the bridge and network forms and
 * the specs they make, address auto-fill, the risk of a change, the
 * confirm-or-undo annotations and patches, the review's change list, and
 * the snippets.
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
import {
  autoFillAddresses,
  networkFormOf,
  networkSpecOf,
  podSnippet,
  presetForm,
  validateNetworkForm,
  vmSnippet,
} from './clusterNetworkForm';
import { networkLab, networkSingleNode, nodeNetworkState } from './fixtures';
import { buildInventory, inventoryFromNodeNetworkState, NodeInventory } from './network';
import { describeBridgeChange, describeNetworkChange } from './networkChanges';
import {
  buildNetworkPatch,
  CONFIRM_TIMEOUTS,
  confirmPatch,
  DEFAULT_CONFIRM_TIMEOUT,
  isConfirmTimeout,
  newNetworkObject,
  timeoutOps,
  undoPlan,
} from './networkConfirm';
import { bridgeNameError, networkNameError } from './networkFields';
import {
  bridgeNodePlan,
  bridgeRisk,
  networkRisk,
  RISK_LINE,
  SAFE_LINE,
  UNKNOWN_NICS_LINE,
  vipLine,
} from './networkRisk';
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
const TIMEOUT = 'network.k4all.magesgate.com/confirm-timeout';
const messages = (issues: { message: string }[]) => issues.map(i => i.message);

describe('names', () => {
  it('takes bridge names that are Kubernetes names and Linux interfaces', () => {
    for (const ok of ['br0', 'br-data', 'vmbr1', 'a', 'fifteen-chars-x']) {
      expect([ok, bridgeNameError(ok)]).toEqual([ok, null]);
    }
    expect(bridgeNameError('')).toMatch(/Give the bridge a name/);
    expect(bridgeNameError('sixteen-chars-xx')).toMatch(/at most 15 characters/);
    for (const bad of ['Br0', '0br', 'br_0', 'br.0', 'br-', 'br 0', 'br/0']) {
      expect([bad, bridgeNameError(bad) !== null]).toEqual([bad, true]);
    }
  });

  it('takes network names that are DNS labels', () => {
    expect(networkNameError('storage')).toBeNull();
    expect(networkNameError('vm-30')).toBeNull();
    expect(networkNameError('')).toMatch(/Give the network a name/);
    expect(networkNameError('Storage')).not.toBeNull();
    expect(networkNameError('a'.repeat(64))).toMatch(/at most 63/);
  });
});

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

describe('the network form', () => {
  it('starts from a purpose', () => {
    expect(presetForm('workload', 'br-data')).toMatchObject({
      name: 'workloads',
      bridge: 'br-data',
      roles: ['workload'],
      workloadAccess: true,
      nodeAccess: 'none',
    });
    expect(presetForm('storage')).toMatchObject({ roles: ['storage'], nodeAccess: 'Static' });
    expect(presetForm('storage-replication').roles).toEqual(['storage-replication']);
    expect(presetForm('migration')).toMatchObject({ roles: ['migration'], nodeAccess: 'Static' });
    expect(presetForm('custom')).toMatchObject({
      roles: [],
      nodeAccess: 'none',
      workloadAccess: false,
    });
  });

  it('makes the spec, and reads it back', () => {
    for (const net of lab().networks) {
      expect(networkSpecOf(networkFormOf(net))).toEqual(net.spec);
    }
    expect(
      networkSpecOf({
        ...presetForm('workload', 'br0'),
        vlan: '',
        namespaces: 'team-a, team-b team-a',
      })
    ).toEqual({
      bridge: 'br0',
      roles: ['workload'],
      workloadAccess: { enabled: true, namespaces: ['team-a', 'team-b'] },
    });
    expect(
      networkSpecOf({ ...presetForm('custom', 'br0'), nodeAccess: 'DHCP' }).nodeAccess
    ).toEqual({
      mode: 'DHCP',
    });
  });

  const ctx = () => {
    const l = lab();
    return {
      bridges: ['br-mgmt', 'br-data'],
      networks: l.networks,
      nodes: ['node-1', 'node-2', 'node-3'],
      attachmentsAvailable: true,
    };
  };
  const storageForm = () => ({
    ...presetForm('storage', 'br-data'),
    name: 'nfs',
    vlan: '21',
    cidr: '192.168.21.0/24',
    gateway: '192.168.21.1',
    addresses: {
      'node-1': '192.168.21.11/24',
      'node-2': '192.168.21.12/24',
      'node-3': '192.168.21.13/24',
    },
  });

  it('accepts a complete storage network', () => {
    expect(validateNetworkForm(storageForm(), ctx())).toEqual([]);
  });

  it('refuses bad names, bridges, VLANs, MTUs, CIDRs and gateways', () => {
    const bad = validateNetworkForm(
      {
        ...storageForm(),
        name: 'storage',
        bridge: 'br-nope',
        vlan: '4095',
        mtu: '100',
        cidr: '192.168.21.0',
        gateway: '192.168.21.1/24',
      },
      ctx()
    );
    expect(messages(bad)).toEqual(
      expect.arrayContaining([
        'There is a network named storage already.',
        'There is no bridge named br-nope.',
        'A VLAN id is a number from 1 to 4094. Leave it empty for the untagged network.',
        'The MTU is a number from 576 to 9216.',
        'The CIDR is a subnet such as 192.168.7.0/24.',
        'The gateway is an IP address, without a prefix.',
      ])
    );
    expect(
      messages(validateNetworkForm({ ...storageForm(), gateway: '192.168.99.1' }, ctx()))
    ).toContain('The gateway is outside 192.168.21.0/24.');
  });

  it('checks every node address: prefix, inside the CIDR, duplicates, the gateway', () => {
    const form = storageForm();
    form.addresses = {
      'node-1': '192.168.21.11',
      'node-2': '192.168.22.12/24',
      'node-3': '192.168.21.1/24',
    };
    expect(messages(validateNetworkForm(form, ctx()))).toEqual([
      'node-1: write the address with its prefix length, such as 192.168.7.11/24.',
      'node-2: 192.168.22.12/24 is outside 192.168.21.0/24.',
      "node-3: this is the gateway's address.",
    ]);
    form.addresses = {
      'node-1': '192.168.21.11/24',
      'node-2': '192.168.21.11/24',
      'node-3': '192.168.21.255/24',
    };
    expect(messages(validateNetworkForm(form, ctx()))).toEqual([
      'node-2 and node-1 have the same address.',
      'node-3: 192.168.21.255/24 is the network or the broadcast address.',
    ]);
  });

  it('warns about nodes left out, a second prefix, and a VLAN used twice', () => {
    const form = storageForm();
    form.addresses = { 'node-1': '192.168.21.11/25', 'node-2': '', 'node-3': '' };
    const issues = validateNetworkForm({ ...form, vlan: '20' }, ctx());
    expect(hasErrors(issues)).toBe(false);
    expect(messages(issues)).toEqual([
      'storage is VLAN 20 on br-data too: the two are the same network on the wire.',
      "node-1: the prefix /25 differs from the CIDR's /24.",
      'node-2, node-3 have no address and will not be on this network.',
    ]);
    expect(messages(validateNetworkForm({ ...form, addresses: {} }, ctx()))).toContain(
      'Give at least one node an address, or choose DHCP or no node access.'
    );
  });

  it('says what workload access needs when the attachment CRD is absent', () => {
    const issues = validateNetworkForm(
      {
        ...presetForm('workload', 'br-data'),
        name: 'workloads2',
        vlan: '32',
        namespaces: 'Bad_NS',
      },
      { ...ctx(), attachmentsAvailable: false }
    );
    expect(messages(issues)).toEqual([
      '"Bad_NS" is not a namespace name.',
      'VMs and pods cannot attach until OVS secondary networks is turned on in Settings → Features.',
    ]);
  });

  it('does not see its own VLAN as a twin when editing', () => {
    const l = lab();
    const storage = l.networks.find(n => n.metadata.name === 'storage')!;
    expect(validateNetworkForm(networkFormOf(storage), { ...ctx(), editing: 'storage' })).toEqual(
      []
    );
  });
});

describe('address auto-fill', () => {
  const nodes = ['node-1', 'node-2', 'node-3'];

  it('counts up from the start address, with the prefix of the start or of the CIDR', () => {
    expect(autoFillAddresses('192.168.7.11/24', nodes)).toEqual({
      addresses: {
        'node-1': '192.168.7.11/24',
        'node-2': '192.168.7.12/24',
        'node-3': '192.168.7.13/24',
      },
    });
    expect(autoFillAddresses('192.168.7.254', nodes, '192.168.0.0/16').addresses).toEqual({
      'node-1': '192.168.7.254/16',
      'node-2': '192.168.7.255/16',
      'node-3': '192.168.8.0/16',
    });
  });

  it('refuses to leave the CIDR, or to give out its broadcast address', () => {
    expect(autoFillAddresses('192.168.7.253', nodes, '192.168.7.0/24').error).toBe(
      '192.168.7.255 for node-3 is outside 192.168.7.0/24: start lower, or use a wider CIDR.'
    );
    expect(autoFillAddresses('192.168.8.1', nodes, '192.168.7.0/24').error).toMatch(/node-1/);
  });

  it('needs an address and a prefix', () => {
    expect(autoFillAddresses('storage', nodes).error).toBe(
      'The start address is not an IP address.'
    );
    expect(autoFillAddresses('192.168.7.11', nodes).error).toMatch(/Give the prefix length/);
  });

  it('fills IPv6 too', () => {
    expect(autoFillAddresses('fd00:20::ff/64', ['a', 'b']).addresses).toEqual({
      a: 'fd00:20::ff/64',
      b: 'fd00:20::100/64',
    });
  });
});

describe('risk', () => {
  it('is none for a new bridge on free NICs', () => {
    const l = lab();
    const risk = bridgeRisk(null, { uplink: { interfaces: ['eno4'] } }, l.inventory);
    expect(risk).toEqual({
      risky: false,
      line: SAFE_LINE,
      movesNodeAddress: false,
      addressMoves: [],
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

  it('warns a control plane where kube-vip or keepalived holds the API address', () => {
    const s = single();
    const onto = bridgeRisk(null, { uplink: { defaultRoute: true } }, s.inventory);
    expect(onto.addressMoves).toEqual(['k4all-1']);
    const bootstrap = { 'k4all-1': 'bootstrap' };
    expect(vipLine(onto, { type: 'kubevip' }, bootstrap)).toBe(
      'k4all-1 is a control-plane node: kube-vip there announces the cluster\'s API address on the interface of the main address (vip_interface in its manifest), and this change moves that address. Only the host rewrites the manifest, at the next upgrade hop; until then the API address may stop answering from it. After the change, run "sudo k4all-upgrade kube-vip-manifest --write" on it.'
    );
    expect(vipLine(onto, { type: 'kubevip', interface: 'ens18' }, bootstrap)).toMatch(
      /ha\.interface in the ClusterConfig names ens18: the manifest keeps it while the node has it; set it to auto first\.$/
    );
    expect(vipLine(onto, { type: 'keepalived' }, bootstrap)).toBe(
      'k4all-1 is a control-plane node: keepalived there holds the cluster\'s API address on the interface of the main address, and this change moves that address. Its configuration is written once, at install: after the change, set "interface" in /etc/keepalived/keepalived.conf to the new one on it and restart keepalived.'
    );
    expect(vipLine(onto, { type: 'none' }, bootstrap)).toBeUndefined();
    expect(vipLine(onto, undefined, bootstrap)).toBeUndefined();
    expect(vipLine(onto, { type: 'kubevip' }, { 'k4all-1': 'worker' })).toBeUndefined();
    // Off the bridge: deleting br-mgmt gives every node's address back to its NIC.
    const l = lab();
    const mgmt = l.bridges[0];
    const off = bridgeRisk(mgmt, null, l.inventory, l.infos);
    expect(off.addressMoves).toEqual(['node-1', 'node-2', 'node-3']);
    expect(
      vipLine(
        off,
        { type: 'kubevip' },
        { 'node-1': 'bootstrap', 'node-2': 'control', 'node-3': 'worker' }
      )
    ).toMatch(/^node-1 and node-2 are control-plane nodes: .* on each of them\.$/);
    // An MTU change: the address stays on the bridge.
    expect(
      bridgeRisk(mgmt, { ...mgmt.spec, mtu: 9000 }, l.inventory, l.infos).addressMoves
    ).toEqual([]);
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

describe('confirm or undo', () => {
  it('writes the timeout with the spec change, in one patch', () => {
    const data = lab().bridges.find(b => b.metadata.name === 'br-data')!;
    const ops = buildNetworkPatch(data, { ...data.spec, mtu: 1500 }, '2m');
    expect(ops).toEqual([
      { op: 'test', path: '/metadata/generation', value: 2 },
      { op: 'replace', path: '/spec/mtu', value: 1500 },
      // No annotations at all: the map is added whole, only on the object as read.
      { op: 'test', path: '/metadata/resourceVersion', value: '901' },
      { op: 'add', path: '/metadata/annotations', value: { [TIMEOUT]: '2m' } },
    ]);
    expect(applyOps(data, ops).metadata.annotations).toEqual({ [TIMEOUT]: '2m' });
    expect(buildNetworkPatch(data, data.spec, '2m')).toEqual([]);
  });

  it('never wipes annotations written after the dialog opened', () => {
    const LAST = 'network.k4all.magesgate.com/last-confirmed-spec';
    const base = lab().bridges.find(b => b.metadata.name === 'br-data')!;
    // Meanwhile the operator recorded the confirmed spec: a new resourceVersion, same generation.
    const now = {
      ...base,
      metadata: {
        ...base.metadata,
        resourceVersion: '902',
        annotations: { [LAST]: '{"mtu":9000}' },
      },
    };
    // Built on the stale copy, the patch no longer applies: it never replaces the map.
    const stale = buildNetworkPatch(base, { ...base.spec, mtu: 1500 }, '2m');
    expect(() => applyOps(now, stale)).toThrow(/resourceVersion/);
    // Built on the object as read now, it sets the timeout key alone.
    const fresh = buildNetworkPatch(base, { ...base.spec, mtu: 1500 }, '2m', now);
    expect(fresh).toContainEqual({ op: 'test', path: '/metadata/generation', value: 2 });
    expect(fresh.some(op => op.path === '/metadata/annotations')).toBe(false);
    expect(applyOps(now, fresh).metadata.annotations).toEqual({
      [LAST]: '{"mtu":9000}',
      [TIMEOUT]: '2m',
    });
  });

  it('keeps the other annotations, and removes an old timeout when none is wanted', () => {
    const vm = lab().networks.find(n => n.metadata.name === 'workloads')!;
    const withTimeout = buildNetworkPatch(vm, { ...vm.spec, vlan: 32 }, '5m');
    expect(withTimeout[withTimeout.length - 1]).toEqual({
      op: 'add',
      path: '/metadata/annotations/network.k4all.magesgate.com~1confirm-timeout',
      value: '5m',
    });
    const without = buildNetworkPatch(vm, { ...vm.spec, vlan: 32 }, null);
    const after = applyOps(vm, without);
    expect(after.metadata.annotations![TIMEOUT]).toBeUndefined();
    expect(Object.keys(after.metadata.annotations!)).toEqual([
      'network.k4all.magesgate.com/last-confirmed-spec',
    ]);
    expect(timeoutOps({ metadata: {} }, null)).toEqual([]);
  });

  it('creates an object with the timeout, or without', () => {
    expect(
      newNetworkObject('k4all.magesgate.com/v1alpha1', 'NetworkBridge', 'br0', { mtu: 9000 }, '2m')
    ).toEqual({
      apiVersion: 'k4all.magesgate.com/v1alpha1',
      kind: 'NetworkBridge',
      metadata: { name: 'br0', annotations: { [TIMEOUT]: '2m' } },
      spec: { mtu: 9000 },
    });
    expect(
      newNetworkObject('k4all.magesgate.com/v1alpha1', 'NetworkBridge', 'br0', {}, null).metadata
    ).toEqual({ name: 'br0' });
  });

  it('keeps a change by confirming its generation only', () => {
    // The operator drops the timeout of a confirmed generation itself. Removing
    // it here would confirm whatever generation is current when it lands.
    expect(confirmPatch(3)).toEqual({
      metadata: {
        annotations: { 'network.k4all.magesgate.com/confirmed-generation': '3' },
      },
    });
  });

  it('undoes a change by writing the last confirmed spec back, without a timeout', () => {
    const vm = lab().networks.find(n => n.metadata.name === 'workloads')!;
    const plan = undoPlan(vm);
    expect(plan.kind).toBe('patch');
    if (plan.kind !== 'patch') {
      return;
    }
    expect(plan.ops[0]).toEqual({ op: 'test', path: '/metadata/generation', value: 3 });
    const after = applyOps(vm, plan.ops);
    expect(after.spec).toEqual({
      bridge: 'br-data',
      vlan: 31,
      roles: ['workload'],
      workloadAccess: { enabled: true },
    });
    expect(after.metadata.annotations![TIMEOUT]).toBeUndefined();
  });

  it('undoes an object that was never confirmed by deleting it, if it is still the one read', () => {
    const data = lab().bridges.find(b => b.metadata.name === 'br-data')!;
    data.metadata.annotations = { [TIMEOUT]: '2m' };
    data.metadata.uid = 'u-1';
    expect(undoPlan(data)).toEqual({
      kind: 'delete',
      preconditions: { uid: 'u-1', resourceVersion: '901' },
    });
  });

  it('has nothing to undo once the timeout is gone', () => {
    const vm = lab().networks.find(n => n.metadata.name === 'workloads')!;
    delete vm.metadata.annotations![TIMEOUT];
    expect(undoPlan(vm)).toMatchObject({ kind: 'none' });
    const data = lab().bridges.find(b => b.metadata.name === 'br-data')!;
    expect(undoPlan(data)).toMatchObject({ kind: 'none' });
  });

  it('does nothing it cannot read', () => {
    const vm = lab().networks.find(n => n.metadata.name === 'workloads')!;
    vm.metadata.annotations!['network.k4all.magesgate.com/last-confirmed-spec'] = '{not json';
    expect(undoPlan(vm).kind).toBe('none');
  });
});

describe('the confirm timeout', () => {
  // time.ParseDuration's units, for the values the page writes.
  const UNIT_MS: Record<string, number> = { ms: 1, s: 1000, m: 60000, h: 3600000 };
  const goDurationMs = (text: string): number | null => {
    if (!/^(\d+(\.\d+)?(ms|s|m|h))+$/.test(text)) {
      return null;
    }
    let ms = 0;
    for (const [, n, , unit] of text.matchAll(/(\d+(\.\d+)?)(ms|s|m|h)/g)) {
      ms += Number(n) * UNIT_MS[unit];
    }
    return ms;
  };

  it('is only ever a Go duration the operator takes (30s to 30m)', () => {
    for (const t of CONFIRM_TIMEOUTS) {
      const ms = goDurationMs(t.value);
      expect(ms, t.value).not.toBeNull();
      expect(ms!).toBeGreaterThanOrEqual(30000);
      expect(ms!).toBeLessThanOrEqual(1800000);
    }
    expect(isConfirmTimeout(DEFAULT_CONFIRM_TIMEOUT)).toBe(true);
    expect(isConfirmTimeout('5min')).toBe(false);
    expect(goDurationMs('5min')).toBeNull();
  });
});

describe('the review', () => {
  it('describes a new bridge by its uplink', () => {
    const safe = { risky: false, line: SAFE_LINE, movesNodeAddress: false, addressMoves: [] };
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
      addressMoves: ['k4all-1'],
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
      { risky: false, line: SAFE_LINE, movesNodeAddress: false, addressMoves: [] }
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
    const safe = { risky: false, line: SAFE_LINE, movesNodeAddress: false, addressMoves: [] };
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
    const safe = { risky: false, line: SAFE_LINE, movesNodeAddress: false, addressMoves: [] };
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

describe('how to use a network', () => {
  it('gives the VM stanza and the pod annotation', () => {
    expect(vmSnippet('default/workloads')).toContain('networkName: default/workloads');
    expect(vmSnippet('default/workloads')).toContain('- name: workloads');
    expect(podSnippet('team-a/workloads')).toBe(
      'metadata:\n  annotations:\n    k8s.v1.cni.cncf.io/networks: team-a/workloads\n'
    );
  });
});
