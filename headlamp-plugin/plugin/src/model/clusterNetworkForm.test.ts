/*
 * The network form: presets, its spec, validation, address auto-fill, and the
 * snippets that attach a VM or a pod.
 */

import {
  autoFillAddresses,
  networkFormOf,
  networkSpecOf,
  podSnippet,
  presetForm,
  validateNetworkForm,
  vmSnippet,
} from './clusterNetworkForm';
import { networkLab } from './fixtures';
import { buildInventory } from './network';
import { nodeInfosOf } from './nodeSelection';
import { hasErrors } from './validation';

const lab = () => {
  const f = networkLab();
  return {
    ...f,
    inventory: buildInventory(f.nodeConfigs, [], f.nodes),
    infos: nodeInfosOf(f.nodes),
  };
};
const messages = (issues: { message: string }[]) => issues.map(i => i.message);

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

describe('how to use a network', () => {
  it('gives the VM stanza and the pod annotation', () => {
    expect(vmSnippet('default/workloads')).toContain('networkName: default/workloads');
    expect(vmSnippet('default/workloads')).toContain('- name: workloads');
    expect(podSnippet('team-a/workloads')).toBe(
      'metadata:\n  annotations:\n    k8s.v1.cni.cncf.io/networks: team-a/workloads\n'
    );
  });
});
