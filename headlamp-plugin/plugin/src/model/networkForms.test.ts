/*
 * The Network page's write side: names, the bridge and network forms and
 * the specs they make, address auto-fill, the risk of a change, the
 * confirm-or-undo annotations and patches, the review's change list, and
 * the snippets.
 */

import { networkLab, networkSingleNode, nodeNetworkState } from './fixtures';
import { buildInventory, inventoryFromNodeNetworkState } from './network';
import {
  anyFreeNic,
  autoFillAddresses,
  bridgeFormOf,
  bridgeNameError,
  bridgeRisk,
  bridgeSpecOf,
  buildNetworkPatch,
  commonFreeNics,
  confirmPatch,
  describeBridgeChange,
  describeNetworkChange,
  networkFormOf,
  networkNameError,
  networkRisk,
  networkSpecOf,
  newBridgeForm,
  newNetworkObject,
  nicChoices,
  podSnippet,
  presetForm,
  RISK_LINE,
  SAFE_LINE,
  timeoutOps,
  undoPlan,
  validateBridgeForm,
  validateNetworkForm,
  vmSnippet,
} from './networkForms';
import { applyOps } from './patch';
import { hasErrors } from './validation';

const lab = () => {
  const f = networkLab();
  return { ...f, inventory: buildInventory(f.nodeConfigs, [], f.nodes) };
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
      ['eno1', false, true, 'in br-mgmt'],
      ['eno2', false, false, 'in br-data-bond'],
      ['eno3', false, false, 'in br-data-bond'],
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
    expect(mine.find(c => c.name === 'eno1')!.usedBy).toBe('in br-mgmt');
    // The plain main NIC of a node with one NIC can be picked: it is the risky choice.
    expect(nicChoices(single().inventory[0])[0]).toMatchObject({
      name: 'ens18',
      free: false,
      management: true,
      usedBy: undefined,
    });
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
    const spec = bridgeSpecOf({
      ...newBridgeForm([]),
      uplinkMode: 'interfaces',
      interfaces: ['eno4'],
      perNode: true,
      nodeInterfaces: { 'node-1': ['eno4'], 'node-3': ['eno5', 'eno6'], 'node-2': [] },
      bondMode: 'active-backup',
    });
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

  it('round-trips a bridge, keeping what the form does not edit', () => {
    const l = lab();
    const data = l.bridges.find(b => b.metadata.name === 'br-data')!;
    data.spec!.nodeSelector = { rack: 'a' };
    data.spec!.uplink!.bond!.name = 'bond-data';
    const form = bridgeFormOf(data);
    expect(form).toMatchObject({
      name: 'br-data',
      uplinkMode: 'interfaces',
      interfaces: ['eno2', 'eno3'],
      bondMode: '802.3ad',
      mtu: '9000',
    });
    expect(bridgeSpecOf(form, data.spec)).toEqual(data.spec);
    expect(bridgeFormOf(l.bridges[0]).uplinkMode).toBe('defaultRoute');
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

  it('checks the NICs on every node', () => {
    const l = lab();
    const ctx = { inventory: l.inventory, existing: [] };
    const form = { ...newBridgeForm(l.inventory), name: 'br-vm' };
    expect(messages(validateBridgeForm(form, ctx))).toContain(
      'Choose at least one NIC, or make the bridge internal.'
    );
    const taken = validateBridgeForm({ ...form, interfaces: ['eno2'] }, ctx);
    expect(messages(taken)).toContain('node-1: eno2 is in br-data-bond.');
    const missing = validateBridgeForm({ ...form, interfaces: ['eno9'] }, ctx);
    expect(messages(missing)).toContain(
      'node-1 has no NIC named eno9: choose different NICs for this node.'
    );
    const ok = validateBridgeForm({ ...form, interfaces: ['eno4'] }, ctx);
    expect(hasErrors(ok)).toBe(false);
    // eno4 has no link on node-3: a warning, not a refusal.
    expect(messages(ok)).toEqual(['node-3: eno4 has no link.']);
    expect(
      messages(validateBridgeForm({ ...form, interfaces: ['eno4'], mtu: '90' }, ctx))
    ).toContain('The MTU is a number from 576 to 9216.');
  });
});

describe('the network form', () => {
  it('starts from a purpose', () => {
    expect(presetForm('vm', 'br-data')).toMatchObject({
      bridge: 'br-data',
      roles: ['vm'],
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
        ...presetForm('vm', 'br0'),
        name: 'vm',
        vlan: '',
        namespaces: 'team-a, team-b team-a',
      })
    ).toEqual({
      bridge: 'br0',
      roles: ['vm'],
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
      { ...presetForm('vm', 'br-data'), name: 'vm2', vlan: '32', namespaces: 'Bad_NS' },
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
    expect(risk).toEqual({ risky: false, line: SAFE_LINE, movesNodeAddress: false });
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
    expect(byName.detail).toContain("k4all-1: ens18 carries the node's address");
    // Without any inventory, defaultRoute is still known to be risky.
    expect(bridgeRisk(null, { uplink: { defaultRoute: true } }, []).risky).toBe(true);
  });

  it('is there for a per-node uplink on a management NIC', () => {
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
    expect(risk.detail).toBe("node-2: eno1 carries the node's address.");
  });

  it('is there for any change or delete of the bridge that carries the node address', () => {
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
      { op: 'add', path: '/metadata/annotations', value: { [TIMEOUT]: '2m' } },
    ]);
    expect(applyOps(data, ops).metadata.annotations).toEqual({ [TIMEOUT]: '2m' });
    expect(buildNetworkPatch(data, data.spec, '2m')).toEqual([]);
  });

  it('keeps the other annotations, and removes an old timeout when none is wanted', () => {
    const vm = lab().networks.find(n => n.metadata.name === 'vm')!;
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

  it('keeps a change by confirming its generation and dropping the timeout', () => {
    expect(confirmPatch(3)).toEqual({
      metadata: {
        annotations: {
          'network.k4all.magesgate.com/confirmed-generation': '3',
          [TIMEOUT]: null,
        },
      },
    });
  });

  it('undoes a change by writing the last confirmed spec back, without a timeout', () => {
    const vm = lab().networks.find(n => n.metadata.name === 'vm')!;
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
      roles: ['vm'],
      workloadAccess: { enabled: true },
    });
    expect(after.metadata.annotations![TIMEOUT]).toBeUndefined();
  });

  it('undoes an object that was never confirmed by deleting it', () => {
    const data = lab().bridges.find(b => b.metadata.name === 'br-data')!;
    data.metadata.annotations = { [TIMEOUT]: '2m' };
    expect(undoPlan(data)).toEqual({ kind: 'delete' });
  });

  it('does nothing it cannot read', () => {
    const vm = lab().networks.find(n => n.metadata.name === 'vm')!;
    vm.metadata.annotations!['network.k4all.magesgate.com/last-confirmed-spec'] = '{not json';
    expect(undoPlan(vm).kind).toBe('none');
  });
});

describe('the review', () => {
  it('describes a new bridge by its uplink', () => {
    const safe = { risky: false, line: SAFE_LINE, movesNodeAddress: false };
    const items = describeBridgeChange(
      'br-vm',
      undefined,
      { uplink: { interfaces: ['eno4'] }, mtu: 9000 },
      safe
    );
    expect(items.map(i => [i.label, i.from, i.to, i.severity])).toEqual([
      ['New bridge br-vm', 'none', 'eno4', 'info'],
      ['MTU', 'not set', '9000', 'info'],
    ]);
    const risky = { risky: true, line: RISK_LINE, movesNodeAddress: true };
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
      { risky: false, line: SAFE_LINE, movesNodeAddress: false }
    );
    expect(items).toHaveLength(1);
    expect(items[0]).toMatchObject({
      label: 'Uplink',
      from: 'eno2 + eno3 (bond, 802.3ad)',
      to: 'eno2 + eno3 (bond, active-backup)',
      severity: 'warning',
    });
  });

  it('describes a network, new and changed', () => {
    const safe = { risky: false, line: SAFE_LINE, movesNodeAddress: false };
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
    expect(vmSnippet('default/vm')).toContain('networkName: default/vm');
    expect(vmSnippet('default/vm')).toContain('- name: vm');
    expect(podSnippet('team-a/vm')).toBe(
      'metadata:\n  annotations:\n    k8s.v1.cni.cncf.io/networks: team-a/vm\n'
    );
  });
});
